"""Changing files so that the last change can be taken back.

The old version stays in the encrypted vault for 30 days. An undo refuses when something else changed the file since.
"""
from __future__ import annotations

import base64
import json
import os
import re
import shutil
from pathlib import Path
from typing import Callable

from . import names
from .talk import digest
from .tools.base import ToolError, expand, truncate
from .tools.places import placed, short

BIGGEST = 1 << 20
MOST_PLACES = 10
NO_TEXT = {".pdf", ".docx", ".xlsx", ".doc", ".xls", ".pptx", ".odt", ".ods", ".zip", ".png", ".jpg", ".jpeg", ".mp3", ".mp4"}


def text_of(p: Path) -> tuple[bytes, str, str]:
    """(the bytes, the text, its line ending). Only real text: anything else is refused."""
    if p.suffix.lower() in NO_TEXT:
        raise ToolError(f"{p.name} is not a plain text file, so I can't change what's in it")
    if p.stat().st_size > BIGGEST:
        raise ToolError(f"{p.name} is too big for me to change safely")
    raw = p.read_bytes()
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        raise ToolError(f"I can't tell how {p.name} is written, so I won't change it") from None
    if "\0" in text:
        raise ToolError(f"{p.name} is not a text file")
    return raw, text, "\r\n" if "\r\n" in text else "\n"


def _where(old: str, find: str) -> list[int]:
    return [m.start() for m in re.finditer(re.escape(find), old)] or [m.start() for m in re.finditer(re.escape(find), old, re.I)]


def times(p: Path, find: str) -> int:
    """How often new_text() would change it."""
    return len(_where(text_of(p)[1].replace("\r\n", "\n"), find.strip().replace("\r\n", "\n")))


def new_text(p: Path, find: str, text: str) -> tuple[bytes, bytes, str]:
    """(old bytes, new bytes, the exact old piece). Without `find` the text goes to the end."""
    raw, old, nl = text_of(p)
    text = text.replace("\r\n", "\n").replace("\n", nl)
    if not find.strip():
        if not text.strip():
            raise ToolError("I don't know what to add")
        new, piece = old + (nl if old and not old.endswith("\n") else "") + text + nl, ""
    else:
        find = find.strip().replace("\r\n", "\n").replace("\n", nl)
        at = _where(old, find)
        if len(at) > MOST_PLACES or len(at) > 1 and len(find) < 4:
            raise ToolError(f"\"{truncate(find, 60)}\" is in {p.name} {len(at)} times, so I need more of the line")
        if not at:
            raise ToolError(f"{p.name} doesn't have the words \"{truncate(find, 60)}\"")
        piece, new, end = old[at[0]:at[0] + len(find)], "", 0
        for i in at:
            a, b = i, i + len(find)
            if not text.strip():                       # "remove eggs": its comma goes too, or its whole line
                first, last = old.rfind("\n", 0, a) + 1, (old.find("\n", b) + 1) or len(old)
                if not re.search(r"\w", old[first:a] + old[b:last]):
                    a, b = first, last
                elif old[b:b + 2] == ", ":
                    b += 2
                elif old[a - 2:a] == ", ":
                    a -= 2
            new, end = new + old[end:max(a, end)] + text, b
        new += old[end:]
    out = new.encode("utf-8")
    if out == raw:
        raise ToolError("that would change nothing")
    return raw, out, piece


def overwrite(p: Path, data: bytes) -> None:
    """In place, so the file keeps its owner and permissions."""
    try:
        with p.open("r+b") as f:
            f.write(data)
            f.truncate()
    except OSError as exc:
        raise ToolError(f"I can't change {p.name} ({exc.strerror})") from None


def create(p: Path, data: bytes) -> None:
    """Never replaces a file."""
    try:
        with p.open("xb") as f:
            f.write(data)
    except FileExistsError:
        raise ToolError(f"{short(p)} already exists and I don't replace files") from None
    except OSError as exc:
        raise ToolError(f"I can't create {short(p)} ({exc.strerror})") from None


def change(vault, p: Path, old: bytes, new: bytes) -> None:
    """The old version is safe before anything changes."""
    uid = vault.keep_undo("edit", p, before=old, after=digest(new))
    try:
        overwrite(p, new)
    except ToolError:
        vault.drop_undo(uid)
        raise


# ---------------- the Desktop agent's own file tools remember what they did ----------------

def remembered(vault, write: Callable, move: Callable, delete: Callable) -> tuple[Callable, Callable, Callable]:
    """write_file, move_path and delete_path, each leaving what undo needs."""
    def write_file(path: str, content: str, append: bool = False) -> dict:
        p = expand(path)
        old = p.read_bytes() if p.is_file() and p.stat().st_size <= BIGGEST else None
        there = p.exists()
        r = write(path, content, append)
        if old is not None:
            vault.keep_undo("edit", p, before=old, after=digest(p.read_bytes()))
        elif not there:
            vault.keep_undo("create", p, after=digest(p.read_bytes()))
        return r

    def move_path(source: str, destination: str) -> dict:
        r = move(source, destination)
        vault.keep_undo("move", r["moved_from"], other=r["moved_to"])
        return r

    def delete_path(path: str) -> dict:
        r = delete(path)
        vault.keep_undo("delete", r["deleted"], other=r["trash_location"])
        return r
    return write_file, move_path, delete_path


# ---------------- taking the last change back ----------------

def why_not_undo(u: dict) -> str | None:
    p, other = Path(u["path"]), Path(u["other"] or "/")
    if u["kind"] == "words":                           # a corrected name: every file must still be as AIRA left it
        return next((f"{Path(d['now']).stem} has changed since then" for d in json.loads(u["before"])["files"]
                     if not Path(d["now"]).is_file() or digest(Path(d["now"]).read_bytes()) != d["sha"]), None)
    if u["kind"] in ("create", "edit"):
        if not p.is_file():
            return f"{p.name} is not there any more"
        return None if digest(p.read_bytes()) == u["after"] else f"{p.name} has changed since then"
    if u["kind"] == "folder":
        return None if p.is_dir() and not any(p.iterdir()) else f"the folder {p.name} is gone or has something in it now"
    if not os.path.lexists(other):
        return f"{p.name} is not where I put it any more"
    if os.path.lexists(p):
        return f"something else is called {p.name} there now"
    return None if p.parent.is_dir() else f"the folder {p.parent.name} is gone"


def undo_words(u: dict) -> str:
    """What taking it back means, for the question."""
    p = Path(u["path"])
    if u["kind"] == "words":
        wrong, right = json.loads(u["other"])
        return f"change the name {right} back to {wrong} in your ideas and my memory"
    return {"create": f"take back the file I made, {p.name}, and put it in the trash",
            "folder": f"remove the empty folder I made, {p.name}",
            "edit": f"put {p.name} back to how it was before my last change",
            "delete": f"bring {p.name} back from the trash",
            "move": f"put {Path(u['other'] or p).name} back as {p.name}, {placed(p.parent)}"}[u["kind"]]


def undo(vault, trash: Callable) -> dict:
    u = vault.last_undo()
    if u is None:
        raise ToolError("there is no change of mine left to take back")
    if why := why_not_undo(u):
        raise ToolError(f"I can't take back my last change, because {why}")
    p, sha = Path(u["path"]), None
    if u["kind"] == "words":
        sha = _unspell(vault, u)
    elif u["kind"] == "create":
        trash(str(p))
    elif u["kind"] == "folder":
        p.rmdir()
    elif u["kind"] == "edit":
        overwrite(p, u["before"])
        sha = digest(u["before"])
    else:
        other = Path(u["other"])
        shutil.move(str(other), str(p))
        if u["kind"] == "delete":                      # the trash keeps a note about each item: that one goes too
            (other.parent.parent / "info" / f"{other.name}.trashinfo").unlink(missing_ok=True)
    vault.drop_undo(u["id"])
    return {"kind": u["kind"], "path": str(p), "other": u["other"], "sha": sha}


def _unspell(vault, u: dict) -> list:
    (wrong, right), saved = json.loads(u["other"]), json.loads(u["before"])
    for d in saved["files"]:
        overwrite(Path(d["now"]), base64.b64decode(d["old"]))
        if d["now"] != d["was"]:
            os.rename(d["now"], d["was"])
    for f in filter(None, map(vault.get, saved["facts"])):
        vault.update(f.id, text=re.sub(rf"(?<!\w){re.escape(right)}(?!\w)", lambda m: wrong, f.text))
    names.unlearn(vault, right, wrong)
    return [(d["was"], digest(base64.b64decode(d["old"]))) for d in saved["files"]]


def undone(r: dict) -> tuple[bool, str]:
    """Read-back for undo."""
    kind, p, other, sha = r["kind"], Path(r["path"]), r["other"], r["sha"]
    if kind == "words":
        wrong, right = json.loads(other)
        return all(Path(f).is_file() and digest(Path(f).read_bytes()) == s for f, s in sha), f"{right} is {wrong} again"
    if kind in ("create", "folder"):
        return not os.path.lexists(p), f"{p.name} is gone again" + (" (it's in the trash)" if kind == "create" else "")
    if kind == "edit":
        return digest(p.read_bytes()) == sha, f"{p.name} is back to how it was"
    return p.exists() and not os.path.lexists(other), f"{p.name} is back {placed(p.parent)}"
