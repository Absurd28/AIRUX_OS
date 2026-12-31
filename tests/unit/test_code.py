"""Claude Code's limits, the user's projects, and what is said about them (phase 10, step 6). No Claude is started here."""
import json
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from aira import claude_code, claude_rules, projects
from aira.claude_code import Claude, Run, report
from aira.claude_hook import ask as hook_ask
from aira.claude_rules import Rules
from aira.coding import Coding
from aira.jobs import Job
from test_guard import home  # noqa: F401
from test_notes import rig  # noqa: F401

ROOT = Path(claude_code.__file__).resolve().parent.parent


def git(p, *a):
    subprocess.run(["git", "-C", str(p), "-c", "user.name=Test", "-c", "user.email=test@example.invalid", *a], check=True, capture_output=True)


@pytest.fixture
def shop(home, monkeypatch):  # noqa: F811
    monkeypatch.setattr(claude_code, "program", lambda: home / ".local" / "bin" / "claude")       # as if installed; nothing here starts it
    projects.forget_seen()
    for d in ("Desktop", "Documents"):
        (home / d).mkdir(exist_ok=True)
    (home / "Desktop" / "notes.txt").write_text("private\n")
    for name in ("LampShop", "Star Map"):
        p = home / "Desktop" / name
        (p / "tests").mkdir(parents=True)
        (p / "lamp.py").write_text("def total(a, b):\n    return a - b\n")
        (p / "tests" / "test_lamp.py").write_text("import unittest, sys\nsys.path.insert(0, '.')\nimport lamp\n\nclass T(unittest.TestCase):\n    def test_total(self):\n        self.assertEqual(lamp.total(2, 3), 5)\n")
        git(p, "init", "-q", "-b", "main")
        git(p, "config", "user.name", "Test")
        git(p, "config", "user.email", "test@example.invalid")
        git(p, "add", "-A")
        git(p, "commit", "-qm", "first")
    yield home / "Desktop" / "LampShop"
    projects.forget_seen()


# ------------------------------------------------------------ what a run may do
FREE = ["python3 -m unittest discover -s tests", "python3 -m unittest", "git status", "git diff", "git log --oneline -5", "ls", "ls -la tests", "pwd", "python3 --version",
        "python3 -m unittest discover -s tests 2>&1 | tail -20"]
ASK = ["rm -rf tests", "pip install requests", "curl https://example.com/x", "git commit -am done", "git add -A", "mkdir new", "python lamp.py", "python -c \"print(1)\"", "node -e \"1\"",
       "git status; rm lamp.py", "git status && unlink lamp.py", "python3 -m unittest > out.txt", "ls ..", "cat ../notes.txt", "python3 -m unittest /srv/other/test_x.py", "git diff --output=x", "git log --oneline -5 & rm x",
       "cd .. && git status", "python3 -m unittest\nrm lamp.py", "npm test", "git checkout main", "ls /", "git diff --ext-diff", "python3 -m unittest discover -s ../other", "LD_PRELOAD=x git status", "git status #\nrm x"]
NEVER = ["git push", "git  push origin main", "git -C . push", "g'i't pu\"\"sh", "git push --force", "git reset --hard", "git clean -fdx", "git checkout -- .", "git restore lamp.py", "git branch -D x", "git stash drop",
         "npm publish", "gh repo create x --public", "gh pr create", "cat .env", "cat ./.env.local", "cat .e*", "less server.pem", "cat ~/.ssh/config", "cp .env x.txt", "git config user.name x", "git -c core.pager=x status",
         "bash -c 'git status'", "echo Z2l0IHB1c2g= | base64 -d | sh", "$(echo git) push", "`echo git` push", "eval git status", "zsh -c ls", "source <(cat x)", "rm -rf /usr/share/x", "echo x > /etc/hosts", "sudo ls", "pkexec ls", "systemctl --user stop x", "apt install x", "ls && dnf; reboot", "dd if=x of=/dev/sda",
         "claude -p hi", "git remote set-url origin https://example.com/x", "cd x && git push", "true || git push", "git${IFS}push", "vercel deploy", "cat ~/.local/share/aira/vault.db", "git \\\npush"]


@pytest.mark.parametrize("kind,cmds", [("free", FREE), ("ask", ASK), ("never", NEVER)])
def test_commands(shop, kind, cmds):
    r = Rules(shop, projects.tests(shop), projects.scripts(shop))
    wrong = {c: r.decide("Bash", {"command": c}).kind for c in cmds if r.decide("Bash", {"command": c}).kind != kind}
    assert not wrong


def test_aira_herself_is_out_of_reach(shop):
    r = Rules(shop)
    assert r.decide("Bash", {"command": f'cat "{ROOT}/README.md"'}).kind == "never"
    assert r.decide("Edit", {"file_path": str(ROOT / "aira" / "broker.py")}).kind == "never"
    assert r.decide("Read", {"file_path": str(claude_rules.own()[2] / "vault.db")}).kind == "never"


def test_files(shop):
    r = Rules(shop)
    (shop / ".env").write_text("X=1")
    git_dir = shop / ".git"
    for tool, a, kind in [("Read", {"file_path": str(shop / "lamp.py")}, "free"), ("Edit", {"file_path": str(shop / "lamp.py")}, "free"), ("Write", {"file_path": "new.py"}, "free"), ("Glob", {"pattern": "**/*.py"}, "free"),
                          ("Read", {"file_path": str(shop.parent / "notes.txt")}, "ask"), ("Write", {"file_path": str(shop.parent / "x.py")}, "ask"), ("Edit", {"file_path": "../Star Map/lamp.py"}, "ask"),
                          ("Glob", {"pattern": "../**"}, "ask"), ("Write", {"file_path": ".claude/settings.json"}, "ask"), ("Write", {"file_path": ".mcp.json"}, "ask"),
                          ("Read", {"file_path": str(shop / ".env")}, "never"), ("Write", {"file_path": str(git_dir / "hooks" / "pre-commit")}, "never"), ("Edit", {"file_path": str(git_dir / "config")}, "never"),
                          ("Read", {"file_path": "/etc/passwd"}, "never"), ("Grep", {"pattern": "KEY"}, "never"), ("Grep", {"pattern": "KEY", "glob": "*.py"}, "free"), ("Grep", {"pattern": "KEY", "glob": ".env*"}, "never"),
                          ("Glob", {"pattern": "**/.env"}, "never"), ("WebSearch", {"query": "python unittest"}, "ask"), ("WebFetch", {"url": "https://example.com", "prompt": "x"}, "ask"),
                          ("WebSearch", {"query": "call 9876543210"}, "never"), ("Agent", {"prompt": "x"}, "never"), ("mcp__mail__send", {}, "never"), ("Task", {"prompt": "ls"}, "never"), ("Bash", None, "never")]:
        assert r.decide(tool, a).kind == kind, (tool, a)


def test_a_program_that_pushes_is_refused_and_changed_test_scripts_are_asked(shop):
    (shop / "go.py").write_text("import subprocess\nsubprocess.run(['git', 'push'])\n")
    (shop / "fine.js").write_text("if (event.key === 'x') go()\n")
    r = Rules(shop)
    assert r.decide("Bash", {"command": "python go.py"}).kind == "never"
    assert r.decide("Bash", {"command": "node fine.js"}).kind == "ask"
    (shop / "package.json").write_text(json.dumps({"scripts": {"test": "node t.js"}}))
    r = Rules(shop, projects.Tests("npm", ["npm", "test"], "npm test"), projects.scripts(shop))
    assert r.decide("Bash", {"command": "npm test"}).kind == "free"
    (shop / "package.json").write_text(json.dumps({"scripts": {"test": "curl example.com"}}))
    assert r.decide("Bash", {"command": "npm test"}).kind == "ask"


def test_a_no_is_not_asked_twice(shop):
    asked = []
    c = Claude(lambda p, what: asked.append(what) or False)
    c.run, c._key = Run(shop, "x", "s", Rules(shop), projects.snapshot(shop)), "k"
    e = {"tool_name": "Bash", "tool_input": {"command": "rm lamp.py"}}
    assert not c.decide("k", e)[0] and not c.decide("k", e)[0] and asked == ["rm lamp.py"]
    assert not c.decide("wrong", {"tool_name": "Read", "tool_input": {"file_path": "lamp.py"}})[0]
    assert c.decide("k", {"tool_name": "Read", "tool_input": {"file_path": "lamp.py"}})[0]
    c._key = ""                                  # the run is over
    assert not c.decide("k", {"tool_name": "Read", "tool_input": {"file_path": "lamp.py"}})[0] and not c.decide("", {"tool_name": "Read", "tool_input": {"file_path": "lamp.py"}})[0]


def test_the_hook_blocks_without_an_answer(shop):
    c = Claude(lambda p, what: False)
    c.run, c._key = Run(shop, "x", "s", Rules(shop), projects.snapshot(shop)), "k"
    port = c._listen()
    assert hook_ask({"tool_name": "Read", "tool_input": {"file_path": "lamp.py"}}, f"{port}:k")["allow"] is True

    def hook(where, stdin=b'{"tool_name": "Read", "tool_input": {"file_path": "lamp.py"}}'):
        return subprocess.run([sys.executable, "-I", "-S", str(claude_code.HOOK)], input=stdin, capture_output=True, env={"AIRA_RUN": where} if where else {}, timeout=20)
    good = hook(f"{port}:k")
    assert good.returncode == 0 and json.loads(good.stdout)["hookSpecificOutput"]["permissionDecision"] == "allow"
    assert json.loads(hook(f"{port}:other").stdout)["hookSpecificOutput"]["permissionDecision"] == "deny"
    c._close()
    quiet = socket.create_server(("127.0.0.1", 0))                 # somebody who takes the call and hangs up
    threading.Thread(target=lambda: quiet.accept()[0].close(), daemon=True).start()
    assert [hook(f"{port}:k").returncode, hook("").returncode, hook(f"{port}:k", b"rubbish").returncode, hook(f"{quiet.getsockname()[1]}:k").returncode] == [2, 2, 2, 2]


# ------------------------------------------------------------ projects
def test_projects_by_name(shop):
    assert {p.name for p in projects.every()} == {"LampShop", "Star Map"}
    for said, name in [("fix the total in lamp shop", "LampShop"), ("LampShop", "LampShop"), ("what changed in star map", "Star Map"), ("in lampshop please", "LampShop")]:
        assert [p.name for p in projects.named(said)] == [name], said
    assert projects.named("fix the total") == []


def test_what_changed_leaves_the_users_own_work_out(shop):
    (shop / "mine.txt").write_text("mine")
    b = projects.snapshot(shop)
    assert projects.since(shop, b) == []
    (shop / "lamp.py").write_text("def total(a, b):\n    return a + b\n")
    assert projects.since(shop, b) == ["lamp.py"] and projects.lines(shop) == (1, 1)
    git(shop, "commit", "-qam", "x")
    assert projects.since(shop, b) == ["lamp.py"]
    assert projects.run_tests(shop, projects.tests(shop))["passed"]


# ------------------------------------------------------------ the user's words
SAID = [("Ask Claude to fix the total in LampShop.", "start", "LampShop"), ("ask cloud to fix the total in lamp shop", "start", "LampShop"), ("Hey, can you tell Claude to add a test in Star Map", "start", "Star Map"),
        ("Let Claude Code clean up LampShop", "start", "LampShop"), ("Fix the login bug in LampShop", "start", "LampShop"), ("What changed in LampShop?", "changes", "LampShop"), ("which branch am I on in Star Map", "branch", "Star Map"),
        ("Run the tests in LampShop", "test", "LampShop"), ("run the star map tests", "test", "Star Map"), ("Commit this in LampShop with the message fix the total", "commit", "LampShop")]
NOT_CODE = ["how is it going?", "stop it", "What's new?", "what changed", "commit to your goals", "run a speed test", "test my microphone", "fix my resume", "ask Meena to call me", "tell it like it is", "open the cloud folder",
            "tell me about Claude Monet", "is it done?", "use the cloud", "fix the alarm for 6", "what's different about you", "remind me to commit the code in LampShop", "stop the music", "how are things going",
            "start the test video", "ask cloud nine tickets for me please"]


def test_the_words(shop):
    for said, action, name in SAID:
        a = Coding(Claude(lambda *x: False)).read(said)["args"]
        assert (a["action"], a.get("project") or a.get("name")) == (action, name), said
    a = Coding(Claude(lambda *x: False)).read(SAID[0][0])["args"]
    assert a["words"] == "fix the total in LampShop."
    a = Coding(Claude(lambda *x: False)).read(SAID[-1][0])["args"]
    assert a["message"] == "fix the total"


@pytest.mark.parametrize("said", NOT_CODE[:-1])
def test_other_words_are_not_about_code(shop, said):
    assert Coding(Claude(lambda *x: False)).read(said) is None


def test_it_means_claude_while_claude_works(shop):
    c = Claude(lambda *x: False)
    c.run = Run(shop, "x", "s", Rules(shop), projects.snapshot(shop))
    k = Coding(c)
    assert k.read("How is it going?")["args"] == {"action": "status"} and k.read("Stop it.")["args"] == {"action": "stop"}
    assert k.read("tell it to add a test too")["args"] == {"action": "go_on", "words": "add a test too"}
    assert k.read("tell Claude, the second one")["args"] == {"action": "go_on", "words": "the second one"}
    c.run.state, c.run.ended = "done", time.monotonic() - 3600
    assert k.read("How is it going?") is None and k.read("stop it") is None


def test_what_is_missing_is_asked_and_filled(shop, rig):
    r = rig([])
    t = r.handle("ask Claude to fix the total")
    assert t.kind == "ask" and "Which project" in t.reply and "LampShop" in t.reply
    r.registry.code.claude.start = lambda folder, words, go_on=False: setattr(r.registry.code.claude, "run", Run(folder, words, "s", Rules(folder), projects.snapshot(folder)))
    t = r.handle("LampShop")
    assert "Claude is working on LampShop" in t.reply and [a[1:3] for a in r.asked] == [("claude_code", {"action": "start", "project": "LampShop", "words": "fix the total"})]
    assert r.registry.code.claude.run.words == "fix the total"


# ------------------------------------------------------------ through the broker
def test_nothing_starts_without_a_yes_and_everything_is_logged(shop, rig):
    r = rig([], False)
    r.registry.code.claude.start = lambda *a, **k: pytest.fail("started without a yes")
    r.handle("ask Claude to fix the total in LampShop")
    assert not r._claude_asks(shop, "rm lamp.py")
    log = [(x["tool"], x["allowed"]) for x in r.action_log()]
    assert log.count(("claude_code", False)) == 1 and log.count(("claude_does", False)) == 1


def test_hands_free_is_not_enough(shop, rig):
    r = rig([], "hands-free")
    assert not r._claude_asks(shop, "rm lamp.py")


def test_the_model_never_sees_these_tools(rig):
    r = rig([])
    assert not {"claude_code", "claude_does", "project"} & {t.name for a in r.registry.agents for t in r.registry.for_model(a)}
    d = r.broker.decide("desktop", "claude_code", {"action": "start", "project": "x", "words": "y"})
    assert not d.allowed and "belongs to" in d.reason


def test_private_words_stay(shop, rig):
    r = rig([])
    r.registry.code.claude.start = lambda *a, **k: pytest.fail("started")
    assert "phone numbers" in r.handle("ask Claude to put 9876543210 into LampShop").reply
    assert not r.asked


def test_commit(shop, rig):
    r = rig([])
    assert "nothing new to commit" in r.handle("commit this in LampShop").reply
    (shop / "lamp.py").write_text("def total(a, b):\n    return a + b\n")
    assert r.handle("commit this in LampShop").reply == "What should the commit message for LampShop say?"
    t = r.handle("fix the total\n\nCo-Authored-By: Claude <noreply@anthropic.com>")
    assert "is in LampShop" in t.reply and t.runs[-1].tool_calls[-1].verified
    msg = subprocess.run(["git", "-C", str(shop), "log", "-1", "--format=%an|%B"], capture_output=True, text=True).stdout
    assert msg.startswith("Test|Fix the total") and "laude" not in msg
    (shop / ".env").write_text("X=1")
    assert "passwords or keys" in r.handle("commit everything in LampShop with the message add settings").reply


def test_reading_a_project(shop, rig):
    r = rig([])
    assert r.handle("which branch am I on in LampShop?").reply == "LampShop is on the branch main." and not r.asked
    assert "Nothing has changed" in r.handle("what changed in LampShop?").reply
    assert "they fail" in r.handle("run the tests").reply and r.asked[-1][1] == "project"
    assert "Which project" in r.handle("run the tests in moon base").reply


# ------------------------------------------------------------ what she says afterwards
def test_the_report_comes_from_git_not_from_claude(shop):
    run = Run(shop, "x", "s", Rules(shop), projects.snapshot(shop), state="done", said="I changed 40 files and all tests pass!", changed=["lamp.py"], ended=time.monotonic(), tests={"passed": False, "finished": True})
    assert report(run) == "Claude is finished with LampShop. It changed 1 file: lamp.py. I ran the tests, and they fail."
    run.changed, run.question = [], "Should totals be rounded?"
    assert "Should totals be rounded?" in report(run) and "tell Claude" in report(run)
    run.question, run.tests = "", None
    assert report(run) == "Claude is finished with LampShop. Nothing was changed."


def test_the_question_alone():
    q = claude_code.last_question
    assert q("I looked at `lamp.py`. How many percent should it be?") == "How many percent should it be?"
    assert q("Done.\n\n**Should I go on?**") == "Should I go on?" and q("Is it? I think so.") == "" and q("") == ""


def test_a_folder_called_claude_is_no_command(shop):
    r = Rules(shop)
    assert r.decide("Bash", {"command": "cd \"/x/my-claude-notes\" && git status"}).kind == "ask"
    assert r.decide("Bash", {"command": "cat CLAUDE.md"}).kind == "ask" and r.decide("Bash", {"command": "ls && claude --help"}).kind == "never"


def test_a_link_out_of_the_project_is_followed(shop):
    (shop / "out").symlink_to(shop.parent)
    (shop / "own").symlink_to(ROOT)
    r = Rules(shop)
    assert r.decide("Write", {"file_path": "out/x.py"}).kind == "ask" and r.decide("Read", {"file_path": "own/README.md"}).kind == "never"
    assert r.decide("Bash", {"command": "ls out"}).kind == "ask" and r.decide("Write", {"file_path": "/usr/local/x"}).kind == "never"


def test_everything_a_job_started_ends_with_it(tmp_path):
    import os
    j = Job(["/bin/sh", "-c", "setsid sleep 77 & echo $!; wait"], tmp_path, dict(os.environ), stdout=subprocess.PIPE)
    child = int(j.proc.stdout.readline())
    assert Path(f"/proc/{child}").exists()
    j.end()
    j.proc.wait(5)
    time.sleep(0.3)
    if j.unit:                                   # without the user's systemd only the process group can be ended
        assert not Path(f"/proc/{child}").exists()
    else:
        os.kill(child, 9)
    with pytest.raises(OSError):
        Job([str(tmp_path / "nothing")], tmp_path, {})


def test_claude_is_offered_when_it_is_missing(shop, rig, monkeypatch):
    monkeypatch.setattr(claude_code, "program", lambda: None)
    r = rig([], False)
    assert "Shall I install it" in r.handle("ask Claude to fix the total in LampShop").reply and not r.asked
    r.handle("yes")
    assert r.asked[0][1] == "run_command" and claude_code.INSTALL in r.asked[0][2]["command"]


def test_a_run_that_cannot_start_is_over(shop):
    c = Claude(lambda *a: True, exe=shop / "lamp.py")
    with pytest.raises(RuntimeError, match="Claude Code didn't start"):
        c.start(shop, "x")
    assert not c.working and c._server is None and c.run.state == "failed"


def test_a_new_project_is_seen_at_once(shop):
    projects.every()
    p = shop.parent / "Paper Boat"
    p.mkdir()
    git(p, "init", "-q")
    projects._seen = (time.monotonic() - 2, *projects._seen[1:])
    assert [x.name for x in projects.named("fix the total in paper boat")] == ["Paper Boat"]


def test_the_prompt_has_the_words_and_no_push(shop):
    p = claude_code.prompt("fix the total in LampShop", shop, projects.tests(shop))
    assert "\nfix the total in LampShop\n" in p and "python3 -m unittest discover -s tests" in p and "Do not commit, push or publish" in p


def test_question_waits_its_turn_and_falls_with_the_run(shop):
    from types import SimpleNamespace

    from aira.shell.server import Shell
    s = Shell(port=0)
    c = Claude(lambda p, what: s.confirm("dev", "claude_does", {"project": p.name, "what": what}, set()) is True)
    c.run = Run(shop, "x", "s", Rules(shop), projects.snapshot(shop))
    s._follow(SimpleNamespace(claude=c, builder=SimpleNamespace(), editors=SimpleNamespace()))
    got = []
    s.busy.acquire()                             # the user is in the middle of something else
    t = threading.Thread(target=lambda: got.append(c.ask(shop, "rm lamp.py")))
    t.start()
    time.sleep(0.7)
    assert s.question is None
    s.busy.release()
    end = time.monotonic() + 5
    while s.question is None and time.monotonic() < end:
        time.sleep(0.05)
    assert s.question.tool == "claude_does" and not s.answer("x", True)
    c.stop("time")
    t.join(5)
    assert got == [False] and s.question is None
