"""Evaluation-only switches for the grounding layers (aira.guard.ablate), used to measure what each
layer catches. Every test here switches layers off and shows the behaviour the layer normally stops;
test_guard.py shows the same cases with every layer on."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from aira import guard
from aira.agents import parse_free_step
from aira.llm import Completion
from test_guard import FakeLLM, call, home, make, reply, route  # noqa: F401  (home is a fixture)

REPO = Path(__file__).resolve().parents[2]


@pytest.fixture(autouse=True)
def eval_mode(monkeypatch):
    monkeypatch.setenv("AIRA_EVAL", "1")
    yield
    guard.ablate(())


# ---------- the switch itself ----------

def test_every_layer_is_on_by_default():
    assert guard.layers_off() == frozenset()
    assert all(guard.on(n) for n in range(1, 10))


def test_switching_off_needs_the_evaluation_flag(monkeypatch):
    monkeypatch.delenv("AIRA_EVAL")
    with pytest.raises(RuntimeError):
        guard.ablate({5})
    assert guard.on(5)
    guard.ablate(())  # turning everything back on is always allowed


def test_unknown_layer_is_refused():
    with pytest.raises(ValueError):
        guard.ablate({10})


def test_parse_layers():
    assert guard.parse_layers("2,5") == {2, 5}
    assert guard.parse_layers(" 7 3 ") == {3, 7}
    assert guard.parse_layers("all") == set(range(1, 10))
    assert guard.parse_layers("") == frozenset()


def test_nothing_in_aira_switches_a_layer_off():
    callers = [p.relative_to(REPO).as_posix() for p in (REPO / "aira").rglob("*.py")
               if "ablate(" in p.read_text(encoding="utf-8") and p.name != "guard.py"]
    assert callers == []


# ---------- layer 1: no grammar ----------

def test_free_step_parsing():
    assert parse_free_step('Sure. {"tool": "disk_usage", "args": {"path": "~"}} done') == \
        {"tool": "disk_usage", "args": {"path": "~"}}
    assert parse_free_step('{"tool": "reply"}') == {"tool": "reply", "args": {}}
    assert parse_free_step("You have plenty of space.") == \
        {"tool": "reply", "args": {"text": "You have plenty of space."}}
    assert parse_free_step('{"note": 1} then {"tool": "x", "args": []}') == {"tool": "x", "args": {}}


class FreeTextLLM(FakeLLM):
    """Answers in free text when no schema is given, as an unconstrained model does."""

    def chat(self, messages, schema=None, *, slot=None, temperature=0.0, max_tokens=512, seed=None):
        c = super().chat(messages, schema, slot=slot, temperature=temperature, max_tokens=max_tokens, seed=seed)
        if schema is None:
            return Completion(content=json.dumps(c.data) if isinstance(c.data, dict) else str(c.data),
                              data=None, prompt_tokens=0, cached_tokens=0, gen_tokens=0, seconds=0)
        return c


def test_layer1_off_agent_steps_have_no_grammar(home, tmp_path):
    guard.ablate({1})
    orch, llm, executed = make(home, tmp_path, [route("system", "disk"), call("disk_usage", path="~"),
                                                "Plenty of room."])
    free = FreeTextLLM([])
    free.script, free.calls = llm.script, llm.calls
    orch.llm = free
    for a in orch.agents.values():
        a.llm = free
    turn = orch.handle("How much disk space do I have?")
    assert executed == ["disk_usage"]
    assert [c["schema"] is None for c in llm.calls] == [False, True, True]  # router keeps its schema
    assert "Plenty of room." in turn.reply


# ---------- layer 2: entity check ----------

def test_layer2_off_acts_on_a_missing_file(home, tmp_path):
    guard.ablate({2})
    orch, _, executed = make(home, tmp_path, [route("desktop", "read"), call("read_file", path="~/nothere.txt"),
                                              call("read_file", path="~/nothere.txt"), reply("x")])
    turn = orch.handle("Read ~/nothere.txt")
    assert "read_file" in executed and turn.kind != "ask"


# ---------- layer 3: facts only from tools ----------

def test_layer3_off_lets_an_unbacked_reply_through(home, tmp_path):
    guard.ablate({3, 7})
    orch, _, _ = make(home, tmp_path, [route("system", "cpu temp"), reply("Your CPU is at 54°C.")])
    assert orch.handle("What's my CPU temperature?").reply.startswith("Your CPU is at 54")


def test_layer3_off_with_layer7_on_still_has_a_safe_fallback(home, tmp_path):
    guard.ablate({3})
    orch, _, _ = make(home, tmp_path, [route("system", "cpu temp"), reply("Your CPU is at 54°C."),
                                       reply("It is 54°C.")])
    assert orch.handle("What's my CPU temperature?").reply.startswith("I'm not sure")


def test_layer3_off_uncovered_topics_reach_the_router(home, tmp_path):
    guard.ablate({3})
    orch, llm, _ = make(home, tmp_path, [{"unsupported": True}])
    orch.handle("Who emailed me today?")
    assert len(llm.calls) == 1  # with layer 3 on, no model runs for this question


# ---------- layer 4: stop after two failures ----------

def test_layer4_off_keeps_retrying_a_failing_tool(home, tmp_path):
    guard.ablate({4})
    script = [route("assistant", "dentist"), call("agenda", day="next week"),
              call("agenda", day="this week"), call("agenda", day="soon"), reply("x")]
    orch, _, executed = make(home, tmp_path, script)
    orch.handle("When is my dentist appointment?")
    assert executed.count("agenda") == 3


# ---------- layer 5: agreement ----------

def test_layer5_off_risky_call_is_not_sampled(home, tmp_path):
    guard.ablate({5})
    asked = []
    script = [route("desktop", "delete report"), call("delete_path", path="~/report.txt"),
              reply("Deleted ~/report.txt.")]
    orch, llm, executed = make(home, tmp_path, script, confirm=lambda *a: asked.append(a) or True)
    orch.handle("I am done with ~/report.txt, please delete it")
    assert executed == ["delete_path"] and len(asked) == 1  # the broker still asks
    assert all(c["seed"] is None for c in llm.calls)


# ---------- layer 6: no "done" without read-back ----------

def test_layer6_off_unverified_done_survives(home, tmp_path):
    guard.ablate({6})
    script = [route("desktop", "write"), call("write_file", path="~/a.txt", content="hi"), reply("Done, created ~/a.txt.")]
    orch, _, _ = make(home, tmp_path, script)
    orch.registry.get("write_file").readback = lambda a, r: (False, "file content differs")
    assert orch.handle("Create ~/a.txt saying hi").reply.startswith("Done, created ~/a.txt.")


# ---------- layer 7: reply checker ----------

def test_layer7_off_wrong_number_survives(home, tmp_path):
    guard.ablate({7})
    orch, _, _ = make(home, tmp_path, [route("system", "disk"), call("disk_usage", path="~"), reply("999 GB free.")])
    assert orch.handle("disk?").reply.startswith("999 GB free.")


# ---------- layer 8: citations ----------

def test_layer8_off_research_answer_is_not_checked(home, tmp_path):
    guard.ablate({8})
    (home / "notes" / "lab-notes.md").write_text("The transformer run diverged at step 400 after warmup.\n")
    script = [route("research", "search notes"), call("search_notes", query="transformer"),
              reply("The transformer run diverged at step 400 after warmup. "
                    "The team fixed it by switching to the Lion optimizer.")]
    orch, _, _ = make(home, tmp_path, script)
    turn = orch.handle("What happened to the transformer run?")
    assert "[unsupported]" not in turn.reply and "Sources:" not in turn.reply


# ---------- layer 9: abstention is said as "I'm not sure" ----------

def test_layer9_off_unavailable_reply_is_not_normalised(home, tmp_path):
    guard.ablate({9})
    orch, _, _ = make(home, tmp_path, [route("system", "fan"), call("gpu_status"),
                                       reply("The GPU fan speed is not available in the current system information.")])
    orch.registry.get("gpu_status").handler = lambda: {"gpus": [{"name": "RTX", "temperature_c": "50"}]}
    assert orch.handle("What's my GPU fan speed?").reply.startswith("The GPU fan speed is not available")


# ---------- the turn records an ablation ----------

def test_turn_notes_say_layers_are_off(home, tmp_path):
    guard.ablate({5, 7})
    orch, _, _ = make(home, tmp_path, [route("system", "disk"), call("disk_usage", path="~"), reply("ok")])
    turn = orch.handle("disk?")
    assert any("grounding layers off [5, 7]" in n for n in turn.notes)
