import json
from threading import Event

import pytest
from PIL import Image, ImageDraw

from windfall import apps, session, voice
from windfall import desktop as win
from windfall.plan import BACKGROUND, DRIVE, GUIDE, decode
from windfall.providers import CODEX, Stopped
from windfall.session import Session


def test_crop_only_sends_selected_pixels(monkeypatch):
    full = Image.new("RGB", (300, 200), "red")
    ImageDraw.Draw(full).rectangle((20, 10, 119, 89), fill="blue")
    monkeypatch.setattr(win, "capture", lambda t: (full, (100, 200, 700, 600)))
    button = win.Button("hidden detail", 9, 8, (1,))
    monkeypatch.setattr(win, "controls", lambda *a: [(button, None)])

    def ask(client, prompt, image, *args):
        assert "hidden detail" not in prompt
        assert image.size == (100, 80)
        assert image.getcolors() == [(8000, (0, 0, 255))]
        return '{"action":"click 25 60","message":"hit here"}'

    monkeypatch.setattr(session, "ask", ask)
    s = Session(
        "Click the blue area",
        GUIDE,
        CODEX,
        object(),
        model_first=True,
        region=(full.size, (20, 10, 120, 90)),
    )
    s.propose()
    assert s.frame.position(s.step.point) == (190, 340)
    with pytest.raises(RuntimeError):
        s.approve()
    with pytest.raises(RuntimeError, match="resized"):
        win.observe(s.target, s.stop, ((123, 456), (0, 0, 50, 50)))


@pytest.mark.parametrize(
    "action",
    [
        "click 100 100",
        "press win+r",
        "press alt+f4",
        "press ctrl+v",
        "invoke 1",
        "launch",
        "double -9 0",
        "scroll 10 10 0 7",
        "click 5 5\nclick 6 6",
        "type",
    ],
)
def test_reject_action(action):
    with pytest.raises(ValueError):
        decode(
            json.dumps({"action": action, "message": "hello", "text": "hello\nworld"}),
            (100, 100),
            {},
            DRIVE,
        )


def test_background_only_allows_known_buttons():
    b = win.Button("OK", 4, 4, (1,))
    assert decode('{"action":"invoke 1","message":"Press"}', (10, 10), {1: b}, BACKGROUND).point == (4, 4)
    with pytest.raises(ValueError):
        decode('{"action":"click 2 2","message":"Press"}', (10, 10), {1: b}, BACKGROUND)


def test_cancel_prevents_execution(monkeypatch):
    s = Session("Open Notepad", DRIVE, CODEX, None)
    s.propose()
    s.stop.set()
    monkeypatch.setattr(apps.subprocess, "Popen", lambda *a: pytest.fail("Launched after cancel"))
    with pytest.raises(Stopped):
        s.approve()


def test_stale_target_change():
    img = Image.new("RGB", (900, 900), "white")
    altered = img.copy()
    ImageDraw.Draw(altered).rectangle((10, 10, 35, 35), fill="black")
    assert win.unchanged(img, altered, (700, 700))
    assert not win.unchanged(img, altered, (20, 20))


def test_api_requires_key(monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    with pytest.raises(RuntimeError, match="separate API key"):
        voice.dictate(voice.OPENAI, Event(), print)


def test_api_request_and_cancel(monkeypatch):
    from io import BytesIO

    monkeypatch.setenv("OPENAI_API_KEY", "test")

    def upload(req, timeout):
        assert req.full_url == "https://api.openai.com/v1/audio/transcriptions"
        assert b"gpt-transcribe" in req.data and b"test audio" in req.data
        return BytesIO(b'{"text":"hello"}')

    monkeypatch.setattr(voice.urllib.request, "urlopen", upload)
    stop = Event()
    assert voice.transcribe(b"test audio", stop) == "hello"
    stop.set()
    with pytest.raises(Stopped):
        voice.transcribe(b"test audio", stop)


def test_windows_dictation_from_synthetic_wav(monkeypatch):
    import subprocess

    language = subprocess.run(
        [
            "powershell.exe",
            "-NoProfile",
            "-NonInteractive",
            "-Command",
            "Add-Type -AssemblyName System.Speech; [System.Speech.Recognition.SpeechRecognitionEngine]::InstalledRecognizers()[0].Culture.Name",
        ],
        capture_output=True,
        timeout=12,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    if language.stdout.strip() != b"en-US":
        pytest.skip("This synthesized speech fixture expects US English.")
    # Exercise the actual recognizer without opening a microphone.
    script = voice.listen.__globals__["SCRIPT"]
    wave = """
    $stream=[IO.MemoryStream]::new()
    $synth=[System.Speech.Synthesis.SpeechSynthesizer]::new()
    $synth.SetOutputToWaveStream($stream)
    $synth.Speak('open calculator')
    $synth.SetOutputToNull()
    $stream.Position=0
    $r.SetInputToWaveStream($stream)
    """
    monkeypatch.setitem(
        voice.listen.__globals__, "SCRIPT", script.replace("$r.SetInputToDefaultAudioDevice()", wave)
    )
    status = []
    assert voice.listen(Event(), status.append).casefold() == "open calculator"
    assert status == ["Listening"]
