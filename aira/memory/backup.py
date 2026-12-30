"""A locked copy of AIRA's memory, in a folder or on a USB stick the user picks. Never anywhere by itself.

The copy is a SQLCipher file with its own key: a recovery code of 25 letters and digits. The code is kept in the vault, shown on the
screen and never spoken; with it, the copy can be read on another PC:  aira --restore-memory <file>
"""
from __future__ import annotations

import json
import os
import secrets
import sqlite3
from pathlib import Path

import sqlcipher3

from .vault import Vault, iso

LETTERS = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"          # nothing that looks like something else
KEPT = ("profile", "schedule", "episode", "note")
SETTINGS = ("voice", "spellings", "quota_bytes")


class BadCode(Exception):
    pass


def recovery_code(vault: Vault) -> tuple[str, bool]:
    """(the code, whether it was made just now)."""
    if code := vault.setting("recovery_code"):
        return code, False
    code = "-".join("".join(secrets.choice(LETTERS) for _ in range(5)) for _ in range(5))
    vault.set_setting("recovery_code", code)
    return code, True


def _open(path: Path, code: str):
    db = sqlcipher3.connect(str(path))
    key = "".join(c for c in code.upper() if c in LETTERS)
    db.execute(f"PRAGMA key = '{key}'")
    return db


def make(vault: Vault, folder: Path, code: str) -> dict:
    """Written under another name first, read back, and only then put in place."""
    now = vault.clock()
    dest = folder / f"AIRA memory {now:%Y-%m-%d}.aira"
    half = dest.with_name(dest.name + ".new")
    half.unlink(missing_ok=True)
    rows = [(i.kind, i.text, i.created, i.event_time, i.importance, json.dumps(i.meta)) for k in KEPT for i in vault.by_kind(k)]
    db = _open(half, code)
    try:
        db.execute("CREATE TABLE items(kind TEXT, text TEXT, created TEXT, event_time TEXT, importance REAL, meta TEXT)")
        db.execute("CREATE TABLE settings(key TEXT, value TEXT)")
        db.executemany("INSERT INTO items VALUES (?,?,?,?,?,?)", rows)
        db.executemany("INSERT INTO settings VALUES (?,?)", [("made", iso(now)), *((k, v) for k in SETTINGS if (v := vault.setting(k)))])
        db.commit()
    except Exception:
        db.close()
        half.unlink(missing_ok=True)
        raise
    db.close()
    os.chmod(half, 0o600)
    with half.open("rb") as f:
        os.fsync(f.fileno())
    if holds(half, code) != len(rows):
        half.unlink()
        raise OSError("the copy could not be read back")
    os.replace(half, dest)
    return {"file": str(dest), "items": len(rows)}


def holds(path: Path, code: str) -> int:
    """How many items a copy has. BadCode if the code does not open it."""
    if not Path(path).is_file():
        raise FileNotFoundError(path)
    db = _open(Path(path), code)
    try:
        return db.execute("SELECT count(*) FROM items").fetchone()[0]
    except (sqlcipher3.DatabaseError, sqlite3.DatabaseError):
        raise BadCode("the code does not open this file, or the file is damaged") from None
    finally:
        db.close()


def restore(vault: Vault, path: Path, code: str) -> dict:
    """Adds what is not there yet; nothing AIRA knows now is replaced."""
    total = holds(path, code)
    db = _open(Path(path), code)
    try:
        rows = db.execute("SELECT kind, text, created, event_time, importance, meta FROM items").fetchall()
        settings = dict(db.execute("SELECT key, value FROM settings").fetchall())
    finally:
        db.close()
    there = {(i.kind, i.text, i.event_time) for k in KEPT for i in vault.by_kind(k)}
    added = 0
    for kind, text, created, event_time, importance, meta in rows:
        if kind not in KEPT or (kind, text, event_time) in there:
            continue
        iid = vault.add(kind, text, importance=importance, meta=json.loads(meta))
        if iid is None:
            continue
        vault.update(iid, event_time=event_time, created=created)
        added += 1
    for k in SETTINGS:
        if k in settings and vault.setting(k) is None:
            vault.set_setting(k, settings[k])
    return {"in_the_copy": total, "added": added}
