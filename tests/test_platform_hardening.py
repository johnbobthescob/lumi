import ast
import ctypes
import importlib.util
import os
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest

from lumi import desktop, launcher

ROOT = Path(__file__).resolve().parents[1]


def _load_root_build():
    spec = importlib.util.spec_from_file_location("root_build", ROOT / "build.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_launcher_read_uses_full_system32_powershell(monkeypatch):
    seen = []

    def fake_run(argv, **kwargs):
        seen.append(argv)
        return SimpleNamespace(stdout=b'[{"Name": "Spotify", "AppID": "SpotifyAB.SpotifyMusic!Spotify"}]')

    monkeypatch.setattr(launcher.sp, "run", fake_run)
    apps = launcher._read()
    assert apps == [("Spotify", "SpotifyAB.SpotifyMusic!Spotify")]
    expected = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    assert Path(seen[0][0]) == expected
    assert Path(seen[0][0]).is_absolute()


def test_no_unqualified_windll_in_lumi():
    for path in (ROOT / "lumi").rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8-sig"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Attribute) and node.attr == "windll":
                raise AssertionError(f"Use WinDLL(..., winmode=0x800) instead of windll in {path}:{node.lineno}")
            if isinstance(node, ast.Call):
                func = node.func
                name = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", "")
                if name == "WinDLL":
                    kw = {k.arg: k.value for k in node.keywords}
                    assert "winmode" in kw, f"Missing winmode=0x800 on WinDLL in {path}:{node.lineno}"


def test_desktop_system_dlls_are_windll():
    for lib in (desktop.user, desktop.kernel32, desktop.shell32, desktop.dwmapi):
        assert isinstance(lib, ctypes.WinDLL)


def test_cargo_env_appends_remap_flags(tmp_path):
    build = _load_root_build()
    base = {
        "USERPROFILE": r"C:\Users\Builder Name",
        "CARGO_HOME": r"C:\Users\Builder Name\.cargo",
        "RUSTFLAGS": "-C target-cpu=native",
    }
    env = build.cargo_env(tmp_path, env=base)
    assert "RUSTFLAGS" not in env
    parts = env["CARGO_ENCODED_RUSTFLAGS"].split("\x1f")
    assert parts[:2] == ["-C", "target-cpu=native"]
    assert r"--remap-path-prefix=C:\Users\Builder Name=/home" in parts
    assert r"--remap-path-prefix=C:\Users\Builder Name\.cargo=/cargo" in parts
    assert r"--remap-path-prefix=C:\Users\Builder Name\.cargo\registry\src=/cargo/registry/src" in parts
    assert f"--remap-path-prefix={tmp_path.resolve()}=/src" in parts

    encoded_env = build.cargo_env(tmp_path, env={**base, "CARGO_ENCODED_RUSTFLAGS": "-C\x1fopt-level=3"})
    assert encoded_env["CARGO_ENCODED_RUSTFLAGS"].split("\x1f")[:2] == ["-C", "opt-level=3"]


def test_scan_leaks_detects_utf8_utf16le_and_computer_name(tmp_path):
    build = _load_root_build()
    (tmp_path / "clean.bin").write_bytes(b"nothing personal here")
    (tmp_path / "u8.dll").write_bytes(b"\x00prefix C:\\users\\TestUser\\code\x00")
    (tmp_path / "u16.dll").write_bytes("embedded TESTUSER path".encode("utf-16-le"))
    (tmp_path / "slash.txt").write_bytes(b"c:/Users/TestUser/project")
    (tmp_path / "host.bin").write_bytes(b"built on workstation-42x today")

    offenders = dict(
        build.scan_leaks(tmp_path, username="TestUser", home=r"C:\Users\TestUser", computer="WORKSTATION-42X")
    )
    assert "clean.bin" not in offenders
    assert "u8.dll" in offenders
    assert "u16.dll" in offenders
    assert "slash.txt" in offenders
    assert "host.bin" in offenders


def test_scan_leaks_detects_deflated_zip_member(tmp_path):
    build = _load_root_build()
    clean_zip = tmp_path / "clean.zip"
    with zipfile.ZipFile(clean_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("pkg/readme.txt", "completely generic release payload " * 20)
    assert build.scan_leaks(clean_zip, username="TestUser", home=r"C:\Users\TestUser", computer="BUILD-BOX-99") == []

    dirty_zip = tmp_path / "bundle.zip"
    payload = ("generic padding " * 30 + "C:\\Users\\TestUser\\src on build-box-99").encode("utf-8")
    u16_payload = ("padding " * 20 + "TestUser").encode("utf-16-le")
    with zipfile.ZipFile(dirty_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("inner/leak.txt", payload)
        zf.writestr("inner/wide.bin", u16_payload)
    # Confirm deflation actually hides the plaintext from a naive raw byte scan.
    raw = dirty_zip.read_bytes()
    assert b"TestUser" not in raw
    assert b"build-box-99" not in raw

    offenders = dict(
        build.scan_leaks(dirty_zip, username="TestUser", home=r"C:\Users\TestUser", computer="BUILD-BOX-99")
    )
    assert "bundle.zip!inner/leak.txt" in offenders
    assert "bundle.zip!inner/wide.bin" in offenders


def test_scan_leaks_detects_pyinstaller_carchive_and_pyz(tmp_path):
    from PyInstaller.archive import readers, writers

    build = _load_root_build()
    mod_src = tmp_path / "leaky.py"
    mod_src.write_text('OWNER = "TestUser"\nHOST = "BUILD-HOST-77"\n', encoding="utf-8")
    code = compile(mod_src.read_text(encoding="utf-8"), "leaky.py", "exec")
    pyz_path = tmp_path / "PYZ-00.pyz"
    writers.ZlibArchiveWriter(str(pyz_path), [("leaky", str(mod_src), "PYMODULE")], code_dict={"leaky": code})

    data_file = tmp_path / "meta.txt"
    data_file.write_text("clean metadata", encoding="utf-8")
    pkg_path = tmp_path / "fake.exe"
    writers.CArchiveWriter(
        str(pkg_path),
        [
            ("PYZ-00.pyz", str(pyz_path), False, readers.PKG_ITEM_PYZ),
            ("meta.txt", str(data_file), True, readers.PKG_ITEM_DATA),
        ],
        "python312.dll",
    )

    raw = pkg_path.read_bytes()
    assert b"TestUser" not in raw and b"BUILD-HOST-77" not in raw

    offenders = dict(
        build.scan_leaks(pkg_path, username="TestUser", home=r"C:\Users\TestUser", computer="BUILD-HOST-77")
    )
    assert "fake.exe!PYZ-00.pyz/leaky" in offenders
    assert "fake.exe!meta.txt" not in offenders
    assert build.scan_leaks(pkg_path, username="OtherUser", home=r"C:\Users\OtherUser", computer="OTHER-HOST") == []


def test_verify_clean_dist_fails_on_offender(tmp_path, monkeypatch):
    build = _load_root_build()
    (tmp_path / "ok.txt").write_bytes(b"clean")
    monkeypatch.setenv("USERNAME", "LeakCheckUser")
    monkeypatch.setenv("USERPROFILE", r"C:\Users\LeakCheckUser")
    monkeypatch.setenv("COMPUTERNAME", "LEAKCHECK-PC")
    build.verify_clean_dist(tmp_path)

    (tmp_path / "bad.dll").write_bytes("C:\\USERS\\LEAKCHECKUSER\\src".encode("utf-16-le"))
    with pytest.raises(SystemExit, match="bad.dll"):
        build.verify_clean_dist(tmp_path)
