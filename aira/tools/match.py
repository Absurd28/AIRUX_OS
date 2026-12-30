"""The thing meant by a spoken name: "the settings app" is "System Settings"."""
from __future__ import annotations

import difflib
import re

ALIASES = {"file manager": "dolphin", "files": "dolphin", "browser": "neox", "vs code": "airox code", "code editor": "airox code",
           "settings": "system settings", "calculator": "kcalc", "text editor": "kate", "terminal": "konsole", "task manager": "airux task manager"}


def norm(name: str) -> str:
    n = re.sub(r"\s+", " ", re.sub(r"[^\w+#.& ]", " ", name.lower())).strip()
    return re.sub(r"^(?:the|my) | (?:app|application|program|window)$", "", n)


def match(name: str, names: list[str]) -> list[str]:
    """The names meant by what was said: the exact one, else those holding every word that was said."""
    unique, want = list(dict.fromkeys(names)), norm(name)
    for said in dict.fromkeys((want, ALIASES.get(want, want))):
        if exact := [n for n in unique if norm(n) == said or norm(n).replace(" ", "") == said.replace(" ", "")]:
            return exact[:1]
        words = said.split()
        if hits := [n for n in unique if words and all(w in norm(n).split() for w in words)]:
            return hits
    return []


def which(kind: str, name: str, names: list[str]) -> list[tuple[str, str, bool]]:
    """Entity triple for the guard: found, more than one, or not there."""
    hits = match(name, names)
    return [(kind, name, True)] if len(hits) == 1 else [("which", ", ".join(hits[:4]), False)] if hits else [(kind, name, False)]


def and_(xs: list[str]) -> str:
    return "".join(xs) if len(xs) < 2 else f"{', '.join(xs[:-1])} and {xs[-1]}"


# ---------------- names as speech carries them ----------------

_DIGITS = ("zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine")


def squeeze(name: str) -> str:
    """A name without what speech cannot carry: spaces, dashes, underscores, capitals, and 2 or two."""
    n = re.sub(r"(?<![a-z])(" + "|".join(_DIGITS) + r")(?![a-z])", lambda m: str(_DIGITS.index(m.group(1))), name.lower())
    return re.sub(r"[\s_-]+", "", n)


_SOUNDS = (("ph", "f"), ("ght", "t"), ("ck", "k"), ("qu", "kw"), ("x", "ks"), ("wr", "r"), ("kn", "n"), ("z", "s"), ("c", "k"), ("y", "i"))


def alike(said: str, name: str) -> float:
    """0 to 1: how much two names look or sound alike. "graph2" for draft2 is a mishearing, not a misspelling."""
    a, b = squeeze(said), squeeze(name)
    x, y = a, b
    for old, new in _SOUNDS:
        x, y = x.replace(old, new), y.replace(old, new)
    return max(difflib.SequenceMatcher(None, *pair).ratio() for pair in ((a, b), (x, y)))


# ---------------- the words that matter in a sentence ----------------

FILLER = frozenset("a an and any anything are about all am at be been did do does for from had has have he her him his i idea ideas in is it "
                   "its know me mine my of on or our please remember said she so something that the their them they thing things this "
                   "to told us was we were what when where which who whose with you your yours s".split())


def words(text: str) -> list[str]:
    """The words that carry the meaning."""
    ws = re.findall(r"\w+", text.lower())
    return [w for w in dict.fromkeys(ws) if w not in FILLER]


def stem(word: str) -> str:
    """robots, robot's and robot are one word here."""
    w = word.lower().removesuffix("'s")
    return re.sub(r"(?<=\w{3})(?:ies|y)$", "i", w) if re.search(r"(ies|y)$", w) else re.sub(r"(?<=\w{3})(?:ing|ed|es|s|e)$", "", w)
