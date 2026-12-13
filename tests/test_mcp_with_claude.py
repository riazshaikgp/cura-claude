"""End-to-end check of mcp_server.py with the real Claude Code CLI, outside Cura (fake tool, no Cura imports).

    uv run --python 3.12 python tests/test_mcp_with_claude.py
"""
import json
import os
import shutil
import subprocess
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "AIPrintAssistant"))
from mcp_server import McpServer  # noqa: E402

calls = []


def call(name, args):
    calls.append((name, args))
    if name == "echo_plate":
        return {"objects": [{"name": "test_cube.stl", "size_mm": {"x": 20, "y": 20, "z": 20}}], "echo": args.get("word")}
    raise KeyError(name)


tools = [{"name": "echo_plate", "description": "Return the objects on the build plate and echo a word.",
          "inputSchema": {"type": "object", "properties": {"word": {"type": "string"}}, "required": ["word"],
                          "additionalProperties": False}}]
srv = McpServer(tools, call, print)
srv.start()
cfg = json.dumps({"mcpServers": {"cura": {"type": "http", "url": srv.url, "headers": {"Authorization": f"Bearer {srv.token}"}}}})
claude = shutil.which("claude") or os.path.expanduser("~/.local/bin/claude.exe")
cmd = [claude, "-p", "Call echo_plate with word 'pineapple', then tell me the object name and its size in one line.",
       "--output-format", "stream-json", "--verbose", "--mcp-config", cfg, "--strict-mcp-config",
       "--tools", "", "--allowedTools", "mcp__cura"]
p = subprocess.run(cmd, cwd=os.path.dirname(__file__), stdin=subprocess.DEVNULL, capture_output=True, timeout=180)
final, tools_seen, session = None, None, None
for line in p.stdout.decode("utf-8", "replace").splitlines():
    try:
        ev = json.loads(line)
    except ValueError:
        continue
    if ev.get("type") == "system" and ev.get("subtype") == "init":
        tools_seen, session = ev.get("tools"), ev.get("session_id")
        print("mcp servers:", ev.get("mcp_servers"))
    if ev.get("type") == "result":
        final = ev
srv.stop()
print("exit", p.returncode, "| tools offered:", tools_seen, "| session:", bool(session))
print("tool calls received:", calls)
print("result:", final and final.get("subtype"), "|", final and (final.get("result") or "")[:300])
if p.returncode != 0:
    print("stderr:", p.stderr.decode("utf-8", "replace")[-1500:])
ok = calls and calls[0][1].get("word") == "pineapple" and final and final.get("subtype") == "success"
print("PASS" if ok else "FAIL")
sys.exit(0 if ok else 1)
