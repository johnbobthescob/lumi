"""The assistant's own pointer: a small cursor drawn where it acts.

In browser mode Lumi clicks, types and scrolls through the browser's own
input pipeline, so your real pointer is never used. This overlay shows where
the assistant is pointing instead. It never takes focus or clicks, and it is
excluded from screen capture.
"""

import ctypes
from ctypes import wintypes

_USER32 = ctypes.WinDLL("user32", use_last_error=True, winmode=0x800)
_USER32.SetWindowDisplayAffinity.argtypes = [wintypes.HWND, wintypes.DWORD]
_USER32.SetWindowDisplayAffinity.restype = wintypes.BOOL

from PySide6.QtCore import (
    QEasingCurve,
    QObject,
    QPoint,
    QPointF,
    QPropertyAnimation,
    Qt,
    QTimer,
    Signal,
    Slot,
)
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QApplication, QWidget

SIZE = 56  # widget square in logical pixels, with room for the click ripple
TIP = QPoint(18, 16)  # where the arrow points


def logical(x, y):
    """Physical desktop pixels -> Qt's global logical position."""
    for screen in QApplication.screens():
        g, dpr = screen.geometry(), screen.devicePixelRatio()
        if g.x() <= x < g.x() + g.width() * dpr and g.y() <= y < g.y() + g.height() * dpr:
            return QPoint(round(g.x() + (x - g.x()) / dpr), round(g.y() + (y - g.y()) / dpr))
    return QPoint(round(x), round(y))


class Ghost(QWidget):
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
        self.setFixedSize(SIZE, SIZE)
        self.tint = QColor("#50f5a6")
        self.pulse = 0.0
        self.glide = QPropertyAnimation(self, b"pos", self)
        self.glide.setEasingCurve(QEasingCurve.InOutCubic)
        self.ripple = QTimer(self)
        self.ripple.timeout.connect(self._ripple)

    @Slot(float, float, str, str)
    def point(self, x, y, kind, color):
        """Glide the tip to physical (x, y). kind: move, click, right, double, scroll, drag."""
        self.tint = QColor(color) if QColor(color).isValid() else self.tint
        target = logical(x, y) - TIP
        if not self.isVisible():
            self.move(target)
            hwnd = int(self.winId())
            try:
                import win32con
                import win32gui

                style = win32gui.GetWindowLong(hwnd, win32con.GWL_EXSTYLE)
                if not _USER32.SetWindowDisplayAffinity(hwnd, 0x11):
                    win32gui.SetWindowLong(hwnd, win32con.GWL_EXSTYLE, style & ~win32con.WS_EX_LAYERED)
                    _USER32.SetWindowDisplayAffinity(hwnd, 0x11)
                    win32gui.SetWindowLong(hwnd, win32con.GWL_EXSTYLE, style)
            except Exception:  # noqa: BLE001, S110 - best-effort affinity priming
                pass
            self.show()
            _USER32.SetWindowDisplayAffinity(hwnd, 0x11)
        else:
            self.glide.stop()
            self.glide.setDuration(140)
            self.glide.setStartValue(self.pos())
            self.glide.setEndValue(target)
            self.glide.start()
        if kind in ("click", "right", "double", "drag"):
            self.pulse = 1.0
            self.ripple.start(16)
        self.raise_()
        self.update()

    def hideEvent(self, event):
        self.glide.stop()
        self.ripple.stop()
        self.pulse = 0.0
        super().hideEvent(event)

    def _ripple(self):
        self.pulse = max(0.0, self.pulse - 0.06)
        if not self.pulse:
            self.ripple.stop()
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        tip = QPointF(TIP)
        if self.pulse:
            ring = QColor(self.tint)
            ring.setAlphaF(0.7 * self.pulse)
            p.setPen(QPen(ring, 2))
            radius = 4 + (1 - self.pulse) * 12
            p.drawEllipse(tip, radius, radius)
        arrow = QPainterPath()
        arrow.moveTo(tip)
        for dx, dy in ((0, 21), (5.5, 16), (9.5, 25), (13, 23.5), (9, 15), (16, 15)):
            arrow.lineTo(tip.x() + dx, tip.y() + dy)
        arrow.closeSubpath()
        p.setPen(QPen(QColor("#0c1422"), 1.6))
        p.setBrush(self.tint)
        p.drawPath(arrow)
        p.setPen(QColor("#0c1422"))
        p.setFont(QFont("Segoe UI", 6, QFont.Bold))
        badge = QPainterPath()
        bx, by = TIP.x() + 14, TIP.y() + 20
        badge.addRoundedRect(bx, by, 18, 12, 5, 5)
        p.fillPath(badge, self.tint)
        p.drawText(bx, by, 18, 12, Qt.AlignCenter, "AI")


class GhostBridge(QObject):
    """Create on the GUI thread; workers call point() and hide()."""

    pointed = Signal(float, float, str, str)
    hidden = Signal()

    def __init__(self, ghost, color="#50f5a6"):
        super().__init__(ghost)
        self.color = color
        self.pointed.connect(ghost.point)
        self.hidden.connect(ghost.hide)

    def point(self, x, y, kind="move"):
        self.pointed.emit(float(x), float(y), kind, self.color)

    def hide(self):
        self.hidden.emit()
