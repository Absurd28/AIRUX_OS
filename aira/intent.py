"""Layer 2, second half: is the call about the thing the *user* referred to?

The entity check asks whether everything a call names exists. Small models showed that this is not
enough: a valid call on things that exist can still not be what was asked. Five rules, in code, judged
from the user's own words (never the model's):

  1. The target must be there. A command to append to a file, or to move or cancel a calendar entry,
     never turns into creating a new one.
  2. The target must be the user's choice. When a call changes a file the user did not name, and it was
     picked from several matches or without looking, AIRA asks which one. A folder is never taken for
     a file the user named, nor a file for a folder.
  3. The time must be the user's. A new reminder or event whose time is in neither the user's words nor
     something looked up in this run is a made-up time: AIRA asks when. And when the words do give a
     day or an hour ("9pm tomorrow"), the entry must be set for that one (tools/saidtime.py).
  4. Sound and light must be the user's. AIRA changes the volume or the brightness, mutes or locks only when the user spoke of it: a small
     model turned the screen off for "Remember that I prefer dark mode".
  5. A command is not small talk. When the router takes "delete it" for a thank-you, AIRA asks what to
     delete instead of answering "happy to help".
"""
from __future__ import annotations

import datetime as dt
import json
import re
from pathlib import Path

from .tools.base import Tool, ToolError, expand
from .tools.saidtime import conflict, spoken
from .tools.timeparse import NUMBER_WORDS, WEEKDAYS, moment
from .when import REPEAT, plain

# ---------------- rule 1: the target must be there ----------------

APPEND = re.compile(r"\bappend(?:ing)?\b|\b(?:to|at) the (?:end|bottom) of\b", re.I)
CREATE_FILE = re.compile(r"\b(?:create|make|new|called|named)\b", re.I)
# what may come before the verb of a request
POLITE = (r"^\W*(?:(?:hey|ok|okay)\s+)?(?:aira\W+)?"
          r"(?:(?:(?:can|could|would|will) you|please|just|i (?:want|need)(?: you)? to)\s+)*")
# a clause that starts by moving, cancelling or removing something ("can you reschedule the yoga class")
CHANGE_ENTRY = re.compile(
    POLITE + r"(cancel|call off|delete|remove|clear|drop|move|reschedule|postpone|push|shift|bring forward|change)\b\s*(.*)$",
    re.I | re.S)
# the user also asks for a new entry: "delete x and remind me at five to check"
CREATE_ENTRY = re.compile(r"\b(?:remind|add|set|create|schedule|put|book|make|note)\b", re.I)
CLAUSE = re.compile(r"[,;]\s+|\b(?:and|then)\b", re.I)
NOT_A_NAME = frozenset(
    "the and for with from that this one all any new next today tonight tomorrow morning afternoon evening "
    "monday tuesday wednesday thursday friday saturday sunday week month calendar entry event reminder "
    "prof professor about".split())


def appends_to(args: dict, command: str) -> bool:
    """The user asked to add to this file, not to write a new one ("append the new results": a file that is there is no new one)."""
    try:
        there = expand(args["path"]).exists()
    except ToolError:
        there = False
    if CREATE_FILE.search(command) and not there:
        return False
    name = re.escape(Path(args["path"].rstrip("/")).name)
    return bool(APPEND.search(command) or re.search(rf"\badd\b.+\bto\s+(?:\w+\s+){{0,3}}\S*{name}", command, re.I | re.S))


def changed_entry(command: str) -> str | None:
    """What the user wants moved or cancelled ("yoga class"), or None if the command is not about that."""
    if CREATE_ENTRY.search(command):
        return None
    for clause in CLAUSE.split(command):
        m = CHANGE_ENTRY.match(clause)
        if m:
            thing = re.split(r"\s+(?:to|until|till|by)\s+", m.group(2), maxsplit=1)[0]
            return re.sub(r"^(?:my|the|our|a|an)\s+", "", thing.strip(" .!?"), flags=re.I)
    return None


def name_words(text: str) -> list[str]:
    return [w for w in re.findall(r"[^\W\d_]{3,}", text.lower()) if w not in NOT_A_NAME]


def _entry_question(tool: Tool, thing: str) -> str:
    words = name_words(thing)
    found = tool.existing_entries(words) if words else []
    if found:
        return (f"I found {'; '.join(found[:3])}. Adding a new one would leave the old one there. "
                "Should I cancel it, or move it, and to when?")
    if words:
        return f'I couldn\'t find "{thing}" in your calendar or reminders. Which one do you mean?'
    return "I'm not sure which calendar entry or reminder you mean. Which one is it?"


# ---------------- rule 2: the target must be the user's choice ----------------

ALL_OF_THEM = re.compile(r"\b(?:all|every|everything|each|both)\b", re.I)


def _tilde(p: Path) -> str:
    home = Path.home()
    return f"~/{p.relative_to(home)}" if p != home and p.is_relative_to(home) else str(p)


def _in_words(name: str, command: str) -> bool:
    return bool(re.search(rf"(?<![\w.-]){re.escape(name)}(?!\w|[.-]\w)", command, re.I))


def _spelled_out(p: Path, command: str) -> bool:
    """The user wrote this path in full (~/x, /home/me/x)."""
    if any(_in_words(form, command) for form in (_tilde(p), str(p))):
        return True
    for token in re.findall(r"(?:~|/)[^\s,;\"']*", command):
        try:
            if expand(token.rstrip(".?!)")) == p:
                return True
        except ToolError:
            pass
    return False


def _looked_up(steps) -> tuple[list[Path], list[Path]]:
    """Paths this run's lookups returned: (search matches, folder contents)."""
    found, listed = [], []
    for s in steps:
        r = s.result or {}
        d = r.get("data") if r.get("ok") else None
        if s.tool == "find_files" and d:
            found += [Path(m) for m in d["matches"]]
        elif s.tool == "list_dir" and d:
            listed += [Path(d["path"]) / i["name"] for i in d["items"]]
    return found, listed


def _wrong_kind(p: Path, command: str) -> str | None:
    """ "the notes file" is not the folder ~/notes, and "the plan folder" is not the file ~/plan."""
    name = re.escape(p.name)
    for kind, other, wrong in (("file", "folder", p.is_dir()), ("folder|directory", "file", p.is_file())):
        said = rf"(?<![\w./~-]){name}\s+(?:{kind})\b|\b(?:{kind})\s+(?:called\s+|named\s+)?{name}(?!\w|[.-]\w)"
        if wrong and re.search(said, command, re.I):
            return f"{_tilde(p)} is a {other}, not a {kind.split('|')[0]}. Which one do you mean?"
    return None


def _destination(args: dict) -> tuple[Path, ...]:
    try:
        d = expand(args["destination"])
    except (KeyError, ToolError):
        return ()
    return (d, d.parent)


def _target_question(tool: Tool, args: dict, command: str, steps) -> str | None:
    value = tool.changes_path(args)
    if value is None:
        return None
    try:
        target = expand(value)
    except ToolError:
        return None   # the entity check reports it
    if not target.exists() or ALL_OF_THEM.search(command) or _spelled_out(target, command):
        return None
    if q := _wrong_kind(target, command):
        return q
    found, listed = _looked_up(steps)
    words = set(name_words(re.sub(r"(?:~|/)[^\s,;]*", " ", command)))   # paths written out name themselves
    fitting = [p for p in listed if words & set(name_words(p.name))]
    destination = _destination(args)   # where it goes is not one of the things it could be
    candidates = [p for p in dict.fromkeys(found + fitting) if p not in destination]
    if target not in candidates:
        if _in_words(target.name, command):
            return None
        # not looked up and not named: a guess. A call that needs a yes shows the path when it asks.
        return None if tool.needs_confirmation(args) else f"I'm not sure which one you mean. Did you mean {_tilde(target)}?"
    # the user's words may still single one out: its file name, then the folder it is in
    for fits in (lambda p: _in_words(p.name, command), lambda p: _in_words(p.parent.name, command)):
        narrowed = [p for p in candidates if fits(p)]
        if target in narrowed:
            candidates = narrowed
    if len(candidates) == 1:
        return None
    nearest = sorted(candidates, key=lambda p: (len(p.parts), str(p)))
    more = f" and {len(nearest) - 5} more" if len(nearest) > 5 else ""
    return f"I found {len(nearest)} matches: {', '.join(_tilde(p) for p in nearest[:5])}{more}. Which one do you mean?"


# ---------------- rule 3: the time must be the user's ----------------

_NUMBER = r"(?:\d{1,4}|" + "|".join(sorted(NUMBER_WORDS, key=len, reverse=True)) + ")"
_UNIT = r"(?:second|minute|min|hour|hr|day|week|month|year)s?"
# Any word about time counts, wherever it stands: a time that was said is never asked for again
SAYS_WHEN = re.compile("|".join([
    r"\b\d{1,2}:\d{2}\b", r"\b\d{1,2}\s*(?:[ap]\.?m\b|o.?clock)", r"\b\d{4}-\d{2}-\d{2}\b", r"\b\d{1,2}/\d{1,2}\b",
    r"\b\d{1,2}(?:st|nd|rd|th)\b", r"\b(?:half past|quarter (?:past|to))\b",
    rf"\b(?:at|by|around|before|after|until|till)\s+(?:about\s+|around\s+)?(?!an?\b){_NUMBER}\b",
    rf"\b(?:{_NUMBER}|half an?|(?:a )?few|(?:a )?couple(?: of)?|next|this|every|each)\s+{_UNIT}\b",
    r"\b(?:today|tonight|tomorrow|noon|midday|midnight|morning|afternoon|evening|night|weekend|hourly|daily|weekly"
    r"|monthly|right now|right away|immediately|christmas|new year)\b",
    rf"\b(?:{'|'.join(WEEKDAYS)})s?\b", r"\bon (?:mon|tues?|wed|thu(?:rs?)?|fri|sat|sun)\b",
    r"\b(?:january|february|april|june|july|august|september|october|november|december)\b",
    r"\b(?:jan|feb|mar|march|apr|may|jun|jul|aug|sept?|oct|nov|dec)\.? \d", r"\b\d{1,2} (?:of )?(?:mar|march|may)\b",
]), re.I)
NO_TOPIC = re.compile(r"\b(?:remind me|(?:set|add|create) (?:me )?(?:a|another) reminder)"
                      r"(?:\s+(?:about|of|for)\s+(?:it|that|this|them))?(?:\s+(?:later|soon|please))*\W*$", re.I)


def _looked_up_time(value: str, steps) -> bool:
    """This time stands in something a tool returned in this run ("add the meeting in ~/plan.txt")."""
    try:
        at = moment(value, dt.datetime.now(), need_time=False).at
    except ValueError:
        return False   # the entity check asks about a time it cannot read
    h12 = at.hour % 12 or 12
    forms = rf"\b0?{at.hour}:{at.minute:02}\b"
    minutes = rf":{at.minute:02}" if at.minute else "(?::00)?"
    forms += rf"|\b{h12}{minutes}\s*{'p' if at.hour >= 12 else 'a'}\.?m\b"
    return any(re.search(forms, json.dumps(s.result.get("data"), default=str), re.I)
               for s in steps if (s.result or {}).get("ok"))


def _other_time_question(value: str, command: str) -> str | None:
    """The user gave a time and the call has another one."""
    try:
        w = moment(value, dt.datetime.now(), need_time=False)   # read exactly as the tool will read it
    except ValueError:
        return None   # the entity check asks about a time it cannot read
    if w.repeat:
        if REPEAT.search(plain(command)):
            return None
        return ("I was about to repeat it, but you didn't say that it repeats. "
                "Please tell me again with the day and the time. When should it be?")
    at = w.at
    wrong, meant = conflict(command, at, all_day=w.all_day)
    if not wrong:
        return None
    ask = f"Did you mean {spoken(meant)}?" if meant else "Please tell me again with the day and the time. When should it be?"
    return f"I was about to use {spoken(at)}, but that isn't the time you said. {ask}"


# what the orchestrator adds when the user says "yes" to "Did you mean <time>?"
CONFIRMED = re.compile(r"\(the time is (\d{4}-\d{2}-\d{2} \d{2}:\d{2})\)$")


def with_confirmed_time(tool: Tool, args: dict, command: str) -> dict:
    """The user said "yes" to one exact time: that time is used, whatever the model wrote this time."""
    m = CONFIRMED.search(command)
    if not m or tool.new_time is None or args.get(tool.new_time) == m.group(1):
        return args
    # an end that belonged to another start would be wrong too; the user gave only one time
    return {k: v for k, v in args.items() if k != "end"} | {tool.new_time: m.group(1)}


def _time_question(value: str, tool: Tool, command: str, steps) -> str | None:
    if SAYS_WHEN.search(command):
        return _other_time_question(value, command)
    if _looked_up_time(value, steps):
        return None
    if tool.name != "add_reminder":
        return "Please tell me again with the time. When is it?"
    if NO_TOPIC.search(command):
        return "What should I remind you about, and when?"
    return "Please tell me again with a time. When should I remind you?"


# ---------------- rule 4: a command is not small talk ----------------

# verb + "it"/"that ..." with nothing said about what that is. No verbs people also use in passing
# ("forget it", "stop it", "drop it", "leave it").
UNNAMED = re.compile(
    r"^(?:\W*now\s+)?" + POLITE.lstrip("^") +
    r"(delete|remove|erase|cancel|move|rename|copy|send|open|close|install|uninstall|update|upgrade|restart|start|run"
    r"|save|play|pause|print|read|write|turn|switch|shut|do|undo|redo|download|upload|commit|push|build)\s+"
    r"(it|that|this|them|these|those)\b(?:\s+(off|on|up|down|back)\b)?", re.I)


# "Rename ~/a.txt to ~/b.txt": both ends spelled out
MOVED = re.compile(r"^\W*(?:(?:hey|please|aira|can you|could you|will you)\W+)*(?P<do>rename|move)\s+(?:the\s+)?(?:(?:file|folder)\s+)?(?P<source>(?:~|/)[^\s,;\"']+)\s+(?:to|into|as)\s+(?P<to>(?:~|/)[^\s,;\"']*[^\s,;\"'.?!])[\s.!?]*(?:please)?\W*$", re.I)


# what the user must have spoken of before AIRA touches it
SPOKE_OF = (
    ("volume", re.compile(r"\b(?:volume|sounds?|audio|speakers?|headphones?|loud\w*|quiet\w*|noisy|silen\w+|mute|hear|music|song|video)\b", re.I), "the volume"),
    ("mute", re.compile(r"\b(?:volume|sounds?|audio|speakers?|quiet\w*|noisy|silen\w+|(?:un)?mute|hush|music|song|video)\b", re.I), "the sound"),
    ("brightness", re.compile(r"\b(?:bright\w*|dim\w*|dark\w*|lighter|glare|(?:screen|display|monitor)(?! ?(?:shot|time|saver|recording|reader|lock)))\b", re.I), "the screen's brightness"),
    ("lock", re.compile(r"\block\w*\b", re.I), "the screen lock"),
)
_LOOKS = re.compile(r"\b(?:dark|light|night) (?:mode|theme)\b", re.I)


def _untold_change(args: dict, command: str) -> str | None:
    action = str(args.get("action", ""))
    if action.startswith("get_"):
        return None
    said = _LOOKS.sub(" ", command)
    for part, words, what in SPOKE_OF:
        if part in action and not words.search(said):
            return f"I'm not sure you want me to change {what}. What should I do?"
    return None


# "write my landlord a note": a small model has set a reminder to do it instead
WRITES = re.compile(POLITE + r"(?:write|draft|compose)\b(?! (?:down|off)\b)", re.I)
_SCHEDULE = re.compile(r"\b(?:remind\w*|calendar|schedule|appointment|event|meeting|alarm|diary)\b", re.I)


def unnamed_command(command: str) -> str | None:
    """The question for a bare command ("Delete it."), or None. Only used when the router chose small talk."""
    for clause in CLAUSE.split(command):
        if m := UNNAMED.match(clause):
            verb, it, particle = (g.lower() if g else "" for g in m.groups())
            return f'I\'m not sure what you mean by "{it}". What should I {" ".join(filter(None, (verb, particle)))}?'
    return None


def question(tool: Tool, args: dict, command: str, steps=()) -> str | None:
    """What to ask before this call runs, or None when it fits the user's words."""
    if tool.name == "write_file" and not args.get("append") and appends_to(args, command):
        try:
            missing = not expand(args["path"]).exists()
        except ToolError:
            missing = True
        if missing:
            from .guard import entity_question
            return entity_question([("file", args["path"])])
        # the model asked to replace the file; the order was to add to it
        return f"That would replace everything in {args['path']}. Should I add it to the end of the file instead?"
    if tool.name in ("write_file", "document") and (m := MOVED.match(command)):
        from .guard import entity_question          # a file made up in place of the one to be renamed
        return entity_question([("path", m["source"])]) if not expand(m["source"]).exists() else f"Should I {m['do'].lower()} {m['source']}, and make no new file?"
    if tool.name == "controls" and (q := _untold_change(args, command)):
        return q
    if tool.existing_entries is not None:
        thing = changed_entry(command)
        # an entry that was removed in this run may be added again: that is how a move would work
        removed = any(s.tool == "forget" and (s.result or {}).get("ok") for s in steps)
        if thing is not None and not removed:
            return _entry_question(tool, thing)
    if tool.new_time is not None and WRITES.match(command) and not _SCHEDULE.search(command):
        return "I'm not sure whether you want it written now. Should I write it as a file, or remind you to do it?"
    if tool.new_time is not None and (value := args.get(tool.new_time)):
        if q := _time_question(value, tool, command, steps):
            return q
    if tool.changes_path is not None:
        return _target_question(tool, args, command, steps)
    return None
