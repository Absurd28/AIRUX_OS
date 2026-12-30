"""Voice loop: push-to-talk -> whisper.cpp -> AIRA -> spoken reply.

    python -m aira.voice             push-to-talk in the terminal (Enter starts, Enter stops)
    python -m aira.voice --file x.wav   one command from a WAV file

In the panel, push-to-talk is Ctrl+Space, and "Hey AIRA" works once it is turned on (aira.free_talk).
Everything runs locally: whisper-server, llama-server and the voices need no network.
"""
from __future__ import annotations

import argparse
import io
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import time
import urllib.error
import urllib.request
import uuid
import wave
from dataclasses import dataclass, field
from pathlib import Path

from .persona import humanize_line
from .tts import DEFAULT_VOICE, FEMALE_VOICES, PiperSpeaker, Speaker, choose_speaker

DIDNT_CATCH = "Sorry, I didn't catch that."
# Words AIRUX users say that a general speech model mishears; passed to whisper as its prompt.
VOCABULARY = ("AIRA, AIRUX, Neovim, Vim, VS Code, PyTorch, TensorFlow, NumPy, pandas, Jupyter, Podman, "
              "Docker, Postgres, arXiv, LaTeX, git, GPU, CUDA, systemd, Debian, KDE, Plasma, Dolphin, venv, pytest. "
              "Files: notes.txt, demo.txt, report.pdf, data.csv, main.py, README.md.")
# spoken file names: "demo dot txt", "demo, TXT", "demo.TXD" -> "demo.txt"
EXTENSIONS = {"txt": "txt", "txd": "txt", "md": "md", "pdf": "pdf", "csv": "csv", "tsv": "tsv", "py": "py",
              "json": "json", "ipynb": "ipynb", "tex": "tex", "log": "log", "yaml": "yaml", "sh": "sh"}
_SPOKEN_EXT = re.compile(r"\b([A-Za-z0-9_-]+)(?:\s+dot\s+|\s*,\s+|\.)(" + "|".join(EXTENSIONS) + r")\b",
                         re.I)


# "demo. TXD": a period and a space only before extensions that are not English words, so
# "Check the training. Log the results." stays two sentences
_SPACED_EXT = re.compile(r"\b([A-Za-z0-9_-]+)\.\s(txt|txd|pdf|csv|tsv|py|json|yaml|ipynb)\b", re.I)


def normalise_transcript(text: str) -> str:
    """whisper's usual slips for AIRUX: AIRA's name written "IRA", and spoken file names."""
    return normalise_file_names(re.sub(r"\bIRA\b", "AIRA", text))


def normalise_file_names(text: str) -> str:
    """Join a spoken file name and its extension the way the user meant it."""
    def join(m: re.Match) -> str:
        return f"{m.group(1)}.{EXTENSIONS[m.group(2).lower()]}"
    return _SPACED_EXT.sub(join, _SPOKEN_EXT.sub(join, text))


# whisper's markers for non-speech, and very short noise
NON_SPEECH = re.compile(r"^\s*(\[[^\]]*\]|\([^)]*\)|\.+)?\s*$")


class STTError(RuntimeError):
    pass


def unloop(text: str) -> str:
    """On a short or odd sound whisper can write the same few words over and over ("OKIRA, OKIRA, OKIRA, ..."): keep them once.
    Its notes, like [BLANK_AUDIO], go."""
    text = re.sub(r"\[[^\]]*\]|\((?:speaking|music|laugh|sigh|silence)[^)]*\)", " ", text).strip()
    words = text.split()
    plain = [w.strip(".,!?-").lower() for w in words]
    for n in range(1, 5):                        # round and round, perhaps with a cut-off end
        if len(words) >= 6 * n and sum(w == plain[i % n] for i, w in enumerate(plain)) >= 0.9 * len(words):
            return " ".join(words[:n]).rstrip(",")
    for n in range(2, len(words) // 2 + 1):      # the whole thing twice or more
        if len(words) % n == 0 and plain == plain[:n] * (len(words) // n):
            return " ".join(words[:n])
    return text


def as_wav(pcm: bytes, rate: int = 16000) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setparams((1, 2, rate, 0, "NONE", ""))
        w.writeframes(pcm)
    return buf.getvalue()


def chime() -> None:
    """Two soft notes: I heard you."""
    import numpy as np
    rate, exe = 24000, shutil.which("pacat")
    if exe is None:
        return                                    # only a sign; the panel shows it too

    def note(f: float, seconds: float):
        t = np.arange(int(rate * seconds)) / rate
        return np.sin(2 * np.pi * f * t) * np.minimum(1, t / 0.01) * np.exp(-t * 18)
    x = np.concatenate([note(660, 0.09), note(880, 0.25), np.zeros(rate // 10)]) * 8000
    try:
        subprocess.run([exe, "--raw", f"--rate={rate}", "--channels=1", "--format=s16le", "--client-name=AIRA"], input=x.astype("<i2").tobytes(), capture_output=True, timeout=5)
    except (OSError, subprocess.TimeoutExpired):
        pass


class Transcriber:
    """Client for whisper.cpp's whisper-server (/inference), stdlib multipart upload."""

    def __init__(self, url: str | None = None, timeout: float = 60):
        self.url = (url or os.environ.get("AIRA_STT_SERVER", "http://127.0.0.1:8082")).rstrip("/")
        self.timeout = timeout

    def transcribe(self, wav: Path) -> str:
        return normalise_transcript(self._ask(wav.read_bytes(), VOCABULARY))

    def raw(self, pcm: bytes, hint: str = "") -> str:
        """whisper's own words for a piece of 16 kHz sound, from memory. Without VOCABULARY: with it, it writes "AIRA" for any noise."""
        return self._ask(as_wav(pcm), hint)

    def _ask(self, wav: bytes, hint: str) -> str:
        boundary = uuid.uuid4().hex
        parts = []
        for name, value in (("response_format", "json"), ("temperature", "0"), ("language", "en"),
                            ("prompt", hint)):
            parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'.encode())
        parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="speech.wav"\r\n'
                     f"Content-Type: audio/wav\r\n\r\n".encode() + wav + b"\r\n")
        parts.append(f"--{boundary}--\r\n".encode())
        req = urllib.request.Request(self.url + "/inference", data=b"".join(parts),
                                     headers={"Content-Type": f"multipart/form-data; boundary={boundary}"})
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                return json.loads(r.read()).get("text", "").strip()
        except (urllib.error.URLError, TimeoutError, ConnectionError, ValueError) as exc:
            raise STTError(f"speech recognition unavailable at {self.url}: {exc}") from exc


class Recorder:
    """Records the default microphone with parecord (PulseAudio/PipeWire) until stopped."""

    def __init__(self, out_dir: Path):
        self.out_dir = out_dir
        self.proc: subprocess.Popen | None = None
        self.path: Path | None = None

    def start(self) -> Path:
        exe = shutil.which("parecord")
        if not exe:
            raise STTError("parecord is not installed (package pulseaudio-utils)")
        self.out_dir.mkdir(parents=True, exist_ok=True)
        self.path = self.out_dir / f"ptt-{int(time.time() * 1000)}.wav"
        self.proc = subprocess.Popen([exe, "--channels=1", "--rate=16000", "--format=s16le", "--file-format=wav",
                                      str(self.path)], stderr=subprocess.PIPE)
        return self.path

    def stop(self) -> Path:
        if self.proc is None or self.path is None:
            raise STTError("not recording")
        self.proc.send_signal(signal.SIGINT)
        try:
            self.proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self.proc.kill()
        self.proc = None
        return self.path


def spoken_text(reply: str) -> str:
    """What AIRA says aloud. The screen keeps the precise status lines (they drive the shell's tags);
    speech turns them into what a person would say and skips 'Verified:' and 'Sources:' lines."""
    said = [humanize_line(l) for l in reply.splitlines()]
    if not any(said):       # something was done and there is nothing else to say: say that
        said = [f"{(l := line.strip()[10:])[:1].upper()}{l[1:]}" for line in reply.splitlines() if line.strip().startswith("Verified: ")]
    return EMOJI.sub("", " ".join(s for s in said if s)).strip()


# emoji and pictographs are shown on screen but never read aloud
EMOJI = re.compile("[\U0001F000-\U0001FAFF☀-➿️‍]+" + r"\s?")


@dataclass
class VoiceTurn:
    audio: str
    transcript: str
    turn: object | None = None
    spoken: str = ""
    speech: dict = field(default_factory=dict)
    stt_seconds: float = 0.0
    think_seconds: float = 0.0
    speak_seconds: float = 0.0


def turn_report(vt: VoiceTurn) -> str:
    """What the CLI prints for one turn; a reply that could not be played is said so plainly."""
    out = f"you: {vt.transcript}\nAIRA: {vt.turn.reply if vt.turn else vt.spoken}"
    err = vt.speech.get("error") if vt.speech else None
    if vt.speech and not vt.speech.get("spoken", True) and err != "playback disabled":
        out += f"\n(not spoken aloud: {err or 'audio playback failed'})"
    return out


class VoiceSession:
    def __init__(self, orchestrator, transcriber: Transcriber, speaker: Speaker):
        self.orch = orchestrator
        self.stt = transcriber
        self.speaker = speaker
        saved = orchestrator.vault.setting("voice")
        if saved and saved in FEMALE_VOICES.values() and not isinstance(speaker, PiperSpeaker):
            speaker.voice = saved

    def handle_text(self, text: str, shown=lambda vt: None) -> VoiceTurn:
        """A request that was heard without the talk key."""
        return self._answer(VoiceTurn("", text), shown)

    def handle_audio(self, wav: Path, shown=lambda vt: None) -> VoiceTurn:
        """shown: called with the finished turn before it is spoken, so that the reply can be read while it is said."""
        t0 = time.monotonic()
        try:
            text = self.stt.transcribe(wav)
        except STTError as exc:
            vt = VoiceTurn(str(wav), "", spoken=f"I couldn't verify that: {exc}")
            shown(vt)
            vt.speech = self.speaker.say(vt.spoken)
            return vt
        return self._answer(VoiceTurn(str(wav), text, stt_seconds=time.monotonic() - t0), shown)

    def _answer(self, vt: VoiceTurn, shown) -> VoiceTurn:
        text = vt.transcript
        if NON_SPEECH.match(text) or len(re.findall(r"\w+", text)) == 0:
            vt.spoken = DIDNT_CATCH
        else:
            t1 = time.monotonic()
            vt.turn = self.orch.handle(text)
            vt.think_seconds = time.monotonic() - t1
            if getattr(vt.turn, "kind", "") == "voice" and not isinstance(self.speaker, PiperSpeaker):
                self.speaker.voice = self.orch.vault.setting("voice", DEFAULT_VOICE)
            vt.spoken = spoken_text(vt.turn.reply)
        shown(vt)
        t2 = time.monotonic()
        vt.speech = self.speaker.say(vt.spoken)
        vt.speak_seconds = time.monotonic() - t2
        return vt


def main(argv: list[str] | None = None) -> int:
    from .cli import tty_confirm
    from .config import Config
    from .orchestrator import Orchestrator
    from .profiler.probe import probe
    ap = argparse.ArgumentParser(prog="aira.voice")
    ap.add_argument("--file", type=Path, help="transcribe and run one WAV file")
    args = ap.parse_args(argv)
    cfg = Config()
    orch = Orchestrator(cfg, tty_confirm, start_controller=True)
    speaker = choose_speaker(probe().total_memory, out_dir=cfg.data_dir / "speech")
    session = VoiceSession(orch, Transcriber(), speaker)
    if args.file:
        vt = session.handle_audio(args.file)
        print(turn_report(vt), flush=True)
        return 0
    rec = Recorder(cfg.data_dir / "recordings")
    print("AIRA voice. Press Enter to talk, Enter again to stop. Ctrl-C to quit.")
    while True:
        try:
            input()
            rec.start()
            print("listening...", flush=True)
            input()
            wav = rec.stop()
        except (EOFError, KeyboardInterrupt):
            return 0
        vt = session.handle_audio(wav)
        print(turn_report(vt), flush=True)


if __name__ == "__main__":
    sys.exit(main())
