"""Volume, brightness, music and power: what AIRA's `controls` tool and AIROX Connect both use."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import time

from .base import ToolError

MEDIA = {"play_pause": ["playerctl", "play-pause"], "next": ["playerctl", "next"],
         "previous": ["playerctl", "previous"], "stop": ["playerctl", "stop"], "play": ["playerctl", "play"], "pause": ["playerctl", "pause"]}


def volume() -> dict:
    r = subprocess.run(["wpctl", "get-volume", "@DEFAULT_AUDIO_SINK@"], capture_output=True, text=True, timeout=5)
    m = re.search(r"Volume:\s*([0-9.]+)", r.stdout)
    if not m:
        raise ToolError("the sound system did not answer (wpctl)")
    return {"volume": round(float(m.group(1)) * 100), "muted": "MUTED" in r.stdout}


def media(action: str, level: int | None = None) -> dict:
    if action in MEDIA:
        if not shutil.which("playerctl"):
            raise ToolError("playerctl is not installed")
        r = subprocess.run(MEDIA[action], capture_output=True, text=True, timeout=5)
        if r.returncode != 0:
            raise ToolError((r.stderr or r.stdout).strip() or "no music or video player is running")
        time.sleep(0.2)
        st = subprocess.run(["playerctl", "metadata", "--format", "{{status}}|{{artist}}|{{title}}"],
                            capture_output=True, text=True, timeout=5).stdout.strip().split("|")
        return {"status": st[0] if st else "", "artist": st[1] if len(st) > 1 else "",
                "title": st[2] if len(st) > 2 else "", "verified": True}
    before = volume()
    sink = "@DEFAULT_AUDIO_SINK@"
    if action not in ("volume_up", "volume_down", "mute", "set_volume"):
        raise ToolError(f"unknown media action {action}")
    if action == "mute":
        subprocess.run(["wpctl", "set-mute", sink, "toggle"], capture_output=True, timeout=5)
        after = volume()
    else:
        # absolute targets: a relative 5 % step can be rounded back to the same value by a hardware mixer,
        # so step further (10 %, 15 %) until the read-back moves
        steps = [max(0, min(100, level or 0))] if action == "set_volume" else [
            before["volume"] + (d if action == "volume_up" else -d) for d in (5, 10, 15)]
        for target in steps:
            target = max(0, min(100, target))
            subprocess.run(["wpctl", "set-volume", "-l", "1.0", sink, f"{target / 100:.2f}"], capture_output=True, timeout=5)
            after = volume()
            if action == "set_volume" or after["volume"] != before["volume"] or target in (0, 100):
                break
    want_ok = {"volume_up": after["volume"] >= before["volume"], "volume_down": after["volume"] <= before["volume"],
               "mute": after["muted"] != before["muted"],
               "set_volume": abs(after["volume"] - max(0, min(100, level or 0))) <= 1}[action]
    return {**after, "verified": want_ok}


def session() -> str:
    """The user's session on the screen. A program started as a user service has no session of its own."""
    if sid := os.environ.get("XDG_SESSION_ID"):
        return sid
    r = subprocess.run(["loginctl", "show-user", str(os.getuid()), "-p", "Display", "--value"], capture_output=True, text=True, timeout=5)
    return r.stdout.strip() or "auto"


def locked() -> bool:
    """The screen is locked: whoever speaks now may be anybody."""
    try:
        return subprocess.run(["loginctl", "show-session", session(), "-p", "LockedHint", "--value"], capture_output=True, text=True, timeout=5).stdout.strip() == "yes"
    except (OSError, subprocess.TimeoutExpired):
        return True


def power(action: str) -> dict:
    cmd = {"lock": ["loginctl", "lock-session", session()], "sleep": ["systemctl", "suspend"],
           "restart": ["systemctl", "reboot"], "shutdown": ["systemctl", "poweroff"]}.get(action)
    if cmd is None:
        raise ToolError(f"unknown power action {action}")
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=20)
    if r.returncode != 0:
        raise ToolError((r.stderr or r.stdout).strip()[-300:] or f"{action} failed")
    if action == "lock":
        s, end = "", time.monotonic() + 6          # the lock screen has to start first
        while s != "yes" and time.monotonic() < end:
            time.sleep(0.3)
            s = subprocess.run(["loginctl", "show-session", session(), "-p", "LockedHint",
                                "--value"], capture_output=True, text=True, timeout=5).stdout.strip()
        return {"action": action, "verified": s == "yes", "detail": "the PC is locked" if s == "yes" else
                "the lock was asked for, but the session does not report locked"}
    return {"action": action, "verified": True, "detail": f"{action} started"}


# ------------------------------------------------------------------ brightness (KDE's power management)

BRIGHTNESS = ["busctl", "--user", "--json=short", "call", "org.kde.Solid.PowerManagement",
              "/org/kde/Solid/PowerManagement/Actions/BrightnessControl",
              "org.kde.Solid.PowerManagement.Actions.BrightnessControl"]


def _brightness(*args: str) -> int | None:
    try:
        r = subprocess.run([*BRIGHTNESS, *args], capture_output=True, text=True, timeout=5)
        data = json.loads(r.stdout)["data"] if r.returncode == 0 and r.stdout.strip() else []
    except (OSError, subprocess.TimeoutExpired, ValueError, KeyError):
        return None
    return int(data[0]) if data else None


def brightness(level: int | None = None) -> dict:
    """The screen's brightness in percent; with a level, set it first. A screen that is off at 0% stays at 1%."""
    most = _brightness("brightnessMax")
    if not most:
        raise ToolError("this screen doesn't let me change its brightness")
    if level is not None:
        _brightness("setBrightness", "i", str(max(round(most * level / 100), 1)))
        time.sleep(0.4)                      # KDE fades to it
    now = _brightness("brightness")
    if now is None:
        raise ToolError("the screen did not say how bright it is")
    return {"brightness": round(100 * now / most)}


# ------------------------------------------------------------------ what is playing

def playing() -> dict:
    if not shutil.which("playerctl"):
        raise ToolError("playerctl is not installed")
    r = subprocess.run(["playerctl", "metadata", "--format", "{{playerName}}\t{{status}}\t{{artist}}\t{{title}}"],
                       capture_output=True, text=True, timeout=5)
    parts = (r.stdout.strip("\n").split("\t") + [""] * 4)[:4] if r.returncode == 0 else [""] * 4
    return dict(zip(("player", "status", "artist", "title"), parts))
