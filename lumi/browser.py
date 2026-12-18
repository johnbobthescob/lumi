"""Lumi's own browser, on its own profile, driven over the DevTools connection.

The assistant works in a dedicated browser window (on the screen it works on)
while you keep using your PC. Clicks, typing and scrolling go straight into
the page through the browser's own input pipeline, so your mouse pointer and
keyboard focus are never touched and the window doesn't need to be in front.

Deliberately not used: page scripts (Runtime events only on local dev sites), --enable-automation
and WebDriver, which are what sites most often look for. The connection is
bound to 127.0.0.1 and the profile lives in %LOCALAPPDATA%\\Lumi\\browser,
separate from your own browser profile.
"""

import base64
import http.client
import io
import ipaddress
import itertools
import json
import os
import re
import secrets
import socket
import subprocess
import threading
import time
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from html import unescape
from pathlib import Path

from PIL import Image

from .devlane import DevLane
from .fast import downscale
from .lanes import PRIMARY
from .navigation import checked_url
from .pilot import (
    HARD_RISK,
    PASSWORD_NAV_KEYS,
    PROTECTED,
    Changed,
    nav_only,
    plain_char,
    submitting,
    submitting_combo,
)
from .private import check_path
from .providers import check
from .workspace import View, Window, visibly_different

PROFILE = Path(os.environ.get("LOCALAPPDATA", ".")) / "Lumi" / "browser"
NOTE = (
    "You are working inside YOUR OWN browser window (Lumi's browser), not the user's desktop. "
    "The screenshot is the current page only. Use go for web addresses, switch for the tabs listed under "
    "open windows, key ctrl+t / ctrl+w to open or close a tab, alt+left / alt+right for back and forward, "
    "and extract (+ download) to read page text or grab multiple images/links in one step instead of clicking "
    "them one by one. open (apps), find and draw are unavailable here. The user keeps their own mouse, keyboard "
    "and windows and works at the same time: your pointer and keys reach only this window, so you never need "
    "keyboard focus and never wait for them. Keyboard games (2048 etc.) work here with keys."
)


_PASSWORD_AC = re.compile(r"\b(?:current-|new-)?password\b", re.IGNORECASE)
_BROWSER_COMMANDS = frozenset({"ctrl+t", "ctrl+w", "alt+left", "alt+right", "f5", "ctrl+r", "ctrl+l"})
_URL_EXEMPT_KEYS = frozenset({"ctrl+t", "ctrl+w", "alt+left"})
_INTERACTIVE_SELECTOR = (
    "button,a,input,select,textarea,label,summary,"
    "[role=button],[role=link],[role=menuitem],[role=option],"
    "[role=checkbox],[role=switch],[role=tab],dialog,[role=dialog],[role=alertdialog]"
)
_TARGET_ANCESTOR_JS = (
    "function() {"
    f" const sel = {json.dumps(_INTERACTIVE_SELECTOR)};"
    " const n = this && this.nodeType === 1 ? this : (this && this.parentElement ? this.parentElement : null);"
    " if (!n) return null;"
    " const hit = n.closest ? (n.closest(sel) || n) : n;"
    " const doc = hit.ownerDocument || document;"
    " const dlg = Boolean(hit.closest && hit.closest('dialog,[role=\"dialog\"],[role=\"alertdialog\"]'));"
    " const norm = s => String(s || '').replace(/\\s+/g, ' ').trim().slice(0, 120);"
    " const attr = (e, k) => (e && e.getAttribute ? e.getAttribute(k) || '' : '');"
    " const join = xs => { const out = [], seen = []; for (const x of xs) { const c = norm(x), f = c.toLowerCase(); if (c && !seen.some(s => s === f || s.includes(f))) { seen.push(f); out.push(c); } } return out.join(' • ').slice(0, 120); };"
    " const tag = (hit.tagName || '').toLowerCase();"
    " const type = (tag === 'input' ? (hit.type || attr(hit, 'type') || 'text') : '').toLowerCase();"
    " const ac = attr(hit, 'autocomplete').toLowerCase();"
    " const role = attr(hit, 'role').toLowerCase();"
    " const lby = (attr(hit, 'aria-labelledby') || '').split(/\\s+/).map(id => { const r = id && doc.getElementById(id); return r ? (r.innerText || r.textContent || '') : ''; }).join(' ');"
    " const lbs = hit.labels ? Array.from(hit.labels).map(l => l.innerText || l.textContent || '').join(' ') : '';"
    " const label = join([attr(hit, 'aria-label'), lby, lbs, hit.innerText || hit.textContent, tag === 'input' ? hit.value : '', attr(hit, 'title'), attr(hit, 'alt'), attr(hit, 'placeholder'), attr(n, 'aria-label'), attr(n, 'title'), attr(n, 'alt')]);"
    " const ctrl = tag === 'label' ? hit.control : null;"
    " const ctrlType = ctrl && (ctrl.tagName || '').toLowerCase() === 'input' ? (ctrl.type || attr(ctrl, 'type') || '').toLowerCase() : '';"
    " const ctrlAc = ctrl ? attr(ctrl, 'autocomplete').toLowerCase() : '';"
    " const pw = type === 'password' || /\\b(?:current-|new-)?password\\b/.test(ac) || ctrlType === 'password' || /\\b(?:current-|new-)?password\\b/.test(ctrlAc);"
    " const isOpaque = e => { const t = (e && e.tagName || '').toLowerCase(); return /^i?frame$/i.test(t) || (t.includes('-') && !e.shadowRoot); };"
    " const opaque = isOpaque(hit) || isOpaque(n);"
    " return {tag, role, type, autocomplete: ac, label, password: pw, dialog: dlg, opaque};"
    "}"
)
_ACTIVE_ELEMENT_JS = (
    r"(() => {"
    r" let doc = document, el = doc.activeElement, depth = 0, dlg = false, capped = false;"
    r" const inDlg = n => Boolean(n && n.closest && n.closest('dialog,[role=\"dialog\"],[role=\"alertdialog\"]'));"
    r" while (el && depth < 8) {"
    r"  depth++;"
    r"  dlg = dlg || inDlg(el);"
    r"  if (el.shadowRoot && el.shadowRoot.activeElement) { el = el.shadowRoot.activeElement; continue; }"
    r"  if (/^i?frame$/i.test(el.tagName || '')) {"
    r"   try { const sub = el.contentDocument; if (sub && sub.activeElement) { doc = sub; el = sub.activeElement; continue; } } catch (e) {}"
    r"  }"
    r"  break;"
    r" }"
    r" if (el && depth >= 8 && ((el.shadowRoot && el.shadowRoot.activeElement) || /^i?frame$/i.test(el.tagName || ''))) capped = true;"
    r" const norm = s => String(s || '').replace(/\s+/g, ' ').trim().slice(0, 120);"
    r" const attr = (n, k) => (n && n.getAttribute ? n.getAttribute(k) || '' : '');"
    r" const join = xs => { const out = [], seen = []; for (const x of xs) { const c = norm(x), f = c.toLowerCase(); if (c && !seen.some(s => s === f || s.includes(f))) { seen.push(f); out.push(c); } } return out.join(' • ').slice(0, 120); };"
    r" if (!el) return {url: location.href || '', tag: '', role: '', type: '', autocomplete: '', label: '', form: '', password: false, dialog: dlg, opaque: false, id: '', name: ''};"
    r" dlg = dlg || inDlg(el);"
    r" const tag = (el.tagName || '').toLowerCase();"
    r" const type = (tag === 'input' ? (el.type || attr(el, 'type') || 'text') : '').toLowerCase();"
    r" const ac = attr(el, 'autocomplete').toLowerCase();"
    r" const role = attr(el, 'role').toLowerCase();"
    r" const lby = (attr(el, 'aria-labelledby') || '').split(/\s+/).map(id => { const r = id && doc.getElementById(id); return r ? (r.innerText || r.textContent || '') : ''; }).join(' ');"
    r" const lbs = el.labels ? Array.from(el.labels).map(l => l.innerText || l.textContent || '').join(' ') : '';"
    r" const isBtn = tag === 'button' || role === 'button' || (tag === 'input' && /^(submit|button|reset|image)$/.test(type));"
    r" const own = isBtn || tag === 'a' || /^(link|menuitem)$/.test(role) ? join([el.innerText || el.textContent, isBtn ? el.value : '']) : '';"
    r" const label = join([attr(el, 'aria-label'), lby, lbs, own, attr(el, 'title'), attr(el, 'placeholder')]) || norm(attr(el, 'name'));"
    r" const form = el.form || (el.closest && el.closest('form'));"
    r" let formText = '';"
    r" if (form) {"
    r"  const btn = form.querySelector('button[type=\"submit\"],button:not([type]),input[type=\"submit\"],input[type=\"image\"]') || (form.id ? doc.querySelector('button[form=\"' + CSS.escape(form.id) + '\"],input[type=\"submit\"][form=\"' + CSS.escape(form.id) + '\"]') : null);"
    r"  const s = btn ? join([attr(btn, 'aria-label'), btn.innerText || btn.textContent, btn.value, attr(btn, 'title')]) : '';"
    r"  formText = join([attr(form, 'aria-label'), s]);"
    r" }"
    r" const pw = type === 'password' || /\b(?:current-|new-)?password\b/.test(ac);"
    r" const opaque = /^i?frame$/i.test(tag) || (tag.includes('-') && !el.shadowRoot && !el.isContentEditable) || capped;"
    r" return {url: location.href || '', tag, role, type, autocomplete: ac, label, form: formText, password: pw, dialog: dlg, opaque, id: el.id || '', name: attr(el, 'name')};"
    r"})()"
)


def _is_password_attrs(tag, attrs):
    kind = (attrs.get("type") or "").strip().casefold()
    ac = (attrs.get("autocomplete") or "").strip()
    return (tag == "input" and kind == "password") or bool(_PASSWORD_AC.search(ac))


def _target_info(tag, attrs, text, backend_id=None, frame_id="", *, dialog=False, opaque=None):
    tag = (tag or "").casefold()
    attrs = attrs or {}
    text = text or ""
    return {
        "tag": tag,
        "role": (attrs.get("role") or "").strip().casefold(),
        "type": (attrs.get("type") or "").strip().casefold() if tag == "input" else "",
        "attrs": attrs,
        "text": text,
        "label": _join_labels(attrs.get("aria-label"), text, attrs.get("value"), attrs.get("title"), attrs.get("alt")),
        "backend_id": backend_id,
        "frame_id": frame_id,
        "password": _is_password_attrs(tag, attrs),
        "dialog": bool(dialog),
        "opaque": bool(opaque) if opaque is not None else (tag in ("iframe", "frame") or "-" in tag),
    }


def _join_labels(*parts, sep=" • ", limit=120):
    out, seen = [], set()
    for part in parts:
        clean = " ".join(str(part or "").split())
        folded = clean.casefold()
        if clean and folded not in seen and not any(folded in s for s in seen):
            seen.add(folded)
            out.append(clean)
    return sep.join(out)[:limit]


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
    raise RuntimeError("Lumi's browser needs Brave, Chrome or Edge installed.")


class Browser:
    """One browser process on Lumi's profile, and a connection to one tab."""

    def __init__(self, exe=None, profile=PROFILE, *, dev_origins=()):
        self.dev_origins = tuple(dev_origins)
        self.dev = None  # console/network diagnostics while the tab is on a local dev site
        self.exe = exe
        self.profile = Path(profile)
        self.port = None
        self.proc = None
        self.pid = None
        self.tab = None
        self.ws = None
        self.ids = itertools.count(1)

    # -- process and tabs ------------------------------------------------------

    def alive(self, timeout=3):
        if not self.port:
            return False
        try:
            self.http("/json/version", timeout=timeout)
            return True
        except (OSError, ValueError, http.client.HTTPException):
            return False

    def http(self, path, method="GET", timeout=3):
        with closing(http.client.HTTPConnection("127.0.0.1", self.port, timeout=timeout)) as conn:
            conn.request(method, path)
            resp = conn.getresponse()
            body = resp.read()
            if resp.status >= 400:
                raise OSError(f"HTTP {resp.status}")
        try:
            return json.loads(body)
        except ValueError:
            return body.decode("utf-8", "replace")  # /json/activate and /json/close answer in plain text

    def start(self, rect=None, stop=None):
        """Reuse Lumi's browser if it's open, else start it (on `rect`, physical pixels)."""
        marker = self.profile / "DevToolsActivePort"
        if not self.alive() and marker.exists():
            try:
                self.port = int(marker.read_text().split()[0])
            except (OSError, ValueError, IndexError):
                self.port = None
        if self.alive(timeout=5):
            if not self.pid:
                try:
                    self.pid = int((self.profile / "lumi.pid").read_text())
                except (OSError, ValueError):
                    self.pid = None
            return False
        # Re-check with a fresh port read before unlinking DevToolsActivePort so a transiently
        # busy existing instance doesn't lose its port file when Chromium exits immediately.
        if marker.exists():
            try:
                self.port = int(marker.read_text().split()[0])
            except (OSError, ValueError, IndexError):
                self.port = None
            if self.alive(timeout=5):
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
            (self.profile / "lumi.pid").write_text(str(self.pid))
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
            if self.proc.poll() is not None and time.monotonic() - began > 1.5:
                break
            time.sleep(0.1)
        raise RuntimeError("Lumi's browser didn't start. Close it and try again.")

    def place(self, rect):
        """Maximise the browser window on Lumi's screen."""
        import win32gui
        import win32process

        from .workspace import move_onto

        found = []

        def collect(h, _):
            try:
                if (win32gui.IsWindowVisible(h) and win32gui.GetClassName(h) == "Chrome_WidgetWin_1"
                        and win32gui.GetWindowText(h) and win32process.GetWindowThreadProcessId(h)[1] == self.pid):
                    found.append(h)
            except win32gui.error:
                pass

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

    def attach(self, tab):
        """Only attach to an explicitly selected target."""
        from websockets.sync.client import connect

        if self.ws:
            try:
                self.ws.close()
            finally:
                self.ws = None
        self.dev = None
        self.tab = tab
        self.ws = connect(tab["webSocketDebuggerUrl"], max_size=None, open_timeout=5, origin=None)
        # The page behaves as if focused even while you use another window.
        self.call("Emulation.setFocusEmulationEnabled", enabled=True)
        self.call("Page.enable")
        try:
            frame = self.call("Page.getFrameTree")["frameTree"]["frame"]
            self.dev = DevLane(lambda method, params: self.call(method, timeout=1, **params), self.dev_origins)
            self.dev.navigate(frame.get("url", ""))
            self.dev.sync()
        except (RuntimeError, KeyError, TypeError):
            self.dev = None  # diagnostics are a bonus; the lane works without them

    def new_window(self):
        # Use the browser endpoint. A new lane never connects to a sibling's page, even briefly.
        from websockets.sync.client import connect

        self.close()
        url = self.http("/json/version")["webSocketDebuggerUrl"]
        with connect(url, max_size=None, open_timeout=5, origin=None) as ws:
            self.ws = ws
            try:
                return self.call("Target.createTarget", url="about:blank", newWindow=True, background=True)["targetId"]
            finally:
                self.ws = None

    def new_tab(self):
        return self.call("Target.createTarget", url="about:blank", background=True)["targetId"]

    def switch(self, tab):
        self.http(f"/json/activate/{tab['id']}")
        self.attach(tab)

    def close_tab(self):
        if not self.tab:
            return
        closing = self.tab["id"]
        ws, self.ws = self.ws, None
        self.tab = self.dev = None
        if ws is not None:
            try:
                ws.close()
            except Exception:  # noqa: BLE001, S110 - socket may already be closed
                pass
        self.http(f"/json/close/{closing}")

    def close(self):
        self.dev = None
        if self.ws:
            self.ws.close()
            self.ws = None

    # -- protocol --------------------------------------------------------------

    def call(self, method, timeout=8.0, **params):
        from websockets.exceptions import WebSocketException

        if self.ws is None:
            raise RuntimeError("Lumi's browser tab isn't connected. Look again.")
        ident = next(self.ids)
        deadline = time.monotonic() + timeout
        try:
            self.ws.send(json.dumps({"id": ident, "method": method, "params": params}))
            while True:
                left = deadline - time.monotonic()
                if left <= 0:
                    raise TimeoutError
                message = json.loads(self.ws.recv(timeout=left))
                if self.dev and "method" in message:
                    try:
                        self.dev.event(message["method"], message.get("params", {}))
                    except (KeyError, TypeError, ValueError):
                        pass
                if message.get("id") == ident:
                    break
        except TimeoutError:
            # A busy page (a heavy site, a video) can be slow to answer. That's
            # one failed step for the assistant to retry, not the end of the task.
            raise RuntimeError(f"The page was too busy to answer ({method}). Try again or look.") from None
        except (WebSocketException, OSError) as exc:
            self.ws = None  # the tab closed or crashed: reconnect on the next look
            raise RuntimeError("Lost the connection to that tab. Look again.") from exc
        if self.dev and not method.startswith(("Log.", "Network.", "Runtime.", "Performance.")):
            self.dev.sync()
        if "error" in message:
            raise RuntimeError(message["error"].get("message", "Browser error"))
        return message.get("result", {})

    def screenshot(self, quality=68):
        data = self.call("Page.captureScreenshot", format="jpeg", quality=quality, optimizeForSpeed=True)["data"]
        return Image.open(io.BytesIO(base64.b64decode(data))).convert("RGB")

    def viewport(self):
        v = self.call("Page.getLayoutMetrics")["cssVisualViewport"]
        return v["clientWidth"], v["clientHeight"]

    def mouse(self, kind, x, y, button="none", clicks=0, **extra):
        self.call("Input.dispatchMouseEvent", type=kind, x=x, y=y, button=button, clickCount=clicks, **extra)

    def page_url(self):
        frame = (self.call("Page.getFrameTree") or {}).get("frameTree", {}).get("frame", {})
        return frame.get("url") or ""

    def target_at(self, x, y):
        """Structured identity of the element at a viewport point, resolved to its interactive ancestor."""
        try:
            found = self.call("DOM.getNodeForLocation", x=int(x), y=int(y), includeUserAgentShadowDOM=False)
            backend_id = found["backendNodeId"]
            node = self.call("DOM.describeNode", backendNodeId=backend_id, depth=3)["node"]
        except (RuntimeError, KeyError, TypeError) as exc:
            raise RuntimeError("Cannot verify the target element.") from exc
        frame_id = found.get("frameId") or ""
        attrs = dict(zip(node.get("attributes", [])[::2], node.get("attributes", [])[1::2], strict=False))
        texts = []

        def walk(n):
            if n.get("nodeType") == 3 and n.get("nodeValue", "").strip():
                texts.append(n["nodeValue"].strip())
            for child in n.get("children", []):
                walk(child)

        walk(node)
        shadow_roots = node.get("shadowRoots") or ()
        has_closed_shadow = any(sr.get("shadowRootType") == "closed" for sr in shadow_roots)
        has_open_shadow = any(sr.get("shadowRootType") == "open" for sr in shadow_roots)
        local_tag = (node.get("localName") or "").casefold()
        node_opaque = (
            local_tag in ("iframe", "frame")
            or has_closed_shadow
            or ("-" in local_tag and not has_open_shadow)
        )
        info = _target_info(
            local_tag, attrs, " ".join(texts)[:120], backend_id, frame_id, opaque=node_opaque,
        )
        try:
            target_frame = frame_id or (self.call("Page.getFrameTree") or {}).get("frameTree", {}).get("frame", {}).get("id")
            if not target_frame:
                raise RuntimeError("Cannot verify the target element.")
            world = self.call("Page.createIsolatedWorld", frameId=target_frame, worldName="Lumi inspection")
            ctx = world["executionContextId"]
            resolved = self.call("DOM.resolveNode", backendNodeId=backend_id, executionContextId=ctx)
            obj_id = resolved["object"]["objectId"]
            res = self.call(
                "Runtime.callFunctionOn",
                objectId=obj_id,
                functionDeclaration=_TARGET_ANCESTOR_JS,
                returnByValue=True,
            )
            val = res.get("result", {}).get("value")
            if not isinstance(val, dict):
                raise RuntimeError("Cannot verify the target element.")
        except (RuntimeError, KeyError, TypeError) as exc:
            if info["opaque"]:
                return info
            raise RuntimeError("Cannot verify the target element.") from exc
        label = _join_labels("dialog" if val.get("dialog") else "", val.get("label") or info["label"])
        return {
            "tag": (val.get("tag") or info["tag"]).casefold(),
            "role": (val.get("role") or info["role"]).strip().casefold(),
            "type": (val.get("type") or info["type"]).strip().casefold(),
            "attrs": attrs,
            "text": info["text"],
            "label": label,
            "backend_id": backend_id,
            "frame_id": frame_id,
            "password": bool(val.get("password")) or info["password"],
            "dialog": bool(val.get("dialog")),
            "opaque": bool(val.get("opaque")) or node_opaque,
        }

    def node_at(self, x, y):
        """(tag, attributes, text) of the element at a viewport point, without page scripts."""
        info = self.target_at(x, y)
        return info["tag"], info["attrs"], info["text"]

    def active_element(self):
        """Inspect document.activeElement (including same-origin iframes) in an isolated world."""
        frame = (self.call("Page.getFrameTree") or {}).get("frameTree", {}).get("frame", {})
        if not frame.get("id"):
            raise RuntimeError("Cannot verify the focused field.")
        world = self.call("Page.createIsolatedWorld", frameId=frame["id"], worldName="Lumi inspection")
        if "executionContextId" not in world:
            raise RuntimeError("Cannot verify the focused field.")
        result = self.call(
            "Runtime.evaluate",
            expression=_ACTIVE_ELEMENT_JS,
            returnByValue=True,
            contextId=world["executionContextId"],
        )
        value = result.get("result", {}).get("value")
        if not isinstance(value, dict):
            raise RuntimeError("Cannot verify the focused field.")  # noqa: TRY004 - CDP inspection failure
        return value


# Keys the browser itself handles (not the page): done with page commands.
KEY_CODES = {
    "enter": (13, "Enter", "\r"), "tab": (9, "Tab", ""), "escape": (27, "Escape", ""), "space": (32, " ", " "),
    "backspace": (8, "Backspace", ""), "delete": (46, "Delete", ""), "home": (36, "Home", ""), "end": (35, "End", ""),
    "pageup": (33, "PageUp", ""), "pagedown": (34, "PageDown", ""), "up": (38, "ArrowUp", ""),
    "down": (40, "ArrowDown", ""), "left": (37, "ArrowLeft", ""), "right": (39, "ArrowRight", ""),
    "insert": (45, "Insert", ""),
    "=": (0xBB, "=", "="), "-": (0xBD, "-", "-"), "[": (0xDB, "[", "["), "]": (0xDD, "]", "]"),
    ";": (0xBA, ";", ";"), "'": (0xDE, "'", "'"), ",": (0xBC, ",", ","), ".": (0xBE, ".", "."),
    "/": (0xBF, "/", "/"), "\\": (0xDC, "\\", "\\"), "`": (0xC0, "`", "`"),
    **{f"f{i}": (111 + i, f"F{i}", "") for i in range(1, 13)},
}
MODIFIER_BITS = {"alt": 1, "ctrl": 2, "win": 4, "shift": 8}


class BrowserWindows:
    """Keep ownership across follow-ups. Only initial discovery and browser startup are shared."""

    def __init__(self):
        self.lock = threading.Lock()
        self.process = Browser()
        self.owners = None
        self.selected = {}
        self.previews = {}  # target -> (verified file URL, build)

    def connect(self, browser, rect):
        with self.lock:
            host = browser or self.process
            launched = host.start(rect)
            if launched or self.owners is None:
                # Take this snapshot before either worker can create another window.
                self.owners = {t["id"]: PRIMARY for t in host.tabs()}
                self.selected.clear()
                self.previews.clear()
            if browser is None:
                # Separate page sockets and request sequences on the same process.
                origins = getattr(host, "dev_origins", ())
                browser = Browser(dev_origins=origins if isinstance(origins, tuple) else ())
                browser.port, browser.pid = host.port, host.pid
            return browser

    def claim(self, target, lane):
        with self.lock:
            if not target or self.owners.setdefault(target, lane) != lane:
                raise RuntimeError("That tab isn't in this window.")


class BrowserDesk:
    """The pilot's desk, backed by Lumi's browser instead of the whole screen."""

    allowed_hosts = frozenset()

    def __init__(self, rect=None, browser=None, limit=1088, pointer=None, *, windows=None, lane=PRIMARY):
        self.windows = windows or BrowserWindows()
        self.lane = lane
        self.rect = rect
        self.pointer = pointer  # shows the assistant's own cursor: pointer(x, y, kind) in physical pixels
        self.last = None  # where its cursor is, in page pixels
        self.browser = browser
        self.limit = limit
        self.password_tabs = set()  # preserve the refusal when switching away and back
        self._pending = None
        self.target_opaque = False

    def __enter__(self):
        self.browser = self.windows.connect(self.browser, self.rect)
        try:
            self.resume()
        except Exception:
            self.browser.close()
            raise
        return self

    def tabs(self):
        tabs = self.browser.tabs()
        # A link may open a child page. Never infer ownership from list order.
        with self.windows.lock:
            owners = self.windows.owners
            for tab in tabs:
                if owners.get(tab.get("openerId")) == self.lane:
                    owners.setdefault(tab["id"], self.lane)
            return [t for t in tabs if owners.get(t["id"]) == self.lane]

    def select(self, tab, switch=False, remember=True):
        with self.windows.lock:
            if self.windows.owners.get(tab["id"]) != self.lane:
                raise RuntimeError("That tab isn't in this window.")
            preview = self.windows.previews.get(tab["id"])
        if switch:
            self.browser.switch(tab)
        else:
            self.browser.attach(tab)
        self.target = tab["id"]
        if remember:
            with self.windows.lock:
                self.windows.selected[self.lane] = tab["id"]
        if preview and self.browser.dev:
            self.browser.dev.preview_url = preview[0]
            if tab.get("url") == preview[0]:
                frame = self.browser.call("Page.getFrameTree")["frameTree"]["frame"]
                self.browser.dev.navigate(frame.get("url", ""))
                self.browser.dev.sync()

    def resume(self):
        owned = self.tabs()
        if owned:
            with self.windows.lock:
                last = self.windows.selected.get(self.lane)
            self.select(next((t for t in owned if t["id"] == last), owned[0]))
        else:
            self.open_target(self.browser.new_window())

    def open_target(self, target, remember=True):
        # /json/list may lag behind createTarget. Never substitute another tab.
        self.windows.claim(target, self.lane)
        for _ in range(20):
            tab = next((t for t in self.tabs() if t["id"] == target), None)
            if tab:
                self.select(tab, remember=remember)
                return
            time.sleep(0.05)
        raise RuntimeError("The new browser tab didn't appear.")

    def __exit__(self, *exc):
        self.browser.close()

    def preview(self, job):
        """Open a fresh target without navigating an existing task's page or running another model."""
        self.browser = self.windows.connect(self.browser, self.rect)
        try:
            url = job.entry()
            if not url:
                raise RuntimeError("Missing index.html.")
            target = self.browser.new_window()
            with self.windows.lock:
                self.windows.previews[target] = (url, job)
            # Only remember as selected if the lane has no active tab yet.
            with self.windows.lock:
                remember = self.lane not in self.windows.selected
            self.open_target(target, remember=remember)
            # Subscribe before navigation so fast scripts can't fail before Runtime.enable.
            if self.browser.dev:
                self.browser.dev.navigate(url)
                self.browser.dev.sync()
            reply = self.browser.call("Page.navigate", url=url)
            if reply.get("errorText"):
                raise RuntimeError("The browser blocked this preview.")
            self.settle(job.stop, ["go"])
            self.devcheck()
        finally:
            self.browser.close()

    def devcheck(self, since=None):
        """Console errors, failed requests and timing of this lane's tab on a local dev site."""
        if getattr(self.browser, "dev", None) is None:
            return "" if since is not None else "No diagnostics: this tab isn't on a local dev site (localhost)."
        # Drain pending page notifications on this worker before reading counts.
        self.browser.call("Page.getFrameTree", timeout=1)
        dev = self.browser.dev
        if dev is None or not dev.origin:
            return "" if since is not None else "No diagnostics: this tab isn't on a local dev site (localhost)."
        preview = self.windows.previews.get(self.target)
        report = dev.report() if since is None else dev.spoken(since)
        if preview and dev.origin == preview[0] and dev.spoken():
            preview[1].errors = (report if since is None else dev.report())[:1600]
        return report

    def _evaluate(self, expression, *, extract=False):
        """Inspect the top frame in a clean JS world, bound to the origin checked before extraction."""
        frame = self.browser.call("Page.getFrameTree").get("frameTree", {}).get("frame", {})
        if not frame.get("id"):
            raise RuntimeError("Cannot verify the current page.")
        if extract:
            url = checked_url(frame.get("url"), self.allowed_hosts, bare=False)
            expression = f"location.origin === new URL({json.dumps(url)}).origin ? ({expression}) : null"
        world = self.browser.call("Page.createIsolatedWorld", frameId=frame["id"], worldName="Lumi inspection")
        if "executionContextId" not in world:
            raise RuntimeError("Cannot inspect this page.")
        result = self.browser.call("Runtime.evaluate", expression=expression, returnByValue=True,
                                   contextId=world["executionContextId"])
        value = result.get("result", {}).get("value")
        if value is None:
            raise RuntimeError("Cannot verify the current page.")
        return value

    def extract(self, kind="images", limit=20):
        """Read images, links or readable text straight from the active browser tab via CDP."""
        kind = str(kind or "images").strip().casefold()
        if kind not in ("images", "links", "text"):
            raise ValueError('extract kind must be "images", "links" or "text".')
        if kind == "text":
            cap = min(6000, max(200, int(limit) if isinstance(limit, (int, float)) else 4000))
            expr = (
                "(() => {"
                " const text = (document.body && document.body.innerText || '').replace(/\\n{3,}/g, '\\n\\n').trim();"
                f" return {{title: document.title || '', url: location.href || '', text: text.slice(0, {cap})}};"
                "})()"
            )
            val = self._evaluate(expr, extract=True)
            text = str(val.get("text") or "").strip()
            header = f"{val.get('title', '')} ({val.get('url', '')})".strip()
            return (header + "\n\n" + text).strip() if text else f"{header}\n(no readable text)"
        cap = min(40 if kind == "images" else 50, max(1, int(limit) if isinstance(limit, (int, float)) else 20))
        if kind == "images":
            expr = (
                "(() => {"
                " const best = (img) => {"
                "  const ss = (img.getAttribute('srcset') || '').split(',').map(s => s.trim()).filter(Boolean);"
                "  let pick = '', bestW = 0;"
                "  for (const part of ss) {"
                "   const [u, w] = part.split(/\\s+/);"
                "   const n = parseFloat(w) || 0;"
                "   if (u && n >= bestW) { bestW = n; pick = u; }"
                "  }"
                "  return pick || img.currentSrc || img.src || '';"
                " };"
                " const seen = new Set(), out = [];"
                " const imgs = Array.from(document.querySelectorAll('img')).map(img => {"
                "  const r = img.getBoundingClientRect();"
                "  const w = Math.max(r.width, img.naturalWidth || 0);"
                "  const h = Math.max(r.height, img.naturalHeight || 0);"
                "  return {img, r, w, h, url: best(img), alt: (img.alt || '').trim().slice(0, 80)};"
                " }).filter(x => x.url && /^https?:\\/\\//i.test(x.url) && x.w >= 80 && x.h >= 80);"
                " imgs.sort((a, b) => (Math.round(a.r.top / 40) - Math.round(b.r.top / 40)) || (a.r.left - b.r.left));"
                f" for (const x of imgs) {{ if (seen.has(x.url)) continue; seen.add(x.url); out.push({{alt: x.alt, w: Math.round(x.w), h: Math.round(x.h), url: x.url}}); if (out.length >= {cap}) break; }}"
                " return out;"
                "})()"
            )
            rows = self._evaluate(expr, extract=True)
            if not rows:
                return "No content images found on this page."
            return "\n".join(
                f"{i}. [{r.get('w', 0)}x{r.get('h', 0)}] {r.get('alt') or 'image'} — {r.get('url', '')}"
                for i, r in enumerate(rows, 1)
            )
        expr = (
            "(() => {"
            " const seen = new Set(), out = [];"
            " for (const a of document.querySelectorAll('a[href]')) {"
            "  const url = a.href || '';"
            "  if (!/^https?:\\/\\//i.test(url) || seen.has(url)) continue;"
            "  const text = (a.innerText || a.getAttribute('aria-label') || '').replace(/\\s+/g, ' ').trim().slice(0, 90);"
            "  if (!text) continue;"
            "  seen.add(url); out.push({text, url});"
            f"  if (out.length >= {cap}) break;"
            " }"
            " return out;"
            "})()"
        )
        rows = self._evaluate(expr, extract=True)
        if not rows:
            return "No links found on this page."
        return "\n".join(f"{i}. {r.get('text', '')} — {r.get('url', '')}" for i, r in enumerate(rows, 1))

    def touched(self):
        return False  # you using your own PC never pauses work in Lumi's browser

    def frame(self):
        image = self.browser.screenshot()
        return downscale(image, self.limit)

    def _is_allowed_url(self, url, *, child=False):
        if not url:
            return False
        if url == "about:blank" or (child and url == "about:srcdoc"):
            return True
        if not child:
            with self.windows.lock:
                preview = self.windows.previews.get(getattr(self, "target", None))
            if preview and url == preview[0]:
                return True
        try:
            checked_url(url, self.allowed_hosts, bare=False)
            return True
        except RuntimeError:
            return False

    def _frame_urls(self):
        top, children = "", []
        if hasattr(self.browser, "call"):
            tree = (self.browser.call("Page.getFrameTree") or {}).get("frameTree") or {}
            top = (tree.get("frame") or {}).get("url") or ""

            def walk(nodes):
                for node in nodes or ():
                    if isinstance(node, dict):
                        url = (node.get("frame") or {}).get("url") or ""
                        if url:
                            children.append(url)
                        walk(node.get("childFrames"))

            walk(tree.get("childFrames"))
        elif hasattr(self.browser, "page_url"):
            top = self.browser.page_url() or ""
        if not top:
            tabs = getattr(self.browser, "tabs", None)
            target = getattr(self, "target", None)
            if tabs and target:
                here = next((t for t in tabs() if t.get("id") == target), None)
                if here:
                    top = here.get("url") or ""
        return top, children

    def _check_current_url(self, here=None):
        top_url, child_urls = self._frame_urls()
        top_urls = [u for u in (top_url, here.get("url") if here else "") if u]
        if not top_urls:
            raise RuntimeError("Cannot verify the current page address.")
        bad = any(not self._is_allowed_url(u) for u in top_urls) or any(
            not self._is_allowed_url(u, child=True) for u in child_urls
        )
        if bad:
            try:
                self.browser.call("Page.navigate", url="about:blank")
            except Exception:  # noqa: BLE001 - best-effort leave blocked page
                pass
            self.password_tabs.discard(getattr(self, "target", None))
            raise RuntimeError(
                "Blocked redirect to a private or non-web address. "
                "Name the host in your request if you want Lumi to open it."
            )

    def observe(self, stop):
        check(stop)
        tabs = self.tabs()
        here = next((t for t in tabs if t["id"] == self.target), None)
        if not here or getattr(self.browser, "ws", True) is None:
            self.resume()
            tabs = self.tabs()
            here = next((t for t in tabs if t["id"] == self.target), None)
            if not here:
                raise RuntimeError("That browser tab was closed.")
        self._check_current_url(here)
        try:
            image = self.frame()
        except RuntimeError:
            # A slow or crashed tab: reconnect within this lane and try once more.
            stop.wait(0.3)
            check(stop)
            self.resume()
            tabs = self.tabs()
            here = next((t for t in tabs if t["id"] == self.target), None)
            if not here:
                raise RuntimeError("That browser tab was closed.")
            self._check_current_url(here)
            image = self.frame()
        tabs = self.tabs()
        here = next((t for t in tabs if t["id"] == self.target), None)
        if not here:
            raise RuntimeError("That browser tab was closed.")
        self._check_current_url(here)
        self.page_title = unescape(here.get("title") or "")
        width, height = self.viewport = self.browser.viewport()
        windows = {i: Window(0, 0, (t.get("title") or t.get("url", ""))[:90]) for i, t in enumerate(tabs[:24], 1)}
        self.tab_list = tabs[:24]
        title = f"Lumi's browser • {here.get('title', '')} • {here.get('url', '')}"[:300]
        view = View(image, (0, 0, int(width), int(height)), 0, title, {}, windows)
        view.note = NOTE
        return view

    def _page_url(self):
        if hasattr(self.browser, "page_url"):
            url = self.browser.page_url()
            if url:
                return url
        elif hasattr(self.browser, "call"):
            frame = (self.browser.call("Page.getFrameTree") or {}).get("frameTree", {}).get("frame", {})
            if frame.get("url"):
                return frame["url"]
        tabs = getattr(self.browser, "tabs", None)
        target = getattr(self, "target", None)
        if tabs and target:
            here = next((t for t in tabs() if t.get("id") == target), None)
            if here:
                return here.get("url", "")
        return ""

    def _target_at(self, x, y):
        if hasattr(self.browser, "target_at"):
            return self.browser.target_at(x, y)
        return _target_info(*self.browser.node_at(x, y))

    def _active_element(self):
        if hasattr(self.browser, "active_element"):
            info = self.browser.active_element()
        elif hasattr(self.browser, "call"):
            info = Browser.active_element(self.browser)
        else:
            raise RuntimeError("Cannot verify the focused field.")
        if not isinstance(info, dict):
            raise RuntimeError("Cannot verify the focused field.")  # noqa: TRY004 - CDP inspection failure
        tag = (info.get("tag") or "").casefold()
        kind = (info.get("type") or "").casefold()
        ac = (info.get("autocomplete") or "").casefold()
        pw = bool(info.get("password")) or kind == "password" or bool(_PASSWORD_AC.search(ac))
        opaque = bool(info.get("opaque")) or tag in ("iframe", "frame")
        return {
            "url": info.get("url") or "",
            "tag": tag,
            "role": (info.get("role") or "").strip().casefold(),
            "type": kind,
            "autocomplete": ac,
            "label": " ".join(str(info.get("label") or "").split())[:120],
            "form": " ".join(str(info.get("form") or "").split())[:120],
            "password": pw,
            "dialog": bool(info.get("dialog")),
            "opaque": opaque,
            "id": str(info.get("id") or ""),
            "name": str(info.get("name") or ""),
        }

    def _focus_label(self, info, *, submit=False):
        if not info:
            return ""
        parts = []
        if info["dialog"]:
            parts.append("dialog")
        if info["label"]:
            parts.append(info["label"])
        if submit and info["form"]:
            parts.append(info["form"])
        return _join_labels(*parts)

    def _point_sig(self, view, act):
        pts = []
        for pt in (act.point, act.end):
            if pt:
                info = self._target_at(*view.position(pt))
                if not isinstance(info, dict):
                    raise RuntimeError("Cannot verify the target element.")
                pts.append((
                    info["tag"], info["role"], info["type"], info["label"],
                    info["backend_id"], info["frame_id"], info["password"], bool(info.get("opaque")),
                ))
        return getattr(self, "target", None), self._page_url(), tuple(pts)

    def _focus_sig(self, info):
        target = getattr(self, "target", None)
        if not info:
            return target, self._page_url(), None
        return target, info["url"] or self._page_url(), (
            info["tag"], info["role"], info["type"], info["id"], info["name"],
            info["label"], info["form"], info["dialog"], info["password"], info["opaque"],
        )

    def _check_point_policy(self, act, pts):
        if act.verb in ("right", "drag") and any(p[6] for p in pts):
            self.password_tabs.add(getattr(self, "target", None))
            raise RuntimeError("That's a password field. The user must type it themselves.")

    def _verify_point(self, view, act, expected, pending):
        cur = self._point_sig(view, act)
        self._check_point_policy(act, cur[2])
        if pending is not None:
            if cur != pending:
                raise Changed("The target changed before clicking. Look again.")
        elif expected:
            label = " → ".join(p[3] for p in cur[2])
            if label != expected:
                raise Changed("The target changed before clicking. Look again.")

    def _check_password(self, act, info):
        if act.verb == "type" or (act.verb in ("key", "keys") and not nav_only(act)):
            if getattr(self, "target", None) in self.password_tabs or (info and info["password"]):
                if info and info["password"]:
                    self.password_tabs.add(getattr(self, "target", None))
                raise RuntimeError("That's a password field. The user must type it themselves.")

    def _verify_focus(self, act, expected, pending):
        info = self._active_element()
        self._check_password(act, info)
        cur = self._focus_sig(info)
        if pending is not None:
            if cur != pending:
                raise Changed("The page or focused field changed before input. Look again.")
        elif expected and self._focus_label(info, submit=submitting(act)) != expected:
            raise Changed("The focused field changed before input. Look again.")
        return cur

    def identify(self, view, act, stop):
        check(stop)
        self._pending = None
        self.target_opaque = False
        if act.verb == "open":
            raise RuntimeError("You're working in your own browser only. Use go for websites.")
        if act.verb in ("find", "draw"):
            raise RuntimeError(f"{act.verb} isn't available in Lumi's browser.")
        if act.verb == "switch":
            if act.number > len(self.tab_list):
                raise RuntimeError(f"There's no tab {act.number}. Look again.")
            return self.tab_list[act.number - 1].get("title", "")
        if act.verb == "go":
            return "Address bar"
        if act.verb == "key" and act.text in _URL_EXEMPT_KEYS:
            return ""
        self._check_current_url()
        if act.verb == "type":
            if self.target in self.password_tabs:
                raise RuntimeError("That's a password field. The user must type it themselves.")
            info = self._active_element()
            self._check_password(act, info)
            self.target_opaque = info["opaque"]
            self._pending = (act, self._focus_sig(info))
            return self._focus_label(info, submit=submitting(act))
        if act.verb in ("key", "keys"):
            if act.verb == "key" and act.text in _BROWSER_COMMANDS:
                return ""
            info = self._active_element()
            self._check_password(act, info)
            self.target_opaque = info["opaque"]
            self._pending = (act, self._focus_sig(info))
            return self._focus_label(info, submit=submitting(act))
        if act.point:
            if act.verb in ("move", "scroll"):
                return ""
            sig = self._point_sig(view, act)
            pts = sig[2]
            self._check_point_policy(act, pts)
            if pts and pts[0][6]:
                self.password_tabs.add(self.target)
            else:
                self.password_tabs.discard(self.target)
            self.target_opaque = any(p[7] for p in pts)
            self._pending = (act, sig)
            return " → ".join(p[3] for p in pts)
        return ""

    def execute(self, view, act, expected, stop):
        check(stop)
        saved = getattr(self, "_pending", None)
        self._pending = None
        pending = saved[1] if saved and saved[0] == act else None
        b = self.browser
        if act.verb == "switch":
            self.select(self.tab_list[act.number - 1], switch=True)
            return "now on that tab"
        if act.verb == "go":
            url = checked_url(act.text, self.allowed_hosts)
            reply = b.call("Page.navigate", url=url) or {}
            if reply.get("errorText"):
                raise RuntimeError(f"Navigation failed ({reply['errorText']}).")
            self.password_tabs.discard(self.target)
            return ""
        if not (act.verb == "key" and act.text in _URL_EXEMPT_KEYS):
            self._check_current_url()
        if act.verb == "type":
            self._verify_focus(act, expected, pending)
            b.call("Input.insertText", text=act.text)
            return ""
        if act.verb in ("key", "keys"):
            combos = act.text.split()
            focus_sig = None
            if not (act.verb == "key" and act.text in _BROWSER_COMMANDS):
                focus_sig = self._verify_focus(act, expected, pending)
            recheck = False
            for i, combo in enumerate(combos):
                check(stop)
                if i > 0 and focus_sig is not None and (recheck or submitting_combo(combo)):
                    self._check_current_url()
                    cur_info = self._active_element()
                    if cur_info["password"] and combo not in PASSWORD_NAV_KEYS:
                        self.password_tabs.add(getattr(self, "target", None))
                        raise RuntimeError("That's a password field. The user must type it themselves.")
                    if cur_info["opaque"] and combo not in PASSWORD_NAV_KEYS:
                        raise Changed("Focus moved into an embedded frame. Look again.")
                    cur_sig = self._focus_sig(cur_info)
                    if submitting_combo(combo) and cur_sig != focus_sig:
                        raise Changed("Focus moved before submitting. Look again.")
                    if cur_sig != focus_sig and combo not in PASSWORD_NAV_KEYS:
                        cur_label = self._focus_label(cur_info)
                        if cur_sig[:2] != focus_sig[:2] or PROTECTED.search(cur_label) or HARD_RISK.search(cur_label):
                            raise Changed("The page or focused field changed during keyboard input. Look again.")
                self.press(combo)
                if not plain_char(combo):
                    recheck = True
                if act.verb == "keys" and act.number and i < len(combos) - 1:
                    stop.wait(act.number / 1000)
            return ""
        if act.verb in ("click", "double", "right", "drag"):
            self._verify_point(view, act, expected, pending)
        x, y = view.position(act.point)
        self.show_pointer(x, y, act.verb)
        self.glide_to(x, y, stop=stop)
        if act.verb == "move":
            return ""
        if act.verb == "scroll":
            b.mouse("mouseWheel", x, y, deltaX=0, deltaY=-act.number * 100)
            return ""
        if act.verb in ("click", "double", "right", "drag"):
            self._verify_point(view, act, expected, pending)
        if act.verb == "drag":
            x2, y2 = view.position(act.end)
            b.mouse("mousePressed", x, y, "left", 1)
            end_x, end_y = x, y
            try:
                for i in range(1, 9):
                    check(stop)
                    end_x, end_y = x + (x2 - x) * i / 8, y + (y2 - y) * i / 8
                    b.mouse("mouseMoved", end_x, end_y, "left", buttons=1)
                    stop.wait(0.01)
            finally:
                try:
                    b.mouse("mouseReleased", end_x, end_y, "left", 1)
                except RuntimeError:
                    pass
            return ""
        button = "right" if act.verb == "right" else "left"
        for clicks in (1, 2) if act.verb == "double" else (1,):
            b.mouse("mousePressed", x, y, button, clicks)
            b.mouse("mouseReleased", x, y, button, clicks)
        return ""

    def glide_to(self, x, y, steps=6, stop=None):
        """Move its cursor in small steps, like a hand would, not in one jump."""
        b = self.browser
        if self.last:
            lx, ly = self.last
            for i in range(1, steps):
                if stop is not None:
                    check(stop)
                t = i / steps
                t = t * t * (3 - 2 * t)
                b.mouse("mouseMoved", lx + (x - lx) * t, ly + (y - ly) * t)
                if stop is not None:
                    stop.wait(0.012)
                else:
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
        # The PID is shared. Only draw on a window displaying this target.
        matches = [h for h in found if self.page_title and win32gui.GetWindowText(h).startswith(self.page_title)]

        def page_area(window):
            pages = []

            def child(h, _):
                if win32gui.GetClassName(h) == "Chrome_RenderWidgetHostHWND" and win32gui.IsWindowVisible(h):
                    pages.append(win32gui.GetWindowRect(h))

            win32gui.EnumChildWindows(window, child, None)
            return max(pages, key=lambda r: (r[2] - r[0]) * (r[3] - r[1]), default=None)

        # Identical titles are safe only if the visible page rectangles agree.
        areas = {page_area(window) for window in matches}
        return areas.pop() if len(areas) == 1 else None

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
            target = b.new_tab()
            if target:
                self.open_target(target)
        elif combo == "ctrl+w":
            # Keep a blank replacement so closing the last tab can't exit Brave.
            replacement = b.new_tab() if len(self.tabs()) == 1 else None
            b.close_tab()
            with self.windows.lock:
                self.windows.owners[self.target] = None  # /json/list can lag behind a close
            if replacement:
                self.open_target(replacement)
            else:
                self.resume()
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
                code = ord(last.upper())
                text = last.upper() if "shift" in mods else last
                key = text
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


_EXT_BY_TYPE = {
    "image/jpeg": ".jpg", "image/jpg": ".jpg", "image/png": ".png", "image/webp": ".webp",
    "image/gif": ".gif", "image/avif": ".avif", "application/pdf": ".pdf", "text/plain": ".txt",
    "application/json": ".json", "text/csv": ".csv", "text/markdown": ".md", "audio/mpeg": ".mp3",
    "audio/wav": ".wav", "audio/x-wav": ".wav", "video/mp4": ".mp4", "video/webm": ".webm",
}
_USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
_MAX_DOWNLOAD_URLS = 25
_MAX_DOWNLOAD_BYTES = 25 * 1024 * 1024


def _download_connection(parsed):
    host = parsed.hostname
    if (parsed.scheme not in ("http", "https") or not host or parsed.username is not None
            or "\\" in parsed.netloc or "%" in host or parsed.port == 0):
        raise ValueError("Only http:// and https:// URLs are allowed.")
    cls = http.client.HTTPSConnection if parsed.scheme == "https" else http.client.HTTPConnection
    port = parsed.port or cls.default_port
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except OSError as exc:
        raise ValueError("Could not resolve download host.") from exc
    if not infos:
        raise ValueError("Could not resolve download host.")
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
            ip = ip.ipv4_mapped
        if not ip.is_global or ip.is_multicast or ip.is_reserved:
            raise ValueError("Local or private network URLs cannot be downloaded.")

    def dial(_address, timeout, _source):
        for family, kind, proto, _, address in infos:
            sock = socket.socket(family, kind, proto)
            try:
                sock.settimeout(timeout)
                sock.connect(address)
                return sock
            except OSError as exc:
                sock.close()
                error = exc
        raise error

    # Keep the original hostname for Host, SNI and certificate verification.
    # Override only the socket factory so DNS cannot change between check and use.
    conn = cls(host, port, timeout=15)
    conn._create_connection = dial
    return conn


def _download(url):
    # Direct connections have no proxy or automatic redirect handler.
    for hop in range(6):
        parsed = urllib.parse.urlsplit(url)
        with closing(_download_connection(parsed)) as conn:
            target = urllib.parse.urlunsplit(("", "", parsed.path or "/", parsed.query, ""))
            conn.request("GET", target, headers={"User-Agent": _USER_AGENT})
            with conn.getresponse() as resp:
                if resp.status in (301, 302, 303, 307, 308):
                    location = resp.headers.get("Location")
                    if not location or hop == 5:
                        raise ValueError("Invalid or excessive redirects.")
                    url = urllib.parse.urljoin(url, location)
                    continue
                if not 200 <= resp.status < 300:
                    raise ValueError(f"HTTP {resp.status}")
                data = resp.read(_MAX_DOWNLOAD_BYTES + 1)
                if len(data) > _MAX_DOWNLOAD_BYTES:
                    raise ValueError("File exceeded 25 MB limit.")
                ctype = resp.headers.get("Content-Type", "").partition(";")[0].strip().casefold()
                source = parsed._replace(query="", fragment="").geturl()
                return data, _EXT_BY_TYPE.get(ctype, ".download"), source


def _save_download(directory, prefix, data, ext, source):
    check_path(directory)
    out = directory / f"{prefix}-{secrets.token_hex(8)}{ext}"
    # Mark the empty file first. Never leave an unmarked payload if ADS is unavailable.
    with out.open("xb") as f:
        try:
            zone = Path(f"{out}:Zone.Identifier")
            zone.write_bytes(f"[ZoneTransfer]\r\nZoneId=3\r\nHostUrl={source}\r\n".encode())
            f.write(data)
        except OSError:
            f.close()
            out.unlink(missing_ok=True)
            raise
    return out.name


def _safe_folder(name):
    cleaned = re.sub(r"[^a-zA-Z0-9_-]+", "-", str(name or "lumi").strip()).strip("-").lower()
    return cleaned[:48] or "lumi"


def download_urls(urls, folder="lumi", dest_root=None):
    """Download up to 25 public http(s) URLs concurrently into ~/Downloads/Lumi/<folder>/."""
    if not isinstance(urls, list) or not urls:
        raise ValueError("download needs a non-empty list of URLs.")
    cleaned = []
    seen = set()
    for u in urls:
        s = str(u or "").strip()
        if s and s not in seen:
            seen.add(s)
            cleaned.append(s)
        if len(cleaned) >= _MAX_DOWNLOAD_URLS:
            break
    if not cleaned:
        raise ValueError("download needs at least one valid URL.")
    root = Path(dest_root) if dest_root is not None else (Path.home() / "Downloads" / "Lumi")
    target_dir = root / _safe_folder(folder)
    check_path(root)
    check_path(target_dir)
    target_dir.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")

    def fetch(idx_url):
        idx, raw = idx_url
        return _save_download(target_dir, f"{stamp}-{idx:02d}", *_download(raw))

    saved, failed = [], []
    with ThreadPoolExecutor(max_workers=min(6, len(cleaned)), thread_name_prefix="Lumi download") as pool:
        for idx, fut in [(i, pool.submit(fetch, (i, u))) for i, u in enumerate(cleaned, 1)]:
            try:
                saved.append(fut.result())
            except Exception as exc:  # noqa: BLE001 - report per-file failures without aborting batch
                failed.append(f"#{idx}: {exc}")
    if not saved:
        raise RuntimeError("Download failed: " + "; ".join(failed[:3]))
    msg = f"Downloaded {len(saved)} of {len(cleaned)} files to {target_dir}."
    if failed:
        msg += f" ({len(failed)} failed: {'; '.join(failed[:2])})"
    return msg
