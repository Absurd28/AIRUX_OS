"""Coding together: Claude Code for a task, the coding apps, and what git, the tests and the builds of the user's projects say.

AIRA's model does not see these tools. Only the user's own words, read by code (aira.coding), start them: nothing a page or a file says can send Claude to work.
"""
from __future__ import annotations

import re

import psutil

from .. import claude_code, editors, projects
from ..claude_rules import has_secrets, why_never
from ..private_words import why_not_send
from ..desk.client import DeskError
from ..talk import Talk
from .base import Registry, Risk, S, Tool, ToolError
from .places import is_secret

AGENT = "dev"
OURS = re.compile(r"^\W*(?:co-authored-by|generated with|🤖).*$|^.*\bclaude\b.*(?:anthropic|noreply).*$", re.I | re.M)


def _one(name: str) -> tuple[list, "projects.Path | None"]:
    hits = projects.named(name) if name else []
    if len(hits) == 1:
        return [], hits[0]
    some = [p.name for p in (hits or projects.every())[:4]]
    if not some:
        return [("blocked", "I found no project with git in your folders", False)], None
    return [("question", f"Which project do you mean? I can see {claude_code._and(some)}{' and more' if len(hits or projects.every()) > 4 else ''}.", False)], None


def _checked(fn, *a):
    try:
        return fn(*a)
    except projects.GitError as exc:
        raise ToolError(f"git says: {exc}") from None


INSTALL = f"curl -fsSL {claude_code.INSTALL} | bash"


def register(reg: Registry, svc, talk: Talk) -> None:
    """svc: aira.coding.Coding, with claude, editors and builder."""
    def private(words: str) -> str:
        return why_not_send(words, words, talk.online.known() if talk.online is not None else [])

    def _offer(question: str, *call) -> list:
        talk.offers(call)
        return [("question", question, False)]

    # ---- Claude Code
    def claude_entities(a: dict) -> list:
        c, act = svc.claude, a["action"]
        if act in ("status", "stop"):
            return [] if c.run else [("blocked", "Claude isn't working on anything", False)]
        if claude_code.program() is None and c.exe is None:
            return _offer("Claude Code isn't installed. It is made by Anthropic and needs your own account there. Shall I install it with their installer?", "dev", "run_command", {"command": INSTALL})
        if c.working:
            return [("blocked", f"Claude is still working on {c.run.folder.name}. Wait until it's finished, or say: stop Claude", False)]
        if svc.builder and svc.builder.working:
            return [("blocked", f"I'm still busy with {svc.builder.name}. Wait until it's finished, or say: stop the build", False)]
        if act == "go_on" and not c.run:
            return [("question", "Claude hasn't worked on anything since I started. Which project is this about?", False)]
        bad, p = ([], c.run.folder) if act == "go_on" else _one(a.get("project", ""))
        if bad:
            return bad
        if no := why_never(p):
            return [("blocked", f"I don't let Claude work there: {no}", False)]
        if not a.get("words", "").strip():
            return [("question", f"What should Claude do in {p.name}?", False)]
        if what := private(a["words"]):
            return [("blocked", f"that holds {what}, and I don't send those to Claude", False)]
        return []

    def _folder(a: dict):
        return svc.claude.run.folder if a["action"] == "go_on" else _one(a["project"])[1]

    def claude(action: str, project: str = "", words: str = "") -> dict:
        c = svc.claude
        if action == "status":
            return {"line": claude_code.report(c.run)}
        if action == "stop":
            c.stop()
            return {"stopped": c.run.folder.name}
        p = _folder({"action": action, "project": project})
        try:
            c.start(p, words, go_on=action == "go_on")
        except (RuntimeError, OSError, projects.GitError) as exc:
            raise ToolError(str(exc)) from None
        return {"started": p.name}

    def claude_describe(a: dict) -> tuple[str, str]:
        p = _folder(a)
        n = len(_checked(projects.unsaved, p))
        left = f"{p.name} has {n} file{'s' * (n != 1)} that {'are' if n != 1 else 'is'} not saved in git yet. " if n else ""
        what = a["words"].strip() if a["action"] == "go_on" else claude_code.prompt(a["words"], p, projects.tests(p))
        may = "It may change files in this folder and run its tests. Everything else I ask you first. Your words and the code it reads go to Anthropic."
        return f"{'tell' if a['action'] == 'go_on' else 'send'} Claude Code {'more' if a['action'] == 'go_on' else 'to work'} in {p}\n{left}{may}\n\n{what}", \
            f"let Claude work on {p.name}{f', where {n} file' + ('s are' if n != 1 else ' is') + ' not saved in git yet' if n else ''}: {a['words'].strip().rstrip('.')}"

    def claude_readback(a: dict, res) -> tuple[bool, str]:
        c = svc.claude
        if a["action"] == "stop":
            return not c.working, f"Claude has stopped working on {res['stopped']}"
        return c.run is not None and c.run.folder.name == res["started"], f"Claude is working on {res['started']}, and I'll tell you when it's finished"

    reg.add(Tool("claude_code", AGENT, "give Claude Code a task in one of the user's projects", {"action": S("what", enum=["start", "go_on", "status", "stop"]), "project": S("which"), "words": S("the user's words")},
                 ["action"], claude, lambda a: {"status": {Risk.READ}, "stop": {Risk.WRITE}}.get(a.get("action"), {Risk.SEND_OFF, Risk.EXEC}), entities=claude_entities, readback=claude_readback,
                 changes_state=lambda a: a["action"] != "status", describe=claude_describe, say=lambda d, q: d.get("line"), code_only=True))
    # what Claude wants to do in a run: only the broker ever sees this one
    reg.add(Tool("claude_does", AGENT, "one action of a run", {"project": S("which"), "what": S("exactly what")}, ["project", "what"], lambda project, what: {"allowed": True},
                 frozenset({Risk.EXEC}), describe=lambda a: (f"let Claude do this in {a['project']}:\n\n{a['what']}", f"let Claude {_aloud(a['what'])} in {a['project']}"), changes_state=True, code_only=True))

    # ---- the projects, without Claude
    def project_entities(a: dict) -> list:
        b, act = svc.builder, a["action"]
        if act in ("build_status", "build_stop"):
            return [] if b.name else [("blocked", "I haven't built anything since I started", False)]
        bad, p = _one(a.get("name", ""))
        if bad:
            apps = [x.name for x in projects.every() if projects.android_root(x)]
            return [("question", f"Which app do you mean? I can see {claude_code._and(apps[:4])}.", False)] if act in ("build", "test_app") and apps else bad
        if act in ("build", "test_app"):
            if projects.android_root(p) is None:
                return [("blocked", f"{p.name} isn't an Android project, and those are the only ones I can build", False)]
            if no := why_never(p):
                return [("blocked", f"I don't build there: {no}", False)]
            if b.working or svc.claude.working:
                return [("blocked", f"{f'the build of {b.name} is still running' if b.working else f'Claude is still working on {svc.claude.run.folder.name}'}, and I do one at a time", False)]
            return []
        if a["action"] == "test" and projects.tests(p) is None:
            return [("blocked", f"I found no tests in {p.name}", False)]
        if a["action"] == "commit":
            files = _checked(projects.unsaved, p)
            if not files:
                return [("blocked", f"{p.name} has nothing new to commit", False)]
            if secret := [f for f in files if why_never(p / f) == "that file holds passwords or keys"]:
                return [("blocked", f"{secret[0]} holds passwords or keys and would go into the commit. Put it in .gitignore first", False)]
            if not a.get("message", "").strip():
                return [("question", f"What should the commit message for {p.name} say?", False)]
        return []

    def project(action: str, name: str, message: str = "") -> dict:
        if action == "build_status":
            return {"line": svc.builder.status()}
        if action == "build_stop":
            svc.builder.stop()
            return {"stopped": svc.builder.name}
        p = _one(name)[1]
        if action in ("build", "test_app"):
            try:
                svc.builder.start(p, "test" if action == "test_app" else "build")
            except (RuntimeError, OSError) as exc:
                raise ToolError(str(exc)) from None
            return {"started": p.name}
        if action == "branch":
            return {"project": p.name, "branch": _checked(projects.branch, p) or "no branch"}
        if action == "changes":
            files, (more, less) = _checked(projects.unsaved, p), _checked(projects.lines, p)
            return {"project": p.name, "files": files, "lines_added": more, "lines_taken_out": less}
        if action == "test":
            return {"project": p.name, **projects.run_tests(p, projects.tests(p))}
        was = projects.head(p)
        _checked(lambda: projects.git(p, "add", "-A", change=True))
        _checked(lambda: projects.git(p, "commit", "-m", _message(message), change=True, timeout=120))
        return {"project": p.name, "before": was, "commit": projects.head(p)}

    def _message(m: str) -> str:
        m = OURS.sub("", m).strip()
        return m[:1].upper() + m[1:]

    def project_describe(a: dict) -> tuple[str, str]:
        p = _one(a["name"])[1]
        if a["action"] == "test":
            t = projects.tests(p)
            return f"run the tests of {p.name}\n{t.shown}   in {p}", f"run the tests of {p.name}"
        if a["action"] in ("build", "test_app"):
            what = "build" if a["action"] == "build" else "run the app tests of"
            low = psutil.virtual_memory().available >> 30 < 4
            return f"{what} {p.name}\n./gradlew {projects.TASKS['test' if a['action'] == 'test_app' else 'build']}   in {projects.android_root(p)}\n\nThis runs the project's own build code, and Gradle may download missing parts from the internet. " \
                   f"It can take some minutes; I stop it after {projects.MINUTES:.0f}." + ("\nThere is little free memory now, so it may be slow." if low else ""), f"{what} {p.name}" + (", though memory is short right now" if low else "")
        files = _checked(projects.unsaved, p)
        return f"commit {claude_code.files(files)}\nin {p}, branch {projects.branch(p)}\n\nMessage: {_message(a['message'])}\n\n" + "\n".join(files[:40]), \
            f"commit {len(files)} file{'s' * (len(files) != 1)} in {p.name} with the message: {_message(a['message'])}"

    def project_readback(a: dict, res) -> tuple[bool, str]:
        b = svc.builder
        if a["action"] == "build_stop":
            return not b.working, f"I stopped {res['stopped']}"
        if a["action"] in ("build", "test_app"):
            return b.name == res["started"] and b.state != "stopped", f"I'm {'building' if a['action'] == 'build' else 'testing'} {res['started']}, and I'll tell you when it's finished"
        p = _one(a["name"])[1]
        ok = res["commit"] != res["before"] and projects.head(p) == res["commit"]
        return ok, f"the commit {res['commit'][:7]} is in {p.name}, only on this machine" if ok else "git shows no new commit"

    def project_say(d: dict, q: str) -> str | None:
        if "line" in d:
            return d["line"]
        if "branch" in d:
            return f"{d['project']} is on the branch {d['branch']}."
        if "files" in d:
            if not d["files"]:
                return f"Everything in {d['project']} is saved in git. Nothing has changed since the last commit."
            return f"In {d['project']}, {claude_code.files(d['files'])}. {d['lines_added']} lines are new and {d['lines_taken_out']} are gone since the last commit."
        return claude_code.tests_line(d) if "passed" in d else None

    reg.add(Tool("project", AGENT, "what changed in one of the user's projects, its branch, its tests, a commit", {"action": S("what", enum=["changes", "branch", "test", "commit", "build", "test_app", "build_status", "build_stop"]), "name": S("which"), "message": S("the commit message")},
                 ["action", "name"], project, lambda a: {Risk.READ} if a.get("action") in ("changes", "branch", "build_status") else {Risk.WRITE} if a.get("action") == "build_stop" else {Risk.EXEC}, entities=project_entities, readback=project_readback,
                 changes_state=lambda a: a["action"] in ("commit", "build", "test_app", "build_stop"), describe=project_describe, say=project_say, untrusted=lambda d: "last_lines" in d, code_only=True))

    # ---- VS Code, Antigravity, Android Studio
    def _file(p, said: str) -> list[str]:
        """The one that is meant: by its place in the project, or by its name if there is only one of them."""
        every = projects.all_files(p)
        return [n for n in every if n == said] or [n for n in every if projects.Path(n).name.lower() == said.lower()]

    def editor_entities(a: dict) -> list:
        act = a["action"]
        if act == "changed":
            return [] if svc.editors.last else [("blocked", "I haven't given an AI chat anything to do since I started", False)]
        app = editors.APPS[a["app"]]
        if editors.start_of(app.key) is None:
            if app.key == "vscode" and act != "ask":
                return _offer("VS Code isn't installed. Shall I open it in AIROX Code instead?", "dev", "editor", a | {"app": "airox"})
            return [("blocked", f"{app.name} isn't installed, or I can't find it", False)]
        if act == "ask" and not app.chat:
            return [("blocked", f"the AI chat in {app.name} takes no prompt from outside. For that code you can say: ask Claude to", False)]
        bad, p = _one(a.get("project", ""))
        if bad:
            if a.get("file"):
                some = [x.name for x, _ in projects.find_file(a["file"], projects.every())]
                return [("question", f"{a['file']} is in {claude_code._and(sorted(set(some))[:4])}. Which project do you mean?", False)] if some else [("blocked", f"I can't find {a['file']} in your projects", False)]
            return bad
        if f := a.get("file"):
            hits = _checked(_file, p, f)
            if not hits:
                return [("blocked", f"there is no {f} in {p.name}", False)]
            if len(hits) > 1:
                return [("question", f"{p.name} has more than one {f}: {claude_code._and(hits[:4])}. Which one?", False)]
            a["file"] = hits[0]
        if act == "compare":
            if app.key == "studio":
                return [("blocked", "I can't compare files in Android Studio", False)]
            changed = _checked(projects.unsaved, p)
            old = [n for n in changed if _in_commit(p, n)]
            if not a.get("file"):
                if not old:
                    return [("blocked", f"no file of {p.name} has changed since the last commit" if not changed else f"{claude_code.files(changed)} in {p.name} is new, so there is nothing to compare it with", False)]
                if len(old) > 1:
                    return [("question", f"{claude_code.files(old)} have changed in {p.name}. Which one do you want to see?", False)]
                a["file"] = old[0]
            if is_secret(p / a["file"]):
                return [("blocked", "that file holds passwords or keys", False)]
            if a["file"] not in old:
                return [("blocked", f"{projects.Path(a['file']).name} is {'new, so there is nothing to compare it with' if a['file'] in changed else 'the same as in the last commit'}", False)]
        if act == "ask":
            if no := why_never(p):
                return [("blocked", f"I don't send an AI there: {no}", False)]
            if not a.get("words", "").strip():
                return [("question", f"What should {app.chat} do in {p.name}?", False)]
            if what := private(a["words"]):
                return [("blocked", f"that holds {what}, and I don't send those to an AI", False)]
            if on := editors.approves_by_itself(app.key, p):
                return [("blocked", f"{app.name} is set to let its AI do everything without asking you ({on}). Turn that off in its settings first", False)]
            if not projects.head(p) or (left := _checked(projects.unsaved, p)):
                n = len(left) if projects.head(p) else 0
                return [("blocked", (f"{n} file{'s' * (n != 1)} in {p.name} {'are' if n != 1 else 'is'} not saved in git yet" if n else f"{p.name} has no commit yet") + f". I can't stop {app.chat} from changing files, so commit first; then everything it does can be taken back", False)]
        return []

    def _in_commit(p, n: str) -> bool:
        try:
            projects.git(p, "cat-file", "-e", f"HEAD:{n}")
            return (p / n).is_file()
        except projects.GitError:
            return False

    def editor(action: str, app: str = "", project: str = "", file: str = "", line: int = 0, words: str = "") -> dict:
        if action == "changed":
            return {"line": _checked(editors.report, svc.editors.last)}
        p, name = _one(project)[1], editors.APPS[app].name
        try:
            if action == "ask":
                c = svc.editors.send(app, p, words)
                return {"app": name, "chat": c.app.chat, "project": p.name, "taken": c.taken}
            seen = editors.compare(app, p, file, svc.editors.folder) if action == "compare" else editors.open_in(app, p, file, line)
        except (RuntimeError, OSError, DeskError, projects.GitError) as exc:
            raise ToolError(str(exc)) from None
        return {"app": name, "project": p.name, "seen": seen}

    def editor_describe(a: dict) -> tuple[str, str]:
        p, app = _one(a["project"])[1], editors.APPS[a["app"]]
        if a["action"] != "ask":
            return f"open {a.get('file') or p.name} in {app.name}", f"open {projects.Path(a.get('file') or p.name).name} in {app.name}"
        extra = [f"Your words and the code it reads go to {app.who}.", f"I can't stop single actions there. {app.name} asks you by its own rules, so look at what it wants before you allow it."]
        if app.key == "antigravity":
            extra.append("I can't see its approval settings: check that it asks you before it runs commands.")
        if has_secrets(p):
            extra.append(f"{p.name} has a file with passwords or keys, and {app.chat} could read it.")
        mode = "its mode for questions" if editors.only_asks(a["words"]) else "its mode that changes files"
        return f"send this to {app.chat if app.chat != app.name else 'the AI chat'} in {app.name}, {mode}\nin {p}\n" + "\n".join(extra) + f"\n\n{a['words'].strip()}\n\n{editors.BASICS}", \
            f"send this to {app.chat} for {p.name}, where I can't stop single actions: {a['words'].strip().rstrip('.')}"

    def editor_readback(a: dict, res) -> tuple[bool, str]:
        if a["action"] == "ask":
            late = "" if res["taken"] else f", but {res['app']} hasn't confirmed it yet"
            return True, f"I handed it to {res['chat']} in the window of {res['project']}{late}. If it asks whether you trust the folder, that's yours to answer. I can't see its reply; ask me what it changed"
        what = f"{projects.Path(a['file']).name} beside the last commit" if a["action"] == "compare" else f"{projects.Path(a['file']).name}{' at line ' + str(a['line']) if a.get('line') else ''}" if a.get("file") else res["project"]
        return res["seen"], f"I've opened {what} in {res['app']}" if res["seen"] else f"I started {res['app']}, but I don't see {what} in its window yet"

    reg.add(Tool("editor", AGENT, "open a project or file in AIROX Code, VS Code, Antigravity or Android Studio, or give the AI chat there a prompt",
                 {"action": S("what", enum=["open", "compare", "ask", "changed"]), "app": S("which", enum=list(editors.APPS)), "project": S("which"), "file": S("which"), "line": {"type": "integer", "description": "line"}, "words": S("the user's words")},
                 ["action"], editor, lambda a: {"changed": {Risk.READ}, "ask": {Risk.SEND_OFF, Risk.EXEC}}.get(a.get("action"), {Risk.WRITE}), entities=editor_entities, readback=editor_readback,
                 changes_state=lambda a: a["action"] != "changed", describe=editor_describe, say=lambda d, q: d.get("line"), code_only=True))


def _aloud(what: str) -> str:
    """A command as it can be said; the card shows it exactly."""
    first = what.splitlines()[0]
    if re.match(r"(?:change|read|open|search|look) ", what):
        return first if len(first) < 90 else first[:80] + ", and so on; the card shows it all,"
    return f"run {first}" if len(what) < 70 and "\n" not in what else f"run a longer command, {' '.join(first.split()[:3])}; the card shows it all,"
