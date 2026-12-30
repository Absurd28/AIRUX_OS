"""What the user says about code, read by code: a task for Claude Code, something to open in a coding app, or a question about a project.

AIRA's model takes no part in this, so nothing she has read can start Claude or word its task. What is missing is asked for.
"""
from __future__ import annotations

import re
import time
from dataclasses import dataclass
from pathlib import Path

from . import projects

RECENT = 30 * 60.0                               # seconds in which "it" can still mean Claude or the same project
# Whisper writes Claude's name in several ways; the wrong ones count only after ask, tell and the like
_NAME = r"(?:claude|cloud|claud|clod|clawed|klaud|clyde)(?:[ -]?code)?"
_LEAD = r"^\W*(?:(?:hey|okay|ok|now|so|and|please|aira|then)\b[\s,]*)*(?:(?:can|could|will|would) you (?:please )?|i want you to |please )?"
_ASK = re.compile(rf"{_LEAD}(?:ask|get|have|let|use|start|run)\s+{_NAME}\b(?:\s+(?:again|please))?[\s,:]*(?:(?:to|and|for)\s+)?(?P<what>.*)$", re.I | re.S)
_TELL = re.compile(rf"{_LEAD}(?:tell|answer|reply to)\s+(?P<who>{_NAME}|it)\b[\s,:]*(?:(?:to|that)\s+)?(?P<what>.*)$", re.I | re.S)
_STOP = re.compile(rf"{_LEAD}(?:stop|cancel|end|quit|kill)\s+(?P<who>{_NAME}|it|that|this)(?:\s+(?:now|please|working|from working))*\W*$", re.I)
_HOW = re.compile(rf"{_LEAD}(?:(?:how(?:'s| is| are)|what(?:'s| is))\s+(?P<who>{_NAME}|it|that|things)\s+(?:going|doing|coming along|getting on|progressing|up to)|(?:is|has)\s+(?P<who2>{_NAME}|it)\s+(?:done|finished|ready|still working|working)"
                  rf"|what (?:did|has) (?P<who3>{_NAME})\s+(?:do|done|change|changed|say|said))(?:\s+(?:yet|now|so far))?\W*$", re.I)
_TASK = re.compile(rf"{_LEAD}(?P<what>(?:fix|debug|refactor|implement)\s+.+)$", re.I | re.S)
_CHANGES = re.compile(rf"{_LEAD}(?:what(?:'s| is| has| have|) (?:i )?(?:changed|new|different)|what did i change|show me (?:the|what) chang\w+|(?:which|what) files (?:have |did i )?change\w*|what are the changes|git status)\b(?P<rest>.*)$", re.I)
_BRANCH = re.compile(rf"{_LEAD}(?:(?:which|what)(?:'s| is)?(?: the| my)?(?: current| git)* branch|what(?:'s| is) the (?:current |git )*branch)\b(?P<rest>.*)$", re.I)
_TESTS = re.compile(rf"{_LEAD}(?:run|start|do)\s+(?:all\s+)?(?:the |my |its )?(?P<of>[\w' -]*?)\s*(?:unit )?tests?\b(?! (?:video|call|print|page|drive|message|mail|tone)\b)(?P<rest>.*)$|{_LEAD}(?:do|are) (?:the |my |its )?tests? (?:still )?pass(?:ing)?\b(?P<rest2>.*)$", re.I)
_COMMIT = re.compile(rf"{_LEAD}(?:make a |git )?commit(?:\s+(?:it|this|that|everything|all|these|my|the|changes|work|in|for|to|please)\b)*(?P<rest>.*)$", re.I | re.S)
_MESSAGE = re.compile(r"(?:with (?:the )?(?:message|text)|message(?: is)?|saying|called|as)[\s:,]+[\"“']?(?P<m>.+?)[\"”']?\s*$", re.I | re.S)
_NEVER_MIND = re.compile(r"^\W*(?:no(?:thing|ne)?|never ?mind|forget it|stop|cancel|leave it)\b", re.I)

# ---- the coding apps
_AX = r"(?:the )?(?:ai?r[ -]?r?[oa][xck]+s?|arrows?|aerox|a\.?i\.? ?rox)[ -]?code|(?:the |my )?(?:code )?editor(?= |\W*$)"
_VS, _AG, _AS = r"(?:vs|v\.? ?s\.?|visual studio)[ -]?code|vscode", r"an(?:ti|a|ta|i)[ -]?gravity", r"android[ -]?studio"
_CO = r"(?:co|go|ko|google)[ -]*(?:pilot|bilot)"          # "GoPilot", "Google Pilot", "GoBilot"
_APP = rf"(?:the )?(?P<app>{_AX}|{_VS}|{_AG}|{_AS})(?: app| editor)?"
_OPEN_IN = re.compile(rf"{_LEAD}(?P<verb>open|show|load|bring up|pull up|launch|start|edit|compare|see|view|let me see)(?: me)?(?: up)?\s+(?P<what>.+?)\s+(?:in|with|using|inside|on|into)\s+{_APP}(?P<rest>\b.*)$", re.I | re.S)
_OPEN_WITH = re.compile(rf"{_LEAD}(?P<verb>open|start|launch|bring up)(?: up)?\s+{_APP}\s+(?:with|in|on|at|for|and (?:open|load|show me))\s+(?P<what>.+?)(?P<rest>)$", re.I | re.S)
_AT_LINE = re.compile(rf"{_LEAD}(?P<verb>open|show|go to|jump to)(?: me)?\s+(?P<what>.+?\bline (?:number )?[\w -]+)\W*$", re.I | re.S)
_LINE = re.compile(r"[\s,]*(?:\b(?:at|on|to|and go to|and jump to|go to)\s+)?\bline (?:number )?(?P<n>\d+|(?:(?:a|and|" + "|".join(["one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven", "twelve", "thirteen", "fourteen", "fifteen", "sixteen", "seventeen",
                   "eighteen", "nineteen", "twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety", "hundred"]) + r")\b[\s-]*)+)", re.I)
_DIFF = re.compile(r"\b(?:chang\w*|diff\w*|compar\w*|last commit|edited)\b", re.I)
_CHAT = re.compile(rf"{_LEAD}(?P<verb>ask|tell|get|have|let|use)\s+(?:(?:github |the )?(?P<co>{_CO})(?: chat)?|(?:the )?(?P<ag>{_AG})(?:(?:'s)? (?:ai|chat|agent))?|(?:the )?(?:ai|chat|agent|assistant)(?: chat)? (?:in|of) {_APP}"
                   rf"|(?:the )?(?P<bare>{_VS}|{_AS})(?P<ai>(?:'s)? (?:ai|chat|agent))?)\b(?:\s+(?:again|please))?[\s,:]*(?:(?:to|and|for)\s+)?(?P<what>.*)$", re.I | re.S)
_ABOUT_THE_APP = re.compile(r"\W*(?:close|quit|exit|minimi[sz]e|maximi[sz]e|update|install|uninstall|restart|shut|start with|front|the front|left|the left|right|the right|not )\b", re.I)
_CHAT_DID = re.compile(rf"{_LEAD}(?:what (?:did|has|have) (?P<who>it|(?:github )?{_CO}|{_AG}|{_VS})\s+(?:do|done|change|changed)|(?:is|has) (?P<who2>it|(?:github )?{_CO}|{_AG})\s+(?:done|finished|ready|still working|working)"
                       rf"|how(?:'s| is) (?P<who3>(?:github )?{_CO}|{_AG})\s+(?:going|doing|coming along|getting on))(?:\s+(?:yet|now|so far))?\W*$", re.I)
_BUILD = re.compile(rf"{_LEAD}(?:re)?(?:build|compile|assemble)\s+(?!me\b|us\b|an?\b)(?P<what>.+)$", re.I | re.S)
_THE_APP = re.compile(r"\W*(?:(?:the|my|this)\s+)?(?:android\s+)?(?:app|apk|project|it)(?:'s)?(?:\s+(?:again|now|please))*\W*", re.I)
_BUILD_HOW = re.compile(rf"{_LEAD}(?:how(?:'s| is) (?:the |my )?(?:app )?build(?:ing)? (?:going|doing|coming along|getting on)|is (?:the |my )?(?:app )?build (?:done|finished|ready|still (?:running|going))|did (?:the |my )?(?:app )?build (?:work|finish|pass|fail|succeed))(?: yet| now)?\W*$", re.I)
_BUILD_STOP = re.compile(rf"{_LEAD}(?:stop|cancel|end)\s+(?:the |my )?(?:app )?(?:build(?:ing)?|tests?|testing)(?: now| please)?\W*$", re.I)
_SMALL = {w: n for n, w in enumerate("zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen".split())} | \
         {w: 10 * n for n, w in enumerate("twenty thirty forty fifty sixty seventy eighty ninety".split(), 2)}


def _count(said: str) -> int:
    """"20" and "one hundred and five"."""
    if said.strip().isdigit():
        return int(said)
    total = 0
    for w in re.findall(r"[a-z]+", said.lower()):
        total = max(total, 1) * 100 if w == "hundred" else total + _SMALL.get(w, 0)
    return total


def _key(app: str) -> str:
    return "antigravity" if re.search("gravity", app, re.I) else "studio" if re.match("android", app, re.I) else "vscode" if re.fullmatch(_VS, app, re.I) else "airox"


@dataclass
class Open:
    """A request with something missing, so that the next words can fill it."""
    step: dict
    missing: str                                 # "project", "words", "message", "file"
    when: float


class Coding:
    def __init__(self, claude, editors=None, builder=None):
        self.claude, self.editors, self.builder = claude, editors, builder
        self.editor = "airox"                            # the one something was opened in last
        self.last: tuple[str, float] = ("", 0.0)         # the project spoken of last
        self.open: Open | None = None

    def _claude_lately(self) -> bool:
        r = self.claude.run
        return r is not None and (r.state == "working" or time.monotonic() - r.ended < RECENT)

    def _latest(self) -> str:
        """What "it" means: the one of Claude, an AI chat and a build that was started last, not too long ago."""
        r, c, b, now = self.claude.run, self.editors and self.editors.last, self.builder, time.monotonic()
        each = [(r.since, "claude")] if r and self._claude_lately() else []
        each += [(c.since, "chat")] if c and now - c.since < RECENT else []
        each += [(b.since, "build")] if b and b.name and (b.working or now - b.since < RECENT) else []
        return max(each)[1] if each else ""

    def _android(self, text: str) -> str:
        """The project that is named, or the last one, or the only one, if it is an Android app."""
        name = self._project(text)
        apps = [p.name for p in projects.every() if projects.android_root(p)]
        return name if name in apps else apps[0] if len(apps) == 1 and not projects.named(text) else ""

    def _project(self, text: str) -> str:
        """One name if the words name one; the last one if they name none. "" if it has to be asked."""
        hits = projects.named(text)
        if hits:
            return hits[0].name if len(hits) == 1 else ""
        if re.search(r"\b(?:in|of|for|on|inside)\s+(?:the |my )?(?!it\b|this\b|that\b|there\b|project\b)\w", text, re.I):
            return ""                            # a name that is none of the projects: never the last one instead
        name, when = self.last
        return name if name and time.monotonic() - when < RECENT else ""

    def read(self, said: str) -> dict | None:
        """{"tool", "args"} for this sentence, or None if it is not about code."""
        was, self.open = self.open, None
        if re.search(r"(?:^|\s)[\"']?(?:~|\.{0,2})/\w", said):      # a path: the tools that take one are for that
            return None
        step = self._read(said)
        if step is None and was and time.monotonic() - was.when < 120 and not _NEVER_MIND.match(said):
            step = self._fill(was, said)
        if step is None:
            return None
        a = step["args"]
        name = a.get("project") or a.get("name") or ""
        if name:
            self.last = (name, time.monotonic())
        missing = "project" if ("project" in a or "name" in a) and not name else "words" if a.get("action") in ("start", "go_on") and not a.get("words") else \
            "message" if a.get("action") == "commit" and not a.get("message") else "words" if a.get("action") == "ask" and not a.get("words") else "file" if a.get("ask_file") or a.get("action") == "compare" and not a.get("file") else ""
        a.pop("ask_file", None)
        if missing:
            self.open = Open(step, missing, time.monotonic())
        return step

    def _fill(self, was: Open, said: str) -> dict | None:
        a = dict(was.step["args"])
        if was.missing == "project":
            hits = projects.named(said)
            if len(hits) != 1:
                return None
            a["project" if "project" in a else "name"] = hits[0].name
        elif was.missing == "file":
            hits = projects.find_file(said, [p for p in projects.every() if p.name == a["project"]], whole=True)
            if len(hits) != 1:
                return None
            a["file"] = hits[0][1]
        else:
            m = _MESSAGE.match(said.strip()) if was.missing == "message" else None
            a[was.missing] = m["m"] if m else said.strip()
        return {"tool": was.step["tool"], "args": a}

    def _read(self, said: str) -> dict | None:
        if step := self._editor(said) or self._building(said):
            return step
        working = self.claude.working
        if m := _STOP.match(said):
            if re.fullmatch(r"it|that|this", m["who"], re.I) and self.builder and self.builder.working:
                return {"tool": "project", "args": {"action": "build_stop", "name": self.builder.name}}
            if working or not re.fullmatch(r"it|that|this", m["who"], re.I) and self.claude.run:
                return {"tool": "claude_code", "args": {"action": "stop"}}
            return None
        if m := _HOW.match(said):
            who = m["who"] or m["who2"] or m["who3"]
            named = not re.fullmatch(r"it|that|things", who, re.I)
            if not named and self._latest() == "build":
                return {"tool": "project", "args": {"action": "build_status", "name": self.builder.name}}
            if self._claude_lately() or named and re.match("claude", who, re.I):
                return {"tool": "claude_code", "args": {"action": "status"}}
            return None
        if (m := _TELL.match(said)) and (m["who"].lower() != "it" or self._claude_lately()):
            what = m["what"].strip()
            other = projects.named(what)
            if self.claude.run and (not other or other[0].name == self.claude.run.folder.name):
                return {"tool": "claude_code", "args": {"action": "go_on", "words": what}}
            return {"tool": "claude_code", "args": {"action": "start", "project": self._project(what), "words": what}}
        if m := _ASK.match(said):
            what = m["what"].strip()
            if re.match(r"\W*(?:in|on|for)\s+\w+\W*$", what) and projects.named(what):      # "use Claude in LampShop"
                return {"tool": "claude_code", "args": {"action": "start", "project": self._project(what), "words": ""}}
            return {"tool": "claude_code", "args": {"action": "start", "project": self._project(what), "words": what}}
        if (m := _TASK.match(said)) and len(projects.named(m["what"])) == 1:                # "fix the login bug in LampShop": a known project, so it is work for Claude
            return {"tool": "claude_code", "args": {"action": "start", "project": self._project(m["what"]), "words": m["what"].strip()}}
        for pattern, action in ((_CHANGES, "changes"), (_BRANCH, "branch"), (_TESTS, "test"), (_COMMIT, "commit")):
            if not (m := pattern.match(said)):
                continue
            g = m.groupdict()
            rest = " ".join(x for x in (g.get("of"), g.get("rest"), g.get("rest2")) if x)
            if action == "commit":
                msg = _MESSAGE.search(rest)
                name = self._project(rest[:msg.start()] if msg else rest)
                if not msg and re.search(r"\w", rest) and not name and not projects.named(rest):
                    return None                  # "commit to your goals"
                return {"tool": "project", "args": {"action": action, "name": name, "message": msg["m"].strip() if msg else ""}}
            name = self._project(rest)
            if action == "test" and re.search(r"\b(?:app(?:'?s)?|android|apk)\b", rest, re.I) and any(projects.android_root(p) for p in projects.every()):
                return {"tool": "project", "args": {"action": "test_app", "name": self._android(rest)}}
            if not name and action == "test" and re.search(r"speed|internet|mic|sound|blood|speaker|hearing|network", rest, re.I):
                return None
            if not name and action == "changes" and not re.search(r"\b(?:code|project|git|repo\w*|commit)\b", said, re.I):
                return None                      # "what's new?"
            return {"tool": "project", "args": {"action": action, "name": name}}
        return None

    # ------------------------------------------------------------ AIROX Code, VS Code, Antigravity, Android Studio
    def _editor(self, said: str) -> dict | None:
        if self.editors is None:
            return None
        if m := _CHAT_DID.match(said):
            who = m["who"] or m["who2"] or m["who3"]
            it = who.lower() == "it"
            if self.editors.last and (self._latest() == "chat" if it else True):
                return {"tool": "editor", "args": {"action": "changed"}}
            return {"tool": "claude_code", "args": {"action": "status"}} if it and self._latest() == "claude" else None
        if m := _CHAT.match(said):
            what, bare = m["what"].strip(), m["bare"] and not m["ai"]
            app = "vscode" if m["co"] else _key(m["ag"] or m["app"] or m["bare"])
            if again := re.match(r"(?:open|show|load|compare)\b", what, re.I):
                named = {"airox": "AIROX Code", "vscode": "VS Code", "antigravity": "Antigravity", "studio": "Android Studio"}[app]
                if not m["co"] and (opened := self._open(what if re.search(rf"\b(?:{_VS}|{_AG}|{_AS})\b", what, re.I) else f"{what} in {named}")):
                    return opened
            if _ABOUT_THE_APP.match(what) or bare and (not what or again or m["verb"].lower() in ("let", "use")) or not what and m["verb"].lower() in ("get", "have", "let"):
                return None                      # "close it", "let VS Code start with Windows"
            words = "" if re.fullmatch(r"(?:in|on|for)\s+[\w ]+\W*", what) and projects.named(what) else what
            return {"tool": "editor", "args": {"action": "ask", "app": app, "project": self._project(what), "words": words}}
        return self._open(said)

    def _open(self, said: str) -> dict | None:
        m = _OPEN_IN.match(said) or _OPEN_WITH.match(said)
        if m:
            app, what = _key(m["app"]), f"{m['what']} {m['rest']}".strip()
        elif (m := _AT_LINE.match(said)) and projects.find_file(m["what"], projects.every()):
            app, what = self.editor, m["what"]
        else:
            return None
        self.editor = app
        n = _LINE.search(what)
        line, bare = _count(n["n"]) if n else 0, (_LINE.sub("", what) if n else what).strip(" .,!?")
        compare = bool(_DIFF.search(f"{m['verb']} {bare}"))
        named, name = projects.named(bare), self._project(bare)
        mine = [p for p in projects.every() if p.name == name]
        short = re.sub(r"^(?:(?:the|my|file|code|class|a|page)\s+)+|\s+(?:file|class|page|in .*|from .*|of .*)$", "", bare, flags=re.I)
        hits = projects.find_file(bare, mine) or projects.find_file(short, mine, whole=True) if mine else []
        if not hits and not named:
            hits = projects.find_file(bare, projects.every())
        folders = {str(p) for p, _ in hits}
        a = {"action": "compare" if compare else "open", "app": app, "project": name, "file": "", "line": line}
        if hits:
            a["project"] = hits[0][0].name if len(folders) == 1 else ""
            a["file"] = hits[0][1] if len(hits) == 1 else Path(hits[0][1]).name
            a["ask_file"] = len(folders) == 1 and len(hits) > 1
        elif said_file := re.search(r"[\w-]+\.\w{1,6}\b", projects.spoken_file(bare)):
            a["file"] = said_file[0]
        elif app == "studio" and not named:
            a["project"] = self._android(bare)
        elif not named and not compare and not re.search(r"\b(?:project|code|it|that|this|repo\w*|folder)\b", bare, re.I):
            a["project"], a["file"] = "", ""     # a name that is none of the projects: asked, never the last one instead
        return {"tool": "editor", "args": a}

    def _building(self, said: str) -> dict | None:
        b = self.builder
        if b is None:
            return None
        if _BUILD_HOW.match(said):
            return {"tool": "project", "args": {"action": "build_status", "name": b.name or "-"}}
        if _BUILD_STOP.match(said) and b.working:
            return {"tool": "project", "args": {"action": "build_stop", "name": b.name}}
        if m := _BUILD.match(said):
            what = m["what"].strip()
            if _THE_APP.fullmatch(what):
                if re.match(r"\W*it\b", what, re.I) and not self._project(""):
                    return None
                return {"tool": "project", "args": {"action": "build", "name": self._android("") or (self._project("") if re.search(r"\b(?:project|it)\b", what, re.I) else "")}}
            if (hits := projects.named(what)) and len(re.findall(r"\w+", what)) < 9:
                return {"tool": "project", "args": {"action": "build", "name": hits[0].name if len(hits) == 1 else ""}}
        return None
