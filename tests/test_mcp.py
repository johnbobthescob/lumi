import json
import os
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

from lumi import agents, api, mcp


@pytest.fixture(autouse=True)
def paths(tmp_path, monkeypatch):
    monkeypatch.setattr(api, "folder", lambda: tmp_path / "Lumi")
    monkeypatch.setattr(agents, "codex_path", lambda: tmp_path / "config.toml")


@pytest.fixture
def bridge():
    events = []
    states = iter([None, "finished", {"status": "failed", "error": "busy"}])
    server = api.API()
    agents.Board().register(server)

    def start(prompt):
        events.append(prompt)
        return "blue-1"

    mcp.Bridge(
        server,
        status=lambda: "ready",
        recall=lambda q: "found " + q,
        screen=lambda: {"app": "test", "title": "Untitled"},
        start_task=start,
        task_result=lambda _: next(states),
        notify=lambda message, speak: events.append((message, speak)),
    )
    server.start(0)
    try:
        yield events
    finally:
        server.stop()


def rpc(method, **params):
    return {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}


def tool(name, **args):
    return mcp.dispatch(rpc("tools/call", name="lumi_" + name, arguments=args))["result"]


def test_stdio(tmp_path, bridge):
    # Neither a malicious current directory nor PYTHONPATH may shadow Lumi.
    (tmp_path / "lumi.py").write_text("raise RuntimeError('shadowed')")
    messages = [
        rpc("initialize", protocolVersion="2025-03-26"),
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        rpc("ping"),
        rpc("tools/list"),
        rpc("tools/call", name="lumi_status"),
        rpc("initialize", protocolVersion="future"),
        rpc("unknown"),
    ]
    wire = "invalid\n" + "".join(json.dumps(msg) + "\n" for msg in messages)
    run = subprocess.run(
        mcp.command(),
        input=wire.encode(),
        capture_output=True,
        timeout=10,
        cwd=tmp_path,
        env={**os.environ, "APPDATA": str(tmp_path), "PYTHONPATH": str(tmp_path)},
        check=True,
    )
    parse, init, ping, tools, status, fallback, unknown = map(json.loads, run.stdout.splitlines())
    assert parse["error"]["code"] == -32700
    assert init["result"]["protocolVersion"] == "2025-03-26"
    assert init["result"]["serverInfo"]["title"] == "Lumi"
    assert ping["result"] == {}
    assert len(tools["result"]["tools"]) == 7
    assert status["result"]["content"][0]["text"] == "ready"
    assert fallback["result"]["protocolVersion"] == mcp.LEGACY[0]
    assert unknown["error"]["code"] == -32601


def test_windowed_pipe_fallback(tmp_path):
    code = "import sys; from lumi import mcp; sys.stdin=sys.stdout=None; mcp.main()"
    run = subprocess.run(
        [mcp.command()[0], "-c", code],
        input=b'{"jsonrpc":"2.0","id":1,"method":"ping"}\n',
        capture_output=True,
        timeout=5,
        env={**os.environ, "APPDATA": str(tmp_path)},
        check=True,
    )
    assert json.loads(run.stdout)["result"] == {}


def test_discover():
    meta = {"io.modelcontextprotocol/protocolVersion": mcp.CURRENT}
    result = mcp.dispatch(rpc("server/discover", _meta=meta))["result"]
    assert mcp.CURRENT in result["supportedVersions"]
    assert result["resultType"] == "complete"
    assert mcp.dispatch(rpc("tools/list", _meta=meta))["result"]["ttlMs"] > 0
    meta["io.modelcontextprotocol/protocolVersion"] = "future"
    assert mcp.dispatch(rpc("ping", _meta=meta))["error"]["code"] == -32022


def test_tools(bridge):
    assert tool("agents")["content"][0]["text"] == "[]"
    assert tool("recall", query="one")["content"][0]["text"] == "found one"
    assert json.loads(tool("screen")["content"][0]["text"])["app"] == "test"
    assert not tool("notify", message="test", speak=True)["isError"]
    result = tool("browser_task", prompt="check", wait_seconds=2)
    assert "finished" in result["content"][0]["text"]
    assert tool("browser_task", prompt="again")["isError"]
    pending = tool("browser_task", prompt="skip", wait_seconds=0)
    assert "pending" in pending["content"][0]["text"]
    assert bridge == [("test", True), "check", "again", "skip"]


def test_invalid_calls(bridge):
    for result in (
        tool("missing"),
        tool("notify", message="x", speak="false"),
        tool("browser_task", prompt="test", wait_seconds=True),
        tool("browser_task", prompt=" "),
        tool("status", extra=True),
    ):
        assert result["isError"]
    with pytest.raises(RuntimeError, match="400"):
        mcp.request("/notify", {"message": "x", "speak": 1})
    with pytest.raises(RuntimeError, match="400"):
        mcp.request("/task/../status")
    for key in ("workspace", "settings", "setting", "consent"):
        with pytest.raises(RuntimeError, match="400"):
            mcp.request("/task", {"prompt": "check", key: "Whole screen"})
    assert bridge == []


def test_offline():
    assert tool("status")["isError"]
    server = api.API()
    server.start(0)
    server.stop()
    result = tool("status")
    assert result["isError"] and "Start Lumi" in result["content"][0]["text"]


def test_config_coexists_with_hooks(tmp_path):
    path = agents.codex_path()
    original = b'model = "mine"\n[mcp_servers.other]\ncommand = "other"\n'
    path.write_bytes(original)
    exe = r"C:\Wind fall\Lumi.exe"
    assert mcp.claude_command(exe, True) == f'claude mcp add --scope user lumi -- "{exe}" --mcp'
    assert mcp.command()[:3] == [sys.executable, "-I", "-c"]
    assert mcp.command()[-1] == str(Path(mcp.__file__).resolve().parents[1])
    assert mcp.claude_command().endswith("-- " + subprocess.list2cmdline(mcp.command()))
    with pytest.raises(ValueError, match="absolute"):
        mcp.claude_command("python", False)
    mcp.install(exe, True)
    assert mcp.installed()
    assert "No change" in mcp.install(exe, True)
    assert len(list(tmp_path.glob("*.bak"))) == 1
    agents.install("codex", 1234)
    settings = tomllib.loads(path.read_text(encoding="utf-8"))
    assert settings["mcp_servers"]["lumi"] == {"command": exe, "args": ["--mcp"]}
    mcp.install()
    config = tomllib.loads(path.read_text(encoding="utf-8"))["mcp_servers"]["lumi"]
    assert [config["command"], *config["args"]] == mcp.command()
    mcp.uninstall()
    assert agents.installed("codex") and not mcp.installed()
    agents.uninstall("codex")
    assert path.read_bytes() == original


def test_existing_server():
    path = agents.codex_path()
    original = b'[mcp_servers.lumi]\ncommand = "mine"\n'
    path.write_bytes(original)
    with pytest.raises(ValueError, match="Existing Codex MCP"):
        mcp.install()
    mcp.uninstall()
    assert path.read_bytes() == original
