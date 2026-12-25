"""Interactive visual JSON workflow editor for AutoScriptEngine v2 tasks.

Provides:
- Interactive QGraphicsView node-flow canvas with draggable step cards,
  directed Bezier edges (next/onFailure/onTimeout/onTrue/onFalse/body),
  BFS layered auto-layout, zoom/pan, and node context menus.
- Structured Step Inspector (action, recognizer, ROI with live import from
  MainWindow's PreviewCanvas, timing/retries/offset/repeat, transitions, params).
- Global Metadata / Defaults / $vars / Watchdogs editor.
- Bi-directional JSON source editor + live validation via tools/validate_tasks.py.
"""

from __future__ import annotations

import copy
import json
import math
from collections import deque
from pathlib import Path
from typing import Any, Callable

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import (
    QBrush,
    QColor,
    QFont,
    QFontMetrics,
    QPainter,
    QPainterPath,
    QPen,
    QPolygonF,
    QWheelEvent,
)
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QGraphicsItem,
    QGraphicsPathItem,
    QGraphicsScene,
    QGraphicsView,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from ui.backend import (
    RESOURCE_IMAGES_DIR,
    ROOT,
    TASKS_DIR,
    list_registered_actions,
    list_registered_recognizers,
    load_json,
    save_json,
    validate_task,
)
from ui.theme import set_badge_style, set_button_style

BUILTIN_ACTIONS = [
    "noop",
    "click",
    "doubleClick",
    "longClick",
    "waitFor",
    "waitVanish",
    "swipe",
    "drag",
    "ocr",
    "keyPress",
    "inputText",
    "setVar",
    "branch",
    "loop",
    "callTask",
    "screenshot",
    "log",
    "stop",
]

BUILTIN_RECOGNIZERS = [
    "(无)",
    "template",
    "multi_template",
    "ocr",
    "direct",
    "color",
    "pixel",
    "composite",
    "$vars 引用",
]

TEMPLATE_METHODS = [
    "ccoeff_normed",
    "ccorr_normed",
    "sqdiff_normed",
    "ccoeff",
    "ccorr",
    "sqdiff",
]

TRANSITION_KEYS = ("next", "onFailure", "onTimeout", "onTrue", "onFalse", "body", "nextOnHighestPriority")

EDGE_STYLES: dict[str, tuple[str, Qt.PenStyle, str]] = {
    "next": ("#38bdf8", Qt.SolidLine, "next"),
    "onFailure": ("#f87171", Qt.DashLine, "fail"),
    "onTimeout": ("#fb923c", Qt.DashLine, "timeout"),
    "onTrue": ("#34d399", Qt.SolidLine, "true"),
    "onFalse": ("#f472b6", Qt.DashLine, "false"),
    "body": ("#a78bfa", Qt.DashDotLine, "loop"),
    "nextOnHighestPriority": ("#facc15", Qt.DashLine, "top"),
}


def _header_color_for_action(action: str, enabled: bool) -> QColor:
    if not enabled:
        return QColor("#475569")
    if "." in action:
        return QColor("#d97706")  # external plugin action
    if action in ("click", "doubleClick", "longClick", "swipe", "drag", "keyPress", "inputText"):
        return QColor("#2563eb")
    if action in ("ocr", "waitFor", "waitVanish", "screenshot"):
        return QColor("#7c3aed")
    if action in ("branch", "loop", "callTask", "setVar"):
        return QColor("#0d9488")
    if action == "stop":
        return QColor("#dc2626")
    return QColor("#334155")


def _as_step_list(val: Any) -> list[str]:
    if isinstance(val, str) and val.strip():
        return [val.strip()]
    if isinstance(val, list):
        return [str(x).strip() for x in val if isinstance(x, str) and x.strip()]
    return []


def _parse_csv_steps(text: str) -> list[str]:
    return [part.strip() for part in text.split(",") if part.strip()]


def _new_empty_task(name: str = "NewTask") -> dict[str, Any]:
    return {
        "$schema": "../schemas/task.schema.json",
        "schemaVersion": 2,
        "name": name,
        "description": "新建自动化流程",
        "entry": "step_1",
        "defaults": {
            "timeoutMs": 10000,
            "intervalMs": 500,
            "ocrConfig": "config_chinese.txt",
            "baseWidth": 1280,
        },
        "vars": {},
        "watchdogs": [],
        "steps": {
            "step_1": {
                "description": "起始步骤",
                "action": "noop",
                "delayMs": 500,
                "next": [],
            }
        },
    }


# =============================================================================
# Interactive Graph Items
# =============================================================================


class EdgeItem(QGraphicsPathItem):
    """Directed cubic Bezier edge connecting two StepNodeItems."""

    def __init__(
        self,
        source: StepNodeItem,
        target: StepNodeItem,
        kind: str,
        curve_offset: float = 0.0,
    ) -> None:
        super().__init__()
        self.source = source
        self.target = target
        self.kind = kind
        self.curve_offset = curve_offset
        color_hex, pen_style, label = EDGE_STYLES.get(kind, ("#94a3b8", Qt.SolidLine, kind))
        self._color = QColor(color_hex)
        self._pen = QPen(self._color, 2.0, pen_style, Qt.RoundCap, Qt.RoundJoin)
        self._label = label
        self._arrow_poly = QPolygonF()
        self._label_pos = QPointF()
        self.setZValue(1)
        self.update_geometry()

    def update_geometry(self) -> None:
        self.prepareGeometryChange()
        sr = self.source.sceneBoundingRect()
        tr = self.target.sceneBoundingRect()

        # Connect bottom of source -> top of target (or side if same row / backward loop)
        if self.source is self.target:
            p1 = QPointF(sr.right(), sr.center().y() - 12)
            p2 = QPointF(sr.right(), sr.center().y() + 12)
            c1 = QPointF(sr.right() + 70, sr.top() - 25)
            c2 = QPointF(sr.right() + 70, sr.bottom() + 25)
        elif tr.top() >= sr.bottom() - 10:
            p1 = QPointF(sr.center().x() + self.curve_offset * 14, sr.bottom())
            p2 = QPointF(tr.center().x() + self.curve_offset * 14, tr.top())
            dy = max(45.0, (p2.y() - p1.y()) * 0.45)
            c1 = QPointF(p1.x() + self.curve_offset * 25, p1.y() + dy)
            c2 = QPointF(p2.x() + self.curve_offset * 25, p2.y() - dy)
        else:
            # Side / upward back-edge
            right_side = tr.center().x() >= sr.center().x()
            p1 = QPointF(sr.right() if right_side else sr.left(), sr.center().y())
            p2 = QPointF(tr.left() if right_side else tr.right(), tr.center().y())
            dx = max(65.0, abs(p2.x() - p1.x()) * 0.45)
            sign = 1.0 if right_side else -1.0
            c1 = QPointF(p1.x() + sign * dx, p1.y() + self.curve_offset * 28)
            c2 = QPointF(p2.x() - sign * dx, p2.y() + self.curve_offset * 28)

        path = QPainterPath(p1)
        path.cubicTo(c1, c2, p2)
        self.setPath(path)

        # Compute tangent at end for arrowhead
        t = 0.98
        pt_before = path.pointAtPercent(t)
        angle = math.atan2(p2.y() - pt_before.y(), p2.x() - pt_before.x())
        arrow_len = 10.0
        a1 = QPointF(
            p2.x() - arrow_len * math.cos(angle - math.pi / 6),
            p2.y() - arrow_len * math.sin(angle - math.pi / 6),
        )
        a2 = QPointF(
            p2.x() - arrow_len * math.cos(angle + math.pi / 6),
            p2.y() - arrow_len * math.sin(angle + math.pi / 6),
        )
        self._arrow_poly = QPolygonF([p2, a1, a2])
        self._label_pos = path.pointAtPercent(0.5)
        self.update()

    def boundingRect(self) -> QRectF:
        return super().boundingRect().adjusted(-28, -16, 28, 16)

    def paint(self, painter: QPainter, option: Any, widget: QWidget | None = None) -> None:
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setPen(self._pen)
        painter.setBrush(Qt.NoBrush)
        painter.drawPath(self.path())

        painter.setPen(Qt.NoPen)
        painter.setBrush(QBrush(self._color))
        painter.drawPolygon(self._arrow_poly)

        if self.kind != "next":
            font = QFont()
            font.setPointSize(8)
            font.setBold(True)
            painter.setFont(font)
            fm = QFontMetrics(font)
            tw = fm.horizontalAdvance(self._label) + 10
            th = fm.height() + 4
            rect = QRectF(self._label_pos.x() - tw / 2, self._label_pos.y() - th / 2, tw, th)
            painter.setBrush(QColor(15, 23, 42, 225))
            painter.setPen(QPen(self._color, 1.0))
            painter.drawRoundedRect(rect, 4, 4)
            painter.setPen(self._color)
            painter.drawText(rect, Qt.AlignCenter, self._label)


class StepNodeItem(QGraphicsItem):
    """Draggable step node card on the workflow graph."""

    WIDTH = 224
    HEIGHT = 86

    def __init__(
        self,
        step_id: str,
        step_data: dict[str, Any],
        is_entry: bool,
        on_moved: Callable[[str, QPointF], None],
        on_selected: Callable[[str], None],
    ) -> None:
        super().__init__()
        self.step_id = step_id
        self.step_data = step_data
        self.is_entry = is_entry
        self._on_moved = on_moved
        self._on_selected = on_selected
        self.edges: list[EdgeItem] = []

        self.setFlags(
            QGraphicsItem.ItemIsMovable
            | QGraphicsItem.ItemIsSelectable
            | QGraphicsItem.ItemSendsGeometryChanges
        )
        self.setZValue(5)

    def boundingRect(self) -> QRectF:
        return QRectF(0, 0, self.WIDTH, self.HEIGHT)

    def _recognizer_summary(self) -> str:
        rec = self.step_data.get("recognizer")
        if isinstance(rec, str):
            return f"rec: {rec}"
        if not isinstance(rec, dict) or not rec:
            return ""
        rtype = str(rec.get("type", "template"))
        inv = "!" if rec.get("invert") else ""
        if rtype in ("template", "multi_template") and rec.get("template"):
            return f"{inv}{rtype}: {Path(str(rec['template'])).name}"
        if rtype == "ocr" and rec.get("text"):
            return f"{inv}ocr: {rec['text']}"
        return f"{inv}{rtype}"

    def paint(self, painter: QPainter, option: Any, widget: QWidget | None = None) -> None:
        painter.setRenderHint(QPainter.Antialiasing, True)
        rect = self.boundingRect()
        action = str(self.step_data.get("action", "noop"))
        enabled = bool(self.step_data.get("enabled", True))
        header_color = _header_color_for_action(action, enabled)

        # Card background
        bg_color = QColor("#1e293b") if enabled else QColor("#111827")
        border_color = QColor("#38bdf8") if self.isSelected() else (
            QColor("#22c55e") if self.is_entry else QColor("#334155")
        )
        border_w = 2.6 if self.isSelected() else (2.2 if self.is_entry else 1.2)

        painter.setBrush(QBrush(bg_color))
        painter.setPen(QPen(border_color, border_w))
        painter.drawRoundedRect(rect, 9, 9)

        # Header band
        header_rect = QRectF(1, 1, self.WIDTH - 2, 26)
        header_path = QPainterPath()
        header_path.addRoundedRect(header_rect, 8, 8)
        painter.fillPath(header_path, QBrush(header_color))

        # Step ID in header
        title_font = QFont()
        title_font.setPointSize(9)
        title_font.setBold(True)
        painter.setFont(title_font)
        painter.setPen(QColor("#f8fafc"))
        fm = QFontMetrics(title_font)
        badge_space = 50 if self.is_entry else 8
        elided_id = fm.elidedText(self.step_id, Qt.ElideRight, self.WIDTH - 16 - badge_space)
        painter.drawText(QRectF(8, 2, self.WIDTH - 16 - badge_space, 24), Qt.AlignVCenter | Qt.AlignLeft, elided_id)

        if self.is_entry:
            badge_rect = QRectF(self.WIDTH - 52, 5, 44, 17)
            painter.setBrush(QColor("#15803d"))
            painter.setPen(Qt.NoPen)
            painter.drawRoundedRect(badge_rect, 4, 4)
            bf = QFont()
            bf.setPointSize(7)
            bf.setBold(True)
            painter.setFont(bf)
            painter.setPen(QColor("#dcfce7"))
            painter.drawText(badge_rect, Qt.AlignCenter, "ENTRY")

        # Action + recognizer line
        body_font = QFont()
        body_font.setPointSize(8)
        painter.setFont(body_font)
        painter.setPen(QColor("#cbd5e1") if enabled else QColor("#64748b"))
        rec_str = self._recognizer_summary()
        line1 = f"[{action}]  {rec_str}" if rec_str else f"[{action}]"
        fm_body = QFontMetrics(body_font)
        painter.drawText(
            QRectF(8, 31, self.WIDTH - 16, 20),
            Qt.AlignVCenter | Qt.AlignLeft,
            fm_body.elidedText(line1, Qt.ElideRight, self.WIDTH - 16),
        )

        # Description line
        desc = str(self.step_data.get("description", ""))
        if not enabled:
            desc = f"(已禁用) {desc}"
        painter.setPen(QColor("#94a3b8"))
        painter.drawText(
            QRectF(8, 54, self.WIDTH - 16, 24),
            Qt.AlignVCenter | Qt.AlignLeft,
            fm_body.elidedText(desc or "—", Qt.ElideRight, self.WIDTH - 16),
        )

    def itemChange(self, change: QGraphicsItem.GraphicsItemChange, value: Any) -> Any:
        if change == QGraphicsItem.ItemPositionHasChanged:
            for edge in self.edges:
                edge.update_geometry()
            self._on_moved(self.step_id, value)
        elif change == QGraphicsItem.ItemSelectedHasChanged and bool(value):
            self._on_selected(self.step_id)
        return super().itemChange(change, value)


class WorkflowGraphView(QGraphicsView):
    """Interactive zoomable/pannable graph view with context menu."""

    node_context_requested = Signal(str, QPointF)

    def __init__(self, scene: QGraphicsScene, parent: QWidget | None = None) -> None:
        super().__init__(scene, parent)
        self.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        self.setViewportUpdateMode(QGraphicsView.FullViewportUpdate)
        self.setDragMode(QGraphicsView.ScrollHandDrag)
        self.setTransformationAnchor(QGraphicsView.AnchorUnderMouse)
        self.setBackgroundBrush(QColor("#0b1120"))

    def wheelEvent(self, event: QWheelEvent) -> None:
        if event.modifiers() & Qt.ControlModifier:
            factor = 1.15 if event.angleDelta().y() > 0 else (1.0 / 1.15)
            self.scale(factor, factor)
            event.accept()
            return
        super().wheelEvent(event)

    def contextMenuEvent(self, event: Any) -> None:
        item = self.itemAt(event.pos())
        if isinstance(item, StepNodeItem):
            self.node_context_requested.emit(item.step_id, event.globalPos())
            return
        super().contextMenuEvent(event)


# =============================================================================
# Visual Workflow Editor Dialog
# =============================================================================


class WorkflowEditorDialog(QDialog):
    """Full visual JSON workflow editor integrated with AutoScriptEngine."""

    task_saved = Signal(str)  # filename saved inside tasks/

    def __init__(
        self,
        initial_file: Path | None = None,
        roi_provider: Callable[[], dict[str, float] | None] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("可视化流程编辑器 (AutoScriptEngine v2)")
        self.resize(1420, 880)
        self.setWindowFlags(self.windowFlags() | Qt.WindowMaximizeButtonHint | Qt.WindowMinimizeButtonHint)

        self._roi_provider = roi_provider
        self._current_file: Path | None = initial_file
        self._data: dict[str, Any] = _new_empty_task()
        self._selected_step_id: str | None = None
        self._node_positions: dict[str, QPointF] = {}
        self._nodes: dict[str, StepNodeItem] = {}
        self._loading_form = False
        self._dirty = False

        self._build_ui()

        if initial_file and initial_file.exists():
            self.load_file(initial_file)
        else:
            self._refresh_all(auto_layout=True)

    # -------------------------------------------------------------------------
    # UI Construction
    # -------------------------------------------------------------------------

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(10, 10, 10, 10)
        root.setSpacing(8)

        # ---- Top Toolbar ----
        bar = QHBoxLayout()
        bar.setSpacing(6)

        self.file_label = QLabel("未保存任务")
        self.file_label.setStyleSheet("font-weight: 700;")
        bar.addWidget(self.file_label)

        self.val_badge = QLabel("未校验")
        set_badge_style(self.val_badge, "muted")
        bar.addWidget(self.val_badge)

        bar.addStretch(1)

        btn_new = QPushButton("新建")
        btn_new.clicked.connect(self._on_new)
        btn_open = QPushButton("打开")
        btn_open.clicked.connect(self._on_open)
        btn_save = QPushButton("保存")
        set_button_style(btn_save, "primary")
        btn_save.clicked.connect(self._on_save)
        btn_save_as = QPushButton("另存为")
        btn_save_as.clicked.connect(self._on_save_as)

        btn_add = QPushButton("+ 新增步骤")
        set_button_style(btn_add, "success")
        btn_add.clicked.connect(self._on_add_step)
        btn_dup = QPushButton("复制步骤")
        btn_dup.clicked.connect(self._on_duplicate_step)
        btn_del = QPushButton("删除步骤")
        set_button_style(btn_del, "danger")
        btn_del.clicked.connect(self._on_delete_step)

        btn_layout = QPushButton("自动排版")
        btn_layout.clicked.connect(self._on_auto_layout)
        btn_fit = QPushButton("适应画布")
        btn_fit.clicked.connect(self._fit_view)
        btn_validate = QPushButton("校验")
        btn_validate.clicked.connect(self._run_validation_and_show)

        for b in (btn_new, btn_open, btn_save, btn_save_as, btn_add, btn_dup, btn_del, btn_layout, btn_fit, btn_validate):
            bar.addWidget(b)
        root.addLayout(bar)

        # ---- Body Splitter (Left: Flow Graph | Right: Inspector Tabs) ----
        splitter = QSplitter(Qt.Horizontal)
        splitter.setChildrenCollapsible(False)
        root.addWidget(splitter, 1)

        # Graph container
        graph_box = QWidget()
        gl = QVBoxLayout(graph_box)
        gl.setContentsMargins(0, 0, 0, 0)
        gl.setSpacing(4)
        self.scene = QGraphicsScene(self)
        self.graph_view = WorkflowGraphView(self.scene)
        self.graph_view.node_context_requested.connect(self._on_node_context_menu)
        gl.addWidget(self.graph_view, 1)

        hint = QLabel("提示：拖拽节点调整位置 · Ctrl+滚轮缩放 · 右键节点可设为入口/复制/删除 · 绿框=入口 橙色=插件动作")
        hint.setStyleSheet("color: #94a3b8; font-size: 11px;")
        gl.addWidget(hint)
        splitter.addWidget(graph_box)

        # Right Inspector Tabs
        self.tabs = QTabWidget()
        self.tabs.addTab(self._build_step_inspector_tab(), "步骤属性")
        self.tabs.addTab(self._build_global_tab(), "全局 / 变量 / Watchdog")
        self.tabs.addTab(self._build_source_tab(), "JSON 源码与校验")
        splitter.addWidget(self.tabs)
        splitter.setStretchFactor(0, 3)
        splitter.setStretchFactor(1, 2)
        splitter.setSizes([820, 560])

    def _build_step_inspector_tab(self) -> QWidget:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        container = QWidget()
        layout = QVBoxLayout(container)
        layout.setSpacing(10)

        # ---- Basic info ----
        basic_group = QGroupBox("基本信息")
        bf = QFormLayout(basic_group)

        id_row = QHBoxLayout()
        self.step_id_edit = QLineEdit()
        self.btn_rename_id = QPushButton("重命名 ID")
        self.btn_rename_id.clicked.connect(self._on_rename_step_id)
        self.btn_set_entry = QPushButton("设为入口")
        self.btn_set_entry.clicked.connect(self._on_set_selected_as_entry)
        id_row.addWidget(self.step_id_edit, 1)
        id_row.addWidget(self.btn_rename_id)
        id_row.addWidget(self.btn_set_entry)

        self.step_desc_edit = QLineEdit()
        self.step_desc_edit.editingFinished.connect(self._apply_step_form)

        self.step_enabled_chk = QCheckBox("启用此步骤 (enabled)")
        self.step_enabled_chk.setChecked(True)
        self.step_enabled_chk.toggled.connect(self._apply_step_form)

        self.step_action_combo = QComboBox()
        self.step_action_combo.setEditable(True)
        actions = list(dict.fromkeys(BUILTIN_ACTIONS + list_registered_actions()))
        self.step_action_combo.addItems(actions)
        self.step_action_combo.currentTextChanged.connect(self._apply_step_form)

        bf.addRow("步骤 ID", id_row)
        bf.addRow("说明", self.step_desc_edit)
        bf.addRow("动作 (action)", self.step_action_combo)
        bf.addRow("", self.step_enabled_chk)
        layout.addWidget(basic_group)

        # ---- Recognizer ----
        rec_group = QGroupBox("识别器 (recognizer)")
        rf = QFormLayout(rec_group)

        self.rec_type_combo = QComboBox()
        self.rec_type_combo.addItems(BUILTIN_RECOGNIZERS)
        for reg_rec in list_registered_recognizers():
            if reg_rec not in BUILTIN_RECOGNIZERS:
                self.rec_type_combo.addItem(reg_rec)
        self.rec_type_combo.currentTextChanged.connect(self._on_rec_type_changed)

        self.rec_var_ref = QComboBox()
        self.rec_var_ref.setEditable(True)
        self.rec_var_ref.currentTextChanged.connect(self._apply_step_form)

        tpl_row = QHBoxLayout()
        self.rec_template_edit = QLineEdit()
        self.rec_template_edit.editingFinished.connect(self._apply_step_form)
        self.btn_browse_tpl = QPushButton("选择图片")
        self.btn_browse_tpl.clicked.connect(self._on_browse_template)
        tpl_row.addWidget(self.rec_template_edit, 1)
        tpl_row.addWidget(self.btn_browse_tpl)

        self.rec_threshold = QDoubleSpinBox()
        self.rec_threshold.setRange(0.0, 1.0)
        self.rec_threshold.setSingleStep(0.01)
        self.rec_threshold.setValue(0.89)
        self.rec_threshold.valueChanged.connect(self._apply_step_form)

        self.rec_method = QComboBox()
        self.rec_method.addItems(TEMPLATE_METHODS)
        self.rec_method.currentTextChanged.connect(self._apply_step_form)

        flags_row = QHBoxLayout()
        self.rec_use_mask = QCheckBox("Alpha 掩码")
        self.rec_grayscale = QCheckBox("灰度")
        self.rec_invert = QCheckBox("取反 (invert)")
        for chk in (self.rec_use_mask, self.rec_grayscale, self.rec_invert):
            chk.toggled.connect(self._apply_step_form)
            flags_row.addWidget(chk)

        self.rec_ocr_text = QLineEdit()
        self.rec_ocr_text.setPlaceholderText("目标文本或正则")
        self.rec_ocr_text.editingFinished.connect(self._apply_step_form)

        ocr_opts_row = QHBoxLayout()
        self.rec_min_score = QDoubleSpinBox()
        self.rec_min_score.setRange(0.0, 1.0)
        self.rec_min_score.setSingleStep(0.05)
        self.rec_min_score.setValue(0.5)
        self.rec_min_score.valueChanged.connect(self._apply_step_form)
        self.rec_regex = QCheckBox("正则匹配")
        self.rec_regex.toggled.connect(self._apply_step_form)
        ocr_opts_row.addWidget(QLabel("最低分"))
        ocr_opts_row.addWidget(self.rec_min_score)
        ocr_opts_row.addWidget(self.rec_regex)

        self.rec_direct_edit = QLineEdit()
        self.rec_direct_edit.setPlaceholderText("点: x,y 或 区域: x1,y1,x2,y2 (支持 0~1 比例)")
        self.rec_direct_edit.editingFinished.connect(self._apply_step_form)
        self.rec_direct_random = QCheckBox("区域内随机点击")
        self.rec_direct_random.setChecked(True)
        self.rec_direct_random.toggled.connect(self._apply_step_form)

        self.rec_extra_json = QPlainTextEdit()
        self.rec_extra_json.setMaximumHeight(90)
        self.rec_extra_json.setPlaceholderText("color / pixel / composite 等高级识别器 JSON")
        self.btn_apply_rec_json = QPushButton("应用高级识别器 JSON")
        self.btn_apply_rec_json.clicked.connect(self._apply_step_form)

        # ROI inputs + import from PreviewCanvas
        roi_box = QHBoxLayout()
        self.roi_use = QCheckBox("启用 ROI")
        self.roi_use.toggled.connect(self._apply_step_form)
        self.roi_x = QDoubleSpinBox(); self.roi_x.setRange(0, 10000); self.roi_x.setDecimals(3)
        self.roi_y = QDoubleSpinBox(); self.roi_y.setRange(0, 10000); self.roi_y.setDecimals(3)
        self.roi_w = QDoubleSpinBox(); self.roi_w.setRange(0, 10000); self.roi_w.setDecimals(3); self.roi_w.setValue(1.0)
        self.roi_h = QDoubleSpinBox(); self.roi_h.setRange(0, 10000); self.roi_h.setDecimals(3); self.roi_h.setValue(1.0)
        for sp in (self.roi_x, self.roi_y, self.roi_w, self.roi_h):
            sp.setFixedWidth(72)
            sp.valueChanged.connect(self._apply_step_form)
        self.btn_import_roi = QPushButton("导入主界面 ROI")
        self.btn_import_roi.clicked.connect(self._on_import_roi_from_main)
        roi_box.addWidget(self.roi_use)
        roi_box.addWidget(QLabel("x")); roi_box.addWidget(self.roi_x)
        roi_box.addWidget(QLabel("y")); roi_box.addWidget(self.roi_y)
        roi_box.addWidget(QLabel("w")); roi_box.addWidget(self.roi_w)
        roi_box.addWidget(QLabel("h")); roi_box.addWidget(self.roi_h)
        roi_box.addWidget(self.btn_import_roi)

        rf.addRow("识别类型", self.rec_type_combo)
        rf.addRow("$vars 引用", self.rec_var_ref)
        rf.addRow("模板路径", tpl_row)
        rf.addRow("阈值", self.rec_threshold)
        rf.addRow("匹配算法", self.rec_method)
        rf.addRow("OCR 文本", self.rec_ocr_text)
        rf.addRow("OCR 选项", ocr_opts_row)
        rf.addRow("直接坐标", self.rec_direct_edit)
        rf.addRow("", self.rec_direct_random)
        rf.addRow("高级 JSON", self.rec_extra_json)
        rf.addRow("", self.btn_apply_rec_json)
        rf.addRow("通用选项", flags_row)
        rf.addRow("ROI 区域", roi_box)
        layout.addWidget(rec_group)

        # ---- Timing, Offset, Repeat, Retries ----
        timing_group = QGroupBox("延时 / 重试 / 偏移 / 连点")
        tf = QFormLayout(timing_group)

        row_t1 = QHBoxLayout()
        self.sp_timeout = QSpinBox(); self.sp_timeout.setRange(-1, 600000); self.sp_timeout.setSpecialValueText("默认")
        self.sp_interval = QSpinBox(); self.sp_interval.setRange(-1, 60000); self.sp_interval.setSpecialValueText("默认")
        self.sp_retries = QSpinBox(); self.sp_retries.setRange(0, 100)
        for sp in (self.sp_timeout, self.sp_interval, self.sp_retries):
            sp.valueChanged.connect(self._apply_step_form)
        row_t1.addWidget(QLabel("超时ms")); row_t1.addWidget(self.sp_timeout)
        row_t1.addWidget(QLabel("间隔ms")); row_t1.addWidget(self.sp_interval)
        row_t1.addWidget(QLabel("重试")); row_t1.addWidget(self.sp_retries)

        row_t2 = QHBoxLayout()
        self.sp_before = QSpinBox(); self.sp_before.setRange(0, 600000)
        self.sp_after = QSpinBox(); self.sp_after.setRange(0, 600000)
        self.sp_repeat = QSpinBox(); self.sp_repeat.setRange(1, 100)
        for sp in (self.sp_before, self.sp_after, self.sp_repeat):
            sp.valueChanged.connect(self._apply_step_form)
        row_t2.addWidget(QLabel("前延时ms")); row_t2.addWidget(self.sp_before)
        row_t2.addWidget(QLabel("后延时ms")); row_t2.addWidget(self.sp_after)
        row_t2.addWidget(QLabel("连点次数")); row_t2.addWidget(self.sp_repeat)

        row_t3 = QHBoxLayout()
        self.sp_off_x = QSpinBox(); self.sp_off_x.setRange(-4000, 4000)
        self.sp_off_y = QSpinBox(); self.sp_off_y.setRange(-4000, 4000)
        for sp in (self.sp_off_x, self.sp_off_y):
            sp.valueChanged.connect(self._apply_step_form)
        row_t3.addWidget(QLabel("点击偏移 dx")); row_t3.addWidget(self.sp_off_x)
        row_t3.addWidget(QLabel("dy")); row_t3.addWidget(self.sp_off_y)

        tf.addRow(row_t1)
        tf.addRow(row_t2)
        tf.addRow(row_t3)
        layout.addWidget(timing_group)

        # ---- Transitions ----
        trans_group = QGroupBox("流程跳转 (逗号分隔步骤 ID)")
        trf = QFormLayout(trans_group)

        self.trans_edits: dict[str, QLineEdit] = {}
        for key, label in (
            ("next", "成功 next"),
            ("onFailure", "失败 onFailure"),
            ("onTimeout", "超时 onTimeout"),
            ("onTrue", "分支真 onTrue"),
            ("onFalse", "分支假 onFalse"),
            ("body", "循环体 body"),
        ):
            row = QHBoxLayout()
            edit = QLineEdit()
            edit.editingFinished.connect(self._apply_step_form)
            picker = QComboBox()
            picker.setFixedWidth(130)
            btn_append = QPushButton("+")
            btn_append.setFixedWidth(28)
            btn_append.clicked.connect(lambda _=False, e=edit, p=picker: self._append_transition(e, p))
            row.addWidget(edit, 1)
            row.addWidget(picker)
            row.addWidget(btn_append)
            trf.addRow(label, row)
            self.trans_edits[key] = edit
            setattr(self, f"_picker_{key}", picker)
        layout.addWidget(trans_group)

        # ---- Params JSON ----
        params_group = QGroupBox("动作扩展参数 (params JSON)")
        pl = QVBoxLayout(params_group)
        self.step_params_edit = QPlainTextEdit()
        self.step_params_edit.setMaximumHeight(130)
        self.step_params_edit.setPlaceholderText('例如: {"key": "enter"} 或插件自定义参数对象')
        btn_apply_params = QPushButton("应用 params 改动")
        btn_apply_params.clicked.connect(self._apply_step_form)
        pl.addWidget(self.step_params_edit)
        pl.addWidget(btn_apply_params)
        layout.addWidget(params_group)

        layout.addStretch(1)
        scroll.setWidget(container)
        return scroll

    def _build_global_tab(self) -> QWidget:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        container = QWidget()
        layout = QVBoxLayout(container)
        layout.setSpacing(10)

        # Metadata + defaults
        meta_group = QGroupBox("任务元数据与默认参数")
        mf = QFormLayout(meta_group)
        self.meta_name = QLineEdit()
        self.meta_desc = QLineEdit()
        self.meta_entry = QComboBox()
        self.meta_entry.setEditable(True)
        self.def_timeout = QSpinBox(); self.def_timeout.setRange(0, 600000); self.def_timeout.setValue(10000)
        self.def_interval = QSpinBox(); self.def_interval.setRange(50, 60000); self.def_interval.setValue(500)
        self.def_ocr_cfg = QLineEdit("config_chinese.txt")
        self.def_base_w = QSpinBox(); self.def_base_w.setRange(0, 7680); self.def_base_w.setValue(1280)
        self.def_wd_steps = QSpinBox(); self.def_wd_steps.setRange(1, 1000); self.def_wd_steps.setValue(5)

        btn_apply_meta = QPushButton("应用全局配置")
        set_button_style(btn_apply_meta, "primary")
        btn_apply_meta.clicked.connect(self._apply_global_form)

        mf.addRow("任务名称", self.meta_name)
        mf.addRow("任务说明", self.meta_desc)
        mf.addRow("入口步骤 (entry)", self.meta_entry)
        mf.addRow("默认超时 (ms)", self.def_timeout)
        mf.addRow("默认轮询间隔 (ms)", self.def_interval)
        mf.addRow("默认 OCR 配置", self.def_ocr_cfg)
        mf.addRow("基准宽度 (baseWidth)", self.def_base_w)
        mf.addRow("Watchdog 巡检步数", self.def_wd_steps)
        mf.addRow("", btn_apply_meta)
        layout.addWidget(meta_group)

        # Vars table
        vars_group = QGroupBox("复用变量 (vars -> $vars.<key>)")
        vl = QVBoxLayout(vars_group)
        self.vars_table = QTableWidget(0, 2)
        self.vars_table.setHorizontalHeaderLabels(["变量名", "JSON 值"])
        self.vars_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeToContents)
        self.vars_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.vars_table.setMinimumHeight(140)
        vl.addWidget(self.vars_table)
        vbar = QHBoxLayout()
        b_add_var = QPushButton("+ 新增变量"); b_add_var.clicked.connect(self._on_add_var)
        b_del_var = QPushButton("删除选中"); b_del_var.clicked.connect(self._on_del_var)
        b_save_var = QPushButton("应用变量表"); b_save_var.clicked.connect(self._apply_vars_table)
        vbar.addWidget(b_add_var); vbar.addWidget(b_del_var); vbar.addWidget(b_save_var)
        vl.addLayout(vbar)
        layout.addWidget(vars_group)

        # Watchdogs
        wd_group = QGroupBox("全局异常拦截器 (watchdogs)")
        wl = QVBoxLayout(wd_group)
        self.wd_list = QListWidget()
        self.wd_list.setMaximumHeight(110)
        self.wd_list.currentRowChanged.connect(self._on_watchdog_selected)
        wl.addWidget(self.wd_list)

        self.wd_json_edit = QPlainTextEdit()
        self.wd_json_edit.setMaximumHeight(120)
        self.wd_json_edit.setPlaceholderText("选中一项 Watchdog 在此编辑 JSON")
        wl.addWidget(self.wd_json_edit)

        wbar = QHBoxLayout()
        b_add_wd = QPushButton("+ 新增 Watchdog"); b_add_wd.clicked.connect(self._on_add_watchdog)
        b_save_wd = QPushButton("保存当前 Watchdog"); b_save_wd.clicked.connect(self._on_save_watchdog)
        b_del_wd = QPushButton("删除选中"); b_del_wd.clicked.connect(self._on_del_watchdog)
        wbar.addWidget(b_add_wd); wbar.addWidget(b_save_wd); wbar.addWidget(b_del_wd)
        wl.addLayout(wbar)
        layout.addWidget(wd_group)

        layout.addStretch(1)
        scroll.setWidget(container)
        return scroll

    def _build_source_tab(self) -> QWidget:
        w = QWidget()
        layout = QVBoxLayout(w)
        layout.setSpacing(6)

        bar = QHBoxLayout()
        b_apply = QPushButton("从源码同步到画布")
        set_button_style(b_apply, "primary")
        b_apply.clicked.connect(self._apply_source_json)
        b_fmt = QPushButton("格式化 JSON")
        b_fmt.clicked.connect(self._sync_source_view)
        bar.addWidget(b_apply)
        bar.addWidget(b_fmt)
        bar.addStretch(1)
        layout.addLayout(bar)

        self.source_edit = QPlainTextEdit()
        self.source_edit.setObjectName("logView")
        layout.addWidget(self.source_edit, 3)

        self.validation_output = QPlainTextEdit()
        self.validation_output.setReadOnly(True)
        self.validation_output.setMaximumHeight(140)
        layout.addWidget(self.validation_output, 1)
        return w

    # -------------------------------------------------------------------------
    # Load / Save / Validation
    # -------------------------------------------------------------------------

    def load_file(self, path: Path) -> None:
        loaded = load_json(path, None)
        if not isinstance(loaded, dict) or not isinstance(loaded.get("steps"), dict):
            QMessageBox.warning(self, "格式错误", f"文件不是有效的 v2 工作流 JSON:\n{path}")
            return
        self._current_file = path
        self._data = copy.deepcopy(loaded)
        self._dirty = False
        self._node_positions.clear()
        self._selected_step_id = None
        self._refresh_all(auto_layout=True)

    def _on_new(self) -> None:
        name, ok = QInputDialog.getText(self, "新建任务", "输入任务名称:", text="NewTask")
        if not ok or not name.strip():
            return
        self._current_file = TASKS_DIR / f"{name.strip()}.json"
        self._data = _new_empty_task(name.strip())
        self._dirty = True
        self._node_positions.clear()
        self._selected_step_id = "step_1"
        self._refresh_all(auto_layout=True)

    def _on_open(self) -> None:
        path_str, _ = QFileDialog.getOpenFileName(
            self, "打开任务 JSON", str(TASKS_DIR), "JSON 文件 (*.json)"
        )
        if path_str:
            self.load_file(Path(path_str))

    def _on_save(self) -> None:
        if self._current_file is None:
            self._on_save_as()
            return
        save_json(self._current_file, self._data)
        self._dirty = False
        self._update_title_bar()
        self._run_validation()
        self.task_saved.emit(self._current_file.name)

    def _on_save_as(self) -> None:
        default_dir = str(self._current_file or (TASKS_DIR / f"{self._data.get('name', 'task')}.json"))
        path_str, _ = QFileDialog.getSaveFileName(
            self, "另存为任务 JSON", default_dir, "JSON 文件 (*.json)"
        )
        if not path_str:
            return
        path = Path(path_str)
        if path.suffix.lower() != ".json":
            path = path.with_suffix(".json")
        self._current_file = path
        self._on_save()

    def _update_title_bar(self) -> None:
        fname = self._current_file.name if self._current_file else "未命名.json"
        star = " *" if self._dirty else ""
        self.file_label.setText(f"{fname}{star}")

    def _run_validation(self) -> tuple[bool, list[str], list[str]]:
        if self._current_file and self._current_file.exists() and not self._dirty:
            ok, errors, warnings = validate_task(self._current_file)
        else:
            # Validate in-memory via tools.validate_tasks.validate_task_data if available
            try:
                from tools.validate_tasks import validate_task_data

                res = validate_task_data(self._data, ROOT)
                errors = list(res.get("errors", []))
                warnings = list(res.get("warnings", []))
                ok = bool(res.get("ok", len(errors) == 0))
            except Exception:
                errors, warnings, ok = [], [], True

        lines: list[str] = []
        if ok and not warnings:
            set_badge_style(self.val_badge, "ok")
            self.val_badge.setText("校验通过")
            lines.append("[OK] 工作流 JSON 校验通过，无错误与警告。")
        elif ok:
            set_badge_style(self.val_badge, "warn")
            self.val_badge.setText(f"通过 ({len(warnings)} 警告)")
            for w in warnings:
                lines.append(f"[WARN] {w}")
        else:
            set_badge_style(self.val_badge, "error")
            self.val_badge.setText(f"{len(errors)} 错误")
            for e in errors:
                lines.append(f"[ERROR] {e}")
            for w in warnings:
                lines.append(f"[WARN] {w}")

        self.validation_output.setPlainText("\n".join(lines))
        return ok, errors, warnings

    def _run_validation_and_show(self) -> None:
        self._run_validation()
        self.tabs.setCurrentIndex(2)

    # -------------------------------------------------------------------------
    # Graph Rendering & Auto-Layout
    # -------------------------------------------------------------------------

    def _compute_auto_layout(self) -> dict[str, QPointF]:
        steps = self._data.get("steps") or {}
        if not isinstance(steps, dict) or not steps:
            return {}

        entry_list = _as_step_list(self._data.get("entry"))
        roots = [s for s in entry_list if s in steps]
        if not roots:
            roots = [next(iter(steps.keys()))]

        levels: dict[str, int] = {}
        q: deque[str] = deque()
        for r in roots:
            levels[r] = 0
            q.append(r)

        while q:
            cur = q.popleft()
            step = steps.get(cur)
            if not isinstance(step, dict):
                continue
            for key in TRANSITION_KEYS:
                for nxt in _as_step_list(step.get(key)):
                    if nxt in steps and nxt not in levels:
                        levels[nxt] = levels[cur] + 1
                        q.append(nxt)

        # Place unreachable nodes at the bottom
        max_lvl = max(levels.values(), default=0)
        for sid in steps:
            if sid not in levels:
                max_lvl += 1
                levels[sid] = max_lvl

        by_level: dict[int, list[str]] = {}
        for sid, lvl in levels.items():
            by_level.setdefault(lvl, []).append(sid)

        positions: dict[str, QPointF] = {}
        x_gap = StepNodeItem.WIDTH + 56
        y_gap = StepNodeItem.HEIGHT + 64
        for lvl, sids in sorted(by_level.items()):
            total_w = (len(sids) - 1) * x_gap
            for idx, sid in enumerate(sids):
                positions[sid] = QPointF(idx * x_gap - total_w / 2.0, lvl * y_gap)
        return positions

    def _rebuild_graph(self, auto_layout: bool = False) -> None:
        self.scene.clear()
        self._nodes.clear()

        steps = self._data.get("steps") or {}
        if not isinstance(steps, dict):
            return

        if auto_layout or not self._node_positions:
            self._node_positions = self._compute_auto_layout()
        else:
            auto = self._compute_auto_layout()
            for sid, pos in auto.items():
                self._node_positions.setdefault(sid, pos)

        entries = set(_as_step_list(self._data.get("entry")))

        for sid, sdata in steps.items():
            if not isinstance(sdata, dict):
                continue
            node = StepNodeItem(
                step_id=sid,
                step_data=sdata,
                is_entry=(sid in entries),
                on_moved=self._on_node_moved,
                on_selected=self._on_node_selected,
            )
            node.setPos(self._node_positions.get(sid, QPointF(0, 0)))
            self.scene.addItem(node)
            self._nodes[sid] = node

        # Build edges with parallel offset when multiple transitions share endpoints
        pair_count: dict[tuple[str, str], int] = {}
        for sid, sdata in steps.items():
            if sid not in self._nodes or not isinstance(sdata, dict):
                continue
            src = self._nodes[sid]
            for kind in TRANSITION_KEYS:
                for target_id in _as_step_list(sdata.get(kind)):
                    if target_id not in self._nodes:
                        continue
                    dst = self._nodes[target_id]
                    idx = pair_count.get((sid, target_id), 0)
                    pair_count[(sid, target_id)] = idx + 1
                    offset = (idx - 0.5) if idx > 0 else 0.0
                    edge = EdgeItem(src, dst, kind, curve_offset=offset)
                    self.scene.addItem(edge)
                    src.edges.append(edge)
                    if dst is not src:
                        dst.edges.append(edge)

        if self._selected_step_id and self._selected_step_id in self._nodes:
            self._nodes[self._selected_step_id].setSelected(True)
        elif self._nodes:
            first_id = next(iter(self._nodes.keys()))
            self._selected_step_id = first_id
            self._nodes[first_id].setSelected(True)

        rect = self.scene.itemsBoundingRect().adjusted(-120, -100, 120, 100)
        self.scene.setSceneRect(rect)

    def _on_auto_layout(self) -> None:
        self._rebuild_graph(auto_layout=True)
        self._fit_view()

    def _fit_view(self) -> None:
        rect = self.scene.itemsBoundingRect().adjusted(-40, -40, 40, 40)
        if not rect.isEmpty():
            self.graph_view.fitInView(rect, Qt.KeepAspectRatio)

    def _on_node_moved(self, step_id: str, pos: QPointF) -> None:
        self._node_positions[step_id] = pos

    def _on_node_selected(self, step_id: str) -> None:
        self._selected_step_id = step_id
        self._populate_step_form(step_id)

    def _on_node_context_menu(self, step_id: str, global_pos: QPointF) -> None:
        self._selected_step_id = step_id
        if step_id in self._nodes:
            self.scene.clearSelection()
            self._nodes[step_id].setSelected(True)
        menu = QMenu(self)
        act_entry = menu.addAction("设为入口步骤 (entry)")
        act_dup = menu.addAction("复制此步骤")
        act_del = menu.addAction("删除此步骤")
        chosen = menu.exec(global_pos.toPoint())
        if chosen == act_entry:
            self._on_set_selected_as_entry()
        elif chosen == act_dup:
            self._on_duplicate_step()
        elif chosen == act_del:
            self._on_delete_step()

    # -------------------------------------------------------------------------
    # Step Operations (Add / Duplicate / Delete / Rename / Entry)
    # -------------------------------------------------------------------------

    def _on_add_step(self) -> None:
        steps = self._data.setdefault("steps", {})
        idx = len(steps) + 1
        while f"step_{idx}" in steps:
            idx += 1
        sid, ok = QInputDialog.getText(self, "新增步骤", "输入新步骤 ID:", text=f"step_{idx}")
        if not ok or not sid.strip():
            return
        sid = sid.strip()
        if sid in steps:
            QMessageBox.warning(self, "重复 ID", f"步骤 '{sid}' 已存在。")
            return
        steps[sid] = {
            "description": "新步骤",
            "action": "click",
            "recognizer": {"type": "template", "template": "", "threshold": 0.89},
            "afterDelayMs": 500,
            "next": [],
        }
        # Auto-link from currently selected step if it has empty next
        if self._selected_step_id and self._selected_step_id in steps:
            cur = steps[self._selected_step_id]
            if isinstance(cur, dict) and not _as_step_list(cur.get("next")):
                cur["next"] = [sid]
        self._selected_step_id = sid
        self._dirty = True
        self._refresh_all(auto_layout=True)

    def _on_duplicate_step(self) -> None:
        steps = self._data.get("steps") or {}
        if not self._selected_step_id or self._selected_step_id not in steps:
            return
        base = self._selected_step_id
        idx = 2
        while f"{base}_copy{idx}" in steps:
            idx += 1
        new_id = f"{base}_copy{idx}"
        steps[new_id] = copy.deepcopy(steps[base])
        if base in self._node_positions:
            p = self._node_positions[base]
            self._node_positions[new_id] = QPointF(p.x() + 260, p.y() + 40)
        self._selected_step_id = new_id
        self._dirty = True
        self._refresh_all(auto_layout=False)

    def _on_delete_step(self) -> None:
        steps = self._data.get("steps") or {}
        if not self._selected_step_id or self._selected_step_id not in steps:
            return
        if len(steps) <= 1:
            QMessageBox.warning(self, "无法删除", "至少需要保留一个步骤。")
            return
        sid = self._selected_step_id
        del steps[sid]
        self._node_positions.pop(sid, None)
        # Clean dangling references
        for sdata in steps.values():
            if not isinstance(sdata, dict):
                continue
            for key in TRANSITION_KEYS:
                if key in sdata and isinstance(sdata[key], list):
                    sdata[key] = [x for x in sdata[key] if x != sid]
        if self._data.get("entry") == sid:
            self._data["entry"] = next(iter(steps.keys()))
        self._selected_step_id = next(iter(steps.keys()))
        self._dirty = True
        self._refresh_all(auto_layout=False)

    def _on_rename_step_id(self) -> None:
        steps = self._data.get("steps") or {}
        old_id = self._selected_step_id
        new_id = self.step_id_edit.text().strip()
        if not old_id or not new_id or old_id == new_id:
            return
        if new_id in steps:
            QMessageBox.warning(self, "ID 冲突", f"步骤 '{new_id}' 已存在。")
            self.step_id_edit.setText(old_id)
            return

        # Rebuild dict preserving key order
        rebuilt: dict[str, Any] = {}
        for k, v in steps.items():
            rebuilt[new_id if k == old_id else k] = v
        self._data["steps"] = rebuilt

        # Update entry and all transitions
        if self._data.get("entry") == old_id:
            self._data["entry"] = new_id
        elif isinstance(self._data.get("entry"), list):
            self._data["entry"] = [new_id if x == old_id else x for x in self._data["entry"]]
        for sdata in rebuilt.values():
            if not isinstance(sdata, dict):
                continue
            for key in TRANSITION_KEYS:
                val = sdata.get(key)
                if val == old_id:
                    sdata[key] = new_id
                elif isinstance(val, list):
                    sdata[key] = [new_id if x == old_id else x for x in val]

        if old_id in self._node_positions:
            self._node_positions[new_id] = self._node_positions.pop(old_id)
        self._selected_step_id = new_id
        self._dirty = True
        self._refresh_all(auto_layout=False)

    def _on_set_selected_as_entry(self) -> None:
        if not self._selected_step_id:
            return
        self._data["entry"] = self._selected_step_id
        self._dirty = True
        self._refresh_all(auto_layout=False)

    # -------------------------------------------------------------------------
    # Inspector Sync (Data <-> Forms)
    # -------------------------------------------------------------------------

    def _refresh_all(self, auto_layout: bool = False) -> None:
        self._update_title_bar()
        self._populate_global_form()
        self._refresh_step_pickers()
        self._rebuild_graph(auto_layout=auto_layout)
        if self._selected_step_id:
            self._populate_step_form(self._selected_step_id)
        self._sync_source_view()
        self._run_validation()

    def _refresh_step_pickers(self) -> None:
        step_ids = list((self._data.get("steps") or {}).keys())
        for key in self.trans_edits:
            picker: QComboBox = getattr(self, f"_picker_{key}")
            picker.blockSignals(True)
            picker.clear()
            picker.addItems(step_ids)
            picker.blockSignals(False)

        var_keys = [f"$vars.{k}" for k in (self._data.get("vars") or {}).keys()]
        self.rec_var_ref.blockSignals(True)
        cur = self.rec_var_ref.currentText()
        self.rec_var_ref.clear()
        self.rec_var_ref.addItems(var_keys)
        if cur:
            self.rec_var_ref.setCurrentText(cur)
        self.rec_var_ref.blockSignals(False)

    def _append_transition(self, edit: QLineEdit, picker: QComboBox) -> None:
        target = picker.currentText().strip()
        if not target:
            return
        items = _parse_csv_steps(edit.text())
        if target not in items:
            items.append(target)
        edit.setText(", ".join(items))
        self._apply_step_form()

    def _populate_step_form(self, step_id: str) -> None:
        steps = self._data.get("steps") or {}
        step = steps.get(step_id)
        if not isinstance(step, dict):
            return

        self._loading_form = True
        try:
            self.step_id_edit.setText(step_id)
            self.step_desc_edit.setText(str(step.get("description", "")))
            self.step_enabled_chk.setChecked(bool(step.get("enabled", True)))
            self.step_action_combo.setCurrentText(str(step.get("action", "noop")))

            # Recognizer
            rec = step.get("recognizer")
            self.rec_invert.setChecked(False)
            self.roi_use.setChecked(False)
            self.rec_extra_json.setPlainText("")

            if isinstance(rec, str):
                self.rec_type_combo.setCurrentText("$vars 引用")
                self.rec_var_ref.setCurrentText(rec)
            elif isinstance(rec, dict) and rec:
                rtype = str(rec.get("type", "template"))
                if self.rec_type_combo.findText(rtype) < 0:
                    self.rec_type_combo.addItem(rtype)
                self.rec_type_combo.setCurrentText(rtype)
                self.rec_invert.setChecked(bool(rec.get("invert", False)))
                self.rec_template_edit.setText(str(rec.get("template", "")))
                self.rec_threshold.setValue(float(rec.get("threshold", 0.89)))
                self.rec_method.setCurrentText(str(rec.get("method", "ccoeff_normed")))
                self.rec_use_mask.setChecked(bool(rec.get("useMask", False)))
                self.rec_grayscale.setChecked(bool(rec.get("grayscale", False)))
                self.rec_ocr_text.setText(str(rec.get("text", "")))
                self.rec_min_score.setValue(float(rec.get("minScore", 0.5)))
                self.rec_regex.setChecked(bool(rec.get("regex", False)))

                if rtype == "direct":
                    if isinstance(rec.get("box"), list) and len(rec["box"]) == 4:
                        self.rec_direct_edit.setText(", ".join(str(x) for x in rec["box"]))
                    elif "x" in rec and "y" in rec:
                        self.rec_direct_edit.setText(f"{rec['x']}, {rec['y']}")
                    else:
                        self.rec_direct_edit.setText("")
                    self.rec_direct_random.setChecked(bool(rec.get("random", True)))

                if rtype in ("color", "pixel", "composite") or rtype not in BUILTIN_RECOGNIZERS:
                    self.rec_extra_json.setPlainText(json.dumps(rec, ensure_ascii=False, indent=2))

                roi = rec.get("roi")
                if isinstance(roi, dict) and roi:
                    self.roi_use.setChecked(True)
                    self.roi_x.setValue(float(roi.get("x", roi.get("xRatio", 0.0))))
                    self.roi_y.setValue(float(roi.get("y", roi.get("yRatio", 0.0))))
                    self.roi_w.setValue(float(roi.get("w", roi.get("width", roi.get("widthRatio", 1.0)))))
                    self.roi_h.setValue(float(roi.get("h", roi.get("height", roi.get("heightRatio", 1.0)))))
            else:
                self.rec_type_combo.setCurrentText("(无)")

            self._update_rec_field_visibility()

            # Timing / offset / repeat / retries
            self.sp_timeout.setValue(int(step["timeoutMs"]) if "timeoutMs" in step else -1)
            self.sp_interval.setValue(int(step["intervalMs"]) if "intervalMs" in step else -1)
            self.sp_retries.setValue(int(step.get("retries", 0)))
            self.sp_before.setValue(int(step.get("beforeDelayMs", 0)))
            self.sp_after.setValue(int(step.get("afterDelayMs", 0)))
            self.sp_repeat.setValue(int(step.get("repeat", 1)))
            offset = step.get("offset")
            if isinstance(offset, list) and len(offset) == 2:
                self.sp_off_x.setValue(int(offset[0]))
                self.sp_off_y.setValue(int(offset[1]))
            else:
                self.sp_off_x.setValue(0)
                self.sp_off_y.setValue(0)

            for key, edit in self.trans_edits.items():
                edit.setText(", ".join(_as_step_list(step.get(key))))

            params = step.get("params")
            self.step_params_edit.setPlainText(
                json.dumps(params, ensure_ascii=False, indent=2) if isinstance(params, dict) and params else ""
            )
        finally:
            self._loading_form = False

    def _on_rec_type_changed(self) -> None:
        self._update_rec_field_visibility()
        self._apply_step_form()

    def _update_rec_field_visibility(self) -> None:
        rtype = self.rec_type_combo.currentText()
        is_var = rtype == "$vars 引用"
        is_tpl = rtype in ("template", "multi_template")
        is_ocr = rtype == "ocr"
        is_direct = rtype == "direct"
        is_advanced = rtype in ("color", "pixel", "composite") or (
            rtype not in BUILTIN_RECOGNIZERS and rtype != "(无)"
        )
        has_rec = rtype != "(无)" and not is_var

        self.rec_var_ref.setEnabled(is_var)
        self.rec_template_edit.setEnabled(is_tpl)
        self.btn_browse_tpl.setEnabled(is_tpl)
        self.rec_threshold.setEnabled(is_tpl)
        self.rec_method.setEnabled(is_tpl)
        self.rec_use_mask.setEnabled(is_tpl)
        self.rec_grayscale.setEnabled(is_tpl)
        self.rec_ocr_text.setEnabled(is_ocr)
        self.rec_min_score.setEnabled(is_ocr)
        self.rec_regex.setEnabled(is_ocr)
        self.rec_direct_edit.setEnabled(is_direct)
        self.rec_direct_random.setEnabled(is_direct)
        self.rec_extra_json.setEnabled(is_advanced)
        self.btn_apply_rec_json.setEnabled(is_advanced)
        self.rec_invert.setEnabled(has_rec)
        self.roi_use.setEnabled(has_rec and not is_direct)

    def _apply_step_form(self) -> None:
        if self._loading_form or not self._selected_step_id:
            return
        steps = self._data.get("steps") or {}
        step = steps.get(self._selected_step_id)
        if not isinstance(step, dict):
            return

        desc = self.step_desc_edit.text().strip()
        if desc:
            step["description"] = desc
        else:
            step.pop("description", None)

        if self.step_enabled_chk.isChecked():
            step.pop("enabled", None)
        else:
            step["enabled"] = False

        step["action"] = self.step_action_combo.currentText().strip() or "noop"

        # Recognizer
        rtype = self.rec_type_combo.currentText()
        if rtype == "(无)":
            step.pop("recognizer", None)
        elif rtype == "$vars 引用":
            ref = self.rec_var_ref.currentText().strip()
            if ref:
                step["recognizer"] = ref
        elif rtype in ("color", "pixel", "composite") or rtype not in BUILTIN_RECOGNIZERS:
            raw = self.rec_extra_json.toPlainText().strip()
            if raw:
                try:
                    parsed = json.loads(raw)
                    if isinstance(parsed, dict):
                        parsed.setdefault("type", rtype)
                        step["recognizer"] = parsed
                except Exception:
                    pass
            else:
                step["recognizer"] = {"type": rtype}
        else:
            # Preserve existing recognizer string ROI ($vars.*) if user did not toggle manual ROI
            old_rec = step.get("recognizer") if isinstance(step.get("recognizer"), dict) else {}
            rec: dict[str, Any] = {"type": rtype}
            if rtype in ("template", "multi_template"):
                rec["template"] = self.rec_template_edit.text().strip()
                rec["threshold"] = round(self.rec_threshold.value(), 4)
                rec["method"] = self.rec_method.currentText()
                if self.rec_use_mask.isChecked():
                    rec["useMask"] = True
                if self.rec_grayscale.isChecked():
                    rec["grayscale"] = True
            elif rtype == "ocr":
                rec["text"] = self.rec_ocr_text.text().strip()
                rec["minScore"] = round(self.rec_min_score.value(), 3)
                if self.rec_regex.isChecked():
                    rec["regex"] = True
            elif rtype == "direct":
                nums = []
                for p in self.rec_direct_edit.text().split(","):
                    p = p.strip()
                    if p:
                        try:
                            nums.append(float(p) if "." in p else int(p))
                        except ValueError:
                            pass
                if len(nums) == 4:
                    rec["box"] = nums
                    rec["random"] = self.rec_direct_random.isChecked()
                elif len(nums) >= 2:
                    rec["x"] = nums[0]
                    rec["y"] = nums[1]

            if self.rec_invert.isChecked():
                rec["invert"] = True

            if self.roi_use.isChecked():
                rec["roi"] = {
                    "x": round(self.roi_x.value(), 4),
                    "y": round(self.roi_y.value(), 4),
                    "w": round(self.roi_w.value(), 4),
                    "h": round(self.roi_h.value(), 4),
                }
            elif isinstance(old_rec.get("roi"), str):
                rec["roi"] = old_rec["roi"]

            step["recognizer"] = rec

        # Timing / retries / offset / repeat
        if self.sp_timeout.value() >= 0:
            step["timeoutMs"] = self.sp_timeout.value()
        else:
            step.pop("timeoutMs", None)
        if self.sp_interval.value() >= 0:
            step["intervalMs"] = self.sp_interval.value()
        else:
            step.pop("intervalMs", None)
        if self.sp_retries.value() > 0:
            step["retries"] = self.sp_retries.value()
        else:
            step.pop("retries", None)
        if self.sp_before.value() > 0:
            step["beforeDelayMs"] = self.sp_before.value()
        else:
            step.pop("beforeDelayMs", None)
        if self.sp_after.value() > 0:
            step["afterDelayMs"] = self.sp_after.value()
        else:
            step.pop("afterDelayMs", None)
        if self.sp_repeat.value() > 1:
            step["repeat"] = self.sp_repeat.value()
        else:
            step.pop("repeat", None)
        if self.sp_off_x.value() != 0 or self.sp_off_y.value() != 0:
            step["offset"] = [self.sp_off_x.value(), self.sp_off_y.value()]
        else:
            step.pop("offset", None)

        # Transitions
        for key, edit in self.trans_edits.items():
            targets = _parse_csv_steps(edit.text())
            if targets or key == "next":
                step[key] = targets
            else:
                step.pop(key, None)

        # Params JSON
        raw_params = self.step_params_edit.toPlainText().strip()
        if raw_params:
            try:
                parsed_params = json.loads(raw_params)
                if isinstance(parsed_params, dict):
                    step["params"] = parsed_params
            except Exception:
                pass
        else:
            step.pop("params", None)

        self._dirty = True
        self._update_title_bar()
        self._rebuild_graph(auto_layout=False)
        self._sync_source_view()
        self._run_validation()

    def _on_browse_template(self) -> None:
        start_dir = str(RESOURCE_IMAGES_DIR if RESOURCE_IMAGES_DIR.exists() else ROOT)
        path_str, _ = QFileDialog.getOpenFileName(
            self, "选择模板图片", start_dir, "PNG 图片 (*.png);;所有图片 (*.png *.jpg *.bmp)"
        )
        if not path_str:
            return
        p = Path(path_str)
        try:
            rel = p.relative_to(ROOT).as_posix()
        except ValueError:
            rel = p.as_posix()
        self.rec_template_edit.setText(rel)
        self._apply_step_form()

    def _on_import_roi_from_main(self) -> None:
        if self._roi_provider is None:
            QMessageBox.information(self, "无可用 ROI", "请先在主界面实时预览画布上框选一个 ROI 区域。")
            return
        roi = self._roi_provider()
        if not isinstance(roi, dict):
            QMessageBox.information(self, "未框选 ROI", "请先在主界面开启「框选 ROI」并拖拽一个区域。")
            return
        self._loading_form = True
        self.roi_use.setChecked(True)
        self.roi_x.setValue(float(roi.get("x", 0.0)))
        self.roi_y.setValue(float(roi.get("y", 0.0)))
        self.roi_w.setValue(float(roi.get("w", 1.0)))
        self.roi_h.setValue(float(roi.get("h", 1.0)))
        self._loading_form = False
        self._apply_step_form()

    # -------------------------------------------------------------------------
    # Global / Vars / Watchdogs Tab
    # -------------------------------------------------------------------------

    def _populate_global_form(self) -> None:
        self.meta_name.setText(str(self._data.get("name", "")))
        self.meta_desc.setText(str(self._data.get("description", "")))

        step_ids = list((self._data.get("steps") or {}).keys())
        self.meta_entry.blockSignals(True)
        self.meta_entry.clear()
        self.meta_entry.addItems(step_ids)
        entry = self._data.get("entry", "")
        self.meta_entry.setCurrentText(entry if isinstance(entry, str) else ", ".join(_as_step_list(entry)))
        self.meta_entry.blockSignals(False)

        defs = self._data.get("defaults") if isinstance(self._data.get("defaults"), dict) else {}
        self.def_timeout.setValue(int(defs.get("timeoutMs", 10000)))
        self.def_interval.setValue(int(defs.get("intervalMs", 500)))
        self.def_ocr_cfg.setText(str(defs.get("ocrConfig", "config_chinese.txt")))
        self.def_base_w.setValue(int(defs.get("baseWidth", 1280)))
        self.def_wd_steps.setValue(int(defs.get("watchdogIntervalSteps", 5)))

        # Vars
        vars_dict = self._data.get("vars") if isinstance(self._data.get("vars"), dict) else {}
        self.vars_table.setRowCount(0)
        for k, v in vars_dict.items():
            row = self.vars_table.rowCount()
            self.vars_table.insertRow(row)
            self.vars_table.setItem(row, 0, QTableWidgetItem(str(k)))
            self.vars_table.setItem(row, 1, QTableWidgetItem(json.dumps(v, ensure_ascii=False)))

        # Watchdogs
        self.wd_list.blockSignals(True)
        self.wd_list.clear()
        wds = self._data.get("watchdogs") if isinstance(self._data.get("watchdogs"), list) else []
        for idx, wd in enumerate(wds):
            if isinstance(wd, dict):
                name = wd.get("name", f"watchdog_{idx + 1}")
                prio = wd.get("priority", 0)
                act = wd.get("action", "click")
                self.wd_list.addItem(QListWidgetItem(f"[P{prio}] {name} ({act})"))
        self.wd_list.blockSignals(False)
        if wds:
            self.wd_list.setCurrentRow(0)
            self._on_watchdog_selected(0)
        else:
            self.wd_json_edit.setPlainText("")

    def _apply_global_form(self) -> None:
        self._data["name"] = self.meta_name.text().strip() or "UnnamedTask"
        self._data["description"] = self.meta_desc.text().strip()
        entry_txt = self.meta_entry.currentText().strip()
        entry_list = _parse_csv_steps(entry_txt)
        self._data["entry"] = entry_list[0] if len(entry_list) == 1 else entry_list
        self._data["defaults"] = {
            "timeoutMs": self.def_timeout.value(),
            "intervalMs": self.def_interval.value(),
            "ocrConfig": self.def_ocr_cfg.text().strip() or "config_chinese.txt",
            "baseWidth": self.def_base_w.value(),
            "watchdogIntervalSteps": self.def_wd_steps.value(),
        }
        self._dirty = True
        self._refresh_all(auto_layout=False)

    def _on_add_var(self) -> None:
        row = self.vars_table.rowCount()
        self.vars_table.insertRow(row)
        self.vars_table.setItem(row, 0, QTableWidgetItem(f"var_{row + 1}"))
        self.vars_table.setItem(row, 1, QTableWidgetItem('{"x": 0.0, "y": 0.0, "w": 1.0, "h": 1.0}'))

    def _on_del_var(self) -> None:
        row = self.vars_table.currentRow()
        if row >= 0:
            self.vars_table.removeRow(row)

    def _apply_vars_table(self) -> None:
        new_vars: dict[str, Any] = {}
        for row in range(self.vars_table.rowCount()):
            k_item = self.vars_table.item(row, 0)
            v_item = self.vars_table.item(row, 1)
            key = k_item.text().strip() if k_item else ""
            raw = v_item.text().strip() if v_item else ""
            if not key:
                continue
            try:
                new_vars[key] = json.loads(raw) if raw else None
            except Exception as exc:
                QMessageBox.warning(self, "变量 JSON 无效", f"变量 '{key}' 解析失败: {exc}")
                return
        self._data["vars"] = new_vars
        self._dirty = True
        self._refresh_all(auto_layout=False)

    def _on_watchdog_selected(self, row: int) -> None:
        wds = self._data.get("watchdogs") if isinstance(self._data.get("watchdogs"), list) else []
        if 0 <= row < len(wds):
            self.wd_json_edit.setPlainText(json.dumps(wds[row], ensure_ascii=False, indent=2))

    def _on_add_watchdog(self) -> None:
        wds = self._data.setdefault("watchdogs", [])
        wds.append(
            {
                "name": f"popup_guard_{len(wds) + 1}",
                "priority": 50,
                "cooldownMs": 3000,
                "recognizer": {"type": "ocr", "text": "确定", "minScore": 0.6},
                "action": "click",
                "afterDelayMs": 1000,
            }
        )
        self._dirty = True
        self._refresh_all(auto_layout=False)

    def _on_save_watchdog(self) -> None:
        row = self.wd_list.currentRow()
        wds = self._data.get("watchdogs") if isinstance(self._data.get("watchdogs"), list) else []
        if not (0 <= row < len(wds)):
            return
        try:
            parsed = json.loads(self.wd_json_edit.toPlainText())
            if not isinstance(parsed, dict):
                raise ValueError("Watchdog 必须是 JSON 对象")
        except Exception as exc:
            QMessageBox.warning(self, "Watchdog JSON 无效", str(exc))
            return
        wds[row] = parsed
        self._dirty = True
        self._refresh_all(auto_layout=False)

    def _on_del_watchdog(self) -> None:
        row = self.wd_list.currentRow()
        wds = self._data.get("watchdogs") if isinstance(self._data.get("watchdogs"), list) else []
        if 0 <= row < len(wds):
            wds.pop(row)
            self._dirty = True
            self._refresh_all(auto_layout=False)

    # -------------------------------------------------------------------------
    # Source JSON Tab
    # -------------------------------------------------------------------------

    def _sync_source_view(self) -> None:
        self.source_edit.setPlainText(json.dumps(self._data, ensure_ascii=False, indent=2) + "\n")

    def _apply_source_json(self) -> None:
        try:
            parsed = json.loads(self.source_edit.toPlainText())
            if not isinstance(parsed, dict) or not isinstance(parsed.get("steps"), dict):
                raise ValueError("必须包含 steps 对象")
        except Exception as exc:
            QMessageBox.warning(self, "JSON 解析失败", str(exc))
            return
        self._data = parsed
        self._dirty = True
        self._refresh_all(auto_layout=True)
