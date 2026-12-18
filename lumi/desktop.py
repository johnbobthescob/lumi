"""Windows desktop boundary. All image coordinates are relative to one HWND."""

import ctypes as ct
import os
import threading
import time
from ctypes import wintypes as wt
from dataclasses import dataclass
from pathlib import Path

import uiautomation as auto
import win32api
import win32gui as gui
import win32process
import win32ui
from comtypes import COMError
from PIL import Image, ImageChops, ImageStat

from . import fast, native
from .freefall.gate import diff_score, thumbnail
from .plan import KEYS
from .providers import check

auto.Logger.SetLogFile("")
_SYSTEM32 = 0x00000800  # LOAD_LIBRARY_SEARCH_SYSTEM32
user = ct.WinDLL("user32", use_last_error=True, winmode=_SYSTEM32)
kernel32 = ct.WinDLL("kernel32", winmode=_SYSTEM32)
shell32 = ct.WinDLL("shell32", winmode=_SYSTEM32)
dwmapi = ct.WinDLL("dwmapi", winmode=_SYSTEM32)
user.GetAncestor.restype = wt.HWND
user.PrintWindow.argtypes = [wt.HWND, wt.HDC, wt.UINT]
TAG = 0x5A7D17E
# monotonic time of the user's last physical input while a task can pause for it
PHYSICAL = [0.0]
UIA_FOCUS = threading.Event()
SYSTEM = Path(os.environ["SystemRoot"]) / "System32"


@dataclass(frozen=True)
class Target:
    hwnd: int
    pid: int
    title: str

    def validate(self):
        if not gui.IsWindow(self.hwnd) or win32process.GetWindowThreadProcessId(self.hwnd)[1] != self.pid:
            raise RuntimeError("That window closed. Choose another window.")
        if not gui.IsWindowVisible(self.hwnd) or gui.IsIconic(self.hwnd):
            raise RuntimeError("Restore the selected window first.")
        if user.IsHungAppWindow(self.hwnd):
            raise RuntimeError("The selected window isn't responding.")
        return gui.GetWindowRect(self.hwnd)


class _LastInput(ct.Structure):
    _fields_ = [("cbSize", wt.UINT), ("dwTime", wt.DWORD)]


def idle_seconds():
    """Seconds since the user last touched the mouse or keyboard."""
    info = _LastInput(ct.sizeof(_LastInput), 0)
    if not user.GetLastInputInfo(ct.byref(info)):
        return 0.0
    return ((kernel32.GetTickCount() - info.dwTime) & 0xFFFFFFFF) / 1000


def do_not_disturb():
    """True while the user is presenting, locked, or has a fullscreen app in front."""
    state = ct.c_int(0)
    try:
        if shell32.SHQueryUserNotificationState(ct.byref(state)) == 0 and state.value in (1, 4):
            return True  # 1: locked or screen saver, 4: presentation mode
    except OSError:
        pass
    try:
        hwnd = gui.GetForegroundWindow()
        if not hwnd or gui.GetClassName(hwnd) in ("Progman", "WorkerW", "Shell_TrayWnd"):
            return False
        left, top, right, bottom = gui.GetWindowRect(hwnd)
        monitor = win32api.GetMonitorInfo(win32api.MonitorFromWindow(hwnd, 2))["Monitor"]
        # A maximized window stops at the taskbar; a fullscreen one covers it.
        return left <= monitor[0] and top <= monitor[1] and right >= monitor[2] and bottom >= monitor[3]
    except (gui.error, win32api.error, OSError):
        return False


def windows():
    result = []

    def collect(h, _):
        try:
            if not gui.IsWindowVisible(h) or gui.IsIconic(h) or gui.GetWindowLong(h, -20) & 0x80:
                return
            title = gui.GetWindowText(h).strip()
            pid = win32process.GetWindowThreadProcessId(h)[1]
            cloaked = wt.DWORD()
            dwmapi.DwmGetWindowAttribute(h, 14, ct.byref(cloaked), 4)
            if (
                title
                and not cloaked.value
                and pid != os.getpid()
                and gui.GetClassName(h)
                not in {
                    "Progman",
                    "WorkerW",
                    "Shell_TrayWnd",
                    "ConsoleWindowClass",
                    "CASCADIA_HOSTING_WINDOW_CLASS",
                    "Credential Dialog Xaml Host",
                    "Windows.UI.Core.CoreWindow",
                }
            ):
                result.append(Target(h, pid, title))
        except gui.error:
            pass

    gui.EnumWindows(collect, None)
    return result


def capture(target):
    h = target.hwnd
    rect = target.validate()
    left, top, right, bottom = rect
    w, hgt = right - left, bottom - top
    if min(w, hgt) < 32 or w * hgt > 32_000_000:
        raise RuntimeError("Resize the selected window before capture.")
    image = fast.capture_window(h, (w, hgt), 1440, _print_window)
    if target.validate() != rect:
        raise RuntimeError("The window moved. Try again.")
    if fast.is_blank(image, (100, 70)):
        raise RuntimeError("The window looks blank or protected. Pick another window.")
    return image, rect


def _print_window(h, w, hgt):
    handle = gui.GetWindowDC(h)
    src = mem = bmp = old = None
    try:
        src = win32ui.CreateDCFromHandle(handle)
        mem = src.CreateCompatibleDC()
        bmp = win32ui.CreateBitmap()
        bmp.CreateCompatibleBitmap(src, w, hgt)
        old = mem.SelectObject(bmp)
        if not user.PrintWindow(h, mem.GetSafeHdc(), 2):
            raise RuntimeError("This window cannot be captured.")
        image = Image.frombytes("RGB", (w, hgt), bmp.GetBitmapBits(True), "raw", "BGRX")
    finally:
        if old is not None:
            mem.SelectObject(old)
        if bmp:
            gui.DeleteObject(bmp.GetHandle())
        if mem:
            mem.DeleteDC()
        if src:
            src.DeleteDC()
        gui.ReleaseDC(h, handle)
    return image


@dataclass(frozen=True)
class Button:
    name: str
    x: int
    y: int
    identity: tuple


def controls(target, rect, size, stop):
    """Bounded traversal. Do not copy text fields, documents or their values."""
    left, top, right, bottom = rect
    root = auto.ControlFromHandle(target.hwnd)
    # Filter in the UIA provider so complex windows require fewer COM calls.
    client = auto.uiautomation._AutomationClient.instance().IUIAutomation
    secret = client.CreatePropertyCondition(auto.PropertyId.IsPasswordProperty, True)
    if root.Element.FindFirst(4, secret):
        raise RuntimeError("A password control is present. Choose a different window.")
    check(stop)
    condition = client.CreatePropertyCondition(
        auto.PropertyId.ControlTypeProperty, auto.ControlType.ButtonControl
    )
    found = root.Element.FindAll(4, condition)
    deadline = time.monotonic() + 1.5
    for i in range(min(found.Length, 80)):
        check(stop)
        if time.monotonic() > deadline:
            break
        item = auto.Control.CreateControlFromElement(found.GetElement(i))
        if not item.IsEnabled or item.IsOffscreen:
            continue
        r = item.BoundingRectangle
        x = int(((r.left + r.right) / 2 - left) * size[0] / (right - left))
        y = int(((r.top + r.bottom) / 2 - top) * size[1] / (bottom - top))
        name = item.Name.strip()
        if (
            name
            and len(name) <= 100
            and 0 <= x < size[0]
            and 0 <= y < size[1]
            and item.GetPattern(auto.PatternId.InvokePattern)
        ):
            yield Button(name, x, y, tuple(item.GetRuntimeId())), item


@dataclass
class Frame:
    target: Target
    image: Image.Image
    rect: tuple
    buttons: dict
    area: tuple | None = None
    full_size: tuple | None = None

    def crop(self, image):
        return image.crop(self.area) if self.area else image

    def position(self, point):
        x, y = point
        l, t, r, b = self.rect
        if self.area:
            x += self.area[0]
            y += self.area[1]
        w, h = self.full_size or self.image.size
        return l + int((r - l) * x / w), t + int((b - t) * y / h)


def observe(target, stop, region=None):
    check(stop)
    image, rect = capture(target)
    buttons = {i: b for i, (b, _) in enumerate(controls(target, rect, image.size, stop), 1)}
    check(stop)
    if region:
        size, area = region
        if size != image.size:
            raise RuntimeError("Window resized. Choose the area again.")
        return Frame(target, image.crop(area), rect, {}, area, size)
    return Frame(target, image, rect, buttons)


def unchanged(before, after, point):
    if before.size != after.size or diff_score(thumbnail(before), thumbnail(after)) > 4:
        return False
    if point:
        x, y = point
        box = (x - 24, y - 18, x + 24, y + 18)
        diff = ImageChops.difference(before.crop(box), after.crop(box))
        if max(ImageStat.Stat(diff).mean) > 7:
            return False
    return True


class Keyboard(ct.Structure):
    _fields_ = [
        ("vk", wt.WORD),
        ("scan", wt.WORD),
        ("flags", wt.DWORD),
        ("time", wt.DWORD),
        ("extra", ct.c_size_t),
    ]


class Mouse(ct.Structure):
    _fields_ = [
        ("x", wt.LONG),
        ("y", wt.LONG),
        ("data", wt.DWORD),
        ("flags", wt.DWORD),
        ("time", wt.DWORD),
        ("extra", ct.c_size_t),
    ]


class Payload(ct.Union):
    _fields_ = [("key", Keyboard), ("mouse", Mouse)]


class Input(ct.Structure):
    _anonymous_ = ("value",)
    _fields_ = [("type", wt.DWORD), ("value", Payload)]


def send(events):
    batch = (Input * len(events))(*events)
    if user.SendInput(len(events), batch, ct.sizeof(Input)) != len(events):
        raise RuntimeError("Windows blocked input. Use a non-elevated window.")


def key(vk=0, scan=0, flags=0):
    return Input(1, Payload(key=Keyboard(vk, scan, flags, 0, TAG)))


def mouse(flags, data=0, x=0, y=0):
    return Input(0, Payload(mouse=Mouse(x, y, data, flags, 0, TAG)))


def focus(target, stop=None):
    target.validate()
    try:
        gui.SetForegroundWindow(target.hwnd)
    except gui.error:
        pass
    for _ in range(15):
        if gui.GetForegroundWindow() == target.hwnd:
            return
        time.sleep(0.02)
    if stop:
        check(stop)
    target.validate()
    try:
        control = auto.ControlFromHandle(target.hwnd)
        UIA_FOCUS.set()
        if native.hooks():
            native.hooks().lumi_uia_focus(1)
        control.SetFocus()
    except (OSError, COMError):
        pass
    finally:
        UIA_FOCUS.clear()
        if native.hooks():
            native.hooks().lumi_uia_focus(0)
    for _ in range(15):
        if stop:
            check(stop)
        if gui.GetForegroundWindow() == target.hwnd:
            return
        time.sleep(0.02)
    raise RuntimeError("Windows kept the app in the background. Select it on the taskbar and retry.")


def require_focus(target, stop):
    check(stop)
    target.validate()
    if gui.GetForegroundWindow() != target.hwnd:
        raise RuntimeError("Focus changed. No further input sent.")


def execute(frame, step, stop):
    cmd = step.command
    verb, a = cmd.verb, cmd.args
    check(stop)
    if verb == "launch" and step.local:
        from .apps import launch

        return launch(a["app"], stop)
    target = frame.target
    if frame.area and verb not in ("click", "double", "scroll"):
        raise RuntimeError("Choose a whole window for this operation.")
    if frame.rect != target.validate():
        raise RuntimeError("Window moved since preview. Retry the task.")
    if verb == "window" and step.local:
        gui.ShowWindow(target.hwnd, {"maximize": 3, "restore": 9, "minimize": 6}[a["op"]])
        return
    if verb == "invoke":
        selected = frame.buttons[a["id"]]
        for button, item in controls(target, frame.rect, frame.image.size, stop):
            if button == selected:
                current, rect = capture(target)
                if rect != frame.rect or not unchanged(frame.image, current, step.point):
                    break
                pattern = item.GetPattern(auto.PatternId.InvokePattern)
                check(stop)
                if pattern and item.IsEnabled and item.Name.strip() == button.name:
                    if not pattern.Invoke(waitTime=0):
                        raise RuntimeError("The application declined that action.")
                    return
                break
        raise RuntimeError("The button changed. Request a new preview.")
    focus(target, stop)
    time.sleep(0.09)
    current, rect = capture(target)
    if rect != frame.rect or not unchanged(frame.image, frame.crop(current), step.point):
        raise RuntimeError("The window changed since preview. Retry to see the new state.")
    require_focus(target, stop)
    if any(user.GetAsyncKeyState(k) & 0x8000 for k in (16, 17, 18, 91, 92)):
        raise RuntimeError("Release the modifier keys and try again.")
    if verb in ("press", "type"):
        field = auto.GetFocusedControl()
        if not field or field.IsPassword or field.ProcessId != target.pid:
            raise RuntimeError("Cannot verify a safe input field in this window.")
        require_focus(target, stop)
        if verb == "type":
            if field.ControlType not in (
                auto.ControlType.EditControl,
                auto.ControlType.DocumentControl,
                auto.ControlType.ComboBoxControl,
            ):
                raise RuntimeError("Focus an editable field before typing.")
            encoded = a["text"].encode("utf-16-le")
            events = []
            for i in range(0, len(encoded), 2):
                unit = int.from_bytes(encoded[i : i + 2], "little")
                events.extend([key(scan=unit, flags=4), key(scan=unit, flags=6)])
            send(events)
        else:
            codes = [KEYS[k] for k in a["keys"]]
            send([key(k) for k in codes] + [key(k, flags=2) for k in reversed(codes)])
        return
    if verb not in ("click", "double", "scroll"):
        raise RuntimeError("Unknown input type.")
    x, y = frame.position(step.point)
    if user.GetAncestor(gui.WindowFromPoint((x, y)), 2) != target.hwnd:
        raise RuntimeError("Something covers the target. Uncover it and retry.")
    if verb != "scroll":
        item = auto.ControlFromPoint(x, y)
        if not item or item.IsPassword:
            raise RuntimeError("Protected or unknown control.")
    ax = int(((x - user.GetSystemMetrics(76)) + 0.5) * 65536 / user.GetSystemMetrics(78))
    ay = int(((y - user.GetSystemMetrics(77)) + 0.5) * 65536 / user.GetSystemMetrics(79))
    require_focus(target, stop)
    if (
        not (0 <= ax <= 65535 and 0 <= ay <= 65535)
        or user.GetAncestor(gui.WindowFromPoint((x, y)), 2) != target.hwnd
    ):
        raise RuntimeError("Target isn't visible on your display.")
    events = [mouse(0xC001, x=ax, y=ay)]
    if verb == "scroll":
        events.append(mouse(0x0800, a["dy"] * 120))
    else:
        events.extend([mouse(2), mouse(4)] * (2 if verb == "double" else 1))
    send(events)
