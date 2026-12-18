"""Resolution-independent icons and a painted alpine night for the launcher."""

from math import sin
from random import Random

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (
    QColor,
    QIcon,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QPolygonF,
    QRadialGradient,
)
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QWidget

MINT = "#79f2d1"
INK = "#0d1320"
PATHS = {
    "guide": "M3 3l7 18 3-8 8-3Z M14 14l6 6",
    "drive": "M13 2L4 14h7l-1 8 10-13h-8Z",
    "layers": "M2 7l10-5 10 5-10 5Z M2 12l10 5 10-5 M2 17l10 5 10-5",
    "close": "M6 6l12 12M18 6L6 18",
    "min": "M5 12h14",
    "mic": "M9 5a3 3 0 016 0v7a3 3 0 01-6 0Z M5 10v2a7 7 0 0014 0v-2M12 19v3",
    "send": "M12 20V4M5 11l7-7 7 7",
    "window": "M4 4h16q2 0 2 2v12q0 2-2 2H4q-2 0-2-2V6q0-2 2-2 M2 9h20M6 6.5h.2M9 6.5h.2",
    "down": "M6 9l6 6 6-6",
    "next": "M9 6l6 6-6 6",
    "history": "M3 10a9 9 0 119 11 9 9 0 01-8-4 M3 4v6h6M12 7v5l3 2",
    "gear": "M3 7h4M11 7h10M3 17h10M17 17h4M11 7a2 2 0 11-4 0 2 2 0 014 0M17 17a2 2 0 11-4 0 2 2 0 014 0",
    "practice": "M7 4v16l13-8Z",
    "back": "M20 12H4m7-7-7 7 7 7",
    "copy": "M9 9h12v12H9ZM15 5V3H3v12h2",
    "check": "M4 12l5 5L20 6",
    "star": "M12 2l3 6 7 1-5 5 1 7-6-3-6 3 1-7-5-5 7-1Z",
    "stop": "M5 5h14v14H5Z",
    "shield": "M12 2L4 5v6q0 7 8 11 8-4 8-11V5Z M9 12l2 2 4-5",
    "target": "M3 12a9 9 0 1018 0 9 9 0 10-18 0 M12 1v6M12 17v6M1 12h6M17 12h6",
    "refresh": "M20 11a8 8 0 10-1 5M20 4v7h-7",
    "cpu": "M5 5h14v14H5ZM9 9h6v6H9ZM9 2v3M15 2v3M9 19v3M15 19v3M2 9h3M2 15h3M19 9h3M19 15h3",
}


def icon(name, color="#bcc9dc"):
    svg = f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24"><path d="{PATHS[name]}" fill="none" stroke="{color}" stroke-width="1.85" stroke-linecap="round" stroke-linejoin="round"/></svg>'
    pix = QPixmap(64, 64)
    pix.fill(Qt.transparent)
    p = QPainter(pix)
    QSvgRenderer(svg.encode()).render(p)
    p.end()
    return QIcon(pix)


def polygon(p, points, color):
    p.setPen(Qt.NoPen)
    p.setBrush(color)
    p.drawPolygon(QPolygonF([QPointF(*pt) for pt in points]))


def wing(p, x, y, scale):
    p.save()
    p.translate(x, y)
    p.scale(scale, scale)
    polygon(p, [(0, 17), (49, 0), (31, 36), (22, 22)], QColor("#f3fffd"))
    polygon(p, [(14, 20), (49, 0), (22, 23), (15, 32)], QColor("#3dc6b0"))
    polygon(p, [(15, 32), (22, 23), (26, 28)], QColor("#1a7b82"))
    p.restore()


def logo():
    pix = QPixmap(128, 128)
    pix.fill(Qt.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.Antialiasing)
    p.setPen(Qt.NoPen)
    p.setBrush(QColor("#13263b"))
    p.drawRoundedRect(0, 0, 128, 128, 32, 32)
    wing(p, 14, 27, 2.05)
    p.end()
    return QIcon(pix)


def badge(size=20, ratio=1.0):
    """The app icon (wing on a navy tile) drawn at `size` logical pixels, sharp at any scaling."""
    side = max(1, round(size * ratio))
    pix = QPixmap(side, side)
    pix.fill(Qt.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.Antialiasing)
    p.scale(side / 128, side / 128)
    p.setPen(Qt.NoPen)
    tile = QLinearGradient(0, 0, 0, 128)
    tile.setColorAt(0, QColor("#1b3350"))
    tile.setColorAt(1, QColor("#0f1f31"))
    p.setBrush(tile)
    p.drawRoundedRect(QRectF(0, 0, 128, 128), 34, 34)
    wing(p, 14, 27, 2.05)
    p.end()
    pix.setDevicePixelRatio(ratio)
    return pix


def landscape():
    pix = QPixmap(1500, 600)
    p = QPainter(pix)
    p.setRenderHint(QPainter.Antialiasing)
    p.scale(3, 3)
    sky = QLinearGradient(0, 0, 0, 180)
    for y, c in [(0, "#0b1221"), (0.39, "#163453"), (0.66, "#408793"), (0.8, "#b2e1c5"), (1, INK)]:
        sky.setColorAt(y, QColor(c))
    p.fillRect(0, 0, 500, 200, sky)
    rng = Random(311)
    glow = QRadialGradient(335, 108, 155)
    glow.setColorAt(0, QColor(95, 255, 213, 140))
    glow.setColorAt(1, QColor(24, 134, 172, 0))
    p.fillRect(0, 0, 500, 180, glow)
    for i in range(3):
        for x in range(-80, 550):
            y = 89 + 23 * sin(x * 0.013 + i * 0.6) + 16 * sin(x * 0.022) + i * 13
            g = QLinearGradient(x, y - 92, x - 17, y + 14)
            g.setColorAt(0, QColor(33, 149, 197, 0))
            g.setColorAt(0.82, QColor(92, 255, 203, rng.randrange(8, 32)))
            g.setColorAt(1, QColor(77, 238, 230, 0))
            p.setPen(QPen(g, 1.3))
            p.drawLine(QPointF(x, y - 92), QPointF(x - 17, y + 14))
    for _ in range(144):
        x, y = rng.random() * 500, rng.random() * 120
        p.setPen(QPen(QColor(222, 255, 255, rng.randrange(50, 215)), rng.random() * 1.35))
        p.drawPoint(QPointF(x, y))
    for layer, (base, col) in enumerate([(140, "#427182"), (154, "#295369"), (166, "#192f48"), (187, INK)]):
        pts = [(-3, 202)]
        for x in range(-3, 505, 2):
            y = (
                base
                - (abs(x - 248) / 250) ** 1.5 * (48 - layer * 5)
                + sin(x * 0.042 + layer * 11) * 9
                + sin(x * 0.09 + layer * 1.5) * 4
                + rng.uniform(-2, 2)
            )
            pts.append((x, y))
        polygon(p, pts + [(505, 202)], QColor(col))
        if layer >= 2:
            for x, y in pts[1:]:
                h = rng.uniform(1, 9 + layer)
                polygon(p, [(x - 2, y + 2), (x, y - h), (x + 2, y + 2)], QColor(col))
    track = QPainterPath(QPointF(20, 149))
    track.cubicTo(115, 100, 201, 166, 264, 109)
    track.cubicTo(305, 73, 242, 63, 252, 98)
    track.cubicTo(261, 124, 326, 90, 354, 74)
    p.setPen(QPen(QColor(230, 255, 255, 180), 1.5, Qt.DotLine, Qt.RoundCap))
    p.setBrush(Qt.NoBrush)
    p.drawPath(track)
    wing(p, 350, 54, 1.03)
    p.end()
    return pix


class Sky(QWidget):
    def __init__(self):
        super().__init__()
        self.image = landscape()
        self.setFixedHeight(195)

    def paintEvent(self, event):
        p = QPainter(self)
        path = QPainterPath()
        path.addRoundedRect(QRectF(self.rect()), 19, 19)
        p.setClipPath(path)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        p.drawPixmap(self.rect(), self.image)
        p.end()
