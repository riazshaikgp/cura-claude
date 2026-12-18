"""Tests that run without Cura (on GitHub too): the parts of the plugin that are plain logic, with stand-ins for
the Cura, Uranium and Qt modules they import.

    uv run --python 3.12 --with pytest --with numpy --with trimesh --with scipy pytest tests/test_offline.py
"""
import base64
import importlib
import json
import math
import os
import sys
import types

import pytest

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, ROOT)


# ---- stand-ins for the modules Cura provides ------------------------------------------------------------------------

class FakeApp:
    """CuraApplication.getInstance(): only what the tested code touches; tests replace parts of it."""
    instance = None

    def __init__(self):
        self.prefs = FakePrefs()

    @classmethod
    def getInstance(cls):
        return cls.instance

    def getPreferences(self):
        return self.prefs


class FakePref:
    def __init__(self, value=None):
        self.value = value

    def getValue(self):
        return self.value


class FakePrefs:
    """Uranium's Preferences: groups of keys; values read from cura.cfg come back as strings."""
    def __init__(self):
        self._preferences = {}

    def addPreference(self, key, default):
        group, name = key.split("/")
        self._preferences.setdefault(group, {}).setdefault(name, FakePref(default))

    def getValue(self, key):
        group, name = key.split("/")
        pref = self._preferences.get(group, {}).get(name)
        value = pref.getValue() if pref else None
        return {"True": True, "False": False}.get(value, value) if isinstance(value, str) else value

    def setValue(self, key, value):
        group, name = key.split("/")
        self._preferences[group][name].value = value

    def removePreference(self, key):
        group, name = key.split("/")
        del self._preferences[group][name]


def _stub(name, **attrs):
    module = types.ModuleType(name)
    module.__dict__.update(attrs)
    sys.modules[name] = module
    return module


for _name in ("PyQt6", "UM", "UM.Backend", "UM.Scene", "UM.Scene.Iterator", "cura"):
    _stub(_name)
_stub("PyQt6.QtCore", QUrl=object)
_stub("UM.Backend.Backend", BackendState=types.SimpleNamespace(Done=1, Processing=2, Error=3, Disabled=4))
_stub("UM.Scene.Iterator.DepthFirstIterator", DepthFirstIterator=lambda root: [])
_stub("UM.Scene.Selection", Selection=object)
_stub("cura.CuraApplication", CuraApplication=FakeApp)
# the package itself, without running its __init__ (which builds the Qt panel)
_package = types.ModuleType("AIPrintAssistant")
_package.__path__ = [os.path.join(ROOT, "AIPrintAssistant")]
sys.modules["AIPrintAssistant"] = _package

printers = importlib.import_module("AIPrintAssistant.printers")
settings = importlib.import_module("AIPrintAssistant.settings")
cura_tools = importlib.import_module("AIPrintAssistant.cura_tools")
follow = importlib.import_module("AIPrintAssistant.follow")
compat = importlib.import_module("AIPrintAssistant.compat")
claude_check = importlib.import_module("AIPrintAssistant.claude_check")


@pytest.fixture
def app():
    FakeApp.instance = FakeApp()
    yield FakeApp.instance
    FakeApp.instance = None


# ---- reading Cura G-code ------------------------------------------------------------------------------------------

def _gcode(layers=4, relative=False, header=True, mesh="cube.stl"):
    lines = [";FLAVOR:Marlin"] + ([f";MAXZ:{0.2 * layers:.1f}"] if header else []) + \
            ["G28", "M83" if relative else "M82", "G92 E0", ";MESH:NONMESH", ";TYPE:SKIRT",
             "G0 X0 Y0 Z0.2"]
    e = 0.0
    for n in range(layers):
        lines += [f";LAYER:{n}", f"G0 X10 Y10 Z{0.2 * (n + 1):.1f}", ";TYPE:SKIRT", ";MESH:NONMESH",
                  "G1 X0 Y0 E1" if relative else f"G1 X0 Y0 E{e + 1:.1f}", f";MESH:{mesh}", ";TYPE:WALL-OUTER",
                  "G0 X10 Y10"]
        e += 1
        for x, y in ((30, 10), (30, 25), (10, 25), (10, 10)):
            e += 1
            lines.append(f"G1 X{x} Y{y} E{1 if relative else e:.1f}")
    return ("\n".join(lines) + "\nG1 Z20\n").encode()


def test_gcode_layers_objects_and_height():
    data = _gcode(layers=4)
    parsed = printers.parse_cura_gcode(data)
    assert len(parsed["layer_offsets"]) == 4
    assert all(data[o:].startswith(b";LAYER:") for o in parsed["layer_offsets"])
    assert parsed["layer_z"] == [0.2, 0.4, 0.6, 0.8]
    assert parsed["height"] == 0.8  # ;MAXZ:, not the Z20 lift at the end
    assert parsed["objects"] == [{"name": "cube.stl", "polygon": [[10.0, 10.0], [10.0, 25.0], [30.0, 25.0], [30.0, 10.0]]}]


def test_gcode_relative_extrusion_and_no_header():
    parsed = printers.parse_cura_gcode(_gcode(layers=3, relative=True, header=False))
    assert parsed["layer_z"] == [0.2, 0.4, 0.6]
    assert parsed["height"] == 0.6  # the highest extruding move
    assert parsed["objects"][0]["polygon"][2] == [30.0, 25.0]


# ---- printer states ------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("flags, connected, completion, expected", [
    ({}, False, None, "offline"),
    ({"operational": True, "ready": True}, True, None, "standby"),
    ({"printing": True}, True, 10, "printing"),
    ({"pausing": True}, True, 10, "printing"),
    ({"paused": True}, True, 50, "paused"),
    ({"closedOrError": True}, True, None, "error"),
    ({"operational": True}, True, 100, "complete"),
])
def test_octoprint_states(flags, connected, completion, expected):
    assert printers.OctoPrintPrinter._state(flags, connected, completion) == expected


def test_octoprint_headers():
    p = printers.OctoPrintPrinter("x", "https://pi:5000/octo/", "KEY", "user:pass")
    assert p.url == "https://pi:5000/octo" and p.host == "pi"
    assert p.headers == {"X-Api-Key": "KEY", "Authorization": "Basic " + base64.b64encode(b"user:pass").decode()}


# ---- Follow print -------------------------------------------------------------------------------------------------

KLIPPER_OBJECT = {"name": "VENTURI_STAND_STL", "polygon": [[82.169, 82.201], [82.169, 137.799], [137.79, 137.799], [137.79, 82.201]]}
PLATE = [{"name": "venturi_stand.stl", "x": 56.0, "y": 56.0, "top": 171.0}]


def test_follow_match():
    assert follow.match(PLATE, [KLIPPER_OBJECT], "x.gcode", 171.0)[0]
    assert follow.match([dict(PLATE[0], x=56.0, y=56.0)], [dict(KLIPPER_OBJECT, name="venturi_stand.stl")],
                        "x.gcode", 171.0)[0]  # OctoPrint: names as Cura's ;MESH: writes them
    ok, why = follow.match([dict(PLATE[0], x=50.4, y=50.4, top=153.9)], [KLIPPER_OBJECT], "x.gcode", 171.0)
    assert not ok and "different scale" in why
    assert not follow.match([dict(PLATE[0], name="other.stl")], [KLIPPER_OBJECT], "x.gcode", 171.0)[0]
    assert not follow.match([], [KLIPPER_OBJECT], "x.gcode", 171.0)[0]
    assert follow.match(PLATE, [], "CE3_venturi_stand.gcode", 171.0)[0]  # no object list: by file name


def test_layer_for_z():
    heights = [round(0.2 * i, 3) for i in range(1, 856)]
    assert follow.layer_for_z(heights, 109.4) == 547
    assert follow.layer_for_z(heights, 0.2) == 1
    assert follow.layer_for_z(heights, 500) == 855


# ---- model check without networkx (Cura 5.1 doesn't include it) ----------------------------------------------------

def test_broken_faces_and_bodies():
    mesh_check = importlib.import_module("AIPrintAssistant.mesh_check")
    trimesh = pytest.importorskip("trimesh")
    box = trimesh.creation.box()
    two = trimesh.util.concatenate([box, trimesh.creation.box().apply_translation([5, 0, 0])])
    sphere = trimesh.creation.icosphere(3)
    holed = trimesh.Trimesh(sphere.vertices, sphere.faces[5:], process=True)
    assert (len(mesh_check.broken_faces(box.faces)), mesh_check.body_count(len(box.vertices), box.faces)) == (0, 1)
    assert mesh_check.body_count(len(two.vertices), two.faces) == 2
    assert len(mesh_check.broken_faces(holed.faces)) == 8
    assert mesh_check.check(box, 0.4)["problems"] == ["none found"]


# ---- anti-warping tabs --------------------------------------------------------------------------------------------

def test_tab_corners():
    square = [(x, y) for x in range(21) for y in (0, 20)] + [(x, y) for x in (0, 20) for y in range(21)]
    assert sorted(map(tuple, cura_tools.tab_positions(square, min_gap=10))) == [(0, 0), (0, 20), (20, 0), (20, 20)]
    circle = [(25 * math.cos(a / 200 * 2 * math.pi), 25 * math.sin(a / 200 * 2 * math.pi)) for a in range(200)]
    assert cura_tools.tab_positions(circle, min_gap=10) == []
    rounded = []
    for cx, cy, a0 in ((57, 27, 0), (3, 27, 90), (3, 3, 180), (57, 3, 270)):
        rounded += [(cx + 3 * math.cos(math.radians(a0 + k * 9)), cy + 3 * math.sin(math.radians(a0 + k * 9)))
                    for k in range(11)]
    assert len(cura_tools.tab_positions(rounded, min_gap=10)) == 4


# ---- settings: the rename migration -------------------------------------------------------------------------------

def test_migration_from_old_name(app, tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    if sys.platform == "darwin":
        monkeypatch.setattr(settings.os.path, "expanduser", lambda p: str(tmp_path) if p == "~" else p)
    base = os.path.dirname(settings.data_dir())
    old_dir = os.path.join(base, "ClaudeAssistant")
    os.makedirs(os.path.join(old_dir, "openscad"))
    picture = os.path.join(old_dir, "views", "p.png")
    with open(os.path.join(old_dir, "state.json"), "w") as f:
        json.dump({"session_id": "abc", "messages": [{"kind": "image", "extra": picture}]}, f)
    prefs = app.prefs
    prefs._preferences["claude_assistant"] = {"allow_web": FakePref("False"), "user_notes": FakePref("hello"),
                                              "openscad_path": FakePref(os.path.join(old_dir, "openscad", "x"))}
    for key in ("allow_web", "user_notes", "openscad_path"):
        prefs.addPreference(settings.PREFIX + key, "")
    done = settings.migrate_old_name()
    assert done == ["3 setting(s)", "the data folder"]
    assert settings.migrate_old_name() == []  # only once
    assert prefs.getValue(settings.PREFIX + "allow_web") is False
    assert prefs.getValue(settings.PREFIX + "user_notes") == "hello"
    assert prefs.getValue(settings.PREFIX + "openscad_path") == os.path.join(settings.data_dir(), "openscad", "x")
    assert not os.path.exists(old_dir)
    state = json.load(open(settings.data_dir("state.json")))
    assert state["messages"][0]["extra"] == os.path.join(settings.data_dir(), "views", "p.png")
    prefs._preferences["claude_assistant"] = {"model": FakePref("opus")}  # Cura re-reads cura.cfg
    settings.drop_old_group()
    assert "claude_assistant" not in prefs._preferences


def test_spending_today(app):
    for key in (settings.LIMIT_CONVERSATION, settings.LIMIT_DAY, settings.DAY_DATE, settings.DAY_SPENT):
        app.prefs.addPreference(key, "0" if "usd" in key else "")
    app.prefs.setValue(settings.LIMIT_DAY, "2,50")
    assert settings.limit_day() == 2.5 and settings.limit_conversation() == 0
    assert settings.spent_today() == 0
    settings.add_spent_today(0.25)
    settings.add_spent_today(0.5)
    assert abs(settings.spent_today() - 0.75) < 1e-9
    app.prefs.setValue(settings.DAY_DATE, "2000-01-01")  # yesterday's total doesn't count
    assert settings.spent_today() == 0


# ---- first-run check ----------------------------------------------------------------------------------------------

def test_claude_missing():
    r = claude_check.check(None)
    assert not r["ok"] and "claude auth login" in r["command"] and "claude.ai/install" in r["command"]


# ---- compatibility checks and the tool gate ------------------------------------------------------------------------

def _cura_parts(app, post_processing=True, layer_view=True):
    pp = types.SimpleNamespace(_script_list=[], _loaded_scripts={}, _script_labels={}, loadAllScripts=1,
                               addScriptToList=1, removeScriptByIndex=1, writeScriptsToStack=1,
                               scriptListChanged=1, selectedIndexChanged=1)
    if not post_processing:
        del pp._script_list
    view = types.SimpleNamespace(setLayer=1, setMinimumLayer=1, getMaxLayers=1, getCurrentLayer=1,
                                 getMinimumLayer=1, isBusy=1)
    app.getController = lambda: types.SimpleNamespace(getView=lambda n: view if layer_view else None,
                                                      getStage=lambda n: object())
    app.getBackend = lambda: types.SimpleNamespace(_slicing=False, _backend_state=1)
    app.getOutputDeviceManager = lambda: types.SimpleNamespace(writeStarted=types.SimpleNamespace(emit=1))
    app.checkAndExitApplication = 1
    app.getPackageManager = lambda: types.SimpleNamespace(installPackage=1, getPackageLicense=1)
    _stub("UM.PluginRegistry", PluginRegistry=types.SimpleNamespace(
        getInstance=lambda: types.SimpleNamespace(getPluginObject=lambda n: pp)))


def test_compat_all_present(app):
    _cura_parts(app)
    assert compat.run() == {} and compat.disabled_tools == {}
    assert "Everything" in compat.summary()


def test_compat_turns_features_off(app):
    _cura_parts(app, post_processing=False, layer_view=False)
    problems = compat.run()
    assert set(problems) == {"post_processing", "layer_view"}
    assert {"get_post_processing", "set_post_processing", "show_layer", compat.FOLLOW} == set(compat.disabled_tools)
    with pytest.raises(RuntimeError, match="turned off"):
        cura_tools.call_tool("show_layer", {"layer": 3})
    compat.problems.clear()
    compat.disabled_tools.clear()


# ---- OctoPrint printers from Cura's OctoPrint Connection plugin -----------------------------------------------------

def test_octoprint_discovery(app, monkeypatch):
    class Stack:
        def __init__(self, name, meta):
            self.name, self.meta = name, meta

        def getName(self):
            return self.name

        def getMetaDataEntry(self, key, default=None):
            return self.meta.get(key, default)
    app.prefs.addPreference("octoprint/manual_instances", json.dumps({"Pi": {
        "address": "10.0.0.5", "port": 5000, "path": "/octo/", "useHttps": True, "userName": "u", "password": "p"}}))
    app.prefs.addPreference("moonraker/instances", json.dumps({"Klipper": {"url": "http://k1:7125/", "api_key": ""}}))
    stacks = [Stack("Prusa", {"octoprint_id": "Pi", "octoprint_api_key": base64.b64encode(b"KEY").decode()}),
              Stack("Ender", {"octoprint_id": "found"}), Stack("Klipper", {})]
    device = types.SimpleNamespace(_base_url="http://octopi.local:80/", _basic_auth_string="")
    app.getContainerRegistry = lambda: types.SimpleNamespace(findContainerStacks=lambda type=None: stacks)
    app.getOutputDeviceManager = lambda: types.SimpleNamespace(getOutputDevice=lambda i: device if i == "found" else None)
    monkeypatch.setattr(cura_tools, "on_main", lambda fn, timeout=60: fn())
    found = cura_tools._printers()
    assert {n: (p.kind, p.url) for n, p in found.items()} == {
        "Prusa": ("octoprint", "https://10.0.0.5:5000/octo"), "Ender": ("octoprint", "http://octopi.local:80"),
        "Klipper": ("moonraker", "http://k1:7125")}
    assert found["Prusa"].headers["X-Api-Key"] == "KEY"


# ---- the build's check for personal details -------------------------------------------------------------------------

def test_build_leak_patterns():
    spec = importlib.util.spec_from_file_location("build_package", os.path.join(ROOT, "build_package.py"))
    build = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(build)
    hits = lambda text: [what for pattern, what in build.LEAKS for m in pattern.finditer(text)
                         if m.group(0) not in build.ALLOWED_NUMBERS]
    assert hits("host 192.168.1.22") == ["an IP address"]
    assert hits(r"C:\Users\someone\x") == ["a Windows user-folder path"]
    assert hits("tool server on 127.0.0.1:5000") == []


# ---- MCP server (for other AI apps and the panel's own runs) --------------------------------------------------------

def _post(port, body, token, host=None):
    import http.client
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    headers = {"Content-Type": "application/json", "Authorization": f"Bearer {token}"}
    if host:
        headers["Host"] = host
    conn.request("POST", "/mcp", json.dumps(body), headers)
    resp = conn.getresponse()
    data = resp.read()
    conn.close()
    return resp.status, (json.loads(data) if data else None)


def test_mcp_server():
    mcp_server = importlib.import_module("AIPrintAssistant.mcp_server")
    calls = []

    def call(name, args):
        if name == "boom":
            raise ValueError("it broke")
        return {"echo": args}
    tools = [{"name": "echo", "description": "x", "inputSchema": {"type": "object"}}]
    server = mcp_server.McpServer(tools, call, lambda m: None, token="secret-token-123456789",
                                  instructions=lambda: "Use these tools in Cura.",
                                  on_call=lambda n, a: (calls.append([n, None]), lambda ok: calls[-1].__setitem__(1, ok))[1],
                                  version="9.9")
    server.start()
    try:
        port, token = server.port, server.token
        status, r = _post(port, {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}}, token)
        assert status == 200 and r["result"]["instructions"] == "Use these tools in Cura."
        assert r["result"]["serverInfo"] == {"name": "cura", "version": "9.9"}
        status, r = _post(port, {"jsonrpc": "2.0", "id": 2, "method": "tools/list"}, token)
        assert [t["name"] for t in r["result"]["tools"]] == ["echo"]
        status, r = _post(port, {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "echo", "arguments": {"a": 1}}}, token)
        assert not r["result"]["isError"] and json.loads(r["result"]["content"][0]["text"]) == {"echo": {"a": 1}}
        status, r = _post(port, {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "boom"}}, token)
        assert r["result"]["isError"] and "it broke" in r["result"]["content"][0]["text"]
        assert calls == [["echo", True], ["boom", False]]
        assert _post(port, {"jsonrpc": "2.0", "id": 5, "method": "ping"}, "wrong-token")[0] == 401
        assert _post(port, {"jsonrpc": "2.0", "id": 6, "method": "ping"}, token, host="evil.example:%d" % port)[0] == 401
        assert _post(port, {"jsonrpc": "2.0", "id": 7, "method": "ping"}, token, host="localhost:%d" % port)[0] == 200
        with pytest.raises(OSError):  # the port is taken
            mcp_server.McpServer(tools, call, lambda m: None, port=port)
    finally:
        server.stop()


def test_mcp_setup_snippets():
    mcp_setup = importlib.import_module("AIPrintAssistant.mcp_setup")
    s = mcp_setup.snippets("http://127.0.0.1:41741/mcp", "TOKEN")
    assert set(s) == set(mcp_setup.APPS) == set(mcp_setup.WHERE)
    assert s["claude_code"] == 'claude mcp add --transport http cura http://127.0.0.1:41741/mcp --header "Authorization: Bearer TOKEN"'
    desktop = json.loads(s["claude_desktop"])["mcpServers"]["cura"]
    assert desktop["command"] == "npx" and desktop["env"] == {"CURA_AUTH": "Bearer TOKEN"}
    assert json.loads(s["cursor"])["mcpServers"]["cura"]["headers"] == {"Authorization": "Bearer TOKEN"}
    assert json.loads(s["vscode"])["servers"]["cura"]["type"] == "http"



def _fake_moonraker():
    """A tiny Moonraker stand-in on 127.0.0.1: answers like Moonraker and records each request."""
    import http.server
    import threading
    seen = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _answer(self):
            length = int(self.headers.get("Content-Length") or 0)
            body = self.rfile.read(length) if length else b""
            seen.append((self.command, self.path, body))
            if self.path.startswith("/printer/objects/query"):
                status, out = 200, {"result": {"status": {
                    "webhooks": {"state": "ready"}, "print_stats": {"state": "standby", "filename": ""},
                    "extruder": {"temperature": 21.0, "target": 0}, "heater_bed": {"temperature": 20.0, "target": 0},
                    "display_status": {}, "virtual_sdcard": {}}}}
            elif self.path.startswith("/server/files/config/printer.cfg"):
                data = b"[printer]\nkinematics: cartesian\n"
                self.send_response(200)
                self.send_header("Content-Type", "text/plain")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
                return
            elif self.path.startswith("/api/settings"):
                status, out = 200, {"api": {"key": "SECRET1", "allowCrossOrigin": False},
                                    "plugins": {"x": {"access_token": "SECRET2", "url": "http://a"}},
                                    "webcam": {"streamUrl": "/webcam/?action=stream"}}
            elif self.path.startswith("/api/printer/command"):
                seen.append(("ok", "", b""))
                self.send_response(204)
                self.end_headers()
                return
            elif self.path.startswith("/nope"):
                status, out = 404, {"error": {"code": 404, "message": "Not Found"}}
            else:
                status, out = 200, {"result": "ok"}
            data = json.dumps(out).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        do_GET = do_POST = do_DELETE = _answer

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, seen


def test_query_path():
    path = printers.query_path("printer/objects/query", {"webhooks": None, "extruder": "temperature,target",
                                                               "toolhead": ["position", "homed_axes"]})
    assert path == "/printer/objects/query?webhooks&extruder=temperature,target&toolhead=position,homed_axes"
    assert printers.query_path("/printer/gcode/script", {"script": "G28 X\nM104 S0"}) == \
        "/printer/gcode/script?script=G28%20X%0AM104%20S0"


def test_moonraker_tool(monkeypatch):
    server, seen = _fake_moonraker()
    try:
        url = f"http://127.0.0.1:{server.server_address[1]}"
        printer = printers.MoonrakerPrinter("Max", url)
        monkeypatch.setattr(cura_tools, "_pick_printer", lambda want: ("Max", printer))
        cards = []
        answer = {"value": False}
        monkeypatch.setattr(cura_tools, "request_approval", lambda c: (cards.append(c), answer["value"])[1])

        # reads: no card
        out = cura_tools.moonraker({"path": "/printer/objects/query", "params": {"webhooks": None}})
        assert out["result"]["status"]["webhooks"]["state"] == "ready" and not cards
        out = cura_tools.moonraker({"path": "/server/files/config/printer.cfg"})
        assert out["text"].startswith("[printer]") and not cards
        out = cura_tools.moonraker({"path": "/nope"})
        assert out["http_status"] == 404 and out["error"] == "Not Found"

        # actions: a card first; declined sends nothing
        n = len(seen)
        out = cura_tools.moonraker({"method": "POST", "path": "/printer/gcode/script?script=G28"})
        assert "didn't approve" in out["status"] and len(cards) == 1
        assert "no print running" in " ".join(cards[0]["lines"]) and cards[0]["accept"] == "Send"
        assert "G28" in " ".join(cards[0]["lines"])
        assert not any(m == "POST" for m, _p, _b in seen[n:])
        # a GET to an action path still asks
        cura_tools.moonraker({"path": "/printer/emergency_stop"})
        assert len(cards) == 2 and "Emergency stop" in " ".join(cards[1]["lines"])
        # approved: sent
        answer["value"] = True
        out = cura_tools.moonraker({"method": "DELETE", "path": "/server/files/gcodes/old.gcode"})
        assert out["result"] == "ok" and seen[-1][:2] == ("DELETE", "/server/files/gcodes/old.gcode")
        assert "can't be undone" in " ".join(cards[-1]["lines"])

        # sign-in and keys are refused, however written
        for bad in ("/access/api_key", "/ACCESS/oneshot_token", "/%61ccess/api_key", "/printer/../access/api_key"):
            with pytest.raises((PermissionError, ValueError)):
                cura_tools.moonraker({"path": bad})
        assert cura_tools.moonraker({"path": "/access/info"})["result"] == "ok"
    finally:
        server.shutdown()


def test_octoprint_tool(monkeypatch):
    server, seen = _fake_moonraker()
    try:
        printer = printers.OctoPrintPrinter("Prusa", f"http://127.0.0.1:{server.server_address[1]}", "KEY")
        monkeypatch.setattr(printer, "status", lambda: {"state": "printing", "file": "part.gcode"})
        monkeypatch.setattr(cura_tools, "_pick_printer", lambda want: ("Prusa", printer))
        cards, answer = [], {"value": False}
        monkeypatch.setattr(cura_tools, "request_approval", lambda c: (cards.append(c), answer["value"])[1])

        out = cura_tools.octoprint({"path": "/api/settings"})
        text = json.dumps(out["result"])
        assert "SECRET" not in text and "/webcam/" in text and not cards

        out = cura_tools.octoprint({"method": "POST", "path": "/api/printer/command",
                                    "body": {"commands": ["G28", "M104 S200"]}})
        assert "didn't approve" in out["status"]
        lines = " ".join(cards[-1]["lines"])
        assert "G28" in lines and "M104 S200" in lines and "spoil" in lines  # printing: warned
        assert "A print is printing" in cards[-1]["title"] and cards[-1]["accept"] == "Send anyway"
        assert "part.gcode" in lines
        # any write during a print says so, not only G-code
        cura_tools.octoprint({"method": "POST", "path": "/api/printer/bed", "body": {"command": "target", "target": 0}})
        assert "A print is printing" in cards[-1]["title"] and "running print" in " ".join(cards[-1]["lines"])
        # state unknown: said on the card
        monkeypatch.setattr(printer, "status", lambda: {"reachable": False, "state": "offline", "error": "timed out"})
        cura_tools.octoprint({"method": "POST", "path": "/api/printer/bed", "body": {"command": "target", "target": 0}})
        assert "Couldn't check whether a print is running" in " ".join(cards[-1]["lines"])
        monkeypatch.setattr(printer, "status", lambda: {"state": "printing", "file": "part.gcode"})
        with pytest.raises(ValueError):
            cura_tools.octoprint({"method": "POST", "path": "/api/printer/command", "body": {}})
        cura_tools.octoprint({"method": "POST", "path": "/api/job", "body": {"command": "cancel"}})
        assert "can't be resumed" in " ".join(cards[-1]["lines"])

        answer["value"] = True
        out = cura_tools.octoprint({"method": "POST", "path": "/api/printer/command", "body": {"command": "M115"}})
        assert out["http_status"] == 200 and ("ok", "", b"") in seen

        for bad in ("/api/login", "/api/access/users", "/plugin/appkeys/request", "/API/currentuser"):
            with pytest.raises(PermissionError):
                cura_tools.octoprint({"path": bad})
        with pytest.raises(RuntimeError):  # the Moonraker tool won't drive an OctoPrint printer
            cura_tools.moonraker({"path": "/server/info"})
    finally:
        server.shutdown()
