"""Hook-fed session board and opt-in, reversible CLI settings edits.

Codex notify appends one JSON argument to its command. Lifecycle hooks
for either CLI send JSON on stdin. Never open a supplied transcript path.
"""

import copy
import hashlib
import json
import os
import re
import threading
import time
import tomllib
from pathlib import Path, PureWindowsPath

from . import api
from .log import log, short
from .private import check_path

STATES = {
    "SessionStart": "idle",
    "UserPromptSubmit": "working",
    "PreToolUse": "working",
    "PostToolUse": "working",
    "PostToolUseFailure": "working",
    "SubagentStart": "working",
    "SubagentStop": "working",
    "PermissionRequest": "blocked",
    "Notification": "blocked",
    "Stop": "done",
    "SessionEnd": "ended",
    "Interrupt": "idle",
    "StopFailure": "idle",
}
PHRASES = {
    "idle": "is idle",
    "working": "is working",
    "blocked": "needs you",
    "done": "is done",
    "ended": "has ended",
    "failed": "failed",
    "cancelled": "was cancelled",
}


def _text(value):
    return short(value, 200) if isinstance(value, str) else ""


def describe(row):
    return f"{row['kind'].title()} in {row['project']} {PHRASES[row['state']]}"


class Board:
    """Times are Unix seconds. on_change(row) runs outside the lock on the caller's thread."""

    def __init__(self, on_change=None, ttl=4 * 3600, clock=time.time):
        self.on_change = on_change
        self.ttl = ttl
        self.clock = clock
        self._rows = {}
        self._lock = threading.Lock()

    def register(self, server):
        server.route("POST", "/hook/claude", lambda _, body: self.feed("claude", body))
        server.route("POST", "/hook/codex", lambda _, body: self.feed("codex", body))
        server.route("GET", "/agents", lambda *_: self.snapshot())

    def _expire(self, now):
        for key, row in list(self._rows.items()):
            if now - row["updated"] >= self.ttl:
                del self._rows[key]

    def build(self, kind, project, state, summary):
        """One row per project, independent of opt-in CLI hooks."""
        if state == "running":
            state = "working"
        with self._lock:
            now = self.clock()
            self._expire(now)
            key = ("build", project)
            history = self._rows.get(key, {}).get("history", [])
            row = self._rows[key] = {
                "kind": kind, "session_id": f"build:{project}", "project": project,
                "state": state, "since": now, "updated": now, "last_prompt": "",
                "last_message": _text(summary), "turn_id": "",
                "history": (history + [{"state": state, "at": now, "event": "Build"}])[-50:],
            }
        if self.on_change:
            try:
                self.on_change(copy.deepcopy(row))
            except Exception as exc:  # noqa: BLE001 - the UI may already be closing
                log.warning("Build notification failed (%s)", type(exc).__name__)

    def feed(self, kind, data):
        notify = kind == "codex" and data.get("type") == "agent-turn-complete"
        event = "Stop" if notify else data.get("hook_event_name")
        sid = data.get("thread-id" if notify else "session_id")
        if kind not in ("claude", "codex") or not isinstance(sid, str) or not 0 < len(sid) <= 256:
            raise ValueError("Missing session id")
        if not isinstance(event, str) or event not in STATES:
            return {"ignored": True}
        state = STATES[event]
        cwd = data.get("cwd")
        project = _text(PureWindowsPath(cwd).name) if isinstance(cwd, str) else ""
        inputs = data.get("input-messages")
        prompt = inputs[-1] if notify and isinstance(inputs, list) and inputs else data.get("prompt")
        message = data.get("last-assistant-message" if notify else "last_assistant_message")
        with self._lock:
            now = self.clock()
            self._expire(now)
            key = (kind, sid)
            row = self._rows.setdefault(
                key,
                {
                    "kind": kind,
                    "session_id": sid,
                    "project": "unknown",
                    "last_prompt": "",
                    "last_message": "",
                    "history": [],
                },
            )
            if event == "SubagentStop":
                state = row.get("state", "working")
            if event == "Notification" and data.get("notification_type") in ("auth_success", "idle_prompt"):
                state = row.get("state", "idle") if data["notification_type"] == "auth_success" else "idle"
            turn = _text(data.get("turn-id" if notify else "turn_id"))
            changed = state != row.get("state") or (notify and turn and turn != row.get("turn_id"))
            row.update(updated=now, project=project or row["project"], turn_id=turn or row.get("turn_id", ""))
            if _text(prompt):
                row["last_prompt"] = _text(prompt)
            if _text(message or data.get("message")):
                row["last_message"] = _text(message or data.get("message"))
            if changed:
                row.update(state=state, since=now)
                row["history"] = (row["history"] + [{"state": state, "at": now, "event": event}])[-50:]
                snapshot = copy.deepcopy(row)
        if changed and self.on_change:
            try:
                self.on_change(snapshot)
            except Exception as exc:  # noqa: BLE001 - hook delivery must stay independent of UI errors
                log.warning("Agent notification failed (%s)", type(exc).__name__)
        return {"ok": True}

    def snapshot(self):
        with self._lock:
            self._expire(self.clock())
            return copy.deepcopy(sorted(self._rows.values(), key=lambda row: -row["updated"]))

    def summary(self):
        lines = [describe(row) for row in self.snapshot() if row["state"] != "ended"]
        return ". ".join(lines) + "." if lines else "No live coding sessions."


def claude_path():
    return Path.home() / ".claude/settings.json"


def codex_path():
    return Path.home() / ".codex/config.toml"


def _read(path):
    check_path(path)
    try:
        return path.read_bytes()
    except FileNotFoundError:
        return b""


def _edit(path, old, new, apply):
    if new == old:
        return f"No change to {path}"
    if apply:
        check_path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        if _read(path) != old:
            raise ValueError("Settings changed. Try again.")
        if path.exists():
            backup = path.with_name(f"{path.name}.lumi.bak")
            api.atomic_write(backup, old, private=True)
            # Prune only timestamped backups generated by earlier Lumi versions.
            for prior in path.parent.glob(f"{path.name}.lumi-*.bak"):
                if re.fullmatch(re.escape(path.name) + r"\.lumi-\d+\.bak", prior.name):
                    check_path(prior)
                    prior.unlink()
        api.atomic_write(path, new)
    return f"{'Updated' if apply else 'Would update'} {path}"


def toml_block(name, body):
    marker = f"# Lumi {name}"
    digest = hashlib.sha256(body.encode()).hexdigest()
    return f"{marker} begin {digest}\n{body}{marker} end\n"


def toml_edit(path, name, body, apply=False, check=False, verify=None):
    """Only replace intact Lumi blocks. Validate the whole file before writing."""
    old = _read(path)
    text = old.decode("utf-8-sig")
    settings = tomllib.loads(text)
    marker = f"# Lumi {name}"
    pattern = rf"(?ms)^{re.escape(marker)} begin ([0-9a-f]+)\r?\n(.*?)^{re.escape(marker)} end(?:\r?\n|\Z)"
    match = re.search(pattern, text)
    if match:
        if hashlib.sha256(match[2].replace("\r\n", "\n").encode()).hexdigest() != match[1]:
            raise ValueError(f"The Lumi {name} configuration was edited. Please review {path}.")
        if verify and not verify(settings, match[2]):
            raise ValueError(f"Unrecognized Codex {name} hook. Please review {path}.")
        text = text[: match.start()] + text[match.end() :]
    elif marker + " begin" in text:
        raise ValueError(f"Invalid configuration marker in {path}")
    if check:
        return bool(match)
    if body is not None:
        if not match and (
            ("notify" in settings) if name == "notify" else "lumi" in settings.get("mcp_servers", {})
        ):
            raise ValueError(f"Existing Codex {name} in {path}. Refusing to overwrite it.")
        block = toml_block(name, body)
        if name == "notify":
            text = block + text
        else:
            text += ("" if not text or text.endswith("\n") else "\n") + block
    tomllib.loads(text)
    return _edit(path, old, text.encode(), apply)


# Interrupt runs synchronously even with async set. Only accept it on the endpoint.
_CLAUDE_EVENTS = tuple(event for event in STATES if event != "Interrupt")


def _curl(kind, port, legacy=False):
    if type(port) is not int or not 0 < port <= 65535:
        raise ValueError("Invalid port")
    curl = Path(os.environ["SystemRoot"]) / "System32/curl.exe"
    header = api.header_path().absolute()
    if legacy:
        header = header.parent.with_name("Windfall") / header.name
    return [
        str(curl),
        "-q",
        "-s",
        "-m",
        "2",
        "-X",
        "POST",
        f"http://127.0.0.1:{port}/hook/{kind}",
        "--noproxy",
        "*",
        "-o",
        "NUL",
        "-H",
        "@" + str(header),
    ]


def _group(port, legacy=False):
    command, *args = _curl("claude", port, legacy)
    args[1:1] = ["-A", "Windfall-Agent-Hook" if legacy else "Lumi-Agent-Hook"]
    return {"hooks": [{
        "type": "command", "command": command, "async": True, "timeout": 3,
        "args": [*args, "--data-binary", "@-"], "onFailure": "continue",
    }]}


def _managed_port(entry, kind="claude", legacy=False):
    """Only the loopback port can vary in a generated hook definition."""
    try:
        args = entry["hooks"][0]["args"] if kind == "claude" else entry
    except (KeyError, IndexError, TypeError):
        return None
    if not isinstance(args, list):
        return None
    for arg in args:
        match = re.fullmatch(rf"http://127\.0\.0\.1:(\d{{1,5}})/hook/{kind}", str(arg))
        if match and 0 < (port := int(match[1])) <= 65535:
            expected = _group(port, legacy) if kind == "claude" else _curl(kind, port, legacy) + ["--data-raw"]
            if entry == expected:
                return port
    return None


def _claude(port, apply=False, check=False):
    path = claude_path()
    old = _read(path)
    settings = json.loads(old.decode("utf-8-sig").strip() or "{}")
    if not isinstance(settings, dict) or not isinstance(settings.get("hooks", {}), dict):
        raise ValueError("Invalid Claude settings")  # noqa: TRY004
    hooks = settings.setdefault("hooks", {})
    if check:
        return all(any(map(_managed_port, hooks.get(event, []))) for event in _CLAUDE_EVENTS)
    before = copy.deepcopy(hooks)
    for event in _CLAUDE_EVENTS:
        groups = hooks.get(event, [])
        if not isinstance(groups, list):
            raise ValueError(f"Invalid Claude hooks for {event}")  # noqa: TRY004
        keep = [g for g in groups if not _managed_port(g)]
        if port:
            keep.append(_group(port))
        if keep:
            hooks[event] = keep
        elif groups:
            del hooks[event]
    if hooks == before:
        return _edit(path, old, old, apply)
    if not hooks:
        del settings["hooks"]
    return _edit(path, old, (json.dumps(settings, ensure_ascii=False, indent=2) + "\n").encode(), apply)


def _codex_notify(settings, block_text):
    block = tomllib.loads(block_text)
    return (
        list(block) == ["notify"]
        and block["notify"] == settings.get("notify")
        and bool(_managed_port(block["notify"], "codex"))
    )


def _hooks(kind, port=None, apply=False, check=False):
    if kind == "claude":
        return _claude(port, apply, check)
    if kind != "codex":
        raise ValueError("Choose claude or codex")
    args = _curl(kind, port) + ["--data-raw"] if port else None
    body = "notify = " + json.dumps(args, ensure_ascii=False) + "\n" if args else None
    return toml_edit(codex_path(), "notify", body, apply, check, verify=_codex_notify)


def installed(kind):
    return _hooks(kind, check=True)


def plan(kind, port=None, remove=False):
    target = None if remove else port or api.settings()["port"]
    change = _hooks(kind, target)
    if change.startswith("No change"):
        return change
    entry = "Claude lifecycle hooks" if kind == "claude" else "Codex notify"
    action = "remove" if remove else f"install or refresh on port {target}"
    return f"{change} ({entry}, {action}). Back up any existing file first."


def install(kind, port=None):
    return _hooks(kind, port or api.settings()["port"], apply=True)


def uninstall(kind):
    return _hooks(kind, apply=True)
