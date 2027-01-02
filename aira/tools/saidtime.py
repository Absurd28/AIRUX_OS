"""Which times do the user's own words allow? Code, not the model, checks the day and the hour.

`conflict(command, at)` compares the time a reminder or event would get with what the user said. It only
speaks when the words are clear: "9pm tomorrow" is never today, and "at 6pm" is never six days away.
Relative or repeated times ("an hour before the exam", "every day"), other time zones and times that may
belong to the topic ("the report due on Friday") are left alone.
"""
from __future__ import annotations

import datetime as dt
import re
from typing import NamedTuple

from .timeparse import NUMBER_WORDS, WEEKDAYS

SLACK = dt.timedelta(minutes=5)   # "in an hour", written down a moment later by the model
MONTHS = ["january", "february", "march", "april", "may", "june", "july", "august", "september", "october",
          "november", "december"]
HOURS = {w: n for w, n in NUMBER_WORDS.items() if n <= 12 and w not in ("a", "an")}
MINUTES = {"fifteen": 15, "twenty": 20, "thirty": 30, "forty five": 45, "forty-five": 45, "fifty": 50}
_H = r"\d{1,2}|" + "|".join(sorted(HOURS, key=len, reverse=True))
_N = r"\d{1,3}|" + "|".join(sorted(map(re.escape, NUMBER_WORDS), key=len, reverse=True))
_AMPM = r"[ap]\.?\s?m\b\.?"
_DAY = rf"today|tonight|tomorrow|{'|'.join(WEEKDAYS)}"
_MONTH = "|".join(f"{m}|{m[:3]}" for m in MONTHS) + "|sept"

# the time depends on something else, repeats, or is in another zone: not judged here
NOT_JUDGED = re.compile(
    r"\b(?:before|(?<!\bday )after|earlier|prior|until|till|between|within|every|each|daily|weekly|monthly|hourly|nightly"
    r"|weekdays?|weekends?|from now on|not (?:at |on )?\d|instead|utc|gmt|[ecmp]s?t|cet|ist|bst|time ?zone|their time"
    rf"|(?:last|past) (?:{_DAY}))\b|\bday after (?!tomorrow\b)", re.I)
CLOCK = re.compile(
    rf"(?P<half>half past|quarter past|quarter to)\s+(?P<hh>{_H})\b(?:\s*(?P<hap>{_AMPM}))?"
    r"|(?P<noon>\bnoon\b|\bmidday\b)|(?P<midnight>\bmidnight\b)"
    rf"|(?<![\w:./-])(?P<h>\d{{1,2}})[:.](?P<m>\d{{2}})(?![\d:.]?\d|\s*%)(?:\s*(?P<ap>{_AMPM}))?"
    rf"|(?<![\w:./-])(?P<h2>{_H})(?:[ -](?P<mw>{'|'.join(MINUTES)}))?\s*(?P<ap2>{_AMPM}|o.?clock\b)"
    rf"|(?<=\bat )(?P<h3>{_H})\b(?:[ -](?P<mw3>{'|'.join(MINUTES)}))?(?![:.]?\d|\s*%)", re.I)
DATE = re.compile(
    rf"(?P<iso>\b\d{{4}}-\d{{2}}-\d{{2}}\b)|\b(?P<mo>{_MONTH})\.? (?P<d>\d{{1,2}})(?:st|nd|rd|th)?\b(?!:)(?:,? (?P<y>20\d\d)\b)?"
    rf"|\b(?:the )?(?P<d2>\d{{1,2}})(?:st|nd|rd|th)?(?: of)? (?P<mo2>{_MONTH})\b(?:,? (?P<y2>20\d\d)\b)?"
    rf"|(?P<second>\b(?:the )?day after tomorrow\b)|\bthe (?P<d3>\d{{1,2}})(?:st|nd|rd|th)\b|\b(?P<word>{_DAY})\b(?P<own>['’]s)?", re.I)
OFFSET = re.compile(
    rf"\bin (?:about |around )?(?P<half>half an? hour)\b"
    rf"|\bin (?:about |around )?(?P<n>{_N}) (?P<u>minute|min|hour|hr|day|week)s?\b(?! and)"
    rf"|\b(?P<half2>half an? hour) from now\b|\b(?P<n2>{_N}) (?P<u2>minute|min|hour|hr|day|week)s? from now\b", re.I)
# words that may stand between a day and its hour ("tomorrow morning at 9", "9pm on Friday")
JOIN = re.compile(r"[\s,]*(?:(?:at|on|around|about|by|for|in the|this|next|morning|afternoon|evening|night)[\s,]+)*", re.I)
# a time in one of these places is the reminder's own, not part of what it is about
LEAD = re.compile(r"(?:^\W*|\bremind me\s+|\breminder\s+|\b(?:calendar|schedule)\s+|\b(?:event|entry|meeting|call)\s+)"
                  r"(?:(?:for|on|at|by|this|next|around|about)\s+)*$", re.I)
AT = re.compile(r"\b(?:at|for|by|from|around|about)\s+$", re.I)
# "remind me at 6:45pm that the concert is on Thursday": what follows "that" is what the reminder says
_IN = r"(?:[ap]\.\s?m\.|[^.!?;]|(?<=\d)\.(?=\d))*?"
TOLD = re.compile(
    rf"(?P<lead>(?:^|(?<=[.!?;] )){_IN})\b(?:remind me|(?:set |add |make )?(?:me )?a reminder)(?P<gap>{_IN})\s"
    rf"(?P<told>that\b(?! (?:same |very )?(?:day|night|morning|afternoon|evening|week|{_DAY}|{_MONTH})\b).*?)"
    rf"(?=[.!?;](?:\s|$)|\band (?:also |then )?(?:remind|set|add|put|schedule|make|at|on|in|{_DAY})\b|$)", re.I)
MANNERS = re.compile(r"\b(?:hey|hi|ok|okay|please|aira|can you|could you|would you|will you)\b", re.I)
AFTER_BARE = re.compile(rf"\s*(?:$|[.,!?;]|(?:to|on|in|for|and|please|sharp|that|about|remind|{_DAY}|{_MONTH})\b)", re.I)


class Clock(NamedTuple):
    times: frozenset[dt.time]
    span: tuple[int, int]
    sure: bool


class Day(NamedTuple):
    days: frozenset[dt.date]
    span: tuple[int, int]
    possessive: bool


def _hour(text: str) -> int:
    return int(text) if text.isdigit() else HOURS[text.lower()]


def _times(h: int, m: int, ampm: str | None, padded: bool = False) -> frozenset[dt.time]:
    """Without am or pm, "at 5" may be 05:00 or 17:00."""
    if h > 23 or m > 59 or (ampm and not 1 <= h <= 12):
        return frozenset()
    if ampm:
        return frozenset({dt.time(h % 12 + (12 if ampm[0].lower() == "p" else 0), m)})
    if h > 12 or h == 0 or padded:
        return frozenset({dt.time(h, m)})
    return frozenset({dt.time(h % 12, m), dt.time(h % 12 + 12, m)})


def _clocks(command: str) -> list[Clock]:
    out = []
    for m in CLOCK.finditer(command):
        g, bare = m.groupdict(), False
        if g["half"]:
            h, minute = _hour(g["hh"]), {"half past": 30, "quarter past": 15, "quarter to": 45}[g["half"].lower()]
            if minute == 45:
                h = h - 1 or 12
            times = _times(h, minute, g["hap"])
        elif g["noon"]:
            times = frozenset({dt.time(12)})
        elif g["midnight"]:
            times = frozenset({dt.time(0)})
        elif g["h"]:
            times = _times(int(g["h"]), int(g["m"]), g["ap"], g["h"].startswith("0"))
            bare = "." in m.group(0)[:3] and not g["ap"]
        elif g["h2"]:
            times = _times(_hour(g["h2"]), MINUTES.get((g["mw"] or "").lower(), 0),
                           g["ap2"] if g["ap2"][0] in "aApP" else None)
        else:
            times = _times(_hour(g["h3"]), MINUTES.get((g["mw3"] or "").lower(), 0), None)
            bare = not AFTER_BARE.match(command, m.end())
        if times:
            before = command[:m.start()]
            out.append(Clock(times, m.span(), not bare and bool(AT.search(before) or LEAD.search(before))))
    return out


def _month_day(month: str, day: int, years) -> frozenset[dt.date]:
    number = next(i for i, name in enumerate(MONTHS, 1) if name.startswith(month.lower()[:3]))
    out = set()
    for year in years:
        try:
            out.add(dt.date(year, number, day))
        except ValueError:
            pass
    return frozenset(out)


def _days(command: str, now: dt.datetime) -> list[Day]:
    out, today = [], now.date()
    for m in DATE.finditer(command):
        g = m.groupdict()
        if g["iso"]:
            try:
                days = frozenset({dt.date.fromisoformat(g["iso"])})
            except ValueError:
                continue
        elif g["mo"] or g["mo2"]:
            year, month, day = g["y"] or g["y2"], g["mo"] or g["mo2"], int(g["d"] or g["d2"])
            if year:
                days = _month_day(month, day, [int(year)])
            else:   # "January 8" is the next one: 9B saved it for the January that had passed
                coming = [d for d in _month_day(month, day, (now.year, now.year + 1)) if d >= today]
                days = frozenset(coming and [min(coming)])
        elif g["second"]:
            days = frozenset({today + dt.timedelta(days=2)})
        elif g["d3"]:
            days = frozenset(d for i in range(-31, 63) if (d := today + dt.timedelta(days=i)).day == int(g["d3"]))
        elif g["word"].lower() == "tomorrow":
            days = frozenset({today + dt.timedelta(days=1)})
        elif g["word"].lower() in ("today", "tonight"):
            days = frozenset({today})
        else:   # "Friday" said on a Friday may be today; "next Friday" may be either of the next two
            ahead = (WEEKDAYS.index(g["word"].lower()) - now.weekday()) % 7
            days = frozenset(today + dt.timedelta(days=ahead + 7 * i) for i in (0, 1))
        if days:
            out.append(Day(days, m.span(), bool(g["own"])))
    return out


def _attached(command: str, a: tuple[int, int], b: tuple[int, int]) -> bool:
    first, second = sorted((a, b))
    return first[1] <= second[0] and bool(JOIN.fullmatch(command, first[1], second[0]))


def _offsets(command: str, now: dt.datetime) -> list[tuple[dt.datetime, bool]]:
    """(time, whether only its date counts)"""
    out = []
    for m in OFFSET.finditer(command):
        g = m.groupdict()
        if g["half"] or g["half2"]:
            out.append((now + dt.timedelta(minutes=30), False))
            continue
        n, unit = (g["n"] or g["n2"]).lower(), (g["u"] or g["u2"]).lower()
        n = int(n) if n.isdigit() else NUMBER_WORDS[n]
        key = {"min": "minutes", "hr": "hours"}.get(unit, unit + "s")
        out.append((now + dt.timedelta(**{key: n}), key in ("days", "weeks")))
    return out


def _only_a_time(text: str) -> bool:
    rest, found = MANNERS.sub(" ", text), 0
    for kind in (OFFSET, CLOCK, DATE):
        rest, n = kind.subn(" ", rest)
        found += n
    return bool(found) and bool(JOIN.fullmatch(rest + " "))


def _own_words(command: str) -> str:
    """The command without what the reminder is to say, when its own time stands before that."""
    m = TOLD.search(command)
    if not m or not (_only_a_time(m["gap"]) or (not m["gap"].strip() and _only_a_time(m["lead"]))):
        return command
    return command[:m.start("told")] + " " * len(m["told"]) + command[m.end("told"):]


def _night(day: dt.date, t: dt.time) -> set[dt.date]:
    """"tonight at 1am" and "Friday at midnight" may mean the night that follows."""
    return {day, day + dt.timedelta(days=1)} if t.hour < 5 else {day}


def conflict(command: str, at: dt.datetime, now: dt.datetime | None = None,
             all_day: bool = False) -> tuple[bool, dt.datetime | None]:
    """(the user said another time, the one time they can have meant if there is only one).
    all_day: the entry would get a day and no hour."""
    now = (now or dt.datetime.now()).replace(second=0, microsecond=0)
    at = at.replace(second=0, microsecond=0)
    command = _own_words(command)
    if NOT_JUDGED.search(command):
        return False, None
    clocks, days, offsets = _clocks(command), _days(command, now), _offsets(command, now)
    if any(at.date() == t.date() if date_only else abs(at - t) <= SLACK for t, date_only in offsets):
        return False, None
    sure_clocks = [c for c in clocks if c.sure or any(_attached(command, c.span, d.span) for d in days)]
    sure_days = [d for d in days if not d.possessive and (
        LEAD.search(command[:d.span[0]]) or any(_attached(command, c.span, d.span) for c in clocks))]
    if offsets and not sure_clocks and not sure_days:
        return True, offsets[0][0] if len(offsets) == 1 and not offsets[0][1] else None
    if not sure_clocks and not sure_days:
        return False, None

    said_times = {t for c in clocks for t in c.times}
    said_days = {d for day in days for d in day.days}
    if all_day:
        wrong = bool(sure_clocks) or at.date() not in said_days
    elif sure_clocks and at.time() not in said_times:
        wrong = True
    elif sure_days:
        wrong = not any(at.date() in _night(d, at.time()) for d in said_days)
    else:   # an hour and no day: today, or tomorrow once that hour has passed
        passed = dt.datetime.combine(now.date(), at.time()) <= now
        coming = {now.date(), now.date() + dt.timedelta(days=1)} if passed else {now.date()}
        wrong = at.date() not in coming and not any(at.date() in _night(d, at.time()) for d in said_days)
    if not wrong:
        return False, None
    return True, _only_meaning(sure_clocks, sure_days, clocks, days, now)


def spoken(t: dt.datetime, now: dt.datetime | None = None) -> str:
    """"Sunday 27 December at 21:00", for AIRA's question; with the year when it is not this one."""
    year = "" if t.year == (now or dt.datetime.now()).year else f" {t.year}"
    return f"{t:%A} {t.day} {t:%B}{year} at {t:%H:%M}"


SPOKEN = rf"(?:{'|'.join(WEEKDAYS)}) \d{{1,2}} (?:{'|'.join(MONTHS)})(?: \d{{4}})? at \d{{2}}:\d{{2}}"


def from_spoken(text: str, now: dt.datetime | None = None) -> dt.datetime | None:
    """The time in a question AIRA asked; without a year the nearest one is meant."""
    if not re.fullmatch(SPOKEN, text, re.I):
        return None
    _, day, month, *year, _, clock = text.split()
    now = now or dt.datetime.now()
    years = [int(y) for y in year] or (now.year - 1, now.year, now.year + 1)
    options = [dt.datetime.combine(d, dt.time.fromisoformat(clock)) for d in _month_day(month, int(day), years)]
    return min(options, key=lambda t: abs(t - now)) if options else None


def _only_meaning(sure_clocks, sure_days, clocks, days, now) -> dt.datetime | None:
    if len(clocks) != 1 or not sure_clocks or len(days) > 1 or (days and not sure_days):
        return None
    options = {dt.datetime.combine(d, t) for t in clocks[0].times
               for d in (days[0].days if days else (now.date(), now.date() + dt.timedelta(days=1)))}
    ahead = sorted(t for t in options if t > now)
    if len(clocks[0].times) > 1:   # "at 5": morning or evening is the user's to say
        return None
    return ahead[0] if ahead else None
