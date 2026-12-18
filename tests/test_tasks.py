import datetime as dt
from concurrent.futures import ThreadPoolExecutor

import pytest

from windfall import tasks

NOW = dt.datetime(2026, 12, 31, 23)


@pytest.mark.parametrize("phrase, hours, lane", [
    ("Orange, later: check CI", 1, "Orange"),
    ("when you're free, check CI", 0, None),
    ("Blue, when you’re free, check CI", 0, "Blue"),
    ("check CI tomorrow morning.", 10, None),
    ("in 2 hours check CI", 2, None),
    ("check CI, in 30 minutes", 0.5, None),
])
def test_parse(phrase, hours, lane):
    assert tasks.parse(phrase, NOW) == ("check CI", lane, NOW + dt.timedelta(hours=hours))


def test_ordinary():
    assert tasks.parse("Orange juice recipes later", NOW).text == "Orange juice recipes"
    assert tasks.parse("Orange juice recipes later", NOW).lane is None
    for text in ("open the app", "later", "see the later train", "in 2 hoursglass", ""):
        assert tasks.parse(text) is None


def test_queue():
    assert "empty" in tasks.summary()
    orange = tasks.add(*tasks.parse("Orange, later: check CI", NOW))
    any_lane = tasks.add("Look up docs", after=NOW)
    assert tasks.next_for("Orange", NOW) == any_lane
    assert "2 tasks" in tasks.summary()
    assert tasks.cancel(any_lane["id"])
    assert not tasks.start(any_lane["id"])
    assert not tasks.next_for("Blue", NOW + dt.timedelta(days=1))
    assert tasks.next_for("Orange", NOW + dt.timedelta(hours=1)) == orange
    key = orange["id"]
    assert not tasks.complete(key)
    with ThreadPoolExecutor(2) as pool:
        assert sum(bool(row) for row in pool.map(tasks.start, [key, key])) == 1
    assert not tasks.next_for("Orange", NOW + dt.timedelta(days=1))
    assert tasks.complete(key, False)["state"] == "failed"
    assert not tasks.cancel(key)
    assert not tasks.list()
    assert len(tasks.list(history=True)) == 2


def test_restart_requires_another_start():
    row = tasks.add("Review build", "Blue", NOW)
    assert tasks.start(row["id"])
    assert tasks.recover() == 1
    assert tasks.recover() == 0
    assert tasks.list() == [row]
    assert tasks.start(row["id"])
    assert tasks.complete(row["id"])["state"] == "done"
    assert tasks.recover() == 0


def test_invalid_and_corrupt():
    with pytest.raises(ValueError):
        tasks.add(" ")
    with pytest.raises(ValueError):
        tasks.add("Go", "Green")
    tasks.add("Test")
    tasks.path().write_text("bad")
    with pytest.raises(ValueError):
        tasks.add("Another")
    assert tasks.path().read_text() == "bad"
