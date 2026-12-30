"""Playing music: what is in the Music folder, or Spotify if the user has it.

Everything is checked with the players' common interface on Linux (MPRIS, through playerctl): "it plays" is said only when a player says so.
The own folder comes first and nothing leaves the machine for it. Spotify is not part of AIRUX. If it is installed, AIRA opens a search in it;
Spotify gives programs no way to press Play on a result, so that is said, too.
"""
from __future__ import annotations

import os
import random
import re
import shutil
import subprocess
import time
from pathlib import Path
from urllib.parse import quote, unquote, urlparse

from .tools.base import ToolError

SOUNDS = frozenset(".mp3 .flac .ogg .oga .opus .m4a .aac .wav .wma".split())
LISTS = frozenset((".m3u", ".m3u8"))
MOST_FILES, MOST_SONGS = 20_000, 300
STARTING = 15.0
SURE = 1.2                                            # Elisa replaces the songs it had about a second after it was asked
_SMALL = frozenset("the a an of and by from in my some song songs music playlist album mix".split())


def folder() -> Path:
    """The Music folder, which has another name in other languages."""
    try:
        r = subprocess.run(["xdg-user-dir", "MUSIC"], capture_output=True, text=True, timeout=5)
        p = Path(r.stdout.strip())
        if r.returncode == 0 and r.stdout.strip() and p != Path.home():
            return p
    except (OSError, subprocess.TimeoutExpired):
        pass
    return Path.home() / "Music"


def library() -> tuple[list[Path], list[Path]]:
    """(songs, playlists)"""
    songs, lists, seen = [], [], 0
    for root, dirs, files in os.walk(folder()):
        dirs[:] = sorted(d for d in dirs if not d.startswith("."))
        for f in sorted(files):
            seen += 1
            end = os.path.splitext(f)[1].lower()
            (songs if end in SOUNDS else lists if end in LISTS else []).append(Path(root, f))
        if seen > MOST_FILES:
            break
    return songs, lists


def _words(text: str) -> set[str]:
    return set(re.findall(r"\w+", text.lower().replace("'", "").replace("-", ""))) - _SMALL


def in_list(p: Path) -> list[Path]:
    """The songs of a playlist file that are really there, and really below the home folder or beside the list."""
    out = []
    for line in p.read_text("utf-8", "replace").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("file://"):
            line = unquote(urlparse(line).path)
        elif "://" in line:
            continue                                       # a radio station on the internet
        f = Path(line) if line.startswith("/") else p.parent / line
        if f.suffix.lower() in SOUNDS and f.is_file():
            out.append(f)
    return out


def find(*wanted: str) -> tuple[str, list[Path]]:
    """(what it is called, its songs): a playlist, then a folder, then songs whose name and folders have all the words. ("", []) if there is nothing."""
    songs, lists = library()
    for words in filter(None, map(_words, wanted)):
        for p in lists:
            if words == _words(p.stem) and (s := in_list(p)):
                return p.stem, s
        folders: dict[Path, list[Path]] = {}
        for s in songs:
            for d in s.relative_to(folder()).parents:
                if d.name:
                    folders.setdefault(d, []).append(s)
        for d, inside in folders.items():
            if words == _words(d.name):
                return d.name, inside
        if hits := [s for s in songs if words <= _words(str(s.relative_to(folder()).with_suffix("")))]:
            return (hits[0].stem if len(hits) == 1 else " ".join(next(w for w in wanted if _words(w) == words).split())), hits
    return "", []


def state() -> list[dict]:
    """What every player says about itself."""
    if not shutil.which("playerctl"):
        raise ToolError("playerctl is not installed")
    r = subprocess.run(["playerctl", "-a", "metadata", "--format", "{{playerName}}\t{{status}}\t{{artist}}\t{{title}}\t{{xesam:url}}"], capture_output=True, text=True, timeout=5)
    return [dict(zip(("player", "status", "artist", "title", "url"), (line.split("\t") + [""] * 5)[:5])) for line in r.stdout.splitlines() if line.strip()]


def _is_one_of(now: dict, songs: list[Path]) -> bool:
    if now["url"].startswith("file:"):
        return Path(unquote(urlparse(now["url"]).path)) in songs
    return bool(now["title"]) and any(_words(now["title"]) <= _words(s.stem) for s in songs)


def _close_old_list() -> None:
    """Elisa goes on with its old songs for a moment after it got new ones. An old song must not pass for a new one, so it starts afresh."""
    for old in [s["player"] for s in state() if s["player"].startswith("elisa")]:
        subprocess.run(["busctl", "--user", "call", f"org.mpris.MediaPlayer2.{old}", "/org/mpris/MediaPlayer2", "org.mpris.MediaPlayer2", "Quit"], capture_output=True, timeout=5)
    for _ in range(25):
        if not any(s["player"].startswith("elisa") for s in state()):
            return
        time.sleep(0.2)
    raise ToolError("Elisa is busy with other music and didn't close it")


def _playing(songs: list[Path]) -> dict | None:
    return next((s for s in state() if s["player"].startswith("elisa") and s["status"] == "Playing" and _is_one_of(s, songs)), None)


def _list_file() -> Path:
    return Path(os.environ.get("XDG_RUNTIME_DIR") or "/tmp") / "aira-music.m3u8"


def another() -> dict | None:
    """At the end of the songs that AIRA started: the others, from the beginning. None if something else plays, or there are no others."""
    songs = in_list(_list_file()) if _list_file().is_file() else []
    now = next((s for s in state() if s["player"].startswith("elisa") and _is_one_of(s, songs)), None)
    if now is None:
        return None
    at = next((i for i, s in enumerate(songs) if _is_one_of(now, [s])), 0)
    rest = songs[at + 1:] + songs[:at]
    return play(folder().name, [*rest, songs[at]]) if rest else None


def play(name: str, songs: list[Path], shuffle: bool = False) -> dict:
    """Starts them in the music player and waits until it says that one of them plays."""
    player = shutil.which("elisa")
    if player is None:
        raise ToolError("there is no music player that I can start; Elisa would be one")
    chosen = random.sample(songs, min(len(songs), MOST_SONGS)) if shuffle else songs[:MOST_SONGS]
    keep = _list_file()
    keep.write_text("#EXTM3U\n" + "\n".join(map(str, chosen)) + "\n", "utf-8")
    for other in state():
        if other["status"] == "Playing":                    # two at once is noise
            subprocess.run(["playerctl", "-p", other["player"], "pause"], capture_output=True, timeout=5)
    _close_old_list()
    subprocess.Popen([player, str(keep)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    end, press = time.monotonic() + STARTING, 0.0
    while time.monotonic() < end:
        time.sleep(0.4)
        for now in state():
            if now["player"].startswith("elisa") and _is_one_of(now, chosen):
                if now["status"] == "Playing":
                    time.sleep(SURE)
                    if (now := _playing(chosen)) is None:
                        break
                    return {"player": "Elisa", "playing": now["title"] or name, "artist": now["artist"], "name": name, "songs": len(chosen), "ok": True}
                if time.monotonic() > press:              # while it still loads the list, Elisa does not hear Play
                    press = time.monotonic() + 1.5
                    subprocess.run(["playerctl", "-p", now["player"], "play"], capture_output=True, timeout=5)
    return {"player": "Elisa", "playing": "", "artist": "", "name": name, "songs": len(chosen), "ok": False}


def spotify() -> list[str] | None:
    """How to start Spotify here, or None."""
    if exe := shutil.which("spotify"):
        return [exe]
    if shutil.which("flatpak") and subprocess.run(["flatpak", "info", "com.spotify.Client"], capture_output=True, timeout=10).returncode == 0:
        return ["flatpak", "run", "com.spotify.Client"]
    return None


def search_spotify(words: str) -> dict:
    """Opens the search. What plays is up to the user, unless Spotify starts something by itself."""
    how = spotify()
    if how is None:
        raise ToolError("Spotify is not installed")
    subprocess.Popen([*how, f"--uri=spotify:search:{quote(words)}"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    end = time.monotonic() + STARTING
    while time.monotonic() < end:
        time.sleep(0.5)
        if any(s["player"].startswith("spotify") for s in state()):
            return {"player": "Spotify", "searched": words, "ok": True}
    return {"player": "Spotify", "searched": words, "ok": False}
