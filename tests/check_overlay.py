"""Test actual UI and shortcut delivery using a local practice window, no microphone."""

import tempfile
import time

from PySide6.QtCore import QSettings, Qt, QTimer
from PySide6.QtTest import QTest

from windfall.app import GUIDE, STYLE, QApplication, Window, win
from windfall.desktop import key, send, user
from windfall.overlay import Crop, preferences
from windfall.providers import LOCAL
from windfall.voice import WISPR

app = QApplication([])
app.setStyleSheet(STYLE)
w = Window()
w.show()
tmp = tempfile.TemporaryDirectory()
w.settings = QSettings(tmp.name + "/settings.ini", QSettings.IniFormat)
w.client = LOCAL
w.settings.setValue("voice", WISPR)
w.settings.setValue("delivery", "Review first")


def wait(fn):
    end = time.monotonic() + 14
    while time.monotonic() < end:
        app.processEvents()
        time.sleep(0.015)
        if fn():
            return
    raise AssertionError((w.pill.state.text(), w.pill.chat.toPlainText(), w.live, w.registered))


def settings():
    d = app.activeModalWidget()
    d.grab().save("options.png")
    d.accept()


try:
    QTimer.singleShot(300, settings)
    preferences(w)
    w.practice()
    wait(lambda: w.target is not None)
    w.set_mode(GUIDE)
    QTest.qWait(350)
    assert w.register("Shift + Caps Lock")
    initial = user.GetKeyState(20) & 1
    win.focus(w.target)
    send([key(16), key(20), key(20, flags=2), key(16, flags=2)])
    wait(lambda: w.live)
    print("Caps lock changed:", initial != (user.GetKeyState(20) & 1), flush=True)
    if initial != (user.GetKeyState(20) & 1):
        send([key(20), key(20, flags=2)])
    assert initial == (user.GetKeyState(20) & 1)
    assert w.border.isVisible()
    w.pill.grab().save("pill.png")
    assert w.pill.entry.hasFocus()
    QTest.keyClicks(w.pill.entry, "Click Add note")
    QTest.keyClick(w.pill.entry, Qt.Key_Return)
    wait(lambda: w.work is None)
    assert w.ring.isVisible()
    w.pill.grab().save("conversation.png")
    w.pill.fold()
    assert w.pill.width() < 300
    w.to_launcher()
    assert not w.border.isVisible()

    def select():
        d = app.activeModalWidget()
        c = d.findChild(Crop)
        QTest.mousePress(c, Qt.LeftButton, pos=c.rect().topLeft() + c.rect().center() / 2)
        QTest.mouseRelease(c, Qt.LeftButton, pos=c.rect().center())
        d.grab().save("crop.png")
        d.reject()

    QTimer.singleShot(400, select)
    w.area()
    # No microphone or network. A test utterance goes into the editable pill.
    from windfall import live, session
    from windfall.providers import CLAUDE
    from windfall.voice import WINDOWS

    w.settings.setValue("voice", WINDOWS)
    w.settings.setValue("style", "Off")
    w.client = CLAUDE
    w.status[CLAUDE] = "Pro"
    w.region = (win.capture(w.target)[0].size, (20, 60, 170, 160))

    def utterance(engine, stop, report):
        report("Listening")
        time.sleep(0.25)
        return "Read this label"

    live.dictate = utterance

    def fake(client, prompt, image, stop, model):
        if image is None:
            return '{"action":"observe","message":"Read the label"}'
        assert image.size == (150, 100)
        return '{"action":"answer","message":"Practice pad"}'

    session.ask = fake
    w.activate()
    wait(lambda: w.listening is None)
    assert w.pill.entry.text() == "Read this label"
    assert not w.border.isVisible()

    def allow_test():
        dialog = app.activeModalWidget()
        if dialog:
            dialog.accept()

    QTimer.singleShot(350, allow_test)
    w.pill.send()
    wait(lambda: w.work is None and w.session is None)
    assert "Practice pad" in w.pill.chat.toPlainText()
    assert w.pill.previous
    w.dismiss()
    assert not w.pill.previous and not w.live
    print("PASS")
finally:
    if (
        w.target
        and w.target.title.startswith("Windfall Practice")
        and win.gui.GetWindowText(w.target.hwnd) == w.target.title
    ):
        win.gui.PostMessage(w.target.hwnd, 16, 0, 0)
    w.close()
