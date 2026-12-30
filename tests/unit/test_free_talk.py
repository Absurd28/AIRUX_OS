"""Talking without the talk key: what counts as her name, as a yes, as a stop, and what is not for her."""
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from aira import wake  # noqa: I001
from aira import hands_free
from aira.approval import HANDS_FREE
from aira.broker import Broker
from aira.ear import Heard
from aira.free_talk import FreeTalk
from aira.persona import Persona
from aira.shell.server import Shell
from aira.tools.base import Registry, Risk, Tool
from aira.voice import Transcriber, VoiceSession, normalise_transcript, unloop

LOUD = (b"\x00\x20" * 8000)
ARGS = {"window": {"action": "close", "app": "Calculator"}, "delete_path": {"path": "~/Desktop/old.log"}}
RISK = {"window": Risk.STOP, "delete_path": Risk.DELETE}


class Voice:
    speaking, saying, ended, play = False, "", 0.0, True

    def __init__(self):
        self.said, self.calls = [], []

    def say(self, text):
        self.said.append(text)
        return {"spoken": True, "interrupted": False, "error": ""}

    def interrupt(self):
        self.calls.append("interrupt")
        self.speaking = False

    def pause(self):
        self.calls.append("pause")

    def resume(self):
        self.calls.append("resume")


class NoEar:
    def __init__(self, cutter, problem):
        self.on = False

    def listen(self, on):
        self.on = on

    def close(self):
        pass


class Rig:
    def __init__(self, tmp_path, monkeypatch, locked=False):
        monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
        monkeypatch.setattr("aira.quiet.others_down", dict)
        self.voice, self.text, self.is_locked = Voice(), "", locked
        self.shell = Shell()
        self.shell.voice = SimpleNamespace(speaker=self.voice)
        self.shell.orch = SimpleNamespace(persona=Persona(["Sam"]), registry=Registry())
        self.shell.aloud = True
        self.commands = []
        monkeypatch.setattr(self.shell, "said", self.commands.append)
        self.free = self.shell.free = FreeTalk(self.shell, lambda pcm: self.text, normalise_transcript, lambda: self.is_locked, cutter=lambda *a, **k: None, ear=NoEar)
        self.shell.listen(True)
        self.voice.calls, self.out = [], []

    def hear(self, text, score=0.0, started=None, early=False, loud=-15.0):
        self.text, now = text, time.perf_counter()
        got = self.free.decide(Heard(LOUD, now if started is None else started, now, score, early, loud))
        time.sleep(0.02)
        return got

    def ask(self, tool="window"):
        th = threading.Thread(target=lambda: self.out.append(self.shell.confirm("desktop", tool, ARGS[tool], {RISK[tool]})))
        th.start()
        self.wait(lambda: self.shell.question and self.shell.question.asked_at)
        return th

    def wait(self, cond):
        end = time.perf_counter() + 3
        while not cond():
            assert time.perf_counter() < end, "timed out"
            time.sleep(0.005)


@pytest.fixture
def r(tmp_path, monkeypatch):
    return Rig(tmp_path, monkeypatch)


# ------------------------------------------------------------ her name
@pytest.mark.parametrize("text, score, rest", [
    ("Hey Ira, open Calculator.", 0.3, "open Calculator."), ("Heira open calculator", 0.3, "open calculator"), ("Wake up, Ira. I am home.", 0.2, "I am home."), ("HAY-I-RA open calculator.", 0.3, "open calculator."),
    ("Hey Aayara what's the time?", 0.98, "what's the time?"), ("He eyed open Calculator", 0.98, "open Calculator"), ("A item what's the time?", 0.98, "what's the time?"), ("Hey Aida.", 0.9, ""), ("Hey Anna.", 0.98, ""), ("Hey, Iris.", 0.9, ""), ("He I will.", 0.9, ""), ("Hey AIRA, what's the time?", 0.2, "what's the time?"), ("What's the time, AIRA?", 0.2, "What's the time"), ("mumble", 0.98, "")])
def test_called(text, score, rest):
    c = wake.read(text, score)
    assert c.called and c.rest == rest


@pytest.mark.parametrize("text, score", [
    ("Hey Siri, what's the time?", 0.05), ("Hey Sarah, are you coming?", 0.4), ("Hey, Iris.", 0.3), ("However, that was a new era.", 0.3), ("Wake up, I am home.", 0.3), ("Hey, I will call you.", 0.3),
    ("Hey Aisha, are you coming?", 0.3), ("Hey Anna.", 0.6), ("mumble", 0.95), ("Yeah right.", 0.94), ("Yes, I am.", 0.8), ("Hey YAR!", 0.9), ("Volume up.", 0.56), ("Hey Arian!", 0.93), ("He eyed open Calculator and write it down", 0.6), ("Hey, are you there? What happened?", 0.95), ("Yes, I will.", 0.3), ("Yes I will do it tomorrow", 0.95), ("Hey Arian, are you coming to the market with us today?", 0.9), ("I told Ira yesterday that we would come.", 0.9)])
def test_not_called(text, score):
    c = wake.read(text, score)
    assert not c.called and not c.yes


@pytest.mark.parametrize("text, score, yes", [("Yes, Ira.", 0.0, True), ("Yes, I will.", 0.9, True), ("Yes, I will.", 0.4, False), ("Yes, Ayla.", 1.0, True), ("Yes, Ayla.", 0.5, False), ("Yes, I know.", 1.0, False), ("Yes.", 0.0, False), ("Yes, sir.", 0.4, False),
                                              ("Yes, Ira, but not that one.", 0.9, False), ("Yes, AIRA, wait.", 0.9, False)])
def test_yes_aira(text, score, yes):
    assert wake.read(text, score).yes is yes


# ------------------------------------------------------------ approving
def test_yes_with_her_name_approves_a_small_thing(r):
    t = r.ask("window")
    assert r.hear("Yes, Ira.", 0.6) == "yes"
    t.join(3)
    assert r.out == ["hands-free"]


def test_it_never_approves_anything_else(r):
    t = r.ask("delete_path")
    assert r.hear("Yes, AIRA.", 0.99) == ""
    r.wait(lambda: any("need a click" in s for s in r.voice.said))
    assert not r.out
    r.shell.answer(r.shell.question.id, False)
    t.join(3)
    assert r.out == [False]


def test_the_list_is_short_and_the_broker_checks_it_too():
    assert HANDS_FREE == {"window": ("action", {"close"}), "in_app": ("action", {"type"}), "schedule": ("action", {"cancel"})}
    reg = Registry()
    s = {"type": "string"}
    for name, risk in (("window", Risk.STOP), ("in_app", Risk.EXEC), ("schedule", Risk.DELETE), ("delete_path", Risk.DELETE), ("install_package", Risk.INSTALL)):
        reg.add(Tool(name, "desktop", "x", {"action": s, "x": s}, [], lambda **k: {}, frozenset({risk})))
    b = Broker(reg, None, lambda *a: "hands-free", sink=lambda e: None)
    for name, action, ok in (("window", "close", True), ("in_app", "type", True), ("schedule", "cancel", True), ("in_app", "press", False), ("schedule", "move", False),
                             ("delete_path", "close", False), ("install_package", "", False)):
        assert b.decide("desktop", name, {"action": action}).allowed is ok, (name, action)


@pytest.mark.parametrize("text", ["Yes.", "Yes, please.", "Yeah, do it."])
def test_a_plain_yes_from_the_room_does_nothing(r, text):
    t = r.ask("window")
    assert r.hear(text, 0.05) == ""
    r.wait(lambda: any("with my name" in s for s in r.voice.said))
    n = len(r.voice.said)
    assert r.hear(text, 0.05) == "" and not r.out
    time.sleep(0.05)
    assert len(r.voice.said) == n                      # she explains it once
    r.shell.answer(r.shell.question.id, False)
    t.join(3)
    assert r.out == [False]


def test_a_yes_from_before_the_question_ended_does_not_count(r):
    t = r.ask("window")
    assert r.hear("Yes, AIRA.", 0.9, started=r.shell.question.asked_at - 0.01) == "" and not r.out
    r.shell.answer(r.shell.question.id, False)
    t.join(3)


@pytest.mark.parametrize("text", ["No.", "Stop.", "No, AIRA.", "Hey AIRA, stop.", "Don't do that."])
def test_a_no_always_counts(r, text):
    t = r.ask("delete_path")
    assert r.hear(text, 0.0) == "no"
    t.join(3)
    assert r.out == [False]


def test_no_yes_while_the_screen_is_locked(r):
    t = r.ask("window")
    r.is_locked, n = True, len(r.voice.said)
    assert r.hear("Yes, AIRA.", 0.9) == "" and r.hear("Yes.") == "" and not r.out
    time.sleep(0.05)
    assert len(r.voice.said) == n                      # and she does not repeat the question to the room
    r.shell.answer(r.shell.question.id, False)
    t.join(3)


def test_a_command_while_she_waits_is_no_command(r):
    t = r.ask("window")
    r.hear("Hey AIRA, open Calculator.", 0.9)
    assert r.commands == [] and not r.out
    r.shell.answer(r.shell.question.id, False)
    t.join(3)


def test_her_name_without_a_clear_yes_makes_her_ask_again(r):
    t = r.ask("window")
    assert r.hear("Yes, I know.", 1.0) == "" and not r.out
    r.wait(lambda: any("Was that a yes" in s for s in r.voice.said))
    r.wait(lambda: r.shell.question.asked_at)
    assert r.hear("Yes, Aida.", 1.0) == "yes"
    t.join(3)
    assert r.out == ["hands-free"]


# ------------------------------------------------------------ commands and follow-ups
def test_name_and_request_in_one_breath(r):
    assert r.hear("Hey Ira, open Calculator.", 0.8) == "command" and r.commands == ["open Calculator."]


def test_the_name_alone_opens_her_ear(r):
    assert r.hear("Hey Ira.", 0.8) == "call" and r.commands == []
    assert r.hear("What's the time?") == "command" and r.commands == ["What's the time?"]


def test_nothing_without_the_name(r):
    assert r.hear("What's the time?") == "" and r.commands == []


def test_follow_up_only_while_the_window_is_open(r):
    r.free.answered()
    assert r.hear("And tomorrow?") == "command"
    r.free.open_until = time.perf_counter() - 0.01
    assert r.hear("And on Monday?") == "" and r.commands == ["And tomorrow?"]


def test_a_quiet_sound_is_no_follow_up(r):
    r.free.answered()
    assert r.hear("The difference.", loud=-41.0) == "" and r.commands == []
    assert r.hear("What's on today?", loud=-24.0) == "command"


def test_a_film_can_not_go_on_for_ever(r):
    for i in range(8):
        r.free.answered()
        r.hear(f"Where is number {i}?")
    assert len(r.commands) == 4
    r.free.answered()
    r.hear("Hey AIRA, what's the time?", 0.9)
    r.free.answered()
    r.hear("And in London?")
    assert len(r.commands) == 6


# ------------------------------------------------------------ cutting in
def test_stop_and_her_name_stop_her(r):
    for text, want in (("Stop.", "stop"), ("AIRA, stop.", "stop"), ("Wait.", "stop"), ("Hey AIRA.", "call"), ("Hey AIRA, open Calculator.", "command")):
        r.voice.speaking, r.voice.saying, r.voice.calls = True, "You have three things today", []
        r.free.somebody()
        assert r.voice.calls == ["pause"]
        assert r.hear(text, 0.9 if "AIRA" in text else 0.0, early=True) == want and "interrupt" in r.voice.calls


def test_a_stop_is_a_stop_even_if_it_sounds_like_her_name(r):
    r.voice.speaking, r.voice.saying = True, "You have three things today"
    assert r.hear("Stop.", 0.95, early=True) == "stop"


def test_a_badly_heard_stop_counts_only_while_she_talks(r):
    for text in ("Either stop.", "Hi, Rastop.", "with", "quit"):
        r.voice.speaking, r.voice.saying = True, "You have three things today"
        assert r.hear(text, early=True) == "stop"
        assert r.hear(text) == ""
    r.voice.speaking = True
    assert r.hear("The bus to the station does not stop.", early=True) == ""


def test_she_waits_longer_once_her_name_was_in_it(r, monkeypatch):
    monkeypatch.setattr("aira.free_talk.HOLD", 0.05)
    monkeypatch.setattr("aira.free_talk.HOLD_NAMED", 0.4)
    r.voice.speaking = True
    r.free.somebody()
    time.sleep(0.15)
    assert r.voice.calls == ["pause", "resume"]
    r.voice.calls = []
    r.free.somebody()
    r.free.name()
    time.sleep(0.15)
    assert "resume" not in r.voice.calls
    time.sleep(0.4)
    assert r.voice.calls[-1] == "resume"


def test_a_long_film_scene_does_not_leave_the_sound_down(r):
    calls = []
    r.shell.quiet = type("Q", (), {"down": lambda s: calls.append("down"), "up": lambda s: calls.append("up"), "music": False})()
    r.free.name()
    r.free.piece(Heard(b"", 0.0, 31.0, 0.0))
    r.wait(lambda: calls == ["down", "up"])


def test_other_talk_only_pauses_her(r):
    r.voice.speaking, r.voice.saying = True, "You have three things today"
    assert r.hear("I think we should eat at eight.", early=True) == ""
    assert "interrupt" not in r.voice.calls and r.commands == []


def test_she_ignores_herself(r):
    r.voice.speaking, r.voice.saying = True, "Hi, I'm AIRA. You have three things today, boss."
    assert r.hear("I'm AIRA, you have three things.", 0.95, early=True) == ""
    assert "interrupt" not in r.voice.calls


# ------------------------------------------------------------ off, sleep, locked
def test_stop_listening_is_kept(r, tmp_path):
    assert r.hear("Hey AIRA, stop listening.", 0.9) == "deaf"
    assert not r.free.on and hands_free.wanted() is False and r.hear("Hey AIRA, open Calculator.", 0.9) == ""
    r.shell.listen(True)
    assert r.free.on and hands_free.wanted() is True


def test_go_to_sleep(r):
    assert r.hear("Go to sleep.") == "" and not r.shell.asleep.is_set()
    assert r.hear("Hey AIRA, go to sleep.", 0.9) == "sleep" and r.shell.asleep.is_set()


def test_locked_means_nothing_is_done(r):
    r.is_locked = True
    for text in ("Hey AIRA, open Calculator.", "Hey AIRA, what's on today?", "Hey AIRA, go to sleep."):
        assert r.hear(text, 0.9) == ""
    assert r.commands == [] and len(r.voice.said) == 1 and "locked" in r.voice.said[0]
    r.free.answered()
    assert r.free.open_until == 0


def test_the_talk_key_goes_first(r):
    now = time.perf_counter()
    r.shell.key_down, r.shell.let_go = now - 1, now + 5
    assert r.hear("Hey AIRA, open Calculator.", 0.9) == "" and r.commands == []


@pytest.mark.parametrize("text, want", [("OKIRA, " * 40, "OKIRA"), ("Hey Aida. Hey Aida.", "Hey Aida."), ("Hey, I will open calculator. [BLANK_AUDIO]", "Hey, I will open calculator."), ("No no.", "No no."),
                                        ("What's the time?", "What's the time?"), ("", ""), ("[BLANK_AUDIO]", ""), ("(speaking in foreign language)", "")])
def test_whisper_going_round_in_circles(text, want):
    assert unloop(text) == want


# ------------------------------------------------------------ the listener, and the panel it opens
def test_the_listener_only_opens_her(monkeypatch, tmp_path):
    from aira import listener as li
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    opened, told = [], []
    x = li.Listener(lambda pcm, hint="": x.hinted if hint else x.text, lambda: opened.append(1), lambda s: told.append(s) or True, lambda: None)
    x.hinted = "mumble"
    for text, score, want in (("Wake up, Ira. I am home.", 0.8, ["I am home."]), ("Hey Ira.", 0.8, [""]), ("Hey Siri.", 0.3, []), ("mumble", 1.0, []), ("Yes, Ira.", 0.9, []), ("Hey Ira, stop.", 0.9, []),
                              ("Hey Ira, go to sleep.", 0.9, [])):
        opened.clear()
        told.clear()
        x.text = text
        x._busy.acquire()
        x.check(Heard(LOUD, 0.0, 1.0, score))
        assert told == want and len(opened) == len(want), text


@pytest.mark.parametrize("raw, hinted, score, rest", [
    ("Hi, I'm it!", "Hi, Ira.", 0.99, ""), ("Okay, error.", "Okay, era.", 0.99, ""), ("Hey Iris.", "Hey, Iris.", 0.99, ""),       # her name, badly written; the detector is sure
    ("Hey Iris.", "Hey, Iris.", 0.6, None), ("Hi, I'm it!", "Hi, Ira.", 0.15, None),                                                    # it is not sure
    ("Okay, I will.", "Okay, I will.", 1.0, None), ("TV noise", "Aria.", 1.0, None),                                                   # sure, but nobody greeted a name
    ("Hey Aerith open the browser", "Hey, Ira, open the browser.", 0.99, "open the browser."), ("Hello Aria Khan speaking", "Hello, Ira Khan speaking.", 1.0, None),
    ("Hey Ira.", "", 0.05, None), ("Hey Ira.", "", 0.2, "")])
def test_what_opens_her(raw, hinted, score, rest):
    from aira import wake
    assert wake.opens(raw, score, lambda: hinted) == rest


def test_a_panel_that_closes_while_it_opens_is_not_waited_for(monkeypatch):
    """Seen on the 0.2 ISO: the listener was deaf for the rest of the 45 seconds."""
    from aira import listener as li
    seen = iter([False, True, True, False])
    monkeypatch.setattr(li.time, "sleep", lambda s: None)
    monkeypatch.setattr(li.hands_free, "panel_open", lambda: next(seen))
    monkeypatch.setattr(li.hands_free, "folder", lambda: Path("/nowhere"))
    assert li.tell_panel("open the browser") is False and next(seen, "all read") == "all read"


def test_a_panel_that_is_gone_before_anyone_saw_it_is_not_waited_for(monkeypatch):
    """Closed within the 0.4 seconds between two looks, or crashed while starting."""
    from aira import listener as li
    looks, slept = [], []
    monkeypatch.setattr(li.time, "sleep", slept.append)
    monkeypatch.setattr(li.hands_free, "panel_open", lambda: False)
    assert li.tell_panel("", lambda: looks.append(1) or len(looks) < 3) is False and len(slept) == 3
    told = []
    x = li.Listener(lambda pcm, hint="": "Hey AIRA", lambda: "aira-panel-1", lambda said, alive: told.append(alive()) or True, lambda: None)
    monkeypatch.setattr(li, "running", lambda unit: unit == "aira-panel-1")
    x._busy.acquire()
    assert x.check(SimpleNamespace(pcm=b"x", score=0.9)) and told == [True]


def test_the_listener_listens_only_if_it_was_turned_on_and_no_panel_is_open(monkeypatch, tmp_path):
    from aira import listener as li
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    made = []
    x = li.Listener(lambda pcm: "", ear=lambda: made.append(1) or NoEar(None, None))
    assert x.settle() is False and made == []           # never asked: the sound models are not even loaded
    hands_free.want(False)
    assert x.settle() is False and made == []
    hands_free.want(True)
    assert x.settle() is True and x.ear.on
    lock = hands_free.hold_panel()
    assert hands_free.panel_open() and x.settle() is False and not x.ear.on
    lock.close()
    assert x.settle() is True and x.ear.on


def test_it_is_off_until_the_user_turns_it_on(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    s = Shell()
    assert s.ear_state() == {"event": "ear", "on": False, "asked": False, "for": 0}
    assert not s.listen(True)["ok"] and hands_free.wanted() is None        # her voice is not loaded yet
    assert s.listen(False)["ok"] and s.ear_state()["asked"]


# ------------------------------------------------------------ the talk key while she waits
class Stt(Transcriber):
    text = ""

    def transcribe(self, wav):
        return self.text


def test_a_yes_with_the_talk_key_approves_anything_but_only_after_the_question(r, tmp_path):
    r.shell.voice = SimpleNamespace(speaker=r.voice, stt=Stt())
    t = r.ask("delete_path")
    q = r.shell.question
    for text, since, done in (("Yes.", q.asked_at - 1, False), ("Maybe.", None, False), ("Yes.", None, True)):
        r.shell.voice.stt.text = text
        n = len(r.voice.said)
        r.shell._spoken_answer(q, tmp_path / "x.wav", time.perf_counter() if since is None else since)
        if not done:
            r.wait(lambda: len(r.voice.said) > n)
            time.sleep(0.02)
            assert not r.out
    t.join(3)
    assert r.out == [True]


def test_a_question_that_is_only_on_the_screen_takes_the_talk_key_too(r, tmp_path):
    r.shell.aloud = False
    r.shell.voice = SimpleNamespace(speaker=r.voice, stt=Stt())
    r.shell.voice.stt.text = "Yes, do it."
    th = threading.Thread(target=lambda: r.out.append(r.shell.confirm("desktop", "delete_path", ARGS["delete_path"], {Risk.DELETE})))
    th.start()
    r.wait(lambda: r.shell.question and r.shell.question.on_screen)
    q = r.shell.question
    assert r.hear("Yes, AIRA.", 0.99) == "" and not r.out                  # nobody in the room was asked anything
    r.shell._spoken_answer(q, tmp_path / "x.wav", q.shown - 1)
    time.sleep(0.02)
    assert not r.out and r.voice.said == []
    r.shell._spoken_answer(q, tmp_path / "x.wav", time.perf_counter())
    th.join(3)
    assert r.out == [True]


def test_a_request_without_the_key_goes_the_same_way_and_opens_the_window(tmp_path, monkeypatch):
    r = Rig(tmp_path, monkeypatch)
    monkeypatch.undo()
    asked = []
    turn = SimpleNamespace(reply="Which file do you mean?", kind="ask", runs=[])
    orch = SimpleNamespace(handle=lambda text: asked.append(text) or turn, vault=SimpleNamespace(setting=lambda *a: None), persona=Persona(["Sam"]), registry=Registry(), listeners=[])
    r.shell.attach(orch, VoiceSession(orch, Stt(), r.voice))
    Shell.said(r.shell, "open the file")
    r.wait(lambda: r.free.open_until > time.perf_counter() + 9)            # she asked something: more time to answer
    assert asked == ["open the file"] and r.voice.said == ["Which file do you mean?"]
    assert [e["event"] for e in r.shell.history] == ["you", "aira"] and not r.shell.aloud
