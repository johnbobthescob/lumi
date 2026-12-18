"""Lumi's own browser, with a fake DevTools connection. No browser, input or network."""

import socket
import threading
from unittest.mock import Mock

import pytest
from PIL import Image

from lumi import config
from lumi.browser import NOTE, BrowserDesk
from lumi.drive import Drive
from lumi.pilot import Task, context, parse_line
from lumi.providers import CODEX


class FakeBrowser:
    def __init__(self):
        self.calls = []
        self.node = ("button", {}, "Post")
        self.tab_list = [{"id": "a", "title": "Home / X", "url": "https://x.com/home"}, {"id": "b", "title": "Docs", "url": "https://docs.rs"}]

    def start(self, rect, stop=None):
        self.calls.append(("start", rect))

    def attach(self, tab=None):
        pass

    def close(self):
        self.calls.append(("close",))

    def tabs(self):
        return self.tab_list

    def current(self):
        return self.tab_list[0]

    def screenshot(self, quality=75):
        return Image.new("RGB", (1920, 900), "white")

    def viewport(self):
        return 1280, 600

    def call(self, method, **params):
        self.calls.append((method, params))
        if method == "Page.getNavigationHistory":
            return {"currentIndex": 1, "entries": [{"id": 7}, {"id": 8}]}
        return {}

    def mouse(self, kind, x, y, button="none", clicks=0, **extra):
        self.calls.append((kind, round(x), round(y), button, clicks))

    def node_at(self, x, y):
        return self.node

    def new_tab(self, url="about:blank"):
        self.calls.append(("new_tab",))

    def close_tab(self):
        self.calls.append(("close_tab",))

    def switch(self, tab):
        self.calls.append(("switch", tab["id"]))


@pytest.fixture
def desk(monkeypatch):
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **kw: [(0, 0, 0, "", ("93.184.216.34", 443))])
    d = BrowserDesk((1920, 0, 3840, 1080), FakeBrowser())
    with d:
        yield d


def act_on(desk, body):
    stop = threading.Event()
    view = desk.observe(stop)
    act = parse_line(body, view.image.size)
    label = desk.identify(view, act, stop)
    desk.execute(view, act, label, stop)
    return label


def test_the_model_sees_the_page_and_its_tabs(desk):
    view = desk.observe(threading.Event())
    assert view.image.size == (1088, 510) and view.rect == (0, 0, 1280, 600)
    assert view.title.startswith("Lumi's browser • Home / X")
    assert {i: w.title for i, w in view.windows.items()} == {1: "Home / X", 2: "Docs"}
    assert NOTE in context(view, "scroll my feed", [], True)
    assert desk.touched() is False  # using your own PC never pauses it


def test_clicks_land_in_page_pixels_and_name_the_target(desk):
    assert act_on(desk, {"do": "click", "x": 544, "y": 255}) == "Post"
    assert ("mousePressed", 640, 300, "left", 1) in desk.browser.calls


def test_scrolling_and_typing_go_straight_into_the_page(desk):
    act_on(desk, {"do": "scroll", "x": 10, "y": 10, "amount": -5})
    assert ("mouseWheel", 11, 11, "none", 0) in desk.browser.calls
    act_on(desk, {"do": "type", "text": "rust gui crates"})
    assert ("Input.insertText", {"text": "rust gui crates"}) in desk.browser.calls


def test_password_fields_are_left_to_the_user(desk):
    desk.browser.node = ("input", {"type": "password"}, "")
    act_on(desk, {"do": "click", "x": 100, "y": 100})
    with pytest.raises(RuntimeError, match="password"):
        act_on(desk, {"do": "type", "text": "hunter2"})


def test_browser_shortcuts_become_page_commands(desk):
    act_on(desk, {"do": "key", "keys": "ctrl+t"})
    act_on(desk, {"do": "key", "keys": "alt+left"})
    act_on(desk, {"do": "switch", "window": 2})
    calls = desk.browser.calls
    assert ("new_tab",) in calls and ("switch", "b") in calls
    assert ("Page.navigateToHistoryEntry", {"entryId": 7}) in calls


def test_apps_are_off_limits_in_browser_mode(desk):
    for body in ({"do": "open", "app": "Spotify"}, {"do": "find", "text": "x"}):
        with pytest.raises(RuntimeError):
            act_on(desk, body)


def test_go_navigates_without_an_address_bar(desk):
    act_on(desk, {"do": "go", "url": "x.com"})
    assert ("Page.navigate", {"url": "https://x.com"}) in desk.browser.calls


def test_a_full_task_runs_in_the_browser(desk):
    class Chat:
        primed = False
        def __init__(self):
            self.prompts = []

        def ask(self, prompt, image, stop, audio=None, on_text=None):
            self.prompts.append(prompt)
            text = '{"do":"go","url":"x.com"}\n{"say":"Opened X.","next":"done"}'
            on_text(text)
            return text

    result = Task("open x", CODEX, "terra", conversation=Chat(), instant=False).run(desk, lambda *a: None, lambda *a: None)
    assert result.verb == "done"


@pytest.mark.parametrize("saved, browser", [(None, True), (config.BROWSER_MODE, True), (config.SCREEN_MODE, False)])
def test_workspace_defaults_to_browser_and_respects_saved_choice(saved, browser):
    assert config.WORKSPACES[0] == config.BROWSER_MODE  # first choice in Settings
    owner = Mock(live=True)
    settings = {} if saved is None else {"workspace": saved}
    owner.settings.value.side_effect = settings.get
    Drive.start_drive(owner, "Read this page", None)
    assert owner.lanes.browser is browser
    owner.settings.setValue.assert_not_called()


def test_workspace_can_be_changed_by_voice():
    assert config.resolve("work in", "your own browser") == ("workspace", config.BROWSER_MODE)
    assert config.resolve("mode", "whole screen") == ("workspace", config.SCREEN_MODE)


class SlowSocket:
    """A tab that never answers, or one that has closed."""

    def __init__(self, error):
        self.error = error

    def send(self, data):
        pass

    def recv(self, timeout=None):
        raise self.error


def test_a_busy_page_is_a_failed_step_not_a_dead_task():
    from websockets.exceptions import ConnectionClosedError

    from lumi.browser import Browser

    b = Browser()
    b.ws = SlowSocket(TimeoutError("timed out"))
    with pytest.raises(RuntimeError, match="too busy"):
        b.call("Page.captureScreenshot", timeout=0.05)
    b.ws = SlowSocket(ConnectionClosedError(None, None))
    with pytest.raises(RuntimeError, match="Lost the connection"):
        b.call("Page.captureScreenshot")
    assert b.ws is None
    with pytest.raises(RuntimeError, match="isn't connected"):
        b.call("Page.captureScreenshot")


def test_consent_is_scoped_by_workspace_and_provider(monkeypatch):
    from lumi import drive

    saved = {"desktop_consent": True}
    owner = Mock(client=CODEX, consent=set())
    owner.settings.value.side_effect = lambda k, default, *args: saved.get(k, default)
    owner.settings.setValue.side_effect = saved.__setitem__
    sheet = Mock()
    sheet.return_value.exec.side_effect = [True, False, True, False]
    monkeypatch.setattr(drive, "Sheet", sheet)
    monkeypatch.setattr(drive, "button", Mock())
    assert Drive.authorize_display(owner)
    owner.consent.clear()
    assert Drive.authorize_display(owner)
    saved["workspace"] = config.SCREEN_MODE
    assert not Drive.authorize_display(owner)
    assert Drive.authorize_display(owner)
    owner.client = "Claude Code"
    assert not Drive.authorize_display(owner)
    assert sheet.call_count == 4
