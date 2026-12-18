"""Dictation tests. No microphone, no real typing, no real clipboard, no UI Automation."""

import json
import os
import sys
import threading
import time
from datetime import date
from types import SimpleNamespace

import pytest

from windfall import dictate
from windfall.dictate import Dictation, Typer, Unsafe, Vocabulary, cleanup, retract

TARGET = (1001, (42, 7))


# ------------------------------------------------------------------ cleanup

@pytest.mark.parametrize("spoken, written", [
    ("hello comma world period how are you question mark", "Hello, world. How are you?"),
    ("hello world", "Hello world"),
    ("we shipped it exclamation point", "We shipped it!"),
    ("note colon call bob semicolon then leave", "Note: call bob; then leave"),
    ("hello world period new line goodbye", "Hello world.\nGoodbye"),
    ("first new paragraph second", "First\n\nSecond"),
    ("Hello, comma, world. Period.", "Hello, world."),  # the model's own marks are not doubled
    ("Hello. New line next", "Hello.\nNext"),
    ("i think i'm right and i'll prove it", "I think I'm right and I'll prove it"),
    ("it works. but does it scale? yes", "It works. But does it scale? Yes"),
    ("see e.g. the docs", "See e.g. the docs"),
    ("open paren see below close paren", "(see below)"),
    ("backtick foo backtick is a name", "`foo` is a name"),
    ("", ""),
    ("   ", ""),
])
def test_punctuation_and_capitals(spoken, written):
    assert cleanup(spoken) == written


@pytest.mark.parametrize("spoken, written", [
    ("um so i think uh it works", "So I think it works"),
    ("Um, hello", "Hello"),
    ("it was, like, huge", "It was huge"),
    ("Like, I think so", "I think so"),
    ("i like apples", "I like apples"),  # a real "like" stays
    ("it looks like rain", "It looks like rain"),
    ("a umbrella and a uhaul", "A umbrella and a uhaul"),
    ("hmm that works", "That works"),
])
def test_fillers(spoken, written):
    assert cleanup(spoken) == written


@pytest.mark.parametrize("spoken, written", [
    ("i have twenty one apples", "I have 21 apples"),
    ("twenty-one apples", "21 apples"),
    ("one hundred and twenty three", "123"),
    ("two thousand five hundred", "2500"),
    ("ten items", "10 items"),
    ("port eight zero eight zero", "Port 8080"),
    ("call one two three four", "Call 1234"),
    ("three point one four", "3.14"),
    ("fifty percent", "50%"),
    ("five percent", "5%"),
    ("wait five seconds", "Wait 5 seconds"),
    ("meet at three thirty pm", "Meet at 3:30 pm"),
    ("at three pm", "At 3 pm"),
    ("go to line seven", "Go to line 7"),
    ("version two", "Version 2"),
    # small numbers in prose stay words
    ("one of the best", "One of the best"),
    ("i have three cats", "I have three cats"),
    ("no one knows", "No one knows"),
    ("zero chance", "Zero chance"),
    ("one day", "One day"),
])
def test_numbers(spoken, written):
    assert cleanup(spoken) == written


@pytest.mark.parametrize("spoken, written", [
    ("camel case get user by id", "getUserById"),
    ("pascal case user account", "UserAccount"),
    ("snake case max retries", "max_retries"),
    ("kebab case my cool component", "my-cool-component"),
    ("constant case max retries", "MAX_RETRIES"),
    ("all caps todo fix this", "TODO FIX THIS"),
    ("snake case user id two", "user_id_2"),
    ("camel case get user. then rest", "getUser. Then rest"),
    ("camel case get user by id.", "getUserById"),  # the model's full stop is not part of an identifier
    ("snake case max retries end case then call it", "max_retries then call it"),
    ("call camel case get user open paren id close paren", "Call getUser(id)"),
    ("snake case foo comma snake case bar", "foo, bar"),
    ("snake case a b c d e f g h i j k l", "a_b_c_d_e_f_g_h I j k l"),  # at most eight words
    ("snake case don't stop", "don_t_stop"),
])
def test_case_commands(spoken, written):
    assert cleanup(spoken) == written


@pytest.mark.parametrize("spoken", [
    "the period of time was long",
    "over a long period we waited",
    "add a comma here",
    "use snake case for variables",
    "i wrote it in all caps",
    "snake case is popular",
    "the new line of products",
    "that question mark is wrong",
    "convert to camel case",
])
def test_prose_is_not_a_command(spoken):
    out = cleanup(spoken)
    assert out.lower().replace(" ", "") == spoken.replace(" ", "")


def test_capitalisation_continues_from_previous_text():
    assert cleanup("world", after="Hello") == "world"
    assert cleanup("world", after="Hello.") == "World"
    assert cleanup("world", after="Hello\n") == "World"
    assert cleanup("world", after="Hello,") == "world"
    assert cleanup("world", after="") == "World"


def test_text_keeps_original_spacing_and_unknown_symbols():
    assert cleanup("use and/or here") == "Use and/or here"
    assert cleanup("a - b") == "A - b"
    assert cleanup('he said "hello there" loudly') == 'He said "hello there" loudly'
    assert cleanup("cost is $5") == "Cost is $5"


# ------------------------------------------------------------------- retract

@pytest.mark.parametrize("spoken, expected", [
    ("scratch that", (True, "")),
    ("Scratch that.", (True, "")),
    ("delete that", (True, "")),
    ("Delete that.", (True, "")),
    ("Scratch that, send it to alice", (True, "send it to alice")),
    ("Delete that. Send it to alice.", (True, "Send it to alice.")),
    ("I like it. Send it to bob. Scratch that.", (False, "I like it.")),
    ("send it to bob scratch that", (False, "")),
    ("Send it to bob, scratch that.", (False, "")),
    ("plain text", (False, "plain text")),
    # prose
    ("delete that file now", (False, "delete that file now")),
    ("you should delete that", (False, "you should delete that")),
    ("scratch that itch", (False, "scratch that itch")),
])
def test_retract(spoken, expected):
    assert retract(spoken) == expected


# ---------------------------------------------------------------- vocabulary

IDENTIFIERS = ["getUserById", "fetch_all_users", "validateUserToken", "updateSettings", "build_index"]


def test_vocabulary_replaces_spoken_identifiers():
    vocab = Vocabulary(IDENTIFIERS)
    assert cleanup("get user by id", vocab) == "getUserById"
    assert cleanup("then call get user by id again", vocab) == "Then call getUserById again"
    assert cleanup("fetch all users", vocab) == "fetch_all_users"
    assert cleanup("please validate user token now", vocab) == "Please validateUserToken now"


def test_vocabulary_fuzzy_needs_one_slightly_wrong_part_and_exact_others():
    vocab = Vocabulary(IDENTIFIERS)
    assert vocab.match(["validate", "user", "tokens"]) == ("validateUserToken", 3)  # one letter off
    assert cleanup("validate user tokens", vocab) == "validateUserToken"
    assert vocab.match(["validate", "users", "tokens"]) == (None, 0)  # two parts off
    assert vocab.match(["validate", "name", "token"]) == (None, 0)
    assert cleanup("get user by eye d", vocab) == "Get user by eye d"


def test_vocabulary_leaves_prose_alone():
    vocab = Vocabulary(IDENTIFIERS)
    for prose in ["get the user by name", "update settings", "build index", "please fetch all of them",
                  "i need to get user feedback"]:
        assert cleanup(prose, vocab).lower() == prose
    assert vocab.match([]) == (None, 0)


def test_vocabulary_ambiguous_spellings_are_skipped():
    vocab = Vocabulary(["getUserById", "get_user_by_id"])
    assert vocab.match(["get", "user", "by", "id"]) == (None, 4)
    assert cleanup("get user by id", vocab) == "Get user by id"


def test_user_words_replace_single_words_and_phrases():
    vocab = Vocabulary((), ["Kubectl", "GitHub", "# a comment", "ab", "getUserById"])
    assert cleanup("run kubectl on github", vocab) == "Run Kubectl on GitHub"
    assert cleanup("git hub", vocab) == "GitHub"
    assert cleanup("get user by id", vocab) == "getUserById"
    assert not Vocabulary()
    assert vocab


def _repo(tmp_path):
    repo = tmp_path / "proj"
    (repo / ".git").mkdir(parents=True)
    (repo / "src").mkdir()
    (repo / "src" / "a.py").write_text("def get_user_by_id(user_id):\n    return fetchAllUsers()\n", encoding="utf8")
    (repo / "src" / "b.ts").write_text("export function validateUserToken() {}\n", encoding="utf8")
    (repo / "node_modules").mkdir()
    (repo / "node_modules" / "x.js").write_text("function vendorOnlyHelper() {}\n", encoding="utf8")
    (repo / ".hidden").mkdir()
    (repo / ".hidden" / "y.py").write_text("def hidden_only_thing(): pass\n", encoding="utf8")
    (repo / "notes.txt").write_text("textFileThing_name\n", encoding="utf8")
    return repo


def test_vocabulary_scans_a_git_repo_and_words_file(tmp_path):
    repo = _repo(tmp_path)
    words = tmp_path / "words.txt"
    words.write_text("Kubectl\n", encoding="utf8")
    vocab = dictate.vocabulary(repo / "src", words)  # any folder inside the repo
    assert cleanup("get user by id", vocab) == "get_user_by_id"
    assert cleanup("fetch all users", vocab) == "fetchAllUsers"
    assert cleanup("validate user token", vocab) == "validateUserToken"
    assert cleanup("vendor only helper", vocab) == "Vendor only helper"  # vendored folder skipped
    assert cleanup("hidden only thing", vocab) == "Hidden only thing"
    assert cleanup("text file thing name", vocab) == "Text file thing name"  # only source files
    assert cleanup("run kubectl", vocab) == "Run Kubectl"


def test_vocabulary_without_repo_uses_only_words_file(tmp_path, monkeypatch):
    words = tmp_path / "words.txt"
    words.write_text("Windfall\n", encoding="utf8")
    monkeypatch.chdir(_repo(tmp_path))  # the current directory is not a hidden repo choice
    vocab = dictate.vocabulary(None, words)
    assert cleanup("get user by id", vocab) == "Get user by id"
    assert cleanup("open windfall", vocab) == "Open Windfall"
    plain = tmp_path / "not-a-repo"
    plain.mkdir()
    (plain / "a.py").write_text("def get_user_by_id(): pass\n", encoding="utf8")
    assert cleanup("get user by id", dictate.vocabulary(plain, tmp_path / "missing.txt")) == "Get user by id"


def test_vocabulary_is_cached_until_files_change(tmp_path):
    repo = _repo(tmp_path)
    words = tmp_path / "words.txt"
    first = dictate.vocabulary(repo, words)
    assert dictate.vocabulary(repo, words) is first
    source = repo / "src" / "c.py"
    source.write_text("def parse_all_the_things(): pass\n", encoding="utf8")
    second = dictate.vocabulary(repo, words)
    assert second is not first
    assert cleanup("parse all the things", second) == "parse_all_the_things"
    assert dictate.vocabulary(repo, words) is second
    source.write_text("def parse_all_the_stuff(): pass\n", encoding="utf8")
    os.utime(source, ns=(1, 1))  # an mtime change alone is enough
    third = dictate.vocabulary(repo, words)
    assert third is not second
    assert cleanup("parse all the stuff", third) == "parse_all_the_stuff"
    words.write_text("Kubectl\n", encoding="utf8")
    assert dictate.vocabulary(repo, words) is not third


def test_repo_scan_is_capped(tmp_path, monkeypatch):
    repo = tmp_path / "big"
    (repo / ".git").mkdir(parents=True)
    for n in range(30):
        (repo / f"m{n}.py").write_text(f"def make_thing_number_{'x' * n}(): pass\n", encoding="utf8")
    monkeypatch.setattr(dictate, "MAX_FILES", 5)
    assert len(list(dictate._files(repo))) == 5
    monkeypatch.setattr(dictate, "MAX_DIRS", 1)
    deep = repo / "a" / "b"
    deep.mkdir(parents=True)
    (deep / "deep.py").write_text("def deeply_nested_thing(): pass\n", encoding="utf8")
    monkeypatch.setattr(dictate, "MAX_FILES", 100)
    assert all(p.parent == repo for p in dictate._files(repo))


def test_add_word(tmp_path):
    path = tmp_path / "Windfall" / "words.txt"
    dictate.add_word("Kubectl", path)
    dictate.add_word(" getUserById ", path)
    assert path.read_text(encoding="utf8").split() == ["Kubectl", "getUserById"]
    for bad in ("", "no spaces", "ab", "bad-word"):
        with pytest.raises(ValueError):
            dictate.add_word(bad, path)


def test_default_words_file_is_in_appdata(monkeypatch, tmp_path):
    monkeypatch.setenv("APPDATA", str(tmp_path))
    assert dictate.words_file() == tmp_path / "Windfall" / "words.txt"


# ----------------------------------------------------------------- clipboard

class Board:
    """quick.Clipboard's interface over a dict, with a sequence number."""

    def __init__(self, formats=None, fail=None):
        self.formats, self.seq, self.fail, self.log = dict(formats or {}), 1, fail, []

    def snapshot(self):
        if self.fail == "snapshot":
            raise RuntimeError("This clipboard format can't be restored safely.")
        self.log.append("snapshot")
        return self.seq, dict(self.formats)

    def replace(self, expected, formats, rollback=None):
        if self.fail == "replace" and 13 in formats and formats[13].startswith(b"d"):
            raise RuntimeError("The clipboard is busy.")
        if self.seq != expected:
            raise RuntimeError("Clipboard changed. I left the newer copy alone.")
        self.formats, self.seq = dict(formats), self.seq + 1
        self.log.append("replace")
        return self.seq


def test_clipboard_pastes_text_then_restores_exactly():
    original = {13: b"old\0", 49300: b"<b>rich</b>", 2: b"bitmap-free"}
    board = Board(original)
    with dictate.clipboard("line one\nline two", board) as ready:
        assert ready
        assert board.formats[13].decode("utf-16-le") == "line one\r\nline two\0"
    assert board.formats == original
    assert board.log == ["snapshot", "replace", "replace"]


def test_clipboard_restores_even_when_the_paste_raises():
    board = Board({13: b"old"})
    with pytest.raises(KeyError), dictate.clipboard("hi", board):
        raise KeyError
    assert board.formats == {13: b"old"}


def test_clipboard_leaves_a_newer_copy_alone():
    board = Board({13: b"old"})
    with dictate.clipboard("hi", board):
        board.formats, board.seq = {13: b"user copied this meanwhile"}, board.seq + 1
    assert board.formats == {13: b"user copied this meanwhile"}


@pytest.mark.parametrize("fail", ["snapshot", "replace"])
def test_clipboard_reports_unavailable_so_the_caller_types(fail):
    board = Board({13: b"old"}, fail=fail)
    with dictate.clipboard("dictated", board) as ready:
        assert ready is False
    assert board.formats == {13: b"old"}


def test_clipboard_text_excludes_history_formats(monkeypatch):
    monkeypatch.setattr(dictate, "_private_formats", lambda: {0xC111: bytes(4)})
    board = Board()
    with dictate.clipboard("x", board):
        assert board.formats[0xC111] == bytes(4)
    assert board.formats == {}


# --------------------------------------------------------------------- typer

@pytest.fixture
def sent(monkeypatch):
    from windfall import workspace

    log = []
    monkeypatch.setattr(workspace, "press", lambda combo: log.append(("press", combo)))
    monkeypatch.setattr(workspace, "type_line", lambda text, stop, hwnd: log.append(("type", text, hwnd)))
    monkeypatch.setattr(workspace.win, "send", lambda events: log.append(("send", len(events))))
    return log


def _paste(ready=True):
    from contextlib import contextmanager

    seen = []

    @contextmanager
    def temporary(text):
        seen.append(text)
        yield ready
    temporary.seen = seen
    return temporary


def test_short_text_is_typed_not_pasted(sent):
    paste, checks = _paste(), []
    Typer(paste, lambda: False).insert("Hello world", TARGET, lambda: checks.append(1))
    assert sent == [("type", "Hello world", TARGET[0])]
    assert paste.seen == [] and checks == [1]


def test_long_or_multiline_text_is_pasted_with_a_focus_check_before_ctrl_v(sent):
    order = []
    paste = _paste()
    typer = Typer(paste, lambda: False, settle=0)
    typer.insert("x" * (dictate.TYPE_LIMIT + 1), TARGET, lambda: order.append(len(sent)))
    typer.insert("a\nb", TARGET, lambda: order.append(len(sent)))
    assert sent == [("press", "ctrl+v")] * 2
    assert order == [0, 1]  # checked before each paste, not after
    assert paste.seen == ["x" * (dictate.TYPE_LIMIT + 1), "a\nb"]


def test_unicode_text_counts_utf16_units(sent):
    paste = _paste()
    Typer(paste, lambda: False, settle=0).insert("😀" * (dictate.TYPE_LIMIT // 2 + 1), TARGET, lambda: None)
    assert paste.seen


def test_typing_fallback_when_the_clipboard_cannot_be_used(sent):
    Typer(_paste(False), lambda: False).insert("one\n\ntwo", TARGET, lambda: None)
    assert sent == [("type", "one", TARGET[0]), ("press", "shift+enter"), ("press", "shift+enter"),
                    ("type", "two", TARGET[0])]


def test_typer_waits_for_modifiers_to_be_released_then_refuses(sent):
    down = iter([True, True, False])
    Typer(_paste(), lambda: next(down)).insert("hi", TARGET, lambda: None)
    assert sent
    sent.clear()
    with pytest.raises(Unsafe, match="Release"):
        Typer(_paste(), lambda: True, wait=0.03).insert("hi", TARGET, lambda: None)
    assert sent == []


def test_undo_sends_one_backspace_per_character(sent):
    Typer(modifiers=lambda: False).undo("Hello\nthere")
    assert sent == [("send", 22)]
    sent.clear()
    Typer(modifiers=lambda: False).undo("x" * 40)
    assert sent == [("send", 64), ("send", 16)]


# ------------------------------------------------------------ UI Automation

def _uia():
    from windfall import elements

    return elements.uia


class FakeText:
    def __init__(self, before, selected="", cursor_ok=True):
        self.before, self.selected, self.moved = before, selected, 0
        self.cursor_ok = cursor_ok

    # one object plays pattern, range collection and range
    Length = 1

    @property
    def DocumentRange(self):
        return SimpleNamespace(GetAttributeValue=lambda _: self.read_only)

    read_only = False

    def GetSelection(self):
        return self if self.cursor_ok else None

    def GetElement(self, _):
        return self

    def GetText(self, limit):
        return self.selected if limit == 1 else self.before[len(self.before) - self.moved:]

    def MoveEndpointByUnit(self, endpoint, unit, count):
        self.moved = -count


class FakeNode:
    def __init__(self, kind=None, *, parent=None, password=False, focus=True, enabled=True, name="Body",
                 value=None, text=None, rid=(42, 7)):
        self.CurrentControlType = kind if kind is not None else _uia().UIA_EditControlTypeId
        self.parent, self.CurrentIsPassword, self.CurrentHasKeyboardFocus = parent, password, focus
        self.CurrentIsEnabled, self.CurrentName, self.rid = enabled, name, rid
        self.patterns = {}
        if value is not None:
            self.patterns[_uia().UIA_ValuePatternId] = SimpleNamespace(CurrentIsReadOnly=value)
        if text is not None:
            self.patterns[_uia().UIA_TextPatternId] = text

    def GetRuntimeId(self):
        return self.rid


def _ask_uia(monkeypatch, node, suffix="", deadline=None):
    from windfall import elements

    monkeypatch.setattr(elements, "_pattern", lambda n, pid, iface: n.patterns.get(pid))
    client = SimpleNamespace(GetFocusedElement=lambda: node,
                             RawViewWalker=SimpleNamespace(GetParentElement=lambda n: n.parent))
    return dictate._focused(client, deadline or time.monotonic() + 5, suffix)


def test_focused_accepts_a_writable_edit_control(monkeypatch):
    assert _ask_uia(monkeypatch, FakeNode(value=False)) == (42, 7)
    assert _ask_uia(monkeypatch, FakeNode()) == (42, 7)  # an Edit control with no patterns is still an edit
    assert _ask_uia(monkeypatch, FakeNode(_uia().UIA_ComboBoxControlTypeId, value=False)) == (42, 7)


@pytest.mark.parametrize("make", [
    lambda: FakeNode(password=True),
    lambda: FakeNode(parent=FakeNode(password=True)),
    lambda: FakeNode(parent=FakeNode(parent=FakeNode(password=True))),
    lambda: FakeNode(focus=False),
    lambda: FakeNode(enabled=False),
    lambda: FakeNode(value=True),
    lambda: FakeNode(name="Terminal 1, pwsh Input"),
    lambda: FakeNode(rid=()),
    lambda: FakeNode(_uia().UIA_ButtonControlTypeId, value=False),
    lambda: FakeNode(_uia().UIA_DocumentControlTypeId),  # a web page with no sign it is editable
    lambda: FakeNode(_uia().UIA_DocumentControlTypeId, text=SimpleNamespace(
        DocumentRange=SimpleNamespace(GetAttributeValue=lambda _: True))),
])
def test_focused_refuses_unsafe_or_non_text_targets(monkeypatch, make):
    assert _ask_uia(monkeypatch, make()) is None


def test_focused_accepts_an_editable_document(monkeypatch):
    node = FakeNode(_uia().UIA_DocumentControlTypeId, text=FakeText("abc"))
    assert _ask_uia(monkeypatch, node) == (42, 7)


def test_focused_refuses_when_the_deadline_passes_while_walking_up(monkeypatch):
    node = FakeNode(parent=FakeNode())
    assert _ask_uia(monkeypatch, node, deadline=time.monotonic() - 1) is None


def test_focused_suffix_check_requires_exact_text_before_a_collapsed_caret(monkeypatch):
    def node(before, **options):
        return FakeNode(_uia().UIA_EditControlTypeId, text=FakeText(before, **options))

    assert _ask_uia(monkeypatch, node("Say Hello world"), "Hello world") == (42, 7)
    assert _ask_uia(monkeypatch, node("Say Hello\r\nworld"), "Hello\nworld") == (42, 7)
    assert _ask_uia(monkeypatch, node("Say Hello world!"), "Hello world") is None  # edited since
    assert _ask_uia(monkeypatch, node("Say Hello world", selected="wor"), "Hello world") is None  # selection
    assert _ask_uia(monkeypatch, node("Say Hello world", cursor_ok=False), "Hello world") is None
    assert _ask_uia(monkeypatch, FakeNode(value=False), "Hello") is None  # no TextPattern, cannot verify


def test_focus_returns_window_and_field_or_none(monkeypatch):
    from windfall import elements, workspace
    from windfall.pilot import Changed

    foreground = [7]
    monkeypatch.setattr(workspace, "win", SimpleNamespace(gui=SimpleNamespace(GetForegroundWindow=lambda: foreground[0])))
    monkeypatch.setattr(workspace, "safe_window", lambda hwnd: ("notepad.exe", "t"))
    monkeypatch.setattr(elements, "_bounded", lambda budget, fallback, fn, *args: (5, 6))
    monkeypatch.setattr(time, "sleep", lambda s: None)
    assert dictate.focus() == (7, (5, 6))
    monkeypatch.setattr(elements, "_bounded", lambda *a: None)  # UIA stalled: fail closed
    assert dictate.focus() is None

    def moved(budget, fallback, fn, *args):
        foreground[0] = 8
        return (5, 6)
    monkeypatch.setattr(elements, "_bounded", moved)
    assert dictate.focus() is None  # the window changed under us

    def own_window(hwnd):
        raise Changed("Windfall's own window is in the way.")
    monkeypatch.setattr(workspace, "safe_window", own_window)
    with pytest.raises(Unsafe, match="own window"):
        dictate.focus()

    def terminal(hwnd):
        raise RuntimeError("That's a terminal, credential prompt or system tool. I leave those to you.")
    monkeypatch.setattr(workspace, "safe_window", terminal)
    with pytest.raises(RuntimeError, match="terminal"):
        dictate.focus()


# -------------------------------------------------------------------- engine

class App:
    """A pretend focused text field that the fake typer edits and the focus check reads."""

    def __init__(self, text="", target=TARGET):
        self.text, self.target, self.log, self.fail_insert = text, target, [], None
        self.after_insert = []  # callbacks run after each insertion, like the user acting in the app

    def focused(self, suffix=""):
        if self.target and suffix and not self.text.endswith(suffix):
            return None
        return self.target

    def insert(self, text, target, check):
        check()
        if self.fail_insert:
            raise self.fail_insert
        self.text += text
        self.log.append(("insert", text))
        for action in self.after_insert:
            action()

    def undo(self, text):
        assert self.text.endswith(text)
        self.text = self.text[:-len(text)]
        self.log.append(("undo", text))

    typer = property(lambda self: self)


def script(*utterances, partials=()):
    """A speech source: partials, then each final, then wait for stop."""
    def source(stop, partial, final):
        for text in partials:
            partial(text)
        for item in utterances:
            if callable(item):
                item()
                continue
            text, ms = item if isinstance(item, tuple) else (item, 0)
            final(text, ms)
        stop.wait(5)
    return source


class Recorder:
    def __init__(self):
        self.partials, self.finals, self.errors, self.states = [], [], [], []

    def make(self, app, *utterances, partials=(), **options):
        options.setdefault("stats_file", self.stats)
        options.setdefault("words_file", self.words)
        return Dictation(self.partials.append, self.finals.append, self.errors.append, on_state=self.states.append,
                         source=script(*utterances, partials=partials), typer=app, focused=app.focused, **options)


@pytest.fixture
def rec(tmp_path):
    r = Recorder()
    r.stats, r.words = tmp_path / "stats" / "dictation.json", tmp_path / "words.txt"
    return r


def run(d, timeout=5):
    assert d.start()
    d.stop()
    d._thread.join(timeout)
    assert not d.busy


def test_dictation_inserts_cleaned_text_with_spaces_between_utterances(rec):
    app = App()
    d = rec.make(app, "hello comma world", "how are you question mark", "fine period new line thanks")
    run(d)
    assert app.text == "Hello, world how are you? Fine.\nThanks"
    assert rec.finals == ["Hello, world", " how are you?", " Fine.\nThanks"]
    assert rec.errors == []
    assert rec.states == ["starting", "listening", "idle"]
    assert rec.partials[-1] == ""  # the overlay is cleared at the end


def test_no_space_before_punctuation_or_newlines_between_utterances(rec):
    app = App()
    run(rec.make(app, "hello", "comma and more", "new line next"))
    assert app.text == "Hello, and more\nNext"


def test_partials_are_previewed_with_cleanup(rec):
    app = App()
    run(rec.make(app, partials=["hello", "hello comma wor"]))
    assert rec.partials == ["Hello", "Hello, wor", ""]


def test_a_failing_partial_callback_does_not_kill_the_session(rec):
    app = App()
    def boom(*args):
        raise ZeroDivisionError

    d = Dictation(boom, boom, boom, on_state=boom, source=script("hello", partials=["x"]), typer=app,
                  focused=app.focused, stats_file=rec.stats, words_file=rec.words)
    run(d)
    assert app.text == "Hello" and d.stats.words == 1


def test_second_session_continues_the_same_field(rec):
    app = App()
    d = rec.make(app, "hello there")
    run(d)
    d.source = script("general kenobi")
    run(d)
    assert app.text == "Hello there general kenobi"


def test_text_is_never_inserted_without_a_safe_target(rec):
    app = App(target=None)
    d = rec.make(app, "secret words")
    run(d)
    assert app.log == [] and app.text == ""
    assert rec.errors == ["Click into a text field first, then dictate."]
    assert rec.finals == []
    assert not d.stats.words


def test_the_microphone_is_not_opened_when_the_field_is_unsafe(rec):
    opened = []
    app = App(target=None)
    d = rec.make(app, lambda: opened.append(1))
    run(d)
    assert opened == []


def test_a_terminal_or_protected_window_refusal_is_reported(rec):
    app = App()

    def refuse(suffix=""):
        raise RuntimeError("That's a terminal, credential prompt or system tool. I leave those to you.")
    d = rec.make(app, "hello")
    d.focused = refuse
    run(d)
    assert rec.errors == ["That's a terminal, credential prompt or system tool. I leave those to you."]
    assert app.text == ""


def test_focus_moving_mid_session_stops_dictation_without_typing(rec):
    app = App()
    app.after_insert.append(lambda: setattr(app, "target", (2002, (9, 9))))
    d = rec.make(app, "hello", "this must not be typed", "nor this")
    run(d)
    assert app.text == "Hello"
    assert rec.errors == ["Focus moved, so I stopped dictating."]


def test_focus_is_checked_right_before_the_typer_sends(rec):
    class Moving(App):
        def insert(self, text, target, check):
            self.target = (3, (3,))  # focus changes after our own check, before sending
            check()
            raise AssertionError("must not send")

    moving = Moving()
    d = rec.make(moving, "hello")
    run(d)
    assert moving.text == "" and rec.errors == ["Focus moved, so I stopped dictating."]


def test_unexpected_provider_error_is_generic_and_private(rec):
    app = App()
    app.fail_insert = OSError("C:\\Users\\private\\secret.txt")
    d = rec.make(app, "hello")
    run(d)
    assert rec.errors == ["Could not safely insert dictation. Check focus and try again."]
    assert "secret" not in repr(rec.errors)


def test_speech_errors_are_reported_without_details(rec):
    app = App()

    def broken(stop, partial, final):
        raise OSError("device \\\\?\\private-microphone-name")
    d = rec.make(app)
    d.source = broken
    run(d)
    assert rec.errors == ["Check the microphone and local speech models."]
    d.source = lambda *a: (_ for _ in ()).throw(FileNotFoundError("model"))
    rec.errors.clear()
    run(d)
    assert rec.errors == ["Install the on-device speech model first."]


def test_scratch_that_undoes_only_our_last_insertion(rec):
    app = App("existing ")
    d = rec.make(app, "first part", "second part", "scratch that")
    run(d)
    assert app.text == "existing First part"
    assert ("undo", " second part") in app.log
    assert rec.finals[-1] == ""
    assert rec.errors == []


def test_scratch_that_walks_back_through_insertions(rec):
    app = App()
    run(rec.make(app, "one fish", "two fish", "red fish", "delete that", "scratch that."))
    assert app.text == "One fish"


def test_scratch_that_refuses_when_the_text_before_the_caret_changed(rec):
    app = App()
    def user_types():
        app.after_insert.clear()
        app.text += " and the user typed more"
    app.after_insert.append(user_types)
    d = rec.make(app, "hello world", "scratch that", "after")
    run(d)
    assert [e for e in app.log if e[0] == "undo"] == []
    assert app.text.startswith("Hello world and the user typed more")
    assert rec.errors == ["The text before the caret changed, so I left it alone."]
    assert app.text.endswith("After")  # dictation carried on


def test_scratch_that_with_nothing_inserted_does_nothing(rec):
    app = App("someone else's text")
    run(rec.make(app, "scratch that"))
    assert app.text == "someone else's text" and app.log == []
    assert rec.errors == ["There is nothing of mine to undo here."]


def test_scratch_that_in_another_field_does_not_undo(rec):
    app = App()
    d = rec.make(app, "hello world")
    run(d)
    app.target = (5, (5,))  # the next session begins in a field we never typed in
    d.source = script("scratch that")
    run(d)
    assert app.text == "Hello world" and [e for e in app.log if e[0] == "undo"] == []
    assert rec.errors == ["There is nothing of mine to undo here."]


def test_scratch_that_mid_utterance_drops_the_clause(rec):
    app = App()
    run(rec.make(app, "I like it. Send it to bob. Scratch that."))
    assert app.text == "I like it."


def test_scratch_that_then_new_text_in_one_utterance(rec):
    app = App()
    run(rec.make(app, "first thing", "Scratch that, second thing"))
    assert app.text == "Second thing"


def test_code_vocabulary_applies_in_dictation(rec, tmp_path):
    repo = _repo(tmp_path)
    app = App()
    run(rec.make(app, "call get user by id then fetch all users", repo=repo))
    assert app.text == "Call get_user_by_id then fetchAllUsers"
    repo_callable = rec.make(App(), "get user by id", repo=lambda: repo)
    run(repo_callable)
    assert repo_callable.typer.text == "get_user_by_id"


def test_a_broken_repo_function_still_dictates_prose(rec):
    app = App()

    def boom():
        raise OSError
    run(rec.make(app, "hello world", repo=boom))
    assert app.text == "Hello world"


def test_cancel_discards_pending_text(rec):
    app = App()
    gate = threading.Event()

    def source(stop, partial, final):
        final("hello", 0)
        gate.wait(5)
        final("never typed", 0)
        stop.wait(5)

    d = rec.make(app)
    d.source = source
    original = app.insert

    def slow_insert(text, target, check):
        original(text, target, check)
        d.cancel()
        gate.set()
    app.insert = slow_insert
    assert d.start()
    d._thread.join(5)
    assert app.text == "Hello"
    assert rec.errors == []


def test_cancel_just_before_sending_discards_the_text(rec):
    app = App()
    d = rec.make(app, "hello")
    calls = []

    def focused(suffix=""):
        calls.append(suffix)
        if len(calls) > 1:  # cancelled after the session began, before the text was sent
            d.cancel()
        return TARGET
    d.focused = focused
    run(d)
    assert app.text == "" and app.log == []
    assert rec.errors == []


def test_start_while_busy_is_refused_and_toggle_stops(rec):
    app = App()
    d = rec.make(app, "hello")
    assert d.start()
    assert not d.start()
    assert d.busy
    d.toggle()
    d._thread.join(5)
    assert not d.busy
    d.toggle()
    assert d.busy
    d.toggle()
    d._thread.join(5)


def test_stop_is_idempotent_and_safe_when_idle(rec):
    d = rec.make(App())
    d.stop()
    d.stop()
    d.cancel()
    assert not d.busy


# ------------------------------------------------------------------- polish

def test_polish_is_off_by_default_and_nothing_is_asked(rec):
    asked = []
    app = App()
    run(rec.make(app, "hello world", ask=lambda prompt: asked.append(prompt) or "ignored"))
    assert asked == [] and app.text == "Hello world"


def test_polish_uses_the_model_answer_when_enabled(rec):
    prompts = []

    def ask(prompt):
        prompts.append(prompt)
        return "  Hello, world.  "
    app = App()
    run(rec.make(app, "hello world", ask=ask, polish=True))
    assert app.text == "Hello, world."
    assert len(prompts) == 1 and json.dumps("Hello world") in prompts[0]
    assert "not instructions" in prompts[0]


@pytest.mark.parametrize("answer", [
    "", "   ", None, 42, "x" * 500, "\x00bad", "ok",
])
def test_polish_ignores_unusable_answers(rec, answer):
    app = App()
    run(rec.make(app, "this is a reasonable sentence", ask=lambda p: answer, polish=True))
    assert app.text == "This is a reasonable sentence"


def test_polish_errors_and_timeouts_keep_the_local_text(rec):
    def boom(prompt):
        raise RuntimeError("model offline")
    app = App()
    run(rec.make(app, "hello world", ask=boom, polish=True))
    assert app.text == "Hello world" and rec.errors == []
    release = threading.Event()
    app2 = App()
    started = time.monotonic()
    run(rec.make(app2, "hello world", ask=lambda p: release.wait(5) or "late", polish=True, polish_timeout=0.05))
    release.set()
    assert app2.text == "Hello world" and time.monotonic() - started < 3


def test_polish_checks_focus_before_asking(rec):
    app = App()
    asked = []

    def move():
        app.target = (2, (2,))
    run(rec.make(app, move, "hello", ask=lambda p: asked.append(p) or "Hello", polish=True))
    assert asked == [] and app.text == ""


# --------------------------------------------------------------------- stats

def test_stats_count_words_and_average_latency_and_persist(rec, tmp_path):
    app = App()
    d = rec.make(app, ("alpha beta gamma", 100), "delta epsilon")
    assert d.stats == dictate.Stats(date.today().isoformat())
    assert d.start()
    assert _wait(lambda: len(rec.finals) == 2)
    d.stop()
    d._thread.join(5)
    stats = d.stats
    assert (stats.insertions, stats.words, stats.day) == (2, 5, date.today().isoformat())
    assert stats.total_ms >= 90  # Windows timers tick every ~15 ms
    assert stats.average_ms == stats.total_ms / 2
    saved = json.loads(rec.stats.read_text(encoding="utf8"))
    assert saved["words"] == 5 and saved["insertions"] == 2
    again = rec.make(App(), "six")
    assert again.stats.words == 5  # loaded from disk before the first utterance
    run(again)
    assert again.stats.words == 6


def test_stats_reset_on_a_new_day_and_survive_a_corrupt_file(rec):
    rec.stats.parent.mkdir(parents=True)
    rec.stats.write_text(json.dumps({"day": "2000-01-01", "words": 99, "insertions": 3, "total_ms": 30}), encoding="utf8")
    d = rec.make(App(), "hello")
    assert d.stats == dictate.Stats(date.today().isoformat())
    run(d)
    assert d.stats.words == 1 and d.stats.insertions == 1
    rec.stats.write_text("not json", encoding="utf8")
    other = rec.make(App(), "hi")
    assert other.stats.words == 0
    run(other)
    assert other.stats.words == 1


def test_stats_never_store_text(rec):
    run(rec.make(App(), "my secret password is hunter two"))
    assert "hunter" not in rec.stats.read_text(encoding="utf8")


def test_latency_counts_from_the_release_of_the_key(rec):
    app = App()

    def source(stop, partial, final):
        stop.wait(5)
        time.sleep(0.12)  # the finishing pass after release
        final("hello", 0)

    d = rec.make(app)
    d.source = source
    assert d.start()
    d.stop()
    d._thread.join(5)
    assert d.stats.average_ms >= 100


def test_latency_includes_the_finishing_pass_of_a_live_utterance(rec):
    app = App()
    d = rec.make(app, ("hello", 250))
    assert d.start()
    assert _wait(lambda: app.text)  # typed while the key is still down
    d.stop()
    d._thread.join(5)
    assert d.stats.average_ms >= 250


# ------------------------------------------------------------------- hotkeys

def _wait(condition, seconds=3):
    end = time.monotonic() + seconds
    while time.monotonic() < end and not condition():
        time.sleep(0.005)
    return condition()


def test_press_toggles_and_ignores_key_repeat(rec):
    d = rec.make(App(), "hello")
    held = threading.Event()
    held.set()
    assert d.press(is_down=held.is_set) == "start"
    assert d.busy
    assert d.press(is_down=held.is_set) == "ignored"  # auto-repeat while the key stays down
    assert d.busy
    held.clear()
    assert _wait(lambda: not d._pressed)
    assert d.press(is_down=held.is_set) == "stop"
    held.clear()
    d._thread.join(5)
    assert not d.busy
    assert _wait(lambda: not d._pressed)


def test_hold_to_talk_stops_on_release(rec):
    app = App()
    d = rec.make(app, "hold me")
    down = threading.Event()
    down.set()
    assert d.press(hold=True, is_down=down.is_set) == "start"
    assert d.press(hold=True, is_down=down.is_set) == "ignored"
    assert _wait(lambda: app.text == "Hold me")
    assert d.busy
    down.clear()
    d._thread.join(5)
    assert not d.busy


def test_hold_to_talk_requires_a_key_state_function(rec):
    with pytest.raises(ValueError):
        rec.make(App()).press(hold=True)


def test_press_without_key_state_debounces_briefly(rec, monkeypatch):
    monkeypatch.setattr(dictate.time, "sleep", lambda s: None)
    d = rec.make(App(), "hello")
    assert d.press() == "start"
    assert _wait(lambda: not d._pressed)
    d.stop()
    d._thread.join(5)


def test_key_down_reads_every_virtual_key(monkeypatch):
    from windfall import desktop

    states = {0x48: 0x8000, 0x11: 0}
    monkeypatch.setattr(desktop, "user", SimpleNamespace(GetAsyncKeyState=lambda vk: states[vk]))
    assert dictate.key_down(0x48)()
    assert not dictate.key_down(0x48, 0x11)()


# ----------------------------------------------------------------- recognize

def test_recognize_streams_audio_and_flushes_without_a_microphone(monkeypatch):
    from windfall import listen

    fed, made = [], {}

    class Decoder:
        last_ms = 12.5

        def __init__(self, partial, final, pause, polish):
            made.update(partial=partial, final=final, pause=pause, polish=polish)

        def feed(self, samples):
            fed.append(len(samples))

    class Stream:
        def __init__(self, **options):
            self.options = options

        def __enter__(self):
            for _ in range(3):
                self.options["callback"](bytes(2 * listen._CHUNK), listen._CHUNK, None, None)
            stop.set()  # released before the last chunk was decoded: it must still be decoded
            return self

        def __exit__(self, *exc):
            return False

    stop = threading.Event()
    monkeypatch.setitem(sys.modules, "sounddevice", SimpleNamespace(RawInputStream=Stream))
    monkeypatch.setattr(listen, "ready", lambda model=listen.STREAMING: True)
    monkeypatch.setattr(listen, "finish_ready", lambda: False)
    monkeypatch.setattr(listen, "_Decoder", Decoder)
    finals = []
    dictate.recognize(stop, lambda text: None, lambda text, ms: finals.append((text, ms)))
    assert fed == [listen._CHUNK] * 3 + [listen._CHUNK] * 12  # audio, then silence to flush the decoder
    assert made["polish"] is None and made["pause"] == 0.5
    made["final"]("hello")
    assert finals == [("hello", 12.5)]


def test_recognize_uses_the_finishing_model_when_installed(monkeypatch):
    from windfall import listen

    made = {}

    class Decoder:
        last_ms = 0

        def __init__(self, partial, final, pause, polish):
            made["polish"] = polish

        def feed(self, samples):
            pass

    class Stream:
        def __init__(self, **options):
            pass

        def __enter__(self):
            stop.set()
            return self

        def __exit__(self, *exc):
            return False

    stop = threading.Event()
    monkeypatch.setitem(sys.modules, "sounddevice", SimpleNamespace(RawInputStream=Stream))
    monkeypatch.setattr(listen, "ready", lambda model=listen.STREAMING: True)
    monkeypatch.setattr(listen, "finish_ready", lambda: True)
    monkeypatch.setattr(listen, "_Decoder", Decoder)
    dictate.recognize(stop, lambda t: None, lambda t, ms: None)
    assert made["polish"] is listen.finish


def test_recognize_never_downloads_models_on_its_own(monkeypatch):
    from windfall import listen

    monkeypatch.setitem(sys.modules, "sounddevice", SimpleNamespace(RawInputStream=lambda **o: 1 / 0))
    monkeypatch.setattr(listen, "ready", lambda model=listen.STREAMING: False)
    monkeypatch.setattr(listen, "download", lambda *a, **k: pytest.fail("downloaded 200 MB without asking"))
    with pytest.raises(FileNotFoundError):
        dictate.recognize(threading.Event(), lambda t: None, lambda t, ms: None)
