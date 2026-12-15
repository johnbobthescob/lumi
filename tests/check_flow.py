"""Exercise the Qt event loop and a separate, disposable target."""

import sys
import tempfile
import time

from PySide6.QtCore import QSettings
from PySide6.QtTest import QTest

from windfall.app import BACKGROUND, GUIDE, STYLE, QApplication, Window, logo, win
from windfall.plan import DRIVE
from windfall.providers import CLAUDE, CODEX

app = QApplication([])
app.setStyleSheet(STYLE)
app.setWindowIcon(logo())
w = Window()
tmp = tempfile.TemporaryDirectory()
w.settings = QSettings(tmp.name + "/test.ini", QSettings.IniFormat)
w.settings.setValue("model/Codex", "gpt-6.1-terra")
w.show()


def until(condition, timeout=15):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        app.processEvents()
        if condition():
            QTest.qWait(120)
            return
        time.sleep(0.015)
    raise AssertionError((w.title.text(), w.reply.toPlainText(), w.notice.text()))


def run(text):
    w.fill(text)
    w.run()
    until(lambda: w.work is None, 95)
    print(w.title.text(), w.reply.toPlainText()[:140], flush=True)


def approve():
    assert w.title.text() == "Review action"
    w.advance()
    until(lambda: w.work is None, 95)
    print(w.title.text(), w.reply.toPlainText()[:140], flush=True)
    assert w.title.text() in ("Action sent", "Result")


try:
    w.practice()
    until(lambda: w.target is not None)
    t = w.target
    assert t.title.startswith("Windfall Practice")
    root = win.auto.ControlFromHandle(t.hwnd)
    run("Type Hello from Windfall")
    w.grab().save("review.png")
    approve()
    assert root.EditControl().GetValuePattern().Value == "Hello from Windfall"
    w.back()
    w.set_mode(BACKGROUND)
    run("Click Add note")
    w.grab().save("invoke.png")
    approve()
    assert any("Hello from Windfall" in item.Name for item in root.GetChildren())
    w.back()
    w.set_mode(GUIDE)
    run("Click Add note")
    assert w.ring.isVisible() and w.session is None
    w.back()
    if "--clients" in sys.argv or "--terra" in sys.argv:
        for provider in (CODEX,) if "--terra" in sys.argv else (CLAUDE, CODEX):
            w.client = provider
            w.consent.add((provider, t.hwnd, t.pid, t.title))
            run("What is the exact text of the added note? Answer in four words or less.")
            assert "hello from windfall" in w.reply.toPlainText().lower()
            w.back()
        w.set_mode(DRIVE)
        w.consent.add((CODEX, t.hwnd, t.pid, t.title))
        run("Please add an empty note with the visible button. Finish once it says First note.")
        approve()
        assert any("First note" in item.Name for item in root.GetChildren())
    print("PASS", flush=True)
finally:
    if (
        w.target
        and w.target.title.startswith("Windfall Practice")
        and win.gui.GetWindowText(w.target.hwnd) == w.target.title
    ):
        win.gui.PostMessage(w.target.hwnd, 16, 0, 0)
    w.close()
