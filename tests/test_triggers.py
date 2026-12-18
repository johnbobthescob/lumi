import datetime as dt
import json
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest

from windfall import triggers as t


@pytest.fixture(autouse=True)
def isolated(monkeypatch, tmp_path):
    monkeypatch.setattr(t, "folder", lambda: tmp_path)
    monkeypatch.setattr(t, "time", SimpleNamespace(time=lambda: 1000))


@pytest.mark.parametrize(("phrase", "event", "note"), [
    ("remind me to push when I next open the terminal", {"event": "app_opened", "exe": "CMD.EXE"}, "push"),
    ("when CI finishes on windfall tell me", {"event": "ci_status", "repo": "owner/Windfall", "status": "success"},
     "CI finished on windfall."),
    ("when Claude is done in skydive, say so", {"event": "agent_state", "kind": "Claude", "project": "skydive", "state": "done"},
     "Claude is done in skydive."),
    ("next time I open Discord remind me to reply to Sam", {"event": "app_opened", "exe": "discord.exe"}, "reply to Sam"),
    ("when I've been coding for 2 hours suggest a break", {"event": "app_focused", "exe": "Cursor.exe", "minutes_in_app": 120},
     "Time for a break."),
    ("when I get back to my PC", {"event": "user_returned", "away_minutes": 3}, "Welcome back."),
    ("when the build fails", {"event": "ci_status", "repo": "windfall", "status": "failure"}, "The build failed."),
    ("When I’ve been idle for ten minutes remind me to rest".replace("ten", "10"), {"event": "idle", "minutes": 10}, "rest"),
])
def test_spoken(phrase, event, note, tmp_path):
    rule = t.parse(phrase)
    assert not list(tmp_path.iterdir())
    assert t.add(rule) == rule.id
    assert t.feed(event) == [t.Firing(rule.id, note, event["event"], 1000)]
    assert not t.feed(event)
    assert t.describe().startswith("No active")


@pytest.mark.parametrize("phrase", ["remind me at 5 to stretch", "open Discord", "when I open Slack",
                                   "when the mood is right tell me", "remind me to call when I open Slack tomorrow",
                                   "never tell me when CI finishes", "when I open Slack and Discord remind me to call"])
def test_unsure(phrase):
    assert t.parse(phrase) is None


@pytest.mark.parametrize("fields", [
    {"when": None}, {"when": {"app": "code", "for_minutes": True}}, {"when": {"app": " "}},
    {"when": {"agent": "claude", "state": "whatever"}}, {"when": {"ci": "x", "status": "unknown"}},
    {"when": {"app": "code", "repo": "x"}}, {"when": {"away_minutes": -1}}, {"note": "a\nb"},
    {"mode": "daily"}, {"expires": 999}, {"cooldown": float("nan")}, {"do": "open"}, {"shell": "run"},
])
def test_reject(fields):
    with pytest.raises(ValueError):
        t.from_action({"do": "remind", "note": "push", "when": {"app": "terminal"}, **fields})


def test_scopes():
    t.add(t.parse("remind me to push when I next open the terminal in Windfall"))
    t.add(t.parse("when Claude is done in skydive, say so"))
    t.add(t.parse("when CI finishes on windfall tell me"))
    assert not t.feed({"event": "app_opened", "exe": "wt.exe", "title": "another project"})
    assert not t.feed({"event": "app_opened", "exe": "notcmd.exe", "title": "Windfall"})
    assert t.feed({"event": "app_opened", "exe": r"C:\Windows\PowerShell.exe", "title": "Windfall - PS"})
    assert not t.feed({"event": "agent_state", "kind": "codex", "project": "skydive", "state": "done"})
    assert not t.feed({"event": "agent_state", "kind": "claude", "project": "other", "state": "done"})
    assert not t.feed({"event": "ci_status", "repo": "other", "status": "done"})
    assert not t.feed({"event": "ci_status", "repo": "windfall", "status": "running"})
    assert t.feed({"event": "ci_status", "repo": "windfall", "status": "failed"})


def test_thresholds():
    t.add(t.from_action({"note": "back", "when": {"away_minutes": 10}}))
    t.add(t.from_action({"note": "code", "when": {"app": "code", "for_minutes": 120}}))
    assert not t.feed({"event": "user_returned", "away_minutes": 9})
    assert t.feed({"event": "user_returned", "away_minutes": 10})
    assert not t.feed({"event": "app_opened", "exe": "Code.exe", "minutes_in_app": 120})
    assert not t.feed({"event": "app_focused", "exe": "Code.exe", "minutes_in_app": 119})
    assert t.feed({"event": "app_focused", "exe": "Code.exe", "minutes_in_app": 120})


def test_time_and_repo():
    t.add(t.from_action({"note": "call", "when": {"time": 1010}}))
    t.add(t.from_action({"note": "merged", "when": {"repo": "team/app", "kind": "merge"}}))
    assert not t.feed({"event": "time", "now": 1009})
    assert t.feed({"event": "time", "now": dt.datetime.fromtimestamp(1010, dt.UTC)})
    assert not t.feed({"event": "repo_event", "repo": "other/app", "kind": "merge"})
    assert t.feed({"event": "repo_event", "repo": "team/app", "kind": "merge"})


def test_restart_and_cooldown(monkeypatch, tmp_path):
    event = {"event": "app_opened", "exe": "msedge.exe", "title": "Private title"}
    t.add(t.from_action({"note": "read", "when": {"app": "browser"}, "mode": "every", "cooldown": 60, "expires": 1120}))
    t.add(t.parse("remind me to check when I open Edge"))
    assert len(t.feed(event)) == 2
    monkeypatch.setattr(t, "_path", None)
    assert not t.feed(dict(event, now=1059))
    assert len(t.feed(dict(event, now=1060))) == 1
    assert not t.feed(dict(event, now=1120))
    saved = (tmp_path / "triggers.json").read_text(encoding="utf-8")
    assert "Private title" not in saved
    assert json.loads(saved)[0]["fired"] == [1000, 1060]


def test_cancel():
    first = t.add(t.parse("whenever I open Slack remind me to call Jo"))
    t.add(t.parse("when I open Discord remind me to call Amy"))
    assert "Whenever you open slack, call Jo" in t.describe()
    assert not t.cancel("call")
    assert not t.cancel("")
    assert t.cancel(first)
    assert t.cancel("AMY")
    assert not t.feed({"event": "app_opened", "exe": "discord.exe"})


def test_race():
    t.add(t.parse("when the build fails"))
    with ThreadPoolExecutor(max_workers=8) as pool:
        results = pool.map(t.feed, [{"event": "ci_status", "status": "failed", "repo": "app"}] * 40)
        assert sum(map(len, results)) == 1


def test_bad_store(tmp_path):
    path = tmp_path / "triggers.json"
    path.write_text("[broken", encoding="utf-8")
    assert not t.feed({"event": "time"})
    with pytest.raises(ValueError):
        t.add(t.parse("when the build fails"))
    assert path.read_text(encoding="utf-8") == "[broken"


def test_failed_write(monkeypatch):
    event = {"event": "app_opened", "exe": "slack.exe"}
    t.add(t.parse("when I open Slack remind me to reply"))

    def fail(*args):
        raise OSError

    with monkeypatch.context() as patch:
        patch.setattr(t.memory, "_write", fail)
        assert not t.feed(event)
    assert t.feed(event)
