# Claude Assistant for Cura

A Cura 5.11 plugin: an "Ask Claude" panel (Extensions → Claude Assistant → Open) that runs Claude Code
(`claude -p`) with only this plugin's Cura tools. Claude Code's built-in tools are switched off; the Cura tools
are served by an MCP server inside the plugin on 127.0.0.1 (random port, per-session bearer token).

- `ClaudeAssistant/` is the plugin (copy it to `%APPDATA%\cura\5.11\plugins\ClaudeAssistant\ClaudeAssistant` with `install.ps1`, Cura closed).
- `ClaudeAssistant/workspace_CLAUDE.md` is copied to `%LOCALAPPDATA%\ClaudeAssistant\workspace\CLAUDE.md`, the folder Claude Code runs in.
- `tests/test_mcp_with_claude.py` checks the tool server against the real Claude Code CLI with a fake tool.

Step 1 (this version): read-only tools `get_printer`, `get_scene`, `get_settings`, `search_settings`, plus `slice_and_report`.
Planned: change settings, move/scale/rotate/replace models, start/end G-code (with confirmation).
Needs Claude Code signed in on the command line (`claude auth login`).
