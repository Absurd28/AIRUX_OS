"""The Research agent's ways to find something out: one question on the internet, a piece of research with a report, and the main points of a
page or a long document. The last report can be kept as a file or in an idea.

The model only chooses that something is to be looked up. The exact words that leave the machine are worked out before the user is asked, and
shown. What the pages say is read in steps that hold no tools (aira.researcher), and only sentences that a source really says come back.
"""
from __future__ import annotations

import re
import time

from .. import changes, documents, steps_web
from ..claims import content_words, repeats
from ..llm import LLMError
from ..memory.private import why_private
from ..online import NAMED, WARN, Online, place
from ..private_words import why_not_send
from ..report import SAVE_IT, Report, research_text, summary_text, worded_answer, worded_research, worded_summary
from ..researcher import FINDINGS, Source, clean
from ..talk import Talk, digest
from .base import I, Registry, Risk, S, Tool, ToolError, expand, truncate
from .document import make, safe_name
from .ideas import find_idea_files, idea_files, own_part
from .places import is_secret, placed, short, why_not_change

AGENT = "research"
MOST_PAGES, PER_QUESTION = 4, 3                  # pages read for one question, and for each question of a piece of research
SHORT = 160                                      # letters: a document of one or two lines has nothing to sum up
WHOLE_PAGE = "What are the main points of this page?"


def attributed(point: str) -> str:
    """"You must clean the filter" is what the file says, not what AIRA says."""
    if not re.search(r"\byou(?:r|rs|rself)?\b", point, re.I):
        return point
    return f"The file says {point[0].lower()}{point[1:]}" if re.match(r"you(?:r)?\b", point, re.I) else f"The file says: {point}"


def register(reg: Registry, talk: Talk, web: Online) -> None:
    v, them = talk.vault, web.researcher

    def ready():
        if them is None:
            raise ToolError("my language model is not available")
        return them

    # ---------------------------------------------------------------- one question
    def answered(question: str, pages: list[dict], where: str, notes: list[str], failed: list[str]) -> dict:
        try:
            a = ready().answer(question, pages)
        except LLMError as exc:
            raise ToolError(f"my language model stopped while I was reading ({exc})") from None
        new = {s.n: i for i, s in enumerate(a.used, 1)}
        got = {"question": question, "answer": [{"text": t, "from": sorted(new[n] for n in ns)} for t, ns in a.sentences], "looked_at": len(pages), "where": NAMED[where],
               "sources": [{"n": new[s.n], "title": s.title[:120], "site": s.site, "url": s.url, "date": s.date} for s in a.used], "left_out": len(a.left_out), "notes": notes, "failed": failed}
        if a.used:
            web.keep([Source(new[s.n], s.title, s.url, "", s.date) for s in a.used])
            text = worded_answer(got, v.clock().date())
            links = "\n".join(f"- [{s['n']}] {s['url']}" for s in got["sources"])
            web.keep_report(Report(question.strip(" ?.")[:80] or "What I found", f"# {question}\n\n{text}\n\n{links}\n"))
        return got

    def look_settle(a: dict) -> dict:
        """The user's own question where that is clear, so that the model's way of putting it changes nothing, and the words to search for."""
        said, query = talk.said, " ".join(a["query"].split())
        if own := steps_web.web_question(said):
            query = own
        elif said and not re.search(r"\b(?:and|then|also)\b|;", said) and not steps_web.YES.match(said) and not steps_web.ELSEWHERE.match(said) \
                and content_words(said) & content_words(query):
            query = said.strip()
        if them is None or not query:
            return {"query": query}
        return {**web.prepare(query, talk.before[-1:], talk.user_words), "where": place(said)}

    def look_entities(a: dict) -> list:
        if not re.search(r"\w{2}", a["query"]):
            return [("question", "What should I look up?", False)]
        why = web.refuse(a.get("words") or a["query"], talk.user_words)
        return [("blocked", why, False)] if why else []

    def look_up(query: str, words: str = "", where: str = "web", recent: bool = False) -> dict:
        web.asked = query
        found, where_ = web.search(where, words or query, recent, talk.user_words)
        read = []
        if where_ == "web" and found:
            try:
                read = web.pages([f["url"] for f in found[:MOST_PAGES]])
            except ToolError:
                pass                             # what the search quoted from the pages is still there
        # what the search itself quoted from a page counts too, also when the page doesn't let itself be read
        pages = [{**f, "title": f["title"] or r.get("title", ""), "date": r.get("date") or f["date"], "text": f["text"] + ("\n" + r["text"] if r.get("ok") else "")}
                 for f, r in zip(found, read)] if read else found
        notes = [] if where_ == where else ["The web search didn't answer, so I looked in Wikipedia."]
        if where_ == "web" and web.has_key and web.used == WARN:
            notes.append(f"By the way, that was search {WARN} of your 1,000 free ones this month.")
        if not pages:
            return {"question": query, "answer": [], "looked_at": 0, "where": NAMED[where_], "sources": [], "left_out": 0, "notes": notes, "failed": []}
        return answered(query, pages, where_, notes, [r["why"] for r in read if not r["ok"]])

    def nothing(d: dict) -> str:
        if not d["looked_at"]:
            return f"I'm not sure. I found nothing about that on {d['where']}."
        n = d["looked_at"]
        return f"I'm not sure. I read {'one page' if n == 1 else f'{n} pages'} and couldn't find an answer there that I can back up."

    def look_say(d: dict, command: str) -> str:
        return worded_answer(d, v.clock().date()) if d["answer"] else nothing(d)

    def look_describe(a: dict) -> tuple[str, str]:
        w, where = a.get("words") or a["query"], a.get("where", "web")
        site = {"web": "Tavily" if web.has_key else "DuckDuckGo", "wikipedia": "Wikipedia", "arxiv": "arXiv"}[where]
        return f"search {NAMED[where].split(',')[0]} for:\n{w}\n(sent to {site}; then I read the pages it finds)", f"search {NAMED[where].split(',')[0]} for {w}"

    several = {"type": "array", "items": {"type": "string"}, "maxItems": 3}
    where_ = S("where to look", enum=["web", "wikipedia", "arxiv"])
    reg.add(Tool("look_up", AGENT, "find the answer to a question on the internet: facts, general knowledge, news, prices, rules, products; every sentence is checked with its source",
                 {"query": S("the question in full")}, ["query"], look_up, frozenset({Risk.SEND_OFF}), entities=look_entities, settle=look_settle,
                 describe=look_describe, say=look_say, final=True, untrusted=True, by_code={"words": S("the words to search for"), "where": where_, "recent": {"type": "boolean"}}))

    # ---------------------------------------------------------------- a page whose address the user gave, or a source
    def read_page(page: str) -> dict:
        got = web.pages([page if "://" in page else f"https://{page}"])[0]
        if not got["ok"]:
            raise ToolError(got["why"])
        return answered(WHOLE_PAGE, [got], "page", [], [])

    reg.add(Tool("read_page", AGENT, "the main points of a web page", {"page": S("its address")}, ["page"], read_page, frozenset({Risk.SEND_OFF}),
                 entities=lambda a: [("blocked", f"that address has {why} in it, and those don't leave this machine", False)] if (why := why_not_send(a["page"], talk.user_words)) else [],
                 describe=lambda a: (f"read this page:\n{a['page']}", f"read a page of {Source(1, '', a['page'], '').site}"), say=look_say, untrusted=True, code_only=True))

    # ---------------------------------------------------------------- a piece of research
    def idea_of(topic: str) -> tuple[str | None, list]:
        """(the name said, the ideas it fits); (None, []) if the topic is no idea of the user's."""
        named = steps_web.idea_named(topic)
        if named is None:
            return None, []
        last = talk.last("idea")
        return named, find_idea_files(named) if named else [p for p in idea_files() if str(p) == last]

    def plan_settle(a: dict) -> dict:
        topic = steps_web.topic(talk.said) or " ".join(a["topic"].split())
        named, hits = idea_of(topic)
        if them is None or not topic or named is not None and len(hits) != 1:
            return {"topic": topic}
        idea = {"idea": hits[0].stem} if hits else {}
        note = own_part(hits[0].read_text("utf-8", "replace")) if hits else ""
        about = hits[0].stem if hits else topic
        return {"topic": topic, "where": place(talk.said), **web.plan(about, note, talk.user_words), **idea}

    def plan_entities(a: dict) -> list:
        if not re.search(r"\w{2}", a["topic"]):
            return [("question", "What should I research?", False)]
        named, hits = idea_of(a["topic"])
        if named is not None and len(hits) != 1:
            if len(hits) > 1:
                return [("which", ", ".join(p.stem for p in hits[:4]), False)]
            have = ", ".join(p.stem for p in idea_files()[:4])
            return [("question", f"I couldn't find {f'an idea about {named}' if named else 'that idea'} in your notebook." + (f" You have {have}. Which one do you mean?" if have else " What should I research instead?"), False)]
        why = web.refuse(next(iter(a.get("searches") or [a["topic"]])), talk.user_words)
        return [("blocked", why, False)] if why else []

    def research_report(topic: str, where: str = "web", questions: list[str] | None = None, searches: list[str] | None = None, idea: str = "") -> dict:
        """Up to three searches, then their pages, then one report. No page is read before every search is done, so none can word a search."""
        searches = searches or [topic]
        questions, title = questions or searches, idea or topic
        before, by_question, failed, looked = web.used, [], [], set()
        for i, words in enumerate(searches):
            time.sleep(1.0 if i and not web.has_key else 0.0)
            try:
                found, at = web.search(where, words, False, talk.user_words)
                looked.add(at)
                by_question.append(found[:PER_QUESTION])
            except ToolError as exc:
                failed.append(str(exc))
                by_question.append([])
        if len(failed) == len(searches):
            raise ToolError(failed[0])
        pages: dict[str, dict] = {}
        for f in (f for found in by_question for f in found):
            pages.setdefault(f["url"], f)
        urls = [u for u, p in pages.items() if len(p["text"]) < 1600]         # Wikipedia and arXiv gave the whole text already
        for i in range(0, len(urls), 4):
            try:
                read = web.pages(urls[i:i + 4])
            except ToolError as exc:
                failed.append(str(exc))
                continue
            for url, r in zip(urls[i:i + 4], read):
                f = pages[url]
                if r["ok"]:
                    pages[url] = {**f, "title": f["title"] or r.get("title", ""), "date": r.get("date") or f["date"], "text": f["text"] + "\n" + r["text"]}
                else:
                    failed.append(r["why"])
        try:
            data, used = found_out(title, questions, by_question, pages)
        except LLMError as exc:
            raise ToolError(f"my language model stopped while I was reading ({exc})") from None
        notes = [f"By the way, you have used {web.used} of your 1,000 free searches this month."] if before < WARN <= web.used else []
        if "wikipedia" in looked and where == "web":
            notes.append("The web search didn't always answer, so some of it is from Wikipedia.")
        data |= {"question": title, "title": title, "deep": True, "idea": idea, "looked_at": len(pages), "where": NAMED[where], "notes": notes, "failed": failed}
        if data["answer"]:
            web.keep(used)
            web.keep_report(Report(f"{title[:1].upper()}{title[1:]}", research_text(data, v.clock().date()), idea))
        return data

    def found_out(title: str, questions: list[str], by_question: list[list[dict]], pages: dict[str, dict]) -> tuple[dict, list[Source]]:
        r = ready()
        every = {u: Source(i, p.get("title") or u, u, clean(p["text"]), p.get("date", "")) for i, (u, p) in enumerate(pages.items(), 1)}
        by, found, sections, left_out = {s.n: s for s in every.values()}, [], [], 0
        for question, hits in zip(questions, by_question):
            items = []
            for text, ns in r.write(f"{question} (The topic: {title})", [every[u] for u in dict.fromkeys(f["url"] for f in hits)], 5, FINDINGS) if hits else []:
                same = any(repeats(text, t) for t, _ in found)
                if same or r.check(text, [by[n] for n in ns], question):
                    left_out += not same
                    continue
                items.append(len(found))
                found.append((text, ns))
            sections.append((question, items))
        if not found and every:                        # the questions were too narrow: once more, about the topic itself
            found = [(text, ns) for text, ns in r.write(title, list(every.values())[:4], 5, FINDINGS) if not r.check(text, [by[n] for n in ns], title)]
            if found:
                sections.append((f"What the pages say about {title}", list(range(len(found)))))
        for i, text, n in r.against(found, list(every.values())):
            next(items for _, items in sections if i in items).append(len(found))
            found.append((text, [n]))
        top, pairs, nexts = r.pick(title, found)
        used = list(dict.fromkeys(n for _, ns in found for n in ns))
        new = {n: i for i, n in enumerate(used, 1)}
        return {"answer": [{"text": t, "from": sorted(new[n] for n in ns)} for t, ns in found],
                "sources": [{"n": new[n], "title": by[n].title[:120], "site": by[n].site, "url": by[n].url, "date": by[n].date} for n in used],
                "sections": [{"question": q, "items": x} for q, x in sections if x], "top": top, "disagree": pairs, "unanswered": [q for q, x in sections if not x],
                "next": nexts, "left_out": left_out}, [Source(new[n], by[n].title, by[n].url, "", by[n].date) for n in used]

    def research_say(d: dict, command: str) -> str:
        if not d["answer"]:
            return nothing(d)
        if steps_web._then_save(command):
            return worded_research(d)
        talk.offers(("research", "save_report", {"idea": d["idea"]} if d["idea"] else {"to": "pdf"}))
        return worded_research(d) + "\n" + (f"Should I add the report to your idea {d['idea']}?" if d["idea"] else SAVE_IT)

    def research_describe(a: dict) -> tuple[str, str]:
        where, s = NAMED[a.get("where", "web")].split(",")[0], a.get("searches") or [a["topic"]]
        idea = f"\n(the words come from your idea \"{a['idea']}\")" if a.get("idea") else ""
        return (f"search {where} for:\n" + "\n".join(f"{i}. {w}" for i, w in enumerate(s, 1)) + idea,
                f"do {'one search' if len(s) == 1 else f'{len(s)} searches'} on {where} about {a.get('idea') or a['topic']}. The exact words are on your screen")

    reg.add(Tool("research_report", AGENT, "research a topic on the internet with several searches and write a short report with sources (takes about a minute)",
                 {"topic": S("the topic")}, ["topic"], research_report, frozenset({Risk.SEND_OFF}), entities=plan_entities, settle=plan_settle, describe=research_describe,
                 say=research_say, final=True, untrusted=True, by_code={"where": where_, "questions": several, "searches": several, "idea": S("the idea it is about")}))

    # ---------------------------------------------------------------- the main points of a document on this machine
    def main_points(path: str, about: str = "", first: int = 1, last: int = 0) -> dict:
        p = expand(path)
        try:
            found, kind, total = documents.parts(p, first, last)
        except (RuntimeError, OSError) as exc:
            raise ToolError(str(exc) if isinstance(exc, RuntimeError) else f"I may not read {p.name}") from None
        base = {"file": short(p), "name": p.name, "about": about}
        words = clean("\n".join(t for _, t in found)).strip()
        if len(words) <= SHORT and words.count("\n") < 2 and not about and (kind != "page" or total == 1):       # these are its words
            return {**base, "answer": [], "left_out": 0} | ({"whole": words} if words else {})
        try:
            a = ready().points(found, about)
            top = them.pick(about or p.stem, a.sentences)[0] if len(a.sentences) > 3 else list(range(len(a.sentences)))
        except LLMError as exc:
            raise ToolError(f"my language model stopped while I was reading ({exc})") from None
        data = {**base, "title": f"Summary of {p.stem}", "counted_in": kind, "first": first, "last": found[-1][0], "total": total, "asked_part": bool(last),
                "answer": [{"text": attributed(t), "from": ns} for t, ns in a.sentences], "top": top, "left_out": len(a.left_out)}
        if a.sentences:
            web.keep_report(Report(data["title"], summary_text(data, v.clock().date())))
        return data

    def points_say(d: dict, command: str) -> str:
        if d["answer"] or d.get("whole"):
            return worded_summary(d)
        return f"I'm not sure. I read {d['name']}, but " + ("couldn't find that in it." if d["about"] else "couldn't find a point in it that I can back up.")

    reg.add(Tool("main_points", AGENT, "the main points of a PDF or Word file with their page numbers",
                 {"path": S("the file"), "about": S("what to look for"), "first": I("first page", 1), "last": I("last page", 0)}, ["path"], main_points,
                 entities=lambda a: [("blocked", "that holds passwords or keys, so I don't read it", False)] if is_secret(expand(a["path"])) else [("file", a["path"], expand(a["path"]).is_file())],
                 say=points_say, untrusted=True, code_only=True))

    # ---------------------------------------------------------------- keeping it
    def where_to(a: dict):
        if a.get("idea"):
            hits = find_idea_files(a["idea"])
            return hits[0] if len(hits) == 1 else None
        r = web.fresh_report()
        name = safe_name(a.get("name") or (r.title if r else "Report"))
        folder = expand(f"~/{(a.get('folder') or 'documents').capitalize()}")
        return next(p for p in (folder / f"{name}{x}.{a.get('to', 'pdf')}" for x in ("", *(f" {n}" for n in range(2, 100)))) if not p.exists())

    def keep_entities(a: dict) -> list:
        r = web.fresh_report()
        if r is None:
            return [("question", "I have no fresh report to save. What should I research?", False)]
        p = where_to(a)
        if a.get("idea"):
            if p is None:
                have = ", ".join(x.stem for x in idea_files()[:4])
                return [("question", f"Which idea do you mean?{f' You have {have}.' if have else ''} Which one?", False)]
            why = why_private(r.text) or why_not_change(p)
            return [("blocked", f"I never write down {why}" if why_private(r.text) else why, False)] if why else []
        return [("folder", short(p.parent), p.parent.is_dir())]

    def save_report(to: str = "pdf", name: str = "", folder: str = "", idea: str = "") -> dict:
        r, p = web.fresh_report(), where_to({"to": to, "name": name, "folder": folder, "idea": idea})
        if r is None or p is None:
            raise ToolError("I'm not sure what to save, or where")
        if idea:
            old, now = p.read_bytes(), v.clock()
            new = old.rstrip() + f"\n\nAdded {now.day} {now:%B %Y, %H:%M}, found by AIRA:\n{r.text}\n".encode("utf-8")
            changes.change(v, p, old, new)
            talk.now_about("idea", str(p))
            return {"idea": p.stem, "file": str(p), "sha": digest(new)}
        word = {}
        try:
            try:
                data = make(r.text, f".{to}")
            except RuntimeError:                 # a source in Hindi or Japanese: Word brings its own letters, the PDF doesn't
                if to != "pdf" or (p := where_to({"to": "docx", "name": name, "folder": folder})) is None:
                    raise
                data, word = make(r.text, ".docx"), {"instead": "Word file, because my PDF letters don't have all of its characters"}
        except (RuntimeError, OSError) as exc:
            raise ToolError(f"{exc}, so I made no file") from None
        changes.create(p, data)
        v.keep_undo("create", p, after=digest(data))
        return {"file": str(p), "sha": digest(data)} | word

    def kept(a: dict, r) -> tuple[bool, str]:
        p = expand(r["file"])
        if not p.is_file() or digest(p.read_bytes()) != r["sha"]:
            return False, f"{p.name} does not hold the report"
        return True, f"it is added to \"{r['idea']}\"" if r.get("idea") else f"{p.name} is {placed(p.parent)}" + (f" (a {r['instead']})" if r.get("instead") else "")

    def keep_describe(a: dict) -> tuple[str, str]:
        r, p = web.fresh_report(), where_to(a)
        head = truncate(r.text, 600) if r else ""
        return (f"add to your idea \"{p.stem}\":\n+ {head}", f"add the report to your idea {p.stem}") if a.get("idea") and p else (f"write {short(p) if p else ''}:\n{head}", f"save the report as {p.name if p else 'a file'}")

    reg.add(Tool("save_report", AGENT, "keep the last report or answer as a file, or add it to an idea",
                 {"to": S("kind of file", enum=["pdf", "docx", "txt"]), "name": S("its name"), "folder": S("where", enum=["documents", "desktop", "downloads"]), "idea": S("the idea to add it to")}, [], save_report,
                 lambda a: {Risk.OVERWRITE} if a.get("idea") else {Risk.WRITE}, entities=keep_entities, readback=kept, changes_state=True, describe=keep_describe,
                 say=lambda d, command: "", code_only=True))
