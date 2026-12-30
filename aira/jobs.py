"""A program that is started in the background together with everything it starts itself, so that all of it can be ended at once."""
from __future__ import annotations

import os
import shutil
import signal
import subprocess
import uuid
from pathlib import Path

_scopes: bool | None = None


def _systemd() -> bool:
    """A scope of the user's systemd holds a program and all its children, also those that leave its process group."""
    global _scopes
    if _scopes is None:
        try:
            _scopes = bool(shutil.which("systemd-run")) and subprocess.run(
                ["systemd-run", "--user", "--scope", "--quiet", "--collect", "true"], capture_output=True, timeout=10).returncode == 0
        except (OSError, subprocess.TimeoutExpired):
            _scopes = False
    return _scopes


class Job:
    def __init__(self, cmd: list[str], cwd: Path, env: dict[str, str], **pipes):
        self.unit = f"aira-job-{uuid.uuid4().hex[:12]}.scope" if _systemd() else ""
        # systemd-run finds the user's systemd through these two; the program itself needs them as little as any other
        bus = {k: os.environ[k] for k in ("XDG_RUNTIME_DIR", "DBUS_SESSION_BUS_ADDRESS") if k in os.environ}
        run = ["systemd-run", "--user", "--scope", "--quiet", "--collect", f"--unit={self.unit}", "--", *cmd] if self.unit else cmd
        if not os.access(cmd[0], os.X_OK) and not shutil.which(cmd[0]):
            raise OSError(f"{cmd[0]} can't be started")
        self.proc = subprocess.Popen(run, cwd=cwd, env=bus | env, start_new_session=True, **pipes)

    def end(self) -> None:
        """Also whatever it left running."""
        if self.unit:
            subprocess.run(["systemctl", "--user", "kill", "--signal=KILL", self.unit], capture_output=True, timeout=15)
        try:
            os.killpg(self.proc.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass
