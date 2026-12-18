"""Exercise GUI integration without global shortcuts, recording or real input."""

import threading
from unittest.mock import Mock

import pytest

from lumi import config, extras, repos, tasks


@pytest.fixture
def owner():
    window = extras.Extras()
    window.closing = window.live = False
    window.work = window.driving = window.session = window.listening = None
    window.winId = Mock(return_value=123)
    window.tray = Mock()
    window.settings = Mock()
    window.start_drive = Mock()
    window.confirm_bridge = Mock(return_value=True)
    window.light = Mock()
    window.lane_owners = {}
    return window


def test_focused_repo_uses_whole_name(monkeypatch, tmp_path):
    repo = tmp_path / "lumi"
    monkeypatch.setattr(repos, "discover", lambda: [tmp_path / "win", repo])
    monkeypatch.setattr(extras, "_foreground", lambda: ("editor.exe", "app.py - Lumi - Editor"))
    assert extras._focused_repo() == repo
    monkeypatch.setattr(extras, "_foreground", lambda: ("editor.exe", "Lumis"))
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


def test_idle_tick_only_schedules_light_work(owner, monkeypatch):
    from lumi import pilot, triggers

    monkeypatch.delenv("LUMI_TRUSTED_REPOS", raising=False)
    owner.extra_stamps = {}
    owner.idle_now = lambda: 600
    owner.settings.value.side_effect = {"agentalerts": extras.ON}.get
    monkeypatch.setattr(triggers, "feed", lambda _: [])
    owner.extras_tick()
    assert [call.args[0] for call in owner.light.submit.call_args_list] == [owner._refresh_usage, owner._due_tasks]
    assert "routine" not in pilot.SERVICES
    assert "routine" not in owner.services_for_task()


def test_bridge_requires_approval_before_dispatch_and_rechecks_workspace(owner):
    owner.settings.value.side_effect = {}.get
    owner._bridge_set = Mock()
    owner.confirm_bridge.return_value = False
    owner.run_bridge_task("one", "ask")
    owner.confirm_bridge.assert_called_once_with("ask")
    owner.start_drive.assert_not_called()
    owner.confirm_bridge.return_value = True
    owner.settings.value.side_effect = [config.BROWSER_MODE, config.SCREEN_MODE]
    owner.run_bridge_task("two", "ask")
    owner.start_drive.assert_not_called()
