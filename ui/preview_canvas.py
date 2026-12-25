"""Interactive preview canvas supporting coordinate HUD, ROI selection, and match/OCR overlays."""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import QPoint, QPointF, QRect, QRectF, Qt, Signal
from PySide6.QtGui import (
    QBrush,
    QColor,
    QFont,
    QFontMetrics,
    QImage,
    QMouseEvent,
    QPainter,
    QPaintEvent,
    QPen,
    QPixmap,
)
from PySide6.QtWidgets import QSizePolicy, QWidget


class PreviewCanvas(QWidget):
    """Interactive screenshot canvas with aspect-preserving scaling, ROI drag, and overlays."""

    cursor_moved = Signal(int, int, float, float)  # px_x, px_y, rx, ry
    roi_selected = Signal(dict, object)  # roi_dict, crop_qimage

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setMinimumHeight(340)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.setMouseTracking(True)

        self._image: QImage | None = None
        self._pixmap: QPixmap | None = None
        self._placeholder: str = "预览区域（点击“刷新截图”或“开启预览”）"

        self._roi_mode: bool = False
        self._dragging: bool = False
        self._drag_start_img: QPointF | None = None
        self._drag_end_img: QPointF | None = None
        self._roi_img_rect: QRectF | None = None
        self._last_roi_dict: dict[str, float] | None = None
        self._last_crop: QImage | None = None

        self._overlays: list[dict[str, Any]] = []

    # ---- Image & state API ----

    def set_image_bytes(self, data: bytes) -> bool:
        img = QImage.fromData(data)
        if img.isNull():
            self.clear_image("截图解码失败")
            return False
        self.set_image(img)
        return True

    def set_image(self, image: QImage) -> None:
        if image.isNull():
            self.clear_image("无效图像")
            return
        self._image = image.copy()
        self._pixmap = QPixmap.fromImage(self._image)
        self.update()

    def clear_image(self, placeholder: str = "预览区域") -> None:
        self._image = None
        self._pixmap = None
        self._placeholder = placeholder
        self._dragging = False
        self._drag_start_img = None
        self._drag_end_img = None
        self.update()

    def set_placeholder(self, text: str) -> None:
        self._placeholder = text
        if self._pixmap is None:
            self.update()

    def current_image(self) -> QImage | None:
        return self._image.copy() if self._image is not None and not self._image.isNull() else None

    # ---- ROI API ----

    def set_roi_mode(self, enabled: bool) -> None:
        self._roi_mode = bool(enabled)
        self._dragging = False
        self.setCursor(Qt.CrossCursor if self._roi_mode else Qt.ArrowCursor)
        self.update()

    def is_roi_mode(self) -> bool:
        return self._roi_mode

    def last_roi(self) -> dict[str, float] | None:
        return dict(self._last_roi_dict) if self._last_roi_dict is not None else None

    def last_crop(self) -> QImage | None:
        return self._last_crop.copy() if self._last_crop is not None and not self._last_crop.isNull() else None

    def clear_roi(self) -> None:
        self._dragging = False
        self._drag_start_img = None
        self._drag_end_img = None
        self._roi_img_rect = None
        self._last_roi_dict = None
        self._last_crop = None
        self.update()

    # ---- Overlay API ----

    def set_overlays(self, overlays: list[dict[str, Any]]) -> None:
        self._overlays = [dict(o) for o in overlays if isinstance(o, dict)]
        self.update()

    def add_overlay(self, overlay: dict[str, Any]) -> None:
        if isinstance(overlay, dict):
            self._overlays.append(dict(overlay))
            self.update()

    def clear_overlays(self) -> None:
        self._overlays.clear()
        self.update()

    # ---- Coordinate transforms ----

    def _target_rect(self) -> QRectF:
        """Exact widget-space rect where the scaled image is drawn with KeepAspectRatio."""
        if self._image is None or self._image.isNull():
            return QRectF()
        img_w = float(self._image.width())
        img_h = float(self._image.height())
        if img_w <= 0 or img_h <= 0:
            return QRectF()

        pad = 4.0
        avail_w = max(1.0, float(self.width()) - 2.0 * pad)
        avail_h = max(1.0, float(self.height()) - 2.0 * pad)
        scale = min(avail_w / img_w, avail_h / img_h)
        draw_w = img_w * scale
        draw_h = img_h * scale
        x = (float(self.width()) - draw_w) / 2.0
        y = (float(self.height()) - draw_h) / 2.0
        return QRectF(x, y, draw_w, draw_h)

    def _widget_to_image(self, pos: QPointF, clamp: bool = True) -> QPointF | None:
        if self._image is None or self._image.isNull():
            return None
        target = self._target_rect()
        if target.width() <= 0 or target.height() <= 0:
            return None
        if not clamp and not target.contains(pos):
            return None

        rx = (pos.x() - target.left()) / target.width()
        ry = (pos.y() - target.top()) / target.height()
        if clamp:
            rx = max(0.0, min(1.0, rx))
            ry = max(0.0, min(1.0, ry))
        return QPointF(rx * self._image.width(), ry * self._image.height())

    def _image_to_widget_rect(self, img_rect: QRectF) -> QRectF:
        if self._image is None or self._image.isNull():
            return QRectF()
        target = self._target_rect()
        img_w = float(self._image.width())
        img_h = float(self._image.height())
        if img_w <= 0 or img_h <= 0:
            return QRectF()
        sx = target.width() / img_w
        sy = target.height() / img_h
        return QRectF(
            target.left() + img_rect.x() * sx,
            target.top() + img_rect.y() * sy,
            img_rect.width() * sx,
            img_rect.height() * sy,
        )

    def _image_to_widget_point(self, px: float, py: float) -> QPointF:
        if self._image is None or self._image.isNull():
            return QPointF()
        target = self._target_rect()
        img_w = float(self._image.width())
        img_h = float(self._image.height())
        if img_w <= 0 or img_h <= 0:
            return QPointF()
        return QPointF(
            target.left() + (px / img_w) * target.width(),
            target.top() + (py / img_h) * target.height(),
        )

    # ---- Mouse interaction ----

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        pos = event.position()
        if self._image is not None and not self._image.isNull():
            img_pt = self._widget_to_image(pos, clamp=self._dragging)
            if img_pt is not None:
                img_w = max(1, self._image.width())
                img_h = max(1, self._image.height())
                px_x = max(0, min(img_w - 1, int(img_pt.x())))
                px_y = max(0, min(img_h - 1, int(img_pt.y())))
                rx = max(0.0, min(1.0, img_pt.x() / float(img_w)))
                ry = max(0.0, min(1.0, img_pt.y() / float(img_h)))
                self.cursor_moved.emit(px_x, px_y, rx, ry)

                if self._dragging and self._drag_start_img is not None:
                    self._drag_end_img = img_pt
                    self._roi_img_rect = QRectF(self._drag_start_img, self._drag_end_img).normalized()
                    self.update()
        super().mouseMoveEvent(event)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if (
            self._roi_mode
            and event.button() == Qt.LeftButton
            and self._image is not None
            and not self._image.isNull()
        ):
            img_pt = self._widget_to_image(event.position(), clamp=True)
            if img_pt is not None:
                self._dragging = True
                self._drag_start_img = img_pt
                self._drag_end_img = img_pt
                self._roi_img_rect = QRectF(img_pt, img_pt)
                self.update()
                event.accept()
                return
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if self._dragging and event.button() == Qt.LeftButton:
            self._dragging = False
            if self._image is not None and not self._image.isNull() and self._drag_start_img is not None:
                end_pt = self._widget_to_image(event.position(), clamp=True) or self._drag_end_img
                if end_pt is not None:
                    rect = QRectF(self._drag_start_img, end_pt).normalized()
                    img_w = self._image.width()
                    img_h = self._image.height()
                    ix = max(0, min(img_w - 1, int(round(rect.x()))))
                    iy = max(0, min(img_h - 1, int(round(rect.y()))))
                    iw = max(0, min(img_w - ix, int(round(rect.width()))))
                    ih = max(0, min(img_h - iy, int(round(rect.height()))))
                    if iw >= 4 and ih >= 4:
                        self._roi_img_rect = QRectF(ix, iy, iw, ih)
                        roi_dict = {
                            "x": round(ix / float(img_w), 4),
                            "y": round(iy / float(img_h), 4),
                            "w": round(iw / float(img_w), 4),
                            "h": round(ih / float(img_h), 4),
                        }
                        crop = self._image.copy(QRect(ix, iy, iw, ih))
                        self._last_roi_dict = roi_dict
                        self._last_crop = crop
                        self.roi_selected.emit(dict(roi_dict), crop)
                    else:
                        self._roi_img_rect = None
            self.update()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    # ---- Painting ----

    def paintEvent(self, event: QPaintEvent) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setRenderHint(QPainter.SmoothPixmapTransform, True)

        # Apple-style dark viewport backdrop
        bg_rect = self.rect().adjusted(0, 0, -1, -1)
        painter.setBrush(QBrush(QColor("#141416")))
        painter.setPen(QPen(QColor("#2F2F34"), 1))
        painter.drawRoundedRect(bg_rect, 10, 10)

        if self._pixmap is None or self._image is None or self._image.isNull():
            painter.setPen(QColor("#8E8E93"))
            painter.drawText(self.rect(), Qt.AlignCenter, self._placeholder)
            return

        target = self._target_rect()
        painter.drawPixmap(target, self._pixmap, QRectF(self._pixmap.rect()))

        # Draw overlays (match boxes & OCR boxes)
        for overlay in self._overlays:
            self._draw_overlay(painter, overlay)

        # Draw ROI selection box
        if self._roi_img_rect is not None and self._roi_img_rect.width() > 1 and self._roi_img_rect.height() > 1:
            self._draw_roi(painter, self._roi_img_rect)

    def _parse_overlay_rect(self, overlay: dict[str, Any]) -> QRectF | None:
        if self._image is None or self._image.isNull():
            return None
        img_w = float(self._image.width())
        img_h = float(self._image.height())
        bounds = overlay.get("bounds")

        x = y = w = h = 0.0
        if isinstance(bounds, dict):
            x = float(bounds.get("x", 0))
            y = float(bounds.get("y", 0))
            w = float(bounds.get("w", bounds.get("width", 0)))
            h = float(bounds.get("h", bounds.get("height", 0)))
        elif isinstance(bounds, (list, tuple)) and len(bounds) == 4:
            x, y, w, h = (float(v) for v in bounds)
        else:
            return None

        if w <= 0 or h <= 0:
            return None

        # Treat [0..1] floats as normalized coordinates
        if 0.0 <= x <= 1.0 and 0.0 <= y <= 1.0 and 0.0 < w <= 1.0 and 0.0 < h <= 1.0:
            if any(isinstance(v, float) and v < 1.0 for v in (x, y, w, h)):
                x *= img_w
                y *= img_h
                w *= img_w
                h *= img_h

        return QRectF(x, y, w, h)

    def _draw_overlay(self, painter: QPainter, overlay: dict[str, Any]) -> None:
        kind = str(overlay.get("kind", "match")).lower()
        if kind == "ocr":
            border_color = QColor("#06b6d4")
            fill_color = QColor(6, 182, 212, 36)
            badge_bg = QColor(8, 51, 68, 220)
            badge_fg = QColor("#cffafe")
        elif kind == "error":
            border_color = QColor("#ef4444")
            fill_color = QColor(239, 68, 68, 40)
            badge_bg = QColor(127, 29, 29, 220)
            badge_fg = QColor("#fee2e2")
        else:
            border_color = QColor("#22c55e")
            fill_color = QColor(34, 197, 94, 36)
            badge_bg = QColor(6, 78, 59, 220)
            badge_fg = QColor("#d1fae5")

        label = str(overlay.get("label") or overlay.get("text") or "").strip()
        score = overlay.get("score")
        badge_parts: list[str] = []
        if label:
            badge_parts.append(label)
        if isinstance(score, (int, float)) and score > 0:
            badge_parts.append(f"{float(score):.2f}")
        badge_text = " ".join(badge_parts)

        img_rect = self._parse_overlay_rect(overlay)
        if img_rect is not None:
            w_rect = self._image_to_widget_rect(img_rect)
            painter.setBrush(QBrush(fill_color))
            painter.setPen(QPen(border_color, 2))
            painter.drawRect(w_rect)
            anchor = QPointF(w_rect.left(), max(4.0, w_rect.top() - 22.0))
        elif "x" in overlay and "y" in overlay:
            pt = self._image_to_widget_point(float(overlay["x"]), float(overlay["y"]))
            painter.setPen(QPen(border_color, 2))
            painter.setBrush(Qt.NoBrush)
            painter.drawEllipse(pt, 8, 8)
            painter.drawLine(QPointF(pt.x() - 12, pt.y()), QPointF(pt.x() + 12, pt.y()))
            painter.drawLine(QPointF(pt.x(), pt.y() - 12), QPointF(pt.x(), pt.y() + 12))
            anchor = QPointF(pt.x() + 10, max(4.0, pt.y() - 22))
        else:
            return

        if badge_text:
            font = QFont(self.font())
            font.setPointSize(9)
            font.setBold(True)
            painter.setFont(font)
            fm = QFontMetrics(font)
            tw = fm.horizontalAdvance(badge_text) + 12
            th = fm.height() + 4
            bx = max(4.0, min(float(self.width()) - tw - 4.0, anchor.x()))
            by = max(4.0, min(float(self.height()) - th - 4.0, anchor.y()))
            badge_rect = QRectF(bx, by, tw, th)
            painter.setPen(QPen(border_color, 1))
            painter.setBrush(QBrush(badge_bg))
            painter.drawRoundedRect(badge_rect, 4, 4)
            painter.setPen(badge_fg)
            painter.drawText(badge_rect, Qt.AlignCenter, badge_text)

    def _draw_roi(self, painter: QPainter, img_rect: QRectF) -> None:
        w_rect = self._image_to_widget_rect(img_rect)
        pen = QPen(QColor("#f59e0b"), 2, Qt.DashLine)
        painter.setPen(pen)
        painter.setBrush(QBrush(QColor(245, 158, 11, 42)))
        painter.drawRect(w_rect)

        if self._image is None or self._image.isNull():
            return
        label = f"ROI {int(round(img_rect.width()))}x{int(round(img_rect.height()))}"
        font = QFont(self.font())
        font.setPointSize(9)
        font.setBold(True)
        painter.setFont(font)
        fm = QFontMetrics(font)
        tw = fm.horizontalAdvance(label) + 12
        th = fm.height() + 4
        bx = max(4.0, min(float(self.width()) - tw - 4.0, w_rect.left()))
        by = max(4.0, w_rect.top() - th - 2.0)
        badge_rect = QRectF(bx, by, tw, th)
        painter.setPen(QPen(QColor("#f59e0b"), 1))
        painter.setBrush(QBrush(QColor(120, 53, 15, 225)))
        painter.drawRoundedRect(badge_rect, 4, 4)
        painter.setPen(QColor("#fef3c7"))
        painter.drawText(badge_rect, Qt.AlignCenter, label)
