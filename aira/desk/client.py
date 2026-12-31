"""AIRA's side of the desktop helper: starts it when needed, asks one thing at a time, and gives windows
the names people use for them (the app's name from its launcher, not "org.kde.dolphin")."""
from __future__ import annotations

import json
import os
import queue
import re
import subprocess
import sys
import threading
from dataclasses import dataclass
from pathlib import Path

SYSTEM_PYTHON = "/usr/bin/python3"
HELPER = Path(__file__).with_name("helper.py")


class DeskError(Exception):
    """Something on the desktop could not be done; the text says what, for the user."""


@dataclass(frozen=True)
class Window:
    id: str
    app: str                     # "Dolphin", "Firefox"
    title: str
    pid: int
    program: str = ""            # the executable, "konsole"; decides what is off limits
    front: bool = False
    minimized: bool = False
    maximized: bool = False
    x: float = 0
    y: float = 0
    w: float = 0
    h: float = 0
    area: tuple[float, float, float, float] = (0, 0, 0, 0)       # the part of the screen windows may use

    def on(self, side: str) -> bool:
        ax, _, aw, _ = self.area
        left = ax if side == "left" else ax + aw / 2
        return not self.minimized and abs(self.x - left) < 4 and abs(self.w - aw / 2) < 4


class Client:
    def __init__(self, command: list[str] | None = None):
        self.command = command or [SYSTEM_PYTHON if os.path.exists(SYSTEM_PYTHON) else sys.executable, "-s", str(HELPER)]
        self.proc: subprocess.Popen | None = None
        self.answers: queue.Queue[str] = queue.Queue()
        self.lock = threading.Lock()

    def _start(self) -> None:
        if not (os.environ.get("WAYLAND_DISPLAY") or os.environ.get("DISPLAY")) or not os.environ.get("DBUS_SESSION_BUS_ADDRESS"):
            raise DeskError("there is no desktop session here")
        env = {k: v for k, v in os.environ.items() if k not in ("VIRTUAL_ENV", "PYTHONPATH", "PYTHONHOME")}
        try:
            self.proc = subprocess.Popen(self.command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                         stderr=subprocess.DEVNULL, text=True, bufsize=1, env=env)
        except OSError as exc:
            raise DeskError("the desktop helper could not start") from exc
        self.answers = queue.Queue()
        threading.Thread(target=self._read, args=(self.proc, self.answers), name="aira-desk", daemon=True).start()

    @staticmethod
    def _read(proc: subprocess.Popen, answers: queue.Queue) -> None:
        for line in proc.stdout:
            answers.put(line)
        answers.put("")

    def ask(self, op: str, timeout: float = 20, **args) -> dict:
        with self.lock:
            if self.proc is None or self.proc.poll() is not None:
                self._start()
            try:
                self.proc.stdin.write(json.dumps({"op": op, **args}) + "\n")
                self.proc.stdin.flush()
                line = self.answers.get(timeout=timeout)
            except (OSError, queue.Empty):
                line = ""
            if not line:                       # a late answer must never be taken for the next one's
                self.stop()
                raise DeskError("the desktop did not answer")
        r = json.loads(line)
        if not r.get("ok"):
            raise DeskError(r.get("error") or "the desktop refused")
        return r

    def stop(self) -> None:
        if self.proc is not None and self.proc.poll() is None:
            self.proc.kill()
        self.proc = None

    # ---- windows
    def windows(self) -> list[Window]:
        out = []
        for w in self.ask("windows")["windows"]:
            a = w["area"]
            out.append(Window(w["id"], own_name(w["class"], w["title"]) or app_name(w["desktop_file"], w["class"]), w["title"], int(w["pid"]), program(int(w["pid"]), w["class"]),
                              w["front"], w["minimized"], w["maximized"], w["x"], w["y"], w["w"], w["h"], (a["x"], a["y"], a["w"], a["h"])))
        return out

    def act(self, id: str, do: str) -> None:
        self.ask("act", id=id, do=do)


def program(pid: int, cls: str) -> str:
    try:
        return os.path.basename(os.readlink(f"/proc/{pid}/exe")).lower()
    except OSError:
        return cls.lower()


def own_name(cls: str, title: str) -> str:
    """AIRA's own windows are web pages from this PC: their class is only an address."""
    return (re.split(r"\s+[-–—]\s+", title)[0].strip() or "AIRA") if re.match(r"(?:chrome|chromium|neox)-127\.0\.0\.1", cls) else ""


_names: dict[str, str] = {}


def app_name(desktop_file: str, cls: str) -> str:
    """"org.kde.dolphin" -> "Dolphin", from the app's own launcher; else its class, tidied."""
    key = desktop_file or cls
    if key not in _names:
        from ..tools.desktop import APP_DIRS
        _names[key] = ""
        stem, theirs = key.removesuffix(".desktop").lower(), ""
        for f in (f for d in APP_DIRS if d.is_dir() for f in sorted(d.glob("*.desktop"))):
            text = f.read_text(errors="replace")
            if not (m := re.search(r"^Name=(.+)$", text, re.M)):
                continue
            if f.stem.lower() == stem:
                _names[key] = m[1].strip()
                break
            # a launcher may say that windows of another class are its own: AIROX Code's are called "codium"
            if not theirs and (c := re.search(r"^StartupWMClass=(.+)$", text, re.M)) and c[1].strip().lower() in (stem, cls.lower()):
                theirs = m[1].strip()
        _names[key] = _names[key] or theirs
        _names[key] = _names[key] or key.split(".")[-1].replace("-", " ").replace("_", " ").strip().title() or "that app"
    return _names[key]


desk = Client()
