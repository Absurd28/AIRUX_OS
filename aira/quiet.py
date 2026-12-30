"""Turning the other programs down while somebody talks to AIRA and while she waits for a yes, and back up afterwards.

With music from the speakers in the microphone, speech recognition gets almost nothing right. Only the other programs' own sound streams
are changed (as in the volume control of the desktop), never the speakers' volume.
"""
from __future__ import annotations

import json
import subprocess
import threading
from pathlib import Path

LOW = 15                                # percent
OURS = ("AIRA", "aira")


def _streams() -> dict[str, tuple[str, int]]:
    """{number of the stream: (program, its volume in percent)}, without AIRA's own and without what is quiet already."""
    r = subprocess.run(["pactl", "--format=json", "list", "sink-inputs"], capture_output=True, text=True, timeout=5)
    out = {}
    for s in json.loads(r.stdout or "[]"):
        who = s.get("properties", {})
        name = who.get("application.name") or who.get("media.name") or ""
        loud = max((int(v["value_percent"].rstrip("% ")) for v in s.get("volume", {}).values()), default=0)
        if name not in OURS and not s.get("mute") and not s.get("corked") and loud > LOW:
            out[str(s["index"])] = (name, loud)
    return out


def _set(stream: str, percent: int) -> None:
    subprocess.run(["pactl", "set-sink-input-volume", stream, f"{percent}%"], capture_output=True, timeout=5)


def others_down() -> dict[str, tuple[str, int]]:
    had = _streams()
    for n in had:
        _set(n, LOW)
    return had


def others_back(had: dict) -> None:
    """Only what is still there and still as low as it was turned: the user may have moved it meanwhile."""
    r = subprocess.run(["pactl", "--format=json", "list", "sink-inputs"], capture_output=True, text=True, timeout=5)
    now = {str(s["index"]): (s.get("properties", {}).get("application.name") or s.get("properties", {}).get("media.name") or "", max((int(v["value_percent"].rstrip("% ")) for v in s.get("volume", {}).values()), default=0))
           for s in json.loads(r.stdout or "[]")}
    for n, (name, loud) in had.items():
        if n in now and now[n][0] == name and abs(now[n][1] - LOW) <= 1:
            _set(n, loud)


class Quiet:
    """down() and up() with a reason; the music comes back when no reason is left. Neither raises. The old levels are also kept in a file,
    so if AIRA is stopped in between, the next start puts them back."""

    def __init__(self, kept: Path):
        self.kept, self._lock, self._why = kept, threading.Lock(), set()
        self._later: dict[str, threading.Timer] = {}

    def down(self, why: str = "talk") -> None:
        self._forget(why)
        self._why.add(why)
        threading.Thread(target=self._settle, daemon=True).start()       # she is listening already

    def up(self, why: str = "talk", after: float = 0.0) -> None:
        """after: seconds to wait, so that the music doesn't jump between two sentences."""
        self._forget(why)
        if after:
            t = self._later[why] = threading.Timer(after, self.up, (why,))
            t.daemon = True
            t.start()
            return
        self._why.discard(why)
        self._settle()

    def _forget(self, why: str) -> None:
        if t := self._later.pop(why, None):
            t.cancel()

    @property
    def music(self) -> bool:
        """Something was playing when it was turned down, and still is down."""
        return self.kept.exists()

    def _settle(self) -> None:
        with self._lock:
            try:
                was = json.loads(self.kept.read_text("utf-8")) if self.kept.exists() else None
                if self._why and was is None:
                    if had := others_down():
                        self.kept.write_text(json.dumps(had), "utf-8")
                elif not self._why and was is not None:
                    others_back(was)
                    self.kept.unlink()
            except (subprocess.SubprocessError, OSError, ValueError, KeyError, AttributeError) as exc:
                print(f"the sound could not be turned down or up: {exc}")
