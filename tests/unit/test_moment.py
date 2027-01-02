"""The one reader for the time in a tool call. Most of these texts were written by the 2B, 4B or 9B model in a run."""
from __future__ import annotations

import datetime as dt

import pytest

from aira import intent
from aira.tools.timeparse import moment
from test_guard import home, make  # noqa: F401  (home is a fixture)

NOW = dt.datetime(2026, 12, 26, 14, 36)   # a Saturday


@pytest.mark.parametrize("text, expected", [
    ("Saturday 2026-12-26 at 18:00", "2026-12-26T18:00"),
    ("Saturday 2026-12-26 at 6pm", "2026-12-26T18:00"),
    ("10pm on Saturday 2026-12-26", "2026-12-26T22:00"),
    ("Monday 2026-12-28 at 8:00 AM", "2026-12-28T08:00"),
    ("Wednesday, December 30, 2026, 18:00", "2026-12-30T18:00"),
    ("Wednesday, December 30, 2026 at 10:27", "2026-12-30T10:27"),
    ("Wednesday, 2026-12-30, 10:15 AM", "2026-12-30T10:15"),
    ("Friday, January 1, 2027, at 5:00 PM", "2027-01-01T17:00"),
    ("January 8 at 2:30pm", "2027-01-08T14:30"),
    ("December 2 15:00", "2027-12-02T15:00"),
    ("28 December 2026 12:05", "2026-12-28T12:05"),
    ("Wednesday at noon", "2026-12-30T12:00"),
    ("11pm tonight", "2026-12-26T23:00"),
    ("20:01 tomorrow", "2026-12-27T20:01"),
    ("day after tomorrow 10am", "2026-12-28T10:00"),
    ("Fri 5pm", "2027-01-01T17:00"),                 # was read as 5pm today
    ("2027/01/08 14:30", "2027-01-08T14:30"),        # was read as tomorrow
    ("2026-12-28 3:30 PM", "2026-12-28T15:30"),
    ("tomorrow 9am", "2026-12-27T09:00"),            # what parse_when reads stays as it was
    ("in 2 minutes", "2026-12-26T14:38"),
])
def test_reads_what_the_models_write(text, expected):
    w = moment(text, NOW)
    assert w.at.isoformat(timespec="minutes") == expected and not w.repeat and not w.all_day


@pytest.mark.parametrize("text", [
    "Saturday, December 27, 2026, at 10:00 AM",      # 27 December is a Sunday: which one is wrong?
    "Friday 2026-12-25 03:32",                       # past
    "28 December at 4:30", "tomorrow 5", "quarter past four tomorrow",   # morning or evening
    "an hour before 5pm", "2 hours before 5pm tomorrow", "Monday next week 10am", "28/12/2026 3pm",
    "3pm UTC", "2026-12-28T15:00:00Z", "later", "now", "tomorrow", "sometime",
])
def test_asks_about_what_is_unclear_or_half_read(text):
    with pytest.raises(ValueError):
        moment(text, NOW)


@pytest.fixture
def registry(home, tmp_path):
    return make(home, tmp_path, [])[0].registry


def _day(n: int) -> dt.date:
    return dt.date.today() + dt.timedelta(days=n)


@pytest.mark.parametrize("command, value", [
    ("At 9pm tomorrow remind me to lock the door.", lambda: f"{_day(2):%A %Y-%m-%d} at 21:00"),
    ("At 9pm tomorrow remind me to lock the door.", lambda: f"{_day(1):%A, %B} {_day(1).day}, {_day(1).year}, at 8:00 PM"),
    ("Add an event called lab meeting tomorrow at 5pm.", lambda: "tomorrow"),                  # the hour is lost
    ("Add an event called lab meeting tomorrow.", lambda: f"{_day(2)} at 9am"),
    ("Remind me tomorrow at 9am to call the bank.", lambda: "every day at 9am"),
])
def test_a_wrong_time_is_stopped_in_every_form_the_tool_can_read(home, registry, command, value):
    """0.2.1: the tool had learned to read these forms and the check had not, so a wrong time went through."""
    tool = registry.get("add_event" if "event" in command else "add_reminder")
    value = value()
    assert moment(value, dt.datetime.now(), need_time=False)
    args = {"title": "x", "start": value} if tool.name == "add_event" else {"text": "x", "when": value}
    q = intent.question(tool, args, command)
    assert q and ("that isn't the time you said" in q or "you didn't say that it repeats" in q)


@pytest.mark.parametrize("command, value", [
    ("At 9pm tomorrow remind me to lock the door.", lambda: f"{_day(1):%A %Y-%m-%d} at 21:00"),
    ("Remind me every day at 9am to stretch.", lambda: "every day at 9 am"),
    ("Remind me on Mondays at 9am to stretch.", lambda: "every Monday at 9 am"),
    ("Add an event called open day tomorrow.", lambda: f"{_day(1)} 09:00"),
    ("Add an event called open day tomorrow.", lambda: "tomorrow"),
])
def test_a_right_time_in_those_forms_goes_through(home, registry, command, value):
    tool = registry.get("add_event" if "event" in command else "add_reminder")
    args = {"title": "x", "start": value()} if tool.name == "add_event" else {"text": "x", "when": value()}
    assert intent.question(tool, args, command) is None
