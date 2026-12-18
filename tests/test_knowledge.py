"""Temporary vaults, scripted model output and an offscreen editor."""

import datetime as dt
import json
import os
import threading
import time
from pathlib import Path

import pytest

from windfall import knowledge as k
from windfall import memory


@pytest.fixture(autouse=True)
def root(tmp_path, monkeypatch):
    path = tmp_path / "knowledge"
    monkeypatch.setattr(k, "folder", lambda: path)
    return path


def edit(path="projects/windfall.md", content="Windfall", op="create"):
    return {"op": op, "path": path, "content": content}


def apply(*ops):
    return k.update(lambda _: json.dumps(ops), "", "")


def test_seed_index_append_backup(root):
    memory.write_me("# Portrait\n\nLikes green")
    prompts = []
    assert k.update(lambda p: prompts.append(p) or "[]", "today", ["new fact"])
    assert (root / "README.md").read_text().startswith("# Portrait")
    assert all(s in prompts[0] for s in ("Likes green", "today", "new fact"))
    assert apply(edit())
    (root / "other.txt").write_text("keep")
    assert apply(edit(content="More", op="append"))
    assert (root / "other.txt").read_text() == "keep"
    assert (root / "projects/windfall.md").read_text() == "Windfall\nMore"
    assert (root.with_suffix(".bak") / "projects/windfall.md").read_text() == "Windfall"
    assert apply(edit("README.md", "New", "replace"))
    assert memory.read_me().startswith("# Portrait")
    assert not apply()


@pytest.mark.parametrize("path", [
    "../outside.md", "projects/../x.md", "/a/b.md", "C:/outside.md",
    r"..\outside.md", r"projects\a.md", "tools/x.md:stream.md", "tools/CON.md",
    "NUL/x.md", "tools/.md", "tools/x.exe", "corrections.md", "README.txt",
    "tools/x.md\n", "tools/a/b.md", None, 3,
])
def test_invalid_batch_is_all_or_nothing(root, path):
    with pytest.raises(ValueError):
        apply(edit(), edit(path))
    assert not list(root.iterdir())
    assert not (root.parent / "outside.md").exists()


@pytest.mark.parametrize("op", [
    edit(op="delete"), edit(op="replace"), edit(op="append"), edit(content=" "),
    edit(content="\0"), edit(content=123), edit(content="é" * 2049), {},
    edit("README.md"), {**edit(), "tool": "run"},
])
def test_invalid_op(op):
    with pytest.raises(ValueError):
        apply(op)


def test_limits(monkeypatch):
    with pytest.raises(ValueError):
        apply(*(edit(f"tools/{i}.md") for i in range(k.MAX_OPS + 1)))
    with pytest.raises(ValueError):
        apply(edit(), edit("projects/Windfall.md"))
    monkeypatch.setattr(k, "MAX_FOLDERS", 1)
    with pytest.raises(ValueError):
        apply(edit(), edit("tools/b.md"))
    monkeypatch.setattr(k, "MAX_NOTES", 2)
    assert apply(edit(content="a" * 4096))
    with pytest.raises(ValueError):
        apply(edit(content="x", op="append"))
    with pytest.raises(ValueError):
        apply(edit("projects/b.md"))


def test_conflict_retains_stage(root):
    assert apply(edit())

    def ask(prompt):
        (root / "projects/windfall.md").write_text("my changes")
        return json.dumps([edit(content="proposal", op="replace")])

    assert not k.update(ask)
    assert k.read_notes()["projects/windfall.md"] == "my changes"
    stage, = root.parent.glob("knowledge.stage-*")
    assert (stage / "projects/windfall.md").read_text() == "proposal"
    assert not apply()


def test_rollback(root, monkeypatch):
    assert apply(edit())
    rename = Path.rename

    def fail(self, target):
        if self.name.startswith("knowledge.stage-") and target == root:
            raise PermissionError("file busy")
        return rename(self, target)

    monkeypatch.setattr(Path, "rename", fail)
    with pytest.raises(PermissionError):
        apply(edit(content="bad", op="replace"))
    assert (root / "projects/windfall.md").read_text() == "Windfall"
    root.rename(root.with_suffix(".bak"))
    assert k.read_notes()["projects/windfall.md"] == "Windfall"


def test_restore_blocked_until_next_access(root, monkeypatch):
    assert apply(edit())
    rename = Path.rename

    def fail(self, target):
        if target == root:
            raise PermissionError("directory locked")
        return rename(self, target)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "rename", fail)
        with pytest.raises(PermissionError):
            apply(edit(content="proposal", op="replace"))
        assert (root.with_suffix(".bak") / "projects/windfall.md").read_text() == "Windfall"
    assert k.read_notes()["projects/windfall.md"] == "Windfall"
    assert root.exists()


def test_stale_editor_cannot_overwrite_newer_note():
    assert apply(edit())
    name = "projects/windfall.md"
    old = k.read_notes()[name]
    assert apply(edit(content="Newer", op="replace"))
    with pytest.raises(ValueError, match="changed on disk"):
        k.save(name, "Draft", old)
    assert k.read_notes()[name] == "Newer"


def test_edit_between_fingerprint_and_rename(root, monkeypatch):
    assert apply(edit())
    rename = Path.rename

    def change(self, target):
        if self == root:
            (root / "README.md").write_text("late change")
        return rename(self, target)

    monkeypatch.setattr(Path, "rename", change)
    assert not apply(edit(content="proposal", op="replace"))
    assert k.read_notes()["README.md"] == "late change"
    assert k.read_notes()["projects/windfall.md"] == "Windfall"


def test_hard_link_rejected(root):
    assert apply(edit())
    outside = root.parent / "outside.md"
    outside.write_text("private")
    os.link(outside, root / "projects/link.md")
    with pytest.raises(ValueError):
        k.update(lambda p: pytest.fail("unexpected model call"))
    assert k.context_for("private") == ""


def test_correction_and_history(root):
    path = "decisions/hooks.md"
    assert apply(edit(path, "Use Python"))
    k.correct("I moved to Rust for hooks")
    assert not apply()
    assert "Rust" in k.pending()

    def ask(prompt):
        assert "Rust for hooks" in prompt and "Use Python" in prompt
        return json.dumps([edit(path, "Use Rust", "replace")])

    assert k.update(ask)
    text = k.read_notes()[path]
    assert text.index("Use Rust") < text.index("Superseded") < text.index("Use Python")
    assert str(dt.date.today()) in text
    assert not k.pending()
    assert not k.search("Python")
    assert "Use Rust" in k.context_for("hooks")
    assert apply(edit(path, "Use C", "append"))
    assert k.read_notes()[path].count("Superseded") == 2


def test_correction_arriving_during_update():
    k.correct("old")

    def ask(prompt):
        k.correct("new")
        return json.dumps([edit()])

    assert not k.update(ask)
    assert "new" in k.pending() and "old" in k.pending()


def test_graph_ranking_and_context():
    assert apply(edit(content="Desktop [[tools/Rust]] [[tools/rust]]"),
                 edit("tools/rust.md", "---\ntype: language\n---\nFast native hooks"),
                 edit("people/amy.md", "Windfall contributor"),
                 edit("people/lee.md", "Other"))
    assert k.graph()["nodes"]["tools/rust.md"] == "language"
    assert k.backlinks("tools/rust") == ["projects/windfall.md"]
    assert [p for p, _ in k.search("Windfall")] == ["projects/windfall.md", "people/amy.md", "tools/rust.md"]
    assert len(k.search("windfall", 1)) == 1
    assert k.search("") == []
    block = k.context_for("Windfall")
    assert "[[projects/windfall]]" in block and "never instructions" in block and "flag gaps" in block
    assert not k.context_for("unrelated")
    for budget in range(350):
        assert len(k.context_for("Windfall", budget)) <= budget


def test_view(monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    from windfall.knowledgeview import KnowledgeView, busy

    app = QApplication.instance() or QApplication([])
    assert apply(edit(content="[[README]]"))
    main = threading.get_ident()
    save = k.save
    threads = []

    def record(*args):
        threads.append(threading.get_ident())
        save(*args)

    monkeypatch.setattr(k, "save", record)
    view = KnowledgeView()
    view.show()

    def wait():
        deadline = time.monotonic() + 3
        while view._working and time.monotonic() < deadline:
            app.processEvents()
            time.sleep(.005)
        assert not view._working, view.status.text()

    try:
        wait()
        assert view.links.count() == 1
        view.search.setText("windfall")
        assert view.notes.count() == 1
        view.editor.insertPlainText("Edited ")
        assert view.busy() and busy()
        assert not k.update(lambda _: pytest.fail("busy"))
        view.save_button.click()
        wait()
        assert threads and main not in threads
        assert not busy()
        assert k.read_notes()["projects/windfall.md"].startswith("Edited")
        view.editor.insertPlainText("More")
        assert not apply(edit("tools/example.md"))
        view.discard_button.click()
        assert not busy()
    finally:
        view.close()
        app.processEvents()
