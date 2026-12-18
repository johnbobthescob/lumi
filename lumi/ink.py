"""Transient, capture-excluded annotations on the display Lumi works on."""

import ctypes
import math
from dataclasses import dataclass

import win32con
import win32gui
from PySide6.QtCore import (
    QElapsedTimer,
    QObject,
    QPointF,
    QRect,
    QRectF,
    Qt,
    QTimer,
    Signal,
    Slot,
)
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QApplication, QWidget

LIMIT = 8
_USER32 = ctypes.WinDLL("user32", winmode=0x800)


@dataclass(frozen=True)
class Shape:
    kind: str
    bounds: QRectF  # For arrows, topLeft -> bottomRight preserves direction.
    label: str


def _number(value):
    return type(value) in (int, float) and -1e10 < value < 1e10


def _clamp(value, low, high):
    return max(low, min(value, high))


def prepare(shapes: list[dict], screen: QRect, dpr: float) -> list[Shape]:
    """Convert physical desktop pixels to widget-local logical pixels."""
    width, height = screen.width(), screen.height()

    def point(x, y):
        # Windows leaves the origin of each Qt screen in desktop pixels.
        return QPointF(
            _clamp((x - screen.x()) / dpr, 4, width - 4),
            _clamp((y - screen.y()) / dpr, 4, height - 4),
        )

    result = []
    for item in shapes[:LIMIT]:
        if not isinstance(item, dict):
            continue
        kind = item.get("kind")
        if kind not in ("ring", "arrow", "box", "label"):
            continue
        label = item.get("text" if kind == "label" else "label", "")
        if not isinstance(label, str):
            continue
        label = " ".join(label[:240].split())
        if kind == "label" and not label:
            continue
        x, y = item.get("x"), item.get("y")
        if not _number(x) or not _number(y):
            continue
        start = point(x, y)
        bounds = QRectF(start, start)
        if kind == "ring":
            radius = item.get("r", 24 * dpr)
            if not _number(radius) or radius <= 0:
                continue
            r = _clamp(radius / dpr, 4, min(width, height) / 2 - 4)
            cx = _clamp(start.x(), r + 4, width - r - 4)
            cy = _clamp(start.y(), r + 4, height - r - 4)
            bounds = QRectF(cx - r, cy - r, 2 * r, 2 * r)
        elif kind == "box":
            w, h = item.get("w"), item.get("h")
            if not _number(w) or not _number(h) or min(w, h) <= 0:
                continue
            bounds = QRectF(start, point(x + w, y + h))
            if bounds.isEmpty():
                continue
        elif kind == "arrow":
            x2, y2 = item.get("x2"), item.get("y2")
            if not _number(x2) or not _number(y2):
                continue
            end = point(x2, y2)
            if start == end:
                continue
            bounds = QRectF(start, end)
        result.append(Shape(kind, bounds, label))
    return result


def _screen_for(shapes):
    """The screen holding the first shape (Lumi may work on a second display)."""
    first = next((s for s in shapes if isinstance(s, dict) and _number(s.get("x")) and _number(s.get("y"))), None)
    if first:
        for screen in QApplication.screens():
            g, dpr = screen.geometry(), screen.devicePixelRatio()
            if g.x() <= first["x"] < g.x() + g.width() * dpr and g.y() <= first["y"] < g.y() + g.height() * dpr:
                return screen
    return QApplication.primaryScreen()


def label_rect(anchor: QRectF, text_width: float, screen: QRect, below=False) -> QRectF:
    """Prefer above the mark, flipping below near the top edge."""
    width = min(text_width + 28, screen.width() - 12)
    height = 32
    x = anchor.center().x() - width / 2
    y = anchor.top() - height - 10
    if y < 6 or (below and anchor.bottom() + 10 + height <= screen.height() - 6):
        y = anchor.bottom() + 10
    return QRectF(
        _clamp(x, 6, screen.width() - width - 6),
        _clamp(y, 6, screen.height() - height - 6),
        width,
        height,
    )


def _path(shape, progress, elapsed):
    path = QPainterPath()
    rect = shape.bounds
    if shape.kind == "ring":
        pulse = 1 - 0.025 * (1 - math.cos(4 * elapsed))
        radius = rect.width() / 2 * progress * pulse
        path.addEllipse(rect.center(), radius, radius)
    elif shape.kind == "box":
        path.addRoundedRect(rect, 10, 10)
        if progress < 1:
            path = path.trimmed(0, progress)
    elif shape.kind == "arrow":
        start = rect.topLeft()
        delta = rect.bottomRight() - start
        length = math.hypot(delta.x(), delta.y())
        tip = start + delta * progress
        head = delta * min(14 / length, progress * 0.45)
        wing = QPointF(-head.y(), head.x()) * 0.55
        path.moveTo(start)
        path.lineTo(tip)
        path.moveTo(tip - head + wing)
        path.lineTo(tip)
        path.lineTo(tip - head - wing)
    return path


class Ink(QWidget):
    def __init__(self):
        super().__init__(
            None,
            Qt.Tool
            | Qt.FramelessWindowHint
            | Qt.WindowStaysOnTopHint
            | Qt.WindowTransparentForInput
            | Qt.WindowDoesNotAcceptFocus,
        )
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.shapes = []
        self.clock = QElapsedTimer()
        self.timer = QTimer(self)
        self.timer.setTimerType(Qt.PreciseTimer)
        self.timer.timeout.connect(self._tick)

    @Slot(object, object, float)
    def show_shapes(self, shapes: list[dict], color: QColor | str, seconds: float = 6):
        screen = _screen_for(shapes)
        if screen is None:
            self.clear()
            return
        marks = prepare(shapes, screen.geometry(), screen.devicePixelRatio())
        tint = QColor(color)
        if not marks or not tint.isValid() or not _number(seconds) or seconds <= 0:
            self.clear()
            return
        self.shapes = marks
        self.tint = tint
        self.seconds = seconds
        self.drawing_in = True
        self.clock.start()
        self.setGeometry(screen.geometry())
        hwnd = int(self.winId())
        try:
            style = win32gui.GetWindowLong(hwnd, win32con.GWL_EXSTYLE)
            style |= win32con.WS_EX_TRANSPARENT | win32con.WS_EX_LAYERED | win32con.WS_EX_NOACTIVATE
            affinity = _USER32.SetWindowDisplayAffinity
            handle = ctypes.c_void_p(hwnd)
            # Some Windows builds return ERROR_NOT_ENOUGH_MEMORY on a new
            # layered HWND. Prime affinity while hidden before restoring layering.
            if not self.isVisible() and not affinity(handle, 0x11):
                win32gui.SetWindowLong(hwnd, win32con.GWL_EXSTYLE, style & ~win32con.WS_EX_LAYERED)
                affinity(handle, 0x11)
            win32gui.SetWindowLong(hwnd, win32con.GWL_EXSTYLE, style)
            self.show()
            if not affinity(handle, 0x11):
                self.clear()
                return
        except win32gui.error:
            self.clear()
            return
        self.timer.start(16)
        self.update()

    @Slot()
    def clear(self):
        self.shapes = []
        self.hide()

    def hideEvent(self, event):
        self.timer.stop()
        super().hideEvent(event)

    def _tick(self):
        elapsed = self.clock.elapsed() / 1000
        if elapsed >= self.seconds:
            self.clear()
        elif self.drawing_in or elapsed >= self.seconds - 0.6:
            self.drawing_in = elapsed < 0.25
            self.update()
        else:
            for shape in self.shapes:
                if shape.kind == "ring":
                    self.update(shape.bounds.adjusted(-6, -6, 6, 6).toAlignedRect())

    def paintEvent(self, event):
        if not self.shapes:
            return
        elapsed = self.clock.elapsed() / 1000
        progress = 1 - (1 - min(1, elapsed / 0.25)) ** 3
        fade = _clamp((self.seconds - elapsed) / 0.6, 0, 1)
        with QPainter(self) as painter:
            painter.setRenderHint(QPainter.Antialiasing)
            opacity = progress * fade
            glow = QColor(self.tint)
            glow.setAlpha(40)
            for shape in self.shapes:
                if shape.kind == "label":
                    continue
                path = _path(shape, progress, elapsed)
                for color, width in ((glow, 10), (QColor("#0c1422"), 5.5), (self.tint, 3)):
                    pen = QPen(color, width, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
                    painter.strokePath(path, pen)

            font = QFont("Segoe UI")
            font.setPixelSize(14)
            font.setWeight(QFont.DemiBold)
            painter.setFont(font)
            metrics = painter.fontMetrics()
            for shape in self.shapes:
                if not shape.label:
                    continue
                anchor = shape.bounds
                if shape.kind == "arrow":
                    anchor = QRectF(anchor.topLeft(), anchor.topLeft())
                text = metrics.elidedText(shape.label, Qt.ElideRight, min(320, self.width() - 40))
                below = shape.kind == "arrow" and shape.bounds.height() < 0
                pill = label_rect(anchor, metrics.horizontalAdvance(text), self.rect(), below)
                painter.setBrush(QColor("#0c1422"))
                painter.setPen(QPen(self.tint, 1.25))
                painter.drawRoundedRect(pill, 16, 16)
                painter.setPen(Qt.white)
                painter.drawText(pill, Qt.AlignCenter, text)

            # Fade the composite once so overlapping strokes stay in proportion.
            if opacity < 1:
                painter.setCompositionMode(QPainter.CompositionMode_DestinationIn)
                painter.fillRect(event.rect(), QColor(0, 0, 0, round(255 * opacity)))


class InkBridge(QObject):
    """Create with the overlay on the GUI thread. Workers may draw or clear."""

    requested = Signal(object, object, float)
    cleared = Signal()

    def __init__(self, ink: Ink):
        super().__init__(ink)
        self.requested.connect(ink.show_shapes)
        self.cleared.connect(ink.clear)

    def draw(self, shapes: list[dict], color: QColor | str, seconds: float = 6):
        snapshot = [s.copy() for s in shapes[:LIMIT] if isinstance(s, dict)]
        self.requested.emit(snapshot, QColor(color), seconds)

    def clear(self):
        self.cleared.emit()

