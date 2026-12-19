"""Exercise Lumi's ACP boundary without credentials, real screens or network calls."""

import base64
import io
import json
from pathlib import Path
from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from PIL import Image

from lumi import antigravity as agy
from lumi import providers
from lumi.app import Window
from lumi.drive import Drive
from lumi.providers import ANTIGRAVITY, CODEX, HELIUM, Stopped


def test_detection_and_signin(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setattr(providers.shutil, "which", lambda name: None)
    assert providers.account(ANTIGRAVITY) == "Install"
    binary = tmp_path / "agy/bin/agy.exe"
    binary.parent.mkdir(parents=True)
    binary.touch()
    run = Mock(return_value=Mock(returncode=1))
    monkeypatch.setattr(providers.sp, "run", run)
    assert providers.account(ANTIGRAVITY) == "Sign in"
    assert run.call_args.args[0] == [str(binary), "login", "--status"]
    run.return_value.returncode = 0
    assert providers.account(ANTIGRAVITY) == "Connected"
    assert providers.ready_clients({CODEX: "Ready", ANTIGRAVITY: "Connected"}) == [CODEX, ANTIGRAVITY]
    launch = Mock()
    monkeypatch.setattr(providers.sp, "Popen", launch)
    providers.login(ANTIGRAVITY)
    assert launch.call_args.args[0] == [str(binary), "login"]


def test_provider_model_and_independent_lanes():
    window = SimpleNamespace(client=ANTIGRAVITY)
    assert Window.model_id(window) == HELIUM
    assert Window.model_label(window) == "Gemini Helium"
    blue = Drive.make_chat(window, HELIUM)
    orange = Drive.make_chat(window, HELIUM)
    blue.close()
    assert not orange.closed.is_set()
    orange.close()


def update(kind, text="", session="s"):
    return {"method": "session/update", "params": {
        "sessionId": session,
        "update": {"sessionUpdate": kind, "content": {"type": "text", "text": text}},
    }}


def result(i, **fields):
    return {"id": i, "result": fields}


def setup_events():
    return [
        result(1, agentCapabilities={"promptCapabilities": {"image": True}}),
        result(2, sessionId="s", models={"availableModels": [
            {"modelId": "gemini-hydrogen-low"},
            {"modelId": "gemini-helium-low"},
            {"modelId": "gemini-helium-medium"},
        ]}),
        result(3),
    ]


@pytest.fixture
def client(monkeypatch):
    events = setup_events()
    requests = []
    proc = Mock()
    proc.poll.return_value = None
    proc.stdin.closed = False
    proc.stdin.write.side_effect = lambda line: requests.append(json.loads(line))

    def start(args, cwd, **kwargs):
        assert args[:4] == ["agy.exe", "acp", "--agent", "lumi-planner"]
        assert "--include-default-customizations=false" in args
        assert "--dangerously-skip-permissions" not in args
        spec = Path(cwd, ".agents/agents/lumi-planner.md").read_text()
        assert "excludeDefaultComponents: true" in spec and "tools: []" in spec
        proc.stdout = io.BytesIO(b"".join(json.dumps(e).encode() + b"\n" for e in events))
        return proc

    monkeypatch.setattr(agy, "executable", lambda client: "agy.exe")
    monkeypatch.setattr(agy.sp, "Popen", start)
    chat = agy.Conversation()
    try:
        yield chat, events, requests, proc
    finally:
        chat.close()


def test_image_stream_followup_and_permissions(client):
    chat, events, requests, _ = client
    events.extend([
        {"method": "session/request_permission", "id": 4, "params": {}},
        {"method": "fs/read_text_file", "id": 9, "params": {}},
        update("agent_thought_chunk", "ignore"), update("agent_message_chunk", "other", "orange"),
        update("agent_message_chunk", "one"), update("agent_message_chunk", " two"),
        result(4, stopReason="end_turn"), result(5),
        update("agent_message_chunk", "three"), result(6, stopReason="end_turn"),
    ])
    chunks = []
    assert chat.ask("first", Image.new("RGB", (16, 16)), Event(), on_text=chunks.append) == "one two"
    assert chunks == ["one", " two"]
    assert chat.ask("then", None, Event(), effort="medium") == "three"
    assert requests[1]["params"]["mcpServers"] == []
    assert requests[2]["params"]["modelId"] == "gemini-helium-low"
    screenshot = requests[3]["params"]["prompt"][1]
    assert screenshot["mimeType"] == "image/jpeg"
    assert base64.b64decode(screenshot["data"]).startswith(b"\xff\xd8")
    assert requests[4]["result"]["outcome"]["outcome"] == "cancelled"
    assert requests[5]["error"]["code"] == -32601
    assert requests[6]["params"]["modelId"] == "gemini-helium-medium"
    assert requests[7]["params"] == {"sessionId": "s", "prompt": [{"type": "text", "text": "then"}]}


def test_no_fallback_or_prompt_if_unavailable(client):
    chat, events, requests, _ = client
    events[1]["result"]["models"]["availableModels"] = [{"modelId": "gemini-hydrogen-low"}]
    with pytest.raises(RuntimeError, match="Helium"):
        chat.ask("secret", None, Event())
    assert chat.closed.is_set() and "secret" not in str(requests)


def test_warmup_does_not_send_a_prompt(client, monkeypatch):
    chat, events, requests, _ = client
    events.extend([update("agent_message_chunk", "ready"), result(4, stopReason="end_turn")])
    selected = Event()
    select = chat._select

    def notify(effort, stop):
        select(effort, stop)
        selected.set()

    monkeypatch.setattr(chat, "_select", notify)
    chat.warm()
    assert selected.wait(3)
    assert [r["method"] for r in requests] == ["initialize", "session/new", "session/set_model"]
    assert chat.ask("working?", None, Event()) == "ready"
    assert len(requests) == 4


def test_stop_after_first_chunk(client):
    chat, events, _, proc = client
    events.extend([update("agent_message_chunk", "first"), update("agent_message_chunk", "second")])
    stop = Event()
    with pytest.raises(Stopped):
        chat.ask("cancel", None, stop, on_text=lambda text: stop.set())
    assert chat.closed.is_set()
    proc.kill.assert_called_once()


@pytest.mark.parametrize("event,reason", [
    (update("tool_call"), "tool request"),
    (result(4, stopReason="max_tokens"), "incomplete"),
    ({"id": 4, "error": {"message": "quota: private text"}}, "usage limit"),
    ({"id": 4, "error": {"code": -32000, "message": "private text"}}, "Sign in"),
])
def test_fail_closed_and_redact_errors(client, event, reason):
    chat, events, _, _ = client
    events.append(event)
    with pytest.raises(RuntimeError, match=reason) as failure:
        chat.ask("question", None, Event())
    assert chat.closed.is_set() and "private text" not in str(failure.value)


def test_one_shot_closes_process(client):
    _, events, _, proc = client
    events.extend([update("agent_message_chunk", "hello"), result(4, stopReason="end_turn")])
    assert providers.ask(ANTIGRAVITY, "hi", None, Event()) == "hello"
    proc.kill.assert_called_once()
