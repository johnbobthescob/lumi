"""Windows integration. Scripted decisions only, no screen or audio sent to a service."""

import json
import tempfile
import threading
import time
from unittest.mock import patch

from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication, QPushButton

from windfall import desktop as win
from windfall import drive
from windfall.app import STYLE, Window
from windfall.config import SCREEN_MODE
from windfall.providers import CODEX
from windfall.wispr import FLOW, FlowTurn
from windfall.workspace import Desktop

app = QApplication([])
app.setStyleSheet(STYLE)
w = Window()
tmp = tempfile.TemporaryDirectory()
w.settings = QSettings(tmp.name + "/test.ini", QSettings.IniFormat)
w.settings.setValue("workspace", SCREEN_MODE)
w.settings.setValue("voice", FLOW)
w.settings.setValue("model/Codex", "gpt-6.1-terra")
w.client = CODEX
w.show()
w.finished.connect(
    lambda stop, result, error: print("finished", stop.is_set(), repr(error), w.pill.entries, flush=True)
)
w.drive_status.connect(lambda _, s, t: print(s, flush=True))
pads = []


def wait(fn, timeout=20):
    deadline = time.monotonic() + timeout
    while not fn():
        app.processEvents()
        time.sleep(0.012)
        if time.monotonic() > deadline:
            raise AssertionError(("timeout", w.pill.entries, w.pill.state.text()))


class Guarded(Desktop):
    def observe(self, stop):
        global observed
        observed = super().observe(stop)
        return observed

    def execute(self, view, act, expected, stop):
        if act.verb == "switch":
            assert view.windows[act.number] in pads
        else:
            assert view.hwnd in [t.hwnd for t in pads]
            if act.point:
                assert (
                    win.user.GetAncestor(win.gui.WindowFromPoint(view.position(act.point)), 2) == view.hwnd
                )
            assert act.verb == "invoke"
        super().execute(view, act, expected, stop)


class Planner:
    model = "gpt-6.1-terra"
    closed = threading.Event()
    calls = 0

    def close(self):
        pass

    def ask(self, prompt, image, stop, audio):
        self.calls += 1
        if "Switch failed" in prompt:
            raise AssertionError("Windows refused focus")
        risk = "routine"
        if self.calls in (1, 3):
            n = next(i for i, t in observed.windows.items() if t == pads[self.calls // 2])
            action = f"switch {n}"
        elif self.calls in (2, 4):
            n = next(i for i, b in observed.buttons.items() if b.name == "Add note")
            action = f"invoke {n}"
            if self.calls == 4:
                risk = "confirm"
        elif self.calls == 5:
            action = "done"
        else:
            stop.wait(8)
            action = "done"
        print(self.calls, action, risk, flush=True)
        return json.dumps(dict(action=action, risk=risk, message="Practice check"))


try:
    for _ in range(2):
        w.set_target(None)
        w.practice()
        wait(lambda: w.target is not None)
        assert w.target.title.startswith("Lumi Practice")
        pads.append(w.target)
    w.set_target(None)
    w.chat = planner = Planner()
    w.consent.add(("desktop", CODEX, planner.model))
    mic = []

    def fake_flow(self, stop, report):
        self.receiving = True
        stop.wait(0.14)
        self.ensure_focus()
        mic.append(True)
        while not stop.wait(0.03):
            if self.text:
                return self.text

    with patch.object(drive, "Desktop", Guarded), patch.object(FlowTurn, "listen", fake_flow):
        assert w.register("Shift + Caps Lock")
        win.send([win.key(16), win.key(20), win.key(20, flags=2), win.key(16, flags=2)])
        wait(lambda: w.live, 3)
        wait(lambda: mic or not w.listening, 4)
        assert mic, list(w.pill.entries)
        w.pill.entry.insert("Local test")
        wait(lambda: w.driving or not w.live, 3)
        wait(lambda: w.driving is None or w.review_dialog)
        assert w.review_dialog and planner.calls == 4, (list(w.pill.entries), w.interrupt.cause)

        def added(pad):
            return any("First note" in c.Name for c in win.auto.ControlFromHandle(pad.hwnd).GetChildren())

        assert added(pads[0]) and not added(pads[1])
        next(b for b in w.review_dialog.findChildren(QPushButton) if b.text() == "Approve once").click()
        wait(lambda: w.driving is None)
        assert planner.calls == 5 and added(pads[1]), w.pill.entries
        print("PASS two windows, one routine click and one confirmed click", flush=True)
        wait(lambda: len(mic) == 2 or not w.auto_mic, 4)
        assert len(mic) == 2, list(w.pill.entries)
        print("PASS Flow composer regained focus", flush=True)
        w.pill.entry.insert("Takeover test")
        wait(lambda: w.driving or not w.live, 3)
        wait(lambda: planner.calls == 6 or not w.driving)
        assert w.driving, w.pill.entries
        win.user.mouse_event(1, 4, 4, 0, 0)
        wait(lambda: not w.live, 3)
        assert not w.driving and not w.border.isVisible()
        print("PASS mouse takeover", flush=True)
finally:
    w.close()
    for pad in pads:
        if win.gui.IsWindow(pad.hwnd) and win.gui.GetWindowText(pad.hwnd) == pad.title:
            win.gui.PostMessage(pad.hwnd, 16, 0, 0)
