"""Run a bounded offline replay outside the Qt event loop."""
from __future__ import annotations


from PySide6.QtCore import Qt, QThread
from PySide6.QtGui import QColor, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (
    QDialog, QHBoxLayout, QLabel, QListWidget, QPlainTextEdit, QPushButton,
    QSplitter, QVBoxLayout,
)

from ase_sdk import Workflow, read_frames


class ReplayWorker(QThread):
    def __init__(self, task, source, recording, parent):
        super().__init__(parent)
        self.flow = Workflow.from_dict(task, source=source)
        self.recording = recording
        self.result = None
        self.error = ""
        self.frames = []

    def run(self):
        try:
            self.frames = read_frames(self.recording)
            self.result = self.flow.replay(self.frames)
        except Exception as exc:
            self.error = str(exc)


class ReplayDialog(QDialog):
    def __init__(self, task, source, recording, parent=None):
        super().__init__(parent)
        self.setWindowTitle("离线回放")
        self.resize(1120, 680)
        root = QVBoxLayout(self)
        self.status = QLabel("正在使用虚拟设备回放，最长等待 30 秒…")
        root.addWidget(self.status)
        splitter = QSplitter(Qt.Horizontal)
        root.addWidget(splitter, 1)
        self.frames = QListWidget()
        self.frames.currentRowChanged.connect(self.show_frame)
        splitter.addWidget(self.frames)
        self.preview = QLabel("未选择画面")
        self.preview.setAlignment(Qt.AlignCenter)
        self.preview.setMinimumSize(300, 220)
        self.preview.setStyleSheet("background:#17191F; color:#CCD4E0; border-radius:8px")
        splitter.addWidget(self.preview)
        self.timeline = QPlainTextEdit()
        self.timeline.setReadOnly(True)
        splitter.addWidget(self.timeline)
        splitter.setSizes([145, 580, 350])
        bottom = QHBoxLayout()
        root.addLayout(bottom)
        for label, delta in (("上一帧", -1), ("下一帧", 1)):
            button = QPushButton(label)
            button.clicked.connect(lambda _, d=delta: self.frames.setCurrentRow(
                max(0, min(self.frames.currentRow() + d, self.frames.count() - 1))))
            bottom.addWidget(button)
        bottom.addStretch()
        self.close_button = QPushButton("关闭")
        self.close_button.clicked.connect(self.reject)
        self.close_button.setEnabled(False)
        bottom.addWidget(self.close_button)
        self.worker = ReplayWorker(task, source, recording, self)
        self.worker.finished.connect(self.completed)
        self.worker.start()

    def completed(self):
        self.close_button.setEnabled(True)
        result = self.worker.result
        if result is None:
            self.status.setText("无法回放")
            self.timeline.setPlainText(self.worker.error)
            return
        state = "通过" if result.ok else "失败"
        self.status.setText(f"{state}   ·   使用 {result.frames_used} / {len(self.worker.frames)} 帧"
                            f"   ·   {len(result.inputs)} 次虚拟输入    {result.error}")
        self.frames.addItem("全部事件")
        for i in range(len(self.worker.frames)):
            self.frames.addItem(f"第 {i + 1} 帧" + (" · 未用" if i >= result.frames_used else ""))
        self.frames.setCurrentRow(0)

    def show_frame(self, index):
        if index < 0:
            return
        result = self.worker.result
        lines = []
        for event in result.events:
            if not index or event["frame"] == index:
                lines.append(f"#{event['frame']}  {event['type']}  {event['step_id']}  {event['message']}")
        inputs = [item for item in result.inputs if not index or item["frame"] == index]
        if inputs:
            lines.append("\n虚拟输入")
            lines.extend(f"#{item['frame']}  {item['action']}  {item['args']}" for item in inputs)
        if not index:
            lines.extend(["\n引擎日志", *result.logs])
        if result.detected:
            lines.extend(f"#{w['frame']}  OCR  {w['text']}  {w['score']:.2%}" for w in result.detected
                         if not index or w["frame"] == index)
        self.timeline.setPlainText("\n".join(lines))
        if not index and not self.worker.frames:
            return
        number = index or 1
        frame = self.worker.frames[number - 1]
        if "image" in frame:
            pixmap = QPixmap(frame["image"])
        else:
            width, height = frame.get("size", [1280, 720])
            if not all(isinstance(v, int) and 0 < v <= 8192 for v in (width, height)):
                self.preview.setText("画面尺寸无效")
                return
            pixmap = QPixmap(width, height)
            pixmap.fill(QColor("#1C2634"))
        if pixmap.isNull():
            self.preview.setText("画面加载失败")
            return
        painter = QPainter(pixmap)
        try:
            painter.setPen(QPen(QColor("#56E7BB"), 2))
            for word in frame.get("ocr", [w for w in result.detected if w["frame"] == number]):
                x, y, w, h = word["bounds"]
                painter.drawRect(x, y, w, h)
                painter.drawText(x, y, w, h, Qt.AlignCenter, word["text"])
            painter.setPen(QPen(QColor("#FFAE47"), 4))
            for item in inputs:
                if item["frame"] == number and item["action"] in ("click", "doubleClick", "longClick"):
                    x, y = item["args"][:2]
                    painter.drawEllipse(x - 15, y - 15, 30, 30)
        finally:
            painter.end()
        self.preview.setPixmap(pixmap.scaled(self.preview.width() - 8, self.preview.height() - 8,
                                              Qt.KeepAspectRatio, Qt.SmoothTransformation))

    def reject(self):
        if not self.worker.isRunning():
            super().reject()

    def closeEvent(self, event):
        if self.worker.isRunning():
            event.ignore()
        else:
            super().closeEvent(event)
