"""What AIRA never keeps: passwords, one-time codes, card, bank, Aadhaar and PAN numbers.

Strict on purpose. Refusing to remember "I changed my password today" costs nothing; keeping a password does.
"""
from __future__ import annotations

import re

HIDDEN = "[private]"
_DIGITS = {w: str(i) for i, w in enumerate("zero one two three four five six seven eight nine".split())} | {"oh": "0"}
_SECRET = re.compile(r"\b(pass\s?-?(?:words?|codes?|phrases?|keys?)|otps?|o\.t\.p\.?|one[- ]time (?:codes?|passwords?|pins?)|cvv2?|cvc|"
                     r"(?:security|verification|recovery|backup) (?:codes?|keys?)|api keys?|secret keys?|private keys?|access tokens?)\b", re.I)
# keys and logins as they look: a database address with its password, and the tokens of well-known services
_KEY = re.compile(r"\b\w[\w+.-]*://[^\s/:@]*:[^\s@]+@\S*|\bpostgres(?:ql)?(?:://)?\w*owner\S*|(?:npg|gh[pousr]|github_pat|glpat|hf|xox[abprs])[_-]\w{2,}\S*|\bsk-[\w-]{8,}|\bAKIA\w{8,}|\beyJ[\w-]{10,}\S*")
_VALUE = re.compile(_SECRET.pattern + r"(\s*(?:\bis\b|[-–—:=])\s*)(?=\S*(?:\d|[^\w\s]))\S{3,}", re.I)
_PIN = re.compile(r"\b(?:pin|upi pin|m-?pin|atm pin)\b(?!\s*-?codes?\b\D{0,12}\d{6}\b)\D{0,25}\d", re.I)
_BANK = re.compile(r"\b(?:account|a/c|acct)\b\D{0,30}\d{6,}", re.I)
_AADHAAR = re.compile(r"\ba{1,2}dh?aa?r\b\D{0,30}\d{4,}", re.I)
_PAN = re.compile(r"\b[a-z]{5}\d{4}[a-z]\b", re.I)
_LONG = re.compile(r"(?<!\d)\d{12,19}(?!\d)")
_MUL = ("0123456789", "1234067895", "2340178956", "3401289567", "4012395678", "5987604321", "6598710432", "7659821043",
        "8765932104", "9876543210")
_PER = ("0123456789", "1576283094", "5803796142", "8916043527", "9453126870", "4286573901", "2793806415", "7046913258")


def _luhn(n: str) -> bool:
    return sum(int(d) if i % 2 == 0 else sum(divmod(2 * int(d), 10)) for i, d in enumerate(reversed(n))) % 10 == 0


def _verhoeff(n: str) -> bool:
    c = 0
    for i, d in enumerate(reversed(n)):
        c = int(_MUL[c][int(_PER[i % 8][int(d)])])
    return c == 0


def _joined(text: str) -> str:
    """Numbers and letters said one by one ("4 1 1 1", "4111-1111", "one two three four", "A B C D E") put together."""
    t = re.sub(r"\b(" + "|".join(_DIGITS) + r")\b(?=[\s,-]+(?:" + "|".join(_DIGITS) + r"|\d)\b)|(?<=\d )\b(" + "|".join(_DIGITS) + r")\b",
               lambda m: _DIGITS[m.group(0).lower()], text, flags=re.I)
    t = re.sub(r"(?<=\d)[\s,-]+(?=\d)", "", t)
    return re.sub(r"\b(?:[a-z]|\d+)(?:[\s-]+(?:[a-z]|\d+)){3,}\b", lambda m: re.sub(r"[\s-]+", "", m.group(0)), t, flags=re.I)


def why_private(text: str) -> str | None:
    """What kind of secret is in the text, in words to say; None if there is none."""
    j = _joined(text)
    if _SECRET.search(text) or _KEY.search(text) or _PIN.search(j):
        return "passwords, PINs or codes"
    if _AADHAAR.search(j) or any(len(n) == 12 and n[0] > "1" and _verhoeff(n) for n in _LONG.findall(j)):
        return "Aadhaar numbers"
    if _PAN.search(j):
        return "PAN numbers"
    if any(len(n) >= 13 and _luhn(n) for n in _LONG.findall(j)):
        return "card numbers"
    if _BANK.search(j):
        return "bank account numbers"
    return None


def hide_values(line: str) -> str:
    """The name of a window or a line in it, without the secret itself: "wifi password - abc123" -> "wifi password - [private]"."""
    line = _VALUE.sub(lambda m: m.group(1) + m.group(2) + HIDDEN, _KEY.sub(HIDDEN, line))
    return line if not (why := why_private(line)) or why.startswith("passwords") else HIDDEN


def scrub(value):
    """The same value with every text that holds a secret hidden."""
    if isinstance(value, str):
        return HIDDEN if why_private(value) else value
    if isinstance(value, dict):
        return {k: scrub(v) for k, v in value.items()}
    if isinstance(value, list):
        return [scrub(v) for v in value]
    return value
