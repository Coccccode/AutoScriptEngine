"""Transactional visual editor for task pages and project overrides."""
from __future__ import annotations

from collections import deque
from copy import deepcopy
import json

from PySide6.QtCore import QPointF, Qt, QTimer
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QComboBox, QDialog, QDialogButtonBox, QFormLayout, QGraphicsScene,
    QHBoxLayout, QLabel, QLineEdit, QListWidget, QMessageBox, QPlainTextEdit,
    QPushButton, QSplitter, QVBoxLayout, QWidget,
)

from tools.validate_tasks import merge_project, validate_task_data
from ui.theme import set_button_style
from ui.workflow_editor import EdgeItem, StepNodeItem, WorkflowGraphView


def describe(spec):
    if isinstance(spec, str):
        return spec
    if isinstance(spec, dict):
        return str(spec.get("text") or spec.get("template") or spec.get("type") or "未配置")
    return "未配置"


class PageModel:
    def __init__(self, task, source):
        self.task = deepcopy(task)
        self.source = source
        self.shared = merge_project({"project": task["project"]}, source).get("pages", {}) if "project" in task else {}
        self.local = self.task.get("pages", {})
        if not isinstance(self.local, dict):
            raise ValueError("pages 需要页面对象")
        for page in self.pages.values():
            if not isinstance(page, dict) or not isinstance(page.get("links", []), list) or any(
                not isinstance(link, dict) or not isinstance(link.get("to"), str) for link in page.get("links", [])
            ):
                raise ValueError("请先在源码中修复页面或连线格式")
        self.positions = {}
        layout = task.get("pagePositions", {})
        if isinstance(layout, dict):
            for key, pair in layout.items():
                if isinstance(pair, list) and len(pair) == 2 and all(isinstance(n, (int, float)) for n in pair):
                    self.positions[key] = QPointF(*pair)

    @property
    def pages(self):
        return {**self.shared, **self.local}

    def edit(self, name):
        if name not in self.local:
            self.local[name] = deepcopy(self.shared[name])
        self.task["pages"] = self.local
        return self.local[name]

    def references(self, name):
        for step in self.task["steps"].values():
            if not isinstance(step, dict):
                continue
            for value in (step.get("params") if step.get("action") == "goto" else None, step.get("recovery")):
                if isinstance(value, dict) and value.get("page") == name:
                    yield value

    def update(self, old, name, condition):
        if not name or (old != name and name in self.pages):
            raise ValueError("页面名为空或已存在")
        if old and old != name:
            if old in self.shared:
                raise ValueError("共享页面只能在项目文件中改名")
            self.local[name] = self.local.pop(old)
            for origin, page in self.pages.items():
                for index, link in enumerate(page.get("links", [])):
                    if link["to"] == old:
                        self.edit(origin)["links"][index]["to"] = name
            for value in self.references(old):
                value["page"] = name
            if old in self.positions:
                self.positions[name] = self.positions.pop(old)
        if not old:
            self.local[name] = {}
        self.edit(name)["when"] = condition

    def remove(self, name):
        if name not in self.local:
            raise ValueError("共享页面由项目文件管理")
        if name not in self.shared:
            if any(self.references(name)) or any(link["to"] == name for page in self.pages.values()
                                                 for link in page.get("links", [])):
                raise ValueError("有步骤或连线仍然指向此页面，请先修改引用")
        del self.local[name]
        self.positions.pop(name, None)

    def link(self, origin, destination, target, index=None):
        if destination not in self.pages or origin == destination:
            raise ValueError("请选择另一个目标页面")
        links = self.edit(origin).setdefault("links", [])
        if index is None:
            links.append({"to": destination, "target": target})
        else:
            links[index].update(to=destination, target=target)

    def route(self, start, end):
        pages = self.pages
        todo, visited = deque([[start]]), {start}
        while todo:
            path = todo.popleft()
            if path[-1] == end:
                return path
            for link in pages.get(path[-1], {}).get("links", []):
                dest = link["to"]
                if dest not in visited:
                    visited.add(dest)
                    todo.append([*path, dest])
        return []


class DefinitionDialog(QDialog):
    def __init__(self, parent, name, spec, choices=None):
        super().__init__(parent)
        self.setWindowTitle("编辑页面" if choices is None else "编辑导航连线")
        self.resize(460, 300)
        layout = QFormLayout(self)
        if choices is None:
            self.name = QLineEdit(name)
            layout.addRow("页面 ID", self.name)
        else:
            self.name = QComboBox()
            self.name.addItems(choices)
            self.name.setCurrentText(name)
            layout.addRow("前往页面", self.name)
        self.spec = QPlainTextEdit()
        self.spec.setPlaceholderText("填入 OCR 文字、$vars 变量或完整识别器 JSON")
        if spec is not None:
            self.spec.setPlainText(spec if isinstance(spec, str) else json.dumps(spec, ensure_ascii=False, indent=2))
        layout.addRow("页面标志" if choices is None else "点击目标", self.spec)
        tip = QLabel("输入普通文字会生成 OCR 条件。也可以直接使用 $vars.shopTab。")
        tip.setWordWrap(True)
        layout.addRow(tip)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addRow(buttons)

    def accept(self):
        self.value = self.name.text().strip() if isinstance(self.name, QLineEdit) else self.name.currentText()
        raw = self.spec.toPlainText().strip()
        try:
            if not self.value or not raw:
                raise ValueError("请填写页面名和识别条件")
            self.condition = (json.loads(raw) if raw.startswith("{") else
                              raw if raw.startswith("$vars.") else {"type": "ocr", "text": raw})
        except ValueError as exc:
            QMessageBox.warning(self, "无法应用", str(exc))
            return
        super().accept()


class PageNode(StepNodeItem):
    show_failure_port = False

    def hit_output_port(self, scene_pos):
        return "next" if super().hit_output_port(scene_pos) == "next" else None

class PageEditor(QDialog):
    def __init__(self, task, source, parent=None):
        super().__init__(parent)
        self.setWindowTitle("页面导航")
        self.resize(1130, 700)
        self.model = PageModel(task, source)
        self.current = ""
        root = QVBoxLayout(self)
        top = QHBoxLayout()
        root.addLayout(top)

        def button(layout, label, fn, style="subtle"):
            btn = QPushButton(label)
            set_button_style(btn, style)
            btn.clicked.connect(lambda: fn())
            layout.addWidget(btn)
            return btn

        button(top, "+ 页面", lambda: self.edit_page(""), "primary")
        button(top, "适应画布", self.fit)
        top.addStretch()
        top.addWidget(QLabel("从选中页面前往"))
        self.destination = QComboBox()
        self.destination.setMinimumWidth(160)
        self.destination.currentIndexChanged.connect(self.preview)
        top.addWidget(self.destination)
        self.path_label = QLabel()
        root.addWidget(self.path_label)
        split = QSplitter()
        root.addWidget(split, 1)
        self.scene = QGraphicsScene(self)
        self.view = WorkflowGraphView(self.scene)
        self.view.wire_connected.connect(lambda a, b, _: self.edit_link(a, b))
        self.view.delete_selected_edges.connect(self.remove_edges)
        self.view.node_context_requested.connect(lambda name, _: self.edit_page(name))
        self.view.edge_context_requested.connect(lambda edge, _: self.edit_link(
            edge.raw_source_id, edge.raw_target_id, edge.index))
        split.addWidget(self.view)
        panel = QWidget()
        side = QVBoxLayout(panel)
        self.title = QLabel()
        self.title.setStyleSheet("font-size: 18px; font-weight: 600")
        self.condition = QPlainTextEdit()
        self.condition.setReadOnly(True)
        self.condition.setMaximumHeight(125)
        side.addWidget(self.title)
        side.addWidget(self.condition)
        actions = QHBoxLayout()
        side.addLayout(actions)
        self.change = button(actions, "编辑页面", lambda: self.edit_page(self.current))
        self.remove = button(actions, "删除页面", self.delete_page, "danger")
        side.addWidget(QLabel("导航连线 · 双击编辑"))
        self.links = QListWidget()
        self.links.itemDoubleClicked.connect(lambda *_: self.edit_current_link())
        side.addWidget(self.links)
        actions = QHBoxLayout()
        side.addLayout(actions)
        self.add_link = button(actions, "+ 连线", lambda: self.edit_link(self.current, ""))
        button(actions, "删除连线", self.delete_link)
        note = QLabel("从蓝点拖到目标页面即可连线。编辑共享页面会生成当前任务的本地覆盖，项目文件保持原样。")
        note.setWordWrap(True)
        side.addWidget(note)
        split.addWidget(panel)
        split.setSizes([785, 320])
        bottom = QHBoxLayout()
        bottom.addStretch()
        root.addLayout(bottom)
        button(bottom, "取消", self.reject)
        button(bottom, "应用到任务", self.accept, "primary")
        self.refresh()
        QTimer.singleShot(0, self.fit)

    def fit(self):
        if self.nodes:
            self.view.fitInView(self.scene.itemsBoundingRect().adjusted(-32, -32, 32, 32), Qt.KeepAspectRatio)
            if self.view.transform().m11() > 1.25:
                self.view.resetTransform()

    def refresh(self, selected=""):
        self.scene.clear()
        self.nodes, self.edges = {}, []
        pages = self.model.pages
        for index, (name, page) in enumerate(pages.items()):
            scope = "本地覆盖" if name in self.model.shared and name in self.model.local else (
                "共享" if name in self.model.shared else "任务")
            info = {"action": scope, "recognizer": page.get("when"), "description": f"{len(page.get('links', []))} 条出口"}
            node = PageNode(name, info, False, False, 0, self.model.positions.__setitem__, self.select, lambda _: None)
            pos = self.model.positions.get(name, QPointF((index % 2) * 320, (index // 2) * 170))
            node.setPos(pos)
            self.scene.addItem(node)
            self.nodes[name] = node
        for name, page in pages.items():
            for index, link in enumerate(page.get("links", [])):
                dest = link["to"]
                if dest not in self.nodes:
                    continue
                edge = EdgeItem(self.nodes[name], self.nodes[dest], "next", name, dest, index * 0.7)
                edge.index = index
                edge.setToolTip(describe(link.get("target")))
                self.scene.addItem(edge)
                self.edges.append(edge)
                self.nodes[name].edges.append(edge)
                self.nodes[dest].edges.append(edge)
        prior = self.destination.currentText()
        self.destination.blockSignals(True)
        self.destination.clear()
        self.destination.addItems(list(pages))
        self.destination.setCurrentText(prior if prior in pages else next(reversed(pages), ""))
        self.destination.blockSignals(False)
        if self.nodes:
            self.nodes[selected if selected in self.nodes else next(iter(self.nodes))].setSelected(True)
        else:
            self.select("")

    def select(self, name):
        self.current = name
        self.links.clear()
        page = self.model.pages.get(name, {})
        self.title.setText(name or "添加第一个页面")
        self.condition.setPlainText(json.dumps(page["when"], ensure_ascii=False, indent=2) if "when" in page else "")
        self.change.setEnabled(bool(name))
        self.remove.setText("还原共享配置" if name in self.model.shared else "删除页面")
        self.remove.setEnabled(name in self.model.local)
        self.add_link.setEnabled(len(self.nodes) > 1)
        for link in page.get("links", []):
            self.links.addItem(f"→ {link['to']}    ·    {describe(link.get('target'))}")
        self.preview()

    def preview(self):
        path = self.model.route(self.current, self.destination.currentText()) if self.current else []
        self.path_label.setText(("最短路径    " + "  →  ".join(path)) if path else (
            "没有可达路径" if self.current else "添加页面并设置识别标志"))
        pairs = set(zip(path, path[1:]))
        for edge in self.edges:
            edge._color = QColor("#30D158" if (edge.raw_source_id, edge.raw_target_id) in pairs else "#5585BF")
            edge.update()

    def edit_page(self, name):
        dlg = DefinitionDialog(self, name, self.model.pages.get(name, {}).get("when"))
        if dlg.exec():
            try:
                self.model.update(name, dlg.value, dlg.condition)
            except ValueError as exc:
                QMessageBox.warning(self, "无法编辑", str(exc))
                return
            self.refresh(dlg.value)
            self.fit()

    def delete_page(self):
        try:
            self.model.remove(self.current)
        except ValueError as exc:
            QMessageBox.warning(self, "无法删除", str(exc))
            return
        self.refresh()

    def edit_link(self, origin, dest, index=None):
        choices = [name for name in self.nodes if name != origin]
        old = self.model.pages[origin]["links"][index].get("target") if index is not None else None
        dlg = DefinitionDialog(self, dest, old, choices)
        if dlg.exec():
            self.model.link(origin, dlg.value, dlg.condition, index)
            self.refresh(origin)

    def edit_current_link(self):
        index = self.links.currentRow()
        if index >= 0:
            self.edit_link(self.current, self.model.pages[self.current]["links"][index]["to"], index)

    def delete_link(self):
        index = self.links.currentRow()
        if index >= 0:
            self.model.edit(self.current)["links"].pop(index)
            self.refresh(self.current)

    def remove_edges(self):
        selected = sorted(((e.raw_source_id, e.index) for e in self.edges if e.isSelected()), reverse=True)
        for source, index in selected:
            self.model.edit(source)["links"].pop(index)
        if selected:
            self.refresh(self.current)

    def accept(self):
        self.model.task["pagePositions"] = {
            name: [node.pos().x(), node.pos().y()] for name, node in self.nodes.items()
        }
        result = validate_task_data(self.model.task, source_name=str(self.model.source))
        errors = [e for e in result["errors"] if e.startswith(("pages.", "project:")) or ".params.page:" in e
                  or ".recovery.page:" in e]
        if errors:
            QMessageBox.warning(self, "页面配置无效", "\n".join(errors[:8]))
            return
        super().accept()
