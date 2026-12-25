"""Modern Dark and Light QSS themes and color palettes for AutoScriptEngine."""

from __future__ import annotations

from typing import Any

from PySide6.QtWidgets import QApplication, QPushButton, QWidget


THEME_PALETTES: dict[str, dict[str, str]] = {
    "dark": {
        "bg": "#0f172a",
        "surface": "#1e293b",
        "surface_alt": "#162033",
        "border": "#334155",
        "text": "#e2e8f0",
        "muted": "#94a3b8",
        "log_debug": "#94a3b8",
        "log_info": "#e2e8f0",
        "log_warn": "#fbbf24",
        "log_error": "#f87171",
        "log_success": "#34d399",
        "step_running_bg": "#1e3a8a",
        "step_running_fg": "#dbeafe",
        "step_matched_bg": "#064e3b",
        "step_matched_fg": "#d1fae5",
        "step_failed_bg": "#7f1d1d",
        "step_failed_fg": "#fee2e2",
        "step_idle_fg": "#e2e8f0",
        "dot_running": "#22c55e",
        "dot_paused": "#f59e0b",
        "dot_idle": "#64748b",
    },
    "light": {
        "bg": "#f1f5f9",
        "surface": "#ffffff",
        "surface_alt": "#f8fafc",
        "border": "#cbd5e1",
        "text": "#0f172a",
        "muted": "#475569",
        "log_debug": "#64748b",
        "log_info": "#1e293b",
        "log_warn": "#b45309",
        "log_error": "#dc2626",
        "log_success": "#059669",
        "step_running_bg": "#dbeafe",
        "step_running_fg": "#1e3a8a",
        "step_matched_bg": "#d1fae5",
        "step_matched_fg": "#065f46",
        "step_failed_bg": "#fee2e2",
        "step_failed_fg": "#991b1b",
        "step_idle_fg": "#0f172a",
        "dot_running": "#16a34a",
        "dot_paused": "#d97706",
        "dot_idle": "#94a3b8",
    },
}


DARK_QSS = """
QMainWindow, QDialog {
    background-color: #0f172a;
    color: #e2e8f0;
}

QWidget {
    color: #e2e8f0;
    font-family: "Segoe UI", "PingFang SC", "Microsoft YaHei", "Noto Sans CJK SC", sans-serif;
    font-size: 13px;
}

QMenuBar {
    background-color: #0b1120;
    border-bottom: 1px solid #1e293b;
    padding: 2px 6px;
}

QMenuBar::item {
    background: transparent;
    padding: 4px 10px;
    border-radius: 4px;
}

QMenuBar::item:selected {
    background-color: #1e293b;
}

QMenu {
    background-color: #1e293b;
    border: 1px solid #334155;
    border-radius: 6px;
    padding: 4px;
}

QMenu::item {
    padding: 6px 20px;
    border-radius: 4px;
}

QMenu::item:selected {
    background-color: #2563eb;
    color: #ffffff;
}

QMenu::separator {
    height: 1px;
    background: #334155;
    margin: 4px 8px;
}

QGroupBox {
    background-color: #1e293b;
    border: 1px solid #334155;
    border-radius: 10px;
    margin-top: 12px;
    padding: 12px 10px 10px 10px;
    font-weight: 600;
}

QGroupBox::title {
    subcontrol-origin: margin;
    subcontrol-position: top left;
    left: 12px;
    padding: 0 6px;
    color: #93c5fd;
    background-color: #1e293b;
}

QLabel#appTitle {
    font-size: 20px;
    font-weight: 700;
    color: #f8fafc;
}

QLabel#coordHud {
    font-family: "JetBrains Mono", "Cascadia Mono", "Consolas", "Ubuntu Mono", monospace;
    font-size: 12px;
    color: #94a3b8;
    background-color: #0b1120;
    border: 1px solid #334155;
    border-radius: 6px;
    padding: 4px 8px;
}

QLabel[badge="ok"] {
    background-color: #064e3b;
    color: #6ee7b7;
    border: 1px solid #059669;
    border-radius: 10px;
    padding: 2px 10px;
    font-weight: 600;
    font-size: 12px;
}

QLabel[badge="warn"] {
    background-color: #78350f;
    color: #fde68a;
    border: 1px solid #d97706;
    border-radius: 10px;
    padding: 2px 10px;
    font-weight: 600;
    font-size: 12px;
}

QLabel[badge="error"] {
    background-color: #7f1d1d;
    color: #fecaca;
    border: 1px solid #dc2626;
    border-radius: 10px;
    padding: 2px 10px;
    font-weight: 600;
    font-size: 12px;
}

QLabel[badge="muted"] {
    background-color: #1e293b;
    color: #94a3b8;
    border: 1px solid #334155;
    border-radius: 10px;
    padding: 2px 10px;
    font-size: 12px;
}

QPushButton {
    background-color: #334155;
    color: #f1f5f9;
    border: 1px solid #475569;
    border-radius: 6px;
    padding: 6px 12px;
    font-weight: 500;
}

QPushButton:hover {
    background-color: #475569;
    border-color: #64748b;
}

QPushButton:pressed {
    background-color: #1e293b;
}

QPushButton:disabled {
    background-color: #1e293b;
    color: #64748b;
    border-color: #334155;
}

QPushButton:checked {
    background-color: #92400e;
    color: #fef3c7;
    border-color: #f59e0b;
}

QPushButton[btnStyle="primary"] {
    background-color: #2563eb;
    color: #ffffff;
    border: 1px solid #3b82f6;
    font-weight: 600;
}

QPushButton[btnStyle="primary"]:hover {
    background-color: #3b82f6;
}

QPushButton[btnStyle="primary"]:pressed {
    background-color: #1d4ed8;
}

QPushButton[btnStyle="danger"] {
    background-color: #dc2626;
    color: #ffffff;
    border: 1px solid #ef4444;
    font-weight: 600;
}

QPushButton[btnStyle="danger"]:hover {
    background-color: #ef4444;
}

QPushButton[btnStyle="danger"]:pressed {
    background-color: #b91c1c;
}

QPushButton[btnStyle="warning"] {
    background-color: #d97706;
    color: #ffffff;
    border: 1px solid #f59e0b;
    font-weight: 600;
}

QPushButton[btnStyle="warning"]:hover {
    background-color: #f59e0b;
}

QPushButton[btnStyle="warning"]:pressed {
    background-color: #b45309;
}

QPushButton[btnStyle="success"] {
    background-color: #059669;
    color: #ffffff;
    border: 1px solid #10b981;
    font-weight: 600;
}

QPushButton[btnStyle="success"]:hover {
    background-color: #10b981;
}

QPushButton[btnStyle="pill"] {
    background-color: #1e293b;
    color: #cbd5e1;
    border: 1px solid #334155;
    border-radius: 13px;
    padding: 3px 10px;
    font-size: 12px;
}

QPushButton[btnStyle="pill"]:hover {
    background-color: #334155;
    color: #f8fafc;
}

QPushButton[btnStyle="pillActive"] {
    background-color: #1e3a8a;
    color: #ffffff;
    border: 1px solid #3b82f6;
    border-radius: 13px;
    padding: 3px 10px;
    font-size: 12px;
    font-weight: 600;
}

QLineEdit, QComboBox, QSpinBox, QTimeEdit {
    background-color: #0f172a;
    color: #f1f5f9;
    border: 1px solid #334155;
    border-radius: 6px;
    padding: 5px 8px;
    selection-background-color: #2563eb;
}

QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QTimeEdit:focus {
    border-color: #3b82f6;
}

QComboBox::drop-down {
    border: none;
    width: 22px;
}

QComboBox QAbstractItemView {
    background-color: #1e293b;
    color: #e2e8f0;
    border: 1px solid #475569;
    selection-background-color: #2563eb;
}

QListWidget, QTreeWidget {
    background-color: #0f172a;
    border: 1px solid #334155;
    border-radius: 6px;
    padding: 4px;
    outline: none;
}

QListWidget::item {
    padding: 5px 8px;
    border-radius: 4px;
    margin: 1px 0;
}

QListWidget::item:selected {
    background-color: #2563eb;
    color: #ffffff;
}

QPlainTextEdit#logView {
    background-color: #0b1120;
    color: #e2e8f0;
    border: 1px solid #334155;
    border-radius: 6px;
    font-family: "JetBrains Mono", "Cascadia Mono", "Consolas", "Ubuntu Mono", monospace;
    font-size: 12px;
    selection-background-color: #2563eb;
}

QTabBar::tab {
    background-color: #1e293b;
    color: #94a3b8;
    border: 1px solid #334155;
    border-bottom: none;
    border-top-left-radius: 8px;
    border-top-right-radius: 8px;
    padding: 6px 14px;
    margin-right: 4px;
}

QTabBar::tab:selected {
    background-color: #2563eb;
    color: #ffffff;
    border-color: #3b82f6;
    font-weight: 600;
}

QTabBar::tab:hover:!selected {
    background-color: #334155;
    color: #f1f5f9;
}

QTabWidget::pane {
    border: 1px solid #334155;
    border-radius: 8px;
    background-color: #1e293b;
    padding: 8px;
}

QSplitter::handle {
    background-color: #1e293b;
}

QSplitter::handle:hover {
    background-color: #3b82f6;
}

QStatusBar {
    background-color: #0b1120;
    border-top: 1px solid #1e293b;
    color: #94a3b8;
}

QScrollBar:vertical {
    background: #0f172a;
    width: 10px;
    border-radius: 5px;
}

QScrollBar::handle:vertical {
    background: #334155;
    min-height: 24px;
    border-radius: 5px;
}

QScrollBar::handle:vertical:hover {
    background: #475569;
}

QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
    height: 0;
}

QToolTip {
    background-color: #1e293b;
    color: #f8fafc;
    border: 1px solid #475569;
    padding: 6px;
    border-radius: 4px;
}
"""


LIGHT_QSS = """
QMainWindow, QDialog {
    background-color: #f1f5f9;
    color: #0f172a;
}

QWidget {
    color: #0f172a;
    font-family: "Segoe UI", "PingFang SC", "Microsoft YaHei", "Noto Sans CJK SC", sans-serif;
    font-size: 13px;
}

QMenuBar {
    background-color: #ffffff;
    border-bottom: 1px solid #cbd5e1;
    padding: 2px 6px;
}

QMenuBar::item {
    background: transparent;
    padding: 4px 10px;
    border-radius: 4px;
}

QMenuBar::item:selected {
    background-color: #e2e8f0;
}

QMenu {
    background-color: #ffffff;
    border: 1px solid #cbd5e1;
    border-radius: 6px;
    padding: 4px;
}

QMenu::item {
    padding: 6px 20px;
    border-radius: 4px;
}

QMenu::item:selected {
    background-color: #2563eb;
    color: #ffffff;
}

QMenu::separator {
    height: 1px;
    background: #e2e8f0;
    margin: 4px 8px;
}

QGroupBox {
    background-color: #ffffff;
    border: 1px solid #cbd5e1;
    border-radius: 10px;
    margin-top: 12px;
    padding: 12px 10px 10px 10px;
    font-weight: 600;
}

QGroupBox::title {
    subcontrol-origin: margin;
    subcontrol-position: top left;
    left: 12px;
    padding: 0 6px;
    color: #1d4ed8;
    background-color: #ffffff;
}

QLabel#appTitle {
    font-size: 20px;
    font-weight: 700;
    color: #0f172a;
}

QLabel#coordHud {
    font-family: "JetBrains Mono", "Cascadia Mono", "Consolas", "Ubuntu Mono", monospace;
    font-size: 12px;
    color: #334155;
    background-color: #f8fafc;
    border: 1px solid #cbd5e1;
    border-radius: 6px;
    padding: 4px 8px;
}

QLabel[badge="ok"] {
    background-color: #d1fae5;
    color: #065f46;
    border: 1px solid #10b981;
    border-radius: 10px;
    padding: 2px 10px;
    font-weight: 600;
    font-size: 12px;
}

QLabel[badge="warn"] {
    background-color: #fef3c7;
    color: #92400e;
    border: 1px solid #f59e0b;
    border-radius: 10px;
    padding: 2px 10px;
    font-weight: 600;
    font-size: 12px;
}

QLabel[badge="error"] {
    background-color: #fee2e2;
    color: #991b1b;
    border: 1px solid #ef4444;
    border-radius: 10px;
    padding: 2px 10px;
    font-weight: 600;
    font-size: 12px;
}

QLabel[badge="muted"] {
    background-color: #f1f5f9;
    color: #475569;
    border: 1px solid #cbd5e1;
    border-radius: 10px;
    padding: 2px 10px;
    font-size: 12px;
}

QPushButton {
    background-color: #f8fafc;
    color: #0f172a;
    border: 1px solid #cbd5e1;
    border-radius: 6px;
    padding: 6px 12px;
    font-weight: 500;
}

QPushButton:hover {
    background-color: #e2e8f0;
    border-color: #94a3b8;
}

QPushButton:pressed {
    background-color: #cbd5e1;
}

QPushButton:disabled {
    background-color: #f1f5f9;
    color: #94a3b8;
    border-color: #e2e8f0;
}

QPushButton:checked {
    background-color: #fef3c7;
    color: #92400e;
    border-color: #d97706;
}

QPushButton[btnStyle="primary"] {
    background-color: #2563eb;
    color: #ffffff;
    border: 1px solid #1d4ed8;
    font-weight: 600;
}

QPushButton[btnStyle="primary"]:hover {
    background-color: #1d4ed8;
}

QPushButton[btnStyle="danger"] {
    background-color: #dc2626;
    color: #ffffff;
    border: 1px solid #b91c1c;
    font-weight: 600;
}

QPushButton[btnStyle="danger"]:hover {
    background-color: #b91c1c;
}

QPushButton[btnStyle="warning"] {
    background-color: #d97706;
    color: #ffffff;
    border: 1px solid #b45309;
    font-weight: 600;
}

QPushButton[btnStyle="warning"]:hover {
    background-color: #b45309;
}

QPushButton[btnStyle="success"] {
    background-color: #059669;
    color: #ffffff;
    border: 1px solid #047857;
    font-weight: 600;
}

QPushButton[btnStyle="success"]:hover {
    background-color: #047857;
}

QPushButton[btnStyle="pill"] {
    background-color: #ffffff;
    color: #334155;
    border: 1px solid #cbd5e1;
    border-radius: 13px;
    padding: 3px 10px;
    font-size: 12px;
}

QPushButton[btnStyle="pill"]:hover {
    background-color: #e2e8f0;
}

QPushButton[btnStyle="pillActive"] {
    background-color: #dbeafe;
    color: #1e3a8a;
    border: 1px solid #3b82f6;
    border-radius: 13px;
    padding: 3px 10px;
    font-size: 12px;
    font-weight: 600;
}

QLineEdit, QComboBox, QSpinBox, QTimeEdit {
    background-color: #ffffff;
    color: #0f172a;
    border: 1px solid #cbd5e1;
    border-radius: 6px;
    padding: 5px 8px;
    selection-background-color: #2563eb;
    selection-color: #ffffff;
}

QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QTimeEdit:focus {
    border-color: #2563eb;
}

QComboBox::drop-down {
    border: none;
    width: 22px;
}

QComboBox QAbstractItemView {
    background-color: #ffffff;
    color: #0f172a;
    border: 1px solid #cbd5e1;
    selection-background-color: #2563eb;
    selection-color: #ffffff;
}

QListWidget, QTreeWidget {
    background-color: #f8fafc;
    border: 1px solid #cbd5e1;
    border-radius: 6px;
    padding: 4px;
    outline: none;
}

QListWidget::item {
    padding: 5px 8px;
    border-radius: 4px;
    margin: 1px 0;
}

QListWidget::item:selected {
    background-color: #2563eb;
    color: #ffffff;
}

QPlainTextEdit#logView {
    background-color: #f8fafc;
    color: #0f172a;
    border: 1px solid #cbd5e1;
    border-radius: 6px;
    font-family: "JetBrains Mono", "Cascadia Mono", "Consolas", "Ubuntu Mono", monospace;
    font-size: 12px;
    selection-background-color: #2563eb;
    selection-color: #ffffff;
}

QTabBar::tab {
    background-color: #e2e8f0;
    color: #475569;
    border: 1px solid #cbd5e1;
    border-bottom: none;
    border-top-left-radius: 8px;
    border-top-right-radius: 8px;
    padding: 6px 14px;
    margin-right: 4px;
}

QTabBar::tab:selected {
    background-color: #2563eb;
    color: #ffffff;
    border-color: #1d4ed8;
    font-weight: 600;
}

QTabBar::tab:hover:!selected {
    background-color: #cbd5e1;
    color: #0f172a;
}

QTabWidget::pane {
    border: 1px solid #cbd5e1;
    border-radius: 8px;
    background-color: #ffffff;
    padding: 8px;
}

QSplitter::handle {
    background-color: #e2e8f0;
}

QSplitter::handle:hover {
    background-color: #2563eb;
}

QStatusBar {
    background-color: #ffffff;
    border-top: 1px solid #cbd5e1;
    color: #475569;
}

QScrollBar:vertical {
    background: #f1f5f9;
    width: 10px;
    border-radius: 5px;
}

QScrollBar::handle:vertical {
    background: #cbd5e1;
    min-height: 24px;
    border-radius: 5px;
}

QScrollBar::handle:vertical:hover {
    background: #94a3b8;
}

QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
    height: 0;
}

QToolTip {
    background-color: #ffffff;
    color: #0f172a;
    border: 1px solid #cbd5e1;
    padding: 6px;
    border-radius: 4px;
}
"""


def get_palette(theme_name: str) -> dict[str, str]:
    key = "light" if str(theme_name).lower() == "light" else "dark"
    return THEME_PALETTES[key]


def apply_theme(app: QApplication | QWidget, theme_name: str = "dark") -> str:
    """Apply 'dark' or 'light' stylesheet to a QApplication or root widget."""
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
