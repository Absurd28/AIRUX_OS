#!/usr/bin/env python3
"""Runs inside AIRUX, in the user's own session, with AIRA's Python: every PC skill on the real desktop.

tests/phase10_check.py copies it into the VM. It calls the tools the way AIRA does (settle, entity check,
broker, read-back), says yes where a yes is needed, and prints one line per skill plus a JSON summary.
"""
from __future__ import annotations

import json
import subprocess
import sys
import time
import traceback
from pathlib import Path

from aira.broker import Broker
from aira.desk.client import desk
from aira.tools import control, programs, software
from aira.tools.base import Registry

results: dict[str, bool] = {}
reg = Registry()
programs.register(reg)
software.register(reg)
control.register(reg)
asked: list[str] = []


def confirm(agent, tool, args, risks) -> bool:
    asked.append(tool)
    return True


broker = Broker(reg, Path.home() / "phase10-actions.jsonl", confirm)


def do(tool: str, **args) -> tuple[bool, str, dict]:
    """(did it work, what the read-back or the refusal said, the data)"""
    t = reg.get(tool)
    if t.settle:
        args = t.settle(args)
    missing = [(k, v) for k, v, ok in (t.entities(args) if t.entities else []) if not ok]
    if missing:
        return False, f"refused: {missing}", {}
    if t.describe and t.needs_confirmation(args):
        print("    asks:", t.describe(args)[1])
    _, r = broker.execute(t.agent, tool, args)
    if not r.ok:
        return False, f"error: {r.error}", {}
    if t.mutates(args):
        ok, said = t.readback(args, r.data)
        return ok, said, r.data
    return True, (t.say(r.data, "") if t.say else "") or json.dumps(r.data)[:300], r.data


def check(name: str, ok: bool, detail: str = "") -> None:
    results[name] = bool(ok)
    print(f"{'ok  ' if ok else 'FAIL'} {name}: {detail}"[:600], flush=True)


def step(name: str, tool: str, want=lambda ok, said, data: ok, /, **args) -> dict:
    try:
        ok, said, data = do(tool, **args)
        check(name, want(ok, said, data), said)
        return data
    except Exception:
        check(name, False, traceback.format_exc()[-500:])
        return {}


def wait_for(app: str, seconds: float = 40) -> bool:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if control.of(app):
            return True
        time.sleep(1)
    return False


def launch(*cmd: str) -> subprocess.Popen:
    return subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)


def main() -> int:
    note = Path.home() / "phase10-note.txt"
    note.write_text("")
    step("windows_list", "window", action="list")
    launch("kate", str(note))
    launch("dolphin", str(Path.home()))
    launch("konsole")
    check("apps_open", wait_for("Kate") and wait_for("Dolphin") and wait_for("Konsole"), str([w.app for w in desk.windows()]))
    time.sleep(3)
    for act in ("maximize", "restore", "left", "right", "minimize", "switch_to"):
        step(f"window_{act}", "window", action=act, app="dolphin")
    step("window_unknown", "window", lambda ok, said, d: not ok and "Firefox" in said, action="maximize", app="Firefox")
    step("window_everything", "window", action="minimize", app="everything")
    step("window_back", "window", action="switch_to", app="kate")

    step("read_app", "in_app", action="read", app="kate")
    text = "Hello from AIRA, it works: 42% & more"
    step("type", "in_app", action="type", app="kate", text=text)
    step("type_second_line", "in_app", action="type", app="kate", text="\nsecond line")
    step("press", "in_app", action="press", app="kate", text="Save")
    time.sleep(1)
    check("typed_and_saved", note.read_text().strip() == f"{text}\nsecond line", repr(note.read_text()))
    refused = lambda ok, said, d: not ok and "refused" in said
    step("never_terminal", "in_app", refused, action="type", app="konsole", text="ls")
    step("button_missing", "in_app", refused, action="press", app="kate", text="Fly to the moon")
    step("close", "window", action="close", app="dolphin")
    launch("kcalc")                       # no text field: typed through KDE's keyboard portal
    if wait_for("KCalc"):
        time.sleep(2)
        do("in_app", action="type", app="kcalc", text="12+30")
        data = do("in_app", action="read", app="kcalc")[2]
        check("type_by_keyboard", "42" in data.get("text", "") or "12+30" in data.get("text", ""), data.get("text", "")[:80])
        step("close_kcalc", "window", action="close", app="kcalc")
    step("stop_program", "programs", action="stop", name="konsole")
    step("window_close_kate", "window", action="close", app="kate")

    v = step("volume_get", "controls", action="get_volume")
    step("volume_set", "controls", action="set_volume", level=35)
    step("volume_up", "controls", lambda ok, said, d: ok and d.get("volume") == 45, action="change_volume", level=10)
    step("mute", "controls", action="mute")
    step("unmute", "controls", action="unmute")
    if v:
        step("volume_back", "controls", action="set_volume", level=min(100, v["volume"]))
    # a VM has no backlight: then the answer has to say so
    step("brightness", "controls", lambda ok, said, d: ok or "brightness" in said, action="get_brightness")
    step("nothing_playing", "controls", lambda ok, said, d: "Nothing is playing" in said, action="what_is_playing")
    step("most_memory", "programs", action="most_memory")
    step("most_processor", "programs", action="most_processor")
    step("protected", "programs", refused, action="stop", name="plasmashell")
    on = step("startup_list", "programs", action="startup_list").get("start_by_themselves", [])
    if on:
        step("startup_off", "programs", action="startup_off", name=on[0])
        step("startup_on", "programs", action="startup_on", name=on[0])
    step("software_find", "software", action="find", name="htop")
    step("software_updates", "software", action="list_updates")
    step("software_keep", "software", refused, action="remove", name="plasma-desktop")
    step("software_missing", "software", refused, action="remove", name="photoshop")
    step("lock", "controls", action="lock")
    note.unlink()
    print("asked before:", sorted(set(asked)))
    print("PHASE10 " + json.dumps(results))
    return 0 if all(results.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
