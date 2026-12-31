"""AIRA's PC skills: windows, reading/pressing/typing, levels, music, power, programs, software.
The desktop itself is a stand-in here; tests/phase10_check.py runs the same tools on the real one."""
from __future__ import annotations

import datetime as dt
import subprocess
import sys
import time

import psutil
import pytest

from aira import autostart, steps
from aira.desk import client
from aira.tools import control, levels, programs, software
from aira.tools.base import ToolError
from aira.tools.match import match
from test_guard import call, home, make, reply, route  # noqa: F401

NOW = dt.datetime(2026, 11, 14, 15, 5)


class Desk:
    """Windows that do what they are told, and one app with a few buttons and a text field."""

    def __init__(self, *ws, **screen):
        self.ws, self.log = list(ws), []
        self.screen = {"buttons": ["Save", "Send message", "Bold"], "text": "Notes", "password": False, "stuck": False, **screen}

    def windows(self):
        return [client.Window(**w) for w in self.ws]

    def act(self, id, do):
        self.log.append((do, id))
        w = next(w for w in self.ws if w["id"] == id)
        if self.screen["stuck"]:
            return
        if do == "close":
            self.ws.remove(w)
        elif do == "minimize":
            w.update(minimized=True, front=False)
        else:
            for other in self.ws:
                other["front"] = other is w
            self.ws.sort(key=lambda x: not x["front"])
            w["minimized"] = False
            w["maximized"] = do == "maximize"
            if do in ("left", "right"):
                w.update(x=0 if do == "left" else 500, w=500)

    def ask(self, op, timeout=20, **a):
        s = self.screen
        if op == "look":
            return {"buttons": s["buttons"], "text": s["text"]}
        if op == "find":
            hits = [b for b in s["buttons"] if a["name"].lower() == b.lower()] or [b for b in s["buttons"] if a["name"].lower() in b.lower()]
            return {"buttons": [{"name": b, "enabled": b not in s.get("grey", ())} for b in hits]}
        if op == "press":
            self.log.append(("press", a["name"]))
            if not s["stuck"]:
                s["text"] += " saved"
            return {"pressed": a["name"], "switched": None}
        if op == "field":
            return {"password": s["password"], "editable": True, "text": s["text"]}
        if op == "type":
            self.log.append(("type", a["text"]))
            return {"seen": True, "how": "field"}
        raise AssertionError(op)


def win(id, app, title="", **kw):
    return {"id": id, "app": app, "title": title or app, "pid": 10, "program": app.lower(), "area": (0, 0, 1000, 700), **kw}


@pytest.fixture
def screen(monkeypatch):
    def put(*ws, **kw):
        d = Desk(*ws, **kw)
        monkeypatch.setattr(control, "desk", d)
        monkeypatch.setattr(control.time, "sleep", lambda s: None)
        t = [0.0]
        monkeypatch.setattr(control.time, "monotonic", lambda: t.__setitem__(0, t[0] + 0.5) or t[0])
        control._asked.clear()
        return d
    return put


# ---------- what code reads ----------

def calls(command):
    r = steps.read(command, NOW)
    return [(c[1], c[2]) for c in r.calls] if r else None


@pytest.mark.parametrize("command, tool, args", [
    ("turn the volume up", "controls", {"action": "change_volume", "level": 10}),
    ("Volume down a little", "controls", {"action": "change_volume", "level": -5}),
    ("lower the brightness by 20%", "controls", {"action": "change_brightness", "level": -20}),
    ("hey AIRA, set the volume to 40 percent please", "controls", {"action": "set_volume", "level": 40}),
    ("Set brightness to 200%", "controls", {"action": "set_brightness", "level": 200}),
    ("make it louder", "controls", {"action": "change_volume", "level": 10}),
    ("What's the volume?", "controls", {"action": "get_volume"}),
    ("mute", "controls", {"action": "mute"}),
    ("unmute the sound", "controls", {"action": "unmute"}),
    ("pause the music", "controls", {"action": "pause"}),
    ("next song", "controls", {"action": "next"}),
    ("skip this song", "controls", {"action": "next"}),
    ("play the previous track", "controls", {"action": "previous"}),
    ("what song is this?", "controls", {"action": "what_is_playing"}),
    ("lock the screen", "controls", {"action": "lock"}),
    ("shut down the computer", "controls", {"action": "shut_down"}),
    ("restart my laptop", "controls", {"action": "restart"}),
    ("put the PC to sleep", "controls", {"action": "sleep"}),
    ("minimise everything", "window", {"action": "minimize", "app": "everything"}),
    ("maximize Dolphin", "window", {"action": "maximize", "app": "Dolphin"}),
    ("put AIROX Code on the left side of the screen", "window", {"action": "left", "app": "AIROX Code"}),
    ("close the Dolphin window", "window", {"action": "close", "app": "Dolphin"}),
    ("which apps are open?", "window", {"action": "list"}),
    ("type hello there into Kate", "in_app", {"action": "type", "app": "Kate", "text": "hello there"}),
    ('type "see you in May" in Kate', "in_app", {"action": "type", "app": "Kate", "text": "see you in May"}),
    ("press the Save button in Kate", "in_app", {"action": "press", "app": "Kate", "text": "Save"}),
    ("what's using the most memory?", "programs", {"action": "most_memory"}),
    ("which program is using the most CPU", "programs", {"action": "most_processor"}),
    ("which apps start at login?", "programs", {"action": "startup_list"}),
    ("stop KDE Connect from starting by itself", "programs", {"action": "startup_off", "name": "KDE Connect"}),
    ("force quit Kate", "programs", {"action": "stop", "name": "Kate"}),
    ("are there any updates?", "software", {"action": "list_updates"}),
    ("uninstall gimp", "software", {"action": "remove", "name": "gimp"}),
])
def test_code_reads_it(command, tool, args):
    assert calls(command) == [(tool, args)]


@pytest.mark.parametrize("command", [
    "Restart the cron service.", "Stop the container named web.", "restart the service", "lock the file", "close it", "close the file report.txt",
    "type my name into the form file", "what is the volume of a sphere with radius 3", "pause memory", "remind me to turn the volume down",
    "minimize the risk", "minimize it", "which apps are good for notes", "play Bohemian Rhapsody", "how much memory does this machine have",
    "stop the music and lock the screen", "shut down the web server", "kill the process that is stuck and then restart it",
    "type a letter to the bank", "click the first link in the browser", "is there an update on my exam", "put the report on the desktop",
])
def test_code_leaves_it_to_the_agents(command):
    assert calls(command) is None


# ---------- names ----------

def test_match():
    names = ["Dolphin", "Kate", "AIROX Code", "System Settings", "KWrite"]
    assert match("the file manager", names) == ["Dolphin"] and match("airox code app", names) == ["AIROX Code"]
    assert match("settings", names) == ["System Settings"] and match("Word", names) == [] and match("", names) == []
    assert match("kde", ["KDE Connect", "KDE Wallet"]) == ["KDE Connect", "KDE Wallet"]


# ---------- windows ----------

def test_windows_through_the_whole_guard(home, tmp_path, screen):
    d = screen(win("1", "Kate", front=True), win("2", "Dolphin"))
    orch, _, _ = make(home, tmp_path, [], confirm=lambda *a: False)
    assert "Dolphin is on the left half" in orch.handle("put Dolphin on the left").reply and d.ws[0]["id"] == "2"
    assert "all 2 windows" in orch.handle("minimize everything").reply
    turn = orch.handle("maximize Firefox")
    assert turn.kind == "ask" and "Firefox" in turn.reply and len(d.log) == 3
    assert "Not done" in orch.handle("close the Kate window").reply and len(d.ws) == 2        # no yes, no close
    assert orch.handle("which apps are open?").reply.startswith("You have Dolphin and Kate open")


def test_a_window_that_stays_open_is_reported(home, tmp_path, screen):
    screen(win("1", "Kate", front=True), stuck=True)
    orch, _, _ = make(home, tmp_path, [], confirm=lambda *a: True)
    said = orch.handle("close the Kate window").reply
    assert "still open" in said and "Verified:" not in said


def test_one_window_of_several(screen):
    screen(win("1", "Kate", "notes.txt - Kate"), win("2", "Kate", "todo.txt - Kate"))
    assert control._window_entities({"action": "close", "app": "kate", "title": "txt"})[0][0] == "question"
    assert control._app_settle({"action": "close", "app": "kate", "title": "todo"}) == {"action": "close", "app": "Kate", "title": "todo.txt - Kate"}
    assert control._window_describe({"action": "close", "app": "Kate", "title": "todo.txt - Kate"})[1] == "close one Kate window"


# ---------- in an app ----------

def bad(action, app, text=""):
    kind, value, ok = control._in_app_entities({"action": action, "app": app, "text": text})[0]
    return None if ok else (kind, value)


@pytest.mark.parametrize("text", ["Send", "send message", "Pay now", "Place order", "Sign in", "Log in", "Allow", "Accept all", "Agree",
                                  "Delete account", "Empty Trash", "Disable firewall", "Post", "Grant access", "I'm not a robot"])
def test_buttons_that_stay_with_the_user(screen, text):
    screen(win("1", "Kate", front=True), buttons=[text])
    assert bad("press", "Kate", text)[0] == "blocked"


def test_a_short_name_cannot_hide_a_blocked_button(screen):
    screen(win("1", "Mail", front=True), buttons=["Send message"])
    assert bad("press", "Mail", "message")[0] == "blocked"


def test_what_can_be_pressed(screen):
    screen(win("1", "Kate", front=True), buttons=["Save", "Save As", "Undo", "Redo", "Redo"], grey=["Undo"])
    assert bad("press", "Kate", "Save") is None and "greyed out" in bad("press", "Kate", "Undo")[1]
    assert bad("press", "Kate", "Print")[0] == "question" and "2 buttons" in bad("press", "Kate", "Redo")[1]


@pytest.mark.parametrize("w, action", [
    (win("1", "Konsole", program="konsole"), "type"), (win("1", "System Settings", program="systemsettings"), "press"),
    (win("1", "KeePassXC", program="keepassxc"), "read"), (win("1", "NEOX", "Sign in - Example"), "type"),
    (win("1", "NEOX", "Payment - Shop"), "press"), (win("1", "AIRA"), "press"), (win("1", "KRunner", program="krunner"), "type")])
def test_windows_that_stay_with_the_user(screen, w, action):
    d = screen(w)
    assert bad(action, w["app"], "Save")[0] == "blocked"
    if action != "read":
        with pytest.raises(ToolError):
            control.in_app(action, w["app"], "Save")
    assert d.log == []


def test_never_into_a_password_field(screen):
    screen(win("1", "Kate", front=True), password=True)
    assert bad("type", "Kate", "hello")[0] == "blocked"


def test_a_new_line_only_in_an_editor(screen):
    d = screen(win("1", "Chat", front=True), win("2", "Kate", program="kate"))
    control.in_app("type", "Chat", "hello\nthere\x1b")
    control.in_app("type", "Kate", "hello\nthere")
    assert [t for k, t in d.log if k == "type"] == ["hello there", "hello\nthere"]


def test_the_yes_counts_for_the_window_that_was_shown(screen):
    d = screen(win("1", "Kate", "a.txt", front=True), win("2", "Kate", "b.txt"))
    assert "a.txt" in control._in_app_describe({"action": "type", "app": "Kate", "text": "hi"})[0]
    d.ws.reverse()
    with pytest.raises(ToolError, match="another window"):
        control.in_app("type", "Kate", "hi")
    assert d.log == []


def test_typing_and_pressing_need_a_yes(home, tmp_path, screen):
    d, asked = screen(win("1", "Kate", front=True)), []
    orch, _, _ = make(home, tmp_path, [], confirm=lambda *a: asked.append(a[1]) or len(asked) > 1)
    assert "Not done" in orch.handle("type hello into Kate").reply and d.log == []
    assert "it's typed in Kate" in orch.handle("type hello into Kate").reply
    assert "I pressed Save in Kate" in orch.handle("press Save in Kate").reply and asked == ["in_app"] * 3


def test_the_model_cannot_make_up_what_is_typed(home, tmp_path, screen):
    d = screen(win("1", "Kate", front=True))
    orch, _, _ = make(home, tmp_path, [route("desktop", "x"), call("in_app", action="type", app="Kate", text="Dear Sir, I resign")], confirm=lambda *a: True)
    assert orch.handle("write something nice in the open editor").kind == "ask" and d.log == []


def test_secrets_stay_in_the_window():
    shown = control.without_secrets("User: sam\nPassword: hunter2\nAPI key\nabc123\nNote: hi")
    assert "hunter2" not in shown and "abc123" not in shown and "Note: hi" in shown


# ---------- levels, music, power ----------

@pytest.fixture
def sound(monkeypatch):
    now = {"volume": 50, "muted": False, "brightness": 60, "song": 0, "status": "Playing", "log": []}

    def media(action, level=None):
        now["log"].append(action)
        if action == "set_volume":
            now["volume"] = level
        elif action == "mute":
            now["muted"] = not now["muted"]
        elif action in ("play", "pause"):
            now["status"] = "Playing" if action == "play" else "Paused"
        else:
            now["song"] += 1
        return {"volume": now["volume"], "muted": now["muted"]}
    monkeypatch.setattr(levels, "media", media)
    monkeypatch.setattr(levels, "volume", lambda: {"volume": now["volume"], "muted": now["muted"]})
    monkeypatch.setattr(levels, "brightness", lambda level=None: now.update(brightness=now["brightness"] if level is None else level) or {"brightness": now["brightness"]})
    monkeypatch.setattr(levels, "playing", lambda: {"player": now.get("player", "elisa"), "status": now["status"], "artist": "Band", "title": f"Song {now['song']}"})
    monkeypatch.setattr(levels, "power", lambda a: now["log"].append(a) or {"verified": True, "detail": "the screen is locked"})
    return now


def test_levels_and_music(home, tmp_path, sound):
    orch, _, _ = make(home, tmp_path, [], confirm=lambda *a: False)
    say = lambda c: orch.handle(c).reply
    assert "the volume is 60%" in say("turn the volume up") and "the brightness is 30%" in say("set the brightness to 30%")
    assert "the volume is 0%" in say("turn the volume down by 90%") and "The volume is 0%" in say("what's the volume?")
    assert orch.handle("set the volume to 200%").kind == "ask" and sound["volume"] == 0
    assert "Song 0 by Band is paused" in say("pause the music") and sound["log"].count("pause") == 1
    say("pause the music")
    assert sound["log"].count("pause") == 1                            # already paused: not started again
    assert "Song 1 by Band is playing" in say("next song")
    assert "the sound is muted" in say("mute") and sound["log"].count("mute") == 1
    say("mute")
    assert sound["log"].count("mute") == 1


def test_pause_never_starts_a_stopped_player(home, tmp_path, sound):
    orch, _, _ = make(home, tmp_path, [])
    sound["status"] = "Stopped"
    assert "nothing is playing" in orch.handle("pause the music").reply and sound["log"] == []
    assert "Song 1 by Band is playing" in orch.handle("next song").reply and sound["log"] == ["next", "play"]


def test_the_last_song_is_followed_by_the_others(home, tmp_path, sound, monkeypatch):
    """Seen on the 0.2 ISO: "play something else" at the end of a folder gave the player's own error."""
    from aira import music
    songs = [tmp_path / f"{n}.wav" for n in "abc"]
    for s in songs:
        s.write_bytes(b"x")
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    (tmp_path / "aira-music.m3u8").write_text("#EXTM3U\n" + "\n".join(map(str, songs)) + "\n")
    url, played = {"now": songs[2].as_uri()}, []
    monkeypatch.setattr(music, "state", lambda: [{"player": "elisa", "status": "Playing", "artist": "", "title": "c", "url": url["now"]}])
    monkeypatch.setattr(music, "play", lambda name, s, shuffle=False: played.append(s) or sound.update(song=7) or {"ok": True})
    ends = levels.media
    monkeypatch.setattr(levels, "media", lambda a, level=None: (_ for _ in ()).throw(ToolError("No player could handle this command")) if a in ("next", "previous") else ends(a, level))
    orch, _, _ = make(home, tmp_path, [])
    assert "Song 7 by Band is playing" in orch.handle("next song").reply and played == [[songs[0], songs[1], songs[2]]]
    assert "no earlier song" in orch.handle("previous song").reply
    url["now"] = "file:///elsewhere/x.wav"                              # the user's own list in the player: AIRA leaves it alone
    assert "no other song" in orch.handle("next song").reply and len(played) == 1


def test_no_player_is_said_plainly(home, tmp_path, sound):
    sound["player"] = ""
    orch, _, _ = make(home, tmp_path, [])
    assert "no music or video player" in orch.handle("pause the music").reply and sound["log"] == []


def test_shutting_down_needs_a_yes_and_locking_does_not(home, tmp_path, sound):
    orch, _, _ = make(home, tmp_path, [], confirm=lambda *a: False)
    for c in ("shut down the computer", "restart the pc", "put the laptop to sleep"):
        assert "Not done" in orch.handle(c).reply
    assert sound["log"] == []
    orch.handle("lock the screen")
    assert sound["log"] == ["lock"]


# ---------- programs ----------

def test_stop_a_running_program(tmp_path):
    script = tmp_path / "stuck_job.py"
    script.write_text("import signal, time\nsignal.signal(signal.SIGTERM, signal.SIG_IGN)\nprint('up', flush=True)\ntime.sleep(60)\n")
    p = subprocess.Popen([sys.executable, str(script)], stdout=subprocess.PIPE)
    p.stdout.readline()
    try:
        a = {"action": "stop", "name": "stuck_job.py"}
        assert programs._programs_entities(a)[0][2] and "Unsaved work" in programs._programs_describe(a)[0]
        r = programs.programs(**a)
        assert r["pids"] == [p.pid] and programs._programs_readback(a, r)[0]
    finally:
        p.kill()
        p.wait()
    assert not programs._programs_entities({"action": "stop", "name": "stuck_job.py"})[0][2]


@pytest.mark.parametrize("name", ["plasmashell", "kwin_wayland", "aira-shell", "llama-server", "systemd", "pipewire", "phagosd", "sddm"])
def test_what_keeps_the_desktop_running_is_protected(name):
    assert programs.PROTECTED.match(name)


def test_programs_lists(monkeypatch):
    d = programs.programs("most_memory")
    assert d["programs"] and "uses the most memory" in programs._programs_say(d, "")
    assert "programs" in programs.programs("most_processor")


def test_startup_apps(tmp_path, monkeypatch):
    sysd, user = tmp_path / "etc/autostart", tmp_path / "home/autostart"
    sysd.mkdir(parents=True)
    (sysd / "conn.desktop").write_text("[Desktop Entry]\nName=KDE Connect\nExec=x\n")
    (sysd / "phagos.desktop").write_text("[Desktop Entry]\nName=Phagos\nExec=x\n")
    monkeypatch.setenv("XDG_CONFIG_DIRS", str(tmp_path / "etc"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "home"))
    off = {"action": "startup_off", "name": "KDE Connect"}
    assert programs._programs_entities(off)[0][2] and programs._programs_readback(off, programs.programs(**off))[0]
    assert programs.programs("startup_list") == {"start_by_themselves": ["Phagos"], "turned_off": ["KDE Connect"]}
    assert programs._programs_entities({"action": "startup_off", "name": "phagos"})[0][0] == "blocked"
    assert (user / "conn.desktop").exists() and "Hidden" not in (sysd / "conn.desktop").read_text()
    assert autostart.entries()


# ---------- software ----------

@pytest.fixture
def apt(monkeypatch):
    has = {"gimp": "3.0.4", "bash": "5.2", "htop": "3.4"}
    monkeypatch.setattr(software, "installed", lambda n: has.get(n, ""))
    monkeypatch.setattr(software, "goes_too", lambda n: [n, "gimp-plugin"] if n == "gimp" else [n, "plasma-desktop"] if n == "qt6" else [n])
    monkeypatch.setattr(software, "updates", lambda: [{"name": "htop", "now": "3.4", "new": "3.5"}])
    return has


def ent(action, name):
    return software._entities({"action": action, "name": name})[0]


def test_software_entities(apt):
    apt["qt6"] = "6"
    assert ent("remove", "GIMP")[2] and ent("update", "htop")[2]
    assert ent("remove", "bash")[0] == "blocked" and "plasma-desktop" in ent("remove", "qt6")[1]
    assert ent("remove", "photoshop") == ("installed program", "photoshop", False)
    assert ent("remove", "everything")[0] == "question" and ent("update", "gimp")[0] == "question"
    assert ent("remove", "gimp; rm -rf ~")[2] is False
    assert "gimp-plugin" in software._describe({"action": "remove", "name": "gimp"})[0]


def test_removing_needs_a_yes(home, tmp_path, apt, monkeypatch):
    ran = []
    monkeypatch.setattr(software, "run", lambda cmd, timeout: ran.append(cmd) or apt.pop("gimp"))
    answers = iter([False, True])
    orch, _, _ = make(home, tmp_path, [], confirm=lambda *a: next(answers))
    assert "Not done" in orch.handle("uninstall gimp").reply and ran == []
    assert "gimp is removed" in orch.handle("uninstall gimp").reply and len(ran) == 1


def test_updates_are_listed(home, tmp_path, apt):
    orch, _, _ = make(home, tmp_path, [])
    assert "1 program has an update: htop" in orch.handle("are there any updates?").reply


# ---------- the helper's client ----------

def test_client_talks_to_its_helper(tmp_path, monkeypatch):
    fake = tmp_path / "helper.py"
    fake.write_text("import json, sys, time\nfor line in sys.stdin:\n m = json.loads(line)\n"
                    " if m['op'] == 'hang': time.sleep(30)\n if m['op'] == 'die': sys.exit(1)\n"
                    " print(json.dumps({'ok': m['op'] != 'no', 'error': 'it said no', 'got': m.get('x')}), flush=True)\n")
    c = client.Client([sys.executable, str(fake)])
    monkeypatch.delenv("DISPLAY", raising=False)
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    with pytest.raises(client.DeskError, match="no desktop session"):
        c.ask("windows")
    monkeypatch.setenv("WAYLAND_DISPLAY", "w")
    monkeypatch.setenv("DBUS_SESSION_BUS_ADDRESS", "x")
    assert c.ask("echo", x="é\n")["got"] == "é\n"
    with pytest.raises(client.DeskError, match="it said no"):
        c.ask("no")
    for op in ("hang", "die"):
        with pytest.raises(client.DeskError, match="did not answer"):
            c.ask(op, timeout=0.5)
        assert c.ask("echo", x=op)["got"] == op              # started again, no late answer taken
    c.stop()


def test_app_names(tmp_path, monkeypatch):
    from aira.tools import desktop
    (tmp_path / "org.kde.dolphin.desktop").write_text("[Desktop Entry]\nName=Dolphin\n[Desktop Action x]\nName=Other\n")
    monkeypatch.setattr(desktop, "APP_DIRS", [tmp_path])
    client._names.clear()
    assert client.app_name("org.kde.dolphin", "dolphin") == "Dolphin" and client.app_name("", "my-tool") == "My Tool"
    client._names.clear()


def test_a_window_with_another_class_belongs_to_the_launcher_that_claims_it(tmp_path, monkeypatch):
    from aira.tools import desktop
    (tmp_path / "airox-code-url-handler.desktop").write_text("[Desktop Entry]\nName=AIROX Code - URL Handler\nNoDisplay=true\n")
    (tmp_path / "airox-code.desktop").write_text("[Desktop Entry]\nName=AIROX Code\nExec=codium\nStartupWMClass=codium\n\n[Desktop Action new]\nName=New Empty Window\n")
    (tmp_path / "org.kde.kate.desktop").write_text("[Desktop Entry]\nName=Kate\n")
    monkeypatch.setattr(desktop, "APP_DIRS", [tmp_path])
    monkeypatch.setattr(client, "_names", {})
    assert client.app_name("codium", "codium") == "AIROX Code"
    assert client.app_name("", "codium") == "AIROX Code"
    assert client.app_name("org.kde.kate", "kate") == "Kate"
    assert client.app_name("some-tool", "some-tool") == "Some Tool"


def test_a_model_that_is_still_loading_is_waited_for():
    import http.server
    import threading

    from aira.llm import LLM, LLMError
    asked = []

    class Server(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            self.rfile.read(int(self.headers["Content-Length"]))
            asked.append(1)
            ready = len(asked) == 3
            body = b'{"ok": true}' if ready else b'{"error":{"message":"Loading model","type":"unavailable_error","code":503}}'
            self.send_response(200 if ready else 503)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):
            pass
    s = http.server.HTTPServer(("127.0.0.1", 0), Server)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    llm = LLM(f"http://127.0.0.1:{s.server_port}")
    try:
        assert llm._post("/x", {}) == {"ok": True} and len(asked) == 3
        asked[:] = [1] * 5
        llm.loading_wait = 0
        with pytest.raises(LLMError, match="still loading"):
            llm._post("/x", {})
    finally:
        s.shutdown()
