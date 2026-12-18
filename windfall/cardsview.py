"""Tray window. All persistence runs in order on a single worker."""

import datetime as dt
from concurrent.futures import ThreadPoolExecutor
from functools import partial

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import QLineEdit, QScrollArea, QTextEdit, QWidget

from . import cards, tasks
from .log import log
from .widgets import STYLE, box, button, frame, label


class CardsView(QWidget):
    start_card = Signal(str, str)
    start_task = Signal(str, str, str)  # empty lane means either
    _loaded = Signal(int, object, object)
    _error = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent, Qt.Window)
        self.setWindowTitle("Windfall · Ready cards")
        self.resize(540, 680)
        self.setMinimumWidth(410)
        self.setObjectName("ready")
        self.setStyleSheet(STYLE + "QWidget#ready {background:#0d1320;}")
        self._worker = ThreadPoolExecutor(1, thread_name_prefix="ready")
        self.destroyed.connect(partial(self._worker.shutdown, wait=False))
        self._pending = {}
        self._save_timer = QTimer(self)
        self._save_timer.setSingleShot(True)
        self._save_timer.timeout.connect(self._flush)
        self._generation = 0
        self._loaded.connect(self._render)
        layout = box(self, True, 18, 12)
        header = box(None)
        header.addWidget(label("Ready cards", "brand"))
        header.addStretch()
        header.addWidget(button("Refresh", self.refresh, name="pill"))
        layout.addLayout(header)
        layout.addWidget(label("Only Start sends work to a lane.", "secondary"))
        compose = box(None)
        self.entry = QLineEdit()
        self.entry.setMaxLength(4000)
        self.entry.setPlaceholderText("Orange, later: review the build")
        self.entry.returnPressed.connect(self._add)
        compose.addWidget(self.entry)
        compose.addWidget(button("Add task", self._add, name="primary"))
        layout.addLayout(compose)
        self.message = label("", "secondary")
        self.message.setWordWrap(True)
        self._error.connect(self.message.setText)
        layout.addWidget(self.message)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        layout.addWidget(self.scroll)

    def _flush(self):
        self._save_timer.stop()
        for key, body in self._pending.items():
            self._submit(cards.edit, key, body, reload=False)
        self._pending.clear()

    def hideEvent(self, event):
        self._flush()
        super().hideEvent(event)

    def showEvent(self, event):
        super().showEvent(event)
        self.refresh()

    def _submit(self, fn, *args, reload=True):
        if reload:
            self._flush()
        self._generation += 1
        generation = self._generation

        def work():
            try:
                if fn:
                    fn(*args)
                if reload:
                    self._loaded.emit(generation, cards.active(), tasks.list())
            except Exception as exc:  # noqa: BLE001 - report worker failures to the panel
                log.warning("Ready panel: %s", type(exc).__name__)
                self._error.emit("Couldn't update the list. Check the text and local files, then refresh.")

        self._worker.submit(work)

    def refresh(self):
        self._submit(None)

    def _add(self):
        text = self.entry.text().strip()
        if text:
            self._submit(tasks.add, *(tasks.parse(text) or (text,)))
            self.entry.clear()

    def _render(self, generation, ready, queue):
        if generation != self._generation:
            return
        self.message.clear()
        inner = QWidget()
        layout = box(inner, True, gap=12)
        layout.setAlignment(Qt.AlignTop)
        for card in ready:
            layout.addWidget(self._card(card))
        if not ready:
            layout.addWidget(label("No suggestions right now.", "secondary"))
        layout.addWidget(label(f"Task queue  ·  {len(queue)}", "headline"))
        for task in queue:
            layout.addWidget(self._task(task))
        self.scroll.setWidget(inner)

    @staticmethod
    def _line(layout, text, style="secondary"):
        line = label(text, style)
        line.setWordWrap(True)
        line.setTextInteractionFlags(Qt.TextSelectableByMouse)
        layout.addWidget(line)

    def _card(self, card):
        key = card["id"]
        panel = frame()
        layout = box(panel, True, 14)
        kind = card["kind"].title()
        if card["state"] == "failed":
            kind += " · Last attempt failed"
        self._line(layout, kind + " · " + card["title"], "accent")
        self._line(layout, " · ".join(card["sources"]), "micro")
        editor = QTextEdit()
        editor.setObjectName("reply")
        editor.setAcceptRichText(False)
        editor.setPlainText(card["body"])
        editor.setFixedHeight(120)
        layout.addWidget(editor)
        self._line(layout, card["review"])
        self._line(layout, card["button"] + " · " + card["run_prompt"])
        actions = box(None)

        def start():
            self._flush()
            launch.setEnabled(False)
            self.start_card.emit(key, cards.prompt(dict(card, body=editor.toPlainText())))

        def changed():
            body = editor.toPlainText()
            launch.setEnabled(bool(body.strip()) and len(body) <= 12000)
            self._generation += 1
            self._pending[key] = body
            self._save_timer.start(300)

        def snooze():
            self._submit(cards.snooze, key, dt.datetime.now() + dt.timedelta(hours=1))

        launch = button("Start", start, name="primary")
        launch.setEnabled(bool(card["body"].strip()))
        editor.textChanged.connect(changed)
        actions.addWidget(launch)
        actions.addStretch()
        actions.addWidget(button("Snooze 1h", snooze))
        actions.addWidget(button("Dismiss", lambda: self._submit(cards.dismiss, key)))
        layout.addLayout(actions)
        return panel

    def _task(self, task):
        panel = frame()
        layout = box(panel, True, 14)
        lane = task["lane"] or ""
        when = dt.datetime.fromisoformat(task["after"])
        self._line(layout, f"{lane or 'Any lane'} · {when:%a %d %b %H:%M} · {task['state']}", "accent")
        self._line(layout, task["text"], "")
        if task["state"] == "queued":
            actions = box(None)

            def start():
                launch.setEnabled(False)
                self.start_task.emit(task["id"], task["text"], lane)

            launch = button("Start", start, name="primary")
            actions.addWidget(launch)
            actions.addStretch()
            actions.addWidget(button("Cancel", lambda: self._submit(tasks.cancel, task["id"])))
            layout.addLayout(actions)
        return panel
