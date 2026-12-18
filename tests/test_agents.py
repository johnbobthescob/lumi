import json
import subprocess
import tomllib

import pytest

from lumi import agents, api, mcp


@pytest.fixture(autouse=True)
def paths(tmp_path, monkeypatch):
    monkeypatch.setattr(api, "folder", lambda: tmp_path / "Wind fall")
    monkeypatch.setattr(agents, "codex_path", lambda: tmp_path / "config.toml")
    monkeypatch.setattr(agents, "claude_path", lambda: tmp_path / "settings.json")


def test_lifecycle_and_expiry():
    now = [10]
    changes = []
    board = agents.Board(changes.append, ttl=60, clock=lambda: now[0])

    def event(name, **extra):
        now[0] += 1
        board.feed("claude", {"hook_event_name": name, "session_id": "123", **extra})
        return board.snapshot()[0]

    assert event("SessionStart", cwd=r"C:\dev\skydive")["state"] == "idle"
    first = event("UserPromptSubmit", prompt="a" * 350)
    assert len(first["last_prompt"]) == 200
    assert event("PreToolUse")["since"] == first["since"]
    assert event("Notification", message="Approve?")["last_message"] == "Approve?"
    assert board.summary() == "Claude in skydive needs you."
    event("PostToolUse")
    assert event("SubagentStop")["state"] == "working"
    done = event("Stop", last_assistant_message="Done\nnow")
    assert done["last_message"] == "Done now"
    done["history"].clear()
    assert len(event("Stop")["history"]) == 5
    event("SessionEnd")
    assert "No live" in board.summary()
    assert [r["state"] for r in changes] == ["idle", "working", "blocked", "working", "done", "ended"]
    now[0] += 60
    assert board.snapshot() == []


def test_both_hook_routes():
    server = api.API()
    board = agents.Board()
    board.register(server)
    server.start(0)
    try:
        for kind in ("claude", "codex"):
            mcp.request("/hook/" + kind, {"session_id": "same", "hook_event_name": "PermissionRequest"})
        assert len(mcp.request("/agents")) == 2
        with pytest.raises(RuntimeError, match="400"):
            mcp.request("/hook/codex", {"session_id": []})
        assert mcp.request("/hook/claude", {"session_id": "same", "hook_event_name": "Future"})["ignored"]
    finally:
        server.stop()


def test_claude_real_stdin():
    server = api.API()
    board = agents.Board()
    board.register(server)
    server.start(0)
    try:
        agents.install("claude")
        hook = json.loads(agents.claude_path().read_bytes())["hooks"]["Stop"][0]["hooks"][0]
        previous = server.hook_token
        server.stop()
        server.start()
        assert previous != server.hook_token
        data = {"session_id": "s", "hook_event_name": "Stop", "last_assistant_message": "ok"}
        run = subprocess.run(
            [hook["command"], *hook["args"]],
            input=json.dumps(data).encode(),
            capture_output=True,
            check=True,
            timeout=5,
        )
        assert not run.stdout
        assert board.snapshot()[0]["last_message"] == "ok"
    finally:
        server.stop()


def test_codex_notify_real_curl():
    server = api.API()
    changes = []
    agents.Board(changes.append).register(server)
    server.start(0)
    try:
        agents.install("codex")
        command = tomllib.loads(agents.codex_path().read_text(encoding="utf-8"))["notify"]
        previous = server.hook_token
        server.stop()
        server.start()
        assert previous != server.hook_token
        for turn in ("1", "1", "2"):
            data = {
                "type": "agent-turn-complete",
                "thread-id": "t",
                "turn-id": turn,
                "cwd": "/foo/project",
                "input-messages": ["first", "second"],
                "last-assistant-message": "finished",
            }
            subprocess.run([*command, json.dumps(data)], check=True, timeout=5)
        assert [row["turn_id"] for row in changes] == ["1", "2"]
        assert changes[0]["last_prompt"] == "second"
        assert changes[0]["last_message"] == "finished"
        assert changes[0]["project"] == "project"
    finally:
        server.stop()


@pytest.mark.parametrize("kind", ["claude", "codex"])
def test_install_preserves_others(kind, tmp_path):
    claude = kind == "claude"
    path = agents.claude_path() if claude else agents.codex_path()
    other = {"hooks": {"Stop": [{"hooks": [{"type": "command", "command": "other"}]}]}}
    original = json.dumps(other) if claude else '# keep\n[project]\nname = "X"\n'
    path.write_bytes(original.encode())
    assert "Would update" in agents.plan(kind, 5000)
    assert path.read_bytes() == original.encode()
    assert not agents.installed(kind)
    agents.install(kind, 5000)
    assert agents.installed(kind)
    installed = path.read_text(encoding="utf-8")
    assert "api-header.txt" in installed and ":5000/hook/" in installed
    if claude:
        hook = json.loads(installed)["hooks"]["Stop"][-1]["hooks"][0]
        assert hook["async"] and hook["args"][-2:] == ["--data-binary", "@-"]
        assert hook["onFailure"] == "continue"
    assert "No change" in agents.install(kind, 5000)
    assert len(list(tmp_path.glob("*.bak"))) == 1
    agents.install(kind, 5001)
    assert ":5000/" not in path.read_text(encoding="utf-8")
    agents.uninstall(kind)
    assert not agents.installed(kind)
    backups = list(tmp_path.glob("*.bak"))
    assert len(backups) == 1 and ":5001/" in backups[0].read_text(encoding="utf-8")
    if claude:
        assert json.loads(path.read_bytes()) == other
    else:
        assert path.read_bytes() == original.encode()


def test_notify_conflict_and_edited_block():
    path = agents.codex_path()
    path.write_bytes(b'notify = ["someone"]\n')
    with pytest.raises(ValueError, match="Existing Codex notify"):
        agents.install("codex", 5000)
    agents.uninstall("codex")
    assert path.read_bytes() == b'notify = ["someone"]\n'
    path.write_bytes(b"")
    agents.install("codex", 5000)
    path.write_bytes(path.read_bytes().replace(b"curl.exe", b"another.exe"))
    with pytest.raises(ValueError, match="edited"):
        agents.uninstall("codex")


@pytest.mark.parametrize("change", ["command", "args", "timeout", "matcher"])
def test_modified_claude_entry_is_not_managed(change):
    path = agents.claude_path()
    group = agents._group(1234)
    hook = group["hooks"][0]
    if change == "matcher":
        group["matcher"] = "mine"
    elif change == "args":
        hook["args"].append("--verbose")
    else:
        hook[change] = "custom"
    data = {"hooks": {"Stop": [group]}}
    path.write_text(json.dumps(data))
    agents.install("claude", 4321)
    assert json.loads(path.read_bytes())["hooks"]["Stop"] == [group, agents._group(4321)]
    agents.uninstall("claude")
    assert json.loads(path.read_bytes()) == data


def test_prunes_only_lumi_timestamped_backups(tmp_path):
    path = agents.codex_path()
    path.write_bytes(b"original")
    old = tmp_path / "config.toml.lumi-1234567890.bak"
    mine = tmp_path / "config.toml.lumi-personal.bak"
    old.touch()
    mine.touch()
    agents._edit(path, b"original", b"modified", True)
    assert not old.exists() and mine.exists()
    assert (tmp_path / "config.toml.lumi.bak").read_bytes() == b"original"


def test_codex_notify_bom_and_unrecognized_block():
    path = agents.codex_path()
    agents.install("codex", 5000)
    raw = path.read_bytes().rstrip(b"\r\n")
    path.write_bytes(b"\xef\xbb\xbf" + raw)
    assert agents.installed("codex") is True
    agents.uninstall("codex")
    assert agents.installed("codex") is False

    # Even with a valid block digest, Codex hooks reject definitions Lumi does not own.
    path.write_bytes(agents.toml_block("notify", 'notify = ["echo"]\n').encode())
    with pytest.raises(ValueError, match="Unrecognized Codex notify hook"):
        agents.installed("codex")
    with pytest.raises(ValueError, match="Unrecognized Codex notify hook"):
        agents.install("codex", 5000)
    with pytest.raises(ValueError, match="Unrecognized Codex notify hook"):
        agents.uninstall("codex")
