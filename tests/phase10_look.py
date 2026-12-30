#!/usr/bin/env python3
"""Runs inside AIRUX, in the user's own session, with AIRA's Python: look-ups on the real internet, a research report, a summary and music.

tests/phase10_check.py copies it into the VM. No model is running there: a stand-in plans, and "finds" a sentence of the page it is shown,
so what is tested is everything around the model: searching, reading pages, the checks, the files, the player.
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
import time
import wave
from pathlib import Path

from aira import documents, music
from aira.config import Config
from aira.llm import Completion
from aira.orchestrator import Orchestrator

results: dict[str, bool] = {}
HOME = Path.home()


class Reader:
    """Answers each step of aira.researcher the way a careful model would: with the source's own words."""

    def chat(self, messages, schema=None, **k):
        need, text = set((schema or {}).get("properties", {})), messages[-1]["content"]
        data = None
        if "words" in need:
            said = next(iter(re.findall(r"\S+@\S+", text)), "Eiffel Tower height")
            data = {"question": "How tall is the Eiffel Tower?", "words": said, "recent": False}
        elif "questions" in need:
            data = {"questions": [{"question": "How tall is the Eiffel Tower?", "words": "Eiffel Tower height"}, {"question": "Who designed the Eiffel Tower?", "words": "Eiffel Tower designer"}]}
        elif "sentences" in need:
            found = [m for m in re.findall(r"[^.\n]*Eiffel Tower[^.\n]*\.", text) if 40 < len(m) < 200 and "?" not in m] or re.findall(r"[^.\n]*motor[^.\n]*\.", text)
            number = lambda s: int((re.findall(r"^\[(\d+)\]", text[:text.index(s)], re.M) or ["1"])[-1])
            data = {"found": bool(found), "sentences": [{"text": s.strip(), "sources": [number(s)]} for s in found[:2]]}
        elif "verdict" in need:
            data = {"verdict": "yes"} | ({"quote": text[:80]} if "quote" in need else {})
        elif "top" in need:
            data = {"top": [1], "disagree": [], "next": []}
        elif need:
            data = {n: False if schema["properties"][n].get("type") == "boolean" else (schema["properties"][n].get("enum") or [""])[-1] for n in need}
        return Completion("", data, 0, 0, 0, 0)

    def total_slots(self):
        return 1


def check(name: str, ok: bool, detail: str = "") -> None:
    results[name] = bool(ok)
    print(f"{'ok  ' if ok else 'FAIL'} {name}: {detail}"[:600], flush=True)


def tone(f: Path, seconds: int = 20) -> None:
    f.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(f), "wb") as w:
        w.setparams((1, 2, 8000, 0, "NONE", ""))
        w.writeframes(b"\x00\x08" * 8000 * seconds)


def main() -> int:
    asked = []
    o = Orchestrator(Config(), lambda *a: asked.append(a[1]) or True, llm=Reader())

    def ask(name: str, said: str, *has: str) -> str:
        r = o.handle(said).reply
        check(name, all(h in r for h in has) and "Not verified" not in r, f"{said} -> {r}")
        return r

    # ---- the internet
    r = ask("look_up", "Search the web for the height of the Eiffel Tower", "Sources: [1]")
    check("look_up_asked", asked == ["look_up"], str(asked))
    ask("wikipedia", "try Wikipedia then", "(Wikipedia, ", "Eiffel Tower")
    ask("read_page", "read the first source", "Sources: [1]")
    r = ask("research", "Research the Eiffel Tower", "Here's what matters most", "Should I save the report as a file?")
    r = ask("save_report", "yes", ".pdf is in your Documents folder")
    f = next(iter((HOME / "Documents").glob("*Eiffel Tower*.pdf")), None)
    check("report_reads", f is not None and "Eiffel" in documents.read(f) and "https://" in documents.read(f), str(f))
    ask("undo_report", "undo that", "gone again")
    n = len(asked)
    ask("private", "Search the web for robin@example.com", "leave this machine")
    check("private_not_asked", len(asked) == n)

    # ---- a document
    d = o.registry.get("document")
    from aira.tools.document import make
    (HOME / "Downloads").mkdir(exist_ok=True)
    (HOME / "Downloads/motor.pdf").write_bytes(make("# Manual\n\n" + "This manual is long. " * 20 + "The motor stops at 80 degrees.\n", ".pdf"))
    check("document_tool", d is not None)
    ask("main_points", "Summarise motor.pdf", "The motor stops at 80 degrees", "motor.pdf")

    # ---- music
    folder = music.folder()
    tone(folder / "Jazz" / "Blue Train.wav")
    tone(folder / "Jazz" / "So What.wav")
    (folder / "Late Night Coding.m3u").write_text("#EXTM3U\nJazz/So What.wav\n")
    ask("music_playlist", "Play my late night coding playlist", "So What", "is playing")
    ask("music_folder", "Play some jazz", "is playing")
    now = subprocess.run(["playerctl", "-a", "metadata", "--format", "{{playerName}} {{status}} {{title}} {{xesam:url}}"], capture_output=True, text=True).stdout
    check("music_state", "Playing" in now, now)
    ask("music_other", "play something else", "laying")
    ask("music_pause", "Pause the music", "aused")
    ask("music_missing", "Play some sad Hindi songs", "couldn't find", "Spotify isn't installed")
    subprocess.run(["pkill", "-x", "elisa"], check=False)
    time.sleep(0.5)
    print("PHASE10 " + json.dumps(results))
    return 0


if __name__ == "__main__":
    sys.exit(main())
