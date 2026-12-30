"""Desktop agent: the windows of open apps, and reading, pressing and typing in them.

Closing, pressing and typing need the user's yes every time. NEVER and OFF_LIMITS are refused even with one:
paying, sending, signing in, giving a permission and changing security stay the user's own to press.
"""
from __future__ import annotations

import re
import time

from ..desk.client import DeskError, Window, desk
from .base import Registry, Risk, S, Tool, ToolError, truncate
from .match import and_, match, which

AGENT = "desktop"
ACTIONS = ["list", "switch_to", "minimize", "maximize", "restore", "left", "right", "close"]
EVERY = re.compile(r"^\W*(?:everything|all(?: (?:the |my |open )?(?:windows|apps))?|every (?:window|app)|the desktop)\W*$", re.I)
NEVER = re.compile(
    r"\b(?:pay|pays|payment|buy|purchase|(?:place|confirm|complete|submit) (?:your |the |my )?order|order now|check ?out|subscribe|donate|"
    r"transfer|withdraw|bid|trade|send|resend|post|publish|tweet|repost|reply|reply all|share|submit|forward|"
    r"sign ?(?:in|up|on)|log ?(?:in|on)|register|create (?:an? )?(?:\w+ )?account|continue with \w+|verify|authenticate|"
    r"allow\w*|accept\w*|agree\w*|grant\w*|authori[sz]e\w*|approve\w*|permit\w*|trust\w*|consent\w*|unblock|"
    r"delete (?:forever|permanently|account|all)|empty (?:trash|(?:recycle )?bin)|format|factory reset)\b"
    r"|\b(?:turn off|disable|stop|pause)\b.*\b(?:protection|security|firewall|antivirus|shield|updates?|encryption)\b"
    r"|\bnot a robot\b|\bcaptcha\b", re.I)
RISKY_TITLE = re.compile(r"\b(?:payment|checkout|net ?banking|bank(?:ing)?|upi|wallet|sign ?in|log ?in|password|passkey|captcha|otp|"
                         r"two-factor|2fa|authentication required|credential)\b", re.I)
OFF_LIMITS = {"systemsettings": "the system settings", "polkit-kde-authentication-agent-1": "the administrator question",
              "kwalletmanager5": "the password store", "kwalletmanager6": "the password store", "keepassxc": "a password manager",
              "bitwarden": "a password manager", "1password": "a password manager", "partitionmanager": "the disk tools",
              "calamares": "the installer", "aira-shell": "my own window"}
TERMINALS = frozenset("konsole yakuake xterm kitty alacritty foot gnome-terminal-server ptyxis terminator tilix wezterm-gui qterminal".split())
EDITORS = frozenset("kate kwrite featherpad gedit gnome-text-editor soffice.bin mousepad".split())   # Enter is a new line there, nowhere else
SECRET = re.compile(r"\b(?:pass(?:word|phrase|code)|pin|otp|cvv|secret|token|(?:api|access|recovery|private) key)\b", re.I)
LONGEST = 2000


def windows() -> list[Window]:
    try:
        return desk.windows()
    except DeskError as exc:
        raise ToolError(str(exc)) from None


def _ask(op: str, w: Window, timeout: float = 20, **args) -> dict:
    try:
        return desk.ask(op, timeout, pid=w.pid, title=w.title, **args)
    except DeskError as exc:
        raise ToolError(str(exc)) from None


def of(app: str) -> list[Window]:
    """The open windows of the app that was named, front to back; everything: all of them."""
    ws = windows()
    if EVERY.match(app):
        return [w for w in ws if w.app != "AIRA"]     # she stays where she can be seen
    hits = match(app, [w.app for w in ws])
    return [w for w in ws if w.app == hits[0]] if len(hits) == 1 else []


def titled(app: str, title: str) -> list[Window]:
    """Those of its windows whose title holds these words; without words, all."""
    ws, words = of(app), re.findall(r"\w+", title.lower())
    return [w for w in ws if w.title == title] or [w for w in ws if all(x in w.title.lower() for x in words)]


def short(w: Window) -> str:
    return truncate(re.sub(rf"\s+[-–—]\s+{re.escape(w.app)}\s*$", "", w.title), 60)


# ------------------------------------------------------------------ windows

def _window_entities(a: dict) -> list:
    act, app, title = a["action"], a.get("app", ""), a.get("title", "")
    if act == "list":
        return []
    if not app.strip():
        return [("question", "Which app do you mean?", False)]
    if EVERY.match(app):
        return [] if act == "minimize" else [("question", "Which app do you mean?", False)]
    known = which("open app", app, [w.app for w in windows()])
    if not known[0][2] or not title:
        return known
    if not (hits := titled(app, title)) or act == "close" and len(hits) > 1:
        ws = hits or of(app)
        return [("question", f"{ws[0].app} has {len(ws)} windows: " + and_([f'"{short(w)}"' for w in ws[:4]]) + ". Which one do you mean?", False)]
    return known


def window(action: str, app: str = "", title: str = "") -> dict:
    if action == "list":
        count: dict[str, int] = {}
        for w in windows():
            if w.app != "AIRA":
                count[w.app] = count.get(w.app, 0) + 1
        return {"open_apps": [{"app": a, "windows": n} for a, n in count.items()]}
    ws = titled(app, title) if title else of(app)
    if not ws:
        raise ToolError(f"no single open app called {app!r}")
    if action not in ("minimize", "close"):
        w = ws[0]
        if action == "switch_to" and w.front and len(ws) > 1:
            w = ws[1]                                # it is in front already, so the other one is meant
        ws = [w]
    try:
        for w in ws:
            desk.act(w.id, "front" if action == "switch_to" else action)
    except DeskError as exc:
        raise ToolError(str(exc)) from None
    return {"app": "everything" if EVERY.match(app) else ws[0].app, "windows": len(ws), "ids": [w.id for w in ws]}


def _window_readback(a: dict, r) -> tuple[bool, str]:
    act, ids, app = a["action"], r["ids"], r["app"]
    good = {"minimize": lambda w: w is None or w.minimized, "close": lambda w: w is None,
            "maximize": lambda w: w and w.maximized, "restore": lambda w: w and not w.maximized and not w.minimized,
            "switch_to": lambda w: w and w.front, "left": lambda w: w and w.on("left"), "right": lambda w: w and w.on("right")}[act]
    end = time.monotonic() + (6 if act == "close" else 3)
    while True:
        now = {w.id: w for w in windows()}
        left = [i for i in ids if not good(now.get(i))]
        if not left:
            n = f", all {len(ids)} windows" if len(ids) > 1 else ""
            return True, {"minimize": f"{app} is minimized{n}", "close": f"{app} is closed{n}" if not a.get("title") else f"that {app} window is closed",
                          "maximize": f"{app} fills the screen", "restore": f"{app} is back to its normal size", "switch_to": f"{app} is in front",
                          "left": f"{app} is on the left half", "right": f"{app} is on the right half"}[act]
        if time.monotonic() > end:
            break
        time.sleep(0.15)
    if act == "close":
        return False, f"{app} is still open; it may be asking you about unsaved work"
    return False, f"{app} did not do that"


def _window_describe(a: dict) -> tuple[str, str]:
    act, app = a["action"].replace("_", " "), a.get("app", "")
    if a["action"] != "close":
        return (f"{act} {app}".strip(),) * 2
    ws = titled(app, a.get("title", "")) if a.get("title") else of(app)
    name = ws[0].app if ws else app
    if a.get("title"):
        return f"close one window of {name}:\n{truncate(a['title'], 120)}", f"close one {name} window"
    n = f" ({len(ws)} windows)" if len(ws) > 1 else ""
    return f"close {name}{n}\nIt asks you first if something in it is not saved.", f"close {name}"


def _app_settle(a: dict) -> dict:
    if a.get("app") and not EVERY.match(a["app"]) and (ws := of(a["app"])):
        a = {**a, "app": ws[0].app}
        if a.get("title") and len(hits := titled(a["app"], a["title"])) == 1:
            a["title"] = hits[0].title
    return a


def _list_say(d: dict, command: str) -> str | None:
    if "open_apps" not in d:
        return None
    names = [x["app"] + (f" ({x['windows']} windows)" if x["windows"] > 1 else "") for x in d["open_apps"]]
    return f"You have {and_(names)} open." if names else "No apps are open right now."


# ------------------------------------------------------------------ inside a window

def off_limits(w: Window, typing: bool) -> str:
    if what := OFF_LIMITS.get(w.program):
        return f"I don't touch {what}; that stays with you"
    if w.app in ("AIRA", "System Settings"):
        return f"I don't touch {'my own window' if w.app == 'AIRA' else 'the system settings'}; that stays with you"
    if typing and (w.program in TERMINALS or re.search(r"\bterminal\b|konsole", w.app, re.I)):
        return "I never type into a terminal, because it would run what I type"
    if typing and w.program == "krunner":
        return "I never type into KRunner, because it would start what I type"
    if RISKY_TITLE.search(w.title):
        return "its title mentions a password, a sign-in or a payment, so I leave that window to you"
    return ""


def _in_app_entities(a: dict) -> list:
    act, text = a["action"], a.get("text", "").strip()
    if not (ws := of(a["app"])) or EVERY.match(a["app"]):
        return which("open app", a["app"], [w.app for w in windows()])
    w = ws[0]
    if why := off_limits(w, act == "type"):
        return [("blocked", why, False)]
    known = [("open app", a["app"], True)]
    if act == "read":
        return known
    if not text:
        return [("question", "What should I type?" if act == "type" else "Which button should I press?", False)]
    if act == "type":
        if len(text) > LONGEST:
            return [("question", "That's too long to type for you. Should I write it as a document?", False)]
        try:
            password = _ask("field", w)["password"]
        except ToolError as exc:
            return [("question", f"I can't type there: {exc}. Which window should I use?", False)]
        return [("blocked", "that is a password field, and I never type into those", False)] if password else known
    if NEVER.search(text):
        return [("blocked", f"pressing {text} is yours to do: I never pay, send, sign in, give a permission or change security", False)]
    try:
        hits = _ask("find", w, name=text)["buttons"]
    except ToolError as exc:
        return [("question", f"I can't press that: {exc}. Can you do it yourself?", False)]
    names = list(dict.fromkeys(h["name"] for h in hits))
    if not hits:
        return [("question", f"I can't see a button called {text} in {w.app}. What does it say exactly?", False)]
    if bad := next((n for n in names if NEVER.search(n)), ""):
        return [("blocked", f"pressing {bad} is yours to do: I never pay, send, sign in, give a permission or change security", False)]
    if len(names) > 1:
        return [("which", ", ".join(names[:4]), False)]
    if len(hits) > 1:
        return [("question", f"{w.app} has {len(hits)} buttons called {names[0]}, and I can't tell them apart. Can you press the right one?", False)]
    return known if hits[0]["enabled"] else [("question", f"{names[0]} is greyed out in {w.app}. What should I do instead?", False)]


_asked: dict[str, str] = {}         # the window in the question: the only one the yes counts for


def _in_app_describe(a: dict) -> tuple[str, str]:
    ws = of(a["app"])
    app, title = (ws[0].app, ws[0].title) if ws else (a["app"], a["app"])
    if ws:
        _asked[app] = ws[0].id
    text = a.get("text", "")
    if a["action"] == "type":
        said = text if len(text) <= 120 else text[:100].rsplit(" ", 1)[0] + "... and so on"
        return f'type this in the window "{truncate(title, 80)}":\n{text}', f"type in {app}: {said}"
    return f'press "{text}" in the window "{truncate(title, 80)}"', f"press {text} in {app}"


def _the(app: str, typing: bool) -> Window:
    """Its front window, looked at again right before anything happens in it."""
    ws = of(app)
    if not ws:
        raise ToolError(f"no single open app called {app!r}")
    asked = _asked.pop(ws[0].app, None)
    if asked is not None and asked != ws[0].id:
        raise ToolError("another window came to the front after you said yes, so I did nothing")
    if why := off_limits(ws[0], typing):
        raise ToolError(why)
    return ws[0]


def in_app(action: str, app: str, text: str = "") -> dict:
    if action == "read":
        ws = of(app)
        if not ws:
            raise ToolError(f"no single open app called {app!r}")
        r = _ask("look", ws[0])
        return {"app": ws[0].app, "text": without_secrets(r["text"]), "buttons": r["buttons"]}
    w = _the(app, action == "type")
    if action == "press":
        if NEVER.search(text):
            raise ToolError(f"pressing {text} is yours to do")
        before = _shows(w)
        r = _ask("press", w, name=text)
        return {"app": w.app, "pressed": r["pressed"], "switched": r["switched"], "window": w.id, "before": before}
    try:
        desk.act(w.id, "front")
    except DeskError as exc:
        raise ToolError(str(exc)) from None
    time.sleep(0.3)
    # no key but letters: Enter would send a message or start something, so a new line is only kept in an editor
    clean = "".join(c for c in text.replace("\r\n", "\n").replace("\t", " ") if c == "\n" or c.isprintable())
    if w.program not in EDITORS:
        clean = re.sub(r"\s*\n\s*", " ", clean)
    r = _ask("type", w, timeout=120 + len(clean) / 50, text=clean)      # KDE may ask for the keyboard the first time
    return {"app": w.app, "typed_characters": len(clean), "seen": r["seen"]}


def _shows(w: Window) -> str:
    """Everything about it that a press can change; its title too ("notes.txt *")."""
    try:
        r = _ask("look", w)
        return "\n".join([w.title, r["text"], *r["buttons"], "-", *r.get("grey", [])])
    except ToolError:
        return w.title


def _in_app_readback(a: dict, r) -> tuple[bool, str]:
    if a["action"] == "type":
        return r["seen"], f"it's typed in {r['app']}" if r["seen"] else f"I typed it, but {r['app']} doesn't show me its text, so please look"
    if r["switched"] is not None:
        return r["switched"], f"{r['pressed']} is switched" if r["switched"] else f"{r['pressed']} did not switch"
    before = r.pop("before")
    for _ in range(8):
        w = next((x for x in windows() if x.id == r["window"]), None)
        if w is None or not w.front or _shows(w) != before:
            return True, f"I pressed {r['pressed']} in {r['app']}" + ("" if w else ", and its window closed")
        time.sleep(0.25)
    return False, f"I pressed {r['pressed']} in {r['app']}, but I can't see that anything changed"


def without_secrets(text: str) -> str:
    """The value on or after a line about a password never leaves the window."""
    out, after = [], False
    for line in text.split("\n"):
        if m := SECRET.search(line):
            after = not re.search(r"\w", line[m.end():])
            out.append(line[:m.end()] + ("" if after else ": (hidden)"))
        elif after and line.strip():
            after = False
            out.append("(hidden)")
        else:
            out.append(line)
    return "\n".join(out)


def register(reg: Registry) -> None:
    reg.add(Tool("window", AGENT, "the windows of open apps: list the open apps, switch to one, minimize, maximize, restore, put it on "
                 "the left or right half of the screen, close it",
                 {"action": S("what to do", enum=ACTIONS), "app": S("the app's name; everything, to minimize all"),
                  "title": S("words from the title, only when the user means one of several windows")},
                 ["action"], window,
                 lambda a: {Risk.READ} if a.get("action") == "list" else {Risk.STOP} if a.get("action") == "close" else {Risk.WRITE},
                 entities=_window_entities, readback=_window_readback, changes_state=lambda a: a.get("action") != "list",
                 describe=_window_describe, settle=_app_settle, say=_list_say))
    reg.add(Tool("in_app", AGENT, "inside the window of an open app: read what it shows, press a button by its name, or type the "
                 "user's exact words",
                 {"action": S("what to do", enum=["read", "press", "type"]), "app": S("the app's name"),
                  "text": S("the button's name, or the words to type exactly as the user said them")},
                 ["action", "app"], in_app, lambda a: {Risk.READ} if a.get("action") == "read" else {Risk.EXEC},
                 entities=_in_app_entities, readback=_in_app_readback, changes_state=lambda a: a.get("action") != "read",
                 describe=_in_app_describe, settle=_app_settle, own_words="text", untrusted=True))
