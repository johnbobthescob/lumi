"""Global activation chord and task-scoped takeover. Never store typed keys."""

import ctypes as c
import time
from ctypes import wintypes as w

from .desktop import TAG, UIA_FOCUS, user

PROC = c.WINFUNCTYPE(c.c_ssize_t, c.c_int, w.WPARAM, w.LPARAM)
user.SetWindowsHookExW.restype = w.HHOOK
user.SetWindowsHookExW.argtypes = [c.c_int, PROC, w.HINSTANCE, w.DWORD]
user.CallNextHookEx.restype = c.c_ssize_t
user.CallNextHookEx.argtypes = [w.HHOOK, c.c_int, w.WPARAM, w.LPARAM]
user.UnhookWindowsHookEx.argtypes = [w.HHOOK]


class ShiftCaps:
    """Reserve the chord without switching Caps Lock on. Pass all other keys through."""

    def __init__(self, hwnd):
        self.hwnd = hwnd
        self.pressed = False
        self.callback = PROC(self.event)
        self.handle = user.SetWindowsHookExW(13, self.callback, None, 0)

    def event(self, code, msg, ptr):
        if code >= 0 and w.DWORD.from_address(ptr).value == 20:
            if msg in (257, 261) and self.pressed:
                self.pressed = False
                return 1
            if msg == 256:
                if self.pressed:
                    return 1
                if user.GetAsyncKeyState(16) & 0x8000 and not any(
                    user.GetAsyncKeyState(vk) & 0x8000 for vk in (17, 18, 91, 92)
                ):
                    self.pressed = True
                    user.PostMessageW(self.hwnd, 0x312, 78, 0)
                    return 1
        return user.CallNextHookEx(None, code, msg, ptr)

    def clear(self):
        if self.handle:
            user.UnhookWindowsHookEx(self.handle)
            self.handle = None


class Interrupt:
    def __init__(self):
        self.hooks = []
        self.procs = []

    def clear(self):
        for handle in self.hooks:
            user.UnhookWindowsHookEx(handle)
        self.hooks.clear()
        self.procs.clear()

    def arm(self, stop, takeover=False):
        self.clear()
        self.cause = ""
        last = 0
        down = False

        @PROC
        def keyboard(code, msg, ptr):
            nonlocal last, down
            if code >= 0 and c.c_size_t.from_address(ptr + 16).value != TAG:
                if msg in (256, 260):
                    # UI Automation may synthesize an input while setting focus.
                    # Physical input and Escape always retain priority.
                    from_focus = (
                        UIA_FOCUS.is_set()
                        and w.DWORD.from_address(ptr + 8).value & 16
                        and w.DWORD.from_address(ptr).value != 27
                    )
                    if takeover and not from_focus:
                        self.cause = "Keyboard"
                        stop.set()
                    if w.DWORD.from_address(ptr).value == 27 and not down:
                        now = time.monotonic()
                        if now - last < 1:
                            self.cause = "Escape"
                            stop.set()
                        last = now
                        down = True
                elif msg in (257, 261) and w.DWORD.from_address(ptr).value == 27:
                    down = False
            return user.CallNextHookEx(None, code, msg, ptr)

        @PROC
        def mouse(code, msg, ptr):
            if (
                code >= 0
                and c.c_size_t.from_address(ptr + (24 if c.sizeof(c.c_void_p) == 8 else 20)).value != TAG
            ):
                if msg in (512, 513, 516, 519, 522, 526):
                    self.cause = f"Mouse {msg}"
                    stop.set()
            return user.CallNextHookEx(None, code, msg, ptr)

        self.procs = [keyboard, mouse]
        self.hooks = [user.SetWindowsHookExW(13, keyboard, None, 0)]
        if takeover:
            self.hooks.append(user.SetWindowsHookExW(14, mouse, None, 0))
        if not all(self.hooks):
            self.clear()
            raise RuntimeError("Windows couldn't enable emergency stop. Restart Windfall.")
