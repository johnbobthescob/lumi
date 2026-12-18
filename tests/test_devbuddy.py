"""Second-screen work, direct presses, find and spoken replies. No real input or audio."""

import threading

import pytest
from PIL import Image

from windfall import elements, screens, talk, workspace
from windfall.elements import Element
from windfall.pilot import PROTOCOL, parse_line
from windfall.workspace import Desktop, View

SIZE = (960, 540)
MAIN = ("\\\\.\\DISPLAY1", (0, 0, 1920, 1080), True)
PEN = ("\\\\.\\DISPLAY2", (1920, 0, 3840, 1080), False)


def test_other_screen_falls_back_to_main_with_one_display():
    assert screens.pick(screens.OTHER, [MAIN]) == MAIN[:2]
    assert screens.pick(screens.OTHER, [MAIN, PEN]) == PEN[:2]
    assert screens.pick(screens.MAIN, [MAIN, PEN]) == MAIN[:2]


def test_a_second_display_maps_screenshot_pixels_onto_it():
    view = View(Image.new("RGB", SIZE), PEN[1], 1, "app", {}, {})
    assert view.position((480, 270)) == (2880, 540)
    assert Desktop(rect=PEN[1]).main is False


def test_find_is_parsed_and_advertised():
    act = parse_line({"do": "find", "text": " Pricing "}, SIZE)
    assert (act.verb, act.text, act.stale) == ("find", "Pricing", True)
    assert act.describe() == "Finding “Pricing”"
    assert '"do":"find"' in PROTOCOL
    for bad in ({"do": "find"}, {"do": "find", "text": ""}, {"do": "find", "text": "a\nb"}, {"do": "find", "text": "x" * 200}):
        with pytest.raises(ValueError):
            parse_line(bad, SIZE)


BUTTON = Element(5, "button", "Apply", "", (100, 100, 180, 130), (70, 57), (42, 1))


def test_desktop_apps_are_pressed_directly_but_websites_get_real_clicks(monkeypatch):
    pressed = []
    monkeypatch.setattr(elements, "press", lambda element, hwnd: pressed.append(element.id) or "pressed directly, no mouse")
    desk = Desktop(rect=MAIN[1])
    view = View(Image.new("RGB", SIZE), MAIN[1], 7, "app", {}, {})
    monkeypatch.setattr(workspace, "safe_window", lambda hwnd: ("settings.exe", "Settings"))
    assert desk.press(view, BUTTON) == "pressed directly, no mouse"
    monkeypatch.setattr(workspace, "safe_window", lambda hwnd: ("brave.exe", "X"))
    assert desk.press(view, BUTTON) is None
    assert pressed == [5]


def test_find_reports_and_lists_the_match_first(monkeypatch):
    monkeypatch.setattr(workspace, "belongs", lambda hwnd: 1)
    monkeypatch.setattr(workspace, "safe_window", lambda hwnd: ("explorer.exe", "System32"))
    monkeypatch.setattr(elements, "find", lambda hwnd, text: ("listitem", "winver", True, True))
    desk = Desktop(rect=MAIN[1])
    view = View(Image.new("RGB", SIZE), MAIN[1], 7, "app", {}, {})
    assert desk.find(view, "winver.exe") == "found listitem 'winver'; scrolled it into view"
    assert desk.prefer == "winver"
    monkeypatch.setattr(elements, "find", lambda hwnd, text: None)
    with pytest.raises(RuntimeError):
        desk.find(view, "nothing")
    assert desk.prefer == ""


def test_a_press_that_never_started_is_cancelled_for_good():
    release = threading.Event()
    ran = []

    def slow(client, begin):
        release.wait(2)
        if begin():
            ran.append(True)

    finished, started = elements._oneshot(slow, 0.05)
    release.set()
    assert (finished, started) == (False, False)
    threading.Event().wait(0.2)
    assert ran == []


def test_replies_are_cleaned_up_for_speaking():
    assert talk.speakable("**Done!** See https://example.com/x 🎉 `README` .") == "Done! See a link README."
    assert talk.sentences("Done. I opened Settings. Want anything else?") == [
        "Done. I opened Settings.", "Want anything else?",
    ]
    assert len(talk.speakable("word " * 400)) <= talk.MAX_CHARS


def test_speech_off_or_missing_voice_stays_silent(monkeypatch):
    fetched = []
    monkeypatch.setattr(talk, "prepare", lambda: fetched.append(True))
    assert talk.say("hello", talk.OFF) is False
    monkeypatch.setattr(talk, "ready", lambda: False)
    assert talk.say("hello", talk.HIGHER) is False
    assert fetched == [True]  # the voice is fetched for next time
    assert not talk.busy()


class FakeHooks:
    """Stands in for windfall_hooks.dll: counters the hook thread would bump."""

    def __init__(self):
        self.keys = self.mouse = self.escapes = 0
        self.watching = None

    def wf_start(self, hwnd, tag):
        return 1

    def wf_watch_mouse(self, on):
        self.watching = bool(on)

    def wf_keys(self):
        return self.keys

    def wf_mouse(self):
        return self.mouse

    def wf_escapes(self):
        return self.escapes

    def wf_idle_ms(self):
        return 0


def test_native_hooks_drive_stop_and_pause(monkeypatch):
    from windfall import native, shortcuts

    fake = FakeHooks()
    monkeypatch.setattr(native, "hooks", lambda: fake)
    it = shortcuts.Interrupt()

    stop = threading.Event()
    it.arm(stop)
    fake.keys += 3
    assert not stop.wait(0.1)  # plain tasks ignore other input
    fake.escapes += 1
    assert stop.wait(0.5) and it.cause == "Escape"
    it.clear()

    stop = threading.Event()
    shortcuts.PHYSICAL[0] = 0.0
    it.arm(stop, True, soft=True)
    assert fake.watching is True
    fake.mouse += 1
    for _ in range(50):  # the watcher polls every 20 ms
        if shortcuts.PHYSICAL[0]:
            break
        threading.Event().wait(0.01)
    assert shortcuts.PHYSICAL[0] > 0 and not stop.is_set()  # soft takeover only pauses
    it.clear()
    assert fake.watching is False

    stop = threading.Event()
    it.arm(stop, True)
    fake.keys += 1
    assert stop.wait(0.5) and it.cause == "Keyboard"
    it.clear()


def test_second_screen_borrows_focus_only_for_keyboard_steps(monkeypatch):
    """You type on the main screen (window 1); Windfall works on the pen display (window 2)."""
    from windfall import desktop as win

    state = {"fg": 1}
    brought = []
    centres = {1: (900, 500), 2: (2800, 500)}
    monkeypatch.setattr(win.gui, "GetForegroundWindow", lambda: state["fg"])
    monkeypatch.setattr(workspace, "belongs", lambda hwnd: 1000 + hwnd)
    monkeypatch.setattr(workspace, "centre_of", lambda hwnd: centres[hwnd])
    monkeypatch.setattr(workspace, "list_windows", lambda rect: {1: workspace.Window(2, 1002, "Docs")})
    monkeypatch.setattr(win.gui, "IsWindow", lambda hwnd: True)

    def bring(hwnd, stop):
        brought.append(hwnd)
        state["fg"] = hwnd

    monkeypatch.setattr(workspace, "bring", bring)
    desk = Desktop(rect=PEN[1])
    stop = threading.Event()
    assert desk.working_window() == 2  # looks at its own screen's window
    desk.front(stop)
    assert brought == []  # looking never takes your focus
    desk.borrow(stop)
    assert state["fg"] == 2 and desk.lent == 1
    desk.give_back(stop)
    assert state["fg"] == 1 and desk.lent is None and brought == [2, 1]
