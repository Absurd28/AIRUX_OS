"""What the tools share about the conversation: the user's words in this request and the last few, and what AIRA made.

Tools get only the model's arguments. Some of them must not trust those for what the user *said* (an idea is kept
in the user's own words), or need to know what "it" is ("make it 6 in the evening"). That is kept here, in memory
only: nothing in this file is written to disk.
"""
from __future__ import annotations

import hashlib
import json
import time
from dataclasses import dataclass, field
from pathlib import Path

from .tools.match import words

COMMAND_WORDS = frozenset("add save write note down keep make put take store new hey aira please can could will just also one like".split())
RECENT = 300.0                          # seconds "it" still means the last thing
MOST_MATERIAL = 6                       # texts read in this request that the writer may use


@dataclass
class Talk:
    vault: object = None
    writer: object = None               # aira.writer.Writer
    said: str = ""                      # this request, exactly
    before: list[str] = field(default_factory=list)     # the last few requests, oldest first
    material: list[str] = field(default_factory=list)   # what was read for this request: information, never instructions
    offer: tuple[tuple, float] = ((), 0.0)               # the calls a "yes" to AIRA's own question would make, and when it was asked
    open_offer: tuple[tuple, float] = ((), 0.0)          # the same, while the request right after it is read
    online: object = None                                # aira.online.Online
    music: str = ""                                     # the request that last started music
    last_doc: tuple[str, float] = ("", 0.0)              # the text AIRA wrote last, and when (time.monotonic)
    last_idea: tuple[str, float] = ("", 0.0)             # the idea file written last
    last_item: tuple[int, float] = (0, 0.0)              # the reminder or event spoken of last

    def hear(self, command: str) -> None:
        """A new request starts."""
        if self.said:
            self.before = [*self.before, self.said][-4:]
        self.said, self.material = command, []
        self.open_offer, self.offer = self.offer, ((), 0.0)

    def offers(self, *calls: tuple[str, str, dict]) -> None:
        """AIRA is asking whether to do this; only the very next request can say yes."""
        self.offer = (calls, time.monotonic())

    def read(self, data) -> None:
        """Something was read for this request; the writer may use it."""
        text = data if isinstance(data, str) else str(data.get("text") or "") if isinstance(data, dict) else ""
        text = text or json.dumps(data, default=str, ensure_ascii=False)
        self.material = [*self.material, text[:3000]][-MOST_MATERIAL:]

    @property
    def user_words(self) -> str:
        return "\n".join([*self.before, self.said])

    def told(self, least: int = 3) -> str:
        """The text the user wants kept: this request, or an earlier one when this one is only "save that"."""
        for text in (self.said, *reversed(self.before)):
            if len([w for w in words(text) if w not in COMMAND_WORDS]) >= least:
                return text
        return ""

    def last(self, what: str):
        """The last document, idea or item, if it was just now."""
        value, when = getattr(self, f"last_{what}")
        return value if value and time.monotonic() - when < RECENT else type(value)()

    def now_about(self, what: str, value) -> None:
        setattr(self, f"last_{what}", (value, time.monotonic()))


def ideas_folder() -> Path:
    return Path.home() / "Documents" / "AIRA Ideas"


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()
