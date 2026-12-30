"""AIRA shell server: http://127.0.0.1:8765, stdlib only.

GET  /               the shell page (token embedded)
GET  /events         server-sent events: transcript, agents, confirmations
POST /command        {"text": ...}            run a typed command
POST /confirm        {"id": ..., "yes": bool}  answer a pending confirmation
POST /ptt/start      start push-to-talk recording;  POST /ptt/stop  stop and run it
POST /ptt/toggle     start or stop (the global Ctrl+Space shortcut runs aira-ptt)
POST /heard          {"text"}  the listener opened the panel, and this was said with the name
POST /ear            {"on": bool}  hands-free talking on or off
POST /work/stop      stop Claude Code or a build
POST /lists          reminders, ideas and what AIRA waits for (AIROX Connect shows them on the phone)
POST /voice_file     {"path", "quiet"}  a recording from a paired phone (AIROX Connect's runtime folder only)

Security: only 127.0.0.1; every POST needs the per-session token (X-AIRA-Token header), and the
Host header must be exactly 127.0.0.1:<port>. A web page open in the AIRA browser therefore cannot
send commands or approve confirmations (no token, custom header forces a CORS preflight that this
server never answers, and DNS rebinding fails the Host check). Unanswered confirmations are denied
after CONFIRM_TIMEOUT seconds.
"""
from __future__ import annotations

import json
import os
import queue
import re
import secrets
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from . import settings
from .. import hands_free
from ..approval import classify
from ..quiet import Quiet

STATIC = Path(__file__).parent / "static"
CONFIRM_TIMEOUT = 120.0


def tags_for(reply: str) -> list[str]:
    """Verified / unverified tags shown next to a reply."""
    tags = []
    if "Verified:" in reply:
        tags.append("verified")
    if "Not verified" in reply or "[unsupported]" in reply or reply.startswith("Unverified") \
            or "\nUnverified" in reply:
        tags.append("unverified")
    if "Not done:" in reply:
        tags.append("not done")
    if reply.startswith("I'm not sure") or "I couldn't verify" in reply:
        tags.append("not sure")
    if "Sources:" in reply:
        tags.append("cited")
    return tags


MADE_BY = ("document", "save_report")             # their files may go to the phone; a copy of the memory never does


def made_and_read(turn) -> dict:
    """The documents AIRA just made, and the pages an answer comes from."""
    from ..tools.base import expand
    files, sources = [], []
    for s in (s for r in turn.runs for s in r.tool_calls):
        data = (s.result or {}).get("data")
        if not isinstance(data, dict):
            continue
        if s.tool in MADE_BY and s.verified and data.get("file") and (p := expand(str(data["file"]))).is_file():
            files.append({"name": p.name, "path": str(p)})
        for x in data.get("sources") or []:
            if isinstance(x, dict) and re.match(r"https?://", str(x.get("url", ""))):
                sources.append({"n": x.get("n"), "title": str(x.get("title") or x.get("site") or "")[:120], "url": x["url"]})
    return ({"files": files} if files else {}) | ({"sources": sources[:10]} if sources else {})


def lists(vault) -> dict:
    """What the user may want to read on the phone. Only reading."""
    from .. import schedule, watch
    from ..tools.ideas import idea_files
    now = vault.clock()
    coming = [i for i in schedule.every(vault) if schedule.at(i) >= now]
    return {"reminders": [{"id": i.id, "text": i.text, "when": i.event_time[:16], "repeat": i.meta.get("repeat", ""), "reminder": schedule.is_reminder(i)} for i in coming[:60]],
            "ideas": [{"name": p.stem, "path": str(p), "changed": p.stat().st_mtime} for p in idea_files()[:60]],
            "waiting": [{"id": j["id"], "text": watch.what(j)} for j in watch.waiting(vault)]}


def voice_dir() -> Path | None:
    """AIROX Connect's private runtime folder, where it puts phone recordings for /voice_file."""
    base = os.environ.get("XDG_RUNTIME_DIR")
    return Path(os.path.realpath(Path(base) / "airox-connect")) if base else None


READY_WAIT = 120.0   # seconds a command waits for AIRA to finish loading
BUSY = "Give me a moment, I'm still busy with the last one."
STARTING = "I'm still starting up. Try again in a few seconds."


class _Mute:
    """Stands in for AIRA's voice until it is loaded."""
    speaking, saying, ended = False, "", 0.0

    def say(self, text: str) -> dict:
        return {"spoken": False, "error": "voice is not available"}

    def interrupt(self) -> None: ...
    def pause(self) -> None: ...
    def resume(self) -> None: ...


_MUTE = _Mute()


class Question:
    """A confirmation that waits for its answer."""

    def __init__(self, cid: str, tool: str, args: dict, event: dict):
        self.id, self.tool, self.args, self.event = cid, tool, args, event
        self.done, self.wake = threading.Event(), threading.Event()
        self.answer: bool | str = False
        self.shown = time.perf_counter()
        self.asked_at: float | None = None           # when it had been said aloud; only after that a spoken yes counts
        self.on_screen = False                        # it is only on the screen: nothing could be said aloud
        self.again = ""


class Shell:
    def __init__(self, port: int = 8765, token: str | None = None, token_file: Path | None = None):
        self.port = port
        self.token = token or secrets.token_urlsafe(24)
        self.token_file = token_file
        self.orch = None
        self.voice = None
        self.recorder = None
        self._ready = threading.Event()
        self._subs: list[queue.Queue] = []
        self._lock = threading.Lock()
        self.pending: dict[str, Question] = {}
        self.aloud = False                            # this request was spoken at this machine, so its questions are, too
        self.free = None                              # aira.free_talk.FreeTalk, once hands-free talking is on
        self.quiet = Quiet(hands_free.folder() / "quiet.json")
        self.key_down = self.let_go = 0.0             # the talk key
        self.asleep, self.closing = threading.Event(), threading.Event()
        self.work = {"event": "work", "text": ""}      # what runs in the background now
        self.history: list[dict] = []
        self.busy = threading.Lock()
        self.telling = False                           # she is only saying something of her own (announce)
        self.httpd: ThreadingHTTPServer | None = None

    # ---- events
    def publish(self, ev: dict) -> None:
        ev = {"ts": time.time(), **ev}
        with self._lock:
            if ev.get("event") in ("you", "aira"):
                self.history.append(ev)
                del self.history[:-200]
            subs = list(self._subs)
        for q in subs:
            q.put(ev)

    def subscribe(self) -> queue.Queue:
        q: queue.Queue = queue.Queue()
        with self._lock:
            self._subs.append(q)
            for ev in self.history:
                q.put(ev)
            for p in self.pending.values():
                q.put(p.event)
        q.put(self.ear_state())
        q.put(self.work)
        return q

    def unsubscribe(self, q: queue.Queue) -> None:
        with self._lock:
            if q in self._subs:
                self._subs.remove(q)

    # ---- confirmations (the broker's confirm callback)
    def confirm(self, agent: str, tool: str, args: dict, risks) -> bool:
        cid = uuid.uuid4().hex[:12]
        ev = {"event": "confirm", "id": cid, "agent": agent, "tool": tool, "args": args,
              "risks": sorted(r.value for r in risks), "timeout": CONFIRM_TIMEOUT}
        described = self.orch.registry.get(tool) if self.orch is not None else None
        if described is not None and described.describe is not None:
            ev["summary"], ev["spoken"] = described.describe(args)
        q = Question(cid, tool, args, ev)
        with self._lock:
            self.pending[cid] = q
        self.publish(ev)
        self._wait_for(q)
        with self._lock:
            answered = q.done.is_set()
            answer = q.answer if answered else False
            self.pending.pop(cid, None)
        self.publish({"event": "confirm_done", "id": cid, "yes": bool(answer),
                      "why": "answered" if answered else "timed out (denied)"})
        return answer

    def _wait_for(self, q: Question) -> None:
        end = time.monotonic() + CONFIRM_TIMEOUT
        line = f"Should I {q.event['spoken']}?" if q.event.get("spoken") else "I need your okay for something. It's on your screen. Should I go ahead?"
        if self.aloud:
            self.quiet.down("question")          # so that the yes is heard over the music
        try:
            while not q.done.is_set():
                if self.aloud and line:
                    said = self.speaker.say(line)
                    if said.get("spoken"):
                        q.asked_at = time.perf_counter()
                    elif said.get("error"):
                        q.on_screen = True
                elif not self.aloud:
                    q.on_screen = True
                if q.done.is_set() or not q.wake.wait(max(0.0, end - time.monotonic())):
                    return
                q.wake.clear()
                line = q.again
        finally:
            self.quiet.up("question")

    def answer(self, cid: str, yes: bool, hands_free: bool = False) -> bool:
        """hands_free: heard without the talk key; the broker decides whether that is enough."""
        with self._lock:
            p = self.pending.get(cid)
            if p is None or p.done.is_set():
                return False
            p.answer = "hands-free" if yes and hands_free else bool(yes)
            p.done.set()
            p.wake.set()
        self.speaker.interrupt()
        return True

    @property
    def question(self) -> Question | None:
        """What AIRA is waiting for now."""
        with self._lock:
            return next((p for p in self.pending.values() if not p.done.is_set()), None)

    def ask_again(self, q: Question, line: str) -> None:
        q.again = line
        q.wake.set()

    # ---- speaking and listening
    @property
    def speaker(self):
        return self.voice.speaker if self.voice is not None else _MUTE

    @property
    def talking(self) -> bool:
        """The talk key is on."""
        return getattr(self.recorder, "proc", None) is not None

    def note(self, text: str) -> None:
        self.publish({"event": "aira", "text": text, "tags": []})

    def say(self, text: str) -> None:
        """A line of AIRA's own, on the page and aloud."""
        self.note(text)
        self.speaker.say(text)

    def ear_state(self) -> dict:
        on = self.free is not None and self.free.on
        return {"event": "ear", "on": on, "asked": hands_free.wanted() is not None,
                "for": round(max(0.0, self.free.open_until - time.perf_counter()), 1) if on else 0}

    def listen(self, on: bool, keep: bool = True) -> dict:
        """Hands-free talking. keep: it is the user's choice, so it is remembered."""
        if on and self.free is None:
            if self.voice is None:
                return {"ok": False, "error": STARTING}
            try:
                from ..free_talk import FreeTalk
                from ..tools.levels import locked
                from ..voice import chime, normalise_transcript
                self.free = FreeTalk(self, self.voice.stt.raw, normalise_transcript, locked, lambda: threading.Thread(target=chime, daemon=True).start())
            except Exception as exc:
                return {"ok": False, "error": f"I can't listen for my name here: {exc}"}
        if keep:
            hands_free.want(on)
        if self.free is not None:
            self.free.switch(on)
        self.publish(self.ear_state())
        return {"ok": True, "on": on}

    def woken(self, text: str) -> None:
        """The listener opened the panel."""
        def work():
            if not self._wait_ready():
                self.note(STARTING)
            elif text:
                self.said(text)
            else:
                self.say(self.orch.persona.welcome())
                if self.free is not None:
                    self.free.answered(asked=True)
        threading.Thread(target=work, daemon=True).start()

    def sleep(self) -> None:
        self.say(self.orch.persona.good_night())
        self.asleep.set()

    def said(self, text: str) -> None:
        """A request that was heard without the talk key."""
        if self.occupied():
            threading.Thread(target=self.say, args=(BUSY,), daemon=True).start()
            return
        self._voice_turn(lambda shown: self.voice.handle_text(text, shown))

    # ---- Claude Code, builds and AI chats, which go on in the background
    def _follow(self, code) -> None:
        ask, claude = code.claude.ask, code.claude

        def when_free(folder, what: str) -> bool:
            """One question at a time: it waits until the user is done with AIRA, and is a no if that takes too long or the run is over."""
            run, end = claude.run, time.monotonic() + 600
            while not self.busy.acquire(timeout=0.5):
                if self.closing.is_set() or run.state != "working" or time.monotonic() > end:
                    return False
            try:
                while self.talking and not self.closing.wait(0.1):
                    pass
                self.aloud = True                  # it may be minutes after the request: nobody is looking at the panel
                return run.state == "working" and not self.closing.is_set() and ask(folder, what)
            finally:
                self.aloud = False
                self.publish({"event": "idle"})
                self.busy.release()

        def dropped() -> None:
            """The run is over, so what it was asking for is no longer to be allowed."""
            if (q := self.question) is not None and q.tool == "claude_does":
                self.answer(q.id, False)

        def done(run) -> None:
            if run.state == "stopped" and not run.why:      # the user stopped it and has had an answer
                return
            from ..claude_code import report
            own = [x for x in run.said.splitlines()[:20] if x.strip()]
            self.announce(report(run) + ("\n▪ Claude's own words, which I didn't check:" + "".join(f"\n▪ {x}" for x in own) if own else ""))
        claude.ask, claude.show, claude.tell, claude.stopped = when_free, self.show_work, done, dropped
        code.builder.show = self.show_work
        code.builder.tell = code.editors.tell = self.announce

    def show_work(self, line: str) -> None:
        self.work = {"event": "work", "text": line}
        self.publish(self.work)

    def announce(self, text: str) -> None:
        """Something the user is waiting for is over: on the page at once, aloud when nobody is speaking."""
        if self.closing.is_set():
            return
        self.note(text)

        def aloud() -> None:
            from ..voice import spoken_text
            with self.busy:
                if self.closing.is_set():
                    return
                self.telling = True
                try:
                    self.speaker.say(spoken_text(text))
                finally:
                    self.telling = False
        threading.Thread(target=aloud, daemon=True).start()

    def occupied(self) -> bool:
        """She is on another request. News of her own is no reason to turn the user away: she stops saying it, and it stays on the page."""
        if self.telling:
            self.speaker.interrupt()
            return False
        return self.busy.locked()

    def stop_work(self) -> bool:
        code = getattr(getattr(self.orch, "registry", None), "code", None)
        return bool(code and (code.claude.stop("you pressed Stop") or code.builder.stop()))

    # ---- running commands
    def attach(self, orch, voice_session=None, recorder=None) -> None:
        self.voice = voice_session
        self.recorder = recorder or self.recorder
        orch.listeners.append(self.publish)
        self.orch = orch
        if getattr(orch.registry, "code", None) is not None:
            self._follow(orch.registry.code)
        self._ready.set()
        self.quiet.up()                            # what an earlier run may have left turned down

    def _wait_ready(self) -> bool:
        """The panel opens before AIRA has loaded (attach): a command given meanwhile waits for her."""
        return self._ready.wait(READY_WAIT)

    def _finish(self, turn) -> None:
        self.publish({"event": "aira", "text": turn.reply, "kind": turn.kind, "tags": tags_for(turn.reply),
                      "calls": [{"agent": r.agent, "tool": s.tool, "args": s.args, "verified": s.verified}
                                for r in turn.runs for s in r.tool_calls], **made_and_read(turn)})

    def run_text(self, text: str, via: str = "typed") -> None:
        def work():
            with self.busy:
                self.publish({"event": "you", "text": text, "via": via})
                self.publish({"event": "thinking"})
                if not self._wait_ready():
                    self.publish({"event": "aira", "text": STARTING, "tags": []})
                    self.publish({"event": "idle"})
                    return
                try:
                    self._finish(self.orch.handle(text))
                except Exception as exc:
                    self.publish({"event": "aira", "text": f"I couldn't verify that: {exc}", "tags": ["not sure"]})
                self.publish({"event": "idle"})
        threading.Thread(target=work, daemon=True).start()

    def ptt(self, action: str) -> dict:
        if self.recorder is None:      # recording works while AIRA is still loading
            return {"ok": False, "error": "voice is not available"}
        if action == "toggle":
            action = "stop" if self.recorder.proc is not None else "start"
        if action == "start":
            self.key_down, self.let_go = time.perf_counter(), float("inf")
            self.speaker.interrupt()               # she stops talking and listens
            self.quiet.down()
            self.recorder.start()
            self.publish({"event": "listening"})
            return {"ok": True, "state": "listening"}
        try:
            wav = self.recorder.stop()
        finally:
            self.let_go = time.perf_counter()
            self.quiet.up()
        if (q := self.question) is not None:
            threading.Thread(target=self._spoken_answer, args=(q, wav, self.key_down), daemon=True).start()
        else:
            self.run_audio(wav)
        return {"ok": True, "state": "thinking"}

    def run_audio(self, wav: Path, quiet: bool = False, via: str = "voice") -> threading.Thread:
        """What happens after push-to-talk stops: transcribe, run, show and speak the reply.
        quiet: synthesise the reply but do not play it on the PC (a phone plays it instead)."""
        return self._voice_turn(lambda shown: self.voice.handle_audio(wav, shown), quiet, via)

    def _spoken_answer(self, q: Question, wav: Path, since: float) -> None:
        """The talk key was held while AIRA waited for a yes or no."""
        try:
            text = self.voice.stt.transcribe(wav)
        except Exception as exc:
            self.ask_again(q, "I couldn't hear your answer. Use the buttons instead.")
            self.note(f"I couldn't hear your answer ({exc}).")
            return
        self.publish({"event": "you", "text": text or "(nothing heard)", "via": "voice"})
        verdict = classify(text)
        known = q.shown if q.on_screen else q.asked_at          # nobody can agree to what they have not been asked yet
        if verdict == "no":
            self.answer(q.id, False)
        elif known is None or since <= known:
            self.ask_again(q, "Now I've asked. Is that a yes?")
        elif verdict == "yes":
            self.answer(q.id, True)
        else:
            self.ask_again(q, "Was that a yes or a no?")

    def _voice_turn(self, turn, quiet: bool = False, via: str = "voice") -> threading.Thread:
        def shown(vt) -> None:
            self.publish({"event": "you", "text": vt.transcript or "(nothing heard)", "via": via})
            if vt.turn is not None:
                self._finish(vt.turn)
            else:
                self.publish({"event": "aira", "text": vt.spoken, "tags": []})

        def work():
            with self.busy:
                self.publish({"event": "thinking"})
                if not self._wait_ready() or self.voice is None:
                    self.publish({"event": "aira", "text": STARTING, "tags": []})
                    self.publish({"event": "idle"})
                    return
                speaker = self.voice.speaker
                was = speaker.play
                speaker.play = was and not quiet
                self.aloud = not quiet
                try:
                    vt = turn(shown)
                except Exception as exc:
                    self.publish({"event": "aira", "text": f"I couldn't verify that: {exc}", "tags": ["not sure"]})
                    self.publish({"event": "idle"})
                    return
                finally:
                    speaker.play, self.aloud = was, False
                self.publish({"event": "spoken", "ok": bool(vt.speech.get("spoken")), "voice": vt.speech})
                self.publish({"event": "idle"})
                if self.free is not None and not quiet and not vt.speech.get("interrupted"):
                    self.free.answered(asked=getattr(vt.turn, "kind", "") == "ask" or vt.spoken.rstrip().endswith("?"))
        th = threading.Thread(target=work, daemon=True)
        th.start()
        return th

    # ---- HTTP
    def handler(self):
        shell = self

        class H(BaseHTTPRequestHandler):
            server_version = "aira-shell"

            def log_message(self, *a):
                pass

            def _host_ok(self) -> bool:
                return self.headers.get("Host") in (f"127.0.0.1:{shell.port}", f"localhost:{shell.port}")

            def _send(self, code: int, body: bytes, ctype: str = "application/json") -> None:
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("Content-Security-Policy", "default-src 'self'; style-src 'self' 'unsafe-inline'; "
                                 "script-src 'self' 'unsafe-inline'; frame-ancestors 'none'")
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                if not self._host_ok():
                    return self._send(403, b'{"error":"bad host"}')
                if self.path in ("/", "/settings"):
                    name = "index.html" if self.path == "/" else "settings.html"
                    page = (STATIC / name).read_text().replace("__AIRA_TOKEN__", shell.token)
                    return self._send(200, page.encode(), "text/html; charset=utf-8")
                if self.path.startswith("/events"):
                    if not secrets.compare_digest(self.path.partition("token=")[2], shell.token):
                        return self._send(403, b'{"error":"token"}')
                    self.send_response(200)
                    self.send_header("Content-Type", "text/event-stream")
                    self.send_header("Cache-Control", "no-store")
                    self.end_headers()
                    q = shell.subscribe()
                    try:
                        while True:
                            try:
                                ev = q.get(timeout=15)
                                self.wfile.write(f"data: {json.dumps(ev, default=str)}\n\n".encode())
                            except queue.Empty:
                                self.wfile.write(b": keep-alive\n\n")
                            self.wfile.flush()
                    except (BrokenPipeError, ConnectionResetError):
                        pass
                    finally:
                        shell.unsubscribe(q)
                    return
                self._send(404, b'{"error":"not found"}')

            def do_POST(self):
                if not self._host_ok():
                    return self._send(403, b'{"error":"bad host"}')
                if not secrets.compare_digest(self.headers.get("X-AIRA-Token", ""), shell.token):
                    return self._send(403, b'{"error":"token"}')
                n = int(self.headers.get("Content-Length") or 0)
                try:
                    body = json.loads(self.rfile.read(n) or b"{}") if n else {}
                except ValueError:
                    return self._send(400, b'{"error":"bad json"}')
                if self.path == "/command":
                    text = str(body.get("text", "")).strip()
                    if not text:
                        return self._send(400, b'{"error":"empty"}')
                    if shell.occupied():
                        return self._send(409, b'{"error":"busy"}')
                    via = body.get("via") if body.get("via") in ("typed", "phone", "neox") else "typed"
                    shell.run_text(text, via)
                    return self._send(202, b'{"ok":true}')
                if self.path == "/voice_file":
                    # a spoken command recorded on a paired phone (AIROX Connect); only files in its private
                    # runtime folder are accepted
                    allowed = voice_dir()
                    try:
                        wav = Path(os.path.realpath(str(body.get("path", ""))))
                    except (TypeError, ValueError):
                        return self._send(400, b'{"error":"bad path"}')
                    if allowed is None or wav.parent != allowed or not wav.name.endswith(".wav") or not wav.is_file():
                        return self._send(400, b'{"error":"not an AIROX Connect recording"}')
                    if shell.occupied():
                        return self._send(409, b'{"error":"busy"}')
                    shell.run_audio(wav, quiet=bool(body.get("quiet")), via="phone (voice)")
                    return self._send(202, b'{"ok":true}')
                if self.path == "/settings":
                    if shell.orch is None:
                        return self._send(503, b'{"error":"AIRA is not ready"}')
                    try:
                        if body.get("action") == "set":
                            out = settings.apply(shell.orch, body, shell.voice)
                        else:
                            out = settings.state(shell.orch, shell.voice) | {"hands_free": bool(hands_free.wanted())}
                    except settings.SettingsError as exc:
                        return self._send(400, json.dumps({"ok": False, "error": str(exc)}).encode())
                    return self._send(200, json.dumps(out, default=str).encode())
                if self.path == "/ear":
                    out = shell.listen(bool(body.get("on")))
                    return self._send(200 if out["ok"] else 503, json.dumps(out).encode())
                if self.path == "/work/stop":        # works also while AIRA is asking or talking
                    return self._send(200, json.dumps({"ok": shell.stop_work()}).encode())
                if self.path == "/lists":
                    if shell.orch is None:
                        return self._send(503, b'{"error":"AIRA is not ready"}')
                    return self._send(200, json.dumps(lists(shell.orch.vault)).encode())
                if self.path == "/heard":
                    shell.woken(str(body.get("text", "")).strip()[:500])
                    return self._send(202, b'{"ok":true}')
                if self.path == "/confirm":
                    ok = shell.answer(str(body.get("id", "")), bool(body.get("yes")))
                    return self._send(200 if ok else 404, json.dumps({"ok": ok}).encode())
                m = re.fullmatch(r"/ptt/(start|stop|toggle)", self.path)
                if m:
                    try:
                        return self._send(200, json.dumps(shell.ptt(m.group(1))).encode())
                    except Exception as exc:
                        return self._send(500, json.dumps({"ok": False, "error": str(exc)}).encode())
                self._send(404, b'{"error":"not found"}')

            def do_OPTIONS(self):  # never allow cross-origin preflight
                self._send(403, b'{"error":"no cross-origin requests"}')
        return H

    def serve(self) -> ThreadingHTTPServer:
        self.httpd = ThreadingHTTPServer(("127.0.0.1", self.port), self.handler())
        self.port = self.httpd.server_port
        if self.token_file:
            self.token_file.parent.mkdir(parents=True, exist_ok=True)
            fd = os.open(self.token_file, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w") as f:
                f.write(f"{self.port} {self.token}\n")
        threading.Thread(target=self.httpd.serve_forever, name="aira-shell-http", daemon=True).start()
        return self.httpd

    def stop(self) -> None:
        self.closing.set()
        if code := getattr(getattr(self.orch, "registry", None), "code", None):
            code.editors.closing.set()
            code.claude.stop()
            code.builder.stop()
        if self.free is not None:
            self.free.close()
        self.quiet.up("question")
        self.quiet.up()
        if self.httpd:
            self.httpd.shutdown()
