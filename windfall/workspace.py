"""The primary display. Capture locally while a task runs and send real input.

Safety here is narrow on purpose: never touch terminals, credential prompts or
password fields, and never act on our own windows. Everything else is fair game
so the model can actually get things done.
"""

import os
import threading
import time
from dataclasses import dataclass

import win32process
from comtypes import COMError
from PIL import ImageGrab, ImageStat

from . import desktop as win
from .apps import process_path
from .freefall.gate import diff_score, downscale, thumbnail
from .pilot import PROTECTED, Changed
from .providers import check

BROWSERS = {
    "brave.exe", "chrome.exe", "msedge.exe", "firefox.exe", "opera.exe", "vivaldi.exe",
    "arc.exe", "librewolf.exe", "zen.exe", "chromium.exe", "thorium.exe", "floorp.exe",
}
SEARCH_HOSTS = {"searchhost.exe", "searchapp.exe", "startmenuexperiencehost.exe", "searchui.exe"}
BLOCKED_PROCESSES = {
    "cmd.exe", "powershell.exe", "pwsh.exe", "regedit.exe", "windowsterminal.exe", "openconsole.exe",
    "taskmgr.exe", "mmc.exe", "conhost.exe", "credentialuibroker.exe", "consent.exe", "wscript.exe",
    "cscript.exe", "mshta.exe", "wsl.exe", "bash.exe",
}
EXTENDED = {33, 34, 35, 36, 37, 38, 39, 40, 45, 46, 91, 93}
VK = {
    "ctrl": 17, "alt": 18, "shift": 16, "win": 91, "enter": 13, "tab": 9, "escape": 27, "space": 32,
    "backspace": 8, "delete": 46, "insert": 45, "home": 36, "end": 35, "pageup": 33, "pagedown": 34,
    "up": 38, "down": 40, "left": 37, "right": 39, "printscreen": 44, "menu": 93, "playpause": 0xB3,
    "nexttrack": 0xB0, "prevtrack": 0xB1, "volumeup": 0xAF, "volumedown": 0xAE, "volumemute": 0xAD,
    "=": 0xBB, "-": 0xBD, "[": 0xDB, "]": 0xDD, ";": 0xBA, "'": 0xDE, ",": 0xBC, ".": 0xBE,
    "/": 0xBF, "\\": 0xDC, "`": 0xC0,
    **{f"f{i}": 0x6F + i for i in range(1, 13)},
}


@dataclass
class View:
    image: object
    rect: tuple
    hwnd: int
    title: str
    buttons: dict
    windows: dict
    position = win.Frame.position
    area = None
    full_size = None


@dataclass(frozen=True)
class Window:
    hwnd: int
    pid: int
    title: str
    minimized: bool = False


def belongs(hwnd):
    return win32process.GetWindowThreadProcessId(hwnd)[1]


def safe_window(hwnd):
    """Return (process name, title) or raise if the window must not be touched."""
    if not hwnd or not win.gui.IsWindow(hwnd):
        raise Changed("That window closed.")
    pid = belongs(hwnd)
    if pid == os.getpid():
        raise Changed("Windfall's own window is in the way.")
    path = process_path(pid)
    title = win.gui.GetWindowText(hwnd).strip()
    if (
        not path
        or win.gui.GetClassName(hwnd)
        in {"ConsoleWindowClass", "CASCADIA_HOSTING_WINDOW_CLASS", "Credential Dialog Xaml Host"}
        or path.name.lower() in BLOCKED_PROCESSES
        or title.casefold() == "run"
        or PROTECTED.search(title)
    ):
        raise RuntimeError("That's a terminal, credential prompt or system tool. I leave those to you.")
    return path.name.lower(), title


def describe(hwnd):
    try:
        app, title = safe_window(hwnd)
        return f"{app} • {title}" if title else app
    except Changed:
        return "Windfall (your assistant overlay)"
    except (RuntimeError, win.gui.error):
        return "a protected window (do not interact with it)"


def inside(rect, x, y):
    return rect[0] <= x < rect[2] and rect[1] <= y < rect[3]


def tap(vk, up=False):
    return win.key(vk, flags=(2 if up else 0) | (1 if vk in EXTENDED else 0))


def chord(*codes):
    win.send([tap(k) for k in codes] + [tap(k, True) for k in reversed(codes)])


def press(combo):
    chord(*(VK[k] if k in VK else ord(k.upper()) for k in combo.split("+")))


def type_line(text, stop, hwnd):
    data = text.encode("utf-16-le")
    for offset in range(0, len(data), 64):
        check(stop)
        if win.gui.GetForegroundWindow() != hwnd:
            raise RuntimeError("Focus moved while typing, so I stopped. Check the field.")
        events = []
        for i in range(offset, min(offset + 64, len(data)), 2):
            unit = int.from_bytes(data[i : i + 2], "little")
            events.extend([win.key(scan=unit, flags=4), win.key(scan=unit, flags=6)])
        win.send(events)
        stop.wait(0.004)


def pointer(x, y):
    ax = int((x - win.user.GetSystemMetrics(76) + 0.5) * 65536 / win.user.GetSystemMetrics(78))
    ay = int((y - win.user.GetSystemMetrics(77) + 0.5) * 65536 / win.user.GetSystemMetrics(79))
    if not (0 <= ax <= 65535 and 0 <= ay <= 65535):
        raise Changed("Display layout changed.")
    return win.mouse(0xC001, x=ax, y=ay)


def glide(xy, stop, steps=9):
    start = win.gui.GetCursorPos()
    for i in range(1, steps + 1):
        check(stop)
        p = i / steps
        p = p * p * (3 - 2 * p)
        win.send([pointer(*(round(a + (b - a) * p) for a, b in zip(start, xy)))])
        stop.wait(0.009)


def bring(hwnd, stop):
    """Bring a window forward, working around Windows' foreground lock."""
    if win.gui.IsIconic(hwnd):
        win.gui.ShowWindow(hwnd, 9)
    # Windows lets the process that sent the last input set the foreground.
    win.send([win.mouse(1)])
    try:
        win.gui.SetForegroundWindow(hwnd)
    except win.gui.error:
        pass
    for _ in range(20):
        if win.gui.GetForegroundWindow() == hwnd:
            return
        stop.wait(0.02)
    win.focus(win.Target(hwnd, belongs(hwnd), win.gui.GetWindowText(hwnd)), stop)


def list_windows(rect):
    found = []

    def collect(h, _):
        try:
            if not win.gui.IsWindowVisible(h) or win.gui.GetWindowLong(h, -20) & 0x80:
                return
            if win.user.GetAncestor(h, 3) != h or win.gui.GetWindow(h, 4):  # root owner, no owner
                return
            title = win.gui.GetWindowText(h).strip()
            cloaked = win.wt.DWORD()
            win.ct.windll.dwmapi.DwmGetWindowAttribute(h, 14, win.ct.byref(cloaked), 4)
            if not title or cloaked.value:
                return
            if win.gui.GetClassName(h) in {"Progman", "WorkerW", "Shell_TrayWnd", "Windows.UI.Core.CoreWindow"}:
                return
            mini = bool(win.gui.IsIconic(h))
            if not mini:
                l, t, r, b = win.gui.GetWindowRect(h)
                if not inside(rect, (l + r) // 2, (t + b) // 2):
                    return
            safe_window(h)
            found.append(Window(h, belongs(h), title, mini))
        except (RuntimeError, Changed, win.gui.error, OSError):
            pass

    win.gui.EnumWindows(collect, None)
    return {i: w for i, w in enumerate(found[:24], 1)}


class Desktop:
    def __init__(self):
        self.rect = (0, 0, win.user.GetSystemMetrics(0), win.user.GetSystemMetrics(1))
        self.end = threading.Event()
        self.latest = None
        self.lock = threading.Lock()
        self.sample_soon = threading.Event()

    def grab(self):
        image = ImageGrab.grab(bbox=self.rect, all_screens=False)
        if image.size != (self.rect[2] - self.rect[0], self.rect[3] - self.rect[1]):
            raise RuntimeError("The display changed size. Start a new session.")
        return downscale(image, 1440)

    def sample(self):
        with self.lock:
            image = self.grab()
            self.latest = (time.monotonic(), win.gui.GetForegroundWindow(), image)
            return self.latest

    def watch(self):
        # Capture only while settling. Idle otherwise, so the PC stays smooth
        # while the model thinks.
        while not self.end.is_set():
            if not self.sample_soon.wait(0.1):
                continue
            try:
                self.sample()
            except Exception:
                self.latest = None
                self.end.wait(0.05)

    def __enter__(self):
        self.thread = threading.Thread(target=self.watch, daemon=True)
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.end.set()
        self.sample_soon.set()
        self.thread.join(0.6)
        self.latest = None

    def windows(self):
        return list_windows(self.rect)

    def observe(self, stop):
        check(stop)
        cached = self.latest
        if not cached or time.monotonic() - cached[0] > 0.15 or cached[1] != win.gui.GetForegroundWindow():
            cached = self.sample()
        _, hwnd, image = cached
        if max(ImageStat.Stat(image.resize((64, 36))).stddev) < 2:
            raise RuntimeError("The screen is blank or locked.")
        return View(image, self.rect, hwnd, describe(hwnd), {}, self.windows())

    def foreground(self):
        hwnd = win.gui.GetForegroundWindow()
        app, _ = safe_window(hwnd)
        return hwnd, app

    def identify(self, view, act, stop):
        """Name what the action will touch. Raise if it must not happen."""
        check(stop)
        if act.verb == "switch":
            item = view.windows.get(act.number)
            if not item or not win.gui.IsWindow(item.hwnd):
                raise RuntimeError(f"There's no window {act.number}. Look again.")
            return item.title
        if act.verb == "open":
            return "Start search: " + act.text
        if act.point:
            labels = []
            for point in (act.point, act.end):
                if not point:
                    continue
                xy = view.position(point)
                if not inside(self.rect, *xy):
                    raise Changed("That point is off the screen.")
                safe_window(win.user.GetAncestor(win.gui.WindowFromPoint(xy), 2))
                try:
                    item = win.auto.ControlFromPoint(*xy)
                    labels.append(item.Name.strip()[:120] if item else "")
                except (OSError, COMError):
                    labels.append("")
            return " → ".join(labels)
        hwnd, app = self.foreground()
        if act.verb == "go":
            if app not in BROWSERS:
                raise RuntimeError("No browser is in front. Open or switch to one first.")
            return "Address bar"
        try:
            item = win.auto.GetFocusedControl()
        except (OSError, COMError):
            item = None
        if item and item.IsPassword and act.verb == "type":
            raise RuntimeError("That's a password field. The user must type it themselves.")
        name = item.Name.strip()[:150] if item else ""
        if act.verb == "type" and app == "explorer.exe" and "search" not in name.casefold():
            raise RuntimeError("Typing into Explorer's address bar is disabled. Use open or click instead.")
        return name

    def release(self, stop):
        # Wait briefly for the user to let go of modifiers/buttons (e.g. the
        # Shift + Caps Lock activation chord) so they don't merge with our input.
        for _ in range(25):
            if not any(win.user.GetAsyncKeyState(k) & 0x8000 for k in (16, 17, 18, 91, 92, 1, 2)):
                return
            stop.wait(0.04)
            check(stop)
        raise Changed("A key or mouse button is held down.")

    def execute(self, view, act, expected, stop):
        check(stop)
        self.release(stop)
        if act.verb == "switch":
            item = view.windows[act.number]
            try:
                bring(item.hwnd, stop)
            except RuntimeError as exc:
                raise Changed("Windows kept it in the background. Try clicking it on the taskbar.") from exc
            return "now in front"
        if act.verb == "open":
            return self.launch(act.text, stop)
        if act.verb == "go":
            hwnd, _ = self.foreground()
            press("ctrl+l")
            stop.wait(0.09)
            type_line(act.text, stop, hwnd)
            stop.wait(0.04)
            press("enter")
            return ""
        if act.verb == "type":
            type_line(act.text, stop, win.gui.GetForegroundWindow())
            return ""
        if act.verb == "key":
            if "win" not in act.text.split("+"):
                self.foreground()
            press(act.text)
            return ""
        xy = view.position(act.point)
        glide(xy, stop)
        if act.verb == "move":
            return ""
        check(stop)
        safe_window(win.user.GetAncestor(win.gui.WindowFromPoint(xy), 2))
        if act.verb == "drag":
            win.send([win.mouse(2)])
            try:
                stop.wait(0.05)
                glide(view.position(act.end), stop, 16)
                stop.wait(0.05)
            finally:
                win.send([win.mouse(4)])
        elif act.verb == "scroll":
            win.send([win.mouse(0x0800, act.number * 120)])
        elif act.verb == "right":
            win.send([win.mouse(8), win.mouse(16)])
        elif act.verb == "double":
            win.send([win.mouse(2), win.mouse(4)])
            stop.wait(0.05)
            win.send([win.mouse(2), win.mouse(4)])
        else:
            win.send([win.mouse(2), win.mouse(4)])
        return ""

    def launch(self, name, stop):
        before = win.gui.GetForegroundWindow()
        chord(91, 83)  # Win + S
        host = None
        for _ in range(40):
            stop.wait(0.05)
            check(stop)
            h = win.gui.GetForegroundWindow()
            try:
                if h and safe_window(h)[0] in SEARCH_HOSTS:
                    host = h
                    break
            except (RuntimeError, Changed):
                continue
        if not host:
            raise Changed("Windows search didn't open. Try the taskbar instead.")
        stop.wait(0.12)
        type_line(name, stop, host)
        stop.wait(0.65)  # let results populate
        check(stop)
        if win.gui.GetForegroundWindow() != host:
            raise Changed("Search closed before I could pick a result.")
        press("enter")
        began = time.monotonic()
        while time.monotonic() - began < 5:
            stop.wait(0.05)
            check(stop)
            h = win.gui.GetForegroundWindow()
            try:
                app, title = safe_window(h)
            except (RuntimeError, Changed, win.gui.error):
                continue
            # Single-instance apps (a running browser, Notepad tabs) may
            # reuse the window that was already in front.
            if app not in SEARCH_HOSTS and title and (h != before or time.monotonic() - began > 1.2):
                return f"now showing {app} • {title}"[:120]
        return "unconfirmed: the app may still be opening"

    def settle(self, stop, acted):
        """Wait for the screen to stop changing, using local frames only.

        Return as soon as two consecutive frames match. After launches and
        navigation, wait for the change to start (up to 0.45 s) before that.
        """
        slow = any(a.split()[0] in ("open", "go", "switch") or "enter" in a for a in acted)
        limit = 2.4 if slow else 1.0
        began = time.monotonic()
        self.sample_soon.set()
        try:
            self._settle(stop, began, limit, slow)
        finally:
            self.sample_soon.clear()

    def _settle(self, stop, began, limit, slow):
        last = None
        changed = False
        while time.monotonic() - began < limit:
            stop.wait(0.03)
            check(stop)
            latest = self.latest
            if not latest or latest[0] < began or (last and last[0] == latest[0]):
                continue
            thumb = thumbnail(latest[2])
            if last:
                if diff_score(last[1], thumb) >= 1.6:
                    changed = True
                elif changed or not slow or time.monotonic() - began > 0.45:
                    return
            last = latest[0], thumb
