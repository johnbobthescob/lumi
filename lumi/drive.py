"""Qt integration for automatic desktop control, interruption and one-step review."""

import re
import threading
import time
from dataclasses import dataclass, field

from PySide6.QtCore import Qt, QTimer

from . import desktop as win
from . import memory, screens, talk
from .antigravity import Conversation as HeliumConversation
from .browser import BrowserDesk
from .catalog import FAST_FREE
from .codex import Conversation
from .config import ALONGSIDE, BROWSER_MODE, FULL_TRUST, SCREEN_MODE, STANDARD_TRUST
from .lanes import PRIMARY, Lanes, is_stop, route
from .listen import ready as speech_ready
from .listen import warm as warm_speech
from .log import log
from .overlay import GREEN
from .pilot import PROTOCOL, Task
from .plan import DRIVE
from .providers import ANTIGRAVITY, CODEX, LOCAL, Stopped, check
from .voice import DIRECT, LIVE, WINDOWS, dictate
from .widgets import Sheet, button, label, preview
from .wispr import API, FLOW, PAUSE, FlowTurn, apply_pause, stream
from .workspace import Desktop

__all__ = ["Drive", "Review", "is_stop"]

# "Check yourself": open Test & repair instead of asking the model.
SELF_CHECK = re.compile(
    r"(?:please )?(?:check|test|diagnose) yourself[.!?]?|run (?:a )?(?:self[- ]check|diagnostics?)[.!?]?", re.IGNORECASE
)


@dataclass
class Review:
    view: object
    action: object
    target: str
    reason: str
    decision: threading.Event = field(default_factory=threading.Event)
    approved: bool = False


class Drive:
    @property
    def driving(self):
        lane = self.lanes.latest
        return lane.task if lane else None

    @property
    def chat(self):
        return self.chats.get(PRIMARY)

    @chat.setter
    def chat(self, chat):
        self.chats[PRIMARY] = chat

    def make_chat(self, model, desktop=None):
        if self.client == ANTIGRAVITY:
            return HeliumConversation(model)
        desktop = self.desktop_mode() if desktop is None else desktop
        speed = str(self.settings.value("speed", "Auto"))
        fast = speed.startswith("Fast") or (speed == "Auto" and model in FAST_FREE)
        server = next((chat.server for chat in self.chats.values()), None)
        return Conversation(model, PROTOCOL if desktop else None, fast, server)

    def desktop_mode(self):
        return self.mode == DRIVE and self.target is None and self.client != LOCAL

    def authorize_display(self):
        workspace = self.settings.value("workspace", BROWSER_MODE)
        if workspace not in (BROWSER_MODE, SCREEN_MODE):
            return False
        key = ("desktop", workspace, self.client, self.model_id())
        saved = f"display_consent/{self.client}/{workspace}"
        if key in self.consent or self.settings.value(saved, False, bool):
            return True
        d = Sheet(self, "Allow Lumi to work?")
        d.info(
            f"While a task runs, {self.model_label()} sees screenshots and window or tab titles from {workspace}."
        )
        if self.client == ANTIGRAVITY:
            d.info("Antigravity may keep its own history, including shared images, after the Lumi session ends.")
        d.info(
            "In its own browser, Lumi works in a separate window. In Whole screen mode, Lumi controls your mouse and keyboard and pauses when you use them."
        )
        d.info("Lumi checks with you before sending, buying or deleting anything. Double-tap Escape or say “stop” to end.")
        d.body.addWidget(button("Allow", d.accept, "", "primary"))
        d.body.addWidget(button("Cancel", d.reject))
        if not d.exec() or key[2:] != (self.client, self.model_id()):
            return False
        self.consent.add(key)
        self.settings.setValue(saved, True)
        return True

    def desktop_hud(self):
        # Release the composer before any capture or input. Exclude our own
        # layered windows from capture and let pointer events pass through.
        self.hide()
        self.pill.hide()
        screen = screens.qt_screen(self.settings.value("screen", screens.MAIN))
        self.pill.present(screen, passive=True)
        self.pill.panel.hide()
        self.pill.position()
        self.pill.status("Looking…", True)
        h = int(self.pill.winId())
        self.pill_style = win.gui.GetWindowLong(h, -20)
        # On the whole screen the pill lets clicks through. In browser mode the
        # assistant never clicks your screen, so the pill stays usable and can
        # take Flow's dictation while a task runs.
        browser = self.settings.value("workspace", BROWSER_MODE) == BROWSER_MODE
        win.gui.SetWindowLong(h, -20, self.pill_style | (0 if browser else 0x20))
        self.border.apply(screen, self.settings)
        for widget in (self.border, self.pill):
            win.user.SetWindowDisplayAffinity(int(widget.winId()), 0x11)

    def apply_setting(self, key, value, answer):
        """Change one of Lumi's own settings for the assistant (GUI thread)."""
        reply, done = answer
        try:
            if key == "shortcut" and not self.register(value):
                raise RuntimeError("That shortcut is taken by another app. Try a different one.")
            self.settings.setValue(key, value)
            later = False
            if key == "pause":
                apply_pause(value)
            elif key == "voice":
                later = True
                if value == LIVE:
                    warm_speech(PAUSE[0])
            elif key == "speak":
                if value in talk.VOICES:
                    talk.prepare()
                    talk.warm()
                else:
                    talk.hush()
            elif key in ("screen", "workspace"):
                later = True
            elif key == "builder" and hasattr(self, "extra_setting"):
                self.extra_setting(key, value)
            if key in ("color", "style", "opacity") and self.driving is not None:
                self.border.apply(self.pill.active_screen, self.settings)
            if key in ("color", "corner"):
                self.pill.recolor()
                self.pill.position()
            reply.append("takes effect from the next request" if later else "applied now")
        except (RuntimeError, ValueError) as exc:
            reply.append(exc)
        finally:
            done.set()

    def release_hud(self):
        for pointer in self.pointers.values():
            pointer.hide()
        self.reviews.clear()
        if self.pill_style is not None:
            win.gui.SetWindowLong(int(self.pill.winId()), -20, self.pill_style)
            self.pill_style = None
            self.pill.passive_controls(False)
        if self.review_dialog:
            self.review_dialog.reject()
            self.review_dialog = None

    def start_drive(self, text, audio):
        if not audio and SELF_CHECK.fullmatch((text or "").strip()):
            self.show_doctor(spoken=True)
            return
        moved = self.settings.value("workspace", BROWSER_MODE) != BROWSER_MODE and bool(ALONGSIDE.search(text or ""))
        if moved:
            self.settings.setValue("workspace", BROWSER_MODE)
        workspace = self.settings.value("workspace", BROWSER_MODE)
        if not self.authorize_display() or self.settings.value("workspace", BROWSER_MODE) != workspace:
            if self.live:
                self.pause_voice()
                self.pill.status("Sharing cancelled")
            return
        if not self.live:
            self.live = True
            self.auto_mic = False
            self.pill.reset()
        if hasattr(self, "prepare_voice"):
            self.prepare_voice()
        self.input.clear()
        browser = workspace == BROWSER_MODE
        self.lanes = Lanes(browser)
        action, name, request = route(text, self.lanes.active, browser)
        if action == "notice":
            self.pill_result(request, "Lumi")
            return
        self.submit_pill(text)
        self.start_lane(name, request, audio, moved)

    def start_lane(self, name, text, audio=None, moved=False):
        first = self.work is None
        browser = self.lanes.browser  # a setting change can't give a running lane the real mouse
        owner = getattr(self, "starting_owner", None)
        task = Task(
            text, self.client, self.model_id(), audio=audio, instant=not browser,
            origin=owner[0] if owner else "user",
            full_trust=self.settings.value("trust", STANDARD_TRUST) == FULL_TRUST,
        )
        if task.origin == "bridge" and not browser:
            raise RuntimeError("Agent tasks require the isolated browser.")
        if hasattr(self, "services_for_task") and task.origin != "bridge":
            task.services = self.services_for_task(task, name)
            task.knowledge = self.knowledge_for
        if moved:
            task.where = "Lumi just switched to its own browser because the user wants to keep working meanwhile."
        elif not browser:
            task.where = (
                "Workspace: the user's real screen, mouse and keyboard; you pause whenever they touch them. "
                "If they want you to work while they work, set workspace browser (your own browser window and "
                "pointer) and tell them it starts from their next request. Never say you can't work alongside them."
            )
        if task.origin != "bridge" and name == PRIMARY and hasattr(self, "checkin_context"):
            said = self.checkin_context()
            if said:
                task.where = "\n\n".join(filter(None, [said, task.where]))
        self.lanes.start(name, task)
        if getattr(self, "starting_owner", None) and hasattr(self, "lane_owners"):
            self.lane_owners[id(task)] = self.starting_owner
        if first:
            self.work = self.lanes
            self.began = time.monotonic()
            self.desktop_hud()
            try:
                self.interrupt.arm(self.lanes, not browser, soft=True)
            except RuntimeError as exc:
                self.complete(task.stop, None, exc)
                return
        if task.origin == "bridge":
            pass  # one-shot provider, separate from the user’s chats
        elif self.client in (CODEX, ANTIGRAVITY):
            chat = self.chats.get(name)
            if chat is None or chat.model != task.model or chat.closed.is_set():
                if chat:
                    chat.close()
                self.chats[name] = chat = self.make_chat(task.model)
            task.conversation = chat
        else:
            task.previous = self.previous.get(name, "")

        def report(status, transcript):
            self.drive_status.emit(task, status, transcript)

        def review(view, action, target, reason):
            ticket = Review(view, action, target, reason)
            self.drive_review.emit(task, ticket)
            while not ticket.decision.wait(0.06):
                check(task.stop)
            if not ticket.approved:
                raise Stopped()
            task.stop.wait(0.2)
            check(task.stop)
            return True

        def configure(key, value):
            reply, done = [], threading.Event()
            self.setting_request.emit(key, value, (reply, done))
            if not done.wait(3) or not reply:
                raise RuntimeError("Lumi didn't apply that setting in time.")
            if isinstance(reply[0], Exception):
                raise RuntimeError(str(reply[0])) from reply[0]  # noqa: TRY004 - forward a setting failure
            return reply[0]

        if task.origin != "bridge":
            task.configure = configure

        def worker():
            task.stop.wait(0.22)
            check(task.stop)
            _, rect = screens.pick(self.settings.value("screen", screens.MAIN))
            if browser:
                desk = BrowserDesk(rect, pointer=self.pointers[name].point, windows=self.browser_windows, lane=name)
            else:
                desk = Desktop(self.ink_bridge, self.settings.value("color", GREEN), rect)
            return task.run(desk, report, review)

        self.run_worker(worker, task.stop)
        self.listen_while_driving(task)
        self.lane_status()

    def listen_while_driving(self, task):
        if self.steering or not self.auto_mic:
            return
        # Input methods that don't require a focused text box can interrupt
        # an in-flight task. Flow's desktop paste must wait for the composer.
        engine = self.settings.value("voice", WINDOWS)
        # Flow pastes into the focused box, so it can only listen mid-task when
        # the assistant doesn't need your keyboard: in its own browser.
        running = getattr(self, "lanes", None)
        browser = running.browser if running else self.settings.value("workspace", BROWSER_MODE) == BROWSER_MODE
        if browser and engine == DIRECT:
            # Route words before sending anything to either model.
            engine = LIVE if speech_ready() else WINDOWS

        def heard(text):
            if engine == LIVE and text.startswith("“") and not stop.is_set():
                self.steering_heard = True
                self.drive_status.emit(stop, "Heard " + text, "")

        if engine == FLOW and speech_ready():
            # Mid-task, Flow would need keyboard focus: on the whole screen it
            # pastes your correction into the app being driven, and in its own
            # browser it pulls focus to the pill while you type elsewhere. So
            # Lumi's own on-device recognizer listens for "wait, no…"
            # instead, without touching focus. Flow still takes the next request.
            engine = LIVE
            warm_speech(PAUSE[0])
        if not (engine in (LIVE, DIRECT, API, WINDOWS) or (engine == FLOW and browser)):
            return
        self.steering = stop = threading.Event()
        self.steering_heard = False
        self.steering_engine = engine
        turn = None
        if engine == FLOW:
            self.flow_turn = turn = FlowTurn(int(self.pill.winId()))
            turn.on_voice = talk.hush

        def listen():
            try:
                while not stop.is_set():
                    if turn:
                        value = turn.listen(stop, lambda _: None)
                    elif engine == API:
                        value = stream(stop, lambda _: None)
                    else:
                        value = dictate(engine, stop, heard)
                    if value:
                        if not stop.is_set():
                            self.steer_request.emit(task, stop, value)
                        return
            except Exception:  # noqa: BLE001 - report microphone failure back to Qt
                if not stop.is_set():
                    self.steer_request.emit(task, stop, None)

        threading.Thread(target=listen, daemon=True).start()

    def stop_steering(self):
        if self.steering:
            self.steering.set()
            self.steering = None
        self.steering_heard = False
        self.steering_engine = None

    def rearm_steering(self, task):
        # Any lane still working gets the shared listener back.
        if self.driving and not self.driving.stop.is_set() and self.steering is None:
            self.listen_while_driving(self.driving)

    def redirect_drive(self, task, token, value):
        if token is self.listening:
            self.transcript(token, value, None if value else RuntimeError("Microphone interrupted."))
            return
        if token is not self.steering or not self.driving or self.lanes.is_set():
            return
        self.stop_steering()
        if self.flow_turn:
            self.flow_turn = None
            self.flow_grace = time.monotonic() + 2.5  # ignore Flow's late paste
        if not value:
            # The mic dropped (a device change, a recognizer hiccup). Listen
            # again by itself a few times, so a correction is never ignored.
            tries = getattr(task, "mic_tries", 0) + 1
            task.mic_tries = tries
            log.info("Mid-task microphone stopped (try %d)", tries)
            if tries <= 3:
                self.pill.status("Reconnecting mic…", True)
                QTimer.singleShot(500 * tries, lambda: self.rearm_steering(task))
            else:
                self.pill.status("Mic waiting · Esc ×2 stops", True)
            return
        task.mic_tries = 0
        if not isinstance(value, str):
            self.driving.stop.set()
            self.next_voice = value
            return
        if not talk.is_echo(value):
            self.route_voice(value)
        if self.driving and not self.driving.stop.is_set():
            self.listen_while_driving(self.driving)

    def route_voice(self, value):
        if hasattr(self, "builder") and re.fullmatch(r"(stop|cancel) (the |my )?build[.!?]?", value.strip(), re.IGNORECASE):
            self.pill.add("Lumi", self.builder.cancel())
            return
        action, name, text = route(value, self.lanes.active, self.lanes.browser)
        if action == "notice":
            self.pill.status(text, True)
            return
        if action == "start":
            self.pill.add("You", value)
            self.start_lane(name, text)
            return
        lane = self.lanes.active[name]
        if lane.task.stop.is_set():
            return
        if action == "stop":
            self.lanes.stop(name)
            if self.reviews and self.reviews[0][0] is lane.task and self.review_dialog:
                self.review_dialog.reject()
        else:
            self.lanes.address(name)
            if action == "steer":
                lane.task.steer(text)
                self.pill.add("You", value)
                lane.status = "Got it, adjusting"
        self.lane_status()

    def lane_status(self):
        if len(self.lanes.active) > 1:
            self.pill.lane_status(self.lanes.active)
        elif self.lanes.latest:
            self.pill.status(self.lanes.latest.status, True)

    def show_progress(self, task, status, transcript):
        # A shared utterance can outlive the worker that first opened the mic.
        if isinstance(task, threading.Event):
            if task is self.listening and self.live:
                self.pill.status(status)
                return
            if task is not self.steering or not self.driving:
                return
            task = self.driving
        lane = self.lanes.find(task.stop)
        if not lane or task.stop.is_set() or any(t is task for t, _ in self.reviews):
            return
        if transcript and self.pill.entries and self.pill.entries[-1] == ("You", "Voice message"):
            self.pill.replace_voice(transcript)
            self.pill.panel.hide()
            self.pill.position()
        lane.status = status
        self.lane_status()

    def review_step(self, task, ticket):
        lane = self.lanes.find(task.stop)
        if not lane or task.stop.is_set():
            return
        lane.status = "Waiting for approval"
        self.reviews.append((task, ticket))
        self.lane_status()
        self.next_review()

    def next_review(self):
        if self.review_dialog:
            return
        while self.reviews:
            task, ticket = self.reviews[0]
            lane = self.lanes.find(task.stop)
            if lane and not task.stop.is_set():
                break
            self.reviews.pop(0)
        else:
            return
        if not self.lanes.browser:
            self.stop_steering()
            try:
                self.interrupt.arm(self.lanes)
            except RuntimeError:
                task.stop.set()
                self.reviews.pop(0)
                return
        title = "Okay to do this?"
        d = Sheet(self, f"{lane.name} · {title}" if self.lanes.browser else title)
        self.review_dialog = d
        d.setAttribute(Qt.WA_DeleteOnClose)
        d.setWindowFlag(Qt.WindowStaysOnTopHint, True)
        d.setWindowFlag(Qt.WindowDoesNotAcceptFocus, True)
        d.setAttribute(Qt.WA_ShowWithoutActivating)
        d.info(ticket.reason)
        d.info(ticket.view.title[:100])
        shot = label("")
        shot.setPixmap(preview(ticket.view, ticket.action.point))
        d.body.addWidget(shot)
        detail = ticket.action.label() + (" • " + ticket.target[:120] if ticket.target else "")
        if len(detail) > 130:
            from PySide6.QtWidgets import QTextEdit

            content = QTextEdit()
            content.setPlainText(detail)
            content.setReadOnly(True)
            content.setFixedHeight(98)
            d.body.addWidget(content)
        else:
            d.info(detail)
        d.info(ticket.action.describe())
        d.body.addWidget(button("Go ahead", d.accept, "", "primary"))
        d.body.addWidget(button("Stop", d.reject))

        def finish(result):
            self.review_dialog = None
            if self.reviews:
                self.reviews.pop(0)
            if self.lanes.find(task.stop) and not task.stop.is_set() and result:
                try:
                    if not self.lanes.browser:
                        self.interrupt.arm(self.lanes, True, soft=True)
                        self.listen_while_driving(task)
                    ticket.approved = True
                    lane.status = "Continuing…"
                except RuntimeError:
                    task.stop.set()
            else:
                task.stop.set()
            ticket.decision.set()
            self.next_review()

        d.finished.connect(finish)
        d.show()
        d.raise_()
        self.lane_status()

    def finish_drive(self, lane, result, error):
        if self.lanes.is_set():
            self.dismiss()
            return
        name, task = lane.name, lane.task
        self.lanes.remove(name)
        self.pointers[name].hide()
        stopped = task.stop.is_set() or isinstance(error, Stopped) or (result and result.verb == "stop")
        if hasattr(self, "lane_finished"):
            self.lane_finished(task, result, error, stopped)
        if not stopped and not error and task.origin != "bridge":
            self.previous[name] = f"User: {task.text[:1200]}\nAssistant: {result.message[:1200]}"
            said = task.transcript or task.text
            if said != "Voice message":  # audio the model never transcribed says nothing
                memory.note(said, result.message, name)
            if task.added:
                # A late correction belongs to this same chat and window.
                self.pill.add(name, result.message)
                self.start_lane(name, " ".join(task.added))
                return
        if error and not stopped and task.origin != "bridge":
            said = task.transcript or task.text
            if said != "Voice message":
                memory.note(said, f"Failed: {error}", name)  # check-ins can offer another try
        if self.driving:
            message = "Stopped" if stopped else str(error)[:400] if error else result.message
            self.pill.add(name, message)
            self.listen_while_driving(self.driving)
            self.lane_status()
            return

        self.work = None
        self.interrupt.clear()
        # A reply can arrive in the middle of the user's next sentence.
        # Keep the open steering listener only if the user is already speaking,
        # or if it matches the chosen engine and won't record our own TTS over speakers.
        configured = self.settings.value("voice", WINDOWS)
        speaking = self.settings.value("speak", talk.HIGHER) in talk.VOICES and not talk.private_output()
        keep_mic = (
            self.steering
            and not stopped
            and not error
            and (
                getattr(self, "steering_heard", False)
                or (getattr(self, "steering_engine", configured) == configured and not speaking)
            )
        )
        if keep_mic:
            self.listening = self.steering
            self.steering = None
            self.steering_heard = False
            self.steering_engine = None
        else:
            self.stop_steering()
        self.release_hud()
        if self.next_voice:
            value = self.next_voice
            self.next_voice = None
            self.pill.add("Lumi", "Stopped the previous task.")
            self.start_drive("Voice message", value)
            return
        if stopped:
            self.dismiss()
            return
        if task.transcript:
            self.pill.replace_voice(task.transcript)
        if error:
            self.auto_mic = False
            self.pill_result(
                str(error)[:400] or "I stopped because I couldn't verify the target.", "Paused"
            )
            self.pill.status("Paused")
        else:
            self.pill.previous = self.previous.get(name, "")
            self.voice_lane = name if self.lanes.browser else None  # each agent has its own voice
            self.pill_result(result.message)
            if self.listening:
                self.pill.status("Listening")
                self.pill.wave.timer.start(60)
                try:
                    self.interrupt.arm(self.listening)
                except RuntimeError:
                    self.pause_voice()
                    self.pill.status("Mic paused")
