"""The desktop helper. Debian's python3 (python3-dbus, python3-gi, gir1.2-atspi-2.0); nothing from AIRA's
virtual environment. One JSON request per line on stdin, one JSON answer per line on stdout:

  {"op": "windows"}                         -> {"ok": true, "windows": [{id, title, class, desktop_file, pid,
                                                front, minimized, maximized, x, y, w, h, area: {x, y, w, h}}]}
                                               front to back; only windows a person sees in the taskbar
  {"op": "act", "id", "do"}                 do: front | minimize | maximize | restore | left | right | close
  {"op": "look", "pid", "title"}            -> {"ok": true, "buttons": [...], "grey": [...], "text": "..."}
  {"op": "find", "pid", "title", "name"}    -> {"ok": true, "buttons": [{"name", "enabled"}]}
  {"op": "press", "pid", "title", "name"}   -> {"ok": true, "pressed": "...", "switched": true|false|null}
  {"op": "field", "pid", "title"}           -> {"ok": true, "password": bool, "editable": bool, "text": "..."}
  {"op": "type", "pid", "title", "text"}    -> {"ok": true, "seen": bool, "how": "field"|"keyboard"}

It decides nothing about what is allowed: AIRA's tools and broker do that before a request comes here.
The one exception is a password field, which is refused here too, right before the text would go in.
"""
from __future__ import annotations

import json
import os
import re
import sys
import tempfile
import time

import dbus
import dbus.service
import gi
from dbus.mainloop.glib import DBusGMainLoop

gi.require_version("Atspi", "2.0")
from gi.repository import Atspi, GLib  # noqa: E402

KWIN = "org.kde.KWin"
PATH = "/org/airux/AiraDesk"
IFACE = "org.airux.AiraDesk"
LIMIT_NODES, LIMIT_TEXT, LIMIT_SECONDS = 4000, 12000, 6.0


class Problem(Exception):
    pass


def wait_for(ready, seconds: float) -> bool:
    """Handle what arrives on the bus until ready() or the time is over. Everything happens in this one thread:
    AT-SPI locks up when another one runs the main loop."""
    context, end = GLib.MainContext.default(), time.monotonic() + seconds
    wake = GLib.timeout_add(100, lambda: True)              # so that iteration() returns in time
    try:
        while not ready():
            if time.monotonic() > end:
                return False
            context.iteration(True)
        return True
    finally:
        GLib.source_remove(wake)


# ------------------------------------------------------------------ KWin

LIST_JS = """
var front = workspace.activeWindow, out = [], all = workspace.stackingOrder;
for (var i = all.length - 1; i >= 0; i--) {
  var w = all[i];
  if (!w.normalWindow && !w.dialog || w.skipTaskbar || w.deleted) continue;
  var g = w.frameGeometry, a = workspace.clientArea(KWin.MaximizeArea, w);
  out.push({id: String(w.internalId), title: String(w.caption), "class": String(w.resourceClass),
            desktop_file: String(w.desktopFileName), pid: w.pid, front: w === front, minimized: w.minimized,
            maximized: Math.abs(g.width - a.width) < 3 && Math.abs(g.height - a.height) < 3,
            x: g.x, y: g.y, w: g.width, h: g.height, area: {x: a.x, y: a.y, w: a.width, h: a.height}});
}
answer({ok: true, windows: out});
"""
ACT_JS = """
var w = null;
workspace.windowList().forEach(function (x) { if (String(x.internalId) === ID) w = x; });
if (!w) { answer({ok: false, error: "that window is no longer open"}); }
else {
  var a = workspace.clientArea(KWin.MaximizeArea, w), half = Math.floor(a.width / 2);
  function front() { w.minimized = false; workspace.activeWindow = w; workspace.raiseWindow && workspace.raiseWindow(w); }
  if (DO === "minimize") w.minimized = true;
  else if (DO === "close") w.closeWindow();
  else {
    front();
    if (DO === "maximize") w.setMaximize(true, true);
    if (DO === "restore") w.setMaximize(false, false);
    if (DO === "left" || DO === "right") {
      w.setMaximize(false, false);
      w.frameGeometry = {x: DO === "left" ? a.x : a.x + a.width - half, y: a.y, width: half, height: a.height};
    }
  }
  answer({ok: true});
}
"""


class Desk(dbus.service.Object):
    """KWin scripts can only answer by calling somebody: they call this object."""

    def __init__(self, bus: dbus.SessionBus):
        super().__init__(bus, PATH)
        self.bus = bus
        self.answers: dict[str, str] = {}

    @dbus.service.method(IFACE, in_signature="ss")
    def Answer(self, token: str, body: str) -> None:
        self.answers[str(token)] = str(body)

    def kwin(self, js: str, timeout: float = 5.0) -> dict:
        token = os.urandom(8).hex()
        source = ("function answer(o) { callDBus(%s, %s, %s, 'Answer', %s, JSON.stringify(o)); }\n" % (
            json.dumps(self.bus.get_unique_name()), json.dumps(PATH), json.dumps(IFACE), json.dumps(token))) + js
        fd, path = tempfile.mkstemp(prefix="aira-kwin-", suffix=".js", dir=os.environ.get("XDG_RUNTIME_DIR"))
        name = f"aira-{token}"
        with os.fdopen(fd, "w") as f:
            f.write(source)
        try:
            # loadScript has two forms (with and without a name), so its signature has to be said
            scripting = dbus.Interface(self.bus.get_object(KWIN, "/Scripting", introspect=False), "org.kde.kwin.Scripting")
            number = int(scripting.loadScript(path, name, signature="ss"))
            if number < 0:
                raise Problem("KWin did not accept the request")
            dbus.Interface(self.bus.get_object(KWIN, f"/Scripting/Script{number}"), "org.kde.kwin.Script").run()
            if not wait_for(lambda: token in self.answers, timeout):
                raise Problem("the window manager did not answer")
            body = self.answers.pop(token)
        except dbus.DBusException as exc:
            raise Problem(f"the window manager is not available ({exc.get_dbus_name()})") from exc
        finally:
            try:
                scripting.unloadScript(name)
            except (dbus.DBusException, UnboundLocalError):
                pass
            os.unlink(path)
        r = json.loads(body)
        if not r.get("ok"):
            raise Problem(r.get("error") or "the window manager refused")
        return r

    def windows(self) -> dict:
        return self.kwin(LIST_JS)

    def act(self, id: str, do: str) -> dict:
        if do not in ("front", "minimize", "maximize", "restore", "left", "right", "close"):
            raise Problem(f"unknown window action {do}")
        return self.kwin(f"var ID = {json.dumps(id)}, DO = {json.dumps(do)};\n{ACT_JS}")


# ------------------------------------------------------------------ inside the windows (AT-SPI)

R = Atspi.Role
PRESSABLE = {R.PUSH_BUTTON, R.TOGGLE_BUTTON, R.CHECK_BOX, R.RADIO_BUTTON, R.MENU_ITEM, R.CHECK_MENU_ITEM,
             R.RADIO_MENU_ITEM, R.MENU, R.PAGE_TAB, R.LINK, R.LIST_ITEM, R.PUSH_BUTTON_MENU}
SWITCHES = {R.TOGGLE_BUTTON, R.CHECK_BOX, R.RADIO_BUTTON, R.CHECK_MENU_ITEM, R.RADIO_MENU_ITEM}
TEXTUAL = {R.TEXT, R.ENTRY, R.PARAGRAPH, R.LABEL, R.HEADING, R.DOCUMENT_TEXT, R.DOCUMENT_WEB, R.DOCUMENT_FRAME,
           R.STATIC, R.TABLE_CELL, R.TERMINAL, R.PASSWORD_TEXT, R.STATUS_BAR, R.SECTION, R.BLOCK_QUOTE}
S = Atspi.StateType


def plain(name: str) -> str:
    """How a person would say it: "&Save As…\tCtrl+S" is "save as"."""
    return " ".join(re.sub(r"[_&]|\.{3}|…|\t.*$", "", name or "").split()).lower()


def has(node, state) -> bool:
    return node.get_state_set().contains(state)


def frame(pid: int, title: str):
    """The accessible window that belongs to this KWin window. An app needs a moment to show itself after
    accessibility was switched on, so the first look waits for it."""
    found: list = []
    wait_for(lambda: bool(found.extend(accessible(pid, title)) or found), 3)
    if not found:
        raise Problem("this app doesn't let me see inside its window")
    return found[0]


def accessible(pid: int, title: str) -> list:
    desktop, mine = Atspi.get_desktop(0), []
    for i in range(desktop.get_child_count()):
        app = desktop.get_child_at_index(i)
        try:
            if app is None or app.get_process_id() != pid:
                continue
            mine += [w for j in range(app.get_child_count()) if (w := app.get_child_at_index(j)) is not None]
        except GLib.Error:
            continue
    named = [w for w in mine if w.get_name() and (w.get_name() in title or title in w.get_name())]
    active = [w for w in named or mine if has(w, S.ACTIVE)]
    return active or named or mine


def walk(root):
    """Everything visible below it, depth first, within a limit of nodes and time."""
    stack, seen, end = [root], 0, time.monotonic() + LIMIT_SECONDS
    while stack and seen < LIMIT_NODES and time.monotonic() < end:
        node = stack.pop()
        seen += 1
        try:
            if node is not root and not has(node, S.SHOWING) and node.get_role() not in PRESSABLE:
                continue
            yield node
            stack += [c for i in reversed(range(min(node.get_child_count(), 500))) if (c := node.get_child_at_index(i)) is not None]
        except GLib.Error:
            continue


def text_of(node) -> str:
    if node.get_role() == R.PASSWORD_TEXT:
        return ""
    try:
        t = node.get_text_iface()
        if t is not None and (n := Atspi.Text.get_character_count(t)):
            return Atspi.Text.get_text(t, 0, min(n, LIMIT_TEXT)).replace("\ufffc", " ").strip()
    except GLib.Error:
        pass
    return (node.get_name() or "").strip()


def buttons(root) -> list:
    return [n for n in walk(root) if n.get_role() in PRESSABLE and (n.get_name() or "").strip()
            and (has(n, S.SHOWING) or n.get_role() in (R.MENU_ITEM, R.CHECK_MENU_ITEM, R.RADIO_MENU_ITEM))]


def look(pid: int, title: str) -> dict:
    root, names, grey, lines, size = frame(pid, title), [], [], [], 0
    for n in walk(root):
        role = n.get_role()
        if role in PRESSABLE and has(n, S.SHOWING) and (name := (n.get_name() or "").strip()):
            names.append(name)
            if not (has(n, S.ENABLED) or has(n, S.SENSITIVE)):
                grey.append(name)
        if role in TEXTUAL and size < LIMIT_TEXT and (t := text_of(n)) and (not lines or t not in lines[-1]):
            lines.append(t)
            size += len(t)
    return {"ok": True, "buttons": list(dict.fromkeys(names))[:60], "grey": grey[:60], "text": "\n".join(lines)[:LIMIT_TEXT]}


def named(root, name: str) -> list:
    all_, want = buttons(root), plain(name)
    return [b for b in all_ if plain(b.get_name()) == want] or [b for b in all_ if want and want in plain(b.get_name())]


def find(pid: int, title: str, name: str) -> dict:
    return {"ok": True, "buttons": [{"name": b.get_name().strip(), "enabled": has(b, S.ENABLED) or has(b, S.SENSITIVE)}
                                    for b in named(frame(pid, title), name)[:20]]}


def press(pid: int, title: str, name: str) -> dict:
    hits = named(frame(pid, title), name)
    if len(hits) != 1:
        raise Problem("that button is not there any more" if not hits else "more than one button has that name")
    b = hits[0]
    was = has(b, S.CHECKED) or has(b, S.PRESSED)
    action = b.get_action_iface()
    if action is None or Atspi.Action.get_n_actions(action) == 0 or not Atspi.Action.do_action(action, 0):
        raise Problem("the app did not let me press it")
    time.sleep(0.3)
    switched = None
    if b.get_role() in SWITCHES:
        b.clear_cache()
        switched = (has(b, S.CHECKED) or has(b, S.PRESSED)) != was
    return {"ok": True, "pressed": b.get_name().strip(), "switched": switched}


def editable(pid: int, title: str):
    """The field the cursor is in; or the only one there is, when the window has just come to the front."""
    fields = [n for n in walk(frame(pid, title)) if n.get_role() == R.PASSWORD_TEXT or has(n, S.EDITABLE)]
    focused = [n for n in fields if has(n, S.FOCUSED)]
    return (focused or (fields if len(fields) == 1 else [None]))[0]


def field(pid: int, title: str) -> dict:
    n = editable(pid, title)
    if n is None:
        return {"ok": True, "password": False, "editable": False, "text": ""}
    return {"ok": True, "password": n.get_role() == R.PASSWORD_TEXT, "editable": True, "text": text_of(n)[-2000:]}


def squeeze(s: str) -> str:
    return " ".join(s.split())


def type_text(pid: int, title: str, text: str, keyboard) -> dict:
    n = editable(pid, title)
    if n is not None and n.get_role() == R.PASSWORD_TEXT:
        raise Problem("that is a password field, and I never type into those")
    how = "keyboard"
    if n is not None and (edit := n.get_editable_text_iface()) is not None:
        t = n.get_text_iface()
        before = text_of(n)
        at = max(0, Atspi.Text.get_caret_offset(t)) if t is not None else 0
        try:
            if Atspi.EditableText.insert_text(edit, at, text, len(text.encode())):
                time.sleep(0.2)
                n.clear_cache()
                if text_of(n) != before:
                    how = "field"
                    Atspi.Text.set_caret_offset(t, at + len(text))
        except GLib.Error:
            pass
    if how == "keyboard":
        keyboard(text)
        time.sleep(0.4)
        n = editable(pid, title)
    shown = ""
    if n is not None:
        n.clear_cache()
        shown = text_of(n)
    return {"ok": True, "how": how, "seen": squeeze(text) in squeeze(shown)}


# ------------------------------------------------------------------ the keyboard, through the desktop portal

class Keyboard:
    """For windows without an accessible field. KDE asks the user once whether AIRA may use the keyboard."""

    def __init__(self, bus: dbus.SessionBus):
        self.bus, self.portal, self.n = bus, None, 0

    def _wait(self, method, *args, options: dict, timeout: float = 90) -> dict:
        self.n += 1
        token = f"aira{os.getpid()}_{self.n}"
        sender = self.bus.get_unique_name()[1:].replace(".", "_")
        got: dict = {}

        def response(code, results):
            got["results"], got["code"] = results, int(code)
        match = self.bus.add_signal_receiver(response, "Response", "org.freedesktop.portal.Request", "org.freedesktop.portal.Desktop",
                                             f"/org/freedesktop/portal/desktop/request/{sender}/{token}")
        try:
            method(*args, dbus.Dictionary({**options, "handle_token": token}, signature="sv"))
            if not wait_for(lambda: "code" in got, timeout) or got["code"] != 0:
                raise Problem("the desktop did not allow me to use the keyboard")
        finally:
            match.remove()
        return got["results"]

    def _start(self) -> None:
        obj = self.bus.get_object("org.freedesktop.portal.Desktop", "/org/freedesktop/portal/desktop")
        rd = dbus.Interface(obj, "org.freedesktop.portal.RemoteDesktop")
        folder = os.path.join(os.environ.get("XDG_STATE_HOME", os.path.expanduser("~/.local/state")), "aira")
        os.makedirs(folder, exist_ok=True)
        kept = os.path.join(folder, "keyboard.restore")
        options = {"types": dbus.UInt32(1), "persist_mode": dbus.UInt32(2)}
        if os.path.exists(kept):
            options["restore_token"] = open(kept).read().strip()
        self.session = self._wait(rd.CreateSession, options={"session_handle_token": f"airak{os.getpid()}"})["session_handle"]
        self._wait(rd.SelectDevices, self.session, options=options)
        r = self._wait(rd.Start, self.session, "", options={})
        if r.get("restore_token"):
            with os.fdopen(os.open(kept, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as f:
                f.write(str(r["restore_token"]))
        self.portal = rd

    def __call__(self, text: str) -> None:
        if self.portal is None:
            try:
                self._start()
            except dbus.DBusException as exc:
                raise Problem("the desktop has no way for me to type here") from exc
        for ch in text:
            o = ord(ch)
            sym = 0xFF0D if ch == "\n" else o if 0x20 <= o <= 0x7E or 0xA0 <= o <= 0xFF else 0x01000000 + o
            for down in (1, 0):
                self.portal.NotifyKeyboardKeysym(self.session, dbus.Dictionary({}, signature="sv"), dbus.Int32(sym), dbus.UInt32(down))
            time.sleep(0.004)


# ------------------------------------------------------------------ requests

def turn_on_accessibility(bus: dbus.SessionBus) -> None:
    """Qt and GTK apps only describe their windows while somebody says they are listening."""
    try:
        dbus.Interface(bus.get_object("org.a11y.Bus", "/org/a11y/bus"), "org.freedesktop.DBus.Properties").Set(
            "org.a11y.Status", "IsEnabled", dbus.Boolean(True, variant_level=1))
    except dbus.DBusException:
        pass


def main() -> int:
    DBusGMainLoop(set_as_default=True)
    bus = dbus.SessionBus()
    desk, keyboard = Desk(bus), Keyboard(bus)
    turn_on_accessibility(bus)
    Atspi.init()
    Atspi.set_timeout(1500, 3000)
    ops = {"windows": desk.windows, "act": desk.act, "look": look, "find": find, "press": press, "field": field,
           "type": lambda pid, title, text: type_text(pid, title, text, keyboard)}
    for line in sys.stdin:
        try:
            m = json.loads(line)
            r = ops[m.pop("op")](**m)
        except Problem as exc:
            r = {"ok": False, "error": str(exc)}
        except Exception as exc:
            r = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
        sys.stdout.write(json.dumps(r) + "\n")
        sys.stdout.flush()
    return 0


if __name__ == "__main__":
    sys.exit(main())
