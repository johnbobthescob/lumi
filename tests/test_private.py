import ntsecuritycon
import win32api
import win32con
import win32security as security

from lumi import api, private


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
    path = tmp_path / "config.lumi.bak"
    private.atomic_write(path, b"original", private=True)
    private.atomic_write(path, b"new", private=True)
    assert_private(path)
    assert path.read_bytes() == b"new"
