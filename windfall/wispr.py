"""Wispr developer streaming and the installed Flow desktop dictation shortcut."""

import base64
import json
import os
import time
import winreg
from collections import deque
from urllib.parse import quote

import win32process

from .apps import process_path
from .desktop import gui, key, mouse, send, user
from .providers import check

API = "Wispr • native API"
FLOW = "Wispr Flow • hands-free"
MIC_KEY = (
    r"Software\Microsoft\Windows\CurrentVersion\CapabilityAccessManager\ConsentStore\microphone\NonPackaged"
)


def flow_key():
    for pid in win32process.EnumProcesses():
        path = process_path(pid)
        if path and path.name.casefold() == "wispr flow.exe":
            return MIC_KEY + "\\" + str(path).replace("\\", "#")
    raise RuntimeError("Start Wispr Flow and sign in, then resume the mic.")


def recording(path):
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path) as k:
            return winreg.QueryValueEx(k, "LastUsedTimeStop")[0] == 0
    except OSError:
        raise RuntimeError(
            "Can't verify the Flow microphone. Dictate once in Flow to enable the Windows indicator."
        ) from None


def chord(*keys):
    send([key(k) for k in keys] + [key(k, flags=2) for k in reversed(keys)])


# Flow's own hands-free shortcut is Left Ctrl + Win + Space (162+32+91).
HANDS_FREE = (162, 91, 32)


def modifiers():
    return any(user.GetAsyncKeyState(k) & 0x8000 for k in (16, 17, 18, 91, 92))


def claim_focus(hwnd, stop):
    """Bring our pill forward despite Windows' foreground lock."""
    import win32api

    for attempt in range(6):
        if gui.GetForegroundWindow() == hwnd:
            return True
        # The process that sent the last input may change the foreground.
        send([mouse(1)])
        try:
            if attempt >= 2:
                fg = gui.GetForegroundWindow()
                theirs = win32process.GetWindowThreadProcessId(fg)[0] if fg else 0
                mine = win32api.GetCurrentThreadId()
                if theirs and theirs != mine:
                    win32process.AttachThreadInput(mine, theirs, True)
                    try:
                        gui.BringWindowToTop(hwnd)
                        gui.SetForegroundWindow(hwnd)
                    finally:
                        win32process.AttachThreadInput(mine, theirs, False)
            else:
                gui.SetForegroundWindow(hwnd)
        except Exception:
            pass
        stop.wait(0.05)
        check(stop)
    return gui.GetForegroundWindow() == hwnd


def history_path():
    return os.path.join(os.environ.get("APPDATA", ""), "Wispr Flow", "flow.sqlite")


def latest_dictation(since):
    """Newest finished Flow transcript recorded after `since` (UTC datetime).

    Returns:
      - non-empty str when Flow has produced text
      - "" when Flow confirmed empty audio (dismissed or completed empty raw_transcript)
      - None when no row exists yet or Flow is still transcribing on its servers
    """
    import sqlite3
    from datetime import datetime

    try:
        db = sqlite3.connect(f"file:{history_path()}?mode=ro", uri=True, timeout=0.3)
        try:
            try:
                row = db.execute(
                    "select timestamp, coalesce(nullif(formattedText,''), nullif(pastedText,''), nullif(asrText,''), ''), "
                    "status, e2eLatency from History where isArchived = 0 order by timestamp desc limit 1"
                ).fetchone()
                has_latency = True
            except sqlite3.OperationalError:
                row = db.execute(
                    "select timestamp, coalesce(nullif(formattedText,''), nullif(pastedText,''), nullif(asrText,''), ''), "
                    "status from History where isArchived = 0 order by timestamp desc limit 1"
                ).fetchone()
                has_latency = False
        finally:
            db.close()
    except Exception:
        return None
    if not row:
        return None
    try:
        stamp = datetime.strptime(row[0][:23], "%Y-%m-%d %H:%M:%S.%f")
    except (TypeError, ValueError):
        return None
    if stamp < since:
        return None
    text = (row[1] or "").strip()
    if text:
        return text
    status = (row[2] or "").strip().lower()
    latency = row[3] if has_latency else 0
    # An in-progress row has status=NULL or e2eLatency=NULL while Flow is still
    # transcribing longer utterances; return None so FlowTurn keeps waiting.
    if status == "dismissed" or (status == "raw_transcript" and latency is not None):
        return ""
    return None


# Seconds of quiet that end an utterance; set from Settings → Pause before sending.
PAUSE = [0.72]
PAUSES = {"Quick · 0.4 s": 0.4, "Normal · 0.6 s": 0.6, "Relaxed · 0.9 s": 0.9}


def apply_pause(choice):
    PAUSE[0] = PAUSES.get(str(choice), 0.6)


class Pause:
    """20 ms frames. Require sustained speech before treating quiet as a boundary."""

    def __init__(self):
        self.recent = deque(maxlen=14)
        self.active = False
        self.quiet = 0
        self.length = 0

    def feed(self, voiced):
        self.recent.append(voiced)
        if sum(self.recent) >= 8:
            self.active = True
        if self.active:
            self.length += 1
            self.quiet = 0 if voiced else self.quiet + 1
        return self.quiet >= round(PAUSE[0] / 0.02) or self.length >= 2250


class FlowTurn:
    """One hands-free utterance through the installed Flow app.

    Flow records the mic itself; Windfall only listens locally for the pause,
    stops Flow, and reads the transcript from the paste into the pill or from
    Flow's local history, whichever arrives first.
    """

    def __init__(self, hwnd):
        self.hwnd = hwnd
        self.owned = False
        self.path = None
        self.receiving = False
        self.text = ""
        self.last_edit = 0.0
        self.on_voice = None

    def cancel(self):
        if self.owned:
            try:
                if recording(self.path):
                    self.owned = False
                    chord(27)
            except (OSError, RuntimeError):
                pass

    def receive(self, text):
        if self.receiving and text.strip():
            self.last_edit = time.monotonic()
            self.text = text.strip()

    def start_flow(self, stop):
        for attempt in range(2):
            chord(*HANDS_FREE)
            self.owned = True
            deadline = time.monotonic() + 2.5
            while time.monotonic() < deadline:
                if recording(self.path):
                    return
                stop.wait(0.04)
                check(stop)
        raise RuntimeError("Flow didn't start. Make sure Wispr Flow is running and Ctrl + Win + Space is its hands-free shortcut.")

    def listen(self, stop, report):
        from datetime import datetime, timedelta, timezone

        import sounddevice as sd
        import webrtcvad

        self.path = flow_key()
        # The previous dictation may still be wrapping up.
        deadline = time.monotonic() + 3
        while recording(self.path):
            if time.monotonic() > deadline:
                raise RuntimeError("Flow is still recording. Finish that dictation, then tap the mic.")
            stop.wait(0.05)
            check(stop)
        vad = webrtcvad.Vad(2)
        pause = Pause()
        try:
            with sd.RawInputStream(samplerate=16000, channels=1, dtype="int16") as mic:
                deadline = time.monotonic() + 2
                while modifiers() and time.monotonic() < deadline:
                    stop.wait(0.04)
                    check(stop)
                if not claim_focus(self.hwnd, stop):
                    raise RuntimeError("Windows wouldn't let the pill take focus. Click the pill to keep talking.")
                check(stop)
                since = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(seconds=0.5)
                self.start_flow(stop)
                report("Listening • Wispr")
                started = time.monotonic()
                stopped_by_user = False
                while True:
                    check(stop)
                    if not recording(self.path):
                        # Stopped from Flow itself (e.g. its Ctrl + Alt key). Use what it heard.
                        stopped_by_user = True
                        self.owned = False
                        break
                    data, _ = mic.read(320)
                    # Flow receives the audio itself. Windfall discards these frames after VAD.
                    was = pause.active
                    ended = pause.feed(vad.is_speech(bytes(data), 16000))
                    if pause.active and not was and self.on_voice:
                        self.on_voice()  # you started talking: stop any spoken reply
                    if ended and not modifiers() and time.monotonic() - started > 0.65:
                        break
                # Flow pastes into whatever is focused, so make sure that's the pill.
                if not claim_focus(self.hwnd, stop):
                    raise RuntimeError("Focus moved away from the pill, so I cancelled that dictation.")
                self.receiving = True
                if not stopped_by_user:
                    chord(*HANDS_FREE)
            report("Transcribing • Wispr")
            deadline = time.monotonic() + 20
            text_settled = None
            empty_settled = None
            while time.monotonic() < deadline:
                check(stop)
                if recording(self.path):
                    stop.wait(0.04)
                    continue
                self.owned = False
                if self.text and time.monotonic() - self.last_edit > 0.12:
                    return self.text
                saved = latest_dictation(since)
                if saved:
                    empty_settled = None
                    text_settled = text_settled or time.monotonic()
                    if time.monotonic() - text_settled > 0.5:
                        return saved  # Flow saved it but the paste never reached the pill
                elif saved == "":
                    empty_settled = empty_settled or time.monotonic()
                    if time.monotonic() - empty_settled > 0.5:
                        return ""  # Flow confirmed silence/noise or dismissed: listen again
                stop.wait(0.04)
            return self.text or ""
        finally:
            self.receiving = False
            self.cancel()


def packet(data, position):
    return {
        "type": "append",
        "position": position,
        "audio_packets": {
            "packets": [base64.b64encode(data).decode("ascii")],
            "volumes": [max(map(abs, memoryview(data).cast("h"))) / 32768],
            "packet_duration": len(data) / 32000,
            "audio_encoding": "wav",
            "byte_encoding": "base64",
        },
    }


def receive(ws, stop, status):
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        check(stop)
        try:
            reply = json.loads(ws.recv(timeout=0.15))
        except TimeoutError:
            continue
        if reply.get("status") == "error":
            raise RuntimeError("Wispr rejected the request. Check your developer access and usage.")
        if reply.get("status") == status and (status != "text" or reply.get("final")):
            return reply
    raise RuntimeError("Wispr took too long to respond.")


def stream(stop, report):
    import sounddevice as sd
    import webrtcvad
    from websockets.sync.client import connect

    token = os.environ.get("WISPR_API_KEY")
    if not token:
        raise RuntimeError(
            "Native Wispr needs WISPR_API_KEY. Choose Wispr Flow hands-free for your desktop subscription."
        )
    url = "wss://platform-api.wisprflow.ai/api/v1/dash/ws?api_key=Bearer%20" + quote(token, safe="")
    pause = Pause()
    vad = webrtcvad.Vad(2)
    lead = deque(maxlen=26)
    from queue import Empty, Queue

    # Keep a single stream open while negotiating the WebSocket so the
    # first words of the utterance cannot fall between two recordings.
    pending = Queue(maxsize=2500)

    def read(indata, frames, clock, status):
        if not pending.full():
            pending.put_nowait(bytes(indata))

    def next_frame(source):
        while True:
            check(stop)
            try:
                return pending.get(timeout=0.15)
            except Empty:
                if not source.active:
                    raise RuntimeError("Microphone stopped.")

    try:
        with sd.RawInputStream(
            samplerate=16000, blocksize=320, channels=1, dtype="int16", callback=read
        ) as source:
            report("Listening • Wispr API")
            while not pause.active:
                part = next_frame(source)
                lead.append(part)
                pause.feed(vad.is_speech(part, 16000))
            with connect(url, open_timeout=6, close_timeout=0.3) as ws:
                check(stop)
                ws.send(
                    json.dumps(
                        {
                            "type": "auth",
                            "access_token": token,
                            "context": {
                                "app": {"name": "Windfall", "type": "ai"},
                                "dictionary_context": ["Brave", "Windfall"],
                            },
                        }
                    )
                )
                receive(ws, stop, "auth")
                buf = bytearray(b"".join(lead))
                n = 0
                while True:
                    part = next_frame(source)
                    buf.extend(part)
                    done = pause.feed(vad.is_speech(part, 16000))
                    while len(buf) >= 16000 or (done and buf):
                        check(stop)
                        ws.send(json.dumps(packet(bytes(buf[:16000]).ljust(16000, b"\0"), n)))
                        del buf[:16000]
                        n += 1
                    if done:
                        break
                source.stop()
                report("Transcribing • Wispr")
                check(stop)
                ws.send(json.dumps({"type": "commit", "total_packets": n}))
                value = receive(ws, stop, "text")["body"]["text"].strip()
                if not value:
                    raise RuntimeError("Wispr returned no speech.")
                return value
    except RuntimeError:
        raise
    except Exception:
        check(stop)
        raise RuntimeError("Wispr connection failed. Check microphone, network and API access.") from None
