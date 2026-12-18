r"""Run .venv\Scripts\python.exe tests/bench_fast.py [-n 60] [--synthetic-only] [--baseline].

Left column: today's Pillow/pywin32 path. Right column: windfall.fast (needs the
built DLL; --baseline skips it). Cells are median / p95 milliseconds.

Only PrintWindow on a private, non-activating test window. No input, browser
launch, network, or saved images. Browser timings start with CDP data.
"""

import argparse
import base64
import io
import math
import os
import statistics
import sys
import time
from contextlib import contextmanager
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageStat

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from windfall.freefall import gate  # noqa: E402, RUF100


def pattern():
    image = Image.new("RGB", (1920, 1080), "#eef2fa")
    draw = ImageDraw.Draw(image)
    draw.rectangle((0, 0, 275, 1080), fill="#102445")
    for i in range(21):
        draw.text((30, 20 + 49 * i), f"Windfall     Project {i + 1}", "#a4e1ec", font_size=20)
        for j in range(3):
            x, y = 300 + j * 535, 14 + i * 50
            draw.rectangle((x, y, x + 515, y + 44), fill="white")
            draw.text((x + 15, y + 8), f"Task {i + 1} / {j + 1}     Review the new request", "#243651", font_size=20)
            draw.ellipse((x + 465, y + 8, x + 490, y + 33), fill="#24bb7f" if i % 3 else "#f98c38")
    return image


def different(a, b):
    a, b = (im.convert("L").resize((320, 180), Image.Resampling.BILINEAR) for im in (a, b))
    return sum(ImageChops.difference(a, b).histogram()[28:]) >= 10


def blank(image):
    return max(ImageStat.Stat(image.resize((64, 36))).stddev) < 2


def png(image):
    buf = io.BytesIO()
    image.save(buf, format="PNG")
    return buf.getvalue()


def _show_pattern(pipe, image):
    # Other Qt tests use the offscreen plugin. Give this HWND its own event loop.
    os.environ["QT_QPA_PLATFORM"] = "windows"
    os.environ["QT_ENABLE_HIGHDPI_SCALING"] = "0"
    from PIL.ImageQt import ImageQt
    from PySide6.QtCore import Qt, QTimer
    from PySide6.QtGui import QPixmap
    from PySide6.QtWidgets import QApplication, QLabel

    app = QApplication([])
    widget = QLabel(None, Qt.Tool | Qt.FramelessWindowHint | Qt.WindowDoesNotAcceptFocus)
    widget.setAttribute(Qt.WA_ShowWithoutActivating)
    widget.setPixmap(QPixmap.fromImage(ImageQt(image)))
    widget.setGeometry(-30000, 0, *image.size)
    widget.show()
    timer = QTimer()
    timer.timeout.connect(lambda: app.quit() if pipe.poll() else None)
    timer.start(50)
    QTimer.singleShot(200, lambda: pipe.send(int(widget.winId())))
    app.exec()


@contextmanager
def window(image):
    """A private Qt window outside the desktop. Only PrintWindow may read it."""
    import ctypes
    from multiprocessing import get_context

    import win32gui
    import win32process

    dpi = ctypes.windll.user32.SetThreadDpiAwarenessContext
    dpi.restype = ctypes.c_void_p
    dpi.argtypes = [ctypes.c_void_p]
    old_dpi = dpi(-4)
    ctx = get_context("spawn")
    parent, child = ctx.Pipe()
    process = ctx.Process(target=_show_pattern, args=(child, image), daemon=True)
    process.start()
    child.close()
    try:
        assert parent.poll(10), "Pattern window did not start"
        hwnd = parent.recv()
        assert win32process.GetWindowThreadProcessId(hwnd)[1] == process.pid
        left, top, right, bottom = win32gui.GetWindowRect(hwnd)
        assert (right - left, bottom - top) == image.size, (left, top, right, bottom)
        # DWM may only start rendering a fully occluded window on its first print.
        for _ in range(10):
            if print_hwnd(hwnd, *image.size).getpixel((5, 5)) == image.getpixel((5, 5)):
                break
            time.sleep(0.03)
        yield hwnd
    finally:
        dpi(old_dpi)
        if process.is_alive():
            parent.send(None)
        process.join(5)
        parent.close()
        assert process.exitcode == 0


@contextmanager
def private_window(image):
    import win32process

    from windfall import desktop

    with window(image) as hwnd:
        yield desktop.Target(hwnd, win32process.GetWindowThreadProcessId(hwnd)[1], "Test")


def print_hwnd(hwnd, w, h):
    from windfall import desktop

    return desktop._print_window(hwnd, w, h)


def print_window(target, fast=None):
    left, top, right, bottom = target.validate()
    if fast:
        return fast.capture_window(target.hwnd, (right - left, bottom - top), 1920, print_hwnd)
    return print_hwnd(target.hwnd, right - left, bottom - top)


def bench(n, name, *functions, pump=False):
    timings = [[] for _ in functions]
    for i in range(n + 4):
        # Alternate order so clock changes and background load affect both.
        for j in range(len(functions))[::(-1 if i % 2 else 1)]:
            if pump:
                import win32gui
                win32gui.PumpWaitingMessages()
            start = time.perf_counter_ns()
            functions[j]()
            if i >= 4:
                timings[j].append((time.perf_counter_ns() - start) / 1e6)
    print(f"{name:29}", "  ".join(f"{statistics.median(t):7.3f} / {sorted(t)[math.ceil(n * .95)-1]:7.3f}"
                                 for t in timings), flush=True)


def baseline_capture(target):
    rect = target.validate()
    left, top, right, bottom = rect
    frame = print_hwnd(target.hwnd, right - left, bottom - top)
    assert target.validate() == rect
    image = gate.downscale(frame, 1440)
    assert max(ImageStat.Stat(image.resize((100, 70))).stddev) >= 2
    return image


def payload(image, encode):
    return base64.b64encode(encode(image)).decode("ascii")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("-n", type=int, default=60)
    parser.add_argument("--synthetic-only", action="store_true")
    parser.add_argument("--baseline", action="store_true", help="Pillow column only")
    args = parser.parse_args()
    n = args.n
    fast = None
    if not args.baseline:
        from windfall import fast
        if fast.library() is None:
            parser.error("Build native/fast in release mode or pass --baseline")

    def run(name, old, new=None, **kw):
        bench(n, name, old, *([new] if fast and new else []), **kw)

    full = pattern()
    model = gate.downscale(full, 1440)
    other = model.copy()
    other.paste("black", (350, 80, 390, 110))
    jpeg = gate.encode_jpeg(model, 80)
    data = base64.b64encode(gate.encode_jpeg(full, 75)).decode()

    def browser():
        return Image.open(io.BytesIO(base64.b64decode(data))).convert("RGB")

    def blank_new(image, size):
        return lambda: fast.is_blank(image, size)

    print(f"{n} samples, median / p95 ms    Pillow              optional DLL")
    print(f"{full.size} -> {model.size}, model JPEG {len(jpeg)} bytes")
    run("Bilinear resize", lambda: gate.downscale(full, 1440), lambda: fast.downscale(full, 1440))
    run("RGBX bytes (reference)", lambda: full.tobytes("raw", "RGBX"))
    run("Click comparison", lambda: different(model, other), lambda: fast.visibly_different(model, other))
    run("Settle thumbnail", lambda: gate.thumbnail(model), lambda: fast.thumbnail(model))
    a, b = gate.thumbnail(model), gate.thumbnail(other)
    run("Diff score (96x60)", lambda: gate.diff_score(a, b))
    run("Blank check 64x36", lambda: blank(model), blank_new(model, (64, 36)) if fast else None)
    run("Blank check 100x70", lambda: max(ImageStat.Stat(model.resize((100, 70))).stddev) < 2,
        blank_new(model, (100, 70)) if fast else None)
    run("Browser decode", browser)
    run("Browser decode + resize", lambda: gate.downscale(browser(), 1440), lambda: fast.downscale(browser(), 1440))
    run("JPEG Q80 (Pillow only)", lambda: gate.encode_jpeg(model, 80))
    run("Base64 + decode ASCII", lambda: base64.b64encode(jpeg).decode())
    run("PNG (reference only)", lambda: png(model))
    def jpg(image):
        return gate.encode_jpeg(image, 80)

    run("Browser to JPEG + base64", lambda: payload(gate.downscale(browser(), 1440), jpg),
        lambda: payload(fast.downscale(browser(), 1440), jpg))
    if not args.synthetic_only:
        from windfall import desktop

        with private_window(full) as target:
            frame = baseline_capture(target)
            assert frame.size == model.size and not different(frame, model)
            if fast:
                frame, _ = desktop.capture(target)
                assert frame.size == model.size and not different(frame, model)
            run("PrintWindow + RGB", lambda: print_window(target),
                lambda: print_window(target, fast), pump=True)
            run("PrintWindow+resize+blank", lambda: baseline_capture(target),
                lambda: desktop.capture(target), pump=True)
            for label, encode in (("JPEG", jpg), ("PNG", png)):
                run(f"Window to {label} + base64", lambda encode=encode: payload(baseline_capture(target), encode),
                    lambda encode=encode: payload(desktop.capture(target)[0], encode), pump=True)


if __name__ == "__main__":
    main()
