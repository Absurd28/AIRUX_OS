"""Things the user asked AIRA to watch: a download, a program, a file that has to appear.

Everything is looked at by code, never judged by the model, and each is told once. What can't be known is said: a
download that is gone without its file, a program that ended without saying how. The list lives in the vault: the tool
adds to it, the reminder daemon does the looking.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import time
from pathlib import Path

import psutil

from .memory.vault import Vault, iso
from .tools.places import placed

PARTIAL = (".crdownload", ".part", ".partial", ".opdownload", ".download")
MOVING = 600.0                       # a half-finished file nobody wrote to for this long is a leftover, not a running download
STUCK = 300.0                        # a download that has not grown for this long: said once
MOST, DAYS = 10, 7


def places() -> list[Path]:
    return [Path.home() / d for d in ("Desktop", "Documents", "Downloads")]


def _files(folder: Path) -> list[Path]:
    try:
        return [p for p in folder.iterdir() if p.is_file()]
    except OSError:
        return []


def running_downloads() -> list[Path]:
    """The half-finished files in Downloads that are being written, newest first."""
    found = []
    for p in _files(Path.home() / "Downloads"):
        if p.name.lower().endswith(PARTIAL):
            try:
                found.append((p.stat().st_mtime, p))
            except OSError:
                pass
    return [p for t, p in sorted(found, reverse=True) if time.time() - t < MOVING]


# ---------------- the list ----------------

def waiting(vault: Vault) -> list[dict]:
    with vault._lock:
        rows = vault.db.execute("SELECT id, since, data FROM watches ORDER BY id").fetchall()
    return [json.loads(d) | {"id": i, "since": s} for i, s, d in rows]


def _add(vault: Vault, job: dict) -> dict:
    same = next((j for j in waiting(vault) if all(j.get(k) == job.get(k) for k in ("kind", "name", "path", "pids"))), None)
    if same:
        return same
    with vault._lock:
        iid = vault.db.execute("INSERT INTO watches(since, data) VALUES (?,?)", (iso(vault.clock()), json.dumps(job))).lastrowid
        vault.db.commit()
    return job | {"id": iid}


def _keep(vault: Vault, job: dict) -> None:
    with vault._lock:
        vault.db.execute("UPDATE watches SET data=? WHERE id=?", (json.dumps({k: v for k, v in job.items() if k not in ("id", "since")}), job["id"]))
        vault.db.commit()


def drop(vault: Vault, ids: list[int]) -> None:
    with vault._lock:
        vault.db.executemany("DELETE FROM watches WHERE id=?", [(i,) for i in ids])
        vault.db.commit()


def download(vault: Vault, p: Path) -> dict:
    s, name = p.stat(), p.name[:-len(p.suffix)]
    return _add(vault, {"kind": "download", "name": "" if name.lower().startswith("unconfirmed") else name, "path": str(p), "file": s.st_ino,
                        "size": s.st_size, "grew": time.time()})


def program(vault: Vault, name: str, procs: list[psutil.Process]) -> dict:
    return _add(vault, {"kind": "program", "name": name, "pids": sorted([p.pid, p.create_time()] for p in procs)})


def file(vault: Vault, name: str, folders: list[Path]) -> dict:
    return _add(vault, {"kind": "file", "name": name, "path": [str(f) for f in folders], "size": -1})


def what(j: dict) -> str:
    if j["kind"] == "download":
        return f"the download {j['name']}" if j["name"] else "your download"
    return f"for {j['name']} to close" if j["kind"] == "program" else f"for {j['name']} to appear"


# ---------------- looking ----------------

def look(vault: Vault) -> list[tuple[dict, str]]:
    """What there is to tell now: (the job, what to say). A job that is over leaves the list."""
    told = []
    for j in waiting(vault):
        before = json.dumps(j)
        line = {"download": _download, "program": _program, "file": _file}[j["kind"]](j)
        if line is None and vault.clock() - dt.datetime.fromisoformat(j["since"]) > dt.timedelta(days=DAYS):
            line = f"I've watched {what(j)} for a week and nothing happened, so I stopped."
        if line:
            drop(vault, [j["id"]])
            told.append((j, line))
            continue
        if note := j.pop("tell", None):
            told.append((j, note))
        if json.dumps(j) != before:
            _keep(vault, j)
    return told


def _download(j: dict) -> str | None:
    p, now = Path(j["path"]), time.time()
    try:
        s = p.stat()
        if s.st_ino == j["file"]:
            if s.st_size != j["size"]:
                j.update(size=s.st_size, grew=now, stuck=False)
            elif now - j["grew"] > STUCK and not j.get("stuck"):
                w = what(j)
                j.update(stuck=True, tell=f"{w[:1].upper()}{w[1:]} hasn't grown for {STUCK / 60:.0f} minutes. It may be paused or stuck. I'll keep watching.")
            j["gone"] = 0
            return None
    except OSError:
        pass
    for q in _files(p.parent):                                       # the browser renames it, and the file keeps its number
        try:
            if q.stat().st_ino == j["file"] and not q.name.lower().endswith(PARTIAL):
                return f"Your download is finished: {q.name} is {placed(q.parent)}."
        except OSError:
            continue
    done = p.with_name(j["name"]) if j["name"] else None             # Firefox writes into a second file and swaps them
    if done and done.is_file() and done.stat().st_size >= j["size"] > 0:
        return f"Your download is finished: {done.name} is {placed(done.parent)}."
    j["gone"] = j.get("gone", 0) + 1
    if j["gone"] < 3:                                                # between two names for a moment
        return None
    called = f"The download {j['name']}" if j["name"] else "Your download"
    return f"{called} is gone, and I can't find the finished file. It was probably cancelled or moved, so I can't tell whether it finished."


def _program(j: dict) -> str | None:
    for pid, started in j["pids"]:
        try:
            q = psutil.Process(pid)
            if q.create_time() == started and q.status() != psutil.STATUS_ZOMBIE:
                return None
        except psutil.Error:
            pass
    return f"{j['name']} has closed. I can't tell whether it ended well."


def _file(j: dict) -> str | None:
    for folder in map(Path, j["path"]):
        p = folder / j["name"]
        try:
            size = os.stat(p).st_size
        except OSError:
            continue
        if size == j["size"]:                                        # it has stopped growing
            return f"{p.name} is there now, {placed(p.parent)}." + (" It is empty." if size == 0 else "")
        j["size"] = size
        return None
    j["size"] = -1
    return None
