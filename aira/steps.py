"""What code reads straight from the user's own words, before any model sees them.

A model can get a plain request half right; code cannot. Each reader looks at one command and either
leaves it alone (None) or returns a Read: an answer code can work out itself (the clock, a date, a sum),
a question, or the exact tool calls the words ask for. Those calls are not a shortcut: they pass the
same entity check, intent check, permission broker and read-back as the model's (SubAgent.direct).

A reader must only speak when the whole command is clear. Anything longer or odd goes to the router.
"""
from __future__ import annotations

import datetime as dt
import re
from dataclasses import dataclass
from fractions import Fraction
from typing import Callable

from .tools.saidtime import _days

# what people say before the request itself
START = (r"^\W*(?:(?:hey|hi|ok|okay|so|now|and|then|please|aira|can you|could you|would you|will you|just|"
         r"i want you to|i need you to)\W+)*")
END = r"(?:\W+(?:please|for me|now|right now|aira|thanks|thank you))*\W*$"


@dataclass(frozen=True)
class Read:
    calls: tuple[tuple[str, str, dict], ...] = ()   # (agent, tool, arguments), in order
    reply: str = ""                                 # what to say, when no tool is needed
    kind: str = "reply"                             # "reply", or "ask" when `reply` is a question
    why: str = ""                                   # for the turn's notes


Reader = Callable[[str, dt.datetime], "Read | None"]

# ---------------- the clock and the calendar ----------------

ASK = START + r"(?:(?:tell me|do you know)\W+)?"
ASKS_TIME = re.compile(ASK + r"(?:what(?:'s| is|s)? the (?:current )?time|what time(?: is it| it is))" + END, re.I)
ASKS_DATE = re.compile(ASK + r"(?:what(?:'s| is|s)? (?:the date|today'?s date|the day)(?: today)?"
                             r"|(?:what|which) (?:day|date) (?:is (?:it|today)|it is)(?: today)?)" + END, re.I)
ASKS_DAY = re.compile(ASK + r"(?:what|which) (?:day|date|day of the week) (?:is|will)(?: it)?(?: be)?(?: on)? (?P<day>.+?)" + END, re.I)


def clock_words(t: dt.time) -> str:
    if (t.hour, t.minute) in ((0, 0), (12, 0)):
        return "midnight" if t.hour == 0 else "noon"
    return f"{t.hour % 12 or 12}{f':{t.minute:02}' if t.minute else ''} {'am' if t.hour < 12 else 'pm'}"


def clock(command: str, now: dt.datetime) -> Read | None:
    if ASKS_TIME.match(command):
        return Read(reply=f"It's {clock_words(now.time())}", why="the clock is read by code")
    if ASKS_DATE.match(command):
        return Read(reply=f"It's {now:%A}, {now.day} {now:%B} {now.year}", why="the calendar is read by code")
    if not (m := ASKS_DAY.match(command)):
        return None
    said = m["day"].strip()
    named = _days(said, now)
    # only a day and nothing else: "what day is my exam on Friday" is a question for the calendar
    if len(named) != 1 or named[0].possessive or re.sub(r"\W", "", said[:named[0].span[0]] + said[named[0].span[1]:]):
        return None
    day = min(d for d in named[0].days if d >= now.date()) if any(d >= now.date() for d in named[0].days) else max(named[0].days)
    name = {0: "Today", 1: "Tomorrow"}.get((day - now.date()).days, said[:1].upper() + said[1:])
    return Read(reply=f"{name} is {day:%A}, {day.day} {day:%B} {day.year}", why="the calendar is read by code")


# ---------------- sums ----------------

_N = r"\d[\d,]*(?:\.\d+)?"
_SIGNS = ((r"plus|\+", "+"), (r"minus|-|–", "-"), (r"times|multiplied by|x|×|\*", "×"), (r"divided by|÷|/", "÷"))
_SIGN = "|".join(words for words, _ in _SIGNS)
SUM = re.compile(rf"{_N}(?:\s*(?:{_SIGN})\s*{_N})+", re.I)
PERCENT = re.compile(rf"(?P<a>{_N})\s*(?:%|percent|per cent)\s*of\s*(?P<b>{_N})", re.I)
IN_WORDS = ((rf"add (?P<a>{_N}) (?:and|to|with|plus) (?P<b>{_N})", "{a} + {b}"),
            (rf"subtract (?P<a>{_N}) from (?P<b>{_N})", "{b} - {a}"),
            (rf"multiply (?P<a>{_N}) (?:by|and|with) (?P<b>{_N})", "{a} × {b}"),
            (rf"divide (?P<a>{_N}) by (?P<b>{_N})", "{a} ÷ {b}"))
ASKS_SUM = re.compile(ASK + r"(?:(?:calculate|compute|work out|(?:what|how much)(?:'s| is| are)?)\s+)?(?P<sum>.+?)"
                            r"\s*(?:equals?|=)?" + END, re.I)
# "2026-12-24" and "24/12/2026" are dates and "9.30-10.30" is a time; a plain "24/7" or "50-50" is not a sum
NEEDS_ASKING = re.compile(rf"^{_N}(?:[-–/]{_N})+$")


def _value(text: str) -> Fraction:
    return Fraction(text.replace(",", ""))


def number_words(x: Fraction) -> str:
    """Exact when it has few decimals, else "about" with six digits after the point."""
    if x.denominator == 1:
        return f"{x.numerator:,}"
    shown = f"{float(x):,.6f}".rstrip("0").rstrip(".")
    return shown if Fraction(shown.replace(",", "")) == x else f"about {shown}"


def work_out(expression: str) -> tuple[str, Fraction] | None:
    """("12 + 3 × 4", 24): × and ÷ before + and -. None when it is not a plain sum or divides by zero."""
    if not SUM.fullmatch(expression):
        return None
    parts = re.split(rf"\s*({_SIGN})\s*", expression, flags=re.I)
    signs = [next(sign for words, sign in _SIGNS if re.fullmatch(words, p, re.I)) for p in parts[1::2]]
    numbers = [_value(p) for p in parts[::2]]
    shown = " ".join(x for pair in zip(parts[::2], signs + [""]) for x in pair).strip()
    terms = [numbers[0]]
    for sign, n in zip(signs, numbers[1:]):
        if sign in "×÷":
            if sign == "÷" and n == 0:
                return None
            terms[-1] = terms[-1] * n if sign == "×" else terms[-1] / n
        else:
            terms.append(n if sign == "+" else -n)
    return shown, sum(terms, Fraction(0))


def sums(command: str, now: dt.datetime) -> Read | None:
    m = ASKS_SUM.match(command)
    if not m or re.search(r"\bcalculator\b", command, re.I):
        return None
    said = m["sum"].strip(" .?!,")
    if p := PERCENT.fullmatch(said):
        shown, answer = f"{p['a']}% of {p['b']}", _value(p["a"]) * _value(p["b"]) / 100
    else:
        for spoken, written in IN_WORDS:
            if s := re.fullmatch(spoken, said, re.I):
                said = written.format(**s.groupdict())
        if NEEDS_ASKING.match(said) and said == command.strip(" .?!,"):
            return None
        if (worked := work_out(said)) is None:
            return None
        shown, answer = worked
    return Read(reply=f"{shown} is {number_words(answer)}", why="worked out by code")


# ---------------- all readers, in order ----------------

READERS: list[Reader] = [clock, sums]


def read(command: str, now: dt.datetime) -> Read | None:
    for reader in READERS:
        if found := reader(command, now):
            return found
    return None
