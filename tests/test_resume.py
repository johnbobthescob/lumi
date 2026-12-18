import json

import pytest

from windfall import resume


def window(hwnd, app="code.exe", title="Project", **extra):
    return dict(hwnd=hwnd, exe="C:\\Apps\\" + app, title=title, monitor="DISPLAY1",
                placement=[0, 1, [0, 0], [0, 0], [20, 30, 80, 90]], **extra)


class Desktop:
    def __init__(self, *windows):
        self.live = list(windows)
        self.opened = []
        self.placed = []

    def windows(self):
        return self.live[:]

    def open(self, item):
        self.opened.append(item)
        if "gone.exe" in item["exe"]:
            raise FileNotFoundError
        self.live.append({**item, "hwnd": 100 + len(self.live)})

    def place(self, current, placement):
        self.placed.append((current["hwnd"], placement))


def test_save_and_load(tmp_path, monkeypatch):
    monkeypatch.setenv("APPDATA", str(tmp_path))
    desk = Desktop(window(1, "chrome.exe", "Title", url="secret"), window(2, elevated=True),
                   window(3, system=True), window(4, "lockapp.exe"))
    saved = resume.save("My work", desktop=desk, note="Next step")
    assert resume.load("My work") == saved
    assert saved["note"] == "Next step"
    assert len(saved["windows"]) == 1
    assert set(saved["windows"][0]) == {"exe", "title", "monitor", "placement"}
    assert not desk.opened and not desk.placed


@pytest.mark.parametrize("name", ["../bad", "NUL", "name:stream", "", " bad", r"C:\x"])
def test_invalid_name(name):
    with pytest.raises(ValueError):
        resume.save(name, desktop=Desktop())


def test_match_once_exact_first():
    wanted = {"windows": [window(1, title="Changed"), window(2), window(3, title="Third")]}
    actions = resume.plan(wanted, [window(10), window(11, title="Another"), window(12, elevated=True)])
    assert [a["action"] for a in actions] == ["already open", "already open", "open"]
    assert [a["current"]["hwnd"] for a in actions[:2]] == [11, 10]


def test_distinct_folders_and_explicit_restore():
    desk = Desktop(window(10, folder=r"C:\Other"), window(11, "explorer.exe", folder=r"C:\Docs"))
    saved = {"windows": [window(1, folder=r"C:\Work"), window(2, "explorer.exe", folder=r"c:\docs"),
                         window(3, "gone.exe"), window(4, elevated=True), window(5, "dwm.exe")]}
    assert [a["action"] for a in resume.plan(saved, desktop=desk)] == [
        "open", "already open", "open", "skip", "skip"]
    assert not desk.opened and not desk.placed
    results = resume.restore(saved, desktop=desk, timeout=0)
    assert [a.get("result") for a in results] == ["placed", "placed", "failed", None, None]
    assert desk.placed == [(102, saved["windows"][0]["placement"]), (11, saved["windows"][1]["placement"])]
    assert len(desk.opened) == 2


def test_autosave_preserves_useful_snapshot(tmp_path, monkeypatch):
    monkeypatch.setenv("APPDATA", str(tmp_path))
    resume.autosave(desktop=Desktop(window(1))).join(2)
    resume.autosave(desktop=Desktop()).join(2)
    assert resume.load()["windows"][0]["title"] == "Project"


def test_editor_requires_unique_existing_folder(tmp_path, monkeypatch):
    monkeypatch.setenv("APPDATA", str(tmp_path))
    storage = tmp_path / "Code/User/globalStorage/storage.json"
    storage.parent.mkdir(parents=True)
    folders = [tmp_path / "one/Project", tmp_path / "two/Project"]
    for folder in folders:
        folder.mkdir(parents=True)
    storage.write_text(json.dumps({"profileAssociations": {"workspaces": {folders[0].as_uri(): "default"}}}))
    title = "main.py - Project - Visual Studio Code"
    assert resume._editor_folder("code.exe", title) == str(folders[0])
    assert not resume._editor_folder("code.exe", "Other")
    storage.write_text(json.dumps({"profileAssociations": {"workspaces": {p.as_uri(): "default" for p in folders}}}))
    assert not resume._editor_folder("code.exe", title)
