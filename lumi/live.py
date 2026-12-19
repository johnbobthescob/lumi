"""Session lifecycle shared by the global shortcut and launcher controls."""

import threading
import time

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QApplication

from . import desktop as win
from . import talk
from .apps import normalize
from .overlay import SHORTCUTS, Crop
from .plan import GUIDE
from .providers import ANTIGRAVITY, CODEX
from .shortcuts import ShiftCaps
from .voice import DIRECT, TEXT, WINDOWS, WISPR, dictate
from .widgets import Sheet, button
from .wispr import API, FLOW, FlowTurn, stream


class Live:
    def register(self, name):
        old = getattr(self, "registered", None)
        if old == name:
            return True
        if self.hotkey:
            win.user.UnregisterHotKey(int(self.winId()), 78)
            if self.caps:
                self.caps.clear()
                self.caps = None
        keys = SHORTCUTS.get(name)
        self.hotkey = False
        if keys:
            if not win.user.RegisterHotKey(int(self.winId()), 78, 0x4000 | keys[0], keys[1]):
                self.registered = None
                if old:
                    self.register(old)
                return False
            self.hotkey = True
            if name == "Shift + Caps Lock":
                self.caps = ShiftCaps(int(self.winId()))
                if not self.caps.handle:
                    win.user.UnregisterHotKey(int(self.winId()), 78)
                    self.hotkey = False
                    self.registered = None
                    if old:
                        self.register(old)
                    return False
        self.registered = name
        self.foot.setText(f"{name} to activate" if self.hotkey else "Shortcut off")
        return True

    def area(self):
        if not self.target:
            self.choose()
        if not self.target:
            return
        try:
            image, _ = win.capture(self.target)
        except Exception as e:  # noqa: BLE001 - surface capture failures in the launcher
            self.notice.setText(str(e))
            return
        d = Sheet(self, "Select an area")
        d.info(
            "Drag over this local preview. Only the selected pixels will go to AI. Crops support guidance and pointer actions."
        )
        crop = Crop(image)
        d.body.addWidget(crop, 0, Qt.AlignCenter)

        def apply(value):
            self.region = value
            self.pill.reset()
            if value:
                self.set_mode(GUIDE)
            self.update_scope()
            d.accept()

        d.body.addWidget(
            button("Use selection", lambda: apply(crop.region()) if crop.region() else None, "", "primary")
        )
        d.body.addWidget(button("Use whole window", lambda: apply(None)))
        d.exec()

    def screen_for_target(self):
        if self.desktop_mode():
            from . import screens

            return screens.qt_screen(self.settings.value("screen", screens.MAIN))
        if self.target:
            try:
                left, top, right, bottom = self.target.validate()
                for screen in QApplication.screens():
                    r = screen.geometry()
                    if (
                        0 <= (left + right) / 2 - r.x() < r.width() * screen.devicePixelRatio()
                        and 0 <= (top + bottom) / 2 - r.y() < r.height() * screen.devicePixelRatio()
                    ):
                        return screen
            except Exception:  # noqa: BLE001 - a stale target uses the launcher screen
                return self.screen()
        return self.screen()

    def activate(self, shortcut=False):
        if QApplication.activeModalWidget():
            return
        talk.hush()
        if self.live or self.session or self.work:
            self.dismiss()
            return
        if self.desktop_mode():
            if not self.authorize_display():
                return
        elif shortcut and not self.target and not self.region:
            hwnd = win.gui.GetForegroundWindow()
            if hwnd != int(self.winId()):
                target = next((t for t in win.windows() if t.hwnd == hwnd), None)
                self.set_target(target)
        self.live = True
        if hasattr(self, "prepare_voice"):
            self.prepare_voice()
        # Overlap client startup with dictation. Never send audio during setup.
        if (
            self.client in (CODEX, ANTIGRAVITY)
            and self.model_id()
            and self.chat is None
        ):
            self.chat = self.make_chat(self.model_id())
            self.chat.warm()
        screen = self.screen_for_target()
        self.hide()
        self.border.apply(screen, self.settings)
        self.pill.present(screen)
        self.auto_mic = self.settings.value("delivery", "Auto-send") == "Auto-send"
        self.start_listening()

    def listen_ahead(self):
        # Keep hearing the next utterance during Codex inference. Retain at most
        # one follow-up in RAM and never run it across a pending approval.
        if self.ahead or self.pending_voice:
            return
        self.ahead = stop = threading.Event()

        def task():
            try:
                value = dictate(DIRECT, stop, lambda status: None)
                self.buffered.emit(stop, value, None)
            except Exception as exc:  # noqa: BLE001 - relay worker errors to the GUI
                self.buffered.emit(stop, None, exc)

        threading.Thread(target=task, daemon=True).start()
        self.pill.status("Thinking • mic on", True)

    def stop_ahead(self):
        if self.ahead:
            self.ahead.set()
        self.ahead = None
        self.pending_voice = None

    def buffer_ready(self, stop, value, error):
        if stop is not self.ahead or stop.is_set() or not self.live:
            return
        self.ahead = None
        if self.listening is stop:
            self.transcript(stop, value, error)
        elif error:
            self.pill.status("Thinking • mic waiting", True)
        else:
            self.pending_voice = value
            self.pill.status("Follow-up queued", True)

    def pause_voice(self):
        self.stop_ahead()
        self.voice_epoch += 1
        self.auto_mic = False
        if self.listening:
            self.listening.set()
            self.interrupt.clear()
        self.listening = None
        if self.flow_turn:
            self.flow_turn.cancel()
        self.flow_turn = None
        self.pill.entry.setReadOnly(False)
        self.pill.wave.timer.stop()

    def pill_voice(self):
        if self.listening or self.auto_mic:
            self.pause_voice()
            self.pill.status("Thinking • mic paused" if self.work else "Mic paused", bool(self.work))
            return
        self.auto_mic = self.settings.value("delivery", "Auto-send") == "Auto-send"
        self.start_listening()

    def start_listening(self):
        if not self.live or self.work or self.session or self.listening:
            return
        engine = self.settings.value("voice", WINDOWS)
        if engine in (TEXT, WISPR):
            self.auto_mic = False
            self.pill.status("Wispr • Ctrl + Win + Space" if engine == WISPR else "Ready")
            self.pill.entry.setFocus()
            return
        if self.pill.entry.text():
            self.auto_mic = False
            self.pill.status("Review • Enter to send")
            return
        if engine == DIRECT:
            if self.loading_models and not self.catalog:
                self.pill.status("Checking audio model…")
                epoch = self.voice_epoch
                QTimer.singleShot(
                    120, lambda: self.start_listening() if epoch == self.voice_epoch else None
                )
                return
            if not self.supports_audio():
                self.pause_voice()
                self.pill.status("Choose an audio model")
                self.pill.add(
                    "Voice", "Choose an audio-capable Codex model in the model picker, or use Wispr Flow."
                )
                return
            self.auto_mic = True
        self.listening = stop = threading.Event()
        self.flow_turn = flow = FlowTurn(int(self.pill.winId())) if engine == FLOW else None
        if flow:
            flow.on_voice = talk.hush  # start talking and Lumi stops mid-sentence
        self.pill.status("Starting microphone…")
        self.pill.entry.setPlaceholderText(
            "Pause to send • mic to mute" if self.auto_mic else "Speak one request…"
        )
        self.pill.entry.setFocus()
        self.pill.wave.timer.start(60)
        try:
            self.interrupt.arm(stop)
        except RuntimeError as exc:
            self.transcript(stop, None, exc)
            return

        def task():
            try:

                def report(value):
                    self.voice_state.emit(stop, value)

                if flow:
                    value = flow.listen(stop, report)
                elif engine == API:
                    value = stream(stop, report)
                else:
                    value = dictate(engine, stop, report)
                self.heard.emit(stop, value, None)
            except Exception as exc:  # noqa: BLE001 - relay worker errors to the GUI
                self.heard.emit(stop, None, exc)

        threading.Thread(target=task, daemon=True).start()

    def dictated(self, stop, state):
        if self.listening is stop and self.live:
            self.pill.status(state)
            self.pill.wave.timer.start(60)

    def dictation_edit(self, text):
        if self.flow_turn and self.flow_turn.receiving:
            self.flow_turn.receive(text)
        elif time.monotonic() < self.flow_grace:
            # A late Flow paste after we already took its transcript.
            if text:
                self.pill.entry.blockSignals(True)
                self.pill.entry.clear()
                self.pill.entry.blockSignals(False)
        elif self.listening or self.auto_mic:
            self.pause_voice()
            self.pill.status("Typing • mic paused")

    def resume_later(self):
        if self.auto_mic:
            epoch = self.voice_epoch

            private = talk.private_output()

            def resume():
                if epoch == self.voice_epoch and self.auto_mic:
                    # On speakers the mic would hear Lumi's own voice, so wait.
                    # On headphones, listen straight away and talk over it.
                    if talk.busy() and not private:
                        QTimer.singleShot(100, resume)
                        return
                    self.start_listening()

            QTimer.singleShot(180, resume)

    def transcript(self, stop, text, error):
        if stop is not self.listening or not self.live or stop.is_set():
            return
        self.listening = None
        if self.flow_turn and text:
            self.flow_grace = time.monotonic() + 2.5
        self.flow_turn = None
        self.interrupt.clear()
        self.pill.wave.timer.stop()
        if error and self.auto_mic and self.settings.value("voice") == FLOW and self.flow_retries < 2:
            # Flow hiccups (focus, slow start) usually clear up on the next try.
            self.flow_retries += 1
            self.pill.status("Reconnecting Wispr…")
            self.resume_later()
            return
        if not error:
            self.flow_retries = 0
        if error:
            self.pause_voice()
            self.pill.status("Mic paused")
            self.pill.add("Voice", str(error)[:300] or "Speech input failed.")
            return
        if not text or (isinstance(text, str) and talk.is_echo(text)):
            self.pill.status("Ready")
            self.resume_later()
            return
        if isinstance(text, bytes):
            self.run(audio=text)
            return
        phrase = normalize(text)
        if phrase in ("stop listening", "end session", "stop lumi"):
            self.dismiss()
            return
        if phrase in ("pause listening", "mute microphone", "mute mic"):
            self.pause_voice()
            self.pill.entry.clear()
            self.pill.status("Mic paused")
            return
        self.pill.panel.show()
        self.pill.position()
        self.pill.entry.setText(text)
        if self.auto_mic:
            self.pill.send()
            if self.live and not self.work and not self.session:
                self.auto_mic = False
                self.pill.status("Paused • check request")
        else:
            self.pill.status("Review • Enter to send")
            self.pill.entry.setFocus()

    def dismiss(self):
        talk.hush()
        self.halt()
        self.pill.reset()
        self.live = False
        self.restore_page()
        self.hide()
        if not self.tray.isSystemTrayAvailable():
            self.showMinimized()

    def to_launcher(self):
        draft = self.pill.entry.text()
        self.dismiss()
        if draft:
            self.fill(draft)
        self.reveal()

    def pill_result(self, text, who="Lumi"):
        if self.session and self.pill.last_key and who == "Lumi":
            self.pill.previous = f"User: {self.session.text[:1500]}\nAssistant: {text[:1200]}"
        self.session = None
        self.hide()
        if self.pill.isVisible() and (
            self.settings.value("voice") == DIRECT
            or (
                self.desktop_mode()
                and (not self.auto_mic or self.settings.value("voice") not in (FLOW, WISPR))
            )
        ):
            self.pill.panel.show()
            self.pill.active_screen = self.screen_for_target()
            self.pill.position()
        else:
            self.pill.present(self.screen_for_target())
        self.pill.status(
            "Wispr • Ctrl + Win + Space" if self.settings.value("voice", WINDOWS) == WISPR else "Ready"
        )
        self.pill.add(who, text)
        self.pill.entry.setFocus()
        lane, self.voice_lane = getattr(self, "voice_lane", None), None
        if who == "Lumi" and not self.ahead:
            talk.say(text, self.settings.value("speak", talk.HIGHER), lane)
        if self.pending_voice:
            audio = self.pending_voice
            self.pending_voice = None
            self.run(audio=audio)
        elif self.ahead:
            self.listening = self.ahead
            self.pill.status("Listening • Codex")
            self.pill.wave.timer.start(60)
            try:
                self.interrupt.arm(self.listening)
            except RuntimeError:
                self.pause_voice()
                self.pill.status("Mic paused")
        else:
            self.resume_later()

    def submit_pill(self, text):
        talk.hush()
        self.hide()
        self.pill.entry.clear()
        self.pill.add("You", text)
        self.pill.status("Responding…", True)
