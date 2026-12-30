"""Claude Code runs this before every action of a run AIRA started: it asks AIRA, and without a clear yes the action is blocked.

A program of its own with nothing but Python's own library, because it starts many times per run. Its input is Claude Code's PreToolUse event;
where AIRA listens and the key of this run come from the environment. Whatever goes wrong here ends in "blocked", never in "allowed".
"""
import json
import os
import socket
import sys


def ask(event: dict, where: str) -> dict:
    port, key = where.split(":", 1)
    with socket.create_connection(("127.0.0.1", int(port)), timeout=5) as s:
        s.settimeout(900)                                 # the user may need a while to answer; AIRA herself gives up long before
        s.sendall(json.dumps({"key": key, "event": event}).encode("utf-8") + b"\n")
        got = b""
        while not got.endswith(b"\n"):
            more = s.recv(65536)
            if not more:
                raise ConnectionError("AIRA is gone")
            got += more
    return json.loads(got)


def main() -> int:
    try:
        event = json.loads(sys.stdin.buffer.read().decode("utf-8"))
        answer = ask(event, os.environ["AIRA_RUN"])
        yes, why = answer.get("allow") is True, str(answer.get("why", ""))[:500]
    except Exception as exc:
        print(f"Blocked: AIRA did not answer ({type(exc).__name__}). Stop here and say so.", file=sys.stderr)
        return 2
    print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "allow" if yes else "deny", "permissionDecisionReason": why}}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
