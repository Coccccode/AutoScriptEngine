"""Offline integration tests exercise the same C++ state machine as real workflows."""
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

from PySide6.QtCore import QByteArray, QBuffer, QIODevice
from PySide6.QtGui import QImage

from ase_sdk import Recording, Workflow, native_engine, ocr, point

native = native_engine()

ROOT = Path(__file__).resolve().parents[1]
SHOP = ROOT / "examples/shop/tasks/inspect.json"
FRAMES = ROOT / "examples/shop/recording.json"


def frame(text):
    return {"size": [120, 80], "ocr": [{"text": text, "bounds": [20, 30, 40, 10]}]}


def guarded(mode, **options):
    task = Workflow(defaults={"timeoutMs": 0})
    task.step("submit", "keyPress", key="enter", next="done", exceptions="popup")
    task.step("done", when=ocr("done"))
    task.step("popup", "click", when=ocr("close"), recovery={"mode": mode, **options})
    return task


class SdkTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name)

    @unittest.skipUnless(native.native_ocr_available(), "native assets have not been staged")
    def test_native_chinese_ocr(self):
        from ase_sdk import read_text
        demo = FRAMES.parent
        with ThreadPoolExecutor(2) as pool:
            results = list(pool.map(read_text, [demo / "enter.png", (demo / "enter.png").read_bytes()]))
        for words in results:
            self.assertEqual(words[0]["text"], "进入商店")
            self.assertGreater(words[0]["score"], 0.9)
        result = Workflow.load(demo / "read_text.json").replay(demo / "ocr_frames.json")
        self.assertTrue(result.ok, result.error)
        self.assertEqual(result.detected[0]["text"], "进入商店")
        self.assertFalse(result.inputs)

    def test_example_and_save_as(self):
        task = Workflow.load(SHOP)
        task.save(self.path / "deep" / "task.json")
        fresh = Workflow.load(task.source)
        self.assertEqual(task.build(), fresh.build())
        self.assertNotIn("pages", fresh.data)
        with patch.object(native, "run_task", side_effect=AssertionError("real device")), \
                patch.object(native, "capture_png", side_effect=AssertionError("real capture")):
            result = fresh.replay(FRAMES)
        self.assertTrue(result.ok, result.error)
        self.assertEqual(result.steps, ["open", "soldOut"])
        self.assertEqual(result.inputs, [{"frame": 1, "action": "click", "args": [350, 230]}])
        self.assertEqual(result.frames_used, 3)

    def test_save_project_across_drives(self):
        task = Workflow.load(SHOP)
        original = task.build()
        dest = self.path / "nested" / "copy.json"
        snapshot = dest.with_suffix(".project.json")
        with patch("ase_sdk.os.path.relpath", side_effect=ValueError("different drives")):
            with patch("ase_sdk._save", side_effect=OSError("write failed")), self.assertRaises(OSError):
                task.save(dest)
            self.assertFalse(snapshot.exists())
            self.assertEqual(task.source, SHOP)
            snapshot.write_bytes(b"existing project")
            with self.assertRaises(FileExistsError):
                task.save(dest)
            self.assertEqual(snapshot.read_bytes(), b"existing project")
            self.assertFalse(dest.exists())
            snapshot.unlink()
            task.save(dest)
        fresh = Workflow.load(dest)
        self.assertEqual(fresh.data["project"], "copy.project.json")
        self.assertEqual(fresh.build(), original)
        self.assertEqual(snapshot.read_bytes(), (SHOP.parents[1] / "project.json").read_bytes())
        fresh.save(self.path / "same-drive.json")
        self.assertEqual(fresh.data["project"], "nested/copy.project.json")

    def test_exact_replay_ignores_gesture_randomization(self):
        task = (Workflow().click({"type": "direct", "box": [10, 20, 30, 40], "random": True})
                .then("swipe", params={"from": [10, 20], "to": [40, 50], "durationMs": 150,
                                       "jitter": {"x": 10, "y": 10, "durationMs": 20}}))
        for _ in range(3):
            result = task.replay([frame("ready")])
            self.assertTrue(result.ok, result.error)
            self.assertEqual([i["args"] for i in result.inputs], [[20, 30], [10, 20, 40, 50, 150]])

    @unittest.skipUnless(sys.platform.startswith("linux"), "requires POSIX shell")
    def test_gestures_with_fake_adb(self):
        adb = self.path / "fake-adb"
        adb.write_text("""#!/bin/sh
case "$1" in
  get-state) echo device ;;
  exec-out) cat "$(dirname "$0")/screen.png" ;;
  shell) echo "$2" >> "$(dirname "$0")/commands" ;;
  *) exit 1 ;;
esac
""")
        adb.chmod(0o700)
        screen = QImage(100, 80, QImage.Format_RGB32)
        screen.fill(0)
        self.assertTrue(screen.save(str(self.path / "screen.png")))
        cfg = self.path / "config.json"
        settings = dict(controlMode="adb", adbPath=str(adb), adbPersistentShell=False, humanizeInput=True,
                        humanization=dict(maxOffsetPx=64, doubleGapMs=[20, 20], pauseMs=[0, 0], durationPercent=10))
        cfg.write_text(json.dumps(settings))
        task = (Workflow().then("doubleClick", recognizer=point(99, 79))
                .click(point(20, 30), preciseClick=True)
                .then("longClick", recognizer=point(10, 40), preciseClick=True, durationMs=500)
                .then("swipe", params={"from": [20, 30], "to": [80, 70], "durationMs": 200}))
        self.assertTrue(task.run(str(cfg)))
        commands = (self.path / "commands").read_text().splitlines()
        self.assertEqual(len(commands), 5)
        self.assertEqual(commands[0], commands[1])
        x, y = map(int, commands[0].split()[-2:])
        self.assertTrue(0 <= x < 100 and 0 <= y < 80)
        self.assertEqual(commands[2], "input tap 20 30")
        self.assertTrue(commands[3].startswith("input swipe 10 40 10 40 "))
        self.assertTrue(500 <= int(commands[3].split()[-1]) <= 550)
        self.assertTrue(commands[4].startswith("input swipe 20 30 80 70 "))
        self.assertTrue(180 <= int(commands[4].split()[-1]) <= 220)
        settings["humanizeInput"] = False
        cfg.write_text(json.dumps(settings))
        self.assertTrue(Workflow().click(point(99, 79)).run(str(cfg)))
        self.assertEqual((self.path / "commands").read_text().splitlines()[-1], "input tap 99 79")

    @unittest.skipUnless(native.native_ocr_available(), "requires staged ONNX Runtime")
    def test_model_trajectory_concurrent_ocr(self):
        from ase_sdk import plan_trajectory, read_text
        with ThreadPoolExecutor(6) as pool:
            image = pool.submit(read_text, FRAMES.parent / "enter.png")
            modes = ("onnx", "bezier", "mousecrack") * 20
            jobs = [pool.submit(plan_trajectory, (0, 50), (199, 50), (200, 100),
                                steps=4, settings={"trajectory": mode})
                    for mode in modes]
            for i, job in enumerate(jobs):
                result = job.result()
                self.assertEqual(result["trajectory"], modes[i])
                self.assertEqual(len(result["path"]), 5)
                self.assertEqual(result["path"][0], [0, 50])
                self.assertEqual(result["path"][-1], [199, 50])
            self.assertEqual(image.result()[0]["text"], "进入商店")
        for bad in ({"moveBeforeClick": 1}, {"trajectory": "foo"}):
            with self.assertRaises(ValueError):
                plan_trajectory((0, 0), (1, 1), (50, 50), settings=bad)

    @unittest.skipUnless(native.native_ocr_available(), "requires staged ONNX Runtime")
    def test_mousecrack_motion_plan(self):
        from ase_sdk import plan_trajectory
        settings = {"trajectory": "mousecrack", "curvePercent": 0}
        for steps in (4, 30, 240):
            result = plan_trajectory((3800, 20), (0, 20), (3840, 2160), steps=steps, settings=settings)
            self.assertEqual(result["trajectory"], "mousecrack")
            self.assertGreater(result["predictedMs"], 0)
            path, times = result["path"], result["timeFractions"]
            self.assertEqual((len(path), len(times)), (steps + 1, steps + 1))
            self.assertEqual((path[0], path[-1]), ([3800, 20], [0, 20]))
            self.assertTrue(all(0 <= x <= 3800 and y == 20 for x, y in path))
            self.assertEqual((times[0], times[-1]), (0, 1))
            self.assertTrue(all(a < b for a, b in zip(times, times[1:])))
            self.assertTrue(any(abs(t - i / steps) > 1e-6 for i, t in enumerate(times)))
        for end in ((0, 0), (1, 0)):
            result = plan_trajectory((0, 0), end, (2, 1), settings=settings)
            self.assertEqual(result["predictedMs"], 0)
            self.assertEqual(result["path"][-1], list(end))
            self.assertEqual(result["timeFractions"], [i / 30 for i in range(31)])

    @unittest.skipUnless(sys.platform.startswith("linux") and native.native_ocr_available(), "Linux runtime")
    def test_missing_corrupt_trajectory_fallback(self):
        base = Path(native.__file__).parent
        shutil.copy2(native.__file__, self.path)
        model = self.path / "third_party/cursor/model.onnx"
        model.parent.mkdir(parents=True)
        runtime = self.path / "vendor/ocr"
        runtime.mkdir(parents=True)
        check = """
import autoscript_engine as engine
data = engine.preview_humanization({"trajectory":"onnx"})
assert data["trajectory"] == "fallback", data
mdn = engine.preview_humanization({"trajectory":"mousecrack"})
assert mdn["trajectory"] == data["trajectory"] and mdn["predictedMs"] == 0
assert mdn["timeFractions"] == [i/30 for i in range(31)]
assert data["path"][0] == [6,42] and data["path"][-1] == [246,42]
assert engine.preview_humanization({"trajectory":"bezier"})["trajectory"] == "bezier"
assert engine.preview_humanization({}, False)["trajectory"] == "linear"
"""
        mdn = model.parent / "mousecrack/step.onnx"
        mdn.parent.mkdir()
        for case in ("no-runtime", "no-weights", "corrupt", "only-default", "incompatible"):
            if case == "no-weights":
                for library in (base / "vendor/ocr").glob("libonnxruntime*.so*"):
                    shutil.copy2(library, runtime)
            if case == "corrupt":
                model.write_bytes(b"invalid model")
                mdn.write_bytes(b"invalid model")
            if case == "only-default":
                shutil.copy2(base / "third_party/cursor/model.onnx", model)
                check = check.replace('"fallback"', '"onnx"')
                mdn.unlink()
            if case == "incompatible":
                shutil.copy2(model, mdn)
            result = subprocess.run([sys.executable, "-c", check], cwd=self.path, timeout=15,
                                    capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)

    def test_sdk_sequence(self):
        task = (Workflow("demo").page("home", ocr("Home")).page("shop", ocr("Shop"))
                .link("home", "shop", point(25, 35)).goto("shop").wait(ocr("Ready"))
                .click(ocr("Open")))
        result = task.replay([frame(text) for text in ("Home", "Shop", "Ready", "Open")])
        self.assertTrue(result.ok, result.error)
        self.assertEqual([x["args"] for x in result.inputs], [[25, 35], [40, 35]])
        with self.assertRaises(ValueError):
            task.step("step_1")
        with self.assertRaises(ValueError):
            Workflow().goto("unknown").build()

    def test_resume_and_retry(self):
        for mode, expected in (("resume", ["keyPress", "click"]), ("retry", ["keyPress", "click", "keyPress"])):
            result = guarded(mode).replay([frame("close"), frame("done")])
            self.assertTrue(result.ok, result.error)
            self.assertEqual([i["action"] for i in result.inputs], expected)
            self.assertIn("recovery_started", [e["type"] for e in result.events])

    def test_limit_before_repeated_input_and_redirect(self):
        task = guarded("resume")
        result = task.replay([frame("close"), frame("close")])
        self.assertFalse(result.ok)
        self.assertEqual(len(result.inputs), 2)
        self.assertIn("recovery_exhausted", [e["type"] for e in result.events])
        task.step("manual")
        task.data["steps"]["popup"]["onFailure"] = "manual"
        result = task.replay([frame("close"), frame("close")])
        self.assertTrue(result.ok)
        self.assertEqual(result.steps, ["submit", "popup", "manual"])

    def test_skip_stop_renavigate(self):
        skip = guarded("skip").step("continue")
        skip.data["steps"]["popup"]["next"] = "continue"
        self.assertEqual(skip.replay([frame("close")]).steps[-1], "continue")
        self.assertFalse(guarded("stop").replay([frame("close")]).ok)
        task = guarded("renavigate", page="shop").page("shop", ocr("shop")).page("home", ocr("home"))
        task.link("home", "shop", point(60, 50))
        result = task.replay([frame(t) for t in ("close", "home", "shop", "done")])
        self.assertTrue(result.ok, result.error)
        self.assertEqual(result.steps, ["submit", "popup", "done"])
        self.assertEqual(result.inputs[-1]["args"], [60, 50])
        self.assertFalse(task.replay([frame("close"), frame("other")]).ok)

    def test_invalid_recovery(self):
        for mode, args in (("other", {}), ("retry", {"maxAttempts": 0}),
                           ("renavigate", {"page": "missing"}), ("resume", {"delayMs": True})):
            task = guarded(mode, **args)
            self.assertFalse(task.validate()["ok"])
            self.assertFalse(native.replay_task(task.data, [frame("close")])["inputs"])

    def test_end_of_recording_timeout_isolation(self):
        result = guarded("resume").replay([frame("close")])
        self.assertFalse(result.ok)
        self.assertIn("ran out", result.error)
        result = Workflow().then("noop", delayMs=5000).replay([frame("")], timeout_ms=30)
        self.assertFalse(result.ok)
        self.assertIn("timeout", result.error)
        with ThreadPoolExecutor(3) as pool:
            results = list(pool.map(lambda x: guarded(x).replay([frame("close"), frame("done")]),
                                    ["retry", "resume", "stop"]))
        self.assertEqual([r.ok for r in results], [True, True, False])

    def test_png_and_roi(self):
        png = QByteArray()
        buffer = QBuffer(png)
        buffer.open(QIODevice.WriteOnly)
        image = QImage(120, 80, QImage.Format_RGB32)
        image.fill(0xFF336699)
        self.assertTrue(image.save(buffer, "PNG"))
        recording = Recording(self.path)
        recording.add_png(bytes(png))
        recording.add_png(bytes(png), words=frame("Open")["ocr"])
        task = Workflow().wait({"type": "pixel", "points": [{"x": 5, "y": 2, "rgb": [51, 102, 153]}]})
        task.click(ocr("Open", roi={"x": 15, "y": 20, "w": 60, "h": 30}))
        result = task.replay(recording.path)
        self.assertTrue(result.ok, result.error)
        self.assertEqual(result.inputs[0]["args"], [40, 35])
        with self.assertRaises(FileExistsError):
            Recording(self.path)

    def test_no_plugins_or_writes(self):
        code = """
from ase_sdk import Workflow, native_engine
engine = native_engine()
called = []
engine.register_action('mock.callback', lambda ctx, step: called.append(1))
try:
    assert not Workflow().then('mock.callback').replay([{'size':[30,30]}]).ok
    assert not called
finally:
    engine.shutdown()
"""
        subprocess.run([sys.executable, "-c", code], cwd=ROOT, check=True, timeout=15)
        output = self.path / "should_not_exist.png"
        task = Workflow().then("screenshot", path=str(output))
        self.assertFalse(task.replay([frame("x")]).ok)
        self.assertFalse(output.exists())
        result = Workflow().then("inputText", text="private").replay([frame("x")])
        self.assertTrue(result.ok)
        self.assertNotIn("private", json.dumps(result.inputs))
