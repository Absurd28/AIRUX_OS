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

from . import names, skills, when
from .intent import MOVED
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


def clock(command: str, now: dt.datetime) -> Read | None:
    if ASKS_TIME.match(command):
        return Read(reply=f"It's {when.clock_words(now.time())}", why="the clock is read by code")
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


_SIDE = r"(?:on|to|onto|in)\s+the\s+(?P<{}>left|right)(?:\s+(?:half|side))?(?:\s+of the screen)?"
OPEN_APP = re.compile(START + r"(?:open|launch|start(?: up)?|run|bring up)\s+(?:up\s+)?(?P<app>\w[\w .+&-]{0,60}?)(?:\s+" + _SIDE.format("at")
                      + r"|\W+(?:and|then)(?:\s+then)?\s+(?:(?:put|move|snap|place)\s+(?:it|that|this|(?:the|its) window|(?P<again>\w[\w .+&-]{0,40}?))\s+" + _SIDE.format("side")
                      + r"|(?P<do>minimi[sz]e|maximi[sz]e)\s+(?:it|that|(?:the|its) window)|make it (?P<full>full ?screen|fill the screen)))?" + END, re.I)


OPEN_BESIDE = re.compile(START + r"(?:open|launch|start(?: up)?|run|bring up)\s+(?:up\s+)?(?P<app>\w[\w .+&-]{0,40}?)\s+" + _SIDE.format("one") + r"\W+(?:and|with)\s+(?:(?:open|put)\s+)?(?P<app2>\w[\w .+&-]{0,40}?)\s+"
                         + _SIDE.format("two") + END, re.I)


def opens(command: str, now: dt.datetime) -> Read | None:
    """"Open Dolphin", "open the file manager and put it on the left": only for what is installed here. Everything else that can be
    opened (a file, a page, a project) goes on to the others, and so does the browser, which has a tool of its own."""
    from .tools.desktop import find_app
    if re.search(r"\b(?:browser|neox)\b", command, re.I):
        return None
    if m := OPEN_BESIDE.match(command):
        two = [(find_app(m[a]), m[s].lower()) for a, s in (("app", "one"), ("app2", "two"))]
        if None in (two[0][0], two[1][0]) or two[0][0] == two[1][0] or two[0][1] == two[1][1]:
            return None
        return Read(tuple(c for a, side in two for c in (("desktop", "open_app", {"name": a.name}), ("desktop", "window", {"action": side, "app": a.name}))), why="read by code")
    if not (m := OPEN_APP.match(command)):
        return None
    whole = find_app(m["app"])                          # "Search and Replace" is one app, "Kate and Dolphin" are two
    apps = [whole] if whole else [find_app(x) for x in re.split(r"\s+and\s+", m["app"], flags=re.I)]
    if None in apps or len(apps) > 3 or m["again"] and find_app(m["again"]) != apps[-1]:
        return None
    side = (m["at"] or m["side"] or "").lower()
    then = side or ("maximize" if m["full"] else "minimize" if (m["do"] or "").lower().startswith("min") else "maximize" if m["do"] else "")
    calls = [("desktop", "open_app", {"name": a.name}) for a in apps]
    return Read((*calls, *((("desktop", "window", {"action": then, "app": apps[-1].name}),) if then else ())), why="read by code")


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
                          r"|(?:is|are) (?:all )?(?:my |the |all my |this )?(?:software|system|computer|laptop|pc|apps|programs|packages|everything) up[- ]to[- ]date"
                          r"|(?:what|which) (?:apps|programs|packages|software|updates?) (?:have|has|are|is|need|needs)(?: an?)? ?(?:updates?|available|updating)"
                          r"|(?:check|look) for (?:software |app |system |program )?updates)" + END, re.I)
UNINSTALL = re.compile(START + r"uninstall\s+(?:the\s+)?(?P<name>[\w][\w .+-]{0,40}?)(?:\s+(?:app|program|package))?" + END, re.I)


def software(command: str, now: dt.datetime) -> Read | None:
    if ASKS_UPDATES.match(command):
        return Read((("system", "software", {"action": "list_updates"}),), why="read by code")
    if (m := UNINSTALL.match(command)) and not _NOT_AN_APP.search(m["name"]):
        return Read((("system", "software", {"action": "remove", "name": m["name"]}),), why="read by code")
    return None


# ---------------- files: undo, a new folder, another kind of file ----------------

UNDO = re.compile(START + r"(?:undo(?:\s+(?:that|it|this|(?:the|my|your) last (?:change|edit|one)))?|take (?:that|it|(?:the|your) last change) back|take back (?:that|(?:the|your) last change))" + END, re.I)
FOLDER = re.compile(START + r"(?:create|make|add)(?:\s+me)?\s+(?:a\s+)?(?:new\s+)?folder\s+(?:called|named)\s+(?P<q>[\"“'‘])?(?P<name>[\w][\w .()&+-]{0,60}?)(?(q)[\"”'’])"
                    r"(?:\s+(?:on|in|inside)\s+(?:the\s+|my\s+)?(?P<at>desktop|documents|downloads|pictures|music|videos|home)(?:\s+folder)?)?" + END, re.I)
_KIND = {"pdf": "pdf", "word": "docx", "docx": "docx", "excel": "xlsx", "xlsx": "xlsx", "text": "txt", "txt": "txt"}
CONVERT = re.compile(START + r"(?:convert|turn|change|save|export)\s+(?:the\s+(?:file\s+)?|my\s+)?(?P<path>(?:~|/)?[\w][\w./~ -]*?\.(?:txt|md|docx|pdf|csv))\s+(?:to|into|as)\s+(?:an?\s+)?"
                     r"(?P<to>pdf|word|docx|excel|xlsx|text|txt)(?:\s+(?:file|document|doc|sheet))?" + END, re.I)


_FOLDER = r"(?P<at>desktop|documents|downloads|pictures|music|videos|home)"
# only what was named in full: "delete the old notes" goes to the model, which has to find them first
DELETE = re.compile(START + r"(?:delete|remove|trash|throw away|erase|get rid of)\s+(?:the\s+|my\s+)?(?:(?:file|folder)\s+)?(?:called\s+|named\s+)?"
                    rf"(?:(?P<path>(?:~|/)[^\s,;\"']*[^\s,;\"'.?!])|(?P<name>\w[\w.()-]*\.\w{{1,5}})\s+(?:in|from|on|inside)\s+(?:my\s+|the\s+)?{_FOLDER}(?:\s+folder)?)" + END, re.I)
ADD_LINE = re.compile(START + r"(?:add|append)\s+(?:the\s+(?:line|text|words?)\s+)?(?P<q>[\"“'‘])?(?P<text>.+?)(?(q)[\"”'’])\s+(?:to|at)\s+the\s+(?:end|bottom)\s+of\s+(?:the\s+file\s+)?"
                      r"(?P<path>(?:~|/)[^\s,;\"']*[^\s,;\"'.?!])" + END, re.I)
# without "the end of", only where the text is plainly text: quoted, or called a line ("add a table to ~/x.md" is the model's work)
ADD_TEXT = re.compile(START + r"(?:add|append)\s+(?:the\s+(?:line|text|words?)\s+(?P<q>[\"“'‘])?|(?P<q2>[\"“'‘]))(?P<text>.+?)(?(q)[\"”'’])(?(q2)[\"”'’])\s+to\s+"
                      r"(?:the\s+file\s+)?(?P<path>(?:~|/)[^\s,;\"']*[^\s,;\"'.?!])" + END, re.I)


def _own_line(path: str) -> str:
    """What has to come before an added line, so that it does not end up behind the file's last sentence."""
    from pathlib import Path
    try:
        old = Path(path).expanduser().read_bytes()
    except (OSError, RuntimeError):
        return ""
    return "\n" if old and not old.endswith(b"\n") else ""


def files(command: str, now: dt.datetime) -> Read | None:
    def of(**args) -> Read:
        return Read((("desktop", "document", args),), why="read by code")
    if UNDO.match(command):
        return of(action="undo")
    if m := MOVED.match(command):
        return Read((("desktop", "move_path", {"source": m["source"], "destination": m["to"]}),), why="read by code")
    if m := DELETE.match(command):
        at = (m["at"] or "home").capitalize()
        return Read((("desktop", "delete_path", {"path": m["path"] or f"~/{'' if at == 'Home' else at + '/'}{m['name']}"}),), why="read by code")
    if m := ADD_LINE.match(command) or ADD_TEXT.match(command):
        return Read((("desktop", "write_file", {"path": m["path"], "content": _own_line(m["path"]) + m["text"].strip(), "append": True}),), why="read by code")
    if m := FOLDER.match(command):
        at = (m["at"] or "home").capitalize()
        return of(action="new_folder", path=f"~/{'' if at == 'Home' else at + '/'}{m['name'].strip()}")
    if (m := CONVERT.match(command)) and ("/" in m["path"] or " " not in m["path"].strip()):
        path = m["path"].strip()
        return of(action="convert", path=path if "/" in path else _somewhere(path), to=_KIND[m["to"].lower()])
    return None


_LETTER = (r"(?:(?:cover |love |thank[- ]you |resignation |leave |complaint |invitation |request |recommendation |reference )?letter|e-?mail(?: draft)?"
           r"|(?:leave|job|scholarship) application|application for (?:\w+ ){0,3}?(?:leave|job|scholarship))")
LETTER = re.compile(START + r"(?:write|draft|compose|create|make|prepare)\s+(?:me\s+|us\s+)?(?:an?\s+|the\s+|my\s+)?(?P<what>(?:(?:short|formal|polite|brief|nice|simple|quick|new|good|friendly|official)\s+)*)"
                    rf"(?:(?:pdf|word|docx)\s+)?(?P<kind>{_LETTER})(?P<rest>\W*$|[,\s]+(?:to|for|from|asking|about|that|which|saying|telling|requesting|regarding|on|because|explaining|as|in|into|and|called|named|with)\b.*)$", re.I | re.S)
_FILE_NAME = re.compile(r"(?P<p>(?:~|/)?[\w][\w./~()-]*\.(?:pdf|docx|txt|md))\b", re.I)
_SENDS = re.compile(r"\b(?:and|then)\s+(?:then\s+)?(?:e-?mail|mail|post|print|share|text|message|forward|read)\b", re.I)


def letters(command: str, now: dt.datetime) -> Read | None:
    """"Write a letter asking for two days of leave". The writer gets the user's own words; this only says that it is a letter."""
    if not (m := LETTER.match(command)) or _MORE.search(command) or _SENDS.search(command):
        return None
    from .tools.base import ToolError
    from .tools.document import KEEP, safe_name
    keep = KEEP.search(m["rest"])
    about = m["rest"][:keep.start()] if keep else m["rest"]
    topic = " ".join(f"{m['kind']}{about}".split()).strip(" .,!?")
    args = {"action": "write", "text": topic}
    file = _FILE_NAME.search(keep[0]) if keep else None
    folder = re.search(r"\b(?:on|in|to|into)\s+(?:my\s+|the\s+)?(desktop|downloads|documents)\b", keep[0], re.I) if keep else None
    if file and "/" in file["p"]:
        args["path"] = file["p"]
    elif file or folder:
        try:
            args["path"] = f"~/{folder[1].capitalize() if folder else 'Documents'}/{file['p'] if file else safe_name(topic)}"
        except ToolError:
            return None
    return Read((("desktop", "document", args),), why="a letter was asked for")


def _somewhere(name: str) -> str:
    """A bare file name: where it is, if just one of the usual folders has it."""
    from pathlib import Path
    there = [d for d in ("Documents", "Desktop", "Downloads", ".") if (Path.home() / d / name).is_file()]
    return f"~/{there[0]}/{name}".replace("/./", "/") if len(there) == 1 else f"~/{name}"


# ---------------- the schedule ----------------

_ENTRY = r"(?:reminders?|alarms?|events?|appointments?|meetings?|calls?|classe?s?)"
CANCEL = re.compile(START + rf"(?:cancel|delete|remove|clear)\s+(?P<what>(?:all\s+(?:of\s+)?)?(?:the|my|that|both)\s+(?:[\w'.:-]+\s+){{0,6}}?{_ENTRY}(?:\s+(?:about|for|to|at|on|with)\s+[^,;]{{2,50}}?)?)" + END, re.I)
MOVE = re.compile(START + r"(?:(?:actually|sorry|no|wait|instead)\W+)*(?:make|change|move|shift|push|reschedule|postpone)\s+"
                  r"(?:(?P<it>it|that|this)|(?:the|my)\s+(?P<what>\w[\w'. ]{1,40}?)(?:'s time)?)\s+(?:back\s+)?(?:to|for|at|until|till)\s+(?P<when>.*\w.*?)(?:\s+instead)?" + END, re.I)
MAKE_IT = re.compile(START + r"(?:(?:actually|sorry|no|wait|instead)\W+)*make (?:it|that)\s+(?P<when>.*\w.*?)(?:\s+instead)?" + END, re.I)
BEFORE = re.compile(START + r"(?:remind|tell|alert) me(?:\s+(?:about|of)\s+(?P<a>.{2,40}?))?\s+"
                    r"(?P<n>the|an?|one|two|three|five|ten|fifteen|twenty|thirty|\d{1,3}|half an)\s+(?P<unit>minute|min|hour|day|night|week)s?\s+(?:before|earlier|ahead)(?:\s+(?P<b>.{2,40}?))?" + END, re.I)
_COUNT = {"the": 1, "a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "five": 5, "ten": 10, "fifteen": 15, "twenty": 20, "thirty": 30, "half an": .5}
_MINUTES = {"minute": 1, "min": 1, "hour": 60, "day": 1440, "night": 1440, "week": 10080}
REMIND = re.compile(START + r"(?:remind me|set (?:me )?(?:a|an) (?:reminder|alarm)|wake me(?: up)?)\b", re.I)
_DAY_SAID = (r"(?:(?:for |on )?(?:today|tonight|tomorrow|(?:the )?day after tomorrow|(?:this |next |the )?week(?:end)?|next (?:few|7|seven) days|(?:this |next )?(?:mon|tues|wednes|thurs|fri|satur|sun)day"
             r"|(?:the )?\d{1,2}(?:st|nd|rd|th)?(?: of)? (?:january|february|march|april|may|june|july|august|september|october|november|december)"
             r"|(?:january|february|march|april|may|june|july|august|september|october|november|december) \d{1,2}(?:st|nd|rd|th)?))")
AGENDA = re.compile(ASK + rf"(?:(?:what(?:'s| is|s)?|show(?: me)?|read(?: me)?|tell me|check)\s+(?:is\s+)?(?:(?:on|in)\s+)?(?:my|the)\s+(?:schedule|calendar|agenda|day|plan)(?:\s+(?:look(?:s|ing)? like))?"
                    rf"|(?:what|do i|have i)(?: do i)? (?:have|got)(?: anything| something)?(?: planned| scheduled| going on)?(?: (?:on|in) my (?:schedule|calendar))?|what am i doing)\s*(?P<day>{_DAY_SAID})?" + END, re.I)
WHATS_ON = re.compile(ASK + rf"what(?:'s|s| is) (?:on|happening|planned|up)\s+(?:for\s+)?(?P<day>{_DAY_SAID})" + END, re.I)
BRIEFING = re.compile(START + r"(?:brief me|give me (?:my|the|a) (?:daily |morning )?briefing|(?:what's|what is) my (?:daily |morning )?briefing)(?: for today)?" + END, re.I)


def planned(command: str, now: dt.datetime) -> Read | None:
    def of(tool: str, **args) -> Read:
        return Read((("assistant", tool, args),), why="read by code")
    if BRIEFING.match(command):
        return of("agenda", day="today")
    if (m := AGENDA.match(command)) and (m["day"] or re.search(r"\b(?:schedule|calendar|agenda|day)\b", command, re.I)):
        return of("agenda", day=re.sub(r"^(?:for|on)\s+", "", (m["day"] or "today").strip()))
    if m := WHATS_ON.match(command):
        return of("agenda", day=re.sub(r"^(?:for|on)\s+", "", m["day"].strip()))
    if m := BEFORE.match(command):
        named = re.sub(r"\b(?:it|that|this|the|my|them)\b", " ", f"{m['a'] or ''} {m['b'] or ''}").strip()
        minutes = max(1, round((_COUNT.get(m["n"].lower()) or float(m["n"])) * _MINUTES[m["unit"].lower()]))
        return of("remind_before", what=named, minutes=minutes, **({"evening": True} if m["unit"].lower() == "night" else {}))
    if (m := CANCEL.match(command)) and not re.search(r"\band\b", command, re.I):
        return of("schedule", action="cancel", what=re.sub(r"^(?:the|my|that)\s+", "", m["what"], flags=re.I))
    for m in filter(None, (MOVE.match(command), MAKE_IT.match(command))):
        said = when.plain(m["when"])
        try:
            clear = when.CLOCK.search(re.sub(r"^(\d{1,2})(?=\W*$| in the| at night)", r"at \1", said)) or when.days_in(said, now) or when._spans(said)
        except when.Unclear:
            clear = True
        if clear and not re.search(r"%|percent|volume|bright|folder|file|document|\bpm to\b", command, re.I):
            return of("schedule", action="move", what=(m.groupdict().get("what") or "").strip(), when=m["when"].strip())
    # a repeating reminder: the model has no field for it, and the words say it plainly
    if REMIND.match(command) and when.REPEAT.search(when.plain(command)):
        try:
            w = when.parse(command, now)
        except when.Unclear as exc:
            return Read(reply=str(exc), kind="ask", why="the time is unclear")
        about = when.subject(command)
        if w.repeat and re.search(r"[^\W\d]{2}", about):
            return of("add_reminder", text=about, when=when.spoken(w, now))
    return None


# ---------------- ideas, names, the diary, and things to watch ----------------

SAVE_IDEA = re.compile(START + r"(?:(?:save|note|write down|keep)(?: down)? (?:this|that|my|the|a|an)(?: new)? idea\b|i(?:'ve got| have|'ve had| had| got) (?:an?|this|another)(?: new)? idea(?:\s+(?:for|about|of)\b|\s*[:,-]))", re.I)
LIST_IDEAS = re.compile(ASK + r"(?:(?:what are|show(?: me)?|list|read(?: me)?|tell me)(?: all)?(?: of)? my (?:saved )?ideas|what ideas (?:do i have|have i (?:saved|had|told you))|what(?:'s| is) in my ideas(?: notebook)?)" + END, re.I)
READ_IDEA = re.compile(ASK + r"(?:(?:read|show|open|tell)(?: me)?(?: about)?|what(?:'s| is| was)) my (?:idea (?:about|for|of) (?:the |a |an )?(?P<a>\w[\w -]{1,40}?)|(?P<b>\w[\w-]*(?: \w[\w-]*){0,2}) idea)" + END, re.I)
SPELLS = re.compile(r"\b(?:spell(?:ed|ing|s|t)?|it'?s|it is|name is|called|written)\b", re.I)
DIARY = re.compile(ASK + r"what (?:did (?:we|i|you) (?:do|talk about|work on|discuss|ask(?: you)?(?: (?:for|about|to do))?)|have (?:we|i|you) done|were we (?:doing|working on))\s+(?P<day>today|yesterday|(?:on |last )?(?:mon|tues|wednes|thurs|fri|satur|sun)day|\d{1,3} days ago)" + END, re.I)
_TELL = START + r"(?:tell|let|alert|notify|ping) me(?: know)? (?:when|once|as soon as|if)\s+"
WATCH_DOWNLOAD = re.compile(_TELL + r"(?:(?:the|my|this|that)\s+)?(?:(?P<name>\w[\w.-]*)\s+)?download(?:s|ing)?\s*(?:is|are|has|have)?\s*(?:finish(?:es|ed)?|done|completes?|completed?|over|ready)" + END, re.I)
WATCH_PROGRAM = re.compile(_TELL + r"(?:the\s+)?(?P<name>[\w][\w .+-]{0,30}?)(?: app| program)?\s+(?:closes|quits|exits|is closed|has closed|ends)" + END, re.I)
WATCH_FILE = re.compile(_TELL + r"(?:the file\s+|a file (?:called|named)\s+)?(?P<name>[\w][\w-]*(?:\.[\w-]+)+)\s+(?:appears|shows up|arrives|is there|is ready|exists|turns up)(?:\s+(?:on|in)\s+(?:my |the )?(?:desktop|documents|downloads)(?: folder)?)?" + END, re.I)
WATCHING = re.compile(ASK + r"what are you (?:watching|waiting for|keeping an eye on)" + END, re.I)
STOP_WATCH = re.compile(START + r"stop watching(?:\s+(?:for\s+)?(?:the\s+|my\s+)?(?P<name>\w[\w .-]{0,40}?))?" + END, re.I)


BACKUP = re.compile(START + r"(?:back ?up|make (?:a |me a )?(?:locked )?(?:back ?up|copy) of|save a copy of) (?:your|my|aira's) memory(?:\s+(?:to|on|onto|in|into)\s+(?:my\s+|the\s+|a\s+)?(?P<to>\S.{1,60}?)(?:\s+folder)?)?" + END, re.I)
CODE = re.compile(ASK + r"(?:show|tell|give|what(?:'s| is))(?: me)? (?:my|the) (?:memory )?recovery code" + END, re.I)


REMEMBER = re.compile(START + r"remember\s+that\s+(?P<fact>\S.{2,300}?)[\s.!]*$", re.I)
FORGET = re.compile(START + r"forget\s+(?:what\s+(?:i|we)\s+(?:said|told you|talked)|(?:everything|anything|all)(?:\s+(?:you know|i (?:said|told you)))?)\s+about\s+(?P<topic>\S.{1,80}?)[\s.!]*$", re.I)
_MORE = re.compile(r"\b(?:and|then|also)\s+(?:then\s+|please\s+)?(?:open|close|play|remind|show|tell|delete|set|turn|create|make|write|search|find|send|add|forget|remember)\b|\?\s*$", re.I)


def notes(command: str, now: dt.datetime) -> Read | None:
    def of(tool: str, **args) -> Read:
        return Read((("assistant", tool, args),), why="read by code")
    if (m := REMEMBER.match(command)) and not _MORE.search(command):
        return of("remember", fact=m["fact"])
    if (m := FORGET.match(command)) and not _MORE.search(command) and not re.fullmatch(r"(?:me|us|it|this|that|them|him|her)", m["topic"], re.I):
        return of("forget", topic=m["topic"])
    if m := BACKUP.match(command):
        return of("backup_memory", to=(m["to"] or "").strip())
    if CODE.match(command):
        return of("recovery_code")
    if SAVE_IDEA.match(command):
        return of("ideas", action="save", about="")
    if LIST_IDEAS.match(command):
        return of("ideas", action="find", about="")
    if m := READ_IDEA.match(command):
        return of("ideas", action="find", about=(m["a"] or m["b"]).strip())
    if m := DIARY.match(command):
        return of("diary", day=m["day"])
    if (letters := names.spelled(command)) and SPELLS.search(command) and len(command.split()) <= 24:
        m = re.search(r"\b(?:not|instead of|rather than)\s+([A-Za-z][\w'-]{2,30})\b", names.LETTERS.sub(" ", command))
        return of("fix_spelling", right=letters[-1], wrong=m[1] if m else "")
    return None


def waits(command: str, now: dt.datetime) -> Read | None:
    def of(**args) -> Read:
        return Read((("assistant", "watch", args),), why="read by code")
    if m := WATCH_DOWNLOAD.match(command):
        return of(until="download_finishes", name="" if (m["name"] or "").lower() in ("", "file", "current", "running") else m["name"])
    if m := WATCH_FILE.match(command):
        return of(until="file_appears", name=m["name"])
    if (m := WATCH_PROGRAM.match(command)) and not re.search(r"\b(?:it|job|build|training|run|service|container|process|test|tests|meeting|day|market|shop|store|sale)\b", m["name"], re.I):
        return of(until="program_closes", name=m["name"])
    if WATCHING.match(command):
        return of(until="list")
    if m := STOP_WATCH.match(command):
        return of(until="stop", name="" if (m["name"] or "").lower() in ("", "it", "that", "everything", "all") else m["name"])
    return None


# ---------------- all readers, in order ----------------

# ---------------- music ----------------

MY_LIST = re.compile(START + r"(?:play|put on|start|shuffle)\s+(?:me\s+)?(?:(?P<my>my|the|our)\s+)?(?P<name>[\w][\w .&'+-]{0,50}?)\s+(?:play ?list|album|folder|mix)(?:\s+please)?" + END, re.I)
ANY = re.compile(START + r"(?:(?:play|put on|start|shuffle)\s+(?:me\s+)?(?:some|any|my|a few|a|the)?\s*(?:music|songs?|tunes?|music (?:folder|library)|something)(?:\s+please)?)" + END, re.I)


def songs(command: str, now: dt.datetime) -> Read | None:
    from . import songs as heard

    def of(**args) -> Read:
        return Read((("desktop", "music", args),), why="music was asked for")
    if ANY.match(command):
        return of()
    if (m := MY_LIST.match(command)) and not re.search(r"\b(?:video|movie|game|podcast)s?\b", command, re.I) and not heard.wanted(command):
        return of(name=m["name"].strip())
    if w := heard.wanted(command):
        return of(name=w.name or w.words, find=w.words, kind=w.kind, **({"show": True} if w.show else {}))
    return None


def on_the_web(command: str, now: dt.datetime) -> Read | None:
    from . import steps_web                                # it builds on this module, so either may be loaded first
    return steps_web.looks(command, now)

def about_here(command: str, now: dt.datetime) -> Read | None:
    from . import steps_here
    return steps_here.looks(command, now)


def can_do(command: str, now: dt.datetime) -> Read | None:
    return Read(reply=skills.answer(), kind="ask", why="the list of skills") if skills.ASKED.match(command) else None


READERS: list[Reader] = [can_do, clock, sums, levels, player, power, opens, windows, programs, software, files, letters, planned, notes, waits, about_here, on_the_web, songs]


def read(command: str, now: dt.datetime, talk=None) -> Read | None:
    """talk: what was said and answered before, for what only makes sense after it ("open the second source")."""
    if talk is not None:
        from . import steps_web
        if found := steps_web.after_that(command, now, talk):
            return found
    for reader in READERS:
        if found := reader(command, now):
            return found
    return None
