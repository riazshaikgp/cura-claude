"""Build the plugin for installing and for the UltiMaker Marketplace.

    uv run --python 3.12 python build_package.py

Makes, in dist/:
- AIPrintAssistant-<version>.curapackage: drag it onto Cura's window to install it (Cura installs it at its next
  start). Layout as Cura's Marketplace packages: package.json at the top, the plugin under
  files/plugins/AIPrintAssistant/.
- AIPrintAssistant-<version>-source.zip: the upload for the Marketplace (contribute.ultimaker.com). The plugin folder
  at the zip's root, named after the package id, with LICENSE and CHANGELOG.md inside.

Before writing anything it checks the plugin's files for things that shouldn't be published: IPv4 addresses and
Windows user-folder paths. It stops if it finds any.
"""
import json
import os
import re
import sys
import zipfile

ROOT = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(ROOT, "AIPrintAssistant")
PACKAGE_ID = "AIPrintAssistant"
REQUIRED = ["plugin.json", "__init__.py", "LICENSE", "CHANGELOG.md"]
LEAKS = [(re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b"), "an IP address"),
         (re.compile(r"[A-Za-z]:\\+Users\\+(?!<)[^\\\s\"']+", re.IGNORECASE), "a Windows user-folder path")]
ALLOWED_NUMBERS = {"127.0.0.1"}  # the tool server's own address


def plugin_files():
    for folder, dirs, files in os.walk(SRC):
        dirs[:] = sorted(d for d in dirs if d != "__pycache__")
        for f in sorted(files):
            if not f.endswith((".pyc", ".tmp")):
                path = os.path.join(folder, f)
                yield path, os.path.relpath(path, SRC).replace(os.sep, "/")


def check(files) -> None:
    problems = [f"missing {name}" for name in REQUIRED if not os.path.isfile(os.path.join(SRC, name))]
    for path, rel in files:
        if rel in ("LICENSE", "COPYING"):
            continue
        try:
            text = open(path, encoding="utf-8").read()
        except UnicodeDecodeError:
            continue
        for n, line in enumerate(text.splitlines(), start=1):
            for pattern, what in LEAKS:
                for m in pattern.finditer(line):
                    if m.group(0) in ALLOWED_NUMBERS or re.fullmatch(r"\d+\.\d+\.\d+\.\d+", m.group(0)) and \
                            any(int(p) > 255 for p in m.group(0).split(".")):
                        continue
                    problems.append(f"{rel}:{n}: {what}: {m.group(0)}")
    if problems:
        sys.exit("Not building, fix these first:\n  " + "\n  ".join(problems))


def main() -> None:
    plugin = json.load(open(os.path.join(SRC, "plugin.json"), encoding="utf-8"))
    files = list(plugin_files())
    check(files)
    package = {
        "package_id": PACKAGE_ID,
        "package_type": "plugin",
        "display_name": plugin["name"],
        "description": plugin["description"],
        "package_version": plugin["version"],
        "sdk_version": int(plugin["api"]),
        "sdk_version_semver": plugin["supported_sdk_versions"][0],
        "website": "https://github.com/riazshaikgp/cura-claude",
        "author": {"author_id": "riazshaikgp", "display_name": plugin["author"],
                   "website": "https://github.com/riazshaikgp"},
    }
    os.makedirs(os.path.join(ROOT, "dist"), exist_ok=True)
    version = plugin["version"]
    package_path = os.path.join(ROOT, "dist", f"{PACKAGE_ID}-{version}.curapackage")
    source_path = os.path.join(ROOT, "dist", f"{PACKAGE_ID}-{version}-source.zip")
    with zipfile.ZipFile(package_path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("package.json", json.dumps(package, indent=4))
        for path, rel in files:
            z.write(path, f"files/plugins/{PACKAGE_ID}/{rel}")
    with zipfile.ZipFile(source_path, "w", zipfile.ZIP_DEFLATED) as z:
        for path, rel in files:
            z.write(path, f"{PACKAGE_ID}/{rel}")
    for path in (package_path, source_path):
        print(f"{path}  ({len(files)} plugin files, {os.path.getsize(path) // 1024} KB)")


if __name__ == "__main__":
    main()
