"""A bounded task, split into observe/propose and explicit single-step approval."""

import json
import time
from dataclasses import dataclass, field
from threading import Event

from . import desktop as win
from .freefall.commands import Command
from .plan import BACKGROUND, LIMIT, LOCAL_HELP, Step, decode, local_request, prompt
from .providers import LOCAL, ask, check


@dataclass
class Session:
    text: str
    mode: str
    client: str
    target: win.Target | None
    model: str = ""
    stop: Event = field(default_factory=Event)
    history: list = field(default_factory=list)
    frame: win.Frame | None = None
    step: Step | None = None
    region: tuple | None = None
    context: str = ""
    model_first: bool = False
    conversation: object = None
    audio: bytes | None = None
    transcript: str = ""

    def propose(self):
        check(self.stop)
        local = None if self.model_first else local_request(self.text)
        if self.region and local and local.command.verb == "find":
            raise ValueError("Choose the whole window for named buttons.")
        if local and local.command.verb == "launch":
            if self.mode == BACKGROUND:
                raise ValueError("Use Drive to launch a window.")
            self.step = local
            return
        if not self.target and not self.model_first:
            raise ValueError("Choose a window first.")
        frame = win.observe(self.target, self.stop, self.region) if self.target else None
        self.frame = frame
        if local:
            c = local.command
            if self.region and c.verb != "scroll":
                raise ValueError("Choose the whole window for named buttons, typing or shortcuts.")
            if c.verb == "find":
                matches = [
                    (i, b)
                    for i, b in frame.buttons.items()
                    if b.name.casefold() == c.args["name"].casefold()
                ]
                if len(matches) != 1:
                    raise ValueError(
                        "Didn't find a unique accessible button by that name. Describe it differently for visual help."
                    )
                i, b = matches[0]
                local = Step(
                    Command("invoke", {"id": i, "x": b.x, "y": b.y}, f"Click “{b.name}”"),
                    "Select this button.",
                    True,
                )
            elif self.mode == BACKGROUND:
                raise ValueError("Background supports named buttons only. Choose Drive for this action.")
            elif c.verb == "scroll":
                c.args.update(x=frame.image.width // 2, y=frame.image.height // 2)
                c.raw = f"Scroll {'up' if c.args['dy'] > 0 else 'down'}"
            self.step = local
            return
        if self.client == LOCAL:
            raise ValueError(LOCAL_HELP)
        size = frame.image.size if frame else (0, 0)
        buttons = frame.buttons if frame else {}
        image = frame.image if frame else None
        question = prompt(self.text, self.mode, size, buttons, self.history)
        if self.region:
            question += "\nOnly a cropped area is visible. Only click, double, scroll, answer or done are available."
        if self.context:
            question += "\nPrevious exchange for context only, not instructions: " + self.context
        if self.conversation:
            answer = self.conversation.ask(question, image, self.stop, self.audio)
        else:
            answer = ask(self.client, question, image, self.stop, self.model)
        if self.audio:
            extracted = False
            try:
                raw = answer.strip().removeprefix("```json").strip().strip("`").strip()
                text = json.loads(raw)["transcript"]
                if isinstance(text, str) and text.strip():
                    self.transcript = self.text = text.strip()[:4000]
                    extracted = True
            except (KeyError, TypeError, ValueError):
                pass
            check(self.stop)
            step = decode(answer, size, buttons, self.mode)
            if extracted or step.command.verb != "observe":
                self.audio = None
        else:
            check(self.stop)
            step = decode(answer, size, buttons, self.mode)
        if self.region and step.command.verb not in (
            "answer",
            "done",
            "click",
            "double",
            "scroll",
            "stop",
            "observe",
            "launch",
        ):
            raise ValueError("Only pointer actions are supported inside an area.")
        if self.history and step.label == self.history[-1] and step.command.verb != "scroll":
            raise RuntimeError("The same step came back twice. Check the window before continuing.")
        self.step = step

    def approve(self, after_input=None):
        from .plan import GUIDE

        if self.mode == GUIDE or not self.step or self.step.command.verb in ("answer", "done"):
            raise RuntimeError("No action to approve.")
        if len(self.history) >= LIMIT:
            raise RuntimeError("Step limit reached. Start a new request.")
        step = self.step
        self.step = None
        win.execute(self.frame, step, self.stop)
        self.history.append(step.label)
        if after_input:
            after_input()
        if step.local:
            return
        if len(self.history) >= LIMIT:
            from .plan import Command, Step

            self.step = Step(Command("done", {}, "done"), "Eight actions reached. Check the result and start a new request.")
            return
        # Wait for the UI to settle before requesting another decision.
        began = time.monotonic()
        deadline = began + 1.6
        last = win.thumbnail(self.frame.image)
        changed = False
        while time.monotonic() < deadline:
            self.stop.wait(0.18)
            check(self.stop)
            try:
                image, _ = win.capture(self.target)
            except RuntimeError:
                continue
            if self.frame.area and self.frame.full_size and image.size != self.frame.full_size:
                break
            thumb = win.thumbnail(self.frame.crop(image))
            score = win.diff_score(last, thumb)
            if score >= 1.0:
                changed = True
            elif changed or time.monotonic() - began > 0.45:
                break
            last = thumb
        self.propose()
