"""Instant commands: no model, no input. Matching and loop integration only."""

import pytest
from PIL import Image

from windfall.apps import app_name
from windfall.instant import match
from windfall.lanes import is_stop
from windfall.launcher import find
from windfall.pilot import Task
from windfall.providers import CODEX
from windfall.workspace import View

APPS = [("Spotify", "Spotify.exe"), ("Calculator", "Microsoft.WindowsCalculator!App"),
        ("Word", "Microsoft.Office.WINWORD.EXE.15"), ("WordPad", "wordpad"),
        ("Visual Studio Code", r"C:\x\Code.exe"), ("Visual Studio Installer", r"C:\y\installer.exe")]


@pytest.fixture
def view():
    return View(Image.new("RGB", (960, 540)), (0, 0, 1920, 1080), 0, "x", {}, {})


def lookup(name):
    return find(name, APPS)


def said(text, view, pointer=None, app="", now=100.0):
    return match(text, view, lookup, pointer=pointer, app=app, now=now)


@pytest.mark.parametrize("name", ["Lumi", "Windfall"])
def test_assistant_names(name):
    assert app_name(f"Hey {name}, open Brave") == "brave"
    assert is_stop(f"Stop, {name}.")


@pytest.mark.parametrize(
    "said, first",
    [
        ("Scroll down.", {"do": "scroll", "x": 480, "y": 270, "amount": -5}),
        ("scroll up a lot", {"do": "scroll", "x": 480, "y": 270, "amount": 12}),
        ("Hey Windfall, can you scroll down three for me?", {"do": "scroll", "x": 480, "y": 270, "amount": -3}),
        ("Next tab.", {"do": "key", "keys": "ctrl+tab"}),
        ("Please go back", {"do": "key", "keys": "alt+left"}),
        ("Zoom in", {"do": "key", "keys": "ctrl+="}),
        ("Press control shift T.", {"do": "key", "keys": "ctrl+shift+t"}),
        ("press enter", {"do": "key", "keys": "enter"}),
        ("Open Spotify.", {"do": "open", "app": "Spotify"}),
        ("launch the calculator app", {"do": "open", "app": "Calculator"}),
        ("open word", {"do": "open", "app": "Word"}),
        ("Type hello world.", {"do": "type", "text": "hello world"}),
        ('Type "Dear Sam, thanks."', {"do": "type", "text": "Dear Sam, thanks."}),
    ],
)
def test_matches(said, first, view):
    lines = globals()["said"](said, view)
    assert lines[1] == first and lines[-1]["next"] == "done"


@pytest.mark.parametrize(
    "said",
    [
        "open the settings and turn on dark mode",
        "open visual studio",  # two different apps start with this
        "open youtube.com",
        "open a new window in brave",
        "type a reply to Anna",
        "type hello in the search box",
        "scroll down until you find the pricing",
        "what's on my screen",
        "open discord",  # not installed
        "go back to spotify",
    ],
)
def test_leaves_the_rest_to_the_model(said, view):
    assert globals()["said"](said, view) is None


def test_scroll_lands_under_the_pointer(view):
    assert said("scroll down", view, pointer=(100, 200))[1] == {"do": "scroll", "x": 100, "y": 200, "amount": -5}


def test_again_and_a_little_more_repeat_the_last_scroll(view):
    said("scroll down a lot", view, now=10.0)
    assert said("again", view, now=12.0)[1]["amount"] == -12
    assert said("a little more", view, now=13.0)[1]["amount"] == -6
    assert said("keep going", view, now=40.0) is None  # too long ago


def test_pages_scale_with_the_screen(view):
    one = said("scroll down a page", view)[1]["amount"]
    assert one == -15  # 1080 px * 0.85 / 60 px per notch, capped at 15
    assert said("page up", view)[1]["amount"] == 15
    assert said("scroll down half a page", view)[1]["amount"] == -8


def test_click_at_the_pointer_only_when_known(view):
    assert said("click", view) is None
    assert said("double click here", view, pointer=(5, 6))[1] == {"do": "double", "x": 5, "y": 6}
    assert said("right click", view, pointer=(5, 6))[1]["do"] == "right"


def test_tab_keys_and_addresses_only_in_browsers(view):
    assert said("new tab", view) is None
    assert said("close tab", view, app="notepad") is None
    assert said("new tab", view, app="brave")[1] == {"do": "key", "keys": "ctrl+t"}
    assert said("Open Amazon.com.", view, app="brave")[1] == {"do": "go", "url": "amazon.com"}
    assert said("go to youtube dot com", view, app="chrome")[1] == {"do": "go", "url": "youtube.com"}
    assert said("find", view)[1] == {"do": "key", "keys": "ctrl+f"}
    assert said("next song", view)[1] == {"do": "key", "keys": "nexttrack"}


class Desk:
    def __init__(self, view):
        self.view, self.done = view, []

    def __enter__(self):
        return self

    def __exit__(self, *a):
        pass

    def observe(self, stop):
        return self.view

    def identify(self, view, act, stop):
        return ""

    def execute(self, view, act, target, stop):
        self.done.append(act.label())
        return ""

    def settle(self, stop, acted):
        pass


class Chat:
    primed = True

    def __init__(self):
        self.aside, self.asked = [], 0

    def ask(self, *a, **k):
        self.asked += 1
        raise AssertionError("model should not be called")


def test_instant_skips_the_model_and_is_remembered(view):
    chat, desk = Chat(), Desk(view)
    result = Task("Next tab", CODEX, "terra", conversation=chat).run(desk, lambda *a: None, lambda *a: None)
    assert result.verb == "done" and desk.done == ["key ctrl+tab"] and chat.asked == 0
    assert chat.aside == ['"Next tab" -> key ctrl+tab']
    prompt = Task("what now", CODEX, "terra", conversation=chat).prompt(view, True)
    assert "Handled instantly" in prompt and "ctrl+tab" in prompt and chat.aside == []
