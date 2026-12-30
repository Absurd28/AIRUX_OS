"""AIROX Connect's actions as broker tools (caller "connect"), risk computed in code:

  send_files ........... send_off_machine (asks first: PC files leave the PC)
  receive_file ......... write (a new file in ~/Downloads/AIROX Connect; never overwrites)
  clipboard_get ........ read;   clipboard_set ........ write
  open_link ............ send_off_machine (NEOX contacts the website; asks first)
  media ................ write (play/pause, next, previous, volume)
  power ................ lock: write;  sleep, restart, shut down: stop (asks first)
  screenshot ........... read (a glance at the screen, shown only on the paired phone)
  remote_input ......... write (touchpad and keyboard; KDE asks the person at the PC once)
  screen_stream ........ write (second screen or mirror; KDE asks the person at the PC once)
The Task Manager's own tools (end task, services, ...) are in airux_taskmgr.actions.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import time
from pathlib import Path

from aira.tools.base import Registry, Risk, S, Tool, ToolError
from aira.tools.levels import media, power

CALLER = "connect"


def screenshot(out_dir: Path) -> dict:
    """Spectacle first (KWin's screenshot interface); if it fails, one frame through the ScreenCast
    portal (the mirror's session: KDE asks once which screen)."""
    for f in out_dir.glob("glance-*"):
        f.unlink(missing_ok=True)
    path = out_dir / f"glance-{int(time.time() * 1000)}.jpg"
    why = ""
    exe = shutil.which("spectacle")
    if exe:
        try:
            r = subprocess.run([exe, "--background", "--nonotify", "--fullscreen", "--output", str(path)],
                               capture_output=True, text=True, timeout=20)
            why = r.stderr.strip()[-200:]
        except subprocess.TimeoutExpired:
            why = "Spectacle did not answer"
    if not path.exists() or path.stat().st_size == 0:
        from .helpers import helper_cmd, helper_env
        try:
            r = subprocess.run(helper_cmd("snapshot", "--output", str(path)), capture_output=True, text=True,
                               timeout=90, env=helper_env())
            why = r.stderr.strip()[-200:] or why
        except subprocess.TimeoutExpired:
            why = "the screen-sharing portal did not answer"
    if not path.exists() or path.stat().st_size == 0:
        raise ToolError("the screen could not be captured" + (f": {why}" if why else ""))
    return {"path": str(path), "size": path.stat().st_size}


def open_link(url: str) -> dict:
    if not re.match(r"^https?://[^\s/$.?#][^\s]*$", url or "", re.I) or len(url) > 4000:
        raise ToolError("only web links (http or https) can be opened")
    exe = shutil.which("neox") or shutil.which("xdg-open")
    if not exe:
        raise ToolError("no browser is installed")
    subprocess.Popen([exe, url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    return {"url": url, "browser": os.path.basename(exe)}


def build(svc) -> Registry:
    """`svc` is the running Service (server.py): transfers, the desktop helper, streams."""
    from aira.tools import desktop as D
    reg = Registry(agents=(CALLER,))
    A = CALLER
    arr = {"type": "array", "items": {"type": "string"}, "maxItems": 50, "description": "paths in the home folder"}

    def send_files(paths: list[str], device: str) -> dict:
        from .files import FilesError
        try:
            offers = svc.transfers.offer(device, paths, origin=svc.ctx_origin())
        except FilesError as exc:
            raise ToolError(str(exc)) from exc
        return {"offers": offers, "verified": True}

    def receive_file(name: str, size: str) -> dict:
        return {"folder": str(svc.transfers.inbox), "name": name, "size": size}

    def clipboard_get() -> dict:
        return D.clipboard("get")

    def clipboard_set(text: str) -> dict:
        D.clipboard("set", text)
        got = None
        for _ in range(20):                  # wl-copy hands the text over in the background
            got = D.clipboard("get")["text"]
            if got == text:
                break
            time.sleep(0.1)
        return {"verified": got == text, "chars": len(text)}

    def remote_input(action: str) -> dict:
        if not svc.desktop.send({"op": "input_start" if action == "start" else "input_stop"}):
            raise ToolError("remote input is not available on this PC (no desktop session)")
        return {"state": "asked"}

    def screen_stream(source: str) -> dict:
        return {"source": source}

    reg.add(Tool("send_files", A, "send files from the PC to the phone", {"paths": arr, "device": S("device id")},
                 ["paths", "device"], send_files, frozenset({Risk.SEND_OFF})))
    reg.add(Tool("receive_file", A, "save a file sent by the phone", {"name": S("file name"), "size": S("bytes")},
                 ["name", "size"], receive_file, frozenset({Risk.WRITE})))
    reg.add(Tool("clipboard_get", A, "read the PC's clipboard", {}, [], clipboard_get))
    reg.add(Tool("clipboard_set", A, "put text on the PC's clipboard", {"text": S("text")}, ["text"], clipboard_set,
                 frozenset({Risk.WRITE}), changes_state=True))
    reg.add(Tool("open_link", A, "open a web link in NEOX on the PC", {"url": S("http(s) link")}, ["url"], open_link,
                 frozenset({Risk.SEND_OFF})))
    reg.add(Tool("media", A, "media keys and volume", {
        "action": S("what", enum=["play_pause", "next", "previous", "stop", "volume_up", "volume_down", "mute", "set_volume"]),
        "level": {"type": "integer", "minimum": 0, "maximum": 100}}, ["action"], media, frozenset({Risk.WRITE}),
        changes_state=True))
    reg.add(Tool("power", A, "lock, sleep, restart or shut down the PC",
                 {"action": S("what", enum=["lock", "sleep", "restart", "shutdown"])}, ["action"], power,
                 lambda a: {Risk.WRITE} if a.get("action") == "lock" else {Risk.STOP}, changes_state=True))
    reg.add(Tool("screenshot", A, "a picture of the PC's screen for the phone", {}, [],
                 lambda: screenshot(svc.runtime)))
    reg.add(Tool("remote_input", A, "use the phone as touchpad and keyboard",
                 {"action": S("start or stop", enum=["start", "stop"])}, ["action"], remote_input, frozenset({Risk.WRITE})))
    reg.add(Tool("screen_stream", A, "show the PC's second screen or a mirror on the phone",
                 {"source": S("virtual (second screen) or monitor (mirror)", enum=["virtual", "monitor"])}, ["source"],
                 screen_stream, frozenset({Risk.WRITE})))
    return reg


def describe(tool: str, args: dict, svc=None) -> str:
    if tool == "send_files":
        names = [Path(p).name for p in args.get("paths", [])]
        shown = ", ".join(names[:3]) + (f" and {len(names) - 3} more" if len(names) > 3 else "")
        dev = svc.devices.get(args.get("device", "")) if svc else None
        return f"Send {shown} from the PC to {dev['name'] if dev else 'the phone'}?"
    if tool == "open_link":
        return f"Open {args.get('url', '')[:120]} in NEOX on the PC? NEOX will contact that website."
    if tool == "power":
        a = args.get("action")
        return {"sleep": "Put the PC to sleep?", "restart": "Restart the PC? Anything not saved is lost.",
                "shutdown": "Shut down the PC? Anything not saved is lost."}.get(a, f"{a} the PC?")
    return f"{tool} {args}"
