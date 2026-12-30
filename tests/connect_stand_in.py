#!/usr/bin/python3
"""Takes the place of Claude Code in tests/connect_check.py: it asks AIRA's hook before it reads a file, as the real one does, and then works until it is stopped."""
import json
import subprocess
import sys
import time

hook = json.loads(sys.argv[sys.argv.index("--settings") + 1])["hooks"]["PreToolUse"][0]["hooks"][0]
sys.stdin.read()
what = {"file_path": "lamp.py"}
print(json.dumps({"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "Read", "input": what}]}}), flush=True)
subprocess.run([hook["command"], *hook["args"]], input=json.dumps({"tool_name": "Read", "tool_input": what}).encode(), capture_output=True)
subprocess.Popen(["setsid", "sleep", "42427"])
time.sleep(600)
