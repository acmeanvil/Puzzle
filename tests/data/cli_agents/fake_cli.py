"""A stand-in for a coding-agent CLI (tests/test_cli_agents.py): records its arguments,
its input and the MCP file it was given, then prints a recorded stream line by line."""

import json
import os
import sys
import time

record = {
    "argv": sys.argv[1:],
    "stdin": sys.stdin.read(),
    "cwd": os.getcwd(),
    "env": {k: v for k, v in os.environ.items() if k == "ENABLE_CLAUDEAI_MCP_SERVERS"},
}
if "--mcp-config" in sys.argv:
    with open(sys.argv[sys.argv.index("--mcp-config") + 1], encoding="utf-8") as f:
        record["mcp"] = json.load(f)
if os.path.exists(os.path.join(".agents", "mcp_config.json")):  # Antigravity's workspace
    with open(os.path.join(".agents", "mcp_config.json"), encoding="utf-8") as f:
        record["mcp"] = json.load(f)
if "--settings" in sys.argv and os.path.isfile(sys.argv[sys.argv.index("--settings") + 1]):
    with open(sys.argv[sys.argv.index("--settings") + 1], encoding="utf-8") as f:
        record["settings"] = json.load(f)
with open(os.environ["FAKE_RECORD"], "w", encoding="utf-8") as f:
    json.dump(record, f)
pause = float(os.environ.get("FAKE_PAUSE", "0"))
with open(os.environ["FAKE_STREAM"], encoding="utf-8") as f:
    for line in f:
        sys.stdout.write(line)
        sys.stdout.flush()
        time.sleep(pause)
sys.exit(int(os.environ.get("FAKE_EXIT", "0")))
