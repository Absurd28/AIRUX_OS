"""The Desktop agent's music: a playlist, a song or a mood from the Music folder, or a search in Spotify if the user has it."""
from __future__ import annotations

from .. import music as player
from ..private_words import why_not_send
from ..talk import Talk
from .base import Registry, Risk, S, Tool, ToolError


def register(reg: Registry, talk: Talk) -> None:
    def settle(a: dict) -> dict:
        """Where it is. Finding out changes nothing, so it is done before anybody is asked."""
        if not a.get("name"):
            return a
        name, songs = player.find(a["name"], a.get("find", ""))
        return {**a, "where": "here" if songs else "spotify" if player.spotify() else "nowhere"}

    def entities(a: dict) -> list:
        what = a.get("name") or "music"
        if not a.get("name"):
            if any(s["status"] == "Paused" for s in player.state()) or player.library()[0]:
                return []
            return [("question", f"I found no songs in {player.folder().name}. Which folder has your music?", False)]
        if a.get("where") == "nowhere":
            return [("question", f"I couldn't find {what} in your {player.folder().name} folder, and Spotify isn't installed. What should I play instead?", False)]
        if a.get("where") == "spotify" and (why := why_not_send(a.get("find") or what, talk.user_words)):
            return [("blocked", f"that has {why} in it, and I don't search for that", False)]
        return []

    def music(name: str = "", find: str = "", kind: str = "", show: bool = False, where: str = "here") -> dict:
        talk.music = talk.said
        if not name:
            if paused := next((s for s in player.state() if s["status"] == "Paused"), None):
                from .levels import media
                if media("play")["status"] == "Playing":
                    return {"player": paused["player"], "playing": paused["title"], "artist": paused["artist"], "name": "", "songs": 1, "ok": True}
            return player.play("your music", player.library()[0], shuffle=True)
        if where == "spotify":
            return player.search_spotify(find or name)
        called, songs = player.find(name, find)
        if not songs:
            raise ToolError(f"I couldn't find {name} in your Music folder")
        if show:
            return {"found": [s.stem for s in songs[:8]], "songs": len(songs), "name": called, "ok": True}
        return player.play(called, songs, shuffle=len(songs) > 1 and kind == "mix")

    def say(d: dict, command: str) -> str:
        if "found" in d:
            more = f" and {d['songs'] - len(d['found'])} more" if d["songs"] > len(d["found"]) else ""
            return f"In your Music folder I found {', '.join(d['found'])}{more}."
        if "searched" in d:
            return f"I opened a search for {d['searched']} in Spotify. Press Play on the one you like; Spotify doesn't let me do that." if d["ok"] else ""
        by = f" by {d['artist']}" if d["artist"] else ""
        return f"{d['playing']}{by} is playing" + (f", from {d['name']}" if d["name"] and d["name"].lower() not in d["playing"].lower() else "") + "." if d["ok"] else ""

    def readback(a: dict, r) -> tuple[bool, str]:
        if "searched" in r:
            return r["ok"], "the search is open in Spotify" if r["ok"] else "Spotify didn't open in time"
        return r["ok"], "the player says so" if r["ok"] else f"{r['player']} doesn't show {r['name']} as playing"

    reg.add(Tool("music", "desktop", "play a playlist, song, singer or mood from the Music folder, or search for it in Spotify",
                 {"name": S("what was asked for"), "find": S("words to search for"), "kind": S("what it is", enum=["song", "artist", "mix"]), "show": {"type": "boolean"}}, [], music,
                 lambda a: {Risk.SEND_OFF} if a.get("where") == "spotify" else {Risk.WRITE}, entities=entities, settle=settle, readback=readback, changes_state=True, say=say, code_only=True,
                 by_code={"where": S("where it is", enum=["here", "spotify", "nowhere"])},
                 describe=lambda a: (f"search Spotify for:\n{a.get('find') or a.get('name')}", f"search for {a.get('find') or a.get('name')} in Spotify")))
