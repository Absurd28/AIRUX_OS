"""Music: what the user's words ask for (aira.songs), and playing it from the Music folder or searching in Spotify (aira.music). No real player here."""
from __future__ import annotations

import datetime as dt

import pytest

from aira import music, steps
from aira.songs import wanted
from test_guard import home  # noqa: F401
from test_notes import rig  # noqa: F401

NOW = dt.datetime(2026, 11, 14, 10, 0)


@pytest.mark.parametrize("said, words, kind", [
    ("Play some sad Hindi songs", "sad Hindi", "mix"), ("play some lo-fi music", "lo-fi", "mix"), ("Play something happy", "happy", "mix"), ("I'm feeling low, play some music", "sad", "mix"),
    ("I'm feeling sad today, can you play something to cheer me up", "happy", "mix"), ("Play romantic Punjabi songs", "romantic Punjabi", "mix"), ("play old Tamil melodies", "old Tamil", "mix"),
    ("Play 90s Bollywood songs", "90s bollywood", "mix"), ("play music for studying", "study", "mix"), ("I feel like dancing, play some English songs", "dance English", "mix"),
    ("I had a bad day. Play something to cheer me up.", "happy", "mix"), ("It's raining, play some music", "rainy day", "mix"), ("play Hindi", "Hindi", "mix"), ("can you play something in Korean", "Korean", "mix"), ("play a sad hindi playlist", "sad Hindi", "mix"),
    ("Open Spotify and play some Marathi songs", "Marathi", "mix"), ("play energetic gym music in English", "energetic workout English", "mix"),
    ("Play Believer by Imagine Dragons on Spotify.", "Believer Imagine Dragons", "song"), ("Play the song Kesariya", "Kesariya", "song"), ("play Tum Hi Ho on Spotify", "Tum Hi Ho", "song"),
    ("Search for the song Shape of You and play it", "Shape of You", "song"), ("Play Arijit Singh songs", "Arijit Singh", "artist"), ("Play some songs by Taylor Swift", "Taylor Swift", "artist"),
    ("play romantic songs by Arijit Singh", "Arijit Singh romantic", "artist")])
def test_what_is_to_be_heard(said, words, kind):
    w = wanted(said)
    assert (w.words, w.kind, w.show) == (words, kind, False)


@pytest.mark.parametrize("said, words", [("Search for sad Hindi songs on Spotify", "sad Hindi"), ("Find me some workout songs", "workout"), ("suggest me some songs for a long drive", "road trip"),
                                         ("search spotify for party songs in Telugu", "party Telugu")])
def test_looking_is_not_playing(said, words):
    assert (w := wanted(said)).show and w.words == words


@pytest.mark.parametrize("said", [
    "Play a song", "Play music", "play some songs", "Play the next song", "play it again", "Play my liked songs", "Play my workout playlist", "Play a game", "play the video on YouTube", "Find my songs folder",
    "find budget.csv", "search for solar panels", "How many Hindi songs do I have?", "Remind me to play some music", "I like Hindi songs", "Turn the music down", "Write a sad poem in Hindi", "I'm happy",
    "translate good morning to Hindi", "give me a minute", "I want to sleep", "I need a new idea for work", "I want a romantic poem", "start a new note about old songs", "find me a paper about music",
    "Don't play sad songs", "Open Chrome and play some jazz", "stop the music", "Add this to the Lo-Fi Beats playlist", "I want to work on my idea", "put on the light", "Play my late night coding playlist"])
def test_nothing_to_look_for(said):
    assert wanted(said) is None


@pytest.fixture
def band(home, monkeypatch):  # noqa: F811
    """A Music folder and a made-up player. band.now is what playerctl would say."""
    m = home / "Music"
    for f in ("Jazz/Blue Train.mp3", "Jazz/So What.flac", "Arijit Singh/Kesariya.mp3", "Believer - Imagine Dragons.ogg", "cover.jpg"):
        (m / f).parent.mkdir(parents=True, exist_ok=True)
        (m / f).write_bytes(b"x")
    (m / "Late Night Coding.m3u").write_text("#EXTM3U\nJazz/So What.flac\nhttps://radio.example/live\n/etc/passwd\nJazz/gone.mp3\n")

    class Band:
        folder, now, started, works, spotify, commands, quits = m, [], [], True, None, [], True

    def run(cmd, **k):
        Band.commands.append(cmd)
        if cmd[-1] == "Quit" and Band.quits:
            Band.now = [s for s in Band.now if s["player"] != "elisa"]
    monkeypatch.setattr(music, "folder", lambda: m)
    monkeypatch.setattr(music, "STARTING", 0.3)
    monkeypatch.setattr(music.time, "sleep", lambda s: None)
    monkeypatch.setattr(music, "state", lambda: Band.now)
    monkeypatch.setattr(music, "spotify", lambda: Band.spotify)
    monkeypatch.setattr(music.shutil, "which", lambda n: f"/usr/bin/{n}")
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(home))
    monkeypatch.setattr(music.subprocess, "run", run)

    def popen(cmd, **k):
        Band.started.append(cmd)
        if "spotify" in cmd[0]:
            Band.now = [{"player": "spotify", "status": "Stopped", "artist": "", "title": "", "url": ""}]
            return
        first = (home / "aira-music.m3u8").read_text().splitlines()[1]
        Band.now = [{"player": "elisa", "status": "Playing" if Band.works else "Stopped", "artist": "", "title": first.rsplit("/", 1)[1].rsplit(".", 1)[0], "url": f"file://{first}".replace(" ", "%20")}]
    monkeypatch.setattr(music.subprocess, "Popen", popen)
    return Band


@pytest.mark.parametrize("said, plays, of", [
    ("Play my late night coding playlist", "So What", "Late Night Coding"), ("Play the Jazz album", None, "Jazz"), ("Play some jazz", None, "Jazz"),
    ("Play the song Kesariya", "Kesariya", ""), ("Play Arijit Singh songs", "Kesariya", "Arijit Singh"), ("Play Believer by Imagine Dragons on Spotify.", "Believer - Imagine Dragons", "")])
def test_from_the_music_folder(rig, band, said, plays, of):  # noqa: F811
    o = rig()
    t = o.handle(said)
    assert " is playing" in t.reply and of in t.reply and not o.asked and len(band.started) == 1      # nothing leaves the machine, so nobody is asked
    assert plays is None or t.reply.startswith(plays)


def test_only_songs_that_are_there_are_in_a_playlist(band):
    name, songs = music.find("late night coding")
    assert name == "Late Night Coding" and [s.name for s in songs] == ["So What.flac"]


def test_any_music_and_another_one(rig, band):  # noqa: F811
    o = rig()
    assert "is playing" in o.handle("Play some music").reply
    assert steps.read("something else", NOW, o.registry.talk) is None          # the request before has to be over first
    o.registry.talk.hear("play something else")
    assert steps.read("play something else", NOW, o.registry.talk).calls == (("system", "controls", {"action": "next"}),)


def test_what_plays_is_paused_first(rig, band):  # noqa: F811
    band.now = [{"player": "vlc", "status": "Playing", "artist": "", "title": "Film", "url": ""}]
    rig().handle("Play some jazz")
    assert ["playerctl", "-p", "vlc", "pause"] in band.commands


def test_it_never_says_it_plays_when_it_does_not(rig, band):  # noqa: F811
    band.works = False
    t = rig().handle("Play some jazz")
    assert "is playing" not in t.reply and "doesn't show Jazz as playing" in t.reply


def test_what_is_not_there_is_a_question(rig, band):  # noqa: F811
    o = rig()
    t = o.handle("Play some sad Hindi songs")
    assert t.kind == "ask" and "couldn't find" in t.reply and "Spotify isn't installed" in t.reply and not band.started


def test_spotify_only_after_a_yes(rig, band):  # noqa: F811
    band.spotify = ["/usr/bin/spotify"]
    o = rig(yes=False)
    o.handle("Play some sad Hindi songs")
    assert len(o.asked) == 1 and not band.started
    t = rig().handle("Play some sad Hindi songs")
    assert band.started == [["/usr/bin/spotify", "--uri=spotify:search:sad%20Hindi"]] and "Press Play on the one you like" in t.reply and "is playing" not in t.reply


def test_nothing_private_is_searched_for(rig, band):  # noqa: F811
    band.spotify = ["/usr/bin/spotify"]
    o = rig()
    assert "don't search for" in o.handle("Play the song called my password is hunter22 on Spotify").reply and not band.started and not o.asked


def test_looking_is_not_playing_here(rig, band):  # noqa: F811
    t = rig().handle("Find me some jazz songs")
    assert "Blue Train" in t.reply and "So What" in t.reply and not band.started


@pytest.mark.parametrize("said", ["Play the next song", "Pause the music", "Play a game", "play the video", "Play chess", "Play the holiday video folder"])
def test_not_for_the_music_reader(said):
    r = steps.read(said, NOW)
    assert r is None or r.calls[0][1] != "music"


def test_an_old_song_does_not_pass_for_new_music(rig, band):  # noqa: F811
    o, old = rig(), {"player": "elisa", "status": "Playing", "artist": "", "title": "So What", "url": f"file://{band.folder}/Jazz/So%20What.flac"}
    band.now = [old]
    assert " is playing" in o.handle("Play some jazz").reply
    assert any(c[-1] == "Quit" for c in band.commands) and len(band.started) == 1
    band.now, band.quits, band.started[:] = [old], False, []           # it doesn't close: then nothing is claimed
    t = o.handle("Play some jazz")
    assert "is playing" not in t.reply and "didn't close" in t.reply and band.started == []
