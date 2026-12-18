"""A plain-text knowledge editor. Disk access runs outside the event loop."""

from PySide6.QtCore import Qt, QThreadPool, Signal
from PySide6.QtWidgets import QDialog, QLineEdit, QListWidget, QPlainTextEdit

from . import knowledge
from .widgets import STYLE, box, button, label


def busy():
    return knowledge.busy()


class KnowledgeView(QDialog):
    finished_io = Signal(object, str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Windfall · Knowledge")
        self.resize(820, 540)
        self.setStyleSheet(STYLE + """
            QListWidget,QPlainTextEdit {background:#151f30; border:1px solid #32425c;
                border-radius:10px; padding:8px; selection-background-color:#286058;}
            QListWidget::item {padding:5px;}
            QPlainTextEdit {font:14px 'Consolas';}
        """)
        self._token = token = object()
        self.destroyed.connect(lambda: knowledge._editors.discard(token))
        self._notes = {}
        self._path = ""
        self._working = False
        row = box(self, margin=16, gap=14)
        left, right = box(None, True), box(None, True)
        row.addLayout(left, 1)
        row.addLayout(right, 2)
        self.search = QLineEdit(placeholderText="Search notes")
        self.notes = QListWidget()
        self.links = QListWidget()
        self.links.setMaximumHeight(130)
        left.addWidget(self.search)
        left.addWidget(self.notes)
        left.addWidget(label("Backlinks", "accent"))
        left.addWidget(self.links)
        self.title = label("Knowledge", "headline")
        self.editor = QPlainTextEdit()
        self.status = label("", "secondary")
        self.status.setWordWrap(True)
        right.addWidget(self.title)
        right.addWidget(self.editor)
        right.addWidget(self.status)
        actions = box(None)
        right.addLayout(actions)
        self.reload_button = button("Reload", self.reload)
        self.discard_button = button("Discard edits", self._discard)
        self.save_button = button("Save", self.save, name="primary")
        actions.addWidget(self.reload_button)
        actions.addStretch()
        actions.addWidget(self.discard_button)
        actions.addWidget(self.save_button)
        self.search.textChanged.connect(self._filter)
        self.notes.currentTextChanged.connect(self._show)
        self.links.itemActivated.connect(self._follow)
        self.editor.document().modificationChanged.connect(self._controls)
        self.finished_io.connect(self._loaded, Qt.QueuedConnection)
        self.reload()

    def busy(self):
        return self._token in knowledge._editors

    def _controls(self):
        dirty = self.editor.document().isModified()
        if dirty:
            knowledge._editors.add(self._token)
        else:
            knowledge._editors.discard(self._token)
        for widget in (self.search, self.notes, self.links, self.reload_button):
            widget.setEnabled(not dirty and not self._working)
        self.save_button.setEnabled(dirty and not self._working)
        self.discard_button.setEnabled(dirty and not self._working)
        self.editor.setReadOnly(self._working or not self._path)
        if dirty and not self._working:
            self.status.setText("Save or discard edits before switching notes.")

    def _io(self, change=None):
        self._working = True
        self._controls()
        self.status.setText("Saving…" if change else "Loading…")

        def run():
            try:
                if change:
                    knowledge.save(*change)
                    self.finished_io.emit(None, "")
                else:
                    self.finished_io.emit(knowledge.read_notes(), "")
            except (OSError, ValueError) as exc:
                self.finished_io.emit(None, str(exc))

        QThreadPool.globalInstance().start(run)

    def reload(self):
        if not self.busy() and not self._working:
            self._io()

    def save(self):
        if self.busy() and not self._working:
            self._io((self._path, self.editor.toPlainText(), self._notes[self._path]))

    def _loaded(self, notes, error):
        self._working = False
        if not error:
            if notes is None:
                self._notes[self._path] = self.editor.toPlainText()
                self.editor.document().setModified(False)
            else:
                self._notes = notes
            self._filter()
        self._controls()
        self.status.setText(error or ("" if self._notes else "No notes yet. Reload after the first idle update."))

    def _filter(self):
        term = self.search.text().strip().casefold()
        names = [n for n, body in self._notes.items() if term in (n + " " + body).casefold()]
        current = self._path
        self.notes.clear()
        self.notes.addItems(names)
        self.notes.setCurrentRow(names.index(current) if current in names else 0)
        if not names:
            self._show("")

    def _show(self, name):
        self._path = name
        self.title.setText(name or "Knowledge")
        self.editor.setPlainText(self._notes.get(name, ""))
        self.links.clear()
        self.links.addItems(sorted({a for a, b in knowledge._edges(self._notes) if b == name}))
        self._controls()

    def _follow(self, item):
        name = item.text()
        self.search.clear()
        self.notes.setCurrentRow(list(self._notes).index(name))

    def _discard(self):
        self._show(self._path)
        self.status.clear()

    def done(self, result):
        if self.busy() or self._working:
            self.status.setText("Finish saving or discard edits before closing.")
            return
        super().done(result)
