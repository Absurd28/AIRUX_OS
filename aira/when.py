"""When the user means: a date and time worked out in code from their own words, never by the model.

"in 20 minutes", "after half an hour", "tomorrow at 9", "on Monday at 10", "12 January at 3 pm", "tonight at 8", "every day at 9 pm".
An hour without am or pm is taken as the next one that makes sense (Monday at 10 is the morning, Monday at 4 the afternoon), and
AIRA's answer says which. What stays unclear ("tomorrow morning") is a question to the user: Unclear.

tools/timeparse.py reads the short time a model wrote; this module reads whole sentences and repeating times.
"""
from __future__ import annotations

import calendar
import datetime as dt
import re
from dataclasses import dataclass

DAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
MONTHS = tuple(m.lower() for m in calendar.month_name[1:])
_NUM = {w: n for n, w in enumerate("zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen "
                                   "eighteen nineteen twenty".split())} | {"thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "ninety": 90}
_DAY = "|".join(DAYS)
_MONTH = "|".join(f"{m}|{m[:3]}" for m in MONTHS)
_UNIT = r"(minutes?|mins?|hours?|hrs?|days?|weeks?)"
RELATIVE = re.compile(rf"\b(?:(?:in|after|within|for)\s+(?:the next\s+)?(\d+(?:\.5)?)\s*{_UNIT}(?:\s+(?:and\s+)?(\d+)\s*(minutes?|mins?))?"
                      rf"|(\d+(?:\.5)?)\s*{_UNIT}\s+(?:from now|later))\b")
DATE = re.compile(rf"\b(?:on\s+)?(?:(?:the\s+)?(\d{{1,2}})(?:st|nd|rd|th)?\s+(?:of\s+)?({_MONTH})|({_MONTH})\s+(\d{{1,2}})(?:st|nd|rd|th)?)\b(?:,?\s+(20\d\d))?")
ISO = re.compile(r"\b(20\d\d)-(\d\d)-(\d\d)\b")
NAMED = re.compile(rf"\b(?:on\s+)?(day after tomorrow|the day after tomorrow|tomorrow|today|tonight|(?:(?:this|next|coming)\s+)?(?:{_DAY})s?)\b")
CLOCK = re.compile(r"\b(?:(at|by|around)\s+)?(?:(\d{1,2})(?::(\d\d))?\s*(am|pm|o'clock)\b|(\d{1,2}):(\d\d)\b|(noon|midnight)\b)|\b(?:at|by|around)\s+(\d{1,2})\b(?!\s*(?:%|percent|minutes?|mins?|hours?|days?|weeks?))")
PART = re.compile(r"\b(?:in the |this |at )?(morning|afternoon|evening|night|tonight)\b")
REPEAT = re.compile(rf"\b(?:(every ?day|daily|each day|every (?:morning|evening|night|afternoon))|(every weekday|on weekdays|weekdays)|(every week|weekly|(?:every|each)\s+(?:{_DAY})|(?:on\s+)?(?:{_DAY})s(?=\s+at\b)))\b")
OTHER_REPEAT = re.compile(r"\b(?:every|each)\s+(?:\d+|other|month|year|hour|minute|half)\b|\b(?:hourly|monthly|yearly)\b")


class Unclear(ValueError):
    """What to ask the user."""


@dataclass(frozen=True)
class When:
    at: dt.datetime
    all_day: bool = False                # only a day was said
    repeat: str = ""                     # daily, weekdays, weekly


def plain(text: str) -> str:
    """The way times are written after hearing: "9 p.m.", "6.30", "half an hour", "twenty minutes"."""
    t = " ".join(text.lower().replace("’", "'").split())
    t = re.sub(r"\b([ap])\.?\s?m\b\.?", r"\1m", t)
    t = re.sub(r"\b(\d{1,2})\.(\d\d)(?=\s*(?:am|pm)\b)|(?<=at )(\d{1,2})\.(\d\d)\b", lambda m: f"{m[1] or m[3]}:{m[2] or m[4]}", t)
    t = re.sub(r"\b(twenty|thirty|forty|fifty)[ -](one|two|three|four|five|six|seven|eight|nine)\b", lambda m: str(_NUM[m[1]] + _NUM[m[2]]), t)
    t = re.sub(r"\bhalf an? hour\b|\bhalf hour\b", "30 minutes", t)
    t = re.sub(r"\b(?:an|one|1) hour and (?:a half|30 minutes)\b|\b(?:one|1) and a half hours?\b", "90 minutes", t)
    t = re.sub(r"\b(\d+|two|three|four|five) and a half hours?\b", lambda m: f"{int(_NUM.get(m[1], m[1] if m[1].isdigit() else 0)) * 60 + 30} minutes", t)
    t = re.sub(r"\ba couple of (?=minutes|hours|days)", "2 ", t)
    t = re.sub(r"\ban? (?=(?:minute|hour|day|week)\b)", "1 ", t)
    t = re.sub(rf"\b({'|'.join(_NUM)})\b(?=\s*(?:am|pm|o'clock|minutes?|mins?|hours?|hrs?|days?|weeks?|thirty|fifteen|forty|(?:{_MONTH})\b))", lambda m: str(_NUM[m[1]]), t)
    t = re.sub(rf"(?<=\bat )({'|'.join(_NUM)})\b", lambda m: str(_NUM[m[1]]), t)
    t = re.sub(r"\b(\d{1,2}) (thirty|fifteen|forty five|45|30|15)(?= ?(?:am|pm)\b|$)", lambda m: f"{m[1]}:{ {'thirty': 30, 'fifteen': 15, 'forty five': 45}.get(m[2], m[2]) }", t)
    t = re.sub(r"(?<!at )(?<![\d:])\b(\d{1,2}(?::\d\d)?) (?=in the (?:morning|afternoon|evening)\b|at night\b)", r"at \1 ", t)      # "make it 6 in the evening"
    hour = "|".join(list(_NUM)[1:13])

    def around(m: re.Match) -> str:                         # "twenty past six", "quarter to 7"
        mins = {"half": 30, "quarter": 15}.get(m[1]) or int(_NUM.get(m[1], m[1]))
        h = int(_NUM.get(m[3], m[3]))
        return f"at {h}:{mins:02}" if m[2] == "past" else f"at {(h - 2) % 12 + 1}:{60 - mins:02}"
    t = re.sub(rf"\b(half|quarter|five|ten|twenty|25|[1-5]?\d)(?: minutes?)? (past|to) (\d{{1,2}}|{hour})\b(?!\s*(?:minutes?|hours?|days?))", around, t)
    return re.sub(r"\bat at\b", "at", t)


def _clocks(t: str) -> list[tuple[int, int, str]]:
    """(hour, minute, am/pm/24/"") of every time of day in it."""
    out = []
    for m in CLOCK.finditer(t):
        if m[7]:
            out.append((12 if m[7] == "noon" else 0, 0, "24"))
        elif m[5]:
            h = int(m[5])
            out.append((h, int(m[6]), "24" if h > 12 or m[5].startswith("0") else ""))
        else:
            h = int(m[2] or m[8])
            mark = m[4] if m[4] in ("am", "pm") else ""
            out.append((h, int(m[3] or 0), mark or ("24" if h > 12 or h == 0 else "")))
    return list(dict.fromkeys(out))


def days_in(t: str, now: dt.datetime) -> list[dt.date]:
    """Every day named in it, in the order of the kinds: a full date before "Friday" before "in 3 days"."""
    today, out = now.date(), []
    for m in ISO.finditer(t):
        out.append((int(m[1]), int(m[2]), int(m[3])))
    for m in DATE.finditer(t):
        day, month = int(m[1] or m[4]), next(i for i, x in enumerate(MONTHS, 1) if x.startswith((m[2] or m[3])[:3]))
        year = int(m[5]) if m[5] else today.year + ((month, day) < (today.month, today.day))
        out.append((year, month, day))
    dates = []
    for y, mo, da in out:
        try:
            dates.append(dt.date(y, mo, da))
        except ValueError:
            raise Unclear(f"There is no {da} {MONTHS[mo - 1].capitalize() if 0 < mo < 13 else mo} in that year. Which day do you mean?") from None
    full = len(dates)
    for m in NAMED.finditer(t):
        w = m[1]
        if "after tomorrow" in w:
            dates.append(today + dt.timedelta(days=2))
        elif w == "tomorrow":
            dates.append(today + dt.timedelta(days=1))
        elif w in ("today", "tonight"):
            dates.append(today)
        else:
            name = w.split()[-1]
            if any(DAYS[d.weekday()] == name for d in dates[:full]):       # "Thursday, 31 December": one day, said twice
                continue
            ahead = (DAYS.index(name if name in DAYS else name[:-1]) - today.weekday()) % 7
            dates.append(today + dt.timedelta(days=ahead or (0 if w.startswith("this") else 7)))
    for n, unit in _spans(t):
        if unit in "dw":
            dates.append(today + dt.timedelta(days=round(n * (7 if unit == "w" else 1))))
    return list(dict.fromkeys(dates))


def _spans(t: str) -> list[tuple[float, str]]:
    """"in 2 hours and 5 minutes" -> (125, "m"); days and weeks stay "d" and "w"."""
    out = []
    for m in RELATIVE.finditer(t):
        n, unit = float(m[1] or m[5]), (m[2] or m[6])[0]
        out.append((n * 60 + int(m[3] or 0), "m") if unit == "h" else (n + int(m[3] or 0) * (unit == "m"), unit))
    return list(dict.fromkeys(out))


def _repeats(t: str, hint: str) -> list[str]:
    out = []
    for m in REPEAT.finditer(t):
        if m[0] in ("daily", "weekly", "weekdays") and m[0] not in hint and not re.search(rf"{m[0]}\s+at\b", t):
            continue                                                 # "the daily report" says nothing about how often
        out.append("daily" if m[1] else "weekdays" if m[2] else "weekly")
    return list(dict.fromkeys(out))


def _time(clock: tuple[int, int, str], day: dt.date | None, now: dt.datetime, part: str, repeats: bool) -> dt.time:
    h, mi, mark = clock
    if not (0 <= h < 24 and 0 <= mi < 60) or mark in ("am", "pm") and not 1 <= h <= 12:
        raise Unclear("I didn't get the time. What time do you mean?")
    if mark == "24":
        return dt.time(h, mi)
    if not mark and part:
        mark = "am" if part == "morning" or part == "night" and h in (12, 1, 2, 3, 4) else "pm"
    if mark:
        return dt.time(h % 12 + (12 if mark == "pm" else 0), mi)
    if repeats:
        raise Unclear(f"Is that {h}{f':{mi:02}' if mi else ''} in the morning or in the evening?")
    morning, later = dt.time(h % 12, mi), dt.time(h % 12 + 12, mi)
    if day is None or day == now.date():                     # the next one from now
        return later if dt.datetime.combine(now.date(), morning) <= now < dt.datetime.combine(now.date(), later) or h == 12 else morning
    return morning if 7 <= h <= 11 else later


def _one(what: str, found: list[list], hinted: list) -> object | None:
    """found: per sentence, the latest first. The latest one that says it counts; the hint picks between two."""
    for some in found:
        if len(some) > 1:
            some = [x for x in some if x in hinted] or some
        if len(some) > 1:
            raise Unclear(f"I heard more than one {what}. Which one do you mean?")
        if some:
            return some[0]
    return None


def parse(said: str | list[str], now: dt.datetime, hint: str = "", need_time: bool = True) -> When:
    """said: the user's words, or several sentences, the latest first (their answer, then what they first asked).
    hint: the part of them the model took for the time. It only decides between two times that the user said."""
    texts = [plain(x) for x in ([said] if isinstance(said, str) else said)]
    texts = [re.sub(r"^\W*(\d{1,2})\W*$", r"at \1", t) for t in texts]                 # "At what time?" "9."
    h, now = plain(hint), now.replace(microsecond=0)
    if re.match(r"\d{1,2}(?::\d\d)?\W*$", h):
        h = f"at {h}"
    if any(OTHER_REPEAT.search(t) for t in texts) and not any(REPEAT.search(t) for t in texts):
        raise Unclear("I can repeat something every day, on weekdays or every week. Which one do you want?")
    repeat = _one("way to repeat it", [_repeats(t, h) for t in texts], _repeats(h, h)) or ""
    clock = _one("time", [_clocks(t) for t in texts], _clocks(h))
    span = _one("time", [[x for x in _spans(t) if x[1] == "m"] for t in texts], _spans(h))
    if span and not repeat and not (clock and _clocks(h) and not _spans(h)):
        if not 0 < span[0] <= 60 * 24 * 366:
            raise Unclear("I didn't get the time. When do you want it?")
        return When(now + dt.timedelta(minutes=span[0]))
    day = None if repeat in ("daily", "weekdays") else _one("day", [days_in(t, now) for t in texts], days_in(h, now))
    part = next((m[1].replace("tonight", "night") for t in texts if (m := PART.search(t))), "")
    if re.search(r"\b(?:yesterday|last (?:week|night|month))\b", texts[0]) and day is None and (clock or not subject(texts[0])):
        raise Unclear("That is already past. When do you want it?")
    if clock is None:
        if day is None and not repeat and not part:
            raise Unclear("When should that be?")
        if need_time or repeat or day is None:
            raise Unclear("At what time?")
        return When(dt.datetime.combine(day, dt.time(0, 0)), all_day=True)
    if any(re.search(r"\bwake\b", t) for t in texts) and not clock[2] and not part and 3 <= clock[0] <= 11:
        clock = (*clock[:2], "am")                                             # nobody is woken at 6 in the evening
    if repeat == "weekly" and day is None:
        raise Unclear("On which day of the week?")
    at = _time(clock, day, now, part, bool(repeat))
    when = dt.datetime.combine(day or now.date(), at)
    if repeat:
        while when - dt.timedelta(days=7) > now and repeat == "weekly":        # "every Friday", said on a Friday morning
            when -= dt.timedelta(days=7)
        return When(following(when, repeat, now, first=True), repeat=repeat)
    if when <= now:
        if day is None or part == "night" and at.hour < 5:                     # "tonight at 1"
            when += dt.timedelta(days=1)
        else:
            raise Unclear(f"{clock_words(when.time())} {day_words(when.date(), now.date())} is already past. When do you want it?")
    return When(when)


def following(at: dt.datetime, repeat: str, now: dt.datetime, first: bool = False) -> dt.datetime:
    """The next time of a repeating reminder after now. first: "at" itself still counts."""
    step = dt.timedelta(days=7 if repeat == "weekly" else 1)
    if not first:
        at += step
    while at <= now or repeat == "weekdays" and at.weekday() > 4:
        at += step
    return at


def clock_words(t: dt.time) -> str:
    if (t.hour, t.minute) in ((0, 0), (12, 0)):
        return "midnight" if t.hour == 0 else "noon"
    return f"{t.hour % 12 or 12}{f':{t.minute:02}' if t.minute else ''} {'am' if t.hour < 12 else 'pm'}"


def day_words(d: dt.date, today: dt.date) -> str:
    n = (d - today).days
    if n in (-1, 0, 1):
        return ("yesterday", "today", "tomorrow")[n + 1]
    return f"on {d:%A}, {d.day} {d:%B}" + (f" {d.year}" if d.year != today.year else "")


def spoken(w: When, now: dt.datetime) -> str:
    """"today at 9 pm", "every day at 9 pm", "on Monday, 28 December at 10 am"."""
    if w.repeat:
        every = {"daily": "every day", "weekdays": "on weekdays", "weekly": f"every {w.at:%A}"}[w.repeat]
        return f"{every} at {clock_words(w.at.time())}"
    day = day_words(w.at.date(), now.date())
    return day if w.all_day else f"{day} at {clock_words(w.at.time())}"


_LEAD = re.compile(r"^\W*(?:(?:hey|hi|ok|okay|and|also|please|aira|can you|could you|will you|just|i want you to|i need you to)\W+)*"
                   r"(?:(?:remind|tell|alert|notify|ping) me(?: again)?|set (?:a|an|me a) (?:reminder|alarm)|(?:add|note|put|save)(?: down)?(?: (?:a|an) (?:reminder|event))?"
                   r"|(?:i|we) have|(?:i|we)'ve got|there(?:'s| is))\b")


def subject(text: str) -> str:
    """The user's words without the time and the "remind me": "check the oven"."""
    t = plain(text)
    t = REPEAT.sub(lambda m: m[0] if m[0] in ("daily", "weekly", "weekdays") else " ", t)          # "the daily report"
    for rx in (RELATIVE, DATE, ISO, NAMED, CLOCK, PART):
        t = rx.sub(" ", t)
    t = re.sub(r"\bwake me up\b", "wake up", " ".join(t.split()))
    t = _LEAD.sub(" ", t, count=1)
    t = re.sub(r"\b(?:on|at|by|for)\s+(?=(?:about|for|with|on|at|in|and)\b)", " ", t)              # "exam on [Monday] about algorithms"
    t = re.sub(r"^[\s,.]*(?:(?:to|that|about|for|of)\b[\s,.]*)+", "", " ".join(t.split()))
    t = re.sub(r"(?:[\s,.]+(?:to|that|about|for|on|at|in|and|please))*[\s,.?!]*$", "", t).strip()
    as_said = {w.lower(): w for w in reversed(re.findall(r"[\w'.]+", text))}               # "Dr. Rao" keeps its capitals
    return re.sub(r"[\w'.]+", lambda m: as_said.get(m[0], m[0]), t)
