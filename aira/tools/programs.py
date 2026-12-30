"""System agent: volume, brightness, music, power; running programs; apps that start with the desktop."""
from __future__ import annotations

import os
import re
import time

import psutil

from .. import autostart, music
from . import levels
from .base import I, Registry, Risk, S, Tool, ToolError
from .match import and_, match, which

AGENT = "system"

# ------------------------------------------------------------------ levels, music and power

READS = {"get_volume", "get_brightness", "what_is_playing"}
POWER = {"lock": "lock", "sleep": "sleep", "restart": "restart", "shut_down": "shutdown"}
MUSIC = {"play": "Playing", "pause": "Paused", "next": "", "previous": ""}
CONTROLS = ["get_volume", "set_volume", "change_volume", "mute", "unmute", "get_brightness", "set_brightness", "change_brightness",
            "play", "pause", "next", "previous", "what_is_playing", *POWER]


def _level(action: str, level: int | None) -> int:
    if level is None:
        raise ToolError("no level was given")
    return level


def _song(p: dict) -> tuple[str, str]:
    return p["title"], p["artist"]


def _player(ready, seconds: float = 3) -> dict:
    """What the player says, once it is ready or the time is over: players take a moment."""
    end = time.monotonic() + seconds
    while not ready(now := levels.playing()) and time.monotonic() < end:
        time.sleep(0.2)
    return now


def controls(action: str, level: int | None = None) -> dict:
    if action in POWER:
        return levels.power(POWER[action])
    if action in MUSIC:
        before = levels.playing()
        if not before["player"]:
            raise ToolError("no music or video player is open that I can control")
        if action == "pause" and before["status"] != "Playing":
            return {"before": before, "after": before}         # nothing plays: pressing could start it
        if before["status"] != MUSIC[action]:                  # already so: nothing to press
            try:
                levels.media(action)
            except ToolError as exc:
                if action not in ("next", "previous"):
                    raise
                if action == "previous" or music.another() is None:      # the end of what the player has
                    raise ToolError(f"there is no {'other' if action == 'next' else 'earlier'} song in the player") from exc
        after = _player(lambda p: p["status"] == MUSIC[action] if MUSIC[action] else _song(p) != _song(before))
        if not MUSIC[action] and _song(after) != _song(before) and after["status"] != "Playing":
            levels.media("play")                               # a player that had stopped goes to the next song without playing it
            after = _player(lambda p: p["status"] == "Playing")
        return {"before": before, "after": after}
    if action == "what_is_playing":
        return levels.playing()
    what = "brightness" if "brightness" in action else "volume"
    now = levels.brightness() if what == "brightness" else levels.volume()
    if action.startswith("get_"):
        return now
    if action in ("mute", "unmute"):
        if now["muted"] != (action == "mute"):
            now = levels.media("mute")
        return {**now, "target": None}
    want = _level(action, level)
    target = max(0, min(100, now[what] + want if action.startswith("change_") else want))
    if what == "brightness":
        return {**levels.brightness(target), "target": target}
    if now["muted"] and target:
        levels.media("mute")
    return {**levels.media("set_volume", target), "target": target}


def _controls_entities(a: dict) -> list:
    act, level = a["action"], a.get("level")
    if act.startswith(("set_", "change_")):
        what = act.split("_")[1]
        if level is None:
            return [("question", f"What should I set the {what} to?", False)]
        if act.startswith("set_") and not 0 <= level <= 100:
            return [("question", f"100% is the most. Should I set the {what} to 100%?" if level > 100 else f"What should I set the {what} to?", False)]
    return []


def _controls_readback(a: dict, r) -> tuple[bool, str]:
    act = a["action"]
    if act in POWER:
        return bool(r["verified"]), r["detail"] if act == "lock" else f"the PC was asked to {act.replace('_', ' ')}"
    if act in MUSIC:
        now, before = levels.playing(), r["before"]
        song = f"{now['title']}{' by ' + now['artist'] if now['artist'] else ''}" or "it"
        if act == "pause" and now["status"] not in ("Playing", "Paused"):
            return True, "nothing is playing"
        if MUSIC[act]:
            ok = now["status"] == MUSIC[act]
            return ok, f"{song} is {'playing' if act == 'play' else 'paused'}" if ok else f"{now['player'] or 'the player'} did not {act}"
        if _song(now) == _song(before):
            return False, "the player is still at the same song"
        ok = now["status"] == "Playing"
        return ok, f"{song} is playing" if ok else f"the player went to {song}, but it isn't playing"
    if act in ("mute", "unmute"):
        now = levels.volume()
        return now["muted"] == (act == "mute"), f"the sound is {'muted' if now['muted'] else 'on'}, at {now['volume']}%"
    what = "brightness" if "brightness" in act else "volume"
    now = levels.brightness()["brightness"] if what == "brightness" else levels.volume()["volume"]
    return abs(now - r["target"]) <= 2, f"the {what} is {now}%"


def _controls_say(d: dict, command: str) -> str | None:
    if "brightness" in d and "target" not in d:
        return f"The brightness is {d['brightness']}%."
    if "volume" in d and "target" not in d:
        return f"The volume is {d['volume']}%" + (", but it's muted." if d["muted"] else ".")
    if "title" in d:
        song = f"{d['title']}{' by ' + d['artist'] if d['artist'] else ''}"
        return "Nothing is playing right now." if not d["title"] else f"That's {song}, in {d['player']}." if d["status"] == "Playing" \
            else f"Nothing right now. {d['player']} is paused at {song}."
    return None


def _controls_describe(a: dict) -> tuple[str, str]:
    act, words = a["action"], a["action"].replace("_", " ")
    if act in ("restart", "shut_down"):
        return f"{words} this PC\nAnything not saved is lost.", f"{words} this PC. Anything not saved is lost"
    if act in POWER:
        return ({"lock": "lock this PC", "sleep": "put this PC to sleep"}[act],) * 2
    return (words + (f" to {a['level']}%" if act.startswith("set_") and "level" in a else ""),) * 2


# ------------------------------------------------------------------ running programs

# what the desktop, the sound or AIRA herself needs: stopping one of these takes the session with it
PROTECTED = re.compile(r"^(?:systemd.*|init|dbus.*|kwin.*|plasma.*|ksmserver|kded\d?|sddm.*|xwayland|pipewire.*|wireplumber|polkit.*|"
                       r"aira.*|airox-connect.*|llama-server|whisper.*|networkmanager|phagos.*|login|agetty)$", re.I)
PROGRAM_ACTIONS = ["most_memory", "most_processor", "stop", "startup_list", "startup_on", "startup_off"]


def _program_name(p: psutil.Process) -> str:
    """"python3 train.py" is train.py to its user; everything else is its executable."""
    name = p.info["name"] or ""
    if re.match(r"(?:python|node|java|perl|ruby|bash|sh)[\d.]*$", name):
        script = next((os.path.basename(x) for x in (p.info["cmdline"] or [])[1:] if not x.startswith("-")), "")
        return script or name
    return name


def running(busy: bool = False) -> dict[str, list[psutil.Process]]:
    """Running programs, each with its processes. busy: measure the processor for half a second first."""
    ps = list(psutil.process_iter(["pid", "name", "cmdline", "uids", "memory_info", "ppid"]))
    if busy:
        for p in ps:
            try:
                p.cpu_percent()
            except psutil.Error:
                pass
        time.sleep(0.5)
    out: dict[str, list[psutil.Process]] = {}
    for p in ps:
        if p.info["cmdline"]:                     # kernel threads have none
            out.setdefault(_program_name(p), []).append(p)
    return out


def _mine(found: dict[str, list[psutil.Process]]) -> dict[str, list[psutil.Process]]:
    me = os.getuid()
    own = {n: [p for p in ps if p.info["uids"] and p.info["uids"].real == me and p.pid != os.getpid()] for n, ps in found.items()}
    return {n: ps for n, ps in own.items() if ps}


def _meant(name: str) -> tuple[str, list[psutil.Process]]:
    """The one running program that was named: by its own name, or by the app name on its window."""
    found = _mine(running())
    hits = match(name, list(found))
    if len(hits) != 1:
        try:
            from .control import of
            pids = {w.pid for w in of(name)}
        except ToolError:
            pids = set()
        hits = [n for n, ps in found.items() if any(p.pid in pids for p in ps)] or hits
    return (hits[0], found[hits[0]]) if len(hits) == 1 else ("", [])


def _startup_apps() -> list[dict]:
    return [e for e in autostart.entries() if not e["part"]]


def _startup(name: str) -> dict | None:
    found = _startup_apps()
    hits = match(name, [e["name"] for e in found])
    return next((e for e in found if e["name"] == hits[0]), None) if len(hits) == 1 else None


def programs(action: str, name: str = "") -> dict:
    if action in ("most_memory", "most_processor"):
        busy, rows = action == "most_processor", []
        for n, ps in running(busy).items():
            cpu = mem = 0.0
            for p in ps:
                try:
                    cpu += p.cpu_percent() if busy else 0
                    mem += p.info["memory_info"].rss if p.info["memory_info"] else 0
                except psutil.Error:
                    pass
            rows.append({"program": n, "processor_percent": round(cpu / (psutil.cpu_count() or 1), 1)} if busy
                        else {"program": n, "memory_mib": round(mem / 2**20)})
        key = "processor_percent" if busy else "memory_mib"
        return {"programs": [r for r in sorted(rows, key=lambda r: -r[key])[:5] if r[key] > 0]}
    if action == "startup_list":
        found = _startup_apps()
        return {"start_by_themselves": [e["name"] for e in found if e["enabled"]], "turned_off": [e["name"] for e in found if not e["enabled"]]}
    if action in ("startup_on", "startup_off"):
        e = _startup(name)
        if e is None:
            raise ToolError(f"no single startup app called {name!r}")
        autostart.set_enabled(e["id"], action == "startup_on")
        return {"app": e["name"]}
    called, ps = _meant(name)
    if not ps:
        raise ToolError(f"no single running program called {name!r}")
    if PROTECTED.match(called):
        raise ToolError(f"{called} keeps the desktop or me running")
    asked = []
    for p in ps:
        try:
            p.terminate()
            asked.append(p)
        except psutil.Error:
            pass
    _, left = psutil.wait_procs(asked, timeout=4)
    for p in left:                                # it did not end when asked nicely
        try:
            p.kill()
        except psutil.Error:
            pass
    return {"program": called, "pids": [p.pid for p in asked]}


def _programs_entities(a: dict) -> list:
    act, name = a["action"], a.get("name", "").strip()
    if act in ("most_memory", "most_processor", "startup_list"):
        return []
    if not name:
        return [("question", "Which program should I stop?" if act == "stop" else f"Which one should I turn {act[8:]}?", False)]
    if act != "stop":
        found = _startup_apps()
        known = which("startup app", name, [e["name"] for e in found])
        if known[0][2] and act == "startup_off" and re.search(r"phagos|antivirus|firewall", _startup(name)["name"], re.I):
            return [("blocked", f"{_startup(name)['name']} protects this PC", False)]
        return known
    called, ps = _meant(name)
    if ps:
        return [("blocked", f"{called} keeps the desktop or me running", False)] if PROTECTED.match(called) else [("running program", name, True)]
    others = match(name, list(running()))
    if len(others) == 1:
        return [("blocked", f"{others[0]} belongs to the system or to another user", False)]
    return which("running program", name, list(_mine(running())))


def _programs_readback(a: dict, r) -> tuple[bool, str]:
    if a["action"] == "stop":
        psutil.wait_procs([psutil.Process(p) for p in r["pids"] if psutil.pid_exists(p)], timeout=3)
        gone = not any(_alive(p) for p in r["pids"])
        return gone and bool(r["pids"]), f"{r['program']} is stopped" if gone and r["pids"] else f"{r['program']} is still running"
    on, e = a["action"] == "startup_on", _startup(r["app"])
    ok = e is not None and e["enabled"] == on
    return ok, f"{r['app']} will {'' if on else 'no longer '}start by itself" if ok else f"{r['app']} is as it was"


def _alive(pid: int) -> bool:
    try:
        return psutil.Process(pid).status() != psutil.STATUS_ZOMBIE
    except psutil.Error:
        return False


def _programs_describe(a: dict) -> tuple[str, str]:
    name = a.get("name", "")
    if a["action"] == "stop":
        called, ps = _meant(name)
        n = f" ({len(ps)} processes)" if len(ps) > 1 else ""
        return f"force {called or name} to stop{n}\nUnsaved work in it is lost.", f"force {called or name} to stop. Anything unsaved in it is lost"
    return (f"let {name} start by itself" if a["action"] == "startup_on" else f"stop {name} from starting by itself",) * 2


def _programs_say(d: dict, command: str) -> str | None:
    if "programs" in d:
        if not d["programs"]:
            return "Nothing is using much right now."
        memory = "memory_mib" in d["programs"][0]
        rows = [f"{p['program']} with " + (f"{p['memory_mib']} MiB" if memory else f"{p['processor_percent']}%") for p in d["programs"][:4]]
        return f"{rows[0]} uses the most {'memory' if memory else 'processor time'}" + (f". Then {and_(rows[1:])}." if rows[1:] else ".")
    if "start_by_themselves" in d:
        on = d["start_by_themselves"]
        return f"These start by themselves: {and_(on)}." if on else "No apps start by themselves."
    return None


def _programs_settle(a: dict) -> dict:
    if a["action"].startswith("startup_") and a.get("name") and (e := _startup(a["name"])):
        return {**a, "name": e["name"]}
    return a


def register(reg: Registry) -> None:
    reg.add(Tool("controls", AGENT, "speaker volume, screen brightness, music and video (play, pause, next, previous, what is playing), and "
                 "lock, sleep, restart or shut down this PC",
                 {"action": S("what to do", enum=CONTROLS), "level": I("percent for set_; for change_ how much, negative is down", -100, 1000)},
                 ["action"], controls,
                 lambda a: {Risk.READ} if a.get("action") in READS else {Risk.STOP} if a.get("action") in ("sleep", "restart", "shut_down") else {Risk.WRITE},
                 entities=_controls_entities, readback=_controls_readback, changes_state=lambda a: a.get("action") not in READS,
                 describe=_controls_describe, say=_controls_say, untrusted=lambda d: "title" in d or "after" in d))
    reg.add(Tool("programs", AGENT, "running programs: which use the most memory or processor, force a stuck one to stop; and apps that "
                 "start by themselves at login: list them, turn one on or off",
                 {"action": S("what to do", enum=PROGRAM_ACTIONS), "name": S("the program's name, for stop, startup_on and startup_off")},
                 ["action"], programs,
                 lambda a: {Risk.STOP} if a.get("action") == "stop" else {Risk.EXEC} if a.get("action") in ("startup_on", "startup_off") else {Risk.READ},
                 entities=_programs_entities, readback=_programs_readback,
                 changes_state=lambda a: a.get("action") in ("stop", "startup_on", "startup_off"), describe=_programs_describe,
                 say=_programs_say, settle=_programs_settle))
