import os

os.environ["QT_QPA_PLATFORM"] = "offscreen"

import json
import time

import pytest
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel, QPushButton, QTextEdit

from windfall import cards, tasks
from windfall.cardsview import CardsView


def wait_for(predicate):
    deadline = time.monotonic() + 4
    while time.monotonic() < deadline:
        QTest.qWait(10)
        if predicate():
            return
    pytest.fail("Panel did not update")


@pytest.fixture
def panel():
    app = QApplication.instance() or QApplication([])
    view = CardsView()
    yield view
    view.close()
    view._worker.shutdown()
    view.deleteLater()
    app.processEvents()


def buttons(view, text):
    return [b for b in view.findChildren(QPushButton) if b.text() == text]


def test_task(panel):
    started = []
    panel.start_task.connect(lambda *args: started.append(args))
    panel.show()
    panel.entry.setText("Orange, later: check build")
    buttons(panel, "Add task")[0].click()
    wait_for(lambda: buttons(panel, "Start"))
    row, = tasks.list()
    assert not started
    buttons(panel, "Start")[0].click()
    assert started == [(row["id"], "check build", "Orange")]
    assert tasks.list()[0]["state"] == "queued"
    buttons(panel, "Cancel")[0].click()
    wait_for(lambda: not buttons(panel, "Cancel"))
    assert not tasks.list()


@pytest.mark.parametrize("action", ["Dismiss", "Snooze 1h"])
def test_card(panel, action):
    row = {"title": "<b>Review</b>", "why": "Due", "sources": ["watch"], "urgency": 2, "body": "copy",
           "run_prompt": "Draft reply", "kind": "draft", "button": "Draft", "review": "Check name"}
    card, = cards.prepare(lambda _: json.dumps({"candidates": [row], "cards": [row]}), {})
    started = []
    panel.start_card.connect(lambda *args: started.append(args))
    panel.show()
    wait_for(lambda: buttons(panel, "Start"))
    assert any("<b>Review</b>" in label.text() for label in panel.findChildren(QLabel))
    editor = panel.findChild(QTextEdit)
    editor.setPlainText("new body")
    assert not started
    buttons(panel, "Start")[0].click()
    assert started[0][0] == card["id"] and "new body" in started[0][1]
    buttons(panel, action)[0].click()
    wait_for(lambda: not buttons(panel, "Start"))
    assert not cards.active()
    assert json.loads(cards.path().read_text())[0]["body"] == "new body"
