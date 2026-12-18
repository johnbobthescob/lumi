"""Spoken replies, on device.

Supertonic (MIT, via sherpa-onnx) reads Windfall's short replies aloud. On an
i7-8665U with two threads it needs 0.12 s for a short reply and 0.3 s for a
six-second sentence, so speech starts almost as soon as the reply arrives.
Longer replies are spoken sentence by sentence: the next one is generated
while the current one plays. (Pocket TTS was tried and was 5x slower; the
espeak-based voices don't work in this sherpa-onnx build.)

The microphone waits while Windfall speaks (see busy()), so hands-free
dictation never transcribes Windfall's own voice.
"""

import re
import threading
import time
from queue import Empty, Full, Queue

from . import listen

OFF = "Off"
HIGHER = "On · higher voice"
LOWER = "On · lower voice"
CHOICES = (HIGHER, LOWER, OFF)  # the first is the default
VOICES = {HIGHER: 0, LOWER: 5}  # Supertonic styles 0-4 are higher-pitched, 5-9 lower

VOICE = listen.Model(
    "sherpa-onnx-supertonic-tts-int8-2026-03-06",
    84692981,
    "8c74359f63edd5045d47747f65331f0f6dbcbc91d7e898dd756d631295fe3259",
    {
        "duration_predictor.int8.onnx": "6d556b3691165c364be91dc0bd894656b5949f5acd2750d8ec2f954010845011",
        "text_encoder.int8.onnx": "dd5f535ed629f7df86071043e15f541ce1b2ab7f1bdbce4c7892b307bca79fa3",
        "vector_estimator.int8.onnx": "9cce89801068dc998719fbc91777f99f3f4d16ee36592281f8703f32e305daa2",
        "vocoder.int8.onnx": "db99c36fb871fbfb128b903662995f2e22213e875f2434f319f8d10ee0f10e90",
        "tts.json": "ee531d9af9b80438a2ed703e22155ee6c83b12595ab22fd3bb6de94c7502fe96",
        "unicode_indexer.bin": "06557ec23778a2c67130a99e28f5f550b9598fc1f04049cbb35d864549913154",
        "voice.bin": "12e0919ffc641ff20858026a4c655fbd9e5c414800bb1b756c9d4011e2536325",
    },
    release="tts-models",
)
MAX_CHARS = 600

_engine = []
_engine_lock = threading.Lock()
_generate_lock = threading.Lock()
_playback_lock = threading.Lock()
_download = []
_current = {"stop": None, "thread": None}
_finished_at = [None]
_lock = threading.Lock()


def ready():
    return listen.ready(VOICE)


def prepare():
    """Fetch the voice once in the background (85 MB); later replies are spoken."""
    with _lock:
        if ready() or (_download and _download[0].is_alive()):
            return
        thread = threading.Thread(target=_fetch, daemon=True, name="Windfall voice download")
        _download[:] = [thread]
        thread.start()


def _fetch():
    try:
        listen.download(models=(VOICE,))
        warm()
    except (OSError, ValueError, InterruptedError):
        pass  # retried the next time speech is turned on or the app starts


def _load():
    with _engine_lock:
        if not _engine:
            import sherpa_onnx as so

            d = listen._directory(VOICE)
            model = so.OfflineTtsModelConfig(num_threads=2, provider="cpu")
            model.supertonic = so.OfflineTtsSupertonicModelConfig(
                duration_predictor=str(d / "duration_predictor.int8.onnx"),
                text_encoder=str(d / "text_encoder.int8.onnx"),
                vector_estimator=str(d / "vector_estimator.int8.onnx"),
                vocoder=str(d / "vocoder.int8.onnx"),
                tts_json=str(d / "tts.json"),
                unicode_indexer=str(d / "unicode_indexer.bin"),
                voice_style=str(d / "voice.bin"),
            )
            _engine.append(so.OfflineTts(so.OfflineTtsConfig(model=model)))
        return _engine[0]


def warm():
    """Load the voice (about 0.8 s) and run it once, ahead of the first reply."""

    def run():
        try:
            tts = _load()
            with _generate_lock:
                tts.generate("Ready.", _config(0))
        except Exception:  # noqa: BLE001, S110 - speaking later reports nothing either
            pass

    if ready():
        threading.Thread(target=run, daemon=True, name="Windfall voice warm-up").start()


def _config(sid):
    import sherpa_onnx as so

    config = so.GenerationConfig()
    config.sid = sid
    config.num_steps = 2  # 4 steps sound marginally smoother but cost 40% more time
    config.speed = 1.08
    return config


_URL = re.compile(r"https?://\S+|\bwww\.\S+", re.IGNORECASE)
_SYMBOLS = re.compile(r"[*_`#>|~\[\]{}<]+")


def speakable(text):
    """Plain sentences: no markdown, links read as "a link", capped in length."""
    text = _URL.sub("a link", text or "")
    text = _SYMBOLS.sub(" ", text)
    text = "".join(ch for ch in text if ch.isprintable() and ord(ch) < 0x2190 or ch in "’‘“”–—…")
    text = re.sub(r"\s+([.,!?;:])", r"\1", " ".join(text.split()))
    if len(text) > MAX_CHARS:
        cut = text[:MAX_CHARS]
        text = cut[: max(cut.rfind(". "), cut.rfind("? "), cut.rfind("! "), 200) + 1]
    return text.strip()


def sentences(text):
    parts = re.split(r"(?<=[.!?…])\s+", text)
    merged = []
    for part in parts:
        # Very short pieces ("Done.") are joined to the next so speech flows.
        if merged and len(merged[-1]) < 24:
            merged[-1] += " " + part
        else:
            merged.append(part)
    return [p for p in merged if p.strip()]


LANE_VOICE = {"Orange": 2}  # Orange speaks in a neighbouring style of the same register as Blue


def say(text, choice, lane=None):
    """Speak `text` in the background, cutting off anything still being said.

    `lane` ("Blue", "Orange") picks that agent's own voice, so two agents
    never sound alike."""
    if choice not in VOICES or not ready():
        hush()
        if choice in VOICES:
            prepare()
        return False
    text = speakable(text)
    if not text:
        hush()
        return False
    stop = threading.Event()
    sid = VOICES[choice] + LANE_VOICE.get(lane, 0)
    thread = threading.Thread(target=_speak, args=(text, sid, stop), daemon=True, name="Windfall speech")
    with _lock:
        old = _current["stop"]
        if old:
            old.set()
        _spoken.append((time.monotonic(), set(_words(text))))
        del _spoken[:-4]
        _finished_at[0] = None
        _current["stop"], _current["thread"] = stop, thread
    thread.start()
    return True


_HEADPHONES = re.compile(r"head(set|phone)|earpod|airpod|earbud|buds|earphone|hands-free|bluetooth", re.IGNORECASE)
_spoken = []  # (time, words) of recent replies, to recognise our own voice coming back


def private_output():
    """True when replies play in headphones, so the mic can stay open while Windfall talks."""
    try:
        import sounddevice as sd

        return bool(_HEADPHONES.search(sd.query_devices(kind="output")["name"]))
    except Exception:  # noqa: BLE001 - unknown device: assume speakers, the safe choice
        return False


def _words(text):
    return re.findall(r"[a-z0-9']+", (text or "").casefold())


def is_echo(heard, window=20.0):
    """True when a transcript is mostly words Windfall itself just said."""
    words = _words(heard)
    if len(words) < 2:
        return False
    now = time.monotonic()
    with _lock:
        entries = list(_spoken)
        ended = _finished_at[0]
    recent = set()
    for when, said in entries:
        if now - when >= window:
            continue
        # Once playback has ended/been hushed, only filter lingering room echo briefly.
        if ended is not None and ended >= when and now - ended > 2.5:
            continue
        recent |= said
    return bool(recent) and sum(w in recent for w in words) / len(words) >= 0.7


def hush():
    """Stop speaking now (the user started talking or typing, or ended the session)."""
    with _lock:
        stop = _current["stop"]
        if stop:
            stop.set()
            _finished_at[0] = time.monotonic()


def busy():
    with _lock:
        thread = _current["thread"]
        return bool(thread and thread.is_alive())


def _speak(text, sid, stop):
    import sounddevice as sd

    try:
        tts = _load()
    except Exception:  # noqa: BLE001 - a broken voice must never break the assistant
        return
    config = _config(sid)
    chunks = Queue(maxsize=2)

    def _put(item):
        while not stop.is_set():
            try:
                chunks.put(item, timeout=0.05)
                return
            except Full:
                continue

    def produce():
        for part in sentences(text):
            if stop.is_set():
                break
            try:
                with _generate_lock:
                    if stop.is_set():
                        break
                    audio = tts.generate(part, config)
            except Exception:  # noqa: BLE001
                break
            _put((audio.samples, audio.sample_rate))
        _put(None)

    threading.Thread(target=produce, daemon=True).start()
    with _playback_lock:
        stream = None
        try:
            while not stop.is_set():
                try:
                    item = chunks.get(timeout=0.05)
                except Empty:
                    continue
                if item is None:
                    break
                samples, rate = item
                if stream is None:
                    stream = sd.RawOutputStream(samplerate=rate, channels=1, dtype="float32", blocksize=2048)
                    stream.start()
                _play(stream, samples, rate, stop)
            if stream is not None and not stop.is_set():
                stop.wait(0.12)  # let the device drain the last block
        except Exception:  # noqa: BLE001, S110 - no audio device, device unplugged...
            pass
        finally:
            if stream is not None:
                try:
                    stream.abort() if stop.is_set() else stream.stop()
                except Exception:  # noqa: BLE001, S110 - audio device may already be gone
                    pass
                try:
                    stream.close()
                except Exception:  # noqa: BLE001, S110
                    pass
            with _lock:
                if _current["stop"] is stop:
                    _finished_at[0] = time.monotonic()


def _play(stream, samples, rate, stop):
    from array import array

    block = rate // 10  # write in 0.1 s pieces so hush() cuts in quickly
    for start in range(0, len(samples), block):
        if stop.is_set():
            return
        stream.write(array("f", samples[start : start + block]).tobytes())
