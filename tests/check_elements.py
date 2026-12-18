"""Live UIA checks on disposable windows only. No screen capture or input."""

import os
import statistics
import subprocess
import sys
import time
import uuid
from concurrent.futures import ThreadPoolExecutor

from windfall import desktop as win
from windfall.elements import snapshot, still_valid, table


def find(title):
    for _ in range(100):
        hwnd = win.gui.FindWindow(None, title)
        if hwnd and win.gui.IsWindowVisible(hwnd):
            time.sleep(0.5)
            return hwnd
        time.sleep(0.1)
    raise RuntimeError(f"{title} did not appear")


def measure(label, hwnd):
    rect = win.gui.GetWindowRect(hwnd)
    size = (rect[2] - rect[0]) // 2, (rect[3] - rect[1]) // 2
    times = []
    counts = []
    with ThreadPoolExecutor(1) as pool:
        for _ in range(20):
            start = time.perf_counter()
            elements = pool.submit(snapshot, hwnd, rect, size).result()
            times.append((time.perf_counter() - start) * 1000)
            counts.append(len(elements))
            time.sleep(0.03)
    print(
        f"{label} p50 {statistics.median(times):.2f} ms max {max(times):.2f} ms, "
        f"{counts.count(0)} empty, last {len(elements)} controls",
        flush=True,
    )
    assert elements, label
    return elements, rect, size


def practice():
    title = "Windfall Practice " + uuid.uuid4().hex
    proc = subprocess.Popen(
        [sys.executable, "-m", "windfall.practice"], env={**os.environ, "WINDFALL_PRACTICE_TITLE": title}
    )
    try:
        hwnd = find(title)
        elements, (l, t, r, b), (w, h) = measure("Practice", hwnd)
        prompt = table(elements)
        print(prompt, flush=True)
        controls = win.auto.ControlFromHandle(hwnd).GetChildren()
        for role, name in (("edit", "Note"), ("button", "Add note")):
            assert f'{role} "{name}"' in prompt
            element = next(e for e in elements if e.name == name and e.role == role)
            bounds = next(c.BoundingRectangle for c in controls if c.Name == name)
            x = (bounds.left + bounds.right) // 2
            y = (bounds.top + bounds.bottom) // 2
            assert element.centre == ((x - l) * w // (r - l), (y - t) * h // (b - t))
            assert still_valid(element, hwnd), name
    finally:
        proc.terminate()
        proc.wait()
    assert all(not still_valid(e, hwnd) for e in elements)


def calculator_windows():
    hwnd = 0
    while hwnd := win.gui.FindWindowEx(0, hwnd, None, "Calculator"):
        yield hwnd


def calculator():
    existing = set(calculator_windows())
    subprocess.Popen(["calc.exe"])
    for _ in range(100):
        hwnd = next(
            (h for h in calculator_windows() if h not in existing and win.gui.IsWindowVisible(h)), None
        )
        if hwnd:
            break
        time.sleep(0.1)
    else:
        raise RuntimeError("No new Calculator window appeared")
    time.sleep(2)
    try:
        elements, _, _ = measure("Calculator", hwnd)
        if len(elements) < 10:
            print("Limited Calculator UIA tree", [e.name for e in elements if e.role == "button"])
    finally:
        win.gui.PostMessage(hwnd, 0x0010, 0, 0)
        for _ in range(50):
            if not win.gui.IsWindow(hwnd) or not win.gui.IsWindowVisible(hwnd):
                break
            time.sleep(0.05)
        else:
            raise RuntimeError("Calculator did not close")


if __name__ == "__main__":
    practice()
    calculator()
