"""Talking to Windfall continuously with Wispr Flow. No mic, audio or Flow."""

import threading
import time

import pytest

from windfall import config, drive, talk
from windfall.wispr import FLOW


def test_its_own_voice_coming_back_is_ignored(monkeypatch):
    monkeypatch.setattr(talk, "_spoken", [(time.monotonic(), set(talk._words("Done. I opened your feed on X.")))])
    assert talk.is_echo("I opened your feed on X")
    assert not talk.is_echo("now open my notifications")
    assert not talk.is_echo("ok")  # too short to judge


def test_headphones_let_it_listen_while_talking(monkeypatch):
    import sounddevice as sd

    for name, private in (("Headset (EarPods)", True), ("Speakers (Realtek(R) Audio)", False), ("AirPods Pro", True)):
        monkeypatch.setattr(sd, "query_devices", lambda kind=None, n=name: {"name": n})
        assert talk.private_output() is private


class Signal:
    def __init__(self):
        self.sent = []

    def emit(self, *args):
        self.sent.append(args)


class Pill:
    def winId(self):  # noqa: N802 - Qt's name
        return 42


class Owner:
    def __init__(self, workspace):
        self.settings = {"voice": FLOW, "workspace": workspace}
        self.auto_mic = True
        self.steering = None
        self.flow_turn = None
        self.pill = Pill()
        self.steer_request = Signal()


class FakeTurn:
    def __init__(self, hwnd):
        self.on_voice = None

    def listen(self, stop, report):
        return "make it scroll faster"


def run(owner, monkeypatch):
    class S(dict):
        def value(self, key, default=None):
            return self.get(key, default)

    owner.settings = S(owner.settings)
    monkeypatch.setattr(drive, "FlowTurn", FakeTurn)
    drive.Drive.listen_while_driving(owner, task="task")
    for _ in range(50):
        if owner.steer_request.sent:
            break
        threading.Event().wait(0.01)
    return owner


def test_flow_keeps_listening_mid_task_in_browser_mode_without_the_speech_model(monkeypatch):
    monkeypatch.setattr(drive, "speech_ready", lambda: False)
    owner = run(Owner(config.BROWSER_MODE), monkeypatch)
    assert owner.steering is not None and owner.flow_turn.on_voice is talk.hush
    assert owner.steer_request.sent[0][2] == "make it scroll faster"


@pytest.mark.parametrize("workspace", [config.SCREEN_MODE, config.BROWSER_MODE])
def test_corrections_are_heard_on_device_without_touching_focus(monkeypatch, workspace):
    # Flow would paste into the app being driven, or pull focus to the pill
    # while you type elsewhere, so Windfall's own recognizer listens for
    # "wait, no…" instead, and shows the words as you say them.
    heard = []

    def dictate(engine, stop, report):
        heard.append(engine)
        report("“wait no”")
        return "wait, no, the second one"

    monkeypatch.setattr(drive, "speech_ready", lambda: True)
    monkeypatch.setattr(drive, "warm_speech", lambda pause: None)
    monkeypatch.setattr(drive, "dictate", dictate)
    owner = Owner(workspace)
    owner.drive_status = Signal()
    owner = run(owner, monkeypatch)
    assert heard == [drive.LIVE] and owner.flow_turn is None
    assert owner.drive_status.sent[0][1] == "Heard “wait no”"
    assert owner.steer_request.sent[0][2] == "wait, no, the second one"


def test_flow_waits_on_the_whole_screen_without_the_speech_model(monkeypatch):
    # There the assistant needs your keyboard focus, and Flow pastes into the focused box.
    monkeypatch.setattr(drive, "speech_ready", lambda: False)
    owner = run(Owner(config.SCREEN_MODE), monkeypatch)
    assert owner.steering is None and not owner.steer_request.sent
