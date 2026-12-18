import pytest

from windfall import memory


@pytest.fixture(autouse=True)
def private_memory(tmp_path, monkeypatch):
    """Tests never read or write the real %APPDATA%\\Windfall\\memory."""
    folder = tmp_path / "memory"
    monkeypatch.setattr(memory, "folder", lambda: folder)
    return folder
