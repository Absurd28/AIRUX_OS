"""Files with undo, documents, ideas, names, the schedule, facts and things to watch (phase 10, step 3).
The model is scripted; requests that code reads need no script at all."""
from __future__ import annotations

import datetime as dt
import json
import subprocess
import sys
import time

import pytest

from aira import documents, names, schedule, steps, watch
from aira.llm import Completion
from aira.memory import backup
from aira.reminderd import Daemon, briefing
from aira.voice import spoken_text
from aira.writer import Writer
from test_guard import FakeLLM, call, home, make, reply, route  # noqa: F401

NOW = dt.datetime(2026, 11, 14, 10, 0)            # a Saturday
LETTER = "Dear [manager's name],\n\nI request two days of leave from [start date].\n\nThank you."


def text(content):
    """A writer step: plain text, not a tool call."""
    return lambda *_: content


class Model(FakeLLM):
    def chat(self, messages, schema=None, **k):
        c = super().chat(messages, schema, **k)
        return Completion(c.data, None, 0, 0, 0, 0) if isinstance(c.data, str) else c


@pytest.fixture
def rig(home, tmp_path):
    """rig(script, yes=True) -> the orchestrator, with .asked and a clock that can be moved."""
    for d in ("Documents", "Downloads", "Desktop"):
        (home / d).mkdir(exist_ok=True)

    def build(script=(), yes=True):
        asked = []
        orch, _, ran = make(home, tmp_path, [], lambda *a: asked.append(a) or yes)
        llm = Model(script)
        orch.llm = llm
        orch.registry.talk.writer.llm = llm
        for a in getattr(orch, "agents", {}).values():
            a.llm = llm
        orch.asked, orch.ran, orch.now = asked, ran, [NOW]
        orch.vault.clock = lambda: orch.now[0]
        return orch
    return build


def items(o):
    return [(i.text, i.event_time[:16], i.meta.get("repeat", "")) for i in schedule.every(o.vault)]


# ---------------------------------------------------------------- files and undo

def test_new_folder_and_undo(rig, home):
    o = rig()
    assert "folder Thesis is" in o.handle("Create a folder called Thesis in my documents").reply
    assert (home / "Documents/Thesis").is_dir()
    assert "already exists" in o.handle("Create a folder called Thesis in documents").reply
    assert "gone again" in o.handle("undo that").reply and not (home / "Documents/Thesis").exists()
    assert "no change of mine left" in o.handle("undo").reply


@pytest.mark.parametrize("tool, args, changed", [
    ("write_file", {"path": "~/report.txt", "content": "new"}, True),
    ("delete_path", {"path": "~/report.txt"}, False),
    ("move_path", {"source": "~/report.txt", "destination": "~/notes/r.txt"}, False)])
def test_the_older_file_tools_can_be_undone(rig, home, tool, args, changed):
    o = rig()
    r = o.broker.execute("desktop", tool, args)[1]
    assert r.ok and (home / "report.txt").exists() is changed
    assert "back" in o.handle("undo").reply
    assert (home / "report.txt").read_text() == "draft\n"
    assert not list((home / ".local/share/Trash/info").glob("*")) if tool == "delete_path" else True


def test_undo_leaves_a_file_that_changed_since(rig, home):
    o = rig()
    o.broker.execute("desktop", "write_file", {"path": "~/report.txt", "content": "new"})
    (home / "report.txt").write_text("the user's own later words")
    assert "has changed since then" in o.handle("undo").reply
    assert (home / "report.txt").read_text() == "the user's own later words"


def test_undo_needs_a_yes(rig, home):
    o = rig(yes=False)
    o.vault.keep_undo("folder", home / "notes2")
    (home / "notes2").mkdir()
    o.handle("undo")
    assert (home / "notes2").exists() and len(o.asked) == 1


def test_edit_changes_only_the_words(rig, home):
    o, f = rig(), home / "Documents/list.txt"
    f.write_text("milk, eggs, bread\n- tea\n")
    ex = lambda **a: o.broker.execute("desktop", "document", {"action": "edit", "path": "~/Documents/list.txt", **a})[1]
    assert ex(find="eggs", text="").ok and f.read_text() == "milk, bread\n- tea\n"
    assert ex(text="- salt").ok and f.read_text() == "milk, bread\n- tea\n- salt\n"
    assert not ex(find="rice", text="x").ok and f.read_text() == "milk, bread\n- tea\n- salt\n"


@pytest.mark.parametrize("path", ["~/.ssh/config", "/etc/hosts"])
def test_edit_stays_away_from_there(rig, home, path):
    (home / ".ssh").mkdir()
    (home / ".ssh/config").write_text("Host x\n")
    t = rig().registry.get("document")
    assert t.entities({"action": "edit", "path": path, "find": "x", "text": "y"})[0][0] == "blocked"


@pytest.mark.parametrize("kind", ["pdf", "docx"])
def test_convert_and_read_back(rig, home, kind):
    o = rig()
    (home / "Documents/plan.md").write_text("# Plan\n\nBuy a solar panel.\n")
    r = o.handle(f"Convert plan.md to {'PDF' if kind == 'pdf' else 'Word'}")
    assert f"plan.{kind} is in your Documents folder" in r.reply
    got = o.broker.execute("desktop", "read_file", {"path": f"~/Documents/plan.{kind}"})[1]
    assert "Buy a solar panel" in got.data["text"]
    assert "already exists" in o.handle(f"Convert plan.md to {'PDF' if kind == 'pdf' else 'Word'}").reply


# ---------------------------------------------------------------- writing

def test_a_letter_as_pdf(rig, home):
    o = rig([text(LETTER)])                              # code reads the order; only the writer needs a model
    t = o.handle("Write a leave letter to my manager for two days and save it as a PDF")
    p = home / "Documents/Leave letter to my manager for two days.pdf"
    assert p.is_file() and "two days of leave" in documents.read(p)
    assert "It's a draft" in t.reply and "[start date]" in t.reply and not o.llm.script


def test_what_the_writer_made_up_is_listed(rig, home):
    o = rig([route("desktop", "write"), call("document", action="write", text="note to landlord"), text("Dear Mr. Verma,\n\nThe tap leaks. Please send someone by 14 March."), reply("The note is written.")])
    t = o.handle("Write a note to my landlord that the tap leaks")
    assert "You didn't tell me these" in t.reply and "Verma" in t.reply
    assert "14 March" not in t.reply and "by [date]" in next((home / "Documents").glob("Note*")).read_text()      # a made-up date is a blank


@pytest.mark.parametrize("said, wrote, is_", [
    ("two days of leave", "from 12 January to 13 January 2027", "from [date] to [date]"),
    ("two days of leave", "on Monday, March 3rd, 2027", "on [date]"),
    ("leave on 5 and 6 January 2027", "on Tuesday, 5 January and January 6th, 2027", "on Tuesday, 5 January and January 6th, 2027"),
    ("leave on 5 January 2027", "on Friday, 5 January 2027", "on [date]"),               # it is a Tuesday
    ("two days of leave", "I may be away. In March we march.", "I may be away. In March we march."),
])
def test_dates_the_user_never_said(said, wrote, is_):
    assert Writer.without_made_up_dates(wrote, said) == is_


def test_a_made_up_story_is_quoted_back():
    letter = "Dear [name],\n\nThe tap leaks. I have tried to fix it myself using a wrench. The reason is [reason].\n\nThank you."
    assert Writer.untold(letter, "Write a letter to my landlord that the tap leaks") == ["I have tried to fix it myself using a wrench."]
    assert Writer.untold("I need leave because my sister is getting married.", "leave because my sister is getting married") == []


def test_where_a_letter_goes_is_not_in_the_letter(rig, home):
    o = rig([text("Dear [name],\n\nMay we move the exam?\n\nThank you.")])
    o.handle("Write an email to my professor asking to move the exam and save it as exam.txt")
    assert (home / "Documents/exam.txt").is_file() and "exam.txt" not in json.dumps(o.llm.calls[-1]["messages"])


def test_write_never_replaces_a_named_file(rig, home):
    (home / "Documents/cv.txt").write_text("mine")
    o = rig([route("desktop", "write"), call("document", action="write", path="~/Documents/cv.txt", text="a cv")])
    assert "don't replace files" in o.handle("Write a CV in a file called cv.txt").reply
    assert (home / "Documents/cv.txt").read_text() == "mine"


def test_a_table(rig, home):
    o = rig([route("desktop", "table"), call("document", action="write", path="Costs.xlsx", text="costs"),
             {"columns": ["Item", "Cost"], "rows": [["Rent", "9000"], ["Food", "4000"]]}, reply("The sheet is ready.")])
    assert "2 rows" in o.handle("Make an Excel sheet of my costs, rent 9000 and food 4000").reply
    assert (home / "Documents/Costs.xlsx").read_bytes()[:2] == b"PK"


# ---------------------------------------------------------------- ideas, names, the diary

IDEA = {"title": "Smart Bottle", "tidy": "A bottle that reminds you to drink.", "questions": ["Who is it for?"]}


def test_an_idea_in_the_users_own_words(rig, home):
    o = rig([IDEA])
    t = o.handle("I have an idea for a bottle that reminds me to drink")
    f = home / "Documents/AIRA Ideas/Smart Bottle.txt"
    assert "a bottle that reminds me to drink" in f.read_text() and "Who is it for?" in t.reply
    assert "1 idea in your notebook: Smart Bottle" in o.handle("What are my ideas?").reply
    assert "a bottle that reminds me to drink" in o.handle("Read my bottle idea").reply
    assert "couldn't find" in o.handle("Read my drone idea").reply


def test_a_tidy_version_with_new_facts_is_dropped(rig, home):
    o = rig([{**IDEA, "tidy": "A bottle by Samsung for 4999 rupees."}])
    assert "exact words only" in o.handle("I have an idea for a bottle that reminds me to drink").reply
    assert "Samsung" not in (home / "Documents/AIRA Ideas/Smart Bottle.txt").read_text()


def test_add_to_an_idea_and_undo(rig, home):
    o = rig([IDEA, route("assistant", "add"), *[call("ideas", action="add", about="bottle")] * 3, reply("Added.")])
    o.handle("I have an idea for a bottle that reminds me to drink")
    f = home / "Documents/AIRA Ideas/Smart Bottle.txt"
    before = f.read_bytes()
    o.handle("Add to the bottle idea that it should glow at night")
    assert "it should glow at night" in f.read_text()
    o.handle("undo")
    assert f.read_bytes() == before


def test_an_idea_with_a_password_is_not_written(rig, home):
    o = rig()
    t = o.handle("Save this idea: my bank password is hunter22 for the app")
    assert "never write down" in t.reply and not (home / "Documents/AIRA Ideas").exists()


def test_a_name_spelled_out_is_corrected_everywhere(rig, home):
    o = rig([{**IDEA, "title": "Neocks"}])
    o.handle("Save this idea: Neocks is a browser for students")
    o.vault.add("profile", "I am building Neocks")
    t = o.handle("It's spelled N-E-O-X, not Neocks")
    assert "NEOX" in t.reply and (home / "Documents/AIRA Ideas/NEOX.txt").exists()
    assert o.vault.by_kind("profile")[0].text == "I am building NEOX" and "NEOX" in names.known(o.vault)["names"]
    o.handle("undo that")
    assert (home / "Documents/AIRA Ideas/Neocks.txt").exists() and o.vault.by_kind("profile")[0].text == "I am building Neocks"


def test_the_diary(rig):
    o = rig([IDEA])
    assert "nothing written down for yesterday" in o.handle("What did we do yesterday?").reply
    o.handle("I have an idea for a bottle that reminds me to drink")
    o.now[0] += dt.timedelta(days=1)
    assert "a bottle that reminds me to drink" in o.handle("What did I ask you yesterday?").reply


# ---------------------------------------------------------------- the schedule

def add(o, text, at, kind="reminder", **meta):
    return o.vault.add("schedule", text, event_time=at, meta={"type": kind, **meta})


def test_a_repeating_reminder_moves_on(rig):
    o = rig()
    assert "every day at 9 pm: take your medicine" in o.handle("Remind me every day at 9 pm to take my medicine").reply
    assert items(o) == [("take my medicine", "2026-11-14T21:00", "daily")]
    said = []
    d = Daemon(o.vault, lambda *a: (True, ""), lambda t: said.append(t) or {"spoken": True}, locked=lambda: False)
    d.tick()                          # the nightly tidy-up
    assert d.tick() == []
    o.now[0] = NOW.replace(hour=21, minute=0, second=10)
    assert [e["event"] for e in d.tick()] == ["reminder"] and len(said) == 1 and d.tick() == []
    assert items(o) == [("take my medicine", "2026-11-15T21:00", "daily")]


def test_every_day_at_9_is_asked(rig):
    o = rig()
    t = o.handle("Remind me every day at 9 to take my medicine")
    assert t.kind == "ask" and "morning or in the evening" in t.reply and items(o) == []


def test_an_event_is_announced_once_before_it_starts(rig):
    o = rig()
    o.vault.add("schedule", "physics exam", event_time=NOW + dt.timedelta(hours=2), meta={"type": "event"})
    d = Daemon(o.vault, lambda *a: (True, ""), lambda t: {"spoken": True}, locked=lambda: False)
    d.tick()
    assert d.tick() == []
    o.now[0] += dt.timedelta(minutes=106)
    assert [e["event"] for e in d.tick()] == ["event_soon"] and d.tick() == []


def test_cancel_and_move(rig):
    o = rig()
    add(o, "dentist", NOW.replace(day=16, hour=15), "event", end="2026-11-16T16:00:00")
    add(o, "call the bank", NOW.replace(hour=17))
    assert "dentist is now tomorrow at 3 pm" in o.handle("Move my dentist to tomorrow").reply
    assert "dentist is now tomorrow at 6 pm" in o.handle("Make it 6 in the evening").reply
    assert o.vault.by_kind("schedule")[0].meta["end"].startswith("2026-11-15T19:00")
    assert len(o.asked) == 2
    assert "off your schedule" in o.handle("Cancel my bank reminder").reply and [i[0] for i in items(o)] == ["dentist"]


def test_the_question_names_the_entry_and_both_times(rig):
    o = rig()
    add(o, "dentist", NOW.replace(day=16, hour=15), "event")
    d = o.registry.get("schedule").describe
    assert d({"action": "move", "what": "dentist", "when": "tomorrow"})[1] == "move dentist from on Monday, 16 November at 3 pm to tomorrow at 3 pm"
    assert d({"action": "cancel", "what": "dentist"})[1] == "cancel dentist, on Monday, 16 November at 3 pm"


def test_cancel_needs_a_yes_and_never_guesses(rig):
    o = rig(yes=False)
    add(o, "call the bank", NOW.replace(hour=17))
    add(o, "stretch", NOW.replace(hour=18))
    assert "Which" in o.handle("Cancel my reminder").reply and not o.asked
    t = o.handle("Cancel my dentist appointment")
    assert t.kind == "ask" and "couldn't find" in t.reply and not o.asked
    o.handle("Cancel my bank reminder")
    assert len(o.asked) == 1 and len(items(o)) == 2


def test_a_reminder_before_something(rig):
    o = rig()
    add(o, "physics exam", NOW.replace(day=16, hour=10), "event")
    assert "on Monday, 16 November at 9 am" in o.handle("Remind me an hour before the exam").reply
    assert "tomorrow at 8 pm" in o.handle("Remind me the night before my exam").reply
    assert o.handle("Remind me an hour before the party").kind == "ask" and len(items(o)) == 3


def test_my_exam_is_the_exam_and_not_its_reminder(rig):
    o = rig()
    add(o, "physics exam", NOW.replace(day=16, hour=10), "event")
    o.handle("Remind me an hour before the exam")
    t = o.handle("Move my physics exam to tomorrow at 10 am")
    assert "physics exam is now tomorrow at 10 am; your reminder for it is still on Monday, 16 November at 9 am" in t.reply
    assert "off your schedule" in o.handle("Cancel my physics exam reminder").reply
    assert [i[1] for i in items(o)] == ["2026-11-15T10:00"]


def test_agenda_by_day_and_week(rig):
    o = rig()
    add(o, "gym", NOW.replace(hour=18), "event", repeat="weekly")
    add(o, "my exam", NOW.replace(day=16, hour=10), "event")
    assert "1 thing today: gym, at 6 pm" in o.handle("What's on my schedule today?").reply
    assert "your exam, at 10 am" in o.handle("What's on my calendar on Monday?").reply
    week = o.handle("What's on my schedule next week?").reply
    assert "your exam" in week and "gym" in week
    assert "nothing in your schedule tomorrow" in o.handle("What do I have tomorrow?").reply
    assert "gym at 18:00" in briefing(o.vault, NOW + dt.timedelta(days=7)).__str__()


@pytest.mark.parametrize("said", ["Cancel my subscription to the paper", "Move the file to Documents", "Move my notes folder to Documents",
                                  "What do I have in my downloads?", "Remind me to call mom", "Save the file", "What did you say?", "Delete my old reports"])
def test_other_requests_still_go_to_the_model(said):
    assert steps.read(said, NOW) is None


# ---------------------------------------------------------------- facts

def test_a_changed_fact_replaces_the_old_one_with_a_yes(rig):
    o = rig()
    ex = lambda f: o.broker.execute("assistant", "remember", {"fact": f})
    assert ex("My guide is Dr. Rao")[1].ok and not o.asked
    d, r = ex("My guide is Dr. Mehta")
    assert r.data["instead_of"] == "My guide is Dr. Rao" and len(o.asked) == 1
    assert [f.text for f in o.vault.by_kind("profile")] == ["My guide is Dr. Mehta"]


def test_private_values_are_never_kept(rig):
    o = rig([route("assistant", "remember"), call("remember", fact="my card is 4111 1111 1111 1111")])
    assert "never keep" in o.handle("Remember my card is 4111 1111 1111 1111").reply
    everything = "\n".join(str(r) for r in o.vault.db.execute("SELECT * FROM items"))
    assert "4111 1111" not in everything


def test_forget_everything(rig):
    o = rig()
    o.vault.add("profile", "I like tea")
    add(o, "stretch", NOW.replace(hour=18))
    assert o.broker.execute("assistant", "forget", {"topic": "everything you know about me"})[1].ok
    assert not o.vault.by_kind("profile") and not items(o)


# ---------------------------------------------------------------- a locked copy of the memory

def test_backup_shows_the_code_once_and_never_says_it(rig, home):
    o = rig()
    o.vault.add("profile", "I like tea")
    add(o, "stretch", NOW.replace(hour=18), repeat="daily")
    t = o.handle("Back up your memory to my documents")
    code = o.vault.setting("recovery_code")
    f = home / "Documents/AIRA memory 2026-11-14.aira"
    assert code in t.reply and code not in spoken_text(t.reply) and "2 items" in t.reply
    assert b"tea" not in f.read_bytes() and not list((home / "Documents").glob("*.new"))
    assert code not in "".join(str(r) for r in o.vault.db.execute("SELECT * FROM items"))
    assert code not in o.handle("Back up your memory to my documents").reply
    assert code in o.handle("What's my recovery code?").reply
    with pytest.raises(backup.BadCode):
        backup.holds(f, "AAAAA-BBBBB-CCCCC-DDDDD-EEEEE")
    o.vault.forget_everything()
    assert backup.restore(o.vault, f, code.lower().replace("-", " "))["added"] >= 2
    assert backup.restore(o.vault, f, code)["added"] == 0
    assert items(o) == [("stretch", "2026-11-14T18:00", "daily")] and o.vault.by_kind("profile")[0].text == "I like tea"


def test_backup_without_a_stick_is_a_question(rig, monkeypatch):
    from aira.tools import backup as tool
    monkeypatch.setattr(tool, "sticks", lambda: [])
    t = rig().handle("Back up my memory to my USB stick")
    assert t.kind == "ask" and "can't see a USB stick" in t.reply


# ---------------------------------------------------------------- watching

def looks(v, n=6):
    return [line for _ in range(n) for _, line in watch.look(v)]


def half(home, name="film.zip.crdownload"):
    p = home / "Downloads" / name
    p.write_bytes(b"x" * 1000)
    return p


@pytest.mark.parametrize("name", ["film.zip.crdownload", "Unconfirmed 4711.crdownload", "Xy1.zip.part"])
def test_a_download_that_finishes(rig, home, name):
    v, p = rig().vault, half(home, name)
    watch.download(v, p)
    assert looks(v) == []
    p.write_bytes(b"x" * 5000)
    assert looks(v) == []
    p.rename(p.with_name("film (1).zip"))
    assert looks(v) == ["Your download is finished: film (1).zip is in your Downloads folder."] and watch.waiting(v) == []


def test_a_download_that_vanishes_is_not_called_finished(rig, home):
    v, p = rig().vault, half(home)
    watch.download(v, p)
    (home / "Downloads/film.zip").write_bytes(b"an older one")
    p.unlink()
    (line,) = looks(v)
    assert "can't tell whether it finished" in line


def test_a_stuck_download_is_told_once(rig, home, monkeypatch):
    v, p = rig().vault, half(home)
    watch.download(v, p)
    monkeypatch.setattr(watch, "STUCK", -1)
    (line,) = looks(v)
    assert "hasn't grown" in line and len(watch.waiting(v)) == 1


def test_a_program_that_ends(rig):
    import psutil
    v = rig().vault
    p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(0.5)"])
    watch.program(v, "Tiny Render", [psutil.Process(p.pid)])
    assert looks(v, 1) == []
    p.wait()
    assert looks(v) == ["Tiny Render has closed. I can't tell whether it ended well."]


def test_a_file_is_told_when_it_stopped_growing_and_the_screen_is_open(rig, home):
    o, locked, said = rig(), [True], []
    assert "I'll tell you when results.csv appears" in o.handle("Tell me when results.csv appears").reply and not o.asked
    d = Daemon(o.vault, lambda *a: (True, ""), lambda t: said.append(t) or {"spoken": True}, locked=lambda: locked[0])
    (home / "Documents/results.csv").write_text("a,b")
    assert d.look() == [] and d.look() == []
    locked[0] = False
    d.look()
    assert [e["event"] for e in d.look()] == ["watch"] and said == ["results.csv is there now, in your Documents folder."]


def test_watching_the_whole_way(rig, home):
    o = rig()
    assert "can't see a download" in o.handle("Tell me when my download is finished").reply
    half(home)
    assert "the download film.zip is finished" in o.handle("Let me know when the download finishes").reply
    assert "film.zip" in o.handle("What are you watching?").reply
    assert "stopped watching" in o.handle("Stop watching film.zip").reply and watch.waiting(o.vault) == []
    assert "couldn't find" in o.handle("Tell me when Zorbix Studio closes").reply


@pytest.mark.parametrize("said, want", [
    ("Tell me when Blender closes", ("program_closes", "Blender")), ("tell me when it finishes", None), ("Tell me when my exam is over", None),
    ("tell me when the meeting ends", None), ("Tell me about Blender", None), ("tell me at 5 to call mom", None)])
def test_what_is_a_watch(said, want):
    r = steps.read(said, NOW)
    assert (r and (r.calls[0][2]["until"], r.calls[0][2]["name"])) == want
