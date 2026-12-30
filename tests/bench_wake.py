#!/usr/bin/env python3
"""Does "Hey AIRA" open her, and does anything else? The whole way: pieces of speech, the detector, then whisper's own words.

    python tests/bench_wake.py        needs the clips of scripts/wake_clips.py and AIRA's speech server (AIRA_STT_SERVER)

Only voices kept out of the training. PASS: at least 36 of 40 calls open her, and none of the sound-alikes or everyday sentences does.
The names closest to hers (Iris, Aria, Irene, said by every voice) are counted on their own: a person called Iris will sometimes open her.
"""
from __future__ import annotations

import collections
import os
import sys
import wave
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "scripts")]
from aira import hands_free  # noqa: E402
from aira.ear import Cutter  # noqa: E402
from aira.listener import Listener  # noqa: E402
from wake_clips import OUT, TEST_VOICES, plan  # noqa: E402

RATE = 16000
CALLS, OTHERS = 40, 80


def main() -> int:
    hands_free.panel_open = lambda: False
    rng, pieces, wrote, opened, told = np.random.default_rng(3), [], [], [], []
    ear = Listener(open_=lambda: opened.append(1), tell=lambda rest: told.append(rest) or True, chime=lambda: None)
    hear, ear.write = ear.write, lambda pcm, hint="": wrote.append(hear(pcm, hint)) or wrote[-1]
    cutter = Cutter(pieces.append)

    def opens(f: Path) -> tuple[bool, float, str]:
        with wave.open(str(f), "rb") as w:
            x = np.frombuffer(w.readframes(w.getnframes()), "<i2").astype("float32") * 0.4
        x = np.concatenate([np.zeros(RATE), x, np.zeros(int(1.5 * RATE))])
        x += rng.normal(0, 60, len(x))                              # the hiss of a real microphone
        cutter.reset()
        pieces.clear(), wrote.clear(), opened.clear()
        cutter.feed(np.clip(x, -32768, 32767).astype("<i2").tobytes(), len(x) / RATE)
        for h in pieces:
            if h.pcm and h.score >= ear.low:                        # as Listener.piece does it, without its thread
                ear._busy.acquire()
                ear.check(h)
        return bool(opened), max((h.score for h in pieces), default=0.0), " | ".join(wrote)

    voices = sorted({f.name.split("-")[1] for f in OUT.glob("*.wav")})                      # the plan depends on all of them
    said = {n: s for n, v, s, _ in plan(voices) if v in TEST_VOICES}
    calls = [n for n in said if n.startswith("yes-") and not said[n].startswith("Yes")]     # "Yes, AIRA" answers a question; it opens nothing
    others = [n for n in said if n.startswith("no-") and n.split("-")[2][0] == "n"]
    closest = [n for n in said if n.startswith("no-") and n.split("-")[2][0] == "k"]
    rest = [n for n in said if n.startswith("no-") and n not in others and n not in closest]
    got = collections.defaultdict(list)
    for kind, names in (("calls", calls[:CALLS]), ("more calls", calls[CALLS:]), ("sound-alikes", others[:OTHERS]), ("more sound-alikes", others[OTHERS:]), ("everyday sentences", rest), ("closest names", closest)):
        for n in names:
            ok, score, heard = opens(OUT / f"{n}.wav")
            got[kind].append(ok)
            if ok != ("calls" in kind):
                print(f"  {kind}: {n} {said[n]!r} score {score:.2f}, whisper wrote {heard!r}")
        print(f"{kind}: {sum(got[kind])} of {len(names)} opened her", flush=True)
    good = sum(got["calls"]) >= 0.9 * CALLS and len(got["calls"]) == CALLS and not any(any(got[k]) for k in ("sound-alikes", "more sound-alikes", "everyday sentences"))
    print("PASS" if good else "FAIL")
    return 0 if good else 1


if __name__ == "__main__":
    os.environ.setdefault("AIRUX_WORK", "/srv/airux-work")
    sys.exit(main())
