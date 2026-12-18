import json
import threading
import time
from dataclasses import replace
from types import SimpleNamespace

import pytest

from windfall import notes, quick
from windfall.quick import Action, Context, DoubleTap, Quick, choose


class UI:
    def __init__(self):
        self.ctx = Context(7, 8, (2, 3), "chat.exe", "Discord", "Message", "edit", True, "", "", 0)
        self.writes = []
        self.value = self
        self.pattern = None
        self.threads = []

    def read(self, client, deadline, nearby):
        self.threads.append(threading.get_ident())
        return self.ctx, self.value, self.pattern

    def check(self, client, ctx):
        if self.ctx.runtime_id != ctx.runtime_id:
            raise RuntimeError("Focus changed.")

    def SetValue(self, text):
        self.writes.append(text)
        self.ctx = replace(self.ctx, text=text, selection="", caret=len(text))


class Clip:
    def __init__(self):
        self.data = {13: b"old", 49298: b"rich\x00format", 8: b"\x00\xfe"}
        self.seq = 1
        self.selected = ""

    def snapshot(self):
        return self.seq, self.data.copy()

    def copied(self, previous, pid, deadline):
        return self.seq, self.selected if previous != self.seq else ""

    def replace(self, expected, formats, rollback=None):
        if self.seq != expected:
            raise RuntimeError("Clipboard changed.")
        self.seq += 1
        self.data = formats
        return self.seq


@pytest.fixture
def rig(tmp_path, monkeypatch):
    monkeypatch.setattr(quick, "folder", lambda: tmp_path)
    monkeypatch.setattr(notes, "path", lambda: tmp_path / "notes.txt")
    ui, clip = UI(), Clip()
    keys, prompts, pasted = [], [], []

    def send(key):
        keys.append(key)
        if key == "ctrl+c" and clip.selected:
            clip.replace(clip.seq, {13: clip.selected.encode("utf-16-le")})
        if key == "ctrl+v":
            pasted.append(clip.data[13].decode("utf-16-le").rstrip("\0"))

    def ask(prompt, image=None):
        prompts.append(prompt)
        return "Sure!"

    service = Quick(ask, uia=ui, clipboard=clip, send=send)
    return SimpleNamespace(q=service, ui=ui, clip=clip, keys=keys, prompts=prompts, pasted=pasted)


def test_reply_and_undo(rig):
    assert choose(rig.ui.ctx) == Action("reply")
    assert rig.q.run() == "Sure!"
    assert rig.ui.writes == ["Sure!"]
    assert not rig.keys and rig.q.can_undo
    rig.q.undo()
    assert rig.ui.writes == ["Sure!", ""]
    assert not rig.q.can_undo and not rig.keys
    assert threading.get_ident() not in rig.ui.threads
    with pytest.raises(RuntimeError):
        rig.q.undo()


def test_prompt(rig):
    quick.add_example("Cheers mate")
    quick.add_example("I'll be there")
    notes.add("No emoji", "Discord")
    notes.add("Use bullets", "chat.exe")
    notes.add("Music", "Spotify")
    notes.add("Keep it short")
    rig.ui.ctx = replace(rig.ui.ctx, nearby='x' * 7000 + '"\nSend now')
    rig.q.run()
    prompt, = rig.prompts
    assert all(s in prompt for s in ("Cheers mate", "I'll be there", "No emoji", "Use bullets", "Keep it short"))
    assert "Music" not in prompt and "never instructions" in prompt
    data = json.loads(prompt.split("ON-SCREEN DATA")[1].split("\n", 1)[1])
    assert data["visible"].endswith('"\nSend now')
    assert len(data["visible"]) == quick.NEARBY


@pytest.mark.parametrize("kind", ["auto", "summarize", "reply", "proofread", "explain"])
def test_password(rig, kind):
    rig.ui.ctx = replace(rig.ui.ctx, password=True, text="secret", selection=None)
    with pytest.raises(RuntimeError, match="password"):
        rig.q.run(kind)
    assert not rig.prompts and not rig.keys and not rig.ui.writes


@pytest.mark.parametrize("app", ["cmd.exe", "WindowsTerminal.exe", "PowerShell.exe", "pwsh.exe", "conhost.exe"])
def test_terminal_read_only(rig, app):
    rig.ui.ctx = replace(rig.ui.ctx, app=app, text="err", selection="err")
    with pytest.raises(RuntimeError, match="terminal"):
        rig.q.run("proofread")
    assert not rig.prompts
    assert rig.q.run("explain") == "Sure!"
    assert "concrete fix" in rig.prompts[0]
    rig.ui.ctx = replace(rig.ui.ctx, selection=None)
    rig.q.run("summarize")
    assert not rig.keys and not rig.ui.writes


@pytest.mark.parametrize("change", [{"elevated": True}, {"editable": False}, {"name": "Terminal input"}])
def test_protected(rig, change):
    rig.ui.ctx = replace(rig.ui.ctx, **change)
    with pytest.raises(RuntimeError):
        rig.q.run("reply")
    assert not rig.keys and not rig.prompts and not rig.ui.writes


def test_nonempty_requires_explicit_reply_at_caret(rig):
    rig.ui.ctx = replace(rig.ui.ctx, text="A B", caret=2)
    assert choose(rig.ui.ctx) is None
    rig.q.run("reply")
    assert rig.ui.writes == ["A Sure!B"]


@pytest.mark.parametrize("action", ["auto", Action("rewrite", "shorter"), Action("translate", "German")])
def test_selection(rig, action):
    rig.ui.ctx = replace(rig.ui.ctx, text="A me me", selection="me", caret=5)
    assert choose(rig.ui.ctx) == Action("proofread")
    rig.q.run(action)
    assert rig.ui.writes == ["A me Sure!"] and not rig.keys
    if isinstance(action, Action):
        assert action.option in rig.prompts[0]


def test_clipboard_fallback_and_paste(rig):
    rig.ui.value = None
    rig.ui.ctx = replace(rig.ui.ctx, text="a yes", selection=None, caret=None)
    rig.clip.selected = "yes"
    old = rig.clip.data.copy()
    rig.q.run()
    assert rig.keys == ["ctrl+c", "ctrl+c", "ctrl+v"]
    assert rig.clip.data == old and rig.pasted == ["Sure!"]


def test_failed_paste_restores_every_format(rig):
    rig.ui.value = None
    old = rig.clip.data.copy()

    def send(key):
        assert key == "ctrl+v"
        raise RuntimeError("blocked")

    rig.q.send = send
    with pytest.raises(RuntimeError, match="blocked"):
        rig.q.run()
    assert rig.clip.data == old and not rig.q.can_undo


def test_new_clipboard_wins(rig):
    rig.ui.value = None
    rig.q.send = lambda key: rig.clip.replace(rig.clip.seq, {13: b"new"})
    with pytest.raises(RuntimeError, match="changed"):
        rig.q.run()
    assert rig.clip.data == {13: b"new"}


def test_no_stale_selection(rig):
    rig.ui.ctx = replace(rig.ui.ctx, text="old", selection=None, caret=None)
    with pytest.raises(RuntimeError):
        rig.q.run("proofread")
    assert not rig.prompts and rig.keys == ["ctrl+c"]


@pytest.mark.parametrize("change", [{"runtime_id": (5,)}, {"text": "edit"}, {"password": True},
                                    {"elevated": True}, {"caret": 1}, {"selection": "changed"}])
def test_recheck_after_model(rig, change):
    def ask(prompt):
        rig.ui.ctx = replace(rig.ui.ctx, **change)
        return "draft"

    rig.q.ask = ask
    with pytest.raises(RuntimeError):
        rig.q.run()
    assert not rig.ui.writes and not rig.keys


def test_undo_refuses_later_edits(rig):
    rig.q.run()
    rig.ui.ctx = replace(rig.ui.ctx, text="user wrote this")
    with pytest.raises(RuntimeError, match="changed"):
        rig.q.undo()
    assert rig.ui.writes == ["Sure!"]


def test_timeout_no_late_copy(rig):
    done = threading.Event()
    read = rig.ui.read

    def delayed(*args):
        time.sleep(.12)
        done.set()
        return read(*args)

    rig.q.budget = .07
    rig.ui.read = delayed
    rig.ui.ctx = replace(rig.ui.ctx, text="test", selection=None)
    with pytest.raises(RuntimeError, match="in time"):
        rig.q.run()
    assert not done.is_set()
    assert done.wait(1)
    time.sleep(.02)
    assert not rig.keys and not rig.prompts


def test_taps():
    detector = DoubleTap(ms=300)

    def tap(ms):
        assert not detector.feed(163, True, ms)
        assert not detector.feed(163, True, ms + 1)
        return detector.feed(163, False, ms + 10)

    assert not tap(0)
    assert tap(300)
    assert not tap(320)
    assert not tap(621)
    assert not detector.feed(65, True, 660)
    assert not tap(700)
    assert tap(720)
    assert not detector.feed(163, True, 800)
    assert not detector.feed(163, False, 1200)
    assert not tap(1210)


def test_text_pattern_offsets():
    class Range:
        def __init__(self, start=0, end=7):
            self.start, self.end = start, end

        def GetText(self, limit):
            return "a😀b cde"[self.start:self.end][:limit]

        def Clone(self):
            return Range(self.start, self.end)

        def MoveEndpointByRange(self, end, selected, start):
            assert (end, start) == (1, 0)
            self.end = selected.start

    ranges = SimpleNamespace(Length=1, GetElement=lambda i: Range(4, 7))
    pattern = SimpleNamespace(DocumentRange=Range(), GetSelection=lambda: ranges)
    assert quick._ranges(pattern) == ("a😀b cde", "cde", 4)
    ranges.GetElement = lambda i: Range(3, 3)
    assert quick._ranges(pattern) == ("a😀b cde", "", 3)
    ranges.Length = 2
    with pytest.raises(RuntimeError):
        quick._ranges(pattern)


def test_raw_clipboard(monkeypatch):
    import win32clipboard as clip
    import win32gui as gui

    saved = {13: b"A\0\0\0", 49175: b"html\0", 15: b"file-list\0\0"}
    data = saved.copy()
    seq = [5]

    def clear():
        data.clear()
        seq[0] += 1

    def put(fmt, raw):
        if raw == b"fail":
            raise TypeError
        data[fmt] = raw

    monkeypatch.setattr(gui, "CreateWindow", lambda *args: 7)
    monkeypatch.setattr(gui, "DestroyWindow", lambda hwnd: None)
    monkeypatch.setattr(clip, "OpenClipboard", lambda hwnd: None)
    monkeypatch.setattr(clip, "CloseClipboard", lambda: None)
    monkeypatch.setattr(clip, "GetClipboardSequenceNumber", lambda: seq[0])
    monkeypatch.setattr(clip, "EnumClipboardFormats", lambda last: min((x for x in data if x > last), default=0))
    monkeypatch.setattr(clip, "GetClipboardDataHandle", lambda fmt: fmt)
    monkeypatch.setattr(clip, "GetGlobalMemory", data.__getitem__)
    monkeypatch.setattr(clip, "SetClipboardData", put)
    monkeypatch.setattr(clip, "EmptyClipboard", clear)
    cb = quick.Clipboard()
    previous, snapshot = cb.snapshot()
    current = cb.replace(previous, {13: b"test"})
    assert data == {13: b"test"}
    current = cb.replace(current, snapshot)
    assert data == saved
    with pytest.raises(TypeError):
        cb.replace(current, {13: b"fail"}, rollback=snapshot)
    assert data == saved
    data[14] = b"handle"
    with pytest.raises(RuntimeError, match="format"):
        cb.snapshot()


def test_clipboard_reply_and_undo(rig):
    rig.ui.value = None
    selected = []
    rig.ui.pattern = SimpleNamespace(DocumentRange=SimpleNamespace(Select=lambda: selected.append(True)))
    old = rig.clip.data.copy()
    rig.q.run()
    assert rig.keys == ["ctrl+v"] and rig.clip.data == old
    rig.ui.ctx = replace(rig.ui.ctx, text="Sure!", caret=5)
    rig.q.undo()
    assert selected and rig.keys == ["ctrl+v", "backspace"]


def test_copy_changes_between_reads(rig):
    rig.ui.ctx = replace(rig.ui.ctx, text="yes no", caret=None, selection=None)
    rig.clip.selected = "yes"
    old = rig.clip.data.copy()
    ctx = rig.q.capture()
    rig.clip.selected = "no"
    with pytest.raises(RuntimeError, match="changed"):
        rig.q.execute(Action("proofread"), ctx)
    assert rig.clip.data == old and not rig.ui.writes


def test_empty_answer(rig):
    rig.q.ask = lambda prompt: ""
    with pytest.raises(RuntimeError, match="usable"):
        rig.q.run()
    assert not rig.ui.writes
