"""Interactive visual JSON workflow editor for AutoScriptEngine v2 tasks.

Features:
- Apple/macOS-styled QGraphicsView node-flow canvas with subtle dot grid,
  draggable step cards, and BFS layered auto-layout.
- Direct drag-to-connect ports on nodes (bottom blue port = next, right red port = onFailure),
  selectable edges with Delete/Backspace/context-menu removal.
- Full Undo / Redo stack (Ctrl+Z / Ctrl+Y / Ctrl+Shift+Z) across all edits.
- Subgraph collapse & expand per node (click collapse pill or right-click) with
  collapsed step count badge (+N) and automatic boundary edge re-routing.
- Structured Step Inspector (with live ROI import from MainWindow PreviewCanvas),
  Global/Vars/Watchdog editor, and bi-directional JSON source + live validation.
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
    QKeyEvent,
    QKeySequence,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPainterPathStroker,
    QPen,
    QPolygonF,
    QShortcut,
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
    "goto",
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

TRANSITION_KEYS = ("next", "exceptions", "onFailure", "onTimeout", "onTrue", "onFalse", "body", "nextOnHighestPriority")

EDGE_STYLES: dict[str, tuple[str, Qt.PenStyle, str]] = {
    "next": ("#0A84FF", Qt.SolidLine, "next"),
    "exceptions": ("#FF9F0A", Qt.DashDotLine, "exception"),
    "onFailure": ("#FF453A", Qt.DashLine, "fail"),
    "onTimeout": ("#FF9F0A", Qt.DashLine, "timeout"),
    "onTrue": ("#30D158", Qt.SolidLine, "true"),
    "onFalse": ("#FF375F", Qt.DashLine, "false"),
    "body": ("#BF5AF2", Qt.DashDotLine, "loop"),
    "nextOnHighestPriority": ("#FFD60A", Qt.DashLine, "top"),
}


def _accent_for_action(action: str, enabled: bool) -> QColor:
    if not enabled:
        return QColor("#636366")
    if "." in action:
        return QColor("#FF9F0A")  # Apple Orange for external plugins
    if action in ("click", "doubleClick", "longClick", "swipe", "drag", "keyPress", "inputText"):
        return QColor("#0A84FF")  # Apple Blue
    if action in ("ocr", "waitFor", "waitVanish", "screenshot"):
        return QColor("#BF5AF2")  # Apple Purple
    if action in ("branch", "loop", "callTask", "setVar"):
        return QColor("#30D158")  # Apple Green
    if action == "stop":
        return QColor("#FF453A")  # Apple Red
    return QColor("#8E8E93")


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
# Interactive Graph Items (Ports, Drag-Wire, Selectable Edges, Collapsible Nodes)
# =============================================================================


class EdgeItem(QGraphicsPathItem):
    """Selectable directed cubic Bezier edge connecting two StepNodeItems."""

    def __init__(
        self,
        source: StepNodeItem,
        target: StepNodeItem,
        kind: str,
        raw_source_id: str,
        raw_target_id: str,
        curve_offset: float = 0.0,
    ) -> None:
        super().__init__()
        self.source = source
        self.target = target
        self.kind = kind
        self.raw_source_id = raw_source_id
        self.raw_target_id = raw_target_id
        self.curve_offset = curve_offset
        color_hex, pen_style, label = EDGE_STYLES.get(kind, ("#8E8E93", Qt.SolidLine, kind))
        self._color = QColor(color_hex)
        self._pen_style = pen_style
        self._label = label
        self._arrow_poly = QPolygonF()
        self._label_pos = QPointF()
        self.setFlags(QGraphicsItem.ItemIsSelectable)
        self.setZValue(1)
        self.update_geometry()

    def update_geometry(self) -> None:
        self.prepareGeometryChange()
        sr = self.source.sceneBoundingRect()
        tr = self.target.sceneBoundingRect()

        if self.source is self.target:
            p1 = QPointF(sr.right(), sr.center().y() - 12)
            p2 = QPointF(sr.right(), sr.center().y() + 12)
            c1 = QPointF(sr.right() + 72, sr.top() - 24)
            c2 = QPointF(sr.right() + 72, sr.bottom() + 24)
        elif self.kind in ("onFailure", "onTimeout"):
            p1 = QPointF(sr.right(), sr.center().y())
            p2 = QPointF(tr.center().x(), tr.top())
            c1 = QPointF(p1.x() + 64, p1.y())
            c2 = QPointF(p2.x(), p2.y() - 56)
        elif tr.top() >= sr.bottom() - 10:
            p1 = QPointF(sr.center().x() + self.curve_offset * 14, sr.bottom())
            p2 = QPointF(tr.center().x() + self.curve_offset * 14, tr.top())
            dy = max(44.0, (p2.y() - p1.y()) * 0.45)
            c1 = QPointF(p1.x() + self.curve_offset * 24, p1.y() + dy)
            c2 = QPointF(p2.x() + self.curve_offset * 24, p2.y() - dy)
        else:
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

        pt_before = path.pointAtPercent(0.97)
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

    def shape(self) -> QPainterPath:
        stroker = QPainterPathStroker()
        stroker.setWidth(14.0)
        return stroker.createStroke(self.path())

    def boundingRect(self) -> QRectF:
        return super().boundingRect().adjusted(-30, -18, 30, 18)

    def paint(self, painter: QPainter, option: Any, widget: QWidget | None = None) -> None:
        painter.setRenderHint(QPainter.Antialiasing, True)
        selected = self.isSelected()
        width = 3.2 if selected else 2.0
        color = QColor("#FFFFFF") if selected else self._color

        pen = QPen(color, width, self._pen_style, Qt.RoundCap, Qt.RoundJoin)
        painter.setPen(pen)
        painter.setBrush(Qt.NoBrush)
        painter.drawPath(self.path())

        painter.setPen(Qt.NoPen)
        painter.setBrush(QBrush(color))
        painter.drawPolygon(self._arrow_poly)

        if self.kind != "next" or selected:
            font = QFont()
            font.setPointSize(8)
            font.setBold(True)
            painter.setFont(font)
            fm = QFontMetrics(font)
            tw = fm.horizontalAdvance(self._label) + 12
            th = fm.height() + 4
            rect = QRectF(self._label_pos.x() - tw / 2, self._label_pos.y() - th / 2, tw, th)
            painter.setBrush(QColor(28, 28, 30, 235))
            painter.setPen(QPen(color, 1.0))
            painter.drawRoundedRect(rect, 5, 5)
            painter.setPen(color)
            painter.drawText(rect, Qt.AlignCenter, self._label)


class StepNodeItem(QGraphicsItem):
    """Apple-styled draggable node card with input/output ports and collapse pill."""

    WIDTH = 236
    HEIGHT = 92
    PORT_RADIUS = 6.5
    show_failure_port = True

    def __init__(
        self,
        step_id: str,
        step_data: dict[str, Any],
        is_entry: bool,
        has_children: bool,
        collapsed_count: int,
        on_moved: Callable[[str, QPointF], None],
        on_selected: Callable[[str], None],
        on_toggle_collapse: Callable[[str], None],
    ) -> None:
        super().__init__()
        self.step_id = step_id
        self.step_data = step_data
        self.is_entry = is_entry
        self.breakpoint = False
        self.has_children = has_children
        self.collapsed_count = collapsed_count
        self._on_moved = on_moved
        self._on_selected = on_selected
        self._on_toggle_collapse = on_toggle_collapse
        self.edges: list[EdgeItem] = []

        self.setFlags(
            QGraphicsItem.ItemIsMovable
            | QGraphicsItem.ItemIsSelectable
            | QGraphicsItem.ItemSendsGeometryChanges
        )
        self.setAcceptHoverEvents(True)
        self.setZValue(5)

    def boundingRect(self) -> QRectF:
        return QRectF(-8, -8, self.WIDTH + 16, self.HEIGHT + 16)

    def card_rect(self) -> QRectF:
        return QRectF(0, 0, self.WIDTH, self.HEIGHT)

    def input_port_center(self) -> QPointF:
        return QPointF(self.WIDTH / 2.0, 0.0)

    def next_port_center(self) -> QPointF:
        return QPointF(self.WIDTH / 2.0, float(self.HEIGHT))

    def fail_port_center(self) -> QPointF:
        return QPointF(float(self.WIDTH), self.HEIGHT / 2.0)

    def collapse_pill_rect(self) -> QRectF:
        return QRectF(self.WIDTH - 58, 7, 50, 18)

    def hit_output_port(self, scene_pos: QPointF) -> str | None:
        """Returns 'next' or 'onFailure' if scene_pos hits an output port."""
        local = self.mapFromScene(scene_pos)
        if (local - self.next_port_center()).manhattanLength() <= 14.0:
            return "next"
        if (local - self.fail_port_center()).manhattanLength() <= 14.0:
            return "onFailure"
        return None

    def hit_collapse_pill(self, scene_pos: QPointF) -> bool:
        if not self.has_children and self.collapsed_count <= 0:
            return False
        return self.collapse_pill_rect().contains(self.mapFromScene(scene_pos))

    def _recognizer_summary(self) -> str:
        rec = self.step_data.get("recognizer", self.step_data.get("when"))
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
        rect = self.card_rect()
        action = str(self.step_data.get("action", "noop"))
        enabled = bool(self.step_data.get("enabled", True))
        accent = _accent_for_action(action, enabled)

        # Subtle macOS drop-shadow halo
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(0, 0, 0, 70))
        painter.drawRoundedRect(rect.translated(0, 3), 12, 12)

        # Card surface
        bg_color = QColor("#262629") if enabled else QColor("#1D1D20")
        border_color = QColor("#0A84FF") if self.isSelected() else (
            QColor("#30D158") if self.is_entry else QColor("#3A3A3F")
        )
        border_w = 2.4 if self.isSelected() else (1.8 if self.is_entry else 1.1)

        painter.setBrush(QBrush(bg_color))
        painter.setPen(QPen(border_color, border_w))
        painter.drawRoundedRect(rect, 12, 12)

        # Left accent bar (Apple clean accent stripe)
        stripe = QRectF(1.5, 10, 4.0, self.HEIGHT - 20)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QBrush(accent))
        painter.drawRoundedRect(stripe, 2, 2)

        # Step ID title
        title_font = QFont()
        title_font.setPointSize(9)
        title_font.setBold(True)
        painter.setFont(title_font)
        painter.setPen(QColor("#F5F5F7") if enabled else QColor("#8E8E93"))
        fm = QFontMetrics(title_font)

        right_reserved = 64 if (self.has_children or self.collapsed_count > 0 or self.is_entry) else 12
        elided_id = fm.elidedText(self.step_id, Qt.ElideRight, int(self.WIDTH - 18 - right_reserved))
        painter.drawText(QRectF(14, 7, self.WIDTH - 18 - right_reserved, 22), Qt.AlignVCenter | Qt.AlignLeft, elided_id)

        # Collapse pill OR Entry badge in top-right
        if self.collapsed_count > 0:
            pill = self.collapse_pill_rect()
            painter.setBrush(QColor(10, 132, 255, 55))
            painter.setPen(QPen(QColor("#0A84FF"), 1.0))
            painter.drawRoundedRect(pill, 9, 9)
            bf = QFont(); bf.setPointSize(7); bf.setBold(True)
            painter.setFont(bf)
            painter.setPen(QColor("#66B2FF"))
            painter.drawText(pill, Qt.AlignCenter, f"▸ +{self.collapsed_count}")
        elif self.has_children:
            pill = self.collapse_pill_rect()
            painter.setBrush(QColor(255, 255, 255, 14))
            painter.setPen(QPen(QColor("#48484E"), 1.0))
            painter.drawRoundedRect(pill, 9, 9)
            bf = QFont(); bf.setPointSize(7)
            painter.setFont(bf)
            painter.setPen(QColor("#AEAEB2"))
            painter.drawText(pill, Qt.AlignCenter, "▾ 折叠")
        elif self.is_entry:
            pill = self.collapse_pill_rect()
            painter.setBrush(QColor(48, 209, 88, 45))
            painter.setPen(QPen(QColor("#30D158"), 1.0))
            painter.drawRoundedRect(pill, 9, 9)
            bf = QFont(); bf.setPointSize(7); bf.setBold(True)
            painter.setFont(bf)
            painter.setPen(QColor("#5CE07E"))
            painter.drawText(pill, Qt.AlignCenter, "ENTRY")

        # Action badge + recognizer line
        body_font = QFont()
        body_font.setPointSize(8)
        painter.setFont(body_font)
        fm_body = QFontMetrics(body_font)
        rec_str = self._recognizer_summary()
        line1 = f"{action}  ·  {rec_str}" if rec_str else action
        painter.setPen(accent if enabled else QColor("#636366"))
        painter.drawText(
            QRectF(14, 33, self.WIDTH - 24, 20),
            Qt.AlignVCenter | Qt.AlignLeft,
            fm_body.elidedText(line1, Qt.ElideRight, int(self.WIDTH - 24)),
        )

        # Description line
        desc = str(self.step_data.get("description", ""))
        if self.is_entry and (self.has_children or self.collapsed_count > 0):
            desc = f"[入口] {desc}"
        if not enabled:
            desc = f"(已禁用) {desc}"
        painter.setPen(QColor("#98989D"))
        painter.drawText(
            QRectF(14, 57, self.WIDTH - 24, 22),
            Qt.AlignVCenter | Qt.AlignLeft,
            fm_body.elidedText(desc or "—", Qt.ElideRight, int(self.WIDTH - 24)),
        )

        # ---- Connection Ports ----
        # Input port (top center)
        r = self.PORT_RADIUS - 1.5
        painter.setBrush(QColor("#262629"))
        painter.setPen(QPen(QColor("#636366"), 1.5))
        painter.drawEllipse(self.input_port_center(), r, r)

        # Output 'next' port (bottom center, Apple Blue)
        painter.setBrush(QColor("#0A84FF"))
        painter.setPen(QPen(QColor("#18181A"), 1.8))
        painter.drawEllipse(self.next_port_center(), self.PORT_RADIUS - 1.0, self.PORT_RADIUS - 1.0)

        # Output 'onFailure' port (right center, Apple Coral)
        painter.setBrush(QColor("#FF453A"))
        painter.setPen(QPen(QColor("#18181A"), 1.8))
        if self.show_failure_port:
            painter.drawEllipse(self.fail_port_center(), self.PORT_RADIUS - 1.5, self.PORT_RADIUS - 1.5)

        if self.breakpoint:
            painter.drawEllipse(QPointF(3, 16), 6, 6)

    def itemChange(self, change: QGraphicsItem.GraphicsItemChange, value: Any) -> Any:
        if change == QGraphicsItem.ItemPositionHasChanged:
            for edge in self.edges:
                edge.update_geometry()
            self._on_moved(self.step_id, value)
        elif change == QGraphicsItem.ItemSelectedHasChanged and bool(value):
            self._on_selected(self.step_id)
        return super().itemChange(change, value)


class WorkflowGraphView(QGraphicsView):
    """Zoomable/pannable Apple-styled dot-grid canvas with drag-to-connect wiring."""

    node_context_requested = Signal(str, QPointF)
    edge_context_requested = Signal(object, QPointF)
    wire_connected = Signal(str, str, str)  # src_step_id, dst_step_id, edge_kind
    delete_selected_edges = Signal()
    collapse_toggled = Signal(str)

    def __init__(self, scene: QGraphicsScene, parent: QWidget | None = None) -> None:
        super().__init__(scene, parent)
        self.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        self.setViewportUpdateMode(QGraphicsView.FullViewportUpdate)
        self.setDragMode(QGraphicsView.ScrollHandDrag)
        self.setTransformationAnchor(QGraphicsView.AnchorUnderMouse)
        self.setBackgroundBrush(QColor("#161618"))
        self.setStyleSheet("border: 1px solid #2C2C30; border-radius: 12px;")

        self._wiring_source: StepNodeItem | None = None
        self._wiring_kind: str = "next"
        self._temp_wire: QGraphicsPathItem | None = None

    def drawBackground(self, painter: QPainter, rect: QRectF) -> None:
        super().drawBackground(painter, rect)
        # Subtle macOS dot grid
        grid = 24
        left = int(math.floor(rect.left() / grid) * grid)
        top = int(math.floor(rect.top() / grid) * grid)
        painter.setPen(QPen(QColor("#2A2A2F"), 1.5))
        points: list[QPointF] = []
        x = left
        while x < rect.right():
            y = top
            while y < rect.bottom():
                points.append(QPointF(x, y))
                y += grid
            x += grid
        if points:
            painter.drawPoints(points)

    def _find_node_at(self, scene_pos: QPointF) -> StepNodeItem | None:
        for item in self.scene().items(scene_pos):
            if isinstance(item, StepNodeItem):
                return item
        return None

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.LeftButton:
            scene_pos = self.mapToScene(event.pos())
            node = self._find_node_at(scene_pos)
            if node is not None:
                # 1. Check collapse pill click
                if node.hit_collapse_pill(scene_pos):
                    self.collapse_toggled.emit(node.step_id)
                    event.accept()
                    return
                # 2. Check output port drag-wire start
                port_kind = node.hit_output_port(scene_pos)
                if port_kind is not None:
                    self._wiring_source = node
                    self._wiring_kind = port_kind
                    self.setDragMode(QGraphicsView.NoDrag)
                    color = QColor("#0A84FF" if port_kind == "next" else "#FF453A")
                    wire = QGraphicsPathItem()
                    wire.setPen(QPen(color, 2.4, Qt.DashLine, Qt.RoundCap))
                    wire.setZValue(20)
                    self.scene().addItem(wire)
                    self._temp_wire = wire
                    self._update_temp_wire(scene_pos)
                    event.accept()
                    return
        super().mousePressEvent(event)

    def _update_temp_wire(self, cursor_scene_pos: QPointF) -> None:
        if not self._wiring_source or not self._temp_wire:
            return
        start = self._wiring_source.mapToScene(
            self._wiring_source.next_port_center()
            if self._wiring_kind == "next"
            else self._wiring_source.fail_port_center()
        )
        end = cursor_scene_pos
        path = QPainterPath(start)
        dy = max(40.0, abs(end.y() - start.y()) * 0.45)
        if self._wiring_kind == "next":
            path.cubicTo(QPointF(start.x(), start.y() + dy), QPointF(end.x(), end.y() - dy), end)
        else:
            path.cubicTo(QPointF(start.x() + 60, start.y()), QPointF(end.x(), end.y() - 50), end)
        self._temp_wire.setPath(path)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self._wiring_source is not None:
            self._update_temp_wire(self.mapToScene(event.pos()))
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if self._wiring_source is not None and event.button() == Qt.LeftButton:
            scene_pos = self.mapToScene(event.pos())
            target = self._find_node_at(scene_pos)
            src = self._wiring_source
            kind = self._wiring_kind

            if self._temp_wire is not None:
                self.scene().removeItem(self._temp_wire)
                self._temp_wire = None
            self._wiring_source = None
            self.setDragMode(QGraphicsView.ScrollHandDrag)

            if target is not None and target is not src:
                self.wire_connected.emit(src.step_id, target.step_id, kind)
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() in (Qt.Key_Delete, Qt.Key_Backspace):
            self.delete_selected_edges.emit()
            event.accept()
            return
        super().keyPressEvent(event)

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
        if isinstance(item, EdgeItem):
            self.edge_context_requested.emit(item, event.globalPos())
            return
        super().contextMenuEvent(event)


# =============================================================================
# Visual Workflow Editor Dialog
# =============================================================================


class WorkflowEditorDialog(QDialog):
    """Full Apple-styled visual JSON workflow editor with drag-wire, undo/redo, and collapse."""

    task_saved = Signal(str)  # filename saved inside tasks/

    MAX_HISTORY = 60

    def __init__(
        self,
        initial_file: Path | None = None,
        roi_provider: Callable[[], dict[str, float] | None] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("可视化流程编辑器 · AutoScriptEngine")
        self.resize(1440, 890)
        self.setWindowFlags(self.windowFlags() | Qt.WindowMaximizeButtonHint | Qt.WindowMinimizeButtonHint)

        self._roi_provider = roi_provider
        self._current_file: Path | None = initial_file
        self._data: dict[str, Any] = _new_empty_task()
        self._selected_step_id: str | None = None
        self._node_positions: dict[str, QPointF] = {}
        self._nodes: dict[str, StepNodeItem] = {}
        self._collapsed_roots: set[str] = set()
        self._hidden_by_root: dict[str, set[str]] = {}
        self._undo_stack: list[dict[str, Any]] = []
        self._redo_stack: list[dict[str, Any]] = []
        self._loading_form = False
        self._dirty = False

        self.debug_requested = False
        self._loading_global = False
        self._global_errors: dict[str, str] = {}
        self._wd_drafts: dict[int, str] = {}
        self._drafts: dict[str, dict[str, str]] = {}
        self._build_ui()
        self._setup_shortcuts()
        self.when_edit.textChanged.connect(self._apply_step_form)
        self.step_params_edit.textChanged.connect(self._apply_step_form)
        self.rec_extra_json.textChanged.connect(self._apply_step_form)
        self.tabs.currentChanged.connect(self._on_tab_changed)
        for field in (self.meta_name, self.meta_desc, self.def_ocr_cfg):
            field.textChanged.connect(self._apply_global_form)
        for field in (self.def_base_w, self.def_wd_steps, self.def_interval, self.def_timeout):
            field.valueChanged.connect(self._apply_global_form)
        self.meta_entry.currentTextChanged.connect(self._apply_global_form)
        self.vars_table.itemChanged.connect(self._apply_vars_table)
        self.wd_json_edit.textChanged.connect(self._on_save_watchdog)

        if initial_file and initial_file.exists():
            self.load_file(initial_file)
        else:
            self._refresh_all(auto_layout=True)

    # -------------------------------------------------------------------------
    # Undo / Redo Snapshot Management
    # -------------------------------------------------------------------------

    def _capture_snapshot(self) -> dict[str, Any]:
        return {
            "data": copy.deepcopy(self._data),
            "positions": {k: (p.x(), p.y()) for k, p in self._node_positions.items()},
            "collapsed": set(self._collapsed_roots),
            "selected": self._selected_step_id,
        }

    def _restore_snapshot(self, snap: dict[str, Any]) -> None:
        self._data = copy.deepcopy(snap["data"])
        self._node_positions = {k: QPointF(x, y) for k, (x, y) in snap["positions"].items()}
        self._collapsed_roots = set(snap["collapsed"])
        self._selected_step_id = snap["selected"]
        self._dirty = True
        self._refresh_all(auto_layout=False)

    def _push_undo(self) -> None:
        self._undo_stack.append(self._capture_snapshot())
        if len(self._undo_stack) > self.MAX_HISTORY:
            self._undo_stack.pop(0)
        self._redo_stack.clear()
        self._sync_undo_buttons()

    def _sync_undo_buttons(self) -> None:
        if hasattr(self, "btn_undo"):
            self.btn_undo.setEnabled(len(self._undo_stack) > 0)
            self.btn_redo.setEnabled(len(self._redo_stack) > 0)

    def undo(self) -> None:
        if self.source_edit.hasFocus():
            self.source_edit.undo()
            return
        if not self._undo_stack:
            return
        self._redo_stack.append(self._capture_snapshot())
        snap = self._undo_stack.pop()
        self._restore_snapshot(snap)
        self._sync_undo_buttons()

    def redo(self) -> None:
        if self.source_edit.hasFocus():
            self.source_edit.redo()
            return
        if not self._redo_stack:
            return
        self._undo_stack.append(self._capture_snapshot())
        snap = self._redo_stack.pop()
        self._restore_snapshot(snap)
        self._sync_undo_buttons()

    def _setup_shortcuts(self) -> None:
        QShortcut(QKeySequence.Undo, self, activated=self.undo)
        QShortcut(QKeySequence.Redo, self, activated=self.redo)
        QShortcut(QKeySequence("Ctrl+Shift+Z"), self, activated=self.redo)
        QShortcut(QKeySequence("F9"), self, activated=self._toggle_breakpoint)
        QShortcut(QKeySequence.Save, self, activated=self._on_save)

    # -------------------------------------------------------------------------
    # Subgraph Collapse Helpers
    # -------------------------------------------------------------------------

    def _compute_downstream_nodes(self, root_id: str) -> set[str]:
        """Find all steps reachable downstream from root_id (excluding root_id and entry)."""
        steps = self._data.get("steps") or {}
        if root_id not in steps:
            return set()
        entries = set(_as_step_list(self._data.get("entry")))
        visited: set[str] = set()
        q: deque[str] = deque()

        root_step = steps.get(root_id)
        if isinstance(root_step, dict):
            for k in TRANSITION_KEYS:
                for nxt in _as_step_list(root_step.get(k)):
                    if nxt in steps and nxt != root_id and nxt not in entries and nxt not in visited:
                        visited.add(nxt)
                        q.append(nxt)

        while q:
            cur = q.popleft()
            sdata = steps.get(cur)
            if not isinstance(sdata, dict):
                continue
            for k in TRANSITION_KEYS:
                for nxt in _as_step_list(sdata.get(k)):
                    if nxt in steps and nxt != root_id and nxt not in entries and nxt not in visited:
                        visited.add(nxt)
                        q.append(nxt)
        return visited

    def _toggle_collapse_node(self, step_id: str) -> None:
        self._push_undo()
        if step_id in self._collapsed_roots:
            self._collapsed_roots.remove(step_id)
        else:
            if self._compute_downstream_nodes(step_id):
                self._collapsed_roots.add(step_id)
        self._rebuild_graph(auto_layout=False)

    def _expand_all_subgraphs(self) -> None:
        if not self._collapsed_roots:
            return
        self._push_undo()
        self._collapsed_roots.clear()
        self._rebuild_graph(auto_layout=False)

    # -------------------------------------------------------------------------
    # UI Construction
    # -------------------------------------------------------------------------

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(12, 10, 12, 10)
        root.setSpacing(10)

        # ---- Top Toolbar ----
        bar = QHBoxLayout()
        bar.setSpacing(6)

        self.file_label = QLabel("未保存任务")
        self.file_label.setStyleSheet("font-size: 15px; font-weight: 700;")
        bar.addWidget(self.file_label)

        self.val_badge = QPushButton("未校验")
        self.val_badge.setCursor(Qt.PointingHandCursor)
        set_badge_style(self.val_badge, "muted")
        self.val_badge.clicked.connect(self._run_validation_and_show)
        bar.addWidget(self.val_badge)

        bar.addStretch(1)

        self.btn_undo = QPushButton("撤销")
        self.btn_undo.setToolTip("撤销 (Ctrl+Z)")
        self.btn_undo.setEnabled(False)
        self.btn_undo.clicked.connect(self.undo)

        self.btn_redo = QPushButton("重做")
        self.btn_redo.setToolTip("重做 (Ctrl+Y)")
        self.btn_redo.setEnabled(False)
        self.btn_redo.clicked.connect(self.redo)

        btn_debug = QPushButton("调试")
        btn_debug.setToolTip("保存并在入口暂停，选中节点按 F9 切换断点")
        btn_debug.clicked.connect(self._debug)
        btn_new = QPushButton("新建")
        btn_new.clicked.connect(self._on_new)
        btn_open = QPushButton("打开")
        btn_open.clicked.connect(self._on_open)
        btn_save = QPushButton("保存")
        set_button_style(btn_save, "primary")
        btn_save.clicked.connect(self._on_save)
        btn_save_as = QPushButton("另存为")
        btn_save_as.clicked.connect(self._on_save_as)

        btn_add = QPushButton("+ 步骤")
        set_button_style(btn_add, "success")
        btn_add.clicked.connect(self._on_add_step)
        btn_dup = QPushButton("复制")
        btn_dup.clicked.connect(self._on_duplicate_step)
        btn_del = QPushButton("删除")
        set_button_style(btn_del, "danger")
        btn_del.clicked.connect(self._on_delete_step)

        btn_expand = QPushButton("展开子图")
        set_button_style(btn_expand, "subtle")
        btn_expand.clicked.connect(self._expand_all_subgraphs)

        btn_layout = QPushButton("自动排版")
        set_button_style(btn_layout, "subtle")
        btn_layout.clicked.connect(self._on_auto_layout)

        btn_fit = QPushButton("适应画布")
        set_button_style(btn_fit, "subtle")
        btn_fit.clicked.connect(self._fit_view)

        for b in (
            self.btn_undo,
            self.btn_redo,
            btn_add,
            btn_dup,
            btn_del,
            btn_expand,
            btn_layout,
            btn_fit,
            btn_new,
            btn_open,
            btn_debug,
            btn_save_as,
            btn_save,
        ):
            bar.addWidget(b)
        root.addLayout(bar)

        # ---- Body Splitter (Left: Flow Graph | Right: Inspector Tabs) ----
        splitter = QSplitter(Qt.Horizontal)
        splitter.setChildrenCollapsible(False)
        root.addWidget(splitter, 1)

        graph_box = QWidget()
        gl = QVBoxLayout(graph_box)
        gl.setContentsMargins(0, 0, 0, 0)
        gl.setSpacing(6)
        page_bar = QHBoxLayout()
        pages = QPushButton("页面导航图")
        pages.clicked.connect(self._edit_pages)
        replay = QPushButton("离线回放")
        replay.clicked.connect(self._replay)
        page_bar.addWidget(pages)
        page_bar.addWidget(replay)
        page_bar.addStretch()
        gl.addLayout(page_bar)
        self.scene = QGraphicsScene(self)
        self.graph_view = WorkflowGraphView(self.scene)
        self._graph_controls = (self.graph_view, btn_add, btn_dup, btn_del, btn_expand, btn_layout)
        self.graph_view.node_context_requested.connect(self._on_node_context_menu)
        self.graph_view.edge_context_requested.connect(self._on_edge_context_menu)
        self.graph_view.wire_connected.connect(self._on_wire_connected)
        self.graph_view.delete_selected_edges.connect(self._on_delete_selected_edges)
        self.graph_view.collapse_toggled.connect(self._toggle_collapse_node)
        gl.addWidget(self.graph_view, 1)

        hint = QLabel(
            "交互提示：从节点底部蓝点拖拽连线到目标节点(next) · 右侧红点拖拽连线(onFailure) · "
            "点选连线按 Delete 删除 · 点卡片右上角折叠子图 · Ctrl+Z/Y 撤销重做 · Ctrl+滚轮缩放"
        )
        hint.setObjectName("mutedLabel")
        gl.addWidget(hint)
        splitter.addWidget(graph_box)

        self.tabs = QTabWidget()
        self.tabs.addTab(self._build_step_inspector_tab(), "步骤属性")
        self.tabs.addTab(self._build_global_tab(), "全局 / 变量 / Watchdog")
        self.tabs.addTab(self._build_source_tab(), "JSON 源码与校验")
        splitter.addWidget(self.tabs)
        splitter.setStretchFactor(0, 3)
        splitter.setStretchFactor(1, 2)
        splitter.setSizes([840, 560])

    def _build_step_inspector_tab(self) -> QWidget:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        container = QWidget()
        layout = QVBoxLayout(container)
        layout.setSpacing(10)

        basic_group = QGroupBox("基本信息")
        bf = QFormLayout(basic_group)

        id_row = QHBoxLayout()
        self.step_id_edit = QLineEdit()
        self.btn_rename_id = QPushButton("重命名")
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
        self.goto_page = QComboBox()
        self.goto_page.setPlaceholderText("选择目标页面")
        self.goto_page.activated.connect(self._choose_goto)
        bf.addRow("导航目标", self.goto_page)
        bf.addRow("", self.step_enabled_chk)
        layout.addWidget(basic_group)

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
        self.rec_direct_edit.setPlaceholderText("点: x,y 或 区域: x1,y1,x2,y2")
        self.rec_direct_edit.editingFinished.connect(self._apply_step_form)
        self.rec_direct_random = QCheckBox("区域内随机点击")
        self.rec_direct_random.setChecked(True)
        self.rec_direct_random.toggled.connect(self._apply_step_form)

        self.rec_extra_json = QPlainTextEdit()
        self.rec_extra_json.setMaximumHeight(88)
        self.rec_extra_json.setPlaceholderText("color / pixel / composite 等高级识别器 JSON")
        self.btn_apply_rec_json = QPushButton("应用高级识别器 JSON")
        self.btn_apply_rec_json.clicked.connect(self._apply_step_form)

        roi_box = QHBoxLayout()
        self.roi_use = QCheckBox("启用")
        self.roi_use.toggled.connect(self._apply_step_form)
        self.roi_x = QDoubleSpinBox(); self.roi_x.setRange(0, 10000); self.roi_x.setDecimals(3)
        self.roi_y = QDoubleSpinBox(); self.roi_y.setRange(0, 10000); self.roi_y.setDecimals(3)
        self.roi_w = QDoubleSpinBox(); self.roi_w.setRange(0, 10000); self.roi_w.setDecimals(3); self.roi_w.setValue(1.0)
        self.roi_h = QDoubleSpinBox(); self.roi_h.setRange(0, 10000); self.roi_h.setDecimals(3); self.roi_h.setValue(1.0)
        for sp in (self.roi_x, self.roi_y, self.roi_w, self.roi_h):
            sp.setFixedWidth(70)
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

        timing_group = QGroupBox("延时 / 重试 / 偏移 / 连点")
        tf = QFormLayout(timing_group)

        row_t1 = QHBoxLayout()
        self.sp_timeout = QSpinBox(); self.sp_timeout.setRange(-1, 600000); self.sp_timeout.setSpecialValueText("默认")
        self.sp_interval = QSpinBox(); self.sp_interval.setRange(-1, 60000); self.sp_interval.setSpecialValueText("默认")
        self.sp_retries = QSpinBox(); self.sp_retries.setRange(-1, 1000); self.sp_retries.setSpecialValueText("继承")
        for sp in (self.sp_timeout, self.sp_interval, self.sp_retries):
            sp.valueChanged.connect(self._apply_step_form)
        row_t1.addWidget(QLabel("超时ms")); row_t1.addWidget(self.sp_timeout)
        row_t1.addWidget(QLabel("间隔ms")); row_t1.addWidget(self.sp_interval)
        row_t1.addWidget(QLabel("重试")); row_t1.addWidget(self.sp_retries)

        retry_row = QHBoxLayout()
        self.retry_fields = {}
        for key, label in (("retryDelayMs", "重试ms"), ("retryBackoff", "倍率"), ("maxRetryDelayMs", "上限ms")):
            spin = QDoubleSpinBox() if key == "retryBackoff" else QSpinBox()
            if key == "retryBackoff":
                spin.setRange(0, 1000)
            else:
                spin.setRange(-1, 2147483647)
            spin.setSpecialValueText("继承")
            spin.setKeyboardTracking(False)
            spin.valueChanged.connect(self._apply_step_form)
            self.retry_fields[key] = spin
            retry_row.addWidget(QLabel(label))
            retry_row.addWidget(spin)

        row_t2 = QHBoxLayout()
        self.sp_before = QSpinBox(); self.sp_before.setRange(0, 600000)
        self.sp_after = QSpinBox(); self.sp_after.setRange(0, 600000)
        self.sp_repeat = QSpinBox(); self.sp_repeat.setRange(1, 100)
        for sp in (self.sp_before, self.sp_after, self.sp_repeat):
            sp.valueChanged.connect(self._apply_step_form)
        row_t2.addWidget(QLabel("前延时ms")); row_t2.addWidget(self.sp_before)
        row_t2.addWidget(QLabel("后延时ms")); row_t2.addWidget(self.sp_after)
        row_t2.addWidget(QLabel("连点")); row_t2.addWidget(self.sp_repeat)

        row_t3 = QHBoxLayout()
        self.sp_off_x = QSpinBox(); self.sp_off_x.setRange(-4000, 4000)
        self.sp_off_y = QSpinBox(); self.sp_off_y.setRange(-4000, 4000)
        for sp in (self.sp_off_x, self.sp_off_y):
            sp.valueChanged.connect(self._apply_step_form)
        row_t3.addWidget(QLabel("点击偏移 dx")); row_t3.addWidget(self.sp_off_x)
        row_t3.addWidget(QLabel("dy")); row_t3.addWidget(self.sp_off_y)
        self.precise_click = QCheckBox("精确落点")
        self.precise_click.setToolTip("本步点击和导航固定落点，区域取中心。保留时间设置。")
        self.precise_click.toggled.connect(self._apply_step_form)
        row_t3.addWidget(self.precise_click)

        tf.addRow(row_t1)
        tf.addRow(retry_row)
        tf.addRow(row_t2)
        tf.addRow(row_t3)
        layout.addWidget(timing_group)

        trans_group = QGroupBox("流程跳转 (亦可在左侧画布直接拖线连接)")
        trf = QFormLayout(trans_group)

        self.when_edit = QPlainTextEdit()
        self.when_edit.setMaximumHeight(82)
        self.when_edit.setPlaceholderText('进入本步骤的条件，如 {"type":"ocr","text":"领取"} 或 $vars.ready')
        self.when_edit.setToolTip("同组目标都要填写 when。局部异常优先。点击动作可直接使用命中位置。")
        trf.addRow("进入条件 when", self.when_edit)
        self.trans_edits: dict[str, QLineEdit] = {}
        for key, label in (
            ("next", "成功 next"),
            ("exceptions", "局部异常 exceptions"),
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
            picker.setFixedWidth(126)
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
        self.recovery_group = QGroupBox("作为局部异常时的恢复策略")
        form = QFormLayout(self.recovery_group)
        self.recovery_mode = QComboBox()
        for mode, label in (("", "按普通步骤跳转"), ("resume", "继续等待结果"),
                            ("retry", "重做来源动作（可能重复提交）"), ("skip", "跳至异常步骤的 next"),
                            ("renavigate", "重新导航后等待结果"), ("stop", "停止并报告失败")):
            self.recovery_mode.addItem(label, mode)
        self.recovery_limit = QSpinBox()
        self.recovery_limit.setRange(1, 1000)
        self.recovery_delay = QSpinBox()
        self.recovery_delay.setRange(0, 600000)
        self.recovery_page = QComboBox()
        self.recovery_page.setEditable(True)
        form.addRow("处理完成后", self.recovery_mode)
        form.addRow("最多恢复次数", self.recovery_limit)
        form.addRow("恢复前等待 ms", self.recovery_delay)
        form.addRow("返回页面", self.recovery_page)
        self.recovery_mode.currentIndexChanged.connect(self._recovery_changed)
        self.recovery_limit.valueChanged.connect(self._apply_step_form)
        self.recovery_delay.valueChanged.connect(self._apply_step_form)
        self.recovery_page.currentTextChanged.connect(self._apply_step_form)
        layout.addWidget(self.recovery_group)

        params_group = QGroupBox("动作扩展参数 (params JSON)")
        pl = QVBoxLayout(params_group)
        self.step_params_edit = QPlainTextEdit()
        self.step_params_edit.setMaximumHeight(125)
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
        self.def_wd_steps = QSpinBox(); self.def_wd_steps.setRange(0, 1000); self.def_wd_steps.setValue(5)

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
        b_fmt.clicked.connect(self._apply_source_json)
        bar.addWidget(b_apply)
        bar.addWidget(b_fmt)
        bar.addStretch(1)
        layout.addLayout(bar)

        self.source_edit = QPlainTextEdit()
        self.source_edit.setObjectName("logView")
        self.source_edit.textChanged.connect(self._on_source_changed)
        self.source_edit.document().modificationChanged.connect(self._source_mode)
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
        self._collapsed_roots.clear()
        self.source_edit.document().setModified(False)
        self._drafts.clear()
        self._global_errors.clear()
        self._wd_drafts.clear()
        self._undo_stack.clear()
        self._redo_stack.clear()
        self._selected_step_id = None
        self._sync_undo_buttons()
        self._refresh_all(auto_layout=True)

    def _confirm_discard(self) -> bool:
        if not self._dirty and not self.source_edit.document().isModified():
            return True
        choice = QMessageBox.question(
            self, "尚未保存", "保存当前流程的更改吗？",
            QMessageBox.Save | QMessageBox.Discard | QMessageBox.Cancel, QMessageBox.Save,
        )
        if choice == QMessageBox.Save:
            self._on_save()
            return not self._dirty and not self.source_edit.document().isModified()
        return choice == QMessageBox.Discard

    def reject(self) -> None:
        if self._confirm_discard():
            super().reject()

    def _on_new(self) -> None:
        if not self._confirm_discard():
            return
        name, ok = QInputDialog.getText(self, "新建任务", "输入任务名称:", text="NewTask")
        if not ok or not name.strip():
            return
        new_path = TASKS_DIR / f"{name.strip()}.json"
        if new_path.exists() or new_path.parent != TASKS_DIR:
            QMessageBox.warning(self, "无法新建", "请使用未占用的任务文件名。")
            return
        self._current_file = new_path
        self._data = _new_empty_task(name.strip())
        self._dirty = True
        self._node_positions.clear()
        self._collapsed_roots.clear()
        self.source_edit.document().setModified(False)
        self._drafts.clear()
        self._global_errors.clear()
        self._wd_drafts.clear()
        self._undo_stack.clear()
        self._redo_stack.clear()
        self._selected_step_id = "step_1"
        self._sync_undo_buttons()
        self._refresh_all(auto_layout=True)

    def _on_open(self) -> None:
        if not self._confirm_discard():
            return
        path_str, _ = QFileDialog.getOpenFileName(
            self, "打开任务 JSON", str(TASKS_DIR), "JSON 文件 (*.json)"
        )
        if path_str:
            self.load_file(Path(path_str))

    def _prepare_tool(self):
        if self.source_edit.document().isModified() and not self._apply_source_json():
            return False
        self._apply_step_form()
        if self._drafts or self._global_errors:
            self._run_validation_and_show()
            return False
        return True

    def _edit_pages(self):
        if not self._prepare_tool():
            return
        from ui.page_editor import PageEditor
        try:
            editor = PageEditor(self._data, self._current_file or TASKS_DIR / "new.json", self)
        except (ValueError, OSError) as exc:
            QMessageBox.warning(self, "无法打开页面图", str(exc))
            return
        if editor.exec() and editor.model.task != self._data:
            self._push_undo()
            self._data = editor.model.task
            self._dirty = True
            self._refresh_all(auto_layout=False)
        editor.deleteLater()

    def _replay(self):
        if not self._prepare_tool():
            return
        path, _ = QFileDialog.getOpenFileName(self, "选择离线录制", str(ROOT), "回放文件 (*.json)")
        if path:
            from ui.replay import ReplayDialog
            dlg = ReplayDialog(self._data, self._current_file or TASKS_DIR / "new.json", path, self)
            dlg.exec()
            dlg.deleteLater()

    def _debug(self) -> None:
        if not self._on_save():
            return
        if self._current_file.parent.resolve() != TASKS_DIR.resolve():
            QMessageBox.warning(self, "无法调试", "请先将任务另存到 tasks 目录。")
            return
        if not self._run_validation()[0]:
            self.tabs.setCurrentIndex(2)
            return
        self.debug_requested = True
        self.accept()

    def _on_tab_changed(self, index: int) -> None:
        if index != 2 and self.source_edit.document().isModified():
            if not self._apply_source_json():
                self.tabs.setCurrentIndex(2)

    def _on_save(self) -> bool:
        if self._current_file is None:
            return self._on_save_as()
        if self.source_edit.document().isModified():
            if not self._apply_source_json():
                return False
        else:
            self._apply_step_form()
        if self._drafts or self._global_errors:
            self._run_validation_and_show()
            return False
        try:
            save_json(self._current_file, self._data)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "保存失败", str(exc))
            return False
        self._dirty = False
        self._update_title_bar()
        self._run_validation()
        if self._current_file.parent.resolve() == TASKS_DIR.resolve():
            self.task_saved.emit(self._current_file.name)
        return True

    def _on_save_as(self) -> bool:
        default_dir = str(self._current_file or (TASKS_DIR / f"{self._data.get('name', 'task')}.json"))
        path_str, _ = QFileDialog.getSaveFileName(
            self, "另存为任务 JSON", default_dir, "JSON 文件 (*.json)"
        )
        if not path_str:
            return False
        path = Path(path_str)
        if path.suffix.lower() != ".json":
            path = path.with_suffix(".json")
        previous = self._current_file
        self._current_file = path
        if self._on_save():
            return True
        self._current_file = previous
        self._update_title_bar()
        return False

    def _update_title_bar(self) -> None:
        fname = self._current_file.name if self._current_file else "未命名.json"
        star = " *" if self._dirty else ""
        self.file_label.setText(f"{fname}{star}")

    def _source_mode(self, editing: bool) -> None:
        for control in self._graph_controls:
            control.setEnabled(not editing)

    def _on_source_changed(self) -> None:
        if self.source_edit.document().isModified():
            self._dirty = True
            self._update_title_bar()
            self._run_validation()

    def _run_validation(self) -> tuple[bool, list[str], list[str]]:
        editing_source = self.source_edit.document().isModified()
        if self._current_file and self._current_file.exists() and not self._dirty and not editing_source:
            ok, errors, warnings = validate_task(self._current_file)
        else:
            try:
                from tools.validate_tasks import validate_task_data

                data = json.loads(self.source_edit.toPlainText()) if editing_source else self._data
                res = validate_task_data(data, base_dir=ROOT, source_name=str(self._current_file or TASKS_DIR / "new.json"))
                errors = list(res.get("errors", []))
                warnings = list(res.get("warnings", []))
                ok = bool(res.get("ok", len(errors) == 0))
            except json.JSONDecodeError as exc:
                errors, warnings, ok = [f"JSON 第 {exc.lineno} 行第 {exc.colno} 列: {exc.msg}"], [], False
            except Exception as exc:
                errors, warnings, ok = [f"校验器异常: {exc}"], [], False

        if self._global_errors:
            errors.extend(self._global_errors.values())
            ok = False
        for sid, fields in self._drafts.items():
            errors.append(f"steps.{sid} · {fields['error']}")
            ok = False
        lines: list[str] = []
        if ok and not warnings:
            set_badge_style(self.val_badge, "ok")
            self.val_badge.setText("校验通过 ✓")
            lines.append("[OK] 工作流 JSON 校验通过，无错误与警告。")
        elif ok:
            set_badge_style(self.val_badge, "warn")
            self.val_badge.setText(f"结构正常 · {len(warnings)} 缺图警告")
            lines.append("[说明] 任务 JSON 结构完全合法；以下警告表示本地尚未放置对应模板 PNG 文件：")
            for w in warnings:
                lines.append(f"  [WARN] {w}")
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
    # Graph Rendering, Wiring, Collapse & Auto-Layout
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

        max_lvl = max(levels.values(), default=0)
        for sid in steps:
            if sid not in levels:
                max_lvl += 1
                levels[sid] = max_lvl

        by_level: dict[int, list[str]] = {}
        for sid, lvl in levels.items():
            by_level.setdefault(lvl, []).append(sid)

        positions: dict[str, QPointF] = {}
        x_gap = StepNodeItem.WIDTH + 60
        y_gap = StepNodeItem.HEIGHT + 66
        for lvl, sids in sorted(by_level.items()):
            total_w = (len(sids) - 1) * x_gap
            for idx, sid in enumerate(sids):
                positions[sid] = QPointF(idx * x_gap - total_w / 2.0, lvl * y_gap)
        return positions

    def _rebuild_graph(self, auto_layout: bool = False) -> None:
        self.scene.clear()
        self._nodes.clear()
        self._hidden_by_root.clear()

        steps = self._data.get("steps") or {}
        if not isinstance(steps, dict):
            return

        if auto_layout or not self._node_positions:
            self._node_positions = self._compute_auto_layout()
        else:
            auto = self._compute_auto_layout()
            for sid, pos in auto.items():
                self._node_positions.setdefault(sid, pos)

        # Compute hidden nodes due to collapsed subgraphs
        self._collapsed_roots = {r for r in self._collapsed_roots if r in steps}
        hidden_nodes: set[str] = set()
        node_to_collapsed_root: dict[str, str] = {}
        for root_id in self._collapsed_roots:
            if root_id in hidden_nodes:
                continue
            sub = self._compute_downstream_nodes(root_id)
            self._hidden_by_root[root_id] = sub
            for h in sub:
                hidden_nodes.add(h)
                node_to_collapsed_root[h] = root_id

        entries = set(_as_step_list(self._data.get("entry")))

        for sid, sdata in steps.items():
            if sid in hidden_nodes or not isinstance(sdata, dict):
                continue
            has_kids = bool(self._compute_downstream_nodes(sid))
            collapsed_cnt = len(self._hidden_by_root.get(sid, set()))
            node = StepNodeItem(
                step_id=sid,
                step_data=sdata,
                is_entry=(sid in entries),
                has_children=has_kids,
                collapsed_count=collapsed_cnt,
                on_moved=self._on_node_moved,
                on_selected=self._on_node_selected,
                on_toggle_collapse=self._toggle_collapse_node,
            )
            node.breakpoint = sid in self._breakpoints()
            node.setPos(self._node_positions.get(sid, QPointF(0, 0)))
            self.scene.addItem(node)
            self._nodes[sid] = node

        # Build edges (rerouting boundary edges from/to collapsed subgraphs cleanly)
        pair_count: dict[tuple[str, str], int] = {}
        seen_edges: set[tuple[str, str, str]] = set()
        for sid, sdata in steps.items():
            if not isinstance(sdata, dict):
                continue
            vis_src_id = node_to_collapsed_root.get(sid, sid)
            if vis_src_id not in self._nodes:
                continue
            for kind in TRANSITION_KEYS:
                for target_id in _as_step_list(sdata.get(kind)):
                    vis_dst_id = node_to_collapsed_root.get(target_id, target_id)
                    if vis_dst_id not in self._nodes:
                        continue
                    # Skip internal edges inside a collapsed subgraph
                    if vis_src_id == vis_dst_id and (sid in hidden_nodes or target_id in hidden_nodes):
                        continue
                    edge_sig = (vis_src_id, vis_dst_id, kind)
                    if edge_sig in seen_edges:
                        continue
                    seen_edges.add(edge_sig)

                    src = self._nodes[vis_src_id]
                    dst = self._nodes[vis_dst_id]
                    idx = pair_count.get((vis_src_id, vis_dst_id), 0)
                    pair_count[(vis_src_id, vis_dst_id)] = idx + 1
                    offset = (idx - 0.5) if idx > 0 else 0.0
                    edge = EdgeItem(src, dst, kind, raw_source_id=sid, raw_target_id=target_id, curve_offset=offset)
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

        rect = self.scene.itemsBoundingRect().adjusted(-140, -120, 140, 120)
        self.scene.setSceneRect(rect)

    def _on_wire_connected(self, src_id: str, dst_id: str, kind: str) -> None:
        steps = self._data.get("steps") or {}
        src_step = steps.get(src_id)
        if not isinstance(src_step, dict) or dst_id not in steps:
            return
        targets = _as_step_list(src_step.get(kind))
        if dst_id in targets:
            return
        self._push_undo()
        targets.append(dst_id)
        src_step[kind] = targets
        self._dirty = True
        self._refresh_all(auto_layout=False)

    def _delete_edge(self, edge: EdgeItem) -> bool:
        steps = self._data.get("steps") or {}
        src_step = steps.get(edge.raw_source_id)
        if not isinstance(src_step, dict):
            return False
        targets = _as_step_list(src_step.get(edge.kind))
        if edge.raw_target_id not in targets:
            return False
        targets = [t for t in targets if t != edge.raw_target_id]
        if targets or edge.kind == "next":
            src_step[edge.kind] = targets
        else:
            src_step.pop(edge.kind, None)
        return True

    def _on_delete_selected_edges(self) -> None:
        selected_edges = [it for it in self.scene.selectedItems() if isinstance(it, EdgeItem)]
        if not selected_edges:
            return
        self._push_undo()
        changed = False
        for edge in selected_edges:
            if self._delete_edge(edge):
                changed = True
        if changed:
            self._dirty = True
            self._refresh_all(auto_layout=False)

    def _on_edge_context_menu(self, edge: EdgeItem, global_pos: QPointF) -> None:
        menu = QMenu(self)
        act_del = menu.addAction(f"删除连线 ({edge.raw_source_id} --[{edge.kind}]--> {edge.raw_target_id})")
        if menu.exec(global_pos.toPoint()) == act_del:
            self._push_undo()
            if self._delete_edge(edge):
                self._dirty = True
                self._refresh_all(auto_layout=False)

    def _on_auto_layout(self) -> None:
        self._push_undo()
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

    def _breakpoints(self) -> list[str]:
        points = self._data.get("breakpoints")
        return list(points) if isinstance(points, list) else []

    def _toggle_breakpoint(self) -> None:
        sid = self._selected_step_id
        if not sid or self.source_edit.document().isModified():
            return
        self._push_undo()
        points = self._breakpoints()
        if sid in points:
            points.remove(sid)
        else:
            points.append(sid)
        self._data["breakpoints"] = points
        self._dirty = True
        self._update_title_bar()
        if sid in self._nodes:
            self._nodes[sid].breakpoint = sid in points
            self._nodes[sid].update()
        self._sync_source_view()
        self._run_validation()

    def _on_node_context_menu(self, step_id: str, global_pos: QPointF) -> None:
        self._selected_step_id = step_id
        if step_id in self._nodes:
            self.scene.clearSelection()
            self._nodes[step_id].setSelected(True)
        menu = QMenu(self)
        act_break = menu.addAction("移除断点 (F9)" if step_id in self._breakpoints() else "添加断点 (F9)")
        act_entry = menu.addAction("设为入口步骤 (entry)")
        is_collapsed = step_id in self._collapsed_roots
        act_collapse = menu.addAction("展开下游子图" if is_collapsed else "折叠下游子图")
        act_collapse.setEnabled(is_collapsed or bool(self._compute_downstream_nodes(step_id)))
        menu.addSeparator()
        act_dup = menu.addAction("复制此步骤")
        act_del = menu.addAction("删除此步骤")
        chosen = menu.exec(global_pos.toPoint())
        if chosen == act_break:
            self._toggle_breakpoint()
        elif chosen == act_entry:
            self._on_set_selected_as_entry()
        elif chosen == act_collapse:
            self._toggle_collapse_node(step_id)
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
        self._push_undo()
        steps[sid] = {
            "description": "新步骤",
            "action": "click",
            "recognizer": {"type": "template", "template": "", "threshold": 0.89},
            "afterDelayMs": 500,
            "next": [],
        }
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
        self._push_undo()
        base = self._selected_step_id
        idx = 2
        while f"{base}_copy{idx}" in steps:
            idx += 1
        new_id = f"{base}_copy{idx}"
        steps[new_id] = copy.deepcopy(steps[base])
        if base in self._node_positions:
            p = self._node_positions[base]
            self._node_positions[new_id] = QPointF(p.x() + 270, p.y() + 40)
        self._selected_step_id = new_id
        self._dirty = True
        self._refresh_all(auto_layout=False)

    def _transition_holders(self, steps):
        for step in steps.values():
            if not isinstance(step, dict):
                continue
            yield step, TRANSITION_KEYS
            params = step.get("params")
            if isinstance(params, dict):
                if step.get("action") == "branch":
                    yield params, ("onTrue", "onFalse")
                elif step.get("action") == "loop":
                    yield params, ("body",)
        watchdogs = self._data.get("watchdogs")
        if isinstance(watchdogs, list):
            for watchdog in watchdogs:
                if isinstance(watchdog, dict):
                    yield watchdog, ("next", "onlySteps")

    def _on_delete_step(self) -> None:
        steps = self._data.get("steps") or {}
        if not self._selected_step_id or self._selected_step_id not in steps:
            return
        if len(steps) <= 1:
            QMessageBox.warning(self, "无法删除", "至少需要保留一个步骤。")
            return
        self._push_undo()
        sid = self._selected_step_id
        del steps[sid]
        self._drafts.pop(sid, None)
        if sid in self._breakpoints():
            self._data["breakpoints"] = [x for x in self._breakpoints() if x != sid]
        if isinstance(self._data.get("entry"), list):
            self._data["entry"] = [x for x in self._data["entry"] if x != sid] or next(iter(steps))
        self._node_positions.pop(sid, None)
        self._collapsed_roots.discard(sid)
        for sdata, keys in self._transition_holders(steps):
            for key in keys:
                if sdata.get(key) == sid:
                    sdata[key] = []
                elif key in sdata and isinstance(sdata[key], list):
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

        self._push_undo()
        rebuilt: dict[str, Any] = {}
        for k, v in steps.items():
            rebuilt[new_id if k == old_id else k] = v
        self._data["steps"] = rebuilt
        if old_id in self._drafts:
            self._drafts[new_id] = self._drafts.pop(old_id)
        if old_id in self._breakpoints():
            self._data["breakpoints"] = [new_id if x == old_id else x for x in self._breakpoints()]

        if self._data.get("entry") == old_id:
            self._data["entry"] = new_id
        elif isinstance(self._data.get("entry"), list):
            self._data["entry"] = [new_id if x == old_id else x for x in self._data["entry"]]
        for sdata, keys in self._transition_holders(rebuilt):
            for key in keys:
                val = sdata.get(key)
                if val == old_id:
                    sdata[key] = new_id
                elif isinstance(val, list):
                    sdata[key] = [new_id if x == old_id else x for x in val]

        if old_id in self._node_positions:
            self._node_positions[new_id] = self._node_positions.pop(old_id)
        if old_id in self._collapsed_roots:
            self._collapsed_roots.remove(old_id)
            self._collapsed_roots.add(new_id)
        self._selected_step_id = new_id
        self._dirty = True
        self._refresh_all(auto_layout=False)

    def _on_set_selected_as_entry(self) -> None:
        if not self._selected_step_id:
            return
        self._push_undo()
        self._data["entry"] = self._selected_step_id
        self._dirty = True
        self._refresh_all(auto_layout=False)

    # -------------------------------------------------------------------------
    # Inspector Sync (Data <-> Forms)
    # -------------------------------------------------------------------------

    def _refresh_all(self, auto_layout: bool = False) -> None:
        from tools.validate_tasks import merge_project
        try:
            pages = merge_project(self._data, self._current_file or TASKS_DIR / "new.json").get("pages", {})
            self._page_names = list(pages) if isinstance(pages, dict) else []
        except (OSError, ValueError):
            self._page_names = []
        self._update_title_bar()
        self._loading_global = True
        try:
            self._populate_global_form()
        finally:
            self._loading_global = False
        self._refresh_step_pickers()
        self._rebuild_graph(auto_layout=auto_layout)
        if self._selected_step_id:
            self._populate_step_form(self._selected_step_id)
        self._sync_source_view()
        self._run_validation()
        self._sync_undo_buttons()

    def _refresh_step_pickers(self) -> None:
        step_ids = list((self._data.get("steps") or {}).keys())
        for key in self.trans_edits:
            picker: QComboBox = getattr(self, f"_picker_{key}")
            picker.blockSignals(True)
            picker.clear()
            picker.addItems(step_ids)
            picker.blockSignals(False)

        variables = self._data.get("vars")
        var_keys = [f"$vars.{k}" for k in variables] if isinstance(variables, dict) else []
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

    def _numeric(self, value, fallback, cast=int):
        if isinstance(value, str) and value.startswith("$vars."):
            variables = self._data.get("vars")
            value = variables.get(value[6:]) if isinstance(variables, dict) else None
        try:
            return cast(value)
        except (TypeError, ValueError, OverflowError):
            return fallback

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
            self.goto_page.clear()
            self.goto_page.addItems(self._page_names)
            self.goto_page.setEnabled(step.get("action") == "goto")
            destination = step.get("params", {})
            self.goto_page.setCurrentIndex(self.goto_page.findText(str(destination.get("page", "")))
                                           if isinstance(destination, dict) else -1)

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
                self.rec_threshold.setValue(self._numeric(rec.get("threshold", 0.89), 0.89, float))
                self.rec_method.setCurrentText(str(rec.get("method", "ccoeff_normed")))
                self.rec_use_mask.setChecked(bool(rec.get("useMask", False)))
                self.rec_grayscale.setChecked(bool(rec.get("grayscale", False)))
                self.rec_ocr_text.setText(str(rec.get("text", rec.get("target", ""))))
                self.rec_min_score.setValue(self._numeric(rec.get("minScore", 0.5), 0.5, float))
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
                    self.roi_x.setValue(self._numeric(roi.get("x", roi.get("xRatio", 0.0)), 0, float))
                    self.roi_y.setValue(self._numeric(roi.get("y", roi.get("yRatio", 0.0)), 0, float))
                    self.roi_w.setValue(self._numeric(roi.get("w", roi.get("width", roi.get("widthRatio", 1.0))), 1, float))
                    self.roi_h.setValue(self._numeric(roi.get("h", roi.get("height", roi.get("heightRatio", 1.0))), 1, float))
            else:
                self.rec_type_combo.setCurrentText("(无)")

            self._update_rec_field_visibility()
            self._loaded_rec_fields = self._recognizer_fields()

            self.sp_timeout.setValue(self._numeric(step.get("timeoutMs"), -1))
            self.sp_interval.setValue(self._numeric(step.get("intervalMs"), -1))
            self.sp_retries.setValue(self._numeric(step.get("retries"), -1))
            for key, spin in self.retry_fields.items():
                spin.setValue(self._numeric(step.get(key), spin.minimum(), float if key == "retryBackoff" else int))
            self.sp_before.setValue(self._numeric(step.get("beforeDelayMs", 0), 0, int))
            self.sp_after.setValue(self._numeric(step.get("afterDelayMs", 0), 0, int))
            self.sp_repeat.setValue(self._numeric(step.get("repeat", 1), 1, int))
            self.precise_click.setChecked(bool(step.get("preciseClick", False)))
            offset = step.get("offset")
            if isinstance(offset, list) and len(offset) == 2:
                self.sp_off_x.setValue(self._numeric(offset[0], 0))
                self.sp_off_y.setValue(self._numeric(offset[1], 0))
            else:
                self.sp_off_x.setValue(0)
                self.sp_off_y.setValue(0)

            for key, edit in self.trans_edits.items():
                edit.setText(", ".join(_as_step_list(step.get(key))))

            policy = step.get("recovery")
            policy = policy if isinstance(policy, dict) else {}
            self.recovery_mode.setCurrentIndex(max(0, self.recovery_mode.findData(policy.get("mode", ""))))
            self.recovery_delay.setValue(self._numeric(policy.get("delayMs"), 0))
            self.recovery_limit.setValue(self._numeric(policy.get("maxAttempts"), 1))
            self.recovery_page.clear()
            self.recovery_page.addItems(list(getattr(self, "_page_names", [])))
            self.recovery_page.setCurrentText(str(policy.get("page", "")))
            self._recovery_changed()
            condition = step.get("when")
            self.when_edit.setPlainText(json.dumps(condition, ensure_ascii=False) if condition is not None else "")
            params = step.get("params")
            self.step_params_edit.setPlainText(
                json.dumps(params, ensure_ascii=False, indent=2) if params is not None else ""
            )
            self._loaded_fields = self._step_fields()
            if step_id in self._drafts:
                draft = self._drafts[step_id]
                self.when_edit.setPlainText(draft["when"])
                self.step_params_edit.setPlainText(draft["params"])
                self.rec_extra_json.setPlainText(draft["recognizer"])
                self.rec_direct_edit.setText(draft["direct"])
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

    def _recognizer_fields(self) -> tuple[Any, ...]:
        # Compare displayed values, not the serialized JSON. Spin boxes round numbers
        # and cannot represent every valid plugin field, alias or unit.
        return (
            self.rec_type_combo.currentText(), self.rec_var_ref.currentText(),
            self.rec_template_edit.text(), self.rec_threshold.value(), self.rec_method.currentText(),
            self.rec_use_mask.isChecked(), self.rec_grayscale.isChecked(), self.rec_invert.isChecked(),
            self.rec_ocr_text.text(), self.rec_min_score.value(), self.rec_regex.isChecked(),
            self.rec_direct_edit.text(), self.rec_direct_random.isChecked(), self.rec_extra_json.toPlainText(),
            self.roi_use.isChecked(), self.roi_x.value(), self.roi_y.value(), self.roi_w.value(), self.roi_h.value(),
        )

    def _choose_goto(self):
        if self._loading_form or self.step_action_combo.currentText() != "goto":
            return
        try:
            params = json.loads(self.step_params_edit.toPlainText().strip() or "{}")
            if not isinstance(params, dict):
                raise ValueError("请先将 params 变量改为对象")
        except ValueError as exc:
            QMessageBox.warning(self, "无法选择目标", str(exc))
            return
        params["page"] = self.goto_page.currentText()
        self.step_params_edit.setPlainText(json.dumps(params, ensure_ascii=False, indent=2))

    def _recovery_changed(self):
        mode = self.recovery_mode.currentData()
        self.recovery_page.setEnabled(mode == "renavigate")
        self.recovery_limit.setEnabled(bool(mode))
        self.recovery_delay.setEnabled(bool(mode))
        self._apply_step_form()

    def _step_fields(self) -> dict[str, Any]:
        return {
            "description": self.step_desc_edit.text(), "enabled": self.step_enabled_chk.isChecked(),
            "when": self.when_edit.toPlainText(),
            "recovery": (self.recovery_mode.currentData(), self.recovery_limit.value(),
                         self.recovery_delay.value(), self.recovery_page.currentText().strip()),
            "action": self.step_action_combo.currentText(), "params": self.step_params_edit.toPlainText(),
            "timeoutMs": self.sp_timeout.value(), "intervalMs": self.sp_interval.value(),
            "retries": self.sp_retries.value(), "beforeDelayMs": self.sp_before.value(),
            "afterDelayMs": self.sp_after.value(), "repeat": self.sp_repeat.value(),
            "offset": (self.sp_off_x.value(), self.sp_off_y.value()),
            "preciseClick": self.precise_click.isChecked(),
            **{key: spin.value() for key, spin in self.retry_fields.items()},
            **{key: edit.text() for key, edit in self.trans_edits.items()},
        }

    def _invalid_form(self, error: str) -> None:
        self._drafts[self._selected_step_id] = {
            "when": self.when_edit.toPlainText(),
            "error": error, "params": self.step_params_edit.toPlainText(),
            "recognizer": self.rec_extra_json.toPlainText(), "direct": self.rec_direct_edit.text(),
        }
        self._dirty = True
        self._update_title_bar()
        self._run_validation()

    @staticmethod
    def _preserve_field(target, original, key):
        if key in original:
            target[key] = original[key]
        else:
            target.pop(key, None)

    def _apply_step_form(self) -> None:
        if self._loading_form or not self._selected_step_id or self.source_edit.document().isModified():
            return
        steps = self._data.get("steps") or {}
        step = steps.get(self._selected_step_id)
        if not isinstance(step, dict):
            return

        fields = self._step_fields()
        before_step = copy.deepcopy(step)
        updated = copy.deepcopy(step)

        desc = self.step_desc_edit.text().strip()
        if desc:
            updated["description"] = desc
        else:
            updated.pop("description", None)

        if self.step_enabled_chk.isChecked():
            updated.pop("enabled", None)
        else:
            updated["enabled"] = False

        updated["action"] = self.step_action_combo.currentText().strip() or "noop"
        self.goto_page.setEnabled(updated["action"] == "goto")

        rtype = self.rec_type_combo.currentText()
        rec_fields = self._recognizer_fields()
        if rec_fields == getattr(self, "_loaded_rec_fields", None):
            pass  # Unrelated edit. Preserve the original recognizer exactly.
        elif rtype == "(无)":
            updated.pop("recognizer", None)
        elif rtype == "$vars 引用":
            ref = self.rec_var_ref.currentText().strip()
            if ref:
                updated["recognizer"] = ref
        elif rtype in ("color", "pixel", "composite") or rtype not in BUILTIN_RECOGNIZERS:
            raw = self.rec_extra_json.toPlainText().strip()
            if raw:
                try:
                    parsed = json.loads(raw)
                    if not isinstance(parsed, dict):
                        raise ValueError("需要 JSON 对象")
                    parsed.setdefault("type", rtype)
                    updated["recognizer"] = parsed
                except ValueError as exc:
                    return self._invalid_form(f"recognizer · {exc}")
            else:
                updated["recognizer"] = {"type": rtype}
        else:
            old_rec = updated.get("recognizer") if isinstance(updated.get("recognizer"), dict) else {}
            same_type = old_rec.get("type", "template") == rtype
            rec: dict[str, Any] = copy.deepcopy(old_rec) if same_type else {}
            rec["type"] = rtype
            for flag in ("invert", "regex", "useMask", "grayscale"):
                rec.pop(flag, None)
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
                for key in ("box", "x", "y", "random"):
                    rec.pop(key, None)
                nums = []
                for p in self.rec_direct_edit.text().split(","):
                    p = p.strip()
                    if p:
                        try:
                            nums.append(float(p) if "." in p else int(p))
                        except ValueError:
                            return self._invalid_form("direct 坐标必须为数字")
                if len(nums) not in (2, 4):
                    return self._invalid_form("direct 需要两个坐标或四个矩形参数")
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
                if same_type and isinstance(old_rec.get("roi"), dict) and "unit" in old_rec["roi"]:
                    rec["roi"]["unit"] = old_rec["roi"]["unit"]
            elif not isinstance(old_rec.get("roi"), str):
                rec.pop("roi", None)

            if same_type and self._loaded_rec_fields[0] == rtype:
                # A change to one widget must not round or normalize neighboring fields.
                for key, indices in {
                    "template": (2,), "threshold": (3,), "method": (4,), "useMask": (5,),
                    "grayscale": (6,), "invert": (7,), "text": (8,), "minScore": (9,),
                    "regex": (10,), "box": (11,), "x": (11,), "y": (11,),
                    "random": (11, 12), "roi": (14, 15, 16, 17, 18),
                }.items():
                    if all(rec_fields[i] == self._loaded_rec_fields[i] for i in indices):
                        self._preserve_field(rec, old_rec, key)
                if "target" in old_rec and "text" not in old_rec and "text" in rec:
                    rec["target"] = rec.pop("text")
            updated["recognizer"] = rec

        if self.sp_timeout.value() >= 0:
            updated["timeoutMs"] = self.sp_timeout.value()
        else:
            updated.pop("timeoutMs", None)
        if self.sp_interval.value() >= 0:
            updated["intervalMs"] = self.sp_interval.value()
        else:
            updated.pop("intervalMs", None)
        if self.sp_retries.value() >= 0:
            updated["retries"] = self.sp_retries.value()
        else:
            updated.pop("retries", None)
        for key, spin in self.retry_fields.items():
            if spin.value() == spin.minimum():
                updated.pop(key, None)
            else:
                updated[key] = spin.value()
        if self.sp_before.value() > 0:
            updated["beforeDelayMs"] = self.sp_before.value()
        else:
            updated.pop("beforeDelayMs", None)
        if self.sp_after.value() > 0:
            updated["afterDelayMs"] = self.sp_after.value()
        else:
            updated.pop("afterDelayMs", None)
        if self.precise_click.isChecked():
            updated["preciseClick"] = True
        else:
            updated.pop("preciseClick", None)
        if self.sp_repeat.value() > 1:
            updated["repeat"] = self.sp_repeat.value()
        else:
            updated.pop("repeat", None)
        if self.sp_off_x.value() != 0 or self.sp_off_y.value() != 0:
            updated["offset"] = [self.sp_off_x.value(), self.sp_off_y.value()]
        else:
            updated.pop("offset", None)

        for key, edit in self.trans_edits.items():
            targets = _parse_csv_steps(edit.text())
            if targets or key == "next":
                updated[key] = targets
            else:
                updated.pop(key, None)

        if fields["recovery"] != self._loaded_fields["recovery"]:
            mode, limit, delay, page = fields["recovery"]
            if mode:
                policy = updated.get("recovery")
                policy = policy if isinstance(policy, dict) else {}
                policy.update(mode=mode, maxAttempts=limit, delayMs=delay)
                if mode == "renavigate":
                    policy["page"] = page
                else:
                    policy.pop("page", None)
                updated["recovery"] = policy
            else:
                updated.pop("recovery", None)
        if fields["when"] != self._loaded_fields["when"]:
            raw = fields["when"].strip()
            if raw:
                try:
                    condition = raw if raw.startswith("$vars.") else json.loads(raw)
                    if not isinstance(condition, dict) and not (isinstance(condition, str) and condition.startswith("$vars.")):
                        raise ValueError("需要识别器 JSON 对象或 $vars 引用")
                    updated["when"] = condition
                except ValueError as exc:
                    return self._invalid_form(f"when · {exc}")
            else:
                updated.pop("when", None)

        if fields["params"] != self._loaded_fields["params"]:
            raw_params = fields["params"].strip()
            if raw_params:
                try:
                    params = json.loads(raw_params)
                    if not isinstance(params, dict) and not (isinstance(params, str) and params.startswith("$vars.")):
                        raise ValueError("需要 JSON 对象或 $vars 引用")
                    updated["params"] = params
                except ValueError as exc:
                    return self._invalid_form(f"params · {exc}")
            else:
                updated.pop("params", None)
        destination = updated.get("params", {})
        self.goto_page.setCurrentIndex(self.goto_page.findText(str(destination.get("page", "")))
                                       if isinstance(destination, dict) else -1)
        was_invalid = self._drafts.pop(self._selected_step_id, None)
        for key, value in fields.items():
            if self._loaded_fields[key] == value:
                self._preserve_field(updated, step, key)
        self._loaded_fields = fields
        self._loaded_rec_fields = rec_fields
        if updated == before_step:
            if was_invalid:
                self._run_validation()
            return

        self._push_undo()
        steps[self._selected_step_id] = updated
        self._dirty = True
        self._update_title_bar()
        if self.sender() in (self.step_params_edit, self.rec_extra_json, self.when_edit):
            node = self._nodes.get(self._selected_step_id)
            if node:
                node.step_data = updated
                node.update()
        else:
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
        self.roi_x.setValue(self._numeric(roi.get("x", 0.0), 0, float))
        self.roi_y.setValue(self._numeric(roi.get("y", 0.0), 0, float))
        self.roi_w.setValue(self._numeric(roi.get("w", 1.0), 1, float))
        self.roi_h.setValue(self._numeric(roi.get("h", 1.0), 1, float))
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
        self.def_timeout.setValue(self._numeric(defs.get("timeoutMs", 10000), 10000, int))
        self.def_interval.setValue(self._numeric(defs.get("intervalMs", 500), 500, int))
        self.def_ocr_cfg.setText(str(defs.get("ocrConfig", "config_chinese.txt")))
        self.def_base_w.setValue(self._numeric(defs.get("baseWidth", 1280), 1280, int))
        self.def_wd_steps.setValue(self._numeric(defs.get("watchdogIntervalSteps", 5), 5, int))

        vars_dict = self._data.get("vars") if isinstance(self._data.get("vars"), dict) else {}
        if "vars" not in self._global_errors:
            self.vars_table.setRowCount(0)
            for k, v in vars_dict.items():
                row = self.vars_table.rowCount()
                self.vars_table.insertRow(row)
                self.vars_table.setItem(row, 0, QTableWidgetItem(str(k)))
                self.vars_table.setItem(row, 1, QTableWidgetItem(json.dumps(v, ensure_ascii=False)))

        self.wd_list.blockSignals(True)
        self.wd_list.clear()
        wds = self._data.get("watchdogs") if isinstance(self._data.get("watchdogs"), list) else []
        for idx, wd in enumerate(wds):
            if isinstance(wd, dict):
                name = wd.get("name", f"watchdog_{idx + 1}")
                prio = wd.get("priority", 0)
                act = wd.get("action", "click")
                self.wd_list.addItem(QListWidgetItem(f"[P{prio}] {name} ({act})"))
            else:
                self.wd_list.addItem(f"watchdog_{idx + 1} · 格式错误")
        self.wd_list.blockSignals(False)
        if wds:
            self.wd_list.setCurrentRow(0)
            self._on_watchdog_selected(0)
        else:
            self.wd_json_edit.setPlainText("")
        self._loaded_globals = self._global_fields()

    def _global_fields(self):
        return {
            "name": self.meta_name.text(),
            "description": self.meta_desc.text(),
            "entry": self.meta_entry.currentText(),
            "timeoutMs": self.def_timeout.value(),
            "intervalMs": self.def_interval.value(),
            "ocrConfig": self.def_ocr_cfg.text(),
            "baseWidth": self.def_base_w.value(),
            "watchdogIntervalSteps": self.def_wd_steps.value(),
        }

    def _global_change(self):
        self._dirty = True
        self._update_title_bar()
        self._sync_source_view()
        self._run_validation()

    def _apply_global_form(self) -> None:
        if self._loading_global:
            return
        fields = self._global_fields()
        changes = {k: v for k, v in fields.items() if self._loaded_globals[k] != v}
        if not changes:
            return
        self._push_undo()
        for key, value in changes.items():
            if key == "entry":
                entries = _parse_csv_steps(value)
                self._data[key] = entries[0] if len(entries) == 1 else entries
                for sid, node in self._nodes.items():
                    node.is_entry = sid in entries
                    node.update()
            elif key in ("name", "description"):
                self._data[key] = value
            else:
                if not isinstance(self._data.get("defaults"), dict):
                    self._data["defaults"] = {}
                self._data["defaults"][key] = value
        self._loaded_globals = fields
        self._global_change()

    def _on_add_var(self) -> None:
        row = self.vars_table.rowCount()
        self.vars_table.insertRow(row)
        self.vars_table.setItem(row, 0, QTableWidgetItem(f"var_{row + 1}"))
        self.vars_table.setItem(row, 1, QTableWidgetItem('{"x": 0.0, "y": 0.0, "w": 1.0, "h": 1.0}'))

    def _on_del_var(self) -> None:
        row = self.vars_table.currentRow()
        if row >= 0:
            self.vars_table.removeRow(row)
            self._apply_vars_table()

    def _apply_vars_table(self) -> None:
        if self._loading_global:
            return
        new_vars: dict[str, Any] = {}
        for row in range(self.vars_table.rowCount()):
            k_item = self.vars_table.item(row, 0)
            v_item = self.vars_table.item(row, 1)
            key = k_item.text().strip() if k_item else ""
            raw = v_item.text().strip() if v_item else ""
            try:
                if not key or key in new_vars:
                    raise ValueError("变量名为空或重复")
                new_vars[key] = json.loads(raw) if raw else None
            except ValueError as exc:
                self._global_errors["vars"] = f"vars 第 {row + 1} 行 · {exc}"
                self._global_change()
                return
        self._global_errors.pop("vars", None)
        if self._data.get("vars") != new_vars:
            self._push_undo()
            self._data["vars"] = new_vars
            self._refresh_step_pickers()
        self._global_change()

    def _on_watchdog_selected(self, row: int) -> None:
        wds = self._data.get("watchdogs") if isinstance(self._data.get("watchdogs"), list) else []
        if 0 <= row < len(wds):
            raw = self._wd_drafts.get(row, json.dumps(wds[row], ensure_ascii=False, indent=2))
            self.wd_json_edit.blockSignals(True)
            self.wd_json_edit.setPlainText(raw)
            self.wd_json_edit.blockSignals(False)

    def _on_add_watchdog(self) -> None:
        self._push_undo()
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
        if self._loading_global:
            return
        row = self.wd_list.currentRow()
        wds = self._data.get("watchdogs") if isinstance(self._data.get("watchdogs"), list) else []
        if not (0 <= row < len(wds)):
            return
        try:
            parsed = json.loads(self.wd_json_edit.toPlainText())
            if not isinstance(parsed, dict):
                raise ValueError("Watchdog 必须是 JSON 对象")
        except ValueError as exc:
            self._wd_drafts[row] = self.wd_json_edit.toPlainText()
            self._global_errors[f"wd{row}"] = f"watchdogs[{row}] · {exc}"
            self._global_change()
            return
        self._wd_drafts.pop(row, None)
        self._global_errors.pop(f"wd{row}", None)
        if wds[row] != parsed:
            self._push_undo()
            wds[row] = parsed
            self.wd_list.item(row).setText(
                f"[P{parsed.get('priority', 0)}] {parsed.get('name', 'watchdog')} ({parsed.get('action', 'click')})")
        self._global_change()

    def _on_del_watchdog(self) -> None:
        row = self.wd_list.currentRow()
        wds = self._data.get("watchdogs") if isinstance(self._data.get("watchdogs"), list) else []
        if 0 <= row < len(wds):
            self._push_undo()
            wds.pop(row)
            for index in sorted(self._wd_drafts):
                if index >= row:
                    raw = self._wd_drafts.pop(index)
                    error = self._global_errors.pop(f"wd{index}")
                    if index > row:
                        self._wd_drafts[index - 1] = raw
                        self._global_errors[f"wd{index - 1}"] = error.replace(f"[{index}]", f"[{index - 1}]")
            self._dirty = True
            self._refresh_all(auto_layout=False)

    # -------------------------------------------------------------------------
    # Source JSON Tab
    # -------------------------------------------------------------------------

    def _sync_source_view(self) -> None:
        if self.source_edit.document().isModified():
            return
        self.source_edit.blockSignals(True)
        try:
            self.source_edit.setPlainText(json.dumps(self._data, ensure_ascii=False, indent=2) + "\n")
            self.source_edit.document().setModified(False)
        finally:
            self.source_edit.blockSignals(False)

    def _apply_source_json(self) -> bool:
        try:
            parsed = json.loads(self.source_edit.toPlainText())
            if not isinstance(parsed, dict) or not isinstance(parsed.get("steps"), dict):
                raise ValueError("必须包含 steps 对象")
        except Exception as exc:
            QMessageBox.warning(self, "JSON 解析失败", str(exc))
            return False
        self._push_undo()
        self.source_edit.document().setModified(False)
        self._data = parsed
        self._dirty = True
        self._refresh_all(auto_layout=True)
        return True
