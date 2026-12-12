"""Claude Assistant: prompt Claude Code from a panel inside Cura.

Each prompt runs `claude -p` (Claude Code, non-interactive) with only this plugin's Cura tools enabled: the built-in
tools (files, shell, web) are switched off, so a prompt in Cura can't reach anything outside Cura. The tools are served
by a small MCP server inside the plugin (127.0.0.1, random port, per-session bearer token). Follow-up prompts resume
the same Claude Code session until "New conversation" is pressed.
"""
import json
import os
import shutil
import subprocess
import threading
from typing import Optional

from PyQt6.QtCore import QObject, pyqtProperty, pyqtSignal, pyqtSlot

from UM.Extension import Extension
from UM.Logger import Logger
from UM.PluginRegistry import PluginRegistry
from cura.CuraApplication import CuraApplication

from . import cura_tools
from .mcp_server import McpServer

PLUGIN_ID = "ClaudeAssistant"

SYSTEM_PROMPT = """You are working inside UltiMaker Cura for the user, through the `cura` tools only.
- Read the printer and plate with get_printer / get_scene before answering questions about them.
- Setting keys are Cura's internal keys (search_settings finds them by label); values come back as Cura resolves them.
- Slice with slice_and_report when the user asks for time, filament or cost.
- To open a model by name, use find_models on the folder the user names (default: C:\\Users\\riazs\\OneDrive\\3D Objects),
  then open_model with the path. If several files match, list them and ask which one, unless one is clearly meant.
- printer_status reads what the real printers are doing now (Moonraker). It cannot start, pause or stop prints.
- You cannot change settings, move or scale objects, or edit G-code yet. If asked, say exactly which settings you
  would change and to what, so the user can do it or wait for the next version.
- Lengths are mm, temperatures °C, speeds mm/s. Keep answers short; the user reads them in a small panel."""


def _find_claude() -> Optional[str]:
    found = shutil.which("claude")
    if found:
        return found
    candidate = os.path.join(os.path.expanduser("~"), ".local", "bin", "claude.exe")
    return candidate if os.path.exists(candidate) else None


class ClaudeAssistant(QObject, Extension):
    logChanged = pyqtSignal()
    busyChanged = pyqtSignal()
    _workerLine = pyqtSignal(str)
    _workerDone = pyqtSignal(int)

    def __init__(self, parent=None) -> None:
        QObject.__init__(self, parent)
        Extension.__init__(self)
        self.setMenuName("Claude Assistant")
        self.addMenuItem("Open", self.showPanel)
        self._view = None
        self._log = ""
        self._busy = False
        self._session_id: Optional[str] = None
        self._proc: Optional[subprocess.Popen] = None
        self._server: Optional[McpServer] = None
        self._workerLine.connect(self._append)
        self._workerDone.connect(self._finished)
        CuraApplication.getInstance().applicationShuttingDown.connect(self._shutdown)

    # ---- panel -------------------------------------------------------------------------------------------------
    def showPanel(self) -> None:
        if self._view is None:
            path = os.path.join(PluginRegistry.getInstance().getPluginPath(PLUGIN_ID), "ClaudeAssistant.qml")
            self._view = CuraApplication.getInstance().createQmlComponent(path, {"manager": self})
            if self._view is None:
                Logger.log("e", "Claude Assistant: could not create the panel")
                return
            # A tool window owned by Cura's main window: floats above Cura, minimises with it, no taskbar entry.
            main = CuraApplication.getInstance().getMainWindow()
            if main is not None:
                self._view.setTransientParent(main)
        self._view.show()
        self._view.raise_()
        self._view.requestActivate()

    @pyqtProperty(str, notify=logChanged)
    def log(self) -> str:
        return self._log

    @pyqtProperty(bool, notify=busyChanged)
    def busy(self) -> bool:
        return self._busy

    @pyqtProperty(bool, notify=busyChanged)
    def inConversation(self) -> bool:
        return self._session_id is not None

    @pyqtSlot(str)  # a real slot, so lines emitted from the worker thread are queued onto the main thread
    def _append(self, text: str) -> None:
        self._log += text if text.endswith("\n") else text + "\n"
        self.logChanged.emit()

    def _set_busy(self, value: bool) -> None:
        self._busy = value
        self.busyChanged.emit()

    @pyqtSlot()
    def newConversation(self) -> None:
        if self._busy:
            return
        self._session_id = None
        self._log = ""
        self.logChanged.emit()
        self.busyChanged.emit()

    @pyqtSlot()
    def stop(self) -> None:
        if self._proc and self._proc.poll() is None:
            self._proc.terminate()
            self._append("[stopped]")

    @pyqtSlot(str)
    def send(self, prompt: str) -> None:
        prompt = prompt.strip()
        if not prompt or self._busy:
            return
        claude = _find_claude()
        if not claude:
            self._append("Claude Code (claude.exe) was not found in PATH or ~/.local/bin.")
            return
        try:
            self._ensure_server()
            workdir = self._ensure_workdir()
        except Exception as e:
            self._append(f"Could not start: {e}")
            return
        self._append(f"\nYou: {prompt}")
        self._set_busy(True)
        mcp_config = json.dumps({"mcpServers": {"cura": {
            "type": "http", "url": self._server.url, "headers": {"Authorization": f"Bearer {self._server.token}"}}}})
        cmd = [claude, "-p", prompt, "--output-format", "stream-json", "--verbose",
               "--mcp-config", mcp_config, "--strict-mcp-config",
               "--tools", "", "--allowedTools", "mcp__cura",
               "--append-system-prompt", SYSTEM_PROMPT]
        if self._session_id:
            cmd += ["--resume", self._session_id]
        threading.Thread(target=self._run, args=(cmd, workdir), name="ClaudeAssistantRun", daemon=True).start()

    # ---- Claude Code run (worker thread) ------------------------------------------------------------------------
    def _run(self, cmd, workdir) -> None:
        code = -1
        try:
            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            self._proc = subprocess.Popen(cmd, cwd=workdir, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                          stderr=subprocess.PIPE, creationflags=flags)
            for raw in self._proc.stdout:
                line = raw.decode("utf-8", errors="replace").strip()
                if line:
                    self._handle_event(line)
            code = self._proc.wait()
            if code != 0:
                err = self._proc.stderr.read().decode("utf-8", errors="replace").strip()
                if err:
                    self._workerLine.emit(f"[claude exited {code}] {err[-800:]}")
        except Exception as e:
            self._workerLine.emit(f"[error running Claude Code] {e}")
        finally:
            self._workerDone.emit(code)

    def _handle_event(self, line: str) -> None:
        try:
            ev = json.loads(line)
        except ValueError:
            return
        kind = ev.get("type")
        if kind == "system" and ev.get("subtype") == "init":
            self._session_id = ev.get("session_id") or self._session_id
        elif kind == "assistant":
            for block in (ev.get("message") or {}).get("content", []):
                if block.get("type") == "text" and block.get("text", "").strip():
                    self._workerLine.emit(f"Claude: {block['text'].strip()}")
                elif block.get("type") == "tool_use":
                    name = block.get("name", "").replace("mcp__cura__", "")
                    args = json.dumps(block.get("input") or {}, ensure_ascii=False)
                    self._workerLine.emit(f"  → {name} {args if args != '{}' else ''}".rstrip())
        elif kind == "user":
            for block in (ev.get("message") or {}).get("content", []):
                if isinstance(block, dict) and block.get("type") == "tool_result" and block.get("is_error"):
                    self._workerLine.emit("  ✗ tool error")
        elif kind == "result":
            secs = (ev.get("duration_ms") or 0) / 1000
            self._workerLine.emit(f"[done in {secs:.0f} s]" if ev.get("subtype") == "success"
                                  else f"[stopped: {ev.get('subtype')}]")

    @pyqtSlot(int)
    def _finished(self, _code: int) -> None:
        self._proc = None
        self._set_busy(False)

    # ---- plumbing -----------------------------------------------------------------------------------------------
    def _ensure_server(self) -> None:
        if self._server is None:
            self._server = McpServer(cura_tools.TOOL_DEFS, cura_tools.call_tool,
                                     lambda msg: Logger.log("w", f"Claude Assistant: {msg}"))
            self._server.start()
            Logger.log("i", f"Claude Assistant: tool server on 127.0.0.1:{self._server.port}")

    def _ensure_workdir(self) -> str:
        """Claude Code runs in its own folder, whose CLAUDE.md describes this setup and the user's printers."""
        base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
        workdir = os.path.join(base, "ClaudeAssistant", "workspace")
        os.makedirs(workdir, exist_ok=True)
        src = os.path.join(PluginRegistry.getInstance().getPluginPath(PLUGIN_ID), "workspace_CLAUDE.md")
        if os.path.exists(src):
            shutil.copyfile(src, os.path.join(workdir, "CLAUDE.md"))
        return workdir

    def _shutdown(self) -> None:
        self.stop()
        if self._server:
            self._server.stop()
