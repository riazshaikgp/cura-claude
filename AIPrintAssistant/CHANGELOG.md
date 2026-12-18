# Changelog

## 1.5.0

- All of Moonraker and OctoPrint: new moonraker and octoprint tools call any endpoint of a connected printer's
  server. Claude can read without asking: on Klipper the printer's objects (toolhead, heaters, bed mesh, input
  shaper, config settings, ...), config files, console, G-code files, history, job queue, system and update status;
  on OctoPrint the connection, printer and job state, files, profiles, settings, logs and plugins' APIs. Anything
  that does something (G-code and macros, moves, temperatures, starting, cancelling or deleting files, connecting,
  restarts, emergency stop, power devices, updates, plugin changes, reboot or shutdown) shows a Send / Don't send
  card first, warning when it would lose a print or can't be undone. Each card reads the printer's state first:
  during a print it names the running print and asks to send anyway; if the state can't be read, it says so.
- Uploading to a printer without starting (send_to_printer start=false) asks first while a print is running. Sign-in, users and API keys are never available
  to Claude, and key-like fields in replies are hidden.

## 1.4.0

- Other AI apps (Settings, off by default): the same Cura tools as an MCP server for Claude Desktop, Cursor,
  VS Code or Claude Code in a terminal, on 127.0.0.1 with a fixed port (41741 by default) and a saved token.
  Copy setup gives each app's configuration ready to paste; New token replaces the token. Every tool call from
  another app shows in the chat, and printing, G-code changes and plugin installs still wait for a click in Cura.
  The app is given the same guidance the panel's Claude gets, including Notes for Claude.
- The tool servers refuse requests whose Host isn't this computer (a web page can't reach them through DNS
  rebinding) and own their port, so a second program can't share it on Windows.

## 1.3.0

- Works in every Cura 5 release, 5.0.0 to 5.14.1 (SDK 8.0 to 8.13). Each was tested: the self-test passes and the
  assistant's panel loads and shows both its chat and Settings views.
- Fixed: in Cura 5.0 to 5.3 (Qt 6.2) the panel didn't load, because Qt 6.2 has no FolderDialog. The folder, file and
  picture pickers now use standard dialogs.
- Fixed: the model check failed in Cura 5.1, which doesn't include the networkx library. Finding holes and separate
  parts now uses the plugin's own code.
- The chat and Settings views share the panel through a StackLayout.
- For testing across Cura versions: AI_PRINT_ASSISTANT_AUTOTEST runs the self-test, pictures the panel, writes the
  results and closes Cura; AI_PRINT_ASSISTANT_DATA_DIR gives a test Cura its own data folder.

## 1.2.1

- Compatibility checks at start-up: the parts of Cura the plugin relies on (some of them Cura internals that can
  change between versions) are checked once Cura's window is open. If one is missing in a different Cura version,
  the features that need it are turned off with a plain explanation, instead of failing during a reply. This covers
  Post Processing, the layer view and Follow print, restarting Cura, and installing plugins. Settings shows the
  result, Claude is told what's unavailable, and the self-test reports it.
- Automatic checks on GitHub for every change: lint, offline tests, the QML syntax check, and the build's check for
  personal details.

## 1.2.0

- First-run check: when the panel opens, the plugin checks that Claude Code is installed and signed in. If it isn't,
  a banner at the top of the chat gives the exact commands for this system, with Copy commands and Check again.
  Settings shows the result, e.g. "Claude Code 2.1.300, signed in (Claude Pro)".
- Spending limits (Settings): per conversation and per day, in US dollars. A prompt isn't sent once a limit is
  reached, and Claude Code stops a reply that would go over it. Settings shows today's and the conversation's
  estimated cost. The conversation's cost is kept across Cura restarts.

## 1.1.0

- OctoPrint: printers connected through Cura's OctoPrint Connection plugin work like Klipper ones. You can check
  their status, upload and start prints after approval, and pause, resume or cancel. Follow print works too: it
  reads the print file's objects and layers and follows OctoPrint's position in the file.
- `printer_status` reports every connected printer in the same form, including whether it's ready for a new print.

## 1.0.0

First Marketplace release.

- New name: AI Print Assistant (was Claude Assistant), package id `AIPrintAssistant`. Settings, chat history and
  the data folder from the old name are taken over on first start.

- Notes for Claude (Settings): your own description of your printers, materials and habits, kept in your Cura
  preferences and given to Claude with every prompt.
- Works on macOS and Linux as well as Windows. The plugin keeps its data in the usual per-user folder for each
  system, and finds OpenSCAD in the usual places. Restarting Cura from the chat and the OpenSCAD installer are
  Windows only.
- Claude's instructions no longer assume a particular printer: it reads your printers from Cura.

## 0.5.0

- Follow print: the Preview layer slider follows the layer the active printer is printing, when the plate matches
  the print.

## 0.4.1

- `show_layer`: Claude can open Preview at a layer number or height.

## 0.4.0

- Post Processing scripts: Claude can list, add, change, reorder and remove them. Deprecated scripts are marked.
- Files sent to the printer get the same G-code changes as a save from Cura: Post Processing, Arc Welder and Klipper
  Settings.
- `list_plugins`, `open_plugin_window`, `auto_slicing`.
- Anti-warping tabs (`add_tabs`).
- Slicing waits for an automatic slice that's already running.

## 0.3.0

- Undo this reply: puts the plate and settings back to before a prompt.
- `check_model`: mesh problems, wall thickness, and automatic orientation by support needed.
- Self-test steps for these.

## 0.2.x

- Install OpenSCAD (Windows, portable zip, SHA-256 checked) and BOSL2 from Settings.
- `.curapackage` build.

## 0.1

- Chat panel docked in Cura with streamed replies, thinking and tool calls; model and effort pickers; picture
  attachments; usage per reply.
- Tools for the plate, settings, profiles, slicing, per-object settings and regions, slice comparison, OpenSCAD
  designs with sliders, calibration towers, Moonraker printing with approval cards, start/end G-code with approval,
  Marketplace search and install with approval, and restarting Cura.
- The conversation and plate are kept across Cura restarts. Self-test in Settings.
