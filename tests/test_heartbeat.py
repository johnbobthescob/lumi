"""Check-ins: when to look, the watch list, scheduled items, and what gets said."""

import datetime as dt

import pytest

from windfall import heartbeat as hb
from windfall import memory
from windfall.config import resolve
from windfall.pilot import parse_line

NOON = dt.datetime(2026, 12, 18, 12, 0)


def test_default_watch_list_is_created_and_parsed(private_memory):
    standing, timed = hb.parse(hb.read_watch())
    assert (private_memory / "watch.md").exists()
    assert any("break" in s for s in standing)
    assert timed[0][1:4] == (None, dt.time(9, 0), True)


def test_parse_timed_items():
    standing, timed = hb.parse(
        "# comment\n- 8:05 every day: morning hello\n- 2026-12-24 09:00: wrap gifts\n"
        "- 17:30 stretch\n- watch for failed tasks\nnot a list line\n-  \n"
    )
    assert standing == ["watch for failed tasks"]
    assert [(t[1], t[2], t[3], t[4]) for t in timed] == [
        (None, dt.time(8, 5), True, "morning hello"),
        (dt.date(2026, 12, 24), dt.time(9, 0), False, "wrap gifts"),
        (None, dt.time(17, 30), True, "stretch"),
    ]


def test_add_watch_from_voice():
    assert hb.add_watch("stretch", "17:00", now=NOON) == "2026-12-18 17:00: stretch"
    assert hb.add_watch("stand up", "9:00", now=NOON) == "2026-12-19 09:00: stand up"  # already past: tomorrow
    assert hb.add_watch("plan the day", "08:30", daily=True, now=NOON) == "08:30 every day: plan the day"
    assert hb.add_watch("tell me if a build fails") == "tell me if a build fails"
    hb.add_watch("stretch", "17:00", now=NOON)  # no duplicates
    assert hb.read_watch().count("stretch") == 1
    with pytest.raises(ValueError):
        hb.add_watch("x", "5pm")
    act = parse_line({"do": "checkin", "note": "stretch", "at": "17:00", "every": "day"}, (10, 10))
    assert act.label() == 'checkin "stretch" at 17:00 every day' and not act.stale
    with pytest.raises(ValueError):
        parse_line({"do": "checkin", "note": ""}, (10, 10))


def test_moment_gates():
    hb.write_watch("- watch for failed tasks")
    seen = hb.Activity()
    state = {}
    # The first look only starts the clock.
    assert hb.moment(NOON, hb.HOURLY, 10, False, "code.exe • app.py", False, seen, state) == ""
    later = NOON + dt.timedelta(minutes=61)
    assert hb.moment(later, hb.HOURLY, 10, False, "code.exe", False, seen, state) == ""  # nothing seen since
    seen.add(NOON + dt.timedelta(minutes=30), "code.exe • app.py")
    assert hb.moment(later, hb.HOURLY, 10, False, "code.exe", False, seen, state) == "check"
    assert hb.moment(later, hb.TWO_HOURS, 10, False, "code.exe", False, seen, state) == ""
    assert hb.moment(later, hb.SCHEDULED, 10, False, "code.exe", False, seen, state) == ""
    assert hb.moment(later, hb.OFF, 10, False, "code.exe", False, seen, state) == ""
    assert hb.moment(later, hb.HOURLY, 600, False, "code.exe", False, seen, state) == ""  # away
    assert hb.moment(later, hb.HOURLY, 10, True, "code.exe", False, seen, state) == ""  # Windfall busy
    assert hb.moment(later, hb.HOURLY, 10, False, "code.exe", True, seen, state) == ""  # fullscreen
    assert hb.moment(later, hb.HOURLY, 10, False, "zoom.exe • Zoom Meeting", False, seen, state) == ""
    night = dt.datetime(2026, 12, 18, 23, 30)
    seen.add(night - dt.timedelta(minutes=5), "code.exe")
    assert hb.moment(night, hb.HOURLY, 10, False, "code.exe", False, seen, state) == ""  # quiet hours
    state["checks"] = {str(later.date()): hb.MAX_CHECKS}
    assert hb.moment(later, hb.HOURLY, 10, False, "code.exe", False, seen, state) == ""  # daily cap


def test_scheduled_items_fire_once_even_in_quiet_hours():
    hb.write_watch("- 23:15 every day: say good night\n- 2026-12-18 11:00: call the bank back\n- watch builds")
    at = dt.datetime(2026, 12, 18, 23, 20)
    assert hb.moment(at, hb.SCHEDULED, 10, False, "code.exe", False) == "scheduled"
    prompt, due = hb.prompt(at, hb.Activity())
    assert "you must speak" in prompt and "- (for 23:15) say good night" in prompt and "call the bank back" in prompt
    hb.checked(at, due, "Night! And the bank call from 11 is still open.")
    assert hb.moment(at + dt.timedelta(minutes=5), hb.SCHEDULED, 10, False, "code.exe", False) == ""
    assert "call the bank" not in hb.read_watch() and "say good night" in hb.read_watch()  # one-time item done
    tomorrow = at + dt.timedelta(days=1)
    assert hb.moment(tomorrow, hb.SCHEDULED, 10, False, "code.exe", False) == "scheduled"
    assert hb.moment(tomorrow + dt.timedelta(hours=4), hb.SCHEDULED, 10, False, "code.exe", False) == ""  # window passed


def test_prompt_has_memory_activity_and_past_check_ins():
    memory.write_me("# About me\n\n- Building Windfall")
    seen = hb.Activity()
    for minute in (0, 5, 10):
        seen.add(NOON + dt.timedelta(minutes=minute), "blender.exe • donut.blend")
    seen.add(NOON + dt.timedelta(minutes=15), "brave.exe • YouTube")
    hb.checked(NOON, [], "Nice donut so far.")
    prompt, due = hb.prompt(NOON + dt.timedelta(minutes=20), seen)
    assert due == [] and hb.SILENT in prompt and "Nothing is scheduled" in prompt
    assert "- Building Windfall" in prompt and "12:00-12:10 blender.exe (donut.blend)" in prompt
    assert "12:15-12:15 brave.exe (YouTube)" in prompt and "Fri 12:00 Nice donut so far." in prompt


def test_reply_parsing():
    assert hb.reply("HEARTBEAT_OK") == "" and hb.reply(" heartbeat ok ") == "" and hb.reply("") == ""
    assert hb.reply('"Two hours on lanes.py. Stretch?"') == "Two hours on lanes.py. Stretch?"
    assert hb.reply('{"say": "Build passed."}') == "Build passed."
    assert hb.reply("x" * 500).endswith("…") and len(hb.reply("x" * 500)) == hb.MAX_SAY


def test_setting_by_voice():
    assert resolve("check-ins", "less often") == ("checkins", hb.TWO_HOURS)
    assert resolve("proactive", "off") == ("checkins", hb.OFF)
