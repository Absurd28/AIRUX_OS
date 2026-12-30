"""What AIRA asks, what she lists for the phone, and what she says she can do (phase 10, step 7)."""
from __future__ import annotations

import datetime as dt
import subprocess
import sys

import pytest

from aira import skills, steps
from aira.shell.server import lists, made_and_read
from aira.tools.base import CONFIRM
from test_guard import home  # noqa: F401
from test_notes import rig  # noqa: F401

NOW = dt.datetime(2026, 11, 14, 10, 0)


def test_every_question_has_plain_words(rig, home):  # noqa: F811
    o = rig()
    bare = [t.name for t in o.registry.tools.values() if t.describe is None and (callable(t.risk) or t.risk & CONFIRM)]
    assert set(bare) <= {"watch", "memory_control"}, bare             # these never ask, but after reading a page they would
    d = lambda name, **a: o.registry.get(name).describe(a)  # noqa: E731
    assert d("delete_path", path="~/report.txt") == ("move ~/report.txt to the trash", "put report.txt in the trash")
    assert "rm -r x" in d("run_command", command="rm -r x")[0] and "rm" not in d("run_command", command="rm -r x")[1]
    assert d("write_file", path="~/report.txt", content="new")[0] == "replace what is in ~/report.txt:\nnew"
    assert d("write_file", path="~/new.txt", content="new")[1] == "write new.txt"
    for t in o.registry.tools.values():                               # an odd call must not break the card
        if t.describe is not None and t.name in __import__("aira.tools.asks", fromlist=["ASKS"]).ASKS:
            shown, spoken = t.describe({k: "x" for k in t.params})
            assert shown and spoken and "None" not in shown


def test_lists_for_the_phone(rig, home):  # noqa: F811
    o = rig()
    o.vault.add("schedule", "water the plants", event_time=dt.datetime(2026, 11, 15, 18, 0))
    o.vault.add("schedule", "an old one", event_time=dt.datetime(2026, 11, 1, 10, 0))
    (home / "Documents/AIRA Ideas").mkdir(parents=True)
    (home / "Documents/AIRA Ideas/Sun lamp.txt").write_text("a lamp that follows the sun")
    got = lists(o.vault)
    assert [(r["text"], r["when"]) for r in got["reminders"]] == [("water the plants", "2026-11-15T18:00")]
    assert [i["name"] for i in got["ideas"]] == ["Sun lamp"] and got["waiting"] == []


def test_a_new_document_can_go_to_the_phone(rig, home):  # noqa: F811
    o = rig()
    (home / "notes.md").write_text("# Plan\n\nThe motor stops at 80 degrees.\n")
    t = o.handle("turn notes.md into a pdf")
    got = made_and_read(t)
    assert [f["name"] for f in got["files"]] == ["notes.pdf"], t.reply
    assert made_and_read(o.handle("what time is it?")) == {}


@pytest.mark.parametrize("first", ["aira.steps", "aira.steps_web", "aira.tools.lookup", "aira.tools.code", "aira.editors"])
def test_any_module_may_be_loaded_first(first):
    r = subprocess.run([sys.executable, "-c", f"import {first}"], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr[-500:]


def test_what_she_can_do():
    for said in ("What can you do?", "Hey AIRA, what can I ask you?", "show me what you can do"):
        assert "Play some jazz" in steps.read(said, NOW).reply, said
    for said in ("What can you do about the noise?", "what can you tell me about tea"):
        assert steps.read(said, NOW) is None, said
    assert len(skills.as_dicts()) == len(skills.SKILLS) and all(s["examples"] for s in skills.as_dicts())
