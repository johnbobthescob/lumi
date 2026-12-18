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
from PIL import ImageGrab

from . import desktop as win
from . import elements, launcher
from .apps import process_path
from .fast import downscale, is_blank, visibly_different
from .freefall.gate import diff_score, thumbnail
from .navigation import checked_url
from .pilot import (
    HARD_RISK,
    IDE_PROCESSES,
    PASSWORD_NAV_KEYS,
    PROTECTED,
    Changed,
    nav_only,
    plain_char,
    submitting_combo,
)
from .providers import check

_EXPLORER_ADDRESS_KEYS = frozenset({"alt+d", "ctrl+l", "f4"})

BROWSERS = {
    "brave.exe", "chrome.exe", "msedge.exe", "firefox.exe", "opera.exe", "vivaldi.exe",
    "arc.exe", "librewolf.exe", "zen.exe", "chromium.exe", "thorium.exe", "floorp.exe",
}
SEARCH_HOSTS = {"searchhost.exe", "searchapp.exe", "startmenuexperiencehost.exe", "searchui.exe"}
BLOCKED_PROCESSES = {
    "cmd.exe", "powershell.exe", "pwsh.exe", "regedit.exe", "windowsterminal.exe", "openconsole.exe",
    "taskmgr.exe", "mmc.exe", "conhost.exe", "credentialuibroker.exe", "consent.exe", "wscript.exe",
    "cscript.exe", "mshta.exe", "wsl.exe", "bash.exe", "wt.exe", "git-bash.exe", "mintty.exe",
    "wezterm-gui.exe", "alacritty.exe", "python.exe", "pythonw.exe", "python3.exe", "node.exe",
    "rundll32.exe", "msiexec.exe", "1password.exe", "bitwarden.exe", "keepass.exe", "keepassxc.exe",
} | SEARCH_HOSTS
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
    elements: tuple = ()
    position = win.Frame.position
    note = ""  # extra guidance for the model about where it is working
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
        raise Changed("Lumi's own window is in the way.")
    path = process_path(pid)
    title = win.gui.GetWindowText(hwnd).strip()
    if (
        not path
        or win.gui.GetClassName(hwnd)
        in {"ConsoleWindowClass", "CASCADIA_HOSTING_WINDOW_CLASS", "Credential Dialog Xaml Host"}
        or path.name.lower() in BLOCKED_PROCESSES
        or PROTECTED.search(path.stem)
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
        return "Lumi (your assistant overlay)"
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
            win.dwmapi.DwmGetWindowAttribute(h, 14, win.ct.byref(cloaked), 4)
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


MAX_ELEMENTS = 40


def centre_of(hwnd):
    l, t, r, b = win.gui.GetWindowRect(hwnd)
    return (l + r) // 2, (t + b) // 2


def move_onto(hwnd, rect):
    """Move a top-level window onto the display `rect` and maximise it there."""
    if inside(rect, *centre_of(hwnd)):
        return False
    if win.gui.IsIconic(hwnd) or win.user.IsZoomed(hwnd):
        win.gui.ShowWindow(hwnd, 9)  # restore first, or Windows keeps the old monitor
    l, t, r, b = rect
    win.gui.SetWindowPos(hwnd, 0, l + 40, t + 40, max(200, r - l - 80), max(150, b - t - 80), 0x14)
    win.gui.ShowWindow(hwnd, 3)
    return True


def _uia_prop(item, attr, default=""):
    try:
        value = getattr(item, attr, default)
        return default if value is None else value
    except (OSError, COMError):
        return default


def _control_info(item, hwnd=0, app="", title=""):
    if not item:
        raise RuntimeError("Cannot verify the target control.")
    name = str(_uia_prop(item, "Name")).strip()[:150]
    role = str(_uia_prop(item, "ControlTypeName") or _uia_prop(item, "ControlType"))
    auto_id = str(_uia_prop(item, "AutomationId")).strip()[:80]
    try:
        password = bool(getattr(item, "IsPassword", False))
    except (OSError, COMError) as exc:
        raise RuntimeError("Cannot verify the target control.") from exc
    rid = None
    get_rid = getattr(item, "GetRuntimeId", None)
    if callable(get_rid):
        try:
            raw = get_rid()
            rid = tuple(raw) if raw else None
        except (OSError, COMError, TypeError):
            rid = None
    return hwnd, app, title, name, role, auto_id, rid, password


class Desktop:
    allowed_hosts = frozenset()

    def __init__(self, ink=None, color="#7CF0B4", rect=None):
        self.ink = ink
        self.color = color
        main = (0, 0, win.user.GetSystemMetrics(0), win.user.GetSystemMetrics(1))
        self.rect = tuple(rect) if rect else main
        self.main = self.rect == main  # a second display needs a virtual-screen grab
        self.end = threading.Event()
        self.latest = None
        self.lock = threading.Lock()
        self.sample_soon = threading.Event()
        self.looked = time.monotonic()
        self.prefer = ""  # the last thing found; listed first in the next look
        self.lent = None  # the user's window while a keyboard step borrows focus
        self._pending = None
        self.target_process = ""

    def grab(self):
        image = ImageGrab.grab(bbox=self.rect, all_screens=not self.main)
        if image.size != (self.rect[2] - self.rect[0], self.rect[3] - self.rect[1]):
            raise RuntimeError("The display changed size. Start a new session.")
        return downscale(image, 1088)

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
            except Exception:  # noqa: BLE001 - sampling retries while the display changes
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

    def front(self, stop):
        """Give keyboard focus back to the user's app if Lumi holds it.

        The pill takes focus to receive voice dictation; keys sent then would
        land in Lumi itself. EnumWindows runs front to back and skips our
        own windows, so the first visible entry is the app the user was in.
        """
        hwnd = win.gui.GetForegroundWindow()
        if hwnd and belongs(hwnd) != os.getpid():
            return
        target = self.working_window()
        if target:
            bring(target, stop)

    def working_window(self):
        """The window Lumi works in: the one in front, or on a second
        display the topmost window there (the user may be busy on the main one)."""
        hwnd = win.gui.GetForegroundWindow()
        try:
            mine = hwnd and belongs(hwnd) != os.getpid() and inside(self.rect, *centre_of(hwnd))
        except win.gui.error:
            mine = False
        if mine or (self.main and hwnd and belongs(hwnd) != os.getpid()):
            return hwnd
        return next((w.hwnd for w in list_windows(self.rect).values() if not w.minimized), 0)

    def borrow(self, stop):
        """On a second display, take keyboard focus for a keyboard step.

        Windows has one keyboard focus. Lumi only acts after you have left
        the keyboard and mouse alone for a moment, takes focus for the step,
        and gives it back right after (see give_back).
        """
        if self.main:
            return
        hwnd = win.gui.GetForegroundWindow()
        target = self.working_window()
        if not target or hwnd == target:
            return
        if hwnd and belongs(hwnd) != os.getpid() and self.lent is None:
            self.lent = hwnd
        bring(target, stop)

    def give_back(self, stop):
        lent, self.lent = self.lent, None
        if lent and win.gui.IsWindow(lent) and win.gui.GetForegroundWindow() != lent:
            try:
                bring(lent, stop)
            except (RuntimeError, win.gui.error):
                pass  # Windows refused; the user's next click brings it back

    def touched(self):
        """True if the user used the mouse or keyboard since the last look."""
        return win.PHYSICAL[0] > self.looked

    def wait_for_user(self, stop, quiet=1.2):
        """Hold off until the user has left the mouse and keyboard alone."""
        while time.monotonic() - win.PHYSICAL[0] < quiet:
            stop.wait(0.05)
            check(stop)

    def observe(self, stop):
        check(stop)
        self.wait_for_user(stop)
        self.looked = time.monotonic()
        self.front(stop)
        cached = self.latest
        if not cached or time.monotonic() - cached[0] > 0.15 or cached[1] != win.gui.GetForegroundWindow():
            cached = self.sample()
        _, hwnd, image = cached
        if not self.main:
            hwnd = self.working_window()
        if is_blank(image):
            raise RuntimeError("The screen is blank or locked.")
        controls = ()
        try:
            if hwnd and belongs(hwnd) != os.getpid():
                controls = tuple(elements.snapshot(hwnd, self.rect, image.size, 0.12, self.prefer)[:MAX_ELEMENTS])
        except Exception:  # noqa: BLE001 - the table is optional; pixels still work
            controls = ()
        return View(image, self.rect, hwnd, describe(hwnd), {}, self.windows(), controls)

    def foreground(self):
        hwnd = win.gui.GetForegroundWindow()
        app, _ = safe_window(hwnd)
        return hwnd, app

    def _point_info(self, xy):
        if not inside(self.rect, *xy):
            raise Changed("That point is off the screen.")
        hwnd = win.user.GetAncestor(win.gui.WindowFromPoint(xy), 2)
        app, title = safe_window(hwnd)
        try:
            item = win.auto.ControlFromPoint(*xy)
        except (OSError, COMError) as exc:
            raise RuntimeError("Cannot verify the target control.") from exc
        if item is None:
            raise RuntimeError("Cannot verify the target control.")
        return _control_info(item, hwnd, app, title)

    def _focused_info(self):
        hwnd, app = self.foreground()
        try:
            title = win.gui.GetWindowText(hwnd).strip()
        except (win.gui.error, TypeError):
            title = ""
        try:
            item = win.auto.GetFocusedControl()
        except (OSError, COMError) as exc:
            raise RuntimeError("Cannot verify the focused control.") from exc
        if item is None:
            raise RuntimeError("Cannot verify the focused control.")
        return _control_info(item, hwnd, app, title)

    def _is_explorer_address(self, info):
        if info[1] != "explorer.exe":
            return False
        name = info[3].casefold()
        if "search" in name:
            return False
        role = info[4].casefold()
        auto_id = info[5].casefold()
        return (
            "address" in name
            or "address" in auto_id
            or "edit" in role
            or "combobox" in role
            or role in ("50004", "50003")
        )

    def _check_point_policy(self, act, infos):
        if act.verb not in ("right", "drag"):
            return
        for info in infos:
            if info[7]:
                raise RuntimeError("That's a password field. The user must type it themselves.")
            if self._is_explorer_address(info):
                raise RuntimeError("Explorer's address bar is disabled. Use open or click instead.")

    def _verify_point(self, view, act, expected, pending):
        cur = tuple(self._point_info(view.position(p)) for p in (act.point, act.end) if p)
        self._check_point_policy(act, cur)
        if pending is not None:
            if cur != pending:
                raise Changed("The target changed before clicking. Look again.")
        elif expected:
            label = " → ".join(info[3][:120] for info in cur)
            if label != expected:
                raise Changed("The target changed before clicking. Look again.")

    def _check_focus_policy(self, act, info):
        if info[7] and (act.verb == "type" or (act.verb in ("key", "keys") and not nav_only(act))):
            raise RuntimeError("That's a password field. The user must type it themselves.")
        if info[1] == "explorer.exe":
            if act.verb == "type" and "search" not in info[3].casefold():
                raise RuntimeError("Typing into Explorer's address bar is disabled. Use open or click instead.")
            if act.verb in ("key", "keys"):
                if _EXPLORER_ADDRESS_KEYS & set(act.text.split()):
                    raise RuntimeError("Explorer's address bar is disabled. Use open or click instead.")
                if "search" not in info[3].casefold() and not nav_only(act):
                    raise RuntimeError("Typing into Explorer's address bar is disabled. Use open or click instead.")

    def _verify_focus(self, act, expected, pending):
        info = self._focused_info()
        self._check_focus_policy(act, info)
        if pending is not None:
            if info != pending:
                raise Changed("Focus changed before keyboard input. Look again.")
        elif expected and info[3] != expected:
            raise Changed("Focus changed before keyboard input. Look again.")
        return info

    def identify(self, view, act, stop):
        """Name what the action will touch. Raise if it must not happen."""
        check(stop)
        self._pending = None
        self.target_process = ""
        if act.verb == "switch":
            item = view.windows.get(act.number)
            if not item or not win.gui.IsWindow(item.hwnd):
                raise RuntimeError(f"There's no window {act.number}. Look again.")
            return item.title
        if act.verb in ("draw", "find"):
            return ""
        if act.element is not None and not elements.still_valid(act.element, view.hwnd):
            raise Changed(f"Control #{act.element.id} moved or closed.")
        if act.verb == "open":
            entry = launcher.find(act.text)
            if not entry:
                raise RuntimeError("No exact match in installed apps.")
            return "Start menu: " + entry[0]
        if act.point:
            if act.verb in ("move", "scroll"):
                for p in (act.point, act.end):
                    if p:
                        xy = view.position(p)
                        if not inside(self.rect, *xy):
                            raise Changed("That point is off the screen.")
                        safe_window(win.user.GetAncestor(win.gui.WindowFromPoint(xy), 2))
                return ""
            infos = tuple(self._point_info(view.position(p)) for p in (act.point, act.end) if p)
            self._check_point_policy(act, infos)
            self._pending = (act, infos)
            self.target_process = next((i[1] for i in infos if i[1] in IDE_PROCESSES), infos[0][1] if infos else "")
            return " → ".join(info[3][:120] for info in infos)
        self.borrow(stop)
        self.front(stop)
        if act.verb == "go":
            _hwnd, app = self.foreground()
            self.target_process = app
            if app not in BROWSERS:
                raise RuntimeError("No browser is in front. Open or switch to one first.")
            return "Address bar"
        info = self._focused_info()
        self.target_process = info[1]
        self._check_focus_policy(act, info)
        self._pending = (act, info)
        return info[3]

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
        try:
            return self._execute(view, act, expected, stop)
        finally:
            if self.lent:
                self.give_back(stop)

    def _execute(self, view, act, expected, stop):
        check(stop)
        saved = getattr(self, "_pending", None)
        self._pending = None
        pending = saved[1] if saved and saved[0] == act else None
        self.release(stop)
        if act.verb == "switch":
            item = view.windows[act.number]
            try:
                bring(item.hwnd, stop)
            except RuntimeError as exc:
                raise Changed("Windows kept it in the background. Try clicking it on the taskbar.") from exc
            return "now in front"
        if act.verb == "draw":
            if not self.ink:
                raise RuntimeError("Drawing isn't available here.")
            shapes = []
            for shape in act.shapes:
                item = dict(shape)
                for kx, ky in (("x", "y"), ("x2", "y2")):
                    if kx in item:
                        item[kx], item[ky] = view.position((item[kx], item[ky]))
                if "w" in item:
                    x2, y2 = view.position((shape["x"] + shape["w"], shape["y"] + shape["h"]))
                    item["w"], item["h"] = x2 - item["x"], y2 - item["y"]
                if "r" in item:
                    item["r"] = view.position((shape["x"] + shape["r"], shape["y"]))[0] - item["x"]
                shapes.append(item)
            self.ink.draw(shapes, self.color, 8)
            return "shown to the user"
        if act.verb == "open":
            return self.launch(act.text, stop)
        if act.verb == "find":
            return self.find(view, act.text)
        if act.verb == "go":
            url = checked_url(act.text, self.allowed_hosts)
            hwnd, app = self.foreground()
            if app not in BROWSERS:
                raise Changed("The browser is no longer in front.")

            def _in_address_bar():
                try:
                    focused = win.auto.GetFocusedControl()
                    return focused is None or focused.ControlType in (
                        win.auto.ControlType.EditControl,
                        win.auto.ControlType.ComboBoxControl,
                    )
                except (OSError, COMError):
                    return True

            press("ctrl+l")
            stop.wait(0.14)
            # Some web apps intercept Ctrl+L, or a preceding Ctrl+T tab was still opening.
            # Fall back to Alt+D if focus did not land in an editable address bar.
            if not _in_address_bar():
                press("alt+d")
                stop.wait(0.14)
                if not _in_address_bar():
                    raise RuntimeError("Couldn't focus the browser's address bar. Try clicking it first.")
            type_line(url, stop, hwnd)
            stop.wait(0.06)
            press("enter")
            return ""
        if act.verb == "type":
            info = self._verify_focus(act, expected, pending)
            type_line(act.text, stop, info[0])
            return ""
        if act.verb == "key":
            self._verify_focus(act, expected, pending)
            press(act.text)
            if act.text in ("ctrl+t", "ctrl+l", "ctrl+n", "ctrl+shift+n", "ctrl+k", "ctrl+f", "alt+d", "f6"):
                stop.wait(0.15)
            return ""
        if act.verb == "keys":
            info = self._verify_focus(act, expected, pending)
            hwnd = info[0]
            combos = act.text.split()
            recheck = False
            for i, combo in enumerate(combos):
                check(stop)
                if self.touched():
                    raise Changed(f"You used the mouse or keyboard after {i} of {len(combos)} keys, so I paused.")
                if win.gui.GetForegroundWindow() != hwnd:
                    raise RuntimeError(f"Focus moved after {i} of {len(combos)} keys, so I stopped.")
                if i > 0 and (recheck or submitting_combo(combo)):
                    cur = self._focused_info()
                    if cur[7] and combo not in PASSWORD_NAV_KEYS:
                        raise RuntimeError("That's a password field. The user must type it themselves.")
                    if cur[1] == "explorer.exe":
                        if combo in _EXPLORER_ADDRESS_KEYS:
                            raise RuntimeError("Explorer's address bar is disabled. Use open or click instead.")
                        if "search" not in cur[3].casefold() and combo not in PASSWORD_NAV_KEYS:
                            raise RuntimeError("Typing into Explorer's address bar is disabled. Use open or click instead.")
                    if submitting_combo(combo) and cur != info:
                        raise Changed("Focus moved before submitting. Look again.")
                    if cur != info and combo not in PASSWORD_NAV_KEYS and (
                        PROTECTED.search(cur[3]) or HARD_RISK.search(cur[3])
                    ):
                        raise Changed("Focus moved to a sensitive control. Look again.")
                press(combo)
                if not plain_char(combo):
                    recheck = True
                if act.number and i < len(combos) - 1:
                    stop.wait(act.number / 1000)
            return ""
        if act.element is not None and not elements.still_valid(act.element, view.hwnd):
            raise Changed(f"Control #{act.element.id} moved or closed.")
        if act.verb == "click" and act.element is not None:
            note = self.press(view, act.element)
            if note:
                return note
        if act.verb in ("click", "double", "right", "drag"):
            self._verify_point(view, act, expected, pending)
        xy = view.position(act.point)
        glide(xy, stop)
        if act.verb == "move":
            return ""
        check(stop)
        safe_window(win.user.GetAncestor(win.gui.WindowFromPoint(xy), 2))
        if act.verb in ("click", "double", "right", "drag"):
            self._verify_point(view, act, expected, pending)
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

    def press(self, view, element):
        """Press a listed control in a desktop app without the mouse.

        Websites keep real mouse clicks: they look like a person to the page.
        """
        try:
            app, _ = safe_window(view.hwnd)
        except (Changed, win.gui.error):
            return None
        if app in BROWSERS:
            return None
        return elements.press(element, view.hwnd)

    def find(self, view, text):
        hwnd = view.hwnd
        if not hwnd or belongs(hwnd) == os.getpid():
            raise RuntimeError("No app window is in front to search.")
        safe_window(hwnd)
        found = elements.find(hwnd, text)
        if not found:
            self.prefer = ""
            raise RuntimeError(f"Nothing named {text!r} in this window. Try other words, or scroll and look.")
        role, name, away, scrolled = found
        self.prefer = name
        where = "scrolled it into view" if scrolled else ("it is out of view; scroll to it" if away else "it is on screen")
        return f"found {role} {name!r}; {where}"

    def launch(self, name, stop):
        entry = launcher.find(name)
        if not entry:
            raise RuntimeError("No exact match in installed apps.")
        try:
            return self.launch_indexed(*entry, stop)
        except OSError as exc:
            raise RuntimeError("Windows couldn't open that app.") from exc

    def launch_indexed(self, label, app_id, stop):
        """Focus the app if it is already open, else start it from the Start menu index."""
        exe = launcher.exe_name(app_id)
        want = label.casefold()
        first = (launcher.words(label) or [""])[0]
        windows = list_windows(self.rect)
        for item in windows.values():
            proc = process_path(item.pid)
            pname = proc.name.lower() if proc else ""
            title = item.title.casefold()
            stem = pname[:-4]
            if (
                (exe and pname == exe)
                or (stem and (stem == "".join(launcher.words(label)) or (len(first) >= 4 and stem == first)))
                or (pname == "applicationframehost.exe" and (title == want or title.startswith(want + " ")))
            ):
                bring(item.hwnd, stop)
                return f"switched to the open {label} window"
        before = {w.hwnd for w in windows.values()}
        launcher.start(app_id)
        began = time.monotonic()
        while time.monotonic() - began < 6:
            stop.wait(0.05)
            check(stop)
            h = win.gui.GetForegroundWindow()
            try:
                app, title = safe_window(h)
            except (RuntimeError, Changed, win.gui.error):
                continue
            if app in SEARCH_HOSTS or not title:
                continue
            if h not in before or (exe and app == exe) or title.casefold().startswith(want):
                return self.arrived(h, f"now showing {app} • {title}")
        return "unconfirmed: the app may still be opening"

    def arrived(self, hwnd, note):
        """An app opened. On a second display, bring its window over to Lumi's screen."""
        if not self.main:
            try:
                if move_onto(hwnd, self.rect):
                    note += " (moved onto Lumi's screen)"
            except win.gui.error:
                pass
        return note[:140]

    def baseline(self):
        """A fresh frame to compare against after a click or Enter."""
        try:
            return self.sample()[2]
        except Exception:  # noqa: BLE001 - no baseline means no check
            return None

    def reacted(self, before, stop, wait=1.0):
        """True as soon as the screen visibly differs from `before`; False if
        nothing changed within `wait` seconds (the click or Enter did nothing).

        Sensitive on purpose: a ticked box or a moved caret counts, so a
        False really means nothing happened. Our pill and border are excluded
        from capture, so they never count as a change.
        """
        began = time.monotonic()
        self.sample_soon.set()
        try:
            while time.monotonic() - began < wait:
                stop.wait(0.04)
                check(stop)
                latest = self.latest
                if latest and latest[0] >= began and visibly_different(before, latest[2]):
                    return True
            latest = self.latest
            return bool(latest and visibly_different(before, latest[2]))
        finally:
            self.sample_soon.clear()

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
