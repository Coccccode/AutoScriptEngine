"""Cross-platform (Windows + Ubuntu) PySide6 main window for AutoScriptEngine."""

from __future__ import annotations

import platform
import sys
import threading
from datetime import datetime
from pathlib import Path
from typing import Any

from PySide6.QtCore import QObject, QTimer, Qt, Signal
from PySide6.QtGui import QAction, QImage, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSpinBox,
    QSplitter,
    QStatusBar,
    QTabBar,
    QVBoxLayout,
    QWidget,
)

from ui.backend import (
    TASKS_DIR,
    TaskBridge,
    adb_screenshot_png,
    engine,
    list_adb_devices,
    list_window_devices,
    load_json,
    load_plugins,
    supported_backends,
)
from ui.instance_state import InstanceState


class UiSignals(QObject):
    log_received = Signal(str, str)  # instance_name, message
    preview_ready = Signal(str, object, object)  # instance_name, bytes|None, error|None
    devices_refreshed = Signal(list)  # list[dict]
    task_exited = Signal(str, bool)  # instance_name, success


class SettingsDialog(QDialog):
    def __init__(self, cfg: dict[str, Any], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("实例设置")
        self.resize(520, 400)

        layout = QVBoxLayout(self)
        form = QFormLayout()
        layout.addLayout(form)

        self.capture_backend = QComboBox()
        backends = ["auto"] + [b for b in supported_backends() if b != "auto"]
        self.capture_backend.addItems(backends)
        cur_backend = str(cfg.get("captureBackend", "auto"))
        if cur_backend in backends:
            self.capture_backend.setCurrentText(cur_backend)

        self.window_name = QLineEdit(str(cfg.get("windowName", "")))
        self.target_window_name = QLineEdit(str(cfg.get("targetWindowName", "")))
        self.adb_path = QLineEdit(str(cfg.get("adbPath", "adb")))
        self.device_serial = QLineEdit(str(cfg.get("deviceSerial", "")))

        ocr_cfg = cfg.get("ocr") if isinstance(cfg.get("ocr"), dict) else {}
        self.ocr_host = QLineEdit(str(ocr_cfg.get("host", "127.0.0.1")))
        self.ocr_port = QSpinBox()
        self.ocr_port.setRange(1, 65535)
        self.ocr_port.setValue(int(ocr_cfg.get("port", 8888)))
        self.ocr_config = QLineEdit(str(ocr_cfg.get("config", "config_chinese.txt")))
        self.ocr_auto_start = QCheckBox("本地未运行时自动启动 PaddleOCR")
        self.ocr_auto_start.setChecked(bool(ocr_cfg.get("autoStart", True)))

        self.base_width = QSpinBox()
        self.base_width.setRange(0, 7680)
        self.base_width.setValue(int(cfg.get("baseWidth", 1280)))
        self.debug_shots = QCheckBox("保存调试截图到 artifacts/screenshots")
        self.debug_shots.setChecked(bool(cfg.get("debugSaveScreenshots", False)))

        form.addRow("采集/控制后端", self.capture_backend)
        form.addRow("窗口标题", self.window_name)
        form.addRow("子窗口类名 (Win)", self.target_window_name)
        form.addRow("ADB 路径", self.adb_path)
        form.addRow("ADB 序列号", self.device_serial)
        form.addRow("OCR 主机", self.ocr_host)
        form.addRow("OCR 端口", self.ocr_port)
        form.addRow("OCR 配置", self.ocr_config)
        form.addRow("", self.ocr_auto_start)
        form.addRow("模板基准宽度 (0禁用缩放)", self.base_width)
        form.addRow("", self.debug_shots)

        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def values(self) -> dict[str, Any]:
        backend = self.capture_backend.currentText()
        return {
            "captureBackend": backend,
            "controlMode": "adb" if backend == "adb" else "window",
            "windowName": self.window_name.text().strip(),
            "targetWindowName": self.target_window_name.text().strip(),
            "adbPath": self.adb_path.text().strip() or "adb",
            "deviceSerial": self.device_serial.text().strip(),
            "baseWidth": self.base_width.value(),
            "debugSaveScreenshots": self.debug_shots.isChecked(),
            "ocr": {
                "host": self.ocr_host.text().strip() or "127.0.0.1",
                "port": self.ocr_port.value(),
                "executable": "",
                "config": self.ocr_config.text().strip() or "config_chinese.txt",
                "autoStart": self.ocr_auto_start.isChecked(),
            },
        }


class MainWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        os_tag = platform.system()
        self.setWindowTitle(f"AutoScriptEngine ({os_tag})")
        self.resize(1440, 900)

        self.signals = UiSignals(self)
        self.signals.log_received.connect(self._on_log_received)
        self.signals.preview_ready.connect(self._on_preview_ready)
        self.signals.devices_refreshed.connect(self._on_devices_refreshed)
        self.signals.task_exited.connect(self._on_task_exited)

        self.instances: dict[str, InstanceState] = {}
        self.active_instance_name = "实例1"
        self.available_devices: list[dict[str, Any]] = []
        self._scanning_devices = False

        self._build_ui()
        loaded_plugins = load_plugins()
        self._create_instance(self.active_instance_name, InstanceState.config_path_for(1))
        self.instance_tabs.addTab(self.active_instance_name)
        self.instance_tabs.setCurrentIndex(0)

        self.runtime_timer = QTimer(self)
        self.runtime_timer.timeout.connect(self._update_runtime)
        self.runtime_timer.start(500)

        if engine is None:
            self._append_log("提示: 未检测到 C++ 扩展 autoscript_engine，仅支持 ADB 预览；请先用 CMake 编译扩展。")
        else:
            self._append_log(f"引擎已加载，可用后端: {', '.join(supported_backends())}")
        if loaded_plugins:
            self._append_log(f"已加载插件: {', '.join(loaded_plugins)}")

        QTimer.singleShot(0, self._finish_startup)

    def _build_ui(self) -> None:
        central = QWidget(self)
        self.setCentralWidget(central)
        root = QVBoxLayout(central)
        root.setContentsMargins(12, 12, 12, 12)
        root.setSpacing(10)

        header = QHBoxLayout()
        title = QLabel("AutoScriptEngine")
        title.setStyleSheet("font-size: 22px; font-weight: 700;")
        header.addWidget(title)
        header.addStretch(1)

        self.settings_btn = QPushButton("实例设置")
        self.settings_btn.clicked.connect(self._open_settings)
        header.addWidget(self.settings_btn)

        self.add_instance_btn = QPushButton("新增实例")
        self.add_instance_btn.clicked.connect(self._add_instance)
        header.addWidget(self.add_instance_btn)
        root.addLayout(header)

        self.instance_tabs = QTabBar()
        self.instance_tabs.setExpanding(False)
        self.instance_tabs.currentChanged.connect(self._on_instance_tab_changed)
        root.addWidget(self.instance_tabs)

        body = QSplitter(Qt.Horizontal)
        body.setChildrenCollapsible(False)
        root.addWidget(body, 1)

        left = QWidget()
        left_layout = QVBoxLayout(left)
        left_layout.setContentsMargins(0, 0, 0, 0)
        left_layout.setSpacing(10)
        body.addWidget(left)

        right = QSplitter(Qt.Vertical)
        right.setChildrenCollapsible(False)
        body.addWidget(right)
        body.setStretchFactor(0, 0)
        body.setStretchFactor(1, 1)
        body.setSizes([420, 980])

        # Device panel
        self.device_group = QGroupBox("设备控制 (窗口 / ADB)")
        dg = QGridLayout(self.device_group)
        self.device_status = QLabel("离线")
        self.device_name = QLabel("未选择设备")
        self.device_candidate = QComboBox()
        self.device_candidate.currentTextChanged.connect(self._remember_candidate)
        self.refresh_devices_btn = QPushButton("刷新设备")
        self.refresh_devices_btn.clicked.connect(self._refresh_devices_async)
        self.toggle_device_btn = QPushButton("连接设备")
        self.toggle_device_btn.clicked.connect(self._toggle_device)
        dg.addWidget(self.device_status, 0, 0)
        dg.addWidget(self.device_name, 1, 0, 1, 2)
        dg.addWidget(self.device_candidate, 2, 0, 1, 2)
        dg.addWidget(self.refresh_devices_btn, 3, 0)
        dg.addWidget(self.toggle_device_btn, 3, 1)
        left_layout.addWidget(self.device_group)

        # Task control panel
        self.task_group = QGroupBox("任务与运行")
        tg = QFormLayout(self.task_group)
        self.task_combo = QComboBox()
        self.task_combo.currentTextChanged.connect(self._on_task_selected)
        self.start_btn = QPushButton("启动执行")
        self.start_btn.clicked.connect(self._start_task)
        self.stop_btn = QPushButton("停止执行")
        self.stop_btn.clicked.connect(self._stop_task)
        run_bar = QHBoxLayout()
        run_bar.addWidget(self.start_btn)
        run_bar.addWidget(self.stop_btn)
        tg.addRow("任务文件", self.task_combo)
        tg.addRow(run_bar)
        left_layout.addWidget(self.task_group)

        # Steps overview panel
        self.task_steps_group = QGroupBox("任务步骤")
        steps_layout = QVBoxLayout(self.task_steps_group)
        self.task_steps = QListWidget()
        steps_layout.addWidget(self.task_steps)
        left_layout.addWidget(self.task_steps_group, 1)

        # Preview panel
        self.preview_group = QGroupBox("实时预览")
        pg = QVBoxLayout(self.preview_group)
        self.preview_label = QLabel("预览区域")
        self.preview_label.setAlignment(Qt.AlignCenter)
        self.preview_label.setMinimumHeight(360)
        self.preview_label.setStyleSheet("background:#0b0f18; color:#667085; border:1px solid #252b3a;")
        pg.addWidget(self.preview_label, 1)
        preview_bar = QHBoxLayout()
        self.preview_once_btn = QPushButton("刷新截图")
        self.preview_once_btn.clicked.connect(lambda: self._preview_once())
        self.preview_toggle_btn = QPushButton("开启预览")
        self.preview_toggle_btn.clicked.connect(self._toggle_preview)
        preview_bar.addWidget(self.preview_once_btn)
        preview_bar.addWidget(self.preview_toggle_btn)
        pg.addLayout(preview_bar)
        right.addWidget(self.preview_group)

        # Bounded log panel
        self.log_group = QGroupBox("日志")
        lg = QVBoxLayout(self.log_group)
        self.log_text = QPlainTextEdit()
        self.log_text.setReadOnly(True)
        self.log_text.setMaximumBlockCount(2000)
        lg.addWidget(self.log_text)
        right.addWidget(self.log_group)
        right.setStretchFactor(0, 3)
        right.setStretchFactor(1, 2)
        right.setSizes([520, 300])

        self.status_bar = QStatusBar()
        self.setStatusBar(self.status_bar)
        self.runtime_label = QLabel("00:00:00")
        self.status_bar.addPermanentWidget(self.runtime_label)

        save_action = QAction("保存配置", self)
        save_action.triggered.connect(self._save_active_config)
        self.menuBar().addAction(save_action)

        settings_action = QAction("设置", self)
        settings_action.triggered.connect(self._open_settings)
        self.menuBar().addAction(settings_action)

    def _create_instance(self, name: str, config_path: Path) -> InstanceState:
        bridge = TaskBridge(
            config_path=config_path,
            on_log=lambda msg, n=name: self.signals.log_received.emit(n, msg),
            on_exit=lambda ok, n=name: self.signals.task_exited.emit(n, ok),
        )
        state = InstanceState(name=name, config_path=config_path, bridge=bridge)
        state.load_config()
        self.instances[name] = state
        return state

    def _finish_startup(self) -> None:
        self._refresh_tasks()
        self._refresh_devices_async()
        self._sync_instance_ui()

    def _add_instance(self) -> None:
        index = len(self.instances) + 1
        while f"实例{index}" in self.instances:
            index += 1
        name = f"实例{index}"
        self._create_instance(name, InstanceState.config_path_for(index))
        self.instance_tabs.addTab(name)
        self.instance_tabs.setCurrentIndex(self.instance_tabs.count() - 1)

    def _active(self) -> InstanceState:
        return self.instances[self.active_instance_name]

    @staticmethod
    def _device_label(dev: dict[str, Any]) -> str:
        if dev.get("type") == "adb" or dev.get("serial"):
            return f"[ADB] {dev.get('serial', '')}"
        title = dev.get("title") or "未命名窗口"
        handle = int(dev.get("hwnd") or dev.get("window_id") or 0)
        cls = dev.get("class") or ""
        return f"[Window] {title} ({cls}) #{handle}"

    def _on_instance_tab_changed(self, index: int) -> None:
        if index < 0:
            return
        name = self.instance_tabs.tabText(index)
        if name not in self.instances:
            return
        self._active().save_config()
        self.active_instance_name = name
        self._sync_instance_ui()

    def _sync_instance_ui(self) -> None:
        item = self._active()
        self._sync_device_menu()
        self._sync_device_labels()
        self._sync_preview_button()
        self._sync_task_ui()
        if item.preview_image:
            self._set_preview_bytes(item.preview_image)
        else:
            self.preview_label.setText(f"预览 {item.name}")
            self.preview_label.setPixmap(QPixmap())

    def _sync_device_menu(self) -> None:
        item = self._active()
        values = [self._device_label(d) for d in self.available_devices] or ["未检测到可用窗口或 ADB 设备"]
        self.device_candidate.blockSignals(True)
        self.device_candidate.clear()
        self.device_candidate.addItems(values)
        if item.selected_candidate in values:
            self.device_candidate.setCurrentText(item.selected_candidate)
        else:
            self.device_candidate.setCurrentIndex(0)
            item.selected_candidate = values[0]
        self.device_candidate.blockSignals(False)

    def _sync_device_labels(self) -> None:
        item = self._active()
        if item.device is not None:
            self.device_status.setText("已连接")
            self.device_name.setText(f"{item.name}: {self._device_label(item.device)}")
            self.toggle_device_btn.setText("断开设备")
        else:
            self.device_status.setText("离线")
            self.device_name.setText(f"{item.name}: 未选择设备")
            self.toggle_device_btn.setText("连接设备")

    def _sync_preview_button(self) -> None:
        self.preview_toggle_btn.setText("停止预览" if self._active().preview_running else "开启预览")

    def _sync_task_ui(self) -> None:
        item = self._active()
        if item.task_file and self.task_combo.findText(item.task_file) >= 0:
            self.task_combo.blockSignals(True)
            self.task_combo.setCurrentText(item.task_file)
            self.task_combo.blockSignals(False)
        self._render_task_steps()

    def _render_task_steps(self) -> None:
        item = self._active()
        data = item.task_data
        self.task_steps.clear()
        if not isinstance(data, dict):
            return
        desc = data.get("description")
        if desc:
            self.task_steps.addItem(QListWidgetItem(f"说明: {desc}"))
        entry = data.get("entry")
        if entry:
            self.task_steps.addItem(QListWidgetItem(f"入口: {entry}"))
        steps = data.get("steps")
        if isinstance(steps, dict):
            for step_id, step in steps.items():
                if not isinstance(step, dict):
                    continue
                action = step.get("action", "noop")
                rec = step.get("recognizer") if isinstance(step.get("recognizer"), dict) else {}
                detail = ""
                if rec.get("text"):
                    detail = f" -> OCR:{rec['text']}"
                elif rec.get("template"):
                    detail = f" -> {Path(str(rec['template'])).name}"
                self.task_steps.addItem(QListWidgetItem(f"{step_id} [{action}]{detail}"))

    def _remember_candidate(self, text: str) -> None:
        self._active().selected_candidate = text

    def _selected_device(self) -> dict[str, Any] | None:
        selected = self.device_candidate.currentText()
        for dev in self.available_devices:
            if self._device_label(dev) == selected:
                return dev
        return None

    def _refresh_devices_async(self) -> None:
        if self._scanning_devices:
            return
        self._scanning_devices = True
        self.refresh_devices_btn.setEnabled(False)
        adb_path = str(self._active().config.get("adbPath", "adb"))
        child_cls = str(self._active().config.get("targetWindowName", ""))

        def worker() -> None:
            devices: list[dict[str, Any]] = []
            devices.extend(list_window_devices(child_cls))
            devices.extend(list_adb_devices(adb_path))
            self.signals.devices_refreshed.emit(devices)

        threading.Thread(target=worker, daemon=True).start()

    def _on_devices_refreshed(self, devices: list[dict[str, Any]]) -> None:
        self._scanning_devices = False
        self.refresh_devices_btn.setEnabled(True)
        self.available_devices = devices
        self._sync_device_menu()

    def _toggle_device(self) -> None:
        item = self._active()
        if item.device is not None:
            item.device = None
            item.save_config()
            self._sync_device_labels()
            return

        dev = self._selected_device()
        if not dev:
            QMessageBox.warning(self, "未选择设备", "未找到可连接的窗口或 ADB 设备，请先刷新或检查设置。")
            return

        item.device = dev
        if dev.get("type") == "adb" or dev.get("serial"):
            item.config["controlMode"] = "adb"
            item.config["captureBackend"] = "adb"
            item.config["deviceSerial"] = dev.get("serial", "")
        else:
            item.config["controlMode"] = "window"
            item.config["captureBackend"] = "auto"
            item.config["windowName"] = dev.get("title", "")
            if dev.get("target_class"):
                item.config["targetWindowName"] = dev["target_class"]
        item.save_config()
        self._sync_device_labels()
        self._append_log(f"{item.name} 已连接: {self._device_label(dev)}")

    def _save_active_config(self) -> None:
        self._active().save_config()
        self._append_log(f"{self.active_instance_name} 配置已保存")

    def _open_settings(self) -> None:
        item = self._active()
        dlg = SettingsDialog(item.config, self)
        if dlg.exec() != QDialog.Accepted:
            return
        item.config.update(dlg.values())
        item.save_config()
        self._sync_device_labels()
        self._append_log(f"{item.name} 设置已更新")

    def _refresh_tasks(self) -> None:
        files = sorted(p.name for p in TASKS_DIR.glob("*.json"))
        self.task_combo.blockSignals(True)
        self.task_combo.clear()
        self.task_combo.addItems(files)
        selected = self._active().task_file
        if selected in files:
            self.task_combo.setCurrentText(selected)
        elif files:
            self.task_combo.setCurrentIndex(0)
        self.task_combo.blockSignals(False)
        if self.task_combo.currentText():
            self._on_task_selected(self.task_combo.currentText())

    def _on_task_selected(self, filename: str) -> None:
        if not filename:
            return
        item = self._active()
        item.task_file = filename
        data = load_json(TASKS_DIR / filename, {})
        item.task_data = data if isinstance(data, dict) else {}
        item.save_config()
        self._render_task_steps()

    def _capture_preview_bytes(self, item: InstanceState) -> bytes | None:
        cfg_path = str(item.config_path)
        if engine is not None:
            data = engine.latest_png(cfg_path, 1280, 720, 3000)
            if data:
                return bytes(data)
            data = engine.capture_png(cfg_path, 1280, 720)
            return bytes(data) if data else None
        if item.config.get("controlMode") == "adb" or item.config.get("captureBackend") == "adb":
            return adb_screenshot_png(
                str(item.config.get("adbPath", "adb")),
                str(item.config.get("deviceSerial", "")),
            )
        return None

    def _toggle_preview(self) -> None:
        item = self._active()
        if item.preview_running:
            item.preview_running = False
            if engine is not None and not item.bridge.is_running():
                engine.stop_capture(str(item.config_path))
            self._sync_preview_button()
            return

        item.save_config()
        if engine is not None:
            engine.start_capture(str(item.config_path), int(item.config.get("captureFps", 30)))
        item.preview_running = True
        self._sync_preview_button()
        self._schedule_preview_tick(item.name)

    def _schedule_preview_tick(self, instance_name: str) -> None:
        item = self.instances.get(instance_name)
        if not item or not item.preview_running:
            return
        self._preview_once(instance_name)
        QTimer.singleShot(500, lambda n=instance_name: self._schedule_preview_tick(n))

    def _preview_once(self, instance_name: str | None = None) -> None:
        name = instance_name or self.active_instance_name
        item = self.instances.get(name)
        if not item or item.preview_busy:
            return
        item.preview_busy = True

        def worker() -> None:
            data = None
            err = None
            try:
                with item.capture_lock:
                    data = self._capture_preview_bytes(item)
            except Exception as exc:
                err = exc
            self.signals.preview_ready.emit(name, data, err)

        threading.Thread(target=worker, daemon=True).start()

    def _on_preview_ready(self, name: str, data: object, error: object) -> None:
        item = self.instances.get(name)
        if not item:
            return
        item.preview_busy = False
        if error is None and isinstance(data, (bytes, bytearray)) and data:
            item.preview_image = bytes(data)
            if name == self.active_instance_name:
                self._set_preview_bytes(item.preview_image)
        elif name == self.active_instance_name:
            self.preview_label.setText(f"预览失败: {error}" if error else "截图失败")
            self.preview_label.setPixmap(QPixmap())

    def _set_preview_bytes(self, data: bytes) -> None:
        img = QImage.fromData(data)
        if img.isNull():
            self.preview_label.setText("截图解码失败")
            self.preview_label.setPixmap(QPixmap())
            return
        pixmap = QPixmap.fromImage(img)
        scaled = pixmap.scaled(self.preview_label.size(), Qt.KeepAspectRatio, Qt.SmoothTransformation)
        self.preview_label.setPixmap(scaled)
        self.preview_label.setText("")

    def _start_task(self) -> None:
        item = self._active()
        if not item.task_file:
            QMessageBox.warning(self, "未选择任务", "请先选择一个任务 JSON 文件。")
            return
        item.save_config()
        try:
            item.started_at = datetime.now()
            item.bridge.start(TASKS_DIR / item.task_file)
            self._append_log(f"[{item.name}] 启动任务: {item.task_file}")
        except Exception as exc:
            item.started_at = None
            QMessageBox.critical(self, "启动失败", str(exc))

    def _stop_task(self) -> None:
        self._active().bridge.stop()

    def _on_task_exited(self, instance_name: str, ok: bool) -> None:
        item = self.instances.get(instance_name)
        if item:
            item.started_at = None
        status = "完成" if ok else "已停止/失败"
        self._append_log(f"[{instance_name}] 任务结束 ({status})")

    def _on_log_received(self, instance_name: str, msg: str) -> None:
        self._append_log(f"[{instance_name}] {msg}")

    def _append_log(self, text: str) -> None:
        ts = datetime.now().strftime("%H:%M:%S")
        self.log_text.appendPlainText(f"[{ts}] {text}")

    def _update_runtime(self) -> None:
        started = self._active().started_at
        if started is None:
            self.runtime_label.setText("00:00:00")
            return
        total = int((datetime.now() - started).total_seconds())
        h, rem = divmod(total, 3600)
        m, s = divmod(rem, 60)
        self.runtime_label.setText(f"{h:02d}:{m:02d}:{s:02d}")

    def closeEvent(self, event: Any) -> None:
        for item in self.instances.values():
            item.preview_running = False
            if item.bridge.is_running():
                item.bridge.stop()
        if engine is not None:
            engine.shutdown()
        super().closeEvent(event)


def main() -> None:
    app = QApplication(sys.argv)
    app.setApplicationName("AutoScriptEngine")
    win = MainWindow()
    win.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
