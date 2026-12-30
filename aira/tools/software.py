"""System agent: is a program in Debian's catalogue, which ones have an update, updating and removing one.

Installing stays install_package. Looking up reads the catalogue on this PC (apt), so nothing leaves it.
Updating and removing need a yes, one program at a time, and what AIRUX itself runs on is never removed.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess

from .base import Registry, Risk, S, Tool, ToolError, privileged, run
from .match import and_
from .system import PACKAGE_RE, _polkit_rules_present

AGENT = "system"
# removing any of these takes the desktop, the network, AIRA or the way to start the PC with it
KEEP = re.compile(r"^(?:aira|airux|airox|neox|phagos|linux-image|linux-base|grub|shim|systemd|dbus|sddm|plasma|kwin|kde-plasma|network-manager|"
                  r"pipewire|wireplumber|polkitd|packagekit|apt|dpkg|base-files|libc6|python3(?:$|\.|-minimal)|sudo|firmware-|initramfs|"
                  r"cryptsetup|bash|coreutils|login|passwd|chromium$)")
EVERY = re.compile(r"^\W*(?:everything|all(?: .*)?|every .*|them all|my (?:apps|programs|software|packages))\W*$", re.I)


def _lines(cmd: list[str], timeout: float = 40) -> list[str]:
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, env={**os.environ, "LC_ALL": "C"})
    return r.stdout.splitlines()


def details(name: str) -> dict | None:
    """What the catalogue says about this exact package."""
    if not PACKAGE_RE.match(name):
        return None
    f = {}
    for line in _lines(["apt-cache", "show", "--no-all-versions", name]):
        k, _, v = line.partition(": ")
        if k in ("Package", "Version", "Maintainer", "Description", "Description-en", "Installed-Size", "Homepage"):
            f.setdefault(k.removesuffix("-en"), v)
    if "Package" not in f:
        return None
    return {"name": f["Package"], "version": f.get("Version", ""), "about": f.get("Description", ""), "made_by": f.get("Homepage", ""),
            "installed_version": installed(name) or None}


def installed(name: str) -> str:
    r = subprocess.run(["dpkg-query", "-W", "-f=${db:Status-Abbrev}|${Version}", name], capture_output=True, text=True)
    status, _, version = r.stdout.partition("|")
    return version if r.returncode == 0 and status.startswith("ii") else ""


def _package(name: str) -> str:
    return re.sub(r"\s+", "-", name.strip().lower())


def search(name: str) -> list[dict]:
    """The package called that, else up to three whose names hold the words."""
    if exact := details(_package(name)):
        return [exact]
    words = re.findall(r"[a-z0-9+.]+", name.lower())
    if not words:
        return []
    names = [ln.split(" - ")[0] for ln in _lines(["apt-cache", "search", "--names-only", *words])]
    names = [n for n in names if not re.search(r"-(?:dev|doc|dbg|common|data|l10n.*|plugins?)$|^lib", n)]
    return [d for n in sorted(names, key=len)[:3] if (d := details(n))]


def updates() -> list[dict]:
    out = []
    for line in _lines(["apt", "list", "--upgradable"]):
        if m := re.match(r"([^/\s]+)/\S+ (\S+) \S+ \[upgradable from: ([^\]]+)\]", line):
            out.append({"name": m[1], "now": m[3], "new": m[2]})
    return out


def goes_too(name: str) -> list[str]:
    """Everything apt would take away together with it."""
    return [ln.split()[1] for ln in _lines(["apt-get", "-s", "remove", name]) if ln.startswith("Remv ")]


def software(action: str, name: str = "") -> dict:
    if action == "find":
        return {"asked_for": name, "in_the_catalogue": search(name)}
    if action == "list_updates":
        return {"updates": updates()}
    pkg = _package(name)
    if bad := [v for _, v, ok in _entities({"action": action, "name": name}) if not ok]:
        raise ToolError(bad[0])                   # looked at again: what the yes was for is what is done
    if action == "remove":
        cmd = ["pkcon", "remove", "--noninteractive", pkg], ["apt-get", "remove", "-y", pkg]
    else:
        cmd = ["pkcon", "update", "--noninteractive", pkg], ["apt-get", "install", "-y", "--only-upgrade", pkg]
    was = installed(pkg)
    run(cmd[0] if os.geteuid() != 0 and shutil.which("pkcon") and _polkit_rules_present() else privileged(cmd[1]), timeout=900)
    return {"package": pkg, "was_version": was}


def _entities(a: dict) -> list:
    act, name = a["action"], a.get("name", "").strip()
    if act == "list_updates":
        return []
    if not name:
        return [("question", "Which program do you mean?", False)]
    if act == "find":
        return []
    if EVERY.match(name):
        return [("question", f"I {act} one program at a time, so you can see each one. Which one first?", False)]
    pkg = _package(name)
    if not PACKAGE_RE.match(pkg) or not installed(pkg):
        return [("installed program", name, False)]
    if act == "update":
        return [("program", name, True)] if any(u["name"] == pkg for u in updates()) else \
            [("question", f"{pkg} has no update that I can see. Which program do you mean?", False)]
    kept = [n for n in goes_too(pkg) or [pkg] if KEEP.match(n)]
    if kept:
        return [("blocked", f"AIRUX needs {kept[0]}" + ("" if kept[0] == pkg else f", and removing {pkg} would take it away"), False)]
    return [("program", name, True)]


def _readback(a: dict, r) -> tuple[bool, str]:
    now = installed(r["package"])
    if a["action"] == "remove":
        return not now, f"{r['package']} is {'removed' if not now else 'still installed'}"
    ok = bool(now) and now != r["was_version"]
    return ok, f"{r['package']} is now version {now}" if ok else f"{r['package']} is still version {now}"


def _describe(a: dict) -> tuple[str, str]:
    act, pkg = a["action"], _package(a.get("name", ""))
    if act == "remove":
        others = [n for n in goes_too(pkg) if n != pkg]
        more = f"\nThis also removes {and_(others[:6])}" + (f" and {len(others) - 6} more" if len(others) > 6 else "") + "." if others else ""
        return f"remove {pkg} {installed(pkg)}{more}", f"remove {pkg}" + (f" and {len(others)} others that need it" if others else "")
    u = next((u for u in updates() if u["name"] == pkg), None)
    return (f"update {pkg}" + (f"\nfrom {u['now']} to {u['new']}" if u else ""), f"update {pkg}")


def _say(d: dict, command: str) -> str | None:
    if "updates" in d:
        names = [u["name"] for u in d["updates"]]
        if not names:
            return "Everything I can check is up to date."
        n = len(names)
        return f"{n} program{' has' if n == 1 else 's have'} an update: {and_(names) if n <= 6 else ', '.join(names[:6]) + f' and {n - 6} more'}."
    if "in_the_catalogue" in d:
        got = d["in_the_catalogue"]
        if not got:
            return f"I couldn't find {d['asked_for']} in Debian's catalogue."
        one = [f"{p['name']} {p['version']}, {p['about'][:1].lower()}{p['about'][1:]}" + (" (installed)" if p["installed_version"] else "") for p in got]
        return f"Yes, there is {one[0]}." if len(one) == 1 else f"I found {len(one)} that could be it: " + "; ".join(one) + "."
    return None


def register(reg: Registry) -> None:
    reg.add(Tool("software", AGENT, "programs in Debian's catalogue: find out whether one exists and what it is, list the updates there are, "
                 "update or remove one (to install, use install_package)",
                 {"action": S("what to do", enum=["find", "list_updates", "update", "remove"]), "name": S("the program's name")},
                 ["action"], software,
                 lambda a: {Risk.READ} if a.get("action") in ("find", "list_updates") else
                 {Risk.DELETE, Risk.ROOT} if a.get("action") == "remove" else {Risk.INSTALL, Risk.ROOT},
                 entities=_entities, readback=_readback, changes_state=lambda a: a.get("action") in ("update", "remove"),
                 describe=_describe, say=_say))
