"""Cross-platform (Windows + Ubuntu) PySide6 main window for AutoScriptEngine."""

from __future__ import annotations

import json
import platform
import re
import sys
import threading
from collections import deque
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from PySide6.QtCore import QObject, QPoint, QTimer, Qt, Signal
from PySide6.QtGui import (
    QAction,
    QBrush,
    QColor,
    QIcon,
    QPainter,
    QPixmap,
    QTextCharFormat,
    QTextCursor,
)
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSplitter,
    QStatusBar,
    QStyle,
    QSystemTrayIcon,
    QTabBar,
    QVBoxLayout,
    QWidget,
)

from ui.backend import (
    RESOURCE_IMAGES_DIR,
    TASKS_DIR,
    TaskBridge,
    adb_screenshot_png,
    engine,
    list_adb_devices,
    list_window_devices,
    load_json,
    load_plugins,
    supported_backends,
    test_step,
    validate_task,
)
from ui.dialogs import PlaylistDialog, PluginManagerDialog, SettingsDialog
from ui.instance_state import InstanceState
from ui.preview_canvas import PreviewCanvas
from ui.scheduler import ScheduleManager, TaskPlaylistRunner
from ui.theme import apply_theme, get_palette, set_badge_style, set_button_style
from ui.workflow_editor import WorkflowEditorDialog

_LOG_LEVEL_RE = re.compile(r"^\s*\[(DEBUG|INFO|WARN|WARNING|ERROR)\]\s*", re.IGNORECASE)
MAX_LOG_ENTRIES = 3000


@dataclass
class LogEntry:
    timestamp: str
    instance: str
    level: str  # DEBUG | INFO | WARN | ERROR
    message: str


class UiSignals(QObject):
    log_received = Signal(str, str)  # instance_name, message
    preview_ready = Signal(str, object, object)  # instance_name, bytes|None, error|None
    devices_refreshed = Signal(list)  # list[dict]
    task_exited = Signal(str, bool)  # instance_name, success
    step_event_received = Signal(str, dict)  # instance_name, event_dict
    test_step_finished = Signal(str, str, dict)  # instance_name, step_id, result_dict


def _make_dot_icon(color_hex: str, size: int = 10) -> QIcon:
    pix = QPixmap(size, size)
    pix.fill(Qt.transparent)
    painter = QPainter(pix)
    painter.setRenderHint(QPainter.Antialiasing, True)
    painter.setPen(Qt.NoPen)
    painter.setBrush(QColor(color_hex))
    painter.drawEllipse(1, 1, size - 2, size - 2)
    painter.end()
    return QIcon(pix)


def _make_app_icon() -> QIcon:
    pix = QPixmap(64, 64)
    pix.fill(Qt.transparent)
    painter = QPainter(pix)
    painter.setRenderHint(QPainter.Antialiasing, True)
    painter.setPen(Qt.NoPen)
    painter.setBrush(QColor("#2563eb"))
    painter.drawRoundedRect(4, 4, 56, 56, 14, 14)
    painter.setPen(QColor("#ffffff"))
    font = painter.font()
    font.setPointSize(24)
    font.setBold(True)
    painter.setFont(font)
    painter.drawText(pix.rect(), Qt.AlignCenter, "A")
    painter.end()
    return QIcon(pix)


def _parse_log_level(text: str) -> tuple[str, str]:
    m = _LOG_LEVEL_RE.match(text)
    if not m:
        return "INFO", text
    raw = m.group(1).upper()
    level = "WARN" if raw == "WARNING" else raw
    return level, text[m.end() :]


class MainWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        os_tag = platform.system()
        self.setWindowTitle(f"AutoScriptEngine ({os_tag})")
        self.resize(1500, 940)

        self._theme_name = "dark"
        self._force_quit = False
        self._minimize_to_tray = False
        self._closing = False

        self.signals = UiSignals(self)
        self.signals.log_received.connect(self._on_log_received)
        self.signals.preview_ready.connect(self._on_preview_ready)
        self.signals.devices_refreshed.connect(self._on_devices_refreshed)
        self.signals.task_exited.connect(self._on_task_exited)
        self.signals.step_event_received.connect(self._on_step_event)
        self.signals.test_step_finished.connect(self._on_test_step_finished)

        self.instances: dict[str, InstanceState] = {}
        self.active_instance_name: str = ""
        self.available_devices: list[dict[str, Any]] = []
        self._scanning_devices = False
        self._step_items: dict[str, QListWidgetItem] = {}
        self._log_entries: deque[LogEntry] = deque(maxlen=MAX_LOG_ENTRIES)
        self._last_validation: tuple[bool, list[str], list[str]] = (True, [], [])

        self.playlist_runner = TaskPlaylistRunner(self)
        self.playlist_runner.log_message.connect(self._on_log_received)
        self.playlist_runner.task_advanced.connect(self._on_playlist_advanced)
        self.playlist_runner.finished.connect(self._on_playlist_finished)

        self.schedule_manager = ScheduleManager(parent=self)
        self.schedule_manager.log_message.connect(self._on_log_received)
        self.schedule_manager.trigger_due.connect(self._on_schedule_triggered)

        app_icon = _make_app_icon()
        self.setWindowIcon(app_icon)

        self._build_ui()
        self._setup_tray(app_icon)
        self._apply_current_theme()

        loaded_plugins = load_plugins()

        # Auto-discover ALL existing configs/config.json and configs/config_instance_*.json
        discovered = InstanceState.discover_all()
        self.instance_tabs.blockSignals(True)
        for name, cfg_path in discovered:
            state = self._create_instance(name, cfg_path)
            self.instance_tabs.addTab(state.name)
            self.schedule_manager.set_schedule(state.name, state.schedule)
        self.active_instance_name = discovered[0][0]
        self.instance_tabs.setCurrentIndex(0)
        self.instance_tabs.blockSignals(False)
        self._rebuild_pill_bar()

        self.runtime_timer = QTimer(self)
        self.runtime_timer.timeout.connect(self._update_runtime)
        self.runtime_timer.start(500)
        self.schedule_manager.start()

        if engine is None:
            self._append_log(
                "[WARN] 未检测到 C++ 扩展 autoscript_engine，仅支持 ADB 预览；请先用 CMake 编译扩展。"
            )
        else:
            self._append_log(f"[INFO] 引擎已加载，可用后端: {', '.join(supported_backends())}")
        if loaded_plugins:
            self._append_log(f"[INFO] 已加载插件: {', '.join(loaded_plugins)}")
        if len(discovered) > 1:
            self._append_log(f"[INFO] 已自动加载 {len(discovered)} 个实例配置")

        QTimer.singleShot(0, self._finish_startup)

    # =========================================================================
    # UI construction
    # =========================================================================

    def _build_ui(self) -> None:
        central = QWidget(self)
        self.setCentralWidget(central)
        root = QVBoxLayout(central)
        root.setContentsMargins(12, 10, 12, 10)
        root.setSpacing(8)

        # ---- Top bar ----
        header = QHBoxLayout()
        header.setSpacing(8)

        title = QLabel("AutoScriptEngine")
        title.setObjectName("appTitle")
        header.addWidget(title)

        # Multi-instance summary pill bar
        self.pill_scroll = QScrollArea()
        self.pill_scroll.setWidgetResizable(True)
        self.pill_scroll.setFrameShape(QScrollArea.NoFrame)
        self.pill_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.pill_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.pill_scroll.setFixedHeight(34)
        self.pill_container = QWidget()
        self.pill_layout = QHBoxLayout(self.pill_container)
        self.pill_layout.setContentsMargins(4, 2, 4, 2)
        self.pill_layout.setSpacing(6)
        self.pill_layout.addStretch(1)
        self.pill_scroll.setWidget(self.pill_container)
        header.addWidget(self.pill_scroll, 1)

        self.theme_btn = QPushButton("亮色主题")
        self.theme_btn.clicked.connect(self._toggle_theme)
        header.addWidget(self.theme_btn)

        self.plugins_btn = QPushButton("插件管理")
        self.plugins_btn.clicked.connect(self._open_plugins)
        header.addWidget(self.plugins_btn)

        self.editor_btn = QPushButton("流程编辑器")
        set_button_style(self.editor_btn, "success")
        self.editor_btn.clicked.connect(self._open_workflow_editor)
        header.addWidget(self.editor_btn)

        self.playlist_btn = QPushButton("队列 / 定时")
        self.playlist_btn.clicked.connect(self._open_playlist)
        header.addWidget(self.playlist_btn)

        self.settings_btn = QPushButton("实例设置")
        self.settings_btn.clicked.connect(self._open_settings)
        header.addWidget(self.settings_btn)

        self.add_instance_btn = QPushButton("+ 新增实例")
        set_button_style(self.add_instance_btn, "primary")
        self.add_instance_btn.clicked.connect(self._add_instance)
        header.addWidget(self.add_instance_btn)
        root.addLayout(header)

        # ---- Instance tab bar (closable + right-click context menu) ----
        self.instance_tabs = QTabBar()
        self.instance_tabs.setExpanding(False)
        self.instance_tabs.setTabsClosable(True)
        self.instance_tabs.setMovable(False)
        self.instance_tabs.setContextMenuPolicy(Qt.CustomContextMenu)
        self.instance_tabs.currentChanged.connect(self._on_instance_tab_changed)
        self.instance_tabs.tabCloseRequested.connect(self._on_tab_close_requested)
        self.instance_tabs.customContextMenuRequested.connect(self._on_tab_context_menu)
        root.addWidget(self.instance_tabs)

        # ---- Main body splitter ----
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
        body.setSizes([450, 1020])

        # ---- Left: Device panel ----
        self.device_group = QGroupBox("设备控制 (窗口 / ADB)")
        dg = QGridLayout(self.device_group)
        dg.setSpacing(8)
        self.device_status = QLabel("离线")
        set_badge_style(self.device_status, "muted")
        self.device_name = QLabel("未选择设备")
        self.device_name.setWordWrap(True)
        self.device_candidate = QComboBox()
        self.device_candidate.currentTextChanged.connect(self._remember_candidate)
        self.refresh_devices_btn = QPushButton("刷新设备")
        self.refresh_devices_btn.clicked.connect(self._refresh_devices_async)
        self.toggle_device_btn = QPushButton("连接设备")
        set_button_style(self.toggle_device_btn, "primary")
        self.toggle_device_btn.clicked.connect(self._toggle_device)
        dg.addWidget(self.device_status, 0, 0, Qt.AlignLeft)
        dg.addWidget(self.device_name, 1, 0, 1, 2)
        dg.addWidget(self.device_candidate, 2, 0, 1, 2)
        dg.addWidget(self.refresh_devices_btn, 3, 0)
        dg.addWidget(self.toggle_device_btn, 3, 1)
        left_layout.addWidget(self.device_group)

        # ---- Left: Task & execution panel ----
        self.task_group = QGroupBox("任务与运行")
        tg = QVBoxLayout(self.task_group)
        tg.setSpacing(8)

        task_pick_row = QHBoxLayout()
        self.task_combo = QComboBox()
        self.task_combo.currentTextChanged.connect(self._on_task_selected)
        self.refresh_tasks_btn = QPushButton("刷新")
        self.refresh_tasks_btn.setFixedWidth(58)
        self.refresh_tasks_btn.clicked.connect(self._refresh_tasks)
        task_pick_row.addWidget(QLabel("任务:"))
        task_pick_row.addWidget(self.task_combo, 1)
        task_pick_row.addWidget(self.refresh_tasks_btn)
        tg.addLayout(task_pick_row)

        val_row = QHBoxLayout()
        self.validation_badge = QLabel("未校验")
        set_badge_style(self.validation_badge, "muted")
        self.schedule_badge = QLabel("未启用定时")
        set_badge_style(self.schedule_badge, "muted")
        val_row.addWidget(self.validation_badge)
        val_row.addWidget(self.schedule_badge)
        val_row.addStretch(1)
        tg.addLayout(val_row)

        run_bar = QHBoxLayout()
        self.start_btn = QPushButton("启动执行")
        set_button_style(self.start_btn, "primary")
        self.start_btn.clicked.connect(self._start_task)

        self.pause_btn = QPushButton("暂停")
        set_button_style(self.pause_btn, "warning")
        self.pause_btn.setEnabled(False)
        self.pause_btn.clicked.connect(self._toggle_pause_task)

        self.stop_btn = QPushButton("停止")
        set_button_style(self.stop_btn, "danger")
        self.stop_btn.setEnabled(False)
        self.stop_btn.clicked.connect(self._stop_task)

        run_bar.addWidget(self.start_btn)
        run_bar.addWidget(self.pause_btn)
        run_bar.addWidget(self.stop_btn)
        tg.addLayout(run_bar)

        step_bar = QHBoxLayout()
        self.run_from_step_btn = QPushButton("从选中步骤运行")
        self.run_from_step_btn.clicked.connect(self._run_from_selected_step)
        self.test_step_btn = QPushButton("测试选中步骤")
        self.test_step_btn.clicked.connect(self._test_selected_step)
        step_bar.addWidget(self.run_from_step_btn)
        step_bar.addWidget(self.test_step_btn)
        tg.addLayout(step_bar)

        left_layout.addWidget(self.task_group)

        # ---- Left: Steps list ----
        self.task_steps_group = QGroupBox("任务步骤（实时状态）")
        steps_layout = QVBoxLayout(self.task_steps_group)
        steps_layout.setSpacing(6)
        self.task_meta_label = QLabel("")
        self.task_meta_label.setWordWrap(True)
        steps_layout.addWidget(self.task_meta_label)
        self.task_steps = QListWidget()
        steps_layout.addWidget(self.task_steps, 1)
        left_layout.addWidget(self.task_steps_group, 1)

        # ---- Right top: Interactive PreviewCanvas + toolbar ----
        self.preview_group = QGroupBox("实时预览与可视化工具")
        pg = QVBoxLayout(self.preview_group)
        pg.setSpacing(8)

        self.preview_canvas = PreviewCanvas(self)
        self.preview_canvas.cursor_moved.connect(self._on_canvas_cursor_moved)
        self.preview_canvas.roi_selected.connect(self._on_canvas_roi_selected)
        pg.addWidget(self.preview_canvas, 1)

        preview_bar = QHBoxLayout()
        preview_bar.setSpacing(6)
        self.preview_once_btn = QPushButton("刷新截图")
        self.preview_once_btn.clicked.connect(lambda: self._preview_once())

        self.preview_toggle_btn = QPushButton("开启预览")
        set_button_style(self.preview_toggle_btn, "primary")
        self.preview_toggle_btn.clicked.connect(self._toggle_preview)

        self.roi_mode_btn = QPushButton("框选 ROI")
        self.roi_mode_btn.setCheckable(True)
        self.roi_mode_btn.toggled.connect(self._on_roi_mode_toggled)

        self.copy_roi_btn = QPushButton("复制 ROI JSON")
        self.copy_roi_btn.clicked.connect(self._copy_roi_json)

        self.save_tpl_btn = QPushButton("截取保存模板")
        self.save_tpl_btn.clicked.connect(self._save_roi_template)

        self.clear_overlay_btn = QPushButton("清除标注")
        self.clear_overlay_btn.clicked.connect(self._clear_canvas_annotations)

        preview_bar.addWidget(self.preview_once_btn)
        preview_bar.addWidget(self.preview_toggle_btn)
        preview_bar.addWidget(self.roi_mode_btn)
        preview_bar.addWidget(self.copy_roi_btn)
        preview_bar.addWidget(self.save_tpl_btn)
        preview_bar.addWidget(self.clear_overlay_btn)
        preview_bar.addStretch(1)
        pg.addLayout(preview_bar)

        self.coord_hud = QLabel("坐标: x=---, y=--- (0.000, 0.000)")
        self.coord_hud.setObjectName("coordHud")
        pg.addWidget(self.coord_hud)
        right.addWidget(self.preview_group)

        # ---- Right bottom: Upgraded log panel ----
        self.log_group = QGroupBox("运行日志")
        lg = QVBoxLayout(self.log_group)
        lg.setSpacing(6)

        log_filter_bar = QHBoxLayout()
        log_filter_bar.setSpacing(6)
        self.log_scope_combo = QComboBox()
        self.log_scope_combo.addItem("全部实例", "all")
        self.log_scope_combo.addItem("当前实例", "current")
        self.log_scope_combo.currentIndexChanged.connect(self._rebuild_log_view)

        self.log_level_combo = QComboBox()
        self.log_level_combo.addItems(["ALL", "INFO", "WARN", "ERROR"])
        self.log_level_combo.currentTextChanged.connect(self._rebuild_log_view)

        self.log_search = QLineEdit()
        self.log_search.setPlaceholderText("搜索日志关键字...")
        self.log_search.setClearButtonEnabled(True)
        self.log_search.textChanged.connect(self._rebuild_log_view)

        self.log_clear_btn = QPushButton("清空")
        self.log_clear_btn.clicked.connect(self._clear_logs)

        self.log_export_btn = QPushButton("导出")
        self.log_export_btn.clicked.connect(self._export_logs)

        log_filter_bar.addWidget(self.log_scope_combo)
        log_filter_bar.addWidget(self.log_level_combo)
        log_filter_bar.addWidget(self.log_search, 1)
        log_filter_bar.addWidget(self.log_clear_btn)
        log_filter_bar.addWidget(self.log_export_btn)
        lg.addLayout(log_filter_bar)

        self.log_text = QPlainTextEdit()
        self.log_text.setObjectName("logView")
        self.log_text.setReadOnly(True)
        self.log_text.setMaximumBlockCount(MAX_LOG_ENTRIES)
        lg.addWidget(self.log_text, 1)
        right.addWidget(self.log_group)

        right.setStretchFactor(0, 3)
        right.setStretchFactor(1, 2)
        right.setSizes([540, 320])

        # ---- Status bar ----
        self.status_bar = QStatusBar()
        self.setStatusBar(self.status_bar)
        self.playlist_status_label = QLabel("")
        self.runtime_label = QLabel("00:00:00")
        self.status_bar.addPermanentWidget(self.playlist_status_label)
        self.status_bar.addPermanentWidget(self.runtime_label)

        # ---- Menu bar ----
        file_menu = self.menuBar().addMenu("文件")
        save_action = QAction("保存当前实例配置", self)
        save_action.triggered.connect(self._save_active_config)
        file_menu.addAction(save_action)

        settings_action = QAction("实例设置...", self)
        settings_action.triggered.connect(self._open_settings)
        file_menu.addAction(settings_action)

        plugins_action = QAction("插件管理...", self)
        plugins_action.triggered.connect(self._open_plugins)
        file_menu.addAction(plugins_action)

        playlist_action = QAction("任务队列与定时...", self)
        playlist_action.triggered.connect(self._open_playlist)
        file_menu.addAction(playlist_action)

        file_menu.addSeparator()
        quit_action = QAction("退出程序", self)
        quit_action.triggered.connect(self._quit_application)
        file_menu.addAction(quit_action)

        window_menu = self.menuBar().addMenu("窗口")
        self.min_to_tray_action = QAction("关闭时最小化到托盘", self)
        self.min_to_tray_action.setCheckable(True)
        self.min_to_tray_action.setChecked(self._minimize_to_tray)
        self.min_to_tray_action.toggled.connect(self._on_min_to_tray_toggled)
        window_menu.addAction(self.min_to_tray_action)

        hide_now_action = QAction("最小化到托盘", self)
        hide_now_action.triggered.connect(self._hide_to_tray)
        window_menu.addAction(hide_now_action)

        theme_action = QAction("切换暗色 / 亮色主题", self)
        theme_action.triggered.connect(self._toggle_theme)
        window_menu.addAction(theme_action)

    def _setup_tray(self, app_icon: QIcon) -> None:
        self.tray_icon: QSystemTrayIcon | None = None
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return

        icon = app_icon if not app_icon.isNull() else self.style().standardIcon(QStyle.SP_ComputerIcon)
        tray = QSystemTrayIcon(icon, self)
        tray.setToolTip("AutoScriptEngine")

        menu = QMenu(self)
        show_act = menu.addAction("显示主窗口")
        show_act.triggered.connect(self._restore_from_tray)
        stop_all_act = menu.addAction("停止所有任务")
        stop_all_act.triggered.connect(self._stop_all_tasks)
        menu.addSeparator()
        quit_act = menu.addAction("退出")
        quit_act.triggered.connect(self._quit_application)

        tray.setContextMenu(menu)
        tray.activated.connect(self._on_tray_activated)
        tray.show()
        self.tray_icon = tray

    # =========================================================================
    # Theme
    # =========================================================================

    def _apply_current_theme(self) -> None:
        app = QApplication.instance()
        target = app if isinstance(app, QApplication) else self
        self._theme_name = apply_theme(target, self._theme_name)
        self.theme_btn.setText("亮色主题" if self._theme_name == "dark" else "暗色主题")
        self._rebuild_pill_bar()
        self._rebuild_log_view()
        if self.active_instance_name in self.instances:
            self._apply_all_step_styles()

    def _toggle_theme(self) -> None:
        self._theme_name = "light" if self._theme_name == "dark" else "dark"
        self._apply_current_theme()

    # =========================================================================
    # Instance lifecycle (create / discover / rename / delete / pills)
    # =========================================================================

    def _create_instance(self, name: str, config_path: Path) -> InstanceState:
        # Place holder bridge bound to state dynamically so renaming preserves routing
        placeholder_bridge = TaskBridge(
            config_path=config_path,
            on_log=lambda _m: None,
            on_exit=lambda _ok: None,
        )
        state = InstanceState(name=name, config_path=config_path, bridge=placeholder_bridge)
        state.bridge = TaskBridge(
            config_path=config_path,
            on_log=lambda msg, s=state: self.signals.log_received.emit(s.name, msg),
            on_exit=lambda ok, s=state: self.signals.task_exited.emit(s.name, ok),
            on_event=lambda ev, s=state: self.signals.step_event_received.emit(s.name, ev),
        )
        state.load_config()
        self.instances[state.name] = state
        return state

    def _finish_startup(self) -> None:
        self._refresh_tasks()
        self._refresh_devices_async()
        self._sync_instance_ui()

    def _active(self) -> InstanceState:
        return self.instances[self.active_instance_name]

    def _add_instance(self) -> None:
        index = len(self.instances) + 1
        while f"实例{index}" in self.instances:
            index += 1
        name = f"实例{index}"
        cfg_path = InstanceState.next_config_path(s.config_path for s in self.instances.values())
        state = self._create_instance(name, cfg_path)
        self.schedule_manager.set_schedule(state.name, state.schedule)
        self.instance_tabs.addTab(name)
        self.instance_tabs.setCurrentIndex(self.instance_tabs.count() - 1)
        self._rebuild_pill_bar()
        self._append_log(f"[INFO] 已创建新实例: {name} ({cfg_path.name})")

    def _on_tab_context_menu(self, pos: QPoint) -> None:
        tab_index = self.instance_tabs.tabAt(pos)
        if tab_index < 0:
            return
        name = self.instance_tabs.tabText(tab_index)
        menu = QMenu(self)
        rename_act = menu.addAction("重命名实例...")
        delete_act = menu.addAction("删除实例")
        delete_act.setEnabled(len(self.instances) > 1)

        chosen = menu.exec(self.instance_tabs.mapToGlobal(pos))
        if chosen == rename_act:
            self._rename_instance(tab_index, name)
        elif chosen == delete_act:
            self._delete_instance(tab_index, name)

    def _on_tab_close_requested(self, tab_index: int) -> None:
        if tab_index < 0:
            return
        name = self.instance_tabs.tabText(tab_index)
        self._delete_instance(tab_index, name)

    def _rename_instance(self, tab_index: int, old_name: str) -> None:
        state = self.instances.get(old_name)
        if state is None:
            return
        new_name, ok = QInputDialog.getText(
            self,
            "重命名实例",
            "请输入新的实例名称:",
            text=old_name,
        )
        if not ok:
            return
        cleaned = new_name.strip()
        if not cleaned or cleaned == old_name:
            return
        if cleaned in self.instances:
            QMessageBox.warning(self, "名称重复", f"实例名称 '{cleaned}' 已存在。")
            return

        # Preserve dictionary ordering
        rebuilt: dict[str, InstanceState] = {}
        for k, v in self.instances.items():
            if k == old_name:
                rebuilt[cleaned] = v
            else:
                rebuilt[k] = v
        self.instances = rebuilt
        state.rename(cleaned)
        self.schedule_manager.rename_instance(old_name, cleaned)
        self.playlist_runner.rename_instance(old_name, cleaned)

        if self.active_instance_name == old_name:
            self.active_instance_name = cleaned
        self.instance_tabs.setTabText(tab_index, cleaned)
        self._rebuild_pill_bar()
        self._sync_device_labels()
        self._append_log(f"[INFO] 实例已重命名: {old_name} -> {cleaned}")

    def _delete_instance(self, tab_index: int, name: str) -> None:
        if len(self.instances) <= 1:
            QMessageBox.information(self, "无法删除", "至少需要保留一个实例。")
            return
        state = self.instances.get(name)
        if state is None:
            return

        reply = QMessageBox.question(
            self,
            "删除实例",
            f"确定要删除实例 “{name}” 及其配置文件 ({state.config_path.name}) 吗？",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if reply != QMessageBox.Yes:
            return

        state.preview_running = False
        if self.playlist_runner.is_running(name):
            self.playlist_runner.stop(name)
        if state.bridge.is_running():
            state.bridge.stop()
        if engine is not None and hasattr(engine, "stop_capture"):
            try:
                engine.stop_capture(str(state.config_path))
            except Exception:
                pass

        self.schedule_manager.remove_instance(name)
        del self.instances[name]
        state.delete_config_file()

        self.instance_tabs.blockSignals(True)
        self.instance_tabs.removeTab(tab_index)
        new_idx = min(tab_index, self.instance_tabs.count() - 1)
        self.instance_tabs.setCurrentIndex(new_idx)
        self.active_instance_name = self.instance_tabs.tabText(new_idx)
        self.instance_tabs.blockSignals(False)

        self._rebuild_pill_bar()
        self._sync_instance_ui()
        self._append_log(f"[INFO] 已删除实例: {name}")

    def _instance_status_state(self, item: InstanceState) -> str:
        if item.bridge.is_running():
            return "paused" if (item.paused or item.bridge.is_paused()) else "running"
        return "idle"

    def _rebuild_pill_bar(self) -> None:
        while self.pill_layout.count() > 0:
            child = self.pill_layout.takeAt(0)
            widget = child.widget()
            if widget is not None:
                widget.deleteLater()

        palette = get_palette(self._theme_name)
        dot_colors = {
            "running": palette["dot_running"],
            "paused": palette["dot_paused"],
            "idle": palette["dot_idle"],
        }
        status_names = {"running": "运行中", "paused": "已暂停", "idle": "空闲"}

        for idx, (name, state) in enumerate(self.instances.items()):
            st = self._instance_status_state(state)
            btn = QPushButton(name)
            btn.setIcon(_make_dot_icon(dot_colors[st]))
            btn.setToolTip(f"{name}: {status_names[st]}")
            set_button_style(btn, "pillActive" if name == self.active_instance_name else "pill")
            btn.clicked.connect(lambda _checked=False, i=idx: self.instance_tabs.setCurrentIndex(i))
            self.pill_layout.addWidget(btn)

        self.pill_layout.addStretch(1)

    def _on_instance_tab_changed(self, index: int) -> None:
        if index < 0:
            return
        name = self.instance_tabs.tabText(index)
        if name not in self.instances:
            return
        if self.active_instance_name in self.instances:
            self.instances[self.active_instance_name].save_config()
        self.active_instance_name = name
        self._rebuild_pill_bar()
        self._sync_instance_ui()
        if self.log_scope_combo.currentData() == "current":
            self._rebuild_log_view()

    # =========================================================================
    # Sync UI for active instance
    # =========================================================================

    def _sync_instance_ui(self) -> None:
        if self.active_instance_name not in self.instances:
            return
        item = self._active()
        self._sync_device_menu()
        self._sync_device_labels()
        self._sync_preview_button()
        self._sync_execution_buttons()
        self._sync_schedule_badge()
        self._sync_task_ui()

        self.preview_canvas.set_overlays(item.overlays)
        if item.preview_image:
            self.preview_canvas.set_image_bytes(item.preview_image)
        else:
            self.preview_canvas.clear_image(f"预览 {item.name}（点击“刷新截图”或“开启预览”）")

    @staticmethod
    def _device_label(dev: dict[str, Any]) -> str:
        if dev.get("type") == "adb" or dev.get("serial"):
            return f"[ADB] {dev.get('serial', '')}"
        title = dev.get("title") or "未命名窗口"
        handle = int(dev.get("hwnd") or dev.get("window_id") or 0)
        cls = dev.get("class") or ""
        return f"[Window] {title} ({cls}) #{handle}"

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
            set_badge_style(self.device_status, "ok")
            self.device_name.setText(f"{item.name}: {self._device_label(item.device)}")
            self.toggle_device_btn.setText("断开设备")
            set_button_style(self.toggle_device_btn, "danger")
        else:
            self.device_status.setText("离线")
            set_badge_style(self.device_status, "muted")
            self.device_name.setText(f"{item.name}: 未选择设备")
            self.toggle_device_btn.setText("连接设备")
            set_button_style(self.toggle_device_btn, "primary")

    def _sync_preview_button(self) -> None:
        running = self._active().preview_running
        self.preview_toggle_btn.setText("停止预览" if running else "开启预览")
        set_button_style(self.preview_toggle_btn, "warning" if running else "primary")

    def _sync_execution_buttons(self) -> None:
        item = self._active()
        running = item.bridge.is_running() or self.playlist_runner.is_running(item.name)
        paused = item.paused or item.bridge.is_paused()
        self.start_btn.setEnabled(not running)
        self.run_from_step_btn.setEnabled(not running)
        self.stop_btn.setEnabled(running)
        self.pause_btn.setEnabled(item.bridge.is_running())
        self.pause_btn.setText("继续" if paused else "暂停")
        set_button_style(self.pause_btn, "success" if paused else "warning")
        self.playlist_status_label.setText(self.playlist_runner.status_text(item.name))

    def _sync_schedule_badge(self) -> None:
        item = self._active()
        summary = self.schedule_manager.summary(item.name)
        self.schedule_badge.setText(summary)
        set_badge_style(self.schedule_badge, "ok" if item.schedule.get("enabled") else "muted")

    def _sync_task_ui(self) -> None:
        item = self._active()
        if item.task_file and self.task_combo.findText(item.task_file) >= 0:
            self.task_combo.blockSignals(True)
            self.task_combo.setCurrentText(item.task_file)
            self.task_combo.blockSignals(False)
        if item.task_file:
            data = load_json(TASKS_DIR / item.task_file, {})
            item.task_data = data if isinstance(data, dict) else {}
            self._validate_active_task()
        self._render_task_steps()

    # =========================================================================
    # Task validation & steps list with real-time highlighting
    # =========================================================================

    def _refresh_tasks(self) -> None:
        files = sorted(p.name for p in TASKS_DIR.glob("*.json")) if TASKS_DIR.exists() else []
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
        item.step_statuses.clear()
        item.save_config()
        self._validate_active_task()
        self._render_task_steps()

    def _validate_active_task(self) -> None:
        item = self._active()
        if not item.task_file:
            self.validation_badge.setText("未选择任务")
            self.validation_badge.setToolTip("")
            set_badge_style(self.validation_badge, "muted")
            return

        ok, errors, warnings = validate_task(TASKS_DIR / item.task_file)
        self._last_validation = (ok, errors, warnings)
        details: list[str] = []
        for e in errors:
            details.append(f"[错误] {e}")
        for w in warnings:
            details.append(f"[警告] {w}")
        tooltip = "\n".join(details) if details else "任务 JSON 校验通过，未发现问题。"
        self.validation_badge.setToolTip(tooltip)

        if not ok or errors:
            self.validation_badge.setText(f"校验失败 ({len(errors)} 错误)")
            set_badge_style(self.validation_badge, "error")
        elif warnings:
            self.validation_badge.setText(f"校验警告 ({len(warnings)} 项)")
            set_badge_style(self.validation_badge, "warn")
        else:
            self.validation_badge.setText("校验通过 ✓")
            set_badge_style(self.validation_badge, "ok")

    def _step_base_label(self, step_id: str, step: dict[str, Any]) -> str:
        action = step.get("action", "noop")
        rec = step.get("recognizer") if isinstance(step.get("recognizer"), dict) else {}
        detail = ""
        if rec.get("text"):
            detail = f" -> OCR:{rec['text']}"
        elif rec.get("template"):
            detail = f" -> {Path(str(rec['template'])).name}"
        return f"{step_id} [{action}]{detail}"

    def _render_task_steps(self) -> None:
        item = self._active()
        data = item.task_data
        self.task_steps.clear()
        self._step_items.clear()

        if not isinstance(data, dict) or not data:
            self.task_meta_label.setText("未加载任务内容")
            return

        meta_parts: list[str] = []
        if data.get("entry"):
            meta_parts.append(f"入口: {data['entry']}")
        if data.get("description"):
            meta_parts.append(str(data["description"]))
        self.task_meta_label.setText(" | ".join(meta_parts))

        steps = data.get("steps")
        if isinstance(steps, dict):
            for step_id, step in steps.items():
                if not isinstance(step, dict):
                    continue
                li = QListWidgetItem(self._step_base_label(step_id, step))
                li.setData(Qt.UserRole, step_id)
                self.task_steps.addItem(li)
                self._step_items[step_id] = li
        self._apply_all_step_styles()

    def _apply_step_style(self, step_id: str) -> None:
        li = self._step_items.get(step_id)
        if li is None:
            return
        item = self._active()
        steps = item.task_data.get("steps") if isinstance(item.task_data, dict) else {}
        step_def = steps.get(step_id, {}) if isinstance(steps, dict) else {}
        base = self._step_base_label(step_id, step_def)
        info = item.step_statuses.get(step_id)
        palette = get_palette(self._theme_name)

        if not info:
            li.setText(base)
            li.setBackground(QBrush())
            li.setForeground(QBrush(QColor(palette["step_idle_fg"])))
            return

        status = info.get("status", "idle")
        if status == "running":
            li.setText(f"▶ {base}")
            li.setBackground(QBrush(QColor(palette["step_running_bg"])))
            li.setForeground(QBrush(QColor(palette["step_running_fg"])))
        elif status == "matched":
            extras: list[str] = []
            score = info.get("score")
            elapsed = info.get("elapsedMs")
            if isinstance(score, (int, float)) and score > 0:
                extras.append(f"{float(score):.2f}")
            if isinstance(elapsed, (int, float)) and elapsed >= 0:
                extras.append(f"{int(elapsed)}ms")
            suffix = f" ({', '.join(extras)})" if extras else ""
            li.setText(f"✓ {base}{suffix}")
            li.setBackground(QBrush(QColor(palette["step_matched_bg"])))
            li.setForeground(QBrush(QColor(palette["step_matched_fg"])))
        elif status == "failed":
            msg = str(info.get("message") or "").strip()
            suffix = f" — {msg}" if msg else ""
            li.setText(f"✕ {base}{suffix}")
            li.setBackground(QBrush(QColor(palette["step_failed_bg"])))
            li.setForeground(QBrush(QColor(palette["step_failed_fg"])))
        else:
            li.setText(base)
            li.setBackground(QBrush())
            li.setForeground(QBrush(QColor(palette["step_idle_fg"])))

    def _apply_all_step_styles(self) -> None:
        for step_id in list(self._step_items.keys()):
            self._apply_step_style(step_id)

    def _selected_step_id(self) -> str:
        cur = self.task_steps.currentItem()
        if cur is None:
            return ""
        val = cur.data(Qt.UserRole)
        return str(val) if val else ""

    # =========================================================================
    # Device discovery & connection
    # =========================================================================

    def _remember_candidate(self, text: str) -> None:
        if self.active_instance_name in self.instances:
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
            if not self._closing:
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
            self._append_log(f"[INFO] {item.name} 已断开设备", instance=item.name)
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
        self._append_log(f"[INFO] 已连接: {self._device_label(dev)}", instance=item.name)

    # =========================================================================
    # Dialogs (Settings / Plugins / Playlist & Schedule)
    # =========================================================================

    def _save_active_config(self) -> None:
        self._active().save_config()
        self._append_log("[INFO] 配置已保存", instance=self.active_instance_name)

    def _open_settings(self) -> None:
        item = self._active()
        dlg = SettingsDialog(item.config, self)
        if dlg.exec() != QDialog.Accepted:
            return
        item.config.update(dlg.values())
        item.save_config()
        self._sync_device_labels()
        self._append_log("[INFO] 实例设置已更新", instance=item.name)

    def _open_plugins(self) -> None:
        dlg = PluginManagerDialog(self)
        dlg.exec()
        if dlg.reloaded_plugins:
            self._append_log(f"[INFO] 插件已热重载: {', '.join(dlg.reloaded_plugins)}")

    def _open_workflow_editor(self) -> None:
        item = self._active()
        initial_path = (TASKS_DIR / item.task_file) if item.task_file else None
        dlg = WorkflowEditorDialog(
            initial_file=initial_path,
            roi_provider=self.preview_canvas.last_roi,
            parent=self,
        )
        dlg.task_saved.connect(self._on_workflow_saved)
        dlg.exec()

    def _on_workflow_saved(self, filename: str) -> None:
        item = self._active()
        item.task_file = filename
        self._refresh_tasks()
        if self.task_combo.findText(filename) >= 0:
            self.task_combo.setCurrentText(filename)
        self._sync_task_ui()
        self._append_log(f"[INFO] 已从可视化编辑器保存任务: {filename}", instance=item.name)

    def _open_playlist(self) -> None:
        item = self._active()
        available = sorted(p.name for p in TASKS_DIR.glob("*.json")) if TASKS_DIR.exists() else []
        dlg = PlaylistDialog(
            available_tasks=available,
            playlist=item.playlist,
            repeat_count=item.playlist_repeat,
            schedule=item.schedule,
            parent=self,
        )
        if dlg.exec() != QDialog.Accepted:
            return
        playlist, repeat_count, schedule = dlg.values()
        item.playlist = playlist
        item.playlist_repeat = repeat_count
        item.schedule = schedule
        item.save_config()
        self.schedule_manager.set_schedule(item.name, item.schedule)
        self._sync_schedule_badge()
        self._append_log(
            f"[INFO] 已保存队列 ({len(playlist)} 项 × {repeat_count} 轮) 与定时配置 ({self.schedule_manager.summary(item.name)})",
            instance=item.name,
        )
        if dlg.run_now_requested:
            self._start_playlist_for(item)

    # =========================================================================
    # Preview canvas & ROI / template tools
    # =========================================================================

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
            if not self._closing:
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
                self.preview_canvas.set_image_bytes(item.preview_image)
        elif name == self.active_instance_name:
            self.preview_canvas.clear_image(f"预览失败: {error}" if error else "截图失败")

    def _on_canvas_cursor_moved(self, px_x: int, px_y: int, rx: float, ry: float) -> None:
        roi = self.preview_canvas.last_roi()
        roi_part = (
            f"  |  ROI: x={roi['x']:.4f}, y={roi['y']:.4f}, w={roi['w']:.4f}, h={roi['h']:.4f}"
            if roi
            else ""
        )
        self.coord_hud.setText(f"坐标: x={px_x}, y={px_y} ({rx:.3f}, {ry:.3f}){roi_part}")

    def _on_roi_mode_toggled(self, checked: bool) -> None:
        self.preview_canvas.set_roi_mode(checked)
        if checked:
            self.status_bar.showMessage("框选 ROI 模式已开启：在预览图上按住左键拖拽框选区域", 4000)

    def _on_canvas_roi_selected(self, roi_dict: dict[str, float], _crop: object) -> None:
        roi_json = json.dumps(roi_dict, ensure_ascii=False)
        self.coord_hud.setText(f"已选 ROI: {roi_json}")
        self._append_log(f"[INFO] 框选 ROI: {roi_json}", instance=self.active_instance_name)

    def _copy_roi_json(self) -> None:
        roi = self.preview_canvas.last_roi()
        if not roi:
            QMessageBox.information(self, "未框选 ROI", "请先开启“框选 ROI”并在预览图上拖拽选择区域。")
            return
        payload = json.dumps(roi, ensure_ascii=False)
        clipboard = QApplication.clipboard()
        if clipboard is not None:
            clipboard.setText(payload)
        self.status_bar.showMessage(f"已复制 ROI JSON: {payload}", 4000)
        self._append_log(f"[INFO] 已复制 ROI JSON: {payload}", instance=self.active_instance_name)

    def _save_roi_template(self) -> None:
        crop = self.preview_canvas.last_crop() or self.preview_canvas.current_image()
        if crop is None or crop.isNull():
            QMessageBox.warning(self, "无可用图像", "请先获取预览截图（可选中 ROI 局部区域）后再保存模板。")
            return

        RESOURCE_IMAGES_DIR.mkdir(parents=True, exist_ok=True)
        default_name = f"template_{datetime.now().strftime('%Y%m%d_%H%M%S')}.png"
        save_path, _ = QFileDialog.getSaveFileName(
            self,
            "保存模板 PNG",
            str(RESOURCE_IMAGES_DIR / default_name),
            "PNG Images (*.png)",
        )
        if not save_path:
            return
        if not save_path.lower().endswith(".png"):
            save_path += ".png"
        if crop.save(save_path, "PNG"):
            self._append_log(f"[INFO] 模板已保存: {save_path}", instance=self.active_instance_name)
            self.status_bar.showMessage(f"模板已保存: {Path(save_path).name}", 4000)
        else:
            QMessageBox.critical(self, "保存失败", f"无法写入模板文件: {save_path}")

    def _clear_canvas_annotations(self) -> None:
        item = self._active()
        item.overlays.clear()
        self.preview_canvas.clear_overlays()
        self.preview_canvas.clear_roi()
        self.coord_hud.setText("坐标: x=---, y=--- (0.000, 0.000)")

    # =========================================================================
    # Task execution, pause/resume, run-from-step, test-step, playlist, schedule
    # =========================================================================

    def _start_task(self, entry: str = "") -> None:
        item = self._active()
        if not item.task_file:
            QMessageBox.warning(self, "未选择任务", "请先选择一个任务 JSON 文件。")
            return
        self._launch_single_task(item, item.task_file, entry=entry)

    def _launch_single_task(self, item: InstanceState, task_file: str, entry: str = "") -> None:
        item.save_config()
        item.step_statuses.clear()
        item.current_step = ""
        item.paused = False
        if item.name == self.active_instance_name:
            self._apply_all_step_styles()
        try:
            item.started_at = datetime.now()
            item.bridge.start(TASKS_DIR / task_file, entry=entry)
            suffix = f" (入口: {entry})" if entry else ""
            self._append_log(f"[INFO] 启动任务: {task_file}{suffix}", instance=item.name)
            self._sync_execution_buttons()
            self._rebuild_pill_bar()
        except Exception as exc:
            item.started_at = None
            self._sync_execution_buttons()
            self._rebuild_pill_bar()
            QMessageBox.critical(self, "启动失败", str(exc))

    def _start_playlist_for(self, item: InstanceState) -> None:
        if not item.playlist:
            QMessageBox.warning(self, "队列为空", "请先在任务队列中添加至少一个任务文件。")
            return
        item.save_config()
        item.started_at = datetime.now()
        item.paused = False

        def before_each(task_name: str) -> None:
            item.task_file = task_name
            data = load_json(TASKS_DIR / task_name, {})
            item.task_data = data if isinstance(data, dict) else {}
            item.step_statuses.clear()
            if item.name == self.active_instance_name:
                self._sync_task_ui()

        try:
            self.playlist_runner.start(
                instance_name=item.name,
                bridge=item.bridge,
                tasks=item.playlist,
                repeat_count=item.playlist_repeat,
                before_start_task=before_each,
            )
            self._sync_execution_buttons()
            self._rebuild_pill_bar()
        except Exception as exc:
            item.started_at = None
            QMessageBox.critical(self, "启动队列失败", str(exc))

    def _toggle_pause_task(self) -> None:
        item = self._active()
        if not item.bridge.is_running():
            return
        if item.paused or item.bridge.is_paused():
            if item.bridge.resume():
                item.paused = False
        else:
            if item.bridge.pause():
                item.paused = True
        self._sync_execution_buttons()
        self._rebuild_pill_bar()

    def _stop_task(self) -> None:
        item = self._active()
        item.paused = False
        if self.playlist_runner.is_running(item.name):
            self.playlist_runner.stop(item.name)
        else:
            item.bridge.stop()
        self._sync_execution_buttons()
        self._rebuild_pill_bar()

    def _stop_all_tasks(self) -> None:
        self.playlist_runner.stop_all()
        for item in self.instances.values():
            item.paused = False
            if item.bridge.is_running():
                item.bridge.stop()
        self._sync_execution_buttons()
        self._rebuild_pill_bar()
        self._append_log("[INFO] 已向所有实例发送停止信号")

    def _run_from_selected_step(self) -> None:
        step_id = self._selected_step_id()
        if not step_id:
            QMessageBox.information(self, "未选择步骤", "请先在下方“任务步骤”列表中点击选择一个步骤。")
            return
        self._start_task(entry=step_id)

    def _test_selected_step(self) -> None:
        item = self._active()
        step_id = self._selected_step_id()
        if not step_id:
            QMessageBox.information(self, "未选择步骤", "请先在“任务步骤”列表中选择一个要测试的步骤。")
            return
        steps = item.task_data.get("steps") if isinstance(item.task_data, dict) else None
        if not isinstance(steps, dict) or step_id not in steps:
            QMessageBox.warning(self, "步骤无效", f"未找到步骤定义: {step_id}")
            return

        step_dict = dict(steps[step_id])
        item.save_config()
        self.test_step_btn.setEnabled(False)
        self._append_log(f"[INFO] 正在测试步骤: {step_id} ...", instance=item.name)
        vars_dict = item.task_data.get("vars") if isinstance(item.task_data.get("vars"), dict) else {}

        inst_name = item.name
        cfg_path = item.config_path

        def worker() -> None:
            res = test_step(cfg_path, step_dict, vars_dict)
            if not self._closing:
                self.signals.test_step_finished.emit(inst_name, step_id, res)

        threading.Thread(target=worker, daemon=True).start()

    def _on_test_step_finished(self, instance_name: str, step_id: str, result: dict[str, Any]) -> None:
        self.test_step_btn.setEnabled(True)
        item = self.instances.get(instance_name)
        ok = bool(result.get("ok") or result.get("matched"))
        err = result.get("error") or result.get("message") or ""
        score = result.get("score")
        elapsed = result.get("elapsedMs") or result.get("elapsed_ms")

        if ok:
            parts = [f"步骤测试成功: {step_id}"]
            if isinstance(score, (int, float)):
                parts.append(f"score={float(score):.3f}")
            if isinstance(elapsed, (int, float)):
                parts.append(f"{int(elapsed)}ms")
            self._append_log(f"[INFO] {' '.join(parts)}", instance=instance_name)
        else:
            self._append_log(
                f"[WARN] 步骤测试未命中/失败: {step_id}" + (f" ({err})" if err else ""),
                instance=instance_name,
            )

        if item is None:
            return

        item.step_statuses[step_id] = {
            "status": "matched" if ok else "failed",
            "score": score,
            "elapsedMs": elapsed,
            "message": str(err),
        }

        overlays: list[dict[str, Any]] = []
        if isinstance(result.get("bounds"), (dict, list, tuple)):
            rec_kind = "ocr" if result.get("text") else "match"
            overlays.append(
                {
                    "kind": rec_kind if ok else "error",
                    "bounds": result["bounds"],
                    "label": str(result.get("text") or result.get("label") or step_id),
                    "score": score,
                }
            )
        elif "x" in result and "y" in result and ok:
            overlays.append(
                {
                    "kind": "match",
                    "x": result["x"],
                    "y": result["y"],
                    "label": str(result.get("label") or step_id),
                    "score": score,
                }
            )
        for m in result.get("matches", []) if isinstance(result.get("matches"), list) else []:
            if isinstance(m, dict):
                overlays.append(
                    {
                        "kind": "ocr" if m.get("text") else "match",
                        "bounds": m.get("bounds"),
                        "x": m.get("x"),
                        "y": m.get("y"),
                        "label": str(m.get("text") or m.get("label") or step_id),
                        "score": m.get("score"),
                    }
                )

        if overlays:
            item.overlays = overlays
            if instance_name == self.active_instance_name:
                self.preview_canvas.set_overlays(overlays)
        if instance_name == self.active_instance_name:
            self._apply_step_style(step_id)

    def _on_step_event(self, instance_name: str, ev: dict[str, Any]) -> None:
        item = self.instances.get(instance_name)
        if item is None:
            return
        item.last_event = ev
        ev_type = str(ev.get("type") or "").lower()
        step_id = str(ev.get("stepId") or ev.get("step_id") or "")
        score = ev.get("score")
        elapsed = ev.get("elapsedMs") if "elapsedMs" in ev else ev.get("elapsed_ms")
        message = str(ev.get("message") or "")
        bounds = ev.get("bounds")

        if ev_type == "step_started" and step_id:
            item.current_step = step_id
            item.step_statuses[step_id] = {"status": "running"}
        elif ev_type == "step_matched" and step_id:
            item.step_statuses[step_id] = {
                "status": "matched",
                "score": score,
                "elapsedMs": elapsed,
            }
            if isinstance(bounds, (dict, list, tuple)):
                action = str(ev.get("action") or "")
                kind = "ocr" if "ocr" in action.lower() or "ocr" in message.lower() else "match"
                item.overlays = [
                    {
                        "kind": kind,
                        "bounds": bounds,
                        "label": step_id,
                        "score": score,
                    }
                ]
                if instance_name == self.active_instance_name:
                    self.preview_canvas.set_overlays(item.overlays)
        elif ev_type in ("step_failed", "watchdog_triggered") and step_id:
            item.step_statuses[step_id] = {
                "status": "failed",
                "message": message or ev_type,
            }

        if instance_name == self.active_instance_name and step_id:
            self._apply_step_style(step_id)

    def _on_task_exited(self, instance_name: str, ok: bool) -> None:
        item = self.instances.get(instance_name)
        if item:
            item.paused = False

        handled_by_playlist = self.playlist_runner.on_task_exited(instance_name, ok)
        if not handled_by_playlist:
            if item:
                item.started_at = None
            status = "完成" if ok else "已停止/失败"
            lvl = "INFO" if ok else "WARN"
            self._append_log(f"[{lvl}] 任务结束 ({status})", instance=instance_name)

        self._sync_execution_buttons()
        self._rebuild_pill_bar()

    def _on_playlist_advanced(
        self,
        instance_name: str,
        _task_name: str,
        _idx: int,
        _total: int,
        _round: int,
        _repeats: int,
    ) -> None:
        if instance_name == self.active_instance_name:
            self._sync_execution_buttons()

    def _on_playlist_finished(self, instance_name: str, _ok: bool, _msg: str) -> None:
        item = self.instances.get(instance_name)
        if item:
            item.started_at = None
            item.paused = False
        self._sync_execution_buttons()
        self._rebuild_pill_bar()

    def _on_schedule_triggered(self, instance_name: str, schedule_cfg: dict[str, Any]) -> None:
        item = self.instances.get(instance_name)
        if item is None:
            return
        if item.bridge.is_running() or self.playlist_runner.is_running(instance_name):
            self._append_log("[WARN] 定时触发跳过：当前实例正在运行任务", instance=instance_name)
            return

        if schedule_cfg.get("usePlaylist", True) and item.playlist:
            self._start_playlist_for(item)
        elif item.task_file:
            self._launch_single_task(item, item.task_file)
        else:
            self._append_log("[WARN] 定时触发跳过：未配置任务文件或队列", instance=instance_name)

    # =========================================================================
    # Logs (filtered, searchable, color-coded, exportable)
    # =========================================================================

    def _on_log_received(self, instance_name: str, msg: str) -> None:
        self._append_log(msg, instance=instance_name)

    def _append_log(self, text: str, instance: str = "系统") -> None:
        level, body = _parse_log_level(text)
        entry = LogEntry(
            timestamp=datetime.now().strftime("%H:%M:%S"),
            instance=instance,
            level=level,
            message=body,
        )
        self._log_entries.append(entry)
        if self._log_matches_filter(entry):
            self._insert_log_entry(entry)

    def _log_matches_filter(self, entry: LogEntry) -> bool:
        if self.log_scope_combo.currentData() == "current":
            if entry.instance != self.active_instance_name:
                return False

        selected_level = self.log_level_combo.currentText().upper()
        if selected_level != "ALL" and entry.level != selected_level:
            return False

        query = self.log_search.text().strip().lower()
        if query:
            haystack = f"{entry.instance} {entry.level} {entry.message}".lower()
            if query not in haystack:
                return False
        return True

    def _format_for_level(self, level: str) -> QTextCharFormat:
        palette = get_palette(self._theme_name)
        color_map = {
            "DEBUG": palette["log_debug"],
            "INFO": palette["log_info"],
            "WARN": palette["log_warn"],
            "ERROR": palette["log_error"],
        }
        fmt = QTextCharFormat()
        fmt.setForeground(QColor(color_map.get(level, palette["log_info"])))
        return fmt

    def _insert_log_entry(self, entry: LogEntry) -> None:
        line = f"[{entry.timestamp}] [{entry.instance}] [{entry.level}] {entry.message}"
        cursor = self.log_text.textCursor()
        cursor.movePosition(QTextCursor.End)
        if not self.log_text.document().isEmpty():
            cursor.insertText("\n")
        cursor.insertText(line, self._format_for_level(entry.level))
        sb = self.log_text.verticalScrollBar()
        if sb is not None:
            sb.setValue(sb.maximum())

    def _rebuild_log_view(self) -> None:
        self.log_text.clear()
        cursor = self.log_text.textCursor()
        cursor.beginEditBlock()
        first = True
        for entry in self._log_entries:
            if not self._log_matches_filter(entry):
                continue
            if not first:
                cursor.insertText("\n")
            first = False
            line = f"[{entry.timestamp}] [{entry.instance}] [{entry.level}] {entry.message}"
            cursor.insertText(line, self._format_for_level(entry.level))
        cursor.endEditBlock()
        sb = self.log_text.verticalScrollBar()
        if sb is not None:
            sb.setValue(sb.maximum())

    def _clear_logs(self) -> None:
        self._log_entries.clear()
        self.log_text.clear()

    def _export_logs(self) -> None:
        default_name = f"autoscript_log_{datetime.now().strftime('%Y%m%d_%H%M%S')}.log"
        save_path, _ = QFileDialog.getSaveFileName(
            self,
            "导出日志",
            default_name,
            "Log Files (*.log *.txt);;All Files (*)",
        )
        if not save_path:
            return
        try:
            Path(save_path).write_text(self.log_text.toPlainText() + "\n", encoding="utf-8")
            self.status_bar.showMessage(f"日志已导出: {save_path}", 4000)
        except OSError as exc:
            QMessageBox.critical(self, "导出失败", str(exc))

    # =========================================================================
    # Runtime timer, tray, and clean shutdown
    # =========================================================================

    def _update_runtime(self) -> None:
        if self.active_instance_name not in self.instances:
            self.runtime_label.setText("00:00:00")
            return
        started = self._active().started_at
        if started is None:
            self.runtime_label.setText("00:00:00")
            return
        total = max(0, int((datetime.now() - started).total_seconds()))
        h, rem = divmod(total, 3600)
        m, s = divmod(rem, 60)
        self.runtime_label.setText(f"{h:02d}:{m:02d}:{s:02d}")

    def _on_min_to_tray_toggled(self, checked: bool) -> None:
        self._minimize_to_tray = checked

    def _hide_to_tray(self) -> None:
        if self.tray_icon is not None and self.tray_icon.isVisible():
            self.hide()
            self.tray_icon.showMessage(
                "AutoScriptEngine",
                "程序已最小化到系统托盘，任务将继续在后台运行。",
                QSystemTrayIcon.Information,
                2500,
            )
        else:
            self.showMinimized()

    def _restore_from_tray(self) -> None:
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def _on_tray_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason in (QSystemTrayIcon.Trigger, QSystemTrayIcon.DoubleClick):
            if self.isHidden():
                self._restore_from_tray()
            else:
                self.raise_()
                self.activateWindow()

    def _quit_application(self) -> None:
        self._force_quit = True
        self.close()
        app = QApplication.instance()
        if app is not None:
            app.quit()

    def closeEvent(self, event: Any) -> None:
        if (
            self._minimize_to_tray
            and not self._force_quit
            and self.tray_icon is not None
            and self.tray_icon.isVisible()
        ):
            event.ignore()
            self._hide_to_tray()
            return

        # Clean shutdown: stop timers, scheduler, playlists, tasks, capture threads, tray, engine
        self._closing = True
        self.runtime_timer.stop()
        self.schedule_manager.stop()
        self.playlist_runner.stop_all()

        for item in self.instances.values():
            item.preview_running = False
            try:
                item.save_config()
            except Exception:
                pass
            if item.bridge.is_running():
                item.bridge.stop()
            if engine is not None and hasattr(engine, "stop_capture"):
                try:
                    engine.stop_capture(str(item.config_path))
                except Exception:
                    pass

        if self.tray_icon is not None:
            self.tray_icon.hide()

        if engine is not None and hasattr(engine, "shutdown"):
            try:
                engine.shutdown()
            except Exception:
                pass

        super().closeEvent(event)


def main() -> None:
    app = QApplication(sys.argv)
    app.setApplicationName("AutoScriptEngine")
    apply_theme(app, "dark")
    win = MainWindow()
    win.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
