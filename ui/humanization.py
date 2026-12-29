"""Per-instance gesture settings and an offline preview using the native planner."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QFormLayout, QHBoxLayout, QLabel, QPushButton, QSpinBox, QVBoxLayout, QWidget,
)

from ui.backend import engine


# label, lower bound, upper bound, default (a pair means a timing range)
FIELDS = {
    "maxOffsetPx": ("点击最大偏移", 0, 64, 4),
    "pauseMs": ("操作后停顿", 0, 3000, [50, 140]),
    "doubleGapMs": ("双击间隔", 20, 300, [80, 180]),
    "holdMs": ("鼠标按下时长", 10, 150, [30, 80]),
    "typingMs": ("逐字输入间隔", 0, 300, [12, 35]),
    "durationPercent": ("手势时长浮动", 0, 40, 10),
    "curvePercent": ("滑动弯曲度", 0, 20, 8),
}
PRESETS = {
    "轻快": dict(maxOffsetPx=2, pauseMs=[25, 75], doubleGapMs=[65, 115], holdMs=[20, 50],
               typingMs=[10, 25], durationPercent=5, curvePercent=4),
    "自然": {key: row[3] for key, row in FIELDS.items()},
    "舒缓": dict(maxOffsetPx=6, pauseMs=[180, 380], doubleGapMs=[110, 200], holdMs=[55, 95],
               typingMs=[55, 135], durationPercent=15, curvePercent=10),
}


def validate_humanization(cfg):
    if type(cfg.get("humanizeInput", True)) is not bool:
        raise ValueError("humanizeInput 必须为布尔值")
    settings = cfg.get("humanization", {})
    if not isinstance(settings, dict):
        raise ValueError("humanization 必须为 JSON 对象")
    if settings.get("trajectory", "onnx") not in ("onnx", "mousecrack", "bezier"):
        raise ValueError("humanization.trajectory 必须为 onnx、mousecrack 或 bezier")
    if type(settings.get("moveBeforeClick", False)) is not bool:
        raise ValueError("humanization.moveBeforeClick 必须为布尔值")
    for key, (label, low, high, default) in FIELDS.items():
        value = settings.get(key, default)
        if isinstance(default, list):
            if not isinstance(value, list) or len(value) != 2 or any(type(n) is not int for n in value) or not (
                low <= value[0] <= value[1] <= high
            ):
                raise ValueError(f"拟人化 · {label} 需要 {low} 到 {high} 之间的 [最小值, 最大值]")
        elif type(value) is not int or not low <= value <= high:
            raise ValueError(f"拟人化 · {label} 需要 {low} 到 {high} 之间的整数")


def preview_points(path, fractions):
    """Sample at equal time intervals so the dots show the actual speed profile."""
    if not fractions:
        yield from path
        return
    j = 1
    for i in range(len(path)):
        t = i / (len(path) - 1)
        while fractions[j] < t:
            j += 1
        weight = (t - fractions[j - 1]) / (fractions[j] - fractions[j - 1])
        yield tuple(round(a + (b - a) * weight) for a, b in zip(path[j - 1], path[j]))


class HumanizationTab(QWidget):
    def __init__(self, cfg):
        super().__init__()
        validate_humanization(cfg)
        self.original = dict(cfg.get("humanization", {}))
        layout = QVBoxLayout(self)
        row = QHBoxLayout()
        self.toggle = QCheckBox("启用拟人化输入")
        self.toggle.setChecked(cfg.get("humanizeInput", True))
        row.addWidget(self.toggle)
        row.addStretch()
        for name in PRESETS:
            button = QPushButton(name)
            button.setAutoDefault(False)
            button.clicked.connect(lambda checked=False, n=name: self.apply_preset(n))
            row.addWidget(button)
        layout.addLayout(row)
        self.form = QWidget()
        form = QFormLayout(self.form)
        form.setContentsMargins(0, 4, 0, 4)
        self.trajectory = QComboBox()
        self.trajectory.addItem("ONNX · 本地轨迹模型", "onnx")
        self.trajectory.addItem("Mousecrack Standard", "mousecrack")
        self.trajectory.addItem("贝塞尔曲线", "bezier")
        self.trajectory.setCurrentIndex(self.trajectory.findData(self.original.get("trajectory", "onnx")))
        self.trajectory.currentIndexChanged.connect(self.refresh)
        self.move_before_click = QCheckBox("点击前移动")
        self.move_before_click.setToolTip("Windows 和 X11 支持。使用所选轨迹移动到点击位置。")
        self.move_before_click.setChecked(self.original.get("moveBeforeClick", False))
        motion = QHBoxLayout()
        motion.addWidget(self.trajectory, 1)
        motion.addWidget(self.move_before_click)
        form.addRow("桌面轨迹", motion)
        self.fields = {}
        for key, (label, low, high, default) in FIELDS.items():
            line = QHBoxLayout()
            current = self.original.get(key, default)
            spins = []
            for value in current if isinstance(current, list) else [current]:
                if spins:
                    line.addWidget(QLabel("至"))
                spin = QSpinBox()
                spin.setRange(low, high)
                spin.setSuffix(" ms" if key.endswith("Ms") else " px" if key.endswith("Px") else " %")
                spin.setValue(value)
                spin.setKeyboardTracking(False)
                line.addWidget(spin, 1)
                spins.append(spin)
            if len(spins) == 2:
                spins[0].valueChanged.connect(lambda v, hi=spins[1]: hi.setValue(max(v, hi.value())))
                spins[1].valueChanged.connect(lambda v, lo=spins[0]: lo.setValue(min(v, lo.value())))
            for spin in spins:
                spin.valueChanged.connect(self.refresh)
            self.fields[key] = spins
            form.addRow(label, line)
        layout.addWidget(self.form)
        self.form.setEnabled(self.toggle.isChecked())
        self.toggle.toggled.connect(self.form.setEnabled)
        self.toggle.toggled.connect(self.refresh)
        header = QHBoxLayout()
        self.status = QLabel("离线预览")
        header.addWidget(self.status)
        header.addStretch()
        sample = QPushButton("重新采样")
        sample.setAutoDefault(False)
        sample.clicked.connect(self.refresh)
        header.addWidget(sample)
        layout.addLayout(header)
        self.preview = QLabel()
        self.preview.setAlignment(Qt.AlignCenter)
        layout.addWidget(self.preview)
        hint = QLabel("点击前移动、按下时长和逐字间隔适用于 Windows 与 X11。\n"
                      "双击共用一个落点。ADB 使用系统直线滑动。")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        layout.addStretch()
        self.refresh()

    def apply_preset(self, name):
        for key, value in PRESETS[name].items():
            for spin, n in zip(self.fields[key], value if isinstance(value, list) else [value]):
                spin.setValue(n)
        self.toggle.setChecked(True)
        self.refresh()

    def values(self):
        result = dict(self.original, trajectory=self.trajectory.currentData(),
                      moveBeforeClick=self.move_before_click.isChecked())
        for key, spins in self.fields.items():
            result[key] = spins[0].value() if len(spins) == 1 else [s.value() for s in spins]
        return result

    def refresh(self):
        if not hasattr(self, "preview"):
            return
        if not hasattr(engine, "preview_humanization"):
            self.preview.setText("请更新 C++ 扩展以启用轨迹预览")
            return
        try:
            data = engine.preview_humanization(self.values(), self.toggle.isChecked())
        except ValueError:
            self.status.setText("请重新启动并使用最新 C++ 扩展")
            self.preview.clear()
            return
        mode = data.get("trajectory")
        summary = {"onnx": "ONNX 模型已生效", "bezier": "贝塞尔曲线",
                   "fallback": "模型不可用，已回退到贝塞尔曲线", "linear": "拟人化已关闭"}
        if mode == "mousecrack":
            label = f"Mousecrack Standard  ·  预测 {data['predictedMs']:.0f} ms"
        elif mode == "onnx" and self.trajectory.currentData() == "mousecrack":
            label = "Mousecrack 不可用，已回退到默认 ONNX"
        else:
            label = summary.get(mode, "请更新引擎")
        self.status.setText("离线预览   ·   " + label)
        self.preview.setToolTip("左侧显示 64 次点击，右侧按等时间间隔显示移动位置。"
                                "预测时长仅供参考，执行时按手势总时长缩放。")
        canvas = QPixmap(448, 88)
        canvas.fill(QColor("#161e2d"))
        painter = QPainter(canvas)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(QPen(QColor("#566881"), 1))
        painter.drawRoundedRect(12, 8, 144, 72, 6, 6)
        painter.drawLine(188, 44, 428, 44)
        painter.setPen(QPen(QColor("#76d9ff"), 3, Qt.SolidLine, Qt.RoundCap))
        for x, y in data["clicks"]:
            painter.drawPoint(12 + x * 2, 8 + y * 2)
        painter.setPen(QPen(QColor("#6de2ac"), 4, Qt.SolidLine, Qt.RoundCap))
        for x, y in preview_points(data["path"], data.get("timeFractions")):
            painter.drawPoint(182 + x, 2 + y)
        painter.end()
        self.preview.setPixmap(canvas)
