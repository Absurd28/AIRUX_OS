"""The small listener: waits for "Hey AIRA" while her panel is closed, and opens it. Nothing else.

    python -m aira.listener        a systemd user service (aira-listener.service) runs it

It has no tools and no access to the memory. It does nothing at all until the user has turned hands-free talking on, and while the panel is
open it lets go of the microphone. What was said with the name ("Wake up AIRA, open the browser") goes to the panel over its own local
address with its token, never through a file.
"""
from __future__ import annotations

import json
import shutil
import signal
import subprocess
import threading
import time
import urllib.request

from . import hands_free

OPENING = 45.0                       # seconds the panel may take to answer; on a live USB stick it is slow


def open_panel() -> str:
    """In a unit of its own: it goes on when the listener ends. Returns the unit's name."""
    exe = shutil.which("aira-shell") or "/usr/bin/aira-shell"
    unit = f"aira-panel-{int(time.time())}"
    subprocess.run(["systemd-run", "--user", "--collect", "--quiet", "--unit", unit, exe], check=True, capture_output=True, timeout=15)
    return unit


def running(unit: str) -> bool:
    try:
        return subprocess.run(["systemctl", "--user", "is-active", "--quiet", unit], capture_output=True, timeout=5).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return True                          # not known: wait on


def tell_panel(said: str, alive=lambda: True) -> bool:
    end, opened = time.monotonic() + OPENING, False
    while time.monotonic() < end:
        time.sleep(0.4)
        if not hands_free.panel_open():
            if opened or not alive():     # closed again, or it crashed, before it was ready: listen for the next call at once
                return False
            continue
        opened = True
        try:
            port, token = (hands_free.folder() / "shell.token").read_text().split()
            req = urllib.request.Request(f"http://127.0.0.1:{int(port)}/heard", data=json.dumps({"text": said}).encode(), headers={"X-AIRA-Token": token, "Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=5) as r:
                return r.status == 202
        except (OSError, ValueError):
            continue
    return False


class Listener:
    def __init__(self, write=None, open_=open_panel, tell=tell_panel, chime=None, ear=None):
        from . import wake
        from .voice import Transcriber, chime as sound
        self.write, self.open, self.tell, self.chime = write or Transcriber().raw, open_, tell, chime or sound
        self._ear, self.ear = ear, None
        self.end, self._busy = threading.Event(), threading.Lock()
        self.low = wake.HEARD                    # higher than in the open panel: opening for nothing is worse than being called twice

    def piece(self, h) -> None:
        if h.pcm and h.score >= self.low and self._busy.acquire(blocking=False):
            threading.Thread(target=self.check, args=(h,), daemon=True).start()

    def check(self, h) -> bool:
        """The detector heard something like the name: whisper has the last word."""
        from . import wake
        from .voice import unloop
        try:
            rest = wake.opens(unloop(self.write(h.pcm)), h.score, lambda: unloop(self.write(h.pcm, wake.NAMES)))
            if rest is None or wake.STOP.match(rest) or wake.SLEEP.match(rest) or hands_free.panel_open():
                return False
            threading.Thread(target=self.chime, daemon=True).start()
            if self.ear is not None:
                self.ear.listen(False)
            unit = self.open()
            if not (self.tell(rest, lambda: running(unit)) if unit else self.tell(rest)):
                print("listener: the panel did not answer", flush=True)
            return True
        except Exception as exc:
            print(f"listener: {type(exc).__name__}: {exc}", flush=True)
            return False
        finally:
            self._busy.release()

    def settle(self) -> bool:
        """Listen, or not."""
        on = bool(hands_free.wanted()) and not hands_free.panel_open()
        if on and self.ear is None:
            from .ear import Cutter, Ear         # the sound models are loaded only when they are needed
            self.ear = (self._ear or (lambda: Ear(Cutter(self.piece), lambda why: print(f"listener: {why}", flush=True), echo_free=False)))()
        if self.ear is not None and not (on and self._busy.locked()):
            self.ear.listen(on)
        return on

    def run(self) -> None:
        while not self.end.wait(1.0):
            self.settle()
        if self.ear is not None:
            self.ear.close()


def main() -> int:
    x = Listener()
    for s in (signal.SIGTERM, signal.SIGINT):
        signal.signal(s, lambda *a: x.end.set())
    x.run()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
