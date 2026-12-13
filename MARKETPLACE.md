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

**Description:**

A chat panel inside Cura where you can ask Claude (Anthropic's AI model, through Claude Code) to work in Cura for you:

- open and arrange models, check them for mesh problems and thin walls, and turn them to the orientation that
  needs the least support;
- explain and change print settings, compare options by time, filament and cost, and save profiles;
- design parts in OpenSCAD from a description, with sliders for the main sizes;
- make calibration towers, add anti-warping tabs, support blockers and modifier regions;
- add Post Processing scripts such as Pause at Height, and show any layer in Preview;
- on printers connected through Cura's MoonrakerConnection (Klipper) or OctoPrint Connection plugins: upload and
  start prints, pause, resume or cancel, and follow the printing layer in Preview.

Anything that starts a print, changes start/end G-code, installs a plugin or restarts Cura waits for your click in
the chat. "Undo this reply" puts the plate and settings back as they were before a prompt.

**Requirements:** Claude Code installed and signed in with your own Anthropic account (claude.com/claude-code).
OpenSCAD for designs (the Windows version can be installed from the plugin's settings). Works in Cura 5.0 to 5.14;
every release in that range was tested on Windows.

**Your data:** your prompts, attached pictures, and what the tools return (Cura settings, plate pictures, printer
status, design files) are sent to Anthropic through your Claude Code sign-in. The plugin sends nothing anywhere else.

Not made by or affiliated with Anthropic or UltiMaker.

## Notes for reviewers

- **Network:** the plugin runs a tool server on 127.0.0.1 only (random port, per-session bearer token) for the
  Claude Code process it starts. Only if the user turns on "Other AI apps" in Settings, a second one listens on
  127.0.0.1 on a fixed port with a saved token, for the user's own MCP clients; it refuses requests whose Host
  isn't the local machine. It contacts the user's own printers (Moonraker or OctoPrint), the UltiMaker Marketplace API when
  Claude searches it, and only on a button press in Settings, files.openscad.org (OpenSCAD portable zip, SHA-256
  fixed in `settings.py`) and GitHub (BOSL2 release).
- **Other packages:** `install_plugin` downloads a Marketplace package, checks its MD5 and installs it through Cura's
  own package manager, only after the user clicks Install on a card that shows the licence. The plugin never updates
  itself.
- **Preferences outside its own section:** `auto_slicing` changes Cura's `general/auto_slice`, and only when the user
  asks for it in the chat. Post Processing scripts and start/end G-code are changed only on the user's request, and
  G-code changes need an approval click. The old G-code is backed up first.
- **Platforms:** made and tested on Windows. Restarting Cura from the chat and the OpenSCAD installer are Windows
  only and are refused or hidden elsewhere. The rest uses only Python, Qt and Cura APIs.
- **Licence:** LGPLv3 (`LICENSE`, with the GPLv3 text it builds on in `COPYING`).
