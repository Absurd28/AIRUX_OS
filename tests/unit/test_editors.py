"""What is said about AIROX Code, VS Code, Antigravity and Android Studio, and what is refused (phase 10, step 6). No app is started here."""
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from aira import editors, projects
from aira.claude_code import Claude
from aira.coding import Coding, _count
from aira.editors import Editors
from aira.projects import Builder
from aira.tools.base import Registry
from aira.tools.code import register
from aira.talk import Talk
from test_code import git, shop  # noqa: F401
from test_guard import home  # noqa: F401

APP = {"x": "airox", "v": "vscode", "g": "antigravity", "s": "studio"}


def o(app, project="", file="", line=0, action="open"):
    return ("editor", {"action": action, "app": APP[app], "project": project, "file": file, "line": line})


def ask(app, project, words):
    return ("editor", {"action": "ask", "app": APP[app], "project": project, "words": words})


def do(action, name):
    return ("project", {"action": action, "name": name})


# a sentence -> what is read. Each one is read by itself, without anything said before it
CODE = [
    ("Open LampShop in VS Code.", o("v", "LampShop")),
    ("Hey, can you open the lamp shop project in Visual Studio Code?", o("v", "LampShop")),
    ("Open Star Map in Antigravity.", o("g", "Star Map")),
    ("Open star map with anti gravity please", o("g", "Star Map")),
    ("Open VS Code with LampShop.", o("v", "LampShop")),
    ("Launch Antigravity in LampShop", o("g", "LampShop")),
    ("Open Night Bus in Android Studio.", o("s", "NightBus")),
    ("Open my app in Android Studio.", o("s", "NightBus")),
    ("Open lamp.py in LampShop in VS Code.", o("v", "LampShop", "lamp.py")),
    ("Open lamp.py from LampShop at line 20 in VS Code.", o("v", "LampShop", "lamp.py", 20)),
    ("Open lamp dot py from lamp shop in Antigravity at line twenty.", o("g", "LampShop", "lamp.py", 20)),
    ("Open orbit.py at line one hundred and five in VS Code", o("v", "Star Map", "orbit.py", 105)),
    ("Open orbit.py at line 7.", o("x", "Star Map", "orbit.py", 7)),
    ("Open main activity dot kt in Android Studio", o("s", "NightBus", "app/src/main/MainActivity.kt")),
    ("Show me the readme of LampShop in VS Code", o("v", "LampShop", "README.md")),
    ("Open lamp.py in VS Code.", o("v", "", "lamp.py")),                                   # in two projects: asked
    ("Open ghost.py in VS Code.", o("v", "", "ghost.py")),                                 # nowhere: said
    ("Open the kettle project in VS Code", o("v")),                                        # none of the projects: asked
    ("Show me what changed in lamp.py in LampShop in VS Code.", o("v", "LampShop", "lamp.py", 0, "compare")),
    ("Compare orbit.py with the last commit in Antigravity.", o("g", "Star Map", "orbit.py", 0, "compare")),
    ("Show me the changes of LampShop in VS Code", o("v", "LampShop", "", 0, "compare")),
    ("Ask Copilot to explain LampShop.", ask("v", "LampShop", "explain LampShop.")),
    ("Ask Copilot to add a test to LampShop", ask("v", "LampShop", "add a test to LampShop")),
    ("Tell co-pilot to rename the button in Star Map", ask("v", "Star Map", "rename the button in Star Map")),
    ("Ask Antigravity to fix the login button in LampShop.", ask("g", "LampShop", "fix the login button in LampShop.")),
    ("Can you ask anti-gravity what orbit.py in Star Map does?", ask("g", "Star Map", "what orbit.py in Star Map does?")),
    ("Let Antigravity write a readme for Star Map", ask("g", "Star Map", "write a readme for Star Map")),
    ("Ask VS Code to clean up lamp.py in LampShop", ask("v", "LampShop", "clean up lamp.py in LampShop")),
    ("Ask the AI in VS Code to add comments to LampShop", ask("v", "LampShop", "add comments to LampShop")),
    ("Use Copilot in LampShop", ask("v", "LampShop", "")),
    ("Ask Copilot to fix the bug", ask("v", "", "fix the bug")),
    ("Ask Android Studio to fix the crash in Night Bus", ask("s", "NightBus", "fix the crash in Night Bus")),
    ("Use VS Code to open LampShop", o("v", "LampShop")),
    ("Build the app.", do("build", "NightBus")),
    ("Build Night Bus.", do("build", "NightBus")),
    ("Can you compile my Android app please?", do("build", "NightBus")),
    ("Build LampShop", do("build", "LampShop")),                                           # not Android: said
    ("Run the app's tests.", do("test_app", "NightBus")),
    ("Run the Android tests of Night Bus", do("test_app", "NightBus")),
    ("How is the build going?", do("build_status", "-")),
]
OURS = [
    ("Open LampShop in AIROX Code.", o("x", "LampShop")),
    ("Open lamp shop in the editor", o("x", "LampShop")),
    ("Can you open Star Map in Airox Code please", o("x", "Star Map")),
    ("Open lamp.py from LampShop at line 20 in AIROX Code.", o("x", "LampShop", "lamp.py", 20)),
    ("Show me what changed in lamp.py in LampShop in the code editor", o("x", "LampShop", "lamp.py", 0, "compare")),
]
EVERYDAY = ["Open my studio photos.", "Open VS Code.", "Close Antigravity.", "Tell me about anti gravity.", "Is antigravity possible?", "Build me a playlist for the gym.", "Open AIROX Code", "Close the editor", "Open ~/projects/demo in the editor", "Build a house in Minecraft with me",
            "How do I build muscle?", "Open the co-pilot seat picture", "Let VS Code start with the computer", "Update VS Code", "Tell VS Code to close", "Search the web for Android Studio tips", "What changed in the world today?",
            "Compare these two phones", "Get Antigravity to the front", "Open Chrome and put it on the left", "Write a note about my app idea", "Stop the music", "Who was the co-pilot of Apollo 11?"]


@pytest.fixture
def three(shop, home):
    git(shop.parent / "Star Map", "rm", "-q", "tests/test_lamp.py")
    (shop.parent / "Star Map" / "orbit.py").write_text("SPEED = 1\n")
    (shop / "README.md").write_text("# LampShop\n")
    bus = home / "Desktop" / "NightBus"
    for f in ("gradle/wrapper/gradle-wrapper.jar", "settings.gradle.kts", "app/src/main/MainActivity.kt"):
        (bus / f).parent.mkdir(parents=True, exist_ok=True)
        (bus / f).write_text('rootProject.name = "Night Bus"\n')
    git(bus, "init", "-q", "-b", "main")
    for p in (shop, shop.parent / "Star Map", bus):
        git(p, "add", "-A")
        git(p, "commit", "-qm", "second")
    projects.forget_seen()
    return shop


def coding():
    return Coding(Claude(lambda *a: False), Editors(Path("unused")), Builder())


def test_the_sentences(three):
    wrong = {}
    for said, (tool, args) in CODE + OURS:
        got = coding().read(said)
        if got != {"tool": tool, "args": args}:
            wrong[said] = got
    wrong |= {s: g for s in EVERYDAY if (g := coding().read(s)) is not None}
    assert not wrong


def test_heard_wrong(three):
    for said in ("Ask GoPilot to explain Lamp Shop.", "Ask Google Pilot to explain Lamp Shop.", "Tell GoBilot to explain Lamp Shop."):
        assert coding().read(said)["args"] == ask("v", "LampShop", "explain Lamp Shop.")[1]
    assert coding().read("Ask Google about pilots") is None and coding().read("Tell me about Google Pilot") is None


def test_numbers():
    assert [_count(x) for x in ("20", "twenty", "forty two", "one hundred and five", "two hundred", "hundred")] == [20, 20, 42, 105, 200, 100]


def test_asked_and_filled(three):
    c = coding()
    assert c.read("Open lamp.py in VS Code")["args"]["project"] == ""
    assert c.read("The one in Star Map")["args"] == o("v", "Star Map", "lamp.py")[1]
    assert c.read("Ask Copilot to fix the bug")["args"]["project"] == "Star Map"           # the project of a moment ago
    c = coding()
    c.read("Use Copilot in LampShop")
    assert c.read("Add a test for the total")["args"] == ask("v", "LampShop", "Add a test for the total")[1]


# ------------------------------------------------------------ the tool
@pytest.fixture
def tool(three, monkeypatch, tmp_path):
    svc = SimpleNamespace()
    svc.claude, svc.editors, svc.builder = Claude(lambda *a: False), Editors(tmp_path / "compare"), Builder()
    svc.ran = []
    monkeypatch.setattr(editors, "start_of", lambda key: ["app"])
    monkeypatch.setattr(editors, "run", lambda key, args, cwd: svc.ran.append((key, args, cwd.name)) or True)
    monkeypatch.setattr(editors, "wait_for", lambda *a, **k: True)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "roaming"))
    reg = Registry()
    register(reg, svc, Talk())
    return SimpleNamespace(t=reg.get("editor"), p=reg.get("project"), svc=svc, shop=three, tmp=tmp_path)


def why(t, args):
    return " ".join(v for _, v, ok in t.entities(dict(args)) if not ok)


def test_refusals(tool, home):
    good = ask("v", "LampShop", "add a test")[1]
    assert why(tool.t, good) == ""
    for words, part in (("my password is hunter22", "password"), ("call 9876543210 about it", "phone")):
        assert part in why(tool.t, good | {"words": words}), words
    (tool.shop / "lamp.py").write_text("x = 1\n")
    assert "commit first" in why(tool.t, good)
    git(tool.shop, "commit", "-qam", "x")
    settings = tool.tmp / "roaming" / "Code" / "User" / "settings.json"
    settings.parent.mkdir(parents=True)
    for line in ('"chat.tools.global.autoApprove": true', '"chat.permissions.default": "autopilot"', '"chat.permissions.default" : "bypassApprovals"'):
        settings.write_text("{\n  " + line + "\n}")
        assert "without asking" in why(tool.t, good), line
    settings.write_text('{"chat.permissions.default": "default", "chat.tools.global.autoApprove": false}')
    assert why(tool.t, good) == ""
    assert "no prompt from outside" in why(tool.t, ask("s", "NightBus", "fix it")[1])
    assert "no prompt from outside" in why(tool.t, good | {"app": "airox"})
    assert tool.svc.ran == []


def test_a_wrong_window_gets_nothing(tool, monkeypatch):
    monkeypatch.setattr(editors, "wait_for", lambda *a, **k: False)
    with pytest.raises(Exception, match="sent nothing"):
        tool.t.handler(**ask("v", "LampShop", "add a test")[1])
    assert [a for _, a, _ in tool.svc.ran] == [[str(tool.shop)]] and tool.svc.editors.last is None


def test_a_prompt_and_what_changed(tool):
    tool.t.handler(**ask("g", "LampShop", "--yolo add a test & del *")[1])
    key, args, cwd = tool.svc.ran[-1]
    assert (key, cwd, args[:3]) == ("antigravity", "LampShop", ["chat", "--mode", "agent"]) and args[3].startswith("yolo add a test & del *") and len(args) == 4
    assert "hasn't changed any file" in tool.t.handler(action="changed")["line"]
    (tool.shop / "lamp.py").write_text("x = 2\n")
    assert "has changed 1 file: lamp.py, in LampShop" in tool.t.handler(action="changed")["line"]
    tool.t.handler(**ask("v", "Star Map", "explain orbit.py")[1])
    assert tool.svc.ran[-1][1][2] == "ask"
    card, spoken = tool.t.describe(ask("g", "Star Map", "add a test")[1])
    assert "can't stop single actions" in card and "approval settings" in card and "can't stop" in spoken


def test_an_app_that_has_not_confirmed(tool, monkeypatch):
    monkeypatch.setattr(editors, "run", lambda key, args, cwd: args[0] != "chat")
    a = ask("v", "LampShop", "add a test")[1]
    ok, said = tool.t.readback(a, tool.t.handler(**a))
    assert ok and "hasn't confirmed it yet" in said and tool.svc.editors.last.words == "add a test"


def test_a_password_file_is_on_the_card(tool):
    (tool.shop / ".gitignore").write_text(".env\n")
    (tool.shop / ".env").write_text("KEY=1\n")
    assert "could read it" in tool.t.describe(ask("v", "LampShop", "add a test")[1])[0]


def test_files(tool):
    assert "no ghost.py in LampShop" in why(tool.t, o("v", "LampShop", "ghost.py")[1])
    assert "Which project" in why(tool.t, o("v", "", "lamp.py")[1])
    assert "same as in the last commit" in why(tool.t, o("v", "LampShop", "lamp.py", 0, "compare")[1])
    (tool.shop / "lamp.py").write_text("new = 1\n")
    a = o("v", "LampShop", "", 0, "compare")[1]
    assert why(tool.t, a) == "" and tool.t.handler(**(a | {"file": "lamp.py"}))["seen"]
    old = Path(tool.svc.ran[-1][1][2])
    assert "return a - b" in old.read_text() and tool.svc.ran[-1][1][3] == str(tool.shop / "lamp.py")
    tool.t.handler(**o("v", "LampShop", "lamp.py", 12)[1])
    assert tool.svc.ran[-1][1] == [str(tool.shop), "--goto", f"{tool.shop / 'lamp.py'}:12"]


def test_only_a_real_yes_counts():
    from aira.approval import HANDS_FREE
    assert not {"editor", "project", "claude_code"} & set(HANDS_FREE)


def test_risk(tool):
    needs = lambda t, a: t.needs_confirmation(a)
    assert needs(tool.t, {"action": "ask"}) and not needs(tool.t, {"action": "open"}) and not needs(tool.t, {"action": "changed"})
    assert needs(tool.p, {"action": "build"}) and needs(tool.p, {"action": "test_app"}) and not needs(tool.p, {"action": "build_status"})


# ------------------------------------------------------------ building
def test_build_refusals(tool):
    assert "isn't an Android project" in why(tool.p, {"action": "build", "name": "LampShop"})
    assert "haven't built" in why(tool.p, {"action": "build_status", "name": "-"})
    assert "NightBus" in why(tool.p, {"action": "build", "name": ""})
    assert why(tool.p, {"action": "build", "name": "NightBus"}) == ""
    tool.svc.builder.state, tool.svc.builder.name = "working", "NightBus"
    assert "one at a time" in why(tool.p, {"action": "build", "name": "NightBus"})


def test_first_error():
    e = projects.first_error
    assert e("> Task :app:compileDebugKotlin FAILED\ne: file:///C:/x/Night%20Bus/app/src/Main.kt:12:5 Unresolved reference 'foo'.\ne: other") == "Main.kt, line 12: Unresolved reference 'foo'."
    assert e("/x/Main.java:7: error: ';' expected\n") == "Main.java, line 7: ';' expected"
    assert e("com.x.TotalTest > adds two numbers FAILED\n    java.lang.AssertionError") == "the test adds two numbers in TotalTest failed"
    deep = "* What went wrong:\nExecution failed for task ':app:x'.\n> Could not resolve all files.\n   > Could not download junit-4.13.2.jar (junit:junit:4.13.2): No cached version available for offline mode\n\n* Try:\n> Run with"
    assert e(deep) == "junit-4.13.2.jar is missing and could not be downloaded" and projects.told("To honour the JVM x\n" + deep)[0] == "* What went wrong:" and len(projects.told(deep)) == 4
    assert e("* What went wrong:\nExecution failed for task ':app:x'.\n> A failure occurred\n   > resource string/app not found.\n\n* Try:\n> Run") == "Execution failed for task ':app:x'. resource string/app not found."
    assert e("* What went wrong:\nSDK location not found.\n\n* Try:") == "SDK location not found."


def test_the_window_with_the_project_is_found(three, monkeypatch):
    W = lambda title, program, front=False: SimpleNamespace(id=title, title=title, program=program, front=front)  # noqa: E731
    seen = [W("lamp.py - Star Map - AIROX Code", "codium"), W("● lamp.py - LampShop - AIROX Code", "codium"), W("lamp.py - LampShop - Kate", "kate"), W("LampShop – Main.kt", "java", True)]
    monkeypatch.setattr(editors, "windows", lambda: seen)
    done = []
    monkeypatch.setattr(editors, "desk", SimpleNamespace(act=lambda id, do: done.append((id, do))))
    assert editors.wait_for("airox", three, "lamp.py", 1) and done == [("● lamp.py - LampShop - AIROX Code", "front")]
    assert editors.window("studio", three) is seen[3] and editors.window("vscode", three) is None and editors.window("airox", three, "orbit.py") is None


def test_an_app_that_is_missing(tool, monkeypatch):
    monkeypatch.setattr(editors, "start_of", lambda key: ["app"] if key == "airox" else None)
    assert "in AIROX Code instead" in why(tool.t, o("v", "LampShop")[1])
    assert "Antigravity isn't installed" in why(tool.t, o("g", "LampShop")[1]) and why(tool.t, o("x", "LampShop")[1]) == ""


def test_quiet_files_are_reported_once(tool, monkeypatch):
    monkeypatch.setattr(editors, "QUIET", 0.05)
    told, done = [], threading.Event()
    e = Editors(tool.tmp / "c")
    e.tell = lambda t: (told.append(t), done.set())
    e.last = editors.Chat(editors.APPS["vscode"], tool.shop, "add", projects.snapshot(tool.shop), False)
    (tool.shop / "lamp.py").write_text("y = 3\n")
    threading.Thread(target=e._watch, args=(e.last, 0.05), daemon=True).start()
    assert done.wait(20)
    time.sleep(0.3)
    assert len(told) == 1 and "lamp.py" in told[0] and "look in its window" in told[0]
