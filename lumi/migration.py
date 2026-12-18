"""One-time Windows profile upgrade. Never replace an existing Lumi profile."""

import hashlib
import json
import os
import re
import secrets
import shutil
import stat
import subprocess
import sys
import tempfile
import tomllib
from pathlib import Path

from PySide6.QtCore import QSettings

from . import agents, api, mcp
from .log import log, setup
from .private import check_path, protect

_RECORDER = re.compile(r"(?:timeline|activity)[^/\\]*\.(?:db|sqlite3?)(?:[-.].*)?", re.I)


def _skip(directory, names):
    # Leave credentials and the retired recorder (including WAL/SHM files) behind.
    return [name for name in names if _RECORDER.fullmatch(name)
            or name.casefold() in {"api.json", "api-header.txt"}
            or (Path(directory) / name).lstat().st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT]


def projects_root():
    new = Path.home() / "Lumi Projects"
    old = Path.home() / "Windfall Projects"
    return old if not new.exists() and old.is_dir() else new


def _profile(root):
    old, new = root / "Windfall", root / "Lumi"
    if new.exists() or not old.is_dir():
        return False
    check_path(old)
    # Publish only a complete copy. A locked file leaves the original intact for retry.
    with tempfile.TemporaryDirectory(dir=root) as temp:
        protect(Path(temp), directory=True)
        stage = Path(temp) / "Lumi"
        shutil.copytree(old, stage, symlinks=True, ignore=_skip)
        protect(stage, directory=True)
        # Keep the installed hooks' port so startup can refresh it on a conflict.
        try:
            port = api.settings(old / "api.json")["port"]
        except (OSError, ValueError):
            pass
        else:
            data = json.dumps({"port": port, "token": secrets.token_hex(32)})
            api.atomic_write(stage / "api.json", data.encode(), private=True)
        for suffix in ("log", "log.1"):
            source = stage / f"windfall.{suffix}"
            if source.is_file() and not (stage / f"lumi.{suffix}").exists():
                source.rename(stage / f"lumi.{suffix}")
        stage.rename(new)
    return True


def _settings(old, new):
    if new.allKeys() or not old.allKeys():
        return
    for key in old.allKeys():
        value = old.value(key)
        if key == "voice" and isinstance(value, str):
            value = value.replace("Windfall live", "Lumi live")
        new.setValue(key, value)
    new.sync()
    if new.status() != QSettings.NoError:
        raise OSError("Could not save Lumi settings")
    log.info("Copied Windfall preferences")


def _startup(run):
    if not run.contains("Windfall") or run.contains("Lumi"):
        return
    args = [sys.executable]
    if not getattr(sys, "frozen", False):
        args.append(str(Path(__file__).resolve().parents[1] / "start.py"))
    run.setValue("Lumi", subprocess.list2cmdline(args))
    run.sync()
    if run.status() != QSettings.NoError:
        raise OSError("Could not register Lumi at login")
    run.remove("Windfall")
    log.info("Replaced Windfall startup entry")


def _legacy_mcp(entry):
    """Recognize old registrations without assuming every 'windfall' is ours."""
    if not isinstance(entry, dict) or not isinstance(entry.get("command"), str):
        return False
    name = Path(entry["command"]).name.casefold()
    args = entry.get("args")
    return (name == "windfall.exe" and args == ["--mcp"]
            or name in {"python", "python.exe", "pythonw.exe"} and args == ["-m", "windfall.mcp"])


def _codex(path):
    old = agents._read(path)
    if b"windfall" not in old.lower():
        return
    text = old.decode("utf-8-sig")
    expected = tomllib.loads(text)
    servers = expected.get("mcp_servers", {})
    for name in ("MCP", "notify"):
        if name == "MCP" and ("windfall" not in servers or "lumi" in servers):
            continue
        marker = f"# Windfall {name}"
        match = re.search(rf"(?ms)^{marker} begin (\w+)\r?\n(.*?)^{marker} end(?:\r?\n|\Z)", text)
        if match:
            body = match[2].replace("\r\n", "\n")
            if hashlib.sha256(body.encode()).hexdigest() != match[1]:
                raise ValueError("Edited Codex block")
        elif name == "MCP" and marker not in text:
            # Plain user registration without managed block markers.
            if not _legacy_mcp(servers["windfall"]) or servers["windfall"].keys() - {"command", "args"}:
                continue
            match = re.search(r'''(?ms)^[ \t]*\[mcp_servers\.["']?windfall["']?\].*?(?=^[ \t]*\[|\Z)''', text)
        if not match:
            if name == "MCP":
                raise ValueError("Unrecognized Codex registration")
            continue
        if name == "MCP":
            body = mcp.codex_config()
            del servers["windfall"]
            servers.update(tomllib.loads(body)["mcp_servers"])
        else:
            port = agents._managed_port(expected.get("notify"), "codex", legacy=True)
            if not port:
                continue
            expected["notify"] = agents._curl("codex", port) + ["--data-raw"]
            body = "notify = " + json.dumps(expected["notify"], ensure_ascii=False) + "\n"
        text = text[:match.start()] + agents.toml_block(name, body) + text[match.end():]
    if text != old.decode("utf-8-sig"):
        if tomllib.loads(text) != expected:
            raise ValueError("Unexpected Codex settings change")
        agents._edit(path, old, text.encode(), True)
        log.info("Migrated Codex integration")


def _claude(path):
    old = agents._read(path)
    if b"windfall" not in old.lower():
        return
    data = json.loads(old)
    servers = data.get("mcpServers", {})
    changed = False
    if _legacy_mcp(servers.get("windfall")) and "lumi" not in servers:
        exe, *args = mcp.command()
        servers["lumi"] = dict(servers.pop("windfall"), command=exe, args=args)
        changed = True
    for event in agents._CLAUDE_EVENTS:
        groups = data.get("hooks", {}).get(event, [])
        for i, group in enumerate(groups):
            if port := agents._managed_port(group, legacy=True):
                groups[i] = agents._group(port)
                changed = True
    if changed:
        agents._edit(path, old, (json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode(), True)
        log.info("Migrated Claude integration in %s", path.name)


def migrate(settings):
    migrated = settings.contains("profileMigrated")
    copied = []
    removed = 0
    for key in ("APPDATA", "LOCALAPPDATA"):
        root = Path(os.environ[key])
        if not migrated and _profile(root):
            copied.append(key)
        folder = root / "Lumi"
        protect(folder, directory=True)
        # Earlier upgrades copied the recorder into the profile root.
        for path in folder.iterdir():
            if _RECORDER.fullmatch(path.name) and path.is_file():
                check_path(path)
                path.unlink()
                removed += 1
            elif path.name.casefold() in {"api.json", "api-header.txt"}:
                protect(path)
    setup()
    if removed:
        log.info("Removed %d legacy activity database files", removed)
    if migrated:
        return
    for key in copied:
        log.info("Copied Windfall data in %s, excluding activity databases and API tokens", key)
    _settings(QSettings("Windfall", "Windows"), settings)
    old = projects_root()
    if old.name == "Windfall Projects":
        try:
            old.rename(old.with_name("Lumi Projects"))
            log.info("Renamed Windfall Projects")
        except OSError:
            log.warning("Projects folder locked. Continuing to use Windfall Projects.")
    run = QSettings(r"HKEY_CURRENT_USER\Software\Microsoft\Windows\CurrentVersion\Run", QSettings.NativeFormat)
    complete = True
    for action, target in [(_startup, run), (_codex, agents.codex_path()),
                           (_claude, Path.home() / ".claude.json"), (_claude, agents.claude_path())]:
        try:
            action(target)
        except (OSError, ValueError, TypeError, AttributeError, KeyError) as exc:
            log.warning("Migration of %s failed (%s). Will retry.", action.__name__, type(exc).__name__)
            complete = False
    if complete:
        settings.setValue("profileMigrated", True)
