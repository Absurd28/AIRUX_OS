"""Times are worked out by code from the user's own words; what is unclear is a question, never a guess."""
import datetime as dt

import pytest

from aira.when import Unclear, parse, spoken, subject

NOW = dt.datetime(2026, 12, 25, 12, 40)          # a Friday

GOOD = [
    ("remind me in 20 minutes to check the oven", "2026-12-25 13:00", "", "check the oven"),
    ("tell me after half an hour to call the bank", "2026-12-25 13:10", "", "call the bank"),
    ("remind me in an hour and a half to stretch", "2026-12-25 14:10", "", "stretch"),
    ("remind me in 1 hour 15 minutes to turn it off", "2026-12-25 13:55", "", "turn it off"),
    ("remind me in two and a half hours to eat", "2026-12-25 15:10", "", "eat"),
    ("10 minutes from now remind me to drink water", "2026-12-25 12:50", "", "drink water"),
    ("wake me up at 6:30 a.m.", "2026-12-26 06:30", "", "wake up"),
    ("remind me at 9 to eat", "2026-12-25 21:00", "", "eat"),
    ("remind me at half past six to leave", "2026-12-25 18:30", "", "leave"),
    ("remind me at twenty past six to leave", "2026-12-25 18:20", "", "leave"),
    ("remind me at quarter to 7 to leave", "2026-12-25 18:45", "", "leave"),
    ("remind me at 6.45 pm to leave", "2026-12-25 18:45", "", "leave"),
    ("remind me at 18:15 to log off", "2026-12-25 18:15", "", "log off"),
    ("remind me tonight at 8 to charge the phone", "2026-12-25 20:00", "", "charge the phone"),
    ("remind me tonight at 1 to sleep", "2026-12-26 01:00", "", "sleep"),
    ("remind me tomorrow at 9 in the morning to pay Rahul", "2026-12-26 09:00", "", "pay Rahul"),
    ("remind me in two days at 5 pm to submit the form", "2026-12-27 17:00", "", "submit the form"),
    ("I have an exam on Monday at 10", "2026-12-28 10:00", "", "an exam"),
    ("note a meeting with Dr. Rao tomorrow at 4", "2026-12-26 16:00", "", "a meeting with Dr. Rao"),
    ("next Friday at noon lunch with Meena", "2027-01-01 12:00", "", "lunch with Meena"),
    ("remind me on 12 January at 3.30 pm to pay the fees", "2027-01-12 15:30", "", "pay the fees"),
    ("remind me on the 3rd of March at 10 am to renew it", "2027-03-03 10:00", "", "renew it"),
    ("every day at 9 pm remind me to take my medicine", "2026-12-25 21:00", "daily", "take my medicine"),
    ("remind me every morning at 7 to run", "2026-12-26 07:00", "daily", "run"),
    ("on weekdays at 8 am remind me to pack lunch", "2026-12-28 08:00", "weekdays", "pack lunch"),
    ("every Monday at 7 am remind me about the gym", "2026-12-28 07:00", "weekly", "the gym"),
    ("every Friday at 3 pm remind me to back up", "2026-12-25 15:00", "weekly", "back up"),
    ("remind me tomorrow at 5 pm to send the daily report", "2026-12-26 17:00", "", "send the daily report"),
]


@pytest.mark.parametrize("said, at, repeat, what", GOOD)
def test_when(said, at, repeat, what):
    w = parse(said, NOW)
    assert (f"{w.at:%Y-%m-%d %H:%M}", w.repeat, w.all_day) == (at, repeat, False)
    if what:
        assert subject(said) == what


@pytest.mark.parametrize("said, question", [
    ("remind me to call Priya", "When"), ("remind me tomorrow morning to call mom", "At what time"), ("remind me tomorrow to call", "At what time"),
    ("every day at 9 remind me to drink water", "morning or in the evening"), ("remind me today at 8 am to run", "already past"),
    ("remind me every 2 hours to stand", "every day, on weekdays or every week"), ("remind me every week at 5 pm to clean", "which day"),
    ("remind me at 3 pm and 5 pm to call", "more than one time"), ("remind me on 31 February at 5 pm", "no 31 February"),
    ("remind me at 25 pm", "didn't get the time"), ("remind me later to eat", "When"), ("remind me yesterday at 5 to eat", "already past"), ("remind me on Monday or Tuesday at 5 pm", "more than one day"),
])
def test_unclear_is_a_question(said, question):
    with pytest.raises(Unclear, match=question):
        parse(said, NOW)


def test_a_day_is_enough_for_an_event():
    w = parse("my exams start on 12 January", NOW, need_time=False)
    assert w.all_day and spoken(w, NOW) == "on Tuesday, 12 January 2027"


def test_the_answer_to_a_question_completes_it():
    first = "remind me tomorrow morning to call mom"
    assert parse(["9", first], NOW).at == dt.datetime(2026, 12, 26, 9)
    assert parse(["evening", "every day at 9 remind me to drink water"], NOW).at == dt.datetime(2026, 12, 25, 21)
    assert parse(["tomorrow", "remind me today at 8 am to run"], NOW).at == dt.datetime(2026, 12, 26, 8)
    assert parse(["at 5 pm", "remind me to call Priya"], NOW).at == dt.datetime(2026, 12, 25, 17)


def test_the_model_only_picks_between_times_the_user_said():
    said = "remind me at 5 pm that the meeting is at 6 pm"
    assert parse(said, NOW, hint="at 5 pm").at.hour == 17
    assert parse("remind me at 5 pm to eat", NOW, hint="at 7 pm").at.hour == 17          # never said: ignored
    assert parse("remind me tomorrow at 5 pm that my exam is on Monday", NOW, hint="tomorrow at 5 pm").at == dt.datetime(2026, 12, 26, 17)


def test_spoken():
    say = lambda s: spoken(parse(s, NOW), NOW)
    assert say("in 20 minutes") == "today at 1 pm" and say("every Monday at 7 am") == "every Monday at 7 am"
    assert say("on Monday at 10") == "on Monday, 28 December at 10 am" and say("tomorrow at noon") == "tomorrow at noon"
