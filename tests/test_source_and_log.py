"""Reading its own source, read-only, and the local task log. No GUI, input or network."""

import logging

import pytest

from lumi import log, source
from lumi.pilot import PROTOCOL, Action, Task, parse_line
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


def test_steps_are_logged_without_bodies(monkeypatch, caplog):
    task = Task("private request", CODEX, None)
    task.history = [
        'type "private text" ok', "click 10 20 ok", 'Skipped type "private skipped" (screen changed)',
        'The user added while you were working: "private follow-up"', 'go "https://private/?key=x#x" ok',
        'build {"request":"private code"} ok', 'download {"urls":["private"]} failed: private',
        'saved note (private) ok', 'Rejected: private', 'No visible screen change after type "private"',
    ]
    monkeypatch.setattr(task, "_run", lambda *_: Action("done", message="private reply"))
    with caplog.at_level(logging.INFO, logger="lumi"):
        task.run(object(), None, None)
    assert "private" not in caplog.text
    assert "type ok" in caplog.text and "click ok" in caplog.text and "Skipped type" in caplog.text
    assert "Follow-up received" in caplog.text and "build ok" in caplog.text and "download failed" in caplog.text

    def fail(*args):
        raise ValueError("private provider response")

    monkeypatch.setattr(task, "_run", fail)
    with pytest.raises(ValueError):
        task.run(object(), None, None)
    assert "ValueError" in caplog.text and "private" not in caplog.text


def test_the_log_file_is_set_up_once(tmp_path, monkeypatch):
    import sys
    import threading

    monkeypatch.setattr(log.log, "handlers", [])
    monkeypatch.setattr(log.log, "propagate", True)
    monkeypatch.setattr(log.log, "level", logging.INFO)
    monkeypatch.setattr(sys, "excepthook", sys.excepthook)  # setup() replaces these
    monkeypatch.setattr(threading, "excepthook", threading.excepthook)
    log.setup(tmp_path / "lumi.log")
    log.setup(tmp_path / "other.log")
    log.log.info("hello")
    log.log.info("url %s", "https://secret@host/page?secret#secret")
    try:
        raise RuntimeError("secret text")
    except RuntimeError as exc:
        log.log.exception("failure: %s", exc)
    for handler in log.log.handlers:
        handler.close()
    data = (tmp_path / "lumi.log").read_text(encoding="utf-8")
    assert "hello" in data and "https://host/page" in data and "RuntimeError" in data
    assert "secret" not in data
    assert not (tmp_path / "other.log").exists()
