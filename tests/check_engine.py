"""Live Windows check of the streaming engine with a scripted model.

Real screen capture and real mouse/keyboard input, but no network: the "model"
is a script that reads the practice pad through UI Automation. Touches only a
disposable practice pad and a Calculator window that it closes.
"""

import json
import os
import subprocess
import sys
import time
import uuid

from windfall import desktop as win
from windfall.pilot import Task
from windfall.providers import CODEX
from windfall.workspace import Desktop

title = "Windfall Practice · " + uuid.uuid4().hex[:6]
proc = subprocess.Popen([sys.executable, "-m", "windfall.practice"], env={**os.environ, "WINDFALL_PRACTICE_TITLE": title})
pad = None
for _ in range(80):
    pad = next((t for t in win.windows() if t.title == title), None)
    if pad:
        break
    time.sleep(0.1)
assert pad, "practice pad did not open"
time.sleep(0.4)


class Seen(Desktop):
    def observe(self, stop):
        self.view = super().observe(stop)
        return self.view


desk = Seen()


def to_image(view, sx, sy):
    l, t, r, b = view.rect
    w, h = view.image.size
    return int((sx - l) * w / (r - l)), int((sy - t) * h / (b - t))


def control(kind):
    root = win.auto.ControlFromHandle(pad.hwnd)
    return next(c for c in root.GetChildren() if c.ControlType == kind)


def centre(c):
    r = c.BoundingRectangle
    return (r.left + r.right) // 2, (r.top + r.bottom) // 2


class Script:
    primed = False

    def __init__(self, turns):
        self.turns = turns
        self.prompts = []
        self.aside = []

    def ask(self, prompt, image, stop, audio=None, on_text=None):
        self.prompts.append(prompt)
        with win.auto.UIAutomationInitializerInThread():
            lines = self.turns.pop(0)(desk.view)
        text = "\n".join(json.dumps(x) for x in lines)
        for i in range(0, len(text), 9):
            on_text(text[i : i + 9])
        return text


def find_window(view, name):
    return next(i for i, t in view.windows.items() if t.title == name)


def turn_switch(view):
    return [{"do": "switch", "window": find_window(view, title)}, {"say": "", "next": "look"}]


def turn_fill(view):
    assert win.gui.GetForegroundWindow() == pad.hwnd, "switch did not bring the pad forward"
    x, y = to_image(view, *centre(control(win.auto.ControlType.EditControl)))
    return [
        {"do": "click", "x": x, "y": y},
        {"do": "key", "keys": "ctrl+a"},
        {"do": "type", "text": "River 792 ✓"},
        {"do": "key", "keys": "enter"},
        {"say": "Added it.", "next": "look"},
    ]


def turn_verify(view):
    names = [c.Name for c in win.auto.ControlFromHandle(pad.hwnd).GetChildren()]
    ok = any("River 792 ✓" in n for n in names)
    return [{"say": "The status reads Added • River 792 ✓." if ok else "Not added: " + repr(names), "next": "done"}]


statuses = []
try:
    t0 = time.monotonic()
    chat = Script([turn_switch, turn_fill, turn_verify])
    task = Task("Add River 792 to the practice pad", CODEX, "scripted", conversation=chat)
    result = task.run(desk, lambda s, _: statuses.append(s), lambda *a: (_ for _ in ()).throw(AssertionError(a)))
    print(f"{time.monotonic() - t0:.1f}s", statuses, result, flush=True)
    assert result.verb == "done" and "Added" in result.message, result
    assert "switch" in chat.prompts[1] and "type" in chat.prompts[2]
    print("PASS switch, click, type, enter on practice pad", flush=True)

    # Find a control by name, then click it by id: pressed through UI
    # Automation, so the pointer never moves.
    def turn_find(view):
        return [{"do": "find", "text": "Add note"}, {"say": "", "next": "look"}]

    def turn_press(view):
        first = view.elements[0]
        assert first.name == "Add note", [e.name for e in view.elements[:3]]
        return [{"do": "click", "id": first.id}, {"say": "Pressed it.", "next": "look"}]

    def turn_pressed(view):
        names = [c.Name for c in win.auto.ControlFromHandle(pad.hwnd).GetChildren()]
        return [{"say": "Status: " + " | ".join(names[-1:]), "next": "done"}]

    t0 = time.monotonic()
    cursor = win.gui.GetCursorPos()
    chat = Script([turn_find, turn_press, turn_pressed])
    result = Task("press add note", CODEX, "scripted", conversation=chat, instant=False).run(
        desk, lambda s, _: None, None
    )
    print(f"{time.monotonic() - t0:.1f}s", result.message, flush=True)
    assert "found button 'Add note'" in chat.prompts[1], chat.prompts[1][:300]
    assert "pressed directly" in chat.prompts[2], chat.prompts[2][:300]
    assert "Added • First note" in result.message, result
    assert win.gui.GetCursorPos() == cursor, "the pointer moved"
    print("PASS find, then press by id without moving the pointer", flush=True)

    before = {t.hwnd for t in win.windows()}
    t0 = time.monotonic()

    def turn_open(view):
        return [{"do": "open", "app": "Calculator"}, {"say": "Opening Calculator.", "next": "look"}]

    def turn_check(view):
        return [{"say": view.title, "next": "done"}]

    chat = Script([turn_open, turn_check])
    task = Task("open calculator", CODEX, "scripted", conversation=chat, instant=False)
    result = task.run(desk, lambda s, _: None, None)
    fg = win.gui.GetForegroundWindow()
    print(f"{time.monotonic() - t0:.1f}s", result.message, chat.prompts[1].splitlines()[1][:160], flush=True)
    assert "calculator" in result.message.lower(), result
    print("PASS open via the Start menu index (model path)", flush=True)

    # Again, as an instant command: no model at all, and the open window is reused.
    t0 = time.monotonic()
    chat = Script([])
    result = Task("Open Calculator.", CODEX, "scripted", conversation=chat).run(desk, lambda s, _: None, None)
    print(f"{time.monotonic() - t0:.2f}s", result.message, flush=True)
    assert result.message == "Calculator is open." and not chat.prompts, result
    assert win.gui.GetForegroundWindow() == fg, "instant open did not reuse the Calculator window"
    if fg not in before and "calculator" in win.gui.GetWindowText(fg).lower():
        win.gui.PostMessage(fg, 16, 0, 0)
    print("PASS instant open reuses the window", flush=True)
finally:
    proc.terminate()
