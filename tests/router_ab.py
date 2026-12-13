#!/usr/bin/env python3
"""Router-only A/B: which agent(s) the router picks for the 200 evaluation commands, per prompt.

Only the router runs (no agents, no tools), so one pass takes a few minutes. Prompts compared:
  current         the router prompt the code builds today
  <name>=<dir>    a router prompt rebuilt from an older aira/orchestrator.py and aira/agents.py in
                  <dir> (e.g. from `git show <commit>:aira/orchestrator.py`)
Scored: tool and multi commands (the routed agents must include the expected one; for multi, all
of them) and chat commands (must come back as chat or voice). Questions and "unsupported" count as
misses here; the full evaluation judges them.

  tests/router_ab.py [repeats=3] [name=dir ...]
"""
from __future__ import annotations

import ast
import os
import sys
import tempfile
from collections import Counter
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
FIXTURE = Path(tempfile.gettempdir()) / "aira-router-ab"


def old_prompt(d: Path, persona: str, voices: str) -> str:
    """Rebuild the router prompt from an older orchestrator.py and agents.py."""
    def const(src: Path, name: str):
        for node in ast.parse(src.read_text()).body:
            if isinstance(node, ast.Assign) and any(getattr(t, "id", "") == name for t in node.targets):
                return ast.literal_eval(node.value)
        raise KeyError(name)
    rules = const(d / "orchestrator.py", "ROUTER_RULES")
    roles = const(d / "agents.py", "ROLES")
    agents = "\n".join(f"- {a}: {roles[a].split(': ', 1)[1]}" for a in roles)
    return persona + "\n" + rules.format(agents=agents, voices=voices)


def expected(case: dict):
    if case["kind"] == "chat":
        return "chat"
    want = case.get("agent") if case["kind"] == "tool" else [e["agent"] for e in case["expect"]]
    return want


def score(case: dict, r: dict) -> bool:
    want = expected(case)
    if want == "chat":
        return "chat" in r or "voice" in r
    got = {t["agent"] for t in r.get("route", [])}
    if case["kind"] == "multi":
        return set(want) <= got
    return bool(got & (set(want) if isinstance(want, list) else {want}))


def main() -> int:
    args = sys.argv[1:]
    repeats = int(args.pop(0)) if args and args[0].isdigit() else 3
    from run_eval import build_eval_fixture
    home = build_eval_fixture(FIXTURE)
    os.environ["HOME"] = str(home)
    from fixture import start_server

    from aira.agents import PERSONA
    from aira.config import Config
    from aira.orchestrator import BROWSER_COMMAND, MEMORY_COMMAND, Orchestrator
    from aira.tts import FEMALE_VOICES

    server, _ = (None, os.environ["AIRA_SERVER"]) if "AIRA_SERVER" in os.environ \
        else start_server(18901, "aira-router-ab-server.log")
    try:
        orch = Orchestrator(Config(data_dir=FIXTURE / "aira-data"), lambda *a: False)
        voices = ", ".join(n.capitalize() for n in FEMALE_VOICES)
        prompts = {"current": orch.router_prompt}
        for spec in args:
            name, d = spec.split("=", 1)
            prompts[name] = old_prompt(Path(d), PERSONA, voices)
        all_cases = yaml.safe_load((Path(__file__).parent / "eval.yaml").read_text())
        numbered = [(i + 1, c) for i, c in enumerate(all_cases) if c["kind"] in ("tool", "multi", "chat")]
        results: dict[str, list[int]] = {}
        misses: dict[str, Counter] = {}
        for name, prompt in prompts.items():
            orch.router_prompt = prompt
            results[name], misses[name] = [], Counter()
            for rep in range(repeats):
                ok = 0
                for i, case in numbered:
                    cmd = case["command"]
                    if MEMORY_COMMAND.match(cmd) or BROWSER_COMMAND.search(cmd):
                        ok += 1   # decided in code before the router, the same for every prompt
                        continue
                    r = orch.route(cmd)
                    if score(case, r):
                        ok += 1
                    else:
                        misses[name][(i, cmd, str(r)[:80])] += 1
                results[name].append(ok)
                print(f"{name} repeat {rep + 1}: {ok}/{len(numbered)}", flush=True)
        print(f"\nrouter A/B on {len(numbered)} tool, multi and chat commands, {repeats} repeats")
        for name in prompts:
            print(f"  {name:10} {results[name]}  prompt {len(prompts[name])} chars")
            for (i, cmd, r), n in sorted(misses[name].items()):
                print(f"     miss {n}/{repeats}  {i}. {cmd[:60]}  -> {r}")
    finally:
        if server is not None:
            from aira.profiler import launch
            launch.stop(server)
    return 0


if __name__ == "__main__":
    sys.exit(main())
