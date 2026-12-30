"""Places on this PC: which files AIRA leaves alone, and how to say where something is."""
from __future__ import annotations

import re
from pathlib import Path

SECRET_NAME = re.compile(
    r"^(\.env(\..*)?|.*\.(pem|key|pfx|p12|kdbx?|ppk|jks|keystore|ovpn)|id_(rsa|dsa|ecdsa|ed25519).*|login data.*|cookies.*|"
    r"key[34]\.db|logins\.json|\.?credentials(\..*)?|client_secret.*|\.netrc|\.git-credentials|\.npmrc|\.pypirc|\.pgpass|"
    r"wallet\.dat|hosts\.yml|shadow|.*\.kwl)$", re.I)
SECRET_DIR = re.compile(r"/(\.ssh|\.gnupg|\.aws|\.azure|\.kube|\.docker|\.password-store|\.mozilla|keyrings|kwalletd|"
                        r"\.config/(chromium|neox|google-chrome|sops|gh)|\.local/share/aira)(/|$)", re.I)
MAIN = ("Desktop", "Documents", "Downloads", "Pictures", "Music", "Videos", "Templates", "Public", ".config", ".local",
        ".local/share", ".cache")
RUNS = {".sh", ".bash", ".zsh", ".fish", ".py", ".pyw", ".pl", ".rb", ".js", ".mjs", ".php", ".desktop", ".service", ".timer",
        ".socket", ".path", ".appimage", ".run", ".bin", ".so", ".pth", ".jar", ".exe", ".bat", ".ps1", ".rules", ".mk"}
RUN_DIR = re.compile(r"/(autostart|autostart-scripts|systemd|plasma-workspace/env|\.git|\.vscode|\.claude|bin|environment\.d)/")
OUTSIDE = (Path("/tmp"), Path("/media"), Path("/mnt"), Path("/run/media"))      # besides the home folder: scratch space and drives


def _both(p: Path) -> tuple[Path, Path]:
    return p, p.resolve()


def is_secret(p: Path) -> bool:
    """Password stores, keys and sign-in files."""
    return any(SECRET_NAME.match(q.name) or SECRET_DIR.search(str(q)) for q in _both(p))


def why_not_change(p: Path) -> str | None:
    """Why this file or folder may not be changed, even with a yes; None if it may be asked about."""
    home = Path.home()
    if is_secret(p):
        return "it holds passwords, keys or my own memory"
    for q in _both(p):
        if home.is_relative_to(q) or home.resolve().is_relative_to(q):
            return "it holds your whole home folder"
        if any(q == home / m for m in MAIN):
            return "it is one of your main folders"
        if not any(q.is_relative_to(r) for r in (home, home.resolve(), *OUTSIDE)):
            return "it belongs to the system"
    return None


def can_run(p: Path) -> bool:
    """A file here could run as a program, start at login or change how a tool behaves."""
    return any(q.suffix.lower() in RUNS or q.name.startswith(".") or q.name in ("Makefile", "Dockerfile") or RUN_DIR.search(f"{q.parent}/") for q in _both(p))


def short(p: Path) -> str:
    """~/Desktop/a.txt"""
    home = Path.home()
    return "~" if p == home else f"~/{p.relative_to(home)}" if p.is_relative_to(home) else str(p)


def spoken_place(p: Path) -> str:
    """"your Desktop", "the folder reports, in your Documents folder"."""
    home = Path.home()
    if p == home:
        return "your home folder"
    if p.parent == home:
        return "your Desktop" if p.name == "Desktop" else f"your {p.name} folder"
    if p.is_relative_to(home):
        return f"the folder {p.name}, {placed(p.parent)}"
    return f"the folder {p}"


def placed(p: Path) -> str:
    s = spoken_place(p)
    return ("on " if s == "your Desktop" else "in ") + s
