"""Windfall's Test & repair dialog. Probes emit only fixed text, counts and versions."""

import ctypes
import os
import platform
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, replace
from functools import partial
from pathlib import Path
from queue import Empty, Queue
from typing import Literal

from PySide6.QtCore import Qt, QTimer, Signal, qVersion
from PySide6.QtGui import QColor, QGuiApplication
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from . import __version__, fast, listen, native, providers, talk, update
from .log import FOLDER, PATH, log


@dataclass(frozen=True)
class Check:
    name: str
    status: Literal["ok", "warn", "fail", "skip"]
    detail: str
    fix_hint: str = ""
    fix: Callable[[], None] | None = None
    duration_ms: int = 0


def verdict(results):
    issues = [r.name for r in results if r.status in ("warn", "fail")]
    if not issues:
        return "Everything works" if any(r.status == "ok" for r in results) else "No checks completed"
    count = len(issues)
    if count == 1:
        return f"One thing needs you: {issues[0]}"
    number = {2: "Two", 3: "Three", 4: "Four"}.get(count, str(count))
    names = ", ".join(issues[:3])
    return f"{number} things need you: {names}" + (f" and {count - 3} more" if count > 3 else "")


def report(results):
    """Checks must never include raw exceptions, CLI output, paths or device names."""
    lines = [f"Windfall {__version__} · Test & repair", verdict(results), ""]
    for r in results:
        lines.append(f"[{r.status.upper()}] {r.name} ({r.duration_ms} ms)  {r.detail}")
        if r.fix_hint:
            lines.append(f"  {r.fix_hint}")
    return "\n".join(lines)


def _client(name, selected):
    required = name == selected
    try:
        exe = providers.executable(name)
    except RuntimeError:
        return Check(name, "fail" if required else "skip", "CLI not installed.",
                     "Install the official CLI." if required else "")
    version = ""
    try:
        proc = subprocess.run([exe, "--version"], stdin=subprocess.DEVNULL, capture_output=True, check=False,
                              timeout=2, creationflags=providers.HIDDEN)
        match = re.search(rb"\b(\d{1,4}\.\d{1,4}\.\d{1,4})\b", proc.stdout + proc.stderr)
        if not proc.returncode and match:
            version = match[1].decode("ascii")
    except (OSError, subprocess.TimeoutExpired):
        pass
    state = providers.account(name)
    prefix = (version or "Version unavailable") + " · "
    if state in ("Install", "Sign in", "Check login"):
        return Check(name, "fail" if required else "skip", prefix + state,
                     "Check the CLI login in Windfall." if required else "")
    return Check(name, "ok" if version else "warn", prefix + "Signed in.")


def _library(kind):
    name = f"windfall_{kind}.dll"
    if kind == "fast" and os.environ.get("WINDFALL_PYTHON_FAST") == "1":
        return Check(name, "skip", "Disabled by WINDFALL_PYTHON_FAST.")
    paths = fast._candidates() if kind == "fast" else native._candidates()
    found = False
    for path in paths:
        if path.is_file():
            found = True
            try:
                if kind == "fast":
                    fast._open(path)
                else:
                    ctypes.CDLL(str(path.resolve()))
                return Check(name, "ok", "Loaded.")
            except (OSError, AttributeError):
                continue
    if found:
        return Check(name, "warn", "Could not load.", "Reinstall the complete Windows package.")
    return Check(name, "skip" if kind == "fast" else "warn", "Optional library absent.")


def _hook(thread):
    if thread is None:
        return Check("Hook thread", "skip", "Thread not supplied.")
    if thread.is_alive():
        return Check("Hook thread", "ok", "Running.")
    return Check("Hook thread", "fail", "Stopped.", "Restart Windfall.")


def _builder():
    from . import build

    try:
        agent, _ = build.choose()
    except ValueError:
        return Check("Builder", "skip", "Optional coding CLI unavailable.", "Install Codex or Claude Code for builds.")
    return Check("Builder", "ok", f"{build.CLIENTS[agent]} available for builds.")


def _browser():
    from . import browser

    try:
        browser.executable()
    except RuntimeError:
        return Check("Browser", "warn", "No supported browser.", "Install Brave, Chrome or Edge.")
    return Check("Browser", "ok", "Supported Chromium browser found.")


def _writable(name, path, *, folder):
    directory = path if folder else path.parent
    try:
        if not directory.exists():
            return Check(name, "warn", "Folder missing.", "Create the Windfall folder.",
                         partial(directory.mkdir, parents=True, exist_ok=True))
        if folder or not path.exists():
            with tempfile.NamedTemporaryFile(dir=directory) as probe:
                probe.write(b"test")
        else:
            with path.open("ab"):
                pass
    except OSError:
        return Check(name, "fail", "Cannot write.", "Check folder permissions and free space.")
    return Check(name, "ok", "Writable.")


def _profile():
    from .browser import PROFILE

    return _writable("Browser profile", PROFILE, folder=True)


def _port():
    # browser.start requests --remote-debugging-port=0, including after a stale marker.
    try:
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
    except OSError:
        return Check("DevTools port", "fail", "Cannot allocate a loopback port.", "Check local network policy.")
    return Check("DevTools port", "ok", "A loopback port is available.")


def _inputs(required):
    import sounddevice as sd

    devices = sd.query_devices()
    inputs = {i for i, device in enumerate(devices) if device["max_input_channels"] > 0}
    if sd.default.device[0] not in inputs:
        return Check("Microphone", "fail" if required else "skip", f"{len(inputs)} inputs, no default.",
                     "Choose a Windows default input." if required else "")
    return Check("Microphone", "ok", f"{len(inputs)} inputs, default available.")


def _model(name, model, enabled):
    root = listen._directory(model)
    try:
        sizes = [(root / f).stat().st_size for f in model.files]
    except FileNotFoundError:
        return Check(name, "warn" if enabled else "skip", "Model files missing.",
                     "Download the model in settings." if enabled else "")
    # model.size is the archive size, not the exact size of extracted weights.
    if min(sizes) < 32 or not model.size * 0.8 <= sum(sizes) <= model.size * 4:
        return Check(name, "warn", "Unexpected file sizes.", "Download the model again.")
    return Check(name, "ok", f"{sum(sizes) // 1_000_000} MB installed.")


def _flow(selected):
    if not selected:
        return Check("Wispr Flow", "skip", "Not selected.")
    if (Path(os.environ["LOCALAPPDATA"]) / "WisprFlow/Wispr Flow.exe").is_file():
        return Check("Wispr Flow", "ok", "Installed.")
    return Check("Wispr Flow", "fail", "Not installed.", "Install Flow or change voice input.")


def _disk():
    free = shutil.disk_usage(FOLDER if FOLDER.exists() else FOLDER.parent).free
    low = free < 1024**3
    return Check("Disk space", "warn" if low else "ok", f"{free / 1024**3:.1f} GiB free.",
                 "Free space for model downloads." if low else "")


def _quiet():
    from .desktop import do_not_disturb

    return Check("Do Not Disturb", "ok", "Check-ins suppressed." if do_not_disturb() else "Check-ins allowed.")


def _versions():
    build = sys.getwindowsversion().build
    return Check("System", "ok" if build >= 22000 else "warn",
                 f"Windows build {build} · Python {platform.python_version()} · Qt {qVersion()} · Windfall {__version__}")


def _update(online):
    found = update.latest(timeout=2) if online else None
    if not found:
        return Check("Updates", "skip", "Release check unavailable." if online else "Offline check.")
    if update.version(found[0]) > update.version(__version__):
        return Check("Updates", "warn", "New version available.", "Open the update in the tray menu.")
    return Check("Updates", "ok", "Up to date.")


def _uia(hwnd, token, clicked):
    from .elements import _oneshot, _pattern, uia

    def exercise(client, begin):
        root = client.ElementFromHandle(hwnd)

        def child(name):
            condition = client.CreatePropertyCondition(uia.UIA_NamePropertyId, name)
            return root.FindFirst(uia.TreeScope_Descendants, condition)

        # Unique names keep a late probe harmless even if Windows recycles the HWND.
        if not child(token):
            return False
        button = child("Test " + token)
        field = child("Field " + token)
        invoke = _pattern(button, uia.UIA_InvokePatternId, uia.IUIAutomationInvokePattern)
        value = _pattern(field, uia.UIA_ValuePatternId, uia.IUIAutomationValuePattern)
        if not begin():
            return False
        invoke.Invoke()
        if not clicked.wait(0.8):
            return False
        value.SetValue("Windfall")
        return value.CurrentValue == "Windfall"

    done, result = _oneshot(exercise, 3)
    if done and result is True:
        return Check("UI Automation", "ok", "Read text, pressed a button and edited a field.")
    return Check("UI Automation", "fail", "Control test failed." if done else "Control test timed out.",
                 "Restart Windfall and retry.")


def _fixture(parent):
    token = uuid.uuid4().hex
    clicked = threading.Event()
    window = QWidget(parent, Qt.Tool | Qt.WindowDoesNotAcceptFocus | Qt.FramelessWindowHint)
    window.setAttribute(Qt.WA_ShowWithoutActivating)
    window.setAttribute(Qt.WA_TransparentForMouseEvents)
    layout = QVBoxLayout(window)
    marker = QLabel(token)
    button = QPushButton("Test")
    button.setAccessibleName("Test " + token)
    button.clicked.connect(lambda: clicked.set())
    field = QLineEdit()
    field.setAccessibleName("Field " + token)
    for control in (marker, button, field):
        layout.addWidget(control)
    window.move(-30000, -30000)
    window.show()
    return window, partial(_uia, int(window.winId()), token, clicked)


def checks(*, uia_probe, screens, client=providers.CODEX, voice="", speak=talk.HIGHER,
           hook_thread=None, online=True):
    """Build worker callables from GUI snapshots. No widget or QSettings access in workers."""

    jobs = {name: partial(_client, name, client) for name in providers.CLIENTS}
    for kind in ("hooks", "fast"):
        jobs[f"windfall_{kind}.dll"] = partial(_library, kind)
    jobs.update({
        "Hook thread": partial(_hook, hook_thread),
        "UI Automation": uia_probe,
        "Browser": _browser,
        "Builder": _builder,
        "Browser profile": _profile,
        "DevTools port": _port,
        "Microphone": partial(_inputs, voice != "Keyboard only"),
        "Live speech": partial(_model, "Live speech", listen.STREAMING, voice.startswith("Windfall live")),
        "Parakeet": partial(_model, "Parakeet", listen.FINISH, voice.startswith("Windfall live")),
        "Spoken replies": partial(_model, "Spoken replies", talk.VOICE, speak in talk.VOICES),
        "Wispr Flow": partial(_flow, voice.startswith("Wispr Flow")),
        "Disk space": _disk,
        "Task log": partial(_writable, "Task log", PATH, folder=False),
        "Second display": lambda: Check("Second display", "ok" if screens > 1 else "skip",
                                        f"{screens} displays detected."),
        "Do Not Disturb": _quiet,
        "System": _versions,
        "Updates": partial(_update, online),
    })
    return jobs


class _Batch:
    """Poll from Qt. Late workers can only post to their own abandoned queue."""

    def __init__(self, jobs, timeout):
        self.queue = Queue()
        self.pending = {}
        self.timeout = timeout
        for name, job in jobs.items():
            self.pending[name] = time.monotonic()
            threading.Thread(target=self._run, args=(name, job), daemon=True, name="Doctor " + name).start()

    def _run(self, name, job):
        try:
            result = job()
        except Exception as exc:  # noqa: BLE001 - isolate each third-party probe
            log.warning("Doctor %s failed (%s)", name, type(exc).__name__)
            result = Check(name, "fail", "Check failed.", "Retry or restart Windfall.")
        self.queue.put((name, result, time.monotonic()))

    def poll(self):
        while True:
            try:
                name, result, end = self.queue.get_nowait()
            except Empty:
                break
            if name in self.pending and end - self.pending[name] <= self.timeout:
                yield replace(result, name=name, duration_ms=round(1000 * (end - self.pending.pop(name))))
        now = time.monotonic()
        for name, start in list(self.pending.items()):
            if now - start >= self.timeout:
                del self.pending[name]
                yield Check(name, "fail", "Timed out.", "Try again.", duration_ms=round(1000 * self.timeout))


class DoctorWindow(QDialog):
    finished_checks = Signal(str)

    def __init__(self, parent=None, *, jobs=None, timeout=15):
        super().__init__(parent)
        self.jobs = jobs
        self.options = {}
        self.timeout = timeout
        self.fixture = None
        self.results = {}
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._poll)
        self.setWindowTitle("Windfall · Test & repair")
        self.resize(790, 610)
        self.setStyleSheet("""
            QDialog, QTreeWidget {background:#0d1320; color:#eef4ff; border:none}
            QWidget {font:14px 'Segoe UI'; color:#eef4ff}
            QHeaderView::section {background:#192334; border:none; padding:7px}
            QTreeWidget::item {padding:5px; border-bottom:1px solid #202c40}
            QPushButton {background:#253349; border-radius:7px; padding:7px 14px}
            QPushButton:hover {background:#354863}
            QPushButton#run {background:#50f5a6; color:#0b1018; font-weight:bold}
            QPushButton:disabled, QPushButton#run:disabled {background:#192334; color:#8996a9}
        """)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 18, 18, 18)
        controls = QHBoxLayout()
        title = QLabel("Test & repair")
        title.setStyleSheet("font:bold 21px 'Segoe UI'")
        controls.addWidget(title, 1)
        self.copy_button = QPushButton("Copy report")
        self.copy_button.setEnabled(False)
        self.copy_button.clicked.connect(self.copy_report)
        controls.addWidget(self.copy_button)
        self.run_button = QPushButton("Run checks")
        self.run_button.setObjectName("run")
        self.run_button.clicked.connect(lambda: self.run_checks())
        controls.addWidget(self.run_button)
        layout.addLayout(controls)
        self.summary = QLabel("Run a quick check of your Windfall setup.")
        self.summary.setWordWrap(True)
        layout.addWidget(self.summary)
        self.tree = QTreeWidget()
        self.tree.setRootIsDecorated(False)
        self.tree.setHeaderLabels(["Check", "Status", "Details", ""])
        self.tree.setWordWrap(True)
        self.tree.header().setStretchLastSection(False)
        self.tree.header().setSectionResizeMode(2, QHeaderView.Stretch)
        self.tree.setColumnWidth(0, 183)
        self.tree.setColumnWidth(1, 96)
        self.tree.setColumnWidth(3, 76)
        layout.addWidget(self.tree)

    def run_checks(self, **options):
        """Call on the Qt thread. Returns immediately. Inject jobs to bypass all real probes."""
        if self.timer.isActive():
            return
        jobs = self.jobs
        if jobs is None:
            self.fixture, probe = _fixture(self)
            self.options.update(options)
            jobs = checks(uia_probe=probe, screens=len(QGuiApplication.screens()), **self.options)
        self._jobs = jobs
        self.run_button.setEnabled(False)
        self.copy_button.setEnabled(False)
        self.summary.setText("Checking…")
        self.tree.clear()
        self.results.clear()
        self.rows = {name: QTreeWidgetItem(self.tree, [name, "…", "Checking…"]) for name in jobs}
        self.batch = _Batch(jobs, self.timeout)
        self.timer.start(30)

    def _poll(self):
        styles = {"ok": ("✓ OK", "#50f5a6"), "warn": ("! Warn", "#ffd278"),
                  "fail": ("× Fail", "#ff8591"), "skip": ("– Skip", "#99aac3")}
        for result in self.batch.poll():
            self.results[result.name] = result
            row = self.rows[result.name]
            status, color = styles[result.status]
            row.setText(1, status)
            row.setForeground(1, QColor(color))
            row.setText(2, f"{result.detail} {result.fix_hint}".strip())
            if result.fix:
                button = QPushButton("Fix")
                button.setEnabled(False)
                button.clicked.connect(lambda checked=False, r=result: self._fix(r))
                self.tree.setItemWidget(row, 3, button)
            if result.name == "UI Automation" and self.fixture:
                self.fixture.close()
                self.fixture.deleteLater()
                self.fixture = None
        if not self.batch.pending:
            self.timer.stop()
            self._enable_fixes(True)
            self.run_button.setEnabled(True)
            self.copy_button.setEnabled(True)
            self.summary.setText(verdict(self._ordered()))
            self.finished_checks.emit(self.summary.text())

    def _ordered(self):
        return [self.results[name] for name in self.rows if name in self.results]

    def _enable_fixes(self, enabled):
        for row in self.rows.values():
            button = self.tree.itemWidget(row, 3)
            if button:
                button.setEnabled(enabled)

    def _fix(self, result):
        if self.timer.isActive():
            return

        probe = self._jobs[result.name]

        def repair():
            result.fix()
            return probe()

        self._enable_fixes(False)
        self.tree.removeItemWidget(self.rows[result.name], 3)
        self.rows[result.name].setText(2, "Repairing…")
        self.run_button.setEnabled(False)
        self.copy_button.setEnabled(False)
        self.batch = _Batch({result.name: repair}, self.timeout)
        self.timer.start(30)

    def copy_report(self):
        QApplication.clipboard().setText(report(self._ordered()))

    def _cleanup(self):
        self.timer.stop()
        if self.fixture is not None:
            self.fixture.close()
            self.fixture.deleteLater()
            self.fixture = None

    def done(self, result):
        self._cleanup()
        super().done(result)

    def closeEvent(self, event):
        self._cleanup()
        super().closeEvent(event)

