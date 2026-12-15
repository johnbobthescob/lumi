"""Live check: a Windfall window reclaims focus from another app, as the Flow bridge needs between turns."""

import os
import subprocess
import sys
import threading
import time
import uuid

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QLineEdit

from windfall import desktop as win
from windfall.wispr import claim_focus

app = QApplication([])
pill = QLineEdit()
pill.setWindowTitle("Focus probe")
pill.setWindowFlag(Qt.WindowStaysOnTopHint)
pill.setAttribute(Qt.WA_ShowWithoutActivating)  # like the pill after a desktop task
pill.show()
title = "Windfall Practice · " + uuid.uuid4().hex[:6]
proc = subprocess.Popen([sys.executable, "-m", "windfall.practice"], env={**os.environ, "WINDFALL_PRACTICE_TITLE": title})
try:
    pad = None
    for _ in range(80):
        app.processEvents()
        pad = next((t for t in win.windows() if t.title == title), None)
        if pad:
            break
        time.sleep(0.1)
    win.focus(pad)
    for _ in range(10):
        app.processEvents()
        time.sleep(0.03)
    hwnd = int(pill.winId())
    assert win.gui.GetForegroundWindow() == pad.hwnd, "setup: pad should be in front"
    for round_ in range(3):
        result = {}
        th = threading.Thread(target=lambda: result.setdefault("ok", claim_focus(hwnd, threading.Event())))
        th.start()
        while th.is_alive():
            app.processEvents()
            time.sleep(0.01)
        assert result["ok"] and win.gui.GetForegroundWindow() == hwnd, f"round {round_}: focus not reclaimed"
        app.processEvents()
        assert pill.hasFocus() or QApplication.focusWidget() is pill
        win.focus(pad)
        app.processEvents()
    print("PASS pill reclaims focus from another app (3 rounds)")
finally:
    proc.terminate()
