import ast
import ctypes
import os
from pathlib import Path
from types import SimpleNamespace

from lumi import desktop, launcher

ROOT = Path(__file__).resolve().parents[1]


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
