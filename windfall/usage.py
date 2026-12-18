"""Local usage estimates. refresh() schedules disk work. All other public
functions use memory only. Token counts describe recorded activity, never a
conversion to plan percentages. Weeks start Monday in the local timezone.
"""

import json
import os
import re
import threading
import time
from copy import deepcopy
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path, PureWindowsPath

from .log import log

HOUR = 3600
WEEK = 168 * HOUR
FIELDS = ("input", "output", "cache_read", "cache_write", "total")


def _obj(value):
    return value if isinstance(value, dict) else {}


def _number(value):
    return type(value) in (int, float) and 0 <= value < 2**53


def _timestamp(value):
    if _number(value):
        return value if value < 32_503_680_000 else None
    if isinstance(value, str):
        try:
            return _timestamp(datetime.fromisoformat(value).timestamp())
        except (ValueError, OverflowError, OSError):
            pass
    return None


def _windows(data, observed):
    data = _obj(data)
    data = _obj(data.get("params", data.get("result", data)))
    bucket = _obj(_obj(data.get("rateLimitsByLimitId")).get("codex"))
    data = bucket or _obj(data.get("rateLimits", data.get("rate_limits", data)))
    if data.get("limitId", data.get("limit_id")) not in (None, "codex"):
        return
    for name in ("primary", "secondary"):
        window = _obj(data.get(name))
        used = window.get("usedPercent", window.get("used_percent"))
        minutes = window.get("windowDurationMins", window.get("window_minutes"))
        reset = _timestamp(window.get("resetsAt", window.get("resets_at")))
        if not _number(used) or used > 100:
            continue
        if not _number(minutes) or not 0 < minutes <= 525600:
            minutes = None
        yield (
            name,
            {
                "observed_at": observed,
                "used_percent": used,
                "window_minutes": minutes,
                "resets_at": reset,
            },
        )


def _project(window, now):
    observed = window["observed_at"]
    reset, minutes = window["resets_at"], window["window_minutes"]
    used = window["used_percent"]
    # An undated reset must never disable background work indefinitely.
    if now >= (reset or observed + (minutes or 60) * 60):
        return None
    rate = exhaustion = None
    if reset and minutes:
        elapsed = observed - (reset - minutes * 60)
        if elapsed >= 60 and used:
            rate = used * HOUR / elapsed
            eta = observed + (100 - used) * HOUR / rate
            if eta < reset:
                exhaustion = eta
    if used == 100:
        exhaustion = observed
    return dict(
        window,
        percent_per_hour=rate,
        projected_exhaustion_at=exhaustion,
        seconds_left=None if exhaustion is None else max(0, round(exhaustion - now)),
    )


def _tokens(data, codex):
    def count(key, camel=""):
        n = data.get(key, data.get(camel))
        return int(n) if _number(n) else 0

    incoming = count("input_tokens", "inputTokens")
    outgoing = count("output_tokens", "outputTokens")
    if codex:
        # Codex includes cached input and reasoning output in its counters.
        read = count("cached_input_tokens", "cachedInputTokens")
        return (
            max(0, incoming - read),
            outgoing,
            read,
            0,
            count("total_tokens", "totalTokens") or incoming + outgoing,
        )
    read = count("cache_read_input_tokens")
    write = count("cache_creation_input_tokens")
    if not write:
        write = sum(
            int(v) for v in _obj(data.get("cache_creation")).values() if _number(v)
        )
    return incoming, outgoing, read, write, incoming + outgoing + read + write


def _source(data):
    cwd = data.get("cwd")
    folder = PureWindowsPath(cwd).name.lower() if isinstance(cwd, str) else ""
    if data.get("originator") == "windfall" or re.fullmatch(
        r"windfall-(?:chat-)?[a-z0-9_]{8}", folder
    ):
        return "Windfall"
    return "Other" if folder or data.get("originator") else "Unknown"


def _model(value):
    return value[:128] if isinstance(value, str) and value else "Unknown"


@dataclass
class _Session:
    offset: int = 0
    inode: int = 0
    modified: int = 0
    model: str = "Unknown"
    source: str = "Unknown"
    previous: tuple | None = None
    events: list = field(default_factory=list)
    windows: dict = field(default_factory=dict)

    def codex(self, data, stamp, cutoff):
        kind = data.get("type")
        payload = _obj(data.get("payload"))
        if kind == "session_meta":
            self.source = _source(payload)
        if kind in ("session_meta", "turn_context"):
            self.model = _model(payload.get("model") or self.model)
        if kind != "event_msg" or payload.get("type") != "token_count":
            return
        if stamp and stamp >= cutoff:
            for name, window in _windows(payload.get("rate_limits"), stamp):
                if stamp >= self.windows.get(name, {}).get("observed_at", 0):
                    self.windows[name] = window
        info = _obj(payload.get("info"))
        total = _tokens(_obj(info.get("total_token_usage")), True)
        delta = _tokens(_obj(info.get("last_token_usage")), True)
        self.record(stamp, cutoff, total, delta)

    def record(self, stamp, cutoff, total, delta):
        if total[-1]:
            previous, self.previous = self.previous, total
            if previous and total[-1] >= previous[-1]:
                delta = tuple(max(0, a - b) for a, b in zip(total, previous))
            elif not delta[-1]:
                delta = total
        if stamp and stamp >= cutoff and delta[-1]:
            self.events.append((stamp, "Codex", self.model, self.source, delta, None))

    def claude(self, data, stamp, cutoff):
        if not stamp or stamp < cutoff or data.get("type") != "assistant":
            return
        msg = _obj(data.get("message"))
        counts = _tokens(_obj(msg.get("usage")), False)
        if counts[-1]:
            mid, rid = msg.get("id"), data.get("requestId")
            key = (
                (mid, rid if isinstance(rid, str) else "")
                if isinstance(mid, str) and mid
                else None
            )
            self.events.append(
                (
                    stamp,
                    "Claude Code",
                    _model(msg.get("model")),
                    _source(data),
                    counts,
                    key,
                )
            )

    def read(self, path, stat, codex, cutoff):
        if self.offset == stat.st_size and self.modified == stat.st_mtime_ns:
            return
        self.events = [event for event in self.events if event[0] >= cutoff]
        with path.open("rb") as stream:
            stream.seek(self.offset)
            while stream.tell() < stat.st_size:
                line = stream.readline()
                if not line.endswith(b"\n"):
                    break  # Writer is still appending this record.
                self.offset = stream.tell()
                if codex and not any(
                    tag in line
                    for tag in (b"token_count", b"session_meta", b"turn_context")
                ):
                    continue
                if not codex and b'"usage"' not in line:
                    continue
                try:
                    data = _obj(json.loads(line))
                except (ValueError, RecursionError):
                    continue
                stamp = _timestamp(data.get("timestamp"))
                (self.codex if codex else self.claude)(data, stamp, cutoff)
        self.modified = stat.st_mtime_ns


def _aggregate(events, now):
    today = datetime.fromtimestamp(now).replace(
        hour=0, minute=0, second=0, microsecond=0
    )
    starts = {
        "today": today.timestamp(),
        "week": (today - timedelta(days=today.weekday())).timestamp(),
        "five_hours": now - 5 * HOUR,
    }
    periods = {
        key: dict.fromkeys(FIELDS, 0) | {"models": {}, "sources": {}, "providers": {}}
        for key in starts
    }
    hourly = 0
    for stamp, provider, model, source, counts, _ in events:
        if stamp > now:
            continue
        if stamp >= now - HOUR:
            hourly += counts[-1]
        for period, start in starts.items():
            if stamp < start:
                continue
            row = periods[period]
            for name, count in zip(FIELDS, counts):
                row[name] += count
            for group, label in (
                ("models", model),
                ("sources", source),
                ("providers", provider),
            ):
                row[group][label] = row[group].get(label, 0) + counts[-1]
    return dict(periods, tokens_per_hour=hourly, scanned_at=now)


class Meter:
    def __init__(self):
        self._lock = threading.Lock()
        self._busy = threading.Lock()
        self._files = {}
        self._live = {}
        self._pending = []
        self._threads = {}
        self._disk = {}
        self._report = {}

    def observe_rate_limits(self, payload):
        """Accept app-server params, a full notification, read result or raw snapshot."""
        with self._lock:
            self._live.update(_windows(payload, time.time()))

    def observe_tokens(self, params, model=""):
        """Queue thread/tokenUsage/updated params from ephemeral conversations only."""
        thread = _obj(params).get("threadId")
        if not isinstance(thread, str) or not thread:
            return
        usage = _obj(params.get("tokenUsage"))
        total = _tokens(_obj(usage.get("total")), True)
        last = _tokens(_obj(usage.get("last")), True)
        if total[-1] or last[-1]:
            with self._lock:
                self._pending.append((time.time(), thread, _model(model), total, last))

    def refresh(self, wait=False):
        """Schedule one scan, coalescing concurrent requests. With wait=True, wait for it to finish."""
        if wait:
            if self._busy.acquire(blocking=False):
                self._run()
            else:
                with self._busy:
                    pass
            return
        if self._busy.acquire(blocking=False):
            threading.Thread(target=self._run, daemon=True, name="Usage").start()

    def _run(self):
        try:
            self._scan()
        except Exception as exc:  # noqa: BLE001 - Keep transcript contents and paths out of logs.
            log.warning("Usage scan failed (%s)", type(exc).__name__)
        finally:
            self._busy.release()

    def _scan(self):
        with self._lock:
            pending, self._pending = self._pending, []
            now = time.time()
        cutoff = now - WEEK
        for stamp, thread, model, total, last in pending:
            session = self._threads.setdefault(thread, _Session(source="Windfall"))
            session.model = model
            session.record(stamp, cutoff, total, last)
        roots = (
            (
                os.getenv("CODEX_HOME") or Path.home() / ".codex",
                "sessions",
                "rollout-*.jsonl",
            ),
            (
                os.getenv("CLAUDE_CONFIG_DIR") or Path.home() / ".claude",
                "projects",
                "*.jsonl",
            ),
        )
        files, windows, messages = {}, {}, {}
        events = []
        for home, folder, pattern in roots:
            root = Path(home).expanduser() / folder
            try:
                candidates = list(root.rglob(pattern)) if root.is_dir() else []
            except OSError:
                candidates = []
            for path in candidates:
                try:
                    if path.is_symlink() or not path.is_file():
                        continue
                    stat = path.stat()
                    if stat.st_mtime < cutoff:
                        continue
                    session = self._files.get(path)
                    if (
                        not session
                        or session.inode != stat.st_ino
                        or stat.st_size < session.offset
                        or (
                            stat.st_size == session.offset
                            and session.modified != stat.st_mtime_ns
                        )
                    ):
                        session = _Session(inode=stat.st_ino)
                    session.read(path, stat, folder == "sessions", cutoff)
                except OSError:
                    continue
                files[path] = session
                for name, window in session.windows.items():
                    if (
                        windows.get(name, {}).get("observed_at", 0)
                        < window["observed_at"]
                        <= now
                    ):
                        windows[name] = window
                for event in session.events:
                    key = event[-1]
                    if not key:
                        events.append(event)
                    elif key not in messages or messages[key][-2][-1] < event[-2][-1]:
                        messages[key] = (
                            event  # Partial Claude stream rows can repeat across files.
                        )
        self._files = files
        events.extend(messages.values())
        for thread, session in list(self._threads.items()):
            session.events = [event for event in session.events if event[0] >= cutoff]
            if not session.events:
                del self._threads[thread]
            events.extend(session.events)
        report = _aggregate(events, now)
        with self._lock:
            self._report, self._disk = report, windows

    def limits(self):
        now = time.time()
        with self._lock:
            latest = self._disk.copy()
            for name, item in self._live.items():
                if item["observed_at"] >= latest.get(name, {}).get("observed_at", 0):
                    latest[name] = item
        return {k: result for k, v in latest.items() if (result := _project(v, now))}

    def snapshot(self):
        with self._lock:
            report = self._report
        return dict(deepcopy(report), limits=self.limits())

    def badge(self):
        labels = [
            f"{_label(w, True)} {w['used_percent']:g}%" for w in self.limits().values()
        ]
        if labels:
            return "Codex " + " · ".join(labels)
        count = self._report.get("today", {}).get("total", 0)
        return f"{count:,} tokens today" if count else "Usage unavailable"

    def summary(self):
        lines = []
        for window in self.limits().values():
            line = f"You've used {window['used_percent']:g}% of your {_label(window)} Codex limit"
            if reset := window["resets_at"]:
                when = datetime.fromtimestamp(reset)
                day = (
                    ""
                    if when.date() == datetime.now().date()
                    else when.strftime(" on %A")
                )
                line += ". It resets at " + when.strftime("%I:%M %p").lstrip("0") + day
            lines.append(line + ".")
        if lines:
            return " ".join(lines)
        return f"{self.badge()}. I don't have current plan limits."


def _label(window, short=False):
    minutes = window["window_minutes"]
    if minutes == 10080:
        return "week" if short else "weekly"
    if minutes and minutes % 60 == 0:
        return f"{minutes / 60:g}" + ("h" if short else "-hour")
    if minutes:
        return f"{minutes:g}" + ("m" if short else "-minute")
    return "plan"


def advise(model_list, settings):
    """Pure policy. Pass catalog rows or IDs and client/model/speed/limits
    (from limits()). None means skip the background call, '' means CLI default.
    """
    client = settings.get("client", "Codex")
    model = settings.get("model", "")
    foreground = {"model": model, "speed": settings.get("speed", "Auto")}
    used = max(
        (
            n
            for w in _obj(settings.get("limits")).values()
            if _number(n := _obj(w).get("used_percent")) and n <= 100
        ),
        default=0,
    )
    if client == "Local only" or (client == "Codex" and used >= 85):
        return {"foreground": foreground, "background": None}
    if client == "Codex" and used >= 60:
        for row in model_list:
            slug = row[0] if isinstance(row, (list, tuple)) and row else row
            if isinstance(slug, str) and re.search(r"(^|-)(mini|nano)(-|$)", slug):
                model = slug
                break
    return {
        "foreground": foreground,
        "background": {"model": model, "speed": "Standard"},
    }


_meter = Meter()
refresh = _meter.refresh
observe_rate_limits = _meter.observe_rate_limits
observe_tokens = _meter.observe_tokens
limits = _meter.limits
snapshot = _meter.snapshot
summary = _meter.summary
badge = _meter.badge
