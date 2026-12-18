import json
import tomllib
from pathlib import Path

import pytest
from PySide6.QtCore import QSettings

from lumi import agents, mcp, migration


def test_profile(tmp_path):
    old = tmp_path / "Windfall"
    old.mkdir()
    (old / "windfall.log").write_text("old")
    assert migration._profile(tmp_path)
    new = tmp_path / "Lumi/lumi.log"
    assert new.read_text() == "old"
    new.write_text("new")
    assert not migration._profile(tmp_path)
    assert new.read_text() == "new"
    assert (old / "windfall.log").read_text() == "old"


def test_failed_copy(tmp_path, monkeypatch):
    def fail(src, dest, **kwargs):
        dest.mkdir()
        raise PermissionError

    (tmp_path / "Windfall").mkdir()
    monkeypatch.setattr(migration.shutil, "copytree", fail)
    with pytest.raises(PermissionError):
        migration._profile(tmp_path)
    assert [p.name for p in tmp_path.iterdir()] == ["Windfall"]


@pytest.mark.parametrize("locked", [True, False])
def test_upgrade(tmp_path, monkeypatch, locked):
    old, new, run = [QSettings(str(tmp_path / f"{name}.ini"), QSettings.IniFormat)
                     for name in ("old", "new", "run")]
    old.setValue("voice", "Windfall live (test)")
    old.setValue("model/Codex", "test")
    run.setValue("Windfall", "old.exe")
    projects = tmp_path / "Windfall Projects"
    projects.mkdir()
    (projects / "work").touch()
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.setattr(migration, "setup", lambda: None)
    for key in ("APPDATA", "LOCALAPPDATA"):
        monkeypatch.setenv(key, str(tmp_path / key))

    def settings(key, fmt):
        return old if key == "Windfall" else run

    settings.NativeFormat = QSettings.NativeFormat
    settings.NoError = QSettings.NoError
    monkeypatch.setattr(migration, "QSettings", settings)
    if locked:
        def fail(*args):
            raise PermissionError

        monkeypatch.setattr(Path, "rename", fail)
    migration.migrate(new)
    assert new.value("model/Codex") == "test"
    assert new.value("voice") == "Lumi live (test)"
    assert "start.py" in run.value("Lumi") and not run.contains("Windfall")
    assert migration.projects_root() == (projects if locked else tmp_path / "Lumi Projects")
    assert (migration.projects_root() / "work").exists()
    new.setValue("model/Codex", "changed")
    migration.migrate(new)
    assert new.value("model/Codex") == "changed"


@pytest.mark.parametrize("managed", [True, False])
def test_codex_migration(tmp_path, managed):
    path = tmp_path / "config.toml"
    body = '[mcp_servers.windfall]\ncommand = "old"\n'
    if managed:
        body = agents.toml_block("MCP", body).replace("# Lumi", "# Windfall")
    original = body + '[mcp_servers.other]\ncommand = "other"\n'
    path.write_text(original)
    migration._codex(path)
    servers = tomllib.loads(path.read_text("utf8"))["mcp_servers"]
    assert servers == {"other": {"command": "other"}, **tomllib.loads(mcp.codex_config())["mcp_servers"]}
    assert agents.toml_edit(path, "MCP", None, check=True)
    assert next(tmp_path.glob("*.bak")).read_text() == original


def test_claude_migration(tmp_path):
    path = tmp_path / ".claude.json"
    path.write_text(json.dumps({"mcpServers": {"windfall": {"command": "old"}, "other": {}}}))
    migration._claude(path)
    servers = json.loads(path.read_bytes())["mcpServers"]
    assert set(servers) == {"lumi", "other"}
    assert servers["lumi"]["args"] == ["-m", "lumi.mcp"]
    path.write_text(json.dumps({"mcpServers": {"windfall": {}, "lumi": {"command": "custom"}}}))
    migration._claude(path)
    assert json.loads(path.read_bytes())["mcpServers"]["lumi"]["command"] == "custom"
