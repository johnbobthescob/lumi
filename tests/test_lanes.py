"""Two workers, one browser and one listener. No real process, input, audio or UI."""

import io
import json
import threading
from collections import OrderedDict
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from PIL import Image

from lumi import drive
from lumi.browser import Browser, BrowserDesk, BrowserWindows
from lumi.codex import Conversation
from lumi.lanes import Lanes, route
from lumi.pilot import Action, Task
from lumi.providers import CODEX, Stopped


@pytest.mark.parametrize("prefix", ["also", "Meanwhile,", "at the same time", "in another tab",
                                    "new task:", "second agent", "Orange,"])
def test_second_job_requires_browser_mode(prefix):
    words = f"{prefix} open youtube"
    assert route(words, ["Blue"], True) == ("start", "Orange", "open youtube")
    action, _, message = route(words, ["Blue"], False)
    assert action == "notice" and "Whole screen" in message


def test_only_an_explicit_prefix_starts_a_job():
    for text in ("no, the second one", "open another tab", "try orange", "alsoish", "blueberry pie"):
        assert route(text, ["Blue"], True) == ("steer", "Blue", text)
    assert route("also open youtube", ["Blue", "Orange"], True).action == "notice"
    assert route("Orange, stop", ["Blue"], True).action == "notice"
    assert route("Orange: scroll down", ["Blue", "Orange"], True) == ("steer", "Orange", "scroll down")
    assert route("Blue, STOP, stop.", ["Blue", "Orange"], True).action == "stop"


class Driver(drive.Drive):
    """Exercise the GUI-side lifecycle with inert workers and an already open mic."""

    def __init__(self):
        self.lanes = Lanes(browser=True)
        self.work = None
        self.chats = {}
        self.previous = {}
        self.client = CODEX
        self.settings = Mock()
        self.settings.value.return_value = "Auto"
        self.model_id = lambda: "terra"
        self.desktop_mode = lambda: True
        self.desktop_hud = Mock()
        self.interrupt = Mock()
        self.pill = Mock()
        self.pointers = {"Blue": Mock(), "Orange": Mock()}
        self.run_worker = Mock()
        self.reviews = []
        self.review_dialog = None
        self.steering = threading.Event()
        self.listening = self.flow_turn = None
        self.start_lane("Blue", "open x")


def test_latest_address_and_per_lane_stop():
    owner = Driver()
    blue = owner.driving
    owner.route_voice("also open youtube")
    orange = owner.driving
    assert orange is not blue and not orange.instant and not blue.instant
    assert orange.conversation is not blue.conversation
    assert orange.conversation.server is blue.conversation.server
    assert owner.interrupt.arm.call_count == 1
    owner.route_voice("no, the second one")
    owner.route_voice("Blue, go back")
    owner.route_voice("scroll down")
    assert orange.added == ["no, the second one"]
    assert blue.added == ["go back", "scroll down"]
    owner.route_voice("Orange, stop")
    assert orange.stop.is_set() and not blue.stop.is_set()
    owner.finish_drive(owner.lanes.find(orange.stop), None, Stopped())
    assert owner.driving is blue and owner.work is owner.lanes
    owner.pointers["Orange"].hide.assert_called_once()
    owner.pointers["Blue"].hide.assert_not_called()
    owner.interrupt.clear.assert_not_called()


def test_emergency_stop_reaches_both_even_after_addressing_blue():
    owner = Driver()
    owner.route_voice("Orange, open GitHub")
    owner.route_voice("Blue, scroll down")
    owner.interrupt.arm.call_args.args[0].set()
    assert owner.work.is_set()
    assert all(lane.task.stop.is_set() for lane in owner.lanes.active.values())


def test_listener_outlives_first_worker(monkeypatch):
    owner = Driver()
    token = owner.steering
    blue = owner.driving
    owner.route_voice("Orange, open GitHub")
    owner.finish_drive(owner.lanes.find(blue.stop), Action("done", "Done"), None)
    assert owner.steering is token
    owner.listen_while_driving = Mock()
    monkeypatch.setattr(drive.talk, "is_echo", lambda _: False)
    owner.redirect_drive(blue, token, "no, the second one")
    assert owner.driving.added == ["no, the second one"]
    owner.listen_while_driving.assert_called_once_with(owner.driving)
    owner.redirect_drive(blue, token, "stop")  # stale notification
    assert not owner.driving.stop.is_set()


def test_one_real_mouse():
    lanes = Lanes()
    lanes.start("Blue", Task("x", CODEX, "terra"))
    with pytest.raises(ValueError, match="unavailable"):
        lanes.start("Orange", Task("y", CODEX, "terra"))


class FakeBrowser:
    def __init__(self, pages):
        self.pages = pages
        self.attached = []
        self.missing = False

    def start(self, rect):
        return False

    def tabs(self):
        return list(self.pages)

    def attach(self, tab):
        self.attached.append(tab["id"])

    switch = attach

    def new_window(self):
        self.pages.append({"id": "orange", "title": "Orange"})
        return "orange"

    def new_tab(self):
        target = self.attached[-1] + "-tab"
        self.pages.insert(0, {"id": target, "title": target})
        return target

    def close_tab(self):
        self.pages[:] = [p for p in self.pages if p["id"] != self.attached[-1]]

    def close(self):
        pass

    def screenshot(self):
        if self.missing:
            self.missing = False
            raise RuntimeError("disconnected")
        return Image.new("RGB", self.viewport())

    def viewport(self):
        return 80, 80

    def active_element(self):
        return {}

    def page_url(self):
        return "about:blank"


def test_target_ownership_across_tab_changes_closure_and_followups():
    windows = BrowserWindows()
    pages = [{"id": "blue", "title": "Blue"}]
    stop = threading.Event()
    first, second = FakeBrowser(pages), FakeBrowser(pages)
    with (BrowserDesk(browser=first, windows=windows) as blue,
          BrowserDesk(browser=second, windows=windows, lane="Orange") as orange):
        assert first.attached == ["blue"] and second.attached == ["orange"]
        orange.press("ctrl+t")
        blue.press("ctrl+t")
        pages.append({"id": "popup", "title": "Child", "openerId": "orange"})
        pages.insert(0, {"id": "other", "title": "Unrelated"})
        view = orange.observe(stop)
        assert [w.title for w in view.windows.values()] == ["orange-tab", "Orange", "Child"]
        assert [w.title for w in blue.observe(stop).windows.values()] == ["blue-tab", "Blue"]
        with pytest.raises(RuntimeError, match="no tab"):
            orange.identify(view, Action("switch", number=4), stop)
        orange.execute(view, Action("switch", number=2), "", stop)
        orange.press("ctrl+w")
        assert second.attached == ["orange", "orange-tab", "orange", "orange-tab"]
        second.missing = True
        assert "orange-tab" in orange.observe(stop).title
        assert second.attached[-1] == "orange-tab"
        with pytest.raises(RuntimeError, match="this window"):
            orange.select({"id": "blue"})
    with BrowserDesk(browser=first, windows=windows):
        assert first.attached[-1] == "blue-tab"
    with BrowserDesk(browser=second, windows=windows, lane="Orange"):
        assert second.attached[-1] == "orange-tab"


def test_missing_target_never_attaches_to_the_first_page(monkeypatch):
    browser = FakeBrowser([{"id": "blue"}])
    browser.new_window = lambda: "not-ready"
    monkeypatch.setattr("lumi.browser.time.sleep", lambda _: None)
    with pytest.raises(RuntimeError, match="didn't appear"), BrowserDesk(browser=browser, lane="Orange"):
        pytest.fail("must not enter a foreign tab")
    assert not browser.attached


def test_window_creation_uses_the_browser_socket(monkeypatch):
    socket = Mock()
    socket.recv.return_value = json.dumps({"id": 1, "result": {"targetId": "new"}})
    connect = Mock()
    connect.return_value.__enter__ = Mock(return_value=socket)
    connect.return_value.__exit__ = Mock(return_value=False)
    monkeypatch.setattr("websockets.sync.client.connect", connect)
    browser = Browser()
    browser.http = Mock(return_value={"webSocketDebuggerUrl": "ws://fake/browser"})
    assert browser.new_window() == "new"
    assert connect.call_args.args[0] == "ws://fake/browser"
    sent = json.loads(socket.send.call_args.args[0])
    assert sent["method"] == "Target.createTarget"
    assert sent["params"]["newWindow"] and sent["params"]["background"]


def test_shared_server_routes_replies_and_deltas_to_only_their_chat():
    blue = Conversation("terra")
    server = blue.server
    orange = Conversation("terra", server=server)
    server.proc = SimpleNamespace(stdin=io.BytesIO(), poll=lambda: None)
    for chat, thread in ((blue, "b"), (orange, "o")):
        server.clients.add(chat)
        chat.proc = server.proc
        chat.thread_id = thread
        chat.current = "turn-" + thread
        assert chat.steer(thread)
    assert blue.lock is not orange.lock
    assert blue.steers == {1: "b"} and orange.steers == {2: "o"}
    server.dispatch({"id": 2, "error": {"message": "too late"}})
    server.dispatch({"method": "item/agentMessage/delta", "params": {"threadId": "o", "delta": "orange"}})
    server.dispatch({"id": 1, "result": {}})
    assert blue.settle_steer(blue.events.get_nowait()) and not blue.missed
    assert orange.settle_steer(orange.events.get_nowait()) and orange.missed == ["o"]
    assert orange.events.get_nowait()["params"]["delta"] == "orange"
    assert blue.events.empty() and orange.events.empty()
    orange.close()
    assert server.clients == {blue} and blue.steer("keep going")


def test_target_id_already_belonging_to_blue_is_refused():
    browser = FakeBrowser([{"id": "blue"}])
    browser.new_window = lambda: "blue"
    with pytest.raises(RuntimeError, match="this window"), BrowserDesk(browser=browser, lane="Orange"):
        pytest.fail("must not reuse a foreign target")
    assert not browser.attached


def test_closing_last_tab_replaces_it_without_changing_lanes():
    browser = FakeBrowser([{"id": "blue"}])
    with BrowserDesk(browser=browser, lane="Orange") as orange:
        orange.press("ctrl+w")
        assert browser.attached == ["orange", "orange-tab"]
        assert [tab["id"] for tab in orange.tabs()] == ["orange-tab"]


def test_reviews_wait_for_their_own_card_and_decision(monkeypatch):
    owner = Driver()
    blue = owner.driving
    owner.route_voice("Orange, open GitHub")
    orange = owner.driving
    timer = Mock()
    monkeypatch.setattr(drive, "QTimer", timer)
    cards = [Mock(), Mock()]
    sheet = Mock(side_effect=cards)
    for key in ("label", "preview", "button"):
        monkeypatch.setattr(drive, key, Mock())
    monkeypatch.setattr(drive, "Sheet", sheet)
    tickets = [drive.Review(SimpleNamespace(title="Page"), Action("click"), "Pay", "Payment") for _ in cards]
    owner.review_step(blue, tickets[0])
    owner.review_step(orange, tickets[1])
    assert sheet.call_count == 1 and "Blue" in sheet.call_args.args[1]
    timer.assert_not_called()
    assert not any(t.decision.is_set() for t in tickets)
    cards[0].finished.connect.call_args.args[0](0)
    assert blue.stop.is_set() and not tickets[0].approved
    assert sheet.call_count == 2 and "Orange" in sheet.call_args.args[1]
    assert not tickets[1].decision.is_set() and not orange.stop.is_set()
    cards[1].finished.connect.call_args.args[0](1)
    assert tickets[1].decision.is_set() and tickets[1].approved
    assert not owner.reviews and owner.review_dialog is None


def test_two_codex_threads_share_startup_and_shutdown():
    blue = Conversation("terra", "protocol")
    server = blue.server
    orange = Conversation("terra", "protocol", server=server)
    proc = Mock()
    proc.poll.return_value = None

    def launch():
        server.proc = proc
        server.folder = Mock()
        server.folder.name = "session"

    def respond(data):
        request = json.loads(data)
        if "id" in request:
            rid = request["id"]
            server.dispatch({"id": rid, "result": {"thread": {"id": str(rid)}, "model": "terra"}})

    server.launch = Mock(side_effect=launch)
    proc.stdin.write.side_effect = respond
    for chat in (blue, orange):
        chat.start(threading.Event())
    server.launch.assert_called_once()
    assert blue.thread_id != orange.thread_id
    blue.close()
    proc.terminate.assert_not_called()
    orange.close()
    proc.terminate.assert_called_once()


def test_same_profile_connections_have_independent_sockets(monkeypatch):
    windows = BrowserWindows()
    windows.process = Mock(port=9333, pid=123)
    windows.process.start.return_value = False
    windows.process.tabs.return_value = [{"id": "first"}]
    pages = [{"id": "first"}, {"id": "second"}]
    monkeypatch.setattr(Browser, "tabs", lambda self: pages)
    monkeypatch.setattr(Browser, "new_window", lambda self: "second")

    def attach(browser, tab):
        browser.ws = Mock()
        browser.tab = tab

    monkeypatch.setattr(Browser, "attach", attach)
    with (BrowserDesk(windows=windows) as blue, BrowserDesk(windows=windows, lane="Orange") as orange):
        assert blue.browser.port == orange.browser.port == 9333
        assert blue.browser.pid == orange.browser.pid == 123
        assert blue.browser.ws is not orange.browser.ws
        assert blue.browser.tab["id"] == "first" and orange.browser.tab["id"] == "second"
    windows.process.tabs.assert_called_once()


def test_an_empty_initial_snapshot_is_not_taken_again():
    windows = BrowserWindows()
    pages = []
    with BrowserDesk(browser=FakeBrowser(pages), windows=windows, lane="Orange"):
        first = FakeBrowser(pages)
        first.new_window = lambda: pages.append({"id": "blue"}) or "blue"
        with BrowserDesk(browser=first, windows=windows):
            assert first.attached == ["blue"]


def test_password_refusal_survives_switching_tabs():
    browser = FakeBrowser([{"id": "blue"}, {"id": "second"}])
    browser.node_at = lambda *args: ("input", {"type": "password"}, "")
    stop = threading.Event()
    with BrowserDesk(browser=browser) as desk:
        view = desk.observe(stop)
        desk.identify(view, Action("click", point=(10, 10)), stop)
        desk.select(browser.pages[1], switch=True)
        assert not desk.identify(view, Action("type", text="query"), stop)
        desk.select(browser.pages[0], switch=True)
        with pytest.raises(RuntimeError, match="password"):
            desk.identify(view, Action("type", text="query"), stop)


def test_a_colour_word_without_a_pause_is_not_a_name():
    from lumi.lanes import route

    assert route("orange juice recipes", OrderedDict(), True) == ("start", "Blue", "orange juice recipes")
    assert route("Orange, open GitHub", OrderedDict(), True) == ("start", "Orange", "open GitHub")
    assert route("blue stop", OrderedDict(Blue=1), True)[:2] == ("stop", "Blue")
