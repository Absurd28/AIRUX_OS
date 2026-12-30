"""What Claude Code may do in a run AIRA started, decided by code for every single action, before it happens.

free: reading and changing files in the project the user agreed to, its tests, and a few commands that only look.
ask: everything else. The user sees the exact command and says yes or no.
never: what can't be allowed here even by mistake: pushing and publishing, throwing work away in git, password files, AIRA's own folders,
the system itself, and commands written so that nobody can see what they would do.
"""
from __future__ import annotations

import fnmatch
import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

from . import projects
from .private_words import why_not_send
from .tools.places import is_secret

TOOLS = "Read,Edit,Write,Glob,Grep,Bash,WebFetch,WebSearch"          # all it gets; no helpers, no other programs of its own
READS, WRITES = {"Read", "Glob", "Grep"}, {"Edit", "Write", "MultiEdit", "NotebookEdit"}


@dataclass
class Verdict:
    kind: str                                    # "free", "ask", "never"
    what: str = ""                               # for the card: exactly what it wants to do
    why: str = ""                                # for Claude: why not


@dataclass
class Rules:
    folder: Path
    tests: "projects.Tests | None" = None
    scripts: str = ""
    refused: set[str] = field(default_factory=set)

    def __post_init__(self):
        self.folder = self.folder.resolve()

    # -------------------------------------------------------- files
    def place(self, said: str) -> tuple[Path, str]:
        """(the real path, why never or "")"""
        p = _path(said)
        p = (p if p.is_absolute() else self.folder / p).resolve()
        return p, why_never(p)

    def file(self, tool: str, said: str) -> Verdict:
        try:
            p, no = self.place(said or ".")
        except (OSError, ValueError, RuntimeError) as exc:
            return Verdict("never", why=f"that path can't be read: {exc}")
        if no:
            return Verdict("never", why=no)
        write = tool in WRITES
        if write and _of_the_system(p):
            return Verdict("never", why="that belongs to the system")
        inside = p.is_relative_to(self.folder)
        what = f"{'change' if write else 'read'} {p}"
        if not inside:
            return Verdict("ask", what, "outside the project")
        parts = [x.lower() for x in p.relative_to(self.folder).parts]
        if write and ".git" in parts:
            return Verdict("never", why="git's own files are not changed by hand")
        if write and (set(parts[:-1]) & {".claude", ".vscode", ".husky", ".github", ".idea"} or parts and parts[-1] in (".mcp.json", ".envrc", ".gitattributes")):
            return Verdict("ask", what + " (it can start programs by itself)", "it can start programs by itself")
        return Verdict("free", what)

    # -------------------------------------------------------- commands
    def command(self, cmd: str) -> Verdict:
        if no := never(cmd, self.folder):
            return Verdict("never", why=no)
        if self.harmless(cmd):
            return Verdict("free", cmd)
        for f in self._programs(cmd):            # "python fix.py": what is in it counts too
            text = f.read_text("utf-8", "replace")
            if no := never(text, self.folder, program=True):
                return Verdict("never", why=f"{f.name}: {no}")
        return Verdict("ask", cmd)

    def harmless(self, cmd: str) -> bool:
        m = _SHAPE.match(cmd.strip())
        if not m:
            return False
        at = self.folder
        if m["cd"]:
            at, no = self.place(m["cd"].strip("\"'"))
            if no or not at.is_relative_to(self.folder):
                return False
        core = m["core"].strip()
        if re.search(r"[;&|<>$`(){}*?!\n\r%^~]|\.\.", core):
            return False
        t = self.tests
        if t and re.fullmatch(_TESTS[t.kind], core) and (t.kind != "npm" or projects.scripts(self.folder) == self.scripts) and not re.search(r"(?:^|\s)[\"']?/", _RUNNER.sub("", core)):
            return True
        if _LOOKS.fullmatch(core):
            return True
        if ls := re.fullmatch(r"ls(?:\s+-[a-zA-Z1]+)*(?:\s+(?P<p>[\w./ -]+))?", core):
            p, no = self.place(ls["p"] or ".")
            return not no and p.is_relative_to(self.folder)
        return bool(re.fullmatch(r"git diff(?: --stat)?", core)) and not any(is_secret(self.folder / n) for n in projects.unsaved(self.folder))

    def _programs(self, cmd: str) -> list[Path]:
        out = []
        for w in re.findall(r"\"[^\"]+\"|'[^']+'|[^\s;&|<>]+", cmd):
            w = w.strip("\"'")
            if re.search(r"\.(?:py|sh|bash|js|mjs|cjs|ts|rb|pl|php)$", w, re.I):
                p = _path(w)
                p = p if p.is_absolute() else self.folder / p
                if p.is_file() and p.stat().st_size < 500_000:
                    out.append(p)
        return out

    # -------------------------------------------------------- everything
    def decide(self, tool: str, a: dict) -> Verdict:
        if not isinstance(a, dict):
            return Verdict("never", why="that action can't be read")
        if tool in READS | WRITES:
            if tool in ("Glob", "Grep") and (bad := next((g for g in re.split(r"[,{}\s]+", f"{a.get('glob') or ''} {a.get('pattern') or '' if tool == 'Glob' else ''}") if g and _finds_secrets(g)), "")):
                return Verdict("never", why=f"{bad} would find password files")
            if tool == "Glob" and re.match(r"[/~]|.*\.\.", str(a.get("pattern") or "")):
                return Verdict("ask", f"look for {a.get('pattern')}", "outside the project")
            if tool == "Grep" and not a.get("type") and not re.search(r"\.\w+$|\.\{[\w,]+\}$", str(a.get("glob") or "")) and not _path(str(a.get("path") or ".")).suffix and has_secrets(self.folder):
                return Verdict("never", why="it would also search the password files of this project. Say which kind of file, for example glob *.py")
            return self.file(tool, str(a.get("file_path") or a.get("notebook_path") or a.get("path") or "."))
        if tool == "Bash":
            cmd = str(a.get("command") or "")
            v = self.command(cmd)
            if v.kind == "free" and a.get("run_in_background"):
                v = Verdict("ask", cmd + "   (and keep it running)")
        elif tool in ("WebFetch", "WebSearch"):
            words = f"{a.get('url') or ''} {a.get('query') or ''} {a.get('prompt') or ''}".strip()
            if private := why_not_send(words, words):
                return Verdict("never", why=f"it holds {private}, and that doesn't go online")
            v = Verdict("ask", f"{'open' if tool == 'WebFetch' else 'search the internet for'} {a.get('url') or a.get('query')}")
        else:
            return Verdict("never", why=f"{tool} is not part of this run")
        if v.kind == "ask" and v.what in self.refused:
            return Verdict("never", why="The user already said no to exactly this. Don't ask again; go on without it, or stop and say so")
        return v


# ------------------------------------------------------------ never
_HIDES = re.compile(r"\$\(|`|\$'|\beval\b|\bexec\b|\bbase64\b|\bxxd\b|\bxargs\b|\balias\b|\|\s*(?:\S*/)?(?:ba|z|da)?sh\b|"
                    r"\b(?:ba|z|da|fi)?sh\s+-\w*c\b|(?:^|[;&|]\s*)(?:source|\.)\s+/dev/|<\(", re.I)
_PUBLISH = re.compile(r"\b(?:publish|deploy)\b|\btwine\b|\bdocker\s+push\b|\bgh\s", re.I)
_GIT_PUSH = re.compile(r"\bgit\b(?:(?![;&|\n]).)*?\b(?:push|send-pack|send-email|remote\s+(?:add|set-url)|credential)\b", re.I)
_GIT_LOSES = re.compile(r"\bgit\b(?:(?![;&|\n]).)*?(?:\breset\b|\bclean\b|\brestore\b(?!\s+--staged)|\bcheckout\s+(?:-f|--force|--|\.)|\bstash\s+(?:drop|clear)|\bfilter-|\bupdate-ref\b|\breflog\s+(?:expire|delete)|"
                        r"\bgc\b.*prune|\bbranch\s+(?:\S+\s+)*(?:-D\b|--delete\s+--force)|--force\b)")
_GIT_SETS = re.compile(r"\bgit\s+(?:\S+\s+)*?(?:config\b|-c\s|--exec-path|--config-env)", re.I)
_SYSTEM = re.compile(r"(?:^|[\s;&|(/\"'])(?:sudo|pkexec|doas|run0|systemctl|loginctl|busctl)(?=\s|$|[;&|)\"'])"
                     r"|(?:^|[;&|(\n]|\b(?:env|time|nohup|nice|xargs|exec)\b)\s*(?:/\S*/)?(?:su|shutdown|reboot|poweroff|halt|mount|umount|mkfs(?:\.\w+)?|fdisk|parted|dd|modprobe|insmod|rmmod|sysctl|iptables|nft|ufw|nmcli|ip|"
                     r"useradd|usermod|userdel|passwd|visudo|chroot|crontab|at|apt|apt-get|aptitude|dpkg|snap|flatpak|setcap|dbus-send|gdbus|kwriteconfig[56]?|gsettings|dconf)(?=\s|$|[;&|)])"
                     r"|/dev/(?!null\b|stdin\b|stdout\b|stderr\b|tty\b|fd/)\w|(?:>|\btee\b(?:\s+-\w+)*|\b(?:rm|mv|cp|ln|install|chmod|chown|touch|mkdir)\b[^;&|\n]*)\s*[\"']?/(?:etc|usr|bin|sbin|lib\w*|boot|var|opt|root|proc|sys|srv)\b")
_CLAUDE = re.compile(r"(?:^|[\s;&|/(\"'])claude(?=[\s;&|)\"']|$)|--dangerously|bypasspermissions|\bAIRA_RUN\b", re.I)
_WHOLE_TREE = re.compile(r"\b(?:grep|egrep)\b[^;&|]*\s-(?:\w*[rR]\w*|-recursive)|\brg\b[^;&|]*(?:--hidden|-\.|-uu)|\b(?:tar|zip|7z|rsync)\b|\bcp\b[^;&|]*\s-\w*[raR]|\bfind\b[^;&|]*-(?:exec|delete)", re.I)
_KEY_PLACES = re.compile(r"\.(?:ssh|gnupg|aws|azure|kube|docker)/|/\.config/(?:chromium|neox|google-chrome)/|/\.mozilla/", re.I)
_KEY_FILE = re.compile(r"(?:^|/)\.(?:env|npmrc|pypirc|netrc|dev\.vars|git-credentials)|id_(?:rsa|dsa|ecdsa|ed25519)|credentials\.json|\.(?:pem|pfx|p12|kdbx)$", re.I)


def own() -> tuple[Path, ...]:
    """AIRA's program, memory and settings."""
    home = Path.home()
    return Path(__file__).resolve().parent.parent, Path("/opt/aira"), home / ".local/share/aira", home / ".local/state/aira", home / ".config/aira"


def _path(said: str) -> Path:
    return Path(re.sub(r"^~(?=/|$)|^\$\{?HOME\}?(?=/|$)", lambda m: str(Path.home()), said.strip()))


def _of_the_system(p: Path) -> bool:
    return not any(p.is_relative_to(d.resolve()) for d in (Path.home(), Path("/tmp"), Path("/media"), Path("/mnt"), Path("/run/media")))


def why_never(p: Path) -> str:
    if is_secret(p) or _finds_secrets(p.name):
        return "that file holds passwords or keys"
    if any(p.is_relative_to(d) for d in own()):
        return "that is AIRA's own folder"
    if any(p.is_relative_to(d) for d in ("/etc", "/root", "/proc", "/sys", "/dev", "/boot", "/var")):
        return "that belongs to the system"
    return ""


def _finds_secrets(name: str) -> bool:
    """".env", ".env.local", and patterns that would match them."""
    name = name.rsplit("/", 1)[-1].lower()
    if not name:
        return False
    if any(c in name for c in "*?["):
        return name.startswith((".", "[")) and any(fnmatch.fnmatch(x, name) for x in (".env", ".env.local", ".npmrc", ".pypirc", ".netrc")) or \
            any(fnmatch.fnmatch(x, name) for x in ("server.pem", "id_rsa", "secrets.json", "credentials.json")) and name.strip("*?.") != ""
    return name in (".npmrc", ".pypirc", ".netrc", ".dev.vars", ".envrc") or bool(re.match(r"\.env(?!\.(?:example|sample|template)$)(?:\.|$)", name)) or is_secret(Path("/tmp") / name)


def never(text: str, folder: Path, program: bool = False) -> str:
    """Why this command (or the program it would run) is never done; "" if it is not one of those. Quotes and tricks inside words are taken out first."""
    text = re.sub(r"\\\r?\n", "", text)          # a line that goes on in the next one
    slashes = text.replace("\\", "/")
    joined = re.sub(r"[\"'\\^]|\$\{?\w*\}?", "", text)            # g"i"t pu''sh, g${x}it
    for t in (slashes, joined):
        if _GIT_PUSH.search(t):
            return "pushing is the user's to do"
        if _GIT_LOSES.search(t):
            return "that throws work away in git"
        if not program and _PUBLISH.search(t) or program and re.search(r"\b(?:npm|yarn|pnpm|cargo)\s+publish\b|\btwine\s+upload\b", t, re.I):
            return "publishing is the user's to do"
        if _GIT_SETS.search(t):
            return "git's settings are not changed in these runs"
        if _CLAUDE.search(t) and not program:
            return "Claude doesn't start itself"
        if not program and _SYSTEM.search(t):
            return "that changes the system, not the project"
    if program and re.search(r"[\"']git[\"']\s*,\s*[\"'](?:push|reset|clean)[\"']", text):
        return "pushing and throwing work away in git are the user's to do"
    if not program and _HIDES.search(text):
        return "it hides what it would run. Write it as one plain command"
    elsewhere = re.sub(r"(?<![\w/])~(?=/)|\$\{?HOME\}?", lambda m: str(Path.home()), text).replace(str(folder), "")
    if any(str(d) in elsewhere for d in own()):
        return "that is AIRA's own folder"
    if _KEY_PLACES.search(slashes):
        return "that file holds passwords or keys"
    for w in re.split(r"[\s=:;|&<>()\"',]+", slashes):
        if _finds_secrets(w) and not (program and not _KEY_FILE.search(w)):      # "event.key" in a program is no file
            return "that file holds passwords or keys"
    if not program and _WHOLE_TREE.search(text) and has_secrets(folder):
        return "it would also go through the password files of this project. Name the files it needs"
    return ""


def has_secrets(folder: Path) -> bool:
    try:
        return any(_finds_secrets(f.name) for d in (folder, *(x for x in folder.iterdir() if x.is_dir() and x.name not in (".git", "node_modules", ".venv", "venv"))) for f in d.iterdir())
    except OSError:
        return True


# ------------------------------------------------------------ free
_RUNNER = re.compile(r"^[\"']?[\w./ '-]*?python3?[\"']?\s+-m\s+")
_PY = r"(?:python3?|(?:\./)?\.?venv/bin/python3?)"
_TESTS = {"unittest": _PY + r" -m unittest(?: discover)?(?: -s [\w./-]+| -v| -b| -f| [\w./-]+)*",
          "pytest": rf"(?:{_PY} -m )?pytest(?: -(?:q|v|vv|x|s|ra|rA)| --tb=\w+| --no-header| [\w./-]+(?:::\w+)*)*",
          "npm": r"npm (?:run )?(?:test|t)(?: --silent| -s)?", "cargo": r"cargo test", "go": r"go test \./\.\.\.(?: -v)?"}
_LOOKS = re.compile(r"pwd|git status(?: -s| --short| -sb)?|git branch(?: --show-current)?|git log --oneline(?: -n? ?\d{1,3})?|(?:python3?|node|npm|git) --version")
_SHAPE = re.compile(r"^(?:cd\s+(?P<cd>\"[^\"$`]+\"|'[^']+'|[^\s;&|<>$`]+)\s*&&\s*)?(?P<core>[^\n]+?)(?:\s+2>&1)?(?:\s*\|\s*(?:tail|head)(?:\s+-n?\s?\d{1,4})?)?$")
