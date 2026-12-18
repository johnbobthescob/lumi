import ast
import ctypes
import importlib.util
import os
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
        "USERPROFILE": r"C:\Users\BuilderName",
        "CARGO_HOME": r"C:\Users\BuilderName\.cargo",
        "RUSTFLAGS": "-C target-cpu=native",
    }
    env = build.cargo_env(tmp_path, env=base)
    flags = env["RUSTFLAGS"]
    assert flags.startswith("-C target-cpu=native ")
    assert "--remap-path-prefix=" in flags
    assert r"C:\Users\BuilderName=/home" in flags
    assert r"C:\Users\BuilderName\.cargo=/cargo" in flags
    assert r"C:\Users\BuilderName\.cargo\registry\src=/cargo/registry/src" in flags
    assert f"{tmp_path.resolve()}=/src" in flags


def test_scan_leaks_detects_utf8_and_utf16le_case_insensitive(tmp_path):
    build = _load_root_build()
    (tmp_path / "clean.bin").write_bytes(b"nothing personal here")
    (tmp_path / "u8.dll").write_bytes(b"\x00prefix C:\\users\\TestUser\\code\x00")
    (tmp_path / "u16.dll").write_bytes("embedded TESTUSER path".encode("utf-16-le"))
    (tmp_path / "slash.txt").write_bytes(b"c:/Users/TestUser/project")

    offenders = dict(build.scan_leaks(tmp_path, username="TestUser", home=r"C:\Users\TestUser"))
    assert "clean.bin" not in offenders
    assert "u8.dll" in offenders
    assert "u16.dll" in offenders
    assert "slash.txt" in offenders


def test_verify_clean_dist_fails_on_offender(tmp_path, monkeypatch):
    build = _load_root_build()
    (tmp_path / "ok.txt").write_bytes(b"clean")
    monkeypatch.setenv("USERNAME", "LeakCheckUser")
    monkeypatch.setenv("USERPROFILE", r"C:\Users\LeakCheckUser")
    build.verify_clean_dist(tmp_path)

    (tmp_path / "bad.dll").write_bytes("C:\\USERS\\LEAKCHECKUSER\\src".encode("utf-16-le"))
    with pytest.raises(SystemExit, match="bad.dll"):
        build.verify_clean_dist(tmp_path)
