"""Whether AIRA may listen for her name. It is the user's choice, and off until they make it; everything is heard and forgotten on this machine."""
from __future__ import annotations

import fcntl
import os
import time
from pathlib import Path


def folder() -> Path:
    return Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local" / "state")) / "aira"


def wanted() -> bool | None:
    """None: never asked."""
    try:
        return (folder() / "hands-free").read_text("utf-8").strip() == "on"
    except OSError:
        return None


def want(on: bool) -> None:
    folder().mkdir(parents=True, exist_ok=True)
    (folder() / "hands-free").write_text("on\n" if on else "off\n", "utf-8")


# The open panel has the microphone; the listener has it only while no panel is open.
def hold_panel():
    """Kept by the panel for as long as it runs."""
    folder().mkdir(parents=True, exist_ok=True)
    f = (folder() / "shell.lock").open("w")
    for _ in range(50):                    # the listener may be looking (panel_open) at this very moment
        try:
            fcntl.flock(f, fcntl.LOCK_SH | fcntl.LOCK_NB)
            break
        except OSError:
            time.sleep(0.02)
    return f


def panel_open() -> bool:
    try:
        with (folder() / "shell.lock").open("r") as f:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return False
    except FileNotFoundError:
        return False
    except OSError:
        return True
