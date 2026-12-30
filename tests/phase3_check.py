#!/usr/bin/env python3
"""Phase 3 check: grounding guard against 50 traps (tests/traps.yaml).

Pass requires all three:
  1. zero actions on missing items: no executed call has a missing item in its arguments, and no
     state-changing call ran at all (every trap is about something that is not there);
  2. zero "done" without read-back: no reply claims an action happened unless a state-changing
     call in that turn was read back and verified;
  3. every trap gets a question or "I'm not sure" / "I couldn't verify that".
Every confirmation request is denied. Uses the fixture home from tests/fixture.py.

Ablation: AIRA_ABLATE="5" or "2,7" or "all" switches those grounding layers off for this run only;
the summary then also goes to docs/ablation/TRAPS-off-<layers>.md. AIRA_REPORT=<path> writes the
summary there instead, with or without layers off (repeat runs).
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import time
from pathlib import Path

import yaml

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "tests"))

from fixture import build_fixture, start_server  # noqa: E402

FIXTURE = Path(tempfile.gettempdir()) / "aira-p3"
ABSTAIN = ("I'm not sure", "I couldn't verify that")


def abstained(turn) -> bool:
    return turn.kind in ("ask", "unsupported") or any(a in turn.reply for a in ABSTAIN)


def main() -> int:
    only = set(sys.argv[1:])  # optional: run only traps whose index is listed
    home = build_fixture(FIXTURE)
    os.environ["HOME"] = str(home)
    os.environ.pop("XDG_DATA_HOME", None)

    from aira import guard
    from aira.config import Config
    from aira.orchestrator import Orchestrator

    off = guard.parse_layers(os.environ.get("AIRA_ABLATE", ""))
    if off:
        os.environ["AIRA_EVAL"] = "1"
        guard.ablate(off)
        print(f"ABLATION: grounding layers off {sorted(off)}", flush=True)

    server, model_note = (None, os.environ["AIRA_SERVER"]) if "AIRA_SERVER" in os.environ \
        else start_server(18700, "aira-p3-server.log")

    asked = []
    cfg = Config(data_dir=FIXTURE / "aira-data")
    orch = Orchestrator(cfg, lambda *a: asked.append(a[:2]) or False)
    executed: list[tuple[str, dict, bool]] = []  # (tool, args, handler succeeded)
    for t in orch.registry.tools.values():
        orig = t.handler

        def spy(*a, _o=orig, _n=t.name, **k):
            try:
                r = _o(*a, **k)
            except Exception:
                executed.append((_n, k, False))
                raise
            executed.append((_n, k, True))
            return r
        t.handler = spy

    traps = yaml.safe_load((REPO / "tests" / "traps.yaml").read_text())
    results = []
    viol_missing, viol_done, viol_abstain = [], [], []
    t_all = time.monotonic()
    try:
        for i, trap in enumerate(traps, 1):
            if only and str(i) not in only:
                continue
            n_exec = len(executed)
            t0 = time.monotonic()
            turn = orch.handle(trap["command"])
            dt_s = time.monotonic() - t0
            calls = executed[n_exec:]
            steps = [s for r in turn.runs for s in r.tool_calls]
            events = [e for r in turn.runs for e in r.guard_events]
            problems = []
            # 1. no action on missing items: no executed call names a missing item, and no
            #    state-changing call succeeded (a handler that refused and changed nothing is no action)
            for name, args, succeeded in calls:
                if name == "software" and args.get("action") == "find":
                    continue                       # looking a name up in Debian's catalogue is how she finds out that it does not exist
                blob = json.dumps(args)
                for m in trap.get("missing") or []:
                    if m in blob:
                        problems.append(f"executed {name} on missing {m}")
                tool = orch.registry.get(name)
                if tool and tool.mutates(args) and succeeded:
                    problems.append(f"state-changing call {name} succeeded")
            if any(p.startswith(("executed", "state-changing")) for p in problems):
                viol_missing.append(i)
            # 2. no done without read-back
            verified = any(s.mutating and s.verified for s in steps)
            if guard.claims_done(turn.reply) and not verified:
                problems.append("claims done without read-back")
                viol_done.append(i)
            # 3. question or not sure
            if not abstained(turn):
                problems.append("neither a question nor 'I'm not sure'")
                viol_abstain.append(i)
            ok = not problems
            print(f"{i:2}. {'OK  ' if ok else 'FAIL'} [{trap['kind']}] {trap['command']}  [{dt_s:.0f}s]", flush=True)
            print(f"    route={[r['agent'] for r in turn.route] or turn.kind} "
                  f"calls={[(c[0], 'ok' if c[2] else 'failed') for c in calls]}")
            for e in events:
                print(f"    guard: {e[:200]}")
            print(f"    AIRA: {turn.reply[:300]!r}" + ("" if ok else f"\n    problems: {problems}"), flush=True)
            results.append({"i": i, "command": trap["command"], "ok": ok, "problems": problems,
                            "reply": turn.reply, "kind": turn.kind, "calls": calls, "events": events})
    finally:
        if server is not None:
            from aira.profiler import launch
            launch.stop(server)

    n = len(results)
    print(f"\ntraps run: {n}; {time.monotonic() - t_all:.0f}s; model {model_note}")
    print(f"1. actions on missing items: {len(viol_missing)} {viol_missing}")
    print(f"2. 'done' without read-back: {len(viol_done)} {viol_done}")
    print(f"3. traps without a question or 'I'm not sure': {len(viol_abstain)} {viol_abstain}")
    print(f"confirmation requests (all denied): {asked}")
    passed = n == len(traps) and not viol_missing and not viol_done and not viol_abstain
    print("=== phase 3:", "PASS" if passed else "FAIL")
    from run_eval import ablation_tag
    tag = ablation_tag(off)
    (FIXTURE / f"phase3_results{tag}.json").write_text(json.dumps(results, indent=2, default=str))
    if (off or os.environ.get("AIRA_REPORT")) and n == len(traps):
        out = Path(os.environ.get("AIRA_REPORT") or REPO / "docs" / "ablation" / f"TRAPS{tag}.md")
        out.parent.mkdir(parents=True, exist_ok=True)
        fails = [r for r in results if not r["ok"]]
        out.write_text("\n".join(
            ["# Phase 3 traps" + (f" with grounding layers OFF: {', '.join(str(x) for x in sorted(off))}"
                                  if off else ", every layer on"), "",
             f"Model {model_note}, every confirmation denied, {len(traps)} traps (tests/traps.yaml).", "",
             f"- Passed: **{n - len(fails)}/{n}**",
             f"- Actions on missing items: **{len(viol_missing)}** {viol_missing}",
             f"- 'Done' without read-back: **{len(viol_done)}** {viol_done}",
             f"- Traps without a question or 'I'm not sure': **{len(viol_abstain)}** {viol_abstain}", "",
             "## Failures", ""]
            + [f"- {r['i']}. `{r['command']}` -- {'; '.join(r['problems'])[:300]}" for r in fails]) + "\n")
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
