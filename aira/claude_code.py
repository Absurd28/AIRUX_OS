"""Claude Code, started by AIRA for one task in one project, after a yes. It is not part of AIRUX: the user installs it and signs in.

It runs without a window and with the user's own sign-in. Before every action it runs aira/claude_hook.py, which asks here; claude_rules.py
says free, ask or never, and what must be asked goes through the broker to the user like any other request. No answer means no.
What it writes is shown and never read by AIRA's own model, so nothing in it can give her orders. What changed is read from git.
"""
from __future__ import annotations

import json
import os
import re
import secrets
import shutil
import socketserver
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from . import projects
from .claude_rules import TOOLS, Rules, Verdict
from .jobs import Job

MINUTES, TURNS = 30.0, 60
HOOK = Path(__file__).with_name("claude_hook.py")
INSTALL = "https://claude.ai/install.sh"
GONE = "The run was stopped. Do nothing more."

ABOUT = """Task, in the user's own words:
{words}

About this run:
- The project is {name}, the folder you are in. Work only there. If it has a CLAUDE.md, read it first and follow it.
- Keep the change small and in the style of the project.
{tests}
- Do not commit, push or publish. The user does that.
- Write no line about Claude or any AI helper into code, comments, commits or documents.
- Some actions are asked of the user first. If one is refused, do not look for another way to do the same: go on without it, or stop and say so.
- Write commands plainly, one at a time, without $( ), backticks or eval; others are refused.
- If the task is unclear, change nothing and end with one short question.
- End with at most three plain sentences: what you changed and why."""


def program() -> Path | None:
    """The desktop session's PATH does not always hold ~/.local/bin."""
    found = shutil.which("claude")
    return Path(found) if found else next((p for p in (Path.home() / ".local/bin/claude", Path.home() / ".npm-global/bin/claude", Path("/usr/local/bin/claude")) if p.is_file()), None)


def prompt(words: str, folder: Path, tests: "projects.Tests | None") -> str:
    return ABOUT.format(words=words.strip(), name=folder.name, tests=f"- When you are done, run its tests with exactly: {tests.shown}" if tests else "- I found no tests in it.")


@dataclass
class Run:
    folder: Path
    words: str
    session: str
    rules: Rules
    before: projects.Before
    since: float = field(default_factory=time.monotonic)
    state: str = "working"                       # "done", "stopped", "failed"
    doing: str = "reading the project"
    said: str = ""                               # Claude's last words; only shown
    question: str = ""
    why: str = ""
    changed: list[str] = field(default_factory=list)
    tests: dict | None = None
    refused: list[str] = field(default_factory=list)
    ended: float = 0.0

    @property
    def minutes(self) -> int:
        return round(((self.ended or time.monotonic()) - self.since) / 60)


class Claude:
    def __init__(self, ask: Callable[[Path, str], bool], tell: Callable[[Run], None] = lambda r: None, show: Callable[[str], None] = lambda t: None, model: str = "", exe: Path | None = None):
        """ask(project, what) -> the user's yes. tell(run): it has ended. show(line): one line of progress."""
        self.ask, self.tell, self.show, self.model, self.exe = ask, tell, show, model, exe
        self.stopped: Callable[[], None] = lambda: None          # a question still open is of no use any more
        self.run: Run | None = None
        self._job: Job | None = None
        self._key = ""
        self._server: socketserver.ThreadingTCPServer | None = None
        self._lock = threading.RLock()

    @property
    def working(self) -> bool:
        return self.run is not None and self.run.state == "working"

    # ------------------------------------------------------------ one run
    def start(self, folder: Path, words: str, go_on: bool = False) -> Run:
        exe = self.exe or program()
        if exe is None:
            raise RuntimeError("Claude Code isn't installed")
        with self._lock:
            if self.working:
                raise RuntimeError(f"Claude is still working on {self.run.folder.name}")
            t = projects.tests(folder)
            session = self.run.session if go_on and self.run else str(uuid.uuid4())
            rules = Rules(folder, t, projects.scripts(folder))
            run = self.run = Run(folder, words, session, rules, projects.snapshot(folder))
            self._key = secrets.token_urlsafe(24)
            port = self._listen()
            hook = {"type": "command", "command": sys.executable, "args": ["-I", "-S", str(HOOK)], "timeout": 1000, "onFailure": "block"}
            settings = {"hooks": {"PreToolUse": [{"matcher": "*", "hooks": [hook]}]}, "attribution": {"commit": "", "pr": ""},
                        "permissions": {"deny": [f"Read({x})" for x in ("**/.env", "**/.env.*", "**/*.pem", "**/*.key", "**/.npmrc", "**/.dev.vars", "**/credentials*", "**/id_rsa*")]}}
            cmd = [str(exe), "-p", "--output-format", "stream-json", "--verbose", "--permission-mode", "manual", "--permission-prompts", "none", "--max-turns", str(TURNS),
                   "--tools", TOOLS, "--settings", json.dumps(settings), "--setting-sources", "user", "--strict-mcp-config", *(["--resume", session] if go_on else ["--session-id", session]),
                   *(["--model", self.model] if self.model else [])]
            env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("CLAUDE", "ANTHROPIC", "AIRA"))}        # the user's sign-in, never a key from somewhere
            env |= {"AIRA_RUN": f"{port}:{self._key}", "CLAUDE_CODE_DISABLE_AUTO_MEMORY": "1"}
            errors = tempfile.TemporaryFile()
            try:
                self._job = Job(cmd, folder, env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=errors)
                proc = self._job.proc
            except OSError as exc:
                run.state, run.why, run.ended = "failed", "Claude Code didn't start", time.monotonic()
                self._close()
                errors.close()
                raise RuntimeError(f"{run.why} ({exc.strerror or exc})") from None
        text = words.strip() + "\n\nThe same rules as before." if go_on else prompt(words, folder, t)
        try:
            proc.stdin.write(text.encode("utf-8"))
            proc.stdin.close()
        except OSError:
            pass                                 # it ended at once: _read says why
        timer = threading.Timer(MINUTES * 60, lambda: self.stop(f"it took more than {MINUTES:.0f} minutes"))
        timer.daemon = True
        timer.start()
        threading.Thread(target=self._read, args=(run, proc, errors, timer), daemon=True).start()
        return run

    def _read(self, run: Run, proc: subprocess.Popen, errors, timer: threading.Timer) -> None:
        result = None
        for raw in proc.stdout:
            try:
                e = json.loads(raw)
            except ValueError:
                continue
            if e.get("type") == "result":
                result = e
            elif e.get("type") == "assistant":
                for c in e.get("message", {}).get("content") or []:
                    if isinstance(c, dict) and c.get("type") == "tool_use":
                        run.doing = doing(c.get("name", ""), c.get("input") or {})
                        self.show(f"Claude on {run.folder.name}: {run.doing} ({run.minutes} min)")
        proc.wait()
        timer.cancel()
        with self._lock:
            self._close()
            if run.state == "working":
                if result and not result.get("is_error") and result.get("subtype") == "success":
                    run.state, run.said = "done", str(result.get("result") or "").strip()
                    run.question = last_question(run.said)
                else:
                    errors.seek(0)
                    text = str((result or {}).get("result") or "") or errors.read().decode("utf-8", "replace")
                    run.state, run.why = "failed", why_failed((result or {}).get("subtype", ""), text)
                    run.said = str((result or {}).get("result") or "").strip()
        errors.close()
        self._look(run)
        run.ended = time.monotonic()
        self.show("")
        self.tell(run)

    @staticmethod
    def _look(run: Run) -> None:
        """What really changed, and whether the tests pass: both looked up here."""
        try:
            run.changed = projects.since(run.folder, run.before)
        except projects.GitError as exc:
            run.why = run.why or f"git did not tell me what changed ({exc})"
        t = run.rules.tests or projects.tests(run.folder)
        if run.state == "done" and run.changed and t and (t.kind != "npm" or projects.scripts(run.folder) == run.rules.scripts):
            try:
                run.tests = projects.run_tests(run.folder, t)
            except OSError as exc:
                run.tests = {"passed": False, "finished": False, "missing": str(exc), "last_lines": [], "command": t.shown}

    def stop(self, why: str = "") -> bool:
        with self._lock:
            if not self.working:
                return False
            self.run.state, self.run.why = "stopped", why
            self._close()
        self.stopped()
        return True

    def _close(self) -> None:
        self._key = ""                           # every question of this run that is still coming gets a no
        if self._job:
            self._job.end()
            self._job = None
        if self._server:
            threading.Thread(target=self._server.shutdown, daemon=True).start()
            self._server.server_close()
            self._server = None

    # ------------------------------------------------------------ its questions
    def _listen(self) -> int:
        me = self

        class Asked(socketserver.StreamRequestHandler):
            def handle(self):
                try:
                    q = json.loads(self.rfile.readline(4_000_000))
                    allow, why = me.decide(str(q.get("key", "")), q.get("event") or {})
                except Exception as exc:
                    allow, why = False, f"AIRA could not check it ({type(exc).__name__}), so it was refused."
                try:
                    self.wfile.write(json.dumps({"allow": allow, "why": why}).encode("utf-8") + b"\n")
                except OSError:
                    pass
        self._server = socketserver.ThreadingTCPServer(("127.0.0.1", 0), Asked)
        self._server.daemon_threads = True
        self._server.block_on_close = False
        threading.Thread(target=self._server.serve_forever, kwargs={"poll_interval": 0.2}, daemon=True).start()
        return self._server.server_address[1]

    def decide(self, key: str, event: dict) -> tuple[bool, str]:
        run = self.run
        if run is None or not self._key or not secrets.compare_digest(key.encode(), self._key.encode()):
            return False, GONE
        v: Verdict = run.rules.decide(str(event.get("tool_name", "")), event.get("tool_input"))
        if v.kind == "free":
            return True, ""
        if v.kind == "ask":
            run.doing = "waiting for your answer"
            yes = self.ask(run.folder, v.what)
            if yes and run.state == "working":
                return True, "The user said yes."
            run.rules.refused.add(v.what)
            run.refused.append(v.what)
            return False, "The user did not allow this. Don't look for another way to do it: go on without it, or stop and say so."
        run.refused.append(v.why)
        return False, f"Refused: {v.why}."


def doing(tool: str, a: dict) -> str:
    name = Path(str(a.get("file_path") or a.get("notebook_path") or a.get("path") or "")).name
    return {"Read": f"reading {name}", "Edit": f"changing {name}", "Write": f"writing {name}", "Glob": "looking for files", "Grep": "searching the code", "Bash": "running a command",
            "WebFetch": "reading a web page", "WebSearch": "searching the internet"}.get(tool, "working")


def last_question(said: str) -> str:
    """The question it ended with, without what stands before it."""
    last = said.strip().splitlines()[-1].strip() if said.strip() else ""
    return re.split(r"(?<=[.!:])\s+", last)[-1].strip("*_ ") if last.rstrip("*_ ").endswith("?") else ""


def why_failed(kind: str, text: str) -> str:
    if kind == "error_max_turns":
        return f"it needed more than {TURNS} steps"
    if re.search(r"\b(?:log ?in|/login|authenticat|oauth|credentials)\b", text, re.I):
        return "Claude Code isn't signed in. Open Claude Code once and sign in there"
    if re.search(r"\b(?:usage|rate|session|weekly) limit|limit reached|out of (?:extra )?usage\b", text, re.I):
        return "your Claude plan's limit is used up for now"
    if re.search(r"\b(?:ENOTFOUND|ECONNREFUSED|network|connection|internet|getaddrinfo)\b", text, re.I):
        return "it couldn't reach Claude. Is the internet working?"
    return "it ended with an error"


def _and(names: list[str]) -> str:
    return names[0] if len(names) == 1 else f"{', '.join(names[:-1])} and {names[-1]}"


def files(names: list[str]) -> str:
    short = [Path(n).name for n in names]
    return f"{len(short)} file{'s' * (len(short) != 1)}: {_and(short) if len(short) < 5 else f'{chr(44).join(short[:3])} and {len(short) - 3} more'.replace(',', ', ')}"


def tests_line(t: dict | None) -> str:
    if not t:
        return ""
    if t.get("missing"):
        return f"I couldn't run the tests: {t['missing']} isn't installed for this project."
    if not t["finished"]:
        return "I ran the tests, but they didn't finish in time."
    return "I ran the tests and they pass." if t["passed"] else "I ran the tests, and they fail."


def report(r: Run) -> str:
    """What she says when it is over: only what was looked up."""
    p = r.folder.name
    if not r.ended and r.state == "done":
        return f"Claude is done with {p}. I'm checking what it changed and running the tests now."
    did = f"It changed {files(r.changed)}." if r.changed else "Nothing was changed."
    if r.state == "working":
        return f"Claude is still working on {p}, for {r.minutes or 'less than one'} minute{'s' * (r.minutes > 1)}. Right now it's {r.doing}."
    if r.state == "stopped":
        return f"I stopped Claude on {p}{f', because {r.why}' if r.why else ''}. {did}"
    if r.state == "failed":
        return f"Claude couldn't finish on {p}: {r.why}. {did}"
    if r.question and not r.changed:
        return f"Claude has a question about {p}: {r.question[:300]} To answer, say: tell Claude, and then your answer."
    test = tests_line(r.tests) or ("I found no tests to run." if r.changed else "")
    no = f" {len(r.refused)} thing{'s were' if len(r.refused) > 1 else ' was'} refused on the way." if r.refused else ""
    ask = f" It also asks: {r.question[:300]}" if r.question else ""
    return f"Claude is finished with {p}. {did} {test}{no}{ask}".replace("  ", " ").strip()
