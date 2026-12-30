"""Talking to AIRA without the talk key: her name, follow-ups, cutting in, and "Yes, AIRA".

ear.py cuts the sound into pieces of speech; piece() decides what each one is. Speech that is not for her is dropped, unwritten.
What this may approve is decided in approval.hands_free() and checked again by the broker.
"""
from __future__ import annotations

import queue
import re
import threading
import time
from concurrent.futures import Future, ThreadPoolExecutor
from typing import Callable

from . import wake
from .approval import classify, hands_free
from .ear import Cutter, Ear, Heard
from .voice import unloop

FOLLOW, FOLLOW_ASKED = 8.0, 15.0     # seconds one can go on without her name: after an answer, after a question of hers
IN_A_ROW = 4                         # after this many without her name it takes the name again: it may be a film talking to her
ECHO = 0.6                           # seconds after her last word in which her voice may still be in the room
NEAR = -32.0                         # dB: something quieter than this, without her name, is not somebody talking to her
SURELY = 0.99                        # the detector can hardly be surer
LOW = 0.1                            # detector values below this are not worth writing down
HOLD, HOLD_NAMED = 2.5, 12.0         # she waits this long, at most, for somebody's talk before she goes on; longer once her name was in it
NEEDS_HAND = "For this one I need a click in my window, or your yes with the talk key."
NEEDS_NAME = "If that was for me, say yes with my name, or press Yes."
AGAIN = "Now I've asked. Is that a yes?"     # the yes came before the question was over
SAY_YES = "Was that a yes? Say yes with my name, or use the buttons."      # without the words that approve: her own voice must not be able to
KNOWN = frozenset("""yes yeah yep yup hey hi okay ok please i'm i am sure do it go ahead close no open play pause stop start wake up sleep home back what what's how when who where which is are can
    you want to tell show me write make create delete remove find search set turn put change type press remind volume brightness browser terminal calculator file folder playlist song songs""".split())
LOCKED = "Your screen is locked. Unlock it, and I'm all yours."


def _plain(text: str) -> list[str]:
    return re.findall(r"[a-z0-9']+", text.lower())


class FreeTalk:
    def __init__(self, shell, write: Callable[[bytes], str], tidy: Callable[[str], str], locked: Callable[[], bool] = lambda: False,
                 chime: Callable[[], None] = lambda: None, cutter=Cutter, ear=Ear):
        """write: whisper's raw words, without its hint (with it, it repeats her name over and over). tidy: voice.normalise_transcript."""
        self.shell, self.write, self.tidy, self.locked, self.chime = shell, write, tidy, locked, chime
        self.open_until, self.unnamed, self.asked = 0.0, 0, False
        self.high = 0.5
        self._work: queue.Queue = queue.Queue()
        self._held = 0.0                          # when she was paused; 0 = she is not
        self._told_locked = False
        self._told: set[tuple] = set()            # (request, line): she explains how to say yes once, and does not go on repeating it
        self._begun: tuple[int, Future] | None = None          # the pause whisper already works on: its number, and the words
        self._early = ThreadPoolExecutor(1, "early-words")
        self.ear = ear(cutter(self.piece, self.somebody, self.name, short=lambda: self.shell.speaker.speaking, on_rest=self.rest,
                              echo=lambda: self.shell.speaker.speaking or time.perf_counter() - self.shell.speaker.ended < ECHO), self._problem)
        threading.Thread(target=self._run, name="free-talk", daemon=True).start()

    # ------------------------------------------------------------ on and off
    @property
    def on(self) -> bool:
        return self.ear.on

    @property
    def hearing(self) -> bool:
        """Somebody is speaking now."""
        return self.on and getattr(self.ear.cutter, "speech", False)

    def switch(self, on: bool) -> None:
        self.ear.listen(on)
        self.open_until = 0.0
        self._go_on()
        self.tell()

    def tell(self) -> None:
        self.shell.publish(self.shell.ear_state())

    def _problem(self, text: str) -> None:
        self.shell.note(text + ".")

    def close(self) -> None:
        self._work.put(None)
        self.ear.close()

    # ------------------------------------------------------------ what the ear says (its thread: quick work only)
    def somebody(self) -> None:
        """Speech began. If she is talking, she waits to find out whether it is for her."""
        if self.shell.speaker.speaking and not self.shell.talking:
            self._hold(HOLD)

    def name(self) -> None:
        """The detector is sure of her name before the sentence is over."""
        if self._held:
            self._hold(HOLD_NAMED)
        if not self.shell.talking:
            self.shell.quiet.down()

    def rest(self, h: Heard) -> None:
        """A pause, and perhaps the end: whisper begins now. Nothing else happens before the piece is over, and if the talk goes on the words are thrown away."""
        if self._begun:
            self._begun[1].cancel()                # not begun yet: then it needn't
            self._begun = None
        if self.on and not self.shell.talking and self._worth(h):
            self._begun = h.rest, self._early.submit(self._words, h)

    def _worth(self, h: Heard) -> bool:
        """Whether whisper has to look at it at all."""
        return bool(self.shell.question or h.early or self.shell.speaker.speaking or h.started < self.open_until and h.loud >= NEAR or h.score >= LOW)

    def _words(self, h: Heard) -> str:
        return unloop(self.write(h.pcm))

    def _raw(self, h: Heard) -> str:
        if h.words:
            try:
                return h.words.result(60)
            except Exception:
                pass                               # then from the whole piece
        return self._words(h)

    def piece(self, h: Heard) -> None:
        begun, self._begun = self._begun, None     # only the microphone's thread touches this
        if begun and begun[0] == h.rest:           # nothing was said after that pause: these are the words of the whole piece
            h.words = begun[1]
        if self._held:
            self._hold(HOLD_NAMED)                 # until decide() knows whether it was for her
        self._work.put(h)

    def _hold(self, seconds: float) -> None:
        self._held = held = time.perf_counter()
        self.shell.speaker.pause()
        t = threading.Timer(seconds, self._go_on, (held,))
        t.daemon = True
        t.start()

    def _go_on(self, held: float | None = None) -> None:
        if held is None or held == self._held:
            self._held = 0.0
            self.shell.speaker.resume()

    # ------------------------------------------------------------ deciding
    def _run(self) -> None:
        while (h := self._work.get()) is not None:
            try:
                if h.pcm:                          # empty: it went on too long and was dropped
                    self.decide(h)
            except Exception as exc:
                self.shell.note(f"I couldn't hear that ({type(exc).__name__}: {exc}).")
            finally:
                self._go_on()
                if not self.shell.talking:
                    self.shell.quiet.up()

    def answered(self, asked: bool = False) -> None:
        """She has finished speaking."""
        if self.on and not self.locked():
            self.open_until, self.asked = time.perf_counter() + (FOLLOW_ASKED if asked else FOLLOW), asked
            self.tell()

    def decide(self, h: Heard) -> str:
        """What the piece was, for the tests: "", "yes", "no", "stop", "call", "command", "sleep", "deaf"."""
        s = self.shell
        if not self.on or s.talking or h.started <= s.let_go and h.ended >= s.key_down:
            return ""                              # the talk key has this one
        pending, talking, window = s.question, h.early or s.speaker.speaking, h.started < self.open_until and h.loud >= NEAR
        if not (pending or talking or window or h.score >= LOW):
            return ""
        raw = self._raw(h)
        return self._decide(h, raw, talking, window, s.question if pending is None else pending)

    def _decide(self, h: Heard, raw: str, talking: bool, window: bool, pending) -> str:
        s = self.shell
        if talking and self._herself(raw):
            return ""
        c = wake.read(raw, h.score, self.high, LOW)
        if pending is not None and not pending.done.is_set():
            return self._answer(pending, h, raw, c)
        if talking and c.called and not re.search(r"\w", c.rest) and h.score < wake.SURE and not wake.plain_name(raw):
            return ""                              # a hum or a line of a song: she goes on speaking
        if talking and not c.called and h.loud < NEAR and (wake.STOP.match(raw) or wake.STOP_OVER.match(raw)):
            return ""                              # as faint as that: somebody else, or the room
        if any(wake.STOP.match(w) for w in (raw, c.rest)) and (talking or window or c.called) or talking and not s.quiet.music and wake.STOP_OVER.match(raw):
            s.speaker.interrupt()
            self.open_until = 0.0
            self.tell()
            return "stop"
        if not c.called and not talking and not s.quiet.music and h.score >= SURELY and len(_plain(raw)) > 4 and not (window and self.asked):
            self.chime()                           # her name was in it for certain, and whisper wrote something else: she listens for the request
            self.answered(asked=True)
            return "call"
        if not c.called and (talking or not window or not re.search(r"\w", raw) or wake.NOTHING.match(raw)):
            return ""
        if not c.called and not self.asked and not wake.REQUEST.match(self.tidy(raw) or raw):
            return ""                              # she asked nothing, and it is no request: it is for somebody else
        if c.called:
            self.unnamed = 0
        else:
            self.unnamed += 1
            if self.unnamed > IN_A_ROW:
                return ""
        s.speaker.interrupt()
        return self._do(c.rest if c.called else raw, c.called)

    def _herself(self, raw: str) -> bool:
        """What is left of her own voice in the microphone."""
        said, own = _plain(raw), _plain(self.shell.speaker.saying)
        if len(said) < 2 or not own or wake.STOP.match(raw) or wake.STOP_OVER.match(raw):
            return False
        return sum(w in own for w in said) / len(said) >= 0.7

    def _answer(self, p, h: Heard, raw: str, c: wake.Call) -> str:
        """While she waits for a yes or no. A no counts from anybody; a yes only with her name, after the question, and for a few things."""
        s = self.shell
        if any(classify(w) == "no" or wake.STOP.match(w) for w in (raw, wake.read(raw, 1.0).rest)):       # whoever says it, and however unsure her name is
            s.publish({"event": "you", "text": raw, "via": "voice"})
            s.answer(p.id, False)
            return "no"
        if self.locked():
            return ""                              # her question is not for whoever is in the room now
        after = p.asked_at is not None and h.started > p.asked_at
        small = hands_free(p.tool, p.args)
        if c.yes or c.called and "yes" in (classify(c.rest), classify(wake.around_name(raw))):
            s.publish({"event": "you", "text": "Yes, AIRA.", "via": "voice"})
            if not after:
                s.ask_again(p, AGAIN)
            elif not small:
                self._tell_once(p, NEEDS_HAND)
            elif s.answer(p.id, True, hands_free=True):
                return "yes"
        elif c.called and after:                   # for her, but no clear answer
            self._tell_once(p, SAY_YES if small else NEEDS_HAND)
        elif classify(raw) == "yes" and after:
            self._tell_once(p, NEEDS_NAME if small else NEEDS_HAND)
        return ""

    def _tell_once(self, p, line: str) -> None:
        if (p.id, line) not in self._told:
            self._told.add((p.id, line))
            self.shell.ask_again(p, line)

    def _do(self, rest: str, called: bool) -> str:
        s = self.shell
        if self.locked():
            if called and not self._told_locked:
                self._told_locked = True
                s.say(LOCKED)
            return ""
        self._told_locked = False
        if called and wake.HOME.match(rest):
            if re.search(r"home|back", rest, re.I) and s.orch is not None:
                s.say(s.orch.persona.welcome())
            else:
                self.chime()
            self.answered(asked=True)              # somebody called her: whatever comes next is for her
            return "call"
        if wake.SLEEP.match(rest):
            s.sleep()
            return "sleep"
        if wake.DEAF.match(rest):
            s.listen(False)
            s.say("Okay, I'm not listening any more. Turn me back on with the button in my window. The talk key still works.")
            return "deaf"
        text = self.tidy(rest)
        if not text:
            return ""
        self.open_until = 0.0
        self.tell()
        s.said(text)
        return "command"
