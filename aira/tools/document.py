"""The Desktop agent's `document` tool: write a letter, note, report or table as a file, convert or change one,
make a folder, and take the last file change back.

The text itself comes from a model step of its own (aira.writer) that has no tools. Numbers and names in it that the
user never said are listed for them to check, and a draft is always called a draft.
"""
from __future__ import annotations

import csv
import io
import os
import re
from pathlib import Path

from .. import changes, documents
from ..llm import LLMError
from ..talk import Talk, digest, ideas_folder
from .base import Registry, Risk, S, Tool, ToolError, expand, truncate
from .match import words
from .places import can_run, is_secret, placed, short, why_not_change

ACTIONS = ["write", "convert", "edit", "new_folder", "undo"]
QUESTIONS = "Questions to think about:"
READABLE = {".txt": "pdf docx", ".md": "pdf docx txt", ".docx": "pdf txt", ".pdf": "docx txt", ".csv": "xlsx"}
KIND_SAID = {".pdf": r"pdf", ".docx": r"word (?:file|document|doc)|docx", ".xlsx": r"excel(?: file| sheet)?|spreadsheet|xlsx",
             ".csv": r"csv", ".txt": r"text file|txt"}
NAMES_FILE = re.compile(r"\b(?:called|named|name it|call it)\b|\w(?:\.| dot )(?:txt|pdf|docx?|xlsx?|csv|md)\b", re.I)
# "write about the projects I told you": then AIRA's own notes are what to write from
FROM_NOTES = re.compile(r"\b(?:my|the|these|those|all) (?:\w+ )?(?:projects?|ideas?)\b|\b(?:projects?|ideas?) (?:that )?(?:i|you)\b|\babout me\b|"
                        r"\byou (?:\w+ )?(?:know|saved|stored|noted|remember)\b|\bi (?:\w+ )?(?:told|gave) you\b", re.I)
# "and save it as leave.pdf", "as a PDF on my desktop": where it goes, not what it says
KEEP = re.compile(r"[\s,]*(?:\b(?:and|then)\s+)*\b(?:(?:save|store|keep|put|name|call)\s+(?:it|that|this)\b|(?:as|in|into)\s+(?:an?\s+)?(?:pdf|word|docx|text|txt)\b|"
                  r"(?:called|named)\s+\S+\.\w{3,4}\b).*$", re.I | re.S)
ADDING = re.compile(r"^\W*(?:(?:please|also|and|now|then|can you|could you|i want you to|aira)\W+)*(?:add|put|include|append)\b", re.I)


def safe_name(title: str) -> str:
    """A file name from a title."""
    t = re.sub(r"\s+", " ", re.sub(r'[\\/:*?"<>|\x00-\x1f.]', " ", title)).strip()[:60].strip()
    t = re.sub(r"^(an? |the |my )?(idea (?:for|about|of) )?", "", t, flags=re.I) or t
    if not re.search(r"\w", t):
        raise ToolError("I need a short title for that")
    return t[:1].upper() + t[1:]


def make(text: str, kind: str) -> bytes:
    return {"pdf": documents.pdf, "word": documents.word}.get(documents.KINDS[kind], lambda t: documents.text_file(t, kind))(text)


def register(reg: Registry, talk: Talk, trash) -> None:
    v = talk.vault

    # ---------------- writing
    def kind_said() -> str:
        """The kind of file the user asked for ("save it as a PDF"), whatever the model chose."""
        kinds = {k for k, p in KIND_SAID.items() if re.search(rf"\b(?:as|into|in|a|an)\s+(?:{p})(?!\w|\.\w)", talk.said, re.I)}
        return kinds.pop() if len(kinds) == 1 else ""

    def where(a: dict) -> Path:
        """Documents if no folder was said, named after what it is, .txt if no kind was said."""
        path = a.get("path", "").strip()
        if not path:
            path = safe_name(a.get("text", ""))
        p = expand(path if "/" in path else f"~/Documents/{path}")
        if p.parent == ideas_folder() and not re.search(r"\bideas? (?:folder|notebook)\b", talk.said, re.I):
            p = p.parent.parent / p.name                # the notebook is for ideas; what is written from them goes beside it
        p = p if p.suffix.lower() in documents.KINDS else p.with_name(p.name + ".txt")
        return p.with_suffix(kind_said() or p.suffix)

    def free_name(a: dict) -> dict:
        """No file was named and the model picked a name that is taken: another one. A file the user named still stops it."""
        p = where(a)
        said = " ".join(words(talk.said))
        if not os.path.lexists(p) or NAMES_FILE.search(talk.said) or " ".join(words(p.name)) in said:
            return {**a, "path": short(p)}
        q = next(q for q in (p.with_name(f"{safe_name(a.get('text') or p.stem)}{x}{p.suffix}") for x in ("", *(f" {n}" for n in range(2, 100))))
                 if not os.path.lexists(q))
        return {**a, "path": short(q)}

    def from_notes() -> list[str]:
        if not FROM_NOTES.search(talk.said):
            return []
        from .ideas import GENERIC, idea_files, own_part
        named = [p for p in idea_files() if any(w not in GENERIC and w in talk.said.lower() for w in words(p.stem))]
        facts = [f.text for f in v.by_kind("profile", order="importance DESC")[:20]]
        return [truncate(own_part(p.read_text("utf-8", "replace")).split(QUESTIONS)[0].strip(), 1400) for p in (named or idea_files())[:5]] \
            + ([f"What {talk.writer.name} told you:\n" + "\n".join(f"- {f}" for f in facts)] if facts else [])

    def write(a: dict) -> dict:
        if talk.writer is None:
            raise ToolError("the writing model is not available")
        p, topic = where(a), a.get("text", "").strip() or talk.said
        kind, material = p.suffix.lower(), [*from_notes(), *talk.material]
        try:
            if documents.KINDS[kind] == "table":
                t = talk.writer.table(talk.user_words, topic, material)
                text = "\n".join(". ".join(r) for r in [t["columns"], *t["rows"]])
                data = documents.table(t["columns"], t["rows"], kind)
                size = f"{len(t['rows'])} row{'s' * (len(t['rows']) != 1)}"
            else:
                only = KEEP.sub("", talk.said).strip()      # the writer would put "save it as exam.txt" into the letter
                text = talk.writer.document("\n".join([*talk.before, only if len(words(only)) > 1 else talk.said]), topic, material)
                text = talk.writer.without_made_up_dates(text, "\n".join([talk.user_words, *material]))
                if len(text) < 20:
                    raise ToolError("nothing sensible came out, so I made no file")
                data, size = make(text, kind), f"{len(text.split())} words"
        except LLMError:
            raise ToolError("the writing was too long or my language model stopped, so I made no file") from None
        except (RuntimeError, OSError) as exc:
            raise ToolError(f"{exc}, so I made no file") from None
        changes.create(p, data)
        v.keep_undo("create", p, after=digest(data))
        talk.now_about("doc", text)
        made_up = talk.writer.invented(text, "\n".join([talk.user_words, *material]))
        blanks = list(dict.fromkeys(re.findall(r"\[[^\]\n]{2,40}\]", text)))
        note = "It's a draft, so please read it before you use it."
        if blanks:
            note += f" To fill in: {', '.join(blanks[:6])}."
        if untold := talk.writer.untold(text, "\n".join([talk.user_words, *material])):
            note += f" You didn't say this, so change it if it isn't true: {'; '.join(chr(34) + truncate(s, 160) + chr(34) for s in untold[:2])}."
        if made_up:
            note += f" You didn't tell me these, so check them: {', '.join(made_up[:6])}{' and more' if len(made_up) > 6 else ''}."
        return {"file": short(p), "size": size, "starts_with": truncate(text, 200), "note": note, "sha": digest(data)}

    def write_entities(a: dict) -> list:
        if not a.get("path", "").strip() and not re.search(r"\w", a.get("text", "")):
            return [("question", "What should I write?", False)]
        p = where(a)
        if os.path.lexists(p):
            return [("blocked", f"{short(p)} already exists and I don't replace files", False)]
        if is_secret(p):
            return [("blocked", "that is a place for passwords or keys", False)]
        return [("folder", short(p.parent), p.parent.is_dir())]

    # ---------------- converting
    def copy_of(a: dict) -> tuple[Path, Path]:
        p = expand(a["path"])
        return p, p.with_suffix("." + a.get("to", "pdf"))

    def convert_entities(a: dict) -> list:
        p, new = copy_of(a)
        if not p.is_file():
            return [("file", a["path"], False)]
        can = READABLE.get(p.suffix.lower(), "").split()
        if is_secret(p):
            return [("blocked", "that holds passwords or keys, so I don't touch it", False)]
        if a.get("to") not in can:
            return [("blocked", f"I can't turn a {p.suffix.lower() or 'file like that'} into {a.get('to', 'that').upper()}"
                     + (f", only into {' or '.join(can).upper()}" if can else ""), False)]
        if os.path.lexists(new):
            return [("blocked", f"{short(new)} already exists and I don't replace files", False)]
        return []

    def convert(a: dict) -> dict:
        p, new = copy_of(a)
        try:
            if a["to"] == "xlsx":
                rows = list(csv.reader(io.StringIO(changes.text_of(p)[1]))) or [[""]]
                data = documents.table(rows[0], rows[1:], ".xlsx")
            else:
                data = make(documents.read(p) if p.suffix.lower() in (".pdf", ".docx") else changes.text_of(p)[1], new.suffix)
        except (RuntimeError, OSError) as exc:
            raise ToolError(f"{exc}, so I made no file") from None
        changes.create(new, data)
        v.keep_undo("create", new, after=digest(data))
        return {"file": short(new), "from": short(p), "sha": digest(data)}

    # ---------------- changing a text file
    def edit_entities(a: dict) -> list:
        p = expand(a["path"])
        if not p.is_file():
            return [("file", a["path"], False)]
        if why := why_not_change(p):
            return [("blocked", f"I don't change that, because {why}", False)]
        try:
            changes.new_text(p, a.get("find", ""), a.get("text", ""))
        except ToolError as exc:
            return [("blocked", str(exc), False)]
        return []

    def edit_settle(a: dict) -> dict:
        """"Add sunscreen to the list": the model may name a last line that isn't there word for word, or forget the list's dash."""
        p, find, text = expand(a["path"]), a.get("find", "").strip(), a.get("text", "").strip()
        if not ADDING.match(talk.said) or not p.is_file() or why_not_change(p):
            return a
        old = changes.text_of(p)[1]
        if find and find.lower() not in old.lower() and text.lower().startswith(find.lower()) and text[len(find):].strip():
            find, text = "", text[len(find):].strip()
        last = next((x for x in reversed(old.splitlines()) if x.strip()), "")
        if not find and "\n" not in text and (m := re.match(r"\s*[-*•] ", last)) and not re.match(r"[-*•]", text):
            text = m[0] + text
        return {**a, "find": find, "text": text}

    def edit(a: dict) -> dict:
        p, find, text = expand(a["path"]), a.get("find", ""), a.get("text", "")
        old, new, _ = changes.new_text(p, find, text)
        changes.change(v, p, old, new)
        return {"changed": short(p), "added" if not find.strip() else "now_says": truncate(text, 300), "sha": digest(new)}

    # ---------------- a new folder, and undo
    def folder_entities(a: dict) -> list:
        p = expand(a["path"])
        if os.path.lexists(p):
            return [("blocked", f"{short(p)} already exists", False)]
        if is_secret(p):
            return [("blocked", "that is a place for passwords or keys", False)]
        return [("folder", short(p.parent), p.parent.is_dir())]

    def new_folder(a: dict) -> dict:
        p = expand(a["path"])
        try:
            p.mkdir()
        except OSError as exc:
            raise ToolError(f"I can't create {short(p)} ({exc.strerror})") from None
        v.keep_undo("folder", p)
        return {"created": short(p)}

    def undo_entities(a: dict) -> list:
        u = v.last_undo()
        if u is None:
            return [("blocked", "there is no change of mine left to take back", False)]
        if why := changes.why_not_undo(u):
            v.drop_undo(u["id"])                        # it can never be taken back, so the next undo reaches the one before
            return [("blocked", f"I can't take back my last change, because {why}", False)]
        return []

    # ---------------- the one tool
    NEEDS_PATH = ("convert", "edit", "new_folder")
    entities_of = {"write": write_entities, "convert": convert_entities, "edit": edit_entities, "new_folder": folder_entities, "undo": undo_entities}

    def entities(a: dict) -> list:
        if a["action"] in NEEDS_PATH and not a.get("path", "").strip():
            return [("question", {"new_folder": "What should the new folder be called, and where?"}.get(a["action"], f"Which file should I {a['action']}?"), False)]
        try:
            return entities_of[a["action"]](a)
        except ToolError as exc:
            return [("blocked", str(exc), False)]

    def settle(a: dict) -> dict:
        used = {"write": ("path", "text"), "convert": ("path", "to"), "edit": ("path", "find", "text"), "new_folder": ("path",), "undo": ()}[a["action"]]
        a = {"action": a["action"]} | {k: a[k] for k in used if a.get(k)}
        return free_name(a) if a["action"] == "write" else edit_settle(a) if a["action"] == "edit" and "path" in a else a

    def document(action: str, path: str = "", text: str = "", find: str = "", to: str = "") -> dict:
        a = {"action": action, "path": path, "text": text, "find": find, "to": to}
        if action == "undo":
            return changes.undo(v, trash)
        if action in NEEDS_PATH and action != "convert" and action != "new_folder" and (why := why_not_change(expand(path))):
            raise ToolError(f"I don't change that, because {why}")
        return {"write": write, "convert": convert, "edit": edit, "new_folder": new_folder}[action](a)

    def readback(a: dict, r) -> tuple[bool, str]:
        if a["action"] == "undo":
            return changes.undone(r)
        if a["action"] == "new_folder":
            p = expand(a["path"])
            return p.is_dir(), f"the folder {p.name} is {placed(p.parent)}"
        p = {"write": lambda: where(a), "convert": lambda: copy_of(a)[1], "edit": lambda: expand(a["path"])}[a["action"]]()
        ok = p.is_file() and digest(p.read_bytes()) == r.pop("sha")
        if not ok:
            return False, f"{p.name} does not hold what I wrote"
        return True, {"write": f"{p.name} is {placed(p.parent)}, {r.get('size')}",
                      "convert": f"{p.name} is {placed(p.parent)}, and the {expand(a['path']).suffix[1:]} file is still there too",
                      "edit": f"{p.name} has the change, and I kept the old version"}[a["action"]]

    def risk(a: dict) -> set[Risk]:
        action = a.get("action")
        if action in ("edit", "undo"):
            return {Risk.OVERWRITE}
        if action == "write" and can_run(where(a)) or action == "new_folder" and can_run(expand(a.get("path", ""))):
            return {Risk.EXEC}
        return {Risk.WRITE}

    def describe(a: dict) -> tuple[str, str]:
        if a["action"] == "undo":
            u = v.last_undo()
            t = changes.undo_words(u) if u else "take back my last change"
            return (t,) * 2
        if a["action"] == "new_folder":
            p = expand(a["path"])
            return f"make the folder {short(p)}", f"make the folder {p.name}"
        if a["action"] == "convert":
            p, new = copy_of(a)
            return f"make {short(new)}\nfrom {p.name}", f"make {new.name} from {p.name}"
        if a["action"] == "write":
            p = where(a)
            return f"write {short(p)}:\n{a.get('text', '')}", f"write the file {p.name}"
        p, find, new = expand(a["path"]), a.get("find", "").strip(), a.get("text", "").strip()
        warn = " (this file can run as a program)" if can_run(p) else ""
        at, say = f"{p.name}, {placed(p.parent)}", f'"{new}"' if len(new) <= 90 else f"{len(new.split())} words"
        if not find:
            return f"add to the end of {short(p)}{warn}:\n+ {truncate(new, 800)}", f"add {say} to {at}"
        piece, n = changes.new_text(p, find, new)[2], changes.times(p, find)
        at = f"{n} places in {at}" if n > 1 else at
        shown = f"change {short(p)}{warn}{f', in {n} places' if n > 1 else ''}\nfrom: {truncate(piece, 500)}\nto: {truncate(new, 500) or '(nothing)'}"
        return shown, f'change "{truncate(piece, 60)}" to {say} in {at}' if new else f'take "{truncate(piece, 60)}" out of {at}'

    def say(d: dict, command: str) -> str | None:
        return d.get("note") or ""

    reg.add(Tool("document", "desktop", "write a letter, email draft, report, note or table as a new file (PDF, Word, Excel or text), convert a file "
                 "to another kind, change words in a text file, make a new folder, or undo your last file change",
                 {"action": S("what to do", enum=ACTIONS), "path": S("the file or new folder; may be left out for write and undo"),
                  "text": S("write: what it is, such as leave letter; edit: the new words"),
                  "find": S("edit: the exact words to replace; empty to add at the end"),
                  "to": S("convert: the new kind", enum=["pdf", "docx", "txt", "xlsx"])}, ["action"], document, risk, entities=entities,
                 readback=readback, changes_state=True, describe=describe, settle=settle, say=say))
