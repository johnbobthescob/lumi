"""Regression tests for reliability fixes across voice, automation, browser, and services."""

import datetime as dt
import json
import threading
import time
from array import array
from unittest.mock import Mock

from PIL import Image

from windfall import (
    agents,
    browser,
    cards,
    config,
    dictate,
    heartbeat,
    instant,
    knowledge,
    lanes,
    launcher,
    mcp,
    pilot,
    quick,
    repos,
    resume,
    talk,
    tasks,
)
from windfall.workspace import View


def test_lanes_is_stop_does_not_kill_normal_commands():
    for phrase in (
        "stop the video",
        "cancel the subscription",
        "cancel my order",
        "stop scrolling and click settings",
        "cancel that meeting",
    ):
        assert not lanes.is_stop(phrase), phrase
    for phrase in ("stop", "Stop.", "stop now", "stop please", "cancel", "cancel that", "stop, stop"):
        assert lanes.is_stop(phrase), phrase


def test_lanes_thread_safe_remove_and_clear():
    group = lanes.Lanes(browser=True)
    t1 = Mock(stop=threading.Event())
    t2 = Mock(stop=threading.Event())
    group.start("Blue", t1)
    group.start("Orange", t2)
    group.set()
    assert t1.stop.is_set() and t2.stop.is_set()
    removed = group.remove("Orange")
    assert removed is not None and removed.name == "Orange"
    left = group.clear()
    assert len(left) == 1 and left[0].name == "Blue"
    assert group.latest is None


def test_browser_go_surfaces_navigation_error():
    class StubBrowser:
        def call(self, method, **params):
            return {"errorText": "net::ERR_NAME_NOT_RESOLVED"}

    desk = browser.BrowserDesk(browser=StubBrowser())
    desk.target = "t1"
    view = View(Image.new("RGB", (960, 540)), (0, 0, 960, 540), 0, "x", {}, {})
    try:
        desk.execute(view, pilot.Action("go", text="https://invalid.example"), "", threading.Event())
        raise AssertionError("expected RuntimeError")
    except RuntimeError as exc:
        assert "ERR_NAME_NOT_RESOLVED" in str(exc)


def test_instant_keys_validation_and_polite_type():
    view = View(Image.new("RGB", (960, 540)), (0, 0, 1920, 1080), 0, "x", {}, {})
    # UI button phrases must not be intercepted as bogus key chords
    assert instant.match("press the submit button", view, find=lambda _: None) is None
    assert instant.match("hit send", view, find=lambda _: None) is None
    assert instant.match("tap play", view, find=lambda _: None) is None
    # "press ctrl and c" now works
    res = instant.match("press ctrl and c", view, find=lambda _: None)
    assert res is not None and res[1] == {"do": "key", "keys": "ctrl+c"}
    # Polite phrasing around type/write strips politeness instead of typing it
    res = instant.match("type hello world please", view, find=lambda _: None)
    assert res is not None and res[1] == {"do": "type", "text": "hello world"}
    res = instant.match("please type Hello World", view, find=lambda _: None)
    assert res is not None and res[1] == {"do": "type", "text": "Hello World"}
    res = instant.match("write cats and dogs", view, find=lambda _: None)
    assert res is not None and res[1] == {"do": "type", "text": "cats and dogs"}


def test_instant_repeat_scroll_bounds_checked():
    big = View(Image.new("RGB", (1440, 900)), (0, 0, 1440, 900), 0, "x", {}, {})
    small = View(Image.new("RGB", (640, 480)), (0, 0, 640, 480), 0, "x", {}, {})
    instant.match("scroll down", big, find=lambda _: None, pointer=(1200, 800), now=50.0)
    again = instant.match("again", small, find=lambda _: None, pointer=None, now=52.0)
    assert again is not None
    assert again[1]["x"] == 320 and again[1]["y"] == 240


def test_browser_press_punctuation_vk_codes_and_shifted_key():
    calls = []

    class StubBrowser:
        def call(self, method, **params):
            calls.append((method, params))
            return {}

    desk = browser.BrowserDesk(browser=StubBrowser())
    desk.press("ctrl+-")
    assert calls[0][1]["windowsVirtualKeyCode"] == 0xBD
    assert calls[0][1]["key"] == "-"
    calls.clear()
    desk.press("ctrl+=")
    assert calls[0][1]["windowsVirtualKeyCode"] == 0xBB
    calls.clear()
    desk.press("shift+a")
    assert calls[0][1]["key"] == "A"
    assert calls[0][1]["text"] == "A"


def test_browser_close_tab_tolerates_none_ws():
    closed = []
    b = browser.Browser()
    b.tab = {"id": "tab-1"}
    b.ws = None
    b.http = lambda path, **kw: closed.append(path)
    b.close_tab()
    assert closed == ["/json/close/tab-1"] and b.tab is None


def test_talk_is_echo_expires_after_playback_finishes(monkeypatch):
    now = time.monotonic()
    monkeypatch.setattr(talk, "_spoken", [(now - 5.0, set(talk._words("I opened your tab.")))])
    monkeypatch.setattr(talk, "_finished_at", [now - 4.0])
    assert not talk.is_echo("I opened your tab")
    monkeypatch.setattr(talk, "_finished_at", [now - 0.5])
    assert talk.is_echo("I opened your tab")


def test_dictate_recognize_flushes_pending_words_on_stop(monkeypatch):
    import sys
    import types

    class FakeStream:
        def __init__(self, **kw):
            self.cb = kw["callback"]

        def __enter__(self):
            self.cb(b"\x00\x00" * 1600, 1600, None, None)
            return self

        def __exit__(self, *a):
            pass

    class FakeDecoder:
        def __init__(self, on_partial, on_final, pause, polish=None):
            self.previous = ""
            self.heard = array("h")
            self.start = 0
            self.last_ms = 12.0

        def feed(self, samples):
            if not self.previous:
                self.previous = "hello world"
                self.heard.extend([100] * 160)

        def finished(self, text, heard):
            return text + "!"

    stop = threading.Event()
    stop.set()
    finals = []
    fake_sd = types.SimpleNamespace(RawInputStream=FakeStream)
    monkeypatch.setitem(sys.modules, "sounddevice", fake_sd)
    monkeypatch.setattr(dictate.listen, "ready", lambda *a: True)
    monkeypatch.setattr(dictate.listen, "finish_ready", lambda: False)
    monkeypatch.setattr(dictate.listen, "_Decoder", FakeDecoder)
    dictate.recognize(stop, lambda _: None, lambda t, ms: finals.append((t, ms)))
    assert finals == [("hello world!", 12.0)]


def test_launcher_refreshes_soon_after_boot_and_backs_off_on_failure(monkeypatch):
    monkeypatch.setattr(launcher, "_apps", [])
    monkeypatch.setattr(launcher, "_loaded", None)
    monkeypatch.setattr(launcher, "_failed_at", None)
    calls = []

    def fail_read():
        calls.append(1)
        raise OSError("blocked")

    monkeypatch.setattr(launcher, "_read", fail_read)
    monkeypatch.setattr(launcher.time, "monotonic", lambda: 15.0)  # 15 s after boot (< REFRESH=600)
    assert launcher.find("Spotify") is None
    assert len(calls) == 1
    # Backed off on immediate retry
    assert launcher.find("Spotify") is None
    assert len(calls) == 1


def test_heartbeat_parse_skips_invalid_date():
    standing, timed = heartbeat.parse(
        "- 2026-02-30 09:00: impossible date\n- 2026-12-24 09:00: valid date\n- standing item\n"
    )
    assert standing == ["standing item"]
    assert len(timed) == 1 and timed[0][4] == "valid date"


def test_cards_unfences_json_and_recovers_bad_snooze(tmp_path, monkeypatch):
    monkeypatch.setattr(cards, "path", lambda: tmp_path / "cards.json")
    out = cards._ask(lambda _: '```json\n{"candidates": [{"title": "A"}]}\n```', "p", {}, "candidates")
    assert out == [{"title": "A"}]
    row = {
        "title": "Test",
        "sources": ["x"],
        "state": "snoozed",
        "until": "not-a-date",
        "body": "b",
        "run_prompt": "r",
        "button": "Go",
        "review": "rev",
        "kind": "task",
    }
    row["id"] = cards._identity(row)
    (tmp_path / "cards.json").write_text(json.dumps([row]), encoding="utf-8")
    active = cards.active()
    assert len(active) == 1 and active[0]["state"] == "active"


def test_knowledge_trim_decision_and_fenced_update(tmp_path, monkeypatch):
    monkeypatch.setattr(knowledge, "folder", lambda: tmp_path / "knowledge")
    big = "2026-12-18 — New\n" + (knowledge.HISTORY + "2026-01-01\n" + ("x" * 1200)) * 5
    trimmed = knowledge._trim_decision(big)
    assert len(trimmed.encode("utf-8")) <= knowledge.MAX_BYTES
    assert trimmed.startswith("2026-12-18 — New")
    # Corrections queue caps gracefully
    for i in range(60):
        knowledge.correct(f"fact {i} " + ("a" * 120))
    assert len(knowledge.pending().encode("utf-8")) <= knowledge.MAX_BYTES
    # Fenced JSON answer works in update()
    ok = knowledge.update(
        lambda _: '```json\n[{"op":"create","path":"projects/demo.md","content":"# Demo"}]\n```',
        "worked on demo",
    )
    assert ok and "projects/demo.md" in knowledge.read_notes()


def test_config_shortcut_without_spaces():
    assert config.resolve("shortcut", "Ctrl+Alt+K") == ("shortcut", "Ctrl + Alt + K")
    assert config.resolve("shortcut", "Alt+Space") == ("shortcut", "Alt + Space")


def test_resume_editor_folder_handles_null_last_active_window(tmp_path, monkeypatch):
    proj = tmp_path / "skydive"
    proj.mkdir()
    app_data = tmp_path / "appdata"
    storage = app_data / "Code" / "User" / "globalStorage" / "storage.json"
    storage.parent.mkdir(parents=True)
    storage.write_text(
        json.dumps(
            {
                "profileAssociations": {"workspaces": {}},
                "windowsState": {
                    "lastActiveWindow": None,
                    "openedWindows": [{"folder": proj.as_uri()}],
                },
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv("APPDATA", str(app_data))
    assert resume._editor_folder("code.exe", "app.py - skydive - Visual Studio Code") == str(proj)


def test_repos_preserves_github_fields_on_transient_failure(tmp_path, monkeypatch):
    prev = {"path": str(tmp_path.absolute()), "branch": "main", "dirty": 0, "runs": [("CI", "success")], "reviews": [7]}
    monkeypatch.setattr(repos, "_run", lambda repo, *args: "# branch.head main\0" if args[0] == "git" and args[1] == "status" else None)
    row = repos.status(tmp_path, github=True, previous=prev, gh_ready=False)
    assert row["runs"] == [("CI", "success")] and row["reviews"] == [7]


def test_agents_toml_bom_and_no_trailing_newline(tmp_path):
    cfg = tmp_path / "config.toml"
    agents.toml_edit(cfg, "notify", 'notify = ["echo"]\n', apply=True)
    # Strip trailing newline and prepend UTF-8 BOM as Windows editors do
    raw = cfg.read_bytes().rstrip(b"\r\n")
    cfg.write_bytes(b"\xef\xbb\xbf" + raw)
    assert agents.toml_edit(cfg, "notify", None, check=True) is True
    agents.toml_edit(cfg, "notify", None, apply=True)
    assert agents.toml_edit(cfg, "notify", None, check=True) is False


def test_quick_read_only_action_does_not_report_last_wrote():
    ctx = quick.Context(1, 2, (3,), "code.exe", "old title", "Editor", "edit", True, "hello", "hello", 0)
    q = quick.Quick(lambda _: "An explanation")
    q._undo = (ctx, "prev")
    out = q.execute(quick.Action("explain"), ctx)
    assert out == "An explanation"
    assert q.can_undo is True
    assert q.last_wrote is False


def test_mcp_task_status_tool(monkeypatch):
    seen = []
    monkeypatch.setattr(mcp, "request", lambda path, data=None: (seen.append((path, data)) or {"status": "done"}))
    res = mcp.call("windfall_task_status", {"id": "abc123"})
    assert res == {"status": "done"} and seen == [("/task/abc123", None)]


def test_tasks_requeue(tmp_path, monkeypatch):
    monkeypatch.setattr(tasks, "path", lambda: tmp_path / "tasks.json")
    row = tasks.add("do a thing", lane="Blue")
    assert tasks.start(row["id"])["state"] == "running"
    assert tasks.requeue(row["id"])["state"] == "queued"
    assert tasks.next_for("Blue", dt.datetime.now() + dt.timedelta(seconds=5))["id"] == row["id"]


def test_extras_cards_and_knowledge_stamp_keys():
    from windfall.extras import CARDS_EVERY, KNOWLEDGE_EVERY, Extras

    class FakeOwner(Extras):
        def __init__(self):
            self.extra_stamps = {}
            self.job_running = False
            self.submitted = []

        class _Jobs:
            def __init__(self, out):
                self.out = out

            def submit(self, fn):
                self.out.append(fn)

        @property
        def jobs(self):
            return self._Jobs(self.submitted)

    owner = FakeOwner()
    assert owner.due("cards", CARDS_EVERY)
    owner.background("Ready cards", lambda: None, stamp_key="cards")
    assert not owner.due("cards", CARDS_EVERY)
    owner.job_running = False
    assert owner.due("knowledge", KNOWLEDGE_EVERY)
    owner.background("Knowledge", lambda: None, stamp_key="knowledge")
    assert not owner.due("knowledge", KNOWLEDGE_EVERY)


def test_wispr_latest_dictation_waits_while_transcribing_long_utterance(tmp_path, monkeypatch):
    import sqlite3

    from windfall import wispr

    db = tmp_path / "flow.sqlite"
    con = sqlite3.connect(db)
    con.execute(
        "create table History (timestamp text, formattedText text, pastedText text, asrText text, "
        "status text, e2eLatency real, isArchived int)"
    )
    # In-progress row while Wispr Flow is still transcribing a long sentence (>800 ms)
    con.execute("insert into History values ('2026-12-18 11:45:05.303 +00:00', '', '', '', NULL, NULL, 0)")
    con.commit()
    monkeypatch.setattr(wispr, "history_path", lambda: str(db))
    since = dt.datetime(2026, 12, 18, 11, 45, 4)
    assert wispr.latest_dictation(since) is None

    # Still in progress with raw_transcript and NULL e2eLatency -> still None
    con.execute("update History set status='raw_transcript', e2eLatency=NULL")
    con.commit()
    assert wispr.latest_dictation(since) is None

    # Server finished with genuine silence (e2eLatency set, empty text) -> ""
    con.execute("update History set status='raw_transcript', e2eLatency=480.0")
    con.commit()
    assert wispr.latest_dictation(since) == ""

    # Server finished with formatted long sentence -> returns text
    con.execute("update History set status='formatted', formattedText='Build me a chess game with easy and hard bots.', e2eLatency=1168.0")
    con.commit()
    assert wispr.latest_dictation(since) == "Build me a chess game with easy and hard bots."

    # Explicitly dismissed -> ""
    con.execute("update History set status='dismissed', formattedText='', pastedText='', asrText='', e2eLatency=NULL")
    con.commit()
    assert wispr.latest_dictation(since) == ""
    con.close()
