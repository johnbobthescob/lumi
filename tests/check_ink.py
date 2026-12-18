"""Windows smoke test. Render only Ink's own transparent backing surface."""

import ctypes
import tempfile
from pathlib import Path
from threading import Thread

import win32con
import win32gui
from PySide6.QtCore import QRect
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from windfall.ink import Ink, InkBridge


def worker_call(fn, *args):
    thread = Thread(target=fn, args=args)
    thread.start()
    thread.join()
    QApplication.processEvents()


def main():
    app = QApplication([])
    screen = app.primaryScreen()
    scale = screen.devicePixelRatio()
    ink = Ink()
    bridge = InkBridge(ink)
    folder = Path(tempfile.mkdtemp(prefix="windfall-ink-"))
    area = QRect(0, 0, 660, 340)
    area.moveCenter(screen.geometry().center())

    def point(x, y):
        return round((area.x() + x) * scale), round((area.y() + y) * scale)

    x, y = point(140, 145)
    a, b = point(305, 245)
    c, d = point(403, 125)
    shapes = [
        dict(kind="ring", x=x, y=y, r=32 * scale, label="1   Open Settings"),
        dict(kind="arrow", x=a, y=b, x2=x + 30 * scale, y2=y + 24 * scale, label="Click here"),
        dict(kind="box", x=c, y=d, w=182 * scale, h=68 * scale, label="2   Choose Voice"),
        dict(kind="label", x=c + 91 * scale, y=b + 45 * scale, text="You're all set"),
    ]
    worker_call(bridge.draw, shapes, "#50f5a6", 2)
    assert ink.isVisible() and ink.geometry() == screen.geometry()
    hwnd = int(ink.winId())
    affinity = ctypes.c_ulong()
    assert ctypes.windll.user32.GetWindowDisplayAffinity(ctypes.c_void_p(hwnd), ctypes.byref(affinity))
    assert affinity.value == 0x11
    style = win32gui.GetWindowLong(hwnd, win32con.GWL_EXSTYLE)
    for flag in (win32con.WS_EX_TRANSPARENT, win32con.WS_EX_NOACTIVATE, win32con.WS_EX_LAYERED):
        assert style & flag
    for ms in (65, 550, 1710):
        QTest.qWait(max(1, ms - ink.clock.elapsed()))
        path = folder / f"ink-{ink.clock.elapsed()}ms.png"
        assert ink.grab(area).save(str(path))
        print(path)
        assert ctypes.windll.user32.GetWindowDisplayAffinity(ctypes.c_void_p(hwnd), ctypes.byref(affinity))
        assert affinity.value == 0x11
    QTest.qWait(max(1, 2100 - ink.clock.elapsed()))
    assert not ink.isVisible() and not ink.timer.isActive()
    ink.show_shapes(shapes, "#79f2d1")
    worker_call(bridge.draw, shapes[:1], "#50f5a6")
    assert len(ink.shapes) == 1
    worker_call(bridge.clear)
    assert not ink.isVisible() and not ink.timer.isActive()


if __name__ == "__main__":
    main()

