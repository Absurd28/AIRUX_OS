"""Clear requests about this PC, the phone and what AIRA remembers, read from the user's words: find a file, scan for viruses, ask after the
drivers, ring the phone. They are on her own list (aira.skills), and the small model sent some of them to the wrong tool: "Ring my phone"
became a reminder.

Part of aira.steps; the same rule holds: a reader speaks only when the whole command is clear.
"""
from __future__ import annotations

import datetime as dt
import re

from .steps import ASK, END, START, Read, _somewhere

_FILE = r"(?P<file>(?:~|/)[^\s,;\"']*[^\s,;\"'.?!]|\w[\w.()-]*\.\w{1,5})"
_FOLDER = r"(?P<at>desktop|documents|downloads|pictures|music|videos)"
ABOUT_ME = re.compile(ASK + r"what (?:(?:all )?do you (?:know|remember) about me|have you (?:saved|stored|remembered|learned|learnt) about me|do you have (?:saved |stored )?about me)" + END, re.I)
FIND = re.compile(START + rf"(?:(?:find|locate|search for|look for)\s+|where(?:'s| is| are)\s+)(?:me\s+)?(?:(?:the|my|a)\s+)?(?:file\s+(?:called\s+|named\s+)?(?P<name>\w[\w.()-]*(?:\s\w[\w.()-]*)?)|{_FILE}|(?P<name2>\w[\w-]*)\s+file)" + END, re.I)
# "find the text file", "where is the log file": a kind of file, not its name
_NO_NAME = re.compile(r"^(?:text|word|pdf|excel|log|config\w*|zip|image|music|video|audio|csv|right|other|same|last|first|latest|newest|biggest|largest|new|old|missing|that|this|every|any|each)\b|\b(?:in|on|with|about|and|from)\b", re.I)
PAPERS = re.compile(START + r"(?:find|search|get|show|look)\s+(?:me\s+|up\s+|for\s+)*(?:(?:some|a few|recent|new|the latest)\s+)*(?:(?:research|scientific)\s+)?(?:papers|articles|preprints)\s+(?:on|in|from)\s+arxiv\s+(?:about|on)\s+(?P<b>\S.{1,120}?)" + END
                    + r"|" + START + r"(?:find|search|get|show|look)\s+(?:me\s+|up\s+|for\s+)*(?:(?:some|a few|recent|new|the latest)\s+)*(?:(?:research|scientific)\s+)?(?:papers|articles|preprints)\s+(?:about|on)\s+(?P<a>\S.{1,120}?)\s+(?:on|in|from)\s+arxiv" + END, re.I)
_BAD = r"(?:viruses|virus|malware|threats)"
SCAN = re.compile(START + rf"(?:(?:scan|check)\s+(?P<what>(?:(?:my|the|this)\s+)?(?:{_FOLDER}(?:\s+folder)?|(?:whole\s+)?(?:pc|computer|laptop|system|home folder|files)|{_FILE}))\s+for\s+{_BAD}"
                  rf"|scan\s+(?:(?:my|the|this)\s+)?(?:(?P<at2>desktop|documents|downloads|pictures|music|videos)(?:\s+folder)?|pc|computer|laptop|system)"
                  rf"|(?:run|do|start)\s+a\s+(?:quick\s+)?(?:virus|malware|security)\s+(?:scan|check)|(?:scan|check|look)\s+for\s+{_BAD})" + END, re.I)
DRIVERS = re.compile(ASK + r"(?:(?:is|are)\s+(?:(?:everything|all)\s+)?(?:(?:all\s+right|alright|ok(?:ay)?|fine|good|well|working)\s+with\s+)?my\s+(?:drivers|hardware)(?:\s+(?:all\s+right|alright|ok(?:ay)?|fine|good|working|all working))?"
                     r"|(?:check|look at|how are|how is)\s+(?:my|the)\s+(?:drivers|hardware)(?:\s+doing)?|(?:are there|is there|do i have)(?:\s+any)?\s+(?:driver|hardware)\s+(?:problems?|issues?))" + END, re.I)
SEND = re.compile(START + rf"(?:send|share|push|copy|transfer)\s+(?:me\s+)?(?:(?:the|my)\s+)?(?:file\s+)?{_FILE}\s+(?:(?:from|in|on)\s+(?:my\s+|the\s+)?{_FOLDER}(?:\s+folder)?\s+)?(?:to|over to|onto)\s+my\s+(?:phone|mobile)" + END, re.I)
CALENDAR = re.compile(START + r"(?:import|load|add)\s+(?:(?:my|the|a|this)\s+)?(?:calendar|events|schedule)\s+(?:file\s+)?(?:from\s+)?(?:the\s+file\s+)?(?P<file>(?:~|/)?[^\s,;\"']*\.ics)" + END, re.I)
RING = re.compile(START + r"(?:ring|find|locate|beep)\s+my\s+(?:phone|mobile)|" + START + r"(?:make|let)\s+my\s+(?:phone|mobile)\s+ring", re.I)


def _path(file: str, at: str | None) -> str:
    return file if "/" in file else f"~/{at.capitalize()}/{file}" if at else _somewhere(file)


def looks(command: str, now: dt.datetime) -> Read | None:
    def of(agent: str, tool: str, **args) -> Read:
        return Read(((agent, tool, args),), why="read by code")
    if ABOUT_ME.match(command):
        return of("assistant", "recall", query="")
    if (m := RING.match(command)) and re.fullmatch(END, command[m.end():], re.I):
        return of("assistant", "phone", action="ring")
    if m := SEND.match(command):
        return of("assistant", "phone", action="send_file", path=_path(m["file"], m["at"]))
    if m := CALENDAR.match(command):
        return of("assistant", "import_calendar", path=_path(m["file"], None))
    if m := SCAN.match(command):
        at = m["at"] or m["at2"]
        path = f"~/{at.capitalize()}" if at else m["file"] or ("~" if m["what"] and "home" in m["what"].lower() else "")
        return of("system", "security", action="scan", **({"path": path} if path else {}))
    if DRIVERS.match(command):
        return of("system", "hardware", action="status")
    if m := PAPERS.match(command):
        return of("research", "arxiv_search", query=(m["a"] or m["b"]).strip())
    if (m := FIND.match(command)) and not _NO_NAME.search(name := (m["name"] or m["name2"] or m["file"]).strip()) and "/" not in name:
        return of("desktop", "find_files", pattern=name)
    return None
