import pytest

from lumi import memory, soul


@pytest.fixture(autouse=True)
def private_memory(tmp_path, monkeypatch):
    """Tests never read or write the real %APPDATA%\\Lumi\\memory or personal/SOUL.md."""
    folder = tmp_path / "memory"
    monkeypatch.setattr(memory, "folder", lambda: folder)
    monkeypatch.setattr(soul, "_candidates", lambda: (tmp_path / "personal", tmp_path / "appdata"))
    return folder
