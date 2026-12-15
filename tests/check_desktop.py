"""Opt-in live Windows test. The only permitted target is our child practice pad."""

import os
import subprocess
import sys
import threading
import time
import uuid

from windfall.desktop import auto, execute, observe, windows
from windfall.plan import BACKGROUND, decode, local_request


def check():
    stop = threading.Event()
    title = "Windfall Practice " + uuid.uuid4().hex
    p = subprocess.Popen(
        [sys.executable, "-m", "windfall.practice"], env={**os.environ, "WINDFALL_PRACTICE_TITLE": title}
    )
    try:
        for _ in range(60):
            time.sleep(0.1)
            target = next((t for t in windows() if t.title == title), None)
            if target:
                break
        assert target
        time.sleep(0.45)
        frame = observe(target, stop)
        print(frame.image.size, frame.buttons)
        root = auto.ControlFromHandle(target.hwnd)
        execute(frame, local_request("type Alpine 725"), stop)
        time.sleep(0.18)
        assert root.EditControl().GetValuePattern().Value == "Alpine 725"
        frame = observe(target, stop)
        idx = next(i for i, b in frame.buttons.items() if b.name == "Add note")
        step = decode(
            '{"action":"invoke %d","message":"Add note"}' % idx, frame.image.size, frame.buttons, BACKGROUND
        )
        execute(frame, step, stop)
        time.sleep(0.2)
        assert any("Alpine 725" in item.Name for item in root.GetChildren())
        print("PASS: capture, text input, UI Automation invoke and readback")
    finally:
        p.terminate()
        p.wait()


if __name__ == "__main__":
    check()
