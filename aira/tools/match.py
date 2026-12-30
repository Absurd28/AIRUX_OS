"""The thing meant by a spoken name: "the settings app" is "System Settings"."""
from __future__ import annotations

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
