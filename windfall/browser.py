"""Windfall's own browser, on its own profile, driven over the DevTools connection.

The assistant works in this one browser window (on the screen it works on)
while you keep using your PC. Clicks, typing and scrolling go straight into
the page through the browser's own input pipeline, so your mouse pointer and
keyboard focus are never touched and the window doesn't need to be in front.

Deliberately not used: page scripts (the Runtime domain), --enable-automation
and WebDriver, which are what sites most often look for. The connection is
bound to 127.0.0.1 and the profile lives in %LOCALAPPDATA%\\Windfall\\browser,
separate from your own browser profile.
"""

import base64
import io
import itertools
import json
import os
import subprocess
import time
import urllib.parse
import urllib.request
from pathlib import Path

from PIL import Image

from .freefall.gate import downscale
from .providers import check
from .workspace import View, Window, visibly_different

PROFILE = Path(os.environ.get("LOCALAPPDATA", ".")) / "Windfall" / "browser"
NOTE = (
    "You are working inside YOUR OWN browser window (Windfall's browser), not the user's desktop. "
    "The screenshot is the current page only. Use go for web addresses, switch for the tabs listed under "
    "open windows, key ctrl+t / ctrl+w to open or close a tab, alt+left / alt+right for back and forward. "
    "open (apps), find and draw are unavailable here. The user keeps their own mouse, keyboard and windows and "
    "works at the same time: your pointer and keys reach only this window, so you never need keyboard focus and "
    "never wait for them. Keyboard games (2048 etc.) work here with keys."
)


def executable():
    """Brave first, then Chrome, then Edge."""
    roots = [os.environ.get(k, "") for k in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA")]
    names = (
        r"BraveSoftware\Brave-Browser\Application\brave.exe",
        r"Google\Chrome\Application\chrome.exe",
        r"Microsoft\Edge\Application\msedge.exe",
    )
    for name in names:
        for root in roots:
            path = Path(root) / name
            if root and path.is_file():
                return str(path)
    raise RuntimeError("Windfall's browser needs Brave, Chrome or Edge installed.")


class Browser:
    """One browser process on Windfall's profile, and a connection to one tab."""

    def __init__(self, exe=None, profile=PROFILE):
        self.exe = exe
        self.profile = Path(profile)
        self.port = None
        self.proc = None
        self.pid = None
        self.tab = None
        self.ws = None
        self.ids = itertools.count(1)

    # -- process and tabs ------------------------------------------------------

    def http(self, path, method="GET"):
        request = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}", method=method)
        with urllib.request.urlopen(request, timeout=3) as response:
            body = response.read()
        try:
            return json.loads(body)
        except ValueError:
            return body.decode("utf-8", "replace")  # /json/activate and /json/close answer in plain text

    def alive(self):
        if not self.port:
            return False
        try:
            self.http("/json/version")
            return True
        except (OSError, ValueError):
            return False

    def start(self, rect=None, stop=None):
        """Reuse Windfall's browser if it's open, else start it (on `rect`, physical pixels)."""
        marker = self.profile / "DevToolsActivePort"
        if not self.alive() and marker.exists():
            try:
                self.port = int(marker.read_text().split()[0])
            except (OSError, ValueError, IndexError):
                self.port = None
        if self.alive():
            if not self.pid:
                try:
                    self.pid = int((self.profile / "windfall.pid").read_text())
                except (OSError, ValueError):
                    self.pid = None
            return False
        self.profile.mkdir(parents=True, exist_ok=True)
        marker.unlink(missing_ok=True)
        args = [
            self.exe or executable(),
            f"--user-data-dir={self.profile}",
            "--remote-debugging-port=0",
            "--remote-debugging-address=127.0.0.1",
            "--no-first-run",
            "--no-default-browser-check",
            "--new-window",
            # It works while you cover its window with your own: keep drawing
            # frames and running timers so screenshots and clicks still answer.
            "--disable-backgrounding-occluded-windows",
            "--disable-renderer-backgrounding",
            "--disable-background-timer-throttling",
        ]
        if rect:
            l, t, r, b = rect
            args += [f"--window-position={l},{t}", f"--window-size={r - l},{b - t}"]
        self.proc = subprocess.Popen(args, creationflags=0x08000000)  # no console window
        self.pid = self.proc.pid
        try:
            (self.profile / "windfall.pid").write_text(str(self.pid))
        except OSError:
            pass
        began = time.monotonic()
        while time.monotonic() - began < 15:
            if stop is not None:
                check(stop)
            try:
                self.port = int(marker.read_text().split()[0])
                if self.alive():
                    if rect:
                        self.place(rect)
                    return True
            except (OSError, ValueError, IndexError):
                pass
            time.sleep(0.1)
        raise RuntimeError("Windfall's browser didn't start. Close it and try again.")

    def place(self, rect):
        """Maximise the browser window on Windfall's screen."""
        import win32gui
        import win32process

        from .workspace import move_onto

        found = []

        def collect(h, _):
            if win32gui.IsWindowVisible(h) and win32gui.GetClassName(h) == "Chrome_WidgetWin_1" and win32gui.GetWindowText(h):
                if win32process.GetWindowThreadProcessId(h)[1] == self.pid:
                    found.append(h)

        for _ in range(30):
            win32gui.EnumWindows(collect, None)
            if found:
                break
            time.sleep(0.1)
        for h in found[:1]:
            try:
                move_onto(h, rect)
                win32gui.ShowWindow(h, 3)  # maximised (no-op if already)
            except win32gui.error:
                pass

    def tabs(self):
        return [t for t in self.http("/json/list") if t.get("type") == "page"]

    def current(self):
        tabs = self.tabs()
        return next((t for t in tabs if self.tab and t["id"] == self.tab["id"]), None)

    def attach(self, tab=None):
        """Connect to `tab` (default: the most recent one), opening a tab if there are none."""
        from websockets.sync.client import connect

        if tab is None:
            tabs = self.tabs()
            tab = tabs[0] if tabs else self.http("/json/new?about:blank", "PUT")
        if self.ws:
            self.ws.close()
        self.tab = tab
        self.ws = connect(tab["webSocketDebuggerUrl"], max_size=None, open_timeout=5, origin=None)
        # The page behaves as if focused even while you use another window.
        self.call("Emulation.setFocusEmulationEnabled", enabled=True)
        self.call("Page.enable")

    def new_tab(self, url="about:blank"):
        tab = self.http("/json/new?" + urllib.parse.quote(url, safe=":/?&=%#"), "PUT")
        self.http(f"/json/activate/{tab['id']}")
        self.attach(tab)

    def switch(self, tab):
        self.http(f"/json/activate/{tab['id']}")
        self.attach(tab)

    def close_tab(self):
        if not self.tab:
            return
        closing = self.tab["id"]
        self.ws.close()
        self.ws = self.tab = None
        self.http(f"/json/close/{closing}")
        time.sleep(0.15)
        self.attach()

    def close(self):
        if self.ws:
            self.ws.close()
            self.ws = None

    # -- protocol --------------------------------------------------------------

    def call(self, method, timeout=8.0, **params):
        from websockets.exceptions import WebSocketException

        if self.ws is None:
            raise RuntimeError("Windfall's browser tab isn't connected. Look again.")
        ident = next(self.ids)
        deadline = time.monotonic() + timeout
        try:
            self.ws.send(json.dumps({"id": ident, "method": method, "params": params}))
            while True:
                left = deadline - time.monotonic()
                if left <= 0:
                    raise TimeoutError
                message = json.loads(self.ws.recv(timeout=left))
                if message.get("id") == ident:
                    break
        except TimeoutError:
            # A busy page (a heavy site, a video) can be slow to answer. That's
            # one failed step for the assistant to retry, not the end of the task.
            raise RuntimeError(f"The page was too busy to answer ({method}). Try again or look.") from None
        except (WebSocketException, OSError) as exc:
            self.ws = None  # the tab closed or crashed: reconnect on the next look
            raise RuntimeError("Lost the connection to that tab. Look again.") from exc
        if "error" in message:
            raise RuntimeError(message["error"].get("message", "Browser error"))
        return message.get("result", {})

    def screenshot(self, quality=75):
        data = self.call("Page.captureScreenshot", format="jpeg", quality=quality, optimizeForSpeed=True)["data"]
        return Image.open(io.BytesIO(base64.b64decode(data))).convert("RGB")

    def viewport(self):
        v = self.call("Page.getLayoutMetrics")["cssVisualViewport"]
        return v["clientWidth"], v["clientHeight"]

    def mouse(self, kind, x, y, button="none", clicks=0, **extra):
        self.call("Input.dispatchMouseEvent", type=kind, x=x, y=y, button=button, clickCount=clicks, **extra)

    def node_at(self, x, y):
        """(tag, attributes, text) of the element at a viewport point, without page scripts."""
        try:
            found = self.call("DOM.getNodeForLocation", x=int(x), y=int(y), includeUserAgentShadowDOM=False)
            node = self.call("DOM.describeNode", backendNodeId=found["backendNodeId"], depth=3)["node"]
        except (RuntimeError, KeyError):
            return "", {}, ""
        attrs = dict(zip(node.get("attributes", [])[::2], node.get("attributes", [])[1::2], strict=False))
        texts = []

        def walk(n):
            if n.get("nodeType") == 3 and n.get("nodeValue", "").strip():
                texts.append(n["nodeValue"].strip())
            for child in n.get("children", []):
                walk(child)

        walk(node)
        return node.get("localName", ""), attrs, " ".join(texts)[:120]


# Keys the browser itself handles (not the page): done with page commands.
KEY_CODES = {
    "enter": (13, "Enter", "\r"), "tab": (9, "Tab", ""), "escape": (27, "Escape", ""), "space": (32, " ", " "),
    "backspace": (8, "Backspace", ""), "delete": (46, "Delete", ""), "home": (36, "Home", ""), "end": (35, "End", ""),
    "pageup": (33, "PageUp", ""), "pagedown": (34, "PageDown", ""), "up": (38, "ArrowUp", ""),
    "down": (40, "ArrowDown", ""), "left": (37, "ArrowLeft", ""), "right": (39, "ArrowRight", ""),
    "insert": (45, "Insert", ""), **{f"f{i}": (111 + i, f"F{i}", "") for i in range(1, 13)},
}
MODIFIER_BITS = {"alt": 1, "ctrl": 2, "win": 4, "shift": 8}


class BrowserDesk:
    """The pilot's desk, backed by Windfall's browser instead of the whole screen."""

    def __init__(self, rect=None, browser=None, limit=1440, pointer=None):
        self.rect = rect
        self.pointer = pointer  # shows the assistant's own cursor: pointer(x, y, kind) in physical pixels
        self.last = None  # where its cursor is, in page pixels
        self.browser = browser or Browser()
        self.limit = limit
        self.password = False  # the last clicked element is a password field
        self.latest = None

    def __enter__(self):
        self.browser.start(self.rect)
        self.browser.attach()
        return self

    def __exit__(self, *exc):
        self.browser.close()

    def touched(self):
        return False  # you using your own PC never pauses work in Windfall's browser

    def frame(self):
        image = self.browser.screenshot()
        return downscale(image, self.limit)

    def observe(self, stop):
        check(stop)
        try:
            image = self.frame()
        except RuntimeError:
            # A slow or crashed tab: reconnect to the one in front and try once more.
            stop.wait(0.3)
            check(stop)
            self.browser.attach(self.browser.current())
            image = self.frame()
        tabs = self.browser.tabs()
        here = self.browser.current() or (tabs[0] if tabs else {})
        width, height = self.viewport = self.browser.viewport()
        windows = {i: Window(0, 0, (t.get("title") or t.get("url", ""))[:90]) for i, t in enumerate(tabs[:24], 1)}
        self.tab_list = tabs[:24]
        title = f"Windfall's browser • {here.get('title', '')} • {here.get('url', '')}"[:300]
        view = View(image, (0, 0, int(width), int(height)), 0, title, {}, windows)
        view.note = NOTE
        return view

    def identify(self, view, act, stop):
        check(stop)
        if act.verb == "open":
            raise RuntimeError("You're working in your own browser only. Use go for websites.")
        if act.verb in ("find", "draw"):
            raise RuntimeError(f"{act.verb} isn't available in Windfall's browser.")
        if act.verb == "switch":
            if act.number > len(self.tab_list):
                raise RuntimeError(f"There's no tab {act.number}. Look again.")
            return self.tab_list[act.number - 1].get("title", "")
        if act.verb == "type" and self.password:
            raise RuntimeError("That's a password field. The user must type it themselves.")
        if act.point:
            tag, attrs, text = self.browser.node_at(*view.position(act.point))
            self.password = tag == "input" and attrs.get("type", "").casefold() == "password"
            label = attrs.get("aria-label") or attrs.get("title") or attrs.get("value") or attrs.get("alt") or text
            return " ".join(label.split())[:120]
        return "Address bar" if act.verb == "go" else ""

    def execute(self, view, act, expected, stop):
        check(stop)
        b = self.browser
        if act.verb == "switch":
            b.switch(self.tab_list[act.number - 1])
            return "now on that tab"
        if act.verb == "go":
            url = act.text if "://" in act.text else "https://" + act.text
            b.call("Page.navigate", url=url)
            self.password = False
            return ""
        if act.verb == "type":
            b.call("Input.insertText", text=act.text)
            return ""
        if act.verb in ("key", "keys"):
            for i, combo in enumerate(act.text.split()):
                check(stop)
                self.press(combo)
                if act.verb == "keys" and act.number and i < len(act.text.split()) - 1:
                    stop.wait(act.number / 1000)
            return ""
        x, y = view.position(act.point)
        self.show_pointer(x, y, act.verb)
        self.glide_to(x, y)
        if act.verb == "move":
            return ""
        if act.verb == "scroll":
            b.mouse("mouseWheel", x, y, deltaX=0, deltaY=-act.number * 100)
            return ""
        if act.verb == "drag":
            x2, y2 = view.position(act.end)
            b.mouse("mousePressed", x, y, "left", 1)
            for i in range(1, 9):
                b.mouse("mouseMoved", x + (x2 - x) * i / 8, y + (y2 - y) * i / 8, "left", buttons=1)
                stop.wait(0.01)
            b.mouse("mouseReleased", x2, y2, "left", 1)
            return ""
        button = "right" if act.verb == "right" else "left"
        for clicks in (1, 2) if act.verb == "double" else (1,):
            b.mouse("mousePressed", x, y, button, clicks)
            b.mouse("mouseReleased", x, y, button, clicks)
        return ""

    def glide_to(self, x, y, steps=6):
        """Move its cursor in small steps, like a hand would, not in one jump."""
        b = self.browser
        if self.last:
            lx, ly = self.last
            for i in range(1, steps):
                t = i / steps
                t = t * t * (3 - 2 * t)
                b.mouse("mouseMoved", lx + (x - lx) * t, ly + (y - ly) * t)
                time.sleep(0.012)
        b.mouse("mouseMoved", x, y)
        self.last = (x, y)

    def page_on_screen(self):
        """The page area's rectangle in physical pixels, or None."""
        import win32gui
        import win32process

        if not self.browser.pid:
            return None
        found = []

        def top(h, _):
            if win32gui.IsWindowVisible(h) and win32process.GetWindowThreadProcessId(h)[1] == self.browser.pid:
                found.append(h)

        win32gui.EnumWindows(top, None)
        for window in found:
            pages = []

            def child(h, _):
                if win32gui.GetClassName(h) == "Chrome_RenderWidgetHostHWND" and win32gui.IsWindowVisible(h):
                    pages.append(win32gui.GetWindowRect(h))

            try:
                win32gui.EnumChildWindows(window, child, None)
            except win32gui.error:
                continue
            if pages:
                return max(pages, key=lambda r: (r[2] - r[0]) * (r[3] - r[1]))
        return None

    def show_pointer(self, x, y, verb):
        if not self.pointer:
            return
        try:
            area = self.page_on_screen()
            if not area:
                return
            width, height = self.viewport
            l, t, r, b = area
            self.pointer(l + x * (r - l) / width, t + y * (b - t) / height, verb)
        except Exception:  # noqa: BLE001, S110 - the cursor is decoration; never fail an action for it
            pass

    def press(self, combo):
        b = self.browser
        parts = combo.split("+")
        *mods, last = parts
        if combo == "ctrl+t":
            b.new_tab()
        elif combo == "ctrl+w":
            b.close_tab()
        elif combo in ("alt+left", "alt+right"):
            history = b.call("Page.getNavigationHistory")
            index = history["currentIndex"] + (-1 if combo == "alt+left" else 1)
            if 0 <= index < len(history["entries"]):
                b.call("Page.navigateToHistoryEntry", entryId=history["entries"][index]["id"])
        elif combo in ("f5", "ctrl+r"):
            b.call("Page.reload")
        elif combo == "ctrl+l":
            pass  # no address bar here: use go
        else:
            bits = sum(MODIFIER_BITS.get(m, 0) for m in mods)
            if last in KEY_CODES:
                code, key, text = KEY_CODES[last]
            elif len(last) == 1:
                code, key = ord(last.upper()), last
                text = last.upper() if "shift" in mods else last
            else:
                return
            typed = text if not bits & 7 else ""  # ctrl/alt/win shortcuts type nothing
            down = {"type": "keyDown" if typed else "rawKeyDown", "modifiers": bits, "windowsVirtualKeyCode": code, "key": key}
            if typed:
                down["text"] = typed
            b.call("Input.dispatchKeyEvent", **down)
            b.call("Input.dispatchKeyEvent", type="keyUp", modifiers=bits, windowsVirtualKeyCode=code, key=key)

    def baseline(self):
        try:
            return self.frame()
        except Exception:  # noqa: BLE001 - no baseline means no check
            return None

    def reacted(self, before, stop, wait=1.0):
        began = time.monotonic()
        while time.monotonic() - began < wait:
            stop.wait(0.05)
            check(stop)
            if visibly_different(before, self.frame()):
                return True
        return False

    def settle(self, stop, acted):
        slow = any(a.split()[0] in ("go", "switch") or "enter" in a for a in acted)
        began, limit = time.monotonic(), 2.4 if slow else 1.0
        last = None
        while time.monotonic() - began < limit:
            stop.wait(0.05)
            check(stop)
            frame = self.frame()
            if last is not None and not visibly_different(last, frame) and (not slow or time.monotonic() - began > 0.45):
                return
            last = frame
