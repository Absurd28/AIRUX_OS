"""Was that a yes? Decided by code from a short list, never by the model.

The whole sentence has to be a yes. Filler words ("okay", "sure", "thank you") are left out on purpose:
speech recognition writes them when it hears only noise.
"""
from __future__ import annotations

import re

YES = {"yes", "yeah", "yep", "yes yes", "yes please", "yes do it", "yeah do it", "yes please do it", "yes please do", "do it",
       "yes go ahead", "yeah go ahead", "go ahead", "yes you can", "yes i confirm", "i confirm", "yes confirm",
       "yes that's right", "yes i'm sure", "yes approve it", "yes i approve", "i approve", "yes delete it",
       "yes close it", "yes create it", "yes open it"}
# What "Yes, AIRA" without the talk key may approve. With an open microphone a film or somebody else can say it too, so every other
# call, and every new tool, needs a click or the held talk key. The broker checks this again.
HANDS_FREE = {"window": ("action", {"close"}), "in_app": ("action", {"type"}), "schedule": ("action", {"cancel"})}


def hands_free(tool: str, args: dict) -> bool:
    key, allowed = HANDS_FREE.get(tool, ("", ()))
    return bool(key) and args.get(key) in allowed


NO = re.compile(r"^(no|nope|nah|don't|do not|stop|cancel|never ?mind|wait|leave it|not now|forget it)\b")


def classify(text: str, names: list[str] | tuple[str, ...] = ()) -> str | None:
    """'yes', 'no', or None when it is not clearly either."""
    t = re.sub(r"[^\w' ]+", " ", text.lower().replace("’", "'"))
    words = [w for w in t.split() if w not in {"aira", *(n.lower() for n in names)}]
    t = " ".join(words)
    if NO.match(t):
        return "no"
    return "yes" if t in YES else None
