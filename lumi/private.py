"""Windows profile permissions and safe replacement of private files."""

import stat
from pathlib import Path
from tempfile import NamedTemporaryFile

import ntsecuritycon
import pywintypes
import win32api
import win32con
import win32file
import win32security as security


def check_path(path):
    """Never follow a junction, symlink or other reparse point on a write."""
    for item in (path.parent, path):
        try:
            info = item.lstat()
        except FileNotFoundError:
            continue
        if info.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT or (
            stat.S_ISREG(info.st_mode) and info.st_nlink != 1
        ):
            raise OSError(f"Refusing linked file or directory: {item}")


def protect(path, *, directory=False):
    """Grant the signed-in user and SYSTEM full control in one DACL change."""
    check_path(path)
    flags = security.OBJECT_INHERIT_ACE | security.CONTAINER_INHERIT_ACE if directory else 0
    try:
        token = security.OpenProcessToken(win32api.GetCurrentProcess(), win32con.TOKEN_QUERY)
        try:
            user = security.GetTokenInformation(token, security.TokenUser)[0]
        finally:
            token.Close()
        system = security.CreateWellKnownSid(security.WinLocalSystemSid, None)
        acl = security.ACL()
        for sid in (user, system):
            acl.AddAccessAllowedAceEx(security.ACL_REVISION, flags, ntsecuritycon.FILE_ALL_ACCESS, sid)
        if directory and not path.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            sd = security.SECURITY_DESCRIPTOR()
            sd.SetSecurityDescriptorDacl(True, acl, False)
            sd.SetSecurityDescriptorControl(security.SE_DACL_PROTECTED, security.SE_DACL_PROTECTED)
            attrs = security.SECURITY_ATTRIBUTES()
            attrs.SECURITY_DESCRIPTOR = sd
            win32file.CreateDirectory(str(path), attrs)
            return
        if directory != path.is_dir():
            raise OSError(f"Unexpected file type: {path}")
        if directory:
            # Avoid re-propagating unchanged ACLs through a large browser profile.
            sd = security.GetNamedSecurityInfo(str(path), security.SE_FILE_OBJECT, security.DACL_SECURITY_INFORMATION)
            old = sd.GetSecurityDescriptorDacl()
            if (sd.GetSecurityDescriptorControl()[0] & security.SE_DACL_PROTECTED
                    and old and old.GetAceCount() == 2 and all(old.GetAce(i) == acl.GetAce(i) for i in range(2))):
                return
        security.SetNamedSecurityInfo(
            str(path), security.SE_FILE_OBJECT,
            security.DACL_SECURITY_INFORMATION | security.PROTECTED_DACL_SECURITY_INFORMATION,
            None, None, acl, None,
        )
    except pywintypes.error as exc:
        raise OSError(f"Could not protect {path}: {exc.strerror}") from exc


def atomic_write(path, data, *, private=False):
    check_path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    f = NamedTemporaryFile(dir=path.parent, delete=False)
    tmp = Path(f.name)
    try:
        with f:
            if private:
                protect(tmp)
            f.write(data)
        check_path(path)
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)
