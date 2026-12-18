"""Spoken routing and the active tasks. Only the emergency stop runs off the GUI thread."""

import re
import threading
from collections import OrderedDict
from dataclasses import dataclass
from typing import NamedTuple

COLORS = {"Blue": "#58b5ff", "Orange": "#ff9f43"}
PRIMARY = next(iter(COLORS))
ADDRESS = re.compile(r"(" + "|".join(COLORS) + r")(?=[\s,:.!?–—-]|$)[\s,:.!?–—-]*", re.IGNORECASE)
SEPARATE = re.compile(
    r"(?:also|meanwhile|at the same time|in another tab|new task|second agent)[\s,:.!?–—-]+(?=\w)", re.IGNORECASE
)

STOP_WORDS = {"stop", "stop it", "stop that", "cancel", "cancel that", "never mind", "nevermind", "wait stop",
              "stop listening", "end session", "that's enough", "enough"}
STOP_TAILS = {
    "now", "please", "it", "that", "this", "everything", "all", "working", "talking",
    "listening", "lumi", "windfall", "right now", "it now", "that now", "everything now",
    "doing that", "blue", "orange", "both",
}


def spoken(value):
    """Lower case words without punctuation: the finishing pass writes "Stop, stop."."""
    return " ".join(re.sub(r"[^\w\s']", " ", value).casefold().split()) if isinstance(value, str) else ""


def is_stop(value):
    said = spoken(value)
    words = said.split()
    if said in STOP_WORDS:
        return True
    if len(words) in (2, 3) and len(set(words)) == 1 and words[0] in STOP_WORDS:
        return True
    if words and words[0] in ("stop", "cancel"):
        tail = " ".join(words[1:])
        return tail in STOP_TAILS
    return False


class Route(NamedTuple):
    action: str
    name: str
    text: str


def route(text, active, browser):
    """Active names are in order of last address. Never turn a refused start into a correction."""
    text = text.strip()
    latest = next(reversed(active), PRIMARY)
    address = ADDRESS.match(text)
    if address and not re.search(r"[,:.!?–—-]", address[0]) and address[1].title() not in active:
        rest = text[address.end():]
        if rest and not is_stop(rest):
            address = None  # "orange juice recipes" is a request, not a name; "Orange, open X" is
    if not active and not address:
        return Route("start", PRIMARY, text)
    name = address[1].title() if address else latest
    if address:
        text = text[address.end():]
    if not text or is_stop(text):
        if name not in active:
            return Route("notice", latest, f"{name} is idle")
        return Route("stop" if text else "focus", name, text)
    separate = not address and active and SEPARATE.match(text)
    if separate:
        name = next((n for n in COLORS if n not in active), None)
        if not name:
            return Route("notice", latest, "All agents are busy")
        text = text[separate.end():]
    if name in active:
        return Route("steer", name, text)
    if not browser and name != PRIMARY:
        return Route("notice", latest, "Whole screen supports one agent")
    return Route("start", name, text)


@dataclass
class Lane:
    name: str
    task: object
    status: str = "Looking…"


class Lanes:
    """One interrupt target for the entire run, even as individual tasks come and go."""

    def __init__(self, browser=False):
        self.browser = browser
        self.active = OrderedDict()
        self.emergency = threading.Event()
        self._lock = threading.RLock()

    @property
    def latest(self):
        with self._lock:
            return next(reversed(self.active.values()), None)

    def find(self, stop):
        with self._lock:
            return next((lane for lane in self.active.values() if lane.task.stop is stop), None)

    def start(self, name, task):
        with self._lock:
            if name not in COLORS or name in self.active or (not self.browser and name != PRIMARY):
                raise ValueError("Lane unavailable")
            self.active[name] = Lane(name, task)
            if self.is_set():  # Esc may have arrived just as the second worker was starting.
                task.stop.set()

    def address(self, name):
        with self._lock:
            self.active.move_to_end(name)
            return self.active[name]

    def stop(self, name):
        with self._lock:
            lane = self.active[name]
            lane.task.stop.set()
            lane.status = "Stopping…"
            self.active.move_to_end(name, last=False)

    def remove(self, name):
        with self._lock:
            return self.active.pop(name, None)

    def clear(self):
        with self._lock:
            lanes = list(self.active.values())
            self.active.clear()
            return lanes

    def is_set(self):
        return self.emergency.is_set()

    def set(self):
        self.emergency.set()
        with self._lock:
            lanes = list(self.active.values())
        for lane in lanes:
            lane.task.stop.set()
