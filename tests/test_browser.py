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
from lumi.workspace import View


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
        self.child_frames = []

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
            tree = {"frame": {"id": "f1", "url": self.tab_list[0]["url"]}}
            if self.child_frames:
                tree["childFrames"] = self.child_frames
            return {"frameTree": tree}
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


def test_m1a_cross_origin_iframe_and_closed_shadow_require_approval(desk):
    from lumi.providers import Stopped

    stop = threading.Event()
    view = desk.observe(stop)
    task = Task("enter details", CODEX, "terra", full_trust=True)

    # Focus ending on a cross-origin iframe or closed shadow host needs explicit approval for type/submit/keys.
    for focused in (
        {"tag": "iframe", "type": "", "label": "", "password": False},
        {"tag": "my-card", "type": "", "label": "", "password": False, "opaque": True},
    ):
        desk.browser.focused.update(focused)
        for body in (
            {"do": "type", "text": "4242"},
            {"do": "key", "keys": "enter"},
            {"do": "key", "keys": "space"},
            {"do": "keys", "seq": ["a"]},
        ):
            decline = Mock(return_value=False)
            with pytest.raises(Stopped):
                task.authorize(desk, view, parse_line(body, view.image.size), decline)
            decline.assert_called_once()
        # Navigation keys stay prompt-free.
        approve = Mock(return_value=True)
        task.authorize(desk, view, parse_line({"do": "key", "keys": "tab"}, view.image.size), approve)
        approve.assert_not_called()


def test_m1b_target_at_resolves_interactive_ancestor_and_fails_closed():
    from lumi.browser import _TARGET_ANCESTOR_JS, Browser
    from lumi.pilot import Action, review_reason

    assert "closest(" in _TARGET_ANCESTOR_JS
    assert "[role=button]" in _TARGET_ANCESTOR_JS

    # Clicking <svg> inside <button aria-label="Delete account"> resolves to the button ancestor.
    b = Browser()
    seen = []

    def fake_call(method, **params):
        seen.append((method, params))
        if method == "DOM.getNodeForLocation":
            return {"backendNodeId": 42, "frameId": "f1"}
        if method == "DOM.describeNode":
            return {"node": {"localName": "svg", "attributes": ["class", "trash-icon"]}}
        if method == "Page.createIsolatedWorld":
            return {"executionContextId": 7}
        if method == "DOM.resolveNode":
            return {"object": {"objectId": "obj-42"}}
        if method == "Runtime.callFunctionOn":
            return {"result": {"value": {
                "tag": "button", "role": "", "type": "", "autocomplete": "",
                "label": "Delete account", "password": False, "dialog": False, "opaque": False,
            }}}
        return {}

    b.call = fake_call
    info = b.target_at(100, 200)
    assert info["tag"] == "button" and info["label"] == "Delete account" and info["backend_id"] == 42
    assert review_reason(Action("click", point=(100, 200)), info["label"])

    # Ordinary link ancestor (<svg> inside <a>Documentation</a>) stays prompt-free.
    def fake_link(method, **params):
        if method == "Runtime.callFunctionOn":
            return {"result": {"value": {
                "tag": "a", "role": "", "type": "", "autocomplete": "",
                "label": "Documentation", "password": False, "dialog": False, "opaque": False,
            }}}
        return fake_call(method, **params)

    b.call = fake_link
    link_info = b.target_at(100, 200)
    assert link_info["tag"] == "a" and link_info["label"] == "Documentation"
    assert not review_reason(Action("click", point=(100, 200)), link_info["label"])

    # M1c: CDP errors in target_at fail closed instead of returning an empty target.
    b.call = Mock(side_effect=RuntimeError("CDP error"))
    with pytest.raises(RuntimeError, match="Cannot verify"):
        b.target_at(100, 200)


def test_m1c_browser_inspection_errors_fail_closed(desk, monkeypatch):
    monkeypatch.setattr(desk.browser, "target_at", Mock(side_effect=RuntimeError("CDP down")))
    with pytest.raises(RuntimeError, match="CDP down"):
        act_on(desk, {"do": "click", "x": 100, "y": 100})
    assert not any(c[0] == "mousePressed" for c in desk.browser.calls)

    # Scrolling still works smoothly without needing target_at.
    act_on(desk, {"do": "scroll", "x": 100, "y": 100, "amount": -4})
    assert any(c[0] == "mouseWheel" for c in desk.browser.calls)

    # Focus inspection failure refuses type/key/keys.
    monkeypatch.setattr(desk.browser, "call", Mock(side_effect=RuntimeError("isolated world failed")))
    for body in ({"do": "type", "text": "hi"}, {"do": "key", "keys": "enter"}, {"do": "keys", "seq": ["a"]}):
        with pytest.raises(RuntimeError):
            stop = threading.Event()
            view = View(Image.new("RGB", (1088, 510)), (0, 0, 1280, 600), 0, "x", {}, {})
            desk.identify(view, parse_line(body, view.image.size), stop)


def test_m1d_target_changing_during_browser_glide_is_refused(desk, monkeypatch):
    from lumi.pilot import Changed

    stop = threading.Event()
    view = desk.observe(stop)
    desk.browser.node = ("button", {}, "Next")
    click = parse_line({"do": "click", "x": 100, "y": 100}, view.image.size)
    label = desk.identify(view, click, stop)
    assert label == "Next"

    real_glide = desk.glide_to

    def swap_during_glide(x, y, **kw):
        real_glide(x, y, **kw)
        desk.browser.node = ("button", {}, "Delete forever")
        desk.browser.backend_id = 99

    monkeypatch.setattr(desk, "glide_to", swap_during_glide)
    with pytest.raises(Changed, match="target changed"):
        desk.execute(view, click, label, stop)
    assert not any(c[0] == "mousePressed" for c in desk.browser.calls)


@pytest.mark.parametrize("bad_url", [
    "http://127.0.0.1:8080/admin",
    "http://169.254.169.254/latest/meta-data/",
    "file:///C:/Windows/win.ini",
])
def test_m2_observe_and_execute_block_private_redirect(desk, monkeypatch, bad_url):
    screenshot = Mock(wraps=desk.browser.screenshot)
    monkeypatch.setattr(desk.browser, "screenshot", screenshot)
    desk.browser.tab_list[0]["url"] = bad_url
    desk.browser.calls.clear()

    # Direct observe() refuses, never takes a screenshot, and navigates to about:blank.
    with pytest.raises(RuntimeError, match="Blocked redirect"):
        desk.observe(threading.Event())
    screenshot.assert_not_called()
    assert ("Page.navigate", {"url": "about:blank"}) in desk.browser.calls

    # Full Task.run() never sends a screenshot to the model.
    chat = Mock(primed=False)
    with pytest.raises(RuntimeError, match="Blocked redirect"):
        Task("open example", CODEX, "terra", conversation=chat, instant=False).run(desk, lambda *a: None, None)
    chat.ask.assert_not_called()
    screenshot.assert_not_called()

    # execute() also blocks input on a redirected tab.
    desk.browser.calls.clear()
    view = View(Image.new("RGB", (1088, 510)), (0, 0, 1280, 600), 0, "x", {}, {})
    with pytest.raises(RuntimeError, match="Blocked redirect"):
        desk.execute(view, parse_line({"do": "click", "x": 100, "y": 100}, view.image.size), "", threading.Event())
    assert not any(c[0] == "mousePressed" for c in desk.browser.calls)


def test_m2_observe_allows_about_blank_preview_and_named_host(desk):
    # about:blank is allowed.
    desk.browser.tab_list[0]["url"] = "about:blank"
    assert desk.observe(threading.Event()) is not None

    # Registered build preview file:// URL is allowed for that target.
    preview_url = "file:///C:/Users/test/Lumi/demo/index.html"
    desk.browser.tab_list[0]["url"] = preview_url
    desk.windows.previews[desk.target] = (preview_url, Mock())
    assert desk.observe(threading.Event()) is not None

    # Explicitly user-named localhost is allowed.
    desk.windows.previews.clear()
    desk.browser.tab_list[0]["url"] = "http://localhost:3000/app"
    desk.allowed_hosts = frozenset({"localhost"})
    assert desk.observe(threading.Event()) is not None


def test_l2_browser_http_uses_direct_loopback_connection(monkeypatch):
    import http.client

    from lumi.browser import Browser

    seen = []

    class FakeResp:
        def __init__(self, status, data):
            self.status = status
            self._data = data

        def read(self):
            return self._data

    responses = [FakeResp(200, b'{"Browser":"Brave"}'), FakeResp(200, b"Target activated"), FakeResp(500, b"err")]

    class FakeConn:
        def __init__(self, host, port, timeout=None):
            seen.append((host, port, timeout))
            self.closed = False

        def request(self, method, path):
            seen.append((method, path))

        def getresponse(self):
            return responses.pop(0)

        def close(self):
            self.closed = True

    monkeypatch.setenv("HTTP_PROXY", "http://10.0.0.99:9999")
    monkeypatch.setattr(http.client, "HTTPConnection", FakeConn)
    b = Browser()
    b.port = 9222
    assert b.http("/json/version") == {"Browser": "Brave"}
    assert b.http("/json/activate/1") == "Target activated"
    with pytest.raises(OSError, match="HTTP 500"):
        b.http("/json/list")
    assert seen[0] == ("127.0.0.1", 9222, 3) and seen[1] == ("GET", "/json/version")


@pytest.mark.parametrize("seq, trigger", [
    (["enter", "h", "u", "n", "t"], "enter"),
    (["alt+p", "ctrl+v"], "alt+p"),
    (["shift+f6", "a"], "shift+f6"),
])
def test_browser_keys_rechecks_password_after_any_non_plain_key(desk, monkeypatch, seq, trigger):
    desk.browser.focused.update({"tag": "input", "type": "text", "label": "Email", "password": False})
    stop = threading.Event()
    view = desk.observe(stop)
    act = parse_line({"do": "keys", "seq": seq}, view.image.size)
    label = desk.identify(view, act, stop)
    sent = []

    def shift_to_pw(combo):
        sent.append(combo)
        if combo == trigger:
            desk.browser.focused.update({"tag": "input", "type": "password", "label": "Password", "password": True})

    monkeypatch.setattr(desk, "press", shift_to_pw)
    with pytest.raises(RuntimeError, match="password"):
        desk.execute(view, act, label, stop)
    assert sent == [trigger]


def test_browser_keys_alt_left_rechecks_url_and_focus(desk, monkeypatch):
    from lumi.pilot import Changed

    stop = threading.Event()
    view = desk.observe(stop)

    # Case 1: alt+left navigates back to a private URL -> blocked before typing "a".
    act = parse_line({"do": "keys", "seq": ["alt+left", "a", "b"]}, view.image.size)
    label = desk.identify(view, act, stop)
    sent = []

    def back_to_private(combo):
        sent.append(combo)
        if combo == "alt+left":
            desk.browser.tab_list[0]["url"] = "http://127.0.0.1:8080/admin"

    monkeypatch.setattr(desk, "press", back_to_private)
    with pytest.raises(RuntimeError, match="Blocked redirect"):
        desk.execute(view, act, label, stop)
    assert sent == ["alt+left"]

    # Case 2: alt+left navigates back to another public page -> refused before typing "a".
    desk.browser.tab_list[0]["url"] = "https://x.com/home"
    label = desk.identify(view, act, stop)
    sent.clear()

    def back_to_other_public(combo):
        sent.append(combo)
        if combo == "alt+left":
            desk.browser.tab_list[0]["url"] = "https://other.example/page"
            desk.browser.focused["url"] = "https://other.example/page"

    monkeypatch.setattr(desk, "press", back_to_other_public)
    with pytest.raises(Changed, match="page or focused field changed"):
        desk.execute(view, act, label, stop)
    assert sent == ["alt+left"]


def test_browser_plain_keys_are_cheap_and_ordinary_use_is_prompt_free(desk, monkeypatch):
    from lumi.pilot import review_reason

    stop = threading.Event()
    view = desk.observe(stop)

    # Typing "hello" via keys in a search box does not re-inspect focus per char and needs no review.
    active_calls = []
    real_active = desk._active_element

    def counted_active():
        active_calls.append(1)
        return real_active()

    monkeypatch.setattr(desk, "_active_element", counted_active)
    seq = parse_line({"do": "keys", "seq": ["h", "e", "l", "l", "o"]}, view.image.size)
    label = desk.identify(view, seq, stop)
    assert not review_reason(seq, label, opaque=desk.target_opaque)
    active_calls.clear()
    desk.execute(view, seq, label, stop)
    assert len(active_calls) == 1  # only the upfront _verify_focus, not per char

    # Tab between ordinary fields stays prompt-free and succeeds.
    tab_seq = parse_line({"do": "keys", "seq": ["tab", "tab"]}, view.image.size)
    label = desk.identify(view, tab_seq, stop)
    assert not review_reason(tab_seq, label, opaque=desk.target_opaque)
    desk.execute(view, tab_seq, label, stop)

    # Right-click on an ordinary element succeeds without review.
    desk.browser.node = ("a", {"href": "https://docs.rs"}, "Documentation")
    rc = parse_line({"do": "right", "x": 100, "y": 100}, view.image.size)
    label = desk.identify(view, rc, stop)
    assert label == "Documentation" and not review_reason(rc, label, opaque=desk.target_opaque)
    desk.execute(view, rc, label, stop)
    px, py = view.position((100, 100))
    assert ("mousePressed", px, py, "right", 1) in desk.browser.calls


def test_browser_refuses_right_and_drag_on_password_input(desk):
    stop = threading.Event()
    view = desk.observe(stop)
    for node in (
        ("input", {"type": "password"}, ""),
        ("input", {"type": "text", "autocomplete": "current-password"}, ""),
    ):
        desk.browser.node = node
        desk.browser.calls.clear()
        for body in (
            {"do": "right", "x": 100, "y": 100},
            {"do": "drag", "x": 10, "y": 10, "x2": 100, "y2": 100},
        ):
            act = parse_line(body, view.image.size)
            with pytest.raises(RuntimeError, match="password"):
                desk.identify(view, act, stop)
            with pytest.raises(RuntimeError, match="password"):
                desk.execute(view, act, "", stop)
        assert not any(c[0] == "mousePressed" for c in desk.browser.calls)


def test_target_at_marks_closed_shadow_and_custom_elements_opaque(desk):
    from lumi.browser import _TARGET_ANCESTOR_JS, Browser
    from lumi.providers import Stopped

    assert "shadowRoot" in _TARGET_ANCESTOR_JS

    def make_browser(node_desc, js_val):
        b = Browser()

        def fake_call(method, **params):
            if method == "DOM.getNodeForLocation":
                return {"backendNodeId": 77, "frameId": "f1"}
            if method == "DOM.describeNode":
                return {"node": node_desc}
            if method == "Page.createIsolatedWorld":
                return {"executionContextId": 3}
            if method == "DOM.resolveNode":
                return {"object": {"objectId": "obj-77"}}
            if method == "Runtime.callFunctionOn":
                return {"result": {"value": js_val}}
            return {}

        b.call = fake_call
        return b

    plain_js = {"tag": "div", "role": "", "type": "", "autocomplete": "", "label": "Card",
                "password": False, "dialog": False, "opaque": False}

    # Closed shadowRoot on a <div> host -> opaque=True even if JS reports opaque=False.
    closed_info = make_browser(
        {"localName": "div", "attributes": [], "shadowRoots": [{"shadowRootType": "closed"}]},
        plain_js,
    ).target_at(50, 50)
    assert closed_info["opaque"] is True

    # Custom element with no open shadowRoot -> opaque=True.
    custom_info = make_browser(
        {"localName": "my-pay-button", "attributes": []},
        dict(plain_js, tag="my-pay-button"),
    ).target_at(50, 50)
    assert custom_info["opaque"] is True

    # Custom element with an open shadowRoot -> opaque=False.
    open_info = make_browser(
        {"localName": "my-open-card", "attributes": [], "shadowRoots": [{"shadowRootType": "open"}]},
        dict(plain_js, tag="my-open-card"),
    ).target_at(50, 50)
    assert open_info["opaque"] is False

    # Opaque clicks require review even in full_trust, while ordinary links stay prompt-free.
    stop = threading.Event()
    view = desk.observe(stop)
    task = Task("click it", CODEX, "terra", full_trust=True)
    for target in (closed_info, custom_info):
        desk.browser.target_at = lambda x, y, t=target: t
        decline = Mock(return_value=False)
        with pytest.raises(Stopped):
            task.authorize(desk, view, parse_line({"do": "click", "x": 50, "y": 50}, view.image.size), decline)
        decline.assert_called_once()

    desk.browser.target_at = lambda x, y: {
        "tag": "a", "role": "", "type": "", "attrs": {}, "text": "Docs", "label": "Docs",
        "backend_id": 5, "frame_id": "f1", "password": False, "dialog": False, "opaque": False,
    }
    approve = Mock(return_value=True)
    task.authorize(desk, view, parse_line({"do": "click", "x": 50, "y": 50}, view.image.size), approve)
    approve.assert_not_called()


def test_check_current_url_fails_closed_on_empty_and_checks_child_frames(desk, monkeypatch):
    screenshot = Mock(wraps=desk.browser.screenshot)
    monkeypatch.setattr(desk.browser, "screenshot", screenshot)

    # Empty URL fails closed and never screenshots.
    desk.browser.tab_list[0]["url"] = ""
    with pytest.raises(RuntimeError, match="Cannot verify"):
        desk.observe(threading.Event())
    screenshot.assert_not_called()

    # Public page embedding a private iframe (direct or nested) is blocked before screenshot.
    desk.browser.tab_list[0]["url"] = "https://example.com/article"
    for child_frames in (
        [{"frame": {"id": "f2", "url": "http://127.0.0.1:8080/secret"}}],
        [{"frame": {"id": "f2", "url": "https://www.youtube.com/embed/abc"},
          "childFrames": [{"frame": {"id": "f3", "url": "http://127.0.0.1:8080/inner"}}]}],
    ):
        desk.browser.child_frames = child_frames
        desk.browser.calls.clear()
        with pytest.raises(RuntimeError, match="Blocked redirect"):
            desk.observe(threading.Event())
        screenshot.assert_not_called()
        assert ("Page.navigate", {"url": "about:blank"}) in desk.browser.calls

    # Public page with a normal YouTube embed + about:blank + about:srcdoc + empty frame stays observable.
    desk.browser.child_frames = [
        {"frame": {"id": "f2", "url": "https://www.youtube.com/embed/dQw4w9WgXcQ"}},
        {"frame": {"id": "f3", "url": "about:blank"}},
        {"frame": {"id": "f4", "url": "about:srcdoc"}},
        {"frame": {"id": "f5", "url": ""}},
    ]
    assert desk.observe(threading.Event()) is not None
    screenshot.assert_called_once()
