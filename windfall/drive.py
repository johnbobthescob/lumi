"""Qt integration for automatic desktop control, interruption and one-step review."""

import threading
from dataclasses import dataclass, field

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from . import desktop as win
from .codex import Conversation
from .pilot import PROTOCOL, Task
from .plan import DRIVE
from .providers import CODEX, LOCAL, Stopped, check
from .voice import DIRECT, WINDOWS, dictate
from .widgets import Sheet, button, label, preview
from .wispr import API, stream
from .workspace import Desktop


@dataclass
class Review:
    view: object
    action: object
    target: str
    reason: str
    decision: threading.Event = field(default_factory=threading.Event)
    approved: bool = False


class Drive:
    def make_chat(self, model, desktop=None):
        desktop = self.desktop_mode() if desktop is None else desktop
        fast = str(self.settings.value("speed", "Standard")).startswith("Fast")
        return Conversation(model, PROTOCOL if desktop else None, fast)

    def desktop_mode(self):
        return self.mode == DRIVE and self.target is None and self.client != LOCAL

    def authorize_display(self):
        key = ("desktop", self.client, self.model_id())
        if key in self.consent or self.settings.value("desktop_consent", False, bool):
            return True
        d = Sheet(self, "Drive this desktop?")
        d.info(
            f"While a task runs, {self.model_label()} sees screenshots of your main display and the names of open windows."
        )
        d.info(
            "Windfall moves the mouse, switches apps and types for you. It checks with you before sending, buying or deleting anything."
        )
        d.info("Move the mouse or press any key to take over instantly. Double-tap Escape to end.")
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
        self.pill.present(QApplication.primaryScreen(), passive=True)
        self.pill.panel.hide()
        self.pill.position()
        self.pill.status("Looking…", True)
        h = int(self.pill.winId())
        self.pill_style = win.gui.GetWindowLong(h, -20)
        win.gui.SetWindowLong(h, -20, self.pill_style | 0x20)
        self.border.apply(QApplication.primaryScreen(), self.settings)
        for widget in (self.border, self.pill):
            win.user.SetWindowDisplayAffinity(int(widget.winId()), 0x11)

    def release_hud(self):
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
        task = Task(text, self.client, self.model_id(), audio=audio)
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
            ticket = Review(view, action, target, reason)
            self.drive_review.emit(task, ticket)
            while not ticket.decision.wait(0.06):
                check(task.stop)
            if not ticket.approved:
                raise Stopped()
            task.stop.wait(0.2)
            check(task.stop)

        def worker():
            task.stop.wait(0.22)
            check(task.stop)
            return task.run(Desktop(), report, review)

        self.spawn(worker, task.stop, True)
        if self.driving is task:
            self.listen_while_driving(task)

    def listen_while_driving(self, task):
        # Input methods that don't require a focused text box can interrupt
        # an in-flight task. Flow's desktop paste must wait for the composer.
        engine = self.settings.value("voice", WINDOWS)
        if not self.auto_mic or engine not in (DIRECT, API, WINDOWS):
            return
        self.steering = stop = threading.Event()

        def listen():
            try:
                while not stop.is_set():
                    value = (
                        stream(stop, lambda _: None)
                        if engine == API
                        else dictate(engine, stop, lambda _: None)
                    )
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

    def redirect_drive(self, task, token, value):
        if token is self.listening:
            self.transcript(token, value, None if value else RuntimeError("Microphone interrupted."))
            return
        if token is not self.steering or self.driving is not task or task.stop.is_set():
            return
        self.stop_steering()
        if not value:
            self.pill.status("Mic waiting", True)
            return
        task.stop.set()
        self.next_voice = value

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
        d = Sheet(self, "Okay to do this?")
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
        d.body.addWidget(button("Go ahead", d.accept, "", "primary"))
        d.body.addWidget(button("Stop", d.reject))

        def finish(result):
            self.review_dialog = None
            if self.driving is task and not task.stop.is_set() and result:
                try:
                    self.interrupt.arm(task.stop, True)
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
        self.pill.status("Waiting for approval", True)

    def finish_drive(self, result, error):
        task = self.driving
        self.driving = None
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
            if isinstance(value, str) and value.strip(" .!?").casefold() in (
                "stop",
                "stop listening",
                "cancel",
                "end session",
            ):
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
