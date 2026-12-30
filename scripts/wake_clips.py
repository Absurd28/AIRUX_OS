"""Clips to train and test the detector of AIRA's name, spoken by Kokoro. No person's voice is in them. Kept in $AIRUX_WORK/wake/train.

    python scripts/wake_clips.py <part> <parts>              several parts can run side by side
    python scripts/wake_clips.py <part> <parts> --mixed      the same names in voices mixed from two of Kokoro's, kept in $AIRUX_WORK/wake/mixed
"""
from __future__ import annotations

import os
import random
import sys
import wave
from pathlib import Path

import numpy as np
import yaml
from kokoro_onnx import Kokoro

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from aira.tts import MODELS  # noqa: E402

OUT = Path(os.environ.get("AIRUX_WORK", "/srv/airux-work")) / "wake" / "train"
MIXED = OUT.parent / "mixed"
# voices kept out of training, to measure on; one of each accent
TEST_VOICES = {"am_eric", "af_nova", "bm_lewis", "bf_lily", "hm_psi", "hf_beta"}
# used to choose between detectors; in the final training, but never in a mixed voice
CHOICE_VOICES = {"am_adam", "af_sky", "bm_george", "bf_emma", "hm_omega", "hf_alpha"}
NAMES = ["Aira", "Eyera", "Ayra"]                            # eye-ra, air-a
CALLS = ["Hey {n}.", "Hey {n}!", "Wake up {n}.", "Hi {n}.", "Okay {n}.", "Yes, {n}.", "Hello {n}."]
NEAR = ["Hey Siri.", "Hey Sarah.", "Hey Maya.", "Hey Iris.", "Hey Ryan.", "Hey Arian.", "Hey Arjun.", "Hey Aria.", "Hey Alexa.", "Okay Google.", "Hey Google.", "Hey, I will.",
        "Yes, I will.", "Yes, I am.", "Yes, I would.", "Yes, sir.", "Yes, sure.", "Yes, all right.", "Hey, are you there?", "Hey, hire her.", "Higher up.", "Wake up, I am here.",
        "Wake up Iris.", "Wake up, are you asleep?", "Wake up early.", "Wake up, everyone.", "Hi everyone.", "Hi, I run a shop.", "Okay, I run it.", "Okay, right.", "Hey, I read it.",
        "The era of steam.", "In a new era.", "Hey, higher!", "Her hair is long.", "The wire is hot.", "Fire up the grill.", "I rather like it.", "However.", "The area is big.",
        "Hey you.", "Hey there.", "Hello Ira Khan speaking.", "Say hi to her.", "They hired her.", "He admired her.", "A higher rate.", "Hey, wait.", "Hey, listen.", "Okay, then."]

# names that whisper cannot tell from hers, and what it writes for her name: every voice says these, so that the detector learns the difference
ALIKE = [f"{g} {n}." for n in ("Iris", "Aria", "Irene") for g in ("Hey", "Hi", "Okay", "Hello", "Wake up")] + ["Okay, I will.", "Hi, I will.", "Hello, I am Ryan."]


def sentences() -> list[str]:
    """Everyday speech: the project's own test sentences."""
    out = []

    def walk(x):
        if isinstance(x, dict):
            for v in x.values():
                walk(v)
        elif isinstance(x, list):
            for v in x:
                walk(v)
        elif isinstance(x, str) and 12 < len(x) < 160 and " " in x and "\\" not in x:
            out.append(x)
    for f in sorted((ROOT / "tests").glob("*.yaml")):
        walk(yaml.safe_load(f.read_text("utf-8")))
    return [s for s in dict.fromkeys(out) if "aira" not in s.lower()]


def plan(voices: list[str]) -> list[tuple[str, str, str, float]]:
    rng, jobs = random.Random(7), []
    text = sentences()
    for v in voices:
        for i, c in enumerate(CALLS):
            for n in (NAMES if v not in TEST_VOICES else NAMES[:2]):
                jobs.append((f"yes-{v}-{i}{n[0]}", v, c.format(n=n), rng.choice((0.85, 0.95, 1.05, 1.15, 1.3))))
        for i, s in enumerate(rng.sample(NEAR, 18)):
            jobs.append((f"no-{v}-n{i}", v, s, rng.choice((0.9, 1.05, 1.2))))
        for i, s in enumerate(rng.sample(text, min(12, len(text)))):
            jobs.append((f"no-{v}-s{i}", v, s, rng.choice((0.9, 1.05, 1.2))))
    rng.shuffle(jobs)
    more = random.Random(8)
    extra = [(f"no-{v}-k{i}", v, s, more.choice((0.9, 1.05, 1.2))) for v in voices for i, s in enumerate(ALIKE)]
    more.shuffle(extra)
    jobs += extra                           # shuffled so that a part of them already covers every voice
    return jobs


def mixed_plan(voices: list[str], n: int = 120) -> list[tuple[str, tuple[str, str, float], str, float]]:
    """More speakers than Kokoro has: each is a mix of two of its voices, and says her name and the names closest to it."""
    rng, jobs = random.Random(9), []
    voices = [v for v in voices if v not in TEST_VOICES | CHOICE_VOICES]
    for i in range(n):
        a, b = rng.sample(voices, 2)
        mix, speed = (a, b, rng.uniform(0.3, 0.7)), lambda: rng.uniform(0.8, 1.3)
        for j in range(8):
            jobs.append((f"yes-mix{i}-{j}", mix, rng.choice(CALLS).format(n=rng.choice(NAMES)), speed()))
        near = [f"{rng.choice(('Hey', 'Hi', 'Okay', 'Hello', 'Wake up'))} {x}." for x in ("Iris", "Iris", "Iris", "Iris", "Aria", "Irene")]
        for j, s in enumerate(near + [rng.choice(ALIKE[-3:]), rng.choice(NEAR)]):
            jobs.append((f"no-mix{i}-k{j}", mix, s, speed()))
    rng.shuffle(jobs)
    return jobs


def main() -> None:
    part, parts = int(sys.argv[1]), int(sys.argv[2])
    mixed = "--mixed" in sys.argv
    out = MIXED if mixed else OUT
    out.mkdir(parents=True, exist_ok=True)
    k = Kokoro(str(MODELS / "kokoro-v1.0.onnx"), str(MODELS / "voices-v1.0.bin"))
    voices = sorted(v for v in k.get_voices() if v[:2] in ("af", "am", "bf", "bm", "hf", "hm"))
    todo = mixed_plan(voices) if mixed else plan(voices)
    for name, v, said, speed in todo[part::parts]:
        f = out / f"{name}.wav"
        if f.exists():
            continue
        style = k.get_voice_style(v[0]) * v[2] + k.get_voice_style(v[1]) * (1 - v[2]) if mixed else v
        x, sr = k.create(said, voice=style, speed=speed, lang="en-gb" if v[0][0] == "b" else "en-us")
        y = np.interp(np.arange(0, len(x) / sr, 1 / 16000), np.arange(len(x)) / sr, x)
        with wave.open(str(f), "wb") as w:
            w.setnchannels(1), w.setsampwidth(2), w.setframerate(16000)
            w.writeframes((y / (abs(y).max() + 1e-9) * 20000).astype("<i2").tobytes())
    print("part", part, "done,", len(todo), "clips in all")


if __name__ == "__main__":
    main()
