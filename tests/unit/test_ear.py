"""Cutting sound into pieces of speech, with a made-up "is this speech?" and no microphone."""
import numpy as np
import pytest

from aira.ear import BEFORE, END, END_SHORT, FRAME, LONGEST, RATE, Cutter

HUM, TALK, NAME = 1, 1000, 2000               # TALK is about -30 dB


class FakeVad:
    def __call__(self, frame):
        return 0.9 if abs(frame).max() >= TALK else 0.05

    def reset(self):
        pass


class FakeDetector:
    def feed(self, x):
        return 0.95 if abs(x).max() >= NAME else 0.02

    def reset(self):
        pass


class Rig:
    def __init__(self, short=False):
        self.pieces, self.events, self.t = [], [], 0.0
        self.cut = Cutter(self.pieces.append, lambda: self.events.append(("start", self.t)), lambda: self.events.append(("name", self.t)), FakeVad(), FakeDetector(), lambda: short)

    def play(self, level, seconds, size=333):
        x = np.full(int(seconds * RATE), level, "<i2")
        for i in range(0, len(x), size):            # pieces of any size
            y = x[i:i + size]
            self.t += len(y) / RATE
            self.cut.feed(y.tobytes(), self.t)
        return self


def test_one_piece_with_its_times():
    r = Rig().play(HUM, 2).play(TALK, 1.5).play(HUM, 1.5)
    (h,) = r.pieces
    assert h.started == pytest.approx(2.0, abs=0.08) and h.ended == pytest.approx(3.5, abs=0.08) and not h.early
    assert len(h.pcm) / 2 / RATE == pytest.approx(1.5 + BEFORE + END, abs=0.15)
    assert [e for e, _ in r.events] == ["start"] and h.score < 0.1


def test_a_short_pause_does_not_split_a_sentence():
    r = Rig().play(HUM, 1).play(TALK, 1).play(HUM, 0.4).play(TALK, 1).play(HUM, 1)
    assert len(r.pieces) == 1


def test_two_sentences_are_two_pieces():
    r = Rig().play(HUM, 1).play(TALK, 1).play(HUM, 1).play(TALK, 1).play(HUM, 1)
    assert len(r.pieces) == 2


def test_a_click_is_not_speech():
    r = Rig().play(HUM, 1).play(TALK, 0.05).play(HUM, 1)
    assert r.pieces == [] and r.events == []


def test_her_name_is_known_before_the_sentence_is_over():
    r = Rig().play(HUM, 1).play(NAME, 0.5).play(TALK, 1).play(HUM, 1)
    assert [e for e, _ in r.events] == ["start", "name"] and r.events[1][1] < 1.6 and r.pieces[0].score > 0.9


def test_quicker_while_she_speaks():
    slow, fast = (Rig(s).play(HUM, 1).play(TALK, 0.4) for s in (False, True))
    for r in (slow, fast):
        while not r.pieces:
            r.play(HUM, 0.02)
    assert fast.t == pytest.approx(1.4 + END_SHORT, abs=0.1) and slow.t == pytest.approx(1.4 + END, abs=0.1) and fast.pieces[0].early


def test_what_is_left_of_her_own_voice_does_not_count_while_she_speaks():
    left, near = 60, 2500                       # about -55 and -22 dB
    class AnySound(FakeVad):
        def __call__(self, frame):
            return 0.9 if abs(frame).max() >= left else 0.05
    for speaking, pieces in ((True, 0), (False, 1)):
        r = Rig(speaking)
        r.cut.vad = AnySound()
        r.play(HUM, 1).play(left, 2).play(HUM, 1)
        assert len(r.pieces) == pieces and len(r.events) == pieces
    r = Rig(True)
    r.cut.vad = AnySound()
    r.play(left, 1).play(near, 0.4).play(left, 1)
    assert len(r.pieces) == 1 and r.pieces[0].loud == pytest.approx(-22.4, abs=0.5) and r.pieces[0].started == pytest.approx(1.0, abs=0.1)


def test_a_film_is_dropped_until_it_is_quiet():
    r = Rig().play(HUM, 1).play(TALK, LONGEST + 5)
    assert [h.pcm for h in r.pieces] == [b""] and r.pieces.pop().score == 0
    r.play(HUM, 1).play(TALK, 1).play(HUM, 1)
    assert len(r.pieces) == 1 and len(r.pieces[0].pcm) / 2 / RATE < 3


def test_frames_do_not_drift():
    r = Rig().play(HUM, 10, size=FRAME - 1).play(TALK, 1, size=7).play(HUM, 1, size=4001)
    assert r.pieces[0].started == pytest.approx(10, abs=0.3)


# ------------------------------------------------------------ the microphone
def test_the_ear_opens_the_microphone_only_while_it_is_on():
    import threading
    import time

    from aira.ear import Ear
    opened, closed, heard = [], threading.Event(), []

    class Mic:
        def __init__(self, echo_free):
            opened.append(echo_free)
            self.off = threading.Event()

        def read(self):
            return b"" if self.off.wait(0.01) else b"\x01"        # half a sample at a time

        def close(self):
            self.off.set()
            closed.set()

    class Cut:
        def reset(self):
            pass

        def feed(self, pcm, now):
            assert len(pcm) % 2 == 0
            heard.append(pcm)
    e = Ear(Cut(), echo_free=True, microphone=Mic)
    time.sleep(0.05)
    assert opened == [] and not e.on
    e.listen(True)
    end = time.monotonic() + 3
    while not any(heard) and time.monotonic() < end:
        time.sleep(0.01)
    assert opened == [True] and any(heard)
    e.listen(False)
    assert closed.wait(2) and not e.on
    e.close()


def test_the_echo_free_microphone_is_no_other_programs_microphone():
    from aira.ear import PIPEWIRE
    assert "monitor.mode = true" in PIPEWIRE and "priority.session = 0" in PIPEWIRE and PIPEWIRE.count("{") == PIPEWIRE.count("}")
