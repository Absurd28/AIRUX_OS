"""Code-read requests to watch something: "tell me when this download finishes", "when Blender closes", "when results.csv
appears"; also what is being watched, and stopping. The looking is aira/watch.py, in the reminder daemon."""
from __future__ import annotations

import re
from pathlib import Path

from .. import watch as W
from ..talk import Talk
from .base import Registry, Risk, S, Tool, ToolError
from .match import and_, squeeze, which
from .places import placed

UNTIL = ["download_finishes", "program_closes", "file_appears", "list", "stop"]
OTHER_PLACE = re.compile(r"\b(?:in|on|to|into|inside) (?:the |my )?(?!desktop|documents?|downloads?)(\w+) (?:folder|directory|drive)\b", re.I)


def register(reg: Registry, talk: Talk) -> None:
    v = talk.vault

    def folders() -> list[Path]:
        named = [p for p in W.places() if re.search(rf"\b{p.name.rstrip('s')}s?\b", talk.said, re.I)]
        return named or W.places()

    def partial(name: str) -> list[Path]:
        found = W.running_downloads()
        return [p for p in found if name and squeeze(name) in squeeze(p.name)] or found

    def running(name: str):
        from .programs import _meant, running as all_running
        n, procs = _meant(name)
        return n, procs, sorted(all_running())

    def meant(name: str) -> list[dict]:
        jobs = W.waiting(v)
        ws = [x for x in re.findall(r"\w{3,}", name.lower()) if x not in ("the", "all", "everything", "that", "this", "for", "watching")]
        return [j for j in jobs if any(x in f"{j['kind']} {j['name']}".lower() for x in ws)] if ws else jobs

    def entities(a: dict) -> list:
        until, name = a["until"], a.get("name", "").strip()
        if until == "list":
            return []
        if until == "stop":
            if meant(name):
                return []
            jobs = W.waiting(v)
            return [("question", f"I'm not watching that. I'm watching {and_([W.what(j) for j in jobs])}. Which one should I stop?", False)] if jobs \
                else [("blocked", "I'm not watching anything", False)]
        if len(W.waiting(v)) >= W.MOST:
            return [("blocked", f"I'm watching {W.MOST} things already, and that is my limit", False)]
        if until == "download_finishes":
            return [] if partial(name) else [("question", "I can't see a download running in your Downloads folder. Has it started, or does it go somewhere else?", False)]
        if not name:
            return [("question", "Which program should I watch?" if until == "program_closes" else "What is the file called?", False)]
        if until == "program_closes":
            n, procs, names = running(name)
            return [] if procs else which("running program", name, names)
        if m := OTHER_PLACE.search(talk.said):
            return [("blocked", f"for a file I can only watch your Desktop, Documents and Downloads, not {m.group(1)}", False)]
        if not Path(name).suffix or "/" in name:
            return [("question", "What is the whole name of the file, with its ending, such as results.csv?", False)]
        if there := [f for f in folders() if (f / name).exists()]:
            return [("question", f"{name} is already {placed(there[0])}. Should I open or read it?", False)]
        return []

    def watch(until: str, name: str = "") -> dict:
        if until == "list":
            return {"watching": [W.what(j) for j in W.waiting(v)]}
        if until == "stop":
            jobs = meant(name)
            W.drop(v, [j["id"] for j in jobs])
            return {"stopped": [W.what(j) for j in jobs], "ids": [j["id"] for j in jobs]}
        if until == "download_finishes":
            if not (found := partial(name)):
                raise ToolError("no download is running in your Downloads folder")
            jobs = [W.download(v, p) for p in found[:3]]
        elif until == "file_appears":
            jobs = [W.file(v, name, folders())]
        else:
            n, procs, _ = running(name)
            if not procs:
                raise ToolError(f"no single running program called {name!r}")
            jobs = [W.program(v, n, procs)]
        return {"ids": [j["id"] for j in jobs], "watching": [W.what(j) for j in jobs]}

    def readback(a: dict, r) -> tuple[bool, str]:
        there = {j["id"]: j for j in W.waiting(v)}
        if a["until"] == "stop":
            ok = not set(there) & set(r["ids"])
            return ok, f"I've stopped watching {and_(r['stopped'])}" if ok else "I'm still watching it"
        mine = [there[i] for i in r["ids"] if i in there]
        if len(mine) != len(r["ids"]):
            return False, "it is not on my list"
        j, n = mine[0], len(mine)
        if j["kind"] == "program":
            return True, f"I'll tell you when {j['name']} closes"
        if j["kind"] == "file":
            return True, f"I'll tell you when {j['name']} appears {placed(Path(j['path'][0])) if len(j['path']) == 1 else 'on your Desktop, in Documents or in Downloads'}"
        return True, f"I'll tell you when {f'each of your {n} downloads is finished' if n > 1 else f'the download ' + j['name'] + ' is finished' if j['name'] else 'your download is finished'}"

    def say(d: dict, command: str) -> str | None:
        if "ids" in d:
            return ""
        return f"I'm watching {and_(d['watching'])}." if d["watching"] else "I'm not watching anything right now."

    reg.add(Tool("watch", "assistant", "tell the user when a download, a program or a file is ready", {"until": S("what to wait for", enum=UNTIL), "name": S("its name")},
                 ["until"], watch, lambda a: {Risk.READ} if a.get("until") == "list" else {Risk.WRITE}, entities=entities, readback=readback,
                 changes_state=lambda a: a.get("until") != "list", say=say, code_only=True))
