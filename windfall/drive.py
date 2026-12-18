"""Qt integration for automatic desktop control, interruption and one-step review."""

import re
import threading
import time
from dataclasses import dataclass, field

from PySide6.QtCore import Qt, QTimer

from . import desktop as win
from . import screens, talk
from .browser import BrowserDesk
from .catalog import FAST_FREE
from .codex import Conversation
from .config import ALONGSIDE, BROWSER_MODE, SCREEN_MODE
from .listen import ready as speech_ready
from .listen import warm as warm_speech
from .log import log
from .overlay import GREEN
from .pilot import PROTOCOL, Task, countdown
from .plan import DRIVE
from .providers import CODEX, LOCAL, Stopped, check
from .voice import DIRECT, LIVE, WINDOWS, dictate
from .widgets import Sheet, button, label, preview
from .wispr import API, FLOW, PAUSE, FlowTurn, apply_pause, stream
from .workspace import Desktop

STOP_WORDS = {"stop", "stop it", "stop that", "cancel", "cancel that", "never mind", "nevermind", "wait stop",
              "stop listening", "end session", "that's enough", "enough"}


def spoken(value):
    """Lower case words without punctuation: the finishing pass writes "Stop, stop."."""
    return " ".join(re.sub(r"[^\w\s']", " ", value).casefold().split()) if isinstance(value, str) else ""


def is_stop(value):
    said = spoken(value)
    words = said.split()
    return said in STOP_WORDS or said.startswith(("stop ", "cancel ")) or (
        len(words) in (2, 3) and len(set(words)) == 1 and words[0] in STOP_WORDS
    )


@dataclass
class Review:
    view: object
    action: object
    target: str
    reason: str
    decision: threading.Event = field(default_factory=threading.Event)
    approved: bool = False
    seconds: int = 0


class Drive:
    def make_chat(self, model, desktop=None):
        desktop = self.desktop_mode() if desktop is None else desktop
        speed = str(self.settings.value("speed", "Auto"))
        fast = speed.startswith("Fast") or (speed == "Auto" and model in FAST_FREE)
        return Conversation(model, PROTOCOL if desktop else None, fast)

    def desktop_mode(self):
        return self.mode == DRIVE and self.target is None and self.client != LOCAL

    def authorize_display(self):
        key = ("desktop", self.client, self.model_id())
        if key in self.consent or self.settings.value("desktop_consent", False, bool):
            return True
        d = Sheet(self, "Drive this desktop?")
        d.info(
            f"While a task runs, {self.model_label()} sees screenshots of the screen Windfall works on and the names of open windows."
        )
        d.info(
            "Windfall moves the mouse, switches apps and types for you. It checks with you before sending, buying or deleting anything."
        )
        d.info("Use the mouse or keyboard any time: Windfall pauses until you're done, then carries on. Double-tap Escape or say “stop” to end.")
        d.body.addWidget(button("Allow", d.accept, "", "primary"))
        d.body.addWidget(button("Cancel", d.reject))
        if not d.exec():
            return False
        self.consent.add(key)
        self.settings.setValue("desktop_consent", True)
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
        browser = self.settings.value("workspace", SCREEN_MODE) == BROWSER_MODE
        win.gui.SetWindowLong(h, -20, self.pill_style | (0 if browser else 0x20))
        self.border.apply(screen, self.settings)
        for widget in (self.border, self.pill):
            win.user.SetWindowDisplayAffinity(int(widget.winId()), 0x11)

    def apply_setting(self, key, value, answer):
        """Change one of Windfall's own settings for the assistant (GUI thread)."""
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
        self.ghost_bridge.hide()
        if self.pill_style is not None:
            win.gui.SetWindowLong(int(self.pill.winId()), -20, self.pill_style)
            self.pill_style = None
            self.pill.passive_controls(False)
        if self.review_dialog:
            self.review_dialog.reject()
            self.review_dialog = None

    def start_drive(self, text, audio):
        if not self.authorize_display():
            if self.live:
                self.pause_voice()
                self.pill.status("Sharing cancelled")
            return
        if not self.live:
            self.live = True
            self.auto_mic = False
            self.pill.reset()
        self.input.clear()
        self.submit_pill(text)
        moved = self.settings.value("workspace", SCREEN_MODE) != BROWSER_MODE and bool(ALONGSIDE.search(text or ""))
        if moved:
            # "Play 2048 while I work": its own browser and pointer, so you keep yours.
            self.settings.setValue("workspace", BROWSER_MODE)
        task = Task(text, self.client, self.model_id(), audio=audio)
        if moved:
            task.where = "Windfall just switched to its own browser because the user wants to keep working meanwhile."
        elif self.settings.value("workspace", SCREEN_MODE) != BROWSER_MODE:
            task.where = (
                "Workspace: the user's real screen, mouse and keyboard; you pause whenever they touch them. "
                "If they want you to work while they work, set workspace browser (your own Brave window and "
                "pointer) and tell them it starts from their next request. Never say you can't work alongside them."
            )
        self.driving = task
        self.desktop_hud()
        if self.client == CODEX:
            if self.chat is None or self.chat.model != task.model or self.chat.closed.is_set():
                self.end_chat()
                self.chat = self.make_chat(task.model)
            task.conversation = self.chat
        else:
            task.previous = self.pill.previous

        def report(status, transcript):
            self.drive_status.emit(task, status, transcript)

        def review(view, action, target, reason):
            ticket = Review(view, action, target, reason, seconds=countdown(action, target))
            self.drive_review.emit(task, ticket)
            while not ticket.decision.wait(0.06):
                check(task.stop)
            if not ticket.approved:
                raise Stopped()
            task.stop.wait(0.2)
            check(task.stop)

        def configure(key, value):
            reply, done = [], threading.Event()
            self.setting_request.emit(key, value, (reply, done))
            if not done.wait(3) or not reply:
                raise RuntimeError("Windfall didn't apply that setting in time.")
            if isinstance(reply[0], Exception):
                raise RuntimeError(str(reply[0]))
            return reply[0]

        task.configure = configure

        def worker():
            task.stop.wait(0.22)
            check(task.stop)
            _, rect = screens.pick(self.settings.value("screen", screens.MAIN))
            if self.settings.value("workspace", SCREEN_MODE) == BROWSER_MODE:
                # Only Windfall's own browser: your mouse, keyboard and windows stay yours.
                task.instant = False
                self.ghost_bridge.color = self.settings.value("color", GREEN)
                desk = BrowserDesk(rect, pointer=self.ghost_bridge.point)
            else:
                desk = Desktop(self.ink_bridge, self.settings.value("color", GREEN), rect)
            return task.run(desk, report, review)

        self.spawn(worker, task.stop, True, soft=True)
        if self.driving is task:
            self.listen_while_driving(task)

    def listen_while_driving(self, task):
        # Input methods that don't require a focused text box can interrupt
        # an in-flight task. Flow's desktop paste must wait for the composer.
        engine = self.settings.value("voice", WINDOWS)
        # Flow pastes into the focused box, so it can only listen mid-task when
        # the assistant doesn't need your keyboard: in its own browser.
        browser = self.settings.value("workspace", SCREEN_MODE) == BROWSER_MODE
        heard = lambda _: None
        if engine == FLOW and speech_ready():
            # Mid-task, Flow would need keyboard focus: on the whole screen it
            # pastes your correction into the app being driven, and in its own
            # browser it pulls focus to the pill while you type elsewhere. So
            # Windfall's own on-device recognizer listens for "wait, no…"
            # instead, without touching focus. Flow still takes the next request.
            engine = LIVE
            warm_speech(PAUSE[0])
        if engine == LIVE:

            def heard(text):  # show the words as you say them, so you know it's listening
                if text.startswith("“") and not stop.is_set():
                    self.drive_status.emit(task, "Heard " + text, "")
        if not self.auto_mic or not (engine in (LIVE, DIRECT, API, WINDOWS) or (engine == FLOW and browser)):
            return
        self.steering = stop = threading.Event()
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
            except Exception:
                if not stop.is_set():
                    self.steer_request.emit(task, stop, None)

        threading.Thread(target=listen, daemon=True).start()

    def stop_steering(self):
        if self.steering:
            self.steering.set()
            self.steering = None

    def rearm_steering(self, task):
        if self.driving is task and not task.stop.is_set() and self.steering is None:
            self.listen_while_driving(task)

    def redirect_drive(self, task, token, value):
        if token is self.listening:
            self.transcript(token, value, None if value else RuntimeError("Microphone interrupted."))
            return
        if token is not self.steering or self.driving is not task or task.stop.is_set():
            return
        self.stop_steering()
        if self.flow_turn:
            self.flow_turn = None
            self.flow_grace = time.monotonic() + 2.5  # ignore Flow's late paste
        if isinstance(value, str) and talk.is_echo(value):
            self.listen_while_driving(task)  # that was Windfall's own voice
            return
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
        if not isinstance(value, str) or is_stop(value):
            # Audio for the model, or an explicit stop: end this task.
            task.stop.set()
            self.next_voice = value
            return
        # Anything else adjusts the task in flight, without starting over.
        task.steer(value)
        self.pill.add("You", value)
        self.pill.status("Got it, adjusting", True)
        self.listen_while_driving(task)

    def show_progress(self, task, status, transcript):
        if self.driving is not task or task.stop.is_set() or self.review_dialog:
            return
        if transcript and self.pill.entries and self.pill.entries[-1] == ("You", "Voice message"):
            self.pill.replace_voice(transcript)
            self.pill.panel.hide()
            self.pill.position()
        self.pill.status(status, True)

    def review_step(self, task, ticket):
        if self.driving is not task or task.stop.is_set():
            return
        self.stop_steering()
        try:
            self.interrupt.arm(task.stop)
        except RuntimeError:
            task.stop.set()
            return
        d = Sheet(self, "Going ahead in a moment" if ticket.seconds else "Okay to do this?")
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
        detail = ticket.action.label() + " • " + ticket.target[:120]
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
        if ticket.seconds:

            left = [ticket.seconds]
            go = button(f"Do it now ({left[0]})", d.accept, "", "primary")
            d.body.addWidget(go)
            d.body.addWidget(button("Cancel", d.reject))
            timer = QTimer(d)

            def tick():
                left[0] -= 1
                if left[0] <= 0:
                    timer.stop()
                    d.accept()
                else:
                    go.setText(f"Do it now ({left[0]})")
                    self.pill.status(f"Going ahead in {left[0]}…", True)

            timer.timeout.connect(tick)
            timer.start(1000)
        else:
            d.body.addWidget(button("Go ahead", d.accept, "", "primary"))
            d.body.addWidget(button("Stop", d.reject))

        def finish(result):
            self.review_dialog = None
            if self.driving is task and not task.stop.is_set() and result:
                try:
                    self.interrupt.arm(task.stop, True, soft=True)
                    ticket.approved = True
                    self.listen_while_driving(task)
                except RuntimeError:
                    task.stop.set()
            else:
                task.stop.set()
            ticket.decision.set()

        d.finished.connect(finish)
        d.show()
        d.raise_()
        self.pill.status(f"Going ahead in {ticket.seconds}…" if ticket.seconds else "Waiting for approval", True)

    def finish_drive(self, result, error):
        task = self.driving
        self.driving = None
        if not error and not task.stop.is_set() and result.verb != "stop" and task.added:
            # The user kept talking as the task finished: carry on with that.
            self.stop_steering()
            self.release_hud()
            self.pill_result(result.message)
            self.start_drive(" ".join(task.added), None)
            return
        # A reply can arrive in the middle of the user's next sentence.
        # Keep the in-flight utterance and deliver it to the regular composer.
        if self.steering and not task.stop.is_set() and not error and result.verb != "stop":
            self.listening = self.steering
            self.steering = None
        else:
            self.stop_steering()
        self.release_hud()
        if self.next_voice and not self.interrupt.cause:
            value = self.next_voice
            self.next_voice = None
            if isinstance(value, str) and spoken(value) in STOP_WORDS:
                self.dismiss()
                return
            # The interrupted turn was cancelled cleanly, so keep the conversation.
            self.pill.add("Windfall", "Stopped the previous task.")
            self.start_drive(
                value if isinstance(value, str) else "Voice message",
                value if isinstance(value, bytes) else None,
            )
            return
        if task.stop.is_set() or isinstance(error, Stopped):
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
        elif result.verb == "stop":
            self.dismiss()
        else:
            self.pill.previous = f"User: {task.text[:1200]}\nAssistant: {result.message[:1200]}"
            self.pill_result(result.message)
            if self.listening:
                self.pill.status("Listening")
                self.pill.wave.timer.start(60)
                try:
                    self.interrupt.arm(self.listening)
                except RuntimeError:
                    self.pause_voice()
                    self.pill.status("Mic paused")
