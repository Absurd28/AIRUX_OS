"""How a piece of research or a summary is said, shown and kept. Only sentences that passed the source check are in the data, and code puts
them together, so nothing here can be made up. Lines that start with the mark ▪ are for the eyes: they are not read aloud."""
from __future__ import annotations

import datetime as dt
from dataclasses import dataclass

from .researcher import _day

@dataclass(frozen=True)
class Report:
    title: str
    text: str                 # as a document: "# title", then paragraphs, "## " headings and "- " lines
    idea: str = ""            # the idea of the user's it is about


EYES = "▪ "
SAVE_IT = "Should I save the report as a file?"
CAREFUL = "Every sentence was compared with its source by AIRA. A source can still be wrong, so check what matters."


def _nums(item: dict) -> str:
    return "[" + ", ".join(map(str, item["from"])) + "]"


def _with(text: str, mark: str) -> str:
    """The mark goes before the full stop."""
    return f"{text[:-1].rstrip()} {mark}{text[-1]}" if text[-1:] in ".?!" else f"{text} {mark}."


def _and(xs: list[str]) -> str:
    return xs[0] if len(xs) == 1 else ", ".join(xs[:-1]) + " and " + xs[-1]


def _sites(data: dict, item: dict) -> str:
    return _and(list(dict.fromkeys(s["site"] for s in data["sources"] if s["n"] in item["from"])))


def disagreements(data: dict) -> list[str]:
    a = data["answer"]
    return [f"{_with(a[i]['text'], _nums(a[i]))} But {_sites(data, a[j])} says: {_with(a[j]['text'], _nums(a[j]))}" for i, j in data["disagree"]]


def _source(s: dict) -> str:
    return f"[{s['n']}] {s['title']} ({s['site']}{', ' + _day(s['date']) if s['date'] else ''})"


OLD = 365                 # days after which an answer says its page may be out of date


def worded_answer(data: dict, today: dt.date) -> str:
    """One answer with its source numbers, whose it is, and how old."""
    src = data["sources"]
    said = " ".join(_with(s["text"], _nums(s)) for s in data["answer"]) + f" That's from {_and(list(dict.fromkeys(s['site'] for s in src))[:3])}"
    days = [s["date"] for s in src if s["date"]]
    if days and (today - dt.date.fromisoformat(max(days))).days > OLD:
        said += f", last changed {_day(max(days))}, so it may be out of date"
    return "\n".join([f"{said}.", *data.get("notes", []), "Sources: " + "; ".join(map(_source, src))])


def worded_research(data: dict) -> str:
    a, sites = data["answer"], list(dict.fromkeys(s["site"] for s in data["sources"]))
    lines = [f"Here's what matters most about {data['title']}. " + " ".join(_with(a[i]["text"], _nums(a[i])) for i in data["top"])
             + f" That's from {_and(sites[:3])}{' and others' if len(sites) > 3 else ''}; the whole report is on your screen."]
    if data["disagree"]:
        lines.append("The sources don't agree everywhere: " + disagreements(data)[0])
    if data["unanswered"]:
        lines.append(f"I found nothing I can back up about this: {data['unanswered'][0]}")
    lines += data["notes"]
    for sec in data["sections"]:
        lines.append(f"{EYES}{sec['question']}")
        lines += [f"{EYES}   {_with(a[i]['text'], _nums(a[i]))}" for i in sec["items"]]
    lines += [f"{EYES}The sources don't agree: {x}" for x in disagreements(data)[1:]]
    lines += [f"{EYES}Still open: {q}" for q in [*data["unanswered"][1:], *data["next"]]]
    return "\n".join([*lines, "Sources: " + "; ".join(map(_source, data["sources"]))])


def research_text(data: dict, day: dt.date) -> str:
    """The report as a document."""
    a = data["answer"]
    out = [f"# {data['title'][:1].upper()}{data['title'][1:]}", f"Research by AIRA, {day.day} {day:%B %Y}. {CAREFUL}"]
    for sec in data["sections"]:
        out.append(f"## {sec['question']}\n\n" + "\n".join(f"- {_with(a[i]['text'], _nums(a[i]))}" for i in sec["items"]))
    if data["disagree"]:
        out.append("## Where the sources don't agree\n\n" + "\n".join(f"- {x}" for x in disagreements(data)))
    if data["unanswered"] or data["next"]:
        out.append("## Still open\n\n" + "\n".join(f"- {q}" for q in [*data["unanswered"], *data["next"]]))
    out.append("## Sources\n\n" + "\n".join(f"- {_source(s)}: {s['url']}" for s in data["sources"]))
    return "\n\n".join(out)


def _where(data: dict, item: dict) -> str:
    ns = item["from"]
    return f"[{data['counted_in']}{'s' * (len(ns) > 1)} {_and(list(map(str, ns)))}]"


def worded_summary(data: dict) -> str:
    if data.get("whole"):
        return f"{data['name']} is short. It says: {data['whole']}"
    a, kind, name = data["answer"], data["counted_in"], data["name"]
    first, last, total = data["first"], data["last"], data["total"]
    if data.get("about"):
        said = f"In {name}: "
    elif first == 1 and last >= total:
        said = f"{name} has {total} {kind}{'s' * (total != 1)}. "
    else:
        said = f"I read {kind}s {first} to {last} of the {total} in {name}. "
    top = data["top"]
    lines = [said + " ".join(_with(a[i]["text"], _where(data, a[i])) for i in top)]
    rest = [i for i in range(len(a)) if i not in top]
    if rest:
        lines[0] += f" There {'is one more point' if len(rest) == 1 else f'are {len(rest)} more points'} on your screen."
    if last < total and not data["asked_part"]:
        lines.append(f"For the rest, ask me about {kind}s {last + 1} to {total}.")
    return "\n".join(lines + [EYES + _with(a[i]["text"], _where(data, a[i])) for i in rest])


def summary_text(data: dict, day: dt.date) -> str:
    part = "" if data["first"] == 1 and data["last"] >= data["total"] else f", {data['counted_in']}s {data['first']} to {data['last']} of {data['total']}"
    return "\n\n".join([f"# {data['title']}", f"Of {data['name']}{part}. Made by AIRA on {day.day} {day:%B %Y}; every sentence was compared with the text.",
                        "\n".join(f"- {_with(x['text'], _where(data, x))}" for x in data["answer"])])
