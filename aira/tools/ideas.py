"""The notebook of the user's ideas (one text file each, in ~/Documents/AIRA Ideas), names spelled out letter by
letter, and the diary ("what did we do yesterday?").

An idea is kept in the user's own words first. The tidy version below it is dropped when it holds a name or number
the user never said.
"""
from __future__ import annotations

import base64
import datetime as dt
import json
import os
import re
from pathlib import Path

from .. import changes, documents, names
from ..llm import LLMError
from ..memory.private import why_private
from ..talk import COMMAND_WORDS, Talk, digest, ideas_folder
from .base import Registry, Risk, S, Tool, ToolError, truncate
from .document import QUESTIONS, safe_name
from .match import alike, stem, words
from .places import short, why_not_change

A = "assistant"
ADD_TO = re.compile(r"^.*?\b(?:add|put|write|note)\b.*?\b(?:to|in|into|under|on)\b.*?\bideas?\b(?: (?:file|note))?[\s:,.-]*(?:that\b|:)?\s*", re.I | re.S)
SAVE = re.compile(r"^\W*(?:(?:hey|please|aira|ok|okay|can you|could you)\W+)*(?:save|note|write down|keep|remember|i have|i've got|here'?s|new)\b[^:]{0,40}?\b(?:ideas?|project)\b"
                  r"(?:\s+(?:for|of|about|to)\b(?=[^:]*$)|\s*[:,-]|\s+that\b)?\s*", re.I)
# "a software for the phone named ShoeCheck": what the user calls it
USERS_NAME = re.compile(r"\b(?:[Nn]amed|[Cc]alled|[Nn]ame is|[Cc]all it)\s+(?:as\s+)?([A-Z][\w-]*(?:\s+[A-Z0-9][\w-]*){0,3})")
# words around an idea's name that are not part of it: "the FitCheck details", "all my projects"
GENERIC = frozenset("all app apps build building built detail details earlier else everything file files folder info information kept know known list "
                    "location made memory more name named notebook notes other others project projects save saved stored summary told whole work "
                    "working write written wrote".split())
RESEARCH, RESEARCH_END = "Research by AIRA,", "(End of the research.)"
_FOUND = re.compile(rf"\s*^{re.escape(RESEARCH)}.*?^{re.escape(RESEARCH_END)}\s*$", re.M | re.S)
DAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")


def idea_files() -> list[Path]:
    """Newest first."""
    d = ideas_folder()
    return sorted((p for p in d.glob("*.txt") if p.is_file()), key=lambda p: -p.stat().st_mtime) if d.is_dir() else []


def own_part(text: str) -> str:
    """An idea's note without what websites said: only the user's part may name an idea, or word a search."""
    return _FOUND.sub("", text)


def find_idea_files(about: str) -> list[Path]:
    """Ideas with every word in the title, else those with every word anywhere in them, else those whose title sounds like it."""
    said = [w for w in words(about) if w not in GENERIC] or words(about)
    want, every = {stem(w) for w in said}, idea_files()
    if not want:
        return []
    in_title = [p for p in every if want <= {stem(w) for w in re.findall(r"\w+", p.stem.lower())}]
    if hits := in_title or [p for p in every if want <= {stem(w) for w in re.findall(r"\w+", own_part(p.read_text("utf-8", "replace")).lower())}]:
        return hits
    heard = {x for x in [*said, *(a + b for a, b in zip(said, said[1:]))] if len(x) > 3}
    return [p for p in every if any(alike(x, t) >= 0.8 for x in heard for t in words(p.stem) if t not in GENERIC and len(t) > 3)]


def which_day(day: str, today: dt.date) -> dt.date | None:
    """today, yesterday, monday, 3 days ago, 2026-12-20. Always in the past; None if it is none of these."""
    d = re.sub(r"\b(on|last|this|night|evening|morning|afternoon|the)\b|[^\w\s-]", " ", day.lower()).strip()
    if d in ("", "today"):
        return today
    if d == "yesterday":
        return today - dt.timedelta(days=1)
    if m := re.fullmatch(r"(\d{1,3})\s+days?\s+ago", d):
        return today - dt.timedelta(days=int(m.group(1)))
    if d in DAYS:
        return today - dt.timedelta(days=(today.weekday() - DAYS.index(d)) % 7 or 7)
    try:
        return dt.date.fromisoformat(d)
    except ValueError:
        return None


def register(reg: Registry, talk: Talk) -> None:
    v = talk.vault

    def stamp() -> str:
        now = v.clock()
        return f"{now.day} {now:%B %Y, %H:%M}"

    # ---------------- saving
    def told() -> str:
        """The idea itself: this request, or the one before when this one is only "save that idea"."""
        own = SAVE.sub("", talk.said, count=1).strip()
        if len([w for w in words(own) if w not in COMMAND_WORDS]) >= 2:
            return own
        return next((t for t in reversed(talk.before) if len(words(t)) >= 3), "")

    def save_entities(a: dict) -> list:
        said = told()
        if not said:
            return [("question", "I'd love to hear it. What is the idea?", False)]
        if why := why_private(said):
            return [("blocked", f"I never write down {why}", False)]
        return []

    def save(title: str) -> dict:
        said, note = told(), ""
        if not said:
            raise ToolError("I need to hear the idea first")
        title = title.strip() or " ".join(said.split()[:6])
        name = " ".join(re.split(r"\s*[(:]|\s+-\s", title.strip(" ("))[0].split()[:6]) or title
        parts = ["", f"Saved {stamp()}", "", "In your words:", said.strip()]
        try:
            if talk.writer is None:
                raise LLMError("no writer")
            got = talk.writer.idea(said)
            if 0 < len(got["title"].split()) <= 6 and not talk.writer.invented(got["title"], said):
                theirs = [m.lower() for m in USERS_NAME.findall(said)]
                if not any(n in name.lower() and n not in got["title"].lower() for n in theirs):
                    name = got["title"]
            if talk.writer.invented(got["tidy"], said) or not got["tidy"].strip():
                note = "I kept your exact words only, because my tidy version added things you didn't say."
            else:
                parts += ["", "Tidied up by AIRA:", got["tidy"].strip()]
            parts += ["", QUESTIONS] + [f"- {q.strip()}" for q in got["questions"]]
        except LLMError:
            note = "I kept your exact words, but couldn't tidy them up this time."
        d, name = ideas_folder(), safe_name(name)
        p = next(p for p in (d / f"{name}{x}.txt" for x in ("", *(f" {n}" for n in range(2, 100)))) if not p.exists())
        parts[0] = p.stem
        data = documents.text_file("\n".join(parts), ".md")
        try:
            d.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise ToolError(f"I can't make the folder {short(d)} ({exc.strerror})") from None
        changes.create(p, data)
        v.keep_undo("create", p, after=digest(data))
        for n in names.new_names(said):                 # a name that was spelled out is one to listen for
            names.learn(v, n)
        talk.now_about("idea", str(p))
        return {"idea": p.stem, "file": short(p), "words": said.strip(), "to_think_about": next((q[2:] for q in parts if q.startswith("- ")), ""),
                "note": note, "sha": digest(data)}

    # ---------------- adding to one
    def chosen(about: str) -> list[Path]:
        """The idea the model named; if there is none, the one the user named, else the one just written down."""
        m = re.search(r"\b(?:to|in|into|under|on) (?:the|my|that) ((?:\w+ ){1,4})idea", talk.said, re.I)
        hits = find_idea_files(about) or (find_idea_files(m.group(1)) if m else [])
        named = m or any(w in talk.said.lower() for w in words(" ".join([about, *(p.stem for p in hits)])) if w not in GENERIC)
        last = Path(talk.last("idea") or "/")
        return hits if named or not last.is_file() else [last]

    def addition() -> str:
        """What to add: the user's words without "add this to the drone idea"."""
        rest = ADD_TO.sub("", talk.said, count=1).strip()
        if rest != talk.said.strip() and len(words(rest)) >= 2:
            return rest
        m = re.match(r"^\W*(?:hey |aira |please |can you )*(?:add|put|write|note)\s+(.*?)\s+(?:to|in|into|under|on)\s+(?:the|my|that)\b.*\bidea", talk.said, re.I | re.S)
        if m and [w for w in words(m.group(1)) if w not in COMMAND_WORDS] and not re.fullmatch(r"(?:this|that|it)", m.group(1), re.I):
            return m.group(1)
        return next((t for t in reversed(talk.before) if len(words(t)) >= 3), "")

    def add_entities(a: dict) -> list:
        hits = chosen(a.get("about", ""))
        if len(hits) > 1:
            return [("which", ", ".join(p.stem for p in hits[:4]), False)]
        if not hits:
            have = ", ".join(p.stem for p in idea_files()[:4])
            return [("question", f"I couldn't find that idea in your notebook. You have {have}. Which one do you mean?" if have else
                     "There are no ideas in your notebook yet. Shall I save this as a new one?", False)]
        if not addition():
            return [("question", f"What should I add to {hits[0].stem}?", False)]
        why = why_private(addition()) or why_not_change(hits[0])
        return [("blocked", f"I never write down {why}", False)] if why else []

    def add(about: str) -> dict:
        hits, extra = chosen(about), addition()
        if len(hits) != 1 or not extra:
            raise ToolError("I'm not sure which idea that belongs to")
        p, old = hits[0], hits[0].read_bytes()
        new = old.rstrip() + f"\n\nAdded {stamp()}:\n{extra}\n".encode("utf-8")
        changes.change(v, p, old, new)
        talk.now_about("idea", str(p))
        return {"idea": p.stem, "added": extra, "file": short(p), "sha": digest(new)}

    def find(about: str) -> dict:
        every, kept = idea_files(), {"kept_in": short(ideas_folder())}
        if all(w in GENERIC for w in words(about)):
            return {"idea_count": len(every), "ideas_newest_first": [p.stem for p in every[:30]], **kept}
        hits = find_idea_files(about)
        return {"about": about, "matching_ideas": len(hits), **kept, "ideas": [
            {"title": p.stem, "text": truncate(p.read_text("utf-8", "replace"), 1500 if len(hits) < 3 else 600)} for p in hits[:4]]}

    # ---------------- the tool
    def ideas(action: str, about: str = "") -> dict:
        return {"save": save, "add": add, "find": find}[action](about)

    def readback(a: dict, r) -> tuple[bool, str]:
        p = ideas_folder() / f"{r['idea']}.txt"
        data = p.read_bytes() if p.is_file() else b""
        ok = digest(data) == r.pop("sha")
        if a["action"] == "save":
            ok = ok and " ".join(r["words"].split()) in " ".join(data.decode("utf-8").split())
            return ok, f'your idea is saved as "{r["idea"]}", in your own words' if ok else "the idea file is not right"
        return ok, f'it is added to "{r["idea"]}"' if ok else "the idea file is not right"

    def settle(a: dict) -> dict:
        if a["action"] == "add" and len(hits := chosen(a.get("about", ""))) == 1:
            return {**a, "about": hits[0].stem}
        return a

    def describe(a: dict) -> tuple[str, str]:
        if a["action"] == "save":
            return f"save your idea:\n{truncate(told(), 500)}", "save your idea in your notebook"
        hits, extra = chosen(a.get("about", "")), addition()
        name = hits[0].stem if hits else a.get("about", "")
        return f'add to your idea "{name}":\n+ {truncate(extra, 800)}', f"add {extra if len(extra) < 120 else f'{len(extra.split())} words'} to your idea {name}"

    def say(d: dict, command: str) -> str | None:
        if "idea_count" in d:
            n = d["idea_count"]
            if not n:
                return "There are no ideas in your notebook yet. Tell me one and I'll write it down."
            more = f", and {n - 8} more" if n > 8 else ""
            return f"You have {n} idea{'s' * (n != 1)} in your notebook: {', '.join(d['ideas_newest_first'][:8])}{more}."
        if "matching_ideas" in d:
            if not d["matching_ideas"]:
                return "I'm not sure. I couldn't find an idea about that in your notebook."
            return "\n\n".join(f"{i['title']}: {own_part(i['text']).split('In your words:')[-1].split('Tidied up by AIRA:')[0].split(QUESTIONS)[0].strip()}" for i in d["ideas"])
        extra = " ".join(x for x in (d.get("note"), f"Something to think about: {d['to_think_about']}" if d.get("to_think_about") else "") if x)
        return extra

    changing = lambda a: a.get("action") != "find"
    reg.add(Tool("ideas", A, "the user's ideas notebook: save a new idea or project they tell you, add to one, or read them",
                 {"action": S("what to do", enum=["save", "add", "find"]),
                  "about": S("save: a title of 2 to 5 words; add and find: the idea's name; empty to list all ideas")}, ["action"], ideas,
                 lambda a: {"save": {Risk.WRITE}, "add": {Risk.OVERWRITE}}.get(a.get("action"), {Risk.READ}),
                 entities=lambda a: {"save": save_entities, "add": add_entities}.get(a["action"], lambda a: [])(a), readback=readback,
                 changes_state=changing, describe=describe, settle=settle, say=say))

    # ---------------- a name that was written down wrongly
    def facts() -> list:
        return v.by_kind("profile")

    def spelling(a: dict) -> tuple[str, str]:
        """(the wrong word as it stands in the notes, the right one)."""
        letters = names.spelled(talk.said) or next((s for t in reversed(talk.before) if (s := names.spelled(t))), [])
        right = a["right"].strip()
        plain = re.sub(r"[^A-Za-z]", "", right) if names.LETTERS.fullmatch(right) else right
        best = max(letters, key=lambda n: alike(n, plain), default="")
        if best:
            plain = names.as_written(best, talk.user_words)
        there = re.findall(r"\w+", " ".join([p.stem for p in idea_files()] + [f.text for f in facts()]))
        there += re.findall(r"\b\w*[A-Z]\w*", " ".join(p.read_text("utf-8", "replace") for p in idea_files()))
        said = a.get("wrong", "").strip()
        wrong = next((w for w in there if said and w.lower() == said.lower()), "")
        others = [w for w in dict.fromkeys(there) if w.lower() != plain.lower()]
        return wrong or (names.closest(said, others, 0.75) if said else "") or (names.closest(plain, others) if plain else ""), plain

    def in_word(wrong: str) -> re.Pattern:
        return re.compile(rf"(?<!\w){re.escape(wrong)}(?!\w)", re.I)

    def where(wrong: str) -> tuple[list[Path], list]:
        has = in_word(wrong)
        return ([p for p in idea_files() if has.search(p.stem) or has.search(p.read_text("utf-8", "replace"))], [f for f in facts() if has.search(f.text)])

    def spelling_entities(a: dict) -> list:
        wrong, right = spelling(a)
        if not re.fullmatch(r"[\w][\w '.-]{1,39}", right):
            return [("question", "How is it spelled? You can say it letter by letter.", False)]
        if not wrong or wrong == right:
            return []                                     # nothing to correct: the name is only kept, to listen for
        why = next((w for p in where(wrong)[0] if (w := why_not_change(p))), None)
        return [("blocked", why, False)] if why else []

    def fix_spelling(right: str, wrong: str = "") -> dict:
        wrong, right = spelling({"wrong": wrong, "right": right})
        if not wrong or wrong == right:
            names.learn(v, right)
            return {"right": right, "corrected": 0}
        files, known = where(wrong)
        has, plan = in_word(wrong), []
        for p in files:
            raw = p.read_bytes()
            new = has.sub(lambda m: right, raw.decode("utf-8")).encode("utf-8")
            to = p.with_name(has.sub(lambda m: right, p.stem) + p.suffix)
            if to != p and os.path.lexists(to):
                to = p                                    # another idea already has that name, so only the text is changed
            plan.append({"was": str(p), "now": str(to), "old": base64.b64encode(raw).decode(), "sha": digest(new), "new": new})
        v.keep_undo("words", ideas_folder(), other=json.dumps([wrong, right]),
                    before=json.dumps({"files": [{k: x for k, x in d.items() if k != "new"} for d in plan], "facts": [f.id for f in known]}).encode())
        for d in plan:
            changes.overwrite(Path(d["was"]), d["new"])
            if d["now"] != d["was"]:
                os.rename(d["was"], d["now"])
        for f in known:
            v.update(f.id, text=has.sub(lambda m: right, f.text))
        names.learn(v, right, wrong)
        return {"wrong": wrong, "right": right, "corrected": len(plan) + len(known)}

    def spelling_readback(a: dict, r) -> tuple[bool, str]:
        kept = r["right"] in names.known(v)["names"]
        if not r["corrected"]:
            return kept, f"I'll listen for the name {r['right']}"
        ok = kept and where(r["wrong"]) == ([], [])
        n = r["corrected"]
        return ok, f"{r['wrong']} is {r['right']} now in {n} note{'s' * (n != 1)}, and I'll listen for that name" if ok else f"{r['wrong']} is still somewhere in my notes"

    def spelling_describe(a: dict) -> tuple[str, str]:
        wrong, right = spelling(a)
        files, known = where(wrong) if wrong else ([], [])
        shown = [f'in your idea "{p.stem}"' for p in files] + [f'in what you told me: "{truncate(f.text, 80)}"' for f in known]
        return f"change the name {wrong} to {right}\n" + "\n".join(shown), f"change {wrong} to {right} everywhere in your ideas and my memory"

    def corrects(a: dict) -> bool:
        wrong, right = spelling(a)
        return bool(wrong) and wrong != right and any(where(wrong))

    reg.add(Tool("fix_spelling", A, "correct a name in the ideas and facts", {"right": S("the right spelling"), "wrong": S("the name as it stands")},
                 ["right"], fix_spelling, lambda a: {Risk.OVERWRITE} if corrects(a) else {Risk.WRITE}, entities=spelling_entities,
                 readback=spelling_readback, changes_state=True, describe=spelling_describe, code_only=True))

    # ---------------- the diary
    def diary(day: str) -> dict:
        today = v.clock().date()
        d = which_day(day, today)
        if d is None or d > today:
            raise ToolError(f"I don't know which day {day!r} is")
        lines = v.by_kind("episode", "AND substr(created,1,10)=?", (d.isoformat(),))
        name = "today" if d == today else "yesterday" if (today - d).days == 1 else f"on {d:%A}, {d.day} {d:%B}"
        return {"day": d.isoformat(), "said_day": name, "requests": len(lines), "lines": [{"time": x.created[11:16], "what": x.text} for x in lines[-12:]]}

    def diary_say(d: dict, command: str) -> str:
        if not d["requests"]:
            return f"I'm not sure. I have nothing written down for {d['said_day'].removeprefix('on ')}."
        # what was asked; the answers of that day may be out of date
        asked = [f"{x['time']}, {x['what'].split(' -> ')[0].strip().rstrip('.')}" for x in d["lines"][-6:]]
        more = f" The last {len(asked)}:" if d["requests"] > len(asked) else ""
        return f"You asked me {d['requests']} thing{'s' * (d['requests'] != 1)} {d['said_day']}.{more} {'; '.join(asked)}."

    reg.add(Tool("diary", A, "what the user asked on a day", {"day": S("the day")}, ["day"], diary, say=diary_say, code_only=True))
