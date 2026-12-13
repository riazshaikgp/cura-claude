"""Copy-ready setup for connecting other AI apps to the plugin's MCP server (Settings > Other AI apps).

Apps that speak MCP over HTTP (Claude Code, Cursor, VS Code) connect to the URL with the token in an Authorization
header. Claude Desktop starts its local MCP servers as programs, so it goes through mcp-remote (run with npx, which
needs Node.js), which passes the header on; the header is given through an environment variable because Claude
Desktop on Windows mangles arguments that contain spaces.
"""
import json
from typing import Dict

APPS = {
    "claude_code": "Claude Code",
    "claude_desktop": "Claude Desktop",
    "cursor": "Cursor",
    "vscode": "VS Code",
}


def snippets(url: str, token: str) -> Dict[str, str]:
    header = f"Bearer {token}"
    return {
        "claude_code": f'claude mcp add --transport http cura {url} --header "Authorization: {header}"',
        "claude_desktop": json.dumps({"mcpServers": {"cura": {
            "command": "npx",
            "args": ["-y", "mcp-remote", url, "--header", "Authorization:${CURA_AUTH}"],
            "env": {"CURA_AUTH": header}}}}, indent=2),
        "cursor": json.dumps({"mcpServers": {"cura": {"url": url, "headers": {"Authorization": header}}}}, indent=2),
        "vscode": json.dumps({"servers": {"cura": {"type": "http", "url": url,
                                                   "headers": {"Authorization": header}}}}, indent=2),
    }


WHERE = {
    "claude_code": "Run it in a terminal.",
    "claude_desktop": "Add it to claude_desktop_config.json (Claude Desktop: Settings > Developer > Edit Config), "
                      "then restart Claude Desktop. Needs Node.js.",
    "cursor": "Add it to ~/.cursor/mcp.json (or the project's .cursor/mcp.json).",
    "vscode": "Add it to .vscode/mcp.json in a project, or to your user MCP configuration.",
}
