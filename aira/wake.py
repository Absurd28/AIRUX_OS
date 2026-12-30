"""Was that AIRA's name? The one place that decides it, for the open panel and for the listener that opens it.

Two witnesses. The detector (data/wake_aira.npz, trained by scripts/train_wake.py on computer voices only) hears the sound of "Hey AIRA"
and "Wake up AIRA" but not the words; whisper writes the words but often spells the short name as another word. With words after the
name whisper is good; "Hey AIRA" alone it gets right in about one of three.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import numpy as np

from .tts import MODELS

STEP = 1280                          # 80 ms at 16 kHz: how often the detector looks
FRAMES, BANDS, HOP = 76, 32, 8       # what the sound-feature model looks at
OURS = Path(__file__).parent / "data" / "wake_aira.npz"

# whisper's spellings of the name, all seen in tests; WEAK ones are also other words, so the detector must agree
_STRONG = r"(?:a[iy]e?y?r+a|e[iy]e?ra|i-?y?ra|iro|ary?a|ary|h-?i-?ra|ay-?ra|a-?i-?r-?a|iyar|a[iy]da|a[iy]na)"
_WEAK = r"(?:a[iy]la|iris|iron|ir[ea]n|ida|ina|anna|ora|iver|ivan|iwan|irene|ira[nqs]|eric|aria|era|either|i (?:will|run|work|rest))"
_GREET = r"(?:hey+|hay|hei|hi|he|ok(?:ay)?|hello|yes|yeah|wake up)"
_JOINED = r"(?:h['e]?-?a?h?[ae]?[iy]-?[iy]?a?-?ra|h['a]*[ae][iy]a?ra|ha[ae]ira|hehaira|p\.? ?ira)"         # "Heira", "Haeira", "H'ayra", "HAY-I-RA"
_CALL = re.compile(rf"^\W*(?:(?P<greet>{_GREET})\W+)?(?P<name>(?P<strong>{_STRONG})|(?P<weak>{_WEAK}))\b\W*(?P<rest>.*)$", re.I | re.S)
_CALL_NEW = re.compile(r"^\W*(?:hey+|hi|hello|ok(?:ay)?|wake up)\W+(?!hey|hi)[aeioh][\w'-]*a\b\W*(?P<rest>.*)$", re.I | re.S)     # "Hey Aayara": a spelling not seen before
_CALL_JOINED = re.compile(rf"^\W*(?P<name>{_JOINED})\b\W*(?P<rest>.*)$", re.I | re.S)
_END = re.compile(rf"^(?P<rest>.+?)\W+{_STRONG}\W*$", re.I | re.S)               # "stop, AIRA"
# whisper plainly heard another word: then the detector alone is not enough
_OTHER = re.compile(r"\b(?:early|sure|sir|siri|sarah|maya|google|alexa|steel|steam|new era|ryan|later|now|please|there|everyone|guys|man|boss|mom|dad)\b", re.I)
# the name came out as something odd, but a request follows: "Hey eyed open Notepad"
_THEN = re.compile(r"^\W*(?P<odd>[\w'-]+(?:\W+[\w'-]+){0,3}?)\W+(?P<rest>(?:open|close|play|pause|next|stop|remind|tell me|show|read|write|make|create|delete|find|search|set|turn|what'?s?|"
                   r"how|when|who|where|can you|could you|give me|lock|undo|minimi[sz]e|maximi[sz]e|switch|move|type|press|remember|cancel|add)\b.*)$", re.I | re.S)
SURE = 0.9                           # what the detector must say when whisper wrote "Yes, I will" for "Yes, AIRA": this one approves things
# Without the name in whisper's words the sound alone decides. "Yeah, right" and "Yes, I am" can reach 0.94.
ODD = 0.97
# What the detector must say to open the closed panel: whisper wrote her name; it wrote it only with the hint; it wrote a real name like hers.
# Chosen on voices kept out of the training: 98 of 108 calls opened her, and none of 288 other sentences.
HEARD, HINTED, ALIKE = 0.1, 0.2, 0.7
YES_WORDS = re.compile(r"^(?:yes|yeah|yep)$", re.I)

STOP = re.compile(r"^\W*(?:(?:no|ok(?:ay)?|please|hey)\W+)*(?:stop|wait|enough|quiet|silence|shut up|be quiet|hold on|one (?:moment|second)|that'?s enough|never ?mind)\b\W*"
                  r"(?:(?:it|that|there|talking|speaking|please|now|stop|wait)\W*)*$", re.I)
# While AIRA talks, whisper hears people less well: "Either stop." for "AIRA, stop", and "with" for "Wait". Going quiet does no harm,
# so any short piece that ends with "stop" counts then.
STOP_OVER = re.compile(r"^\W*(?:[\w']+\W+){0,3}\w*sto(?:p|ff)\W*$|^\W*(?:with|weight|wade|wit|quit)\W*$", re.I)
SLEEP = re.compile(r"^\W*(?:(?:you can|i want you to|you should|you may|please|now|okay|ok|let's|let us|we|you|can|should|it's time to|time to|aira|hey)\W+)*(?:go (?:back )?to sleep|good ?night|(?:good ?)?bye(?: ?bye)?|see you(?: later| tomorrow)?|sleep now|close yourself|shut yourself down|go away)\b(?:\W*(?:now|please|again|for now|then|aira|okay|ok))*\W*$", re.I)
DEAF = re.compile(r"^\W*(?:please\W+)?(?:stop listening|don'?t listen|turn off (?:the|your) (?:microphone|mic))\b.{0,12}$", re.I)
HOME = re.compile(r"^\W*yes\W+(?:i am|i'm|im) (?:home|back)\W*$|" + r"^\W*(?:i am|i'm|im) (?:home|homes|back|here|back home)\W*$|^\W*(?:daddy'?s|dad'?s|boss is) home\W*$|^\W*(?:wake up)?\W*$", re.I)


# in the seconds after an answer: a sound or a false start ("or", "Um", "Nothing, just"), no request
NOTHING = re.compile(r"^\W*(?:(?:u+[mh]+|h+m+|m+h*m*|a+h+|o+h+|e+r+m*|or|and|so|but|well|like|just|nothing|the|a|i|you)\b\W*)+$", re.I)


def plain_name(text: str) -> bool:
    """whisper wrote the name itself, not a word that is like it."""
    m = _CALL.match(text)
    return bool(m and m["strong"] or _CALL_JOINED.match(text) or _END.match(text))


# whisper with this hint writes one of these names for hers, where it would write "Hi, I'm it" or "Okay, error" without it; other sentences stay what they are
NAMES = "Aira, Iris, Aria, Arian, Ira, Siri, Sarah, Maya, Ryan."
_LIKE_HERS = re.compile(r"^\W*(?:(?:and|oh|so)\W+)?(?:hey+|hay|hei|hi|he|ok(?:ay)?|it'?s okay|hello|wake up)\W+(?:aira|ayra|eira|ira|era|(?P<real>iris|aria|arian|irene))\b\W*(?P<rest>.*)$", re.I | re.S)


def opens(raw: str, score: float, again: Callable[[], str]) -> str | None:
    """While the panel is closed: what was said after her name, or None if she was not called. again: the same sound written with the hint NAMES.

    Both witnesses are needed, and the detector alone never is enough, however sure it is: everyday sound can reach 0.97 and more. If whisper
    wrote the name itself, the detector must only not object. If not, whisper must hear a greeting and a name like hers with the hint, and the
    detector must be surer, most of all if that is a name people have: "Hey Iris" sounds almost the same."""
    if STOP.match(raw) or SLEEP.match(raw):
        return None
    if plain_name(raw) and score >= HEARD:
        c = read(raw, score, HEARD, HEARD, awake=False)
        return c.rest if c.called and not c.yes else None
    if score < HINTED or not (m := _LIKE_HERS.match(again())) or score < (ALIKE if m["real"] else HINTED):
        return None
    rest = m["rest"].strip()
    return rest if not re.search(r"\w", rest) or REQUEST.match(rest) or HOME.match(rest) or rest.endswith("?") else None


_FILL = re.compile(r"\b(?:hey+|hi|ok(?:ay)?|please|u+[mh]+|i'?m)\b", re.I)


def around_name(text: str) -> str:
    """What was said besides the name and small words, to see whether it was a yes ("Okay, yes, AIRA"). "" if whisper did not write the name."""
    return " ".join(re.findall(r"[\w']+", _FILL.sub(" ", re.sub(rf"\b{_STRONG}\b", " ", text, flags=re.I)))) if plain_name(text) else ""


# what somebody says without the name, in the seconds after an answer. Anything else then is not for AIRA ("See you then", "created", "He is not here").
_LEAD = (r"^\W*(?:(?:please|now|and|then|okay|ok|also|just|so|but|no|yes|yeah|hey|the|this|that|my|a|any|some|first|again|aira|can you|could you|will you|would you|you can|i want you to|i want to|i want|"
         r"i need you to|i need to|i need|i'd like(?: you)? to|i would like(?: you)? to|let's|let us|want to)\W+){0,6}")
REQUEST = re.compile(_LEAD + r"(?:(?:open|close|play|pause|next|previous|skip|resume|stop|start|remind|tell|show|read|write|make|create|delete|remove|find|search|look|set|setting|turn|put|change|switch|"
                     r"move|type|press|remember|forget|cancel|add|lock|undo|minimi[sz]e|maximi[sz]e|rename|copy|save|check|calculate|count|explain|give|summari[sz]e|research|restart|shut|install|update|"
                     r"uninstall|convert|name|call it|say|repeat|again|increase|decrease|raise|lower|louder|quieter|mute|unmute|go to|take|bring|help me|do (?:it|that|this|the|close|open)|send|translate|watch|"
                     r"draft|edit|replace|sort|list|google|what'?s?|how'?s?|when|who'?s?|where'?s?|why|which|is|are|do you|does|did|have you|volume|brightness|percent\w*|songs?|liked songs|playlist|music|"
                     r"spotify|neox|browser|terminal|settings|calculator|files?|folders?|desktop|thanks?|thank you|good (?:morning|night|evening|afternoon|job))\b|\d+ ?%)|^\W*(?:and|or|but|also|then)\b.{3,}\?\W*$", re.I)


@dataclass
class Call:
    called: bool                     # the name was said, to AIRA
    rest: str = ""                   # what was said besides it
    yes: bool = False                # "Yes, AIRA"


def read(text: str, score: float, high: float = 0.5, low: float = 0.1, awake: bool = True) -> Call:
    """text: whisper's raw words. score: the detector's highest value during it, 0 to 1."""
    m = _CALL.match(text)
    if m:
        greet, rest = (m["greet"] or "").lower(), m["rest"].strip()
        strong = bool(m["strong"])
        if YES_WORDS.match(greet):
            hers = strong or score >= SURE and not re.search(r"\w", rest)       # "Yes, I will do it tomorrow" is not for AIRA
            return Call(hers, rest, hers and not re.search(r"\w", rest))
        if greet and (strong and score >= low or score >= max(high, SURE)) or strong and not greet and (score >= low or rest):
            return Call(True, rest)
    elif (m := _CALL_JOINED.match(text)) and score >= low:
        return Call(True, m["rest"].strip())
    elif (m := _END.match(text)) and score >= low:
        return Call(True, m["rest"].strip(" ,.-"))
    then = SURE if awake else ODD            # a request follows, or a greeting comes first: enough while the panel is open, not to open it
    if score >= then and (m := _CALL_NEW.match(text)):
        return Call(True, m["rest"].strip())
    if score >= then and (m := _THEN.match(text)) and len(text.split()) <= 12 and not _OTHER.search(m["odd"]):
        return Call(True, m["rest"].strip())
    if awake and score >= ODD:               # "Yeah I know I want you to close it": the name is somewhere in it
        said = text.split()
        for k in range(min(5, len(said) - 1)):
            if not _OTHER.search(" ".join(said[:k])) and REQUEST.match(rest := " ".join(said[k:])):
                return Call(True, rest)
    # The sound was right, and whisper has only odd words for it. With no word at all it was no call.
    if score >= ODD and 1 <= len(re.findall(r"\w+", text)) <= 4 and not _OTHER.search(text):
        return Call(True, "")
    return Call(False, text)


class Features:
    """Sound in pieces of 80 ms -> 96 numbers for each, looking back about 0.8 s."""

    def __init__(self, folder: Path = MODELS):
        import onnxruntime as ort
        o = ort.SessionOptions()
        o.inter_op_num_threads = o.intra_op_num_threads = 1
        o.log_severity_level = 3
        self._mel, self._emb = (ort.InferenceSession(str(folder / f), o, providers=["CPUExecutionProvider"]) for f in ("melspectrogram.onnx", "embedding_model.onnx"))
        self.reset()

    def reset(self) -> None:
        self._tail = np.zeros(480, "float32")
        self._bands = np.ones((FRAMES, BANDS), "float32")

    def _spectrum(self, x: np.ndarray) -> np.ndarray:
        return self._mel.run(None, {"input": x[None].astype("float32")})[0].reshape(-1, BANDS) / 10 + 2

    def feed(self, x: np.ndarray) -> np.ndarray:
        """x: STEP samples, 16-bit values."""
        x = x.astype("float32")
        new = self._spectrum(np.concatenate([self._tail, x]))[-HOP:]
        self._tail = x[-480:]
        self._bands = np.concatenate([self._bands, new])[-FRAMES:]
        return self._emb.run(None, {"input_1": self._bands[None, :, :, None]})[0].reshape(96)

    def whole(self, x: np.ndarray) -> np.ndarray:
        """All of a recording at once, as feed() would give it: (steps, 96)."""
        n = len(x) // STEP
        s = np.concatenate([np.ones((FRAMES, BANDS), "float32"), self._spectrum(np.concatenate([np.zeros(480, "float32"), x[:n * STEP].astype("float32")]))[-n * HOP:]])
        w = np.stack([s[(i + 1) * HOP:(i + 1) * HOP + FRAMES] for i in range(n)])
        return np.concatenate([self._emb.run(None, {"input_1": w[i:i + 64, :, :, None]})[0].reshape(-1, 96) for i in range(0, n, 64)])


class Detector:
    """Three small networks over the last LOOK steps of features. The value is their average: what one gets wrong, the others often don't."""

    def __init__(self, file: Path = OURS):
        d = np.load(file)
        self.w = [d[k] for k in ("w1", "b1", "w2", "b2", "w3", "b3")]
        self.mean, self.std, self.look = d["mean"], d["std"], int(d["look"])
        self.features = Features()
        self.reset()

    def reset(self) -> None:
        self.features.reset()
        self._last = np.zeros((self.look, 96), "float32")
        self._fed = 0

    def judge(self, x: np.ndarray) -> np.ndarray:
        """(n, look, 96) -> n values from 0 to 1."""
        w1, b1, w2, b2, w3, b3 = self.w                                       # each: (networks, ...)
        h = ((x - self.mean) / self.std).reshape(len(x), -1)
        h = np.maximum(h @ w1 + b1[:, None], 0)
        h = np.maximum(h @ w2 + b2[:, None], 0)
        return (1 / (1 + np.exp(-np.clip(h @ w3 + b3[:, None], -30, 30)))).mean(0)[:, 0]

    def feed(self, x: np.ndarray) -> float:
        self._last = np.concatenate([self._last[1:], self.features.feed(x)[None]])
        self._fed += 1
        return float(self.judge(self._last[None])[0]) if self._fed >= self.look else 0.0
