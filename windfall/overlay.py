"""Click-through display border, corner composer, and local crop picker."""

import math
from html import escape

from PIL.ImageQt import ImageQt
from PySide6.QtCore import (
    QEasingCurve,
    QPointF,
    QRect,
    QRectF,
    QSize,
    Qt,
    QTimer,
    QVariantAnimation,
)
from PySide6.QtGui import (
    QColor,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QRegion,
    QTextCursor,
)
from PySide6.QtWidgets import (
    QApplication,
    QColorDialog,
    QComboBox,
    QFrame,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QSlider,
    QTextEdit,
    QWidget,
)

from . import heartbeat, memory, notes, screens, talk
from .art import INK, badge, icon
from .config import TRUST_MODES, WORKSPACES
from .lanes import COLORS
from .listen import warm as warm_speech
from .talk import CHOICES as SPEAK_CHOICES
from .voice import DIRECT, LIVE, OPENAI, TEXT, WINDOWS, WISPR
from .widgets import Sheet, box, button, label
from .wispr import API, FLOW, PAUSE, apply_pause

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
        if screen not in QApplication.screens():
            screen = QApplication.primaryScreen()
        if screen is None:
            self.hide()
            return
        self.setGeometry(screen.geometry())
        self.setMask(QRegion(self.rect()) - QRegion(self.rect().adjusted(18, 18, -18, -18)))
        self.show()
        self.update()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if not self.rect().isEmpty():
            self.setMask(QRegion(self.rect()) - QRegion(self.rect().adjusted(18, 18, -18, -18)))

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
        self.setFixedSize(24, 20)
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
        active = self.timer.isActive()
        tint = QColor(self.tint)
        if not active:
            tint.setAlphaF(0.38)
        p.setPen(QPen(tint, 2.4, Qt.SolidLine, Qt.RoundCap))
        for i, h in enumerate([2.5, 5, 7.5, 4.5, 2]):
            a = h * (0.62 + 0.38 * math.sin(self.phase + i * 1.2)) if active else h * 0.7
            p.drawLine(QPointF(2 + i * 5, 10 - a), QPointF(2 + i * 5, 10 + a))
        p.end()


class Panel(QWidget):
    """The pill's history and text box. Hidden while the pill is a compact island."""

    def __init__(self, pill):
        super().__init__()
        self.pill = pill

    def setVisible(self, visible):
        super().setVisible(visible and not self.pill.compact)


ISLAND_MAX = 520  # widest island text, logical pixels; longer replies wrap and the island grows taller
ISLAND_CHARS = 320
HALO = 3  # transparent margin around the shell for its soft edge, logical pixels
FONT = "font-family:'Segoe UI Variable Text','Segoe UI';"


class Shell(QFrame):
    """The pill's body, painted by hand so its edges stay smooth at any scaling:
    dark glass with a hairline that takes the accent while listening and
    breathes while Windfall works."""

    def __init__(self, pill):
        super().__init__()
        self.pill = pill
        self.setObjectName("pillShell")
        self.setStyleSheet("QFrame#pillShell{background:transparent;border:none;}")
        self.tint = QColor(GREEN)
        self.phase = 0.0

    def radius(self):
        return min(self.height() / 2, 20 if self.pill.compact else 22)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        radius = self.radius()
        path = QPainterPath()
        path.addRoundedRect(r, radius, radius)
        fill = QLinearGradient(0, 0, 0, r.height())
        if self.pill.compact:
            fill.setColorAt(0, QColor("#15181f"))
            fill.setColorAt(1, QColor("#040506"))
        else:
            fill.setColorAt(0, QColor("#131c2b"))
            fill.setColorAt(1, QColor("#090e17"))
        p.fillPath(path, fill)
        # A faint inner rim catches the light like glass.
        p.setPen(QPen(QColor(255, 255, 255, 20), 1))
        p.drawRoundedRect(r.adjusted(1, 1, -1, -1), radius - 1, radius - 1)
        working = self.pill.busy
        listening = self.pill.wave.timer.isActive() and not working
        edge = QColor(self.tint)
        if working:
            edge.setAlphaF(0.35 + 0.5 * (0.5 + 0.5 * math.sin(self.phase)))
        elif listening:
            edge.setAlphaF(0.75)
        elif not self.pill.compact:
            edge.setAlphaF(0.45)
        else:
            edge = QColor(255, 255, 255, 46)
        p.setPen(QPen(edge, 1.3))
        p.drawPath(path)
        p.end()


class Pill(QWidget):
    def __init__(self, owner):
        super().__init__(None, Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
        self.owner = owner
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setWindowTitle("Windfall • Session")
        self.shell = Shell(self)
        self.active_screen = owner.screen()
        box(self, False, HALO).addWidget(self.shell)
        main = box(self.shell, True, 9, 5)
        top = box(None, False, 0, 7)
        self.mark = QLabel()
        self.mark.setFixedSize(20, 20)
        self.mark.setAccessibleName("Windfall")
        self.mark.setPixmap(badge(20, self.devicePixelRatioF()))
        top.addWidget(self.mark)
        self.wave = Wave()
        self.wave.timer.timeout.connect(self.breathe)
        self.lane_text = ""
        self.state = label("Ready")
        top.addWidget(self.state, 1)
        # The island: just the reply (or what it's doing), growing with the text.
        self.compact = True
        self.reply = ""
        self.passive = False
        self.island = QLabel("Ready")
        self.island.setWordWrap(True)
        self.island.setStyleSheet(f"color:#f4f6fa;font-size:13px;{FONT}background:transparent;")
        top.addWidget(self.island)
        top.addWidget(self.wave)
        self.top = top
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
        self.panel = Panel(self)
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
        self.entry.textChanged.connect(lambda _text: self.compact and self.show_text())
        bottom = box(None, False, 0, 4)
        bottom.addWidget(self.entry, 1)
        self.bottom = bottom
        self.mic = button("", owner.pill_voice, "mic", "tool", "Voice input")
        bottom.addWidget(self.mic)
        self.go = button("", self.send, "send", "primary", "Send", INK)
        bottom.addWidget(self.go)
        layout.addLayout(bottom)
        self.busy = False
        self.entries = []
        self.last_key = None
        self.previous = ""
        # Size changes glide and the pill fades in, instead of jumping.
        self.glider = QVariantAnimation(self)
        self.glider.setDuration(170)
        self.glider.setEasingCurve(QEasingCurve.OutCubic)
        self.glider.valueChanged.connect(self.place)
        self.fader = QVariantAnimation(self)
        self.fader.setDuration(160)
        self.fader.setStartValue(0.0)
        self.fader.setEndValue(1.0)
        self.fader.valueChanged.connect(self.setWindowOpacity)
        self.arrange()

    def breathe(self):
        self.shell.phase += 0.2
        self.shell.update()

    def place(self, rect):
        self.setFixedSize(rect.size())
        self.move(rect.topLeft())

    def glide(self, target, animate=True):
        self.glider.stop()
        if not animate or not self.isVisible() or self.geometry() == target:
            self.place(target)
            return
        self.glider.setStartValue(QRect(self.geometry()))
        self.glider.setEndValue(target)
        self.glider.start()

    def paintEvent(self, event):
        # A soft dark edge keeps the pill crisp over light pages.
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.shell.geometry())
        radius = self.shell.radius()
        for i, alpha in ((1, 64), (2, 30), (3, 11)):
            p.setPen(QPen(QColor(0, 0, 0, alpha), 1))
            p.drawRoundedRect(r.adjusted(0.5 - i, 0.5 - i, i - 0.5, i - 0.5), radius + i, radius + i)
        p.end()

    def passive_controls(self, active):
        self.passive = active
        for control in self.bar_controls:
            control.setVisible(not active and not self.compact)
        self.takeover.setVisible(active and not self.compact)

    def arrange(self):
        """Lay out as the compact island or the full pill."""
        compact = self.compact
        if compact:
            # Flow pastes into the focused box, so the box stays in the island, invisibly.
            self.top.addWidget(self.entry)
            self.entry.setFixedSize(1, 1)
            self.entry.setStyleSheet("background:transparent;border:none;color:transparent;")
        else:
            self.bottom.insertWidget(0, self.entry, 1)
            self.entry.setMinimumSize(0, 0)
            self.entry.setMaximumSize(16777215, 16777215)
            self.entry.setStyleSheet("")
        self.state.setVisible(not compact)
        self.island.setVisible(compact)
        self.passive_controls(self.passive)
        self.panel.setVisible(not compact)
        if self.lane_text:
            self.owner.lane_status()
        self.show_text()
        self.recolor()
        self.position(animate=False)

    def fold(self):
        """The expand button: back to the island."""
        self.compact = True
        self.arrange()

    def mousePressEvent(self, e):
        if self.passive:
            return
        if self.compact and e.button() == Qt.LeftButton and self.shell.geometry().contains(e.position().toPoint()):
            self.compact = False  # click the island to see everything
            self.arrange()
            self.activateWindow()
            self.entry.setFocus()
            return
        super().mousePressEvent(e)

    def show_text(self):
        """While it works, the island says what it's doing; otherwise it shows the last reply."""
        text = self.state.toolTip() or self.state.text()
        if self.reply and not self.busy:
            text = self.reply
        if self.compact and not self.busy and self.entry.text().strip():
            text = self.entry.text()  # what you're typing or dictating, since the box is hidden
        text = " ".join(text.split())
        if len(text) > ISLAND_CHARS:
            text = text[: ISLAND_CHARS - 1].rsplit(" ", 1)[0] + "…"
        self.island.setTextFormat(Qt.RichText if self.lane_text else Qt.PlainText)
        self.island.setText(self.lane_text or text)
        if self.compact and self.isVisible():
            self.position()

    def _screen(self):
        screens = QApplication.screens()
        if self.active_screen is not None and self.active_screen in screens:
            return self.active_screen
        return QApplication.primaryScreen() or (screens[0] if screens else None)

    def position(self, animate=True):
        corner = self.owner.settings.value("corner", "Top middle")
        primary = QApplication.primaryScreen() or self._screen()
        if primary is None:
            return
        if self.compact:
            # Under the webcam: the island lives on your main screen.
            area = primary.availableGeometry()
            self.island.ensurePolished()  # measure with the stylesheet's font
            metrics = self.island.fontMetrics()
            box_ = metrics.boundingRect(QRect(0, 0, ISLAND_MAX, 2000), Qt.TextWordWrap, self.island.text())
            width = min(ISLAND_MAX, box_.width() + 4)
            height = max(18, box_.height())
            if self.lane_text:
                width = min(ISLAND_MAX, metrics.horizontalAdvance(self.state.toolTip()) + 12)
                height = max(18, metrics.height() + 2)
            self.island.setFixedSize(width, height)
            # margins, badge, wave, the hidden 1 px dictation box and the gaps between them
            extra = 18 + self.mark.width() + self.wave.width() + 1 + 3 * self.top.spacing() + 4
            shell = QSize(max(112, width + extra), max(40, height + 20))
        else:
            target_screen = primary if "middle" in corner else (self._screen() or primary)
            area = target_screen.availableGeometry()
            folded = self.panel.isHidden()
            shell = QSize(
                (410 if self.owner.driving else 291) if folded else 424,
                54 if folded else 139 + (135 if not self.chat.isHidden() else 0),
            )
        if self.compact or "middle" in corner:
            x = area.center().x() - shell.width() // 2
        else:
            x = area.right() - shell.width() - 22 if "right" in corner else area.left() + 22
        gap = 6 if self.compact else 22
        top = self.compact or "Top" in corner
        y = area.top() + gap if top else area.bottom() - shell.height() - gap
        self.glide(QRect(x - HALO, y - HALO, shell.width() + 2 * HALO, shell.height() + 2 * HALO), animate)

    def recolor(self):
        color = self.owner.settings.value("color", GREEN)
        self.shell.tint = QColor(color)
        self.shell.update()
        self.wave.tint = QColor(color)
        self.wave.update()
        self.state.setStyleSheet(f"color:{color};font-weight:600;{FONT}")

    def present(self, screen, passive=False):
        fresh = not self.isVisible()
        self.setAttribute(Qt.WA_ShowWithoutActivating, passive)
        self.passive_controls(passive)
        self.active_screen = screen if screen in QApplication.screens() else self._screen()
        dpr = self.active_screen.devicePixelRatio() if self.active_screen else 1.0
        self.mark.setPixmap(badge(20, dpr))
        self.recolor()
        self.panel.show()
        self.position(animate=False)
        if fresh:
            self.setWindowOpacity(0.0)
        self.show()
        if fresh:
            self.fader.start()
        self.raise_()
        if not passive:
            self.activateWindow()
            self.entry.setFocus()

    def lane_status(self, active):
        # Elide the two halves independently so a long URL can't hide its neighbour.
        metrics = (self.island if self.compact else self.state).fontMetrics()
        width = (ISLAND_MAX if self.compact else 214) // len(active) - 14
        plain, rich = [], []
        for name, color in COLORS.items():
            if name in active:
                value = " ".join(active[name].status.split())
                text = metrics.elidedText(f"{name} · {value}", Qt.ElideRight, width)
                plain.append("● " + text)
                rich.append(f'<span style="color:{color}">●</span> {escape(text)}')
        self.status("  |  ".join(plain), True, " &nbsp;|&nbsp; ".join(rich))

    def status(self, text, busy=False, lanes=""):
        self.lane_text = lanes
        self.state.setTextFormat(Qt.RichText if lanes else Qt.PlainText)
        self.busy = busy
        self.state.setText(
            lanes or self.state.fontMetrics().elidedText(
                text,
                Qt.ElideRight,
                218 if not self.panel.isHidden() else (257 if self.owner.driving else 101),
            )
        )
        self.state.setToolTip(text)
        self.show_text()
        if self.owner.driving:
            self.takeover.setText("Mic on  ·  Esc ×2" if self.owner.steering else "Esc ×2")
        self.entry.setEnabled(not busy or bool(getattr(self.owner, "flow_turn", None)))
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
        self.shell.update()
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
        # You said something new: the island stops showing the old reply.
        self.reply = "" if who == "You" else text
        self.show_text()
        self.entries = (self.entries + [(who, text)])[-16:]
        accent = self.owner.settings.value("color", GREEN)
        self.chat.setHtml(
            "".join(
                f"<p style='margin:0 0 9px 0'><span style='font-size:11px;font-weight:600;color:"
                f"{accent if speaker == 'Windfall' else '#8495ad'}'>{escape(speaker)}</span><br>{escape(value)}</p>"
                for speaker, value in self.entries
            )
        )
        self.chat.moveCursor(QTextCursor.End)
        self.chat.show()
        self.panel.show()
        self.position()

    def replace_voice(self, text):
        if self.entries and self.entries[-1][0] == "You":
            self.entries.pop()
            self.add("You", text)

    def reset(self):
        self.lane_text = ""
        self.reply = ""
        self.busy = False
        self.passive = False
        self.compact = True
        self.entries.clear()
        self.last_key = None
        self.previous = ""
        self.chat.clear()
        self.entry.clear()
        self.entry.setEnabled(True)
        self.chat.hide()
        self.arrange()
        self.wave.timer.stop()
        self.glider.stop()
        self.fader.stop()
        self.hide()
        self.setWindowOpacity(1.0)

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
    d.body.setSpacing(8)  # many rows: keep the sheet within a 720 px tall screen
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
        field.setCurrentText(s.value(key, next(iter(items))))
        fields[key] = field
        line.addWidget(field)
        d.body.addLayout(line)

    choice("Activate", "shortcut", SHORTCUTS)
    choice("Voice input", "voice", [LIVE, FLOW, WINDOWS, DIRECT, API, WISPR, OPENAI, TEXT])
    choice("After speaking", "delivery", ["Auto-send", "Review first"])
    choice("Pause before sending", "pause", ["Normal · 0.6 s", "Quick · 0.4 s", "Relaxed · 0.9 s"])
    choice("Model speed", "speed", ["Auto", "Standard", "Fast"])
    fields["speed"].setToolTip("Auto uses Codex's Fast tier when it costs no extra plan usage (e.g. Terra). Fast always uses it.")
    note = d.info("")

    def describe(text):
        fields["delivery"].setEnabled(text not in (DIRECT, TEXT, WISPR))
        fields["pause"].setEnabled(text in (LIVE, FLOW, DIRECT))
        if text == DIRECT:
            fields["delivery"].setCurrentText("Auto-send")
        note.setText(
            {
                LIVE: "Recognizes speech on this PC as you talk, then a second on-device model (Parakeet) polishes the final words. One-time 210 MB download. Fastest; keep talking to adjust a task mid-way.",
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
    choice("Speak replies", "speak", SPEAK_CHOICES)
    fields["speak"].setToolTip("Windfall says its replies aloud, on this PC. The mic waits until it finishes.")
    choice("Work on", "screen", screens.CHOICES)
    choice("Work in", "workspace", WORKSPACES)
    fields["workspace"].setToolTip(
        "Its own browser: Lumi opens a separate Brave (its own profile, log it into what it may use) "
        "and works only there, without your mouse or keyboard. Whole screen: it uses your apps directly."
    )
    choice("Trust mode", "trust", TRUST_MODES)
    fields["trust"].setToolTip(
        "Standard: asks before sending, deleting or using terminals (safe default). "
        "Full: personal Jarvis mode — skips soft countdown prompts and unlocks terminals."
    )

    def place(text):
        fields["screen"].setToolTip(
            "Windfall sees, clicks and opens apps on this screen. "
            + ("Any second display works, including a pen display. " if text == screens.OTHER else "")
            + screens.describe(text)
        )

    fields["screen"].currentTextChanged.connect(place)
    place(fields["screen"].currentText())
    choice("Pill position", "corner", ["Top middle", "Top right", "Top left", "Bottom right", "Bottom left"])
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
        apply_pause(s.value("pause"))
        if s.value("voice") == LIVE:
            warm_speech(PAUSE[0])
        if s.value("speak") in talk.VOICES:
            talk.prepare()
            talk.warm()
        else:
            talk.hush()
        w.show_client()
        d.accept()

    d.body.addWidget(button("Save settings", save, "", "primary"))
    personal = box(None)
    personal.addWidget(button("Your notes", lambda: edit_notes(d), "", tip="Rules Windfall follows, everywhere or in one app"), 1)
    personal.addWidget(button("Memory and check-ins", lambda: edit_memory(d, s), "", tip="What Windfall knows about you, and when it speaks up on its own"), 1)
    d.body.addLayout(personal)
    if hasattr(w, "open_view"):
        extra = box(None)
        extra.addWidget(button("What it knows", lambda: (d.reject(), w.open_view("knowledge")), "", tip="The knowledge folder Windfall builds from your days"), 1)
        extra.addWidget(button("Routines", lambda: (d.reject(), w.open_routines()), "", tip="Markdown routines Windfall runs on a schedule"), 1)
        extra.addWidget(button("Test & repair", lambda: (d.reject(), w.show_doctor()), "", tip="Check every part of Windfall and fix what it can"), 1)
        d.body.addLayout(extra)
    d.body.addWidget(button("Models and accounts", lambda: (d.reject(), w.connections()), "cpu"))
    d.exec()


def edit_notes(parent):
    """A plain editor for notes.txt: "App: note" per line, "Everywhere:" for all apps."""
    d = Sheet(parent, "Your notes")
    d.info("Windfall follows these. One per line: an app, a colon, the note. "
           "“Everywhere:” applies in every app. You can also just say “remember that in Discord I never use emojis”.")
    editor = QPlainTextEdit()
    editor.setPlainText(notes.read() or notes.HEADER + "Everywhere: \n")
    editor.setMinimumSize(460, 240)
    editor.setStyleSheet("background:#152338; border:1px solid #3e5169; border-radius:7px; padding:6px;")
    d.body.addWidget(editor)
    status = d.info("")

    def save():
        try:
            notes.write(editor.toPlainText())
        except OSError as exc:
            status.setText(f"Couldn't save: {exc}")
            return
        d.accept()

    d.body.addWidget(button("Save notes", save, "", "primary"))
    d.exec()


def edit_memory(parent, settings):
    """memory/me.md, what Windfall has learned about the user, and how often it checks in."""
    d = Sheet(parent, "Memory and check-ins")
    d.setStyleSheet(
        "QComboBox {background:#203048; padding:6px; border:1px solid #3e5169; border-radius:7px;} QComboBox QAbstractItemView {background:#152338; selection-background-color:#31536a;}"
    )
    line = box(None)
    line.addWidget(label("Check-ins", "secondary"))
    line.addStretch()
    often = QComboBox()
    often.addItems(list(heartbeat.CHOICES))
    often.setCurrentText(settings.value("checkins", heartbeat.SCHEDULED))
    often.setToolTip(
        "How often Windfall glances at which app you're in and speaks up if something's worth a word. "
        "It stays quiet when you're away, fullscreen, presenting or in a meeting. Scheduled check-ins always run."
    )
    line.addWidget(often)
    d.body.addLayout(line)
    d.info("What Windfall knows about you. It reads this at the start of every chat and, while idle, "
           "adds what it learns from each day's requests. Edit or delete anything.")
    editor = QPlainTextEdit()
    editor.setPlainText(memory.read_me() or memory.HEADER)
    editor.setMinimumSize(460, 240)
    editor.setStyleSheet("background:#152338; border:1px solid #3e5169; border-radius:7px; padding:6px;")
    d.body.addWidget(editor)
    status = d.info(f"Daily notes are kept for {memory.KEEP_DAYS} days.")
    status.setToolTip(str(memory.folder()))

    def save():
        try:
            memory.write_me(editor.toPlainText())
        except OSError as exc:
            status.setText(f"Couldn't save: {exc}")
            return
        settings.setValue("checkins", often.currentText())
        d.accept()

    def forget():
        try:
            memory.forget()
        except OSError as exc:
            status.setText(f"Couldn't clear it: {exc}")
            return
        d.accept()

    d.body.addWidget(button("Save", save, "", "primary"))
    more = box(None)
    more.addWidget(button("What to keep an eye on", lambda: edit_watch(d), "", tip="What check-ins watch for, and scheduled ones"), 1)
    more.addWidget(button("Forget everything", forget, "", tip="Clears the profile, daily notes and past check-ins"), 1)
    d.body.addLayout(more)
    d.exec()


def edit_watch(parent):
    """A plain editor for memory/watch.md, what check-ins look out for."""
    d = Sheet(parent, "What to keep an eye on")
    d.info("Windfall checks in now and then and stays quiet unless one of these is worth a word. "
           "Add a time for a scheduled check-in: “08:30 every day: …” or “2026-12-24 09:00: …”. "
           "You can also just say “remind me at 5 to stretch”.")
    editor = QPlainTextEdit()
    editor.setPlainText(heartbeat.read_watch())
    editor.setMinimumSize(460, 240)
    editor.setStyleSheet("background:#152338; border:1px solid #3e5169; border-radius:7px; padding:6px;")
    d.body.addWidget(editor)
    status = d.info("")

    def save():
        try:
            heartbeat.write_watch(editor.toPlainText())
        except OSError as exc:
            status.setText(f"Couldn't save: {exc}")
            return
        d.accept()

    d.body.addWidget(button("Save", save, "", "primary"))
    d.exec()
