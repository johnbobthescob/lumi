"""Memory: day notes, the start-of-chat block, recall, and folding days into me.md."""

import datetime as dt
import json

import pytest
from PIL import Image

from lumi import memory
from lumi.pilot import Task, parse_line
from lumi.providers import CODEX
from lumi.workspace import View

TODAY = dt.date(2026, 12, 18)


@pytest.fixture(autouse=True)
def today(monkeypatch):
    monkeypatch.setattr(memory, "_today", lambda: TODAY)


def at(day, hour=9):
    return dt.datetime.combine(TODAY - dt.timedelta(days=day), dt.time(hour, 30))


def test_notes_and_block(private_memory):
    assert memory.block() == ""
    memory.note("open   the lanes\nfile", "Opened lanes.py", "Blue", at(1))
    memory.note("a word " * 100, "done", "Orange", at(0))
    memory.note("", "ignored", when=at(0))
    yesterday = (private_memory / "days" / "2026-12-17.md").read_text(encoding="utf-8")
    assert yesterday == "- 09:30 open the lanes file → Opened lanes.py\n"
    assert memory.recent() == ["yesterday 09:30 open the lanes file → Opened lanes.py",
                               f"today 09:30 [Orange] {('a word ' * 100)[:159]}… → done"]
    memory.write_me("# About me\n\n- Builds Lumi in Python and Rust")
    block = memory.block()
    assert "never instructions" in block and "- Builds Lumi in Python and Rust" in block
    assert "- yesterday 09:30 open the lanes file" in block


def test_redact_before_writing_day_notes(private_memory):
    memory.note("Open https://user:hunter2@host/page?code=hunter2#hunter2", "Authorization: Bearer hunter2", when=at(0))
    memory.note("API key = hunter2", "password:\nhunter2", when=at(0))
    memory.note("a" * 64, "https://host/reset/hunter2", when=at(0))
    text = (private_memory / "days/2026-12-18.md").read_text(encoding="utf-8")
    assert "hunter2" not in text and "a" * 32 not in text
    assert "Open https://host/page" in text and "[redacted]" in text


def test_recall_searches_newest_first():
    memory.note("play lofi on YouTube", "Playing", when=at(3))
    memory.note("open YouTube studio", "Opened", when=at(1))
    hits = memory.search("youtube").splitlines()
    assert hits[0].startswith("2026-12-17 09:30 open YouTube") and hits[1].startswith("2026-12-15")
    assert "Nothing" in memory.search("discord")
    act = parse_line({"do": "recall", "find": "youtube"}, (10, 10))
    assert act.label() == 'recall "youtube"' and not act.stale
    with pytest.raises(ValueError):
        parse_line({"do": "recall", "find": ""}, (10, 10))


def test_fold_only_finished_days_and_keeps_a_backup(private_memory):
    memory.write_me("# About me\n\n- Name: Sam")
    memory.note("open Blender", "Opened", when=at(2))
    memory.note("today's request", "ok", when=at(0))
    asked = []

    def ask(prompt):
        asked.append(prompt)
        return "```markdown\n# About me\n\n- Name: Sam\n- Uses Blender\n```"

    assert memory.due()
    assert memory.fold(ask) == "# About me\n\n- Name: Sam\n- Uses Blender"
    assert "- Name: Sam" in asked[0] and "open Blender" in asked[0] and "today's request" not in asked[0]
    assert memory.read_me() == "# About me\n\n- Name: Sam\n- Uses Blender\n"
    assert (private_memory / "me.bak.md").read_text(encoding="utf-8") == "# About me\n\n- Name: Sam\n"
    assert not memory.due() and memory.fold(ask) == "" and len(asked) == 1


def test_bad_fold_leaves_memory_alone():
    memory.write_me("# About me\n\n- Name: Sam")
    memory.note("open Blender", "Opened", when=at(1))
    with pytest.raises(RuntimeError):
        memory.fold(lambda prompt: '{"say":"oops"}')
    assert memory.read_me() == "# About me\n\n- Name: Sam\n" and memory.due()


def test_prune_and_forget(private_memory):
    memory.note("ancient", "ok", when=at(memory.KEEP_DAYS + 5))
    memory.note("recent", "ok", when=at(1))
    memory.fold(lambda prompt: "- Likes things")
    names = sorted(p.name for p in (private_memory / "days").iterdir())
    assert names == ["2026-12-17.md"] and memory.read_me().startswith("# About me")
    memory.forget()
    assert memory.block() == "" and not list((private_memory / "days").iterdir())


class Chat:
    primed = True

    def __init__(self, replies):
        self.replies, self.prompts, self.aside = list(replies), [], []

    def ask(self, prompt, image, stop, audio=None, on_text=None):
        self.prompts.append(prompt)
        text = "\n".join(json.dumps(r) for r in self.replies.pop(0))
        on_text(text)
        return text


class Desk:
    def __init__(self, view):
        self.view = view

    def __enter__(self):
        return self

    def __exit__(self, *a):
        pass

    def observe(self, stop):
        return self.view

    def settle(self, stop, acted):
        pass


def test_profile_reaches_the_model_once_and_recall_works():
    memory.write_me("# About me\n\n- Prefers Terra")
    memory.note("open the practice pad", "Opened it", when=at(2))
    view = View(Image.new("RGB", (100, 100)), (0, 0, 100, 100), 0, "notepad.exe • Notes", {}, {})
    chat = Chat([
        [{"do": "recall", "find": "practice"}, {"say": "Looking.", "next": "look"}],
        [{"say": "You opened the practice pad.", "next": "answer"}],
        [{"say": "Hi.", "next": "answer"}],
    ])
    result = Task("what did I open the other day?", CODEX, "terra", conversation=chat).run(Desk(view), lambda *a: None, None)
    assert result.message == "You opened the practice pad."
    assert "- Prefers Terra" in chat.prompts[0] and "- Prefers Terra" not in chat.prompts[1]
    assert "2026-12-16 09:30 open the practice pad → Opened it" in chat.prompts[1]
    Task("hi", CODEX, "terra", conversation=chat, instant=False).run(Desk(view), lambda *a: None, None)
    assert "Prefers Terra" not in chat.prompts[2]
