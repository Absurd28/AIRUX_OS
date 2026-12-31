#!/usr/bin/env python3
"""The app people download, used like a person would: the shrunk release build of AIROX Connect against AIRUX in QEMU. Run as root in WSL.

    connect_release_check.py <the release APK> [--boot]      --boot starts the ISO; without it, the VM of tests/connect_check.py

tests/connect_check.py tests the debug build from the inside. A release build is shrunk (R8), which can break what the debug
build does, so this one touches nothing inside: it only taps, types and reads the screen (uiautomator), and answers at the PC.
Pass needs every line, the same process from start to end, and no crash in the phone's log.
"""
from __future__ import annotations

import os
import re
import shlex
import sys
import threading
import time
from pathlib import Path
from xml.etree import ElementTree

sys.path.insert(0, str(Path(__file__).resolve().parent))
import connect_check as cc  # noqa: E402

APP = "org.airux.connect"
failed: list[str] = []
only = os.environ.get("ONLY", "").split()           # a quick look at some steps, by their first word


def screen() -> list[dict]:
    for _ in range(4):
        cc.adb("shell", "uiautomator", "dump", "/data/local/tmp/ui.xml")
        text = cc.adb("exec-out", "cat", "/data/local/tmp/ui.xml")
        try:
            return [dict(n.attrib) for n in ElementTree.fromstring(text.strip()).iter("node")]
        except ElementTree.ParseError:
            time.sleep(1)
    return []


def find(tag: str = "", text: str = "", seconds: float = 30) -> dict | None:
    end = time.time() + seconds
    while True:
        for n in screen():
            if (tag and n.get("resource-id", "").split("/")[-1] == tag) or (text and re.search(text, n.get("text") or n.get("content-desc", ""))):
                return n
        if time.time() > end:
            return None
        time.sleep(0.5)


def tap(tag: str = "", text: str = "", seconds: float = 30) -> None:
    n = find(tag, text, seconds)
    if n is None:
        raise RuntimeError(f"no '{tag or text}' on the phone's screen")
    x0, y0, x1, y1 = map(int, re.findall(r"\d+", n["bounds"]))
    cc.adb("shell", "input", "tap", str((x0 + x1) // 2), str((y0 + y1) // 2))
    time.sleep(1)


def step(name: str, fn) -> None:
    try:
        said = fn()
        print(f"PASS {name}: {said}", flush=True)
    except Exception as exc:
        failed.append(name)
        cc.phone_shot("release-" + name.split()[0])
        print(f"FAIL {name}: {exc}", flush=True)


def need(got, why: str):
    if not got:
        raise RuntimeError(why)
    return got


def start(*args: str) -> None:
    cc.adb("shell", "am", "start", *args)


def pid() -> str:
    return cc.adb("shell", "pidof", APP).strip()


def keyboard() -> int:
    """Where the phone's keyboard begins, in pixels from the top; 0 when it is closed."""
    m = re.search(r"type=ime[^\n]*?frame=\[\d+,(\d+)\]\[\d+,\d+\][^\n]*?visible=true", cc.adb("shell", "dumpsys", "window", "InputMethod")
                  + cc.adb("shell", "dumpsys", "window", "displays"))
    return int(m.group(1)) if m else 0


def say(words: str) -> None:
    tap("sayText")
    time.sleep(1)
    top = need(keyboard(), "the keyboard did not open")
    cc.adb("shell", "input", "text", shlex.quote(words.replace(" ", "%s")))
    time.sleep(1)
    for tag in ("sayText", "send"):
        n = need(find(tag, seconds=5), f"no '{tag}' while typing")
        low = int(re.findall(r"\d+", n["bounds"])[3])
        need(low <= top, f"the keyboard (from {top}) covers '{tag}' (down to {low})")
    cc.phone_shot("release-typing")
    tap("send")
    if keyboard():
        cc.adb("shell", "input", "keyevent", "4")
        time.sleep(1)


def camera() -> str:
    was = pid()
    tap("scan")
    time.sleep(6)
    need(pid() == was, "the app closed when the camera opened")
    if "CAMERA=none" in sys.argv:                       # the emulator without a camera: a phone whose camera is broken or busy
        return need(find("pairError"), "nothing is said about the missing camera")["text"]
    need(find(text="Point the camera"), "no camera view")
    tap(text="^Cancel$")
    time.sleep(3)
    need(find("scan") and pid() == was, "the app closed when the camera was left")
    return "the code scanner opens and closes"


def pair() -> str:
    for d in cc.local("enable", on=True).get("devices", []):
        cc.local("revoke", id=d["id"])
    uri = re.sub(r"h=[^&]+", "h=10.0.2.2", cc.local("pair_start")["uri"])
    start("-a", "android.intent.action.VIEW", "-d", shlex.quote(uri), APP)
    for _ in range(120):
        reqs = cc.local("state").get("pairing", {}).get("requests", [])
        if reqs:
            cc.local("approve", id=reqs[0]["id"], yes=True)
            break
        time.sleep(0.5)
    need(find("pcName", seconds=60), "the main screen did not come")
    return need(find(text="^Connected", seconds=60), "not connected")["text"]


def aira() -> str:
    tap("tab_aira")
    say("How much free disk space do I have in my home folder")
    return need(find("airaReply", seconds=240), "no reply from AIRA")["text"][:110]


def delete() -> str:
    cc.user("echo x > ~/Documents/release-delete-me.txt")
    say("Delete the file ~/Documents/release-delete-me.txt")
    asked = need(find("confirmText", seconds=240), "no question on the phone")["text"]
    tap("confirmYes")
    time.sleep(3)
    cc.adb("shell", "input", "text", cc.PIN)
    cc.adb("shell", "input", "keyevent", "66")
    for _ in range(90):
        if "gone" in cc.user("test -e ~/Documents/release-delete-me.txt && echo there || echo gone"):
            return f"asked \"{asked[:80]}\", took the screen lock, and the file is gone"
        time.sleep(1)
    raise RuntimeError("the file is still there")


def lists() -> str:
    tap("skills")
    n = need(find("skill"), "no skills listed")["text"]
    cc.adb("shell", "input", "keyevent", "4")
    time.sleep(1)
    return f"the list of skills opens (\"{n[:50]}\")"


def tasks() -> str:
    tap("tab_tasks")
    need(find("procList"), "no process list")
    need(any(n.get("resource-id", "").startswith("group_") for n in screen()), "the process list is empty")
    tap("tasks_Performance")
    need(find("perf"), "no performance view")
    return "processes and performance"


def files() -> str:
    cc.user("mkdir -p ~/Pictures; rm -f ~/Pictures/*; head -c 400000 /dev/urandom > ~/Pictures/release.jpg")
    want = cc.user("sha256sum ~/Pictures/release.jpg | cut -c1-64").strip()
    cc.adb("shell", "rm", "-rf", "'/sdcard/Download/AIROX Connect'")
    tap("tab_files")
    tap("file_Pictures")
    tap("file_release.jpg")
    if find("confirmYes", seconds=15):
        tap("confirmYes")
    for _ in range(60):
        got = cc.adb("shell", "sha256sum '/sdcard/Download/AIROX Connect/release.jpg' 2>/dev/null").split(" ")[0].strip()
        if got == want:
            return f"a file from the PC arrives whole ({got[:12]}...)"
        time.sleep(1)
    raise RuntimeError(f"the file did not arrive ({got[:12]} instead of {want[:12]})")


def send() -> str:
    cc.adb("shell", "head -c 300000 /dev/urandom > /sdcard/Download/to-pc.bin")
    want = cc.adb("shell", "sha256sum", "/sdcard/Download/to-pc.bin").split(" ")[0]
    cc.user("rm -f ~/Downloads/'AIROX Connect'/to-pc*")
    tap("sendToPc")
    if not find(text="^to-pc.bin$", seconds=5):            # Android's own file picker, opened at "Recent"
        tap(text="^Show roots$")
        tap(text="^Downloads$")
    tap(text="^to-pc.bin$")
    for _ in range(60):
        if want in cc.user("sha256sum ~/Downloads/'AIROX Connect'/to-pc.bin 2>/dev/null"):
            return f"a file from the phone arrives whole ({want[:12]}...)"
        time.sleep(1)
    raise RuntimeError("the file did not reach the PC")


def share() -> str:
    start("-n", f"{APP}/.ui.ShareActivity", "-a", "android.intent.action.SEND", "-t", "text/plain",
          "--es", "android.intent.extra.TEXT", "shared4321")
    tap(text="^Copy to PC$")
    for _ in range(20):
        if "shared4321" in cc.user("wl-paste --no-newline 2>/dev/null"):
            start("-n", f"{APP}/.ui.MainActivity")
            return "text shared from another app is on the PC's clipboard"
        time.sleep(1)
    raise RuntimeError("the shared text did not reach the PC")


def pages() -> str:
    tap("tab_more")
    for page, shows in (("clip", "Clipboard & links"), ("pad", "Touchpad & media"), ("power", "Shut down"), ("settings", "Settings")):
        tap("more_" + page)
        need(find(text=f"^{shows}$", seconds=8) and not find("more_" + page, seconds=0), f"the {page} page did not open")
        cc.adb("shell", "input", "keyevent", "4")
        time.sleep(1)
    tap("more_screen")
    tap("glance")
    need(find("glanceImage", seconds=40), "no picture of the PC's screen")
    return "clipboard, touchpad, power and settings open; the glance shows the PC"


def second_screen() -> str:
    threading.Thread(target=cc.react, args=("second_screen",), daemon=True).start()
    tap("secondScreen")
    for _ in range(100):
        if "Virtual-virtual" in cc.user("kscreen-doctor -o 2>/dev/null"):
            break
        time.sleep(1)
    time.sleep(15)
    cc.phone_shot("release-second-screen")
    log = [ln for ln in cc.adb("logcat", "-d", "-s", "AIROXStream:I").splitlines() if "AIROXStream" in ln]
    need("Virtual-virtual" in cc.user("kscreen-doctor -o 2>/dev/null"), "no new display on the PC")
    need(re.search(r"topResumedActivity.*StreamActivity", cc.adb("shell", "dumpsys", "activity", "activities")), "the second screen closed")
    cc.adb("shell", "input", "keyevent", "4")
    return "runs; last log line: " + (log[-1].split(": ", 1)[-1][:120] if log else "none")


def main() -> int:
    apk = Path(sys.argv[1])
    if "--boot" in sys.argv:
        cc.vm.stop(cc.D)
        time.sleep(2)
        for f in ("connect.qcow2", "OVMF_VARS.fd", "audio.wav"):
            (cc.D / f).unlink(missing_ok=True)
        cc.vm.start(cc.D, cc.p8.ISO, cc.D / "connect.qcow2", "cd", mem=int(os.environ.get("AIRUX_VM_MEM", "6656")))
        print(f"{cc.p8.ISO.name} booted; guest agent after {cc.p8.wait_agent():.0f}s", flush=True)
    for _ in range(90):
        cc.env = cc.dc.session_env()
        if cc.env:
            break
        time.sleep(5)
    if "--boot" in sys.argv:
        for rule in ("tcp::8766-:8766", "tcp::8768-:8768"):
            cc.vm.qmp(cc.D).cmd("human-monitor-command", **{"command-line": f"hostfwd_add n0 {rule}"})
        time.sleep(30)
    cc.adb("uninstall", APP + ".test")
    cc.adb("uninstall", APP)
    cc.adb("install", cc.winpath(apk), timeout=300, check_rc=True)
    for perm in ("POST_NOTIFICATIONS", "RECORD_AUDIO", "CAMERA"):
        cc.adb("shell", "pm", "grant", APP, f"android.permission.{perm}")
    print(re.search(r"versionName=\S+", cc.adb("shell", "dumpsys", "package", APP)).group(0), "| debuggable:",
          "DEBUGGABLE" in cc.adb("shell", "dumpsys", "package", APP), flush=True)
    cc.adb("shell", "locksettings", "set-pin", cc.PIN)
    cc.adb("shell", "svc", "power", "stayon", "true")
    cc.adb("shell", "input", "keyevent", "KEYCODE_WAKEUP")
    cc.adb("shell", "settings", "put", "secure", "stylus_handwriting_enabled", "0")      # else a fresh emulator shows Android's stylus lesson over the app
    cc.adb("logcat", "-b", "all", "-c")
    start("-n", f"{APP}/.ui.MainActivity")
    time.sleep(4)
    first = pid()
    for name, fn in (("camera", camera), ("pair", pair), ("aira", aira), ("skills", lists), ("delete with the screen lock", delete),
                     ("tasks", tasks), ("files to the phone", files), ("send to the PC", send), ("share", share), ("pages", pages),
                     ("second screen", second_screen)):
        if not only or name.split()[0] in only:
            step(name, fn)
    cc.adb("shell", "locksettings", "clear", "--old", cc.PIN)
    crash = [ln for ln in cc.adb("logcat", "-d", "-b", "crash").splitlines() if ln.strip() and "beginning of" not in ln]

    def alive() -> str:
        need(first and pid() == first and not any(APP in ln for ln in crash), f"it was process {first}, now {pid() or 'none'}:\n" + "\n".join(crash[:25]))
        return "the same process from start to end, nothing in the crash log"
    step("no crash", alive)
    print(f"\n=== AIROX Connect release build: {'PASS' if not failed else 'FAIL ' + ', '.join(failed)}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
