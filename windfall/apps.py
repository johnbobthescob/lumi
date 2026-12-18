"""Local launch intents. Only fixed executable paths, never shell input from speech or a model."""

import os
import re
import subprocess
import time
from pathlib import Path

import win32api
import win32gui as gui
import win32process

from .providers import check

# Friendly name, install path, possible top-level executable names.
APPS = {
    "brave": ("Brave", r"BraveSoftware\Brave-Browser\Application\brave.exe", {"brave.exe"}),
    "chrome": ("Chrome", r"Google\Chrome\Application\chrome.exe", {"chrome.exe"}),
    "edge": ("Edge", r"Microsoft\Edge\Application\msedge.exe", {"msedge.exe"}),
    "firefox": ("Firefox", r"Mozilla Firefox\firefox.exe", {"firefox.exe"}),
    "notepad": ("Notepad", r"System32\notepad.exe", {"notepad.exe"}),
    "calculator": ("Calculator", r"System32\calc.exe", {"calculatorapp.exe", "calculator.exe"}),
    "explorer": ("File Explorer", "explorer.exe", {"explorer.exe"}),
    "paint": ("Paint", r"System32\mspaint.exe", {"mspaint.exe"}),
    "code": ("VS Code", r"Microsoft VS Code\Code.exe", {"code.exe"}),
    "spotify": ("Spotify", r"Spotify\Spotify.exe", {"spotify.exe"}),
}
ALIASES = {
    "brave browser": "brave",
    "brave web browser": "brave",
    "google chrome": "chrome",
    "microsoft edge": "edge",
    "mozilla firefox": "firefox",
    "file explorer": "explorer",
    "windows explorer": "explorer",
    "vs code": "code",
    "visual studio code": "code",
    "calc": "calculator",
    "note pad": "notepad",
    "microsoft paint": "paint",
}


def normalize(text):
    text = " ".join(text.casefold().strip().strip(".,!? ").split())
    text = re.sub(r"^(?:(?:hey )?(?:lumi|windfall)[, ]+)?(?:(?:can|could|would) you )?(?:please )?", "", text)
    return re.sub(r"(?:,? for me)?(?:,? please)?$", "", text)


def app_name(text):
    match = re.fullmatch(
        r"(?:open(?: up)?|launch|start|bring up|switch to|go to) (?:the )?(.+?)(?: app)?", normalize(text)
    )
    if match:
        value = match[1]
        value = ALIASES.get(value, value)
        if value in APPS:
            return value


def executable(name):
    display, relative, _ = APPS[name]
    roots = (
        [Path(os.environ["SystemRoot"])]
        if name in ("explorer", "paint", "calculator", "notepad")
        else [
            Path(os.environ[k])
            for k in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA")
            if k in os.environ
        ]
    )
    if name == "code":
        roots.append(Path(os.environ["LOCALAPPDATA"]) / "Programs")
    if name == "spotify":
        roots.append(Path(os.environ["APPDATA"]))
    for root in roots:
        file = root / relative
        if file.is_file():
            return file
    raise RuntimeError(f"Can't find {display} in its standard Windows install folders.")


def process_path(pid):
    try:
        handle = win32api.OpenProcess(0x410, False, pid)
        try:
            return Path(win32process.GetModuleFileNameEx(handle, 0))
        finally:
            handle.Close()
    except (win32api.error, OSError):
        return None


def find_window(name):
    from .desktop import Target

    found = []

    def visit(h, _):
        if found or not gui.IsWindowVisible(h) or gui.GetWindowLong(h, -20) & 0x80:
            return
        try:
            pid = win32process.GetWindowThreadProcessId(h)[1]
            path = process_path(pid)
            if not path or path.name.lower() not in APPS[name][2]:
                return
            if name == "explorer" and gui.GetClassName(h) != "CabinetWClass":
                return
            title = gui.GetWindowText(h).strip()
            if title:
                found.append(Target(h, pid, title))
        except gui.error:
            pass

    gui.EnumWindows(visit, None)
    return found[0] if found else None


def launch(name, stop):
    from .desktop import focus

    check(stop)
    display = APPS[name][0]
    target = find_window(name)
    if not target:
        path = executable(name)
        check(stop)
        subprocess.Popen([str(path)], cwd=str(path.parent))
        deadline = time.monotonic() + 6
        while time.monotonic() < deadline and not target:
            stop.wait(0.08)
            check(stop)
            target = find_window(name)
        if not target:
            raise RuntimeError(f"Started {display}, but couldn't verify its window yet.")
    check(stop)
    if gui.IsIconic(target.hwnd):
        gui.ShowWindow(target.hwnd, 9)
    focus(target, stop)
    return target
