"""Apple / macOS Sequoia-inspired Dark and Light QSS themes for AutoScriptEngine."""

from __future__ import annotations

from PySide6.QtWidgets import QApplication, QPushButton, QWidget


THEME_PALETTES: dict[str, dict[str, str]] = {
    "dark": {
        "bg": "#18181A",
        "sidebar": "#1E1E20",
        "surface": "#262629",
        "surface_alt": "#1D1D20",
        "border": "#343438",
        "text": "#F5F5F7",
        "muted": "#98989D",
        "accent": "#0A84FF",
        "log_debug": "#8E8E93",
        "log_info": "#E5E5EA",
        "log_warn": "#FFD60A",
        "log_error": "#FF6961",
        "log_success": "#30D158",
        "step_running_bg": "#153257",
        "step_running_fg": "#B8DCFF",
        "step_matched_bg": "#143825",
        "step_matched_fg": "#A8F0C0",
        "step_failed_bg": "#481B1D",
        "step_failed_fg": "#FFC2C0",
        "step_idle_fg": "#E5E5EA",
        "dot_running": "#30D158",
        "dot_paused": "#FF9F0A",
        "dot_idle": "#636366",
        "graph_bg": "#161618",
        "graph_grid": "#26262A",
    },
    "light": {
        "bg": "#F5F5F7",
        "sidebar": "#ECECEF",
        "surface": "#FFFFFF",
        "surface_alt": "#F2F2F7",
        "border": "#E2E2E7",
        "text": "#1D1D1F",
        "muted": "#6E6E73",
        "accent": "#007AFF",
        "log_debug": "#8E8E93",
        "log_info": "#1D1D1F",
        "log_warn": "#B25000",
        "log_error": "#D70015",
        "log_success": "#1B8A3D",
        "step_running_bg": "#E1F0FF",
        "step_running_fg": "#0055B8",
        "step_matched_bg": "#E3F7E9",
        "step_matched_fg": "#136C31",
        "step_failed_bg": "#FFE5E5",
        "step_failed_fg": "#B8141A",
        "step_idle_fg": "#1D1D1F",
        "dot_running": "#34C759",
        "dot_paused": "#FF9500",
        "dot_idle": "#AEAEB2",
        "graph_bg": "#F2F2F5",
        "graph_grid": "#DCDCE2",
    },
}


DARK_QSS = """
QMainWindow, QDialog {
    background-color: #18181A;
    color: #F5F5F7;
}

QWidget {
    color: #F5F5F7;
    font-family: "SF Pro Text", "PingFang SC", "Noto Sans CJK SC", "Microsoft YaHei UI", "Ubuntu", sans-serif;
    font-size: 13px;
}

/* ---- Menu Bar (minimal) ---- */
QMenuBar {
    background-color: #18181A;
    border-bottom: 1px solid #2A2A2E;
    padding: 2px 8px;
    color: #AEAEB2;
}
QMenuBar::item {
    background: transparent;
    padding: 4px 10px;
    border-radius: 6px;
}
QMenuBar::item:selected {
    background-color: #2C2C30;
    color: #F5F5F7;
}

QMenu {
    background-color: #262629;
    border: 1px solid #3A3A3F;
    border-radius: 10px;
    padding: 5px;
}
QMenu::item {
    padding: 6px 18px;
    border-radius: 6px;
}
QMenu::item:selected {
    background-color: #0A84FF;
    color: #FFFFFF;
}
QMenu::separator {
    height: 1px;
    background: #38383D;
    margin: 4px 8px;
}

/* ---- macOS Sidebar ---- */
QFrame#sidebar {
    background-color: #1E1E20;
    border-right: 1px solid #2C2C30;
}

QLabel#brandTitle {
    font-size: 15px;
    font-weight: 700;
    color: #F5F5F7;
    letter-spacing: -0.2px;
}
QLabel#brandSub {
    font-size: 11px;
    color: #8E8E93;
}
QLabel#sidebarSection {
    font-size: 11px;
    font-weight: 600;
    color: #8E8E93;
    padding: 4px 4px 2px 4px;
}

QListWidget#sidebarInstances {
    background: transparent;
    border: none;
    outline: none;
    padding: 0px;
}
QListWidget#sidebarInstances::item {
    padding: 8px 10px;
    border-radius: 8px;
    margin: 1px 0px;
    color: #D1D1D6;
}
QListWidget#sidebarInstances::item:hover {
    background-color: #2A2A2E;
    color: #FFFFFF;
}
QListWidget#sidebarInstances::item:selected {
    background-color: rgba(10, 132, 255, 0.22);
    color: #FFFFFF;
    font-weight: 600;
}

QPushButton[btnStyle="sidebarNav"] {
    background-color: transparent;
    color: #D1D1D6;
    border: none;
    border-radius: 8px;
    padding: 7px 10px;
    text-align: left;
    font-weight: 500;
}
QPushButton[btnStyle="sidebarNav"]:hover {
    background-color: #2A2A2E;
    color: #FFFFFF;
}
QPushButton[btnStyle="sidebarNav"]:pressed {
    background-color: #343438;
}

/* ---- Top Header Bar ---- */
QFrame#topBar {
    background-color: #18181A;
    border-bottom: 1px solid #2A2A2E;
}
QLabel#instanceTitle {
    font-size: 18px;
    font-weight: 700;
    color: #F5F5F7;
}
QLabel#runtimeClock {
    font-family: "SF Mono", "JetBrains Mono", "Ubuntu Mono", "Consolas", monospace;
    font-size: 13px;
    font-weight: 600;
    color: #AEAEB2;
    background-color: #242427;
    border: 1px solid #343438;
    border-radius: 8px;
    padding: 5px 10px;
}

/* ---- Apple Elevated Surface Cards ---- */
QFrame#card {
    background-color: #242427;
    border: 1px solid #323236;
    border-radius: 14px;
}
QLabel#sectionTitle {
    font-size: 12px;
    font-weight: 600;
    color: #98989D;
}
QLabel#mutedLabel {
    font-size: 12px;
    color: #8E8E93;
}

/* Clean GroupBox for secondary dialogs */
QGroupBox {
    background-color: #242427;
    border: 1px solid #323236;
    border-radius: 12px;
    margin-top: 14px;
    padding: 14px 12px 12px 12px;
    font-weight: 600;
    color: #98989D;
}
QGroupBox::title {
    subcontrol-origin: margin;
    subcontrol-position: top left;
    left: 14px;
    padding: 0 6px;
    color: #AEAEB2;
    background-color: #242427;
}

/* ---- Status Badges (Soft Apple Tints) ---- */
QLabel[badge="ok"], QPushButton[badge="ok"] {
    background-color: rgba(48, 209, 88, 0.16);
    color: #5CE07E;
    border: 1px solid rgba(48, 209, 88, 0.32);
    border-radius: 11px;
    padding: 3px 10px;
    font-weight: 600;
    font-size: 11px;
}
QLabel[badge="warn"], QPushButton[badge="warn"] {
    background-color: rgba(255, 159, 10, 0.16);
    color: #FFB84D;
    border: 1px solid rgba(255, 159, 10, 0.34);
    border-radius: 11px;
    padding: 3px 10px;
    font-weight: 600;
    font-size: 11px;
}
QPushButton[badge="warn"]:hover {
    background-color: rgba(255, 159, 10, 0.26);
}
QLabel[badge="error"], QPushButton[badge="error"] {
    background-color: rgba(255, 69, 58, 0.18);
    color: #FF8078;
    border: 1px solid rgba(255, 69, 58, 0.36);
    border-radius: 11px;
    padding: 3px 10px;
    font-weight: 600;
    font-size: 11px;
}
QLabel[badge="muted"], QPushButton[badge="muted"] {
    background-color: #2E2E32;
    color: #98989D;
    border: 1px solid #3C3C42;
    border-radius: 11px;
    padding: 3px 10px;
    font-size: 11px;
}

/* ---- Buttons (Calm Apple Hierarchy) ---- */
QPushButton {
    background-color: #323236;
    color: #F5F5F7;
    border: 1px solid #424247;
    border-radius: 8px;
    padding: 6px 13px;
    font-weight: 500;
}
QPushButton:hover {
    background-color: #3D3D42;
    border-color: #525258;
}
QPushButton:pressed {
    background-color: #2A2A2E;
}
QPushButton:disabled {
    background-color: #252528;
    color: #636366;
    border-color: #303034;
}
QPushButton:checked {
    background-color: rgba(10, 132, 255, 0.25);
    color: #66B2FF;
    border-color: #0A84FF;
}

QPushButton[btnStyle="primary"] {
    background-color: #0A84FF;
    color: #FFFFFF;
    border: 1px solid #1E90FF;
    font-weight: 600;
}
QPushButton[btnStyle="primary"]:hover {
    background-color: #2E96FF;
}
QPushButton[btnStyle="primary"]:pressed {
    background-color: #0071E3;
}
QPushButton[btnStyle="primary"]:disabled {
    background-color: rgba(10, 132, 255, 0.25);
    color: rgba(255, 255, 255, 0.45);
    border-color: transparent;
}

QPushButton[btnStyle="danger"] {
    background-color: rgba(255, 69, 58, 0.16);
    color: #FF6961;
    border: 1px solid rgba(255, 69, 58, 0.35);
    font-weight: 600;
}
QPushButton[btnStyle="danger"]:hover {
    background-color: #FF453A;
    color: #FFFFFF;
    border-color: #FF453A;
}
QPushButton[btnStyle="danger"]:disabled {
    background-color: #252528;
    color: #636366;
    border-color: #303034;
}

QPushButton[btnStyle="warning"] {
    background-color: rgba(255, 159, 10, 0.16);
    color: #FFB340;
    border: 1px solid rgba(255, 159, 10, 0.35);
    font-weight: 600;
}
QPushButton[btnStyle="warning"]:hover {
    background-color: #FF9F0A;
    color: #18181A;
    border-color: #FF9F0A;
}
QPushButton[btnStyle="warning"]:disabled {
    background-color: #252528;
    color: #636366;
    border-color: #303034;
}

QPushButton[btnStyle="success"] {
    background-color: rgba(48, 209, 88, 0.16);
    color: #5CE07E;
    border: 1px solid rgba(48, 209, 88, 0.35);
    font-weight: 600;
}
QPushButton[btnStyle="success"]:hover {
    background-color: #30D158;
    color: #111812;
    border-color: #30D158;
}

QPushButton[btnStyle="subtle"] {
    background-color: transparent;
    color: #AEAEB2;
    border: 1px solid transparent;
    border-radius: 7px;
    padding: 5px 9px;
}
QPushButton[btnStyle="subtle"]:hover {
    background-color: #323236;
    color: #F5F5F7;
}

/* ---- Inputs & Lists ---- */
QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox, QTimeEdit {
    background-color: #1B1B1E;
    color: #F5F5F7;
    border: 1px solid #36363B;
    border-radius: 8px;
    padding: 5px 10px;
    selection-background-color: #0A84FF;
}
QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus, QTimeEdit:focus {
    border-color: #0A84FF;
}
QLineEdit#searchField {
    border-radius: 14px;
    padding: 5px 12px;
}

QComboBox::drop-down {
    border: none;
    width: 24px;
}
QComboBox QAbstractItemView {
    background-color: #262629;
    color: #F5F5F7;
    border: 1px solid #3E3E44;
    border-radius: 8px;
    padding: 4px;
    selection-background-color: #0A84FF;
    selection-color: #FFFFFF;
}

QListWidget, QTreeWidget, QTableWidget {
    background-color: #1B1B1E;
    border: 1px solid #2F2F34;
    border-radius: 10px;
    padding: 4px;
    outline: none;
}
QListWidget::item {
    padding: 7px 10px;
    border-radius: 7px;
    margin: 1px 0;
}
QListWidget::item:hover {
    background-color: #2A2A2F;
}
QListWidget::item:selected {
    background-color: rgba(10, 132, 255, 0.25);
    color: #FFFFFF;
}

QPlainTextEdit {
    background-color: #1B1B1E;
    color: #E5E5EA;
    border: 1px solid #2F2F34;
    border-radius: 10px;
    padding: 6px;
}
QPlainTextEdit#logView {
    background-color: #141416;
    color: #E5E5EA;
    border: 1px solid #2C2C30;
    border-radius: 10px;
    font-family: "SF Mono", "JetBrains Mono", "Ubuntu Mono", "Consolas", monospace;
    font-size: 12px;
    padding: 6px 8px;
    selection-background-color: #0A84FF;
}

QLabel#coordHud {
    font-family: "SF Mono", "JetBrains Mono", "Ubuntu Mono", "Consolas", monospace;
    font-size: 11px;
    color: #98989D;
    background-color: #1B1B1E;
    border: 1px solid #303035;
    border-radius: 7px;
    padding: 4px 10px;
}

/* ---- Tabs (for dialogs & workflow editor) ---- */
QTabBar::tab {
    background-color: transparent;
    color: #98989D;
    border: none;
    border-bottom: 2px solid transparent;
    padding: 7px 14px;
    margin-right: 4px;
    font-weight: 500;
}
QTabBar::tab:selected {
    color: #F5F5F7;
    border-bottom: 2px solid #0A84FF;
    font-weight: 600;
}
QTabBar::tab:hover:!selected {
    color: #E5E5EA;
}
QTabWidget::pane {
    border: 1px solid #323236;
    border-radius: 10px;
    background-color: #1E1E21;
    padding: 6px;
}

QSplitter::handle {
    background-color: transparent;
    width: 6px;
    height: 6px;
}
QSplitter::handle:hover {
    background-color: rgba(10, 132, 255, 0.35);
    border-radius: 3px;
}

QStatusBar {
    background-color: #18181A;
    border-top: 1px solid #2A2A2E;
    color: #8E8E93;
    font-size: 12px;
}

/* ---- Slim macOS Scrollbars ---- */
QScrollBar:vertical {
    background: transparent;
    width: 7px;
    margin: 2px;
}
QScrollBar::handle:vertical {
    background: rgba(255, 255, 255, 0.16);
    min-height: 28px;
    border-radius: 3px;
}
QScrollBar::handle:vertical:hover {
    background: rgba(255, 255, 255, 0.30);
}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical,
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {
    background: none;
    height: 0px;
}

QScrollBar:horizontal {
    background: transparent;
    height: 7px;
    margin: 2px;
}
QScrollBar::handle:horizontal {
    background: rgba(255, 255, 255, 0.16);
    min-width: 28px;
    border-radius: 3px;
}
QScrollBar::handle:horizontal:hover {
    background: rgba(255, 255, 255, 0.30);
}
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal,
QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal {
    background: none;
    width: 0px;
}

QToolTip {
    background-color: #2C2C30;
    color: #F5F5F7;
    border: 1px solid #44444A;
    padding: 7px 10px;
    border-radius: 8px;
}
"""


LIGHT_QSS = """
QMainWindow, QDialog {
    background-color: #F5F5F7;
    color: #1D1D1F;
}

QWidget {
    color: #1D1D1F;
    font-family: "SF Pro Text", "PingFang SC", "Noto Sans CJK SC", "Microsoft YaHei UI", "Ubuntu", sans-serif;
    font-size: 13px;
}

QMenuBar {
    background-color: #F5F5F7;
    border-bottom: 1px solid #E2E2E7;
    padding: 2px 8px;
    color: #6E6E73;
}
QMenuBar::item {
    background: transparent;
    padding: 4px 10px;
    border-radius: 6px;
}
QMenuBar::item:selected {
    background-color: #E5E5EA;
    color: #1D1D1F;
}

QMenu {
    background-color: #FFFFFF;
    border: 1px solid #D8D8DF;
    border-radius: 10px;
    padding: 5px;
}
QMenu::item {
    padding: 6px 18px;
    border-radius: 6px;
}
QMenu::item:selected {
    background-color: #007AFF;
    color: #FFFFFF;
}
QMenu::separator {
    height: 1px;
    background: #E5E5EA;
    margin: 4px 8px;
}

QFrame#sidebar {
    background-color: #ECECEF;
    border-right: 1px solid #DCDCE2;
}

QLabel#brandTitle {
    font-size: 15px;
    font-weight: 700;
    color: #1D1D1F;
    letter-spacing: -0.2px;
}
QLabel#brandSub {
    font-size: 11px;
    color: #6E6E73;
}
QLabel#sidebarSection {
    font-size: 11px;
    font-weight: 600;
    color: #6E6E73;
    padding: 4px 4px 2px 4px;
}

QListWidget#sidebarInstances {
    background: transparent;
    border: none;
    outline: none;
    padding: 0px;
}
QListWidget#sidebarInstances::item {
    padding: 8px 10px;
    border-radius: 8px;
    margin: 1px 0px;
    color: #3A3A3C;
}
QListWidget#sidebarInstances::item:hover {
    background-color: rgba(0, 0, 0, 0.05);
    color: #1D1D1F;
}
QListWidget#sidebarInstances::item:selected {
    background-color: rgba(0, 122, 255, 0.14);
    color: #0055B8;
    font-weight: 600;
}

QPushButton[btnStyle="sidebarNav"] {
    background-color: transparent;
    color: #3A3A3C;
    border: none;
    border-radius: 8px;
    padding: 7px 10px;
    text-align: left;
    font-weight: 500;
}
QPushButton[btnStyle="sidebarNav"]:hover {
    background-color: rgba(0, 0, 0, 0.06);
    color: #1D1D1F;
}

QFrame#topBar {
    background-color: #F5F5F7;
    border-bottom: 1px solid #E2E2E7;
}
QLabel#instanceTitle {
    font-size: 18px;
    font-weight: 700;
    color: #1D1D1F;
}
QLabel#runtimeClock {
    font-family: "SF Mono", "JetBrains Mono", "Ubuntu Mono", "Consolas", monospace;
    font-size: 13px;
    font-weight: 600;
    color: #48484A;
    background-color: #FFFFFF;
    border: 1px solid #DEDEE4;
    border-radius: 8px;
    padding: 5px 10px;
}

QFrame#card {
    background-color: #FFFFFF;
    border: 1px solid #E5E5EA;
    border-radius: 14px;
}
QLabel#sectionTitle {
    font-size: 12px;
    font-weight: 600;
    color: #6E6E73;
}
QLabel#mutedLabel {
    font-size: 12px;
    color: #8E8E93;
}

QGroupBox {
    background-color: #FFFFFF;
    border: 1px solid #E5E5EA;
    border-radius: 12px;
    margin-top: 14px;
    padding: 14px 12px 12px 12px;
    font-weight: 600;
    color: #6E6E73;
}
QGroupBox::title {
    subcontrol-origin: margin;
    subcontrol-position: top left;
    left: 14px;
    padding: 0 6px;
    color: #6E6E73;
    background-color: #FFFFFF;
}

QLabel[badge="ok"], QPushButton[badge="ok"] {
    background-color: #E3F7E9;
    color: #136C31;
    border: 1px solid #B5E6C4;
    border-radius: 11px;
    padding: 3px 10px;
    font-weight: 600;
    font-size: 11px;
}
QLabel[badge="warn"], QPushButton[badge="warn"] {
    background-color: #FFF4E0;
    color: #A65200;
    border: 1px solid #FFD89B;
    border-radius: 11px;
    padding: 3px 10px;
    font-weight: 600;
    font-size: 11px;
}
QPushButton[badge="warn"]:hover {
    background-color: #FFE8BF;
}
QLabel[badge="error"], QPushButton[badge="error"] {
    background-color: #FFE5E5;
    color: #C4141B;
    border: 1px solid #FFB8B8;
    border-radius: 11px;
    padding: 3px 10px;
    font-weight: 600;
    font-size: 11px;
}
QLabel[badge="muted"], QPushButton[badge="muted"] {
    background-color: #F2F2F7;
    color: #6E6E73;
    border: 1px solid #E2E2E7;
    border-radius: 11px;
    padding: 3px 10px;
    font-size: 11px;
}

QPushButton {
    background-color: #FFFFFF;
    color: #1D1D1F;
    border: 1px solid #D8D8DF;
    border-radius: 8px;
    padding: 6px 13px;
    font-weight: 500;
}
QPushButton:hover {
    background-color: #F2F2F7;
    border-color: #C5C5CE;
}
QPushButton:pressed {
    background-color: #E5E5EA;
}
QPushButton:disabled {
    background-color: #F2F2F7;
    color: #AEAEB2;
    border-color: #E5E5EA;
}
QPushButton:checked {
    background-color: #E1F0FF;
    color: #0055B8;
    border-color: #007AFF;
}

QPushButton[btnStyle="primary"] {
    background-color: #007AFF;
    color: #FFFFFF;
    border: 1px solid #007AFF;
    font-weight: 600;
}
QPushButton[btnStyle="primary"]:hover {
    background-color: #0066D6;
}
QPushButton[btnStyle="primary"]:disabled {
    background-color: rgba(0, 122, 255, 0.35);
    color: #FFFFFF;
    border-color: transparent;
}

QPushButton[btnStyle="danger"] {
    background-color: #FFF0F0;
    color: #D70015;
    border: 1px solid #FFC5C5;
    font-weight: 600;
}
QPushButton[btnStyle="danger"]:hover {
    background-color: #FF3B30;
    color: #FFFFFF;
    border-color: #FF3B30;
}

QPushButton[btnStyle="warning"] {
    background-color: #FFF6E5;
    color: #B25000;
    border: 1px solid #FFDC9E;
    font-weight: 600;
}
QPushButton[btnStyle="warning"]:hover {
    background-color: #FF9500;
    color: #FFFFFF;
    border-color: #FF9500;
}

QPushButton[btnStyle="success"] {
    background-color: #E7F8EC;
    color: #136C31;
    border: 1px solid #B5E6C4;
    font-weight: 600;
}
QPushButton[btnStyle="success"]:hover {
    background-color: #34C759;
    color: #FFFFFF;
    border-color: #34C759;
}

QPushButton[btnStyle="subtle"] {
    background-color: transparent;
    color: #6E6E73;
    border: 1px solid transparent;
    border-radius: 7px;
    padding: 5px 9px;
}
QPushButton[btnStyle="subtle"]:hover {
    background-color: rgba(0, 0, 0, 0.06);
    color: #1D1D1F;
}

QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox, QTimeEdit {
    background-color: #F5F5F7;
    color: #1D1D1F;
    border: 1px solid #DCDCE2;
    border-radius: 8px;
    padding: 5px 10px;
    selection-background-color: #007AFF;
    selection-color: #FFFFFF;
}
QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus, QTimeEdit:focus {
    background-color: #FFFFFF;
    border-color: #007AFF;
}
QLineEdit#searchField {
    border-radius: 14px;
    padding: 5px 12px;
}

QComboBox::drop-down {
    border: none;
    width: 24px;
}
QComboBox QAbstractItemView {
    background-color: #FFFFFF;
    color: #1D1D1F;
    border: 1px solid #D8D8DF;
    border-radius: 8px;
    padding: 4px;
    selection-background-color: #007AFF;
    selection-color: #FFFFFF;
}

QListWidget, QTreeWidget, QTableWidget {
    background-color: #FAFAFC;
    border: 1px solid #E5E5EA;
    border-radius: 10px;
    padding: 4px;
    outline: none;
}
QListWidget::item {
    padding: 7px 10px;
    border-radius: 7px;
    margin: 1px 0;
}
QListWidget::item:hover {
    background-color: #EFEFF4;
}
QListWidget::item:selected {
    background-color: rgba(0, 122, 255, 0.14);
    color: #0055B8;
}

QPlainTextEdit {
    background-color: #FAFAFC;
    color: #1D1D1F;
    border: 1px solid #E5E5EA;
    border-radius: 10px;
    padding: 6px;
}
QPlainTextEdit#logView {
    background-color: #FAFAFC;
    color: #1D1D1F;
    border: 1px solid #E5E5EA;
    border-radius: 10px;
    font-family: "SF Mono", "JetBrains Mono", "Ubuntu Mono", "Consolas", monospace;
    font-size: 12px;
    padding: 6px 8px;
    selection-background-color: #007AFF;
    selection-color: #FFFFFF;
}

QLabel#coordHud {
    font-family: "SF Mono", "JetBrains Mono", "Ubuntu Mono", "Consolas", monospace;
    font-size: 11px;
    color: #6E6E73;
    background-color: #F2F2F7;
    border: 1px solid #E2E2E7;
    border-radius: 7px;
    padding: 4px 10px;
}

QTabBar::tab {
    background-color: transparent;
    color: #6E6E73;
    border: none;
    border-bottom: 2px solid transparent;
    padding: 7px 14px;
    margin-right: 4px;
    font-weight: 500;
}
QTabBar::tab:selected {
    color: #1D1D1F;
    border-bottom: 2px solid #007AFF;
    font-weight: 600;
}
QTabWidget::pane {
    border: 1px solid #E5E5EA;
    border-radius: 10px;
    background-color: #FFFFFF;
    padding: 6px;
}

QSplitter::handle {
    background-color: transparent;
    width: 6px;
    height: 6px;
}
QSplitter::handle:hover {
    background-color: rgba(0, 122, 255, 0.25);
    border-radius: 3px;
}

QStatusBar {
    background-color: #F5F5F7;
    border-top: 1px solid #E2E2E7;
    color: #6E6E73;
    font-size: 12px;
}

QScrollBar:vertical {
    background: transparent;
    width: 7px;
    margin: 2px;
}
QScrollBar::handle:vertical {
    background: rgba(0, 0, 0, 0.16);
    min-height: 28px;
    border-radius: 3px;
}
QScrollBar::handle:vertical:hover {
    background: rgba(0, 0, 0, 0.30);
}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical,
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {
    background: none;
    height: 0px;
}

QScrollBar:horizontal {
    background: transparent;
    height: 7px;
    margin: 2px;
}
QScrollBar::handle:horizontal {
    background: rgba(0, 0, 0, 0.16);
    min-width: 28px;
    border-radius: 3px;
}
QScrollBar::handle:horizontal:hover {
    background: rgba(0, 0, 0, 0.30);
}
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal,
QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal {
    background: none;
    width: 0px;
}

QToolTip {
    background-color: #FFFFFF;
    color: #1D1D1F;
    border: 1px solid #D8D8DF;
    padding: 7px 10px;
    border-radius: 8px;
}
"""


def get_palette(theme_name: str) -> dict[str, str]:
    key = "light" if str(theme_name).lower() == "light" else "dark"
    return THEME_PALETTES[key]


def apply_theme(app: QApplication | QWidget, theme_name: str = "dark") -> str:
    """Apply 'dark' or 'light' Apple/macOS-inspired stylesheet."""
    normalized = "light" if str(theme_name).lower() == "light" else "dark"
    qss = LIGHT_QSS if normalized == "light" else DARK_QSS
    app.setStyleSheet(qss)
    return normalized


def set_button_style(btn: QPushButton, style_name: str) -> None:
    """Assign dynamic QSS `btnStyle` property and re-polish button immediately."""
    btn.setProperty("btnStyle", style_name)
    style = btn.style()
    if style is not None:
        style.unpolish(btn)
        style.polish(btn)
    btn.update()


def set_badge_style(widget: QWidget, badge_name: str) -> None:
    """Assign dynamic QSS `badge` property and re-polish widget immediately."""
    widget.setProperty("badge", badge_name)
    style = widget.style()
    if style is not None:
        style.unpolish(widget)
        style.polish(widget)
    widget.update()
