"""The coding apps: AIROX Code, which is part of AIRUX, and VS Code, Antigravity and Android Studio if the user has installed them.
Opening a project or a file there, and a prompt for the AI chat of VS Code and Antigravity.

An app is started with separate arguments and never through a command line, so words can't turn into commands. What an AI does in such a window
can't be stopped from here one action at a time: therefore only in a project where everything is saved in git, and what changed is read from git.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from . import projects
from .tools.control import desk, windows

QUIET, WATCHED = 120.0, 45 * 60.0                # seconds without a change until she says so; how long she looks at all


@dataclass(frozen=True)
class App:
    key: str
    name: str
    title: str                                   # what its windows are called at the end
    chat: str = ""                               # the name of its AI chat; "" if it takes no prompt from outside
    who: str = ""                                # who gets the prompt


APPS = {"airox": App("airox", "AIROX Code", "AIROX Code"),
        "vscode": App("vscode", "VS Code", "Visual Studio Code", "Copilot", "GitHub and Microsoft, or the model you chose there"),
        "antigravity": App("antigravity", "Antigravity", "Antigravity", "Antigravity", "Google, or the model you chose there"),
        "studio": App("studio", "Android Studio", "")}


FOUND = {"airox": ("airox-code",), "vscode": ("code", "/snap/bin/code"), "antigravity": ("antigravity",),
         "studio": ("studio", "android-studio", "studio.sh", "/opt/android-studio/bin/studio", "/opt/android-studio/bin/studio.sh", "~/android-studio/bin/studio", "~/android-studio/bin/studio.sh",
                    "/snap/bin/android-studio")}
WINDOWS = {"airox": ("codium", "airox-code", "airox"), "vscode": ("code",), "antigravity": ("antigravity",), "studio": ("studio", "java", "jetbrains-studio")}      # the program a window belongs to


def start_of(key: str) -> list[str] | None:
    """How the app is started, or None if it isn't here."""
    for name in FOUND[key]:
        if found := shutil.which(os.path.expanduser(name)):
            return [found]
    return None


def run(key: str, args: list[str], cwd: Path) -> bool:
    """True if the app has taken it, False if it hasn't said so yet."""
    start = start_of(key)
    if start is None:
        raise RuntimeError(f"{APPS[key].name} isn't installed")
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("VSCODE_", "ELECTRON_", "AIRA", "CLAUDE", "ANTHROPIC", "PYTHON", "VIRTUAL_ENV"))}
    # with separate arguments and never through a shell; in its own session, so that it stays open when AIRA closes
    proc = subprocess.Popen(start + args, cwd=cwd, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    try:
        if proc.wait(2 if key == "studio" else 15):
            raise RuntimeError(f"{APPS[key].name} didn't take it")
    except subprocess.TimeoutExpired:
        return key == "studio"                   # the others hand it over and end; if not, one is still starting, or a question to the user is open there
    return True


def window(key: str, d: Path, file: str = ""):
    """The app's window with this project (and this file) in its title."""
    name = d.name.lower()
    for w in windows():
        parts = [p.strip(" ●*") for p in re.split(r"\s[-–—]\s", re.sub(r"\s\[.*?\]", "", w.title))]
        if w.program in WINDOWS[key] and any(re.sub(r" \(.*\)$", "", p.lower()) == name for p in parts) and (key == "studio" or file.lower() in w.title.lower()):
            return w
    return None


def wait_for(key: str, d: Path, file: str = "", seconds: float = 30) -> bool:
    """Its window is there and in front."""
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if w := window(key, d, file):
            if not w.front:
                desk.act(w.id, "front")
            return True
        time.sleep(0.4)
    return False


# ------------------------------------------------------------ opening
def root_for(key: str, p: Path) -> Path:
    return (projects.android_root(p) or p) if key == "studio" else p


def open_in(key: str, p: Path, file: str = "", line: int = 0) -> bool:
    d = root_for(key, p)
    if key == "studio":
        run(key, [str(d)], d)
        if not wait_for(key, d, seconds=90):
            return False
        if file:
            run(key, [*(["--line", str(line)] if line else []), str(p / file)], d)
        return True
    run(key, [str(d), *(["--goto", f"{p / file}:{line}" if line else str(p / file)] if file else [])], d)
    return wait_for(key, d, Path(file).name if file else "")


def compare(key: str, p: Path, file: str, folder: Path) -> bool:
    """The file as it is now beside the last commit."""
    old = folder / f"last commit of {Path(file).name}"
    folder.mkdir(parents=True, exist_ok=True)
    for f in folder.glob("last commit of *"):    # the copy from last time
        f.unlink(missing_ok=True)
    old.write_text(projects.git(p, "show", f"HEAD:{Path(file).as_posix()}"), "utf-8", newline="")
    run(key, [str(p), "--diff", str(old), str(p / file)], p)
    return wait_for(key, p, Path(file).name)


# ------------------------------------------------------------ a prompt for the AI chat
BASICS = "Work only in this project. Don't commit, push or publish. Write no line about an AI helper."


def approves_by_itself(key: str, p: Path) -> str:
    """The setting that lets the chat do everything without asking, or "". Only VS Code keeps it where it can be read."""
    if key != "vscode":
        return ""
    for f in (Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "Code/User/settings.json", p / ".vscode" / "settings.json"):
        try:
            text = f.read_text("utf-8", "replace")
        except OSError:
            continue
        if re.search(r'"chat\.tools\.(?:global\.)?autoApprove"\s*:\s*true', text):
            return "chat.tools.global.autoApprove"
        if (m := re.search(r'"chat\.permissions\.default"\s*:\s*"([^"]*)"', text)) and m[1].lower() not in ("default", "ask", "manual"):
            return "chat.permissions.default"
    return ""


def only_asks(words: str) -> bool:
    """A question about the code: then the chat's mode for answers is used, which is not meant to change files."""
    return bool(re.match(r"\W*(?:explain|describe|summari[sz]e|what|why|how|where|which|who|when|is|are|does|do|can|tell me|show me|find out|review)\b", words, re.I))


@dataclass
class Chat:
    app: App
    folder: Path
    words: str
    before: projects.Before
    asks: bool
    since: float = field(default_factory=time.monotonic)
    told: bool = False
    taken: bool = True


def report(c: Chat, quiet: bool = False) -> str:
    """Only what git shows: what the chat says it did stays in its window."""
    changed = projects.since(c.folder, c.before)
    if not changed:
        return f"{c.app.chat} hasn't changed any file in {c.folder.name} so far. " + ("Its answer should be in the window." if c.asks else
            "Look in its window: it may still be working, or waiting for you, for example to trust the folder, pick a model or sign in.")
    from .claude_code import files
    return f"{c.app.chat} has changed {files(changed)}, in {c.folder.name}. " + (
        "Nothing has changed for two minutes, but look in its window to see whether it is finished." if quiet else "I can't see whether it is finished; its window shows that.")


class Editors:
    def __init__(self, compare_folder: Path):
        self.folder = compare_folder
        self.last: Chat | None = None
        self.tell: Callable[[str], None] = lambda text: None
        self.closing = threading.Event()

    def send(self, key: str, p: Path, words: str) -> Chat:
        app, asks = APPS[key], only_asks(words)
        run(key, [str(p)], p)
        if not wait_for(key, p):
            raise RuntimeError(f"I couldn't see {p.name} open in {app.name}, so I sent nothing")
        chat = Chat(app, p, words, projects.snapshot(p), asks)
        # without a word about the window, both apps hand the prompt to the window of the folder they are started in
        self.last = chat
        chat.taken = run(key, ["chat", "--mode", "ask" if asks else "agent", f"{words.strip().lstrip('-').strip()}\n\n{BASICS}"], p)
        if not asks:
            threading.Thread(target=self._watch, args=(chat,), daemon=True).start()
        return chat

    def _watch(self, c: Chat, every: float = 10.0) -> None:
        """Says once that files have changed and are quiet since."""
        seen, at = [], time.monotonic()
        while self.last is c and time.monotonic() - c.since < WATCHED and not self.closing.wait(every):
            try:
                now = sorted((n, projects._sum(c.folder / n)) for n in projects.since(c.folder, c.before))
            except projects.GitError:
                continue
            if now != seen:
                seen, at = now, time.monotonic()
            elif seen and time.monotonic() - at >= QUIET and not c.told:
                c.told = True
                self.tell(report(c, quiet=True))
                return
