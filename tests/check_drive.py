"""Opt-in Terra test. Only the disposable practice pad can be observed or clicked."""

import tempfile
import time

t_start = time.monotonic()
from unittest.mock import patch

from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication

from windfall import desktop as win
from windfall.app import STYLE, Window
from windfall.config import SCREEN_MODE
from windfall.providers import CODEX
from windfall.voice import TEXT
from windfall.workspace import Desktop

app = QApplication([])
app.setStyleSheet(STYLE)
tmp = tempfile.TemporaryDirectory()
w = Window()
w.settings = QSettings(tmp.name + "/test.ini", QSettings.IniFormat)
w.settings.setValue("workspace", SCREEN_MODE)
w.settings.setValue("voice", TEXT)
w.settings.setValue("model/Codex", "gpt-6.1-terra")
w.client = CODEX
w.show()


def wait(fn, timeout=30):
    until = time.monotonic() + timeout
    while not fn():
        app.processEvents()
        time.sleep(0.016)
        if time.monotonic() > until:
            raise RuntimeError("Timed out " + str(w.pill.entries))


def progress(task, text, transcript):
    print(text, flush=True)


w.drive_status.connect(progress)
pad = None


class PadDesktop(Desktop):
    def __init__(self):
        super().__init__()
        self.rect = pad.validate()
        win.focus(pad)

    def grab(self):
        img, rect = win.capture(pad)
        assert rect == self.rect
        return img

    def windows(self):
        return {1: pad}

    def execute(self, view, act, expected, stop):
        if act.verb == "switch":
            return ""
        return super().execute(view, act, expected, stop)

    def observe(self, stop):
        assert win.gui.GetForegroundWindow() == pad.hwnd
        v = super().observe(stop)
        assert v.hwnd == pad.hwnd
        return v

    def identify(self, view, act, stop):
        assert act.verb in ("click", "double", "move", "type", "key", "switch"), act
        if act.verb == "key":
            assert act.text in ("tab", "enter", "ctrl+a", "backspace"), act
        if act.verb == "switch":
            return pad.title
        if act.point:
            assert win.user.GetAncestor(win.gui.WindowFromPoint(view.position(act.point)), 2) == pad.hwnd
        return super().identify(view, act, stop)


try:
    w.practice()
    wait(lambda: w.target is not None)
    pad = w.target
    assert pad.title.startswith("Lumi Practice")
    w.set_target(None)
    assert w.desktop_mode()
    w.consent.add(("desktop", CODEX, "gpt-6.1-terra"))
    w.fill("Type River 792 in the note field, then click Add note. Tell me the exact resulting status.")
    with patch("windfall.drive.Desktop", PadDesktop):
        w.run()
        wait(lambda: w.driving is None or w.review_dialog, 75)
        print(w.pill.entries, flush=True)
        if w.review_dialog:
            print("Review:", [obj.text() for obj in w.review_dialog.findChildren(type(w.hint))], flush=True)
        assert w.driving is None and w.live
        assert w.chat.actual == "gpt-6.1-terra"
        assert any("River 792" in c.Name for c in win.auto.ControlFromHandle(pad.hwnd).GetChildren())
        assert "792" in w.pill.entries[-1][1] and w.pill.entries[-1][0] == "Lumi"
        print(f"PASS desktop loop on practice pad in {time.monotonic() - t_start:.1f}s", flush=True)
finally:
    w.close()
    if pad and win.gui.IsWindow(pad.hwnd) and win.gui.GetWindowText(pad.hwnd) == pad.title:
        win.gui.PostMessage(pad.hwnd, 16, 0, 0)
