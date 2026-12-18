"""Recorded-shape notifications only. No browser, sockets or Qt event loop."""

import time

import pytest

from windfall.devlane import DevLane


class CDP:
    def __init__(self, **kwargs):
        self.calls = []
        self.metrics = {}
        self.pending = []
        self.lane = DevLane(self.send, **kwargs)
        self.busy = False

    def send(self, method, params):
        assert not self.busy, "nested reads steal the outer reply"
        self.busy = True
        self.calls.append((method, params))
        while self.pending:
            self.lane.event(*self.pending.pop(0))
        self.busy = False
        self.lane.sync()
        if method == "Performance.getMetrics":
            return {"metrics": [{"name": k, "value": v} for k, v in self.metrics.items()]}
        return {}

    def visit(self, url="http://localhost:5173"):
        self.lane.event("Page.frameNavigated", {"frame": {"id": "main", "url": url}})
        self.lane.sync()
        return self.lane


def console(lane, text, level="error", **extra):
    lane.event("Runtime.consoleAPICalled", {"type": level, "args": [{"value": text}], **extra})


def request(lane, ident="42", url="http://localhost:5173/api/login"):
    lane.event("Network.requestWillBeSent", {
        "requestId": ident, "timestamp": 10, "request": {
            "method": "POST", "url": url, "headers": {"Authorization": "Bearer SECRET"},
            "postData": "password=SECRET",
        },
    })


def response(lane, status, delay=0.34):
    lane.event("Network.responseReceived", {
        "requestId": "42", "timestamp": 10 + delay,
        "response": {"status": status, "url": "https://app.test/login", "headers": {"Set-Cookie": "SECRET"}},
    })


@pytest.mark.parametrize("url", [
    "http://localhost:5173", "https://127.0.0.1", "http://[::1]:80", "https://my.app.local",
    "https://APP.test/page", "https://dev.example:443/path",
])
def test_domains(url):
    cdp = CDP(origins=["https://dev.example"])
    lane = cdp.visit(url)
    cdp.visit(url)
    assert sorted(cdp.calls) == [(name + ".enable", {}) for name in ("Log", "Network", "Performance", "Runtime")]
    console(lane, "old")
    cdp.visit("https://example.com")
    assert sorted(cdp.calls[4:]) == sorted((m.replace("enable", "disable"), {}) for m, _ in cdp.calls[:4])
    assert not lane.spoken()
    assert "old" not in cdp.visit(url).report()


@pytest.mark.parametrize("url", [
    "https://localhost.evil.com", "http://127.0.0.10", "https://example.test@evil.com",
    "https://dev.example:444", "http://dev.example", "javascript://localhost", "file://localhost",
    "https://evil.com\\@localhost", "https://[::1", "about:blank", "http://localhost:bad",
])
def test_off(url):
    cdp = CDP(origins=["https://dev.example"])
    lane = cdp.visit(url)
    lane.event("Page.frameNavigated", {"frame": {"url": "http://localhost", "parentId": "main"}})
    console(lane, "untrusted")
    request(lane)
    response(lane, 500)
    assert "off" in lane.report() and not lane.spoken()
    assert not cdp.calls


def test_console_exception_log_and_checkin():
    signals = []
    lane = CDP(screenshot_on_error=lambda: signals.append(1)).visit()
    console(lane, "debug", "log")
    console(lane, "deprecated", "warning")
    assert not lane.spoken()
    trace = {"callFrames": [{"url": "http://localhost/app.js?token=SECRET", "lineNumber": 41}]}
    for _ in range(5):
        console(lane, "TypeError", stackTrace=trace)
    lane.event("Runtime.exceptionThrown", {"exceptionDetails": {
        "text": "Uncaught", "exception": {"description": "ReferenceError: foo\n at foo"},
        "url": "http://localhost/main.js", "lineNumber": 0,
    }})
    lane.event("Log.entryAdded", {"entry": {"level": "error", "source": "network", "text": "CORS blocked"}})
    lane.event("Log.entryAdded", {"entry": {"level": "info", "text": "debug"}})
    report = lane.report()
    assert "3 console errors" in report and "TypeError at app.js:42 (x5)" in report
    assert "ReferenceError: foo at main.js:1" in report and "CORS blocked" in report
    assert "1 warning: deprecated" in report and "debug" not in report and "SECRET" not in report
    assert lane.spoken() == "I saw 3 console errors."
    assert len(signals) == 7


def test_failures():
    lane = CDP().visit()
    for status, delay in [(200, 1), (404, 1), (500, .25), (500, .34)]:
        request(lane)
        response(lane, status, delay)
        lane.event("Network.loadingFinished", {"requestId": "42"})
    request(lane, url="https://user:SECRET@api.example/a?code=SECRET#SECRET")
    lane.event("Network.loadingFailed", {"requestId": "42", "timestamp": 11,
               "corsErrorStatus": {"corsError": "MissingAllowOriginHeader", "failedParameter": "SECRET"}})
    request(lane)
    lane.event("Network.loadingFailed", {"requestId": "42", "timestamp": 12, "errorText": "net::ERR_FAILED"})
    report = lane.report()
    assert "4 failed requests" in report and "200 in" not in report
    assert "POST /api/login 500 in 340 ms (x2)" in report and "404 in 1000 ms" in report
    assert "https://api.example/a CORS MissingAllowOriginHeader" in report
    assert "net::ERR_FAILED in 2000 ms" in report
    assert "SECRET" not in report and "SECRET" not in repr(lane._events)


@pytest.mark.parametrize("text", [
    "GET https://me:SECRET@api.example/path?q=SECRET", "/page?token=SECRET", "Authorization: Bearer SECRET",
    "Cookie: sid=SECRET; other=SECRET", "X-API-Key: SECRET", "https://app.test/reset/SECRET",
    "Bearer SECRET", '{"access_token": "SECRET"}', "data:text/plain,SECRET",
])
def test_secrets(text):
    lane = CDP().visit()
    console(lane, text)
    assert "SECRET" not in lane.report() + repr(lane._events)


def test_since_clear_and_caps():
    lane = CDP(capacity=3).visit()
    now = time.time()
    console(lane, "stale", timestamp=(now - 60) * 1000)
    assert not lane.spoken()
    console(lane, "evicted")
    console(lane, "repeat", timestamp=(now + 1) * 1000)
    console(lane, "repeat", timestamp=(now + 2) * 1000)
    console(lane, "later", timestamp=(now + 3) * 1000)
    assert "evicted" not in lane.report() and "(x2)" in lane.report()
    assert "(x2)" not in lane.report(now + 1.5)
    assert lane.spoken(now + 2.5) == "I saw 1 console error."
    for i in range(300):
        request(lane, str(i))
    assert len(lane._requests) == 256
    lane.clear()
    assert not lane._requests and not lane.spoken()
    assert "No errors" in lane.report()


def test_metrics_and_navigation_during_reply():
    cdp = CDP()
    lane = cdp.visit()
    cdp.metrics = {"NavigationStart": 100, "DomContentLoaded": 100.5, "JSHeapUsedSize": 1048576,
                   "LargestContentfulPaint": 101.8}
    lane.event("Page.loadEventFired", {"timestamp": 102.1})
    report = lane.report()
    assert "DOM 0.50 s" in report and "load 2.10 s" in report
    assert "JS heap 1.0 MiB" in report and "LCP 1.80 s" in report
    request(lane)
    cdp.pending.append(("Page.frameNavigated", {"frame": {"url": "https://example.com"}}))
    assert "off" in lane.report()
    assert not lane._requests and not lane._enabled
    assert all(m != "Runtime.evaluate" for m, _ in cdp.calls)


def test_leave_while_enabling():
    cdp = CDP()
    cdp.pending.append(("Page.frameNavigated", {"frame": {"url": "https://example.com"}}))
    lane = cdp.visit()
    assert cdp.calls == [("Network.enable", {}), ("Network.disable", {})]
    assert not lane.origin


def test_unsupported_metrics():
    def send(method, params):
        if method.startswith("Performance."):
            raise RuntimeError("unavailable")
        return {}

    lane = DevLane(send)
    lane.navigate("https://app.test")
    lane.sync()
    console(lane, "test")
    assert "test" in lane.report()
