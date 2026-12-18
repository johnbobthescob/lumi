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
        self.backend_id = 1
        self.focused = {
            "url": "https://x.com/home", "tag": "input", "role": "", "type": "search",
            "autocomplete": "", "label": "Search", "form": "", "password": False,
            "dialog": False, "id": "q", "name": "q",
        }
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
        if method == "Page.getFrameTree":
            return {"frameTree": {"frame": {"id": "f1", "url": self.tab_list[0]["url"]}}}
        if method == "Page.createIsolatedWorld":
            return {"executionContextId": 9}
        if method == "Runtime.evaluate":
            return {"result": {"value": dict(self.focused)}}
        return {}

    def mouse(self, kind, x, y, button="none", clicks=0, **extra):
        self.calls.append((kind, round(x), round(y), button, clicks))

    def target_at(self, x, y):
        from lumi.browser import _target_info

        tag, attrs, text = self.node
        return _target_info(tag, attrs, text, backend_id=self.backend_id, frame_id="f1")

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


def test_target_change_during_approval_refuses_browser_click(desk, monkeypatch):
    from lumi.pilot import Changed

    monkeypatch.setattr(desk, "settle", lambda *a: None)

    class Chat:
        primed = False

        def __init__(self):
            self.turns = [
                '{"do":"click","x":100,"y":100}\n{"say":"Sent.","next":"done"}',
                '{"say":"Stopped to recheck.","next":"answer"}',
            ]
            self.prompts = []

        def ask(self, prompt, image, stop, audio=None, on_text=None):
            self.prompts.append(prompt)
            text = self.turns.pop(0)
            on_text(text)
            return text

    desk.browser.node = ("button", {}, "Send")
    reviews = []

    def approve(view, act, target, reason):
        reviews.append((target, reason))
        desk.browser.node = ("button", {}, "Delete forever")
        return True

    chat = Chat()
    result = Task("send it", CODEX, "terra", conversation=chat, instant=False).run(desk, lambda *a: None, approve)
    assert len(reviews) == 1 and reviews[0][0] == "Send"
    assert not any(c[0] == "mousePressed" for c in desk.browser.calls)
    assert "target changed" in chat.prompts[1] and result.verb == "answer"

    # A same-label swap (new DOM node) or navigation after identify is also refused.
    stop = threading.Event()
    view = desk.observe(stop)
    act = parse_line({"do": "click", "x": 100, "y": 100}, view.image.size)
    desk.browser.node = ("button", {}, "Next")
    label = desk.identify(view, act, stop)
    desk.browser.backend_id = 2
    with pytest.raises(Changed):
        desk.execute(view, act, label, stop)
    label = desk.identify(view, act, stop)
    desk.browser.tab_list[0]["url"] = "https://other.example/checkout"
    with pytest.raises(Changed):
        desk.execute(view, act, label, stop)


@pytest.mark.parametrize("focused", [
    {"tag": "input", "type": "password", "label": "Password"},
    {"tag": "input", "type": "text", "autocomplete": "current-password", "label": "Passcode"},
    {"tag": "input", "type": "text", "autocomplete": "new-password", "label": "Create secret"},
])
def test_browser_refuses_typing_into_focused_password_field(desk, focused):
    desk.browser.focused.update(focused)
    with pytest.raises(RuntimeError, match="password"):
        act_on(desk, {"do": "type", "text": "hunter2"})
    assert not any(c[0] == "Input.insertText" for c in desk.browser.calls)


def test_browser_enter_on_pay_now_needs_review_while_search_typing_is_free(desk, monkeypatch):
    from lumi.providers import Stopped

    monkeypatch.setattr(desk, "reacted", lambda *a: True)
    monkeypatch.setattr(desk, "settle", lambda *a: None)

    class OneTurn:
        primed = False

        def __init__(self, reply):
            self.reply = reply

        def ask(self, prompt, image, stop, audio=None, on_text=None):
            on_text(self.reply)
            return self.reply

    # Ordinary typing and Enter in a search box need no review prompt.
    review = Mock(return_value=True)
    res = Task(
        "search rust", CODEX, "terra",
        conversation=OneTurn('{"do":"type","text":"rust"}\n{"do":"key","keys":"enter"}\n{"say":"Searched.","next":"done"}'),
        instant=False,
    ).run(desk, lambda *a: None, review)
    assert res.verb == "done"
    review.assert_not_called()
    assert ("Input.insertText", {"text": "rust"}) in desk.browser.calls

    # Enter while focus is on a "Pay now" button requires explicit review.
    desk.browser.calls.clear()
    desk.browser.focused.update({"tag": "button", "type": "", "label": "Pay now", "form": ""})
    decline = Mock(return_value=False)
    with pytest.raises(Stopped):
        Task(
            "continue", CODEX, "terra",
            conversation=OneTurn('{"do":"key","keys":"enter"}\n{"say":"Paid.","next":"done"}'),
            instant=False,
        ).run(desk, lambda *a: None, decline)
    decline.assert_called_once()
    assert "Pay now" in decline.call_args.args[3]
    assert not any(c[0] == "Input.dispatchKeyEvent" for c in desk.browser.calls)

    # Focus on an input inside a "Pay now" form: Enter requires review.
    desk.browser.focused.update({"tag": "input", "type": "text", "label": "Promo code", "form": "Pay now"})
    decline2 = Mock(return_value=False)
    with pytest.raises(Stopped):
        Task(
            "apply", CODEX, "terra",
            conversation=OneTurn('{"do":"key","keys":"enter"}\n{"say":"Done.","next":"done"}'),
            instant=False,
        ).run(desk, lambda *a: None, decline2)
    decline2.assert_called_once()
    assert "Pay now" in decline2.call_args.args[3]

    # Focus shifting during a key sequence before Enter is refused before submitting.
    from lumi.pilot import Changed

    stop = threading.Event()
    view = desk.observe(stop)
    desk.browser.focused.update({"tag": "input", "type": "search", "label": "Search", "form": ""})
    seq = parse_line({"do": "keys", "seq": ["tab", "enter"]}, view.image.size)
    label = desk.identify(view, seq, stop)
    real_press = desk.press

    def shift_on_tab(combo):
        real_press(combo)
        if combo == "tab":
            desk.browser.focused.update({"tag": "button", "type": "", "label": "Pay now"})

    monkeypatch.setattr(desk, "press", shift_on_tab)
    with pytest.raises(Changed):
        desk.execute(view, seq, label, stop)


def test_h1_browser_password_keys_refused_and_nav_allowed(desk, monkeypatch):
    # Password field refuses keys/key/ctrl+v/shift+insert/enter while allowing navigation keys.
    desk.browser.focused.update({"tag": "input", "type": "password", "label": "Password"})
    for body in (
        {"do": "keys", "seq": ["h", "u", "n", "t", "e", "r", "2"]},
        {"do": "key", "keys": "a"},
        {"do": "key", "keys": "ctrl+v"},
        {"do": "key", "keys": "shift+insert"},
        {"do": "key", "keys": "enter"},
    ):
        with pytest.raises(RuntimeError, match="password"):
            act_on(desk, body)
    assert not any(c[0] == "Input.dispatchKeyEvent" for c in desk.browser.calls)

    act_on(desk, {"do": "key", "keys": "tab"})
    assert any(c[0] == "Input.dispatchKeyEvent" and c[1]["key"] == "Tab" for c in desk.browser.calls)

    # Mid-sequence tab onto a password field refuses subsequent printable keys.
    desk.password_tabs.clear()
    desk.browser.focused.update({"tag": "input", "type": "text", "label": "Email", "password": False})
    stop = threading.Event()
    view = desk.observe(stop)
    seq = parse_line({"do": "keys", "seq": ["tab", "h", "i"]}, view.image.size)
    label = desk.identify(view, seq, stop)
    sent = []

    def shift_to_pw(combo):
        sent.append(combo)
        if combo == "tab":
            desk.browser.focused.update({"tag": "input", "type": "password", "label": "Password", "password": True})

    monkeypatch.setattr(desk, "press", shift_to_pw)
    with pytest.raises(RuntimeError, match="password"):
        desk.execute(view, seq, label, stop)
    assert sent == ["tab"]


def test_h2_browser_space_shift_enter_and_mid_sequence_recheck(desk, monkeypatch):
    from lumi.pilot import Changed, review_reason

    # Space and shift+enter on "Pay now" require review in Standard mode.
    desk.browser.focused.update({"tag": "button", "type": "", "label": "Pay now", "password": False})
    stop = threading.Event()
    view = desk.observe(stop)
    for body in ({"do": "key", "keys": "space"}, {"do": "key", "keys": "shift+enter"}, {"do": "keys", "seq": ["tab", "space"]}):
        act = parse_line(body, view.image.size)
        label = desk.identify(view, act, stop)
        assert review_reason(act, label)

    # keys ["tab", "space"] shifting onto "Pay now" is refused before sending space.
    desk.browser.focused.update({"tag": "input", "type": "search", "label": "Search", "form": "", "password": False})
    seq = parse_line({"do": "keys", "seq": ["tab", "space"]}, view.image.size)
    label = desk.identify(view, seq, stop)
    sent = []

    def shift_on_tab(combo):
        sent.append(combo)
        if combo == "tab":
            desk.browser.focused.update({"tag": "button", "type": "", "label": "Pay now"})

    monkeypatch.setattr(desk, "press", shift_on_tab)
    with pytest.raises(Changed):
        desk.execute(view, seq, label, stop)
    assert sent == ["tab"]
