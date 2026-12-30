"""Names the user spells out ("it's A-I-R-O-X"), and finding a name that was heard or written differently.

What they spell is kept in the encrypted memory. From then on speech recognition gets those names as a hint, and a
wrong spelling that was corrected once is put right as soon as it is heard again.
"""
from __future__ import annotations

import json
import re

from .tools.match import alike, squeeze

LETTERS = re.compile(r"(?<![\w-])[A-Za-z](?:(?:\s?-\s?|\.\s?|,\s?)[A-Za-z]){2,}(?![\w-])|(?<![\w-])[A-Z](?:\s[A-Z]){2,}(?![\w-])")
NOT_THIS = re.compile(r"\b(?:not|isn't|instead of|wrote|rather than)\s+(?:like\s+|as\s+)?$", re.I)
MOST = 12                    # names in the hearing hint: whisper reads only a short one


def spelled(text: str) -> list[str]:
    """The names spelled out letter by letter, in order, without the ones the user says are wrong ("not I-R-O-C-X").
    Of several tries at one name the last one counts."""
    out: list[str] = []
    for m in LETTERS.finditer(text):
        if not NOT_THIS.search(text[:m.start()]):
            name = re.sub(r"[^A-Za-z]", "", m.group(0)).upper()
            out = [o for o in out if o != name and alike(o, name) < 0.6] + [name]
    return out


def as_written(name: str, text: str) -> str:
    """The way the user already writes a spelled name: FITCHECK is "FitCheck" if that word is in the text."""
    plain = LETTERS.sub(" ", text)
    return next((w for w in re.findall(r"\w+", plain) if w.lower() == name.lower() and w != w.lower()), name)


def new_names(text: str) -> list[str]:
    """Spelled names worth keeping: not one that is a word they also said, give or take a letter speech lost."""
    said = re.findall(r"\w+", LETTERS.sub(" ", text))
    return [n for n in spelled(text) if not any(squeeze(w) != n.lower() and alike(w, n) >= 0.9 for w in said)]


def known(vault) -> dict:
    """{"names": the right spellings, newest last, "wrong": {a wrong spelling: the right one}}"""
    d = json.loads(vault.setting("spellings") or "{}")
    return {"names": d.get("names", []), "wrong": d.get("wrong", {})}


def learn(vault, right: str, wrong: str = "") -> None:
    d = known(vault)
    d["names"] = ([n for n in d["names"] if n.lower() not in (right.lower(), wrong.lower())] + [right])[-MOST:]
    if wrong:
        d["wrong"] = {**{k: v for k, v in d["wrong"].items() if k.lower() != right.lower()}, wrong: right}
    vault.set_setting("spellings", json.dumps(d, ensure_ascii=False))


def unlearn(vault, right: str, wrong: str) -> None:
    d = known(vault)
    d["names"] = [n for n in d["names"] if n.lower() != right.lower()]
    d["wrong"].pop(wrong, None)
    vault.set_setting("spellings", json.dumps(d, ensure_ascii=False))


def put_right(text: str, wrong: dict[str, str]) -> str:
    """Only where it stands as a name, with a capital inside a sentence: an ordinary word stays what it is."""
    for w, right in wrong.items():
        def swap(m: re.Match) -> str:
            first = not re.search(r"\w", re.split(r"[.!?]\s", text[:m.start()])[-1])
            got = m.group(0)
            return right if re.search(r"(?<=.)[A-Z]", got) or got[0].isupper() and not first else got
        text = re.sub(rf"(?<!\w){re.escape(w)}(?!\w)", swap, text, flags=re.I)
    return text


def closest(name: str, words_there: list[str], least: float = 0.55) -> str:
    """The word that name was probably written as."""
    best = max(((alike(name, w), w) for w in words_there if len(w) > 2), default=(0, ""))
    return best[1] if best[0] >= least else ""
