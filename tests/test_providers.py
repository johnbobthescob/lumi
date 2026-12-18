from itertools import pairwise
from pathlib import Path
from threading import Event
from unittest.mock import Mock

import pytest

from lumi import providers as p


@pytest.mark.parametrize("codex,claude,ready", [
    ("Install", "Sign in", []),
    ("Check login", "Install", []),
    ("ChatGPT", "Sign in", [p.CODEX]),
    ("Sign in", "Pro", [p.CLAUDE]),
    ("CLI account", "Connected", [p.CODEX, p.CLAUDE]),
])
def test_ready_clients(codex, claude, ready):
    assert p.ready_clients({p.CODEX: codex, p.CLAUDE: claude, p.LOCAL: "Offline"}) == ready


def test_signed_out(monkeypatch):
    monkeypatch.setattr(p, "executable", lambda client: "client.exe")
    run = Mock(return_value=Mock(returncode=1))
    monkeypatch.setattr(p.sp, "run", run)
    assert p.account(p.CODEX) == "Sign in"
    run.return_value = Mock(returncode=0, stdout=b'{"loggedIn": false}')
    assert p.account(p.CLAUDE) == "Sign in"


def test_npm_install_after_start(tmp_path, monkeypatch):
    monkeypatch.setenv("APPDATA", str(tmp_path))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setattr(p.shutil, "which", lambda name: None)
    assert p.account(p.CODEX) == "Install"
    package = tmp_path / "npm/node_modules/@openai/codex/node_modules/@openai/codex-win32-x64"
    binary = package / "vendor/x86_64-pc-windows-msvc/codex/codex.exe"
    binary.parent.mkdir(parents=True)
    binary.touch()
    assert p.executable(p.CODEX) == str(binary)


def test_read_only_codex_clients_disable_external_tools(monkeypatch):
    from lumi import catalog, codex

    calls = []

    def answer(args, message, folder, stop):
        calls.append(args)
        (Path(folder) / "answer.txt").write_text("ok")

    class FakeCatalogProc:
        def __init__(self, args):
            calls.append(args)
            self.stdin = Mock()
            self.stdout = iter([
                b'{"id": 1, "result": {}}\n',
                b'{"id": 2, "result": {"data": [{"model": "gpt-5", "displayName": "GPT-5"}]}}\n',
            ])

        def __enter__(self):
            return self

        def __exit__(self, *a):
            pass

        def terminate(self):
            pass

        def kill(self):
            pass

    monkeypatch.setattr(p, "executable", lambda _: "fake")
    monkeypatch.setattr(codex, "executable", lambda _: "fake")
    monkeypatch.setattr(catalog, "executable", lambda _: "fake")
    monkeypatch.setattr(p, "communicate", answer)
    monkeypatch.setattr(codex.sp, "Popen", lambda args, **kw: calls.append(args) or Mock(stdout=[]))
    monkeypatch.setattr(catalog.sp, "Popen", lambda args, **kw: FakeCatalogProc(args))
    assert p.ask(p.CODEX, "hello", None, Event()) == "ok"
    server = codex.Server()
    server.launch()
    server.folder.cleanup()
    assert catalog.models() == [("gpt-5", "GPT-5", [], False)]
    assert len(calls) == 3
    for args in calls:
        disabled = {b for a, b in pairwise(args) if a == "--disable"}
        assert {"multi_agent", "multi_agent_v2", "browser_use", "browser_use_external", "browser_use_full_cdp_access",
                "computer_use", "in_app_browser", "shell_tool", "unified_exec", "plugins", "hooks", "apps"} <= disabled
        assert 'web_search="disabled"' in args and "sandbox_workspace_write.network_access=false" in args
