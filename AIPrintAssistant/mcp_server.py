"""Minimal MCP server (streamable HTTP transport, plain JSON responses).

Two are used: one for the panel's own Claude Code runs (random port, a new token each Cura session) and, when the
user turns it on in Settings, one for other AI apps (a fixed port and a saved token). Both listen on 127.0.0.1 only,
require the bearer token, and refuse requests whose Host isn't this computer (so a web page can't reach them through
DNS rebinding). They speak the parts of MCP needed for tools: initialize (with instructions), notifications, ping,
tools/list and tools/call.
"""
import base64
import json
import secrets
import socket
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable, Dict, List, Optional

PROTOCOL_VERSION = "2025-06-18"


class _ExclusiveServer(ThreadingHTTPServer):
    """An HTTP server that owns its port: Python's default (SO_REUSEADDR) lets a second program listen on the same
    port on Windows, so a fixed port could be silently shared and requests reach the wrong one."""
    allow_reuse_address = False

    def server_bind(self):
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):  # Windows
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


class McpServer:
    def __init__(self, tools: List[Dict[str, Any]], call: Callable[[str, Dict[str, Any]], Any], log: Callable[[str], None],
                 port: int = 0, token: Optional[str] = None, instructions: Optional[Callable[[], str]] = None,
                 on_call: Optional[Callable[[str, Dict[str, Any]], Callable[[bool], None]]] = None,
                 version: str = "0.1.0", thread_name: str = "AIPrintAssistantMCP"):
        """tools: [{name, description, inputSchema}]; call(name, arguments) -> JSON-serialisable result (raises on error).
        port 0 = a free port. instructions() is sent to the client at initialize. on_call(name, arguments) is told
        about each tool call and returns a function called with True / False when it ends. Raises OSError when the
        port is taken."""
        self._tools = tools
        self._call = call
        self._log = log
        self._instructions = instructions
        self._on_call = on_call
        self._version = version
        self.token = token or secrets.token_urlsafe(32)
        self._httpd = _ExclusiveServer(("127.0.0.1", port), self._handler())
        self._httpd.daemon_threads = True
        self.port = self._httpd.server_address[1]
        self._thread = threading.Thread(target=self._httpd.serve_forever, name=thread_name, daemon=True)

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}/mcp"

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._httpd.shutdown()
        self._httpd.server_close()

    def _dispatch(self, msg: Dict[str, Any]) -> Any:
        method = msg.get("method")
        params = msg.get("params") or {}
        if method == "initialize":
            result = {"protocolVersion": params.get("protocolVersion", PROTOCOL_VERSION),
                      "capabilities": {"tools": {"listChanged": False}},
                      "serverInfo": {"name": "cura", "version": self._version}}
            if self._instructions is not None:
                try:
                    result["instructions"] = self._instructions()
                except Exception as e:
                    self._log(f"could not build the instructions: {e}")
            return result
        if method == "ping":
            return {}
        if method == "tools/list":
            return {"tools": self._tools}
        if method == "tools/call":
            name = params.get("name", "")
            done = self._on_call(name, params.get("arguments") or {}) if self._on_call else None
            try:
                result = self._call(name, params.get("arguments") or {})
                images = result.pop("_images", []) if isinstance(result, dict) else []
                text = result if isinstance(result, str) else json.dumps(result, indent=1, ensure_ascii=False)
                content = [{"type": "text", "text": text}]
                for path in images:  # PNG files, sent so Claude can look at them
                    try:
                        with open(path, "rb") as f:
                            content.append({"type": "image", "mimeType": "image/png",
                                            "data": base64.b64encode(f.read()).decode("ascii")})
                    except OSError as e:
                        self._log(f"could not attach image {path}: {e}")
                if done:
                    done(True)
                return {"content": content, "isError": False}
            except Exception as e:  # tool errors go back to Claude as tool errors, not protocol errors
                self._log(f"tool {name} failed: {e}")
                if done:
                    done(False)
                return {"content": [{"type": "text", "text": f"ERROR: {e}"}], "isError": True}
        raise KeyError(method)

    def _handler(self):
        server = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):  # keep Cura's log clean
                pass

            def _send(self, code: int, body: Any = None) -> None:
                data = b"" if body is None else json.dumps(body).encode("utf-8")
                self.send_response(code)
                if body is not None:
                    self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                if data:
                    self.wfile.write(data)

            def _authorised(self) -> bool:
                host = (self.headers.get("Host") or "").rsplit(":", 1)[0].strip("[]").lower()
                if host not in ("127.0.0.1", "localhost", "::1"):  # DNS rebinding: a web page using another name
                    return False
                return secrets.compare_digest(self.headers.get("Authorization", ""), f"Bearer {server.token}")

            def do_GET(self):  # no server-to-client stream
                self._send(405 if self._authorised() else 401)

            def do_DELETE(self):
                self._send(200 if self._authorised() else 401)

            def do_POST(self):
                if self.path.split("?")[0] != "/mcp" or not self._authorised():
                    self._send(401)
                    return
                try:
                    payload = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"null")
                except ValueError:
                    self._send(400, {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "parse error"}})
                    return
                batch = payload if isinstance(payload, list) else [payload]
                replies = []
                for msg in batch:
                    if not isinstance(msg, dict) or "id" not in msg:  # notification or response: nothing to answer
                        continue
                    try:
                        replies.append({"jsonrpc": "2.0", "id": msg["id"], "result": server._dispatch(msg)})
                    except KeyError:
                        replies.append({"jsonrpc": "2.0", "id": msg["id"],
                                        "error": {"code": -32601, "message": f"method not found: {msg.get('method')}"}})
                    except Exception as e:
                        replies.append({"jsonrpc": "2.0", "id": msg["id"], "error": {"code": -32603, "message": str(e)}})
                if not replies:
                    self._send(202)
                else:
                    self._send(200, replies if isinstance(payload, list) else replies[0])

        return Handler
