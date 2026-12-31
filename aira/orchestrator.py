"""Orchestrator: turns one command into tasks for sub-agents and runs them in parallel."""
from __future__ import annotations

import datetime as dt
import json
import os
import re
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

from .agents import PERSONA, AgentRun, SubAgent
from .broker import Broker, Confirmer
from .config import Config
from .llm import LLM, LLMError
from .memory.embed import Embedder
from .memory.keys import get_key
from .memory.private import scrub
from .memory.vault import Vault
from . import guard, intent, steps
from .agents import AgentRun
from .browser import BrowserSession
from .companion import Companion
from .persona import Persona
from .swarm.controller import LoadController
from .swarm.pheromones import PheromoneBoard
from .swarm.workers import WorkerPool
from .tools import build_registry
from .tts import FEMALE_VOICES
from .tools.base import AGENTS, Registry
from .tools.saidtime import SPOKEN, from_spoken

ROUTER_RULES = """You are AIRA's orchestrator. Split the user's command into tasks for these agents:
{agents}

Answer with one JSON object, one of:
- {{"route": [{{"agent": <agent>, "task": <instruction for that agent>}}, ...]}}: one task per agent needed.
  Keep each task self-contained and keep the user's exact names, paths and times.
- {{"chat": "greeting" | "thanks" | "about" | "smalltalk"}}: a greeting ("hi", "hello"), thanks,
  "about" ONLY when the user asks who or what AIRA is, or smalltalk: social chat with no factual
  question in it ("how are you", "tell me a joke", "I'm exhausted", "good night", "you're great").
  Anything asking for a fact is NOT smalltalk, and a command ("delete it", "do it") is never smalltalk. Questions about the user ("what do you know about
  me", "what's my name", "what do you remember about my editor") go to the assistant agent.
- {{"ask": <question>}}: if the command is too unclear to route.
- {{"unsupported": true}}: if no agent above has a way to find this out (for example the weather,
  prices, other people's private information, or things only the user knows).
- {{"voice": <name>}}: the user asks AIRA to change, switch or use a different voice for herself
  ("switch your voice to Bella", "use the Nicole voice", "go back to Heart"). Voices: {voices}.
Never answer questions yourself: route them, ask, or say unsupported."""

CHAT = ("greeting", "thanks", "about", "smalltalk")
# the router sees one short line per agent: the agents' full ROLES grew with new features (antivirus,
# drivers, the phone) and the longer list made the small model misroute ordinary commands
ROUTER_ROLES = {
    "system": "settings, power, network, services, packages, GPU and disk health, antivirus, drivers, volume, "
              "brightness, music playback, running programs, startup apps, software updates.",
    "desktop": "files and folders (list, find by name, read, write, move, delete), letters, documents and tables as PDF, Word or "
               "Excel, undoing a file change, applications and their windows, the clipboard, and the web browser (open pages, "
               "search the web in the browser, read and click).",
    "dev": "git, tests, terminal commands, Podman containers, Python environments, watching running jobs "
           "and services (to say when they stop or finish).",
    "research": "local notes and papers, document summaries with citations, datasets (CSV/TSV rows, columns "
                "and previews), arXiv and web search, fetching a web page by URL, and Jupyter notebooks and kernels.",
    "assistant": "reminders, calendar events (add, move, cancel), facts remembered about the user, the user's ideas notebook, "
                 "the user's phone.",
}


def make_browser(config: Config):
    """NEOX when AIRA runs in the desktop session and NEOX is installed (AIRA_BROWSER=neox, set by the
    shell); otherwise a Chromium driven by Playwright (tests, headless use). Chromium starts on first use."""
    if os.environ.get("AIRA_BROWSER") == "neox":
        from .browser import BrowserError
        from .neox import NeoxBridge
        try:
            return NeoxBridge()
        except (BrowserError, OSError):
            pass   # another AIRA process already drives NEOX
    return BrowserSession(config.data_dir / "browser-profile")
MEMORY_COMMAND = re.compile(r"^\W*(?:(?:hey |ok |okay )?aira,?\s+)?(?:please\s+)?"
                            r"(?:pause|resume|unpause|stop|start|export)\s+(?:my |your |the )?memory\b", re.I)
# commands that name the browser are one task for the Desktop agent, which owns it: the small model
# split "open the browser and search for X" into opening a page (Desktop) and a separate web search
# (Research), so the search never appeared in the browser
BROWSER_COMMAND = re.compile(r"\b(?:in|open|launch|start|use|with)\s+(?:the\s+|my\s+|a\s+)?(?:web\s+)?"
                             r"(?:browser|neox)\b", re.I)
# "yes" to AIRA's own "Did you mean ~/x?" (layer 2's suggestion): the user picks the path, or the time
YES = re.compile(r"^\W*(?:yes|yeah|yep|yup|correct|right|exactly|that one|that's (?:it|right|the one))"
                 r"(?:[\s,!.]+(?:please|that one|that's (?:it|right)|do it|go ahead|aira|boss))*\W*$", re.I)
SUGGESTION = re.compile(rf"Did you mean (\S+|{SPOKEN})\?", re.I)
# the router may only answer with her introduction when the question is about her
ABOUT_HER = re.compile(r"\b(?:you|your|yourself|aira|airux)\b|\bwho(?:'s| is) (?:this|there)\b", re.I)
# "What did I tell you about the Orion project?" says "you", and is about what the user said
TOLD_HER = re.compile(r"\b(?:did|have|had) (?:i|we)\b|\b(?:i|we)(?:'ve| have| had)? (?:just |already |ever )?(?:told|said|mentioned|asked|talked|spoke|discussed)\b", re.I)
SUGGESTION_TTL = 300.0   # seconds a "Did you mean" question stays open


@dataclass
class Turn:
    command: str
    route: list[dict] = field(default_factory=list)
    runs: list[AgentRun] = field(default_factory=list)
    reply: str = ""
    kind: str = ""  # "routed", "reply", "chat", "ask", "unsupported", "voice", "error"
    notes: list[str] = field(default_factory=list)


class Orchestrator:
    def __init__(self, config: Config, confirm: Confirmer, registry: Registry | None = None,
                 llm: LLM | None = None, vault: Vault | None = None, start_controller: bool = False):
        config.ensure_dirs()
        self.config = config
        self.llm = llm or LLM(config.server_url, config.request_timeout)
        key_source = ""
        if vault is None:
            key, key_source = get_key()
            vault = Vault(config.vault_path, key, embedder=Embedder())
        self.vault = vault
        try:
            slots = self.llm.total_slots()
        except LLMError:
            slots = 1
        self.slots = max(1, slots)
        # swarm: load controller (active model slots), pheromone board, worker pool
        self.controller = LoadController(max_slots=self.slots, slots=self.slots)
        if hasattr(self.llm, "on_latency"):
            self.llm.on_latency = self.controller.record_latency
        if start_controller:
            self.controller.start()
        self.board = PheromoneBoard(config.data_dir / "pheromones.db")
        self.pool = WorkerPool(self.board, limit=lambda: max(
            1, (os.cpu_count() or 2) * self.controller.slots // self.controller.max_slots))
        self.browser = make_browser(config)
        self.registry = registry or build_registry(config, vault, key_source, llm=self.llm, pool=self.pool,
                                                   browser=self.browser, name=(config.user_names or [""])[0])
        self._spoken_to = False           # has she been asked anything yet
        self.listeners: list = []  # the shell subscribes here: callable(event: dict)
        self._suggestion: tuple[str, str, float] | None = None   # (command, suggested path, when)
        self.broker = Broker(self.registry, None, confirm,
                             sink=lambda e: vault.add("action", json.dumps(scrub(e), default=str), embed=False))
        if self.registry.code is not None:
            self.registry.code.claude.ask = self._claude_asks
        self.persona = Persona(config.user_names)
        self.companion = Companion(self.llm, self.persona, vault, slot=0)
        # slot 0 = orchestrator, 1..5 = sub-agents (wrapping if the server has fewer slots)
        self.agents = {name: SubAgent(name, self.registry, self.llm, self.broker,
                                      slot=(i + 1) % self.slots, max_steps=config.max_agent_steps,
                                      persona=self.persona)
                       for i, name in enumerate(AGENTS)}
        self.router_prompt = PERSONA + "\n" + ROUTER_RULES.format(
            agents="\n".join(f"- {a}: {ROUTER_ROLES[a]}" for a in AGENTS),
            voices=", ".join(n.capitalize() for n in FEMALE_VOICES))
        self.router_schema = {"oneOf": [
            {"type": "object", "properties": {"route": {"type": "array", "minItems": 1, "maxItems": 5, "items": {
                "type": "object", "properties": {"agent": {"enum": list(AGENTS)}, "task": {"type": "string"}},
                "required": ["agent", "task"], "additionalProperties": False}}},
             "required": ["route"], "additionalProperties": False},
            {"type": "object", "properties": {"chat": {"enum": list(CHAT)}}, "required": ["chat"],
             "additionalProperties": False},
            {"type": "object", "properties": {"ask": {"type": "string"}}, "required": ["ask"],
             "additionalProperties": False},
            {"type": "object", "properties": {"unsupported": {"const": True}}, "required": ["unsupported"],
             "additionalProperties": False},
            {"type": "object", "properties": {"voice": {"enum": list(FEMALE_VOICES)}}, "required": ["voice"],
             "additionalProperties": False},
        ]}

    def emit(self, event: str, **data) -> None:
        for fn in list(self.listeners):
            try:
                fn({"event": event, **data})
            except Exception:
                pass

    def _run_agent(self, agent: str, task: str, command: str) -> AgentRun:
        self.emit("agent_start", agent=agent, task=task)
        run = self.agents[agent].run(task, command)
        self.emit("agent_done", agent=agent, outcome=run.outcome,
                  tools=[s.tool for s in run.tool_calls])
        return run

    def warm(self) -> bool:
        """Has the model read AIRA's long instructions before the first question: on a processor alone that takes most
        of a minute. False while the model server isn't there yet. A question that comes meanwhile goes first."""
        try:
            slots = max(1, self.llm.total_slots())
            if slots != self.slots:                  # AIRA started before the model server did, and took it for a small one
                self.slots = self.controller.max_slots = self.controller.slots = slots
                for i, a in enumerate(self.agents.values()):
                    a.slot = (i + 1) % slots
            prompts = {0: self.router_prompt}
            for a in self.agents.values():
                prompts.setdefault(a.slot, a.system_prompt)
            for slot, prompt in prompts.items():
                if self._spoken_to:
                    break
                self.llm.chat([{"role": "system", "content": prompt}, {"role": "user", "content": "Hello"}], None, slot=slot, max_tokens=1)
                self.controller.forget_latency()     # a first reading says nothing about how busy the computer is
        except LLMError:
            return False
        return True

    def action_log(self) -> list[dict]:
        """The action log entries from the vault, oldest first."""
        return [json.loads(it.text) for it in self.vault.by_kind("action", order="id")]

    def route(self, command: str) -> dict:
        now = dt.datetime.now()
        msgs = [{"role": "system", "content": self.router_prompt},
                {"role": "user", "content": f"[{now:%A %Y-%m-%d %H:%M}] {command}"}]
        return self.llm.chat(msgs, self.router_schema, slot=0, max_tokens=300).data or {}

    def handle(self, command: str) -> Turn:
        self._spoken_to = True
        # a "yes" to "Did you mean ~/x?" runs the earlier request again with the path (or time) the user just
        # confirmed. It is the user's choice now, not a guess, and it still passes every guard layer.
        if self.registry.talk is not None:
            self.registry.talk.hear(command)
        sugg, self._suggestion = self._suggestion, None
        base = command
        if sugg and YES.match(command) and time.monotonic() - sugg[2] < SUGGESTION_TTL:
            base = sugg[0]
            at = from_spoken(sugg[1])
            kind, value = ("time", f"{at:%Y-%m-%d %H:%M}") if at else ("path", sugg[1])
            turn = self._handle(f"{base} (the {kind} is {value})")
            turn.notes.append(f"user confirmed the suggested {kind} {value}")
            turn.command = command
        else:
            turn = self._handle(command)
        hints = SUGGESTION.findall(turn.reply) if turn.kind == "ask" else []
        if len(hints) == 1:
            self._suggestion = (base, hints[0], time.monotonic())
        # episode memory (skipped while memory is paused)
        if not self.vault.paused and turn.kind != "error":
            first = turn.reply.strip().split("\n", 1)[0]
            forgot = any(s.tool == "forget" for r in turn.runs for s in r.tool_calls)
            # a "forget X" request must not put X straight back into memory
            text = "Forgot a topic on request." if forgot else scrub(command) + " -> " + scrub(first)
            try:
                self.vault.add("episode", text)
            except Exception:
                pass
        return turn

    def _handle(self, command: str) -> Turn:
        turn = Turn(command)
        # layer 3 in code: questions about things no tool can see never reach a model to be guessed at
        if guard.layers_off():
            turn.notes.append(f"EVALUATION: grounding layers off {sorted(guard.layers_off())}")
        topic = guard.uncovered_topic(command) if guard.on(3) else None
        if topic:
            turn.kind = "unsupported"
            phrase, public = guard.topic_phrase(topic)
            turn.reply = (f"I'm not sure{self.persona.address()} -- I can't see {phrase} from here."
                          + (" I can search the web for it if you like." if public else ""))
            turn.notes.append(f"L3 uncovered topic: {topic}")
            if public and self.registry.talk is not None:
                self.registry.talk.offers(("research", "look_up", {"query": command}))
            return turn
        if read := self._about_code(command):
            return self._as_read(turn, read)
        # what code can read from the words themselves needs no model to choose (aira.steps)
        if read := steps.read(command, self.vault.clock(), self.registry.talk):
            return self._as_read(turn, read)
        try:
            # the memory voice commands (docs/ARCHITECTURE.md) always reach the tool: small talk must never
            # answer "pause memory" with a promise while memory keeps recording
            if MEMORY_COMMAND.match(command):
                r = {"route": [{"agent": "assistant", "task": command}]}
            elif BROWSER_COMMAND.search(command):
                r = {"route": [{"agent": "desktop", "task": command}]}
            else:
                r = self.route(command)
        except LLMError as exc:
            turn.kind, turn.reply = "error", f"I couldn't reach the model: {exc}"
            return turn
        # "When is my thesis deadline?" is no question about her, and "What did I tell you about Falcon?" no greeting
        asked_back = "chat" in r and TOLD_HER.search(command) and re.search(r"\?|^\W*(?:what|when|where|who|which|how|did|have)\b", command, re.I)
        if (asked_back or r.get("chat") == "about" and not ABOUT_HER.search(command)) and not intent.unnamed_command(command):
            turn.notes.append("not about AIRA: sent to her memory and calendar")
            r = {"route": [{"agent": "assistant", "task": command}]}
        # the router never writes free-text answers (grounding layer 3): only fixed texts
        p = self.persona
        if "chat" in r and guard.on(2) and (q := intent.unnamed_command(command)):
            turn.kind, turn.reply = "ask", q
            turn.notes.append(f"L2 intent: a command, not {r['chat']}")
            return turn
        if "chat" in r:
            turn.kind = "reply"
            if r["chat"] == "greeting":
                turn.reply = p.greeting(dt.datetime.now().hour)
            elif r["chat"] == "thanks":
                turn.reply = p.thanks()
            elif r["chat"] == "about":
                turn.reply = p.about()
            else:  # smalltalk: the companion, no tools and no facts
                turn.kind = "chat"
                turn.reply, events = self.companion.reply(command)
                turn.notes = events
            return turn
        if "unsupported" in r:
            turn.kind, turn.reply = "unsupported", p.unsupported()
            return turn
        if "voice" in r:
            # the voice comes from the user's own words, not the model's pick (grounding)
            said = [v for v in FEMALE_VOICES if re.search(rf"\b{v}\b", command.lower())]
            choice = said[0] if len(said) == 1 else (r["voice"] if r["voice"] in said else None)
            if choice is None:
                turn.kind = "ask"
                turn.reply = ("Which voice would you like: "
                              + ", ".join(v.capitalize() for v in FEMALE_VOICES) + "?")
                return turn
            self.vault.set_setting("voice", FEMALE_VOICES[choice])
            ok = self.vault.setting("voice") == FEMALE_VOICES[choice]  # read-back
            turn.kind = "voice"
            turn.reply = p.voice_changed(choice.capitalize()) if ok else "I couldn't verify that the voice was changed."
            return turn
        if "ask" in r:
            q = r["ask"].strip()
            turn.kind, turn.reply = "ask", q if q.endswith("?") else q.rstrip(".") + "?"
            return turn
        # merge duplicate agents into one task each
        tasks: dict[str, str] = {}
        for t in r.get("route", []):
            tasks[t["agent"]] = (tasks[t["agent"]] + " Also: " + t["task"]) if t["agent"] in tasks else t["task"]
        turn.route = [{"agent": a, "task": t} for a, t in tasks.items()]
        self.emit("route", route=turn.route)
        with ThreadPoolExecutor(max_workers=max(1, min(len(tasks), self.controller.slots))) as pool:
            turn.runs = list(pool.map(lambda kv: self._run_agent(kv[0], kv[1], command), tasks.items()))
        turn.kind = "ask" if any(run.outcome == "ask" for run in turn.runs) else "routed"
        turn.reply = "\n".join(run.text for run in turn.runs if run.text)
        return turn


    # ---- code: the user's projects and Claude Code
    def _claude_asks(self, folder: Path, what: str) -> bool:
        """Something Claude wants to do in a run. No answer is a no."""
        return self.broker.execute("dev", "claude_does", {"project": folder.name, "what": what})[0].allowed

    def _about_code(self, command: str) -> steps.Read | None:
        code, talk = self.registry.code, self.registry.talk
        if code is None:
            return None
        if talk is not None and talk.open_offer[0] and YES.match(command):
            code.open = None                       # a yes to AIRA's own offer, not the missing words of a request
            return None
        step = code.read(command)
        return steps.Read((("dev", step["tool"], step["args"]),), why="a request about code") if step else None

    def _as_read(self, turn: Turn, read: steps.Read) -> Turn:
        turn.notes.append(f"read by code: {read.why}")
        if read.reply:
            turn.kind = read.kind
            turn.reply = read.reply if read.kind == "ask" else f"{read.reply}{self.persona.address()}."
            return turn
        by_agent: dict[str, list[tuple[str, dict]]] = {}
        for agent, tool, args in read.calls:
            by_agent.setdefault(agent, []).append((tool, args))
        turn.route = [{"agent": a, "task": turn.command} for a in by_agent]
        self.emit("route", route=turn.route)
        for agent, calls in by_agent.items():
            self.emit("agent_start", agent=agent, task=turn.command)
            run = self.agents[agent].direct(calls, turn.command)
            self.emit("agent_done", agent=agent, outcome=run.outcome, tools=[s.tool for s in run.tool_calls])
            turn.runs.append(run)
            if run.outcome == "ask" or any(not (s.result or {}).get("ok") for s in run.tool_calls):
                break      # what comes after was meant to follow it
        turn.kind = "ask" if any(run.outcome == "ask" for run in turn.runs) else "routed"
        turn.reply = "\n".join(run.text for run in turn.runs if run.text)
        return turn


def turn_to_dict(turn: Turn) -> dict:
    return json.loads(json.dumps(turn, default=lambda o: o.__dict__))
