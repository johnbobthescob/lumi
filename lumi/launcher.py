"""Open installed apps the way Start does, without typing into Windows Search.

The index comes from Windows itself (`Get-StartApps`: the Start menu's own
list of installed apps, desktop and Store alike). Names spoken or written by
the model are only ever matched against that list; the launch target is the
Start menu's app id, never text from speech or a model.
"""

import json
import os
import re
import subprocess as sp
import threading
import time
from pathlib import Path

from .pilot import PROTECTED

HIDDEN = 0x08000000
REFRESH = 600  # seconds; apps installed meanwhile are picked up on the next miss
BLOCKED = re.compile(
    r"(^|[\\/])(cmd|powershell|pwsh|regedit|wt|windowsterminal|taskmgr|mmc|wscript|cscript|mshta|wsl|bash)\.exe$"
    r"|terminal|powershell|command prompt|registry|uninstall",
    re.I,
)

_lock = threading.Lock()
_refresh_lock = threading.Lock()
_apps = []
_loaded = None
_failed_at = None
FAIL_BACKOFF = 60  # seconds before retrying a failed PowerShell Get-StartApps read


def _powershell():
    return str(Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe")


def _read():
    out = sp.run(
        [_powershell(), "-NoProfile", "-NonInteractive", "-Command",
         "[Console]::OutputEncoding=[Text.Encoding]::UTF8; Get-StartApps | ConvertTo-Json -Compress"],
        capture_output=True, timeout=20, creationflags=HIDDEN, check=False,
    )
    data = json.loads(out.stdout.decode("utf-8", "replace") or "[]")
    if isinstance(data, dict):
        data = [data]
    apps = []
    for item in data:
        name, app_id = str(item.get("Name") or "").strip(), str(item.get("AppID") or "").strip()
        if not name or not app_id or app_id.lower().startswith(("http:", "https:")):
            continue
        if PROTECTED.search(name) or BLOCKED.search(name) or BLOCKED.search(app_id):
            continue
        apps.append((name, app_id))
    return apps


def refresh():
    """Load the index now. Safe to call from any thread."""
    global _apps, _loaded, _failed_at
    with _refresh_lock:
        now = time.monotonic()
        with _lock:
            if _loaded is not None and now - _loaded <= REFRESH:
                return
            if _failed_at is not None and now - _failed_at < FAIL_BACKOFF:
                return
        try:
            apps = _read()
        except (OSError, ValueError, sp.SubprocessError):
            with _lock:
                _failed_at = time.monotonic()
            return
        with _lock:
            _apps, _loaded, _failed_at = apps, time.monotonic(), None


def warm():
    threading.Thread(target=refresh, daemon=True).start()


def words(text):
    text = re.sub(r"[^\w+#]+", " ", text.casefold())
    return [w for w in text.split() if w not in ("the", "app", "application", "a", "my")]


def find(name, apps=None):
    """Return (name, app id) for an unambiguous match, else None."""
    if apps is None:
        now = time.monotonic()
        with _lock:
            stale = _loaded is None or now - _loaded > REFRESH
            backed_off = _failed_at is not None and now - _failed_at < FAIL_BACKOFF
        if stale and not backed_off:
            refresh()
        with _lock:
            apps = list(_apps)
    want = words(name)
    if not want:
        return None
    key = " ".join(want)
    exact = [a for a in apps if " ".join(words(a[0])) == key]
    if exact:
        return min(exact, key=lambda a: len(a[1]))
    # "spotify" -> "Spotify Premium"; "word" -> "Word"; never a mid-word match.
    ranked = []
    for app in apps:
        have = words(app[0])
        if have[: len(want)] == want:
            ranked.append((0, len(have), app))
        elif all(w in have for w in want):
            ranked.append((1, len(have), app))
    if not ranked:
        return None
    ranked.sort(key=lambda r: (r[0], r[1]))
    best = [r for r in ranked if r[:2] == ranked[0][:2]]
    if len({r[2][0].casefold() for r in best}) > 1:
        return None  # ambiguous: let Windows Search decide
    return ranked[0][2]


def exe_name(app_id):
    """brave.exe for a desktop app id that is a path, else ""."""
    tail = re.split(r"[\\/]", app_id)[-1].lower()
    return tail if tail.endswith(".exe") else ""


def start(app_id):
    os.startfile("shell:AppsFolder\\" + app_id)
