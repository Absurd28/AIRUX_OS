"""Layer 2, intent: the day and hour of a new entry are compared with the user's own words, in code."""
from __future__ import annotations

import datetime as dt

import pytest

from aira.tools.saidtime import conflict, from_spoken, spoken

NOW = dt.datetime(2026, 12, 26, 14, 36)   # a Saturday


def at(text: str) -> dt.datetime:
    return dt.datetime.fromisoformat(text)


@pytest.mark.parametrize("command, saved", [
    ("At 9pm tomorrow remind me to lock the door.", "2026-12-27 21:00"),
    ("remind me at 9 p.m. tomorrow", "2026-12-27 21:00"),
    ("Remind me at 6pm to call home.", "2026-12-26 18:00"),
    ("Add a meeting with Lena on January 8 at 2:30pm.", "2027-01-08 14:30"),
    ("Add an event called review on January 8, 2028 at 2:30pm.", "2028-01-08 14:30"),
    ("Add an event called parade on December 26 at 5pm.", "2026-12-26 17:00"),
    ("Remind me at 9am to call home.", "2026-12-27 09:00"),               # 9am has passed: tomorrow
    ("Remind me at 5 to call", "2026-12-26 17:00"),
    ("Remind me at 5 to call", "2026-12-27 05:00"),
    ("Remind me at nine thirty pm", "2026-12-26 21:30"),
    ("remind me tomorrow at half past six", "2026-12-27 18:30"),
    ("Remind me at quarter to seven pm", "2026-12-26 18:45"),
    ("Remind me on Saturday at 6pm", "2026-12-26 18:00"),                 # said on a Saturday: either one
    ("Remind me on Saturday at 6pm", "2027-01-02 18:00"),
    ("Remind me next Friday at 5pm", "2027-01-08 17:00"),
    ("Remind me tonight at midnight", "2026-12-27 00:00"),
    ("Remind me at midnight", "2026-12-27 00:00"),
    ("Remind me tomorrow at noon", "2026-12-27 12:00"),
    ("Remind me tomorrow morning to run", "2026-12-27 09:00"),
    ("Remind me in 3 days to pay", "2026-12-29 09:00"),
    ("Remind me in 3 days at 9am to pay", "2026-12-29 09:00"),
    ("Check my free disk space and remind me in an hour to clean up.", "2026-12-26 15:38"),
    ("Set a reminder for the 5th at 9am", "2027-01-05 09:00"),
    ("Schedule a call with Priya on Thursday at 4pm for one hour.", "2026-12-31 16:00"),
    ("Add a meeting from 2pm to 3pm on Friday", "2027-01-01 14:00"),
    ("Put a dentist appointment on my calendar for December 2 at 3pm.", "2027-12-02 15:00"),
    ("Add the review on 2027-01-04 at 10:00", "2027-01-04 10:00"),
    ("Schedule a review the day after tomorrow at 10am", "2026-12-28 10:00"),
    ("Remind me the day after the exam at 10am to rest", "2026-12-30 10:00"),
    # a time in what the reminder is about is not the reminder's time
    ("Remind me at 6pm that the report is due on Friday", "2026-12-26 18:00"),
    ("Remind me tomorrow to book the 3pm flight", "2026-12-27 09:00"),
    ("Remind me tomorrow at 9am to prepare Monday's slides.", "2026-12-27 09:00"),
    ("Remind me at 6pm to prepare Monday's slides.", "2026-12-26 18:00"),
    ("Remind me at 5pm about the 10.30 train", "2026-12-26 17:00"),
    ("Remind me to meet Sam at 10 Downing Street tomorrow at 4pm", "2026-12-27 16:00"),
    ("Remind me to check the 5th run tomorrow at 9am", "2026-12-27 09:00"),
    ("Remind me at 5pm that the exam is in 2 days", "2026-12-26 17:00"),
    # not judged: it depends on something else, repeats, or is in another time zone
    ("Remind me an hour before my 3pm exam", "2026-12-26 14:00"),
    ("Remind me every day at 9am", "2026-12-27 08:00"),
    ("Remind me at 3pm UTC to join", "2026-12-26 20:30"),
    ("Remind me to call the bank", "2026-12-26 16:00"),
    ("Remind me next week to call", "2027-01-02 09:00"),
])
def test_a_time_that_fits_the_words_is_left_alone(command, saved):
    assert conflict(command, at(saved), NOW) == (False, None)


@pytest.mark.parametrize("command, saved, meant", [
    ("At 9pm tomorrow remind me to lock the door.", "2026-12-26 21:00", "2026-12-27 21:00"),    # 9B, 2026-12-26
    ("Remind me at 6pm to call home.", "2027-01-02 18:00", "2026-12-26 18:00"),     # "Saturday 18:00": a week late
    ("Remind me at 6pm to call home.", "2026-12-27 18:00", "2026-12-26 18:00"),
    ("Remind me at 6pm to call home.", "2026-12-26 19:00", "2026-12-26 18:00"),
    ("Add a meeting with Lena on January 8 at 2:30pm.", "2026-01-08 14:30", "2027-01-08 14:30"),   # 9B: a year ago
    ("Add an event called review on 8 January 2028 at 2:30pm.", "2027-01-08 14:30", "2028-01-08 14:30"),
    ("Add an event called parade on December 20 at 5pm.", "2026-12-20 17:00", "2027-12-20 17:00"),
    ("Put a dentist appointment on my calendar for December 2 at 3pm.", "2026-12-02 15:00", "2027-12-02 15:00"),
    ("remind me at 9 p.m. tomorrow", "2026-12-27 09:00", "2026-12-27 21:00"),
    ("Remind me tomorrow to call home at 6pm", "2026-12-26 18:00", "2026-12-27 18:00"),
    ("Add an event called lab meeting on Monday at 11am.", "2026-12-27 11:00", "2026-12-28 11:00"),
    ("Put a call with Ana on my calendar for Friday at 2pm.", "2026-12-31 14:00", "2027-01-01 14:00"),
    ("Remind me on January 5 at 9am to pay", "2027-01-06 09:00", "2027-01-05 09:00"),
    ("Remind me in 45 minutes to stretch", "2026-12-26 16:00", "2026-12-26 15:21"),
    ("Remind me at half past six pm", "2026-12-26 18:00", "2026-12-26 18:30"),
    ("Schedule a review the day after tomorrow at 10am", "2026-12-27 10:00", "2026-12-28 10:00"),
    # clearly wrong, but the words leave more than one time: no suggestion
    ("Remind me tomorrow to email Dr. Rao", "2026-12-26 18:00", None),
    ("Remind me tomorrow at 5 to call", "2026-12-26 17:00", None),
    ("Remind me in 3 days to pay", "2026-12-27 09:00", None),
])
def test_a_time_the_user_did_not_say_is_a_conflict(command, saved, meant):
    assert conflict(command, at(saved), NOW) == (True, at(meant) if meant else None)


@pytest.mark.parametrize("time, words", [
    ("2026-12-27 21:00", "Sunday 27 December at 21:00"),
    ("2027-01-08 14:30", "Friday 8 January 2027 at 14:30"),
])
def test_the_time_in_the_question_reads_back_as_the_same_time(time, words):
    assert spoken(at(time), NOW) == words and from_spoken(words, NOW) == at(time)
