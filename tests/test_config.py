"""Windfall changing its own settings when asked. No GUI, input or network."""

import json
import threading

import pytest
from PIL import Image

from windfall import config, talk
from windfall.overlay import SHORTCUTS
from windfall.pilot import PROTOCOL, Task, parse_line
from windfall.providers import CODEX
from windfall.workspace import View, Window

SIZE = (960, 540)


@pytest.mark.parametrize(
    ("name", "value", "expected"),
    [
        ("colour", "red", ("color", "#ff5c5c")),
        ("color", "Dark Blue", ("color", "#3d6bff")),
        ("color", "#FF00AA", ("color", "#ff00aa")),
        ("border", "thin", ("style", "Fine")),
        ("border", "no border", ("style", "Off")),
        ("opacity", "70%", ("opacity", 70)),
        ("pill", "the top left corner", ("corner", "Top left")),
        ("talk back", "off", ("speak", talk.OFF)),
        ("speak", "lower one", ("speak", talk.LOWER)),
        ("screen", "the tablet", ("screen", "Other screen")),
        ("hotkey", "alt + space", ("shortcut", "Alt + Space")),
        ("send", "review", ("delivery", "Review first")),
    ],
)
def test_spoken_requests_map_to_settings(name, value, expected):
    assert config.resolve(name, value) == expected


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("desktop_consent", "true"),  # never widen what Windfall may do
        ("client", "OpenAI"),
        ("shortcut", "Off"),  # never lock the user out
        ("color", "banana"),
        ("opacity", 5),
        ("color", ""),
        ("color", True),
    ],
)
def test_everything_else_is_refused(name, value):
    with pytest.raises(ValueError):
        config.resolve(name, value)


def test_shortcut_choices_match_the_settings_sheet():
    assert set(config.SHORTCUT_NAMES) == set(SHORTCUTS) - {"Off"}


def test_the_model_is_told_it_can_change_settings():
    assert '"do":"setting"' in PROTOCOL
    act = parse_line({"do": "setting", "name": "colour", "value": "red"}, SIZE)
    assert (act.verb, act.text, act.message, act.stale) == ("setting", "color", "#ff5c5c", False)
    with pytest.raises(ValueError):
        parse_line({"do": "setting", "name": "desktop_consent", "value": True}, SIZE)


class Desk:
    def __init__(self, view):
        self.view = view

    def __enter__(self):
        return self

    def __exit__(self, *a):
        pass

    def observe(self, stop):
        return self.view

    def settle(self, stop, acted):
        pass


class Chat:
    primed = False

    def __init__(self, replies):
        self.replies = list(replies)
        self.prompts = []

    def ask(self, prompt, image, stop, audio=None, on_text=None):
        self.prompts.append(prompt)
        text = "\n".join(json.dumps(r) for r in self.replies.pop(0))
        on_text(text)
        return text


def test_a_setting_change_runs_and_finishes_in_one_turn():
    view = View(Image.new("RGB", SIZE), (0, 0, 1920, 1080), 9, "app", {}, {4: Window(11, 4, "Notes")})
    chat = Chat([[
        {"do": "setting", "name": "color", "value": "red"},
        {"say": "Done, it's red now.", "next": "done"},
    ]])
    applied = []
    task = Task("change the colours to red", CODEX, "terra", conversation=chat, instant=False)
    task.configure = lambda key, value: applied.append((key, value, threading.current_thread().name)) or "applied now"
    result = task.run(Desk(view), lambda *a: None, lambda *a: None)
    assert result.verb == "done" and applied[0][:2] == ("color", "#ff5c5c")


def test_a_refused_setting_is_reported_back_to_the_model():
    view = View(Image.new("RGB", SIZE), (0, 0, 1920, 1080), 9, "app", {}, {})
    chat = Chat([
        [{"do": "setting", "name": "desktop_consent", "value": "off"}, {"say": "Done.", "next": "done"}],
        [{"say": "That one is yours to change in Settings.", "next": "answer"}],
    ])
    task = Task("turn off the consent prompt", CODEX, "terra", conversation=chat, instant=False)
    task.configure = lambda key, value: pytest.fail("must not be called")
    result = task.run(Desk(view), lambda *a: None, lambda *a: None)
    assert result.verb == "answer"
    assert "Other settings are for you to change" in chat.prompts[1]


class Settings(dict):
    def setValue(self, key, value):
        self[key] = value

    def value(self, key, default=None):
        return self.get(key, default)


class Pill:
    active_screen = "tablet"

    def __init__(self):
        self.calls = []

    def recolor(self):
        self.calls.append("recolor")

    def position(self):
        self.calls.append("position")


class Border:
    def __init__(self):
        self.applied = []

    def apply(self, screen, settings):
        self.applied.append((screen, settings["color"]))


class Owner:
    """Just what Drive.apply_setting touches."""

    def __init__(self, taken=()):
        self.settings, self.pill, self.border = Settings(), Pill(), Border()
        self.pill_style = 0
        self.driving = object()  # a task is running: the border is showing
        self.taken = taken

    def register(self, name):
        return name not in self.taken


def answer(owner, key, value):
    from windfall.drive import Drive

    reply, done = [], threading.Event()
    Drive.apply_setting(owner, key, value, (reply, done))
    assert done.is_set()
    return reply[0]


def test_colour_changes_show_at_once():
    owner = Owner()
    assert answer(owner, "color", "#ff5c5c") == "applied now"
    assert owner.settings["color"] == "#ff5c5c"
    assert owner.border.applied == [("tablet", "#ff5c5c")]
    assert owner.pill.calls == ["recolor", "position"]


def test_a_taken_shortcut_is_not_saved():
    owner = Owner(taken={"Alt + Space"})
    reply = answer(owner, "shortcut", "Alt + Space")
    assert isinstance(reply, RuntimeError) and "shortcut" not in owner.settings


def test_screen_and_voice_apply_from_the_next_request():
    owner = Owner()
    assert answer(owner, "screen", "Main screen") == "takes effect from the next request"


@pytest.mark.parametrize(
    "text, alongside",
    [
        ("I want you to play 2048 while I work.", True),
        ("do that while I'm working on my essay", True),
        ("keep going in the background", True),
        ("use your own mouse", True),
        ("open youtube", False),
        ("what should I work on", False),
    ],
)
def test_working_alongside_the_user_is_recognized(text, alongside):
    assert bool(config.ALONGSIDE.search(text)) is alongside
