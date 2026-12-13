"""Build dist/ClaudeAssistant-<version>.curapackage: drag it onto Cura's window to install (then restart Cura).

    uv run --python 3.12 python build_package.py

Layout (as Cura's Marketplace packages): package.json at the top, the plugin under files/plugins/ClaudeAssistant/.
Cura installs it at its next start into %APPDATA%\\cura\\5.11\\plugins\\ClaudeAssistant\\ClaudeAssistant, replacing
a copy installed by install.ps1.
"""
import json
import os
import zipfile

ROOT = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(ROOT, "ClaudeAssistant")
plugin = json.load(open(os.path.join(SRC, "plugin.json"), encoding="utf-8"))
package = {
    "package_id": "ClaudeAssistant",
    "package_type": "plugin",
    "display_name": plugin["name"],
    "description": plugin["description"],
    "package_version": plugin["version"],
    "sdk_version": 8,
    "sdk_version_semver": plugin["supported_sdk_versions"][0],
    "website": "https://github.com/riazshaikgp/cura-claude",
    "author": {"author_id": "riazshaikgp", "display_name": plugin["author"],
               "website": "https://github.com/riazshaikgp"},
}
os.makedirs(os.path.join(ROOT, "dist"), exist_ok=True)
out = os.path.join(ROOT, "dist", f"ClaudeAssistant-{plugin['version']}.curapackage")
count = 0
with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
    z.writestr("package.json", json.dumps(package, indent=4))
    for folder, dirs, files in os.walk(SRC):
        dirs[:] = [d for d in dirs if d != "__pycache__"]
        for f in sorted(files):
            if f.endswith((".pyc", ".tmp")):
                continue
            path = os.path.join(folder, f)
            rel = os.path.relpath(path, SRC).replace(os.sep, "/")
            z.write(path, f"files/plugins/ClaudeAssistant/{rel}")
            count += 1
print(f"{out}  ({count} plugin files, {os.path.getsize(out) // 1024} KB)")
