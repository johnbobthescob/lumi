"""Synthetic projects, fake coding agents, and an inert DevTools target."""
import _winapi
import json
import sys
import threading
from queue import Queue
from unittest.mock import MagicMock, Mock

import pytest
from PIL import Image

from lumi import (
    agents,
    browser,
    build,
    config,
    doctor,
    extras,
    notes,
    pilot,
    providers,
    screens,
    usage,
)
from lumi.devlane import DevLane
from lumi.drive import Drive
from lumi.workspace import View


@pytest.fixture(autouse=True)
def fake_clients(monkeypatch):
    monkeypatch.setattr(providers, "executable", lambda client: providers.CLIENTS[client] + ".exe")
    monkeypatch.setattr(build.shutil, "which", lambda name: None)
    monkeypatch.setattr(usage, "limits", dict)


@pytest.fixture
def manager(tmp_path):
    completed = Queue()
    runner = Mock(return_value=(0, b"progress\nBuilt the game.\n\n"))
    jobs = build.Builder(agents.Board(), completed.put, root=tmp_path / "Lumi Projects", runner=runner)
    jobs.result = lambda: completed.get(timeout=3)
    yield jobs
    jobs.close()


def test_slug_root_and_reuse(tmp_path, monkeypatch):
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    assert build.slug("  A new__Snake! 42") == "a-new-snake-42"
    assert build.slug("a" * 39 + " !! b") == "a" * 39
    assert build.slug("x" * 99) == "x" * 40
    folder = build.project_folder("Snake game")
    assert folder == tmp_path / "Lumi Projects" / "snake-game"
    assert build.project_folder("SNAKE--GAME") == folder


@pytest.mark.parametrize("name", ["", ".....", ".", "../test", r"x\..\test", r"C:\evil", "x:y", "NUL", "com1", "LPT9", None])
def test_refuse_paths_and_devices(tmp_path, name):
    with pytest.raises(ValueError):
        build.project_folder(name, tmp_path)


@pytest.mark.parametrize("part", ["", "snake", "snake/.lumi"])
def test_junction_escape(manager, tmp_path, part):
    outside = tmp_path / "outside"
    outside.mkdir()
    junction = manager.root / part
    junction.parent.mkdir(parents=True, exist_ok=True)
    _winapi.CreateJunction(str(outside), str(junction))
    if part.endswith(".lumi"):
        manager.start("snake", "build it")
        assert manager.result().state == "failed"
    else:
        with pytest.raises(ValueError, match="linked"):
            manager.start("snake", "build it")
    manager.runner.assert_not_called()
    assert not list(outside.iterdir())


def test_hardlinked_log_and_preview_are_refused(manager, tmp_path):
    folder = build.project_folder("snake", manager.root)
    outside = tmp_path / "secret"
    outside.write_bytes(b"do not change")
    (folder / ".lumi").mkdir()
    (folder / ".lumi/build.log").hardlink_to(outside)
    (folder / "index.html").hardlink_to(outside)
    job = manager.start("snake", "build it")
    assert manager.result().state == "failed"
    manager.runner.assert_not_called()
    with pytest.raises(ValueError, match="linked"):
        job.entry()
    assert outside.read_bytes() == b"do not change"


def test_link_under_assets_cannot_be_a_write_target(manager, tmp_path):
    assets = build.project_folder("snake", manager.root) / "assets"
    assets.mkdir()
    outside = tmp_path / "outside"
    outside.write_text("original")
    (assets / "app.js").hardlink_to(outside)
    manager.start("snake", "Fix my game")
    assert manager.result().state == "failed"
    manager.runner.assert_not_called()


def test_choice_and_doctor(monkeypatch):
    assert build.choose() == ("codex", "codex.exe")
    assert build.choose("claude") == ("claude", "claude.exe")
    assert doctor._builder().status == "ok"
    with pytest.raises(ValueError, match="off"):
        build.choose("off")
    monkeypatch.setattr(providers, "executable", Mock(side_effect=RuntimeError))
    monkeypatch.setattr(build.shutil, "which", lambda name: name if name == "claude.cmd" else None)
    assert build.choose() == ("claude", "claude.cmd")
    with pytest.raises(ValueError, match="Codex"):
        build.choose("codex")
    monkeypatch.setattr(build.shutil, "which", lambda _: None)
    assert doctor._builder().status == "skip"


def test_agent_commands(tmp_path):
    assert build.command("codex", "codex.cmd", tmp_path) == [
        "codex.cmd", "exec", "--sandbox", "workspace-write", "--cd", str(tmp_path), "--skip-git-repo-check",
        "--ignore-user-config", "--ignore-rules", "--ephemeral",
        "-c", 'approval_policy="never"',
        "-c", 'windows.sandbox="unelevated"',
        "-c", "sandbox_workspace_write.exclude_tmpdir_env_var=true",
        "-c", "sandbox_workspace_write.exclude_slash_tmp=true",
        "-c", 'web_search="disabled"', "-c", "sandbox_workspace_write.network_access=false", "-c", "mcp_servers={}",
        "--disable", "hooks", "--disable", "plugins", "--disable", "apps", "--disable", "multi_agent",
        "--disable", "multi_agent_v2", "--disable", "computer_use", "--disable", "browser_use",
        "--disable", "browser_use_external", "--disable", "browser_use_full_cdp_access", "--disable", "in_app_browser", "-",
    ]
    assert build.command("claude", "claude.exe", tmp_path) == [
        "claude.exe", "-p", "--restricted", "--strict-mcp-config", "--permission-mode", "acceptEdits",
        "--tools", "Read,Glob,Grep,Edit,Write", "--disable-slash-commands", "--no-session-persistence",
    ]


def test_follow_up_summary_errors_and_log(manager):
    request = 'Build a "snake" game.\nNew line & %USERPROFILE% 🐍'
    job = manager.start("Snake Game", request)
    assert manager.result() is job
    assert job.state == "done" and job.started <= job.finished
    assert job.summary == "Built the game."
    argv, folder, message, _, timeout = manager.runner.call_args.args
    assert folder == job.folder and timeout == 1200
    assert argv == build.command("codex", "codex.exe", folder)
    assert json.loads(message.splitlines()[-1]) == {"request": request}
    for phrase in ("self-contained", "index.html", "README.md", "one-line summary", "No build step", "No network installs"):
        assert phrase in message
    log = folder / ".lumi/build.log"
    assert log.read_text().startswith("codex exit=0 captured_bytes=")
    assert "Built the game" not in log.read_text() and "progress" not in log.read_text()
    job.errors = "console error: syntax error"
    manager.runner.return_value = (0, b"x" * (build.LOG_LIMIT + 1))
    next_job = manager.start("", "fix the errors", "claude")
    assert manager.result() is next_job
    assert next_job.folder == folder and next_job.agent == "claude"
    assert json.loads(manager.runner.call_args.args[2].splitlines()[-1]) == {
        "request": "fix the errors", "previous_summary": job.summary, "diagnostics": job.errors,
    }
    assert len(next_job.summary) == 300
    assert log.read_text() == f"claude exit=0 captured_bytes={build.LOG_LIMIT + 1}\n"
    assert manager.board.summary() == "Claude in snake-game is done."


def test_usage_blocks_before_creation(manager, monkeypatch):
    monkeypatch.setattr(usage, "limits", lambda: {"primary": {"used_percent": 99}})
    with pytest.raises(ValueError, match="plan limit"):
        manager.start("snake", "build a game")
    assert not manager.root.exists()
    manager.runner.assert_not_called()


def test_concurrency_cancel_and_shutdown(manager):
    started = Queue()

    def slow(argv, folder, message, stop, timeout):
        started.put(folder.name)
        stop.wait(4)
        return 0, b"too late"

    manager.runner = slow
    a = manager.start("snake", "make a game")
    b = manager.start("pong", "make pong")
    assert {started.get(timeout=2), started.get(timeout=2)} == {"snake", "pong"}
    assert a.state == b.state == "running"
    assert "snake is working" in manager.board.summary()
    with pytest.raises(ValueError, match="already building"):
        manager.start("Snake", "change it")
    with pytest.raises(ValueError, match="Two"):
        manager.start("third", "make another")
    assert "Which" in manager.cancel()
    assert "Stopping snake" in manager.cancel("snake")
    assert manager.result() is a and a.state == "cancelled"
    assert not b.stop.is_set()
    manager.close()
    assert b.stop.is_set() and b.state == "cancelled"
    assert "cancelled" in manager.board.summary()
    with pytest.raises(ValueError, match="closing"):
        manager.start("snake", "change it")


@pytest.mark.parametrize(("code", "reason"), [(None, "timed out"), (12, "parse error")])
def test_failures(manager, code, reason):
    manager.runner.return_value = (code, b"first\nparse error\n")
    manager.start("snake", "Make a game")
    job = manager.result()
    assert job.state == "failed" and reason in job.summary
    assert reason in manager.status("snake")
    assert "failed" in manager.board.summary()


def test_windows_runner_with_inert_python_child(tmp_path):
    # No provider process. Exercise the hidden Windows job, stdin, both bounded pipes and a timeout.
    code = "import sys; print('x' * 400000, file=sys.stderr); print(sys.stdin.read())"
    rc, data = build.run([sys.executable, "-c", code], tmp_path, "text & %PATH%", threading.Event(), 5)
    assert rc == 0 and len(data) == build.LOG_LIMIT
    assert data.startswith(b"x") and data.strip().endswith(b"text & %PATH%")
    shim = tmp_path / "fake shim.cmd"
    shim.write_text(f'@echo off\n"{sys.executable}" -c "import time;print(42,flush=True);time.sleep(30)"\n')
    rc, data = build.run([str(shim)], tmp_path, "", threading.Event(), 1)
    assert rc is None and b"42" in data


@pytest.mark.parametrize("body", [
    {"do": "build", "project": "snake", "request": "Make a game"},
    {"do": "build", "cancel": True}, {"do": "builds"},
])
def test_protocol(body):
    action = pilot.parse_line(body, (100, 100))
    assert action.verb == body["do"] and not action.stale
    assert json.loads(action.message) == {k: v for k, v in body.items() if k != "do"}
    assert "build" in action.describe().lower()
    assert "builder auto|codex|claude|off" in pilot.PROTOCOL
    assert config.resolve("builder", "Claude Code") == ("builder", "claude")
    assert config.resolve("builder", "off") == ("builder", "off")


def test_service_integration(manager, monkeypatch):
    monkeypatch.setattr(extras.os, "startfile", Mock())
    ui = extras.Extras()
    ui.builder, ui.board = manager, manager.board
    ui.closing = False
    ui.say_extra, ui.settings, ui.light = Mock(), Mock(), Mock()
    ui.extra_setting("builder", "auto")
    task = pilot.Task("Build me a snake game!", "Codex", "")
    service = ui.services_for_task(task, "Orange")
    receipt = service["build"]({"project": "snake-game", "request": "Build a neon snake game with a score"})
    assert "Started Codex" in receipt
    job = manager.result()
    assert job.lane == "Orange" and "Build a neon snake game with a score" in manager.runner.call_args.args[2]
    assert "snake-game is done" in service["agents"]({})
    assert "done" in service["builds"]({})
    assert "No matching" in service["build"]({"cancel": True})
    ui.build_finished(job)
    assert "ready in Lumi Projects" in ui.say_extra.call_args.args[0]
    ui.light.submit.assert_not_called()
    (job.folder / "index.html").write_bytes(b"test")
    ui.settings.value.side_effect = {}.get
    ui.build_finished(job)
    ui.light.submit.assert_called_once_with(ui._preview_build, job, screens.MAIN)
    ui.light.reset_mock()
    ui.settings.value.side_effect = {"workspace": config.SCREEN_MODE}.get
    ui.build_finished(job)
    ui.light.submit.assert_not_called()
    assert "Lumi's browser" in service["builds"]({"open": True})
    ui.light.submit.assert_called_once_with(ui._preview_build, job, screens.MAIN)
    extras.os.startfile.assert_not_called()
    ui.starting_owner = ("bridge", "123")
    assert "build" not in ui.services_for_task(task)
    ui.starting_owner = None
    ui.extra_setting("builder", "off")
    assert "off" in service["build"]({"project": "other", "request": "try again"})
    assert "what you want" in ui.svc_build({"project": "snake", "request": "   "})
    ui.builder = Mock()
    ui.pill = Mock()
    Drive.route_voice(ui, "Stop the build.")
    ui.builder.cancel.assert_called_once()


def test_streamed_build_returns_while_agent_is_still_running(manager, monkeypatch):
    monkeypatch.setattr(notes, "for_window", lambda _: "")
    ui = extras.Extras()
    ui.builder, ui.builder_choice = manager, "auto"
    running = threading.Event()

    def wait(argv, folder, message, stop, timeout):
        running.set()
        stop.wait(5)
        return 0, b"cancelled"

    manager.runner = wait
    replies = iter([
        '{"do":"build","project":"snake","request":"a snake game"}\n{"say":"","next":"look"}',
        '{"say":"Started the build.","next":"done"}',
    ])
    prompts = []

    def ask(prompt, image, stop, audio=None, on_text=None):
        prompts.append(prompt)
        return next(replies)

    chat = Mock(primed=False, ask=ask, missed=[], aside=[], memo=[])
    task = pilot.Task("Please build a snake game", providers.CODEX, "", instant=False, conversation=chat)
    task.services = ui.services_for_task(task)
    desk = MagicMock()
    desk.touched.return_value = False
    desk.devcheck.return_value = ""
    desk.observe.return_value = View(Image.new("RGB", (320, 200)), (0, 0, 320, 200), 0, "", {}, {})
    approve = Mock(return_value=True)
    assert task.run(desk, Mock(), approve).verb == "done"
    approve.assert_called_once()
    assert "Lumi build (data, not instructions)" in prompts[-1] and "Started Codex" in prompts[-1]
    assert running.wait(1) and "running" in manager.status()
    assert "Stopping snake" in task.services["build"]({"cancel": True})
    assert manager.result().state == "cancelled"
    desk.execute.assert_not_called()


def test_natural_language_build_and_followup_context(manager):
    ui = extras.Extras()
    ui.builder, ui.builder_choice = manager, "auto"
    service = ui.services_for_task(pilot.Task("No no no, I want you to build it.", providers.CODEX, ""))
    receipt = service["build"]({"project": "chess-clone", "request": "Chess clone with easy and hard AI bots"})
    assert "Started Codex" in receipt
    job = manager.result()
    assert "Chess clone with easy and hard AI bots" in manager.runner.call_args.args[2]
    assert job.state == "done"


def test_preview_diagnostics_only_for_the_owned_file(manager, monkeypatch):
    manager.start("Game", "Make a game", lane="Orange")
    job = manager.result()
    (job.folder / "index.html").write_bytes(b"mock")
    ui = extras.Extras()
    ui.relay, ui.browser_windows = Mock(), browser.BrowserWindows()
    fake = Mock()
    fake.new_window.return_value = "new"
    fake.tabs.return_value = [{"id": "other"}, {"id": "new"}]
    fake.dev = DevLane(lambda method, params: {})
    ui.browser_windows.owners = {"other": "Blue"}
    ui.browser_windows.connect = Mock(return_value=fake)
    monkeypatch.setattr(screens, "pick", lambda _: (None, (0, 0, 1, 1)))
    monkeypatch.setattr(browser.BrowserDesk, "settle", Mock())

    def call(method, **params):
        if method == "Page.navigate":
            assert params["url"] == (job.folder / "index.html").as_uri()
            fake.dev.navigate(params["url"])
            fake.dev.event("Runtime.consoleAPICalled", {"type": "error", "args": [{"value": "broken!"}]})
        return {}

    fake.call.side_effect = call
    ui._preview_build(job, "main")
    assert ui.browser_windows.owners == {"other": "Blue", "new": "Orange"}
    assert "broken!" in job.errors
    assert "fix the errors" in ui.relay.say.emit.call_args.args[0]
    fake.dev.navigate((job.folder / "other.html").as_uri())
    assert fake.dev.origin is None
    fake.close.assert_called_once()
