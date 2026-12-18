# Submitting to the UltiMaker Marketplace

## Steps

1. `uv run --python 3.12 python build_package.py`. It checks the plugin for IP addresses and user-folder paths
   and builds `dist/AIPrintAssistant-<version>-source.zip` (the plugin folder at the zip's root, named after the
   package id, with LICENSE and CHANGELOG.md inside).
2. Optional: upload the zip to virustotal.com; UltiMaker's guidelines suggest a virus check.
3. At https://contribute.ultimaker.com: New Plugin (or Edit release for an update), package id `AIPrintAssistant`,
   upload the source zip, and fill in the listing below. SDK versions: tick 8.0.0 to 8.13.0 (Cura 5.0 to 5.14),
   matching `supported_sdk_versions` in plugin.json.
4. After review, download the generated package from the portal and test it in Cura before publishing.

## Listing

**Icon:** `marketplace/icon-512.png` (also 256 and 1024 px; `icon.svg` is the source). No Anthropic or UltiMaker
logos or brand colours.

**Screenshots:** `marketplace/screenshot-design.png`, `screenshot-check.png`, `screenshot-follow.png` (1600 /
1200 px wide) and `marketplace/demo.gif` (a design request from typing to the finished part). They show only the
chat and Cura's 3D view: no settings, file paths or account details.

**Name:** AI Print Assistant

**Short description:** An AI chat panel for Cura, powered by Claude: ask it to set up prints, change settings,
design parts and print.

**Description** (the portal allows 1000 characters; this is under that):

A chat panel inside Cura where you can ask Claude (Anthropic's AI, through Claude Code) to work in Cura for you:

- open and arrange models, check them for mesh problems and thin walls, and turn them to need the least support;
- explain and change settings, compare options by time, filament and cost, and save profiles;
- design parts in OpenSCAD from a description, with sliders for the main sizes;
- make calibration towers, add anti-warping tabs, support blockers and modifiers;
- add Post Processing scripts such as Pause at Height, and show any layer in Preview;
- on Klipper (Moonraker) or OctoPrint printers connected in Cura: start, pause or cancel prints, follow the printing
  layer, and use the rest of their API.

Anything that prints, sends a command to a printer, changes start/end G-code or installs a plugin waits for your
click in the chat. "Undo this reply" puts the plate and settings back as they were before a prompt.

**Requirements:** Claude Code installed and signed in with your own Anthropic account (claude.com/claude-code).
OpenSCAD for designs (the Windows version can be installed from the plugin's settings). Works in Cura 5.0 to 5.14;
every release in that range was tested on Windows.

**Your data:** your prompts, attached pictures, and what the tools return (Cura settings, plate pictures, printer
status and files, design files) are sent to Anthropic through your Claude Code sign-in. The plugin sends nothing anywhere else.

Not made by or affiliated with Anthropic or UltiMaker.

## Notes for reviewers

- **Network:** the plugin runs a tool server on 127.0.0.1 only (random port, per-session bearer token) for the
  Claude Code process it starts. Only if the user turns on "Other AI apps" in Settings, a second one listens on
  127.0.0.1 on a fixed port with a saved token, for the user's own MCP clients; it refuses requests whose Host
  isn't the local machine. It contacts the user's own printers (Moonraker or OctoPrint), the UltiMaker Marketplace API when
  Claude searches it, and only on a button press in Settings, files.openscad.org (OpenSCAD portable zip, SHA-256
  fixed in `settings.py`) and GitHub (BOSL2 release).
- **Printers:** the `moonraker` and `octoprint` tools call the user's own printer servers, at the addresses and with
  the API keys from Cura's connection plugins. Reads need no click; anything that acts (any POST / PUT / PATCH /
  DELETE, and Moonraker's G-code, print and restart paths) needs the user's click on a card, which first re-reads
  the printer's state and says when a print is running. Sign-in, user and API-key endpoints are refused, and
  key-like fields in replies are hidden before Claude sees them.
- **Other packages:** `install_plugin` downloads a Marketplace package, checks its MD5 and installs it through Cura's
  own package manager, only after the user clicks Install on a card that shows the licence. The plugin never updates
  itself.
- **Preferences outside its own section:** `auto_slicing` changes Cura's `general/auto_slice`, and only when the user
  asks for it in the chat. Post Processing scripts and start/end G-code are changed only on the user's request, and
  G-code changes need an approval click. The old G-code is backed up first.
- **Platforms:** made and tested on Windows. Restarting Cura from the chat and the OpenSCAD installer are Windows
  only and are refused or hidden elsewhere. The rest uses only Python, Qt and Cura APIs.
- **Licence:** LGPLv3 (`LICENSE`, with the GPLv3 text it builds on in `COPYING`).
