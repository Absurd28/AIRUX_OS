"""Tool definitions, risk classes and the registry.

A tool's risk is computed in code from its definition and the actual arguments (for example
write_file on an existing path is an overwrite). The model never decides risk.
Handlers are only reachable through the permission broker (aira.broker).
"""
from __future__ import annotations

import enum
import os
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

MAX_TOOLS_PER_AGENT = 8
# Tuned after phase 6: the Desktop agent gets a 9th tool, the browser; after phase 9 the System agent
# gets a 9th, `security` (Phagos, the antivirus), and a 10th, `hardware` (AIRUX Drivers); the Assistant
# agent gets a 9th, `phone` (AIROX Connect).
TOOL_CAP = {"desktop": 9, "system": 10, "assistant": 9}


def tool_cap(agent: str) -> int:
    return TOOL_CAP.get(agent, MAX_TOOLS_PER_AGENT)
AGENTS = ("system", "desktop", "dev", "research", "assistant")


class Risk(str, enum.Enum):
    READ = "read"                    # no change to anything
    WRITE = "write"                  # creates or changes something reversibly (new file, git commit)
    DELETE = "delete"
    OVERWRITE = "overwrite"
    INSTALL = "install"
    NETWORK_CHANGE = "network_change"
    SEND_OFF = "send_off_machine"    # any data leaves the machine (includes search queries)
    ROOT = "root"
    EXEC = "exec"                    # arbitrary command chosen by the model
    STOP = "stop"                    # ends a running program or service (its unsaved work is lost)


# docs/ARCHITECTURE.md: delete, overwrite, install, network changes, sending anything off the machine,
# and anything needing root require confirmation. Arbitrary commands too: they can do any of these.
# Ending a program or stopping a service (Task Manager, AIROX Connect) too: unsaved work is lost.
CONFIRM = frozenset({Risk.DELETE, Risk.OVERWRITE, Risk.INSTALL, Risk.NETWORK_CHANGE,
                     Risk.SEND_OFF, Risk.ROOT, Risk.EXEC, Risk.STOP})


@dataclass
class ToolResult:
    ok: bool
    data: Any = None
    error: str = ""

    def to_dict(self) -> dict:
        return {"ok": self.ok, "data": self.data} if self.ok else {"ok": False, "error": self.error}


class ToolError(Exception):
    """Raised by handlers for expected failures; reported to the user plainly."""


@dataclass
class Tool:
    name: str
    agent: str
    description: str
    params: dict                              # JSON schema "properties"
    required: list[str]
    handler: Callable[..., Any]
    risk: Callable[[dict], set[Risk]] | frozenset[Risk] = frozenset({Risk.READ})
    # grounding layer 2: things the call refers to, as (kind, value, exists)
    entities: Callable[[dict], list[tuple[str, str, bool]]] | None = None
    # layer 2, intent (aira.intent): the existing path this call changes, if any
    changes_path: Callable[[dict], str | None] | None = None
    # layer 2, intent: for a tool that adds a schedule entry, the upcoming entries these words fit
    existing_entries: Callable[[list[str]], list[str]] | None = None
    # layer 2, intent: the argument that holds a new entry's time, which must be the user's
    new_time: str | None = None
    # grounding layer 6: after a successful call, check the new state -> (verified, detail)
    readback: Callable[[dict, Any], tuple[bool, str]] | None = None
    # whether a successful call changes state (and so may only be reported "done" after read-back)
    changes_state: bool | Callable[[dict], bool] = False
    # log this call's arguments as "[forgotten]" (e.g. forget: the topic must not be kept)
    redact_log: bool = False

    def mutates(self, args: dict) -> bool:
        return self.changes_state(args) if callable(self.changes_state) else self.changes_state

    def risks(self, args: dict) -> set[Risk]:
        r = self.risk(args) if callable(self.risk) else self.risk
        return set(r) or {Risk.READ}

    def needs_confirmation(self, args: dict) -> bool:
        return bool(self.risks(args) & CONFIRM)

    def args_schema(self) -> dict:
        return {"type": "object", "properties": self.params, "required": self.required,
                "additionalProperties": False}

    def signature(self) -> str:
        ps = ", ".join(f"{k}{'' if k in self.required else '?'}" for k in self.params)
        return f"{self.name}({ps}): {self.description}"


@dataclass
class Registry:
    tools: dict[str, Tool] = field(default_factory=dict)
    # AIRA's own registry has her five agents. The Task Manager and AIROX Connect build their own
    # registries (callers "taskmgr", "connect") so their actions pass the same broker without
    # becoming tools the model can route to.
    agents: tuple[str, ...] = AGENTS

    def add(self, tool: Tool) -> Tool:
        if tool.name in self.tools:
            raise ValueError(f"duplicate tool {tool.name}")
        if tool.agent not in self.agents:
            raise ValueError(f"unknown agent {tool.agent}")
        # the cap keeps a model agent's prompt small; registries no model routes to are not capped
        if tool.agent in AGENTS and len(self.for_agent(tool.agent)) >= tool_cap(tool.agent):
            raise ValueError(f"agent {tool.agent} already has {tool_cap(tool.agent)} tools")
        self.tools[tool.name] = tool
        return tool

    def for_agent(self, agent: str) -> list[Tool]:
        return [t for t in self.tools.values() if t.agent == agent]

    def get(self, name: str) -> Tool | None:
        return self.tools.get(name)


# ---------- helpers shared by tool modules ----------

def S(desc: str, **extra) -> dict:
    return {"type": "string", "description": desc, **extra}


def I(desc: str, minimum: int | None = None, maximum: int | None = None) -> dict:
    d: dict = {"type": "integer", "description": desc}
    if minimum is not None:
        d["minimum"] = minimum
    if maximum is not None:
        d["maximum"] = maximum
    return d


def expand(path: str) -> Path:
    """Expand ~ and $VARS. Relative paths are relative to the user's home, never guessed.

    "~name" means user name's home; if no such user exists the path is rejected with a hint
    instead of being silently treated as a file called "~name".
    """
    raw = path.strip()
    if raw.startswith("~") and not raw.startswith("~/") and raw != "~":
        user = raw[1:].split("/", 1)[0]
        if os.path.expanduser("~" + user) == "~" + user:  # no such user
            raise ToolError(f"ambiguous path {raw!r}: there is no user {user!r}. "
                            f"For a path in the home folder write ~/{raw[1:]}")
    p = Path(os.path.expandvars(os.path.expanduser(raw)))
    return p if p.is_absolute() else Path.home() / p


def run(cmd: list[str], timeout: float = 60, cwd: str | Path | None = None,
        input_text: str | None = None) -> str:
    """Run a command without a shell. Raises ToolError with stderr on failure."""
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, cwd=cwd,
                           input=input_text)
    except FileNotFoundError as exc:
        raise ToolError(f"command not found: {cmd[0]}") from exc
    except subprocess.TimeoutExpired as exc:
        raise ToolError(f"{cmd[0]} timed out after {timeout:.0f}s") from exc
    if r.returncode != 0:
        msg = (r.stderr or r.stdout).strip()[-800:]
        raise ToolError(f"{' '.join(cmd[:3])} failed (exit {r.returncode}): {msg}")
    return r.stdout


def privileged(cmd: list[str]) -> list[str]:
    """Prefix sudo -n when not root: never prompts; fails plainly if not permitted."""
    return cmd if os.geteuid() == 0 else ["sudo", "-n", *cmd]


def exists_path(path: str, kind: str = "path") -> tuple[str, str, bool]:
    """Entity triple for a path; an ambiguous ~name path counts as missing."""
    try:
        return (kind, path, expand(path).exists())
    except ToolError:
        return (kind, path, False)


def exists_dir(path: str, kind: str = "folder") -> tuple[str, str, bool]:
    try:
        return (kind, path, expand(path).is_dir())
    except ToolError:
        return (kind, path, False)


def parent_dir(path: str) -> tuple[str, str, bool]:
    try:
        p = expand(path)
    except ToolError:
        return ("folder", path, False)
    return ("folder", str(p.parent), p.parent.is_dir())


def truncate(text: str, limit: int = 4000) -> str:
    return text if len(text) <= limit else text[:limit] + f"\n... [{len(text) - limit} more characters]"
