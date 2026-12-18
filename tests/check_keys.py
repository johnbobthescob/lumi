"""Live Windows check: keyboard actions reach the user's app, fast.

Windfall's pill takes keyboard focus for dictation. This opens a disposable
practice pad, then puts a window owned by this process in front (standing in
for the pill) and has a scripted model send key sequences. They must land in
the pad, not in our own window. No network; touches only the practice pad.
"""

import json
import os
import subprocess
import sys
import threading
import time
import uuid

from PySide6.QtWidgets import QApplication, QWidget

from windfall import desktop as win
from windfall.pilot import Task
from windfall.providers import CODEX
from windfall.workspace import Desktop, belongs, bring

title = "Windfall Practice · " + uuid.uuid4().hex[:6]
proc = subprocess.Popen([sys.executable, "-m", "windfall.practice"], env={**os.environ, "WINDFALL_PRACTICE_TITLE": title})
app = QApplication(sys.argv)
pill = QWidget()
pill.setWindowTitle("Windfall check pill")
pill.resize(260, 80)


def names():
    return [c.Name for c in win.auto.ControlFromHandle(pad.hwnd).GetChildren()]


class Script:
    primed = False

    def __init__(self, turns):
        self.turns = turns

    def ask(self, prompt, image, stop, audio=None, on_text=None):
        with win.auto.UIAutomationInitializerInThread():
            lines = self.turns.pop(0)()
        text = "\n".join(json.dumps(x) for x in lines)
        on_text(text)
        return text


try:
    pad = None
    for _ in range(80):
        pad = next((t for t in win.windows() if t.title == title), None)
        if pad:
            break
        time.sleep(0.1)
    assert pad, "practice pad did not open"
    time.sleep(1.0)
    stop = threading.Event()
    bring(pad.hwnd, stop)
    edit = next(c for c in win.auto.ControlFromHandle(pad.hwnd).GetChildren()
                if c.ControlType == win.auto.ControlType.EditControl)
    edit.SetFocus()

    pill.show()
    app.processEvents()
    bring(int(pill.winId()), stop)
    app.processEvents()
    assert belongs(win.gui.GetForegroundWindow()) == os.getpid(), "stand-in pill did not take focus"

    word = "windfall keys"
    seq = [c if c != " " else "space" for c in word] + ["enter"]
    t0 = time.monotonic()
    chat = Script([
        lambda: [{"do": "keys", "seq": seq, "gap": 0}, {"say": "", "next": "look"}],
        lambda: [{"say": " | ".join(names()), "next": "done"}],
    ])
    result = Task("type windfall keys", CODEX, "scripted", conversation=chat, instant=False).run(Desktop(), lambda *a: None, None)
    took = time.monotonic() - t0
    print(f"{took:.2f}s", result.message, flush=True)
    assert win.gui.GetForegroundWindow() == pad.hwnd, "focus did not go back to the pad"
    assert "Added • " + word in result.message, result.message
    print("PASS keys reach the app behind Windfall's own window", flush=True)

    # Throughput: 40 presses with the default 60 ms gap, as a game would get.
    edit.SetFocus()
    t0 = time.monotonic()
    chat = Script([lambda: [{"do": "keys", "seq": ["a", "b"] * 20, "gap": 60}, {"say": "", "next": "done"}]])
    Task("press keys", CODEX, "scripted", conversation=chat, instant=False).run(Desktop(), lambda *a: None, None)
    took = time.monotonic() - t0
    value = edit.GetValuePattern().Value
    print(f"40 keys in {took:.2f}s ({40 / took:.0f}/s), field={value!r}", flush=True)
    assert value == "ab" * 20, value
    print("PASS 40-key sequence", flush=True)
finally:
    proc.terminate()
    pill.close()
