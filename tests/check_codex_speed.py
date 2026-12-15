"""Opt-in Terra check (uses a few small turns, synthetic image only):
session warm-up, time to first streamed line, and cancelling a turn without losing memory."""

import threading
import time

from PIL import Image, ImageDraw

from windfall.codex import Conversation
from windfall.pilot import PROTOCOL
from windfall.providers import Stopped

img = Image.new("RGB", (1440, 810), "#dfe6ee")
d = ImageDraw.Draw(img)
d.rectangle((450, 220, 990, 570), fill="white", outline="#999")
d.text((470, 232), "Windfall Practice", fill="black")
d.rectangle((480, 300, 960, 338), outline="#777")
d.rectangle((480, 360, 615, 398), fill="#184dcf")
d.text((515, 373), "Add note", fill="white")

c = Conversation("gpt-6.1-terra", PROTOCOL)
t = time.perf_counter()
c.warm()
c.ready.wait(60)
assert not c.start_error, c.start_error
print(f"warm-up (runs while you talk): {time.perf_counter() - t:.2f}s")

req = 'New request from the user: "Type River 792 in the note field and add it"\nScreenshot is 1440x810. Foreground window: "python.exe • Windfall Practice"\nOpen windows (for switch): {"1": "Windfall Practice"}'
first = []
t = time.perf_counter()
out = c.ask(req, img, threading.Event(), on_text=lambda x: first.append(time.perf_counter() - t))
print(f"first request: first line {first[0]:.2f}s, done {time.perf_counter() - t:.2f}s")
print(out)
assert '"note"' in out.splitlines()[0]

stop = threading.Event()
t = time.perf_counter()
try:
    c.ask("New request from the user: \"Write a long poem about rivers, as many lines as you can\"", None, stop,
          on_text=lambda x: stop.set())
except Stopped:
    pass
print(f"interrupted mid-stream after {time.perf_counter() - t:.2f}s; conversation alive: {not c.closed.is_set()}")
assert not c.closed.is_set()
out = c.ask('New request from the user: "What number did I ask you to type earlier? Answer only."', None, threading.Event())
print(out)
assert "792" in out
print("PASS warm-up, streaming note, interrupt keeps memory")
c.close()
