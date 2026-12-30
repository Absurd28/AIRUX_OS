"""What may never leave this machine in a search, checked by code right before it is sent, whatever was allowed.

Passwords, codes, card, bank, Aadhaar and PAN numbers (memory/private.py), and here: e-mail addresses, phone numbers, GST numbers, folders of
this machine, and words that only AIRA's memory of the user knows. A word the user said just now is theirs to send; the card shows it first.
"""
from __future__ import annotations

import re

from .memory.private import _joined, why_private
from .tools.match import stem, words

_MAIL = re.compile(r"[\w.+-]+@[\w-]+\.\w+|\b[\w.]+\s+(?:at|@)\s+(?:the rate\s+)?(?:gmail|yahoo|outlook|hotmail|icloud|proton\w*|\w+\s+dot\s+(?:com|in|org))\b", re.I)
_GSTIN = re.compile(r"(?<![a-z0-9])\d{2}\s?[a-z]{5}\s?\d{4}\s?[a-z]\s?[a-z0-9]\s?z\s?[a-z0-9](?![a-z0-9])", re.I)
_PHONE = re.compile(r"(?<!\d)(?:\+?91|0)?[6-9]\d{9}(?!\d)")
_FOREIGN = re.compile(r"\+\d{9,14}(?!\d)")
_PLACE = re.compile(r"(?:^|\s)~/|(?:^|[\s\"'(])/(?:home|root|etc|var|srv|mnt|media|tmp|usr|opt|run)/|(?:^|[\s/])\.(?:ssh|gnupg|config|local)\b", re.I)


ONLY_THEIRS = "things only I know about you"


def why_not_send(text: str, user_words: str = "", known: list[str] | None = None) -> str:
    """What is private in the text, in words to say; "" if it may be sent. known: what AIRA's memory holds about the user."""
    joined = _joined(text)
    if why := why_private(text):
        return why
    if _MAIL.search(text):
        return "e-mail addresses"
    if _GSTIN.search(text) or _GSTIN.search(joined):
        return "GST numbers"
    if _PHONE.search(joined) or _PHONE.search(re.sub(r"(?<=\d)[\s().-]+(?=\d)", "", text)) or _FOREIGN.search(re.sub(r"[\s().-]+", "", text)):
        return "phone numbers"
    if _PLACE.search(text):
        return "folders of this machine"
    said = {stem(w) for w in words(user_words)}
    if {stem(w) for w in words(text)} - said & {stem(w) for k in known or [] for w in words(k)}:
        return ONLY_THEIRS
    return ""
