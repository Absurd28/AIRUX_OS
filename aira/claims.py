"""Does a source really say this sentence? Checked by code, for everything AIRA reads on the internet or in a long document.

aira/citations.py flags the sentences of an answer that no source supports; here a sentence is refused. Numbers and the word they
count, names, and opposites ("is allowed" / "is not allowed") are compared, because shared words alone miss all three. A wrong
number or name is a veto; an opposite or other words are a doubt. researcher.py asks the model after this, twice if there is a
doubt, and a sentence has to pass all of it.
"""
from __future__ import annotations

import re

SUPPORT_MIN = 0.5
STOP = frozenset("""a an the and or but if then than that this these those is are was were be been being of in on at to for from by with without as into over
under about between it its it's they them their there here we our you your he she his her i me my not no do does did done can could would should will may might
must also very more most such which who whom whose what when where why how all any each both few many much some other only own same so too just has have had
having per via until since during after before while although though because however only today now yesterday using use used according source sources says said""".split())
WORDS = {w: str(n) for n, w in enumerate("zero one two three four five six seven eight nine ten eleven twelve".split()) if n > 1}
WORDS |= {w: str(n) for n, w in enumerate("second third fourth fifth sixth seventh eighth ninth tenth".split(), 2)} | {"twice": "2"}
_NUM = r"\d+(?:,\d{2,3})*(?:\.\d+)?"
_NUM_WORD = re.compile(rf"({_NUM})\s*(%|percent\b|per cent\b)?[\s\-]*([A-Za-z]+)?")
_NOT = re.compile(r"\b(?:not|no|never|none|neither|nor|cannot|without|\w+n[’']t|unable|fail(?:s|ed)? to|refus(?:es|ed) to|stopp?(?:ed|s)?)\b", re.I)
_NOT_ONLY = re.compile(r"\bnot (?:only|just)\b|\bno (?:more|less|fewer|later) than\b|\bwhether or not\b", re.I)
OPPOSITES = [tuple(p.split("/")) for p in """allow/ban allow/prohibit allow/forbid permit/prohibit legal/illegal increas/decreas rise/fall rose/fell higher/lower more/less above/below
 before/after win/lose won/lost include/exclude start/end open/close oldest/newest largest/smallest longest/shortest fastest/slowest highest/lowest cheapest/dearest maximum/minimum
 safe/unsafe safe/dangerous true/false accept/reject accept/refus support/oppos possible/impossible free/paid enable/disable required/optional first/last buy/sell bought/sold
 import/export north/south east/west heavier/lighter faster/slower cheaper/costlier compulsory/optional mandatory/optional exempt/taxable up/down""".split()]
_ABBR = re.compile(r"\b(?:Mr|Mrs|Ms|Dr|Prof|St|vs|No|Rs|e\.g|i\.e|etc|approx|Inc|Ltd|Fig|[A-Z])\.$")


def stem(w: str) -> str:
    w = w.lower()
    for suf in ("ing", "ed", "es", "s", "e"):
        if len(w) > len(suf) + 3 and w.endswith(suf):
            return w[:-len(suf)]
    return w


def content_words(text: str) -> set[str]:
    return {stem(w) for w in re.findall(r"[^\W\d_][^\W\d_\-]+", text.lower()) if len(w) > 2 and w not in STOP}


def _digits(text: str) -> str:
    text = re.sub(r"(?<=\d)(?:st|nd|rd|th)\b", "", text)
    return re.sub(r"\b(?:" + "|".join(WORDS) + r")\b", lambda m: WORDS[m.group().lower()], text, flags=re.I)


def _plain(n: str) -> str:
    n = n.replace(",", "")
    return n.rstrip("0").rstrip(".") if "." in n else n


def counted(text: str) -> set[tuple[str, str]]:
    """(number, what it counts): the word after it, "%" for a share, "" if nothing follows."""
    return {(_plain(n), "%" if share else stem(w) if w and w.lower() not in STOP else "") for n, share, w in _NUM_WORD.findall(_digits(text))}


def numbers_supported(claim: str, source: str) -> bool:
    """Every number is in the source, and not as a count of something else ("512 GPUs" is not in "512 tokens on 8 GPUs")."""
    have = counted(source)
    nums = {n for n, _ in have}
    for n, unit in counted(claim):
        if n not in nums:
            return False
        others = {u for m, u in have if m == n}
        if unit and (n, unit) not in have and "" not in others and any(u == unit and m != n for m, u in have):
            return False
        if unit == "%" and (n, "%") not in have:
            return False
    return True


def names(text: str) -> set[str]:
    """Words with a capital letter inside a sentence, or a name of several words at its start."""
    out = set()
    for s in sentences(text):
        ws = re.findall(r"[^\W\d_][\w’'\-]*", s)
        for i, w in enumerate(ws):
            if w[0].isupper() and w.lower() not in STOP and (i or w.isupper() and len(w) > 1 or len(ws) > 1 and ws[1][0].isupper() and ws[1].lower() not in STOP):
                out.add(re.sub(r"[’']s$", "", w).lower())
    return out


def sentences(text: str) -> list[str]:
    out: list[str] = []
    for part in re.split(r"(?<=[.!?])\s+(?=[\"'“(\[]?[A-Z0-9])|\n+", text.strip()):
        if out and _ABBR.search(out[-1]):
            out[-1] += " " + part
        elif part.strip():
            out.append(part.strip())
    return out


def _turned(claim: str, source: str) -> bool:
    """The source says the opposite: one of the two has a "not", or an opposite word stands where the other's stands."""
    no = lambda t: len(_NOT.findall(_NOT_ONLY.sub(" ", t))) % 2
    has = lambda t, w: re.search(rf"\b(?:{w})\w*", t, re.I) is not None
    flips = sum((has(claim, a) and not has(claim, b) and has(source, b) and not has(source, a)) or (has(claim, b) and not has(claim, a) and has(source, a) and not has(source, b))
                for a, b in OPPOSITES)
    return (no(claim) + no(source) + min(flips, 1)) % 2 == 1


ROOM = 3000                                                # letters of the sources the checker sees for one sentence


def near(claim: str, texts: list[str], most: int = 6) -> list[str]:
    """What the checker gets to see: a short source as a whole, of a long one the parts that are most about the claim (a sentence with its
    neighbours). Nothing if no word of the claim is there."""
    short = [t for t in texts if len(t) <= ROOM // len(texts)]
    return [t for t in short if _parts(claim, [t], 1)] + _parts(claim, [t for t in texts if t not in short], most)


def _parts(claim: str, texts: list[str], most: int) -> list[str]:
    want, nums, scored = content_words(claim), {n for n, _ in counted(claim)}, []
    for t in texts:
        ss = sentences(t)
        for i, s in enumerate(ss):
            have = content_words(s)
            score = len(want & have) / (len(want) or 1) + 0.5 * len(nums & {n for n, _ in counted(s)}) / (len(nums) or 1)
            scored.append((score, " ".join(ss[max(0, i - 1):i + 2]), s))
    scored.sort(key=lambda x: -x[0])
    out: list[str] = []
    for score, around, _ in scored:
        if score > 0 and around not in out:
            out.append(around)
        if len(out) == most:
            break
    # "invented the web at CERN in 1989": the year may stand in a sentence of its own, behind many that name the inventor
    for n in sorted(nums - {m for p in out for m, _ in counted(p)}):
        out += next(([around] for _, around, s in scored if n in {m for m, _ in counted(s)} and len(want & content_words(around)) >= min(2, len(want))), [])
    return out


def problem(claim: str, texts: list[str], question: str = "") -> str:
    """Why the sources can't carry this sentence, or "" if code finds nothing wrong: then doubt() and the model still look.
    texts: the sources it names, titles included."""
    parts = near(claim, texts)
    if not parts:
        return "nothing in the source is about it"
    if not numbers_supported(claim, " ".join(parts)):
        return "a number is not in the source"
    whole = " ".join(texts).lower() + " " + question.lower()
    missing = [n for n in names(claim) if not re.search(rf"\b{re.escape(n)}", whole)]
    if missing:
        return f"{missing[0]} is not in the source"
    return ""


def doubt(claim: str, texts: list[str]) -> bool:
    """The source uses other words, or seems to say the opposite. Often it is only put differently ("not open" for "closed"), so this
    is no veto: the model then has to find the very sentence that says it."""
    parts, want = near(claim, texts), content_words(claim)
    if len(want & content_words(" ".join(parts))) / (len(want) or 1) < SUPPORT_MIN:
        return True
    best = max((s for p in parts for s in sentences(p)), key=lambda s: len(want & content_words(s)))
    return len(want & content_words(best)) >= 2 and _turned(claim, best)


def repeats(new: str, old: str) -> bool:
    """Says nothing that old doesn't say: no other number, no "not" more or less, and hardly another word."""
    a, b = content_words(new), content_words(old)
    return {n for n, _ in counted(new)} <= {n for n, _ in counted(old)} and bool(_NOT.search(new)) == bool(_NOT.search(old)) and len(a - b) <= len(a) * 0.2


_YEAR = re.compile(r"\b(?:19|20)\d\d\b")


def differ(a: str, b: str) -> bool:
    """The same said with another number: "costs 2,300 rupees in shops" and "costs 2,900 rupees in shops". Other years may explain it."""
    x, y = content_words(a), content_words(b)
    m, n = counted(a), counted(b)
    return bool(x & y) and len(x ^ y) <= 0.25 * len(x | y) and set(_YEAR.findall(a)) == set(_YEAR.findall(b)) and len(m) == len(n) \
        and any(u and u == w and p != q for p, u in m - n for q, w in n - m)


def may_clash(a: str, b: str) -> bool:
    """About the same thing, with other numbers or in other words: worth asking whether both can be true."""
    x, y = content_words(a), content_words(b)
    return len(x & y) >= max(2, 0.5 * min(len(x), len(y))) and not repeats(a, b) and not repeats(b, a)
