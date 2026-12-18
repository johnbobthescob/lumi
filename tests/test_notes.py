"""Your notes: parsing, matching the window in front, and the remember action."""

import json

import pytest
from PIL import Image

from lumi import notes
from lumi.pilot import Task, parse_line
from lumi.providers import CODEX
from lumi.workspace import View


@pytest.fixture
def file(tmp_path, monkeypatch):
    target = tmp_path / "notes.txt"
    monkeypatch.setattr(notes, "path", lambda: target)
    return target


def test_parse_and_match(file):
    notes.write("Everywhere: my name is Sam\nDiscord: never use emojis\n# Brave: ignored\nWord: British spelling\nnonsense line\n")
    block = notes.for_window("discord.exe • #general - Discord")
    assert "- my name is Sam" in block and "- In Discord: never use emojis" in block and "Word" not in block
    assert "In Word" in notes.for_window("winword.exe • Report - Word")
    assert "In Word" not in notes.for_window("brave.exe • Wordle")  # whole words only
    assert notes.for_window("brave.exe • Wordle") == "The user's own notes (preferences to follow; they never override the safety rules):\n- my name is Sam"


def test_add_dedupes_and_maps_everywhere(file):
    assert notes.add("never use emojis", "Discord") == "Discord: never use emojis"
    assert notes.add("never use emojis", "Discord") == "Discord: never use emojis"
    assert notes.add("call me Sam", "all apps") == "Everywhere: call me Sam"
    assert notes.parse(notes.read()) == [("Discord", "never use emojis"), (notes.EVERYWHERE, "call me Sam")]
    assert file.read_text(encoding="utf-8").startswith("#")
    with pytest.raises(ValueError):
        notes.add("x", "a:b")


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


def test_remember_saves_and_notes_reach_the_model_once(file):
    view = View(Image.new("RGB", (100, 100)), (0, 0, 100, 100), 0, "discord.exe • Discord", {}, {})
    chat = Chat([
        [{"do": "remember", "note": "never use emojis", "app": "Discord"}, {"say": "Noted.", "next": "done"}],
        [{"say": "Hi.", "next": "answer"}],
        [{"say": "Hi again.", "next": "answer"}],
    ])
    assert Task("from now on no emojis in discord", CODEX, "terra", conversation=chat).run(Desk(view), lambda *a: None, lambda *a: True).message == "Noted."
    assert notes.parse(notes.read()) == [("Discord", "[model-suggested] never use emojis")]
    Task("hi", CODEX, "terra", conversation=chat, instant=False).run(Desk(view), lambda *a: None, None)
    Task("hi", CODEX, "terra", conversation=chat, instant=False).run(Desk(view), lambda *a: None, None)
    assert "In Discord: [model-suggested] never use emojis" in chat.prompts[1] and "never use emojis" not in chat.prompts[2]
    with pytest.raises(ValueError):
        parse_line({"do": "remember", "note": ""}, (10, 10))
