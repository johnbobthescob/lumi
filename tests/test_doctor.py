import sys
import threading
import time
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from PySide6.QtWidgets import QApplication

from windfall import doctor as d


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def wait_for(app, predicate):
    deadline = time.monotonic() + 3
    while not predicate():
        assert time.monotonic() < deadline
        app.processEvents()
        time.sleep(0.005)


@pytest.mark.parametrize("name", ["Codex", "Claude Code"])
def test_only_version_and_read_only_status(monkeypatch, name):
    monkeypatch.setattr(d.providers, "executable", lambda _: r"C:\Users\Private\cli.exe")
    status = Mock(return_value="private@example.org")
    monkeypatch.setattr(d.providers, "account", status)
    run = Mock(return_value=SimpleNamespace(returncode=0, stdout=b"Private 1.2.3", stderr=b""))
    monkeypatch.setattr(d.subprocess, "run", run)
    result = d._client(name, name)
    assert result.status == "ok" and result.detail == "1.2.3 · Signed in."
    assert run.call_args.args[0][1:] == ["--version"]
    assert run.call_args.kwargs["timeout"] == 2
    status.assert_called_once_with(name)
    assert "Private" not in d.report([result])
    assert "@" not in d.report([result])
    status.return_value = "Sign in"
    assert d._client(name, name).status == "fail"
    assert d._client(name, "Local only").status == "skip"
    monkeypatch.setattr(d.providers, "executable", Mock(side_effect=RuntimeError))
    assert d._client(name, name).status == "fail"
    assert d._client(name, "Local only").status == "skip"


def test_native(monkeypatch, tmp_path):
    dll = tmp_path / "windfall_hooks.dll"
    monkeypatch.setattr(d.native, "_candidates", lambda: [dll])
    monkeypatch.delenv("WINDFALL_PYTHON_FAST", raising=False)
    monkeypatch.setattr(d.fast, "_candidates", lambda: [dll.with_name("windfall_fast.dll")])
    load = Mock()
    monkeypatch.setattr(d.ctypes, "CDLL", load)
    assert d._library("hooks").status == "warn"
    assert d._library("fast").status == "skip"
    dll.touch()
    assert d._library("hooks").status == "ok"
    load.assert_called_once_with(str(dll.resolve()))
    dll.with_name("windfall_fast.dll").touch()
    load.return_value.wf_abi.return_value = d.fast.ABI + 1
    assert d._library("fast").status == "warn"
    load.return_value.wf_abi.return_value = d.fast.ABI
    assert d._library("fast").status == "ok"
    load.side_effect = OSError
    assert d._library("fast").status == "warn"
    assert d._hook(None).status == "skip"
    assert d._hook(threading.current_thread()).status == "ok"
    assert d._hook(threading.Thread()).status == "fail"


def test_port_uses_browser_dynamic_binding(monkeypatch):
    from unittest.mock import MagicMock

    socket = MagicMock()
    monkeypatch.setattr(d.socket, "socket", lambda: socket)
    assert d._port().status == "ok"
    bind = socket.__enter__.return_value.bind
    bind.assert_called_once_with(("127.0.0.1", 0))
    socket.__exit__.assert_called_once()
    bind.side_effect = OSError
    assert d._port().status == "fail"


def test_folder_repair_and_log_do_not_replace_files(tmp_path):
    path = tmp_path / "Windfall/browser"
    missing = d._writable("Profile", path, folder=True)
    assert missing.status == "warn" and not path.exists()
    missing.fix()
    missing.fix()
    assert d._writable("Profile", path, folder=True).status == "ok"
    assert not list(path.iterdir())
    log = path / "windfall.log"
    assert d._writable("Log", log, folder=False).status == "ok"
    assert not log.exists()
    log.write_bytes(b"keep")
    assert d._writable("Log", log, folder=False).status == "ok"
    assert log.read_bytes() == b"keep"
    assert d._writable("Profile", log, folder=True).status == "fail"


def test_models_and_flow(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    model = SimpleNamespace(name="test", files=["weights", "tokens"], size=500)
    root = d.listen._directory(model)
    root.mkdir(parents=True)
    assert d._model("Model", model, True).status == "warn"
    assert d._model("Model", model, False).status == "skip"
    (root / "weights").write_bytes(bytes(500))
    (root / "tokens").write_bytes(b"x")
    assert d._model("Model", model, True).status == "warn"
    (root / "tokens").write_bytes(bytes(50))
    assert d._model("Model", model, True).status == "ok"
    assert d._flow(False).status == "skip"
    assert d._flow(True).status == "fail"
    (tmp_path / "WisprFlow").mkdir()
    (tmp_path / "WisprFlow/Wispr Flow.exe").touch()
    assert d._flow(True).status == "ok"


def test_devices_only_listed(monkeypatch):
    sd = SimpleNamespace(default=SimpleNamespace(device=[1, 0]), query_devices=lambda: [
        {"max_input_channels": 0}, {"max_input_channels": 1, "name": "Private"}])
    monkeypatch.setitem(sys.modules, "sounddevice", sd)
    result = d._inputs(True)
    assert result.status == "ok" and "Private" not in result.detail
    sd.default.device[0] = 0
    assert d._inputs(True).status == "fail"
    assert d._inputs(False).status == "skip"


def test_system_snapshots(monkeypatch, tmp_path):
    latest = Mock(return_value=("v999.0.1", "private"))
    monkeypatch.setattr(d.update, "latest", latest)
    jobs = d.checks(uia_probe=None, screens=1, online=False)
    assert jobs["Updates"]().status == "skip"
    latest.assert_not_called()
    assert jobs["Second display"]().status == "skip"
    assert d.checks(uia_probe=None, screens=2)["Second display"]().status == "ok"
    assert d._update(True).status == "warn"
    latest.return_value = (d.__version__, "")
    assert d._update(True).status == "ok"
    latest.return_value = None
    assert d._update(True).status == "skip"
    monkeypatch.setattr(d, "FOLDER", tmp_path)
    monkeypatch.setattr(d.shutil, "disk_usage", lambda _: SimpleNamespace(free=1))
    assert d._disk().status == "warn"
    assert d.__version__ in d._versions().detail


def test_parallel_timeout_exception_and_late_result(app, monkeypatch):
    started, release, ended = threading.Event(), threading.Event(), threading.Event()
    monkeypatch.setattr(d.log, "warning", Mock())

    def slow():
        started.set()
        release.wait(2)
        ended.set()
        return d.Check("Slow", "ok", "Late")

    def fast():
        assert threading.current_thread() is not threading.main_thread()
        assert started.wait(1)
        return d.Check("Fast", "ok", "Done")

    jobs = {"Slow": slow, "Fast": fast, "Error": Mock(side_effect=ValueError("private"))}
    window = d.DoctorWindow(jobs=jobs, timeout=0.25)
    messages = []
    window.finished_checks.connect(messages.append)
    window.run_button.click()
    window.run_checks()
    wait_for(app, lambda: "Fast" in window.results)
    assert not messages
    wait_for(app, lambda: messages)
    assert messages == ["Two things need you: Slow, Error"]
    assert window.results["Slow"].duration_ms == 250
    assert window.results["Error"].status == "fail"
    assert "private" not in d.report(window._ordered())
    release.set()
    assert ended.wait(1)
    assert not list(window.batch.poll())
    window.close()


def test_repair_rechecks_only_affected_row_and_copies(app, tmp_path, monkeypatch):
    path = tmp_path / "new"
    other = Mock(return_value=d.Check("Other", "skip", "Optional"))
    jobs = {"Folder": lambda: d._writable("Folder", path, folder=True), "Other": other}
    window = d.DoctorWindow(jobs=jobs)
    window.run_checks()
    wait_for(app, lambda: window.copy_button.isEnabled())
    assert window.summary.text() == "One thing needs you: Folder"
    assert window.tree.itemWidget(window.rows["Other"], 3) is None
    window.tree.itemWidget(window.rows["Folder"], 3).click()
    wait_for(app, lambda: window.copy_button.isEnabled())
    assert window.summary.text() == "Everything works"
    assert path.is_dir()
    other.assert_called_once()
    clipboard = Mock()
    monkeypatch.setattr(d.QApplication, "clipboard", lambda: clipboard)
    window.copy_button.click()
    copied = clipboard.setText.call_args.args[0]
    assert "[OK] Folder" in copied and str(tmp_path) not in copied
    window.close()


def test_fixture_is_owned_and_removed_after_probe(app, monkeypatch):
    def probe(hwnd, token, clicked):
        assert hwnd and token and not clicked.is_set()
        return d.Check("UI Automation", "ok", "Tested")

    monkeypatch.setattr(d, "_uia", probe)
    monkeypatch.setattr(d, "checks", lambda uia_probe, **kwargs: {"UI Automation": uia_probe})
    window = d.DoctorWindow()
    window.run_checks(online=False)
    assert window.fixture.parent() is window
    wait_for(app, lambda: window.fixture is None)
    assert window.results["UI Automation"].status == "ok"
    window.close()


def test_browser_lookup_never_starts_browser(monkeypatch):
    from windfall import browser

    launch = Mock(side_effect=AssertionError)
    monkeypatch.setattr(browser.Browser, "start", launch)
    monkeypatch.setattr(browser, "executable", lambda: "private.exe")
    assert d._browser().status == "ok"
    monkeypatch.setattr(browser, "executable", Mock(side_effect=RuntimeError))
    assert d._browser().status == "warn"
    launch.assert_not_called()


@pytest.mark.parametrize("case", ["ok", "missing", "cancelled", "wrong value", "timeout"])
def test_uia_scoped_to_marker(monkeypatch, case):
    from windfall import elements

    clicked = threading.Event()
    invoke = Mock()
    invoke.Invoke.side_effect = clicked.set
    field = Mock(CurrentValue="Windfall" if case != "wrong value" else "")
    nodes = {"token": case != "missing", "Test token": invoke, "Field token": field}
    root = Mock()
    root.FindFirst.side_effect = lambda scope, key: nodes[key]
    client = Mock()
    client.ElementFromHandle.return_value = root
    client.CreatePropertyCondition.side_effect = lambda prop, key: key
    monkeypatch.setattr(elements, "_pattern", lambda node, *args: node)

    def oneshot(fn, budget):
        assert budget <= 3
        if case == "timeout":
            return False, True
        return True, fn(client, lambda: case != "cancelled")

    monkeypatch.setattr(elements, "_oneshot", oneshot)
    result = d._uia(123, "token", clicked)
    assert result.status == ("ok" if case == "ok" else "fail")
    if case != "timeout":
        client.ElementFromHandle.assert_called_once_with(123)
    if case in ("missing", "cancelled", "timeout"):
        invoke.Invoke.assert_not_called()
        field.SetValue.assert_not_called()
    else:
        invoke.Invoke.assert_called_once_with()
        field.SetValue.assert_called_once_with("Windfall")
