"""On-device English speech: a streaming model shows words as you speak, then
a small offline model (Parakeet TDT 110M) re-reads the finished utterance
for the final text, with punctuation and far fewer mistakes. The two-pass idea
and the Parakeet choice come from Freefall's local speech (MIT).

Download the models once (download()) before starting a listener.
"""

import hashlib
import os
import shutil
import tarfile
import tempfile
import threading
import time
import urllib.request
from array import array
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Model:
    name: str
    size: int
    sha: str
    files: dict
    release: str = "asr-models"  # the sherpa-onnx release tag that hosts it


STREAMING = Model(
    "sherpa-onnx-nemo-streaming-fast-conformer-transducer-en-80ms-int8",
    102813625,
    "7bd33a914e93370a1ba9c2066d9e841bdcad8613fa2a00537c1ae15d851a14d8",
    {
        "encoder.int8.onnx": "8b982c67b45e3b735d3fee49a4fea525b3149b450ba437f4c8a933f4aa6744c0",
        "decoder.int8.onnx": "76eec598da07c204747a859a723b99077ef0bbdc19ef4b3f51eb43275662475d",
        "joiner.int8.onnx": "67f4291dc170fd06b3695a8511f5199fd5965ee3c77cfbd59afc10e145f173f2",
        "tokens.txt": "618dc110fc2213886b52e063ff42329bbdf37a266ca7705184090fa5f39f3131",
    },
)
# Parakeet TDT 110M, transducer decoding. Measured on an i7-8665U, two
# threads: 65 ms for a one-second command, 0.1-0.2 s for a typical request,
# 0.35 s for a seven-second sentence. (The CTC export of the same model and
# the 0.6B v3 were tried: CTC garbled words on this CPU, 0.6B was 3x slower.)
FINISH = Model(
    "sherpa-onnx-nemo-parakeet_tdt_transducer_110m-en-36000-int8",
    108035095,
    "f628312e9fdf8686374cb01a69425c41732529d540860311f16f37cbc32cfe9b",
    {
        "encoder.int8.onnx": "0f35509ddeb9b39002fb077d979a9fe74f06eb0bc4dd5c34f512f82e5111d657",
        "decoder.int8.onnx": "f7c331c5504c2e593c76ed22b728e3f554af6c4a383dde862e719ced08b1da19",
        "joiner.int8.onnx": "bf7dff69e9f2cdbe9943d70da358f38b361c115ba0105bae7e908e0d6ec782f6",
        "tokens.txt": "450e56bd2f036fe5b6aa821865838cc5aa9d8b0106134ce9a9ba0664abe6cd10",
    },
)
_RATE = 16000
_CHUNK = _RATE // 10
_MAX_UTTERANCE = _RATE * 60  # samples kept for the finishing pass
_install_lock = threading.Lock()


def _directory(model=STREAMING):
    return Path(os.environ["LOCALAPPDATA"]) / "Windfall" / "models" / model.name


def _digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def _installed(model):
    try:
        return all(_digest(_directory(model) / name) == sha for name, sha in model.files.items())
    except (OSError, KeyError):
        return False


_verified = {}


def ready(model=STREAMING) -> bool:
    """Check installed files before passing them to the native runtime."""
    if not _verified.get(model.name):
        _verified[model.name] = _installed(model)
    return _verified[model.name]


def finish_ready() -> bool:
    return ready(FINISH)


def _check(stop):
    if stop is not None and stop.is_set():
        raise InterruptedError("Speech model download cancelled")


def _fetch(model, path, progress, stop):
    offset = path.stat().st_size if path.exists() else 0
    if offset == model.size and _digest(path) == model.sha:
        return
    if offset >= model.size:
        offset = 0
    url = f"https://github.com/k2-fsa/sherpa-onnx/releases/download/{model.release}/{model.name}.tar.bz2"
    request = urllib.request.Request(url, headers={"Range": f"bytes={offset}-"})
    with urllib.request.urlopen(request, timeout=30) as response:
        if response.status == 200:
            offset = 0
        elif response.headers.get("Content-Range") != f"bytes {offset}-{model.size-1}/{model.size}":
            raise OSError("Unexpected speech model download range")
        with path.open("ab" if offset else "wb") as f:
            while offset < model.size:
                _check(stop)
                chunk = response.read(256 * 1024)
                if not chunk:
                    raise OSError("Incomplete speech model download")
                f.write(chunk)
                offset += len(chunk)
                if progress:
                    progress(offset, model.size)
    if _digest(path) != model.sha:
        path.unlink()
        raise ValueError("Speech model archive failed SHA-256 verification")


def _install(model, progress, stop):
    _check(stop)
    dest = _directory(model)
    if _installed(model):
        return dest
    dest.parent.mkdir(parents=True, exist_ok=True)
    archive = dest.with_suffix(".tar.bz2.part")
    _fetch(model, archive, progress, stop)
    _check(stop)
    with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
        with tarfile.open(archive, "r|bz2") as tar:
            for entry in tar:
                _check(stop)
                name = Path(entry.name).name
                # Top-level model files only (the archives also hold test clips).
                depth = len([part for part in entry.name.split("/") if part not in ("", ".")])
                if entry.isfile() and name in model.files and depth <= 2:
                    with tar.extractfile(entry) as src, (Path(tmp) / name).open("wb") as out:
                        shutil.copyfileobj(src, out)
        for name, sha in model.files.items():
            if _digest(Path(tmp) / name) != sha:
                raise ValueError(f"Speech model file failed SHA-256 verification: {name}")
        _check(stop)
        dest.mkdir(exist_ok=True)
        for name in model.files:
            (Path(tmp) / name).replace(dest / name)
    archive.unlink()
    _verified[model.name] = True
    return dest


def download(progress=None, stop=None, models=(STREAMING, FINISH)) -> Path:
    """Install any missing models. Report progress(received, total) across all
    of them. Cancellation raises InterruptedError."""
    with _install_lock:
        missing = [m for m in models if not _installed(m)]
        total = sum(m.size for m in missing)
        done = 0
        for model in missing:
            def step(got, _size, base=done):
                if progress:
                    progress(base + got, total)

            _install(model, step, stop)
            done += model.size
        return _directory(STREAMING)


_recognizers = {}
_decode_lock = threading.Lock()
_finisher = []


def _recognizer(pause):
    """Load the model once per pause setting (about 2 s); streams are cheap."""
    with _install_lock:
        if pause not in _recognizers:
            _recognizers[pause] = _load(pause)
        return _recognizers[pause]


def _finish_model():
    """The offline Parakeet recognizer, or None when it is not installed."""
    with _install_lock:
        if not _finisher:
            if not ready(FINISH):
                return None
            import sherpa_onnx

            model = _directory(FINISH)
            _finisher.append(sherpa_onnx.OfflineRecognizer.from_transducer(
                encoder=str(model / "encoder.int8.onnx"), decoder=str(model / "decoder.int8.onnx"),
                joiner=str(model / "joiner.int8.onnx"), tokens=str(model / "tokens.txt"),
                num_threads=2, model_type="nemo_transducer",
            ))
        return _finisher[0]


def finish(samples) -> str:
    """Re-read one utterance (16 kHz int16) with Parakeet; "" if unavailable."""
    recognizer = _finish_model()
    if recognizer is None or len(samples) < _RATE // 5:
        return ""
    stream = recognizer.create_stream()
    stream.accept_waveform(_RATE, [v / 32768 for v in samples])
    with _decode_lock:
        recognizer.decode_stream(stream)
    return " ".join(stream.result.text.split())


def warm(pause=0.5):
    """Load the models in the background so the first utterance is instant."""

    def load():
        try:
            if ready():
                _recognizer(pause)
            _finish_model()
        except Exception:  # noqa: BLE001 - loading again on first use reports the error
            pass

    threading.Thread(target=load, daemon=True).start()


def _load(pause):
    import sherpa_onnx

    if not ready():
        raise FileNotFoundError("Speech model missing or corrupt. Run listen.download() first.")
    model = _directory()
    return sherpa_onnx.OnlineRecognizer.from_transducer(
            tokens=str(model / "tokens.txt"),
            encoder=str(model / "encoder.int8.onnx"),
            decoder=str(model / "decoder.int8.onnx"),
            joiner=str(model / "joiner.int8.onnx"),
            num_threads=1,
            enable_endpoint_detection=True,
            rule1_min_trailing_silence=max(2.4, pause),
            rule2_min_trailing_silence=pause,
            # Disable the default forced cut after 20 seconds of continuous speech.
            rule3_min_utterance_length=float("inf"),
        )


class _Decoder:
    def __init__(self, on_partial, on_final, pause, polish=None):
        self.recognizer = _recognizer(pause)
        self.stream = self.recognizer.create_stream()
        self.on_partial = on_partial
        self.on_final = on_final
        self.previous = ""
        self.polish = polish
        self.heard = array("h")
        self.start = None  # where speech began in `heard`
        self.last_ms = 0.0

    def feed(self, samples):
        r, stream = self.recognizer, self.stream
        if self.polish:
            self.heard.extend(samples)
            if self.start is None and len(self.heard) > _RATE * 2:
                del self.heard[: len(self.heard) - _RATE * 2]  # silence before speech
            elif len(self.heard) > _MAX_UTTERANCE:
                del self.heard[: len(self.heard) - _MAX_UTTERANCE]
                self.start = 0
        stream.accept_waveform(_RATE, [v / 32768 for v in samples])
        while r.is_ready(stream):
            with _decode_lock:
                r.decode_stream(stream)
                text = r.get_result(stream)
            if text and self.start is None:
                # The streaming model shows a word about a second after it began.
                self.start = max(0, len(self.heard) - int(_RATE * 1.5))
            if text != self.previous:
                self.previous = text
                if self.on_partial:
                    self.on_partial(text)
            if r.is_endpoint(stream):
                r.reset(stream)
                self.previous = ""
                heard = self.heard[self.start or 0 :]
                self.heard, self.start = array("h"), None
                if text:
                    self.on_final(self.finished(text, heard))

    def finished(self, text, heard):
        """The finishing pass's text, or the streaming text if it fails."""
        if not self.polish:
            return text
        began = time.perf_counter()
        try:
            better = self.polish(heard)
        except Exception:  # noqa: BLE001 - the streaming text is still good
            better = ""
        self.last_ms = (time.perf_counter() - began) * 1000
        return better or text


class LiveSpeech:
    """Run on a worker thread. Callbacks run synchronously and should return quickly."""

    def __init__(self, on_partial, on_final, pause=0.5, polish=True):
        self.on_partial = on_partial
        self.on_final = on_final
        self.pause = pause
        self.polish = finish if polish and finish_ready() else None

    def run(self, stop: threading.Event) -> None:
        if stop.is_set():
            return
        import sounddevice as sd

        decoder = _Decoder(self.on_partial, self.on_final, self.pause, self.polish)
        if stop.is_set():
            return
        with sd.RawInputStream(samplerate=_RATE, channels=1, dtype="int16") as mic:
            while not stop.is_set():
                data, _ = mic.read(_CHUNK)
                if not stop.is_set():
                    decoder.feed(array("h", bytes(data)))


def transcribe_samples(samples: array | bytes, on_partial=None, polish=False) -> str:
    """Decode mono 16 kHz signed int16 PCM, joining utterances across pauses.
    With polish, each utterance's final text comes from the finishing pass."""
    if not samples:
        return ""
    pcm = memoryview(samples).cast("B").cast("h")
    finals = []
    decoder = _Decoder(on_partial, finals.append, 0.5, finish if polish and finish_ready() else None)
    for start in range(0, len(pcm), _CHUNK):
        decoder.feed(pcm[start : start + _CHUNK])
    # Supply the trailing silence and encoder lookahead missing at EOF.
    for _ in range(12):
        decoder.feed([0] * _CHUNK)
    return " ".join(finals)
