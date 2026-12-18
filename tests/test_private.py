import _winapi
import stat
from pathlib import Path
from types import SimpleNamespace

import ntsecuritycon
import pytest
import win32api
import win32con
import win32security as security

from lumi import agents, api, memory, notes, private


def descriptor(path):
    return security.GetNamedSecurityInfo(str(path), security.SE_FILE_OBJECT, security.DACL_SECURITY_INFORMATION)


def assert_private(path, inherited=False):
    token = security.OpenProcessToken(win32api.GetCurrentProcess(), win32con.TOKEN_QUERY)
    user = security.GetTokenInformation(token, security.TokenUser)[0]
    token.Close()
    system = security.CreateWellKnownSid(security.WinLocalSystemSid, None)
    sd = descriptor(path)
    if not inherited:
        assert sd.GetSecurityDescriptorControl()[0] & security.SE_DACL_PROTECTED
    acl = sd.GetSecurityDescriptorDacl()
    assert acl.GetAceCount() == 2
    for i, sid in enumerate((user, system)):
        (kind, flags), mask, who = acl.GetAce(i)
        assert kind == security.ACCESS_ALLOWED_ACE_TYPE and who == sid
        assert bool(flags & security.INHERITED_ACE) == inherited
        assert mask == ntsecuritycon.FILE_ALL_ACCESS


def test_repair_inherited_permissions(tmp_path):
    parent = tmp_path / "profile"
    parent.mkdir()
    acl = descriptor(parent).GetSecurityDescriptorDacl()
    world = security.CreateWellKnownSid(security.WinWorldSid, None)
    acl.AddAccessAllowedAceEx(security.ACL_REVISION, security.OBJECT_INHERIT_ACE | security.CONTAINER_INHERIT_ACE,
                              ntsecuritycon.FILE_GENERIC_READ, world)
    security.SetNamedSecurityInfo(str(parent), security.SE_FILE_OBJECT, security.DACL_SECURITY_INFORMATION,
                                  None, None, acl, None)
    root = parent / "Lumi"
    marker = root / "browser/DevToolsActivePort"
    marker.parent.mkdir(parents=True)
    marker.touch()
    before = descriptor(marker).GetSecurityDescriptorDacl()
    assert any(before.GetAce(i)[2] == world for i in range(before.GetAceCount()))
    private.protect(root, directory=True)
    assert_private(root)
    assert_private(marker, inherited=True)
    marker.write_text("still writable")
    assert marker.read_text() == "still writable"
    marker.unlink()


def test_private_creation_and_tokens(tmp_path, monkeypatch):
    monkeypatch.setattr(api, "folder", lambda: tmp_path / "Lumi")
    app = api.API()
    app.start(0)
    try:
        assert_private(api.folder())
        assert_private(api.header_path())
        assert_private(api.folder() / "api.json")
        notes = api.folder() / "notes.txt"
        notes.touch()
        assert_private(notes, inherited=True)
    finally:
        app.stop()


def test_private_replacement(tmp_path):
    config = tmp_path / "config"
    config.write_bytes(b"original")
    agents._edit(config, b"original", b"new", True)
    agents._edit(config, b"new", b"latest", True)
    backup = tmp_path / "config.lumi.bak"
    assert_private(backup)
    assert backup.read_bytes() == b"new"


def test_linked_config_and_notes_targets(tmp_path, monkeypatch):
    target = tmp_path / "target"
    target.write_bytes(b"original")
    lstat = Path.lstat
    monkeypatch.setattr(Path, "lstat", lambda path: SimpleNamespace(
        st_file_attributes=stat.FILE_ATTRIBUTE_REPARSE_POINT) if path == target else lstat(path))
    with pytest.raises(OSError, match="linked"):
        agents._edit(target, b"original", b"edited", True)
    with pytest.raises(OSError, match="linked"):
        notes.write("edited", target)
    assert target.read_bytes() == b"original"


def test_reject_junction_before_writing(tmp_path):
    folder = tmp_path / "real"
    folder.mkdir()
    link = tmp_path / "junction"
    _winapi.CreateJunction(str(folder), str(link))
    with pytest.raises(OSError, match="linked"):
        agents._edit(link / "config.toml", b"", b"test", True)
    with pytest.raises(OSError, match="linked"):
        notes.write("test", link / "notes.txt")
    with pytest.raises(OSError, match="linked"):
        memory._write(link / "me.md", "test")
    assert not list(folder.iterdir())


def test_memory_write_is_private(tmp_path):
    target = tmp_path / "memory" / "me.md"
    memory._write(target, "# About me\n")
    assert_private(target)
    assert target.read_text(encoding="utf-8") == "# About me\n"
