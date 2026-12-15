"""Click-through display border, corner composer, and local crop picker."""

import math

from PIL.ImageQt import ImageQt
from PySide6.QtCore import QPointF, QRect, Qt, QTimer
from PySide6.QtGui import QColor, QPainter, QPen, QPixmap, QRegion, QTextCursor
from PySide6.QtWidgets import (
    QColorDialog,
    QComboBox,
    QLineEdit,
    QSlider,
    QTextEdit,
    QWidget,
)

from .art import INK, icon
from .voice import DIRECT, OPENAI, TEXT, WINDOWS, WISPR
from .widgets import Sheet, box, button, frame, label
from .wispr import API, FLOW

GREEN = "#50f5a6"
SHORTCUTS = {
    "Shift + Caps Lock": (4, 20),
    "Ctrl + Alt + K": (3, 75),
    "Ctrl + Shift + Space": (6, 32),
    "Alt + Space": (1, 32),
    "Off": None,
}


class Border(QWidget):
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

    def apply(self, screen, settings):
        self.kind = settings.value("style", "Glow")
        self.tint = QColor(settings.value("color", GREEN))
        self.tint.setAlphaF(settings.value("opacity", 90, type=int) / 100)
        if self.kind == "Off":
            self.hide()
            return
        self.setGeometry(screen.geometry())
        self.setMask(QRegion(self.rect()) - QRegion(self.rect().adjusted(18, 18, -18, -18)))
        self.show()
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        if self.kind == "Glow":
            for i in range(14, 1, -1):
                shade = QColor(self.tint)
                shade.setAlphaF(self.tint.alphaF() * 0.22 * (1 - i / 15) ** 2)
                p.setPen(QPen(shade, 2))
                p.drawRoundedRect(self.rect().adjusted(i, i, -i, -i), 9, 9)
        p.setPen(QPen(self.tint, 2 if self.kind == "Fine" else 4, Qt.SolidLine, Qt.RoundCap))
        if self.kind == "Corners":
            for x, y, s, t in [
                (2, 2, 1, 1),
                (self.width() - 3, 2, -1, 1),
                (2, self.height() - 3, 1, -1),
                (self.width() - 3, self.height() - 3, -1, -1),
            ]:
                p.drawLine(x, y, x + 65 * s, y)
                p.drawLine(x, y, x, y + 65 * t)
        else:
            p.drawRoundedRect(self.rect().adjusted(2, 2, -2, -2), 10, 10)
        p.end()


class Wave(QWidget):
    def __init__(self):
        super().__init__()
        self.setFixedSize(28, 26)
        self.phase = 0
        self.tint = QColor(GREEN)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.animate)

    def animate(self):
        self.phase += 0.32
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(QPen(self.tint, 2.6, Qt.SolidLine, Qt.RoundCap))
        for i, h in enumerate([3, 6, 9, 5, 2]):
            a = h * (0.68 + 0.32 * math.sin(self.phase + i * 1.2)) if self.timer.isActive() else h
            p.drawLine(QPointF(4 + i * 5, 13 - a), QPointF(4 + i * 5, 13 + a))
        p.end()


class Pill(QWidget):
    def __init__(self, owner):
        super().__init__(None, Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
        self.owner = owner
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setWindowTitle("Windfall • Session")
        self.shell = frame("pillShell")
        self.active_screen = owner.screen()
        box(self).addWidget(self.shell)
        main = box(self.shell, True, 9, 5)
        top = box(None, False, 0, 3)
        self.wave = Wave()
        top.addWidget(self.wave)
        self.state = label("Ready")
        top.addWidget(self.state, 1)
        self.expand = button("", self.fold, "down", "tool", "Expand or collapse")
        self.bar_controls = [
            self.expand,
            button("", owner.to_launcher, "window", "tool", "Open Windfall and change window or mode"),
            button("", owner.dismiss, "close", "tool", "End session"),
        ]
        for control in self.bar_controls:
            top.addWidget(control)
        self.takeover = label("Esc ×2", "micro")
        self.takeover.hide()
        top.addWidget(self.takeover)
        main.addLayout(top)
        self.panel = QWidget()
        main.addWidget(self.panel)
        layout = box(self.panel, True, 2, 7)
        self.scope = label("", "micro")
        layout.addWidget(self.scope)
        self.chat = QTextEdit()
        self.chat.setReadOnly(True)
        self.chat.setObjectName("reply")
        self.chat.setFixedHeight(128)
        self.chat.hide()
        layout.addWidget(self.chat)
        self.entry = QLineEdit()
        self.entry.setAccessibleName("Windfall voice input")
        self.entry.setMaxLength(4000)
        self.entry.setPlaceholderText("Ask or give a task…")
        self.entry.returnPressed.connect(self.send)
        self.entry.textEdited.connect(owner.dictation_edit)
        bottom = box(None, False, 0, 4)
        bottom.addWidget(self.entry, 1)
        self.mic = button("", owner.pill_voice, "mic", "tool", "Voice input")
        bottom.addWidget(self.mic)
        self.go = button("", self.send, "send", "primary", "Send", INK)
        bottom.addWidget(self.go)
        layout.addLayout(bottom)
        self.busy = False
        self.entries = []
        self.last_key = None
        self.previous = ""

    def passive_controls(self, active):
        for control in self.bar_controls:
            control.setVisible(not active)
        self.takeover.setVisible(active)

    def fold(self):
        self.panel.setVisible(self.panel.isHidden())
        self.position()
        self.status(self.state.toolTip(), self.busy)

    def position(self):
        corner = self.owner.settings.value("corner", "Top right")
        area = self.active_screen.availableGeometry()
        folded = self.panel.isHidden()
        self.setFixedSize(
            (384 if self.owner.driving else 265) if folded else 398,
            54 if folded else 139 + (135 if not self.chat.isHidden() else 0),
        )
        self.move(
            area.right() - self.width() - 22 if "right" in corner else area.left() + 22,
            area.top() + 22 if "Top" in corner else area.bottom() - self.height() - 22,
        )

    def present(self, screen, passive=False):
        self.setAttribute(Qt.WA_ShowWithoutActivating, passive)
        self.passive_controls(passive)
        self.active_screen = screen
        color = self.owner.settings.value("color", GREEN)
        self.shell.setStyleSheet(
            f"QFrame#pillShell{{background:#0c1422;border:1px solid {color};border-radius:24px;}}"
        )
        self.wave.tint = QColor(color)
        self.wave.update()
        self.state.setStyleSheet(f"color:{color};font-weight:600")
        self.panel.show()
        self.position()
        self.show()
        self.raise_()
        if not passive:
            self.activateWindow()
            self.entry.setFocus()

    def status(self, text, busy=False):
        self.busy = busy
        self.state.setText(
            self.state.fontMetrics().elidedText(
                text,
                Qt.ElideRight,
                218 if not self.panel.isHidden() else (257 if self.owner.driving else 101),
            )
        )
        self.state.setToolTip(text)
        if self.owner.driving:
            self.takeover.setText("Mic on  ·  Esc ×2" if self.owner.steering else "Esc ×2")
        self.entry.setEnabled(not busy)
        self.mic.setEnabled(
            not busy or self.owner.ahead is not None or self.owner.pending_voice is not None
        )
        self.go.setIcon(icon("stop" if busy else "send", INK))
        self.go.setToolTip("Stop" if busy else "Send")
        self.go.setAccessibleName("Stop" if busy else "Send")
        engine = self.owner.settings.value("voice", WINDOWS)
        self.mic.setVisible(engine != TEXT)
        self.mic.setToolTip(
            "Pause voice" if self.owner.listening or self.owner.auto_mic else "Resume voice"
        )
        if busy:
            self.wave.timer.start(60)
        else:
            self.wave.timer.stop()
            self.wave.update()
        target = self.owner.target
        name = (
            target.title
            if target
            else ("Desktop • Auto" if self.owner.desktop_mode() else "No window selected")
        )
        if self.owner.region:
            name = "Crop • " + name
        context = f"{self.owner.mode}  /  {self.owner.model_label()}  /  {name}"
        self.scope.setText(self.scope.fontMetrics().elidedText(context, Qt.ElideRight, 362))
        self.scope.setToolTip(context)

    def send(self):
        if self.busy:
            self.owner.dismiss()
        elif self.entry.text().strip():
            self.owner.fill(self.entry.text())
            self.owner.run()

    def add(self, who, text):
        self.entries = (self.entries + [(who, text)])[-16:]
        self.chat.setPlainText("\n\n".join(f"{speaker}   {value}" for speaker, value in self.entries))
        self.chat.moveCursor(QTextCursor.End)
        self.chat.show()
        self.panel.show()
        self.position()

    def replace_voice(self, text):
        if self.entries and self.entries[-1][0] == "You":
            self.entries.pop()
            self.add("You", text)

    def reset(self):
        self.entries.clear()
        self.last_key = None
        self.previous = ""
        self.chat.clear()
        self.entry.clear()
        self.chat.hide()
        self.wave.timer.stop()
        self.hide()

    def keyPressEvent(self, e):
        if e.key() == Qt.Key_Escape:
            self.owner.dismiss()
        else:
            super().keyPressEvent(e)


class Crop(QWidget):
    def __init__(self, image):
        super().__init__()
        self.pix = QPixmap.fromImage(ImageQt(image)).scaled(
            390, 280, Qt.KeepAspectRatio, Qt.SmoothTransformation
        )
        self.setFixedSize(self.pix.size())
        self.source = image.size
        self.setCursor(Qt.CrossCursor)
        self.start = None
        self.selection = QRect()

    def mousePressEvent(self, e):
        self.start = e.position().toPoint()
        self.selection = QRect()
        self.update()

    def mouseMoveEvent(self, e):
        if self.start is not None:
            self.selection = QRect(self.start, e.position().toPoint()).normalized().intersected(self.rect())
            self.update()

    def mouseReleaseEvent(self, e):
        self.mouseMoveEvent(e)
        self.start = None

    def region(self):
        r = self.selection
        if min(r.width(), r.height()) < 12:
            return None
        x = self.source[0] / self.width()
        y = self.source[1] / self.height()
        return self.source, (
            round(r.left() * x),
            round(r.top() * y),
            round((r.right() + 1) * x),
            round((r.bottom() + 1) * y),
        )

    def paintEvent(self, e):
        p = QPainter(self)
        p.drawPixmap(0, 0, self.pix)
        if self.selection.isValid():
            p.setClipRegion(QRegion(self.rect()) - QRegion(self.selection))
            p.fillRect(self.rect(), QColor(6, 15, 31, 165))
            p.setClipping(False)
            p.setPen(QPen(QColor(GREEN), 2))
            p.drawRect(self.selection)
        p.end()


def preferences(w):
    d = Sheet(w, "Session settings")
    s = w.settings
    fields = {}
    d.setStyleSheet(
        "QComboBox {background:#203048; padding:6px; border:1px solid #3e5169; border-radius:7px;} QComboBox QAbstractItemView {background:#152338; selection-background-color:#31536a;}"
    )

    def choice(title, key, items):
        line = box(None)
        line.addWidget(label(title, "secondary"))
        line.addStretch()
        field = QComboBox()
        field.addItems(list(items))
        field.setCurrentText(s.value(key, list(items)[0]))
        fields[key] = field
        line.addWidget(field)
        d.body.addLayout(line)

    choice("Activate", "shortcut", SHORTCUTS)
    choice("Voice input", "voice", [WINDOWS, DIRECT, FLOW, API, WISPR, OPENAI, TEXT])
    choice("After speaking", "delivery", ["Auto-send", "Review first"])
    choice("Model speed", "speed", ["Standard", "Fast · uses more of your plan"])
    note = d.info("")

    def describe(text):
        fields["delivery"].setEnabled(text not in (DIRECT, TEXT, WISPR))
        if text == DIRECT:
            fields["delivery"].setCurrentText("Auto-send")
        note.setText(
            {
                DIRECT: "Sends speech directly to your audio-capable Codex model after pauses. Uses plan limits. Auto-send only.",
                WINDOWS: "Listens on device. Auto-send resumes after each response. Say “stop listening” to end.",
                FLOW: "Uses your Wispr Flow app (its Ctrl + Win + Space hands-free shortcut). Just talk and pause; no keys needed. Esc cancels.",
                API: "Native streaming requires WISPR_API_KEY and separate Wispr developer billing.",
                WISPR: "Manual mode. Use your own shortcut in Flow, then Enter to submit.",
                OPENAI: "Sends recorded speech to OpenAI. Requires OPENAI_API_KEY and separate API billing.",
                TEXT: "Opens the pill with the microphone off.",
            }[text]
        )

    fields["voice"].currentTextChanged.connect(describe)
    describe(fields["voice"].currentText())
    choice("Pill position", "corner", ["Top right", "Top left", "Bottom right", "Bottom left"])
    choice("Border", "style", ["Glow", "Fine", "Corners", "Off"])
    color = s.value("color", GREEN)
    swatches = box(None)
    swatches.addWidget(label("Accent", "secondary"))
    swatches.addStretch()

    def select(value):
        nonlocal color
        color = value
        custom.setText(value.upper())
        custom.setStyleSheet("color:" + value)

    def pick():
        value = QColorDialog.getColor(QColor(color), d)
        if value.isValid():
            select(value.name())

    for tint in (GREEN, "#42d9ff", "#b19aff", "#ff99bc", "#ffc266"):
        b = button("", lambda t=tint: select(t), tip=tint)
        b.setFixedSize(23, 23)
        b.setStyleSheet(f"background:{tint};border-radius:11px;")
        swatches.addWidget(b)
    custom = button(color, pick)
    select(color)
    swatches.addWidget(custom)
    d.body.addLayout(swatches)
    row = box(None)
    row.addWidget(label("Opacity", "secondary"))
    slider = QSlider(Qt.Horizontal)
    slider.setRange(10, 100)
    slider.setValue(s.value("opacity", 90, type=int))
    row.addWidget(slider, 1)
    percent = label(str(slider.value()) + "%")
    row.addWidget(percent)
    slider.valueChanged.connect(lambda n: percent.setText(f"{n}%"))
    d.body.addLayout(row)

    def save():
        if fields["voice"].currentText() == DIRECT and not w.supports_audio():
            note.setText("Select a Codex model with voice support in Models and accounts first.")
            return
        if not w.register(fields["shortcut"].currentText()):
            note.setText("That shortcut is already taken. Choose another combination.")
            return
        for key, field in fields.items():
            s.setValue(key, field.currentText())
        s.setValue("color", color)
        s.setValue("opacity", slider.value())
        w.show_client()
        d.accept()

    d.body.addWidget(button("Save settings", save, "", "primary"))
    d.body.addWidget(button("Models and accounts", lambda: (d.reject(), w.connections()), "cpu"))
    d.exec()
