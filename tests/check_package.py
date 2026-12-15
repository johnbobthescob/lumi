"""Smoke test the built exe with a disposable pad and no model calls."""

import subprocess
import time
from pathlib import Path

from windfall.desktop import auto, gui, windows


def wait(fn, timeout=12):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        result = fn()
        if result:
            return result
        time.sleep(0.15)
    raise AssertionError("Packaged app timed out")


def check():
    previous = {t.hwnd for t in windows()}
    app = subprocess.Popen([str(Path("dist/Windfall/Windfall.exe").resolve())])
    pad = None
    try:
        main = wait(lambda: next((t for t in windows() if t.pid == app.pid and t.title == "Windfall"), None))
        root = auto.ControlFromHandle(main.hwnd)

        def controls():
            return {c.Name: c for c, d in auto.WalkControl(root, maxDepth=9) if c.Name}

        def press(start):
            button = wait(
                lambda: next((v for k, v in controls().items() if k.strip().startswith(start)), None)
            )
            button.GetInvokePattern().Invoke()

        press("Open a private scratch window")
        pad = wait(
            lambda: next(
                (t for t in windows() if t.hwnd not in previous and t.title.startswith("Windfall Practice")),
                None,
            )
        )
        time.sleep(1)
        press("Run request")
        time.sleep(2)
        view = controls()
        print(list(view)[:14], flush=True)
        assert pad.title in str(list(view)) and "Review action" in view
        assert "Hello from Windfall" in root.EditControl().GetValuePattern().Value
        press("Approve once")
        field = auto.ControlFromHandle(pad.hwnd).EditControl()
        wait(lambda: field.GetValuePattern().Value == "Hello from Windfall")
        print("PASS: packaged practice, review, approved typing and readback")
    finally:
        if pad and gui.IsWindow(pad.hwnd) and gui.GetWindowText(pad.hwnd) == pad.title:
            gui.PostMessage(pad.hwnd, 16, 0, 0)
        app.terminate()
        app.wait()


if __name__ == "__main__":
    check()
