#!/usr/bin/env python3
"""Runs inside AIRUX, in the user's own session, with AIRA's Python: files with undo, documents, ideas, the schedule, watching.

tests/phase10_check.py copies it into the VM. Requests go through the whole of AIRA, read by code (no model is running); the
one step a model does, the writing itself, is a stand-in. Reminders and watched files are told by the real reminder daemon.
"""
from __future__ import annotations

import datetime as dt
import json
import subprocess
import sys
import time
from pathlib import Path

from aira import documents
from aira.config import Config
from aira.llm import Completion
from aira.orchestrator import Orchestrator

results: dict[str, bool] = {}
HOME, DOCS = Path.home(), Path.home() / "Documents"
LETTER = "# Leave request\n\nDear [manager's name],\n\nI request leave from Monday. Žluťoučký ₹ text.\n\n- first\n- second"


class Pen:
    """Writes what a model would."""

    def chat(self, messages, schema=None, **k):
        data = None
        if schema and "columns" in schema["properties"]:
            data = {"columns": ["Item", "Cost"], "rows": [["Rent", "9000"], ["Food", "4000"]]}
        elif schema:
            data = {"title": "Smart Bottle", "tidy": "A bottle that reminds you to drink.", "questions": ["Who is it for?"]}
        return Completion(LETTER, data, 0, 0, 0, 0)

    def total_slots(self):
        return 1


def check(name: str, ok: bool, detail: str = "") -> None:
    results[name] = bool(ok)
    print(f"{'ok  ' if ok else 'FAIL'} {name}: {detail}"[:500], flush=True)


def main() -> int:
    DOCS.mkdir(exist_ok=True)
    (HOME / "Downloads").mkdir(exist_ok=True)
    asked = []
    o = Orchestrator(Config(), lambda *a: asked.append(a[1]) or True, llm=Pen())

    def ask(name: str, said: str, *has: str) -> str:
        r = o.handle(said).reply
        check(name, all(h in r for h in has) and "Not verified" not in r, f"{said} -> {r}")
        return r

    log = o.config.data_dir / "reminderd.log"
    subprocess.run(["systemctl", "--user", "restart", "aira-reminderd"], check=False)
    start = log.stat().st_size if log.exists() else 0

    # the real daemon tells these while the rest runs
    soon = (dt.datetime.now() + dt.timedelta(minutes=1, seconds=5)).replace(second=0)
    ask("remind_daily", f"Remind me every day at {soon:%H:%M} to stretch my back", "stretch your back")
    ask("watch_file", "Tell me when phase10.csv appears", "I'll tell you when phase10.csv appears")
    (HOME / "Downloads/phase10.csv").write_text("a,b\n")

    ask("new_folder", "Create a folder called Phase Ten in my documents", "Phase Ten")
    ask("undo_folder", "undo that", "gone again")
    d = o.registry.get("document")
    for kind in ("pdf", "docx", "xlsx"):
        r = o.broker.execute("desktop", "document", {"action": "write", "path": f"~/Documents/p10.{kind}", "text": "leave letter"})[1]
        check(f"write_{kind}", r.ok and d.readback({"action": "write", "path": f"~/Documents/p10.{kind}"}, r.data)[0], r.error or str(r.data.get("size")))
    text = documents.read(DOCS / "p10.pdf")
    check("read_pdf", "Leave request" in text and "₹" in text and "Žlu" in text, text[:200])
    check("read_word", "I request leave" in documents.read(DOCS / "p10.docx"))
    ask("convert", "Convert p10.docx to text", "p10.txt is in your Documents folder")
    ask("undo_convert", "undo that", "trash")
    ask("idea", "I have an idea for a bottle that reminds me to drink", "Smart Bottle")
    ask("ideas_list", "What are my ideas?", "Smart Bottle")
    o.vault.add("schedule", "physics exam", event_time=dt.datetime.now() + dt.timedelta(days=2), meta={"type": "event"})
    ask("remind_before", "Remind me an hour before the exam", "physics exam")
    ask("move", "Move my physics exam to tomorrow at 10 am", "tomorrow at 10 am")
    ask("agenda", "What do I have tomorrow?", "physics exam, at 10 am")
    ask("cancel", "Cancel my physics exam reminder", "off your schedule")
    ask("diary", "What did we do today?", "You asked me")
    r = ask("backup", "Back up your memory to my documents", "a locked copy of my memory", "Recovery code:")
    check("backup_is_locked", all(b"physics" not in p.read_bytes() for p in DOCS.glob("AIRA memory*.aira")) and bool(r))
    check("asked_first", {"document", "schedule"} <= set(asked), str(sorted(set(asked))))

    want, end = {"reminder", "watch"}, time.monotonic() + 110
    while want and time.monotonic() < end:
        time.sleep(2)
        new = log.read_text()[start:] if log.exists() else ""
        want -= {e.get("event") for e in map(json.loads, filter(None, new.splitlines()))}
    heard = [e for e in map(json.loads, filter(None, log.read_text()[start:].splitlines())) if e.get("event") in ("reminder", "watch", "error")] if log.exists() else []
    check("daemon_told_both", not want, json.dumps(heard)[:400])
    check("shown_on_screen", bool(heard) and all(e.get("notified") for e in heard), "")
    left = [i for i in o.vault.by_kind("schedule") if i.meta.get("repeat") == "daily"]
    check("daily_moved_on", bool(left) and left[0].event_time[:10] == str(soon.date() + dt.timedelta(days=1)), left[0].event_time if left else "")
    print("PHASE10 " + json.dumps(results))
    return 0 if all(results.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
