"""Named, local workspaces. Run save/load/plan/restore on a worker. Only restore acts."""

import ctypes
import datetime as dt
import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
from pathlib import Path, PureWindowsPath
from urllib.parse import unquote, urlsplit

from .log import log

EDITORS = {"code.exe": "Code", "cursor.exe": "Cursor"}
TERMINALS = {"windowsterminal.exe", "powershell.exe", "pwsh.exe"}
SYSTEM = {"dwm.exe", "sihost.exe", "shellexperiencehost.exe", "searchhost.exe", "lockapp.exe",
          "startmenuexperiencehost.exe", "applicationframehost.exe", "runtimebroker.exe",
          "systemsettings.exe", "securityhealthsystray.exe", "taskmgr.exe", "conhost.exe",
          "textinputhost.exe", "credentialuibroker.exe", "windfall.exe", "winlogon.exe"}


def _path(name):
    if not re.fullmatch(r"[\w -]{1,80}", name) or name.strip() != name or PureWindowsPath(name).is_reserved():
        raise ValueError("Use a workspace name with letters, numbers, spaces, underscores or hyphens.")
    return Path(os.environ.get("APPDATA", ".")) / "Windfall" / "workspaces" / f"{name}.json"


def _local(path):
    return isinstance(path, str) and bool(re.fullmatch(r'[A-Za-z]:[\\/][^:"<>|?*\x00-\x1f]*', path))


def _app(window):
    return PureWindowsPath(window["exe"]).name.casefold()


def _allowed(window):
    return (not window.get("elevated") and not window.get("system") and _local(window.get("exe"))
            and _app(window).endswith(".exe") and _app(window) not in SYSTEM)


def _editor_folder(app, title):
    storage = Path(os.environ.get("APPDATA", ".")) / EDITORS[app] / "User/globalStorage/storage.json"
    try:
        data = json.loads(storage.read_text(encoding="utf-8"))
        entries = (data.get("profileAssociations") or {}).get("workspaces") or {}
        uris = list(entries)
        state = data.get("windowsState") or {}
        for item in [state.get("lastActiveWindow"), *(state.get("openedWindows") or [])]:
            if isinstance(item, dict):
                uris.append(item.get("folder") or item.get("folderUri") or "")
        uris.extend((data.get("backupWorkspaces") or {}).get("folders") or [])
        parts = {part.casefold() for part in title.split(" - ")}
        matches = set()
        for uri in uris:
            if isinstance(uri, dict):
                uri = uri.get("folderUri", "")
            if not isinstance(uri, str) or not uri.startswith("file:///"):
                continue
            folder = unquote(urlsplit(uri).path[1:])
            if _local(folder) and Path(folder).name.casefold() in parts and Path(folder).is_dir():
                matches.add(Path(folder))
        if len(matches) == 1:
            return str(matches.pop())
    except (OSError, ValueError, TypeError, AttributeError):
        pass
    return ""


def _explorer_folders():
    import pythoncom
    from win32com.client import Dispatch

    result = {}
    pythoncom.CoInitialize()
    try:
        for window in Dispatch("Shell.Application").Windows():
            try:
                path = window.Document.Folder.Self.Path
                if _local(path):
                    result[int(window.HWND)] = path
            except Exception:  # noqa: BLE001, S112 - skip inaccessible Shell windows during enumeration
                continue
    except Exception:  # noqa: BLE001 - Explorer folder lookup is optional
        log.debug("Explorer folders unavailable")
    finally:
        pythoncom.CoUninitialize()
    return result


def _process_path(pid):
    """Fail closed for inaccessible, elevated and other users' processes."""
    import win32api
    import win32security as security

    process = win32api.OpenProcess(0x1000, False, pid)
    token = security.OpenProcessToken(process, 8)
    if security.GetTokenInformation(token, security.TokenElevation):
        return ""
    own = security.OpenProcessToken(win32api.GetCurrentProcess(), 8)
    if security.GetTokenInformation(token, security.TokenUser)[0] != security.GetTokenInformation(own, security.TokenUser)[0]:
        return ""
    size = ctypes.c_ulong(32768)
    buf = ctypes.create_unicode_buffer(size.value)
    if ctypes.windll.kernel32.QueryFullProcessImageNameW(ctypes.c_void_p(int(process)), 0, buf, ctypes.byref(size)):
        return buf.value
    return ""


class Windows:
    """The only desktop boundary. No command lines, browser URLs or history collected."""

    def windows(self):
        import win32api
        import win32gui as gui
        import win32process

        found = []

        def visit(hwnd, _):
            try:
                if not gui.IsWindowVisible(hwnd) or gui.GetWindowLong(hwnd, -20) & 0x80 or gui.GetWindow(hwnd, 4):
                    return
                pid = win32process.GetWindowThreadProcessId(hwnd)[1]
                if pid == os.getpid():
                    return
                title = gui.GetWindowText(hwnd).strip()
                cloaked = ctypes.c_ulong()
                ctypes.windll.dwmapi.DwmGetWindowAttribute(hwnd, 14, ctypes.byref(cloaked), 4)
                if not title or cloaked.value:
                    return
                exe = _process_path(pid)
                window = {"hwnd": hwnd, "pid": pid, "exe": exe, "title": title}
                if not _allowed(window):
                    return
                app = _app(window)
                if app == "explorer.exe" and gui.GetClassName(hwnd) not in ("CabinetWClass", "ExploreWClass"):
                    return
                monitor = win32api.GetMonitorInfo(win32api.MonitorFromWindow(hwnd, 2))["Device"]
                window.update(monitor=monitor, placement=gui.GetWindowPlacement(hwnd))
                if app in EDITORS:
                    window["folder"] = _editor_folder(app, title)
                found.append(window)
            except (OSError, win32api.error):
                pass

        gui.EnumWindows(visit, None)
        if any(_app(w) == "explorer.exe" for w in found):
            folders = _explorer_folders()
            for window in found:
                if _app(window) == "explorer.exe":
                    window["folder"] = folders.get(window["hwnd"], "")
        return found

    def open(self, window):
        exe, folder, app = window["exe"], window.get("folder"), _app(window)
        if app == "windowsterminal.exe":
            wt = shutil.which("wt.exe")
            if wt:
                exe = wt
        if not Path(exe).is_file():
            raise FileNotFoundError(exe)
        if folder and (not _local(folder) or not Path(folder).is_dir()):
            raise FileNotFoundError(folder)
        if folder and app == "explorer.exe":
            os.startfile(folder)
        elif folder and app in EDITORS:
            os.startfile(exe, arguments=subprocess.list2cmdline(["--new-window", folder]))
        elif folder and app in TERMINALS:
            if app == "windowsterminal.exe":
                os.startfile(exe, arguments=subprocess.list2cmdline(["-d", folder]))
            else:
                os.startfile(exe, cwd=folder)
        else:
            os.startfile(exe)

    def place(self, current, placement):
        import win32gui as gui
        import win32process

        hwnd = current["hwnd"]
        pid = win32process.GetWindowThreadProcessId(hwnd)[1]
        if pid != current["pid"] or _process_path(pid) != current["exe"]:
            raise RuntimeError("Window changed")
        flags, show, minimum, maximum, rect = placement
        mon_from_rect = ctypes.windll.user32.MonitorFromRect
        mon_from_rect.restype = ctypes.c_void_p
        if show not in (1, 2, 3) or not mon_from_rect((ctypes.c_long * 4)(*rect), 0):
            raise ValueError("Placement unavailable")
        gui.SetWindowPlacement(hwnd, (flags & 2, show, tuple(minimum), tuple(maximum), tuple(rect)))


def save(name="last", *, desktop=None, note="", automatic=False):
    path = _path(name)
    windows = [{k: v for k, v in w.items() if k in ("exe", "title", "monitor", "placement", "folder")}
               for w in (desktop or Windows()).windows() if _allowed(w)]
    if automatic and not windows:
        return None  # lock screen mustn't erase the last useful snapshot
    snapshot = {"version": 1, "saved": dt.datetime.now().isoformat(timespec="seconds"), "note": note, "windows": windows}
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        tmp = Path(f.name)
    try:
        tmp.write_text(json.dumps(snapshot, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)
    return snapshot


def load(name="last"):
    snapshot = json.loads(_path(name).read_text(encoding="utf-8"))
    if snapshot.get("version") != 1 or not isinstance(snapshot.get("windows"), list):
        raise ValueError("Unknown workspace format")
    return snapshot


_saving = threading.Lock()


def autosave(*, desktop=None):
    """Call once on the transition to idle or lock. Coalesce overlapping requests."""
    def worker():
        try:
            save(desktop=desktop, automatic=True)
        except Exception as exc:  # noqa: BLE001 - isolate failures in the autosave worker
            log.warning("Workspace autosave failed (%s)", type(exc).__name__)
        finally:
            _saving.release()

    if _saving.acquire(blocking=False):
        thread = threading.Thread(target=worker, name="Workspace", daemon=True)
        thread.start()
        return thread


def _same(a, b):
    return PureWindowsPath(a["exe"]) == PureWindowsPath(b["exe"])


def plan(snapshot, current=None, *, desktop=None):
    """Pure with supplied live windows. Reserve exact matches before app-only matches."""
    if current is None:
        current = (desktop or Windows()).windows()
    available = [w for w in current if _allowed(w)]
    actions = [{"action": "open" if _allowed(w) else "skip", "window": w} for w in snapshot["windows"]]
    for exact in (True, False):
        for item in actions:
            wanted = item["window"]
            if item["action"] != "open":
                continue
            for live in available:
                if not _same(wanted, live):
                    continue
                if wanted.get("folder"):
                    if PureWindowsPath(wanted["folder"]) != PureWindowsPath(live.get("folder") or ""):
                        continue
                elif exact and wanted["title"] != live["title"]:
                    continue
                item.update(action="already open", current=live)
                available.remove(live)
                break
    return actions


def restore(snapshot, *, desktop=None, timeout=5):
    """Explicit execution only. Return per-window results, including launches still pending."""
    desktop = desktop or Windows()
    before = desktop.windows()
    actions = plan(snapshot, before)
    old = {w["hwnd"] for w in before}
    pending = []
    for item in actions:
        if item["action"] == "open":
            try:
                desktop.open(item["window"])
                pending.append(item)
                item["result"] = "launched"
            except Exception as exc:  # noqa: BLE001 - keep restoring other apps if one launch fails
                item["result"] = "failed"
                log.warning("Workspace launch failed (%s)", type(exc).__name__)
    deadline = time.monotonic() + timeout
    while pending:
        fresh = [w for w in desktop.windows() if w["hwnd"] not in old]
        matches = plan({"windows": [i["window"] for i in pending]}, fresh)
        for item, match in zip(pending[:], matches):
            if "current" in match:
                item["current"] = match["current"]
                old.add(match["current"]["hwnd"])
                pending.remove(item)
        if time.monotonic() >= deadline:
            break
        if pending:
            time.sleep(0.2)
    for item in actions:
        if "current" in item:
            try:
                desktop.place(item["current"], item["window"]["placement"])
                item["result"] = "placed"
            except Exception as exc:  # noqa: BLE001 - placement can fail independently for each window
                item["result"] = "placement unavailable"
                log.debug("Workspace placement unavailable (%s)", type(exc).__name__)
    return actions
