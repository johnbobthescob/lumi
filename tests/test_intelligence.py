"""Offline checks for model routing, microphone boundaries and Wispr transport."""

import base64
import io
import json
import wave
from threading import Event
from unittest.mock import Mock

import pytest
import sounddevice
import webrtcvad
from websockets.sync import client

from windfall import apps, voice, wispr
from windfall.plan import BACKGROUND, DRIVE, decode
from windfall.providers import CODEX, Stopped
from windfall.session import Session


def test_launch_is_a_model_decision():
    chat = Mock()
    chat.ask.return_value = '{"action":"answer","message":"Do you mean the browser?"}'
    s = Session("Open Brave", DRIVE, CODEX, None, model_first=True, conversation=chat)
    s.propose()
    assert s.step.command.verb == "answer"
    question, image, stop, audio = chat.ask.call_args.args
    assert "Open Brave" in question and image is None and audio is None
    chat.ask.return_value = '{"action":"launch brave","message":"Opening Brave."}'
    s.text = "Yes, bring that up please"
    s.propose()
    assert s.step.command.args == {"app": "brave"}
    assert not s.step.local


def test_audio_then_request_to_see_window():
    chat = Mock()
    chat.ask.return_value = (
        '{"action":"observe","transcript":"Read it","message":"Please share the window."}'
    )
    s = Session("Voice message", DRIVE, CODEX, None, model_first=True, conversation=chat, audio=b"wav")
    s.propose()
    assert s.step.command.verb == "observe"
    assert s.audio is None and s.text == s.transcript == "Read it"
    assert chat.ask.call_args.args[-1] == b"wav"


@pytest.mark.parametrize("bad", ["brave.exe", "brave --version", "calc & pause", r"C:\program.exe"])
def test_model_cannot_launch_arbitrary_executable(bad):
    with pytest.raises(ValueError):
        decode(json.dumps({"action": "launch " + bad, "message": "launch"}), (0, 0), {}, DRIVE)
    assert apps.app_name("Open " + bad) is None


def test_no_foreground_launch_in_background():
    with pytest.raises(ValueError, match="foreground"):
        decode('{"action":"launch brave","message":"launch"}', (0, 0), {}, BACKGROUND)


def test_pause_does_not_send_silence_or_short_noise():
    gate = wispr.Pause()
    for voiced in [False] * 150 + [True] * 4 + [False] * 100 + [True] * 12 + [False] * 35:
        assert not gate.feed(voiced)
    assert gate.feed(False)


def test_stop_cancels_before_launch():
    stop = Event()
    stop.set()
    with pytest.raises(Stopped):
        apps.launch("brave", stop)


class Stream:
    def __init__(self, **kwargs):
        self.callback = kwargs.get("callback")
        self.active = True
        self.frames = iter([b"\x01\0" * 320] * 16 + [b"\0" * 640] * 36)

    def __enter__(self):
        if self.callback:
            for frame in self.frames:
                self.callback(frame, 320, None, None)
        return self

    def __exit__(self, *args):
        self.stop()

    def stop(self):
        self.active = False

    def read(self, n):
        assert n == 320
        return next(self.frames), False


@pytest.fixture
def mic(monkeypatch):
    monkeypatch.setattr(sounddevice, "RawInputStream", Stream)
    monkeypatch.setattr(webrtcvad.Vad, "is_speech", lambda self, frame, rate: bool(frame[0]))


def test_direct_audio_includes_start_of_speech(mic):
    data = voice.dictate(voice.DIRECT, Event(), lambda _: None)
    with wave.open(io.BytesIO(data)) as wav:
        assert wav.getframerate() == 16000
        assert wav.getnframes() == 52 * 320
        assert wav.readframes(320) == b"\x01\0" * 320


def test_wispr_protocol(mic, monkeypatch):
    monkeypatch.setenv("WISPR_API_KEY", "fixture")
    sent = []
    responses = iter(
        [
            {"status": "auth"},
            {"status": "text", "final": False},
            {"status": "text", "final": True, "body": {"text": "Open Brave."}},
        ]
    )

    class Connection:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def send(self, data):
            sent.append(json.loads(data))

        def recv(self, timeout):
            return json.dumps(next(responses))

    monkeypatch.setattr(client, "connect", lambda *args, **kwargs: Connection())
    assert wispr.stream(Event(), lambda _: None) == "Open Brave."
    assert sent[0]["type"] == "auth"
    assert sent[-1] == {"type": "commit", "total_packets": 3}
    for i, message in enumerate(sent[1:-1]):
        assert message["position"] == i
        assert len(base64.b64decode(message["audio_packets"]["packets"][0])) == 16000


def test_flow_does_not_interrupt_existing_dictation(monkeypatch):
    monkeypatch.setattr(wispr, "flow_key", lambda: "Flow")
    monkeypatch.setattr(wispr, "recording", lambda _: True)
    monkeypatch.setattr(wispr, "chord", lambda *_: pytest.fail("unexpected shortcut"))
    monkeypatch.setattr(wispr.time, "monotonic", iter(range(0, 1000, 2)).__next__)
    with pytest.raises(RuntimeError, match="still recording"):
        wispr.FlowTurn(1).listen(Event(), lambda _: None)


def flow_fixture(monkeypatch, history=lambda since: None):
    turn = wispr.FlowTurn(1)
    chords = []
    monkeypatch.setattr(wispr, "flow_key", lambda: "Flow")
    monkeypatch.setattr(wispr, "modifiers", lambda: False)
    monkeypatch.setattr(wispr, "claim_focus", lambda hwnd, stop: True)
    monkeypatch.setattr(wispr, "recording", lambda _: len(chords) == 1)
    monkeypatch.setattr(wispr, "latest_dictation", history)
    original = Stream.read

    def delayed_read(self, n):
        if not hasattr(self, "first"):
            self.first = True
            import time

            time.sleep(0.66)
        return original(self, n)

    monkeypatch.setattr(Stream, "read", delayed_read)
    return turn, chords


def test_flow_uses_history_when_paste_is_lost(mic, monkeypatch):
    turn, chords = flow_fixture(monkeypatch, lambda since: "Open Spotify.")
    monkeypatch.setattr(wispr, "chord", lambda *k: chords.append(k))
    assert turn.listen(Event(), lambda _: None) == "Open Spotify."
    assert chords == [wispr.HANDS_FREE] * 2


def test_flow_empty_dictation_listens_again(mic, monkeypatch):
    turn, chords = flow_fixture(monkeypatch, lambda since: "")
    monkeypatch.setattr(wispr, "chord", lambda *k: chords.append(k))
    assert turn.listen(Event(), lambda _: None) == ""


def test_flow_refuses_to_paste_without_focus(mic, monkeypatch):
    turn, chords = flow_fixture(monkeypatch)
    monkeypatch.setattr(wispr, "claim_focus", lambda hwnd, stop: False)
    monkeypatch.setattr(wispr, "chord", lambda *k: chords.append(k))
    with pytest.raises(RuntimeError, match="focus"):
        turn.listen(Event(), lambda _: None)
    assert chords == []


def test_latest_dictation_reads_new_rows_only(tmp_path, monkeypatch):
    import sqlite3
    from datetime import datetime

    db = tmp_path / "flow.sqlite"
    con = sqlite3.connect(db)
    con.execute("create table History (timestamp text, formattedText text, pastedText text, asrText text, status text, isArchived int)")
    con.execute("insert into History values ('2026-12-15 07:25:44.481 +00:00', 'Open Brave.', '', '', 'formatted', 0)")
    con.commit()
    con.close()
    monkeypatch.setattr(wispr, "history_path", lambda: str(db))
    assert wispr.latest_dictation(datetime(2026, 12, 15, 7, 25)) == "Open Brave."
    assert wispr.latest_dictation(datetime(2026, 12, 15, 7, 26)) is None


def test_flow_toggles_shortcut_on_pause_and_waits_for_paste(mic, monkeypatch):
    turn, chords = flow_fixture(monkeypatch)

    def toggle(*keys):
        chords.append(keys)
        if len(chords) == 2:
            turn.receive("Can you bring up Brave?")

    monkeypatch.setattr(wispr, "chord", toggle)
    assert turn.listen(Event(), lambda _: None) == "Can you bring up Brave?"
    assert chords == [wispr.HANDS_FREE] * 2
    assert not turn.owned and not turn.receiving
