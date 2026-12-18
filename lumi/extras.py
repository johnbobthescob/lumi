"""Lumi's orchestrator features, wired into the main window as one mixin.

    builds          explicit coding handoffs to a project-scoped CLI
    coding agents   a live board of Claude Code / Codex sessions (fed by their hooks
                    through the local API), spoken alerts, and an MCP server so those
                    agents can hand browser work to Lumi
    knowledge       linked Markdown notes about the user
    queue           tasks for later; reminders on context (triggers.py)
    doctor          Test & repair
    usage           plan-limit meter

Everything slow runs on worker threads; Qt objects are touched only on the GUI
thread (results come back through Relay's queued signals).
"""

import datetime as dt
import os
import re
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtGui import QGuiApplication

from .lanes import PRIMARY
from .log import log
from .migration import projects_root

ON, OFF = "On", "Off"
USAGE_EVERY = 10 * 60
REPOS_EVERY = 5 * 60  # seconds between PR/CI checks
AWAY = 10 * 60  # seconds without input that count as "away" for reminders


class Relay(QObject):
    """Queued signals from worker threads to the GUI thread."""

    agent = Signal(dict)
    built = Signal(object)
    say = Signal(str)
    bridge_task = Signal(str, str)
    bridge_notify = Signal(str, bool)
    usage = Signal(str)


def _foreground():
    """(exe name, window title) of the window in front, or ("", "")."""
    import win32gui
    import win32process

    try:
        hwnd = win32gui.GetForegroundWindow()
        title = win32gui.GetWindowText(hwnd)
        _, pid = win32process.GetWindowThreadProcessId(hwnd)
        import win32api
        import win32con

        handle = win32api.OpenProcess(win32con.PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        try:
            exe = win32process.GetModuleFileNameEx(handle, 0)
        finally:
            win32api.CloseHandle(handle)
        return Path(exe).name, title
    except Exception:  # noqa: BLE001 - elevated or vanished windows have no readable process
        return "", ""


def _focused_repo():
    from . import repos

    title = _foreground()[1].casefold()
    if not title:
        return None
    matches = (p for p in repos.discover() if re.search(r"(?<![\w-])" + re.escape(p.name.casefold()) + r"(?![\w-])", title))
    return max(matches, key=lambda p: len(p.name), default=None)


class Extras:
    """Mixed into app.Window. setup_extras() is called once from Window.__init__."""

    # -- setup -----------------------------------------------------------------

    def setup_extras(self, menu):
        from . import agents, api, build, mcp

        self.relay = Relay(self)
        self.relay.agent.connect(self.agent_changed)
        self.relay.built.connect(self.build_finished)
        self.relay.say.connect(self.say_extra)
        self.relay.bridge_task.connect(self.run_bridge_task)
        self.relay.bridge_notify.connect(self._bridge_notify)
        self.relay.usage.connect(lambda badge: self.tray.setToolTip("Lumi" + (f" · {badge}" if badge else "")))
        self.light = ThreadPoolExecutor(2, thread_name_prefix="Lumi light")  # file and git work
        self.extra_stamps = {}  # job name -> last monotonic run
        self.bridge_jobs = {}  # bridge task id -> {"status", "result"/"error"}
        self.lane_owners = {}  # id(task) -> ("bridge", id) | ("queue", id)
        self.bridge_lock = threading.Lock()
        self.seen_app = ("", "", time.monotonic())  # exe, title, since
        self.was_away = False
        self.views = {}

        # Coding agents and the MCP bridge on a loopback API with a token.
        self.board = agents.Board(self.relay.agent.emit)
        self.builder_choice = self.settings.value("builder", "auto")
        self.builder = build.Builder(self.board, self.relay.built.emit)
        self.api = api.API()
        self.board.register(self.api)
        mcp.Bridge(
            self.api,
            status=self.bridge_status,
            recall=self.bridge_recall,
            screen=lambda: dict(zip(("app", "title"), _foreground())),
            start_task=self.bridge_start,
            task_result=self.bridge_result,
            notify=self.relay.bridge_notify.emit,
        )
        self.light.submit(self._start_api)
        self.light.submit(self._recover_queue)

        menu.addSeparator()
        menu.addAction("What Lumi knows", lambda: self.open_view("knowledge"))
        agents_menu = menu.addMenu("Coding agents")
        agents_menu.addAction("What are they doing?", lambda: self.say_extra(self.board.summary()))
        agents_menu.addAction("Open Lumi Projects", self.open_projects)
        for kind in ("claude", "codex"):
            agents_menu.addAction(
                f"Connect {'Claude Code' if kind == 'claude' else 'Codex'} alerts", lambda k=kind: self.connect_agent(k)
            )
        agents_menu.addAction("Copy MCP setup for Claude Code", self.copy_mcp)
        agents_menu.addAction("Add Lumi to Codex (MCP)", self.install_codex_mcp)
        menu.addAction("Test && repair", lambda: self.show_doctor())
        menu.addSeparator()

        self.extra_timer = QTimer(self)
        self.extra_timer.timeout.connect(self.extras_tick)
        self.extra_timer.start(60 * 1000)
        self.focus_timer = QTimer(self)
        self.focus_timer.timeout.connect(self.watch_focus)
        self.focus_timer.start(3000)
        QTimer.singleShot(90 * 1000, self.extras_tick)

    def _recover_queue(self):
        from . import tasks

        try:
            if count := tasks.recover():
                log.info("Re-queued %s interrupted task(s)", count)
        except Exception as exc:  # noqa: BLE001 - a damaged queue file must not stop startup
            log.warning("Task queue recovery failed: %s", type(exc).__name__)

    def _start_api(self):
        from . import agents, api

        try:
            try:
                old_port = api.settings().get("port")
            except (OSError, ValueError):
                old_port = None
            if self.closing:
                return
            port = self.api.start()
            if self.closing:
                self.api.stop()
                return
            log.info("Local API on 127.0.0.1:%s", port)
            if old_port and port != old_port:
                for kind in ("claude", "codex"):
                    try:
                        if agents.installed(kind):
                            agents.install(kind, port)
                            log.info("Refreshed %s hook for port %s", kind, port)
                    except (OSError, ValueError):
                        pass
        except Exception as exc:  # noqa: BLE001 - agents and MCP are optional
            log.warning("Local API unavailable: %s", exc)

    def extras_close(self):
        for stop in (self.builder.close, self._stop_api):
            try:
                stop()
            except Exception:  # noqa: BLE001, S110 - closing must always finish
                pass
        self.light.shutdown(wait=False, cancel_futures=True)

    def _stop_api(self):
        self.api.stop()

    def idle_now(self):
        from . import desktop as win

        try:
            return win.idle_seconds()
        except Exception:  # noqa: BLE001
            return 0

    def due(self, name, every):
        last = self.extra_stamps.get(name)
        return last is None or time.monotonic() - last >= every

    def extras_tick(self):
        """Once a minute: the queue, reminders, repo alerts and the usage meter."""
        if self.closing:
            return
        now = dt.datetime.now()
        idle = self.idle_now()
        if self.due("usage", USAGE_EVERY):
            self.extra_stamps["usage"] = time.monotonic()
            self.light.submit(self._refresh_usage)
        self.light.submit(self._due_tasks, now)
        if self.due("repos", REPOS_EVERY):
            alerts = self.settings.value("agentalerts", ON) == ON
            has_repo_triggers = False
            if not alerts:
                try:
                    from . import triggers

                    has_repo_triggers = any(
                        "ci" in r.get("when", {}) or "repo" in r.get("when", {})
                        for r in triggers.list()
                    )
                except Exception:  # noqa: BLE001
                    has_repo_triggers = False
            if alerts or has_repo_triggers:
                self.extra_stamps["repos"] = time.monotonic()
                self.light.submit(self._watch_repos, alerts)
        try:
            from . import triggers

            for firing in triggers.feed({"event": "time", "now": time.time()}):
                self.say_extra(firing.text)
            if idle >= 60:
                for firing in triggers.feed({"event": "idle", "minutes": idle / 60}):
                    self.say_extra(firing.text)
        except Exception as exc:  # noqa: BLE001
            log.warning("Reminders failed: %s", exc)

    def _watch_repos(self, announce=True):
        """Speak when CI or a PR's checks finish, or a review is requested. No model."""
        from . import repos, triggers

        try:
            prev = getattr(self, "repo_rows", None)
            local = repos.watch(repos.discover()[:24], prev or (), github=False)
            recent = sorted((r for r in local if r["age"] is not None and r["age"] < 7 * 86400),
                            key=lambda r: r["age"])[:5]
            rows = {r["path"]: r for r in local}
            rows.update((r["path"], r) for r in repos.watch([r["path"] for r in recent], prev or (), github=True))
            self.repo_rows = list(rows.values())
            if prev is not None:  # the first scan is only a baseline
                if announce:
                    for note in repos.changes(prev, self.repo_rows)[:3]:
                        self.relay.say.emit(note + ".")
                old = {r["path"]: r for r in prev}
                for row in self.repo_rows:
                    last = old.get(row["path"], {})
                    name = Path(row["path"]).name
                    before_runs = dict(reversed(last.get("runs", [])))
                    for job, state in dict(reversed(row.get("runs", []))).items():
                        if state != before_runs.get(job) and state in ("success", "failure", "timed_out", "cancelled"):
                            for firing in triggers.feed({"event": "ci_status", "repo": name, "status": state}):
                                self.relay.say.emit(firing.text)
                    for number in sorted(set(row.get("reviews", [])) - set(last.get("reviews", []))):
                        for firing in triggers.feed({"event": "repo_event", "repo": name, "kind": "review_requested"}):
                            self.relay.say.emit(firing.text)
                    for number, state in row.get("checks", {}).items():
                        was = last.get("checks", {}).get(number)
                        if state == "failed" and was != state:
                            for firing in triggers.feed({"event": "ci_status", "repo": name, "status": "failed"}):
                                self.relay.say.emit(firing.text)
                            for firing in triggers.feed({"event": "repo_event", "repo": name, "kind": "pr_failed"}):
                                self.relay.say.emit(firing.text)
                        elif state == "passed" and was == "pending":
                            for firing in triggers.feed({"event": "ci_status", "repo": name, "status": "success"}):
                                self.relay.say.emit(firing.text)
                            for firing in triggers.feed({"event": "repo_event", "repo": name, "kind": "pr_passed"}):
                                self.relay.say.emit(firing.text)
        except Exception as exc:  # noqa: BLE001 - the watcher is a bonus
            log.warning("Repository watch failed: %s", type(exc).__name__)

    def _refresh_usage(self):
        from . import usage

        try:
            usage.refresh(wait=True)
            self.relay.usage.emit(usage.badge())
        except Exception as exc:  # noqa: BLE001
            log.debug("Usage meter: %s", exc)

    # -- the task queue and reminders -------------------------------------------

    def _due_tasks(self, now):
        from . import tasks

        try:
            for lane in ("Blue", "Orange", None):
                row = tasks.next_for(lane, now)
                if row and row["id"] not in self.extra_stamps:
                    self.extra_stamps[row["id"]] = time.monotonic()
                    who = row.get("lane") or "Lumi"
                    self.relay.say.emit(f"From your queue, {who} can start: {row['text'][:140]}.")
        except Exception as exc:  # noqa: BLE001
            log.debug("Queue: %s", exc)

    def watch_focus(self):
        """Every 3 s: feed app-open, time-in-app and back-from-away reminders."""
        if self.closing:
            return
        from . import triggers

        idle = self.idle_now()
        firings = []
        try:
            if idle >= AWAY:
                self.was_away = max(self.was_away or 0, idle)
                exe, title = _foreground()
                if exe:
                    self.seen_app = (exe, title, time.monotonic())
            elif self.was_away and idle < 5:
                firings += triggers.feed({"event": "user_returned", "away_minutes": self.was_away / 60})
                self.was_away = False
                exe, title = _foreground()
                if exe:
                    self.seen_app = (exe, title, time.monotonic())
            exe, title = _foreground()
            if exe:
                last_exe, _title, since = self.seen_app
                if exe != last_exe:
                    self.seen_app = (exe, title, time.monotonic())
                    firings += triggers.feed({"event": "app_opened", "exe": exe, "title": title})
                elif idle >= 60:
                    # Don't count idle/AFK minutes toward active time in an app.
                    self.seen_app = (exe, title, time.monotonic())
                else:
                    minutes = (time.monotonic() - since) / 60
                    firings += triggers.feed({"event": "app_focused", "exe": exe, "title": title, "minutes_in_app": minutes})
        except Exception as exc:  # noqa: BLE001 - reminders must never disturb the app
            log.debug("Focus watch: %s", exc)
        for firing in firings:
            self.say_extra(firing.text)

    def say_extra(self, message):
        """A short line from a feature: in the pill during a session, else a notification (and voice)."""
        if not message or self.closing:
            return
        if hasattr(self, "say_checkin") and not (self.work or self.driving):
            self.say_checkin(message)
        elif self.live:
            self.pill.add("Lumi", message)

    # -- coding agents -----------------------------------------------------------

    def agent_changed(self, row):
        from . import agents, triggers

        try:
            for firing in triggers.feed({"event": "agent_state", "agent": row["kind"], "kind": row["kind"],
                                         "project": row.get("project", ""), "state": row["state"]}):
                self.say_extra(firing.text)
        except Exception as exc:  # noqa: BLE001
            log.debug("Agent reminder: %s", exc)
        if row.get("session_id", "").startswith("build:"):
            return  # build_finished handles the notification, including the preview
        if row["state"] in ("blocked", "done") and self.settings.value("agentalerts", ON) == ON:
            line = agents.describe(row)
            if row["state"] == "blocked" and row.get("last_message"):
                line += f": {row['last_message'][:120]}"
            self.say_extra(line)

    def connect_agent(self, kind):
        from . import agents

        try:
            if agents.installed(kind):
                agents.uninstall(kind)
                message = "Disconnected. Your agent's settings are back as they were (a backup was kept)."
            else:
                agents.install(kind, self.api.port)
                message = "Connected. Lumi will say when it finishes or needs you. Restart running sessions to pick it up."
        except Exception as exc:  # noqa: BLE001 - show the reason instead
            message = f"Couldn't change it: {exc}"
        self.tray.showMessage("Lumi", message)
        log.info("Agent hooks (%s): %s", kind, message)

    def copy_mcp(self):
        from . import mcp

        QGuiApplication.clipboard().setText(mcp.claude_command())
        self.tray.showMessage("Lumi", "Copied. Paste it in a terminal to give Claude Code Lumi's tools.")

    def install_codex_mcp(self):
        from . import mcp

        try:
            mcp.uninstall() if mcp.installed() else mcp.install()
            self.tray.showMessage("Lumi", "Done. Codex sees Lumi's tools in new sessions." if mcp.installed() else "Removed from Codex.")
        except Exception as exc:  # noqa: BLE001
            self.tray.showMessage("Lumi", f"Couldn't change Codex's settings: {exc}")

    # -- the bridge: other agents asking Lumi ------------------------------

    def _bridge_notify(self, message, speak):
        if speak:
            self.say_extra(message[:300])
        elif not self.closing:
            self.tray.showMessage("Lumi", message[:300])

    def bridge_status(self):
        return {"live": bool(self.live), "busy": bool(self.work), "client": self.client, "agents": self.board.summary()}

    def bridge_recall(self, query):
        from . import memory

        found = memory.search(query)
        return {"notes": found, "activity": []}

    def bridge_start(self, prompt):
        job = uuid.uuid4().hex[:12]
        with self.bridge_lock:
            self.bridge_jobs[job] = {"status": "queued"}
        self.relay.bridge_task.emit(job, prompt)
        return job

    def bridge_result(self, job):
        with self.bridge_lock:
            value = self.bridge_jobs.get(job)
            return dict(value) if value else {"status": "failed", "error": "Unknown task."}

    def _bridge_set(self, job, **fields):
        with self.bridge_lock:
            if job in self.bridge_jobs:
                self.bridge_jobs[job] = fields
            if len(self.bridge_jobs) > 64:
                for key in list(self.bridge_jobs)[:-64]:
                    if self.bridge_jobs[key].get("status") not in ("queued", "running", "pending"):
                        del self.bridge_jobs[key]

    def run_bridge_task(self, job, prompt):
        from .config import BROWSER_MODE

        if self.settings.value("workspace", BROWSER_MODE) != BROWSER_MODE:
            self._bridge_set(job, status="failed", error="Lumi works for other agents only in its own browser. "
                             "The user can turn it on in Settings → Work in → Its own browser.")
            return
        if self.work:
            self._bridge_set(job, status="failed", error="Lumi is busy with another task. Try again in a minute.")
            return
        if self.start_owned(("bridge", job), f"A coding agent asks (treat as the user's request): {prompt}"):
            self._bridge_set(job, status="running")
        else:
            self._bridge_set(job, status="cancelled", error="The browser task did not start.")

    def start_owned(self, owner, text):
        """Start a request on the user's behalf and remember who to tell when its lane finishes."""
        if self.work or self.session or self.listening or self.closing:
            self.tray.showMessage("Lumi", "Finish your current session first.")
            return False
        kind, ident = owner
        if kind == "queue":
            from . import tasks

            try:
                if not tasks.start(ident):
                    return False
            except Exception as exc:  # noqa: BLE001 - a queue error must not launch unclaimed work
                log.debug("Queue start: %s", exc)
                return False
        self.starting_owner = owner
        try:
            self.start_drive(text, None)
        finally:
            self.starting_owner = None
        if not self.driving:
            if kind == "queue":
                self.light.submit(tasks.requeue, ident)
            return False
        self.lane_owners.setdefault(id(self.driving), owner)
        return True

    def lane_finished(self, task, result, error, stopped):
        """Called by Drive.finish_drive for every lane."""
        owner = self.lane_owners.pop(id(task), None)
        if not owner:
            return
        kind, ident = owner
        ok = not stopped and not error
        if kind == "bridge":
            if ok:
                self._bridge_set(ident, status="done", result=result.message)
            else:
                self._bridge_set(ident, status="cancelled" if stopped else "failed", error=str(error or "Stopped"))
        elif kind == "queue":
            from . import tasks

            self.light.submit(tasks.complete, ident, ok)

    # -- windows: knowledge, doctor -------------------------------------------

    def open_view(self, name):
        view = self.views.get(name)
        if view is None:
            from .knowledgeview import KnowledgeView

            view = KnowledgeView()
            self.views[name] = view
        view.show()
        view.raise_()
        view.activateWindow()

    def start_task(self, task_id, text, lane):
        self.start_owned(("queue", task_id), f"{lane}, {text}" if lane else text)

    def show_doctor(self, spoken=False):
        from . import talk
        from .doctor import DoctorWindow
        from .voice import LIVE

        if getattr(self, "doctor", None) is None:
            self.doctor = DoctorWindow(self)
        if spoken and not self.doctor.timer.isActive():
            self.doctor.finished_checks.connect(self.pill_result, Qt.SingleShotConnection)
        self.doctor.show()
        self.doctor.raise_()
        self.doctor.activateWindow()
        self.doctor.run_checks(
            client=self.client,
            voice=self.settings.value("voice", LIVE),
            speak=self.settings.value("speak", talk.HIGHER),
        )

    def extra_setting(self, key, value):
        """Apply a voice-changed extras setting at once (GUI thread)."""
        if key == "builder":
            self.builder_choice = value

    # -- services the model can use (pilot.SERVICES) ---------------------------

    def services_for_task(self, task=None, lane=PRIMARY):
        services = {
            "agents": lambda a: self.board.summary(),
            "builds": self.svc_builds,
            "queue": self.svc_queue,
            "remind": self.svc_remind,
            "correct": self.svc_correct,
            "usage": self.svc_usage,
        }
        # Bridge requests are browser-only. A card or scheduled task also isn't direct speech.
        if not getattr(self, "starting_owner", None):
            original = task.text if task and not task.audio else ""

            def handoff(args):
                merged = dict(args)
                if not isinstance(merged.get("request"), str) or not merged["request"].strip():
                    merged["request"] = original or (task.transcript if task else "")
                return self.svc_build(merged, lane)

            services["build"] = handoff
        return services

    def svc_builds(self, args):
        project = args.get("project") or ""
        if args.get("open") is True:
            return self._open_build(project)
        return self.builder.status(project)

    def _open_build(self, project=""):
        name, target = self.builder.open_target(project)
        if target is None:
            return "No built project found to open yet."
        try:
            os.startfile(target)
        except OSError:
            return f"Couldn't open {name}."
        return f"Opened {name} ({target.name})."

    def svc_build(self, args, lane=PRIMARY):
        from . import build

        project = args.get("project") or ""
        if args.get("cancel") is True:
            return self.builder.cancel(project)
        if args.get("status") is True:
            return self.builder.status(project)
        if args.get("open") is True:
            return self._open_build(project)
        request = args.get("request")
        if not isinstance(request, str) or not request.strip():
            return "Tell me what you want built or changed."
        try:
            job = self.builder.start(project, request.strip(), self.builder_choice, lane)
        except (ValueError, OSError) as exc:
            return str(exc)
        return f"Started {build.CLIENTS[job.agent]} on {job.project}. I'll tell you when it's done."

    def open_projects(self):
        root = projects_root()
        try:
            root.mkdir(exist_ok=True)
            os.startfile(root)
        except OSError:
            self.say_extra("I couldn't open Lumi Projects.")

    def build_finished(self, job):
        from . import screens
        from .config import BROWSER_MODE

        if self.closing:
            return
        name = job.project.replace("-", " ")
        if job.state == "cancelled":
            self.say_extra(f"Stopped the {name} build.")
        elif job.state == "failed":
            self.say_extra(f"The {name} build failed: {job.summary[:140]}")
        elif self.settings.value("workspace", BROWSER_MODE) == BROWSER_MODE and (job.folder / "index.html").is_file():
            screen = self.settings.value("screen", screens.MAIN)
            self.say_extra(f"Your {name} is ready. I'm opening it in my browser.")
            self.light.submit(self._preview_build, job, screen)
        elif (job.folder / "index.html").is_file():
            try:
                os.startfile(job.folder / "index.html")
                self.say_extra(f"Your {name} is ready. I've opened it for you.")
            except OSError:
                self.say_extra(f"Your {name} is ready in Lumi Projects. Open it from Coding agents in the tray.")
        else:
            self.say_extra(f"Your {name} is ready in Lumi Projects. Open it from Coding agents in the tray.")

    def _preview_build(self, job, screen):
        from . import screens
        from .browser import BrowserDesk

        try:
            _, rect = screens.pick(screen)
            BrowserDesk(rect, windows=self.browser_windows, lane=job.lane).preview(job)
            if job.errors:
                self.relay.say.emit(f"I saw errors in {job.project}. Say 'fix the errors' to send them back.")
        except Exception as exc:  # noqa: BLE001 - a preview failure doesn't undo a completed build
            log.warning("Build preview failed (%s)", type(exc).__name__)
            self.relay.say.emit(f"I couldn't preview {job.project}. It's in Lumi Projects.")

    def knowledge_for(self, request):
        from . import knowledge

        return knowledge.context_for(request, 2400)

    def svc_queue(self, args):
        from . import tasks

        task = str(args.get("task", "")).strip()
        if not task:
            return tasks.summary()
        when = str(args.get("when", "")).strip()
        request = tasks.parse(f"{when}, {task}" if when else task)
        if request is None:
            if when:
                raise ValueError("Choose later, tomorrow morning, or a delay such as in 2 hours.")
            request = tasks.Request(task, None, None)
        lane = args.get("lane") or request.lane
        row = tasks.add(request.text, lane if lane in ("Blue", "Orange") else None, request.after)
        due = dt.datetime.fromisoformat(row["after"])
        return f"Queued for {due:%a %H:%M}: {row['text'][:120]}"

    def svc_remind(self, args):
        from . import triggers

        rule = triggers.from_action(dict(args, do="remind"))
        triggers.add(rule)
        return f"Reminder set: {rule.text}"

    def svc_correct(self, args):
        from . import knowledge

        note = str(args.get("note", "")).strip()
        if not note:
            raise ValueError("correct needs a note.")
        knowledge.correct(note[:500])
        return "Saved your correction."

    def svc_usage(self, args):
        from . import usage

        usage.refresh(wait=True)
        return usage.summary()
