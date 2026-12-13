"""First-run check: is Claude Code installed and signed in? Runs `claude --version` and `claude auth status`
(on a worker thread) and turns the result into a one-line summary for Settings and, when something is missing,
the steps to fix it for the panel's banner.

Only loggedIn, authMethod and subscriptionType are read from `claude auth status`; its other fields (such as the
account's email address) are ignored.
"""
import json
import os
import subprocess
from typing import Any, Dict, Optional

INSTALL = {
    "nt": "irm https://claude.ai/install.ps1 | iex",
    "posix": "curl -fsSL https://claude.ai/install.sh | bash",
}
DOCS = "https://code.claude.com/docs/en/setup"
PLAN_NAMES = {"pro": "Claude Pro", "max": "Claude Max", "team": "Claude Team", "enterprise": "Claude Enterprise"}


def _run(cmd, timeout: float = 30) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, timeout=timeout, stdin=subprocess.DEVNULL,
                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def check(exe: Optional[str]) -> Dict[str, Any]:
    """{"ok": bool, "summary": one line, "problem": what to do (empty when ok), "command": a command to run}"""
    shell = "PowerShell" if os.name == "nt" else "a terminal"
    install = INSTALL["nt" if os.name == "nt" else "posix"]
    if not exe:
        return {"ok": False, "summary": "Claude Code isn't installed (or isn't on PATH)",
                "problem": (f"The assistant runs on Claude Code, which isn't installed on this computer (or isn't on "
                            f"PATH). Install it from {shell}, then sign in with your Anthropic account, and press "
                            f"Check again:"),
                "command": f"{install}\nclaude auth login", "docs": DOCS}
    try:
        version = _run([exe, "--version"]).stdout.decode("utf-8", "replace").strip().splitlines()[0]
    except Exception as e:
        return {"ok": False, "summary": f"Claude Code didn't start ({e})",
                "problem": f"Claude Code was found at {exe} but didn't start. Reinstall it from {shell}, then press "
                           "Check again:", "command": install, "docs": DOCS}
    version = version.replace("(Claude Code)", "").strip()
    try:
        status = json.loads(_run([exe, "auth", "status"]).stdout.decode("utf-8", "replace") or "{}")
    except (ValueError, subprocess.SubprocessError, OSError):
        status = {}
    if not status.get("loggedIn"):
        return {"ok": False, "summary": f"Claude Code {version}, not signed in",
                "problem": f"Claude Code is installed but not signed in. Sign in from {shell} with your Claude "
                           "subscription or Anthropic Console account, then press Check again:",
                "command": "claude auth login", "docs": DOCS}
    plan = PLAN_NAMES.get(str(status.get("subscriptionType") or "").lower())
    how = plan or ("an API key" if "api" in str(status.get("authMethod") or "").lower() else "signed in")
    return {"ok": True, "summary": f"Claude Code {version}, signed in" + (f" ({how})" if how != "signed in" else ""),
            "problem": "", "command": "", "docs": DOCS}
