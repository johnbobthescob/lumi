import json
import logging
import tomllib
from pathlib import Path

import pytest
from PySide6.QtCore import QSettings

from lumi import agents, api, mcp, migration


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


def test_profile_drops_recorder_and_credentials(tmp_path):
    old, new = tmp_path / "Windfall", tmp_path / "Lumi"
    old.mkdir()
    token = "x" * 64
    (old / "api.json").write_text(json.dumps({"port": 51234, "token": token}))
    (old / "api-header.txt").write_text(token)
    databases = ["timeline.db", "timeline.db-wal", "timeline.db-shm", "Timeline-old.sqlite3-journal",
                 "activity.sqlite", "timeline.db.bak"]
    for name in databases:
        (old / name).touch()
    (old / "notes.txt").write_text("kept")
    assert migration._profile(tmp_path)
    assert all((old / name).exists() and not (new / name).exists() for name in databases)
    assert not (new / "api-header.txt").exists()
    settings = api.settings(new / "api.json")
    assert settings["port"] == 51234 and settings["token"] != token
    assert (new / "notes.txt").read_text() == "kept"
    assert api.settings(old / "api.json")["token"] == token


def test_cleanup_after_previous_migration(tmp_path, monkeypatch, caplog):
    settings = QSettings(str(tmp_path / "new.ini"), QSettings.IniFormat)
    settings.setValue("profileMigrated", True)
    monkeypatch.setattr(migration, "setup", lambda: None)
    for key in ("APPDATA", "LOCALAPPDATA"):
        root = tmp_path / key
        monkeypatch.setenv(key, str(root))
        for name in ("Lumi", "Windfall"):
            folder = root / name
            folder.mkdir(parents=True)
            for file in ("timeline.db", "timeline.db-wal", "timeline-2026.sqlite-shm", "unrelated.db"):
                (folder / file).touch()
    with caplog.at_level(logging.INFO, logger="lumi"):
        migration.migrate(settings)
    assert "Removed 6 legacy activity database files" in caplog.text
    for key in ("APPDATA", "LOCALAPPDATA"):
        assert [f.name for f in (tmp_path / key / "Lumi").iterdir()] == ["unrelated.db"]
        assert len(list((tmp_path / key / "Windfall").iterdir())) == 4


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
    body = '[mcp_servers.windfall]\ncommand = "python"\nargs = ["-m", "windfall.mcp"]\n'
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
    old = {"command": "Windfall.exe", "args": ["--mcp"]}
    path.write_text(json.dumps({"mcpServers": {"windfall": old, "other": {}}}))
    migration._claude(path)
    servers = json.loads(path.read_bytes())["mcpServers"]
    assert set(servers) == {"lumi", "other"}
    assert [servers["lumi"]["command"], *servers["lumi"]["args"]] == mcp.command()
    path.write_text(json.dumps({"mcpServers": {"windfall": {}, "lumi": {"command": "custom"}}}))
    migration._claude(path)
    assert json.loads(path.read_bytes())["mcpServers"]["lumi"]["command"] == "custom"


def test_custom_legacy_mcp_is_preserved(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text('[mcp_servers.windfall]\ncommand = "custom"\n')
    migration._codex(path)
    assert tomllib.loads(path.read_text())["mcp_servers"] == {"windfall": {"command": "custom"}}
    path = tmp_path / ".claude.json"
    data = {"mcpServers": {"windfall": {"command": "custom"}}}
    path.write_text(json.dumps(data))
    migration._claude(path)
    assert json.loads(path.read_bytes()) == data


def test_migrate_only_exact_legacy_hooks(tmp_path, monkeypatch):
    monkeypatch.setattr(api, "folder", lambda: tmp_path / "Lumi")
    path = tmp_path / "settings.json"
    custom = agents._group(1234, legacy=True)
    custom["hooks"][0]["command"] = "custom"
    path.write_text(json.dumps({"hooks": {"Stop": [agents._group(1234, legacy=True), custom]}}))
    migration._claude(path)
    assert json.loads(path.read_bytes())["hooks"]["Stop"] == [agents._group(1234), custom]
    path = tmp_path / "config.toml"
    args = agents._curl("codex", 1234, legacy=True) + ["--data-raw"]
    body = "notify = " + json.dumps(args) + "\n"
    path.write_text(agents.toml_block("notify", body).replace("# Lumi", "# Windfall"))
    migration._codex(path)
    assert tomllib.loads(path.read_text())["notify"] == agents._curl("codex", 1234) + ["--data-raw"]
