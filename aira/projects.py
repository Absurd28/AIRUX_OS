"""The user's code projects: where they are, what git says about them, and how their tests are run. Only reading, and tests and commits after a yes.

A project is a folder with git in it. Numbers and file names in her answers come from here, never from what Claude Code says it did.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import threading
import time
from dataclasses import dataclass
from pathlib import Path

from .jobs import Job
from .tools.match import alike, squeeze

PLACES = ("Desktop", "Documents", "projects", "Projects", "code", "src", "dev", "repos", "git", "work", "GitHub", "Documents/GitHub")
SKIP = {"node_modules", "venv", "snap"}
_seen: tuple[float, Path, list[Path]] = (-1e9, Path(), [])


def every() -> list[Path]:
    """Folders with git, up to two levels down in the usual places; the newest first."""
    global _seen
    home = Path.home()
    if time.monotonic() - _seen[0] < 30 and _seen[1] == home:
        return _seen[2]
    found: dict[str, Path] = {}

    def look(d: Path, deep: int) -> None:
        try:
            inside = [e for e in os.scandir(d) if e.is_dir(follow_symlinks=False) and not e.name.startswith(".") and e.name.lower() not in SKIP]
        except OSError:
            return
        for e in inside:
            p = Path(e.path)
            if (p / ".git").exists():
                found.setdefault(str(p.resolve()), p)
            elif deep > 1:
                look(p, deep - 1)
    look(home, 1)
    for place in PLACES:
        look(home / place, 2)

    def newest(p: Path) -> float:
        try:
            return max(os.stat(p / ".git" / n).st_mtime for n in ("index", "HEAD") if (p / ".git" / n).exists())
        except (OSError, ValueError):
            return 0.0
    _seen = (time.monotonic(), home, sorted(found.values(), key=newest, reverse=True))
    return _seen[2]


def forget_seen() -> None:
    global _seen
    _seen = (-1e9, Path(), [])


def named(text: str) -> list[Path]:
    """The projects the words name. One made a moment ago counts too: without a match the list is read again."""
    found = _named(text)
    if not found and time.monotonic() - _seen[0] > 1:
        forget_seen()
        found = _named(text)
    return found


def _named(text: str) -> list[Path]:
    """"lamp shop" is LampShop. The longest name wins; a word that is only near one counts if nothing fits exactly."""
    ws = re.findall(r"[\w']+", text.lower())
    parts = {squeeze("".join(ws[i:i + n])) for n in (1, 2, 3, 4) for i in range(len(ws) - n + 1)}
    hits = [p for p in every() if squeeze(p.name) in parts]
    if hits:
        most = max(len(squeeze(p.name)) for p in hits)
        return [p for p in hits if len(squeeze(p.name)) == most]
    near = [(max((alike(p.name, x) for x in parts if len(x) > 3), default=0), p) for p in every() if len(p.name) > 3]
    best = max((s for s, _ in near), default=0)
    return [p for s, p in near if s == best] if best >= 0.85 else []


# ------------------------------------------------------------ git, reading only
class GitError(Exception):
    pass


def git(p: Path, *args: str, change: bool = False, timeout: float = 20) -> str:
    exe = shutil.which("git")
    if not exe:
        raise GitError("git isn't installed")
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "GIT_PAGER": "cat"} | ({} if change else {"GIT_OPTIONAL_LOCKS": "0"})
    try:
        r = subprocess.run([exe, "-C", str(p), "-c", "core.fsmonitor=false", "-c", "core.quotepath=false", *args], capture_output=True, env=env,
                           stdin=subprocess.DEVNULL, timeout=timeout)
    except subprocess.TimeoutExpired:
        raise GitError("git did not answer in time") from None
    if r.returncode:
        raise GitError((r.stderr.decode("utf-8", "replace").strip().splitlines() or ["git failed"])[-1][:200])
    return r.stdout.decode("utf-8", "replace")


def unsaved(p: Path) -> list[str]:
    """Files that are not saved in git as they are now."""
    rows, out = git(p, "status", "--porcelain=v1", "-z", "-uall").split("\0"), []
    while rows:
        row = rows.pop(0)
        if row:
            out.append(row[3:])
            if row[0] in "RC" and rows:
                rows.pop(0)                      # the old name
    return out


def head(p: Path) -> str:
    try:
        return git(p, "rev-parse", "HEAD").strip()
    except GitError:
        return ""                                # nothing committed yet


def branch(p: Path) -> str:
    return git(p, "branch", "--show-current").strip()


def lines(p: Path) -> tuple[int, int]:
    """(added, taken out) against the last commit."""
    if not head(p):
        return 0, 0
    rows = [r.split("\t") for r in git(p, "diff", "--no-ext-diff", "--no-textconv", "--numstat", "HEAD").splitlines()]
    return tuple(sum(int(r[i]) for r in rows if r[i].isdigit()) for i in (0, 1))


@dataclass
class Before:
    head: str
    files: dict[str, str]


def _sum(f: Path) -> str:
    try:
        return hashlib.sha256(f.read_bytes()).hexdigest() if f.is_file() else ""
    except OSError:
        return "?"


def snapshot(p: Path) -> Before:
    return Before(head(p), {n: _sum(p / n) for n in unsaved(p)})


def since(p: Path, b: Before) -> list[str]:
    """What changed after the snapshot, the user's own earlier unsaved work left out."""
    now, out = snapshot(p), set()
    for n in {*now.files, *b.files}:
        if now.files.get(n) != b.files.get(n):
            out.add(n)
    if now.head != b.head and b.head and now.head:
        out |= {n for n in git(p, "diff", "--no-ext-diff", "--name-only", "-z", b.head, now.head).split("\0") if n and b.files.get(n) != _sum(p / n)}
    return sorted(n for n in out if "__pycache__" not in n)


# ------------------------------------------------------------ tests
@dataclass
class Tests:
    kind: str                                    # "pytest", "unittest", "npm", "cargo", "go"
    argv: list[str]
    shown: str


def _python(p: Path) -> str:
    own = next((f for d in (".venv", "venv") if (f := p / d / "bin" / "python").is_file()), None)
    return str(own) if own else shutil.which("python3") or ""


def scripts(p: Path) -> str:
    """What "npm test" would run: if that changes during a run, it is no longer the command that was agreed to."""
    try:
        s = json.loads((p / "package.json").read_text("utf-8")).get("scripts") or {}
        return json.dumps({k: v for k, v in s.items() if "test" in k}, sort_keys=True)
    except (OSError, ValueError, AttributeError):
        return ""


def tests(p: Path) -> Tests | None:
    s = scripts(p)
    if '"test"' in s and "no test specified" not in s and (npm := shutil.which("npm")):
        return Tests("npm", [npm, "test"], "npm test")
    files = [f for d in (p, p / "tests", p / "test") if d.is_dir() for f in (*d.glob("test_*.py"), *d.glob("*_test.py"))]
    if files and (py := _python(p)):
        said = "".join(f.read_text("utf-8", "replace")[:3000] for f in files[:10])
        conf = "".join((p / n).read_text("utf-8", "replace") for n in ("pyproject.toml", "pytest.ini", "requirements.txt", "setup.cfg") if (p / n).is_file())
        if "unittest" in said and "pytest" not in said + conf:
            return Tests("unittest", [py, "-m", "unittest", *(["discover", "-s", files[0].parent.name] if files[0].parent != p else [])],
                         "python3 -m unittest" + (f" discover -s {files[0].parent.name}" if files[0].parent != p else ""))
        return Tests("pytest", [py, "-m", "pytest", "-q"], "python3 -m pytest -q")
    if (p / "Cargo.toml").is_file() and (exe := shutil.which("cargo")):
        return Tests("cargo", [exe, "test"], "cargo test")
    if (p / "go.mod").is_file() and (exe := shutil.which("go")):
        return Tests("go", [exe, "test", "./..."], "go test ./...")
    return None


def run_tests(p: Path, t: Tests, timeout: float = 180) -> dict:
    """The exit code decides, not the text."""
    env = {k: v for k, v in os.environ.items() if not k.startswith(("AIRA", "CLAUDE", "ANTHROPIC"))} | {"PYTHONDONTWRITEBYTECODE": "1", "CI": "1"}
    t0 = time.monotonic()
    job = Job(t.argv, p, env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    try:
        out, _ = job.proc.communicate(timeout=timeout)
        code = job.proc.returncode
    except subprocess.TimeoutExpired:
        out, code = b"", None
    finally:
        job.end()                                # also whatever the tests left running
    text = out.decode("utf-8", "replace")
    missing = code and re.search(r"No module named '?(pytest)\b", text)
    return {"passed": code == 0, "finished": code is not None, "missing": missing[1] if missing else "", "seconds": round(time.monotonic() - t0),
            "command": t.shown, "last_lines": text.strip().splitlines()[-12:]}


# ------------------------------------------------------------ files by name
def all_files(p: Path) -> list[str]:
    return [n for n in git(p, "ls-files", "-z", "--cached", "--others", "--exclude-standard").split("\0") if n and (p / n).is_file()]


_ENDINGS = [(r"\s*(?:\.|\bdot)\s*(?:pie?|pi|p\.? ?y)\b", ".py"), (r"\s*(?:\.|\bdot)\s*j\.? ?s\b", ".js"), (r"\s*(?:\.|\bdot)\s*t\.? ?s\b", ".ts"), (r"\s*(?:\.|\bdot)\s*k\.? ?t\b", ".kt"),
            (r"\s*(?:\.|\bdot)\s*m\.? ?d\b", ".md"), (r"\s+dot\s+(?=\w)", ".")]


def spoken_file(said: str) -> str:
    """"main activity dot k t" with the dot that was meant."""
    for pattern, to in _ENDINGS:
        said = re.sub(pattern, to, said, flags=re.I)
    return said


def find_file(said: str, where: list[Path], whole: bool = False) -> list[tuple[Path, str]]:
    """Files whose whole name is in the words: "main activity dot kt" is MainActivity.kt. The longest name wins.
    whole: the words are only the name, so it counts without its ending too."""
    text = spoken_file(said)
    ws = [w.strip(".'") for w in re.findall(r"[\w.'+-]+", text.lower())]
    ws = [w for w in ws if w]
    parts = {squeeze("".join(ws[i:i + n])) for n in (1, 2, 3, 4, 5) for i in range(len(ws) - n + 1)}
    alone = squeeze("".join(ws)) if whole else None
    hits = []
    for p in where:
        try:
            for n in all_files(p):
                f = Path(n)
                if "." in f.name.strip(".") and squeeze(f.name) in parts or alone and squeeze(f.stem) == alone or f.stem.lower() == "readme" and "readme" in parts:
                    hits.append((p, n))
        except GitError:
            continue
    most = max((len(Path(n).name) for _, n in hits), default=0)
    return [(p, n) for p, n in hits if len(Path(n).name) == most]


# ------------------------------------------------------------ Android
MINUTES = 20.0


def android_root(p: Path) -> Path | None:
    return next((d for d in (p, p / "android") if (d / "gradle/wrapper/gradle-wrapper.jar").is_file() and any((d / n).is_file() for n in ("settings.gradle", "settings.gradle.kts", "build.gradle", "build.gradle.kts"))), None)


TASKS = {"build": "assembleDebug", "test": "testDebugUnitTest"}


def java_exe() -> Path | None:
    found = shutil.which("java")
    for home in (Path("/opt/android-studio/jbr"), Path.home() / "android-studio/jbr", Path(os.environ.get("JAVA_HOME") or "-"), Path(found).resolve().parent.parent if found else Path("-")):
        if (home / "bin/java").is_file():
            return home / "bin/java"
    return None


def first_error(text: str) -> str:
    """The first thing that went wrong, as file, line and message."""
    if m := re.search(r"^e: (?:file:/+)?(?P<f>\S.*?\.(?:kts?|java)):(?P<l>\d+)(?::\d+)?:?\s+(?P<m>.+)$", text, re.M) or re.search(r"^(?P<f>\S.*?\.java):(?P<l>\d+): error: (?P<m>.+)$", text, re.M):
        return f"{Path(m['f']).name}, line {m['l']}: {m['m'].strip()}"
    if m := re.search(r"^(\w[\w.]*) > (.+?) FAILED\s*$", text, re.M):
        return f"the test {m[2]} in {m[1].rsplit('.', 1)[-1]} failed"
    if m := re.search(r"^\* What went wrong:\s*\n(?P<all>.+(?:\n\s*> .+|\n {2,}.+)*)", text, re.M):
        if part := re.search(r"No cached version of (\S+?) available for offline mode|Could not (?:resolve|find|download) ([\w.-]+:[\w.:-]+|[\w.-]+\.(?:jar|aar|pom)\b)", m["all"]):
            return f"{(part[1] or part[2]).rstrip('.')} is missing and could not be downloaded"
        why = m["all"].splitlines()              # each further line is a cause of the one before
        return " ".join((why[0] + (" " + why[-1].strip(" >") if len(why) > 1 else "")).split())[:300]
    return ""


def told(text: str) -> list[str]:
    """The lines worth seeing: from the first error on, without what Gradle says every time."""
    rows = [x.rstrip() for x in text.splitlines() if x.strip() and not x.startswith(("> Task", "To honour the JVM", "Daemon will be"))]
    first = next((i for i, x in enumerate(rows) if re.match(r"e: |.*\.java:\d+: error|.* FAILED$|\* What went wrong", x)), 0)
    end = next((i for i, x in enumerate(rows) if i > first and x.startswith("* Try:")), len(rows))
    return rows[first:end][:25]


class Builder:
    """One Android build or test run at a time, in the background."""

    def __init__(self):
        self.tell = lambda text: None            # what she says when it is over
        self.show = lambda line: None
        self.name, self.what, self.state, self.since, self.line = "", "", "", 0.0, ""
        self.extra: list[str] = []               # the check adds --offline
        self._job: Job | None = None
        self._lock = threading.RLock()

    @property
    def working(self) -> bool:
        return self.state == "working"

    def start(self, p: Path, what: str) -> None:
        """What the project's gradlew does, without running that script."""
        root, java = android_root(p), java_exe()
        if not java:
            raise RuntimeError("I found no Java here, and Android builds need it")
        with self._lock:
            if self.working:
                raise RuntimeError(f"I'm still busy with {self.name}")
            env = {k: v for k, v in os.environ.items() if not k.startswith(("AIRA", "CLAUDE", "ANTHROPIC"))} | {"JAVA_HOME": str(java.parent.parent)}
            job = Job([str(java), "-Xmx64m", "-Dorg.gradle.appname=gradlew", "-classpath", str(root / "gradle/wrapper/gradle-wrapper.jar"), "org.gradle.wrapper.GradleWrapperMain",
                                     TASKS[what], "--console=plain", "--no-daemon", *self.extra], root, env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
            proc, self._job = job.proc, job
            self.name, self.what, self.state, self.since, self.line = p.name, what, "working", time.monotonic(), "starting"
        timer = threading.Timer(MINUTES * 60, lambda: self.stop(late=True))
        timer.daemon = True
        timer.start()
        threading.Thread(target=self._read, args=(proc, root, timer, self._job), daemon=True).start()

    def _read(self, proc, root: Path, timer, job) -> None:
        text, wall = [], time.time()

        def over() -> None:                      # a helper Gradle leaves running would keep the pipe open
            proc.wait()
            time.sleep(1)
            with self._lock:
                if self._job is job:             # a build started since then has its own
                    job.end()
                    self._job = None
        threading.Thread(target=over, daemon=True).start()
        for raw in proc.stdout:
            text.append(raw.decode("utf-8", "replace").rstrip())
            if text[-1].startswith("> Task"):
                self.line = text[-1][7:].split()[0]
                self.show(f"{'Testing' if self.what == 'test' else 'Building'} {self.name}: {self.line} ({round((time.monotonic() - self.since) / 60)} min)")
        proc.wait()
        timer.cancel()
        with self._lock:
            stopped = self.state != "working"
            if not stopped:
                self.state = "done" if proc.returncode == 0 else "failed"
        self.show("")
        if not stopped:
            self.tell(self.result("\n".join(text), root, wall))

    def result(self, text: str, root: Path, since: float) -> str:
        if self.state == "done":
            if self.what == "test":
                return f"The tests of {self.name} pass." if "testDebugUnitTest NO-SOURCE" not in text else f"{self.name} has no unit tests yet."
            apks = sorted((f for f in root.glob("**/build/outputs/apk/debug/*.apk")), key=lambda f: f.stat().st_mtime, reverse=True)
            return f"{self.name} is built. The app is {apks[0].name}, {apks[0].stat().st_size / 1e6:.1f} MB, in {apks[0].parent.relative_to(root.parent)}." if apks else f"{self.name} is built, but I can't find the app file."
        why = first_error(text)
        return (f"The {'tests' if self.what == 'test' else 'build'} of {self.name} failed" + (f": {why}" if why else "") + ("" if why.endswith(".") else ".")
                + "".join(f"\n▪ {x[:200]}" for x in told(text)))

    def status(self) -> str:
        if self.working:
            m = round((time.monotonic() - self.since) / 60)
            return f"I'm still {'testing' if self.what == 'test' else 'building'} {self.name}, for {m or 'less than one'} minute{'s' * (m > 1)}. Right now it's at {self.line}."
        return f"Nothing is being built. The last one was {self.name}: {self.state}."

    def stop(self, late: bool = False) -> bool:
        with self._lock:
            if not self.working:
                return False
            self.state = "stopped"
            if self._job:
                self._job.end()
                self._job = None
        if late:
            self.tell(f"I stopped {self.name}, because it took more than {MINUTES:.0f} minutes.")
        return True
