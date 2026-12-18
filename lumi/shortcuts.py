"""Global activation chord and task-scoped takeover. Never store typed keys."""

import ctypes as c
import threading
import time
from ctypes import wintypes as w

from . import native
from .desktop import PHYSICAL, TAG, UIA_FOCUS, user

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
        self.lib = native.hooks()
        if self.lib:
            # The Rust hook thread posts WM_HOTKEY(78) to hwnd, like the Python hook.
            self.handle = bool(self.lib.lumi_start(hwnd, TAG))
            if self.handle:
                self.lib.lumi_chord(1)
            return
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
        if self.handle and self.lib:
            self.lib.lumi_chord(0)
        elif self.handle:
            user.UnhookWindowsHookEx(self.handle)
        self.handle = None


class Interrupt:
    def __init__(self):
        self.hooks = []
        self.procs = []
        self.watching = None
        self.cause = ""

    def clear(self):
        for handle in self.hooks:
            if handle:
                user.UnhookWindowsHookEx(handle)
        self.hooks.clear()
        self.procs.clear()
        if self.watching:
            self.watching.set()
            self.watching = None
            lib = native.hooks()
            if lib:
                lib.lumi_watch_mouse(0)

    def arm(self, stop, takeover=False, soft=False):
        """Esc twice always stops. With takeover, other input stops the task,
        or with soft, only pauses it (the agent waits, then looks again)."""
        self.clear()
        self.cause = ""
        lib = native.hooks()
        if lib:
            if not lib.lumi_start(0, TAG):
                raise RuntimeError("Windows couldn't enable emergency stop. Restart Lumi.")
            self.watch(lib, stop, takeover, soft)
            return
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
                    if takeover and not from_focus and w.DWORD.from_address(ptr).value != 27:
                        if soft:
                            PHYSICAL[0] = time.monotonic()
                        else:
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
                    if soft:
                        PHYSICAL[0] = time.monotonic()
                    else:
                        self.cause = f"Mouse {msg}"
                        stop.set()
            return user.CallNextHookEx(None, code, msg, ptr)

        self.procs = [keyboard, mouse]
        self.hooks = [user.SetWindowsHookExW(13, keyboard, None, 0)]
        if takeover:
            self.hooks.append(user.SetWindowsHookExW(14, mouse, None, 0))
        if not all(self.hooks):
            self.clear()
            raise RuntimeError("Windows couldn't enable emergency stop. Restart Lumi.")

    def watch(self, lib, stop, takeover, soft):
        """Read the Rust hook's counters every 20 ms. Nothing here runs inside a hook."""
        done = self.watching = threading.Event()
        lib.lumi_watch_mouse(1 if takeover else 0)
        escapes, keys, mouse = lib.lumi_escapes(), lib.lumi_keys(), lib.lumi_mouse()

        def run():
            nonlocal keys, mouse
            while not done.wait(0.02) and not stop.is_set():
                if lib.lumi_escapes() != escapes:
                    self.cause = "Escape"
                    stop.set()
                    return
                if not takeover:
                    continue
                now_keys, now_mouse = lib.lumi_keys(), lib.lumi_mouse()
                if (now_keys, now_mouse) == (keys, mouse):
                    continue
                if soft:
                    PHYSICAL[0] = max(PHYSICAL[0], time.monotonic() - lib.lumi_idle_ms() / 1000)
                    keys, mouse = now_keys, now_mouse
                else:
                    self.cause = "Keyboard" if now_keys != keys else "Mouse"
                    stop.set()
                    return

        threading.Thread(target=run, daemon=True, name="Lumi input watch").start()
