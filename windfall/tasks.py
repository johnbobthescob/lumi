"""Local queue. A due time makes a task available, never starts it."""

import builtins
import datetime as dt
import json
import re
import threading
import uuid
from typing import NamedTuple

from . import lanes, memory

_lock = threading.Lock()
_WHEN = r"(later|when you(?:['’]re| are) free|tomorrow morning|in (\d{1,4}) (minutes?|hours?|days?))"
_PREFIX = re.compile("^" + _WHEN + r"(?:[\s,:.!?–—-]+|$)", re.IGNORECASE)
_SUFFIX = re.compile(r"[\s,]+" + _WHEN + r"[.!?]*$", re.IGNORECASE)
OPEN = ("queued", "running")


def folder():
    return memory.folder()


def path():
    return folder() / "tasks.json"


class Request(NamedTuple):
    text: str
    lane: str | None
    after: dt.datetime | None


def parse(text, now=None):
    """Return None for ordinary speech. Free means eligible now, later in one hour."""
    now = now or dt.datetime.now()
    text = text.strip()
    address = lanes.ADDRESS.match(text)
    lane = None
    if address and (re.search(r"[,.:!?–—-]", address[0]) or _PREFIX.match(text[address.end():])):
        lane = address[1].title()
        text = text[address.end():]
    match = _PREFIX.match(text) or _SUFFIX.search(text)
    if not match:
        return None
    body = (text[:match.start()] + text[match.end():]).strip()
    if not body:
        return None
    phrase = match[1].casefold()
    if phrase == "later":
        due = now + dt.timedelta(hours=1)
    elif phrase == "tomorrow morning":
        due = (now + dt.timedelta(days=1)).replace(hour=9, minute=0, second=0, microsecond=0)
    elif match[2]:
        unit = match[3].lower().rstrip("s") + "s"
        due = now + dt.timedelta(**{unit: int(match[2])})
    else:
        due = now
    return Request(body, lane, due)


def _read():
    try:
        data = json.loads(path().read_text(encoding="utf-8"))
    except FileNotFoundError:
        return []
    if not isinstance(data, builtins.list):
        raise ValueError("Invalid task queue")  # noqa: TRY004 - malformed queue files consistently raise ValueError
    for row in data:
        if (not isinstance(row, dict) or row.get("state") not in (*OPEN, "done", "failed", "cancelled")
                or not all(isinstance(row.get(k), str) and row[k] for k in ("id", "text", "after"))
                or "lane" not in row or row["lane"] not in (None, *lanes.COLORS)):
            raise ValueError("Invalid task")
        dt.datetime.fromisoformat(row["after"])
    return data


def _save(rows):
    history = [r for r in rows if r["state"] not in OPEN][-100:]
    memory._write(path(), json.dumps(history + [r for r in rows if r["state"] in OPEN], indent=2))


def add(text, lane=None, after=None):
    text = text.strip()
    if not text or len(text) > 4000:
        raise ValueError("Enter a task of up to 4000 characters.")
    if lane is not None:
        lane = lane.title()
        if lane not in lanes.COLORS:
            raise ValueError("Choose Blue or Orange.")
    row = {"id": uuid.uuid4().hex, "text": text, "lane": lane, "state": "queued",
           "after": (after or dt.datetime.now()).isoformat()}
    with _lock:
        rows = _read()
        _save(rows + [row])
    return row


def list(history=False):
    with _lock:
        rows = _read()
    return rows if history else [r for r in rows if r["state"] in OPEN]


def next_for(lane, now=None):
    """Oldest eligible request for this lane, without claiming it."""
    now = now or dt.datetime.now()
    return next((r for r in list() if r["state"] == "queued" and r["lane"] in (None, lane)
                 and dt.datetime.fromisoformat(r["after"]).timestamp() <= now.timestamp()), None)


def _change(task_id, allowed, state):
    with _lock:
        rows = _read()
        for row in rows:
            if row["id"] == task_id and row["state"] in allowed:
                row["state"] = state
                _save(rows)
                return row
    return None


def start(task_id):
    """Explicit Start can bring a future task forward. Returns None if already claimed."""
    return _change(task_id, ("queued",), "running")


def requeue(task_id):
    """Return a claimed task to queued if launch was aborted before running."""
    return _change(task_id, ("running",), "queued")


def complete(task_id, ok=True):
    return _change(task_id, ("running",), "done" if ok else "failed")


def cancel(task_id):
    return _change(task_id, OPEN, "cancelled")


def recover():
    """Once at startup, before admitting work. Interruption never authorizes a retry."""
    with _lock:
        rows = _read()
        interrupted = [r for r in rows if r["state"] == "running"]
        if interrupted:
            for row in interrupted:
                row["state"] = "queued"
            _save(rows)
        return len(interrupted)


def summary():
    rows = list()
    if not rows:
        return "Your queue is empty."
    count = len(rows)
    first = rows[0]
    who = first["lane"] or "Any lane"
    return f"{count} task{'s' if count != 1 else ''}. {who}, {first['state']}: {first['text'][:120]}"
