"""What music somebody asks for: a song, a singer, or music of a kind, mood and language.

Only their words are read here, by code, so the model has nothing to choose. aira.music finds it and plays it.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

_START = r"^\W*(?:(?:hey|hi|ok|okay|so|now|and|then|well|please|aira|can you|could you|will you|would you|just|no|i want you to|i need you to|let's|let us)\W+)*"
_HEAR = (r"(?:play|put on|start(?: playing)?|shuffle|(?:i (?:want|need|would like)|i'd like|i wanna|i feel like|i'm in the mood|i am in the mood)(?: to)?(?: (?:hear|listen(?:ing)?(?: to)?|hearing|play|for|have))?|listen to|"
         r"let me hear|give me)")
_SEEK = r"(?:search(?: up)?(?: (?:for|on spotify for|spotify for|in spotify for))?|look(?: up| for)|find(?: me)?|show(?: me)?|suggest(?: me)?|recommend(?: me)?|get me)"
_NOUN = r"(?:songs?|music|tracks?|tunes?|numbers?|melod(?:y|ies)|playlists?|play lists?|mix(?:es)?|albums?|beats?|soundtracks?|something|anything|stuff|one)"

LANGUAGES = {n: n.title() for n in ("hindi english punjabi tamil telugu malayalam kannada bengali marathi gujarati bhojpuri haryanvi rajasthani odia assamese urdu nepali sanskrit konkani sindhi kashmiri maithili dogri "
                                    "spanish french korean japanese arabic german italian portuguese russian turkish chinese mandarin persian indian").split()}
LANGUAGES |= {"bangla": "Bengali", "oriya": "Odia", "panjabi": "Punjabi", "haryanavi": "Haryanvi", "south indian": "South Indian"}
KINDS = {k: k for k in ("jazz|rock|pop|rap|classical|indie|edm|electronic|metal|country|folk|blues|soul|sufi|bollywood|tollywood|kollywood|instrumental|acoustic|piano|guitar|flute|sitar|violin|bhangra|phonk|"
                        "reggae|disco|techno|house|ambient|carnatic|hindustani|garba|synthwave|anime|punk|trap|drill|gospel|unplugged|remix|orchestral|opera|funk|grunge|latin|salsa|dubstep|trance|filmi|"
                        "ghazal|qawwali|bhajan|devotional|lullaby|item|wedding|patriotic|cinematic|nature sounds|white noise|rain sounds").split("|")}
KINDS |= {"lofi": "lo-fi", "lo fi": "lo-fi", "lo-fi": "lo-fi", "low fi": "lo-fi", "low-fi": "lo-fi", "hip hop": "hip hop", "hip-hop": "hip hop", "k-pop": "k-pop", "k pop": "k-pop", "kpop": "k-pop", "r&b": "r&b", "r and b": "r&b",
          "ghazals": "ghazal", "bhajans": "bhajan", "lullabies": "lullaby", "qawwalis": "qawwali", "bhakti": "devotional", "rapping": "rap", "remixes": "remix", "remixed": "remix"}
# how somebody feels, or what they are doing -> the word people name such playlists with
MOODS = {"happy": "happy|cheerful|joyful|joyous|good mood|great mood|uplifting|feel good|feel-good|cheer me up|lift my mood|make me smile|excited",
         "sad": "sad|low|feeling down|heart ?broken|heart ?break|break ?up|upset|crying|cry|depress(?:ed|ing)|lonely|emotional|melancholy|gloomy",
         "romantic": "romantic|romance|love|in love|valentine",
         "relaxing": "relax(?:ing|ed)?|calm(?:ing)?|peaceful|sooth(?:ing|e)|unwind|stress(?:ed)?(?: out)?|tired|exhausted|quiet|gentle|anxious", "chill": "chill(?:ing|ed)?|chill ?out|laid back|cozy|cosy", "soft": "soft|slow|mellow|light",
         "focus": "focus(?:ed|ing)?|concentrat(?:e|ing|ion)|deep work", "study": "study(?:ing)?|homework|reading|exam", "coding": "coding|code|programming", "work": "work(?:ing)?|office",
         "workout": "work ?outs?|working out|gym|exercis(?:e|ing)|running|jogging|lifting|training", "motivational": "motivat(?:ional|ing|ed?|ion)|inspir(?:ing|ational|ed)|pump(?:ed)?(?: me)?(?: up)?|hype",
         "energetic": "energetic|energy|upbeat|fast|lively|powerful|high energy", "party": "party(?:ing)?|celebrat(?:e|ing|ion)|birthday", "dance": "danc(?:e|ing|y)", "sleep": "sleep(?:ing|y)?|fall asleep|bedtime",
         "meditation": "meditat(?:e|ion|ing)|yoga|spa|mindful\\w*", "angry": "angry|anger|furious|rage", "nostalgic": "nostalgi[ac]|memories|childhood", "old": "old|older|vintage|retro|evergreen|golden|classics?|oldies",
         "new": "new|latest|newest|recent", "trending": "trending|viral|popular|famous|hit|hits|top|best|good|nice", "road trip": "road ?trips?|driv(?:e|ing)|travel(?:l?ing)?|long drive|journey", "rainy day": "rain(?:y|ing)?(?: day| weather)?|monsoon",
         "morning": "morning|wake up|waking up", "evening": "evening", "late night": "late ?night|night ?time|midnight|night", "summer": "summer", "cooking": "cook(?:ing)?|dinner", "gaming": "gam(?:ing|es?)", "sad love": "one.?sided love"}
_ERA = r"(?:(?:19|20)?\d0'?s|(?:fift|sixt|sevent|eight|ninet)ies|two thousands)"
_ERAS = {"fifties": "50s", "sixties": "60s", "seventies": "70s", "eighties": "80s", "nineties": "90s", "two thousands": "2000s"}
_MOOD = [(re.compile(rf"(?<![\w-])(?:{p})(?![\w-])", re.I), m) for m, p in sorted(MOODS.items(), key=lambda x: -len(x[0]))]
_TONGUE = re.compile(r"(?<![\w-])(?:" + "|".join(sorted(LANGUAGES, key=len, reverse=True)) + r")(?![\w-])", re.I)
_KIND = re.compile(r"(?<![\w-])(?:" + "|".join(map(re.escape, sorted(KINDS, key=len, reverse=True))) + r")(?![\w-])", re.I)
_YEARS = re.compile(rf"(?<![\w-]){_ERA}(?![\w-])", re.I)

# words that say nothing about the music itself
_FILL = re.compile(r"(?<![\w'-])(?:some|any|a|an|the|me|my|few|couple|bit|little|really|very|so|kind|type|types|sort|of|for|to|in|on|with|from|that|which|is|are|it|i|i'm|i am|am|we|we're|you|your|us|feel|feeling|like|mood|vibes?|and|or|but|"
                   r"while|when|because|as|today|now|right|please|spotify|app|language|languages|based|genre|style|random|different|other|another|more|again|time|will|would|can|make|makes|makes me|help|helps|keep|keeps|up|at|be|being|"
                   r"having|have|had|day|weather|here|there|this|something|anything|stuff|one|ones|need|want|wants|listen|listening|hear|play|playing|put|start|search|find|look|then|suitable|perfect|meant|bad|just|going|go|gonna|get|"
                   r"do|doing|all|only|not|too|much|lot|lots|also|good|nice|"
                   + _NOUN[3:-1] + r")(?![\w'-])", re.I)
# "play" of another kind
_NOT_MUSIC = re.compile(r"\b(?:video|videos|movie|film(?! songs?)|episode|series|youtube|netflix|game|chess|cards|cricket|football|recording|file|files|folder|folders|downloads|\w+\.(?:mp3|wav|mp4|m4a|flac)|reminder|note|idea|computer|laptop|"
                        r"volume|website|neox|chromium|firefox|wikipedia|research|papers?|vlc|podcast|audiobook|news)\b", re.I)
_CONTROL = re.compile(r"\b(?:next|previous|last|same|current|first|second|third)\s+(?:song|track|one|music)\b|\b(?:song|music|it|that|this) (?:again|back)\b|\b(?:how many|add|remove|delete|follow|unfollow|like this|save|download|share|"
                      r"remind|don'?t|do not|stop|pause|quieter|louder)\b", re.I)
_ON_SPOTIFY = re.compile(r"\s*\b(?:(?:on|in|from|using|with)\s+(?:the\s+)?spotify(?: app)?)\b|\bspotify\b", re.I)
_OPEN_FIRST = re.compile(_START + r"(?:open|launch|start|go (?:to|into))\s+(?:up\s+)?(?:the\s+)?spotify(?: app)?\W+(?:(?:and|then|to)\W+)*(?=\w)", re.I)
_TAIL = re.compile(r"(?:\W*\b(?:please|now|for me|and play (?:it|that|them|one|the first(?: one| song)?)|then play (?:it|that|them)|to listen(?: to)?|right now|again)\b)+\W*$", re.I)
_AND_PLAY = re.compile(r"\b(?:and|then)\s+(?:then\s+)?play\b", re.I)


@dataclass(frozen=True)
class Wanted:
    words: str                       # what to search for
    kind: str                        # "song", "artist" or "mix" (a playlist of that kind)
    show: bool = False               # asked to look for it, not to play it
    name: str = ""                   # as it was said: a playlist or folder of just this name comes first


def _parts(text: str) -> tuple[list[tuple[int, str]], str]:
    """The moods, kinds, languages and years in it, in the order said; and what is left when they and the small words are gone."""
    got, rest = [], text
    for r, name in [(_KIND, lambda m: KINDS[m.lower()]), (_YEARS, lambda m: _ERAS.get(m.lower(), m.replace("'", ""))), (_TONGUE, lambda m: LANGUAGES[m.lower()])] + [(p, lambda m, n=n: n) for p, n in _MOOD]:
        for m in list(r.finditer(rest)):
            got.append((m.start(), name(m.group())))
        rest = r.sub(lambda m: " " * len(m.group()), rest)
    return sorted(got), re.sub(r"[\W_]+", " ", _FILL.sub(" ", rest)).strip()


def _mix(text: str) -> str:
    """The search words for music of a kind, or "" if none was named. A weak word such as "good" counts only if nothing better is there."""
    names = list(dict.fromkeys(n for _, n in _parts(text)[0]))
    strong = [n for n in names if n != "trending"] or names
    if re.search(r"\b(?:cheer me up|lift my mood|make me (?:smile|happy)|feel better)\b", text, re.I):
        strong = ["happy"] + [n for n in strong if n not in ("happy", "sad", "angry", "relaxing")]
    order = {n: i for i, n in enumerate(strong)}
    strong.sort(key=lambda n: (n in LANGUAGES.values(), order[n]))            # "sad Hindi", the way such playlists are called
    return " ".join(strong[:4])


def wanted(task: str) -> Wanted | None:
    """None: no music that has to be looked for was asked for."""
    w = _wanted(task)
    if not w:
        return None
    m = re.match(_START + rf"(?:{_HEAR})\b\W*(?:some\s+|the\s+|a\s+)?(?P<n>.*)$", _OPEN_FIRST.sub("", " ".join(task.split())), re.I)
    return Wanted(w.words, w.kind, w.show, _TAIL.sub("", _ON_SPOTIFY.sub(" ", m["n"])).strip(" ,.?!") if m else "")


def _wanted(task: str) -> Wanted | None:
    task = " ".join(task.replace("’", "'").split())
    said = _OPEN_FIRST.sub("", task)
    if _NOT_MUSIC.search(said) or _CONTROL.search(said) or len(said) > 200:
        return None
    # "I'm feeling low, play some music": the reason comes first
    why, ask = "", said
    if not re.match(_START + rf"(?:{_HEAR}|{_SEEK})\b", said, re.I):
        m = re.match(rf"^(?P<why>.{{3,90}}?)\W+(?:(?:so|and|then|please|can you|could you)\W+)*(?P<ask>(?:{_HEAR}|{_SEEK})\b.*)$", said, re.I)
        if not m:
            return None
        why, ask = m["why"], m["ask"]
        if not re.search(r"\b(?:i'?m|i am|i feel|feeling|it'?s|it is|we'?re|we are|i have|i've|i had|my day|i need|i want|time (?:to|for))\b", why, re.I):
            if not re.search(r"[.!?,]\W*$", said[:m.start("ask")]):         # "Open Chrome and play some jazz": two things to do
                return None
            why = ""
    m = re.match(_START + rf"(?:(?P<seek>{_SEEK})|(?P<hear>{_HEAR}))\b\W*(?P<what>.*)$", ask, re.I)
    if not m:
        return None
    seek, on_spotify, what = bool(m["seek"]), bool(_ON_SPOTIFY.search(task)), _TAIL.sub("", _ON_SPOTIFY.sub(" ", m["what"])).strip(" ,.?!")
    show = seek and not _AND_PLAY.search(ask) and ask == said
    noun = re.search(rf"\b{_NOUN}\b", what, re.I)
    if seek and not on_spotify and not re.search(r"\b(?:songs?|music|playlists?|play lists?|tracks?|tunes?|albums?)\b", ask, re.I):
        return None
    if re.search(r"\b(?:my|our|the)\b.*\bplay\s?lists?\b|\blibrary\b|\blike[ds]?\s+songs?\b", what, re.I):
        return None                                                           # their own: aira.music looks for it by name
    # "songs like Tum Hi Ho": playlists with it
    if a := re.search(rf"\b(?:songs?|music|something|tracks?)\s+(?:like|similar to)\s+(?P<n>[^,?!]{{2,60}})$", what, re.I):
        if _parts(a["n"])[1] and not re.fullmatch(r"(?:this|that|it|these|those)(?: one| song)?", a["n"].strip(), re.I):
            return Wanted(a["n"].strip(" ."), "mix", show)
    # a singer: "songs by Arijit Singh", "some Arijit Singh songs"
    if a := re.search(rf"\b(?:songs?|music|something|anything|tracks?|hits|album|playlist)\s+(?:by|of|from)\s+(?:the (?:singer|band|artist)\s+)?(?P<who>[^,?!]{{2,60}})$", what, re.I):
        if not _parts(a["who"])[1]:                                           # "songs of love"
            return Wanted(q, "mix", show) if (q := _mix(why + " " + what)) else None
        if not re.match(r"(?:the|my|this|that)\b.*\b(?:movie|album)\b", a["who"], re.I):
            extra = _mix(what[:a.start("who")])
            return Wanted(" ".join(x for x in (a["who"].strip(" ."), extra) if x and x != "trending"), "artist", show)
    # one song: "the song Kesariya", "Believer by Imagine Dragons"
    if s := re.search(r"\b(?:song|track)\s+(?:(?:called|named|which is|titled)\s+)?(?P<n>(?!(?:for|that|which|to|in|from|on|with|about|when|while|like|based|of|if|because|please|now)\b)[^,?!]{2,80})$", what, re.I):
        if _parts(s["n"])[1]:
            return Wanted(s["n"].strip(" ."), "song", show)
    if re.search(r"\w\s+by\s+\w", what, re.I) and not re.match(r"(?:me|us|someone)\b", what, re.I):
        return Wanted(re.sub(r"\s+by\s+", " ", re.sub(r"^(?:me|the|some)\s+", "", what, flags=re.I), flags=re.I), "song", show)
    left = _parts(what)[1]
    if not left:
        q = _mix(f"{why} {what}")
        return Wanted(q, "mix", show) if q and (noun or why or _TONGUE.search(what) or _KIND.search(what)) else None
    if noun and re.search(r"\b(?:songs|music|hits)\W*$", what, re.I) and len(left.split()) <= 4:
        name = re.sub(r"^(?:(?:some|any|the|a|few|me|all|more)\s+)+|\s*\b(?:songs|music|hits)\W*$", "", what, flags=re.I).strip()
        if name:
            return Wanted(name, "artist", show)
    if on_spotify and re.match(r"\w", what) and len(what.split()) <= 10:
        return Wanted(re.sub(r"^(?:(?:me|the|a|some)\s+)+|\s+(?:song|track)$", "", what, flags=re.I).strip(), "song", show)
    if (n := re.match(r"(?:the |a )?(?P<n>[^,?!]{2,80}?)\s+(?:song|track)$", what, re.I)) and _parts(n["n"])[1]:
        return Wanted(n["n"], "song", show)
    # "songs for when it rains and I miss home": the mood words in it have to do
    q = _mix(f"{why} {what}")
    return Wanted(q, "mix", show) if q and noun else None
