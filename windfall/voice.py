"""Bounded, in-memory microphone recording. OpenAI is opt-in and separately billed."""

import io
import json
import math
import os
import time
import urllib.error
import urllib.request
import uuid
import wave
from array import array

from .providers import check
from .speech import listen

LIVE = "Windfall live · on device (fastest)"
DIRECT = "Codex • direct audio"
WINDOWS = "Windows · on device"
WISPR = "Wispr Flow · dictate into pill"
OPENAI = "OpenAI · paid API"
TEXT = "Keyboard only"


def transcribe(audio, stop):
    token = os.environ.get("OPENAI_API_KEY")
    if not token:
        raise RuntimeError("Set OPENAI_API_KEY and restart, or select Windows or Wispr in settings.")
    boundary = uuid.uuid4().hex
    body = (
        (
            f'--{boundary}\r\nContent-Disposition: form-data; name="model"\r\n\r\ngpt-transcribe\r\n'
            f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="voice.wav"\r\n'
            "Content-Type: audio/wav\r\n\r\n"
        ).encode()
        + audio
        + f"\r\n--{boundary}--\r\n".encode()
    )
    request = urllib.request.Request(
        "https://api.openai.com/v1/audio/transcriptions",
        data=body,
        headers={
            "Authorization": "Bearer " + token,
            "Content-Type": "multipart/form-data; boundary=" + boundary,
        },
    )
    check(stop)
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            text = json.load(response)["text"].strip()
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"OpenAI transcription error {e.code}. Check API billing and access.") from None
    except (OSError, KeyError, ValueError):
        raise RuntimeError("OpenAI transcription unavailable. Check your connection.") from None
    check(stop)
    if not text:
        raise RuntimeError("No speech detected.")
    return text


_FINISH_TRIED = []  # try the optional finishing model's download once per run


def live(stop, report):
    """One utterance with the on-device streaming recognizer; words appear as you speak."""
    import threading

    from . import listen
    from .wispr import PAUSE

    if not listen.ready() or (not listen.finish_ready() and not _FINISH_TRIED):
        _FINISH_TRIED.append(True)

        def progress(got, total):
            report(f"Getting speech model {got * 100 // max(total, 1)}%")

        report("Getting speech model…")
        try:
            listen.download(progress, stop)
        except InterruptedError:
            check(stop)
            raise
        except (OSError, ValueError) as exc:
            # The finishing model is a bonus; the live model is required.
            if not listen.ready():
                raise RuntimeError("Couldn't download the live speech model. Check your connection.") from exc
    done = threading.Event()
    heard = []

    class Until:
        def is_set(self):
            return stop.is_set() or done.is_set()

    def partial(text):
        if text:
            words = text if len(text) < 60 else "…" + text[-58:]
            report(f"“{words}”")

    def final(text):
        heard.append(text)
        done.set()

    report("Listening")
    listen.LiveSpeech(partial, final, round(PAUSE[0], 2)).run(Until())
    check(stop)
    if not heard:
        raise RuntimeError("No speech detected.")
    return heard[0]


def dictate(engine, stop, report):
    if engine == LIVE:
        return live(stop, report)
    if engine == DIRECT:
        from collections import deque

        import sounddevice as sd
        import webrtcvad

        from .wispr import Pause

        vad = webrtcvad.Vad(2)
        pause = Pause()
        lead = deque(maxlen=24)
        buf = io.BytesIO()
        with (
            wave.open(buf, "wb") as out,
            sd.RawInputStream(samplerate=16000, channels=1, dtype="int16") as mic,
        ):
            out.setparams((1, 2, 16000, 0, "NONE", ""))
            report("Listening • Codex")
            while True:
                check(stop)
                data, _ = mic.read(320)
                data = bytes(data)
                ended = pause.feed(vad.is_speech(data, 16000))
                if not pause.active:
                    lead.append(data)
                    continue
                if lead:
                    report("Hearing you…")
                    out.writeframesraw(b"".join(lead))
                    lead.clear()
                out.writeframesraw(data)
                if ended:
                    break
        return buf.getvalue()
    if engine == WINDOWS:
        return listen(stop, report)
    if engine != OPENAI or not os.environ.get("OPENAI_API_KEY"):
        raise RuntimeError("OpenAI speech needs a separate API key. Choose Windows or Wispr in settings.")
    import sounddevice as sd

    buf = io.BytesIO()
    with wave.open(buf, "wb") as out, sd.RawInputStream(samplerate=16000, channels=1, dtype="int16") as mic:
        out.setparams((1, 2, 16000, 0, "NONE", ""))
        report("Listening")
        last = None
        deadline = time.monotonic() + 25
        while time.monotonic() < deadline:
            check(stop)
            data, _ = mic.read(1600)
            out.writeframesraw(bytes(data))
            values = array("h", data)
            if math.sqrt(sum(v * v for v in values) / len(values)) > 290:
                last = time.monotonic()
            if last and time.monotonic() - last > 1.25:
                break
            if not last and deadline - time.monotonic() < 16:
                raise RuntimeError("No speech detected. Try again closer to the microphone.")
    report("Transcribing")
    return transcribe(buf.getvalue(), stop)
