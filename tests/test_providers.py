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
