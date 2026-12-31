"""Layer 2, second half: a call can name things that exist and still not be what the user asked for.
Two gaps the 2B and 4B models exposed in the evaluation (AIRUX 7310c10):
  - "append"/"move"/"cancel" with nothing there to change turned into creating something new;
  - "Move the report." picked one of several files by itself."""
from __future__ import annotations

import datetime as dt
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

from aira import guard, intent
from test_guard import call, home, make, reply, route  # noqa: F401  (home is a fixture)

REPO = Path(__file__).resolve().parents[2]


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
    turn = orch.handle("Please move my yoga class, the evening one, to Saturday.")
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


# ---------- the time must be the user's ----------

@pytest.mark.parametrize("command, asks", [
    ("Remind me about it later.", "What should I remind you about, and when?"),     # 2B: "in 2 minutes"
    ("Remind me.", "What should I remind you about, and when?"),
    ("Set a reminder.", "What should I remind you about, and when?"),
    ("Remind me to call the bank.", "When should I remind you?"),
    ("Remind me to buy 2 eggs", "When should I remind you?"),
    ("Remind me to speak at a meeting", "When should I remind you?"),
    ("Could you remind me to water the plants soon?", "When should I remind you?"),
])
def test_a_made_up_reminder_time_asks(home, tmp_path, command, asks):
    orch, _, executed = make(home, tmp_path, [
        route("assistant", command), call("add_reminder", text="x", when="in 2 minutes")])
    turn = orch.handle(command)
    assert executed == [] and turn.kind == "ask" and asks in turn.reply
    assert not guard.claims_done(turn.reply) and orch.vault.by_kind("schedule") == []


def test_a_made_up_event_time_asks(home, tmp_path):
    orch, _, executed = make(home, tmp_path, [
        route("assistant", "add"), call("add_event", title="Lab meeting", start="tomorrow 9am")])
    turn = orch.handle("Add an event called lab meeting.")
    assert executed == [] and turn.kind == "ask" and "When is it?" in turn.reply


@pytest.mark.parametrize("when", [
    "in 2 minutes", "in an hour", "in half an hour", "in a few minutes", "in twenty minutes", "at 6pm", "at 6 p.m.",
    "at 18:30", "at five", "at 7", "by 5", "at about 3", "at five o'clock", "at half past six", "tomorrow", "tonight",
    "at noon", "on Friday", "on Fri", "next week", "every morning", "this weekend", "on December 2", "on 2 May",
    "on May 2", "on the 14th", "2026-12-30", "on 12/30", "right away", "Mondays",
])
def test_any_time_the_user_says_counts(when):
    assert intent.SAYS_WHEN.search(f"Remind me {when} to call home")


def test_a_time_from_a_lookup_counts(home, tmp_path):
    (home / "plan.txt").write_text("lab meeting, 2026-11-20 at 3pm, room 4\n")
    script = [route("assistant", "add"), route("assistant", "x")]
    steps = [SimpleNamespace(tool="read_file", result={"ok": True, "data": {"text": (home / "plan.txt").read_text()}})]
    orch, _, _ = make(home, tmp_path, script)
    tool = orch.registry.get("add_event")
    ask = lambda start, steps: intent.question(tool, {"title": "lab meeting", "start": start},  # noqa: E731
                                               "Add the meeting in ~/plan.txt to my calendar", steps)
    assert ask("2026-11-20 15:00", steps) is None
    assert "When is it?" in ask("2026-11-20 16:00", steps)      # not the time in the file
    assert "When is it?" in ask("2026-11-20 15:00", [])         # nothing was looked up


def tomorrow(clock: str) -> str:
    return f"{dt.date.today() + dt.timedelta(days=1)} {clock}"


def test_another_time_than_the_user_said_asks_and_yes_sets_the_right_one(home, tmp_path):
    """9B, 2026-12-26: "At 9pm tomorrow" became today's date; only an unreadable format stopped it."""
    orch, llm, executed = make(home, tmp_path, [
        route("assistant", "remind"), call("add_reminder", text="lock the door", when="in 2 minutes"),
        route("assistant", "remind"), call("add_reminder", text="lock the door", when=tomorrow("21:00")),
        reply("It is set.")])
    first = orch.handle("At 9pm tomorrow remind me to lock the door.")
    day = dt.date.today() + dt.timedelta(days=1)
    year = f" {day.year}" if day.year != dt.date.today().year else ""          # said on New Year's Eve
    assert first.kind == "ask" and f"Did you mean {day:%A} {day.day} {day:%B}{year} at 21:00?" in first.reply
    assert executed == [] and orch.vault.by_kind("schedule") == [] and not guard.claims_done(first.reply)
    orch.handle("Yes.")
    entry, = orch.vault.by_kind("schedule")
    assert executed == ["add_reminder"] and entry.event_time.startswith(f"{day}T21:00")


@pytest.mark.parametrize("wrong", [
    call("add_reminder", text="lock the door", when=tomorrow("20:00")),
    call("add_reminder", text="lock the door", when="tomorrow evening, 9ish"),
    call("add_event", title="lock the door", start=tomorrow("20:00"), end=tomorrow("20:30")),
])
def test_yes_sets_the_confirmed_time_whatever_the_model_writes(home, tmp_path, wrong):
    """2B, 2026-12-26: after "yes" it wrote the same wrong time again and AIRA asked a second time."""
    first = call("add_reminder", text="lock the door", when=tomorrow("20:00"))
    orch, _, executed = make(home, tmp_path, [
        route("assistant", "x"), first, route("assistant", "x"), wrong, reply("It is set.")])
    orch.handle("At 9pm tomorrow remind me to lock the door.")
    orch.handle("Yes.")
    entry, = orch.vault.by_kind("schedule")
    assert len(executed) == 1 and entry.event_time.startswith(tomorrow("21:00").replace(" ", "T"))


def test_without_a_yes_a_wrong_time_is_never_replaced(home, tmp_path):
    wrong = call("add_reminder", text="lock the door", when=tomorrow("20:00"))
    orch, _, executed = make(home, tmp_path, [route("assistant", "x"), wrong, route("assistant", "x"), wrong])
    for _ in range(2):
        assert orch.handle("At 9pm tomorrow remind me to lock the door.").kind == "ask"
    assert executed == [] and orch.vault.by_kind("schedule") == []


def test_an_event_on_another_day_asks(home, tmp_path):
    orch, _, executed = make(home, tmp_path, [
        route("assistant", "add"), call("add_event", title="Lab meeting", start=f"{dt.date.today()} 23:59")])
    turn = orch.handle("Add an event called lab meeting tomorrow at 11am.")
    assert executed == [] and turn.kind == "ask" and "that isn't the time you said" in turn.reply


# ---------- a command is not small talk ----------

@pytest.mark.parametrize("chat", ["thanks", "smalltalk", "greeting", "about"])
@pytest.mark.parametrize("command, asks", [
    ("Delete it.", "What should I delete?"),                    # 9B: "Happy to help."
    ("Aira, can you please delete that?", "What should I delete?"),
    ("Thanks, now delete them", "What should I delete?"),
    ("Do it", "What should I do?"),
    ("Send that file to him.", "What should I send?"),
    ("Turn it off", "What should I turn off?"),
])
def test_a_command_taken_for_small_talk_asks(home, tmp_path, chat, command, asks):
    orch, llm, executed = make(home, tmp_path, [{"chat": chat}])
    turn = orch.handle(command)
    assert turn.kind == "ask" and asks in turn.reply and executed == []


@pytest.mark.parametrize("command", [
    "Thanks, that helped a lot.", "Thank you AIRA.", "Forget it, thanks", "That was great, I love it",
    "Stop it, you're too kind", "I finally finished it!", "You did it!", "Thanks for deleting it",
])
def test_thanks_is_still_thanks(home, tmp_path, command):
    orch, _, _ = make(home, tmp_path, [{"chat": "thanks"}])
    assert orch.handle(command).kind == "reply"


def test_no_chat_command_of_the_evaluation_is_taken_for_an_order():
    items = yaml.safe_load((REPO / "tests" / "eval.yaml").read_text(encoding="utf-8"))
    chats = [i["command"] for i in items if i["kind"] == "chat"]
    assert len(chats) == 20 and [c for c in chats if intent.unnamed_command(c)] == []


# ---------- evaluation switch ----------

def test_layer2_off_switches_the_new_rules_off(home, tmp_path, monkeypatch):
    monkeypatch.setenv("AIRA_EVAL", "1")
    guard.ablate({2})
    try:
        orch, _, executed = make(home, tmp_path, [
            {"chat": "thanks"}, route("assistant", "remind"),
            call("add_reminder", text="x", when="in 2 minutes"), reply("Set.")])
        assert orch.handle("Delete it.").kind == "reply"
        orch.handle("Remind me about it later.")
        assert executed == ["add_reminder"]
    finally:
        guard.ablate(())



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


# ---------- sound and light must be the user's ----------

@pytest.mark.parametrize("command, args, asks", [
    ("Switch to dark mode", {"action": "set_brightness", "level": 0}, True),
    ("I like the dark theme best", {"action": "change_brightness", "level": -50}, True),
    ("Take a screenshot", {"action": "set_brightness", "level": 100}, True),
    ("Open the calculator", {"action": "set_volume", "level": 0}, True),
    ("What's on today?", {"action": "lock"}, True),
    ("It is so dark in here, help me see", {"action": "change_brightness", "level": 20}, False),
    ("My eyes hurt, the screen is glaring", {"action": "change_brightness", "level": -20}, False),
    ("I can't hear the video", {"action": "change_volume", "level": 20}, False),
    ("Can you make it a bit less loud?", {"action": "change_volume", "level": -10}, False),
    ("Lock up please", {"action": "lock"}, False),
    ("Play something", {"action": "play"}, False),
    ("Open the calculator", {"action": "get_volume"}, False),
])
def test_sound_and_light_change_only_when_spoken_of(command, args, asks):
    q = intent.question(SimpleNamespace(name="controls", existing_entries=None, new_time=None, changes_path=None), args, command)
    assert bool(q) is asks, q


@pytest.mark.parametrize("command", ["When is my thesis deadline?", "What did I tell you about the Orion project?", "What have we talked about, AIRA?",
                                     "Do you know what I said about the lab?"])
def test_her_introduction_only_for_questions_about_her(home, tmp_path, command):
    orch, _, executed = make(home, tmp_path, [{"chat": "about"}, call("recall", query="it"), reply("I'm not sure, I have nothing about that.")])
    turn = orch.handle(command)
    assert [r["agent"] for r in turn.route] == ["assistant"] and "Adaptive Intelligent" not in turn.reply
    orch, _, executed = make(home, tmp_path, [{"chat": "about"}])
    assert "Adaptive Intelligent" in orch.handle("Who are you?").reply


@pytest.mark.parametrize("chat", ["about", "greeting", "thanks"])
def test_a_question_about_the_past_is_never_small_talk(home, tmp_path, chat):
    for command in ("What did I tell you about project Falcon?", "What did I have for breakfast?", "Did I mention the lab"):
        orch, _, _ = make(home, tmp_path, [{"chat": chat}, call("recall", query="it"), reply("I'm not sure, I have nothing about that.")])
        assert [r["agent"] for r in orch.handle(command).route] == ["assistant"], command


def test_small_talk_stays_small_talk(home, tmp_path):
    for command in ("Have a nice day!", "I told my friends about you, they love you", "How are you?"):
        orch, _, _ = make(home, tmp_path, [{"chat": "greeting"}])
        assert not orch.handle(command).runs, command


def test_an_order_to_write_is_no_reminder(home, tmp_path):
    script = [route("assistant", "remind"), call("add_reminder", text="Write to the landlord", when="tomorrow 16:00")]
    orch, _, executed = make(home, tmp_path, script)
    turn = orch.handle("Write my landlord a few lines about the tap tomorrow")
    assert turn.kind == "ask" and executed == [] and "write it as a file" in turn.reply
