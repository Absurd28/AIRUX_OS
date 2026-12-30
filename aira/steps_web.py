"""Requests to look something up, read from the user's words: search the web, research a topic, sum up a page or a document, and what
people say after such an answer ("open the second source", "save it as a PDF", "try Wikipedia then").

Part of aira.steps; the same rule holds: a reader speaks only when the whole command is clear.
"""
from __future__ import annotations

import datetime as dt
import re
import time
from pathlib import Path

from .steps import END, START, Read

_ADDRESS = re.compile(r"(?:https?://[^\s\"'<>]+|(?<![\w@./~-])(?:[a-z0-9-]+\.)+(?:com|org|net|in|io|dev|edu|gov|ai|co|uk|info|app|me|tv)(?![\w@-])(?:/[^\s\"'<>]*)?)", re.I)
_THE_WEB = r"(?:the\s+)?(?:web|internet|net|online|google|wikipedia)"
SEARCH = re.compile(START + rf"(?:(?:do an? )?(?:search|look|check|see|find out)\s+(?:on\s+|in\s+|through\s+)?{_THE_WEB}\s*(?:for|about|on|if|whether|what|who|which|when|how)?\s+(?P<a>.+)"
                    r"|google\s+(?!chrome|drive|docs?|maps|photos|sheets|play|meet|calendar)(?P<b>.+)"
                    r"|(?:look up|look for|search for|search|find|find out|check)\s+(?P<c>.+?)\s+(?:on|in|from|over)\s+(?:the\s+)?(?:web|internet|net|google|wikipedia)"
                    r"|(?:look up|look for|search for|search|find|find out|check)\s+(?P<d>.+?)\s+online"
                    r"|what (?:does|do)\s+(?:the\s+)?(?:wikipedia|internet|web|google)\s+say(?:s)?\s+about\s+(?P<e>.+))$", re.I | re.S)
# "research solar chargers for me": several searches and a report. "Research papers on..." is a search in arXiv
RESEARCH = re.compile(START + r"(?:(?:do|make)\s+(?:me\s+)?(?:some |a little |a bit of |a |more |deep |detailed |proper )*(?:online |internet |web )?research\s+(?:on|about|into|for)\s+(?P<a>.+)"
                      r"|(?:deeply |properly )?research\s+(?:about\s+|on\s+|into\s+)?(?!papers?\b|articles?\b|stud(?:y|ies)\b|assistant\b|for me\W*$)(?P<b>.+)"
                      r"|(?:write|make|give|prepare|create)\s+(?:me\s+)?a\s+(?:short |detailed |full |research |small )*report\s+(?:on|about)\s+(?P<c>.+?)\s+(?:from|using|with|off)\s+(?:the\s+)?(?:internet|web|net|online).*)$", re.I | re.S)
_AFTER = re.compile(r"[\s,.;]*\b(?:and|then)\b(?:\s+then)?\s+(?:save|write|put|make|give|tell|add|note|keep|create|show|send)\b.*$", re.I | re.S)
_TAIL = re.compile(r"(?:\s+(?:for me|please|online|(?:on|from|in|through|using) (?:the )?(?:internet|web|net|google|wikipedia|arxiv)|now))+\W*$", re.I)
# a second order that has nothing to do with the search: the router splits those
_MORE = re.compile(r"\b(?:and|then)\s+(?:then\s+|also\s+)?(?:remind|open|close|set|delete|remove|play|install|run|start|stop|restart|commit|email|call|turn|move|copy|rename|schedule|download)\b", re.I)
_IN_BROWSER = re.compile(r"\b(?:browser|neox|chrom\w+|firefox)\b", re.I)
_KINDS = (("pdf", r"\bpdf\b"), ("docx", r"\bword\b|\bdocx\b"), ("txt", r"\btext (?:file|document)\b|\btxt\b"))
_AS_FILE = re.compile(r"\b(?:file|pdf|word|docx|document|txt|report|desktop|documents|downloads)\b", re.I)
_CALLED = re.compile(r"\b(?:called|named|name it|call it)\s+[\"“']?(?P<n>\w[\w ()-]{0,50}?)(?:\.(?:pdf|docx|txt|md))?[\"”']?(?:\s+(?:on|in|to)\b.*|\W*)$", re.I)
_IT = r"(?:it|this|that|them|these|(?:the|your) (?:report|research|findings|summary|answer|results?)|what you found)"
SAVE = re.compile(START + rf"(?:yes\W+)?(?:save|keep|store|put|write|make|export)\s+(?:me\s+)?{_IT}\b(?P<rest>.*)$", re.I | re.S)
_TO_IDEA = re.compile(r"\b(?:to|in|into|under|with)\s+(?:the|my|that)\s+(?P<name>[\w' -]{2,40}?)\s*\b(?:idea|project)s?\b", re.I)
ADD = re.compile(START + rf"(?:add|put|save|write|note)\s+{_IT}\s+(?:to|in|into|under|with)\s+(?:the|my|that)\s+[\w' -]{{2,40}}?\s*\b(?:idea|project)s?" + END, re.I)
_IDEA_NAMED = re.compile(r"^(?:my|the|that|this)\s+(?P<name>(?:[\w'-]+\s+){0,5}?)(?:ideas?|project)\b(?:\s+(?:about|of|for|called|named)\s+(?P<more>.+))?", re.I)
SUM_UP = re.compile(START + r"(?:(?:summari[sz]e|sum up|go through)|(?:give|tell|show|make)\s+(?:me\s+)?(?:a\s+|the\s+)?(?:short\s+|quick\s+|brief\s+)?(?:summary|main points|key points|gist)\s+(?:of|in|from))\s+(?P<what>.+)$", re.I | re.S)
_PART = re.compile(r"\b(?:pages?|paragraphs?|lines?)\s+(?P<a>\d+)(?:\s*(?:to|till|until|through|and|-|–)\s*(?:page\s+)?(?P<b>\d+))?(?:\s+(?:of|in|from)\s+)?", re.I)
_FILE = re.compile(r"(?P<path>(?:~/|/)?\w[\w./~ ()-]*?\.(?:pdf|docx))\b", re.I)
_PAGE = r"(?:source|link|page|website|site|article|result)"
_NTH = r"(?:first|second|third|fourth|last|1st|2nd|3rd|4th|one|two|three|four|[1-4])"
SOURCE = re.compile(START + rf"(?P<do>open|show|read|summari[sz]e|sum up)(?: me)?(?: up)?\s+(?:the\s+|that\s+)?(?:(?P<n>{_NTH})\s+{_PAGE}|{_PAGE}\s+(?:number\s+)?(?P<m>{_NTH})|(?P<it>source|website|web page|article))(?:\s+in (?:my|the) browser)?" + END, re.I)
ELSEWHERE = re.compile(START + r"(?:why (?:not|don'?t you) |why )?(?:try(?:ing)?|search(?:ing)?|look(?:ing)?|check(?:ing)?|use|using|ask(?:ing)?)(?:\s+(?:for\s+)?(?:it|that|this))?(?:\s+up)?(?:\s+(?:in|on|with|from))?\s+"
                       r"(?:the\s+)?(?P<where>wikipedia|arxiv|web|internet)(?:\s+(?:then|instead|for (?:it|that|this|me)))*" + END, re.I)
YES = re.compile(r"^\W*(?:yes|yeah|yep|yup|sure|ok(?:ay)?|please do|do it|go ahead|of course)\b(?!.*\b(?:no|not|don'?t|but)\b).{0,40}$", re.I)
_ANOTHER = re.compile(START + r"(?:(?:i (?:don'?t|do not) (?:like|want) (?:this|it|that)(?: one| song)?|not (?:this|that)(?: one)?)\W+(?:so |and |please )*)?(?:(?:play|put on|find|give me|try)\s+(?:me\s+)?)?"
                      r"(?:something else|(?:a |an )?(?:different|another|other)\s+(?:one|song|track))(?: please| now)*" + END, re.I)
OFFER_FOR = 300.0


def web_question(said: str) -> str:
    """The question without "search the web for"; "" if it isn't such an order."""
    m = SEARCH.match(_AFTER.sub("", said))
    return _TAIL.sub("", _AFTER.sub("", next((x for x in m.groupdict().values() if x), ""))).strip() if m else ""


def topic(said: str) -> str:
    """What to research, if a piece of research is asked for and not one fact."""
    m = RESEARCH.match(said)
    if not m:
        return ""
    t = _TAIL.sub("", _AFTER.sub("", next(x for x in m.groupdict().values() if x))).strip(" .?!")
    return t if re.search(r"\w{2}", t) and not re.fullmatch(r"(?:it|this|that|them|something)", t, re.I) else ""


def idea_named(about: str) -> str | None:
    """"my drone idea" -> "drone"; "" for "my idea" without a name; None if it is no idea of theirs."""
    m = _IDEA_NAMED.match(about)
    return " ".join((m["more"] or m["name"] or "").split()) if m else None


def _saving(words: str) -> tuple[str, str, dict]:
    """The call that keeps the last report, from the words that ask for it."""
    if m := _TO_IDEA.search(words):
        return "research", "save_report", {"idea": m["name"].strip()}
    place = re.search(r"\b(?:on|to|in|into)\s+(?:my\s+|the\s+)?(desktop|downloads|documents)\b", words, re.I)
    named = _CALLED.search(words)
    args = {"to": next((k for k, r in _KINDS if re.search(r, words, re.I)), "pdf")}
    if place:
        args["folder"] = place[1].lower()
    return "research", "save_report", args | ({"name": named["n"].strip()} if named else {})


def _then_save(command: str) -> tuple:
    """"... and save it as a PDF", said in the same breath."""
    rest = _AFTER.search(command)
    wanted = rest and (_TO_IDEA.search(rest[0]) or re.search(r"\b(?:save|keep|write|put|make|create)\b", rest[0], re.I) and _AS_FILE.search(rest[0]))
    return (_saving(rest[0]),) if wanted else ()


def _somewhere(name: str) -> str:
    from .steps import _somewhere
    name = name.strip()
    return name if "/" in name else _somewhere(name)


def looks(command: str, now: dt.datetime) -> Read | None:
    if _MORE.search(command):
        return None
    if t := topic(command):
        return Read((("research", "research_report", {"topic": t}), *_then_save(command)), why="a piece of research was asked for")
    if not _IN_BROWSER.search(command) and (q := web_question(command)):
        return Read((("research", "look_up", {"query": q}), *_then_save(command)), why="a web search was asked for")
    m = SUM_UP.match(_AFTER.sub("", command))
    if not m:
        return None
    what = _TAIL.sub("", m["what"]).strip(" .?!")
    if (a := _ADDRESS.search(what)) and not re.search(r"\.(?:pdf|docx|md|txt)$", what, re.I):
        return Read((("research", "read_page", {"page": a.group().rstrip(".,;:!?")}), *_then_save(command)), why="a page to sum up was named")
    part = _PART.search(what)
    if f := _FILE.search(_PART.sub("", what)):
        args = {"path": _somewhere(re.sub(r"^(?:the|my)\s+(?:file\s+)?", "", f["path"], flags=re.I))}
        if part:
            first, last = int(part["a"]), int(part["b"] or part["a"])
            args |= {"first": max(1, min(first, last)), "last": max(1, first, last)}
        about = re.search(r"\b(?:about|focus(?:ed|ing)? on|regarding)\s+(.{3,80})$", what[what.find(f["path"]) + len(f["path"]):] if f["path"] in what else "", re.I)
        return Read((("research", "main_points", args | ({"about": about[1]} if about else {})), *_then_save(command)), why="a document to sum up was named")
    return None


def after_that(command: str, now: dt.datetime, talk) -> Read | None:
    """What only makes sense after AIRA's last answer."""
    offer, when = talk.open_offer
    if offer and time.monotonic() - when < OFFER_FOR and YES.match(command):
        return Read(offer, why="the user said yes to AIRA's offer")
    if talk.music == (talk.before[-1:] or [""])[0] != "" and _ANOTHER.match(command):
        return Read((("system", "controls", {"action": "next"}),), why="another song than the last one")
    web = getattr(talk, "online", None)
    if web is None:
        return None
    if web.asked and (m := ELSEWHERE.match(command)):
        where = {"wikipedia": "wikipedia", "arxiv": "arxiv"}.get(m["where"].lower(), "web")
        return Read((("research", "look_up", {"query": web.asked, "where": where}),), why="the same question, somewhere else")
    if web.sources and (m := SOURCE.match(command)):
        s = web.source(m["n"] or m["m"] or "")
        if s is None:
            n = len(web.sources)
            return Read(reply=f"Which one do you mean? My last answer had {n} source{'s' * (n != 1)}.", kind="ask", why="which source is unclear")
        if m["do"].lower() in ("open", "show"):
            return Read((("desktop", "browser", {"action": "open", "url": s.url}),), why="a source of the last answer")
        return Read((("research", "read_page", {"page": s.url}),), why="a source of the last answer")
    # "it" is the report, unless something else was written since
    if web.fresh_report() and talk.last_doc[1] <= web.report_when and (ADD.match(command) or (m := SAVE.match(command)) and _AS_FILE.search(m["rest"] + " " + command)):
        return Read((_saving(command),), why="the last report is to be kept")
    return None
