"""No computer input, capture or network calls."""

import json

import pytest
from PIL import Image

from windfall.pilot import (
    PROTOCOL,
    Action,
    Changed,
    Final,
    Scanner,
    Task,
    normalize_keys,
    parse_line,
    review_reason,
)
from windfall.providers import CODEX, Stopped
from windfall.workspace import View, Window

SIZE = (960, 540)


@pytest.fixture
def view():
    return View(Image.new("RGB", SIZE), (0, 0, 1920, 1080), 9, "brave.exe • New tab", {},
                {4: Window(11, 4, "Notes")})


@pytest.mark.parametrize(
    "body",
    [
        {"do": "click", "x": 960, "y": 1},
        {"do": "right", "x": 10, "y": -1},
        {"do": "drag", "x": 1, "y": 2, "x2": 3, "y2": 540},
        {"do": "scroll", "x": 0, "y": 0, "amount": -40},
        {"do": "key", "keys": "win+r"},
        {"do": "key", "keys": "ctrl+alt+delete"},
        {"do": "key", "keys": "ctrl+banana"},
        {"do": "type", "text": "two\nlines"},
        {"do": "type", "text": ""},
        {"do": "open", "app": "PowerShell"},
        {"do": "open", "app": "cmd"},
        {"do": "open", "app": "rm -rf /; x"},
        {"do": "go", "url": "file:///C:/secrets"},
        {"do": "go", "url": "javascript:alert(1)"},
        {"do": "go", "url": "C:\\Windows"},
        {"do": "launch", "app": "x"},
        {"say": "hi", "next": "maybe"},
        ["not", "an", "object"],
    ],
)
def test_rejects_unsafe_or_malformed(body):
    with pytest.raises(ValueError):
        parse_line(body, SIZE)


def test_parses_actions():
    assert parse_line({"do": "click", "x": 10.4, "y": 20}, SIZE).point == (10, 20)
    assert parse_line({"do": "drag", "x": 1, "y": 2, "x2": 3, "y2": 4}, SIZE).end == (3, 4)
    assert parse_line({"do": "scroll", "x": 1, "y": 2, "amount": -5}, SIZE).number == -5
    assert parse_line({"do": "key", "keys": "Control+Shift+T"}, SIZE).text == "ctrl+shift+t"
    assert parse_line({"do": "press", "keys": "Return"}, SIZE).text == "enter"
    assert parse_line({"do": "open", "app": "Brave"}, SIZE).text == "Brave"
    assert parse_line({"do": "go", "url": "youtube.com/results?search_query=openai"}, SIZE).verb == "go"
    assert parse_line({"do": "go", "url": "https://localhost:3000"}, SIZE).verb == "go"
    assert parse_line({"do": "wait", "seconds": 9}, SIZE).number == 3000
    assert parse_line({"do": "click", "x": 1, "y": 1, "confirm": True}, SIZE).risk == "confirm"
    with pytest.raises(Final) as f:
        parse_line({"say": "Done.", "next": "done"}, SIZE)
    assert f.value.action.verb == "done" and f.value.action.message == "Done."


def test_key_normalisation():
    assert normalize_keys("shift + ctrl + n") == "ctrl+shift+n"
    assert normalize_keys("win+d") == "win+d"
    assert normalize_keys("F11") == "f11"


def test_scanner_streams_objects_across_chunks():
    got = []
    s = Scanner(got.append)
    text = '```json\n{"do":"type","text":"a } \\" {"}\n{"do":"key",' + '"keys":"enter"}\n{"say":"ok","next":"done"}```'
    for i in range(0, len(text), 3):
        s.feed(text[i : i + 3])
    assert [g.get("do", g.get("say")) for g in got] == ["type", "key", "ok"]
    assert got[0]["text"] == 'a } " {'


def test_review_is_rare():
    assert not review_reason(Action("click", point=(1, 1)), "Next")
    assert not review_reason(Action("click", point=(1, 1)), "")
    assert not review_reason(Action("key", text="enter"), "Search")
    assert review_reason(Action("click", point=(1, 1)), "Send")
    assert review_reason(Action("click", point=(1, 1)), "Place order")
    assert review_reason(Action("type", text="hi", risk="confirm"), "Message")
    with pytest.raises(RuntimeError):
        review_reason(Action("click", point=(1, 1)), "Windows PowerShell")


def test_stale_coordinates():
    assert Action("click", point=(1, 1)).stale
    assert not Action("type", text="x").stale
    assert Action("key", text="enter").stale
    assert not Action("key", text="ctrl+a").stale


class FakeDesk:
    def __init__(self, view, fail=None):
        self.view = view
        self.done = []
        self.fail = fail or {}

    def __enter__(self):
        return self

    def __exit__(self, *a):
        pass

    def observe(self, stop):
        return self.view

    def identify(self, view, act, stop):
        return "Send" if act.text == "risky" else "Field"

    def execute(self, view, act, target, stop):
        if act.label() in self.fail:
            raise self.fail.pop(act.label())
        self.done.append(act.label())
        return ""

    def settle(self, stop, acted):
        pass


class FakeChat:
    def __init__(self, replies):
        self.replies = list(replies)
        self.prompts = []
        self.primed = False

    def ask(self, prompt, image, stop, audio=None, on_text=None):
        self.prompts.append(prompt)
        text = "\n".join(json.dumps(r) for r in self.replies.pop(0))
        for i in range(0, len(text), 7):
            on_text(text[i : i + 7])
        return text


def run(replies, desk, review=lambda *a: None):
    chat = FakeChat(replies)
    task = Task("Open Brave and go to YouTube", CODEX, "terra", conversation=chat)
    statuses = []
    result = task.run(desk, lambda s, t: statuses.append(s), review)
    return result, chat, statuses


def test_streamed_batch_then_verify(view):
    desk = FakeDesk(view)
    result, chat, statuses = run(
        [
            [{"do": "open", "app": "Brave"}, {"do": "go", "url": "youtube.com"}, {"say": "Opening.", "next": "look"}],
            [{"say": "YouTube is open.", "next": "done"}],
        ],
        desk,
    )
    assert result.verb == "done" and result.message == "YouTube is open."
    assert desk.done == ['open "Brave"', 'go "youtube.com"']
    assert PROTOCOL in chat.prompts[0] and PROTOCOL not in chat.prompts[1]
    assert "open \"Brave\"" in chat.prompts[1]
    assert "Opening Brave" in statuses


def test_skips_pointer_after_screen_change(view):
    desk = FakeDesk(view)
    result, chat, _ = run(
        [
            [{"do": "click", "x": 5, "y": 5}, {"do": "type", "text": "cats"}, {"do": "key", "keys": "enter"},
             {"do": "click", "x": 50, "y": 50}, {"say": "", "next": "look"}],
            [{"say": "Here you go.", "next": "answer"}],
        ],
        desk,
    )
    assert desk.done == ["click 5 5", 'type "cats"', "key enter"]
    assert "Skipped click 50 50" in chat.prompts[1]
    assert result.verb == "answer"


def test_failure_is_reported_back_not_fatal(view):
    desk = FakeDesk(view, {"click 5 5": Changed("Something moved")})
    result, chat, _ = run(
        [
            [{"do": "click", "x": 5, "y": 5}, {"say": "Clicked.", "next": "done"}],
            [{"do": "click", "x": 6, "y": 6}, {"say": "Clicked.", "next": "look"}],
            [{"say": "All set.", "next": "done"}],
        ],
        desk,
    )
    assert "not done: Something moved" in chat.prompts[1]
    assert desk.done == ["click 6 6"] and result.message == "All set."


def test_chat_answer_without_actions(view):
    result, _, _ = run([[{"say": "It's a YouTube page.", "next": "answer"}]], FakeDesk(view))
    assert result.verb == "answer"


def test_review_declined_stops(view):
    def review(*a):
        raise Stopped()

    with pytest.raises(Stopped):
        run([[{"do": "type", "text": "risky", "confirm": True}, {"say": "", "next": "done"}]], FakeDesk(view), review)


def test_gives_up_after_repeated_failures(view):
    bad = [{"do": "teleport"}, {"say": "", "next": "look"}]
    with pytest.raises(RuntimeError):
        run([bad] * 6, FakeDesk(view))


def test_note_is_shown_immediately(view):
    result, _, statuses = run(
        [[{"note": "Opening Brave"}, {"do": "open", "app": "Brave"}, {"say": "Brave is open.", "next": "done"}]],
        FakeDesk(view),
    )
    assert statuses[:2] == ["Looking", "Opening Brave"]
    assert result.verb == "done"


def test_unconfirmed_launch_is_rechecked(view):
    class Slow(FakeDesk):
        def execute(self, view, act, target, stop):
            super().execute(view, act, target, stop)
            return "unconfirmed: the app may still be opening" if act.verb == "open" else ""

    desk = Slow(view)
    result, chat, _ = run(
        [
            [{"do": "open", "app": "Brave"}, {"say": "Opened.", "next": "done"}],
            [{"say": "Brave is open now.", "next": "done"}],
        ],
        desk,
    )
    assert len(chat.prompts) == 2 and "unconfirmed" in chat.prompts[1]
    assert result.message == "Brave is open now."
