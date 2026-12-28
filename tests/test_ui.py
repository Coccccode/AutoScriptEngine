"""Offscreen UI and bridge regression tests. Never load the user's instances."""
import json
import os
from pathlib import Path
import queue
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QEventLoop, QTimer
from PySide6.QtWidgets import QApplication

from ui.backend import engine, save_json
from ui.instance_state import InstanceState
from ui.scheduler import TaskPlaylistRunner
from ui.workflow_editor import WorkflowEditorDialog


class UiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "test.json"

    def test_invalid_config_never_overwritten(self):
        for raw in ('{"controlMode":', '[]', '{}', '{"controlMode":"wrong"}',
                    '{"controlMode":"window","schedule":{"enabled":"false"}}'):
            self.path.write_text(raw)
            item = InstanceState("demo", self.path, None)
            with self.assertRaises(ValueError):
                item.load_config()
            with self.assertRaises(ValueError):
                item.save_config()
            self.assertEqual(self.path.read_text(), raw)

    def test_config_backup(self):
        save_json(self.path, {"controlMode": "window", "windowName": "original"})
        item = InstanceState("demo", self.path, None)
        item.load_config()
        item.config["windowName"] = "updated"
        item.save_config()
        item.save_config()
        self.assertEqual(json.loads(self.path.read_text())["windowName"], "updated")
        backup = self.path.with_suffix(".json.bak")
        self.assertEqual(json.loads(backup.read_text())["windowName"], "original")

    def test_config_changed_after_load(self):
        item = InstanceState("demo", self.path, None)
        item.load_config()
        self.path.write_text('{"controlMode":')
        with self.assertRaises(ValueError):
            item.save_config()
        self.assertEqual(self.path.read_text(), '{"controlMode":')

    def test_atomic_save_failure_keeps_previous_file(self):
        save_json(self.path, {"version": 1})
        with patch("ui.backend.os.replace", side_effect=OSError("disk error")):
            with self.assertRaises(OSError):
                save_json(self.path, {"version": 2})
        self.assertEqual(json.loads(self.path.read_text()), {"version": 1})
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])

    def test_recognizer_roundtrip(self):
        for rec in (
            dict(type="multi_template", template="img.png", baseWidth=720, minCount=3,
                 saveAs="items", minDistance=35, threshold=0.88765, grayscale=True),
            dict(type="ocr", text="OK", ocrConfig="special", minScore=0.785,
                 roi=dict(x=1, y=1, w=1, h=1, unit="px")),
            dict(type="custom.demo", options={"untouched": 1}),
        ):
            task = dict(schemaVersion=2, name="demo", entry="s",
                        steps={"s": dict(action="waitFor", recognizer=rec, next=[])})
            save_json(self.path, task)
            editor = WorkflowEditorDialog(self.path)
            editor._on_node_selected("s")
            editor.step_desc_edit.setText("changed")
            editor._apply_step_form()
            editor._on_save()
            updated = json.loads(self.path.read_text())["steps"]["s"]
            self.assertEqual(updated["description"], "changed")
            self.assertEqual(updated["recognizer"], rec)
            if rec["type"] == "multi_template":
                editor.rec_threshold.setValue(0.7)
                self.assertEqual(editor._data["steps"]["s"]["recognizer"]["minCount"], 3)
            editor.deleteLater()

    def test_source_validation_and_save(self):
        editor = WorkflowEditorDialog()
        editor._current_file = self.path
        editor.source_edit.selectAll()
        editor.source_edit.insertPlainText("{")
        self.assertFalse(editor._run_validation()[0])
        editor.source_edit.selectAll()
        updated = dict(editor._data, name="edited")
        editor.source_edit.insertPlainText(json.dumps(updated))
        editor._on_save()
        self.assertEqual(json.loads(self.path.read_text())["name"], "edited")
        self.assertFalse(editor._dirty)
        editor.deleteLater()

    def test_live_validation(self):
        editor = WorkflowEditorDialog()
        editor._dirty = True
        editor._data["entry"] = "missing"
        ok, errors, _ = editor._run_validation()
        self.assertFalse(ok)
        self.assertIn("missing", str(errors))
        with patch("tools.validate_tasks.validate_task_data", side_effect=ValueError("bad validator")):
            self.assertFalse(editor._run_validation()[0])
        editor.deleteLater()

    def test_edit_only_changed_fields_and_breakpoint(self):
        step = dict(action="noop", params="$vars.options", enabled=True, next="end",
                    retries="$vars.count", beforeDelayMs=0, repeat=1, offset=[0, 0],
                    recognizer=dict(type="ocr", target="OK", minScore=0.912345, regex=False,
                                    roi={"x": 2, "y": 3, "w": 4, "h": 9, "unit": "px"}))
        task = dict(schemaVersion=2, name="demo", entry="s", defaults={"retryBackoff": 2},
                    watchdogs=[{"next": "s", "recognizer": {"type": "direct", "x": 2, "y": 2}}],
                    vars={"options": {}, "count": 2}, steps={"s": step, "end": {"action": "noop"}})
        save_json(self.path, task)
        editor = WorkflowEditorDialog(self.path)
        editor._on_node_selected("s")
        editor._toggle_breakpoint()
        self.assertTrue(editor._nodes["s"].breakpoint)
        editor.step_id_edit.setText("renamed")
        editor._on_rename_step_id()
        editor.rec_ocr_text.setText("updated")
        editor._apply_step_form()
        editor._apply_global_form()
        self.assertTrue(editor._on_save())
        result = json.loads(self.path.read_text())
        self.assertEqual(result["breakpoints"], ["renamed"])
        self.assertEqual(result["watchdogs"][0]["next"], "renamed")
        self.assertEqual(result["defaults"]["retryBackoff"], 2)
        step["recognizer"]["target"] = "updated"
        self.assertEqual(result["steps"]["renamed"], step)
        editor.deleteLater()

    def test_invalid_draft_survives_selection_and_blocks_save(self):
        task = dict(schemaVersion=2, entry="s", steps={"s": {"action": "noop"}, "b": {"action": "noop"}})
        save_json(self.path, task)
        editor = WorkflowEditorDialog(self.path)
        editor._on_node_selected("s")
        editor.step_params_edit.setPlainText("{")
        self.assertFalse(editor._run_validation()[0])
        editor._on_node_selected("b")
        self.assertFalse(editor._on_save())
        self.assertEqual(json.loads(self.path.read_text()), task)
        editor._on_node_selected("s")
        self.assertEqual(editor.step_params_edit.toPlainText(), "{")
        editor.step_params_edit.setPlainText('{"count": 12}')
        self.assertTrue(editor._on_save())
        self.assertEqual(json.loads(self.path.read_text())["steps"]["s"]["params"], {"count": 12})
        editor.deleteLater()

    def test_global_drafts_and_retry_settings(self):
        task = dict(schemaVersion=2, entry=["s"], vars={"delay": 300}, steps={"s": {"action": "noop"}},
                    defaults={"intervalMs": 20, "timeoutMs": "$vars.delay", "custom": [4, 3]},
                    watchdogs=[{"action": "noop", "recognizer": {"type": "direct", "x": 1, "y": 1}}])
        save_json(self.path, task)
        editor = WorkflowEditorDialog(self.path)
        editor.meta_name.setText("demo")
        editor.retry_fields["retryDelayMs"].setValue(250)
        editor.retry_fields["retryBackoff"].setValue(2.5)
        editor.vars_table.item(0, 1).setText("{")
        self.assertFalse(editor._run_validation()[0])
        editor.vars_table.item(0, 1).setText("500")
        editor.wd_json_edit.setPlainText("[]")
        self.assertFalse(editor._on_save())
        self.assertEqual(json.loads(self.path.read_text()), task)
        watchdog = dict(task["watchdogs"][0], maxTriggers=2)
        editor.wd_json_edit.setPlainText(json.dumps(watchdog))
        self.assertTrue(editor._on_save())
        result = json.loads(self.path.read_text())
        self.assertEqual(result["entry"], ["s"])
        self.assertEqual(result["defaults"], task["defaults"])
        self.assertEqual(result["vars"], {"delay": 500})
        self.assertEqual(result["watchdogs"], [watchdog])
        self.assertEqual(result["steps"]["s"]["retryBackoff"], 2.5)
        self.assertEqual(result["steps"]["s"]["retryDelayMs"], 250)
        editor.deleteLater()

    def test_validate_debug_and_retry(self):
        from tools.validate_tasks import validate_task_data
        task = dict(schemaVersion=2, entry="s", breakpoints=["x"], defaults={"retryBackoff": 0.1},
                    steps={"s": {"action": "noop", "retries": 1001, "retryDelayMs": -1}})
        errors = str(validate_task_data(task)["errors"])
        for key in ("breakpoints", "retryBackoff", "retries", "retryDelayMs"):
            self.assertIn(key, errors)

    def test_legacy_migration_once_and_custom_isolation(self):
        legacy = self.path.parent / "legacy"
        local = legacy / "local"
        save_json(legacy / "config.json", {"instanceName": "old", "controlMode": "window"})
        save_json(legacy / "config_instance_2.json", {"instanceName": "second"})
        with patch("ui.instance_state.LEGACY_CONFIG_DIR", legacy), patch("ui.instance_state.CONFIG_DIR", local):
            found = InstanceState.discover_all()
            self.assertEqual([name for name, _ in found], ["old", "second"])
            self.assertEqual(found[0][1], local / "config.json")
            found[1][1].unlink()
            save_json(found[0][1], {"instanceName": "edited"})
            self.assertEqual(InstanceState.discover_all(), [("edited", local / "config.json")])
            self.assertEqual(json.loads((legacy / "config.json").read_text())["instanceName"], "old")
            other = self.path.parent / "other"
            self.assertEqual(InstanceState.discover_all(other), [("实例1", other / "config.json")])
            self.assertFalse(other.exists())

    def test_rename_between_playlist_items(self):
        class Bridge:
            def __init__(self):
                self.started = []

            def is_running(self):
                return False

            def start(self, path):
                self.started.append(path.name)

        bridge = Bridge()
        runner = TaskPlaylistRunner()
        runner.start("old", bridge, ["start.json", "JieJieKa.json"])
        runner.on_task_exited("old", True)
        runner.rename_instance("old", "new")
        loop = QEventLoop()
        QTimer.singleShot(450, loop.quit)
        loop.exec()
        self.assertEqual(bridge.started, ["start.json", "JieJieKa.json"])
        runner.on_task_exited("new", True)
        self.assertFalse(runner.is_running("new"))


@unittest.skipUnless(engine is not None and os.name == "posix" and "x11" in engine.supported_backends(),
                     "requires the Linux pybind11 module with X11")
class BridgeTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.task = Path(tmp.name) / "task.json"
        self.cfg = str(Path(tmp.name) / "cfg.json")
        save_json(Path(self.cfg), dict(controlMode="window", captureBackend="x11",
                                      windowName="ASE-NoSuchTarget-821689", saveFailureSnapshots=False))
        save_json(self.task, dict(entry="s", steps={"s": {"action": "noop"}}))

    def test_debug_step_continue_and_stop(self):
        save_json(self.task, dict(entry="a", breakpoints=["c"], steps={
            "a": dict(action="noop", next="b"), "b": dict(action="noop", next="c"), "c": dict(action="noop")}))
        pauses = queue.Queue()
        started = []
        def callback(event):
            if event["type"] == "step_paused":
                pauses.put(event["step_id"])
            elif event["type"] == "step_started":
                started.append(event["step_id"])
        engine.set_event_callback(self.cfg, callback)
        self.addCleanup(engine.clear_event_callback, self.cfg)
        results = []
        def run():
            results.append(engine.run_task(str(self.task), self.cfg, breakpoints=["c"], pause_on_entry=True))
        for stop in (False, True):
            started.clear()
            worker = threading.Thread(target=run, daemon=True)
            worker.start()
            try:
                self.assertEqual(pauses.get(timeout=2), "a")
                self.assertEqual(started, [])
                self.assertTrue(engine.is_task_paused(self.cfg))
                if not stop:
                    self.assertTrue(engine.step_task(self.cfg))
                    self.assertEqual(pauses.get(timeout=2), "b")
                    self.assertEqual(started, ["a"])
                    engine.resume_task(self.cfg)
                    self.assertEqual(pauses.get(timeout=2), "c")
                    self.assertEqual(started, ["a", "b"])
                    engine.resume_task(self.cfg)
                    worker.join(2)
            finally:
                engine.request_stop(self.cfg)
                worker.join(2)
            self.assertFalse(worker.is_alive())
            self.assertFalse(engine.is_task_paused(self.cfg))
        self.assertEqual(results, [True, False])
        self.assertTrue(engine.run_task(str(self.task), self.cfg))
        self.assertTrue(pauses.empty())

    def test_debug_toolbar_end_to_end(self):
        profile = Path(self.cfg).parent / "isolated"
        config = json.loads(Path(self.cfg).read_text())
        config["taskFile"] = "self_check.json"
        save_json(profile / "config.json", config)
        script = """
import time
from unittest.mock import patch
from PySide6.QtWidgets import QApplication
from ui.main_window import MainWindow
app = QApplication([])
def wait_for(condition):
    deadline = time.monotonic() + 3
    while not condition() and time.monotonic() < deadline:
        app.processEvents()
        time.sleep(0.005)
    assert condition()
with patch.object(MainWindow, "_refresh_devices_async"):
    w = MainWindow()
    app.processEvents()
    item = w._active()
    assert item.task_file == 'self_check.json'
    w.debug_btn.click()
    wait_for(lambda: item.current_step == "prepare" and w.step_btn.isEnabled())
    w.step_btn.click()
    wait_for(lambda: item.current_step == "check" and w.step_btn.isEnabled())
    assert 'ready' in w._step_items['check'].toolTip()
    w.pause_btn.click()
    wait_for(lambda: w.debug_btn.isEnabled() and not item.bridge.is_running())
    assert item.step_statuses['done']['status'] == 'matched'
    w._force_quit = True
    w.close()
"""
        subprocess.run([sys.executable, "-c", script], check=True, timeout=15,
                       env=dict(os.environ, ASE_CONFIG_DIR=str(profile)))

    def test_shutdown_during_plugin(self):
        # Use a child interpreter so subsequent tests can still use the engine.
        save_json(self.task, dict(entry="s", steps={"s": {"action": "test.block"}}))
        script = """
import sys, threading
import autoscript_engine as engine
entered, release = threading.Event(), threading.Event()
results = []
def handle(ctx, step):
    entered.set()
    release.wait(3)
    return True
engine.register_action("test.block", handle)
worker = threading.Thread(target=lambda: results.append(engine.run_task(sys.argv[1], sys.argv[2])))
worker.start()
assert entered.wait(2)
engine.shutdown()
release.set()
worker.join(3)
assert results == [False] and not engine.is_capture_running(sys.argv[2])
"""
        subprocess.run([sys.executable, "-c", script, str(self.task), self.cfg], check=True, timeout=10)

    def test_capture_ownership(self):
        self.assertTrue(engine.run_task(str(self.task), self.cfg))
        self.assertFalse(engine.is_capture_running(self.cfg))
        engine.start_capture(self.cfg, 10)
        try:
            self.assertTrue(engine.run_task(str(self.task), self.cfg))
            self.assertTrue(engine.is_capture_running(self.cfg))
        finally:
            engine.stop_capture(self.cfg)
        self.assertFalse(engine.is_capture_running(self.cfg))
        self.assertFalse(engine.run_task(str(self.task) + ".missing", self.cfg))
        self.assertFalse(engine.is_capture_running(self.cfg))

    def test_stop_before_worker_enters_native_code(self):
        engine.prepare_task(self.cfg)
        engine.request_stop(self.cfg)
        self.assertFalse(engine.run_task(str(self.task), self.cfg, reset_stop=False))
        self.assertFalse(engine.is_capture_running(self.cfg))

    def test_task_and_preview_stop_independently(self):
        save_json(self.task, dict(entry="s", steps={"s": {"action": "noop", "delayMs": 5000}}))
        engine.start_capture(self.cfg, 15)
        worker = threading.Thread(target=engine.run_task, args=(str(self.task), self.cfg))
        worker.start()
        try:
            deadline = time.monotonic() + 2
            while not engine.is_task_running(self.cfg) and time.monotonic() < deadline:
                time.sleep(0.005)
            self.assertTrue(engine.is_task_running(self.cfg))
            engine.stop_capture(self.cfg)
            self.assertTrue(engine.is_capture_running(self.cfg))
            with self.assertRaises(RuntimeError):
                engine.run_task(str(self.task), self.cfg)
        finally:
            engine.request_stop(self.cfg)
            worker.join(timeout=2)
        self.assertFalse(worker.is_alive())
        self.assertFalse(engine.is_capture_running(self.cfg))


if __name__ == "__main__":
    unittest.main()
