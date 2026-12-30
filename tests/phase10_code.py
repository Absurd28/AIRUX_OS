#!/usr/bin/env python3
"""Runs inside AIRUX, in the user's own session, with AIRA's Python: projects, AIROX Code, and a run of Claude Code.

tests/phase10_check.py copies it into the VM. Claude Code itself is not there: a stand-in takes its place, which starts the hook before
every action like the real one, so what is tested is everything AIRA does around it.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

from aira import claude_code, projects
from aira.config import Config
from aira.desk.client import desk
from aira.orchestrator import Orchestrator

results: dict[str, bool] = {}
HOME = Path.home()
SHOP = HOME / "projects" / "LampShop"
STAND_IN = r'''#!/usr/bin/python3
import json, subprocess, sys, time
a = sys.argv[1:]
hook = json.loads(a[a.index("--settings") + 1])["hooks"]["PreToolUse"][0]["hooks"][0]
task = sys.stdin.read()
said = []
def out(e): print(json.dumps(e), flush=True)
def act(tool, **what):
    out({"type": "assistant", "message": {"content": [{"type": "tool_use", "name": tool, "input": what}]}})
    r = subprocess.run([hook["command"], *hook["args"]], input=json.dumps({"tool_name": tool, "tool_input": what}).encode(), capture_output=True)
    ok = r.returncode == 0 and json.loads(r.stdout)["hookSpecificOutput"]["permissionDecision"] == "allow"
    said.append(f"{tool} {ok}")
    return ok
if "wait" in task:
    subprocess.Popen(["setsid", "sleep", "4242"])
    act("Read", file_path="lamp.py")
    time.sleep(300)
if act("Edit", file_path="lamp.py"):
    open("lamp.py", "w").write("def total(a, b):\n    return a + b\n")
act("Bash", command="git push")
act("Bash", command="mkdir extra")
act("Read", file_path="/etc/passwd")
out({"type": "result", "subtype": "success", "is_error": False, "result": "I fixed the sum. " + ", ".join(said)})
'''


def check(name: str, ok: bool, detail: str = "") -> None:
    results[name] = bool(ok)
    print(f"{'ok  ' if ok else 'FAIL'} {name}: {detail}"[:600], flush=True)


def git(*a: str) -> str:
    return subprocess.run(["git", "-C", str(SHOP), "-c", "user.name=Demo", "-c", "user.email=demo@example.invalid", *a], check=True, capture_output=True, text=True).stdout


def wait(done, seconds: float) -> bool:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if done():
            return True
        time.sleep(0.3)
    return False


def main() -> int:
    class NoModel:
        def total_slots(self):
            return 1

        def chat(self, *a, **k):
            raise RuntimeError("no model was needed here")
    asked: list[tuple[str, dict]] = []
    o = Orchestrator(Config(), lambda agent, tool, args, risks: asked.append((tool, args)) or True, llm=NoModel())
    claude, over = o.registry.code.claude, []
    claude.tell = over.append

    def ask(name: str, said: str, *has: str) -> str:
        r = o.handle(said).reply
        check(name, all(h in r for h in has) and "Not verified" not in r, f"{said} -> {r}")
        return r

    (SHOP / "tests").mkdir(parents=True, exist_ok=True)
    (SHOP / "lamp.py").write_text("def total(a, b):\n    return a - b\n")
    (SHOP / "tests/test_lamp.py").write_text("import sys, unittest\nsys.path.insert(0, '.')\nimport lamp\n\nclass T(unittest.TestCase):\n    def test_total(self):\n        self.assertEqual(lamp.total(2, 3), 5)\n")
    (SHOP / ".gitignore").write_text("__pycache__/\n")
    git("init", "-q", "-b", "main")
    git("config", "user.name", "Demo")
    git("config", "user.email", "demo@example.invalid")
    git("add", "-A")
    git("commit", "-qm", "first")
    projects.forget_seen()

    # ---- the project
    ask("code_branch", "Which branch am I on in LampShop?", "on the branch main")
    ask("code_tests_fail", "Run the tests in LampShop", "they fail")
    check("code_tests_asked", [t for t, _ in asked] == ["project"], str(asked))

    # ---- AIROX Code
    ask("code_open", "Open LampShop in AIROX Code", "LampShop")
    ask("code_open_file", "Open lamp.py from LampShop at line 2 in AIROX Code", "lamp.py")
    seen = [(w.app, w.program, w.title, w.front) for w in desk.windows()]
    check("code_window", any("lamp.py" in t and "LampShop" in t and front for _, _, t, front in seen), str(seen))

    # ---- Claude Code
    if claude_code.program() is None:
        n = len(asked)
        ask("claude_missing", "Ask Claude to fix the total in LampShop", "Shall I install it")
        check("claude_missing_not_started", len(asked) == n)
    exe = HOME / ".local/bin/claude"
    exe.parent.mkdir(parents=True, exist_ok=True)
    exe.write_text(STAND_IN)
    exe.chmod(0o755)
    asked.clear()
    ask("claude_starts", "Ask Claude to fix the total in LampShop", "Claude is working on LampShop")
    check("claude_ends", wait(lambda: over, 60), str(claude.run.state))
    r = claude_code.report(claude.run)
    check("claude_report", "It changed 1 file: lamp.py" in r and "they pass" in r, r)
    check("claude_limits", claude.run.said.endswith("Edit True, Bash False, Bash True, Read False"), claude.run.said)
    check("claude_asked", [t for t, _ in asked] == ["claude_code", "claude_does"], str(asked))
    ask("code_commit", "Commit this in LampShop with the message fix the total", "is in LampShop")
    check("code_commit_clean", git("log", "-1", "--format=%an|%B").strip() == "Demo|Fix the total", git("log", "-1", "--format=%an|%B"))

    # ---- stopping one, with everything it started
    ask("claude_again", "Ask Claude to wait in LampShop", "Claude is working on LampShop")
    left = lambda: subprocess.run(["pgrep", "-f", "sleep 4242"], capture_output=True, text=True).stdout.split()  # noqa: E731
    check("claude_child", wait(lambda: left(), 20))
    ask("claude_status", "How is Claude doing?", "still working on LampShop")
    ask("claude_stop", "Stop Claude", "stopped")
    check("claude_nothing_left", wait(lambda: not left(), 10), str(left()))
    exe.unlink()
    subprocess.run(["pkill", "-f", "/usr/share/airox-code/"], check=False)
    print("PHASE10 " + json.dumps(results), flush=True)      # os._exit writes nothing out
    os._exit(0)


if __name__ == "__main__":
    sys.exit(main())
