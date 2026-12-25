"""Layer 2, second half: is the call about the thing the *user* referred to?

The entity check asks whether everything a call names exists. Small models showed that this is not
enough: a valid call on things that exist can still not be what was asked. Two rules, in code, judged
from the user's own words (never the model's):

  1. The target must be there. A command to append to a file, or to move or cancel a calendar entry,
     never turns into creating a new one.
  2. The target must be the user's choice. When a call changes a file the user did not name, and it was
     picked from several matches or without looking, AIRA asks which one. A folder is never taken for
     a file the user named, nor a file for a folder.
"""
from __future__ import annotations

import re
from pathlib import Path

from .tools.base import Tool, ToolError, expand

# ---------------- rule 1: the target must be there ----------------

APPEND = re.compile(r"\bappend(?:ing)?\b|\b(?:to|at) the (?:end|bottom) of\b", re.I)
CREATE_FILE = re.compile(r"\b(?:create|make|new|called|named)\b", re.I)
# a clause that starts by moving, cancelling or removing something ("can you reschedule the yoga class")
CHANGE_ENTRY = re.compile(
    r"^\W*(?:(?:hey|ok|okay)\s+)?(?:aira\W+)?(?:(?:(?:can|could|would|will) you|please|just|i (?:want|need)(?: you)? to)\s+)*"
    r"(cancel|call off|delete|remove|clear|drop|move|reschedule|postpone|push|shift|bring forward|change)\b\s*(.*)$",
    re.I | re.S)
# the user also asks for a new entry: "delete x and remind me at five to check"
CREATE_ENTRY = re.compile(r"\b(?:remind|add|set|create|schedule|put|book|make|note)\b", re.I)
CLAUSE = re.compile(r"[,;]\s+|\b(?:and|then)\b", re.I)
NOT_A_NAME = frozenset(
    "the and for with from that this one all any new next today tonight tomorrow morning afternoon evening "
    "monday tuesday wednesday thursday friday saturday sunday week month calendar entry event reminder "
    "prof professor about".split())


def appends_to(args: dict, command: str) -> bool:
    """The user asked to add to this file, not to write a new one."""
    if CREATE_FILE.search(command):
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
        return (f"I found {'; '.join(found[:3])}. I can't change an entry yet, and adding a new one would "
                "leave the old one there. What should I do instead?")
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
    if tool.existing_entries is not None:
        thing = changed_entry(command)
        # an entry that was removed in this run may be added again: that is how a move would work
        removed = any(s.tool == "forget" and (s.result or {}).get("ok") for s in steps)
        if thing is not None and not removed:
            return _entry_question(tool, thing)
    if tool.changes_path is not None:
        return _target_question(tool, args, command, steps)
    return None
