# Claude Assistant for Cura

A Cura 5.11 plugin: a "Claude" panel docked inside Cura's main window (left or right edge, resizable; toggled by
the "Claude" button next to Slice or Extensions → Claude Assistant → Show / hide panel) that runs Claude Code
(`claude -p`) with only this plugin's Cura tools. Claude Code's built-in tools are switched off; the Cura tools
are served by an MCP server inside the plugin on 127.0.0.1 (random port, per-session bearer token).

- `ClaudeAssistant/` is the plugin (copy it to `%APPDATA%\cura\5.11\plugins\ClaudeAssistant\ClaudeAssistant` with `install.ps1`, Cura closed).
- Or build `dist\ClaudeAssistant-<version>.curapackage` with `uv run --python 3.12 python build_package.py` and drag it
  onto Cura's window; Cura installs it (replacing an `install.ps1` copy) when it restarts.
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
Needs Claude Code signed in on the command line (`claude auth login`).

A Model drop-down under the prompt picks the Claude model (Default, Opus, Sonnet, Haiku: Claude Code aliases for
the newest of each; Fable is left out because it needs usage credits on a Pro plan); the line beside it shows the
model that answered last.

State across Cura restarts (`%LOCALAPPDATA%\ClaudeAssistant\state.json`, saved after every reply and when Cura closes):
the chat rows and Claude session id, and the plate (each object's file, position, orientation, scale). At start the
chat is shown again and continues, and the objects are reloaded and put back once Cura's printer and build volume
are ready. Both can be switched off in the settings. Objects made inside Cura and per-object settings aren't kept.

Printing: `send_to_printer` (slices, writes G-code with Cura's own writer, uploads to the active printer's Moonraker;
starting needs a Start print card; refuses while the printer is busy), `print_control` (pause / resume / cancel, each
approved), `switch_printer`. Post-processing scripts are not applied to files sent this way.
Start/end G-code: `get_machine_gcode`, `change_machine_gcode` (approve a diff; old text backed up in
`%LOCALAPPDATA%\ClaudeAssistant\gcode-backups`).
Per object: `set_object_settings`, `clear_object_settings`, `add_region` (support blocker / enforcer / modifier /
cutting box attached to a model). `compare_slices` slices up to 6 setting variants and restores the settings.
Designs with OpenSCAD Customizer parameters (`w = 40; // [10:1:100] Width`) get a card with sliders; releasing a
slider rebuilds the part without Claude, and Claude is told on the next prompt.
Pictures can be attached (📎 or drag onto the panel); they are sent with the prompt through Claude Code's
stream-json input (scaled to 1568 px, kept in `%LOCALAPPDATA%\ClaudeAssistant\attachments`).
Each reply ends with its time, tokens and estimated API cost (on a subscription this is an estimate, not a charge).

BOSL2 (optional; v2.0.791 installed 2026-12-13 at the user's request although its README calls it beta) lives in
`%USERPROFILE%\OneDrive\Documents\OpenSCAD\libraries\BOSL2` (only the top-level .scad files, LICENSE and README from
the release archive). When it is found, Claude is told to use it (rounding, threads, screws, gears, hinges, snap fits).
If it is missing, Settings shows an "Install BOSL2" button: it downloads the latest GitHub release and installs the
same files into OpenSCAD's own user library path (from `openscad --info`).

Calibration: `calibration_tower` (temperature / flow / speed / fan / pressure-advance tower with labelled bands; the
band plan is saved as `<design>.calibration.json` and applied by `send_to_printer`, which inserts M104 / M221 / M220 /
M106 / SET_PRESSURE_ADVANCE at each band and drops Cura's later M104/M109 or M106/M107 for temperature/fan towers).
Profiles: `list_changes`, `list_profiles`, `save_profile` (Cura's create-from-current), `use_profile` (no dialog;
unsaved overrides stay). Chat: Effort drop-down (low…max) beside the model; multi-line prompt (Shift+Enter).
Self-test (Settings): every tool once against a test part and blocker, change-and-undo, slice, optional Haiku round
trip, clean-up, and a check that the plate and settings match what they were. Logged to cura.log too.

OpenSCAD can be installed from Settings too ("Install OpenSCAD 2021.01", shown when it isn't found): the portable zip
from files.openscad.org, checked against its published SHA-256 (fixed in `settings.OPENSCAD_PORTABLE`), unpacked into
`%LOCALAPPDATA%\ClaudeAssistant\openscad` (no installer, no administrator rights) and set as the OpenSCAD location.

Other plugins: `get_post_processing` / `set_post_processing` drive Cura's bundled Post Processing scripts (Pause at
Height, Filament Change, Change/Tweak at Z, Time Lapse, ...) through the plugin's own object: scripts are stored in the
printer's `post_processing_scripts` metadata exactly as the Modify G-Code window stores them, and "Undo this reply"
puts them back. `send_to_printer` now emits Cura's `OutputDeviceManager.writeStarted` before writing the G-code, as a
save or a print from Cura does, so Post Processing, Arc Welder and Klipper Settings apply their G-code changes (each
marks the slice as done, so nothing is applied twice); the Start print card lists what was applied. That signal also
reaches Cura's anonymous slice statistics, which send only when "Send (anonymous) print information" is on, as for
any save. `list_plugins` lists the installed plugins with their menu items, the settings they add (read from their
`*.def.json`, changed with `set_settings`) and whether they hook G-code writing; `open_plugin_window` opens a plugin's
Extensions-menu item (e.g. HellaFusion); `auto_slicing` reads or switches `general/auto_slice` (what Pause Backend
toggles). `add_tabs` adds anti-warping tabs: discs (default 10 mm, two layers) attached to a model at the sharp
corners of its convex footprint, or at given positions; Cura's Remove Mesh Intersection keeps the overlap from
printing twice.

Preview: `show_layer` opens the Preview stage (slicing first if needed), waits for the layer view, and sets the layer
slider to a layer number (as the slider shows it, from 1) or to the layer containing a height (from the slice's own
layer heights, so adaptive layers and rafts count); `from_layer` sets the slider's bottom. With `look=true` it also
returns a picture of that view.

Follow print (button under the prompt): keeps Cura's Preview layer slider on the layer the active printer is printing.
It starts only when the plate matches the print on that printer through Moonraker: the same objects by name (Klipper's
`exclude_object` list, or the file name when the file has none), each object's footprint within 1.5 mm / 3 % (either
way round), and the print's height (file metadata) within 0.6 mm / 2 %; otherwise the line beside the button says
why. The layer is the sliced layer containing the printer's G-code Z (the lower of the last two readings, to skip
Z-hops), polled every 3 s on a worker thread (`follow.py`). It stops by itself when the print ends, the plate or
active printer changes, the user moves the slider or leaves Preview, or the printer stops answering.
