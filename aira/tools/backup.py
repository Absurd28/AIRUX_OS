"""Code-read: "back up your memory to my USB stick". The copy is locked (aira/memory/backup.py)."""
from __future__ import annotations

import getpass
import os
from pathlib import Path

from ..memory import backup as B
from .base import Registry, Risk, S, Tool, ToolError, expand
from .match import squeeze
from .places import is_secret, placed

STICK = ("usb", "stick", "drive", "pen", "pendrive", "card", "disk", "flash")


def sticks() -> list[Path]:
    """Drives that are plugged in and may be written to."""
    found = []
    for base in (Path("/media") / getpass.getuser(), Path("/run/media") / getpass.getuser()):
        if base.is_dir():
            found += [p for p in sorted(base.iterdir()) if p.is_mount() and os.access(p, os.W_OK)]
    return found


def register(reg: Registry, vault) -> None:
    def places(to: str) -> list[Path]:
        to = to.strip()
        if not to or any(w in STICK for w in to.lower().replace("-", " ").split()):
            there = sticks()
            named = [p for p in there if to and squeeze(p.name) and squeeze(p.name) in squeeze(to)]
            return named or there
        return [expand(to if "/" in to else f"~/{to.capitalize() if to.lower() in ('documents', 'desktop', 'downloads') else to}")]

    def entities(a: dict) -> list:
        found = places(a.get("to", ""))
        if not found:
            return [("question", "I can't see a USB stick. Plug one in, or tell me a folder. Where should the copy go?", False)]
        if len(found) > 1:
            return [("which", ", ".join(p.name for p in found[:4]), False)]
        if is_secret(found[0]):
            return [("blocked", "that is a place for passwords or keys", False)]
        return [("folder", a.get("to") or found[0].name, found[0].is_dir())]

    def backup_memory(to: str = "") -> dict:
        found = places(to)
        if len(found) != 1:
            raise ToolError("I'm not sure where the copy should go")
        code, new = B.recovery_code(vault)
        try:
            r = B.make(vault, found[0], code)
        except OSError as exc:
            raise ToolError(f"I can't write the copy ({exc.strerror or exc})") from None
        return {**r, "code_shown": new}

    def readback(a: dict, r) -> tuple[bool, str]:
        p = Path(r["file"])
        try:
            ok = B.holds(p, B.recovery_code(vault)[0]) == r["items"]
        except (OSError, B.BadCode):
            ok = False
        n = r["items"]
        return ok, f"a locked copy of my memory, {n} item{'s' * (n != 1)}, is {placed(p.parent)}" if ok else "the copy can't be opened"

    def say(d: dict, command: str) -> str:
        if not d["code_shown"]:
            return ""
        return ("Your recovery code is on the screen. Write it down and keep it safe: without it nobody can open the copy, not even me on another PC.\n"
                f"Recovery code: {B.recovery_code(vault)[0]}")

    def risk(a: dict) -> set[Risk]:
        found = places(a.get("to", ""))
        return {Risk.WRITE} if found and all(p.is_relative_to(Path.home()) for p in found) else {Risk.SEND_OFF}

    def describe(a: dict) -> tuple[str, str]:
        p = places(a.get("to", ""))[0]
        return (f"put a locked copy of my memory {placed(p)}",) * 2

    reg.add(Tool("backup_memory", "assistant", "a locked copy of the memory", {"to": S("the folder or the USB stick")}, [], backup_memory, risk,
                 entities=entities, readback=readback, changes_state=True, describe=describe, say=say, code_only=True))

    reg.add(Tool("recovery_code", "assistant", "show the recovery code of the memory copies", {}, [],
                 lambda: {"there": vault.setting("recovery_code") is not None},
                 say=lambda d, c: f"It's on the screen.\nRecovery code: {vault.setting('recovery_code')}" if d["there"]
                 else "There is no recovery code yet. You get one with the first copy of my memory.", code_only=True))
