"""Hearing without the talk key: the microphone is always on, and this cuts what it hears into pieces of speech.

The sound stays in memory, a few seconds at a time, and is never written to disk. A small network (Silero VAD) says whether somebody
is speaking; the detector in wake.py scores every piece for AIRA's name.
"""
from __future__ import annotations

import collections
import ctypes
import os
import shutil
import signal
import subprocess
import threading
import time
from concurrent.futures import Future
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import numpy as np

from .tts import MODELS
from .wake import STEP, Detector

RATE, FRAME = 16000, 512             # 32 ms: the piece Silero VAD wants
SPEECH, STILL = 0.5, 0.35            # it says "speech" from here, and "silence" below this
START = 3                            # frames of speech in a row before it counts (about 0.1 s)
END = 0.7                            # seconds of silence that end what somebody says
REST = 0.2                           # after this much silence whisper may begin on what was heard so far; the piece still ends only after END
END_SHORT = 0.35                     # the same while AIRA is speaking: "stop" must work fast
OVER, START_OVER = -40.0, 4          # while AIRA speaks, only frames at least this loud (dB) count, and it takes this many, or what is left of
                                     # her own voice would interrupt her
BEFORE = 0.6                         # seconds kept from before the speech started
LONGEST = 30.0                       # a piece longer than this is a film or a conversation, not a request


@dataclass
class Heard:
    pcm: bytes
    started: float                   # time.perf_counter() at its start
    ended: float                     # when the speaking stopped
    score: float                     # the detector's highest value
    early: bool = False              # cut short while AIRA was speaking
    loud: float = 0.0                # its loudest 32 ms, in dB
    rest: int = 0                    # the number of the pause it ended with, the same as on_rest() was given; 0 if there was none
    words: Future | None = None      # what whisper makes of it, if it began in that pause


def loudness(frame: np.ndarray) -> float:
    return float(20 * np.log10(np.sqrt(np.mean((frame.astype("float32") / 32768) ** 2)) + 1e-9))


class Vad:
    def __init__(self):
        import onnxruntime as ort
        o = ort.SessionOptions()
        o.inter_op_num_threads = o.intra_op_num_threads = 1
        o.log_severity_level = 3
        self._net = ort.InferenceSession(str(MODELS / "silero_vad_16k_op15.onnx"), o, providers=["CPUExecutionProvider"])
        self._rate = np.array(RATE, "int64")
        self.reset()

    def reset(self) -> None:
        self._state, self._before = np.zeros((2, 1, 128), "float32"), np.zeros(64, "float32")

    def __call__(self, frame: np.ndarray) -> float:
        x = frame.astype("float32") / 32768
        p, self._state = self._net.run(None, {"input": np.concatenate([self._before, x])[None], "state": self._state, "sr": self._rate})
        self._before = x[-64:]
        return float(p[0, 0])


class Cutter:
    """Sound in, pieces of speech out. No thread and no clock of its own, so the tests can feed it recordings."""

    def __init__(self, on_piece: Callable[[Heard], None], on_start: Callable[[], None] = lambda: None, on_name: Callable[[], None] = lambda: None,
                 vad: Vad | None = None, detector: Detector | None = None, short: Callable[[], bool] = lambda: False, high: float = 0.5,
                 echo: Callable[[], bool] | None = None, on_rest: Callable[[Heard], None] | None = None):
        """on_start: somebody began to speak. on_name: the detector is sure, before the sentence is over. short: AIRA is speaking now.
        echo: her voice may still be in the room. on_rest: a pause; if nothing more is said, the piece will hold these very words, and carry the same number."""
        self.on_rest, self._rests = on_rest, 0
        self.on_piece, self.on_start, self.on_name, self.short, self.high = on_piece, on_start, on_name, short, high
        self.echo = echo or short
        self.vad, self.detector = vad or Vad(), detector or Detector()
        self._kept: collections.deque = collections.deque(maxlen=int(BEFORE * RATE / FRAME))
        self.reset()

    @property
    def speech(self) -> bool:
        return self._piece is not None

    def reset(self) -> None:
        self.vad.reset()
        self.detector.reset()
        self._rest = self._todo = np.zeros(0, "int16")
        self._kept.clear()
        self._piece: list[np.ndarray] | None = None
        self._run = self._still = 0
        self._score, self._recent, self._named = 0.0, collections.deque([0.0] * 8, maxlen=8), False
        self._short = self._skip = False

    def feed(self, pcm: bytes, now: float) -> None:
        """now: the time of the last sample."""
        x = np.concatenate([self._rest, np.frombuffer(pcm, "<i2")])
        n = len(x) // FRAME
        for i in range(n):
            self._frame(x[i * FRAME:(i + 1) * FRAME], now - (len(x) - (i + 1) * FRAME) / RATE)
        self._rest = x[n * FRAME:]

    def _listen(self, frame: np.ndarray) -> None:
        self._todo = np.concatenate([self._todo, frame])
        while len(self._todo) >= STEP:
            s = self.detector.feed(self._todo[:STEP])
            self._todo = self._todo[STEP:]
            self._recent.append(s)
            if self._piece is not None:
                self._score = max(self._score, s)
                if s >= self.high and not self._named:
                    self._named = True
                    self.on_name()

    def _frame(self, frame: np.ndarray, now: float) -> None:
        p, loud, echo = self.vad(frame), loudness(frame), self.echo()
        if echo and loud < OVER:
            p = 0.0
        self._listen(frame)
        if self._skip:
            self._still = self._still + 1 if p < STILL else 0
            self._skip = self._still * FRAME / RATE < END
            return
        if self._piece is None:
            self._kept.append(frame)
            self._run = self._run + 1 if p >= SPEECH else 0
            if self._run >= (START_OVER if echo else START):
                self._loud = loud
                self._piece, self._still, self._named = list(self._kept), 0, False
                self._started = now - self._run * FRAME / RATE
                self._score = 0.0
                self._short = bool(self.short())
                self._kept.clear()
                self.on_start()
            return
        self._piece.append(frame)
        self._loud = max(self._loud, loud)
        self._still = self._still + 1 if p < STILL else 0
        still = self._still * FRAME / RATE
        if self.on_rest and not self._short and still >= REST > still - FRAME / RATE:
            self._rests += 1
            self.on_rest(Heard(b"".join(f.tobytes() for f in self._piece), self._started, now - still, self._score, False, self._loud, self._rests))
        if still >= (END_SHORT if self._short else END):
            piece, self._piece, self._run = b"".join(f.tobytes() for f in self._piece), None, 0
            self.on_piece(Heard(piece, self._started, now - still, self._score, self._short, self._loud, 0 if self._short or not self.on_rest else self._rests))
        elif len(self._piece) * FRAME / RATE > LONGEST:        # drop it, and wait for silence before anything new counts
            self._piece, self._run, self._still, self._skip = None, 0, 0, True
            self.on_piece(Heard(b"", self._started, now, 0.0, self._short))      # so that whoever turned the sound down turns it up again


# ------------------------------------------------------------------ the microphone (PipeWire)

ECHO_FREE = "aira_ear"
# A microphone without what the speakers play. It exists only while AIRA listens, takes the sound of the speakers from their own
# output (monitor.mode), and never becomes the microphone of other programs (priority 0).
PIPEWIRE = """context.properties = { log.level = 0 }
context.spa-libs = { audio.convert.* = audioconvert/libspa-audioconvert  support.* = support/libspa-support }
context.modules = [
  { name = libpipewire-module-rt  flags = [ ifexists nofail ] }
  { name = libpipewire-module-protocol-native }
  { name = libpipewire-module-client-node }
  { name = libpipewire-module-adapter }
  { name = libpipewire-module-echo-cancel
    args = {
      library.name = aec/libspa-aec-webrtc
      monitor.mode = true
      capture.props = { node.name = "aira_ear.capture" node.description = "AIRA listens" }
      source.props = { node.name = "aira_ear" node.description = "Microphone without AIRA's voice" priority.session = 0 priority.driver = 0 }
    } }
]
"""


def _dies_with_us() -> None:
    """In the child, before it starts: end when AIRA ends, however she ends."""
    ctypes.CDLL(None).prctl(1, signal.SIGKILL)


def _sources() -> str:
    try:
        return subprocess.run(["pactl", "list", "short", "sources"], capture_output=True, text=True, timeout=5).stdout
    except (OSError, subprocess.TimeoutExpired):
        return ""


class Microphone:
    """16 kHz mono sound from the microphone, as an iterator of raw pieces."""

    def __init__(self, echo_free: bool):
        self._parts: list[subprocess.Popen] = []
        if not shutil.which("parecord"):
            raise OSError("parecord is not installed (package pulseaudio-utils)")
        where: list[str] = []
        self.echo_free = echo_free and shutil.which("pipewire") is not None and self._clean()
        if self.echo_free:
            where = [f"--device={ECHO_FREE}"]
        self._rec = self._start(["parecord", "--raw", f"--rate={RATE}", "--channels=1", "--format=s16le", "--latency-msec=40",
                                 "--client-name=AIRA", "--stream-name=Listening for \"Hey AIRA\"", *where], stdout=subprocess.PIPE)

    def _start(self, cmd: list[str], **more) -> subprocess.Popen:
        p = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stderr=subprocess.DEVNULL, preexec_fn=_dies_with_us, **more)
        self._parts.append(p)
        return p

    def _clean(self) -> bool:
        conf = Path(os.environ.get("XDG_RUNTIME_DIR") or "/tmp") / "aira-ear.conf"
        conf.write_text(PIPEWIRE, "utf-8")
        p, end = self._start(["pipewire", "-c", str(conf)], stdout=subprocess.DEVNULL), time.monotonic() + 4
        while time.monotonic() < end and p.poll() is None:
            if ECHO_FREE in _sources():
                return True
            time.sleep(0.1)
        return False

    def read(self) -> bytes:
        return self._rec.stdout.read1(RATE // 5)

    def close(self) -> None:
        for p in reversed(self._parts):
            if p.poll() is None:
                p.kill()
                p.wait()


class Ear:
    """The microphone, for as long as it is on."""

    def __init__(self, cutter: Cutter, on_problem: Callable[[str], None] = lambda s: None, echo_free: bool = True, microphone=Microphone):
        """echo_free: AIRA herself speaks while she listens. The listener never speaks, so it needs no such thing."""
        self.cutter, self.on_problem, self.echo_free, self._open = cutter, on_problem, echo_free, microphone
        self._want, self._closing = threading.Event(), threading.Event()
        self._mic: Microphone | None = None
        self._thread: threading.Thread | None = None

    @property
    def on(self) -> bool:
        return self._want.is_set()

    def listen(self, on: bool) -> None:
        if on == self.on:
            return
        if on:
            self._want.set()
            if self._thread is None:
                self._thread = threading.Thread(target=self._run, name="ear", daemon=True)
                self._thread.start()
        else:
            self._want.clear()
            if self._mic is not None:
                self._mic.close()

    def close(self) -> None:
        self._closing.set()
        self.listen(False)

    def _run(self) -> None:
        failed = 0
        while not self._closing.is_set():
            if not self._want.wait(0.5):
                continue
            began, why = time.monotonic(), "it stopped"
            try:
                self._mic = mic = self._open(self.echo_free)
                self.cutter.reset()
                half = b""
                while self._want.is_set() and (pcm := mic.read()):
                    pcm = half + pcm
                    whole = len(pcm) // 2 * 2
                    half = pcm[whole:]
                    self.cutter.feed(pcm[:whole], time.perf_counter())
            except OSError as exc:
                why = str(exc)
            finally:
                if self._mic is not None:
                    self._mic.close()
            if not self._want.is_set():
                continue
            failed = failed + 1 if time.monotonic() - began < 10 else 1
            if failed == 4:
                self.on_problem(f"I can't use the microphone, so I can't hear you without the talk key ({why})")
            self._closing.wait(min(30, failed))
