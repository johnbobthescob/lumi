"""Exercise GUI integration without global shortcuts, recording or real input."""

import threading
from unittest.mock import Mock

import pytest

from windfall import config, extras, repos, tasks


@pytest.fixture
def owner():
    window = extras.Extras()
    window.closing = window.live = False
    window.work = window.driving = window.session = window.listening = None
    window.winId = Mock(return_value=123)
    window.tray = Mock()
    window.settings = Mock()
    window.start_drive = Mock()
    window.light = Mock()
    window.lane_owners = {}
    return window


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
    owner.tray.showMessage.assert_called_once_with("Lumi", "Quiet")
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
    owner.start_drive.assert_not_called()
    assert tasks.next_for("Blue") == row


def test_bridge_refuses_saved_whole_screen_mode(owner):
    owner.settings.value.side_effect = {"workspace": config.SCREEN_MODE}.get
    owner._bridge_set = Mock()
    owner.run_bridge_task("one", "Review")
    owner.start_drive.assert_not_called()
    assert owner._bridge_set.call_args.kwargs["status"] == "failed"


def test_bridge_cancelled_before_and_after_start(owner):
    owner.bridge_jobs = {"one": {}, "two": {}}
    owner.bridge_lock = threading.Lock()
    owner.settings.value.side_effect = {}.get
    owner.run_bridge_task("one", "Review")
    assert owner.bridge_result("one")["status"] == "cancelled"
    owner.driving = object()
    owner.run_bridge_task("two", "Review")
    assert owner.bridge_result("two")["status"] == "running"
    owner.lane_finished(owner.driving, None, None, True)
    assert owner.bridge_result("two")["status"] == "cancelled" and not owner.lane_owners
