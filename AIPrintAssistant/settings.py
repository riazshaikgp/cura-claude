"""The plugin's own settings, kept in Cura's preferences (cura.cfg, section [ai_print_assistant]).

- model_folders: folders Claude searches for models when no folder is named (one per line)
- designs_folder: where build_design saves its OpenSCAD scripts and STL files
- allow_web: let Claude use web search and read web pages (Claude Code's WebSearch / WebFetch)
- show_thinking: show Claude's summarised thinking in the chat
- user_notes: the user's own notes for Claude (their printers, nozzles, habits), added to Claude's instructions
- openscad_path: the OpenSCAD program (openscad.exe / openscad.com on Windows); found automatically if installed
"""
import os
import re
import shutil
from typing import List, Optional

PREFIX = "ai_print_assistant/"
IS_WINDOWS = os.name == "nt"


def data_dir(*parts: str) -> str:
    """The plugin's own data folder (chat state, pictures, backups, portable OpenSCAD), or a path inside it:
    %LOCALAPPDATA%\\AIPrintAssistant on Windows, ~/Library/Application Support/AIPrintAssistant on macOS,
    $XDG_DATA_HOME (or ~/.local/share)/AIPrintAssistant elsewhere."""
    override = os.environ.get("AI_PRINT_ASSISTANT_DATA_DIR")  # for tests: keep a test Cura away from real data
    if override:
        return os.path.join(override, *parts)
    home = os.path.expanduser("~")
    if IS_WINDOWS:
        base = os.environ.get("LOCALAPPDATA") or home
    elif os.uname().sysname == "Darwin":
        base = os.path.join(home, "Library", "Application Support")
    else:
        base = os.environ.get("XDG_DATA_HOME") or os.path.join(home, ".local", "share")
    return os.path.join(base, "AIPrintAssistant", *parts)
MODEL_FOLDERS = PREFIX + "model_folders"
DESIGNS_FOLDER = PREFIX + "designs_folder"
OPENSCAD_PATH = PREFIX + "openscad_path"
ALLOW_WEB = PREFIX + "allow_web"
SHOW_THINKING = PREFIX + "show_thinking"
MODEL = PREFIX + "model"
EFFORT = PREFIX + "effort"
EFFORT_OPTIONS = [("", "Default"), ("low", "Low"), ("medium", "Medium"), ("high", "High"), ("xhigh", "Extra high"),
                  ("max", "Max")]
RESUME = PREFIX + "resume_after_restart"  # set when the plugin restarts Cura, for the "Cura restarted" note
RESTORE_CHAT = PREFIX + "restore_chat"
RESTORE_PLATE = PREFIX + "restore_plate"
USER_NOTES = PREFIX + "user_notes"
LIMIT_CONVERSATION = PREFIX + "limit_conversation_usd"  # 0 = no limit
LIMIT_DAY = PREFIX + "limit_day_usd"
DAY_DATE = PREFIX + "spent_date"  # the day DAY_SPENT counts (YYYY-MM-DD)
DAY_SPENT = PREFIX + "spent_today_usd"
MCP_ENABLED = PREFIX + "mcp_for_other_apps"  # the MCP server for other AI apps (off by default)
MCP_PORT = PREFIX + "mcp_port"
MCP_TOKEN = PREFIX + "mcp_token"
MCP_DEFAULT_PORT = 41741  # below 49152: Windows (Hyper-V, WSL) reserves moving blocks of ports above it

# Claude Code model aliases (each points at the newest model of that family); "" = Claude Code's default.
MODEL_OPTIONS = [("", "Default"), ("opus", "Opus"), ("sonnet", "Sonnet"), ("haiku", "Haiku")]


def _prefs():
    from cura.CuraApplication import CuraApplication
    return CuraApplication.getInstance().getPreferences()


def _default_model_folder() -> str:
    home = os.path.expanduser("~")
    for candidate in (os.path.join(home, "OneDrive", "3D Objects"), os.path.join(home, "3D Objects"),
                      os.path.join(home, "Documents")):
        if os.path.isdir(candidate):
            return candidate
    return home


# The portable (zip) build of OpenSCAD's current stable release, with the SHA-256 published next to it on
# files.openscad.org (fixed here, so a changed download is refused). Update all three together for a new release.
OPENSCAD_PORTABLE = {
    "version": "2021.01",
    "url": "https://files.openscad.org/OpenSCAD-2021.01-x86-64.zip",
    "sha256": "fb0caabf5bbc89f8f2f80c10b79ae64d697aaff6efd58b2756f5d6270edb7ba7",
}


def portable_openscad_folder() -> str:
    return data_dir("openscad")


def _find_in(folder: str) -> str:
    for root, _dirs, files in os.walk(folder):
        if "openscad.exe" in [f.lower() for f in files]:
            return os.path.join(root, "openscad.exe")
    return ""


def detect_openscad() -> str:
    candidates = [shutil.which("openscad") or ""]
    if os.path.isdir(portable_openscad_folder()):
        candidates.append(_find_in(portable_openscad_folder()))
    if IS_WINDOWS:
        for base in (os.environ.get("ProgramFiles", r"C:\Program Files"), os.environ.get("ProgramFiles(x86)", "")):
            if base:
                candidates += [os.path.join(base, "OpenSCAD", "openscad.exe"),
                               os.path.join(base, "OpenSCAD (Nightly)", "openscad.exe")]
    else:  # macOS app bundles, then common Linux locations (PATH was tried first)
        candidates += ["/Applications/OpenSCAD.app/Contents/MacOS/OpenSCAD",
                       os.path.expanduser("~/Applications/OpenSCAD.app/Contents/MacOS/OpenSCAD"),
                       "/usr/bin/openscad", "/usr/local/bin/openscad", "/snap/bin/openscad"]
    return next((c for c in candidates if c and os.path.isfile(c)), "")


def register() -> None:
    """Add the preferences (Cura keeps saved values), then fill in anything still empty."""
    prefs = _prefs()
    prefs.addPreference(MODEL_FOLDERS, "")
    prefs.addPreference(DESIGNS_FOLDER, "")
    prefs.addPreference(OPENSCAD_PATH, "")
    prefs.addPreference(ALLOW_WEB, True)
    prefs.addPreference(SHOW_THINKING, True)
    prefs.addPreference(MODEL, "")
    prefs.addPreference(EFFORT, "")
    prefs.addPreference(RESUME, "")
    prefs.addPreference(RESTORE_CHAT, True)
    prefs.addPreference(RESTORE_PLATE, True)
    prefs.addPreference(USER_NOTES, "")
    prefs.addPreference(LIMIT_CONVERSATION, "0")
    prefs.addPreference(LIMIT_DAY, "0")
    prefs.addPreference(DAY_DATE, "")
    prefs.addPreference(DAY_SPENT, "0")
    prefs.addPreference(MCP_ENABLED, False)
    prefs.addPreference(MCP_PORT, str(MCP_DEFAULT_PORT))
    prefs.addPreference(MCP_TOKEN, "")
    if not str(prefs.getValue(MODEL_FOLDERS) or "").strip():
        prefs.setValue(MODEL_FOLDERS, _default_model_folder())
    if not str(prefs.getValue(DESIGNS_FOLDER) or "").strip():
        prefs.setValue(DESIGNS_FOLDER, os.path.join(model_folders()[0], "Claude designs"))
    if not str(prefs.getValue(OPENSCAD_PATH) or "").strip():
        found = detect_openscad()
        if found:
            prefs.setValue(OPENSCAD_PATH, found)


# ---- the plugin's earlier name ("Claude Assistant", before 1.0.0) ---------------------------------------------------
OLD_GROUP = "claude_assistant"   # its section in cura.cfg
OLD_DATA_NAME = "ClaudeAssistant"  # its data folder's name
MIGRATED = PREFIX + "migrated_old_name"


def migrate_old_name() -> List[str]:
    """Once, after every preference is registered: take over the settings and data folder kept under the plugin's
    earlier name, and fix the paths that pointed into the old folder. Returns what was done (empty if nothing)."""
    prefs = _prefs()
    prefs.addPreference(MIGRATED, False)
    if prefs.getValue(MIGRATED) in (True, "True", "true"):
        return []
    done = []
    table = getattr(prefs, "_preferences", {})
    old = dict(table.get(OLD_GROUP) or {})
    new_group = table.get(PREFIX.rstrip("/")) or {}
    copied = 0
    for key, pref in old.items():
        value = pref.getValue()
        if value is not None and key in new_group and key != "migrated_old_name":
            prefs.setValue(PREFIX + key, value)
            copied += 1
        prefs.removePreference(f"{OLD_GROUP}/{key}")
    if copied:
        done.append(f"{copied} setting(s)")
    old_dir = os.path.join(os.path.dirname(data_dir()), OLD_DATA_NAME)
    new_dir = data_dir()
    if os.path.isdir(old_dir) and not os.path.exists(new_dir):
        try:
            os.rename(old_dir, new_dir)
            done.append("the data folder")
        except OSError:
            pass  # in use: the plugin starts with a fresh folder and the old one stays where it was
        else:
            path = str(prefs.getValue(OPENSCAD_PATH) or "")
            if path.lower().startswith(old_dir.lower()):
                prefs.setValue(OPENSCAD_PATH, new_dir + path[len(old_dir):])
            state = os.path.join(new_dir, "state.json")
            if os.path.isfile(state):  # pictures in the saved chat point into the old folder
                with open(state, encoding="utf-8") as f:
                    text = f.read()
                for a, b in ((old_dir, new_dir), (old_dir.replace("\\", "\\\\"), new_dir.replace("\\", "\\\\")),
                             (old_dir.replace("\\", "/"), new_dir.replace("\\", "/"))):
                    text = text.replace(a, b)
                with open(state, "w", encoding="utf-8") as f:
                    f.write(text)
    prefs.setValue(MIGRATED, True)
    return done


def drop_old_group() -> None:
    """Forget the old name's section of cura.cfg, once its values are copied. Cura reads cura.cfg again after
    loading plugins, which brings the section back, so this runs once Cura's window exists."""
    prefs = _prefs()
    if prefs.getValue(MIGRATED) not in (True, "True", "true"):
        return
    table = getattr(prefs, "_preferences", {})
    for key in list(table.get(OLD_GROUP) or {}):
        prefs.removePreference(f"{OLD_GROUP}/{key}")
    table.pop(OLD_GROUP, None)  # no empty [claude_assistant] header left behind


def _clean(path: str) -> str:
    return os.path.normpath(os.path.expandvars(os.path.expanduser(path.strip().strip('"')))) if path.strip() else ""


def model_folders() -> List[str]:
    raw = str(_prefs().getValue(MODEL_FOLDERS) or "")
    folders = [_clean(p) for p in raw.replace(";", "\n").splitlines()]
    return [f for f in folders if f] or [_default_model_folder()]


def designs_folder() -> str:
    return _clean(str(_prefs().getValue(DESIGNS_FOLDER) or "")) or os.path.join(model_folders()[0], "Claude designs")


def allow_web() -> bool:
    return _prefs().getValue(ALLOW_WEB) in (True, "True", "true")


def show_thinking() -> bool:
    return _prefs().getValue(SHOW_THINKING) in (True, "True", "true")


def _money(key: str) -> float:
    try:
        return max(0.0, float(str(_prefs().getValue(key) or "0").replace("$", "").replace(",", ".").strip() or 0))
    except ValueError:
        return 0.0


def limit_conversation() -> float:
    return _money(LIMIT_CONVERSATION)


def limit_day() -> float:
    return _money(LIMIT_DAY)


def spent_today() -> float:
    import time
    return _money(DAY_SPENT) if _prefs().getValue(DAY_DATE) == time.strftime("%Y-%m-%d") else 0.0


def add_spent_today(cost: float) -> None:
    import time
    total = spent_today() + max(0.0, cost)
    _prefs().setValue(DAY_DATE, time.strftime("%Y-%m-%d"))
    _prefs().setValue(DAY_SPENT, f"{total:.4f}")


def mcp_enabled() -> bool:
    return _prefs().getValue(MCP_ENABLED) in (True, "True", "true")


def mcp_port() -> int:
    try:
        port = int(str(_prefs().getValue(MCP_PORT) or MCP_DEFAULT_PORT))
    except ValueError:
        return MCP_DEFAULT_PORT
    return port if 1024 <= port <= 65535 else MCP_DEFAULT_PORT


def mcp_token(new: bool = False) -> str:
    """The token other AI apps send; made (or replaced, with new=True) and saved on first use."""
    import secrets
    token = str(_prefs().getValue(MCP_TOKEN) or "")
    if new or len(token) < 20:
        token = secrets.token_urlsafe(32)
        _prefs().setValue(MCP_TOKEN, token)
    return token


def user_notes() -> str:
    return str(_prefs().getValue(USER_NOTES) or "").strip()


def restore_chat() -> bool:
    return _prefs().getValue(RESTORE_CHAT) in (True, "True", "true")


def restore_plate() -> bool:
    return _prefs().getValue(RESTORE_PLATE) in (True, "True", "true")


def effort() -> str:
    value = str(_prefs().getValue(EFFORT) or "")
    return value if value in [v for v, _ in EFFORT_OPTIONS] else ""


def model() -> str:
    value = str(_prefs().getValue(MODEL) or "")
    return value if value in [v for v, _ in MODEL_OPTIONS] else ""


_library_path_cache: List[str] = []


def openscad_library_path() -> Optional[str]:
    """OpenSCAD's own "User Library Path" (from openscad --info), e.g. Documents\\OpenSCAD\\libraries."""
    if _library_path_cache:
        return _library_path_cache[0] or None
    found = ""
    exe = openscad_path()
    if exe:
        import subprocess
        try:
            out = subprocess.run([exe, "--info"], capture_output=True, timeout=30,
                                 creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            for line in (out.stdout + out.stderr).decode("utf-8", errors="replace").splitlines():
                if line.strip().startswith("User Library Path:"):
                    found = os.path.normpath(line.split(":", 1)[1].strip())
                    break
        except Exception:
            pass
    _library_path_cache.append(found)
    return found or None


def bosl2_folder() -> Optional[str]:
    """BOSL2 in one of OpenSCAD's library folders (OPENSCADPATH, OpenSCAD's user library path, or
    Documents\\OpenSCAD\\libraries, also under OneDrive when Documents is redirected there)."""
    home = os.path.expanduser("~")
    candidates = [p for p in os.environ.get("OPENSCADPATH", "").split(os.pathsep) if p]
    if _library_path_cache and _library_path_cache[0]:
        candidates.append(_library_path_cache[0])
    candidates += [os.path.join(home, "OneDrive", "Documents", "OpenSCAD", "libraries"),
                   os.path.join(home, "Documents", "OpenSCAD", "libraries")]
    for base in candidates:
        if os.path.isfile(os.path.join(base, "BOSL2", "std.scad")):
            return os.path.join(base, "BOSL2")
    return None


def bosl2_version() -> str:
    folder = bosl2_folder()
    try:
        with open(os.path.join(folder, "VERSION-INSTALLED.txt"), encoding="utf-8") as f:
            return f.read().split(" (")[0].replace("BOSL2 ", "").strip()
    except (OSError, TypeError):
        return ""


def install_bosl2(progress) -> str:
    """Download BOSL2's latest GitHub release and install its library files into OpenSCAD's user library path.
    progress(text) reports steps. Returns the installed folder. Raises on failure."""
    import io
    import json
    import shutil
    import time
    import urllib.request
    import zipfile
    lib = openscad_library_path()
    if not lib:
        raise RuntimeError("OpenSCAD isn't set up (or didn't report its library folder); set its location first")
    headers = {"User-Agent": "Cura-AIPrintAssistant", "Accept": "application/vnd.github+json"}
    progress("Asking GitHub for the latest BOSL2 release…")
    with urllib.request.urlopen(urllib.request.Request(
            "https://api.github.com/repos/BelfrySCAD/BOSL2/releases/latest", headers=headers), timeout=30) as r:
        release = json.loads(r.read().decode("utf-8"))
    tag = release["tag_name"]
    if not re.fullmatch(r"v?[0-9][0-9A-Za-z.\-]*", tag):
        raise RuntimeError(f"unexpected release name {tag!r}")
    progress(f"Downloading BOSL2 {tag}…")
    url = f"https://github.com/BelfrySCAD/BOSL2/archive/refs/tags/{tag}.zip"
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "Cura-AIPrintAssistant"}),
                                timeout=180) as r:
        data = r.read()
    zf = zipfile.ZipFile(io.BytesIO(data))
    files = {}
    for name in zf.namelist():
        parts = name.split("/", 1)
        if len(parts) == 2 and parts[1] and "/" not in parts[1] and \
                (parts[1].endswith(".scad") or parts[1] in ("LICENSE", "README.md")):
            files[parts[1]] = zf.read(name)
    if "std.scad" not in files:
        raise RuntimeError("the download doesn't look like BOSL2 (no std.scad)")
    progress(f"Installing {len(files)} files…")
    dest = os.path.join(lib, "BOSL2")
    staging = dest + ".installing"
    shutil.rmtree(staging, ignore_errors=True)
    os.makedirs(staging)
    for rel, content in files.items():
        with open(os.path.join(staging, rel), "wb") as f:
            f.write(content)
    with open(os.path.join(staging, "VERSION-INSTALLED.txt"), "w", encoding="utf-8") as f:
        f.write(f"BOSL2 {tag} (GitHub release {release.get('published_at', '')[:10]}), installed "
                f"{time.strftime('%Y-%m-%d')} by the AI Print Assistant plugin for Cura\n")
    if os.path.isdir(dest):
        shutil.rmtree(dest)
    os.replace(staging, dest)
    return dest


def install_openscad(progress) -> str:
    """Download the portable OpenSCAD zip, check its SHA-256, unpack it into the plugin's own folder (no
    installer, no administrator rights) and point the OpenSCAD setting at it. Returns openscad.exe's path."""
    import hashlib
    import tempfile
    import urllib.request
    import zipfile
    if not IS_WINDOWS:
        raise RuntimeError("the OpenSCAD installer is for Windows; install OpenSCAD from openscad.org instead")
    spec = OPENSCAD_PORTABLE
    progress(f"Downloading OpenSCAD {spec['version']} (about 21 MB)…")
    digest = hashlib.sha256()
    fd, tmp = tempfile.mkstemp(suffix=".zip", prefix="openscad-")
    try:
        with os.fdopen(fd, "wb") as out, urllib.request.urlopen(
                urllib.request.Request(spec["url"], headers={"User-Agent": "Cura-AIPrintAssistant"}), timeout=60) as r:
            total = int(r.headers.get("Content-Length") or 0)
            done, last = 0, -1
            while True:
                chunk = r.read(1 << 16)
                if not chunk:
                    break
                out.write(chunk)
                digest.update(chunk)
                done += len(chunk)
                pct = done * 100 // total if total else -1
                if pct >= 0 and pct // 10 != last:
                    last = pct // 10
                    progress(f"Downloading OpenSCAD {spec['version']}… {pct}%")
        if digest.hexdigest() != spec["sha256"]:
            raise RuntimeError("the download doesn't match OpenSCAD's published checksum; nothing was installed")
        progress("Checksum OK, unpacking…")
        dest = portable_openscad_folder()
        staging = dest + ".installing"
        shutil.rmtree(staging, ignore_errors=True)
        with zipfile.ZipFile(tmp) as z:
            for name in z.namelist():  # refuse paths that would land outside the folder
                target = os.path.normpath(os.path.join(staging, name))
                if not target.startswith(os.path.normpath(staging) + os.sep) and target != os.path.normpath(staging):
                    raise RuntimeError(f"unexpected path in the zip: {name}")
            z.extractall(staging)
        if not _find_in(staging):
            raise RuntimeError("openscad.exe isn't in the download")
        shutil.rmtree(dest, ignore_errors=True)
        os.replace(staging, dest)
    finally:
        try:
            os.remove(tmp)
        except OSError:
            pass
    return _find_in(dest)  # the caller saves it as the OpenSCAD setting (on Cura's main thread)


def use_openscad(exe: str) -> None:
    """Main thread: make exe the OpenSCAD the plugin uses."""
    _prefs().setValue(OPENSCAD_PATH, exe)
    _library_path_cache.clear()


def openscad_path() -> Optional[str]:
    """The OpenSCAD executable to run, preferring the console build (openscad.com) next to openscad.exe."""
    path = _clean(str(_prefs().getValue(OPENSCAD_PATH) or ""))
    if not path or not os.path.isfile(path):
        return None
    console = os.path.splitext(path)[0] + ".com"
    return console if os.path.isfile(console) else path
