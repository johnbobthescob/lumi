"""Local, speech-only reminders. parse/from_action are pure; add commits a Rule.

Call store functions on a worker (first read and mutations do file I/O).
feed takes {"event": "agent_state", "kind": "claude", ...}. Send transitions
for opens, returns, agents and CI, and samples for focus, idle and time.
Timestamps and cooldowns are in seconds, durations in minutes. No event
payload, including actual window titles, is written to disk.
"""

import datetime as dt
import json
import os
import re
import threading
import time
import uuid
from dataclasses import asdict, dataclass, replace
from pathlib import Path

from . import memory
from .log import log

APPS = {
    "terminal": ("windowsterminal", "powershell", "pwsh", "cmd", "wt"),
    "code": ("code", "cursor"),
    "browser": ("chrome", "msedge", "brave", "firefox"),
    "discord": ("discord", "discordptb", "discordcanary"),
    "slack": ("slack",),
    "teams": ("teams", "ms-teams"),
    "edge": ("msedge",),
    "outlook": ("outlook", "olk"),
    "notepad": ("notepad",),
    "spotify": ("spotify",),
}
ALIASES = {"windows terminal": "terminal", "vs code": "code", "visual studio code": "code",
           "vscode": "code", "microsoft edge": "edge", "google chrome": "chrome"}
_STATUS = {"failure": "failed", "fail": "failed", "error": "failed", "passed": "success",
           "succeeded": "success", "completed": "done", "finished": "done", "canceled": "cancelled"}
_FINISHED = {"done", "failed", "success", "cancelled", "timed_out", "skipped", "neutral"}


@dataclass(frozen=True)
class Rule:
    id: str
    text: str
    event: str
    when: dict
    mode: str
    cooldown: float
    created: float
    expires: float | None
    fired: tuple = ()

    def active(self, now):
        return (self.expires is None or now < self.expires) and (self.mode == "every" or not self.fired)


@dataclass(frozen=True)
class Firing:
    id: str
    text: str
    event: str
    at: float


def _line(value):
    if not isinstance(value, str) or not value.strip() or len(value) > 200 or not value.isprintable():
        raise ValueError("Expected one line of up to 200 characters.")
    return value.strip()


def _number(value):
    if type(value) not in (float, int) or not 0 <= value < 253402300800:
        raise ValueError("Expected a nonnegative number.")
    return value


def _timestamp(value):
    if isinstance(value, str):
        value = dt.datetime.fromisoformat(value)
    if isinstance(value, dt.datetime):
        try:
            value = value.timestamp()
        except (OSError, OverflowError) as exc:
            raise ValueError("Invalid reminder time.") from exc
    return _number(value)


def _condition(raw):
    if not isinstance(raw, dict) or not raw:
        raise ValueError("A reminder needs a when object.")
    keys = raw.keys()
    if "app" in keys and keys <= {"app", "title", "for_minutes"}:
        event = "app_focused" if "for_minutes" in keys else "app_opened"
    elif {"agent", "state"} <= keys <= {"agent", "state", "project"}:
        event = "agent_state"
    elif keys == {"ci", "status"}:
        event = "ci_status"
    elif keys == {"repo", "kind"}:
        event = "repo_event"
    elif keys == {"away_minutes"}:
        event = "user_returned"
    elif keys == {"idle_minutes"}:
        event = "idle"
    elif keys == {"time"}:
        return "time", {"time": _timestamp(raw["time"])}
    else:
        raise ValueError("Use one supported reminder condition.")
    when = {}
    for key, value in raw.items():
        if key.endswith("_minutes"):
            when[key] = _number(value)
        else:
            when[key] = _line(value).casefold()
    if "app" in when:
        app = when["app"].removesuffix(".exe")
        if not app or any(c in app for c in r'\/:*?"<>|'):
            raise ValueError("Expected an app name.")
        when["app"] = ALIASES.get(app, app)
    if "state" in when and when["state"] not in {"working", "blocked", "done"}:
        raise ValueError("Expected working, blocked or done.")
    if "status" in when:
        when["status"] = _STATUS.get(when["status"], when["status"])
        if when["status"] not in _FINISHED | {"queued", "running", "in_progress", "pending"}:
            raise ValueError("Unknown CI status.")
    return event, when


def from_action(body):
    """Validate a model action without touching the store. Raise ValueError on bad input."""
    if not isinstance(body, dict) or body.get("do", "remind") not in ("remind", "checkin"):
        raise ValueError("Expected a reminder.")
    if body.keys() - {"do", "note", "text", "when", "mode", "every", "cooldown", "expires", "confirm", "at"} or body.get("at"):
        raise ValueError("Use checkin for scheduled reminders and remind with when for context.")
    text = _line(body.get("note", body.get("text")))
    event, when = _condition(body.get("when"))
    every = body.get("every", False)
    mode = body.get("mode", "every" if every else "once")
    if type(every) is not bool or mode not in ("once", "every") or ("every" in body and every != (mode == "every")):
        raise ValueError("Use mode once or every.")
    cooldown = _number(body.get("cooldown", 300))
    created = time.time()
    expires = None if body.get("expires") is None else _timestamp(body["expires"])
    if expires is not None and expires <= created:
        raise ValueError("The reminder has already expired.")
    return Rule(uuid.uuid4().hex, text, event, when, mode, cooldown, created, expires)


_DURATION = r"(\d{1,5}|one|two|three|four|an?) (hours?|hrs?|minutes?|mins?)"
_NAME = r"[\w.-]+(?:/[\w.-]+)?"


def _minutes(amount, unit):
    words = {"one": 1, "a": 1, "an": 1, "two": 2, "three": 3, "four": 4}
    return (words.get(amount) or int(amount)) * (60 if unit.startswith("h") else 1)


def _spoken(condition):
    """Return a matcher and a default spoken message, or None for ambiguous conditions."""
    s = condition.casefold()
    m = re.fullmatch(r"i (?:next )?(?:open|launch|start) (?:the |my )?(.+?)(?: in (" + _NAME + r"))?", s)
    if m:
        app = ALIASES.get(m[1], m[1])
        if app not in APPS and not any(app in names for names in APPS.values()) and not re.fullmatch(r"[\w.-]+\.exe", app):
            return None
        when = {"app": app}
        if m[2]:
            when["title"] = m[2]
        return when, ""
    if re.fullmatch(r"i (?:get back|return)(?: to (?:my |the )?(?:pc|computer|desk))?|i(?:'m| am) back", s):
        return {"away_minutes": 0}, "Welcome back."
    m = re.fullmatch(r"i(?:'ve| have) been (coding|idle) for " + _DURATION, s)
    if m:
        minutes = _minutes(m[2], m[3])
        if m[1] == "idle":
            return {"idle_minutes": minutes}, ""
        return {"app": "code", "for_minutes": minutes}, "Time for a break."
    m = re.fullmatch(r"(claude|codex|cursor)(?: code)? (?:is |gets )?(done|finished|finishes|blocked|working)(?: (?:in|on) (" + _NAME + "))?", s)
    if m:
        state = "done" if m[2].startswith("finish") else m[2]
        when = {"agent": m[1], "state": state}
        if m[3]:
            when["project"] = m[3]
        return when, f"{m[1].title()} is {state}" + (f" in {m[3]}" if m[3] else "") + "."
    m = re.fullmatch(r"(?:the )?(ci|build) (?:is )?(finishes|finished|done|fails|failed|passes)(?: (?:on|in|for) (" + _NAME + "))?", s)
    if m:
        status = {"fails": "failed", "failed": "failed", "passes": "success"}.get(m[2], "done")
        name = "CI" if m[1] == "ci" else "The build"
        result = {"done": "finished", "failed": "failed", "success": "passed"}[status]
        return {"ci": m[3] or "*", "status": status}, f"{name} {result}" + (f" on {m[3]}" if m[3] else "") + "."
    return None


def parse(text):
    """Recognize a complete spoken request. Never save a partial match."""
    if not isinstance(text, str) or len(text) > 500 or not text.isprintable():
        return None
    text = re.sub(r"^please ", "", " ".join(text.split()), flags=re.IGNORECASE).rstrip(".!?").replace("’", "'")
    parts = re.split(r"\b(when|whenever|(?:the )?next time|every time) ", text, flags=re.IGNORECASE)
    if len(parts) != 3:
        return None
    before, cue, after = parts
    note = before.strip(" ,")
    if not note:
        split = re.split(r"[, ]+(?=(?:remind (?:me|them)|tell me|notify me|say|suggest)\b)", after, 1, flags=re.IGNORECASE)
        after, note = split[0], split[1] if len(split) == 2 else ""
    elif not re.match(r"(?:remind (?:me|them)|notify me|tell me|say|suggest)\b", note, re.IGNORECASE):
        return None
    match = _spoken(after.strip(" ,"))
    if not match:
        return None
    when, default = match
    note = re.sub(r"^(?:remind (?:me|them)|tell me|notify me|say)(?: to)?\b", "", note, flags=re.IGNORECASE).strip()
    if note.casefold() in ("", "so"):
        note = default
    elif re.fullmatch(r"suggest (?:a |a short )?break", note, re.IGNORECASE):
        note = "Time for a break."
    try:
        return from_action({"note": note, "when": when, "every": cue.casefold() in ("whenever", "every time")})
    except ValueError:
        return None


def _field(event, key):
    value = event.get(key)
    return value.strip().casefold() if isinstance(value, str) else ""


def _scope(expected, actual):
    return bool(actual) and (expected in ("*", actual) or expected == actual.rsplit("/", 1)[-1])


def _matches(when, event, now):
    if "app" in when:
        exe = _field(event, "exe").replace("\\", "/").rsplit("/", 1)[-1].removesuffix(".exe")
        app = when["app"]
        return (exe in APPS.get(app, (app,))
                and when.get("title", "") in _field(event, "title")
                and _number(event.get("minutes_in_app", 0)) >= when.get("for_minutes", 0))
    if "agent" in when:
        return (when["agent"] == (_field(event, "agent") or _field(event, "kind"))
                and when["state"] == _field(event, "state")
                and ("project" not in when or _scope(when["project"], _field(event, "project").replace("\\", "/"))))
    if "ci" in when:
        status = _field(event, "status")
        status = _STATUS.get(status, status)
        return _scope(when["ci"], _field(event, "repo")) and (
            status == when["status"] or (when["status"] == "done" and status in _FINISHED))
    if "repo" in when:
        return _scope(when["repo"], _field(event, "repo")) and when["kind"] == _field(event, "kind")
    if "idle_minutes" in when:
        return _number(event.get("minutes")) >= when["idle_minutes"]
    if "away_minutes" in when:
        return _number(event.get("away_minutes")) >= when["away_minutes"]
    return now >= when["time"]


def folder():
    return Path(os.environ.get("APPDATA", ".")) / "Windfall"


_lock = threading.Lock()
_path = None
_rules = []


def _decode(row):
    rule = Rule(**row)
    _line(rule.id)
    _line(rule.text)
    _number(rule.created)
    _number(rule.cooldown)
    if rule.expires is not None:
        _number(rule.expires)
    event, when = _condition(rule.when)
    if rule.event != event or rule.mode not in ("once", "every") or not isinstance(rule.fired, (list, tuple)):
        raise ValueError("Invalid reminder.")
    return replace(rule, when=when, fired=tuple(_number(t) for t in rule.fired))


def _load():
    global _path, _rules
    path = folder() / "triggers.json"
    if path != _path:
        try:
            rows = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(rows, list):
                raise TypeError("Expected a list of reminders.")
            rules = [_decode(row) for row in rows]
        except FileNotFoundError:
            rules = []
        except (ValueError, TypeError, RecursionError) as exc:
            log.warning("Could not read triggers.json, leaving it unchanged")
            raise ValueError("Invalid triggers.json.") from exc
        _rules, _path = rules, path
    return _rules


def _commit(rules):
    global _rules
    memory._write(_path, json.dumps([asdict(r) for r in rules], ensure_ascii=False, indent=2))
    _rules = rules


def add(rule):
    """Persist a validated rule. Re-submitting the same id is idempotent."""
    rule = _decode(asdict(rule))
    with _lock:
        rules = _load()
        if not any(r.id == rule.id for r in rules):
            _commit([*rules, rule])
    return rule.id


def feed(event):
    """Match in memory and persist all firings atomically before returning them."""
    if not isinstance(event, dict):
        return []
    name = event.get("event", event.get("type", event.get("kind")))
    try:
        now = _timestamp(event.get("now", time.time()))
        with _lock:
            rules = _load()
            hits = {}
            for r in rules:
                if r.event != name or not r.active(now) or now < r.created:
                    continue
                if r.fired and now - r.fired[-1] < r.cooldown:
                    continue
                if _matches(r.when, event, now):
                    hits[r.id] = replace(r, fired=(*r.fired[-31:], now))
            if hits:
                # Keep recent completed rules for history without scanning them forever.
                updated = [hits.get(r.id, r) for r in rules]
                active = [r for r in updated if r.active(now)]
                history = sorted((r for r in updated if not r.active(now)), key=lambda r: r.fired or (r.created,))
                _commit(active + history[-64:])
            return [Firing(r.id, r.text, r.event, now) for r in hits.values()]
    except ValueError:
        return []
    except OSError:
        log.warning("Could not access the reminder store")
        return []


def cancel(query):
    """Cancel one active reminder by id or unambiguous note substring."""
    if not isinstance(query, str) or not query.strip():
        return False
    query = query.strip().casefold()
    with _lock:
        now = time.time()
        rules = _load()
        active = [r for r in rules if r.active(now)]
        matches = [r for r in active if r.id == query] or [r for r in active if query in r.text.casefold()]
        if len(matches) != 1:
            return False
        _commit([r for r in rules if r.id != matches[0].id])
        return True


def _phrase(w):
    if "app" in w:
        app = w["app"] + (" in " + w["title"] if "title" in w else "")
        if "for_minutes" in w:
            return f"you've used {app} for {w['for_minutes']} minutes"
        return "you open " + app
    if "agent" in w:
        return f"{w['agent']} is {w['state']}" + (" in " + w["project"] if "project" in w else "")
    if "ci" in w:
        return "CI" + (" on " + w["ci"] if w["ci"] != "*" else "") + " reports " + w["status"]
    if "repo" in w:
        return f"there's a {w['kind']} event in {w['repo']}"
    if "away_minutes" in w:
        return "you return" + (f" after {w['away_minutes']} minutes" if w["away_minutes"] else "")
    if "idle_minutes" in w:
        return f"you've been idle for {w['idle_minutes']} minutes"
    return "it's " + dt.datetime.fromtimestamp(w["time"]).strftime("%d %B at %H:%M")


def describe():
    """A spoken summary of active rules."""
    with _lock:
        now = time.time()
        active = [r for r in _load() if r.active(now)]
    return " ".join(
        ("Whenever " if r.mode == "every" else "When ") + _phrase(r.when) + ", " + r.text.rstrip(".") + "."
        for r in active
    ) or "No active contextual reminders."
