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


# ---------------- this PC: levels, music, power, windows, programs ----------------

_THE = r"(?:(?:the|my|this|your)\s+)?"
_PC = r"(?:pc|computer|laptop|machine|system)"
_WHAT = {"volume": "volume", "sound": "volume", "speakers": "volume", "speaker": "volume", "brightness": "brightness",
         "screen brightness": "brightness", "display brightness": "brightness"}
_LEVEL_OF = r"(?P<what>volume|sound|speakers?|(?:screen |display )?brightness)"
_AMOUNT = r"(?:\s+(?:by\s+)?(?:(?P<by>\d{1,3})\s*(?:%|percent)?|a (?P<some>little|bit|little bit|lot)))?"
SET_LEVEL = re.compile(START + rf"(?:set|change|put|turn|bring|make|raise|lower|increase|decrease|reduce)?\s*(?:up |down )?{_THE}{_LEVEL_OF}"
                       r"(?:\s+(?:up|down))?\s+(?:level\s+)?(?:to|at)\s+(?P<n>\d{1,4})\s*(?:%|percent)?" + END, re.I)
CHANGE_LEVEL = re.compile(START + rf"(?:(?:turn|bring|put)\s+(?:(?P<d1>up|down)\s+{_THE}{_LEVEL_OF}|{_THE}(?P<what2>volume|sound|brightness)\s+(?P<d2>up|down))"
                          rf"|(?P<d3>increase|raise|decrease|reduce|lower)\s+{_THE}(?P<what3>volume|sound|(?:screen |display )?brightness)"
                          rf"|{_THE}(?P<what4>volume|brightness)\s+(?P<d4>up|down)){_AMOUNT}" + END, re.I)
LOUDER = re.compile(START + r"(?:make (?:it|the (?:sound|music)|the screen)\s+)?(?:a (?:little|bit|little bit)\s+)?(?P<w>louder|quieter|brighter|dimmer|darker)" + END, re.I)
ASKS_LEVEL = re.compile(ASK + rf"(?:what(?:'s| is)?|how (?:loud|high|bright) is)\s+{_THE}(?:current\s+)?{_LEVEL_OF}(?:\s+(?:level|at|now|set to))*" + END, re.I)
MUTE = re.compile(START + rf"(?P<w>mute|unmute)(?:\s+{_THE}(?:sound|volume|speakers?|{_PC}|audio|it))?" + END, re.I)
_MUSIC = r"(?:music|song|track|video|playback|audio)"
PLAYER = re.compile(START + rf"(?:(?P<pause>pause|stop)\s+{_THE}{_MUSIC}|(?P<play>resume|unpause|continue)\s+{_THE}{_MUSIC}|(?P<play2>play)\s+{_THE}music"
                    rf"|(?:play\s+|skip to\s+|go to\s+)?{_THE}(?P<next>next)\s+(?:song|track)|skip\s+(?:{_THE}|this )(?P<next2>song|track)"
                    rf"|(?:play\s+|go (?:back )?to\s+)?{_THE}(?P<prev>previous|last)\s+(?:song|track))" + END, re.I)
ASKS_SONG = re.compile(ASK + r"(?:what(?:'s| is)?|which)\s+(?:(?:song|track|music)\s+(?:is\s+)?(?:this|that|playing|on)|playing|(?:this|that) (?:song|track))(?:\s+is(?: this| that)?)?" + END, re.I)
LOCK = re.compile(START + rf"lock\s+{_THE}(?:screen|{_PC})" + END, re.I)
SLEEP = re.compile(START + rf"(?:(?:put|send)\s+{_THE}{_PC}\s+to sleep|suspend\s+{_THE}{_PC})" + END, re.I)
OFF = re.compile(START + rf"(?:shut ?down|power off|turn off|switch off)\s+{_THE}{_PC}" + END, re.I)
AGAIN = re.compile(START + rf"(?:restart|reboot)\s+{_THE}{_PC}" + END, re.I)


def _controls(action: str, level: int | None = None) -> Read:
    args = {"action": action} | ({} if level is None else {"level": level})
    return Read((("system", "controls", args),), why="read by code")


def levels(command: str, now: dt.datetime) -> Read | None:
    if m := MUTE.match(command):
        return _controls(m["w"].lower())
    if m := SET_LEVEL.match(command):
        return _controls(f"set_{_WHAT[m['what'].lower()]}", int(m["n"]))
    if m := CHANGE_LEVEL.match(command):
        what = _WHAT[(m["what"] or m["what2"] or m["what3"] or m["what4"]).lower()]
        up = (m["d1"] or m["d2"] or m["d3"] or m["d4"]).lower() in ("up", "increase", "raise")
        by = int(m["by"]) if m["by"] else {"lot": 25, None: 10}.get(m["some"], 5)
        return _controls(f"change_{what}", by if up else -by)
    if m := LOUDER.match(command):
        w = m["w"].lower()
        return _controls("change_volume" if w in ("louder", "quieter") else "change_brightness", 10 if w in ("louder", "brighter") else -10)
    if m := ASKS_LEVEL.match(command):
        return _controls(f"get_{_WHAT[m['what'].lower()]}")
    return None


def player(command: str, now: dt.datetime) -> Read | None:
    if m := PLAYER.match(command):
        return _controls("pause" if m["pause"] else "play" if m["play"] or m["play2"] else "next" if m["next"] or m["next2"] else "previous")
    return _controls("what_is_playing") if ASKS_SONG.match(command) else None


def power(command: str, now: dt.datetime) -> Read | None:
    for words, action in ((LOCK, "lock"), (SLEEP, "sleep"), (OFF, "shut_down"), (AGAIN, "restart")):
        if words.match(command):
            return _controls(action)
    return None


_APP = r"(?P<app>\w[\w .+&-]{0,40}?)(?:\s+(?:app|window))?"
# "it" and "this" need the conversation; a file, a page or a task is not a window
_NOT_AN_APP = re.compile(r"\b(?:it|this|that|them|one|file|folder|tab|page|website|document|note|service|container|costs?|risks?|errors?|and|then)\b", re.I)
ARRANGE = re.compile(START + rf"(?:(?P<do>minimi[sz]e|maximi[sz]e)\s+{_THE}{_APP}|(?:put|move|snap)\s+{_THE}(?P<app2>\w[\w .+&-]{{0,40}}?)(?:\s+(?:app|window))?"
                     r"\s+(?:on|to|onto)\s+the\s+(?P<side>left|right)(?:\s+(?:half|side))?(?:\s+of the screen)?)" + END, re.I)
SHOW_DESKTOP = re.compile(START + r"(?:minimi[sz]e (?:everything|all(?: (?:the |my |open )?(?:windows|apps))?)|show (?:me )?the desktop)" + END, re.I)
CLOSE_APP = re.compile(START + r"close\s+(?:the\s+)?(?P<app>\w[\w .+&-]{0,40}?)\s+(?:app|window)" + END, re.I)
ASKS_OPEN = re.compile(ASK + r"(?:(?:what|which) (?:apps|windows|programs) (?:are|do i have) (?:currently )?open|(?:list|show)(?: me)? (?:the |my )?open (?:apps|windows|programs))" + END, re.I)
TYPE_IN = re.compile(START + r"type\s+(?P<q>[\"“'‘])?(?P<text>.+?)(?(q)[\"”'’])\s+(?:in|into|in to)\s+(?:the\s+)?(?P<app>\w[\w .+&-]{0,40}?)(?:\s+(?:app|window))?" + END, re.I | re.S)
PRESS_IN = re.compile(START + r"(?:press|click)(?:\s+on)?\s+(?:the\s+)?(?P<q>[\"“'‘])?(?P<text>[^\"”’]{1,60}?)(?(q)[\"”'’])\s+(?:button\s+)?in\s+(?:the\s+)?(?P<app>\w[\w .+&-]{0,40}?)(?:\s+(?:app|window))?" + END, re.I)


def windows(command: str, now: dt.datetime) -> Read | None:
    def of(**args) -> Read:
        return Read((("desktop", "window", args),), why="read by code")
    if SHOW_DESKTOP.match(command):
        return of(action="minimize", app="everything")
    if ASKS_OPEN.match(command):
        return of(action="list")
    if (m := ARRANGE.match(command)) and not _NOT_AN_APP.search(app := m["app"] or m["app2"]):
        return of(action=m["side"].lower() if m["side"] else "minimize" if m["do"].lower().startswith("min") else "maximize", app=app)
    if (m := CLOSE_APP.match(command)) and not _NOT_AN_APP.search(m["app"]):
        return of(action="close", app=m["app"])
    for words, action in ((TYPE_IN, "type"), (PRESS_IN, "press")):
        # in the browser its own tool reads and clicks; a file is written, not typed into
        if (m := words.match(command)) and not _NOT_AN_APP.search(m["app"]) and not re.search(r"\b(?:browser|neox|terminal|\w+\.\w{1,4})\b", m["app"], re.I):
            return Read((("desktop", "in_app", {"action": action, "app": m["app"], "text": m["text"].strip()}),), why="read by code")
    return None


_USES = r"(?:using|eating|taking|hogging|uses?|takes?)"
ASKS_HOG = re.compile(ASK + rf"(?:what|which (?:app|program|process)(?:s|es)?)(?:'s| is| are)?\s+{_USES}\s+(?:up\s+)?(?:the most|the least|so much|all|most of|all of)\s+{_THE}(?P<what>memory|ram|cpu|processor)" + END, re.I)
ASKS_STARTUP = re.compile(ASK + rf"(?:(?:what|which) (?:apps|programs) (?:start|open|launch|run)(?: up)?|(?:list|show)(?: me)? {_THE}(?:startup|autostart) (?:apps|programs)|what are {_THE}(?:startup|autostart) (?:apps|programs))"
                          rf"(?:\s+(?:by themselves|on their own|automatically|at (?:startup|login|boot)|with {_THE}{_PC}|when i (?:log in|start {_THE}{_PC})))*" + END, re.I)
SET_STARTUP = re.compile(START + r"(?:stop|prevent|keep)\s+(?:the\s+)?(?P<app>\w[\w .+-]{0,30}?)(?: app)?\s+from\s+(?:starting|opening|launching)(?:\s+up)?"
                         r"(?:\s+(?:by itself|on its own|automatically|at (?:startup|login|boot)|when i log in))*" + END, re.I)
FORCE = re.compile(START + r"(?:force[- ]?(?:quit|stop|close)|kill)\s+(?:the\s+)?(?P<app>\w[\w .+-]{0,30}?)(?:\s+(?:app|program|process))?" + END, re.I)


def programs(command: str, now: dt.datetime) -> Read | None:
    def of(**args) -> Read:
        return Read((("system", "programs", args),), why="read by code")
    if (m := ASKS_HOG.match(command)) and "the least" not in command.lower():
        return of(action="most_memory" if m["what"].lower() in ("memory", "ram") else "most_processor")
    if ASKS_STARTUP.match(command) and re.search(r"startup|autostart|login|log in|boot|themselves|their own|automatic|with ", command, re.I):
        return of(action="startup_list")
    if (m := SET_STARTUP.match(command)) and not _NOT_AN_APP.search(m["app"]):
        return of(action="startup_off", name=m["app"])
    if (m := FORCE.match(command)) and not _NOT_AN_APP.search(m["app"]):
        return of(action="stop", name=m["app"])
    return None


ASKS_UPDATES = re.compile(ASK + r"(?:(?:are there|do i have|is there)(?: any)? (?:software |app |system |program )?updates?(?: available)?"
                          r"|(?:what|which) (?:apps|programs|packages|software|updates?) (?:have|has|are|is|need|needs)(?: an?)? ?(?:updates?|available|updating)"
                          r"|(?:check|look) for (?:software |app |system |program )?updates)" + END, re.I)
UNINSTALL = re.compile(START + r"uninstall\s+(?:the\s+)?(?P<name>[\w][\w .+-]{0,40}?)(?:\s+(?:app|program|package))?" + END, re.I)


def software(command: str, now: dt.datetime) -> Read | None:
    if ASKS_UPDATES.match(command):
        return Read((("system", "software", {"action": "list_updates"}),), why="read by code")
    if (m := UNINSTALL.match(command)) and not _NOT_AN_APP.search(m["name"]):
        return Read((("system", "software", {"action": "remove", "name": m["name"]}),), why="read by code")
    return None


# ---------------- all readers, in order ----------------

READERS: list[Reader] = [clock, sums, levels, player, power, windows, programs, software]


def read(command: str, now: dt.datetime) -> Read | None:
    for reader in READERS:
        if found := reader(command, now):
            return found
    return None
