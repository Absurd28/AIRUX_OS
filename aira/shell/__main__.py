"""python -m aira.shell [--no-kiosk] [--port 8765]

Starts the shell server and shows it in a Chromium app window, docked on the right edge by the
AIRUX KWin script (like a Copilot panel). Autostarted at login by
/etc/xdg/autostart/aira-shell.desktop. The global Ctrl+Space shortcut runs `aira-ptt`, which posts
to /ptt/toggle with the token from ~/.local/state/aira/shell.token.
"""
from __future__ import annotations

import argparse
import os
import shutil
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

from .. import hands_free
from ..config import Config
from .server import Shell


def token_file() -> Path:
    return Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local" / "state")) / "aira" / "shell.token"


def app_window(url: str, data_dir: Path, wm_class: str = "aira") -> list[str]:
    """Chromium as a plain app window (no tabs or address bar) for an AIRA page."""
    exe = shutil.which("chromium") or "/usr/bin/chromium"
    return [exe, f"--app={url}", f"--class={wm_class}", "--window-size=440,860", "--no-first-run",
            "--noerrdialogs", "--password-store=basic",   # never ask the user to unlock a keyring
            f"--user-data-dir={data_dir / 'shell-profile'}"]


def warm_up(orch, tries: int = 120) -> None:
    """The model server can come up minutes after the desktop, on a live USB above all."""
    for _ in range(tries):
        if orch.warm():
            return
        time.sleep(5)


def main(argv: list[str] | None = None) -> int:
    t0 = time.monotonic()
    ap = argparse.ArgumentParser(prog="aira.shell")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--no-kiosk", action="store_true", help="do not open Chromium")
    args = ap.parse_args(argv)
    cfg = Config()
    cfg.ensure_dirs()
    lock = hands_free.hold_panel()        # the listener leaves the microphone to the panel
    if shutil.which("neox"):   # in the desktop session, AIRA browses in NEOX (aira.neox)
        os.environ.setdefault("AIRA_BROWSER", "neox")
    # The panel and push-to-talk come first; AIRA herself (the orchestrator, voice and models) loads
    # after. On a live USB her imports are read from the compressed image and can take a while;
    # a command given meanwhile waits for her (Shell._wait_ready).
    from ..voice import Recorder
    shell = Shell(args.port, token_file=token_file())
    shell.recorder = Recorder(cfg.data_dir / "recordings")
    shell.serve()
    url = f"http://127.0.0.1:{shell.port}/"
    print(f"AIRA shell on {url} ({time.monotonic() - t0:.1f}s)", flush=True)
    kiosk = None
    if not args.no_kiosk:
        # an app window with the class "aira": the taskbar groups it with the pinned AIRA icon, and
        # the AIRUX KWin script docks it on the right edge like a side panel
        kiosk = subprocess.Popen(app_window(url, cfg.data_dir), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    from ..orchestrator import Orchestrator
    from ..profiler.probe import probe
    from ..tts import choose_speaker
    from ..voice import Transcriber, VoiceSession
    orch = Orchestrator(cfg, shell.confirm, start_controller=True)
    speaker = choose_speaker(probe().total_memory, out_dir=cfg.data_dir / "speech")
    shell.attach(orch, VoiceSession(orch, Transcriber(), speaker))
    print(f"AIRA ready ({time.monotonic() - t0:.1f}s after start)", flush=True)
    threading.Thread(target=warm_up, args=(orch,), daemon=True).start()
    if hands_free.wanted():
        if not (r := shell.listen(True, keep=False))["ok"]:
            shell.note(r["error"])
    stop = []
    signal.signal(signal.SIGTERM, lambda *a: stop.append(1))
    try:
        while not stop and not shell.asleep.is_set() and (kiosk is None or kiosk.poll() is None):
            time.sleep(0.5)
    except KeyboardInterrupt:
        pass
    shell.stop()
    lock.close()
    orch.browser.close()
    if kiosk and kiosk.poll() is None:
        kiosk.terminate()
    return 0


if __name__ == "__main__":
    sys.exit(main())
