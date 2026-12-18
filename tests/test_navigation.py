"""Only fake DNS and DevTools responses, never a real connection."""

import socket
from threading import Event
from unittest.mock import Mock

import pytest

from lumi import navigation, pilot
from lumi.browser import BrowserDesk
from lumi.workspace import Desktop


@pytest.mark.parametrize("raw", [
    "javascript:0;fetch('https://evil.example/')", "javascript:0", "data:0", "file:///C:/foo",
    "chrome://settings", "https:/broken", "http://", "http://user@host", "https://%31%32%37.0.0.1",
    "https://example.com:65536", "https://example..com", "https://-bad.example", "foo:bar",
    "https://example.com\\@localhost", "bad\n.example", "//host", "0x7f000001", "127.1", "0177.0.0.1",
])
def test_bad_go_addresses_rejected_before_dispatch(raw):
    with pytest.raises(ValueError):
        pilot.parse_line({"do": "go", "url": raw}, (1, 1))


@pytest.mark.parametrize("host", [
    "localhost", "127.0.0.1", "10.0.0.1", "192.168.1.1", "169.254.169.254", "metadata.google.internal",
    "100.64.0.1", "[::1]", "[::ffff:127.0.0.1]", "[fe80::1]",
])
def test_local_go_and_extract_need_the_exact_host(host):
    url = f"http://{host}:3000/admin"
    api = Mock()
    desk = BrowserDesk(browser=api)
    api.call.return_value = {"frameTree": {"frame": {"url": url, "id": "abc"}}}
    with pytest.raises(RuntimeError):
        desk.execute(None, pilot.Action("go", text=url), "", Event())
    api.call.assert_not_called()
    with pytest.raises(RuntimeError):
        desk.extract("text")
    api.call.assert_called_once_with("Page.getFrameTree")
    allowed = navigation.named_hosts(f"go to {host}:3000")
    canonical = host.replace("::ffff:127.0.0.1", "::ffff:7f00:1")
    assert navigation.checked_url(url, allowed) == f"http://{canonical}:3000/admin"
    assert navigation.checked_url(host + ":3000", allowed) == f"https://{canonical}:3000"


def test_dns_and_host_boundaries(monkeypatch):
    rows = [(0, 0, 0, "", ("93.184.216.34", 443)), (0, 0, 0, "", ("10.0.0.1", 443))]
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **kw: rows)
    hosts = navigation.named_hosts("read https://example.com/intranet.test and intranet.test.example")
    with pytest.raises(RuntimeError):
        navigation.checked_url("intranet.test", hosts)
    rows.pop()
    assert navigation.checked_url("intranet.test:80/path?x=1") == "https://intranet.test:80/path?x=1"
    rows.clear()
    with pytest.raises(RuntimeError):
        navigation.checked_url("intranet.test")


@pytest.mark.parametrize("url", ["chrome://settings", "file:///C:/secrets", "data:text/html,test", "about:blank", "example.com"])
def test_extract_refuses_non_web_frame_before_evaluating(url):
    api = Mock()
    api.call.return_value = {"frameTree": {"frame": {"url": url, "id": "abc"}}}
    with pytest.raises(RuntimeError):
        BrowserDesk(browser=api).extract("links")
    api.call.assert_called_once_with("Page.getFrameTree")


def test_explicit_localhost_extract_is_bound_to_frame():
    api = Mock()
    api.call.side_effect = [
        {"frameTree": {"frame": {"url": "http://localhost:8080", "id": "abc"}}},
        {"executionContextId": 5}, {"result": {"value": []}},
    ]
    desk = BrowserDesk(browser=api)
    desk.allowed_hosts = navigation.named_hosts("read localhost")
    assert "No links" in desk.extract("links")
    assert api.call.call_args.kwargs["contextId"] == 5
    assert 'location.origin === new URL("http://localhost:8080").origin' in api.call.call_args.kwargs["expression"]


def test_desktop_go_checks_before_focus_or_keyboard_input():
    desk = object.__new__(Desktop)
    desk.release, desk.foreground = Mock(), Mock()
    with pytest.raises(RuntimeError):
        desk._execute(None, pilot.Action("go", text="javascript:0;alert(1)"), "", Event())
    desk.foreground.assert_not_called()
