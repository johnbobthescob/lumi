"""Reading its own source, read-only, and the local task log. No GUI, input or network."""

import logging

import pytest

from lumi import log, source
from lumi.pilot import PROTOCOL, Task, parse_line
from lumi.providers import CODEX


@pytest.fixture
def tree(tmp_path):
    (tmp_path / "lumi").mkdir()
    (tmp_path / "lumi" / "drive.py").write_text("\n".join(f"line {i}" for i in range(1, 401)), encoding="utf-8")
    (tmp_path / "lumi" / "secrets.py").write_text("TOKEN = 'x'", encoding="utf-8")
    (tmp_path / "lumi" / "logo.png").write_bytes(b"\x89PNG")
    (tmp_path / "README.md").write_text("# Lumi\nhandles interruptions", encoding="utf-8")
    (tmp_path / "private.txt").write_text("not source", encoding="utf-8")
    return tmp_path


def test_it_reads_its_own_files_a_page_at_a_time(tree):
    text = source.read("drive.py", 151, tree)
    assert text.startswith("lumi/drive.py, lines 151-300 of 400 (more from line 301)")
    assert "  151  line 151" in text and "  301  " not in text


def test_it_never_reads_outside_its_source_or_anything_secret(tree):
    for name in ("../private.txt", "private.txt", "lumi/secrets.py", "lumi/logo.png"):
        with pytest.raises(RuntimeError):
            source.read(name, 1, tree)
    assert "secrets.py" not in source.search("TOKEN", tree)


def test_it_can_search_its_code(tree):
    assert source.search("Interruptions", tree) == "README.md:2: handles interruptions"


def test_the_model_can_ask_to_read_its_code():
    assert '"do":"source"' in PROTOCOL
    act = parse_line({"do": "source", "path": "lumi/drive.py", "line": 200}, (100, 100))
    assert (act.verb, act.text, act.number, act.stale) == ("source", "lumi/drive.py", 200, False)
    act = parse_line({"do": "source", "find": "steer"}, (100, 100))
    assert act.message == "steer" and act.label() == 'source find "steer"'
    with pytest.raises(ValueError):
        parse_line({"do": "source"}, (100, 100))


def test_what_it_read_is_sent_once_with_the_next_prompt():
    class View:
        image = type("I", (), {"size": (10, 10)})()
        windows, elements, title = {}, [], "x"

    task = Task("how do you listen?", CODEX, None)
    task.conversation = type("C", (), {"primed": True})()
    task.attached.append("Lumi's own source: drive.py ...")
    assert "drive.py ..." in task.prompt(View(), False)
    assert "drive.py ..." not in task.prompt(View(), False)


def test_steps_are_logged_without_typed_text(tmp_path, caplog):
    task = Task("write my password", CODEX, None)
    task.history = ['type "hunter2 secret" ok', "click 10 20 ok"]
    with caplog.at_level(logging.INFO, logger="lumi"):
        task.log_steps()
    assert "hunter2" not in caplog.text and "type (16 chars) ok" in caplog.text and "click 10 20 ok" in caplog.text


def test_the_log_file_is_set_up_once(tmp_path, monkeypatch):
    import sys
    import threading

    monkeypatch.setattr(log.log, "handlers", [])
    monkeypatch.setattr(sys, "excepthook", sys.excepthook)  # setup() replaces these
    monkeypatch.setattr(threading, "excepthook", threading.excepthook)
    log.setup(tmp_path / "lumi.log")
    log.setup(tmp_path / "other.log")
    log.log.info("hello")
    for handler in log.log.handlers:
        handler.close()
    assert "hello" in (tmp_path / "lumi.log").read_text(encoding="utf-8")
    assert not (tmp_path / "other.log").exists()
