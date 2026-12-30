"""What AIRA keeps about going online: the user's search key, how many free searches are used, and the sources of the last answer.

The way out is ask(): aira/web.py in a process of its own. The key lives in the encrypted vault; it is never logged, shown or put into a
message, and it reaches the helper through its input, not its command line.
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
import time
from typing import Callable

from .claims import content_words
from .llm import LLMError
from .private_words import ONLY_THEIRS, why_not_send
from .researcher import Researcher, Source
from .tools.base import ToolError
from .tools.match import stem
from .tools.match import words as meaning

FREE, WARN = 1000, 900                                    # Tavily's basic searches a month, and when to say so
KEPT = 1800                                               # seconds that "open the second source" still means the last answer
KEY = re.compile(r"tvly-[\w-]{16,100}")
NAMED = {"web": "the web", "wikipedia": "Wikipedia", "arxiv": "arXiv, the library of research papers", "page": "that page"}
_ORDINAL = {w: n for n, ws in enumerate(("first one 1st", "second two 2nd", "third three 3rd", "fourth four 4th"), 1) for w in ws.split()}
# "and for phones?" needs what was said before; a question that stands on its own doesn't get it
_LEANS = re.compile(r"^\W*(?:and|what about|how about|or|then|also)\b|\b(?:it|its|that|this|those|these|they|them|their|he|she|his|her|him|there|one|same)\b", re.I)
# "explain wormholes as you mentioned it here": what AIRA said before is not part of the search
_AS_YOU = re.compile(r"\b(?:just )?(?:like|as)\s+(?:how\s+)?you(?:'ve| have| had)?\s+(?:just\s+)?(?:mentioned|said|explained|told|described|wrote)\b[^,.?!]*[,.?!]?\s*", re.I)
_WHAT_ABOUT = re.compile(r"^\W*(?:(?:and|so|ok|okay|now|aira)\W+)*(?:what|how) about\s+(?:the\s+)?(?P<x>[^,.?!]{2,60}?)\W*$", re.I)


def leans(question: str) -> bool:
    """"And what about its price?" can't be understood alone."""
    return bool(_LEANS.search(question))


def place(said: str) -> str:
    """Where to look, read from the user's words: the model isn't asked, so it can't pick a different place each time."""
    if re.search(r"\bwikip\w+|\bwiki\b", said, re.I):
        return "wikipedia"
    if re.search(r"\barxiv\b|\b(?:research|scientific|academic) (?:papers?|articles?|studies)\b|\bpapers? (?:on|about|for|of|in)\b", said, re.I):
        return "arxiv"
    return "web"


def ask(do: str, timeout: float, **what):
    """One job for the helper process. ToolError, in words to say, if it doesn't work."""
    try:
        r = subprocess.run([sys.executable, "-m", "aira.web"], input=json.dumps({"do": do, **what}) + "\n", capture_output=True, text=True, timeout=timeout)
        got = json.loads(r.stdout)
    except subprocess.TimeoutExpired:
        raise ToolError("the internet took too long to answer") from None
    except (OSError, ValueError):
        raise ToolError("the part of me that looks things up did not start") from None
    if not got.get("ok"):
        raise ToolError(str(got.get("error") or "the internet lookup failed"))
    return got["value"]


class Online:
    def __init__(self, vault, llm, ask_: Callable = ask):
        self.vault, self.ask = vault, ask_
        self.researcher = Researcher(llm, vault.clock) if llm is not None else None
        self.sources: list[Source] = []                   # of the last answer
        self.when = 0.0
        self.asked = ""                                   # the last question looked up: "try Wikipedia then"
        self.report, self.report_when = None, 0.0         # the last report.Report, so that "save it" has something to save
        self._made: dict[tuple, dict] = {}                # searches prepared for this request: the same words however often it is asked

    # ---------------------------------------------------------------- the key
    @property
    def has_key(self) -> bool:
        return bool(self.vault.setting("search_key"))

    def set_key(self, text: str) -> str:
        """What is wrong with it, or "" once it is kept. Empty takes it away."""
        text = text.strip()
        if text and not KEY.fullmatch(text):
            return "That doesn't look like a Tavily key; it starts with tvly-"
        self.vault.set_setting("search_key", text)
        return ""

    @property
    def _month(self) -> str:
        return f"searches {self.vault.clock():%Y-%m}"

    @property
    def used(self) -> int:
        return int(self.vault.setting(self._month, "0"))

    # ---------------------------------------------------------------- what may go out
    def known(self) -> list[str]:
        """What only the memory knows about the user."""
        return [x.text for kind in ("profile", "schedule") for x in self.vault.by_kind(kind)]

    def _without_private(self, words: str, said: str) -> str:
        """If the memory slipped into a search, those words stay here."""
        if why_not_send(words, said, self.known()) != ONLY_THEIRS:
            return words
        private = {stem(w) for k in self.known() for w in meaning(k)} - {stem(w) for w in meaning(said)}
        return " ".join(w for w in words.split() if not {stem(x) for x in meaning(w)} & private)

    def prepare(self, question: str, before: list[str], said: str) -> dict:
        """The search, before anything goes out: the question in full, the words for it, and whether only the last days count."""
        key = ("search", question, said)
        if key not in self._made:
            self._made = {key: self._prepare(question, before, said)}
        return dict(self._made[key])

    def _prepare(self, question: str, before: list[str], said: str) -> dict:
        if content_words(rest := _AS_YOU.sub("", question)):
            question = rest.strip()
        if before and (m := _WHAT_ABOUT.match(question)) and (w := content_words(m["x"])) and w <= content_words(before[-1]):
            question, before = f"What is {m['x']}?" if len(w) < 4 else m["x"], []      # one part of what was asked before, and only that
        leaning = bool(before) and (leans(question) or len(content_words(question)) < 3)
        try:
            full, words, recent = self.researcher.words(question, before if leaning else [])
        except LLMError:
            full, words, recent = question, question, False
        words = self._without_private(words, "\n".join([*(before if leaning else []), said])) or question
        return {"query": full if leaning else question, "words": words, "recent": recent}

    def plan(self, topic: str, idea: str, said: str) -> dict:
        """The searches for a piece of research, all fixed before anything goes out. One that holds something private is left out; if every one
        does, the first stays, so that refuse() can say why."""
        key = ("plan", topic, idea, said)
        if key not in self._made:
            try:
                plan = self.researcher.plan(topic, idea)
            except LLMError:
                plan = [(topic, topic)]
            plan = [(q, self._without_private(w, said)) for q, w in plan]
            kept = [(q, w) for q, w in plan if not self.refuse(w, said)] or plan[:1]
            self._made = {key: {"questions": [q for q, _ in kept], "searches": [w for _, w in kept]}}
        return {k: list(v) for k, v in self._made[key].items()}

    def refuse(self, words: str, said: str) -> str:
        """Why these words can't go out, or ""."""
        if why := why_not_send(words, said, self.known()):
            return f"that search has {why} in it, and those don't leave this machine"
        return "" if re.search(r"\w{2}", words) else "there is nothing to search for"

    # ---------------------------------------------------------------- searching
    def search(self, where: str, words: str, recent: bool, said: str) -> tuple[list[dict], str]:
        """(what was found, where it was looked for). Without a key the web is DuckDuckGo, and Wikipedia when that gives nothing."""
        if why := self.refuse(words, said):
            raise ToolError(why)
        if where in ("wikipedia", "arxiv"):
            return self.ask(where, 45 if where == "arxiv" else 25, query=words), where
        if self.has_key:
            if self.used >= FREE:
                raise ToolError("the free searches for this month are used up")
            found = self.ask("tavily", 20, query=words, key=self.vault.setting("search_key"), recent=recent)
            self.vault.set_setting(self._month, str(self.used + 1))
            return found, "web"
        try:
            return self.ask("duckduckgo", 30, query=words), "web"
        except ToolError:
            return self.ask("wikipedia", 25, query=words), "wikipedia"

    def pages(self, urls: list[str]) -> list[dict]:
        return self.ask("pages", 30, urls=urls) if urls else []

    def keep(self, sources: list[Source]) -> None:
        self.sources, self.when = sources, time.monotonic()

    def fresh_report(self):
        return self.report if self.report and time.monotonic() - self.report_when < KEPT else None

    def keep_report(self, report) -> None:
        self.report, self.report_when = report, time.monotonic()

    def source(self, which: str) -> Source | None:
        """Which source of the last answer is meant: "2", "the last one", a name in its title. None if that isn't clear."""
        fresh = self.sources if time.monotonic() - self.when < KEPT else []
        said = re.findall(r"\w+", which.lower())
        n = next((_ORDINAL.get(w) or int(w) for w in said if w in _ORDINAL or w.isdigit()), len(fresh) if "last" in said else 0)
        if n:
            return fresh[n - 1] if n <= len(fresh) else None
        named = {w for w in said if len(w) > 3} - {"page", "source", "website", "site", "link", "article", "that", "this"}
        about = [s for s in fresh if named & set(re.findall(r"\w{4,}", f"{s.title} {s.site}".lower()))]
        return about[0] if len(about) == 1 else fresh[0] if len(fresh) == 1 and not named else None
