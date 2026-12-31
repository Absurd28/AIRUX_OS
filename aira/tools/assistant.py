"""Assistant agent tools on the memory vault: reminders, calendar, agenda/briefing, memory.

Reminders and events are vault 'schedule' items, remembered facts are 'profile' items.
"what do you know about me" = recall with no topic; "forget X" = forget; "export my memory",
"pause memory" = memory_control.
"""
from __future__ import annotations

import datetime as dt
import json
import re
from pathlib import Path

from .. import schedule, watch, when
from ..memory.private import why_private
from ..memory.vault import Vault, iso
from ..persona import to_you
from ..talk import Talk
from ..when import Unclear, When, spoken
from ..when import parse as parse_said
from .base import I, Registry, Risk, S, Tool, ToolError, exists_path, expand
from .match import and_, words
from .timeparse import parse_when


# "this week", "the weekend" for the agenda; one day is read by aira.when
WEEK = re.compile(r"\b(?:(next) week|(weekend)|(?:this |the )?week|next (?:few|7|seven) days)\b", re.I)
EVERYTHING = re.compile(r"^\W*(?:everything|all(?: of it)?|it all|my (?:whole )?memory|me)(?: (?:that )?you (?:know|remember)(?: about me)?| about me)?\W*$", re.I)
SUBJECT = re.compile(r"^(.{3,60}?)\s+(?:is|are|was|were|=)\s+", re.I)
ALL_OF_THEM = re.compile(r"\b(?:all|every|everything|both)\b", re.I)


def moment(text: str, now: dt.datetime, need_time: bool = True) -> When:
    """A time the model or the user wrote: "in 2 minutes", "tomorrow 9am", and also "every weekday at 8 am" or "12 January at 3 pm".
    ValueError when it is unclear, also when "at 5" could be morning or evening: that is the user's to say."""
    try:
        return When(parse_when(text, now))
    except ValueError as exc:
        w = parse_said(text, now, need_time=need_time)          # Unclear is a ValueError
        if not w.all_day and not w.repeat and any(not mark and 1 <= h <= 12 for h, _, mark in when._clocks(when.plain(text))) and not when.PART.search(when.plain(text)):
            raise exc
        return w


def make_tools(vault: Vault, key_source: str = "", talk: Talk | None = None) -> list[Tool]:
    A = "assistant"
    talk = talk or Talk(vault)

    def at(text: str, need_time: bool = True) -> When:
        try:
            return moment(text, vault.clock(), need_time)
        except ValueError as exc:
            raise ToolError(f"could not understand the time: {exc}") from None

    def time_entity(*keys: str, need_time: bool = True):
        """Layer 2: a time that cannot be parsed is a missing detail -> ask before calling."""
        def ent(a: dict) -> list:
            out = []
            for k in keys:
                if a.get(k):
                    try:
                        moment(a[k], vault.clock(), need_time)
                        out.append(("time", a[k], True))
                    except Unclear as exc:
                        out.append(("question", str(exc), False))
                    except ValueError:
                        out.append(("time", repr(a[k]), False))
            return out
        return ent

    def existing_entries(words: list[str]) -> list[str]:
        """Layer 2, intent: upcoming events and open reminders whose text has all these words."""
        now = iso(vault.clock())
        return [f"{i.text} ({i.event_time[:16].replace('T', ' ')})" for i in vault.by_kind("schedule", order="event_time")
                if i.event_time and i.event_time >= now and not i.meta.get("fired")
                and all(w in i.text.lower() for w in words)]

    def add_reminder(text: str, when_: str) -> dict:
        w = at(when_)
        if w.at < vault.clock():
            raise ToolError(f"that time is in the past: {w.at.isoformat(timespec='minutes')}")
        meta = {"type": "reminder"} | ({"repeat": w.repeat} if w.repeat else {})
        iid = vault.add("schedule", text, event_time=w.at, meta=meta)
        talk.now_about("item", iid)
        return {"id": iid, "text": text, "due": w.at.isoformat(timespec="minutes")} | ({"repeats": w.repeat, "when": spoken(w, vault.clock())} if w.repeat else {})

    def add_event(title: str, start: str, end: str = "", location: str = "") -> dict:
        w = at(start, need_time=False)
        e = at(end).at if end else None
        if e and e <= w.at:
            raise ToolError("the event ends before it starts")
        meta = {"type": "event", "end": iso(e) if e else None, "location": location or None, "source": "voice"}
        meta |= ({"all_day": True} if w.all_day else {}) | ({"repeat": w.repeat} if w.repeat else {})
        iid = vault.add("schedule", title, event_time=w.at, meta=meta)
        talk.now_about("item", iid)
        return {"id": iid, "title": title, "start": w.at.isoformat(timespec="minutes"),
                "end": e.isoformat(timespec="minutes") if e else None} | ({"all_day": True} if w.all_day else {})

    # ---------------- looking at the schedule
    def days_of(day: str) -> tuple[list[dt.date], str]:
        """(the days meant, how to say them)."""
        today, d = vault.clock().date(), day.strip().lower()
        if d in ("", "today"):
            return [today], "today"
        if m := WEEK.search(d):
            first = today + dt.timedelta(days=7 - today.weekday() if m[1] else max(0, 5 - today.weekday()) if m[2] else 0)
            n = 7 if not m[2] else 7 - first.weekday()
            return [first + dt.timedelta(days=i) for i in range(n)], "next week" if m[1] else "this weekend" if m[2] else "in the next seven days"
        try:
            found = when.days_in(when.plain(d), vault.clock())
        except Unclear as exc:
            raise ToolError(str(exc)) from None
        if len(found) != 1:
            raise ToolError(f"use today, tomorrow or YYYY-MM-DD, not {day!r}")
        return found, when.day_words(found[0], today)

    def agenda(day: str = "today") -> dict:
        days, said = days_of(day)
        today = vault.clock().date()
        # a repeating item is listed on each day it falls on, with that day's date
        items = [(i, f"{d.isoformat()}{i.event_time[10:]}") for d in days for i in schedule.on(vault, d)]
        out = {"day": days[0].isoformat() if len(days) == 1 else f"{days[0].isoformat()} to {days[-1].isoformat()}", "said_day": said,
               "events": [{"title": i.text, "start": t, "end": i.meta.get("end"),
                           "location": i.meta.get("location")} | ({"all_day": True} if i.meta.get("all_day") else {})
                          for i, t in items if i.meta.get("type") == "event"],
               "reminders": [{"text": i.text, "due": t, "fired": bool(i.meta.get("fired"))}
                             for i, t in items if i.meta.get("type") == "reminder"]}
        if days == [today]:
            out["watched_jobs"] = [{"label": l, "status": s or "running", "finished": f} for l, s, f in
                                   vault.db.execute("SELECT label, status, finished FROM jobs ORDER BY id DESC "
                                                    "LIMIT 20").fetchall()]
            if waiting := watch.waiting(vault):
                out["watching_for"] = [watch.what(j) for j in waiting]
        return out

    def agenda_say(d: dict, command: str) -> str:
        one, lines = " to " not in d["day"], []
        for x in sorted([*d["events"], *(r for r in d["reminders"] if not r["fired"])], key=lambda x: x.get("start") or x.get("due")):
            t = dt.datetime.fromisoformat(x.get("start") or x.get("due"))
            day = "" if one else f" {when.day_words(t.date(), vault.clock().date())}"
            what = to_you(x["title"]) if "title" in x else f"a reminder: {to_you(x['text'])}"
            lines.append(f"{what},{day}{' all day' if x.get('all_day') else f' at {when.clock_words(t.time())}'}")
        more = f"; and {len(lines) - 6} more" if len(lines) > 6 else ""
        jobs = [j["label"] for j in d.get("watched_jobs", []) if j["status"] == "running"] + d.get("watching_for", [])
        tail = f" I'm also watching {and_(jobs)}." if jobs else ""
        if not lines:
            return f"There's nothing in your schedule {d['said_day']}.{tail}"
        return f"You have {len(lines)} thing{'s' * (len(lines) != 1)} {d['said_day']}: {'; '.join(lines[:6])}{more}.{tail}"

    # ---------------- cancelling and moving
    def meant(what: str) -> list:
        """The entries these words are about; without words, the one spoken of just now."""
        if [w for w in words(what) if w not in schedule.NOT_ABOUT] or ALL_OF_THEM.search(what):
            return schedule.find(vault, what)
        last = [i for i in schedule.still_open(vault) if i.id == talk.last("item")]
        return last or schedule.find(vault, what)

    def said(i) -> str:
        return f"{'a reminder: ' if schedule.is_reminder(i) else ''}{to_you(i.text)}, {spoken(schedule.when_of(i), vault.clock())}"

    def new_time(i, text: str) -> When:
        """"to 6 in the evening" keeps the day, "to Friday" keeps the hour; "the 7th" is of the entry's own month."""
        now, old = vault.clock(), schedule.when_of(i)
        new = re.sub(r"^\W*(?:at\s+)?(\d{1,2}(?::\d\d)?)(?=\W*$|\s+(?:in the|at night|tomorrow|today|on)\b)", r"at \1", when.plain(text))
        if d := re.search(r"\bthe (\d{1,2})(?:st|nd|rd|th)\b(?!\s+(?:of|jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec))", new):
            month = old.at if (old.at.year, old.at.month, int(d[1])) >= (now.year, now.month, now.day) else old.at.replace(day=1) + dt.timedelta(days=32)
            new = new.replace(d[0], f"{d[1]} {month:%B} {month.year}".lower())
        clocks, then = when.CLOCK.search(new), spoken(old, now)
        try:
            days = when.days_in(new, now)
        except Unclear:
            days = []
        if clocks and not days and not re.search(r"\bin \d+ (?:min|hour|day)", new):
            if not re.search(r"\d\s*(?:am|pm)\b|noon|midnight|\b(?:morning|afternoon|evening|night)\b", new) and not old.all_day:
                new += " in the morning" if old.at.hour < 12 else " in the evening"
            new = f"{new} {re.sub(r' at (?:[0-9: apm]+|noon|midnight)$', '', then)}"
        elif days and not clocks and not old.all_day:
            new = f"{new} at {when.clock_words(old.at.time())}"
        return parse_said(new, now, need_time=schedule.is_reminder(i))

    def schedule_entities(a: dict) -> list:
        hits = meant(a.get("what", ""))
        if not hits:
            left = schedule.still_open(vault)
            have = "; ".join(said(i) for i in left[:4])
            what = a.get("what", "").strip() or "that"
            return [("question", f"I couldn't find {what} in your calendar or reminders. You have: {have}. Which one do you mean?" if left
                     else f"I couldn't find {what}: there is nothing in your calendar or reminders. What did you want to {a['action']}?", False)]
        if len(hits) > 1 and (a["action"] == "move" or not ALL_OF_THEM.search(f"{a.get('what', '')} {talk.said}")):
            return [("which", "; ".join(said(i) for i in hits[:4]), False)]
        if a["action"] == "move":
            if not a.get("when", "").strip():
                return [("question", f"When should {to_you(hits[0].text)} be?", False)]
            try:
                new_time(hits[0], a["when"])
            except Unclear as exc:
                return [("question", str(exc), False)]
        return []

    def still(i) -> dict:
        """A reminder about the same thing that was not changed: the user has to know."""
        also = [x for x in schedule.still_open(vault) if x.id != i.id and schedule.is_reminder(x) and x.text.lower() == i.text.lower()]
        return {"reminder_still": spoken(schedule.when_of(also[0]), vault.clock())} if also else {}

    def change_entry(action: str, what: str = "", when: str = "") -> dict:
        hits = meant(what)
        if not hits or action == "move" and len(hits) != 1:
            raise ToolError("I'm not sure which entry that is")
        if action == "cancel":
            vault.delete([i.id for i in hits])
            return {"cancelled": [i.text for i in hits], "ids": [i.id for i in hits]} | (still(hits[0]) if len(hits) == 1 else {})
        i, w = hits[0], new_time(hits[0], when)
        length = dt.datetime.fromisoformat(i.meta["end"]) - schedule.at(i) if i.meta.get("end") else None
        meta = {k: x for k, x in i.meta.items() if k not in ("fired", "told_early", "all_day", "repeat", "repeat_at_unlock")}
        meta |= ({"all_day": True} if w.all_day else {}) | ({"repeat": w.repeat} if w.repeat else {}) | ({"end": iso(w.at + length)} if length else {})
        vault.update(i.id, event_time=w.at, meta=meta)
        talk.now_about("item", i.id)
        return {"moved": i.text, "id": i.id, "when": spoken(w, vault.clock()), "at": iso(w.at)} | still(i)

    def change_readback(a: dict, r) -> tuple[bool, str]:
        also = f"; your reminder for it is still {r['reminder_still']}" if r.get("reminder_still") else ""
        if "moved" in r:
            i = vault.get(r["id"])
            ok = i is not None and i.event_time == r["at"]
            return ok, f"{to_you(r['moved'])} is now {r['when']}{also}" if ok else "the new time is not in your schedule"
        # SQLite may give a removed id to the next item, so the text is compared too
        left = [i for i in map(vault.get, r["ids"]) if i is not None and i.kind == "schedule" and i.text in r["cancelled"]]
        n = r["cancelled"]
        return not left, (f"{to_you(n[0])} is off your schedule{also}" if len(n) == 1 else f"{len(n)} things are off your schedule") if not left else "it is still there"

    def change_describe(a: dict) -> tuple[str, str]:
        hits = meant(a.get("what", ""))
        if a["action"] == "move" and hits:
            old, new = spoken(schedule.when_of(hits[0]), vault.clock()), spoken(new_time(hits[0], a["when"]), vault.clock())
            return (f"move {to_you(hits[0].text)} from {old} to {new}",) * 2
        lines = [said(i) for i in hits]
        return "cancel:\n" + "\n".join(lines[:12]), f"cancel {lines[0]}" if len(lines) == 1 else f"cancel all {len(lines)}: " + "; ".join(lines[:4])

    def change_settle(a: dict) -> dict:
        hits = meant(a.get("what", ""))
        a = {k: x for k, x in a.items() if x and not (k == "when" and a["action"] == "cancel")}
        return {**a, "what": hits[0].text} if len(hits) == 1 and [i.id for i in schedule.find(vault, hits[0].text)] == [hits[0].id] else a

    # ---------------- "remind me an hour before the exam"
    def before_what(what: str) -> list:
        """An event if there is one: "before my exam" is not before a reminder about it."""
        hits = meant(what)
        return [i for i in hits if not schedule.is_reminder(i)] or hits

    def before_time(a: dict) -> tuple[object, When]:
        i = before_what(a.get("what", ""))[0]
        w = schedule.when_of(i)
        t = w.at.replace(hour=9, minute=0) if w.all_day else w.at
        t -= dt.timedelta(minutes=a["minutes"])
        return i, When(t.replace(hour=20, minute=0) if a.get("evening") else t)

    def before_entities(a: dict) -> list:
        hits = before_what(a.get("what", ""))
        if len(hits) != 1:
            return [("question", "Before what? Tell me what it is called in your schedule, or give me the day and the time.", False)]
        if hits[0].meta.get("all_day") and a["minutes"] < 1440:
            return [("question", f"{to_you(hits[0].text)} has no time in your schedule. When should I remind you?", False)]
        t = before_time(a)[1]
        if t.at <= vault.clock():
            return [("question", f"That would be {spoken(t, vault.clock())}, which is already past. When should I remind you?", False)]
        return []

    def remind_before(what: str, minutes: int, evening: bool = False) -> dict:
        i, w = before_time({"what": what, "minutes": minutes, "evening": evening})
        iid = vault.add("schedule", i.text, event_time=w.at, meta={"type": "reminder"})
        return {"id": iid, "text": i.text, "when": spoken(w, vault.clock())}

    # ---------------- facts
    def same_subject(fact: str):
        """The fact this one would replace: "my guide is Dr. Mehta" after "my guide is Dr. Rao"."""
        m = SUBJECT.match(fact)
        want = set(words(m.group(1))) if m else set()
        return next((f for f in vault.by_kind("profile") if want and (o := SUBJECT.match(f.text)) and set(words(o.group(1))) == want), None)

    def same_text(a: str, b: str) -> bool:
        return re.sub(r"\W+", " ", a.lower()).strip() == re.sub(r"\W+", " ", b.lower()).strip()

    def remember(fact: str) -> dict:
        if why := why_private(fact):
            raise ToolError(f"I never keep {why}")
        old = same_subject(fact)
        if old and same_text(old.text, fact):
            return {"id": old.id, "remembered": old.text, "known_before": True}
        iid = vault.add("profile", fact, importance=2.0)
        if old:
            vault.delete([old.id])
        return {"id": iid, "remembered": fact} | ({"instead_of": old.text} if old else {})

    def remember_entities(a: dict) -> list:
        why = why_private(a["fact"]) or why_private(talk.said)
        return [("blocked", f"I never keep {why}. Your password manager is the safe place for that", False)] if why else []

    def remember_risk(a: dict) -> set[Risk]:
        old = same_subject(a["fact"])
        return {Risk.OVERWRITE} if old and not same_text(old.text, a["fact"]) else {Risk.WRITE}

    def remember_describe(a: dict) -> tuple[str, str]:
        old = same_subject(a["fact"])
        if not old:
            return (f'remember: "{a["fact"]}"',) * 2
        return f'change what I remember\nfrom: "{old.text}"\nto: "{a["fact"]}"', f"change what I remember, from {old.text}, to {a['fact']}"

    def recall(query: str = "") -> dict:
        if not query.strip():  # "what do you know about me"
            prof = vault.by_kind("profile", order="importance DESC")
            vault.touch([p.id for p in prof])
            counts = {k: n for k, n in vault.db.execute("SELECT kind, count(*) FROM items GROUP BY kind")}
            return {"profile_facts": [p.text for p in prof], "items_by_kind": counts, "paused": vault.paused}
        hits = vault.search(query, k=8, kinds=("profile", "episode", "schedule"))
        return {"query": query, "count": len(hits),
                "results": [{"kind": h.kind, "text": h.text, "date": (h.event_time or h.created)[:16]} for h in hits]}

    def recall_say(d: dict, command: str) -> str | None:
        if "profile_facts" not in d:
            return None
        facts, n = d["profile_facts"], d["items_by_kind"]
        more = [f"{n[k]} {what}{'s' * (n[k] != 1)}" for k, what in (("schedule", "calendar entry or reminder"), ("episode", "past request"), ("note", "note")) if n.get(k)]
        more = [m.replace("entry or reminders", "entries and reminders") for m in more]
        kept = f"I also keep {and_(more)}." if more else ""
        paused = " My memory is paused right now." if d["paused"] else ""
        if not facts:
            return f"You haven't told me anything to remember about you yet. {kept}{paused}".strip()
        return "This is what you told me about yourself:\n" + "\n".join(f"- {f}" for f in facts) + (f"\n{kept}" if kept else "") + paused

    def forget(topic: str) -> dict:
        everything = bool(EVERYTHING.match(topic))
        removed = vault.forget_everything() if everything else vault.forget(topic)
        talk.before.clear()
        return {"topic": topic, "items_removed": len(removed), "removed": [] if everything else [r.text for r in removed][:20]}

    def forget_readback(a: dict, result) -> tuple[bool, str]:
        if EVERYTHING.match(a["topic"]):
            left = sum(len(vault.by_kind(k)) for k in ("profile", "schedule", "episode", "note"))
            return not left, "everything I knew about you is gone. Your ideas notebook is made of files in Documents, and those are still there" if not left \
                else f"{left} items are still there"
        left = vault.topic_present(a["topic"])
        ok = not left["keyword"] and not left["vector"]
        return ok, ("nothing about it remains in keyword or vector search" if ok
                    else f"still found: keyword {left['keyword']}, vector {left['vector']}")

    def import_calendar(path: str) -> dict:
        p = expand(path)
        if not p.is_file():
            raise ToolError(f"no such file: {p}")
        events = parse_ics(p.read_text(errors="replace"))
        if not events:
            raise ToolError(f"no events found in {p}")
        for ev in events:
            vault.add("schedule", ev["title"], event_time=dt.datetime.fromisoformat(ev["start"]),
                      meta={"type": "event", "end": ev.get("end"), "location": ev.get("location"), "source": str(p)})
        return {"file": str(p), "imported": len(events)}

    def import_readback(a: dict, result) -> tuple[bool, str]:
        n = sum(1 for i in vault.by_kind("schedule") if i.meta.get("source") == result["file"])
        return n >= result["imported"], f"{n} events from {result['file']} are stored"

    def memory_control(action: str) -> dict:
        if action == "pause":
            vault.set_paused(True)
            return {"paused": True, "note": "conversations are not recorded until you resume"}
        if action == "resume":
            vault.set_paused(False)
            return {"paused": False}
        if action == "status":
            counts = {k: n for k, n in vault.db.execute("SELECT kind, count(*) FROM items GROUP BY kind")}
            return {"paused": vault.paused, "items_by_kind": counts, "size_mb": round(vault.size_bytes() / 2**20, 2),
                    "quota_mb": vault.quota // 2**20, "encrypted": True, "key_source": key_source or "unknown"}
        if action == "export":
            dest = Path.home() / f"aira-memory-export-{vault.clock():%Y%m%d-%H%M%S}.json"
            return vault.export(dest)
        raise ToolError(f"unknown action {action}")

    def control_readback(a: dict, result) -> tuple[bool, str]:
        if a["action"] in ("pause", "resume"):
            ok = vault.paused == (a["action"] == "pause")
            return ok, f"memory is {'paused' if vault.paused else 'recording'}"
        if a["action"] == "export":
            p = Path(result["file"])
            try:
                n = len(json.loads(p.read_text())["items"])
            except (OSError, ValueError, KeyError) as exc:
                return False, f"export file unreadable: {exc}"
            return n == result["items"], f"{p} holds {n} items"
        return True, "read only"

    def row_readback(a: dict, result) -> tuple[bool, str]:
        it = vault.get(result["id"])
        return it is not None, f"item {result['id']} is stored in the vault" if it else "item not found in the vault"

    def entry_readback(a: dict, result) -> tuple[bool, str]:
        """What is stored, said the way a person would."""
        it = vault.get(result["id"])
        if it is None or not it.event_time:
            return False, "it is not in your schedule"
        t = spoken(schedule.when_of(it), vault.clock())
        return True, f"I'll remind you {t}: {to_you(it.text)}" if schedule.is_reminder(it) else f"{to_you(it.text)}, {t}, is in your calendar"

    reminder = Tool("add_reminder", A, "set a reminder; when is plain words like 'in 2 minutes', '18:30', 'tomorrow 9am'",
                    {"text": S("what to remind about"), "when": S("when, in plain words")}, ["text", "when"],
                    lambda text, when: add_reminder(text, when), frozenset({Risk.WRITE}),
                    entities=time_entity("when"), readback=entry_readback, changes_state=True,
                    existing_entries=existing_entries, new_time="when")
    return [
        reminder,
        Tool("add_event", A, "add a calendar event; times in plain words like 'tomorrow 14:00'",
             {"title": S("event title"), "start": S("start time"), "end": S("end time"), "location": S("where")},
             ["title", "start"], add_event, frozenset({Risk.WRITE}), entities=time_entity("start", "end", need_time=False),
             readback=entry_readback, changes_state=True, existing_entries=existing_entries, new_time="start"),
        Tool("agenda", A, "events, reminders and watched jobs for a day; also the daily briefing",
             {"day": S("today, tomorrow or YYYY-MM-DD")}, [], agenda, say=agenda_say),
        Tool("remember", A, "remember a fact about the user for later", {"fact": S("the fact")}, ["fact"],
             remember, remember_risk, entities=remember_entities, readback=row_readback, changes_state=True,
             describe=remember_describe),
        Tool("recall", A, "what AIRA remembers about a topic; with no topic, everything it knows about the user",
             {"query": S("topic, or empty for everything about the user")}, [], recall, say=recall_say),
        Tool("forget", A, "forget everything remembered about a topic", {"topic": S("topic to forget")},
             ["topic"], forget, frozenset({Risk.DELETE}), readback=forget_readback, changes_state=True,
             redact_log=True),
        Tool("import_calendar", A, "import events from an .ics calendar file", {"path": S(".ics file path")},
             ["path"], import_calendar, frozenset({Risk.WRITE}),
             entities=lambda a: [exists_path(a["path"], "calendar file")], readback=import_readback,
             changes_state=True),
        Tool("memory_control", A, "export the memory to a file, pause or resume recording, or show memory status",
             {"action": S("what to do", enum=["export", "pause", "resume", "status"])}, ["action"], memory_control,
             lambda a: {Risk.WRITE} if a.get("action") in ("export", "pause", "resume") else {Risk.READ},
             readback=control_readback, changes_state=lambda a: a.get("action") != "status"),
        Tool("schedule", A, "cancel or move a reminder or calendar event that is already there",
             {"action": S("what to do", enum=["cancel", "move"]), "what": S("a word or two from it, such as dentist"),
              "when": S("move: the new day or time, in the user's words")}, ["action", "what"], change_entry,
             frozenset({Risk.DELETE}), entities=schedule_entities, readback=change_readback, changes_state=True,
             describe=change_describe, settle=change_settle),
        Tool("remind_before", A, "a reminder some time before something in the schedule", {"what": S("the entry"), "minutes": I("how long before", 1),
             "evening": {"type": "boolean"}}, ["what", "minutes"], remind_before, frozenset({Risk.WRITE}), entities=before_entities,
             readback=entry_readback, changes_state=True, code_only=True),
    ]


def _ics_time(v: str) -> str:
    v = v.strip()
    if "T" in v:
        base = dt.datetime.strptime(v[:15], "%Y%m%dT%H%M%S")
        if v.endswith("Z"):
            base = base.replace(tzinfo=dt.timezone.utc).astimezone().replace(tzinfo=None)
        return base.isoformat(timespec="minutes")
    return dt.datetime.strptime(v[:8], "%Y%m%d").isoformat(timespec="minutes")


def parse_ics(text: str) -> list[dict]:
    # unfold continuation lines (RFC 5545 3.1)
    lines = re.sub(r"\r?\n[ \t]", "", text).splitlines()
    events, cur = [], None
    for line in lines:
        if line == "BEGIN:VEVENT":
            cur = {}
        elif line == "END:VEVENT" and cur is not None:
            if "title" in cur and "start" in cur:
                events.append(cur)
            cur = None
        elif cur is not None and ":" in line:
            key, val = line.split(":", 1)
            name = key.split(";")[0]
            if name == "SUMMARY":
                cur["title"] = val.replace("\\,", ",").replace("\\n", " ")
            elif name == "DTSTART":
                cur["start"] = _ics_time(val)
            elif name == "DTEND":
                cur["end"] = _ics_time(val)
            elif name == "LOCATION":
                cur["location"] = val.replace("\\,", ",")
    return events


def register(reg: Registry, vault: Vault, key_source: str = "", talk: Talk | None = None) -> None:
    for t in make_tools(vault, key_source, talk):
        reg.add(t)
