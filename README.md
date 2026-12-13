# Claude Assistant for Cura

A Cura 5.11 plugin: a "Claude" panel docked inside Cura's main window (left or right edge, resizable; toggled by
the "Claude" button next to Slice or Extensions → Claude Assistant → Show / hide panel) that runs Claude Code
(`claude -p`) with only this plugin's Cura tools. Claude Code's built-in tools are switched off; the Cura tools
are served by an MCP server inside the plugin on 127.0.0.1 (random port, per-session bearer token).

- `ClaudeAssistant/` is the plugin (copy it to `%APPDATA%\cura\5.11\plugins\ClaudeAssistant\ClaudeAssistant` with `install.ps1`, Cura closed).
- `ClaudeAssistant/workspace_CLAUDE.md` is copied to `%LOCALAPPDATA%\ClaudeAssistant\workspace\CLAUDE.md`, the folder Claude Code runs in.
- `tests/test_mcp_with_claude.py` checks the tool server against the real Claude Code CLI with a fake tool.

Tools: `get_printer`, `get_scene`, `get_settings`, `search_settings`, `slice_and_report`; `set_settings`,
`reset_settings`, `undo_settings_change` (user-changes layer only, Cura's hard limits enforced, no `machine_*`);
`transform_object` (rotate/mirror/scale/move in the printer frame, then drop to the plate), `arrange_plate`;
`view_plate` (pictures of Cura's 3D view from the current camera or iso/front/top/left/right, Claude panel hidden
while capturing, camera restored; shown in the chat and sent to Claude);
`clear_plate`, `remove_objects` (undoable with Ctrl+Z); `search_marketplace`, `install_plugin` (download, MD5 check,
then an Install/Decline card in the chat: only the user's click installs; Cura loads it after a restart);
`restart_cura` (Restart now / Not now card; Cura exits through its own exit checks once the reply ends, a hidden
PowerShell helper waits for the process to end and starts Cura again with the plate's files; the Claude session resumes); `find_models`, `open_model`; `printer_status` (Moonraker, read-only); `build_design`, `read_design`, `list_designs`
(OpenSCAD: Claude writes the script, the plugin renders it with a time limit, loads the STL, and renders iso/front/top
previews that appear in the chat and are sent back to Claude so it can check its own design).

The chat streams Claude's reply and its summarised thinking (collapsible) as they are written, shows each tool call
with its result (✓ / ✗), and renders Markdown.

Settings (panel → ⚙ Settings, stored in cura.cfg `[claude_assistant]`): default model folders, designs folder, web search
(Claude Code's WebSearch/WebFetch, on by default),
OpenSCAD location (found automatically when installed in Program Files).
Planned: start/end G-code (with confirmation).
Needs Claude Code signed in on the command line (`claude auth login`).

A Model drop-down under the prompt picks the Claude model (Default, Opus, Sonnet, Haiku: Claude Code aliases for
the newest of each; Fable is left out because it needs usage credits on a Pro plan); the line beside it shows the
model that answered last.

State across Cura restarts (`%LOCALAPPDATA%\ClaudeAssistant\state.json`, saved after every reply and when Cura closes):
the chat rows and Claude session id, and the plate (each object's file, position, orientation, scale). At start the
chat is shown again and continues, and the objects are reloaded and put back once Cura's printer and build volume
are ready. Both can be switched off in the settings. Objects made inside Cura and per-object settings aren't kept.
