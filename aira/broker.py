"""Permission broker: the only path from a proposed tool call to a handler.

- Unknown tools and arguments that fail the tool's schema are rejected.
- Risk is computed in code (Tool.risks); anything in CONFIRM runs only after the
  confirm callback returns True. Read-only and plain writes run freely.
- Every request, decision and outcome is appended to the action log (JSON lines).
"""
from __future__ import annotations

import json
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from .approval import hands_free
from .tools.base import Registry, Risk, ToolError, ToolResult

# confirm(agent, tool_name, args, risks) -> bool
Confirmer = Callable[[str, str, dict, set[Risk]], bool]


def deny_all(agent: str, tool: str, args: dict, risks: set[Risk]) -> bool:
    return False


@dataclass
class Decision:
    allowed: bool
    reason: str
    risks: set[Risk]


class Broker:
    def __init__(self, registry: Registry, log_path: Path | None, confirm: Confirmer = deny_all,
                 sink: Callable[[dict], None] | None = None):
        """Log to `sink` (the encrypted vault's action log) when given, else to the JSON-lines file
        at `log_path`. Never both: the action log must not exist in plain text next to the vault."""
        self.registry = registry
        self.log_path = None if sink is not None else log_path
        self.confirm = confirm
        self.sink = sink
        self._lock = threading.Lock()

    # ----- validation (mirrors the grammar; the broker never trusts the caller) -----
    def validate(self, tool_name: str, args: dict) -> str | None:
        tool = self.registry.get(tool_name)
        if tool is None:
            return f"unknown tool {tool_name!r}"
        if not isinstance(args, dict):
            return "arguments must be an object"
        known = tool.params | tool.by_code
        extra = set(args) - set(known)
        if extra:
            return f"unexpected arguments {sorted(extra)}"
        missing = [k for k in tool.required if k not in args]
        if missing:
            return f"missing arguments {missing}"
        for k, v in args.items():
            spec = known[k]
            t = spec.get("type")
            if t == "string" and not isinstance(v, str):
                return f"{k} must be a string"
            if t == "integer" and (not isinstance(v, int) or isinstance(v, bool)):
                return f"{k} must be an integer"
            if t == "boolean" and not isinstance(v, bool):
                return f"{k} must be true or false"
            if t == "array":
                if not isinstance(v, list):
                    return f"{k} must be a list"
                if spec.get("items", {}).get("type") == "string" and not all(isinstance(x, str) for x in v):
                    return f"{k} must be a list of strings"
                if "maxItems" in spec and len(v) > spec["maxItems"]:
                    return f"{k} has more than {spec['maxItems']} items"
            if "enum" in spec and v not in spec["enum"]:
                return f"{k} must be one of {spec['enum']}"
            if t == "integer":
                if "minimum" in spec and v < spec["minimum"]:
                    return f"{k} must be >= {spec['minimum']}"
                if "maximum" in spec and v > spec["maximum"]:
                    return f"{k} must be <= {spec['maximum']}"
        return None

    def decide(self, agent: str, tool_name: str, args: dict, untrusted: bool = False) -> Decision:
        """untrusted: this run already read text somebody else may have written (Tool.untrusted), so an
        instruction could be hidden in it. Then every change needs a yes, not only the risky ones."""
        err = self.validate(tool_name, args)
        if err:
            return Decision(False, f"rejected: {err}", set())
        tool = self.registry.get(tool_name)
        assert tool is not None
        if tool.agent != agent:
            return Decision(False, f"rejected: {tool_name} belongs to the {tool.agent} agent, not {agent}", set())
        try:
            risks = tool.risks(args)
        except Exception as exc:  # a risk function that fails must not let the call through
            return Decision(False, f"rejected: could not assess risk: {exc}", {Risk.EXEC})
        if not tool.risky(args, untrusted):
            return Decision(True, "auto: no confirmation needed", risks)
        answer = self.confirm(agent, tool_name, args, risks)
        if answer == "hands-free":            # heard by an open microphone: enough for a few small things only, and never after reading a page
            if hands_free(tool_name, args) and not untrusted:
                return Decision(True, "confirmed by user (by name, hands-free)", risks)
            return Decision(False, "denied: this needs a click or the talk key", risks)
        if answer:
            return Decision(True, "confirmed by user", risks)
        return Decision(False, "denied: user did not confirm", risks)

    def execute(self, agent: str, tool_name: str, args: dict,
                untrusted: bool = False) -> tuple[Decision, ToolResult]:
        t0 = time.time()
        decision = self.decide(agent, tool_name, args, untrusted)
        if not decision.allowed:
            result = ToolResult(False, error=decision.reason)
        else:
            tool = self.registry.get(tool_name)
            assert tool is not None
            try:
                result = ToolResult(True, data=tool.handler(**args))
            except ToolError as exc:
                result = ToolResult(False, error=str(exc))
            except Exception as exc:  # report, never hide
                result = ToolResult(False, error=f"{type(exc).__name__}: {exc}")
        tool = self.registry.get(tool_name)
        logged_args = {k: "[forgotten]" for k in args} if tool is not None and tool.redact_log else args
        self._log({"ts": t0, "agent": agent, "tool": tool_name, "args": logged_args,
                   "risks": sorted(r.value for r in decision.risks), "allowed": decision.allowed,
                   "decision": decision.reason, "ok": result.ok, "error": result.error or None,
                   "ms": round((time.time() - t0) * 1000)})
        return decision, result

    def _log(self, entry: dict) -> None:
        if self.sink is not None:
            self.sink(entry)  # a failure to log must surface, not pass silently
            return
        if self.log_path is None:
            raise RuntimeError("broker has no action log")
        line = json.dumps(entry, default=str)
        with self._lock:
            self.log_path.parent.mkdir(parents=True, exist_ok=True)
            with self.log_path.open("a") as f:
                f.write(line + "\n")
