"""Offline speech tests. No audio devices or network access required."""

import os
import subprocess
import sys
import threading
import wave
from array import array
from contextlib import nullcontext
from types import SimpleNamespace

import pytest

from windfall import listen

pytestmark = pytest.mark.skipif(not listen.ready(), reason="Windfall speech model not installed")


@pytest.fixture(scope="module")
def speech(tmp_path_factory):
    path = tmp_path_factory.mktemp("speech") / "command.wav"
    script = """
    $ErrorActionPreference = 'Stop'
    Add-Type -AssemblyName System.Speech
    $s = New-Object System.Speech.Synthesis.SpeechSynthesizer
    try {
        $s.SelectVoiceByHints([System.Speech.Synthesis.VoiceGender]::NotSet,
            [System.Speech.Synthesis.VoiceAge]::NotSet, 0, [cultureinfo]'en-US')
        $format = [System.Speech.AudioFormat.SpeechAudioFormatInfo]::new(16000,
            [System.Speech.AudioFormat.AudioBitsPerSample]::Sixteen,
            [System.Speech.AudioFormat.AudioChannel]::Mono)
        $s.SetOutputToWaveFile($env:WIND_COM_WAV, $format)
        $s.Speak('open calculator and type hello world')
    } finally { $s.Dispose() }
    """
    subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
        env={**os.environ, "WIND_COM_WAV": str(path)},
        creationflags=subprocess.CREATE_NO_WINDOW,
        check=True,
    )
    with wave.open(str(path)) as wav:
        return wav.readframes(wav.getnframes())


def test_transcribe(speech):
    partials = []
    result = listen.transcribe_samples(array("h", speech), partials.append)
    assert partials and partials[0] != result
    assert partials[-1] == result
    assert {"open", "calculator", "hello", "world"} <= set(result.lower().split())


def test_silence():
    partials = []
    assert listen.transcribe_samples(b"", partials.append) == ""
    assert listen.transcribe_samples(bytes(32000 * 3), partials.append) == ""
    assert not partials


def test_live_endpoints(monkeypatch, speech):
    stop = threading.Event()
    events = []
    pcm = (speech + bytes(32000)) * 2
    pos = 0

    def read(frames):
        nonlocal pos
        assert frames == 1600
        if pos >= len(pcm):
            stop.set()
        pos += frames * 2
        return pcm[pos - frames * 2 : pos], False

    fake = SimpleNamespace(RawInputStream=lambda **kw: nullcontext(SimpleNamespace(read=read)))
    monkeypatch.setitem(sys.modules, "sounddevice", fake)
    listener = listen.LiveSpeech(
        lambda text: events.append(("partial", text, pos)),
        lambda text: events.append(("final", text, pos)),
        polish=False,
    )
    listener.run(stop)
    assert events[0][0] == "partial" and events[0][2] < len(speech)
    finals = [i for i, event in enumerate(events) if event[0] == "final"]
    assert len(finals) == 2
    for i in finals:
        assert "calculator" in events[i][1].lower()
        assert events[i - 1][:2] == ("partial", events[i][1])


def test_voice_engine_streams_partials_and_returns_the_final(monkeypatch):
    import threading

    from windfall import listen, voice

    class Fake:
        def __init__(self, on_partial, on_final, pause):
            self.on_partial, self.on_final, self.pause = on_partial, on_final, pause

        def run(self, stop):
            for words in ("open", "open spot", "open spotify"):
                self.on_partial(words)
            self.on_final("open spotify")
            assert stop.is_set()

    monkeypatch.setattr(listen, "ready", lambda model=None: True)
    monkeypatch.setattr(listen, "LiveSpeech", Fake)
    seen = []
    assert voice.dictate(voice.LIVE, threading.Event(), seen.append) == "open spotify"
    assert seen[0] == "Listening" and seen[-1] == "“open spotify”"


@pytest.mark.skipif(not listen.finish_ready(), reason="Parakeet finishing model not installed")
def test_finishing_pass_rereads_the_utterance(speech):
    plain = listen.transcribe_samples(array("h", speech))
    polished = listen.transcribe_samples(array("h", speech), polish=True)
    assert plain.islower() and polished != plain
    assert {"open", "calculator", "hello", "world"} <= set(polished.lower().strip(".").replace(",", "").split())


def test_finishing_pass_falls_back_to_the_streaming_text():
    decoder = listen._Decoder(None, None, 0.5, polish=lambda samples: 1 / 0)
    assert decoder.finished("open spotify", array("h", [0] * 16000)) == "open spotify"
    decoder.polish = lambda samples: "Open Spotify."
    assert decoder.finished("open spotify", array("h")) == "Open Spotify."
