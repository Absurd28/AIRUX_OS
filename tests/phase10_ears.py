#!/usr/bin/env python3
"""Runs inside AIRUX, in the user's own session, with AIRA's Python: "Hey AIRA" from the microphone to the open panel.

tests/phase10_check.py copies it into the VM and starts AIRA's speech service there. A virtual microphone takes the place of a real one:
what is played into it is what AIRA hears. The voice that calls her is Kokoro, one that was kept out of the detector's training.
"""
from __future__ import annotations

import json
import subprocess
import sys
import time
import wave
from pathlib import Path

import numpy as np

from aira import hands_free
from aira.ear import ECHO_FREE, Cutter, Microphone
from aira.tts import MODELS

results: dict[str, bool] = {}
SINK = "aira_test_mic"


def check(name: str, ok: bool, detail: str = "") -> None:
    results[name] = bool(ok)
    print(f"{'ok  ' if ok else 'FAIL'} {name}: {detail}"[:600], flush=True)


def run(*cmd: str, timeout: float = 20) -> str:
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout).stdout.strip()


def wait(done, seconds: float) -> bool:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if done():
            return True
        time.sleep(0.3)
    return False


def say(k, text: str, f: Path) -> Path:
    x, sr = k.create(text, voice="af_nova", speed=1.0, lang="en-us")
    with wave.open(str(f), "wb") as w:
        w.setparams((1, 2, sr, 0, "NONE", ""))
        w.writeframes((np.concatenate([np.zeros(sr // 2), x / abs(x).max() * 0.6, np.zeros(sr)]) * 32767).astype("<i2").tobytes())
    return f


def play(f: Path) -> None:
    subprocess.run(["paplay", f"--device={SINK}", str(f)], timeout=30)


def main() -> int:
    from kokoro_onnx import Kokoro
    k = Kokoro(str(MODELS / "kokoro-v1.0.onnx"), str(MODELS / "voices-v1.0.bin"))
    tmp = Path("/tmp/phase10-ears")
    tmp.mkdir(exist_ok=True)
    call, other = say(k, "Hey Aira.", tmp / "call.wav"), say(k, "Hey Sarah, the weather is nice today.", tmp / "other.wav")

    # ---- the echo canceller, on the real devices
    m = Microphone(True)
    got = b""
    end = time.monotonic() + 3
    while time.monotonic() < end and len(got) < 16000:
        got += m.read()
    check("ear_echo_free", m.echo_free and ECHO_FREE in run("pactl", "list", "short", "sources"), run("pactl", "list", "short", "sources"))
    check("ear_sound", len(got) >= 16000, f"{len(got)} bytes")
    m.close()
    check("ear_gone", wait(lambda: ECHO_FREE not in run("pactl", "list", "short", "sources"), 5))

    # ---- the virtual microphone
    before = run("pactl", "get-default-source")
    module = run("pactl", "load-module", "module-null-sink", f"sink_name={SINK}")
    run("pactl", "set-default-source", f"{SINK}.monitor")
    best: list[float] = []
    m, c = Microphone(False), Cutter(lambda h: best.append(h.score))
    p = subprocess.Popen(["paplay", f"--device={SINK}", str(call)])
    end = time.monotonic() + 6
    while time.monotonic() < end:
        c.feed(m.read(), time.perf_counter())
    p.wait()
    m.close()
    check("ear_detector", bool(best) and max(best) >= 0.5, str(best))

    # ---- the listener, the panel, and going to sleep
    listener = "aira-listener.service"
    try:
        run("systemctl", "--user", "daemon-reload")
        hands_free.want(False)
        run("systemctl", "--user", "restart", listener)
        subprocess.run(["pkill", "-f", "aira.shell"], check=False)
        wait(lambda: not hands_free.panel_open(), 15)
        listening = lambda: "Listening for" in run("pactl", "list", "source-outputs")  # noqa: E731
        time.sleep(3)
        check("listener_off", not listening() and not hands_free.panel_open(), run("systemctl", "--user", "is-active", listener))
        hands_free.want(True)
        check("listener_on", wait(listening, 30), run("journalctl", "--user", "-u", listener, "-n", "3", "--no-pager", "-o", "cat"))
        time.sleep(2)
        play(other)
        time.sleep(5)
        check("listener_other_name", not hands_free.panel_open())
        opens, back = [], []
        for stays in (0, 0.5, 5):                    # seconds until the panel is closed again, also before anyone saw it open
            play(call)
            opens.append(wait(hands_free.panel_open, 25))
            time.sleep(stays)
            subprocess.run(["pkill", "-f", "aira.shell"], check=False)
            t0 = time.monotonic()
            back.append(round(time.monotonic() - t0, 1) if wait(lambda: not hands_free.panel_open() and listening(), 15) else None)
            time.sleep(2)
        check("listener_opens", all(opens), f"{opens} " + run("journalctl", "--user", "-u", listener, "-n", "5", "--no-pager", "-o", "cat"))
        again = None not in back                     # the panel is gone: the listener waits for the next call
        hands_free.want(False)
        check("listener_lets_go", again and wait(lambda: not listening(), 15), f"seconds until it listened again: {back}")
    finally:
        hands_free.want(False)
        run("systemctl", "--user", "stop", listener)
        subprocess.run(["pkill", "-f", "aira.shell"], check=False)
        run("pactl", "set-default-source", before)
        run("pactl", "unload-module", module)
    print("PHASE10 " + json.dumps(results))
    return 0


if __name__ == "__main__":
    sys.exit(main())
