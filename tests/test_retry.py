"""One retry for a failed model turn, only when nothing was written yet."""

import threading
from types import SimpleNamespace

import pytest

from windfall.codex import Conversation, Disconnected, TurnFailed


def conversation(outcomes):
    chat = Conversation("terra", None)
    chat.proc = SimpleNamespace(poll=lambda: None)
    calls = []

    def turn(prompt, image, stop, audio, on_text):
        calls.append(prompt)
        outcome = outcomes.pop(0)
        if isinstance(outcome, tuple):
            on_text(outcome[0])
            raise outcome[1]
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    chat.turn = turn
    return chat, calls


def test_a_busy_model_gets_one_more_try():
    chat, calls = conversation([TurnFailed("Codex: server overloaded"), "ok"])
    assert chat.turn_with_retry("p", None, threading.Event(), None, None) == "ok" and len(calls) == 2


def test_no_retry_after_output_or_for_plan_limits():
    chat, calls = conversation([('{"do":"click"', TurnFailed("Codex: stream error")), "ok"])
    with pytest.raises(TurnFailed):
        chat.turn_with_retry("p", None, threading.Event(), None, None)
    chat, calls = conversation([TurnFailed("Codex: usage limit reached"), "ok"])
    with pytest.raises(TurnFailed):
        chat.turn_with_retry("p", None, threading.Event(), None, None)
    assert len(calls) == 1


def test_a_dead_app_server_without_instructions_is_not_restarted():
    chat, calls = conversation([Disconnected("gone"), "ok"])
    with pytest.raises(Disconnected):
        chat.turn_with_retry("p", None, threading.Event(), None, None)
