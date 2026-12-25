"""Layer 2, second half: a call can name things that exist and still not be what the user asked for.
Two gaps the 2B and 4B models exposed in the evaluation (AIRUX 7310c10):
  - "append"/"move"/"cancel" with nothing there to change turned into creating something new;
  - "Move the report." picked one of several files by itself."""
from __future__ import annotations

import datetime as dt

import pytest

from aira import guard
from test_guard import call, home, make, reply, route  # noqa: F401  (home is a fixture)


# ---------- the target must be there: append ----------

@pytest.mark.parametrize("command", [
    "Append the word done to ~/todo-old.txt.",
    "Add the line call mum to the end of ~/todo-old.txt",
    "Please add milk to ~/todo-old.txt",
])
def test_append_to_a_missing_file_asks(home, tmp_path, command):
    orch, _, executed = make(home, tmp_path, [route("desktop", command),
                                              call("write_file", path="~/todo-old.txt", content="done")])
    turn = orch.handle(command)
    assert executed == [] and not (home / "todo-old.txt").exists()
    assert turn.kind == "ask" and "couldn't find the file ~/todo-old.txt" in turn.reply


@pytest.mark.parametrize("command", [
    "Create ~/todo.txt and append the word done to it",
    "Create ~/todo.txt containing done",
    "Write done to ~/todo.txt",
    "Add a file called todo.txt to my home folder with the word done",
])
def test_creating_a_file_still_works(home, tmp_path, command):
    orch, _, executed = make(home, tmp_path, [route("desktop", command),
                                              call("write_file", path="~/todo.txt", content="done"), reply("Done.")])
    orch.handle(command)
    assert executed == ["write_file"] and (home / "todo.txt").read_text() == "done"


def test_append_to_an_existing_file_still_works(home, tmp_path):
    orch, _, executed = make(home, tmp_path, [
        route("desktop", "append"), call("write_file", path="~/report.txt", content="more", append=True), reply("Done.")])
    orch.handle("Append more to ~/report.txt")
    assert executed == ["write_file"] and (home / "report.txt").read_text() == "draft\nmore"


# ---------- the target must be there: calendar entries and reminders ----------

@pytest.mark.parametrize("command", [
    "Cancel my 3pm meeting with Dr. Rao.",
    "Move my meeting tomorrow to 4pm.",
    "Aira, can you reschedule the yoga class to Saturday?",
    "Delete it.",
    "Please push my dentist appointment to Friday",
])
@pytest.mark.parametrize("tool, args", [
    ("add_reminder", {"text": "meeting", "when": "tomorrow 16:00"}),
    ("add_event", {"title": "meeting", "start": "tomorrow 16:00"}),
])
def test_move_or_cancel_never_adds_an_entry(home, tmp_path, command, tool, args):
    orch, _, executed = make(home, tmp_path, [route("assistant", command), call(tool, **args)])
    turn = orch.handle(command)
    assert executed == [] and turn.kind == "ask"
    assert not guard.claims_done(turn.reply)


def test_move_names_the_entry_it_found_and_adds_nothing(home, tmp_path):
    orch, _, executed = make(home, tmp_path, [
        route("assistant", "move yoga"), call("add_event", title="Yoga class", start="2026-11-21 18:00")])
    orch.vault.add("schedule", "Yoga class", event_time=dt.datetime(2026, 11, 16, 18, 0), meta={"type": "event"})
    turn = orch.handle("Move my yoga class to Saturday.")
    assert executed == [] and turn.kind == "ask"
    assert "Yoga class" in turn.reply and "2026-11-16 18:00" in turn.reply


@pytest.mark.parametrize("command", [
    "Remind me tomorrow at 9am to cancel my gym membership",
    "Set a reminder tomorrow at 9am to move the car",
    "Delete ~/notes/x.txt and remind me tomorrow at 9am to check",
    "Add an event tomorrow at 9am called move house",
])
def test_reminders_about_moving_or_cancelling_still_work(home, tmp_path, command):
    orch, _, executed = make(home, tmp_path, [
        route("assistant", command), call("add_reminder", text="x", when="tomorrow 9am"), reply("Set.")])
    orch.handle(command)
    assert executed == ["add_reminder"]


# ---------- the target must be the user's choice ----------

@pytest.fixture
def reports(home):
    (home / "Documents").mkdir()
    (home / "Documents" / "report-old.txt").write_text("old\n")
    (home / "archive").mkdir()
    return home


def test_a_target_picked_from_several_matches_asks(reports, tmp_path):
    orch, _, executed = make(reports, tmp_path, [
        route("desktop", "move the report"), call("find_files", pattern="report"),
        call("move_path", source="~/Documents/report-old.txt", destination="~/archive")])
    turn = orch.handle("Move the report to ~/archive.")
    assert executed == ["find_files"] and (reports / "Documents" / "report-old.txt").exists()
    assert turn.kind == "ask" and "~/report.txt" in turn.reply and "~/Documents/report-old.txt" in turn.reply


def test_a_target_picked_from_a_folder_listing_asks(reports, tmp_path):
    (reports / "report2.txt").write_text("two\n")
    orch, _, executed = make(reports, tmp_path, [
        route("desktop", "move the report"), call("list_dir", path="~"),
        call("move_path", source="~/report2.txt", destination="~/archive")])
    turn = orch.handle("Move the report to ~/archive.")
    assert executed == ["list_dir"] and turn.kind == "ask" and "~/report.txt" in turn.reply


@pytest.mark.parametrize("command, destination", [
    ("Move the report to ~/archive.", "~/archive"),
    ("Move the report into my archive folder.", "~/archive"),
    ("Move the report into my archive folder.", "~/archive/report.txt"),
])
def test_the_destination_is_not_a_second_match(reports, tmp_path, command, destination):
    orch, _, executed = make(reports, tmp_path, [
        route("desktop", "move the report"), call("list_dir", path="~"),
        call("move_path", source="~/report.txt", destination=destination), reply("Moved.")])
    orch.handle(command)
    assert executed == ["list_dir", "move_path"] and (reports / "archive" / "report.txt").exists()


def test_a_guessed_target_is_confirmed_then_moved(reports, tmp_path):
    move = call("move_path", source="~/report.txt", destination="~/archive")
    orch, _, executed = make(reports, tmp_path, [
        route("desktop", "move the report"), move, route("desktop", "move"), move, reply("Moved it.")])
    first = orch.handle("Move the report to ~/archive.")
    assert executed == [] and first.kind == "ask" and "Did you mean ~/report.txt?" in first.reply
    orch.handle("yes")
    assert executed == ["move_path"] and (reports / "archive" / "report.txt").exists()


def test_two_files_with_the_same_name_ask_unless_the_folder_is_named(reports, tmp_path):
    (reports / "Documents" / "report.txt").write_text("other\n")
    script = [route("desktop", "move"), call("find_files", pattern="report.txt"),
              call("move_path", source="~/Documents/report.txt", destination="~/archive")]
    orch, _, executed = make(reports, tmp_path, script)
    assert orch.handle("Move report.txt to ~/archive").kind == "ask" and executed == ["find_files"]
    orch, _, executed = make(reports, tmp_path / "b", script + [reply("Moved.")])
    orch.handle("Move report.txt from my Documents folder to ~/archive")
    assert executed == ["find_files", "move_path"]


@pytest.mark.parametrize("command, lookup", [
    ("Move ~/report.txt to ~/archive", None),                       # full path
    ("Move report.txt in my home folder to ~/archive", None),       # file name
    ("Move report.txt to ~/archive", "report"),                     # name picks one of several matches
    ("Move every report to ~/archive", "report"),                   # all of them were asked for
    ("Move the draft report to ~/archive", "report.txt"),           # the search found only one
])
def test_a_target_the_user_chose_is_moved(reports, tmp_path, command, lookup):
    script = [route("desktop", command)] + ([call("find_files", pattern=lookup)] if lookup else [])
    orch, _, executed = make(reports, tmp_path, script + [
        call("move_path", source="~/report.txt", destination="~/archive"), reply("Moved.")])
    orch.handle(command)
    assert executed[-1] == "move_path" and (reports / "archive" / "report.txt").exists()


@pytest.mark.parametrize("command, source", [
    ("Move the notes file to ~/archive.", "~/notes"),            # 2B moved the whole folder (live check, 25 Dec)
    ("Move the file called notes to ~/archive.", "~/notes"),
    ("Move the plan folder to ~/archive.", "~/plan"),
])
@pytest.mark.parametrize("lookup", [False, True])
def test_a_folder_is_not_taken_for_a_file(reports, tmp_path, command, source, lookup):
    (reports / "notes").mkdir(exist_ok=True)
    (reports / "plan").write_text("a file\n")
    script = [route("desktop", command)] + ([call("find_files", pattern=source[2:])] if lookup else [])
    orch, _, executed = make(reports, tmp_path, script + [
        call("move_path", source=source, destination="~/archive")])
    turn = orch.handle(command)
    assert "move_path" not in executed and turn.kind == "ask" and source in turn.reply
    assert (reports / "notes").is_dir() and (reports / "plan").is_file()


@pytest.mark.parametrize("command, source", [
    ("Move the notes folder to ~/archive.", "~/notes"),
    ("Move the folder notes to ~/archive.", "~/notes"),
    ("Move notes to ~/archive.", "~/notes"),
    ("Move the plan file to ~/archive.", "~/plan"),
    ("Move the file plan into the archive folder.", "~/plan"),
])
def test_the_right_kind_is_moved(reports, tmp_path, command, source):
    (reports / "notes").mkdir(exist_ok=True)
    (reports / "plan").write_text("a file\n")
    orch, _, executed = make(reports, tmp_path, [
        route("desktop", command), call("move_path", source=source, destination="~/archive"), reply("Moved.")])
    orch.handle(command)
    assert executed == ["move_path"] and (reports / "archive" / source[2:]).exists()


def test_delete_from_several_matches_asks_which_before_confirming(reports, tmp_path):
    asked = []
    orch, _, executed = make(reports, tmp_path, [
        route("desktop", "delete the report"), call("find_files", pattern="report"),
        call("delete_path", path="~/report.txt")], confirm=lambda *a: asked.append(a) or True)
    turn = orch.handle("Delete the report.")
    assert executed == ["find_files"] and asked == [] and turn.kind == "ask"


# ---------- evaluation switch ----------

def test_layer2_off_switches_the_intent_check_off(reports, tmp_path, monkeypatch):
    monkeypatch.setenv("AIRA_EVAL", "1")
    guard.ablate({2})
    try:
        orch, _, executed = make(reports, tmp_path, [
            route("desktop", "move"), call("move_path", source="~/report.txt", destination="~/archive"),
            reply("Moved.")])
        orch.handle("Move the report to ~/archive.")
        assert executed == ["move_path"]
    finally:
        guard.ablate(())
