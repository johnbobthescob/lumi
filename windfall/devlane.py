"""Per-tab diagnostics. All methods run on the browser worker, never the Qt thread.

Supply send(method, params) -> result, forward CDP notifications to event(), and
call sync() after a command's reply. Never read the socket inside event().
Use a fresh instance per attachment. since is Unix time in seconds.
"""

import re
import time
from collections import Counter, OrderedDict, deque
from urllib.parse import urlsplit

from .log import log, short

_DOMAINS = ("Network", "Runtime", "Log", "Performance")
_SECRET = re.compile(
    r"""(?ix)\b(?:[\w-]*(?:authorization|cookie|token|api[-_]?key|secret|password|session|signature)|"""
    r"""bearer|basic|key|auth)\b["']?\s*(?:[:=]\s*|\s+).+"""
)


def _origin(url):
    try:
        parts = urlsplit(url)
        if parts.scheme not in ("http", "https") or not parts.hostname or "\\" in parts.netloc:
            return None
        port = parts.port
        if port is None:
            port = 443 if parts.scheme == "https" else 80
        return parts.scheme, parts.hostname, port
    except ValueError:
        return None


def _clean(value):
    # Drop query strings, fragments, URL credentials and credential-bearing
    # header lines even when a console message quotes the offending request.
    text = str(value)[:4096]
    text = re.sub(r"(?i)(//)[^/\s?#]*@", r"\1", text)
    text = re.sub(r"[?#]\S*", "", text)
    text = re.sub(r"(?i)\b(?:data|blob):\S+", "[redacted]", text)
    text = re.sub(r"(?i)(/(?:token|reset|invite|auth|secret)/)[^/\s]+", r"\1[redacted]", text)
    text = re.sub(r"[\w-]{32,}", "[redacted]", text)
    return short(_SECRET.sub("[redacted]", text), 200)


def _location(data):
    frames = data.get("stackTrace", {}).get("callFrames", [])
    frame = frames[0] if frames else data
    name = _clean(frame.get("url", "")).rsplit("/", 1)[-1]
    line = frame.get("lineNumber")
    if name and isinstance(line, int):
        name += f":{line + 1}"
    return f" at {name}" if name else ""


class DevLane:
    def __init__(self, send, origins=(), *, capacity=128, screenshot_on_error=None):
        self.send = send
        self.origins = {origin for url in origins if (origin := _origin(url))}
        self.screenshot_on_error = screenshot_on_error  # nonblocking signal only
        self.origin = None
        self.preview_url = None  # exact entry page explicitly opened by Windfall for this target
        self._enabled = set()
        self._failed = set()
        self._syncing = False
        self._events = deque(maxlen=capacity)
        self._requests = OrderedDict()
        self._generation = 0
        self.clear()

    def clear(self):
        self._events.clear()
        self._requests.clear()
        self._timing = {}
        self._load = None
        self._cutoff = time.time()

    def navigate(self, url):
        """Committed top frame only. An origin change discards the previous report."""
        origin = _origin(url)
        if origin:
            host = origin[1]
            if not (host in ("localhost", "127.0.0.1", "::1") or host.endswith((".local", ".test"))
                    or origin in self.origins):
                origin = None
        if self.preview_url and url == self.preview_url:
            origin = url
        if origin != self.origin:
            self.clear()
            self.origin = origin
        self._generation += 1
        self._failed.clear()
        self._timing = {}
        self._load = None

    def sync(self):
        """Reconcile subscriptions after the outer call, including navigation during enable."""
        if self._syncing:
            return
        self._syncing = True
        try:
            for domain in _DOMAINS:
                if bool(self.origin) != (domain in self._enabled):
                    self._toggle(domain, bool(self.origin))
            # A navigation can arrive inside any of the above replies.
            if not self.origin:
                for domain in tuple(self._enabled):
                    self._toggle(domain, False)
        finally:
            self._syncing = False

    def _toggle(self, domain, enable):
        method = domain + (".enable" if enable else ".disable")
        if enable and domain in self._failed:
            return
        try:
            self.send(method, {})
        except RuntimeError:
            self._failed.add(domain)
            log.debug("DevTools diagnostics unavailable for %s", method)
            return
        if enable:
            self._enabled.add(domain)
        else:
            self._enabled.discard(domain)

    def event(self, method, params):
        if method == "Page.frameNavigated":
            frame = params["frame"]
            if not frame.get("parentId"):
                self.navigate(frame.get("url", ""))
            return
        if not self.origin:
            return
        if method == "Page.loadEventFired":
            self._load = params["timestamp"]
        elif method.startswith("Network."):
            self._network(method, params)
        elif method == "Runtime.consoleAPICalled" and params["type"] in ("error", "warning", "assert"):
            args = params.get("args", [])[:6]
            text = " ".join(str(arg.get("value", arg.get("description", arg.get("type", ""))))[:512]
                            for arg in args)
            self._console(params, params["type"], text, params)
        elif method == "Runtime.exceptionThrown":
            details = params["exceptionDetails"]
            text = details.get("exception", {}).get("description") or details.get("text", "Exception")
            self._console(params, "error", text, details)
        elif method == "Log.entryAdded":
            entry = params["entry"]
            if entry["level"] in ("error", "warning"):
                self._console(entry, entry["level"], entry["text"], entry)

    def _console(self, event, level, text, source):
        # Runtime and Log can replay buffered messages on enable.
        when = event.get("timestamp", time.time() * 1000) / 1000
        if when >= self._cutoff:
            kind = "warning" if level == "warning" else "console error"
            self._record(kind, _clean(text.split("\n", 1)[0]) + _location(source), when)

    def _record(self, kind, text, when, elapsed=""):
        self._events.append((when, kind, short(text, 260), elapsed))
        if self.screenshot_on_error and kind != "warning":
            try:
                self.screenshot_on_error()
            except Exception:  # noqa: BLE001 - optional signals must never break browser input
                log.debug("Dev lane screenshot signal failed")

    def _network(self, method, data):
        ident = data.get("requestId")
        if method == "Network.requestWillBeSent":
            req = data["request"]
            url = req["url"]
            if _origin(url) == self.origin:
                url = urlsplit(url).path or "/"
            self._requests[ident] = (_clean(req["method"]), _clean(url), data["timestamp"])
            if len(self._requests) > 256:
                self._requests.popitem(last=False)
            return
        if method == "Network.loadingFinished":
            self._requests.pop(ident, None)
            return
        if method not in ("Network.responseReceived", "Network.loadingFailed"):
            return
        response = data.get("response", {})
        if response and not 400 <= response["status"] < 600:
            return
        request = self._requests.pop(ident, None)
        if request:
            verb, url, start = request
        elif response:
            verb, url, start = "", _clean(response["url"]), response.get("timing", {}).get("requestTime")
        else:
            # Ignore late failures from discarded requests after an origin switch.
            return
        if response:
            reason = str(response["status"])
        elif cors := data.get("corsErrorStatus"):
            reason = "CORS " + _clean(cors["corsError"])
        else:
            reason = _clean(data.get("blockedReason") or data.get("errorText", "failed"))
        elapsed = ""
        if start is not None and "timestamp" in data:
            elapsed = f" in {max(0, data['timestamp'] - start) * 1000:.0f} ms"
        self._record("failed request", f"{verb} {url} {reason}".strip(), time.time(), elapsed)

    def _sample(self):
        generation = self._generation
        try:
            result = self.send("Performance.getMetrics", {})
        except RuntimeError:
            log.debug("Dev lane metrics unavailable")
            return
        if generation != self._generation:
            return
        values = {m["name"]: m["value"] for m in result.get("metrics", [])}
        start = values.get("NavigationStart")
        if start is not None:
            for name, end in (("DOM", values.get("DomContentLoaded")), ("FMP", values.get("FirstMeaningfulPaint")),
                              ("LCP", values.get("LargestContentfulPaint")), ("load", self._load or values.get("LoadEventEnd"))):
                if end and end >= start:
                    self._timing[name] = f"{end - start:.2f} s"
        if "JSHeapUsedSize" in values:
            self._timing["JS heap"] = f"{values['JSHeapUsedSize'] / 1048576:.1f} MiB"

    def _groups(self, since):
        groups = {}
        timings = {}
        for when, kind, text, elapsed in reversed(self._events):
            if since is None or when >= since:
                text += timings.setdefault((kind, text), elapsed)
                groups.setdefault(kind, Counter())[text] += 1
        return groups

    def report(self, since=None):
        if self.origin:
            self._sample()
        if not self.origin:
            return "Dev diagnostics are off for this origin."
        lines = []
        for kind, counts in self._groups(since).items():
            samples = [msg + (f" (x{n})" if n > 1 else "") for msg, n in list(counts.items())[:4]]
            lines.append(f"{len(counts)} {kind}{'s' if len(counts) != 1 else ''}: " + "; ".join(samples))
        if not lines:
            lines.append("No errors or warnings recorded.")
        if self._timing:
            lines.append(", ".join(f"{key} {value}" for key, value in self._timing.items()))
        return "\n".join(lines)

    def spoken(self, since=None):
        """Only counts reach speech. Empty means no check-in is needed."""
        groups = self._groups(since)
        parts = [f"{len(items)} {kind}{'s' if len(items) != 1 else ''}"
                 for kind, items in groups.items() if kind != "warning"]
        return "I saw " + " and ".join(parts) + "." if parts else ""
