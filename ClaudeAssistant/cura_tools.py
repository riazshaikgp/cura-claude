"""The Cura tools Claude can call. Step 1: read the printer, plate and settings, and slice.

Every tool runs its Cura work on Qt's main thread (Cura's scene and settings are not thread-safe); the MCP server
thread waits for the result. Coordinates are reported in the printer's frame, in mm, relative to the plate centre:
x to the right, y to the back, z up (Cura's scene uses y up and z towards the front).
"""
import threading
import time
from typing import Any, Callable, Dict, List

from UM.Backend.Backend import BackendState
from UM.Scene.Iterator.DepthFirstIterator import DepthFirstIterator
from UM.Scene.Selection import Selection
from cura.CuraApplication import CuraApplication

MAIN_THREAD_TIMEOUT = 60


def on_main(fn: Callable[[], Any], timeout: float = MAIN_THREAD_TIMEOUT) -> Any:
    """Run fn on Cura's main thread and return its result (re-raising its exception)."""
    done = threading.Event()
    box: Dict[str, Any] = {}

    def run():
        try:
            box["result"] = fn()
        except Exception as e:  # handed back to the calling thread
            box["error"] = e
        finally:
            done.set()

    CuraApplication.getInstance().callLater(run)
    if not done.wait(timeout):
        raise TimeoutError("Cura did not respond in time (busy?)")
    if "error" in box:
        raise box["error"]
    return box.get("result")


def _app() -> CuraApplication:
    return CuraApplication.getInstance()


def _stacks():
    gs = _app().getGlobalContainerStack()
    if gs is None:
        raise RuntimeError("no printer is active in Cura")
    return gs, gs.extruderList


def _user_changes(container) -> Dict[str, Any]:
    return {k: container.getProperty(k, "value") for k in sorted(container.getAllKeys())}


def _objects() -> List[Any]:
    root = _app().getController().getScene().getRoot()
    return [n for n in DepthFirstIterator(root)
            if n.callDecoration("isSliceable") and not (n.getParent() and n.getParent().callDecoration("isGroup"))]


def _box(node) -> Dict[str, Any]:
    bb = node.getBoundingBox()
    if bb is None:
        return {}
    lo, hi = bb.minimum, bb.maximum
    return {"x": [round(lo.x, 2), round(hi.x, 2)], "y": [round(-hi.z, 2), round(-lo.z, 2)], "z": [round(lo.y, 2), round(hi.y, 2)],
            "size_mm": {"x": round(hi.x - lo.x, 2), "y": round(hi.z - lo.z, 2), "z": round(hi.y - lo.y, 2)}}


# ---- tools -------------------------------------------------------------------------------------------------------

def get_printer(_args: Dict[str, Any]) -> Dict[str, Any]:
    def work():
        gs, extruders = _stacks()
        registry = _app().getContainerRegistry()
        others = sorted(s.getName() for s in registry.findContainerStacks(type="machine"))
        return {
            "active_printer": gs.getName(),
            "printer_definition": gs.definition.getId(),
            "other_printers": [n for n in others if n != gs.getName()],
            "build_volume_mm": {k: gs.getProperty(f"machine_{k}", "value") for k in ("width", "depth", "height")},
            "gcode_flavor": gs.getProperty("machine_gcode_flavor", "value"),
            "quality": gs.quality.getName(),
            "quality_changes_profile": None if gs.qualityChanges.getId() == "empty_quality_changes" else gs.qualityChanges.getName(),
            "layer_height_mm": gs.getProperty("layer_height", "value"),
            "user_overrides_global": _user_changes(gs.userChanges),
            "extruders": [{
                "position": int(e.getMetaDataEntry("position")),
                "enabled": e.isEnabled,
                "nozzle": e.variant.getName(),
                "nozzle_diameter_mm": e.getProperty("machine_nozzle_size", "value"),
                "material": f'{e.material.getMetaDataEntry("brand", "")} {e.material.getName()}'.strip(),
                "material_type": e.material.getMetaDataEntry("material", ""),
                "intent": e.intent.getName(),
                "user_overrides": _user_changes(e.userChanges),
            } for e in extruders],
        }
    return on_main(work)


def get_scene(_args: Dict[str, Any]) -> Dict[str, Any]:
    def work():
        objs = []
        for n in _objects():
            objs.append({"name": n.getName(), "selected": Selection.isSelected(n),
                         "outside_build_area": bool(getattr(n, "isOutsideBuildArea", lambda: False)()),
                         "group": bool(n.callDecoration("isGroup")), "bounds_mm": _box(n)})
        return {"object_count": len(objs), "objects": objs,
                "note": "bounds are in mm relative to the plate centre: x right, y back, z up"}
    return on_main(work)


def get_settings(args: Dict[str, Any]) -> Dict[str, Any]:
    keys = args.get("keys") or []
    if not keys:
        raise ValueError("give at least one setting key, e.g. ['layer_height', 'infill_sparse_density']")
    pos = int(args.get("extruder", 0))

    def work():
        gs, extruders = _stacks()
        stack = extruders[pos] if pos < len(extruders) else gs
        out = {}
        for k in keys:
            defs = gs.definition.findDefinitions(key=k)
            if not defs:
                out[k] = {"error": "no such setting"}
                continue
            d = defs[0]
            out[k] = {"label": d.label, "value": stack.getProperty(k, "value"), "unit": d.unit or None, "type": d.type,
                      "enabled": stack.getProperty(k, "enabled")}
        return out
    return on_main(work)


def search_settings(args: Dict[str, Any]) -> Dict[str, Any]:
    q = str(args.get("query", "")).lower().strip()
    if not q:
        raise ValueError("give a query, e.g. 'brim' or 'retraction'")
    limit = int(args.get("limit", 25))

    def work():
        gs, extruders = _stacks()
        stack = extruders[0] if extruders else gs
        hits = []
        for d in gs.definition.findDefinitions():
            if d.type == "category" or (q not in d.key.lower() and q not in (d.label or "").lower()):
                continue
            hits.append({"key": d.key, "label": d.label, "value": stack.getProperty(d.key, "value"), "unit": d.unit or None})
            if len(hits) >= limit:
                break
        return {"query": q, "matches": hits}
    return on_main(work)


def slice_and_report(args: Dict[str, Any]) -> Dict[str, Any]:
    timeout = float(args.get("timeout_s", 300))
    finished = threading.Event()
    state: Dict[str, Any] = {"seen_processing": False}

    def on_state(new_state):
        if new_state == BackendState.Processing:
            state["seen_processing"] = True
        elif new_state == BackendState.Done:
            state["result"] = "done"
            finished.set()
        elif new_state in (BackendState.Error, BackendState.Disabled):
            state["result"] = "unable to slice (check for objects outside the build area or invalid settings)"
            finished.set()

    def start():
        if not _objects():
            raise RuntimeError("there is nothing on the build plate to slice")
        backend = _app().getBackend()
        backend.backendStateChange.connect(on_state)
        backend.forceSlice()

    on_main(start)
    try:
        if not finished.wait(timeout):
            raise TimeoutError(f"slicing took longer than {timeout:.0f} s")
    finally:
        on_main(lambda: _app().getBackend().backendStateChange.disconnect(on_state))
    if state.get("result") != "done":
        raise RuntimeError(state.get("result"))
    time.sleep(0.5)  # PrintInformation updates just after the backend reports Done

    def report():
        pi = _app().getPrintInformation()
        seconds = int(pi.currentPrintTime)
        return {"print_time_s": seconds, "print_time": f"{seconds // 3600} h {seconds % 3600 // 60:02d} min",
                "material_length_m": [round(float(x), 2) for x in pi.materialLengths],
                "material_weight_g": [round(float(x), 1) for x in pi.materialWeights],
                "material_cost": [round(float(x), 2) for x in pi.materialCosts],
                "job_name": pi.jobName}
    return on_main(report)


TOOLS = [
    ({"name": "get_printer",
      "description": "The active printer in Cura: name, build volume, quality profile, layer height, and per extruder the "
                     "nozzle, material and intent, plus every setting the user has overridden. Also lists the other printers set up.",
      "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False}}, get_printer),
    ({"name": "get_scene",
      "description": "The objects on the build plate: name, whether selected, whether outside the build area, and bounds in mm "
                     "relative to the plate centre (x right, y back, z up).",
      "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False}}, get_scene),
    ({"name": "get_settings",
      "description": "Current values of Cura settings by key (e.g. layer_height, infill_sparse_density, wall_line_count, "
                     "material_print_temperature, adhesion_type, support_enable), as Cura resolves them for the active printer.",
      "inputSchema": {"type": "object", "properties": {
          "keys": {"type": "array", "items": {"type": "string"}, "description": "Setting keys"},
          "extruder": {"type": "integer", "description": "Extruder position (default 0)"}},
          "required": ["keys"], "additionalProperties": False}}, get_settings),
    ({"name": "search_settings",
      "description": "Find setting keys by words in their key or label (e.g. 'brim', 'retract', 'ironing'), with current values.",
      "inputSchema": {"type": "object", "properties": {
          "query": {"type": "string"}, "limit": {"type": "integer", "description": "Max matches (default 25)"}},
          "required": ["query"], "additionalProperties": False}}, search_settings),
    ({"name": "slice_and_report",
      "description": "Slice the build plate in Cura and report print time, filament length (m), weight (g) and cost.",
      "inputSchema": {"type": "object", "properties": {
          "timeout_s": {"type": "number", "description": "Give up after this many seconds (default 300)"}},
          "additionalProperties": False}}, slice_and_report),
]

TOOL_DEFS = [t for t, _ in TOOLS]
_IMPL = {t["name"]: fn for t, fn in TOOLS}


def call_tool(name: str, arguments: Dict[str, Any]) -> Any:
    if name not in _IMPL:
        raise KeyError(f"unknown tool {name}")
    return _IMPL[name](arguments)
