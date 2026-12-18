# AI Print Assistant for Cura

An unofficial Cura 5 plugin that puts an AI chat panel inside Cura's main window. Anthropic's Claude answers,
through Claude Code (`claude -p`), with only this plugin's Cura tools: it can read and change the plate and settings, slice, design parts in OpenSCAD,
drive Cura's other plugins, and print through Moonraker (Klipper) or OctoPrint. Claude Code's built-in tools (files, shell) are switched off;
the Cura tools are served by an MCP server inside the plugin on 127.0.0.1 (random port, per-session bearer token).

Not made by or affiliated with Anthropic or UltiMaker. Licensed under the LGPLv3 (`AIPrintAssistant/LICENSE`, with the
GPLv3 it builds on in `AIPrintAssistant/COPYING`).

**Your data:** Claude runs through your own Claude Code sign-in. Your prompts, attached pictures, and what the tools
return (Cura settings, plate pictures, printer status and what Claude reads from your printers, such as their
config files and console, design files) go to Anthropic as part of the conversation. The
plugin itself sends nothing anywhere else. It contacts only your own printers (Moonraker or OctoPrint), the UltiMaker Marketplace
when Claude searches it, and the download sites of the OpenSCAD and BOSL2 installers when you press their buttons.

![Designing a wall hook from a description, then checking it](marketplace/demo.gif)

| Design with sliders | Model check and orientation | Follow print |
|---|---|---|
| ![Design card with sliders](marketplace/screenshot-design.png) | ![Model check reply](marketplace/screenshot-check.png) | ![Follow print in Preview](marketplace/screenshot-follow.png) |

## Requirements

- UltiMaker Cura 5.0 to 5.14 (SDK 8.0 to 8.13). Every release from 5.0.0 to 5.14.1 was tested on Windows: the
  self-test passes and the panel loads. On macOS and Linux everything except restarting Cura from the
  chat and the OpenSCAD installer should work, but it hasn't been tested there.
- Claude Code on the command line, signed in (`claude auth login`). If it's missing or signed out, the panel shows
  the commands to fix it when it opens.
- Optional: OpenSCAD 2021.01 for designs (Settings can install it), BOSL2 (Settings can install it), and for
  printing and Follow print, printers connected in Cura through the MoonrakerConnection plugin (Klipper) or the
  OctoPrint Connection plugin. The plugin uses their existing setup; there's nothing to set up again.

## Install

- From the UltiMaker Marketplace in Cura, once it's published there.
- With Cura 5.11 closed: `powershell -ExecutionPolicy Bypass -File install.ps1` copies `AIPrintAssistant/` to
  `%APPDATA%\cura\5.11\plugins\AIPrintAssistant\AIPrintAssistant` (for another Cura version, use its own
  `cura\<version>` folder, or the .curapackage).
- Or build `dist\AIPrintAssistant-<version>.curapackage` with `uv run --python 3.12 python build_package.py` and drag
  it onto Cura's window; Cura installs it (replacing an `install.ps1` copy) when it restarts.

Open the panel with the "AI Assistant" button next to Slice, or Extensions → AI Print Assistant → Show / hide panel. It docks
to the left or right edge and can be resized.

## The panel

- **Chat:** Claude's reply and its summarised thinking (collapsible; can be hidden in Settings) stream in as they're
  written, with each tool call and its result (✓ / ✗). Markdown is rendered. The prompt takes several lines
  (Shift+Enter for a new line). Each reply ends with its time, tokens and estimated API cost (on a subscription that's
  an estimate, not a charge).
- **Model and Effort** drop-downs under the prompt: Default, Opus, Sonnet or Haiku (Claude Code's aliases for the
  newest of each; Fable is left out because it needs usage credits on a Pro plan), and effort Default, Low … Max. The
  line beside them shows the model that answered last.
- **Pictures:** attach up to 5 with 📎 or by dropping them on the panel; they're scaled to 1568 px and sent with the
  prompt.
- **Undo this reply** under each reply puts the plate and settings back as they were before that prompt: the active
  printer and profile, setting overrides, objects (added, removed, moved, per-object settings), start/end G-code and
  Post Processing scripts. The last 30 prompts can be undone, until Cura closes. Claude is told when it's used.
- **Follow print** keeps Cura's Preview layer slider on the layer the active printer is printing. It starts only when
  the plate matches the print on that printer: the same objects by name (Klipper's `exclude_object` list; for
  OctoPrint, Cura's `;MESH:` sections in the print file, which it downloads once; or the file name when neither
  names them), each object's footprint within 1.5 mm or 3 % (either way round), and the print's height within
  0.6 mm or 2 %. Otherwise the line beside the button says what differs. Every 3 s it reads where the printer is
  (Klipper: the G-code Z, the lower of the last two readings so a Z-hop doesn't count; OctoPrint: the height of the
  layer at its position in the file) and shows the sliced layer at that height; it slices and opens Preview first if needed. It stops by itself, saying why, when the print ends, the
  plate or active printer changes, you move the slider or leave Preview, or the printer stops answering for 15 s.
- **Other AI apps (MCP):** off by default. When turned on in Settings, the same Cura tools are offered as an MCP
  server to other AI apps on this computer: Claude Desktop, Cursor, VS Code, or Claude Code in a terminal. It listens
  on 127.0.0.1 only, on a fixed port (41741 by default, below the port ranges Windows reserves for Hyper-V and WSL),
  and needs a saved token; requests whose Host isn't this computer are refused. Settings has Copy setup for each app
  (Claude Desktop goes through `npx mcp-remote`, which needs Node.js) and New token. Every call from another app
  shows in the chat as "Outside app: …"; approval cards still wait for your click in Cura; Undo this reply doesn't
  cover them. The app gets the same guidance as the panel's Claude, including Notes for Claude, as MCP instructions.
- **Approval cards:** anything that starts a print, pauses / resumes / cancels one, sends anything that acts to
  Moonraker or OctoPrint (G-code, moves, temperatures, files, restarts, updates), uploads a file while a print is
  running, changes start/end G-code, installs a plugin or restarts Cura waits for the user's click on a card in the
  chat. Cards for printer actions say when a print is running on that printer.
- **Across Cura restarts** the conversation and the plate (each object's file, position, orientation, scale) come
  back (`state.json` in the plugin's data folder, saved after every reply and when Cura closes). Both can be
  switched off in Settings. Objects made inside Cura and per-object settings aren't kept.

## Settings (panel → ⚙ Settings)

Stored in cura.cfg under `[ai_print_assistant]`:

- **Notes for Claude:** anything Claude should know about your setup (printers, nozzles, materials, habits). Kept
  in your Cura preferences and added to Claude's instructions from the next prompt.
- Model folders searched by `find_models`, and the designs folder for OpenSCAD designs.
- **Claude Code:** whether it's installed and signed in (and with which plan), with Check again.
- **Spending:** limits per conversation and per day, in US dollars (estimated cost; on a Claude subscription, usage
  rather than charges). A prompt isn't sent once a limit is reached, and each reply runs with Claude Code's
  `--max-budget-usd` set to what's left, so Claude Code stops a reply that goes over (after its current step, so it
  can end a little above). Today's and the conversation's cost are shown; the conversation's is kept across restarts.
- Web search (Claude Code's WebSearch / WebFetch, on by default), thinking shown or hidden, and whether the chat and
  plate come back after a restart.
- **OpenSCAD:** found automatically (PATH, Program Files, /Applications, /usr/bin…), or set by hand. On Windows,
  "Install OpenSCAD 2021.01" (shown when it isn't found) downloads the portable zip from files.openscad.org, checks it against the SHA-256 fixed in
  `settings.OPENSCAD_PORTABLE`, unpacks it into the plugin's data folder (no installer or administrator rights) and
  uses it.
- **BOSL2:** when it's in OpenSCAD's user library folder, Claude is told to use it (rounding, threads, screws, gears,
  hinges, snap fits). "Install BOSL2" downloads the latest GitHub release and installs its top-level .scad files,
  LICENSE and README into the library path from `openscad --info`. Its authors call it beta.
- **Self-test:** runs every tool once against a small test part, checking each result, and puts everything back. It
  also checks change-and-undo, Undo this reply, a Post Processing round trip, anti-warping tabs, slicing, the layer
  slider and whether Follow print would follow now. A quick Claude round trip (Haiku) is optional. It ends by
  checking the plate, settings and scripts are as they were. Results are shown and logged to cura.log.

## What Claude can do (tools)

**Printer, plate and models:** `get_printer`, `get_scene`, `find_models` and `open_model` (searches the model folders),
`transform_object` (rotate / mirror / scale / move in the printer frame, then back onto the plate), `arrange_plate`,
`clear_plate`, `remove_objects` (Ctrl+Z undoes them), `view_plate` (pictures of Cura's 3D view from the current camera
or iso / front / top / left / right, shown in the chat and sent to Claude), `check_model` (closed mesh, holes, flipped
faces, separate parts, wall thickness against the nozzle; scores orientations by the support they need and with
`orient=true` turns the model to the best one).

**Settings and profiles:** `get_settings`, `search_settings`, `set_settings`, `reset_settings`, `undo_settings_change`
(user-changes layer only, Cura's limits enforced, no `machine_*`), `list_changes`, `list_profiles`, `save_profile`,
`use_profile`; per object `set_object_settings`, `clear_object_settings`, and `add_region` (support blocker, support
enforcer, modifier or cutting box attached to a model).

**Slicing and Preview:** `slice_and_report` (time, filament, cost), `compare_slices` (up to 6 setting variants, then
restores the settings), `show_layer` (opens Preview and sets the layer slider to a layer number, as the slider counts
from 1, or to the layer at a height, from the slice's own layer heights; `from_layer` sets the bottom; `look=true`
returns a picture).

**Designs (OpenSCAD):** `build_design` (Claude writes the script; the plugin renders it with a time limit, loads the
STL, and renders iso / front / top previews that are shown in the chat and sent back to Claude), `read_design`,
`list_designs`, `design_controls`. Customizer parameters (`w = 40; // [10:1:100] Width`) become sliders on a card in
the chat; releasing a slider rebuilds the part without Claude, and Claude is told on the next prompt.
`calibration_tower` makes a labelled temperature / flow / speed / fan / pressure-advance tower; its band plan is saved
as `<design>.calibration.json`. `send_to_printer` applies it: it inserts M104 / M221 / M220 / M106 /
SET_PRESSURE_ADVANCE at each band, and for temperature and fan towers it drops Cura's later M104 / M109 or M106 / M107.
`add_tabs` adds anti-warping tabs: discs (default 10 mm, two layers) attached to a model at the sharp corners of its
outer footprint, or at given positions; Cura's Remove Mesh Intersection keeps the overlap from printing twice.

**Printing (Moonraker or OctoPrint):** the printers connected in Cura's MoonrakerConnection (Klipper) and OctoPrint
Connection plugins, using their addresses and API keys (`printers.py`). `printer_status` (read-only: state,
progress, layer on Klipper, time left, temperatures),
`send_to_printer` (slices, writes G-code with Cura's own writer and uploads it to the active printer; starting needs a
Start print card and is refused while the printer is busy; `start=false` only uploads), `print_control` (pause,
resume or cancel, each approved), `switch_printer`, `get_machine_gcode` and `change_machine_gcode` (start/end G-code;
the user approves a diff and the old text is kept in the data folder's `gcode-backups`).
`moonraker` (Klipper) and `octoprint` reach the rest of the printer server's API. Reading (GET) needs no click: on
Klipper the printer's objects, config files, console, G-code files and metadata, print history, job queue, system and
update status; on OctoPrint the connection, printer and job state, files, profiles, settings, logs, plugins and their
APIs. Anything that does something (G-code and macros, moves, temperatures, starting, cancelling or deleting files,
connecting, restarts, emergency stop, power devices, updates, plugin changes, reboot or shutdown) is shown on a
Send / Don't send card first, with a warning for the ones that lose a print or can't be undone. Before each card
the printer's state is read again: during a print (or paused) the card says which print is running and asks to
send it anyway, and if the state can't be read it says so. Uploading a file without starting it asks too while a
print is running. Sign-in, users and API keys are refused, and key-like fields (API keys, passwords, tokens) are
hidden in replies.

**Other plugins:** `get_post_processing` / `set_post_processing` add, change, remove, reorder or clear Cura's
Post Processing scripts (Pause at Height, Filament Change, Change / Tweak at Z, Time Lapse, Display Info on LCD, ...)
for the active printer, stored as the Modify G-Code window stores them. Deprecated stubs such as Display Progress on
LCD are marked and refused. `send_to_printer` announces its write the way a save or print from Cura does
(`OutputDeviceManager.writeStarted`), so Post Processing, Arc Welder and Klipper Settings change the uploaded G-code;
each marks the slice as done, so nothing is applied twice, and the Start print card lists what was applied. That
signal also reaches Cura's anonymous slice statistics, which are sent only when "Send (anonymous) print information"
is on, as for any save. `list_plugins` lists the installed plugins with their menu items, the settings they add (read
from their `*.def.json`; changed with `set_settings`) and whether they change G-code on write. `open_plugin_window`
opens a plugin's Extensions-menu item (e.g. HellaFusion) for the user. `auto_slicing` reads or switches Cura's
automatic slicing (the switch Pause Backend toggles).

**Cura itself:** `search_marketplace`, `install_plugin` (downloads and MD5-checks the package, then an Install /
Decline card with the licence: only the user's click installs it; Cura loads it after a restart), `restart_cura`
(Windows only; Restart now / Not now card; Cura closes through its own exit checks when the reply ends, a hidden
PowerShell helper starts it again with the plate's files, and the conversation resumes).

## Files

- `AIPrintAssistant/`: the plugin. `cura_tools.py` holds the tools, `AIPrintAssistant.py` the panel's logic and
  Claude Code runs, `AssistantPanel.qml` the panel, `printers.py` the Moonraker and OctoPrint connections,
  `follow.py` Follow print, `claude_check.py` the first-run check, `mcp_server.py` the tool server, `mcp_setup.py`
  the setup for other AI apps, `compat.py` the compatibility checks, `selftest.py` the self-test, `mesh_check.py` the
  model check, `settings.py` the settings and installers.
- The plugin's data folder is `%LOCALAPPDATA%\AIPrintAssistant` on Windows, `~/Library/Application
  Support/AIPrintAssistant` on macOS and `~/.local/share/AIPrintAssistant` on Linux. It holds `state.json`, attached
  pictures (`attachments`), plate pictures (`views`), start/end G-code backups (`gcode-backups`), the portable
  OpenSCAD, and `workspace`, the folder Claude Code runs in.
- `AIPrintAssistant/workspace_CLAUDE.md` becomes `workspace/CLAUDE.md`, with your Notes for Claude added at the end.
- `AIPrintAssistant/CHANGELOG.md` lists the changes in each version.
- Before 1.0.0 the plugin was called Claude Assistant (`ClaudeAssistant`). On its first start under the new name it
  takes over the old `[claude_assistant]` settings and the old data folder, fixes paths that pointed into it, and
  starts a new Claude conversation (the old chat stays visible). `install.ps1` removes the old plugin folder and the
  old package's entry in Cura's `packages.json`, keeping a backup.

## Development

- `uv run --python 3.12 python build_package.py` builds `dist/AIPrintAssistant-<version>.curapackage` and
  `dist/AIPrintAssistant-<version>-source.zip` (the Marketplace upload). It first checks the plugin's files for IP
  addresses and Windows user-folder paths, and stops if it finds any. `MARKETPLACE.md` has the listing text and
  submission notes.

- `uv run --python 3.12 --with "PyQt6==6.6.1" --with "PyQt6-Qt6==6.6.1" python tests/check_qml.py` parses the QML
  with the Qt version Cura 5.11 ships.
- `uv run --python 3.12 python tests/test_mcp_with_claude.py` checks the tool server against the real Claude Code
  CLI with a fake tool.
- `uv run --python 3.12 --with pytest pytest tests/test_offline.py` runs the tests that need no Cura (G-code reading,
  printer states, Follow print matching, tab corners, the rename migration, spending, the first-run and
  compatibility checks, OctoPrint discovery, the build's personal-details check, the MCP server and setup snippets,
  and the `moonraker` / `octoprint` tools against stand-in Moonraker and OctoPrint servers: cards, running-print
  warnings, refused sign-in paths, hidden keys), with stand-ins for Cura's modules.
- `tests\run_cura_versions.ps1` tests the plugin in many Cura versions in a row, without installing them: it unpacks
  each Cura installer with 7-Zip, puts the plugin into that version's settings folder and starts it with
  `AI_PRINT_ASSISTANT_AUTOTEST=<results file>`. The plugin then adds a test printer if there is none, runs the
  self-test, opens its panel and pictures the chat and Settings views, writes the results (with Cura's version, SDK
  and the panel's state) and closes Cura. The script also collects QML messages about the panel from the log.
  `AI_PRINT_ASSISTANT_DATA_DIR` gives each test Cura its own data folder.
- Tested this way, 1.5.0 passes in all 25 Cura 5 releases from 5.0.0 to 5.14.1 other than 5.11.0 (Qt 6.2, 6.4, 6.6
  and 6.10; 5.11.0 shares its settings folder with the installed Cura, which is tested by hand): 27 of 27 self-test
  steps (two warn only because a fresh Cura has no Moonraker or OctoPrint printer), panel loaded and
  both views drawn. With Qt 6.6, one "layout polish loop" warning is logged when the test shows the panel and
  pictures it in the same moment; it doesn't happen in normal use.
- GitHub runs lint, the offline tests and the build on Windows and Linux, and the QML check on Linux, for every push
  and pull request (`.github/workflows/checks.yml`).
- `compat.py` checks at start-up that the Cura internals the plugin relies on are there; a different Cura version
  turns the affected features off with an explanation (Settings, Claude's instructions, the self-test) instead of
  failing during a reply.
- Inside Cura, the self-test (Settings) exercises the real tools.
