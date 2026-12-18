"""Exercise GUI integration without global shortcuts, recording or real input."""

import threading
from unittest.mock import Mock

import pytest

from windfall import cards, config, desktop, extras, listen, repos, tasks, timeline
from windfall.drive import Drive


@pytest.fixture
def owner():
    window = extras.Extras()
    window.dictation = Mock(busy=False)
    window.dictation_hotkey = window.dictation_warned = window.dictating = False
    window.quick_running = window.closing = window.live = False
    window.work = window.driving = window.session = window.listening = None
    window.winId = Mock(return_value=123)
    window.tray = Mock()
    window.settings = Mock()
    window.start_drive = Mock()
    window.light = Mock()
    window.lane_owners = {}
    return window


def test_live_dictation_setting(owner, monkeypatch):
    keys = Mock()
    monkeypatch.setattr(desktop, "user", keys)
    monkeypatch.setattr(listen, "warm", Mock())
    assert "dictation on|off" in config.protocol_line()
    for value in ("on", "on", "off"):
        key, choice = config.resolve("dictation", value)
        assert key == "dictation" and choice == value.title()
        reply, done = [], threading.Event()
        Drive.apply_setting(owner, key, choice, (reply, done))
        assert done.is_set() and reply == ["applied now"]
        assert owner.dictation_hotkey == (value == "on")
    keys.RegisterHotKey.assert_called_once_with(123, 80, 0x400A, 0x48)
    keys.UnregisterHotKey.assert_called_once_with(123, 80)
    listen.warm.assert_called_once()
    owner.dictation.cancel.assert_called_once()
    owner.toggle_dictation()
    owner.dictation.press.assert_not_called()


def test_taken_dictation_hotkey_warns_once(owner, monkeypatch):
    monkeypatch.setattr(desktop, "user", Mock(RegisterHotKey=Mock(return_value=0)))
    monkeypatch.setattr(extras.QTimer, "singleShot", lambda _ms, fn: fn())
    for _ in range(2):
        reply = []
        Drive.apply_setting(owner, "dictation", "On", (reply, threading.Event()))
        assert isinstance(reply[0], RuntimeError) and "unavailable" in str(reply[0])
    owner.settings.setValue.assert_not_called()
    owner.tray.showMessage.assert_called_once()
    assert not owner.dictation_hotkey


def test_focused_repo_uses_whole_name(monkeypatch, tmp_path):
    repo = tmp_path / "windfall"
    monkeypatch.setattr(repos, "discover", lambda: [tmp_path / "win", repo])
    monkeypatch.setattr(extras, "_foreground", lambda: ("editor.exe", "app.py - Windfall - Editor"))
    assert extras._focused_repo() == repo
    monkeypatch.setattr(extras, "_foreground", lambda: ("editor.exe", "Windfalls"))
    assert extras._focused_repo() is None


def test_notify_respects_speech_opt_in(owner):
    owner.say_extra = Mock()
    owner._bridge_notify("Quiet", False)
    owner.tray.showMessage.assert_called_once_with("Windfall", "Quiet")
    owner.say_extra.assert_not_called()
    owner._bridge_notify("Read this", True)
    owner.say_extra.assert_called_once_with("Read this")


def test_queue_without_delay_and_invalid_time(owner):
    owner.svc_queue({"task": "Review tests"})
    assert tasks.next_for("Blue")["text"] == "Review tests"
    with pytest.raises(ValueError, match="delay"):
        owner.svc_queue({"task": "Review tests", "when": "next moon"})
    assert len(tasks.list()) == 1


def test_cancelled_or_already_claimed_task_never_starts(owner):
    for claim in (tasks.cancel, tasks.start):
        row = tasks.add("Review tests")
        claim(row["id"])
        owner.start_task(row["id"], row["text"], "")
    owner.start_drive.assert_not_called()


def test_busy_lane_is_not_replaced(owner):
    owner.work = object()
    row = tasks.add("Review tests")
    owner.start_task(row["id"], row["text"], "")
    owner.start_card("card", "Run")
    owner.start_drive.assert_not_called()
    assert tasks.next_for("Blue") == row


def test_bridge_cancelled_before_and_after_start(owner):
    owner.bridge_jobs = {"one": {}, "two": {}}
    owner.bridge_lock = threading.Lock()
    owner.settings.value.return_value = config.BROWSER_MODE
    owner.run_bridge_task("one", "Review")
    assert owner.bridge_result("one")["status"] == "cancelled"
    owner.driving = object()
    owner.run_bridge_task("two", "Review")
    assert owner.bridge_result("two")["status"] == "running"
    owner.lane_finished(owner.driving, None, None, True)
    assert owner.bridge_result("two")["status"] == "cancelled" and not owner.lane_owners


def test_routine_report_survives_card_refresh(owner):
    owner.relay = Mock()
    owner._card_from("CI", "Build passed")
    card, = cards.active()
    assert card["body"] == "Build passed"
    cards.prepare(lambda _: '{"candidates":[]}', {})
    assert cards.active() == [card]
    cards.edit(card["id"], "Reviewed")
    owner._card_from("CI", "New build")
    assert cards.active()[0]["body"] == "Reviewed"


def test_tray_resumes_activity_after_disabled_start(owner, monkeypatch):
    monkeypatch.setattr(timeline, "pause", Mock())
    owner.pause_action = Mock()
    owner.pause_action.isChecked.return_value = False
    owner.toggle_activity()
    owner.settings.setValue.assert_called_once_with("activity", "On")
    timeline.pause.assert_called_once_with(False)
    owner.light.submit.assert_any_call(owner._start_timeline)


def test_missing_workspace_is_reported(owner, monkeypatch, tmp_path):
    monkeypatch.setenv("APPDATA", str(tmp_path))
    assert "no workspace" in owner.svc_workspace({"restore": "missing"})


def test_quick_actions_do_not_overlap(owner):
    owner.settings.value.return_value = "On"
    owner.quick_running = True
    owner.quick_action()
    owner.light.submit.assert_not_called()
    owner.quick_finished("error", "Cancelled")
    assert not owner.quick_running
