"""Dialogs for instance settings, plugin manager, and task playlist / scheduling."""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import QTime, Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QSpinBox,
    QTabWidget,
    QTimeEdit,
    QVBoxLayout,
    QWidget,
)

from ui.backend import (
    discover_plugins,
    engine,
    list_registered_actions,
    list_registered_recognizers,
    reload_plugins_detailed,
    supported_backends,
)
from ui.humanization import HumanizationTab
from ui.scheduler import normalize_schedule
from ui.theme import set_button_style


class SettingsDialog(QDialog):
    """Comprehensive instance configuration dialog exposing all InstanceConfig fields."""

    def __init__(self, cfg: dict[str, Any], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("实例设置")
        self.resize(560, 520)

        layout = QVBoxLayout(self)
        tabs = QTabWidget(self)
        layout.addWidget(tabs, 1)

        # ---- Tab 1: Device & Capture ----
        device_tab = QWidget()
        dev_form = QFormLayout(device_tab)
        dev_form.setSpacing(10)

        self._auto_mode = cfg.get("controlMode", "window").lower()
        self.capture_backend = QComboBox()
        backends = ["auto"] + [b for b in supported_backends() if b != "auto"]
        cur_backend = str(cfg.get("captureBackend", "auto"))
        if cur_backend and cur_backend not in backends:
            backends.append(cur_backend)
        self.capture_backend.addItems(backends)
        self.capture_backend.setCurrentText(cur_backend or "auto")

        self.input_mode = QComboBox()
        input_modes = ["send_message", "post_message", "send_input"]
        cur_input = str(cfg.get("inputMode", "send_message"))
        if cur_input and cur_input not in input_modes:
            input_modes.append(cur_input)
        self.input_mode.addItems(input_modes)
        self.input_mode.setCurrentText(cur_input or "send_message")
        self.input_mode.setToolTip(
            "send_message / post_message: 后台消息模式（Win=Send/PostMessage, Ubuntu X11=XSendEvent，不动真实鼠标）\n"
            "send_input: 前台硬件模式（Win=SendInput, Ubuntu X11=XTest，兼容拒绝后台消息的程序）"
        )

        self.window_name = QLineEdit(str(cfg.get("windowName", "")))
        self.target_window_name = QLineEdit(str(cfg.get("targetWindowName", "")))
        self.adb_path = QLineEdit(str(cfg.get("adbPath", "adb")))
        self.device_serial = QLineEdit(str(cfg.get("deviceSerial", "")))
        self.adb_persistent_shell = QCheckBox("启用 ADB 常驻 Shell（大幅降低点击/滑动延迟）")
        self.adb_persistent_shell.setChecked(bool(cfg.get("adbPersistentShell", True)))

        dev_form.addRow("采集/控制后端", self.capture_backend)
        dev_form.addRow("窗口输入模式", self.input_mode)
        dev_form.addRow("窗口标题", self.window_name)
        dev_form.addRow("子窗口类名 (Win)", self.target_window_name)
        dev_form.addRow("ADB 路径", self.adb_path)
        dev_form.addRow("ADB 序列号", self.device_serial)
        dev_form.addRow("", self.adb_persistent_shell)
        tabs.addTab(device_tab, "设备与采集")

        # ---- Tab 2: Runtime & Vision ----
        runtime_tab = QWidget()
        rt_form = QFormLayout(runtime_tab)
        rt_form.setSpacing(10)

        self.base_width = QSpinBox()
        self.base_width.setRange(0, 7680)
        self.base_width.setValue(int(cfg.get("baseWidth", 1280)))

        self.capture_fps = QSpinBox()
        self.capture_fps.setRange(1, 120)
        self.capture_fps.setValue(int(cfg.get("captureFps", 30)))

        self.artifacts_dir = QLineEdit(str(cfg.get("artifactsDir", "artifacts")))

        self.save_failure_snapshots = QCheckBox("步骤失败时自动保存现场快照 (saveFailureSnapshots)")
        self.save_failure_snapshots.setChecked(bool(cfg.get("saveFailureSnapshots", True)))

        self.debug_shots = QCheckBox("保存调试截图到 artifacts/screenshots (debugSaveScreenshots)")
        self.debug_shots.setChecked(bool(cfg.get("debugSaveScreenshots", False)))

        rt_form.addRow("模板基准宽度 (0=不缩放)", self.base_width)
        rt_form.addRow("后台采集帧率 (FPS)", self.capture_fps)
        rt_form.addRow("产物输出目录", self.artifacts_dir)
        rt_form.addRow("", self.save_failure_snapshots)
        rt_form.addRow("", self.debug_shots)
        tabs.addTab(runtime_tab, "运行与图像")

        self.humanization = HumanizationTab(cfg)
        self.humanize_input = self.humanization.toggle

        def update_motion(backend):
            supported = backend not in ("adb", "wayland") and not (backend == "auto" and self._auto_mode == "adb")
            self.humanization.move_before_click.setEnabled(supported)

        self.capture_backend.currentTextChanged.connect(update_motion)
        update_motion(self.capture_backend.currentText())
        tabs.addTab(self.humanization, "拟人化")

        # ---- OCR ----
        ocr_tab = QWidget()
        ocr_form = QFormLayout(ocr_tab)
        ocr_form.setSpacing(10)

        ocr_cfg = cfg.get("ocr") if isinstance(cfg.get("ocr"), dict) else {}
        self._ocr_cfg = dict(ocr_cfg)
        self.ocr_backend = QComboBox()
        for label, backend in (("自动选择", "auto"), ("内置 C++ · PP-OCRv4", "native"), ("外部 TCP 服务", "tcp")):
            self.ocr_backend.addItem(label, backend)
        self.ocr_backend.setCurrentIndex(max(0, self.ocr_backend.findData(ocr_cfg.get("backend", "auto"))))
        ocr_form.addRow("识别引擎", self.ocr_backend)
        available = engine is not None and hasattr(engine, "native_ocr_available") and engine.native_ocr_available()
        self.ocr_status = QLabel("内置中文和英文模型已就绪" if available else "未找到内置模型或推理库")
        ocr_form.addRow("本地资源", self.ocr_status)
        self.ocr_timeout = QSpinBox()
        self.ocr_timeout.setRange(100, 120000)
        self.ocr_timeout.setValue(int(ocr_cfg.get("timeoutMs", 10000)))
        self.ocr_host = QLineEdit(str(ocr_cfg.get("host", "127.0.0.1")))
        self.ocr_port = QSpinBox()
        self.ocr_port.setRange(1, 65535)
        self.ocr_port.setValue(int(ocr_cfg.get("port", 8888)))
        self.ocr_executable = QLineEdit(str(ocr_cfg.get("executable", "")))
        self.ocr_executable.setPlaceholderText("留空使用默认 PaddleOCR-json 路径")
        self.ocr_config = QLineEdit(str(ocr_cfg.get("config", "config_chinese.txt")))
        self.ocr_auto_start = QCheckBox("本地未运行时自动启动 PaddleOCR 服务")
        self.ocr_auto_start.setChecked(bool(ocr_cfg.get("autoStart", True)))

        ocr_form.addRow("OCR 主机", self.ocr_host)
        ocr_form.addRow("OCR 端口", self.ocr_port)
        ocr_form.addRow("通信超时 (ms)", self.ocr_timeout)
        ocr_form.addRow("OCR 可执行文件", self.ocr_executable)
        ocr_form.addRow("OCR 配置文件", self.ocr_config)
        ocr_form.addRow("", self.ocr_auto_start)
        def update_ocr_fields():
            for field in (self.ocr_host, self.ocr_port, self.ocr_timeout, self.ocr_executable,
                          self.ocr_config, self.ocr_auto_start):
                field.setEnabled(self.ocr_backend.currentData() != "native")

        self.ocr_backend.currentIndexChanged.connect(update_ocr_fields)
        update_ocr_fields()
        tabs.addTab(ocr_tab, "OCR 识别")

        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def values(self) -> dict[str, Any]:
        backend = self.capture_backend.currentText()
        return {
            "captureBackend": backend,
            "controlMode": self._auto_mode if backend == "auto" else ("adb" if backend == "adb" else "window"),
            "inputMode": self.input_mode.currentText(),
            "windowName": self.window_name.text().strip(),
            "targetWindowName": self.target_window_name.text().strip(),
            "adbPath": self.adb_path.text().strip() or "adb",
            "deviceSerial": self.device_serial.text().strip(),
            "adbPersistentShell": self.adb_persistent_shell.isChecked(),
            "baseWidth": self.base_width.value(),
            "captureFps": self.capture_fps.value(),
            "artifactsDir": self.artifacts_dir.text().strip() or "artifacts",
            "humanizeInput": self.humanize_input.isChecked(),
            "humanization": self.humanization.values(),
            "saveFailureSnapshots": self.save_failure_snapshots.isChecked(),
            "debugSaveScreenshots": self.debug_shots.isChecked(),
            "ocr": {
                **self._ocr_cfg,
                "backend": self.ocr_backend.currentData(),
                "timeoutMs": self.ocr_timeout.value(),
                "host": self.ocr_host.text().strip() or "127.0.0.1",
                "port": self.ocr_port.value(),
                "executable": self.ocr_executable.text().strip(),
                "config": self.ocr_config.text().strip() or "config_chinese.txt",
                "autoStart": self.ocr_auto_start.isChecked(),
            },
        }


class PluginManagerDialog(QDialog):
    """Displays discovered plugins, registered C++ actions/recognizers, and supports hot reload."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("插件与扩展管理")
        self.resize(680, 500)
        self.reloaded_plugins: list[str] = []

        layout = QVBoxLayout(self)

        top_bar = QHBoxLayout()
        self.status_label = QLabel()
        top_bar.addWidget(self.status_label, 1)

        self.reload_btn = QPushButton("热重载插件 (Reload Plugins)")
        set_button_style(self.reload_btn, "primary")
        self.reload_btn.clicked.connect(self._on_reload)
        top_bar.addWidget(self.reload_btn)
        layout.addLayout(top_bar)

        # Discovered plugins group
        plug_group = QGroupBox("已发现插件 (plugins/*/plugin.py)")
        plug_layout = QVBoxLayout(plug_group)
        self.plugins_list = QListWidget()
        plug_layout.addWidget(self.plugins_list)
        layout.addWidget(plug_group, 1)

        # Actions & Recognizers split
        reg_row = QHBoxLayout()

        act_group = QGroupBox("已注册动作 (Actions)")
        act_layout = QVBoxLayout(act_group)
        self.actions_list = QListWidget()
        act_layout.addWidget(self.actions_list)
        reg_row.addWidget(act_group, 1)

        rec_group = QGroupBox("已注册识别器 (Recognizers)")
        rec_layout = QVBoxLayout(rec_group)
        self.recognizers_list = QListWidget()
        rec_layout.addWidget(self.recognizers_list)
        reg_row.addWidget(rec_group, 1)

        layout.addLayout(reg_row, 2)

        buttons = QDialogButtonBox(QDialogButtonBox.Close)
        buttons.rejected.connect(self.accept)
        buttons.accepted.connect(self.accept)
        layout.addWidget(buttons)

        self._refresh()

    def _refresh(self, status_note: str = "") -> None:
        self.plugins_list.clear()
        discovered = discover_plugins()
        if not discovered:
            self.plugins_list.addItem(QListWidgetItem("未发现 plugins/*/plugin.py"))
        else:
            for item in discovered:
                badge = "已加载" if item["loaded"] else "未加载"
                self.plugins_list.addItem(
                    QListWidgetItem(f"[{badge}] {item['name']}  ({item['module']})")
                )

        self.actions_list.clear()
        actions = list_registered_actions()
        if not actions:
            msg = "无（引擎未加载）" if engine is None else "暂无已注册动作"
            self.actions_list.addItem(QListWidgetItem(msg))
        else:
            for name in actions:
                self.actions_list.addItem(QListWidgetItem(name))

        self.recognizers_list.clear()
        recognizers = list_registered_recognizers()
        if not recognizers:
            msg = "无（引擎未加载）" if engine is None else "暂无已注册识别器"
            self.recognizers_list.addItem(QListWidgetItem(msg))
        else:
            for name in recognizers:
                self.recognizers_list.addItem(QListWidgetItem(name))

        if status_note:
            self.status_label.setText(status_note)
        elif engine is None:
            self.status_label.setText("C++ 引擎未加载，无法执行热重载。")
            self.reload_btn.setEnabled(False)
        else:
            self.status_label.setText(
                f"插件: {len(discovered)} | 动作: {len(actions)} | 识别器: {len(recognizers)}"
            )

    def _on_reload(self) -> None:
        loaded, errors = reload_plugins_detailed()
        self.reloaded_plugins = loaded
        if errors:
            note = f"重载完成: 成功 {len(loaded)} 个，错误: {'; '.join(errors)}"
        else:
            note = f"热重载成功: {', '.join(loaded) if loaded else '无插件'}"
        self._refresh(note)


class PlaylistDialog(QDialog):
    """Manage per-instance task playlist (queue + repeat count) and daily/interval schedule."""

    def __init__(
        self,
        available_tasks: list[str],
        playlist: list[str],
        repeat_count: int,
        schedule: dict[str, Any],
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("任务队列与定时调度")
        self.resize(560, 520)
        self.run_now_requested = False

        layout = QVBoxLayout(self)

        # ---- Section 1: Playlist ----
        pl_group = QGroupBox("任务队列 (按顺序执行)")
        pl_layout = QVBoxLayout(pl_group)

        add_row = QHBoxLayout()
        self.task_picker = QComboBox()
        self.task_picker.addItems(available_tasks or ["(无可用任务文件)"])
        self.add_btn = QPushButton("添加到队列")
        set_button_style(self.add_btn, "primary")
        self.add_btn.setEnabled(bool(available_tasks))
        self.add_btn.clicked.connect(self._add_selected)
        add_row.addWidget(self.task_picker, 1)
        add_row.addWidget(self.add_btn)
        pl_layout.addLayout(add_row)

        self.queue_list = QListWidget()
        for item in playlist:
            self.queue_list.addItem(QListWidgetItem(item))
        pl_layout.addWidget(self.queue_list, 1)

        ctrl_row = QHBoxLayout()
        self.up_btn = QPushButton("上移")
        self.up_btn.clicked.connect(self._move_up)
        self.down_btn = QPushButton("下移")
        self.down_btn.clicked.connect(self._move_down)
        self.remove_btn = QPushButton("移除")
        self.remove_btn.clicked.connect(self._remove_selected)
        self.clear_btn = QPushButton("清空")
        self.clear_btn.clicked.connect(self.queue_list.clear)
        ctrl_row.addWidget(self.up_btn)
        ctrl_row.addWidget(self.down_btn)
        ctrl_row.addWidget(self.remove_btn)
        ctrl_row.addWidget(self.clear_btn)
        ctrl_row.addStretch(1)

        ctrl_row.addWidget(QLabel("循环次数:"))
        self.repeat_spin = QSpinBox()
        self.repeat_spin.setRange(1, 999)
        self.repeat_spin.setValue(max(1, int(repeat_count)))
        ctrl_row.addWidget(self.repeat_spin)
        pl_layout.addLayout(ctrl_row)

        layout.addWidget(pl_group, 1)

        # ---- Section 2: Schedule ----
        sch = normalize_schedule(schedule)
        sch_group = QGroupBox("定时调度 (持久化至实例配置)")
        sch_form = QFormLayout(sch_group)

        self.sch_enabled = QCheckBox("启用定时自动触发")
        self.sch_enabled.setChecked(bool(sch["enabled"]))
        self.sch_enabled.toggled.connect(self._sync_schedule_widgets)

        self.sch_mode = QComboBox()
        self.sch_mode.addItem("每日定时 (Daily HH:MM)", "daily")
        self.sch_mode.addItem("固定间隔 (Every N 分钟)", "interval")
        idx = self.sch_mode.findData(sch["mode"])
        self.sch_mode.setCurrentIndex(idx if idx >= 0 else 0)
        self.sch_mode.currentIndexChanged.connect(self._sync_schedule_widgets)

        self.daily_time = QTimeEdit()
        self.daily_time.setDisplayFormat("HH:mm")
        parts = sch["dailyTime"].split(":")
        self.daily_time.setTime(QTime(int(parts[0]), int(parts[1])))

        self.interval_spin = QSpinBox()
        self.interval_spin.setRange(1, 1440)
        self.interval_spin.setSuffix(" 分钟")
        self.interval_spin.setValue(int(sch["intervalMinutes"]))

        self.use_playlist = QCheckBox("触发时执行上方任务队列（队列为空或未勾选则执行当前任务）")
        self.use_playlist.setChecked(bool(sch["usePlaylist"]))

        sch_form.addRow("", self.sch_enabled)
        sch_form.addRow("触发模式", self.sch_mode)
        sch_form.addRow("每日触发时间", self.daily_time)
        sch_form.addRow("间隔周期", self.interval_spin)
        sch_form.addRow("", self.use_playlist)
        layout.addWidget(sch_group)

        # ---- Bottom buttons ----
        bottom = QHBoxLayout()
        self.run_now_btn = QPushButton("保存并立即运行队列")
        set_button_style(self.run_now_btn, "success")
        self.run_now_btn.clicked.connect(self._save_and_run)
        bottom.addWidget(self.run_now_btn)
        bottom.addStretch(1)

        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        bottom.addWidget(buttons)
        layout.addLayout(bottom)

        self._sync_schedule_widgets()

    def _add_selected(self) -> None:
        name = self.task_picker.currentText().strip()
        if name and not name.startswith("("):
            self.queue_list.addItem(QListWidgetItem(name))

    def _move_up(self) -> None:
        row = self.queue_list.currentRow()
        if row > 0:
            item = self.queue_list.takeItem(row)
            self.queue_list.insertItem(row - 1, item)
            self.queue_list.setCurrentRow(row - 1)

    def _move_down(self) -> None:
        row = self.queue_list.currentRow()
        if 0 <= row < self.queue_list.count() - 1:
            item = self.queue_list.takeItem(row)
            self.queue_list.insertItem(row + 1, item)
            self.queue_list.setCurrentRow(row + 1)

    def _remove_selected(self) -> None:
        row = self.queue_list.currentRow()
        if row >= 0:
            self.queue_list.takeItem(row)

    def _sync_schedule_widgets(self) -> None:
        enabled = self.sch_enabled.isChecked()
        mode = self.sch_mode.currentData()
        self.sch_mode.setEnabled(enabled)
        self.daily_time.setEnabled(enabled and mode == "daily")
        self.interval_spin.setEnabled(enabled and mode == "interval")
        self.use_playlist.setEnabled(enabled)

    def _save_and_run(self) -> None:
        self.run_now_requested = True
        self.accept()

    def values(self) -> tuple[list[str], int, dict[str, Any]]:
        playlist = [self.queue_list.item(i).text() for i in range(self.queue_list.count())]
        repeat_count = self.repeat_spin.value()
        schedule = {
            "enabled": self.sch_enabled.isChecked(),
            "mode": str(self.sch_mode.currentData() or "daily"),
            "dailyTime": self.daily_time.time().toString("HH:mm"),
            "intervalMinutes": self.interval_spin.value(),
            "usePlaylist": self.use_playlist.isChecked(),
        }
        return playlist, repeat_count, schedule
