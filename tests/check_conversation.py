"""Opt-in. Simulate two Flow insertions, send only their text to Terra and open Brave."""

import tempfile
import time

from PySide6.QtCore import QSettings, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QComboBox

from windfall import apps
from windfall.app import STYLE, Window
from windfall.providers import CODEX
from windfall.wispr import FLOW, FlowTurn

app = QApplication([])
app.setStyleSheet(STYLE)
w = Window()
tmp = tempfile.TemporaryDirectory()
w.settings = QSettings(tmp.name + "/settings.ini", QSettings.IniFormat)
w.settings.setValue("voice", FLOW)
w.settings.setValue("model/Codex", "gpt-6.1-terra")
w.client = CODEX
w.show()


def wait(fn, timeout=45):
    start = time.monotonic()
    while not fn():
        app.processEvents()
        time.sleep(0.012)
        if time.monotonic() - start > timeout:
            raise RuntimeError(w.pill.chat.toPlainText()[:300])


def picker():
    d = app.activeModalWidget()
    box = d.findChild(QComboBox)
    print("models", box.count(), box.currentData(), flush=True)
    d.grab().save("models.png")
    d.reject()


try:
    wait(lambda: not w.loading_models)
    assert any(row[0] == w.model_id() for row in w.catalog)
    assert w.model_id() == "gpt-6.1-terra"
    QTimer.singleShot(200, picker)
    w.connections()
    w.grab().save("launcher.png")
    count = []

    def fake_flow(self, stop, report):
        self.receiving = True
        report("Listening • Wispr")
        count.append(1)
        while not stop.wait(0.015):
            if self.text:
                return self.text

    FlowTurn.listen = fake_flow

    def insert(text):
        wait(lambda: w.flow_turn and w.flow_turn.receiving)
        QTest.keyClicks(w.pill.entry, text)
        # No Return key, no second activation.

    start = time.monotonic()
    from windfall.plan import GUIDE

    w.set_mode(GUIDE)
    w.activate()
    insert("Can you get the Brave browser up for me?")
    wait(lambda: len(w.pill.entries) >= 2 or not w.live)
    print("first", w.pill.entries[:2], round(time.monotonic() - start, 2), flush=True)
    assert w.chat.actual == "gpt-6.1-terra"
    thread = w.chat.thread_id
    assert w.target and w.target.hwnd == apps.find_window("brave").hwnd
    start = time.monotonic()
    insert("Which browser did I just ask for?")
    wait(lambda: len(w.pill.entries) >= 4 or not w.live)
    print("second", w.pill.entries[-2:], round(time.monotonic() - start, 2), flush=True)
    assert w.chat.thread_id == thread
    wait(lambda: len(count) == 3)
    assert "brave" in w.pill.entries[-1][1].lower()
    assert w.pill.entries[-1][0] == "Windfall"
    print("PASS", flush=True)
finally:
    w.close()
