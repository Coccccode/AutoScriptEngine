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
from typing import Any, Callable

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
    QFrame,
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
        self._workers: list[threading.Thread] = []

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

        # Import legacy profiles once, then use the selected profile directory.
        discovered = InstanceState.discover_all()
        for name, cfg_path in discovered:
            try:
                state = self._create_instance(name, cfg_path)
            except (OSError, ValueError) as exc:
                self._append_log(f"[ERROR] 已跳过无效配置 {cfg_path}: {exc}")
                continue
            self.schedule_manager.set_schedule(state.name, state.schedule)
        if not self.instances:
            raise ValueError(f"没有可用的实例配置，请检查 {discovered[0][1].parent}，原文件已保留。")
        self.active_instance_name = next(iter(self.instances))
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
        if len(self.instances) > 1:
            self._append_log(f"[INFO] 已自动加载 {len(self.instances)} 个实例配置")

        QTimer.singleShot(0, self._finish_startup)

    # =========================================================================
    # UI construction
    # =========================================================================

    def _make_card(self) -> tuple[QFrame, QVBoxLayout]:
        card = QFrame()
        card.setObjectName("card")
        lay = QVBoxLayout(card)
        lay.setContentsMargins(14, 12, 14, 12)
        lay.setSpacing(10)
        return card, lay

    def _make_section_label(self, text: str) -> QLabel:
        lbl = QLabel(text)
        lbl.setObjectName("sectionTitle")
        return lbl

    def _build_ui(self) -> None:
        central = QWidget(self)
        self.setCentralWidget(central)
        shell = QHBoxLayout(central)
        shell.setContentsMargins(0, 0, 0, 0)
        shell.setSpacing(0)

        # =====================================================================
        # Left macOS Sidebar
        # =====================================================================
        sidebar = QFrame()
        sidebar.setObjectName("sidebar")
        sidebar.setFixedWidth(226)
        sb = QVBoxLayout(sidebar)
        sb.setContentsMargins(12, 14, 12, 12)
        sb.setSpacing(6)

        brand_row = QHBoxLayout()
        brand_row.setSpacing(8)
        brand_col = QVBoxLayout()
        brand_col.setSpacing(1)
        brand_title = QLabel("AutoScriptEngine")
        brand_title.setObjectName("brandTitle")
        brand_sub = QLabel(f"v2 · {platform.system()}")
        brand_sub.setObjectName("brandSub")
        brand_col.addWidget(brand_title)
        brand_col.addWidget(brand_sub)
        brand_row.addLayout(brand_col)
        brand_row.addStretch(1)
        sb.addLayout(brand_row)
        sb.addSpacing(10)

        # Instances header + add button
        inst_hdr = QHBoxLayout()
        inst_lbl = QLabel("实例列表")
        inst_lbl.setObjectName("sidebarSection")
        self.add_instance_btn = QPushButton("+ 新增")
        set_button_style(self.add_instance_btn, "subtle")
        self.add_instance_btn.setFixedHeight(24)
        self.add_instance_btn.clicked.connect(self._add_instance)
        inst_hdr.addWidget(inst_lbl)
        inst_hdr.addStretch(1)
        inst_hdr.addWidget(self.add_instance_btn)
        sb.addLayout(inst_hdr)

        self.sidebar_instances = QListWidget()
        self.sidebar_instances.setObjectName("sidebarInstances")
        self.sidebar_instances.setContextMenuPolicy(Qt.CustomContextMenu)
        self.sidebar_instances.currentRowChanged.connect(self._on_instance_tab_changed)
        self.sidebar_instances.customContextMenuRequested.connect(self._on_tab_context_menu)
        sb.addWidget(self.sidebar_instances, 1)

        # Workspace navigation section
        tools_lbl = QLabel("工具与配置")
        tools_lbl.setObjectName("sidebarSection")
        sb.addWidget(tools_lbl)

        self.editor_btn = QPushButton("  可视化流程编辑器")
        set_button_style(self.editor_btn, "sidebarNav")
        self.editor_btn.clicked.connect(self._open_workflow_editor)
        sb.addWidget(self.editor_btn)

        self.playlist_btn = QPushButton("  任务队列与定时")
        set_button_style(self.playlist_btn, "sidebarNav")
        self.playlist_btn.clicked.connect(self._open_playlist)
        sb.addWidget(self.playlist_btn)

        self.plugins_btn = QPushButton("  插件管理与热重载")
        set_button_style(self.plugins_btn, "sidebarNav")
        self.plugins_btn.clicked.connect(self._open_plugins)
        sb.addWidget(self.plugins_btn)

        self.settings_btn = QPushButton("  实例设置")
        set_button_style(self.settings_btn, "sidebarNav")
        self.settings_btn.clicked.connect(self._open_settings)
        sb.addWidget(self.settings_btn)

        self.theme_btn = QPushButton("  切换亮色外观")
        set_button_style(self.theme_btn, "sidebarNav")
        self.theme_btn.clicked.connect(self._toggle_theme)
        sb.addWidget(self.theme_btn)

        shell.addWidget(sidebar)

        # =====================================================================
        # Right Main Content Area (Top Header Bar + 2-Column Card Grid)
        # =====================================================================
        main_pane = QWidget()
        main_layout = QVBoxLayout(main_pane)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(0)
        shell.addWidget(main_pane, 1)

        # ---- Unified macOS Top Header Bar ----
        top_bar = QFrame()
        top_bar.setObjectName("topBar")
        top_bar.setFixedHeight(58)
        tb = QHBoxLayout(top_bar)
        tb.setContentsMargins(18, 8, 18, 8)
        tb.setSpacing(10)

        self.instance_title = QLabel("实例1")
        self.instance_title.setObjectName("instanceTitle")
        tb.addWidget(self.instance_title)

        self.device_status = QLabel("离线")
        set_badge_style(self.device_status, "muted")
        tb.addWidget(self.device_status)

        self.validation_badge = QPushButton("未校验")
        self.validation_badge.setCursor(Qt.PointingHandCursor)
        set_badge_style(self.validation_badge, "muted")
        self.validation_badge.clicked.connect(self._show_validation_details)
        tb.addWidget(self.validation_badge)

        self.schedule_badge = QLabel("未定时")
        set_badge_style(self.schedule_badge, "muted")
        tb.addWidget(self.schedule_badge)

        tb.addStretch(1)

        self.playlist_status_label = QLabel("")
        self.playlist_status_label.setObjectName("mutedLabel")
        tb.addWidget(self.playlist_status_label)

        self.runtime_label = QLabel("00:00:00")
        self.runtime_label.setObjectName("runtimeClock")
        tb.addWidget(self.runtime_label)

        self.start_btn = QPushButton("启动")
        set_button_style(self.start_btn, "primary")
        self.start_btn.setMinimumWidth(78)
        self.start_btn.clicked.connect(lambda _checked=False: self._start_task())

        self.pause_btn = QPushButton("暂停")
        set_button_style(self.pause_btn, "warning")
        self.pause_btn.setEnabled(False)
        self.pause_btn.clicked.connect(self._toggle_pause_task)

        self.stop_btn = QPushButton("停止")
        set_button_style(self.stop_btn, "danger")
        self.stop_btn.setEnabled(False)
        self.stop_btn.clicked.connect(self._stop_task)

        tb.addWidget(self.start_btn)
        self.debug_btn = QPushButton("调试")
        self.debug_btn.setToolTip("入口暂停，继续运行到下一断点")
        self.debug_btn.clicked.connect(lambda: self._start_task(debug=True))
        tb.addWidget(self.debug_btn)
        tb.addWidget(self.pause_btn)
        self.pause_btn.setToolTip("暂停或继续 (F5)")
        self.step_btn = QPushButton("单步 F10")
        self.step_btn.setShortcut("F10")
        self.step_btn.clicked.connect(self._step_once)
        tb.addWidget(self.step_btn)
        tb.addWidget(self.stop_btn)
        main_layout.addWidget(top_bar)

        # ---- Main Canvas Container ----
        content_wrap = QWidget()
        cw = QVBoxLayout(content_wrap)
        cw.setContentsMargins(14, 14, 14, 12)
        cw.setSpacing(12)
        main_layout.addWidget(content_wrap, 1)

        body = QSplitter(Qt.Horizontal)
        body.setChildrenCollapsible(False)
        cw.addWidget(body, 1)

        left = QWidget()
        left_layout = QVBoxLayout(left)
        left_layout.setContentsMargins(0, 0, 0, 0)
        left_layout.setSpacing(12)
        body.addWidget(left)

        right = QSplitter(Qt.Vertical)
        right.setChildrenCollapsible(False)
        body.addWidget(right)
        body.setStretchFactor(0, 0)
        body.setStretchFactor(1, 1)
        body.setSizes([380, 920])

        # ---- Left Card 1: Device + Task Selector ----
        dev_task_card, dtl = self._make_card()

        dev_hdr = QHBoxLayout()
        dev_hdr.addWidget(self._make_section_label("设备连接"))
        dev_hdr.addStretch(1)
        self.refresh_devices_btn = QPushButton("刷新")
        set_button_style(self.refresh_devices_btn, "subtle")
        self.refresh_devices_btn.clicked.connect(self._refresh_devices_async)
        dev_hdr.addWidget(self.refresh_devices_btn)
        dtl.addLayout(dev_hdr)

        self.device_name = QLabel("未选择设备")
        self.device_name.setObjectName("mutedLabel")
        self.device_name.setWordWrap(True)
        dtl.addWidget(self.device_name)

        dev_row = QHBoxLayout()
        dev_row.setSpacing(8)
        self.device_candidate = QComboBox()
        self.device_candidate.currentTextChanged.connect(self._remember_candidate)
        self.toggle_device_btn = QPushButton("连接")
        set_button_style(self.toggle_device_btn, "primary")
        self.toggle_device_btn.setFixedWidth(74)
        self.toggle_device_btn.clicked.connect(self._toggle_device)
        dev_row.addWidget(self.device_candidate, 1)
        dev_row.addWidget(self.toggle_device_btn)
        dtl.addLayout(dev_row)

        dtl.addSpacing(4)
        task_hdr = QHBoxLayout()
        task_hdr.addWidget(self._make_section_label("任务流程"))
        task_hdr.addStretch(1)
        self.refresh_tasks_btn = QPushButton("刷新")
        set_button_style(self.refresh_tasks_btn, "subtle")
        self.refresh_tasks_btn.clicked.connect(self._refresh_tasks)
        quick_edit_btn = QPushButton("编辑流程图")
        set_button_style(quick_edit_btn, "subtle")
        quick_edit_btn.clicked.connect(self._open_workflow_editor)
        task_hdr.addWidget(self.refresh_tasks_btn)
        task_hdr.addWidget(quick_edit_btn)
        dtl.addLayout(task_hdr)

        self.task_combo = QComboBox()
        self.task_combo.currentTextChanged.connect(self._on_task_selected)
        dtl.addWidget(self.task_combo)

        step_bar = QHBoxLayout()
        step_bar.setSpacing(8)
        self.run_from_step_btn = QPushButton("从选中步骤运行")
        self.run_from_step_btn.clicked.connect(self._run_from_selected_step)
        self.test_step_btn = QPushButton("测试选中步骤")
        self.test_step_btn.clicked.connect(self._test_selected_step)
        step_bar.addWidget(self.run_from_step_btn)
        step_bar.addWidget(self.test_step_btn)
        dtl.addLayout(step_bar)

        left_layout.addWidget(dev_task_card)

        # ---- Left Card 2: Steps list ----
        steps_card, steps_layout = self._make_card()
        steps_layout.addWidget(self._make_section_label("执行步骤 · 实时高亮"))
        self.task_meta_label = QLabel("")
        self.task_meta_label.setObjectName("mutedLabel")
        self.task_meta_label.setWordWrap(True)
        steps_layout.addWidget(self.task_meta_label)
        self.task_steps = QListWidget()
        steps_layout.addWidget(self.task_steps, 1)
        left_layout.addWidget(steps_card, 1)

        # ---- Right Card 1: Interactive PreviewCanvas ----
        preview_card, pg = self._make_card()
        p_hdr = QHBoxLayout()
        p_hdr.addWidget(self._make_section_label("实时画面预览"))
        p_hdr.addStretch(1)
        self.coord_hud = QLabel("x=---, y=---  (0.000, 0.000)")
        self.coord_hud.setObjectName("coordHud")
        p_hdr.addWidget(self.coord_hud)
        pg.addLayout(p_hdr)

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

        self.copy_roi_btn = QPushButton("复制 ROI")
        self.copy_roi_btn.clicked.connect(self._copy_roi_json)

        self.save_tpl_btn = QPushButton("保存模板")
        self.save_tpl_btn.clicked.connect(self._save_roi_template)

        self.clear_overlay_btn = QPushButton("清除标注")
        set_button_style(self.clear_overlay_btn, "subtle")
        self.clear_overlay_btn.clicked.connect(self._clear_canvas_annotations)

        preview_bar.addWidget(self.preview_once_btn)
        preview_bar.addWidget(self.preview_toggle_btn)
        preview_bar.addWidget(self.roi_mode_btn)
        preview_bar.addWidget(self.copy_roi_btn)
        preview_bar.addWidget(self.save_tpl_btn)
        preview_bar.addStretch(1)
        preview_bar.addWidget(self.clear_overlay_btn)
        pg.addLayout(preview_bar)
        right.addWidget(preview_card)

        # ---- Right Card 2: Console Log ----
        log_card, lg = self._make_card()
        log_filter_bar = QHBoxLayout()
        log_filter_bar.setSpacing(6)
        log_filter_bar.addWidget(self._make_section_label("控制台日志"))
        log_filter_bar.addSpacing(8)

        self.log_scope_combo = QComboBox()
        self.log_scope_combo.addItem("全部实例", "all")
        self.log_scope_combo.addItem("当前实例", "current")
        self.log_scope_combo.currentIndexChanged.connect(self._rebuild_log_view)

        self.log_level_combo = QComboBox()
        self.log_level_combo.addItems(["ALL", "INFO", "WARN", "ERROR"])
        self.log_level_combo.currentTextChanged.connect(self._rebuild_log_view)

        self.log_search = QLineEdit()
        self.log_search.setObjectName("searchField")
        self.log_search.setPlaceholderText("搜索日志...")
        self.log_search.setClearButtonEnabled(True)
        self.log_search.textChanged.connect(self._rebuild_log_view)

        self.log_clear_btn = QPushButton("清空")
        set_button_style(self.log_clear_btn, "subtle")
        self.log_clear_btn.clicked.connect(self._clear_logs)

        self.log_export_btn = QPushButton("导出")
        set_button_style(self.log_export_btn, "subtle")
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
        right.addWidget(log_card)

        right.setStretchFactor(0, 3)
        right.setStretchFactor(1, 2)
        right.setSizes([540, 290])

        self.status_bar = QStatusBar()
        self.setStatusBar(self.status_bar)

        # ---- Menu bar (kept clean and native) ----
        file_menu = self.menuBar().addMenu("文件")
        save_action = QAction("保存当前实例配置", self)
        save_action.triggered.connect(self._save_active_config)
        file_menu.addAction(save_action)

        editor_action = QAction("打开可视化流程编辑器...", self)
        editor_action.triggered.connect(self._open_workflow_editor)
        file_menu.addAction(editor_action)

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

        theme_action = QAction("切换暗色 / 亮色外观", self)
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
        self.theme_btn.setText("  切换亮色外观" if self._theme_name == "dark" else "  切换暗色外观")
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
        self.active_instance_name = name
        self._rebuild_pill_bar()
        self._sync_instance_ui()
        self._append_log(f"[INFO] 已创建新实例: {name} ({cfg_path.name})")

    def _on_tab_context_menu(self, pos: QPoint) -> None:
        item = self.sidebar_instances.itemAt(pos)
        if item is None:
            return
        row = self.sidebar_instances.row(item)
        name = item.data(Qt.UserRole) or item.text()
        menu = QMenu(self)
        rename_act = menu.addAction("重命名实例...")
        delete_act = menu.addAction("删除实例")
        delete_act.setEnabled(len(self.instances) > 1)

        chosen = menu.exec(self.sidebar_instances.mapToGlobal(pos))
        if chosen == rename_act:
            self._rename_instance(row, name)
        elif chosen == delete_act:
            self._delete_instance(row, name)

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

        rebuilt: dict[str, InstanceState] = {}
        for k, v in self.instances.items():
            rebuilt[cleaned if k == old_name else k] = v
        self.instances = rebuilt
        state.rename(cleaned)
        self.schedule_manager.rename_instance(old_name, cleaned)
        self.playlist_runner.rename_instance(old_name, cleaned)

        if self.active_instance_name == old_name:
            self.active_instance_name = cleaned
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
        state.bridge.join()
        if engine is not None and hasattr(engine, "stop_capture"):
            try:
                engine.stop_capture(str(state.config_path))
            except Exception:
                pass

        self.schedule_manager.remove_instance(name)
        del self.instances[name]
        state.delete_config_file()

        names = list(self.instances.keys())
        new_idx = min(max(0, tab_index), len(names) - 1)
        self.active_instance_name = names[new_idx]

        self._rebuild_pill_bar()
        self._sync_instance_ui()
        self._append_log(f"[INFO] 已删除实例: {name}")

    def _instance_status_state(self, item: InstanceState) -> str:
        if item.bridge.is_running():
            return "paused" if (item.paused or item.bridge.is_paused()) else "running"
        return "idle"

    def _rebuild_pill_bar(self) -> None:
        palette = get_palette(self._theme_name)
        dot_colors = {
            "running": palette["dot_running"],
            "paused": palette["dot_paused"],
            "idle": palette["dot_idle"],
        }
        status_names = {"running": "运行中", "paused": "已暂停", "idle": "空闲"}

        self.sidebar_instances.blockSignals(True)
        self.sidebar_instances.clear()
        active_row = 0
        for idx, (name, state) in enumerate(self.instances.items()):
            st = self._instance_status_state(state)
            li = QListWidgetItem(_make_dot_icon(dot_colors[st]), name)
            li.setData(Qt.UserRole, name)
            li.setToolTip(f"{name} · {status_names[st]} ({state.config_path.name})")
            self.sidebar_instances.addItem(li)
            if name == self.active_instance_name:
                active_row = idx
        if self.sidebar_instances.count() > 0:
            self.sidebar_instances.setCurrentRow(active_row)
        self.sidebar_instances.blockSignals(False)
        if hasattr(self, "instance_title"):
            self.instance_title.setText(self.active_instance_name or "AutoScriptEngine")

    def _on_instance_tab_changed(self, row: int) -> None:
        if row < 0:
            return
        li = self.sidebar_instances.item(row)
        if li is None:
            return
        name = li.data(Qt.UserRole) or li.text()
        if name not in self.instances or name == self.active_instance_name:
            return
        if self.active_instance_name in self.instances:
            try:
                self.instances[self.active_instance_name].save_config()
            except (OSError, ValueError) as exc:
                self._append_log(f"[ERROR] 保存配置失败: {exc}", instance=self.active_instance_name)
        self.active_instance_name = name
        self.instance_title.setText(name)
        self._sync_instance_ui()
        if self.log_scope_combo.currentData() == "current":
            self._rebuild_log_view()

    def _show_validation_details(self) -> None:
        ok, errors, warnings = self._last_validation
        if ok and not warnings:
            QMessageBox.information(self, "任务校验通过", "当前任务 JSON 结构合法，所有引用的模板图片也均已就位。")
            return
        parts: list[str] = []
        if errors:
            parts.append(f"【{len(errors)} 个错误 — 需修复后才能正常运行】")
            parts.extend(f"• {e}" for e in errors)
            parts.append("")
        if warnings:
            parts.append(
                f"【{len(warnings)} 个警告 — JSON 结构合法，但以下本地模板 PNG 尚未放置】\n"
                "提示：可在右侧实时预览中点击「框选 ROI」→「保存模板」直接截取对应图片："
            )
            parts.extend(f"• {w}" for w in warnings[:30])
            if len(warnings) > 30:
                parts.append(f"... 共 {len(warnings)} 项警告")
        QMessageBox.information(self, "任务校验详情", "\n".join(parts))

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
        self.debug_btn.setEnabled(not running)
        self.step_btn.setEnabled(item.bridge.is_running() and paused)
        self.run_from_step_btn.setEnabled(not running)
        self.stop_btn.setEnabled(running)
        self.pause_btn.setEnabled(item.bridge.is_running())
        self.pause_btn.setText("继续" if paused else "暂停")
        self.pause_btn.setShortcut("F5")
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
        elif selected:
            self.task_combo.setCurrentIndex(-1)
            self._append_log(f"[WARN] 找不到任务文件 {selected}，保留原选择", instance=self.active_instance_name)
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
        if isinstance(item.task_data.get("breakpoints"), list) and step_id in item.task_data["breakpoints"]:
            base = "● " + base
        info = item.step_statuses.get(step_id)
        palette = get_palette(self._theme_name)

        if not info:
            li.setToolTip("")
            li.setText(base)
            li.setBackground(QBrush())
            li.setForeground(QBrush(QColor(palette["step_idle_fg"])))
            return

        status = info.get("status", "idle")
        if status in ("running", "paused"):
            li.setText(("Ⅱ " if status == "paused" else "▶ ") + base)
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

        self._start_worker(worker)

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
        values = dlg.values()
        if any(item.config.get(k) != values[k] for k in ("controlMode", "windowName", "targetWindowName", "deviceSerial")):
            item.device = None
        item.config.update(values)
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
        if dlg.debug_requested:
            self._start_task(debug=True)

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
            # Fetch native full resolution (0, 0) so PreviewCanvas coordinates,
            # ROI overlays, and test_step match boxes align 1:1 pixel-for-pixel.
            data = engine.latest_png(cfg_path, 0, 0, 3000)
            if data:
                return bytes(data)
            data = engine.capture_png(cfg_path, 0, 0)
            return bytes(data) if data else None
        if item.config.get("controlMode") == "adb" or item.config.get("captureBackend") == "adb":
            return adb_screenshot_png(
                str(item.config.get("adbPath", "adb")),
                str(item.config.get("deviceSerial", "")),
            )
        return None

    def _save_for_run(self, item: InstanceState) -> bool:
        try:
            item.save_config()
            return True
        except (OSError, ValueError) as exc:
            self._append_log(f"[ERROR] 已阻止运行: {exc}", instance=item.name)
            return False

    def _toggle_preview(self) -> None:
        item = self._active()
        if item.preview_running:
            item.preview_running = False
            if engine is not None:
                engine.stop_capture(str(item.config_path))
            self._sync_preview_button()
            return

        if not self._save_for_run(item):
            return
        if engine is not None:
            try:
                engine.start_capture(str(item.config_path), int(item.config.get("captureFps", 30)))
            except Exception as exc:
                self._append_log(f"[ERROR] 预览启动失败: {exc}", instance=item.name)
                return
        item.preview_running = True
        self._sync_preview_button()
        item.preview_generation += 1
        self._schedule_preview_tick(item, item.preview_generation)

    def _schedule_preview_tick(self, item: InstanceState, generation: int) -> None:
        if (self.instances.get(item.name) is not item or not item.preview_running
                or generation != item.preview_generation or self._closing):
            return
        self._preview_once(item.name)
        QTimer.singleShot(500, lambda: self._schedule_preview_tick(item, generation))

    def _start_worker(self, target: Callable[[], None]) -> None:
        if self._closing:
            return
        self._workers = [w for w in self._workers if w.is_alive()]
        worker = threading.Thread(target=target, daemon=True)
        self._workers.append(worker)
        worker.start()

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
                self.signals.preview_ready.emit(item.name, data, err)

        self._start_worker(worker)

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

        item = self._active()
        full_img = self.preview_canvas.current_image()
        base_width = int(item.config.get("baseWidth", 1280) or 0)
        to_save = crop
        scale_note = ""
        if (
            base_width > 0
            and full_img is not None
            and full_img.width() > 0
            and full_img.width() != base_width
        ):
            scale = base_width / float(full_img.width())
            target_w = max(1, int(round(crop.width() * scale)))
            target_h = max(1, int(round(crop.height() * scale)))
            to_save = crop.scaled(target_w, target_h, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
            scale_note = f" (已按 baseWidth={base_width} 从 {crop.width()}x{crop.height()} 归一化为 {target_w}x{target_h})"

        if to_save.save(save_path, "PNG"):
            self._append_log(f"[INFO] 模板已保存: {save_path}{scale_note}", instance=self.active_instance_name)
            self.status_bar.showMessage(f"模板已保存: {Path(save_path).name}{scale_note}", 4000)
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

    def _start_task(self, entry: str | bool = "", *, debug: bool = False) -> None:
        item = self._active()
        if not item.task_file:
            QMessageBox.warning(self, "未选择任务", "请先选择一个任务 JSON 文件。")
            return
        entry_str = entry if isinstance(entry, str) else ""
        self._launch_single_task(item, item.task_file, entry=entry_str, debug=debug)

    def _launch_single_task(self, item: InstanceState, task_file: str, entry: str = "", *, debug: bool = False) -> None:
        if item.bridge.is_running() or self.playlist_runner.is_running(item.name):
            self._append_log("[WARN] 实例忙，未启动新任务", instance=item.name)
            return
        if debug:
            ok, errors, _ = validate_task(TASKS_DIR / task_file)
            if not ok:
                QMessageBox.warning(self, "调试前请修复任务", "\n".join(errors))
                return
        if not self._save_for_run(item):
            return
        item.step_statuses.clear()
        item.current_step = ""
        item.paused = False
        if item.name == self.active_instance_name:
            self._apply_all_step_styles()
        try:
            item.started_at = datetime.now()
            item.bridge.start(TASKS_DIR / task_file, entry=entry, debug=debug)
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
        if not self._save_for_run(item):
            return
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

    def _step_once(self) -> None:
        item = self._active()
        if item.bridge.step_once():
            item.paused = False
            self._sync_execution_buttons()
            self._rebuild_pill_bar()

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
        try:
            from tools.validate_tasks import merge_project
            task = merge_project(item.task_data, TASKS_DIR / item.task_file)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "项目读取失败", str(exc))
            return
        if not self._save_for_run(item):
            return
        self.test_step_btn.setEnabled(False)
        self._append_log(f"[INFO] 正在测试步骤: {step_id} ...", instance=item.name)
        vars_dict = task.get("vars") if isinstance(task.get("vars"), dict) else {}

        cfg_path = item.config_path

        def worker() -> None:
            res = test_step(cfg_path, step_dict, vars_dict)
            if not self._closing:
                self.signals.test_step_finished.emit(item.name, step_id, res)

        self._start_worker(worker)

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
        for o in result.get("ocr", []) if isinstance(result.get("ocr"), list) else []:
            if isinstance(o, dict) and o.get("bounds"):
                overlays.append(
                    {
                        "kind": "ocr",
                        "bounds": o.get("bounds"),
                        "label": str(o.get("text") or ""),
                        "score": o.get("score"),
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

        if ev_type == "step_paused" and step_id:
            item.current_step = step_id
            item.paused = item.bridge.is_paused()
            item.step_statuses[step_id] = {"status": "paused"}
            self._append_log(f"[DEBUG] 暂停于 {step_id} · 第 {ev.get('attempt', 1)} 次尝试", instance=instance_name)
            if instance_name == self.active_instance_name:
                self._sync_execution_buttons()
                if step_id in self._step_items:
                    self.task_steps.setCurrentItem(self._step_items[step_id])
                    variables = json.dumps(ev.get("variables", {}), indent=2, ensure_ascii=False)
                    self._step_items[step_id].setToolTip("暂停时的变量\n" + variables[:4096])
            self._rebuild_pill_bar()
        elif ev_type in ("transition_matched", "exception_matched", "transition_timeout", "transition_failed"):
            label = {"transition_matched": "正常分支", "exception_matched": "局部异常",
                     "transition_timeout": "等待分支超时", "transition_failed": "分支识别失败"}[ev_type]
            self._append_log(f"[{label}] {step_id or '入口'} → {message} · {elapsed} ms", instance=instance_name)
            return
        elif ev_type in ("recovery_started", "recovery_exhausted"):
            label = "异常恢复" if ev_type == "recovery_started" else "恢复次数已用尽"
            self._append_log(f"[{label}] {message} → {step_id} · {ev.get('action')} · 第 {ev.get('attempt')} 次",
                             instance=instance_name)
            return
        elif ev_type == "step_retry":
            self._append_log(f"[RETRY] {step_id} · {message} 后第 {ev.get('attempt')} 次尝试", instance=instance_name)
        elif ev_type == "watchdog_triggered":
            result = "已处理" if ev.get("ok") else "处理失败"
            self._append_log(f"[Watchdog] {step_id} · {result} {message}", instance=instance_name)
            return
        elif ev_type == "step_started" and step_id:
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
        elif ev_type == "step_failed" and step_id:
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
            except (OSError, ValueError) as exc:
                self._append_log(f"[ERROR] 已保留原配置: {exc}", instance=item.name)
            if item.bridge.is_running():
                item.bridge.stop()
            if engine is not None and hasattr(engine, "stop_capture"):
                try:
                    engine.stop_capture(str(item.config_path))
                except Exception:
                    pass

        for item in self.instances.values():
            item.bridge.join()
        for worker in self._workers:
            worker.join()
        self._workers.clear()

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
    try:
        win = MainWindow()
    except (OSError, ValueError) as exc:
        QMessageBox.critical(None, "加载配置失败", str(exc))
        return
    win.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
