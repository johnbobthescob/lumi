from PIL.ImageQt import ImageQt
from PySide6.QtCore import QPoint, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from .art import MINT, icon

STYLE = """
QWidget {font:14px 'Segoe UI'; color:#eef4ff;}
QFrame#shell,QDialog {background:#0d1320;border:1px solid #344156; border-radius:20px;}
QLabel {background:transparent;border:0;}
QLabel#brand {font:bold 21px 'Segoe UI';letter-spacing:-0.6px;}
QLabel#headline {font:bold 19px 'Segoe UI';}
QLabel#secondary {font:13px 'Segoe UI';color:#a3b2ca;}
QLabel#micro {font:12px 'Segoe UI';color:#9dacbf;}
QLabel#accent {font:600 13px 'Segoe UI';color:#79f2d1;}
QFrame#card {background:#151f30;border:1px solid #2b3b50;border-radius:15px;}
QFrame#compose {background:#182437;border:1px solid #3b5069;border-radius:16px;}
QFrame#compose:focus-within {border-color:#79f2d1;}
QFrame#segment {background:#080e19;border:1px solid #233046;border-radius:13px;}
QPushButton {border:none;background:transparent; color:#bfccdf; padding:6px 8px; border-radius:9px;font-weight:600;}
QPushButton:hover {background:#233349;color:white;}
QPushButton:pressed {background:#35475d;}
QPushButton:disabled {color:#657894;}
QPushButton:checked {background:#24394a; color:#90f9d7;}
QPushButton#tool {padding:0;border-radius:10px;}
QPushButton#glass {background:rgba(11,22,36,120);padding:0;border-radius:10px;}
QPushButton#glass:hover {background:#304b5f;}
QPushButton#primary {background:#79f2d1;color:#09241d;border-radius:11px;font-weight:bold;}
QPushButton#primary:hover {background:#acffe6;}
QPushButton#primary:pressed {background:#46d4ae;}
QPushButton#danger {background:#552a38;color:#ffb7c2;border:1px solid #804557;}
QPushButton#link {color:#88ecd5;padding:4px 6px;font-size:13px;}
QPushButton#pill {background:#1a2638;padding:6px 10px;border-radius:9px;font-size:13px;}
QPushButton#pill:hover {background:#2b4057;}
QPushButton#row {text-align:left;padding:10px;background:#182437;}
QPushButton#row:hover {background:#26374e;}
QPushButton#window {text-align:left;padding:3px 2px;}
QTextEdit {background:transparent;border:0;selection-background-color:#286058;font:17px 'Segoe UI';}
QTextEdit#reply {font-size:15px;}
QLineEdit {padding:9px;border:1px solid #32425c;border-radius:9px;background:#152031;}
QScrollArea,QScrollArea>QWidget>QWidget {border:0;background:transparent;}
QScrollBar:vertical {background:transparent;width:6px;}
QScrollBar::handle:vertical {background:#415577;border-radius:3px;min-height:24px;}
QScrollBar::add-line:vertical,QScrollBar::sub-line:vertical {height:0;}
QMenu {background:#151f30;border:1px solid #3e5069;padding:6px;}
QMenu::item {padding:9px 23px 9px 14px;}
QMenu::item:selected {background:#2a3e52;border-radius:5px;}
QToolTip {background:#19283c;color:white;border:1px solid #354a61;padding:5px;}
"""


def box(parent, vertical=False, margin=0, gap=8):
    b = (QVBoxLayout if vertical else QHBoxLayout)(parent)
    b.setContentsMargins(margin, margin, margin, margin)
    b.setSpacing(gap)
    return b


def frame(name="card"):
    f = QFrame()
    f.setObjectName(name)
    return f


def label(text, name=""):
    l = QLabel(text)
    l.setTextFormat(Qt.PlainText)
    l.setObjectName(name)
    return l


def button(text, fn=None, symbol="", name="", tip="", color="#bbcadf", size=18):
    b = QPushButton(text)
    b.setObjectName(name)
    b.setCursor(Qt.PointingHandCursor)
    b.setFocusPolicy(Qt.NoFocus)
    b.setAutoDefault(False)
    if symbol:
        b.setIcon(icon(symbol, color))
        b.setIconSize(QSize(size, size))
    if tip:
        b.setToolTip(tip)
        b.setAccessibleName(tip)
    if not text:
        b.setFixedSize(32, 32)
    if fn:
        b.clicked.connect(lambda: fn())
    return b


def elide(widget, text, width):
    return widget.fontMetrics().elidedText(text.replace("\n", " "), Qt.ElideRight, width).replace("&", "&&")


class Compose(QTextEdit):
    submit = Signal()

    def sizeHint(self):
        return QSize(240, 68)

    def keyPressEvent(self, e):
        if e.key() in (Qt.Key_Enter, Qt.Key_Return) and not e.modifiers() & Qt.ShiftModifier:
            self.submit.emit()
        else:
            super().keyPressEvent(e)


class Sheet(QDialog):
    def __init__(self, parent, title):
        super().__init__(parent, Qt.Dialog | Qt.FramelessWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setFixedWidth(435)
        outer = box(self, True)
        shell = frame("shell")
        outer.addWidget(shell)
        self.body = box(shell, True, 20, 12)
        header = box(None)
        header.addWidget(label(title, "headline"))
        header.addStretch()
        header.addWidget(button("", self.reject, "close", "tool", "Close"))
        self.body.addLayout(header)

    def info(self, text):
        l = label(text, "secondary")
        l.setWordWrap(True)
        self.body.addWidget(l)
        return l

    def rows(self, count):
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setFixedHeight(max(58, min(330, 52 * count)))
        inner = QWidget()
        scroll.setWidget(inner)
        self.body.addWidget(scroll)
        layout = box(inner, True)
        layout.setAlignment(Qt.AlignTop)
        return layout

    def showEvent(self, e):
        parent = self.parent()
        screen = None
        if parent is not None and parent.isVisible():
            screen = parent.screen()
            target = parent.geometry().center() - self.rect().center()
        else:
            screen = QApplication.primaryScreen()
            target = screen.availableGeometry().center() - self.rect().center() if screen else QPoint(0, 0)
        if screen is None and QApplication.screens():
            screen = QApplication.screens()[0]
        if screen is not None:
            area = screen.availableGeometry()
            x = max(area.left(), min(target.x(), area.right() - self.width()))
            y = max(area.top(), min(target.y(), area.bottom() - self.height()))
            self.move(x, y)
        else:
            self.move(target)
        super().showEvent(e)


class Ring(QWidget):
    """A transparent mouse-pass-through overlay in physical desktop coordinates."""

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
        self.timeout = QTimer(self)
        self.timeout.setSingleShot(True)
        self.timeout.timeout.connect(self.hide)

    def point(self, pos):
        px, py = pos
        try:
            import win32api

            mon = win32api.MonitorFromPoint((int(px), int(py)), 2)
            phys = win32api.GetMonitorInfo(mon)["Monitor"]
        except Exception:  # noqa: BLE001 - fall back to Qt screen geometry matching
            phys = None
        for screen in QApplication.screens():
            geom = screen.geometry()
            dpr = screen.devicePixelRatio()
            if phys is not None:
                sw, sh = round(geom.width() * dpr), round(geom.height() * dpr)
                if (phys[2] - phys[0], phys[3] - phys[1]) == (sw, sh):
                    point = QPoint(
                        geom.x() + round((px - phys[0]) / dpr),
                        geom.y() + round((py - phys[1]) / dpr),
                    )
                    if geom.contains(point):
                        self.setGeometry(point.x() - 40, point.y() - 40, 80, 80)
                        self.show()
                        self.raise_()
                        self.timeout.start(6500)
                        return
            origin = geom.topLeft()
            point = origin + (QPoint(int(px), int(py)) - origin) / dpr
            if geom.contains(point):
                self.setGeometry(point.x() - 40, point.y() - 40, 80, 80)
                self.show()
                self.raise_()
                self.timeout.start(6500)
                break

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        mark(p, 40, 40, 21)
        p.end()


def mark(p, x, y, r):
    p.setBrush(QColor(49, 238, 188, 35))
    for col, w in [("#061b28", 6), (MINT, 3)]:
        p.setPen(QPen(QColor(col), w))
        p.drawEllipse(QPoint(x, y), r, r)
        p.drawPoint(x, y)


def preview(frame, point):
    pm = QPixmap.fromImage(ImageQt(frame.image)).scaled(
        840, 336, Qt.KeepAspectRatio, Qt.SmoothTransformation
    )
    if point:
        p = QPainter(pm)
        p.setRenderHint(QPainter.Antialiasing)
        mark(
            p,
            round(point[0] * pm.width() / frame.image.width),
            round(point[1] * pm.height() / frame.image.height),
            16,
        )
        p.end()
    pm.setDevicePixelRatio(2)
    return pm
