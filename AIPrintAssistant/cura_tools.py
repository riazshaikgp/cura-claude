"""The Cura tools Claude can call: read the printer, plate and settings, slice, find and open model files, and read
the real printers' live status from Moonraker (read-only).

Every tool runs its Cura work on Qt's main thread (Cura's scene and settings are not thread-safe); the MCP server
thread waits for the result. Coordinates are reported in the printer's frame, in mm, relative to the plate centre:
x to the right, y to the back, z up (Cura's scene uses y up and z towards the front).
"""
import base64
import hashlib
import json
import os
import re
import subprocess
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Callable, Dict, List, Optional

from PyQt6.QtCore import QUrl

from UM.Backend.Backend import BackendState
from UM.Scene.Iterator.DepthFirstIterator import DepthFirstIterator
from UM.Scene.Selection import Selection
from cura.CuraApplication import CuraApplication

from . import compat
from . import printers
from . import settings as plugin_settings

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
            objs.append({"name": n.getName(), "kind": _node_kind(n), "per_object_settings": _node_overrides(n),
                         "selected": Selection.isSelected(n),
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
            # Cura also reports Done at once when asked to slice while an automatic slice is still running
            # ("slice unnecessary"); a real finish clears _slicing in the same handler, so look once it's over.
            def settle():
                if not getattr(_app().getBackend(), "_slicing", False):
                    state["result"] = "done"
                    finished.set()
            _app().callLater(settle)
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


# ---- clearing the plate ------------------------------------------------------------------------------------------

def clear_plate(_args: Dict[str, Any]) -> Dict[str, Any]:
    def work():
        names = [n.getName() for n in _objects()]
        if names:
            _app().deleteAll()  # one undoable operation: Ctrl+Z in Cura brings everything back
        return {"removed": names, "count": len(names),
                "note": "Ctrl+Z in Cura restores them" if names else "the plate was already empty"}
    return on_main(work)


def remove_objects(args: Dict[str, Any]) -> Dict[str, Any]:
    wanted = [str(n) for n in (args.get("names") or [])]
    if not wanted:
        raise ValueError("give the object names to remove (from get_scene)")

    def work():
        from UM.Operations.GroupedOperation import GroupedOperation
        from UM.Operations.RemoveSceneNodeOperation import RemoveSceneNodeOperation
        nodes = [n for n in _objects() if n.getName() in wanted]
        missing = sorted(set(wanted) - {n.getName() for n in nodes})
        if nodes:
            op = GroupedOperation()
            for n in nodes:
                op.addOperation(RemoveSceneNodeOperation(n))
            op.push()  # one undo step
        return {"removed": [n.getName() for n in nodes], "not_found": missing,
                "left_on_plate": [n.getName() for n in _objects()]}
    return on_main(work)


# ---- moving, rotating, scaling, mirroring ------------------------------------------------------------------------
# All in the printer's frame (x right, y back, z up; mm, degrees). Cura's scene is y-up with z to the front, so
# printer y = -scene z. Each change is a normal Cura operation (Ctrl+Z undoes it, one step per change).

def _scene_axis(axis: str):
    from UM.Math.Vector import Vector
    return {"x": Vector(1, 0, 0), "y": Vector(0, 0, -1), "z": Vector(0, 1, 0)}[axis]


def _center(node):
    return node.getBoundingBox().center


def transform_object(args: Dict[str, Any]) -> Dict[str, Any]:
    name = str(args.get("name", ""))
    if not name:
        raise ValueError("give the object's name (from get_scene)")

    def work():
        import math
        from UM.Math.Quaternion import Quaternion
        from UM.Math.Vector import Vector
        from UM.Operations.GravityOperation import GravityOperation
        from UM.Operations.MirrorOperation import MirrorOperation
        from UM.Operations.RotateOperation import RotateOperation
        from UM.Operations.ScaleOperation import ScaleOperation
        from UM.Operations.TranslateOperation import TranslateOperation
        nodes = [n for n in _objects() if n.getName() == name]
        if not nodes:
            raise ValueError(f"no object named '{name}' on the plate; names: {[n.getName() for n in _objects()]}")
        if args.get("which") is not None:
            i = int(args["which"])
            if not 0 <= i < len(nodes):
                raise ValueError(f"there are {len(nodes)} objects named '{name}'; 'which' is 0-{len(nodes) - 1}")
            nodes = [nodes[i]]
        done = []
        for node in nodes:
            # 1. rotate about the object's centre, in the order x, y, z
            for axis in ("x", "y", "z"):
                deg = float((args.get("rotate_deg") or {}).get(axis, 0) or 0)
                if deg:
                    q = Quaternion.fromAngleAxis(math.radians(deg), _scene_axis(axis))
                    RotateOperation(node, q, rotate_around_point=_center(node)).push()
                    done.append(f"rotated {deg:g} degrees about {axis}")
            # 2. mirror
            m = args.get("mirror")
            if m:
                vec = {"x": Vector(-1, 1, 1), "y": Vector(1, 1, -1), "z": Vector(1, -1, 1)}[m]
                MirrorOperation(node, vec, mirror_around_center=True).push()
                done.append(f"mirrored along {m}")
            # 3. scale about the centre: percent (one number or per axis), or uniformly to a size along one axis
            sp, st = args.get("scale_percent"), args.get("scale_to_mm") or {}
            factors = None
            if sp is not None:
                if isinstance(sp, dict):
                    f = {a: float(sp.get(a, 100)) / 100 for a in "xyz"}
                else:
                    f = {a: float(sp) / 100 for a in "xyz"}
                factors = f
            elif st:
                (axis, target), = [(a, float(v)) for a, v in st.items() if a in "xyz"][:1] or [(None, None)]
                if axis is None:
                    raise ValueError("scale_to_mm needs one of x, y or z, e.g. {'z': 50}")
                size = _box(node)["size_mm"][axis]
                if size <= 0:
                    raise ValueError("the object has no size along that axis")
                k = target / size
                factors = {a: k for a in "xyz"}
            if factors:
                if min(factors.values()) <= 0:
                    raise ValueError("scale factors must be positive")
                ScaleOperation(node, Vector(factors["x"], factors["z"], factors["y"]),
                               scale_around_point=_center(node)).push()
                done.append("scaled " + ("uniformly by %.1f%%" % (factors["x"] * 100) if len(set(factors.values())) == 1
                                         else ", ".join(f"{a} {factors[a] * 100:.1f}%" for a in "xyz")))
            # 4. move: centre to a plate position, or by an offset (printer x/y in mm)
            c = _center(node)
            to, by = args.get("move_to") or {}, args.get("move_by") or {}
            if to:
                dx = float(to.get("x", c.x)) - c.x if "x" in to else 0.0
                dy = float(to.get("y", -c.z)) - (-c.z) if "y" in to else 0.0
                TranslateOperation(node, Vector(dx, 0, -dy)).push()
                done.append(f"moved centre to x={to.get('x', round(c.x, 1))}, y={to.get('y', round(-c.z, 1))}")
            elif by:
                dx, dy = float(by.get("x", 0)), float(by.get("y", 0))
                if dx or dy:
                    TranslateOperation(node, Vector(dx, 0, -dy)).push()
                    done.append(f"moved by x={dx:g}, y={dy:g}")
            # 5. back down onto the plate (rotating or scaling can lift it or push it below)
            if args.get("drop_to_plate", True):
                GravityOperation(node).push()
        _app().getController().getScene().sceneChanged.emit(nodes[0])
        return {"object": name, "changed": done or ["nothing (no change given)"],
                "now": [{"bounds_mm": _box(n), "outside_build_area": bool(getattr(n, "isOutsideBuildArea", lambda: False)())}
                        for n in nodes],
                "undo": "Ctrl+Z in Cura, one step per change"}
    return on_main(work)


# ---- looking at the plate -----------------------------------------------------------------------------------------
# Captures Cura's own window (the plate as the user sees it) from Cura's standard camera views, with the Claude panel
# hidden for the moment of capture, then puts the user's camera back exactly as it was.

# Set by the plugin: the panel item, so it can be hidden while capturing.
panel_item: Optional[Callable[[], Any]] = None

CAMERA_VIEWS = {"iso": ("3d", 0), "front": ("home", 0), "top": ("y", 90), "left": ("x", 90), "right": ("x", -90)}


def _views_folder() -> str:
    folder = plugin_settings.data_dir("views")
    os.makedirs(folder, exist_ok=True)
    for f in sorted(os.listdir(folder))[:-60]:  # keep the last 60 pictures
        try:
            os.remove(os.path.join(folder, f))
        except OSError:
            pass
    return folder


def view_plate(args: Dict[str, Any]) -> Dict[str, Any]:
    views = [str(v) for v in (args.get("views") or ["iso"])][:5]
    bad = [v for v in views if v != "current" and v not in CAMERA_VIEWS]
    if bad:
        raise ValueError(f"unknown view(s) {bad}; use current, {', '.join(CAMERA_VIEWS)}")
    width = max(480, min(int(args.get("width", 1280)), 1920))
    controller = on_main(lambda: _app().getController())

    def save_camera():
        cam = controller.getScene().getActiveCamera()
        tool = controller.getTool("CameraTool")
        return {"transform": cam.getLocalTransformation(), "zoom": cam.getZoomFactor(),
                "origin": tool.getOrigin() if tool else None}

    def restore_camera(saved):
        cam = controller.getScene().getActiveCamera()
        tool = controller.getTool("CameraTool")
        if tool is not None and saved["origin"] is not None:
            tool.setOrigin(saved["origin"])
        cam.setTransformation(saved["transform"])
        cam.setZoomFactor(saved["zoom"])

    def grab(path):
        from PyQt6.QtCore import QCoreApplication, Qt
        win = _app().getMainWindow()
        panel = panel_item() if panel_item else None
        if panel is not None:
            panel.setProperty("opacity", 0.0)
        QCoreApplication.processEvents()
        try:
            img = win.grabWindow()
        finally:
            if panel is not None:
                panel.setProperty("opacity", 1.0)
        if img.isNull():
            raise RuntimeError("Cura returned an empty picture of its window")
        if img.width() > width:
            img = img.scaledToWidth(width, Qt.TransformationMode.SmoothTransformation)
        img.save(path, "PNG")
        return path

    saved = on_main(save_camera)
    folder, stamp, paths = _views_folder(), time.strftime("%Y%m%d-%H%M%S"), []
    try:
        for v in views:
            if v != "current":
                on_main(lambda v=v: controller.setCameraRotation(*CAMERA_VIEWS[v]))
                time.sleep(0.4)  # let Cura draw a frame from the new angle
            paths.append(on_main(lambda v=v: grab(os.path.join(folder, f"plate_{stamp}_{v}.png"))))
    finally:
        on_main(lambda: restore_camera(saved))
    if paths and show_image and not args.get("quiet"):
        show_image(paths[0], "Build plate (" + ", ".join(views) + ")")
    return {"views": views, "note": "pictures of Cura's window: the 3D view with the plate, plus Cura's own panels "
                                    "around it; the Claude panel is hidden while capturing",
            "plate": get_scene({}), "_images": paths}


# ---- Preview: the layer slider --------------------------------------------------------------------------------------
# Cura's layer view (SimulationView) counts layers from 0; its slider shows them from 1, and so do these tools.

def _layer_heights() -> List[float]:
    """Main thread: the top Z (mm) of each sliced layer in slider order, from the scene's layer data."""
    gs = _stacks()[0]
    heights: Dict[int, float] = {}
    for node in DepthFirstIterator(_app().getController().getScene().getRoot()):
        data = node.callDecoration("getLayerData")
        if not data:
            continue
        for layer_id, layer in data.getLayers().items():
            if len(layer.polygons) and layer_id not in heights:
                heights[layer_id] = float(layer.height)
    values = [heights[k] for k in sorted(heights)]
    if values and max(values) > float(gs.getProperty("machine_height", "value") or 500) * 1.5:
        values = [v / 1000 for v in values]  # the engine reports microns
    return [round(v, 3) for v in values]


def show_layer(args: Dict[str, Any]) -> Dict[str, Any]:
    if args.get("layer") is None and args.get("height_mm") is None:
        raise ValueError("give layer (as numbered on Cura's slider, from 1) or height_mm")
    if not on_main(_objects):
        raise RuntimeError("there is nothing on the build plate")
    if on_main(lambda: getattr(_app().getBackend(), "_backend_state", None)) != BackendState.Done:
        slice_and_report({})

    def open_preview():
        controller = _app().getController()
        if controller.getActiveStage() is None or controller.getActiveStage().getPluginId() != "PreviewStage":
            controller.setActiveStage("PreviewStage")
        view = controller.getActiveView()
        if view is None or view.getPluginId() != "SimulationView":
            controller.setActiveView("SimulationView")
        return controller.getView("SimulationView")
    view = on_main(open_preview)
    deadline = time.time() + 90  # the layer data is built after Preview opens
    while True:
        heights = on_main(_layer_heights)
        if heights and on_main(lambda: view.getMaxLayers()) >= len(heights) - 1 and not on_main(view.isBusy):
            break
        if time.time() > deadline:
            raise TimeoutError("Cura didn't finish preparing the layer view in time")
        time.sleep(0.5)
    total = len(heights)

    if args.get("height_mm") is not None:
        z = float(args["height_mm"])
        if z <= 0 or z > heights[-1] + 1e-6:
            raise ValueError(f"height_mm is above the print: its top layer ends at {heights[-1]} mm")
        layer = next(i for i, h in enumerate(heights, start=1) if h >= z - 1e-6)
    else:
        layer = int(args["layer"])
    if not 1 <= layer <= total:
        raise ValueError(f"layer is 1-{total} for this slice")
    low = int(args.get("from_layer") or 1)
    if not 1 <= low <= layer:
        raise ValueError(f"from_layer is 1-{layer}")

    def move():
        view.setMinimumLayer(0)  # widen first: setLayer never goes below the range's bottom
        view.setLayer(layer - 1)
        view.setMinimumLayer(low - 1)
        return view.getCurrentLayer() + 1, view.getMinimumLayer() + 1
    shown, shown_low = on_main(move)
    result = {"layer": shown, "from_layer": shown_low, "total_layers": total,
              "layer_top_z_mm": heights[shown - 1],
              "layer_thickness_mm": round(heights[shown - 1] - (heights[shown - 2] if shown > 1 else 0), 3),
              "note": "Cura is in Preview with the slider set; layers are numbered as on the slider (from 1)"}
    if args.get("look"):
        time.sleep(0.6)  # let Cura draw the new range
        pictures = view_plate({"views": args.get("views") or ["current"], "quiet": args.get("quiet", False)})
        result["_images"] = pictures["_images"]
    return result


# ---- snapshots for "Undo this reply" --------------------------------------------------------------------------------
# Main thread only (called directly by the plugin, never through on_main). A snapshot keeps the scene nodes themselves:
# Cura keeps removed nodes alive, so a removed object can be put back exactly.

def _in_scene(node) -> bool:
    root = _app().getController().getScene().getRoot()
    while node is not None:
        if node is root:
            return True
        node = node.getParent()
    return False


def _profile_name(gs) -> str:
    qc = gs.qualityChanges
    return qc.getName() if qc.getId() != "empty_quality_changes" else gs.quality.getName()


def take_snapshot() -> Dict[str, Any]:
    gs, extruders = _stacks()
    nodes = []
    for n in _objects():
        stack = n.callDecoration("getStack")
        top = stack.getTop() if stack is not None else None
        nodes.append({"node": n, "parent": n.getParent(), "transform": n.getLocalTransformation(),
                      "settings": {k: top.getProperty(k, "value") for k in top.getAllKeys()} if top else {}})
    return {"machine": gs.getId(), "profile": _profile_name(gs),
            "user": {st.getId(): {k: st.userChanges.getProperty(k, "value") for k in st.userChanges.getAllKeys()}
                     for st in [gs] + list(extruders)},
            "gcode": {k: gs.definitionChanges.getProperty(k, "value") for k in GCODE_KEYS.values()},
            "post_processing": gs.getMetaDataEntry("post_processing_scripts", "") or "",
            "nodes": nodes, "time": time.strftime("%H:%M:%S")}


def restore_snapshot(snap: Dict[str, Any]) -> Dict[str, Any]:
    from UM.Operations.AddSceneNodeOperation import AddSceneNodeOperation
    from UM.Operations.RemoveSceneNodeOperation import RemoveSceneNodeOperation
    from cura.Machines.ContainerTree import ContainerTree
    app, done = _app(), []
    mm = app.getMachineManager()
    if _stacks()[0].getId() != snap["machine"]:
        if app.getContainerRegistry().findContainerStacks(id=snap["machine"]):
            mm.setActiveMachine(snap["machine"])
            done.append("switched back to the earlier printer")
    gs, extruders = _stacks()
    if _profile_name(gs) != snap["profile"]:
        tree = ContainerTree.getInstance()
        custom = [g for g in tree.getCurrentQualityChangesGroups() if g.name == snap["profile"]]
        built = [g for g in tree.getCurrentQualityGroups().values() if g.name == snap["profile"] and g.is_available]
        if custom:
            mm.setQualityChangesGroup(custom[0], no_dialog=True)
        elif built:
            mm.setQualityGroup(built[0], no_dialog=True)
        done.append(f"profile back to {snap['profile']}")
        gs, extruders = _stacks()
    changed = 0
    for st in [gs] + list(extruders):
        want = snap["user"].get(st.getId())
        if want is None:
            continue
        uc = st.userChanges
        for k in list(uc.getAllKeys()):
            if k not in want:
                uc.removeInstance(k)
                changed += 1
        for k, v in want.items():
            if k not in uc.getAllKeys() or uc.getProperty(k, "value") != v:
                st.setProperty(k, "value", v)
                changed += 1
    if changed:
        done.append(f"{changed} setting override(s) put back")
    for key, value in snap["gcode"].items():
        if gs.definitionChanges.getProperty(key, "value") != value and value is not None:
            gs.definitionChanges.setProperty(key, "value", value)
            done.append(f"{'start' if 'start' in key else 'end'} G-code put back")
    if "post_processing" in snap and (gs.getMetaDataEntry("post_processing_scripts", "") or "") != snap["post_processing"]:
        gs.setMetaDataEntry("post_processing_scripts", snap["post_processing"])  # the plugin reloads its list from this
        done.append("post-processing scripts put back")
    # objects added since the snapshot go (only the top-most of each added branch; children go with it)
    kept = {id(e["node"]) for e in snap["nodes"]}
    added = [n for n in _objects() if id(n) not in kept]
    tops = [n for n in added if not any(a is n.getParent() for a in added)]
    for n in tops:
        RemoveSceneNodeOperation(n).push()
    if added:
        done.append(f"removed {len(added)} object(s) added since")
    root = app.getController().getScene().getRoot()
    restored_nodes = 0
    for e in snap["nodes"]:  # parents come before their children in this list
        node = e["node"]
        if not _in_scene(node):
            parent = e["parent"] if e["parent"] is not None and _in_scene(e["parent"]) else root
            AddSceneNodeOperation(node, parent).push()
            restored_nodes += 1
    if restored_nodes:
        done.append(f"brought back {restored_nodes} removed object(s)")
    moved = 0
    for e in snap["nodes"]:
        node = e["node"]
        if node.getLocalTransformation() != e["transform"]:
            node.setTransformation(e["transform"])
            moved += 1
        stack = node.callDecoration("getStack")
        if stack is not None:
            top = stack.getTop()
            for k in list(top.getAllKeys()):
                if k not in e["settings"]:
                    top.removeInstance(k)
            for k, v in e["settings"].items():
                if k not in top.getAllKeys() or top.getProperty(k, "value") != v:
                    _set_node_setting(node, k, v)
    if moved:
        done.append(f"put {moved} object(s) back in place")
    app.getController().getScene().sceneChanged.emit(root)
    return {"restored_to": snap["time"], "done": done or ["nothing had changed"]}


# ---- model check and automatic orientation ------------------------------------------------------------------------

def _mesh_in_printer_frame(node):
    """Main thread: the node's mesh as world-space vertices in the printer frame, and its faces (or None)."""
    import numpy
    mesh = node.getMeshData()
    if mesh is None:
        raise ValueError(f"{node.getName()} has no mesh")
    world = mesh.getTransformed(node.getWorldTransformation())
    v = numpy.asarray(world.getVertices(), dtype=numpy.float64)
    faces = numpy.asarray(world.getIndices()) if world.hasIndices() else None
    return numpy.column_stack((v[:, 0], -v[:, 2], v[:, 1])), faces


def check_model(args: Dict[str, Any]) -> Dict[str, Any]:
    import numpy
    from . import mesh_check
    name = str(args.get("name", ""))
    orient = bool(args.get("orient", False))

    def read():
        node = _find_one(name, args.get("which"))
        if _node_kind(node) != "model":
            raise ValueError(f"{name} is a {_node_kind(node).replace('_', ' ')}, not a model")
        gs, extruders = _stacks()
        nozzle = float(extruders[0].getProperty("machine_nozzle_size", "value") or 0.4)
        angle = float(extruders[0].getProperty("support_angle", "value") or 50)
        support_on = bool(gs.getProperty("support_enable", "value"))
        verts, faces = _mesh_in_printer_frame(node)
        return verts, faces, nozzle, angle, support_on
    verts, faces, nozzle, angle, support_on = on_main(read)
    mesh = mesh_check.build_mesh(verts, faces)
    report = {"object": name, "nozzle_mm": nozzle, "support_angle_deg": angle, "support_enabled": support_on,
              "check": mesh_check.check(mesh, nozzle)}
    rotation, summary, table = mesh_check.best_orientation(mesh, angle)
    report["orientation"] = {**summary, "candidates": table}
    best, current = summary["best"], summary["current"]
    better = best["orientation"] != "as it is" and (
        current["support_volume_cm3"] - best["support_volume_cm3"] > 0.05 or
        (current["support_volume_cm3"] <= 0.05 and best["contact_area_mm2"] > current["contact_area_mm2"] * 1.5 + 5))
    report["orientation"]["verdict"] = ("a better orientation exists" if better
                                        else "the current orientation is already as good as the candidates")
    images = []
    quiet = bool(args.get("quiet"))
    if orient and better:
        images += view_plate({"views": ["iso"], "quiet": quiet})["_images"]

        def apply():
            from UM.Math.Matrix import Matrix
            from UM.Math.Quaternion import Quaternion
            from UM.Operations.GravityOperation import GravityOperation
            from UM.Operations.RotateOperation import RotateOperation
            node = _find_one(name, args.get("which"))
            m = numpy.array([[1, 0, 0], [0, 0, 1], [0, -1, 0]], dtype=float)
            r4 = numpy.eye(4)
            r4[:3, :3] = m @ rotation @ m.T
            RotateOperation(node, Quaternion.fromMatrix(Matrix(r4)), rotate_around_point=_center(node)).push()
            GravityOperation(node).push()
            return {"bounds_mm": _box(node),
                    "outside_build_area": bool(getattr(node, "isOutsideBuildArea", lambda: False)())}
        report["applied"] = {"turned to": best["orientation"], **on_main(apply),
                             "undo": "Ctrl+Z in Cura (two steps: rotate, drop)"}
        time.sleep(0.3)
        images += view_plate({"views": ["iso"], "quiet": quiet})["_images"]
        report["pictures"] = "before and after, iso view"
    elif orient:
        report["applied"] = "nothing: the current orientation is already the best of the candidates"
    report["_images"] = images
    return report


def arrange_plate(_args: Dict[str, Any]) -> Dict[str, Any]:
    on_main(lambda: _app().arrangeAll())
    time.sleep(2.0)  # Cura arranges in a background job
    return get_scene({})


# ---- calibration towers ------------------------------------------------------------------------------------------
# A tower of labelled bands, built with OpenSCAD and loaded onto the plate. Its band plan is saved next to the design
# (<name>.calibration.json). send_to_printer inserts the band's command where each band starts; for temperature and
# fan towers it drops Cura's own later temperature / fan commands so they don't override the bands.

CALIBRATION_KINDS = {
    "temperature": {"command": "M104 S{v:g}", "unit": "°C", "drop": ("M104", "M109")},
    "flow": {"command": "M221 S{v:g}", "unit": "%", "drop": ()},
    "speed": {"command": "M220 S{v:g}", "unit": "%", "drop": ()},
    "fan": {"command": "M106 S{fan}", "unit": "%", "drop": ("M106", "M107")},
    "pressure_advance": {"command": "SET_PRESSURE_ADVANCE ADVANCE={v:g}", "unit": "", "drop": ()},
}


def _tower_scad(values: List[float], band_h: float, unit: str) -> str:
    labels = [f"{v:g}" for v in values]
    lines = [f"// Calibration tower: {len(values)} bands of {band_h} mm, bottom band first: {', '.join(labels)} {unit}",
             "w = 30; d = 14; band_h = %s; // fixed: the band plan depends on it" % band_h, "$fn = 48;", "",
             "for (i = [0:%d]) {" % (len(values) - 1),
             "  translate([0, 0, i * band_h]) difference() {",
             "    cube([w, d, band_h]);",
             "    // label pressed 0.6 mm into the front face",
             "    translate([w / 2 - 3, 0.6, band_h / 2]) rotate([90, 0, 0]) linear_extrude(1)",
             "      text(str(labels[i]), size = min(5, band_h * 0.55), halign = \"center\", valign = \"center\");",
             "    // 45 degree overhang on the right, to judge sagging",
             "    translate([w, -1, band_h * 0.15]) rotate([0, -45, 0]) cube([band_h, d + 2, band_h]);",
             "    // groove between bands",
             "    if (i > 0) translate([-1, -1, -0.01]) difference() { cube([w + 2, d + 2, 0.4]);"
             " translate([1.6, 1.6, -1]) cube([w - 1.2, d - 1.2, 3]); }",
             "  }", "}"]
    return "labels = [" + ", ".join(f'"{l}"' for l in labels) + "];\n" + "\n".join(lines) + "\n"


def calibration_tower(args: Dict[str, Any]) -> Dict[str, Any]:
    kind = str(args.get("kind", ""))
    if kind not in CALIBRATION_KINDS:
        raise ValueError(f"kind is one of {list(CALIBRATION_KINDS)}")
    values = [float(v) for v in (args.get("values") or [])]
    if not 2 <= len(values) <= 12:
        raise ValueError("give 2 to 12 values, bottom band first, e.g. [220, 215, 210, 205, 200]")
    band_h = float(args.get("band_height_mm", 8))
    if not 3 <= band_h <= 30:
        raise ValueError("band_height_mm should be 3-30")
    if kind == "fan" and not all(0 <= v <= 100 for v in values):
        raise ValueError("fan values are percentages 0-100")
    name = f"calibration_{kind}_tower"
    spec = CALIBRATION_KINDS[kind]
    result = build_design({"name": name, "scad": _tower_scad(values, band_h, spec["unit"])})
    plan = {"design": name, "kind": kind, "values": values, "band_h": band_h, "height": band_h * len(values),
            "bands": [{"from_z": round(i * band_h, 3), "to_z": round((i + 1) * band_h, 3), "value": v}
                      for i, v in enumerate(values)]}
    with open(os.path.join(plugin_settings.designs_folder(), name + ".calibration.json"), "w", encoding="utf-8") as f:
        json.dump(plan, f, indent=1)
    result.update({"calibration_plan": plan["bands"],
                   "how_to_print": "Print it with send_to_printer: that's what adds the band changes. Saving the "
                                   "G-code from Cura itself prints every band the same. Don't scale it."})
    return result


def _calibration_on_plate() -> Optional[Dict[str, Any]]:
    """The band plan of a calibration tower on the plate, checked against its size (main thread)."""
    folder = plugin_settings.designs_folder()
    for n in _objects():
        name = n.getName()[:-4] if n.getName().endswith(".stl") else ""
        path = os.path.join(folder, name + ".calibration.json")
        if name and os.path.isfile(path):
            with open(path, encoding="utf-8") as f:
                plan = json.load(f)
            height = _box(n)["size_mm"]["z"]
            if abs(height - plan["height"]) > 0.6:
                raise RuntimeError(f"{n.getName()} is {height} mm tall but its bands add up to {plan['height']} mm; "
                                   "it was scaled or rotated. Rebuild it with calibration_tower.")
            return plan
    return None


def apply_calibration(gcode: str, plan: Dict[str, Any]) -> (str, List[str]):
    """Insert each band's command before the first move above the band's bottom, from layer 0 on."""
    spec = CALIBRATION_KINDS[plan["kind"]]
    out, applied, z, started, band = [], [], 0.0, False, 0
    for line in gcode.splitlines():
        stripped = line.strip()
        if stripped.startswith(";LAYER:0"):
            started = True
        if started:
            word = stripped.split(" ", 1)[0].upper()
            if word in spec["drop"]:
                out.append("; " + line + "  ; removed by AI Print Assistant (calibration tower)")
                continue
            if word in ("G0", "G1"):
                m = re.search(r"\bZ(-?\d+(?:\.\d+)?)", stripped)
                if m:
                    z = float(m.group(1))
                    while band < len(plan["bands"]) and z > plan["bands"][band]["from_z"] + 0.001:
                        v = plan["bands"][band]["value"]
                        cmd = spec["command"].format(v=v, fan=round(v * 255 / 100))
                        out.append(f"{cmd} ; calibration band {band + 1}: {v:g}{spec['unit']}")
                        applied.append(f"z {plan['bands'][band]['from_z']:g}: {cmd}")
                        band += 1
        out.append(line)
    return "\n".join(out) + "\n", applied


# ---- profiles and a summary of changes -----------------------------------------------------------------------------

def _profile_value(stack, key):
    """What the setting would be without the user's overrides: the first container below "user" that sets it."""
    for container in stack.getContainers()[1:]:
        if key in container.getAllKeys():
            raw = container.getProperty(key, "value")
            if callable(raw):
                try:
                    return raw(stack)
                except Exception:
                    return None
            return raw
    return None


def list_changes(_args: Dict[str, Any]) -> Dict[str, Any]:
    def work():
        gs, extruders = _stacks()

        def overrides(stack, where):
            out = []
            for key in sorted(stack.userChanges.getAllKeys()):
                d = gs.definition.findDefinitions(key=key)
                out.append({"key": key, "label": d[0].label if d else key, "where": where,
                            "value": stack.getProperty(key, "value"), "profile_value": _profile_value(stack, key),
                            "unit": (d[0].unit or None) if d else None})
            return out
        changes = overrides(gs, "whole print")
        for i, e in enumerate(extruders):
            changes += overrides(e, f"extruder {i}")
        objects = [{"object": n.getName(), "kind": _node_kind(n), "settings": _node_overrides(n)}
                   for n in _objects() if _node_kind(n) != "model" or _node_overrides(n)]
        qc = gs.qualityChanges
        return {"printer": gs.getName(),
                "profile": qc.getName() if qc.getId() != "empty_quality_changes" else gs.quality.getName(),
                "custom_profile": qc.getId() != "empty_quality_changes",
                "unsaved_overrides": changes, "objects_with_own_settings_or_regions": objects,
                "note": "unsaved_overrides are on top of the profile; save_profile keeps them as a named profile"}
    return on_main(work)


def list_profiles(_args: Dict[str, Any]) -> Dict[str, Any]:
    def work():
        from cura.Machines.ContainerTree import ContainerTree
        tree = ContainerTree.getInstance()
        gs, _ = _stacks()
        qualities = [{"name": g.name, "quality_type": qt, "available": bool(g.is_available)}
                     for qt, g in tree.getCurrentQualityGroups().items()]
        custom = [{"name": g.name, "based_on": g.quality_type} for g in tree.getCurrentQualityChangesGroups()]
        qc = gs.qualityChanges
        return {"printer": gs.getName(), "active": qc.getName() if qc.getId() != "empty_quality_changes" else gs.quality.getName(),
                "built_in": qualities, "custom": custom}
    return on_main(work)


def save_profile(args: Dict[str, Any]) -> Dict[str, Any]:
    name = re.sub(r"[^A-Za-z0-9 _\-.()]+", "", str(args.get("name", ""))).strip()[:60]
    if not name:
        raise ValueError("give the profile a name")

    def work():
        gs, _ = _stacks()
        _app().getQualityManagementModel().createQualityChanges(name, activate_after_success=True)
        return gs.qualityChanges.getName()
    active = on_main(work)
    return {"saved_and_active": active, "printer": on_main(lambda: _stacks()[0].getName()),
            "note": "the overrides are now part of this custom profile (no longer unsaved); it's in Cura's profile list"}


def use_profile(args: Dict[str, Any]) -> Dict[str, Any]:
    want = str(args.get("name", "")).strip().lower()
    if not want:
        raise ValueError("give a profile name from list_profiles")

    def work():
        from cura.Machines.ContainerTree import ContainerTree
        tree, mm = ContainerTree.getInstance(), _app().getMachineManager()
        custom = [g for g in tree.getCurrentQualityChangesGroups() if g.name.lower() == want]
        if custom:
            mm.setQualityChangesGroup(custom[0], no_dialog=True)
            return custom[0].name
        built = [g for g in tree.getCurrentQualityGroups().values() if g.name.lower() == want and g.is_available]
        if built:
            mm.setQualityGroup(built[0], no_dialog=True)
            return built[0].name
        raise ValueError(f"no profile named '{args.get('name')}' for this printer (see list_profiles)")
    active = on_main(work)
    return {"active_profile": active, "note": "unsaved overrides, if any, are still on top of it",
            "changes": list_changes({})}


# ---- per-object settings and mesh regions --------------------------------------------------------------------------
# Per-object settings live in each object's own settings stack (Cura's Per Model Settings tool). Regions are boxes
# that Cura treats as support blockers, support enforcers or modifiers ("modify settings for overlaps"), attached
# to an object so they move with it.

MESH_TYPES = {"support_blocker": "anti_overhang_mesh", "support_enforcer": "support_mesh",
              "modifier": "infill_mesh", "cutting": "cutting_mesh"}


def _node_kind(node) -> str:
    stack = node.callDecoration("getStack")
    if stack is not None:
        for label, key in MESH_TYPES.items():
            if stack.getProperty(key, "value"):
                return label
    return "model"


def _node_overrides(node) -> Dict[str, Any]:
    stack = node.callDecoration("getStack")
    if stack is None:
        return {}
    top = stack.getTop()
    return {k: top.getProperty(k, "value") for k in sorted(top.getAllKeys()) if k not in MESH_TYPES.values()}


def _find_one(name: str, which=None):
    nodes = [n for n in _objects() if n.getName() == name]
    if not nodes:
        raise ValueError(f"no object named '{name}'; names: {[n.getName() for n in _objects()]}")
    if which is not None:
        return nodes[int(which)]
    if len(nodes) > 1:
        raise ValueError(f"{len(nodes)} objects are named '{name}'; give 'which' (0-{len(nodes) - 1})")
    return nodes[0]


def _set_node_setting(node, key: str, value) -> None:
    from UM.Settings.SettingInstance import SettingInstance
    stack = node.callDecoration("getStack")
    top = stack.getTop()
    definition = stack.getSettingDefinition(key)
    if definition is None:
        raise ValueError(f"'{key}' is not a Cura setting")
    if key in top.getAllKeys():
        top.setProperty(key, "value", value)
    else:
        inst = SettingInstance(definition, top)
        inst.setProperty("value", value)
        inst.resetState()
        top.addInstance(inst)


def set_object_settings(args: Dict[str, Any]) -> Dict[str, Any]:
    changes = args.get("changes") or {}
    if not changes:
        raise ValueError("give changes as {setting_key: value}")

    def work():
        gs, _ = _stacks()
        node = _find_one(str(args.get("name", "")), args.get("which"))
        results = []
        for key, raw in changes.items():
            try:
                d = _definition(gs, key)
                if not gs.getProperty(key, "settable_per_mesh"):
                    raise ValueError("this setting can only be set for the whole print, not per object")
                value = _coerce(d, raw)
                problem = _check(value, _limits(node.callDecoration("getStack"), key))
                if problem and problem.startswith("error"):
                    raise ValueError(problem)
                _set_node_setting(node, key, value)
                results.append({"key": key, "label": d.label, "value": value, "applied": True,
                                **({"warning": problem} if problem else {})})
            except Exception as e:
                results.append({"key": key, "applied": False, "reason": str(e)})
        _app().getController().getScene().sceneChanged.emit(node)
        return {"object": node.getName(), "results": results, "object_overrides_now": _node_overrides(node)}
    return on_main(work)


def clear_object_settings(args: Dict[str, Any]) -> Dict[str, Any]:
    keys = args.get("keys") or ["*"]

    def work():
        node = _find_one(str(args.get("name", "")), args.get("which"))
        top = node.callDecoration("getStack").getTop()
        removed = [k for k in list(top.getAllKeys())
                   if k not in MESH_TYPES.values() and (keys == ["*"] or k in keys)]
        for k in removed:
            top.removeInstance(k)
        _app().getController().getScene().sceneChanged.emit(node)
        return {"object": node.getName(), "removed": removed, "object_overrides_now": _node_overrides(node)}
    return on_main(work)


def _box_mesh(sx: float, sy: float, sz: float):
    """A box with per-vertex normals (like Cura's support blocker), sizes in scene axes."""
    import numpy
    from UM.Mesh.MeshBuilder import MeshBuilder
    x, y, z = sx / 2, sy / 2, sz / 2
    verts = [[-x, -y, z], [-x, y, z], [x, y, z], [x, -y, z], [-x, y, -z], [-x, -y, -z], [x, -y, -z], [x, y, -z],
             [x, -y, -z], [-x, -y, -z], [-x, -y, z], [x, -y, z], [-x, y, -z], [x, y, -z], [x, y, z], [-x, y, z],
             [-x, -y, z], [-x, -y, -z], [-x, y, -z], [-x, y, z], [x, -y, -z], [x, -y, z], [x, y, z], [x, y, -z]]
    mesh = MeshBuilder()
    mesh.setVertices(numpy.asarray(verts, dtype=numpy.float32))
    mesh.setIndices(numpy.asarray([[i, i + 2, i + 1] for i in range(0, 24, 4)] +
                                  [[i, i + 3, i + 2] for i in range(0, 24, 4)], dtype=numpy.int32))
    mesh.calculateNormals()
    return mesh.build()


def add_region(args: Dict[str, Any]) -> Dict[str, Any]:
    kind = str(args.get("kind", ""))
    if kind not in MESH_TYPES:
        raise ValueError(f"kind is one of {list(MESH_TYPES)}")
    size = args.get("size_mm") or {}
    center = args.get("center_mm") or {}
    try:
        sx, sy, sz = (float(size[a]) for a in "xyz")
        cx, cy, cz = (float(center[a]) for a in "xyz")
    except (KeyError, TypeError, ValueError):
        raise ValueError("give size_mm and center_mm as {x, y, z} in mm (printer frame, z = height above the plate)")
    if min(sx, sy, sz) <= 0:
        raise ValueError("sizes must be positive")

    def work():
        from UM.Math.Vector import Vector
        from UM.Operations.AddSceneNodeOperation import AddSceneNodeOperation
        from UM.Operations.GroupedOperation import GroupedOperation
        from UM.Operations.TranslateOperation import TranslateOperation
        from cura.Operations.SetParentOperation import SetParentOperation
        from cura.Scene.BuildPlateDecorator import BuildPlateDecorator
        from cura.Scene.CuraSceneNode import CuraSceneNode
        from cura.Scene.SliceableObjectDecorator import SliceableObjectDecorator
        parent = _find_one(str(args.get("attach_to", "")), args.get("which"))
        if _node_kind(parent) != "model":
            raise ValueError("attach regions to a model, not to another region")
        node = CuraSceneNode()
        node.setName(str(args.get("label") or kind.replace("_", " ").title()))
        node.setSelectable(True)
        node.setCalculateBoundingBox(True)
        node.setMeshData(_box_mesh(sx, sz, sy))  # scene axes: x, y up, z front
        node.calculateBoundingBoxMesh()
        node.addDecorator(BuildPlateDecorator(_app().getMultiBuildPlateModel().activeBuildPlate))
        node.addDecorator(SliceableObjectDecorator())
        _set_node_setting(node, MESH_TYPES[kind], True)
        if kind == "support_enforcer":
            _set_node_setting(node, "support_mesh_drop_down", True)
        for key, raw in (args.get("settings") or {}).items():
            if kind != "modifier":
                raise ValueError("only a modifier region takes settings")
            _set_node_setting(node, key, _coerce(_definition(_stacks()[0], key), raw))
        op = GroupedOperation()
        op.addOperation(AddSceneNodeOperation(node, _app().getController().getScene().getRoot()))
        op.addOperation(SetParentOperation(node, parent))
        op.addOperation(TranslateOperation(node, Vector(cx, cz, -cy), set_position=True))
        op.push()
        _app().getController().getScene().sceneChanged.emit(node)
        return {"added": node.getName(), "kind": kind, "attached_to": parent.getName(), "bounds_mm": _box(node),
                "object_overrides": _node_overrides(node), "undo": "Ctrl+Z in Cura, or remove_objects"}
    return on_main(work)


# ---- printers' start / end G-code ---------------------------------------------------------------------------------
# These are machine settings (Preferences > Printers > Machine Settings), stored in the printer's definition-changes
# container. Every change needs the user's approval on a before/after card, and the old text is kept in a backup.

GCODE_KEYS = {"start": "machine_start_gcode", "end": "machine_end_gcode"}


def get_machine_gcode(_args: Dict[str, Any]) -> Dict[str, Any]:
    def work():
        gs, _ = _stacks()
        return {"printer": gs.getName(), "start_gcode": gs.getProperty("machine_start_gcode", "value"),
                "end_gcode": gs.getProperty("machine_end_gcode", "value"),
                "flavor": gs.getProperty("machine_gcode_flavor", "value"),
                "note": "Cura replaces {setting_key} placeholders, e.g. {material_bed_temperature_layer_0}"}
    return on_main(work)


def change_machine_gcode(args: Dict[str, Any]) -> Dict[str, Any]:
    import difflib
    which = str(args.get("which", ""))
    if which not in GCODE_KEYS:
        raise ValueError("which is 'start' or 'end'")
    new = str(args.get("new_gcode", ""))
    if not new.strip():
        raise ValueError("give the complete new G-code")
    key = GCODE_KEYS[which]
    printer, old = on_main(lambda: (_stacks()[0].getName(), _stacks()[0].getProperty(key, "value") or ""))
    if old.strip() == new.strip():
        return {"status": "no change: that's already the " + which + " G-code"}
    diff = "\n".join(difflib.unified_diff(old.splitlines(), new.splitlines(), "before", "after", lineterm=""))
    answer = request_approval(card(
        f"Change the {which} G-code of {_html(printer)}?",
        [_html(str(args.get("reason", ""))), "Lines starting with - are removed, + are added. "
         "The old version is kept as a backup."],
        detail=diff, detail_label="Changes", detail_open=True,
        accept="Apply", decline="Keep the old one", approved="Applied.", declined="Not changed.")) \
        if request_approval else None
    if not answer:
        return {"status": "the user didn't approve; not changed"}
    folder = plugin_settings.data_dir("gcode-backups")
    os.makedirs(folder, exist_ok=True)
    backup = os.path.join(folder, f"{re.sub(r'[^A-Za-z0-9]+', '_', printer)}_{which}_{time.strftime('%Y%m%d-%H%M%S')}.gcode")
    with open(backup, "w", encoding="utf-8") as f:
        f.write(old)

    def apply():
        gs, _ = _stacks()
        gs.definitionChanges.setProperty(key, "value", new)
        return gs.getProperty(key, "value") == new
    if not on_main(apply):
        raise RuntimeError("Cura didn't take the new G-code")
    return {"status": "applied", "printer": printer, "backup_of_old": backup}


# ---- changing settings -------------------------------------------------------------------------------------------
# Changes go into the user-changes layer of the active printer's stacks, exactly as if typed into Cura's print
# settings panel (they show there with the reset arrow, and Cura's own "discard changes" clears them).
# Machine settings (machine_*: build volume, start/end G-code, ...) are not touched here.

_undo: List[List[Dict[str, Any]]] = []  # one entry per set/reset call: what each touched key held before


def _definition(gs, key):
    defs = gs.definition.findDefinitions(key=key)
    if not defs or defs[0].type == "category":
        raise ValueError(f"'{key}' is not a Cura setting (use search_settings to find the key)")
    if key.startswith("machine_"):
        raise ValueError(f"'{key}' is a machine setting; those can't be changed from here")
    return defs[0]


def _targets(gs, extruders, key, extruder):
    """The stacks a setting lives in: the global stack, or the chosen extruder stack(s) for per-extruder settings."""
    if not gs.getProperty(key, "settable_per_extruder"):
        return [("global", gs)]
    if extruder == "all":
        return [(f"extruder {i}", e) for i, e in enumerate(extruders)]
    i = int(extruder or 0)
    if i >= len(extruders):
        raise ValueError(f"no extruder {i}")
    return [(f"extruder {i}", extruders[i])]


def _coerce(d, value):
    t = d.type
    if isinstance(value, str) and value.startswith("="):
        raise ValueError("formulas are not allowed; give a plain value")
    if t == "bool":
        if isinstance(value, str):
            v = value.strip().lower()
            if v not in ("true", "false", "on", "off", "yes", "no", "1", "0"):
                raise ValueError(f"{d.key} needs true or false")
            return v in ("true", "on", "yes", "1")
        return bool(value)
    if t == "int":
        f = float(value)
        if f != int(f):
            raise ValueError(f"{d.key} needs a whole number")
        return int(f)
    if t == "float":
        return float(value)
    if t == "enum":
        options = d.options or {}
        if value in options:
            return value
        for k, label in options.items():  # accept the visible label too
            if str(value).strip().lower() in (k.lower(), str(label).lower()):
                return k
        raise ValueError(f"{d.key} must be one of {list(options)}")
    if t == "extruder":
        return str(int(value))
    if t in ("str", "string"):
        return str(value)
    raise ValueError(f"{d.key} is a '{t}' setting, which can't be set from here")


def _limits(stack, key) -> Dict[str, Any]:
    return {p: stack.getProperty(key, p) for p in
            ("minimum_value", "maximum_value", "minimum_value_warning", "maximum_value_warning")}


def _check(value, lim) -> Optional[str]:
    """None if fine, 'warning: …' if outside Cura's warning range, 'error: …' if outside its hard limits."""
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return None
    lo, hi = lim.get("minimum_value"), lim.get("maximum_value")
    if isinstance(lo, (int, float)) and value < lo:
        return f"error: below Cura's minimum {lo}"
    if isinstance(hi, (int, float)) and value > hi:
        return f"error: above Cura's maximum {hi}"
    wlo, whi = lim.get("minimum_value_warning"), lim.get("maximum_value_warning")
    if isinstance(wlo, (int, float)) and value < wlo:
        return f"warning: below the recommended minimum {wlo}"
    if isinstance(whi, (int, float)) and value > whi:
        return f"warning: above the recommended maximum {whi}"
    return None


def _snapshot(name, stack, key) -> Dict[str, Any]:
    uc = stack.userChanges
    had = key in uc.getAllKeys()
    return {"stack": stack, "where": name, "key": key, "had_override": had,
            "old_override": uc.getProperty(key, "value") if had else None}


def set_settings(args: Dict[str, Any]) -> Dict[str, Any]:
    changes = args.get("changes") or {}
    if not isinstance(changes, dict) or not changes:
        raise ValueError("give changes as {setting_key: value}, e.g. {'infill_sparse_density': 20}")
    extruder = args.get("extruder", 0)

    def work():
        gs, extruders = _stacks()
        results, undo = [], []
        for key, raw in changes.items():
            try:
                d = _definition(gs, key)
                value = _coerce(d, raw)
                for where, stack in _targets(gs, extruders, key, extruder):
                    old = stack.getProperty(key, "value")
                    problem = _check(value, _limits(stack, key))
                    if problem and problem.startswith("error"):
                        results.append({"key": key, "where": where, "applied": False, "reason": problem, "value_now": old})
                        continue
                    snap = _snapshot(where, stack, key)
                    stack.setProperty(key, "value", value)
                    undo.append(snap)
                    entry = {"key": key, "label": d.label, "where": where, "old": old,
                             "new": stack.getProperty(key, "value"), "unit": d.unit or None, "applied": True}
                    if problem:
                        entry["warning"] = problem
                    if not stack.getProperty(key, "enabled"):
                        entry["note"] = "this setting is not active with the current settings, so it has no effect yet"
                    results.append(entry)
            except Exception as e:
                results.append({"key": key, "applied": False, "reason": str(e)})
        if undo:
            _undo.append(undo)
        return {"results": results, "undo_available": bool(_undo)}
    return on_main(work)


def reset_settings(args: Dict[str, Any]) -> Dict[str, Any]:
    keys = args.get("keys") or []
    extruder = args.get("extruder", "all")

    def work():
        gs, extruders = _stacks()
        stacks = [("global", gs)] + [(f"extruder {i}", e) for i, e in enumerate(extruders)]
        if keys == ["*"]:
            pass  # every override
        elif not keys:
            raise ValueError("give the keys to reset, or ['*'] for every change the user or Claude made")
        results, undo = [], []
        for where, stack in stacks:
            if extruder not in ("all", None) and where != "global" and where != f"extruder {int(extruder)}":
                continue
            uc = stack.userChanges
            for key in sorted(uc.getAllKeys()):
                if keys != ["*"] and key not in keys:
                    continue
                old = stack.getProperty(key, "value")
                undo.append(_snapshot(where, stack, key))
                uc.removeInstance(key)
                results.append({"key": key, "where": where, "old": old, "new": stack.getProperty(key, "value")})
        if undo:
            _undo.append(undo)
        return {"reset": results, "undo_available": bool(_undo)}
    return on_main(work)


def undo_settings_change(_args: Dict[str, Any]) -> Dict[str, Any]:
    def work():
        if not _undo:
            return {"undone": [], "note": "nothing to undo (only changes made through Claude in this Cura session)"}
        restored = []
        for snap in reversed(_undo.pop()):
            stack, key = snap["stack"], snap["key"]
            if snap["had_override"]:
                stack.setProperty(key, "value", snap["old_override"])
            elif key in stack.userChanges.getAllKeys():
                stack.userChanges.removeInstance(key)
            restored.append({"key": key, "where": snap["where"], "value_now": stack.getProperty(key, "value")})
        return {"undone": restored, "more_undo_available": bool(_undo)}
    return on_main(work)


def _model_extensions() -> List[str]:
    """File extensions Cura can open as models (from its mesh readers), without G-code."""
    def work():
        types = _app().getMeshFileHandler().getSupportedFileTypesRead()
        skip = {".gcode", ".gz", ".gcode.gz", ".ufp", ".bfb", ".g",  # print files, not models
                ".bmp", ".gif", ".jpg", ".jpeg", ".png"}  # images open Cura's height-map dialog
        return sorted({"." + ext.lower().lstrip(".") for ext in types.keys()} - skip)
    return on_main(work)


def compare_slices(args: Dict[str, Any]) -> Dict[str, Any]:
    """Slice the plate with several sets of setting changes and compare; the settings end as they started."""
    variants = args.get("variants") or []
    if not variants or not all(isinstance(v, dict) and v.get("label") for v in variants):
        raise ValueError("give variants as [{label, changes: {key: value}}, …]")
    variants = variants[:6]
    rows = []
    if args.get("include_current", True):
        rows.append({"label": "current settings", **slice_and_report({})})
    for v in variants:
        before = len(_undo)
        try:
            applied = set_settings({"changes": v.get("changes") or {}, "extruder": v.get("extruder", 0)})
            failed = [r for r in applied["results"] if not r.get("applied")]
            row = {"label": v["label"], "changes": v.get("changes")}
            if failed:
                row["not_applied"] = failed
            row.update(slice_and_report({}))
            rows.append(row)
        except Exception as e:
            rows.append({"label": v["label"], "error": str(e)})
        finally:
            while len(_undo) > before:  # put the settings back exactly
                undo_settings_change({})
    keep = ("label", "changes", "print_time", "print_time_s", "material_weight_g", "material_length_m",
            "material_cost", "not_applied", "error")
    return {"comparison": [{k: r[k] for k in keep if k in r} for r in rows],
            "settings": "restored to what they were before the comparison"}


def find_models(args: Dict[str, Any]) -> Dict[str, Any]:
    given = str(args.get("folder") or "").strip().strip('"')
    folders = [os.path.expandvars(os.path.expanduser(given))] if given else plugin_settings.model_folders()
    for f in folders:
        if given and not os.path.isdir(f):
            raise ValueError(f"not a folder: {f}")
    words = [w for w in re.split(r"[\s_\-.]+", str(args.get("name", "")).lower()) if w]
    limit = int(args.get("limit", 30))
    exts = tuple(_model_extensions())
    hits, scanned, missing = [], 0, []
    for folder in folders:
        if not os.path.isdir(folder):
            missing.append(folder)
            continue
        for root, dirs, files in os.walk(folder):
            dirs[:] = [d for d in dirs if not d.startswith(".")]
            for f in files:
                scanned += 1
                if scanned > 40000:
                    break
                if not f.lower().endswith(exts):
                    continue
                flat = re.sub(r"[\s_\-.]+", " ", f.lower())
                if all(w in flat for w in words):
                    p = os.path.join(root, f)
                    st = os.stat(p)
                    hits.append({"path": p, "size_mb": round(st.st_size / 1e6, 2),
                                 "modified": time.strftime("%Y-%m-%d %H:%M", time.localtime(st.st_mtime))})
    hits.sort(key=lambda h: h["modified"], reverse=True)
    out = {"searched": folders, "name": args.get("name", ""), "match_count": len(hits), "matches": hits[:limit]}
    if missing:
        out["missing_folders"] = missing
    return out


def open_model(args: Dict[str, Any]) -> Dict[str, Any]:
    path = os.path.abspath(os.path.expandvars(os.path.expanduser(str(args.get("path", "")).strip().strip('"'))))
    if not os.path.isfile(path):
        raise ValueError(f"no such file: {path} (use find_models to look it up)")
    if not path.lower().endswith(tuple(_model_extensions())):
        raise ValueError(f"Cura can't open {os.path.splitext(path)[1] or 'this file'} as a model")
    loaded = threading.Event()
    target = os.path.normcase(path)

    def on_loaded(file_name):
        if os.path.normcase(os.path.abspath(file_name)) == target:
            loaded.set()

    def start():
        app = _app()
        app.fileLoaded.connect(on_loaded)
        # Project files (.3mf) load as models only: they must not replace the user's printer or profile.
        app.readLocalFile(QUrl.fromLocalFile(path), project_mode="open_as_model", add_to_recent_files=True)

    on_main(start)
    try:
        if not loaded.wait(float(args.get("timeout_s", 120))):
            raise TimeoutError("Cura did not finish loading the file (it may still be loading, or it failed; see Cura)")
    finally:
        on_main(lambda: _app().fileLoaded.disconnect(on_loaded))
    time.sleep(1.0)  # the nodes are placed on the plate just after fileLoaded
    scene = get_scene({})
    return {"opened": path, "plate": scene}


# ---- designing with OpenSCAD -------------------------------------------------------------------------------------
# Claude writes an OpenSCAD script; the plugin saves it as <designs folder>\<name>.scad, runs only OpenSCAD on it
# (no shell, time limit) to make <name>.stl, and loads that onto the plate, replacing the previous build of the
# same design in place.

# Set by the plugin: show_image(path, caption) puts a picture into the chat panel (any thread).
show_image: Optional[Callable[[str, str], None]] = None

PREVIEW_VIEWS = [("iso", "55,0,25", "perspective"), ("front", "90,0,0", "ortho"), ("top", "0,0,0", "ortho")]


def _render_previews(exe: str, stl: str, name: str) -> List[str]:
    """PNG previews of the built STL from three sides (rendering the mesh, not the CSG again: ~0.3 s each)."""
    folder = os.path.join(os.path.dirname(stl), "previews")
    os.makedirs(folder, exist_ok=True)
    wrapper = os.path.join(folder, name + "_view.scad")
    with open(wrapper, "w", encoding="utf-8") as f:
        f.write('color("SteelBlue") import("%s");\n' % stl.replace("\\", "/"))
    paths = []
    for view, rot, projection in PREVIEW_VIEWS:
        png = os.path.join(folder, f"{name}_{view}.png")
        try:
            subprocess.run([exe, "-o", png, "--imgsize=640,480", f"--camera=0,0,0,{rot},0", "--viewall", "--autocenter",
                            f"--projection={projection}", "--colorscheme=Tomorrow", wrapper],
                           cwd=folder, stdin=subprocess.DEVNULL, capture_output=True, timeout=60,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except subprocess.TimeoutExpired:
            continue
        if os.path.isfile(png) and os.path.getsize(png) > 0:
            paths.append(png)
    return paths


# Set by the plugin: show_design(name, params, image_path, caption) adds a design card with sliders to the chat.
show_design: Optional[Callable[[str, List[Dict[str, Any]], str, str], None]] = None

# OpenSCAD Customizer syntax, top level only:  width = 40; // [10:100] Width   or  [10:0.5:100]
_PARAM_RE = re.compile(r"^([A-Za-z_]\w*)\s*=\s*(-?\d+(?:\.\d+)?)\s*;\s*//\s*\[\s*(-?\d+(?:\.\d+)?)\s*:"
                       r"\s*(-?\d+(?:\.\d+)?)\s*(?::\s*(-?\d+(?:\.\d+)?))?\s*\]\s*(.*)$")


# Plain top-level numbers ("width = 40;  // comment") also get sliders, with a range guessed from the value.
_PLAIN_RE = re.compile(r"^([A-Za-z_]\w*)\s*=\s*(-?\d+(?:\.\d+)?)\s*;\s*(?://\s*(.*))?$")


def _guess_range(value: float):
    decimals = not float(value).is_integer()
    step = 0.1 if decimals or abs(value) < 5 else 1.0
    if value > 0:
        lo, hi = max(step, value * 0.25), max(value * 3, value + 10)
    elif value < 0:
        lo, hi = min(value * 3, value - 10), 0.0
    else:
        lo, hi = -10.0, 10.0
    snap = lambda x: round(round(x / step) * step, 4)
    return snap(lo), snap(hi), step


def design_params(source: str) -> List[Dict[str, Any]]:
    params, previous = [], ""
    for line in source.splitlines():
        m = _PARAM_RE.match(line)
        plain = None if m else _PLAIN_RE.match(line)
        if plain:
            name, value, comment = plain.group(1), float(plain.group(2)), (plain.group(3) or "").strip()
            lo, hi, step = _guess_range(value)
            label = comment or previous or name.replace("_", " ")
            params.append({"name": name, "value": value, "min": min(lo, value), "max": max(hi, value),
                           "step": step, "label": label[:60]})
        elif m:
            name, value, a, b, c, label = m.groups()
            lo, step, hi = (float(a), float(b), float(c)) if c is not None else (float(a), None, float(b))
            if step is None:
                step = 1.0 if all(float(x).is_integer() for x in (value, a, b)) else 0.1
            label = label.strip() or (previous if previous else name.replace("_", " "))
            params.append({"name": name, "value": float(value), "min": lo, "max": hi, "step": step, "label": label})
        stripped = line.strip()
        previous = stripped[2:].strip() if stripped.startswith("//") else ""
    return params


def set_design_params(source: str, values: Dict[str, float]) -> str:
    out = []
    for line in source.splitlines(keepends=True):
        m = _PARAM_RE.match(line.rstrip("\r\n")) or _PLAIN_RE.match(line.rstrip("\r\n"))
        if m and m.group(1) in values:
            v = values[m.group(1)]
            text = str(int(v)) if float(v).is_integer() else f"{v:.4g}"
            line = line[:m.start(2)] + text + line[m.end(2):]
        out.append(line)
    return "".join(out)


def rebuild_design(name: str, values: Dict[str, float]) -> Dict[str, Any]:
    """For the panel's sliders: change the design's parameters, rebuild it and put it back on the plate."""
    src = read_design({"name": name})["scad"]
    result = build_design({"name": name, "scad": set_design_params(src, values), "quiet": True})
    result.pop("_images", None)
    return result


def _design_name(raw: str) -> str:
    name = re.sub(r"[^A-Za-z0-9 _\-]+", "", str(raw or "")).strip().replace(" ", "_")[:60]
    if not name:
        raise ValueError("give the design a short name, e.g. 'pipe_bracket_25mm'")
    return name


def _nodes_named(file_name: str):
    return [n for n in _objects() if n.getName() == file_name]


def build_design(args: Dict[str, Any]) -> Dict[str, Any]:
    exe = plugin_settings.openscad_path()
    if not exe:
        raise RuntimeError("OpenSCAD isn't set up: set its location in the Claude panel's settings (⚙)")
    name = _design_name(args.get("name"))
    source = str(args.get("scad") or "")
    if not source.strip():
        raise ValueError("give the OpenSCAD source in 'scad'")
    folder = plugin_settings.designs_folder()
    os.makedirs(folder, exist_ok=True)
    scad, stl = os.path.join(folder, name + ".scad"), os.path.join(folder, name + ".stl")
    tmp = stl + ".building.stl"
    with open(scad, "w", encoding="utf-8", newline="\n") as f:
        f.write(source)
    timeout = min(float(args.get("timeout_s", 240)), 900)
    started = time.time()
    try:
        proc = subprocess.run([exe, "-o", tmp, scad], cwd=folder, stdin=subprocess.DEVNULL, capture_output=True,
                              timeout=timeout, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except subprocess.TimeoutExpired:
        raise RuntimeError(f"OpenSCAD took longer than {timeout:.0f} s; simplify the model (fewer $fn, fewer "
                           f"minkowski/hull operations) or raise timeout_s")
    log = (proc.stdout + proc.stderr).decode("utf-8", errors="replace")
    messages = [l.strip() for l in log.splitlines() if l.strip().startswith(("ERROR", "WARNING", "ECHO", "TRACE"))]
    if proc.returncode != 0 or not os.path.isfile(tmp) or os.path.getsize(tmp) == 0:
        if os.path.exists(tmp):
            os.remove(tmp)
        raise RuntimeError("OpenSCAD failed:\n" + ("\n".join(messages) or log[-1500:]))
    os.replace(tmp, stl)
    build_s = round(time.time() - started, 1)

    # Replace an earlier build of this design on the plate, keeping its place.
    file_name = name + ".stl"
    old_pos = None
    if args.get("replace", True):
        def remove_old():
            from UM.Operations.RemoveSceneNodeOperation import RemoveSceneNodeOperation
            nodes = _nodes_named(file_name)
            pos = nodes[0].getWorldPosition() if nodes else None
            for n in nodes:
                RemoveSceneNodeOperation(n).push()
            return pos
        old_pos = on_main(remove_old)

    result = open_model({"path": stl})

    if old_pos is not None:
        def put_back():
            from UM.Math.Vector import Vector
            for n in _nodes_named(file_name):
                p = n.getWorldPosition()
                n.setPosition(Vector(old_pos.x, p.y, old_pos.z))
        on_main(put_back)
        result["plate"] = get_scene({})
    previews = _render_previews(exe, stl, name)
    params = design_params(source)
    if previews and not args.get("quiet"):
        if params and show_design:
            show_design(name, params, previews[0], f"{name} (build {build_s} s)")
        elif show_image:
            show_image(previews[0], f"{name} (build {build_s} s)")
    return {"design": name, "scad": scad, "stl": stl, "build_seconds": build_s,
            "replaced_previous": old_pos is not None, "openscad_messages": messages[-30:],
            "parameters": [p["name"] for p in params] or
                          "none found, so the user gets no sliders: put the main sizes at the top as "
                          "`name = value; // [min:step:max] Label`",
            "preview_path": previews[0] if previews else None,
            "previews": "attached: " + ", ".join(v for v, _, _ in PREVIEW_VIEWS[:len(previews)]) +
                        " (iso perspective, front and top orthographic). Check them against what was asked.",
            **result, "_images": previews}


def read_design(args: Dict[str, Any]) -> Dict[str, Any]:
    name = _design_name(args.get("name"))
    folder = plugin_settings.designs_folder()
    scad = os.path.join(folder, name + ".scad")
    if not os.path.isfile(scad):
        have = sorted(f[:-5] for f in os.listdir(folder) if f.endswith(".scad")) if os.path.isdir(folder) else []
        raise ValueError(f"no design '{name}'. Saved designs: {', '.join(have) or 'none'}")
    with open(scad, encoding="utf-8") as f:
        return {"design": name, "scad_path": scad, "scad": f.read()}


def design_controls(args: Dict[str, Any]) -> Dict[str, Any]:
    """Show a saved design's slider card in the chat (no rebuild; loads it onto the plate if it isn't there)."""
    name = _design_name(args.get("name"))
    src = read_design({"name": name})["scad"]
    params = design_params(src)
    if not params:
        raise ValueError("this design has no numeric sizes at the top to make sliders from")
    folder = plugin_settings.designs_folder()
    stl = os.path.join(folder, name + ".stl")
    preview = os.path.join(folder, "previews", f"{name}_iso.png")
    exe = plugin_settings.openscad_path()
    if not os.path.isfile(stl) or not os.path.isfile(preview):
        return build_design({"name": name, "scad": src})  # builds, previews and shows the card itself
    if not on_main(lambda: _nodes_named(name + ".stl")):
        open_model({"path": stl})
    if show_design:
        show_design(name, params, preview, name)
    return {"design": name, "sliders": [p["name"] for p in params], "shown": True, "openscad": bool(exe)}


def list_designs(_args: Dict[str, Any]) -> Dict[str, Any]:
    folder = plugin_settings.designs_folder()
    items = []
    if os.path.isdir(folder):
        for f in os.listdir(folder):
            if f.endswith(".scad"):
                p = os.path.join(folder, f)
                items.append({"design": f[:-5], "modified": time.strftime("%Y-%m-%d %H:%M",
                                                                           time.localtime(os.path.getmtime(p))),
                              "has_stl": os.path.isfile(p[:-5] + ".stl")})
    items.sort(key=lambda i: i["modified"], reverse=True)
    return {"folder": folder, "designs": items}


# ---- Cura Marketplace ---------------------------------------------------------------------------------------------
# Searching is read-only. Installing downloads the package, checks its MD5 against the Marketplace's, and then asks
# the user in the chat (Install / Decline, with the package's licence); only the user's click installs it. Cura
# installs packages at its next start, like its own Marketplace.

# Set by the plugin: request_approval(info) shows an approval card and returns True / False (None if no answer).
request_approval: Optional[Callable[[Dict[str, Any]], Optional[bool]]] = None


def _html(text: Any) -> str:
    return str(text or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def card(title: str, lines: List[str], *, link: str = "", link_label: str = "", detail: str = "",
         detail_label: str = "", detail_open: bool = False, accept: str = "Approve", decline: str = "Decline",
         approved: str = "Approved.", declined: str = "Declined.", after_approve: str = "") -> Dict[str, Any]:
    """An approval card for the chat. lines may use simple HTML (escape user text with _html); detail is shown as
    plain monospaced text under a fold (licence, G-code diff)."""
    return {"title": title, "lines": [l for l in lines if l], "link": link, "link_label": link_label,
            "detail": detail, "detail_label": detail_label, "detail_open": detail_open,
            "accept": accept, "decline": decline, "approved": approved, "declined": declined,
            "after_approve": after_approve}

MARKETPLACE_API = "https://api.ultimaker.com/cura-packages/v1/cura/v{sdk}"


def _marketplace_url() -> str:
    from UM.Application import Application
    return MARKETPLACE_API.format(sdk=Application.getInstance().getAPIVersion())


def _http_json(url: str) -> Dict[str, Any]:
    req = urllib.request.Request(url, headers={"User-Agent": "Cura-AIPrintAssistant"})
    with urllib.request.urlopen(req, timeout=20) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _package_summary(p: Dict[str, Any]) -> Dict[str, Any]:
    pm = _app().getPackageManager()
    installed = pm.getInstalledPackageInfo(p.get("package_id", ""))
    return {"package_id": p.get("package_id"), "name": p.get("display_name"), "version": p.get("package_version"),
            "author": (p.get("author") or {}).get("display_name"), "verified": "verified" in (p.get("tags") or []),
            "downloads": p.get("download_count"), "last_updated": (p.get("last_updated") or "")[:10],
            "description": (p.get("description") or "")[:400], "website": p.get("website"),
            "marketplace_page": p.get("marketplace_url"),
            "installed_version": installed.get("package_version") if installed else None}


def _md5_matches(data: bytes, expected: str) -> bool:
    """The Marketplace gives the MD5 in base64 with '-' for '/' (seen 2026-12); accept the usual forms too."""
    digest = hashlib.md5(data).digest()
    expected = expected.strip()
    if expected.lower() == digest.hex():
        return True
    padded = expected + "=" * (-len(expected) % 4)
    for candidate in (padded.replace("-", "/").replace("_", "+"), padded.replace("-", "+").replace("_", "/")):
        try:
            if base64.b64decode(candidate, validate=True) == digest:
                return True
        except ValueError:
            pass
    return False


def _download_package(url: str) -> bytes:
    """The download address redirects to a storage link signed for 30 s, which the Marketplace keeps handing out for
    a while after it expires (HTTP 400 "ExpiredToken"); a fresh one comes within about a minute, so retry."""
    last = None
    for attempt in range(6):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Cura-AIPrintAssistant"})
            with urllib.request.urlopen(req, timeout=120) as resp:
                return resp.read()
        except urllib.error.HTTPError as e:
            if e.code not in (400, 403):
                raise
            last = e
            time.sleep(15)
    raise RuntimeError(f"the Marketplace download kept failing ({last}); try again in a minute")


def search_marketplace(args: Dict[str, Any]) -> Dict[str, Any]:
    query = str(args.get("query", "")).strip()
    if not query:
        raise ValueError("give words to search for, e.g. 'arc welder' or 'calibration'")
    limit = max(1, min(int(args.get("limit", 10)), 25))
    url = f"{_marketplace_url()}/packages?package_type=plugin&limit={limit}&search={urllib.parse.quote(query)}"
    items = _http_json(url).get("data", [])
    return {"query": query, "results": on_main(lambda: [_package_summary(p) for p in items])}


def install_plugin(args: Dict[str, Any]) -> Dict[str, Any]:
    package_id = str(args.get("package_id", "")).strip()
    if not re.fullmatch(r"[A-Za-z0-9_.\-]+", package_id or ""):
        raise ValueError("give the package_id from search_marketplace")
    reason = str(args.get("reason", "")).strip()
    if request_approval is None:
        raise RuntimeError("installing needs the Claude panel open in Cura")
    p = _http_json(f"{_marketplace_url()}/packages/{package_id}").get("data") or {}
    if p.get("package_type") != "plugin":
        raise ValueError(f"{package_id} is not a plugin in the Marketplace")
    summary = on_main(lambda: _package_summary(p))
    if summary["installed_version"] == p.get("package_version"):
        return {"package_id": package_id, "status": "already installed", "version": summary["installed_version"]}

    # Download and check it before asking, so the user sees the real licence.
    url = p.get("download_url") or f"{_marketplace_url()}/packages/{package_id}/download"
    data = _download_package(url)
    if p.get("md5_hash") and not _md5_matches(data, str(p["md5_hash"])):
        raise RuntimeError("the download doesn't match the Marketplace's checksum; not installing")
    fd, path = tempfile.mkstemp(suffix=".curapackage", prefix="claude-")
    with os.fdopen(fd, "wb") as f:
        f.write(data)
    try:
        licence = on_main(lambda: _app().getPackageManager().getPackageLicense(path)) or ""
        answer = request_approval(card(
            "Install Cura plugin?",
            [f"<b>{_html(summary['name'])}</b> {_html(summary['version'])} by {_html(summary['author'])}"
             + (" (verified by UltiMaker)" if summary["verified"] else ""),
             f"{summary['downloads']} downloads, updated {summary['last_updated']}"
             + (f". Installed now: {_html(summary['installed_version'])}" if summary["installed_version"] else ""),
             _html(summary["description"]),
             f"<i>Why: {_html(reason)}</i>" if reason else ""],
            link=summary["marketplace_page"] or summary["website"] or "", link_label="Marketplace page",
            detail=licence.strip()[:1500], detail_label="Licence",
            accept="Install", decline="Decline",
            approved="You approved this. It loads after Cura restarts.", declined="You declined this.",
            after_approve="restart"))
        if answer is None:
            return {"package_id": package_id, "status": "no answer from the user; not installed"}
        if not answer:
            return {"package_id": package_id, "status": "the user declined; not installed"}
        ok = on_main(lambda: _app().getPackageManager().installPackage(path))
        if not ok:
            raise RuntimeError("Cura refused the package (see Cura's log)")
        return {"package_id": package_id, "status": "installed; Cura loads it after a restart",
                "version": summary["version"]}
    finally:
        try:
            os.remove(path)
        except OSError:
            pass


# Set by the plugin: schedule_restart() restarts Cura once the current Claude run has finished.
schedule_restart: Optional[Callable[[], None]] = None


def restart_cura(args: Dict[str, Any]) -> Dict[str, Any]:
    if not plugin_settings.IS_WINDOWS:
        raise RuntimeError("restarting Cura from the chat works on Windows only; ask the user to restart Cura")
    if request_approval is None or schedule_restart is None:
        raise RuntimeError("restarting needs the Claude panel open in Cura")
    files = on_main(plate_files)
    names = [os.path.basename(f) for f in files]
    answer = request_approval(card(
        "Restart Cura?",
        [_html(str(args.get("reason", ""))),
         "Cura closes when Claude's reply ends and opens again by itself. Settings, the plate and this "
         "conversation are kept" + (f" ({len(names)} model file(s) reloaded)." if names else ".")],
        accept="Restart now", decline="Not now",
        approved="Restarting when Claude's reply ends.", declined="Not restarting now."))
    if not answer:
        return {"status": "the user chose not to restart now" if answer is False else "no answer; not restarting"}
    schedule_restart()
    return {"status": "Cura restarts as soon as this reply ends. Finish with a short message; the conversation "
                      "continues after the restart."}


def plate_files() -> List[str]:
    """The files the objects on the plate were loaded from (reopened after a restart; positions are not kept)."""
    seen, files = set(), []
    for n in _objects():
        mesh = n.getMeshData()
        f = mesh.getFileName() if mesh is not None else None
        if f and os.path.isfile(f) and os.path.normcase(f) not in seen:
            seen.add(os.path.normcase(f))
            files.append(f)
    return files


# ---- saving and restoring the plate across Cura restarts -----------------------------------------------------------

def plate_state() -> List[Dict[str, Any]]:
    """Main thread: each object loaded from a file, with its file, name, position, orientation and scale."""
    out = []
    for n in _objects():
        mesh = n.getMeshData()
        f = mesh.getFileName() if mesh is not None else None
        if not f or not os.path.isfile(f):
            continue  # made inside Cura (no file to reload)
        p, o, s = n.getPosition(), n.getOrientation(), n.getScale()
        out.append({"file": f, "name": n.getName(), "position": [p.x, p.y, p.z],
                    "orientation": [o.x, o.y, o.z, o.w], "scale": [s.x, s.y, s.z]})
    return out


def restore_plate(entries: List[Dict[str, Any]], done: Optional[Callable[[int, int], None]] = None) -> None:
    """Main thread: load the saved files again and put each object back where it was. Runs asynchronously;
    done(restored, wanted) is called at the end."""
    from PyQt6.QtCore import QTimer
    from UM.Math.Quaternion import Quaternion
    from UM.Math.Vector import Vector
    entries = [e for e in entries if os.path.isfile(e.get("file", ""))]
    if not entries:
        if done:
            done(0, 0)
        return
    app = _app()
    files = []
    for e in entries:
        if os.path.normcase(e["file"]) not in [os.path.normcase(f) for f in files]:
            files.append(e["file"])
    key = lambda path: os.path.normcase(os.path.abspath(path))
    waiting = {key(f): sum(1 for e in entries if key(e["file"]) == key(f)) for f in files}  # loads still to come
    state = {"applied": False}

    def apply():
        if state["applied"]:
            return
        state["applied"] = True
        try:
            app.fileLoaded.disconnect(on_loaded)
        except (TypeError, RuntimeError):
            pass
        used, restored = set(), 0
        for e in entries:
            for n in _objects():
                mesh = n.getMeshData()
                f = mesh.getFileName() if mesh is not None else None
                if id(n) in used or not f or os.path.normcase(f) != os.path.normcase(e["file"]):
                    continue
                used.add(id(n))
                n.setScale(Vector(*e["scale"]))
                n.setOrientation(Quaternion(*e["orientation"]))
                n.setPosition(Vector(*e["position"]))
                restored += 1
                break
        if done:
            done(restored, len(entries))

    def on_loaded(file_name):
        k = key(file_name)
        if waiting.get(k, 0) > 0:
            waiting[k] -= 1
        if not any(waiting.values()):
            QTimer.singleShot(1500, apply)  # objects are placed and arranged just after fileLoaded

    app.fileLoaded.connect(on_loaded)
    for f in files:
        for _ in range(waiting[key(f)]):  # once per object made from this file
            app.readLocalFile(QUrl.fromLocalFile(f), project_mode="open_as_model", add_to_recent_files=False)
    QTimer.singleShot(90000, apply)  # give up waiting after 90 s and place whatever has loaded


def _moonraker_instances() -> Dict[str, Dict[str, Any]]:
    """Printers set up in Cura's MoonrakerConnection plugin: {cura printer name: {url, api_key}}."""
    raw = on_main(lambda: _app().getPreferences().getValue("moonraker/instances"))
    try:
        data = json.loads(raw) if isinstance(raw, str) else (raw or {})
    except ValueError:
        data = {}
    return {name: {"url": (cfg.get("url") or "").rstrip("/"), "api_key": cfg.get("api_key") or ""}
            for name, cfg in (data or {}).items() if isinstance(cfg, dict) and cfg.get("url")}


def _octoprint_instances() -> Dict[str, Dict[str, Any]]:
    """Printers linked to an OctoPrint in Cura's OctoPrint Connection plugin: {cura printer name: {url, api_key,
    basic_auth}}. The plugin keeps the link (octoprint_id) and the API key (base64) in each printer's metadata, and
    the address either in its manual instances or on the output device it made for a printer it discovered."""
    def work():
        prefs = _app().getPreferences()
        try:
            manual = json.loads(prefs.getValue("octoprint/manual_instances") or "{}")
        except (ValueError, TypeError):
            manual = {}
        out = {}
        for stack in _app().getContainerRegistry().findContainerStacks(type="machine"):
            oid = stack.getMetaDataEntry("octoprint_id", "")
            if not oid:
                continue
            raw_key = stack.getMetaDataEntry("octoprint_api_key", "") or ""
            try:
                api_key = base64.b64decode(raw_key.encode("ascii")).decode("ascii")
            except (ValueError, UnicodeError):
                api_key = raw_key
            url, basic = "", ""
            m = manual.get(oid) if isinstance(manual, dict) else None
            if isinstance(m, dict) and m.get("address"):
                path = str(m.get("path") or "/")
                url = (f"{'https' if m.get('useHttps') else 'http'}://{m['address']}:{int(m.get('port') or 80)}"
                       f"{path if path.startswith('/') else '/' + path}")
                if m.get("userName") and m.get("password"):
                    basic = f"{m['userName']}:{m['password']}"
            else:
                device = _app().getOutputDeviceManager().getOutputDevice(oid)
                url = getattr(device, "_base_url", "") if device is not None else ""
                basic = getattr(device, "_basic_auth_string", "") if device is not None else ""
            if url:
                out[stack.getName()] = {"url": url.rstrip("/"), "api_key": api_key, "basic_auth": basic}
        return out
    return on_main(work)


def _printers() -> Dict[str, Any]:
    """Every printer Claude can reach, by Cura printer name: Moonraker ones first, then OctoPrint ones."""
    found: Dict[str, Any] = {}
    for name, cfg in _octoprint_instances().items():
        found[name] = printers.OctoPrintPrinter(name, cfg["url"], cfg["api_key"], cfg["basic_auth"])
    for name, cfg in _moonraker_instances().items():
        found[name] = printers.MoonrakerPrinter(name, cfg["url"], cfg["api_key"])
    return found


NO_PRINTERS = ("no printers are connected in Cura: set one up in the MoonrakerConnection plugin (Klipper) or the "
               "OctoPrint Connection plugin")


def _pick_printer(want: str) -> Any:
    """(Cura printer name, printer) by part of the name or host; the active printer when empty."""
    found = _printers()
    if not found:
        raise RuntimeError(NO_PRINTERS)
    if not want:
        active = on_main(lambda: _stacks()[0].getName())
        if active not in found:
            raise RuntimeError(f"the active printer '{active}' isn't connected through Moonraker or OctoPrint in Cura")
        return active, found[active]
    want = want.lower()
    hits = [(n, p) for n, p in found.items() if want in n.lower() or want in p.host.lower()]
    if len(hits) != 1:
        raise ValueError(f"'{want}' matches {len(hits)} printers; connected: {', '.join(found)}")
    return hits[0]


def _sliced_gcode() -> str:
    """Main thread: the current slice as G-code text, written by Cura's own G-code writer.

    First it announces a write the way Cura does when the user saves or prints (OutputDeviceManager.writeStarted),
    so plugins that change the G-code then (Post Processing scripts, Arc Welder, Klipper Settings, ...) apply
    their changes to the slice. Each of them marks the slice as done, so a later save doesn't apply them twice."""
    import io
    from UM.PluginRegistry import PluginRegistry
    if "write_hooks" not in compat.problems:
        _app().getOutputDeviceManager().writeStarted.emit(_ClaudeOutput())
    writer = PluginRegistry.getInstance().getPluginObject("GCodeWriter")
    stream = io.StringIO()
    if not writer.write(stream, None):
        raise RuntimeError("Cura couldn't write the G-code: " + str(writer.getInformation() or "slice first"))
    return stream.getvalue()


def send_to_printer(args: Dict[str, Any]) -> Dict[str, Any]:
    start = bool(args.get("start", True))
    name, printer = _pick_printer("")
    report = slice_and_report({})  # always send what's on the plate now, freshly sliced
    gcode = on_main(_sliced_gcode)
    on_write = on_main(_gcode_changes_on_write)
    plan = on_main(_calibration_on_plate)
    calibration = None
    if plan:
        gcode, applied = apply_calibration(gcode, plan)
        if len(applied) != len(plan["bands"]):
            raise RuntimeError(f"only {len(applied)} of {len(plan['bands'])} calibration bands could be placed")
        calibration = {"kind": plan["kind"], "changes": applied}
    base = re.sub(r"[^A-Za-z0-9 _\-.]+", "", str(args.get("file_name") or report.get("job_name") or "claude_print"))
    file_name = (base.strip().replace(" ", "_")[:80] or "claude_print") + ".gcode"
    live = printer.status()
    if not live.get("reachable"):
        raise RuntimeError(f"{name} can't be reached: {live.get('error')}")
    if not live.get("ready"):
        raise RuntimeError(f"{name} isn't ready ({live.get('firmware')}; {live.get('message') or live['state']})")
    if start and live["state"] in ("printing", "paused"):
        raise RuntimeError(f"{name} is {live['state']} ({live['file']}); not starting another print. "
                           "Use start=false to only upload it.")
    if not start and live["state"] in printers.BUSY and request_approval:
        # Only uploading doesn't touch the running print, but it is still a write to a busy printer: ask.
        if not request_approval(card(
                f"A print is {live['state']} on {_html(name)}. Upload this file anyway?",
                [f"<b>{_html(live.get('file'))}</b> is {live['state']}"
                 + (f", {live['progress_pct']}% done" if live.get("progress_pct") else "") + ".",
                 f"Upload <b>{_html(file_name)}</b> without starting it. The running print isn't changed."],
                accept="Upload anyway", decline="Don't upload", approved="Uploading.", declined="Not uploaded.")):
            return {"printer": name, "status": "the user didn't approve uploading during a print; nothing was sent"}
    if start:
        temps = on_main(lambda: (_stacks()[1][0].getProperty("material_print_temperature", "value"),
                                 _stacks()[0].getProperty("material_bed_temperature", "value")))
        answer = request_approval(card(
            f"Start this print on {_html(name)}?",
            [f"<b>{_html(file_name)}</b>",
             f"About {report['print_time']}, {report['material_weight_g'][0] if report['material_weight_g'] else '?'} g "
             f"({report['material_length_m'][0] if report['material_length_m'] else '?'} m) of filament",
             f"Nozzle {temps[0]} °C, bed {temps[1]} °C",
             f"Printer now: {live['state']}, nozzle {live['nozzle_c']['now']} °C, bed {live['bed_c']['now']} °C",
             (f"Calibration tower ({calibration['kind']}): " + ", ".join(calibration["changes"])) if calibration else "",
             ("Applied to the G-code: " + "; ".join(on_write)) if on_write else "",
             "<b>Check that the bed is clear before starting.</b>"],
            accept="Start print", decline="Don't print",
            approved="Starting the print.", declined="Not printed.")) if request_approval else None
        if not answer:
            return {"printer": name, "status": "the user didn't approve starting the print; nothing was sent"}
    data = gcode.encode("utf-8")
    result = printer.upload(file_name, data, start)
    return {"printer": name, "connection": live["kind"], "file": file_name, "uploaded_bytes": len(data),
            "print_started": result["print_started"], "slice": report, "calibration": calibration,
            "applied_on_write": on_write}


def print_control(args: Dict[str, Any]) -> Dict[str, Any]:
    action = str(args.get("action", ""))
    if action not in ("pause", "resume", "cancel"):
        raise ValueError("action is pause, resume or cancel")
    name, printer = _pick_printer(str(args.get("printer", "")))
    live = printer.status()
    allowed = {"pause": ("printing",), "resume": ("paused",), "cancel": ("printing", "paused")}[action]
    if live["state"] not in allowed:
        return {"printer": name, "status": f"not done: the printer is {live['state']}"}
    answer = request_approval(card(
        f"{action.capitalize()} the print on {_html(name)}?",
        [f"<b>{_html(live['file'])}</b> is {live['state']}.",
         _html(str(args.get("reason", ""))),
         "<b>Cancelling can't be undone; the print can't be resumed.</b>" if action == "cancel" else ""],
        accept=action.capitalize(), decline="Leave it",
        approved=f"{action.capitalize()} sent.", declined="Left as it is.")) if request_approval else None
    if not answer:
        return {"printer": name, "status": f"the user didn't approve; not {action}d"}
    printer.control(action)
    time.sleep(1.0)
    now = printer.status()
    return {"printer": name, "status": f"{action} sent",
            "now": {k: now.get(k) for k in ("state", "file", "progress_pct", "nozzle_c", "bed_c", "message")}}


def switch_printer(args: Dict[str, Any]) -> Dict[str, Any]:
    want = str(args.get("printer", "")).lower()

    def work():
        stacks = _app().getContainerRegistry().findContainerStacks(type="machine")
        hits = [s for s in stacks if want and want in s.getName().lower()]
        if len(hits) != 1:
            raise ValueError(f"'{want}' matches {len(hits)} printers; set up: {[s.getName() for s in stacks]}")
        _app().getMachineManager().setActiveMachine(hits[0].getId())
        return hits[0].getName()
    active = on_main(work)
    time.sleep(1.0)
    return {"active_printer": active, "printer": get_printer({}), "plate": get_scene({})}


def printer_status(args: Dict[str, Any]) -> Dict[str, Any]:
    found = _printers()
    if not found:
        raise RuntimeError(NO_PRINTERS)
    want = str(args.get("printer", "")).lower().strip()
    chosen = {n: p for n, p in found.items() if not want or want in n.lower() or want in p.host.lower()}
    if not chosen:
        raise ValueError(f"no printer matches '{want}'; connected: {', '.join(found)}")
    return {"printers": {name: p.status() for name, p in chosen.items()}}


# ---- the printer servers' whole APIs: Moonraker and OctoPrint ------------------------------------------------------
# Every endpoint of a printer's Moonraker or OctoPrint through one tool each. Reading (GET) needs no click; anything
# that does something (any other method, or one of Moonraker's action paths, whatever the method) is shown on a card
# first. Sign-in, users and API keys are never available, and key-like fields in replies are hidden.

MOONRAKER_ACTIONS = (
    ("/printer/emergency_stop", "Emergency stop: Klipper shuts down at once with heaters and motors off. A running "
                                "print is lost, and Klipper needs a firmware restart afterwards."),
    ("/printer/firmware_restart", "Restarts Klipper and the printer's controller board. A running print is lost."),
    ("/printer/restart", "Restarts Klipper. A running print is lost."),
    ("/printer/print/cancel", "Cancels the print. It can't be resumed."),
    ("/printer/print/start", "Starts printing a file. Check that the bed is clear."),
    ("/machine/reboot", "Reboots the computer that runs Klipper and Moonraker. A running print is lost."),
    ("/machine/shutdown", "Shuts down the computer that runs Klipper and Moonraker. It has to be switched on again "
                          "by hand."),
    ("/machine/update/", "Updates or repairs software on the printer's computer. Klipper or Moonraker may restart."),
    ("/machine/services/", "Starts, stops or restarts a service on the printer's computer."),
    ("/machine/device_power/", "Switches a power device (the printer's power, lights, ...)."),
    ("/machine/wled/", "Changes the printer's LED lights."),
    ("/server/restart", "Restarts Moonraker."),
)
OCTOPRINT_ACTIONS = (
    ("/api/system/commands/core/shutdown", "Shuts down the computer that runs OctoPrint. A print OctoPrint is "
                                           "sending stops, and the computer has to be switched on again by hand."),
    ("/api/system/commands/core/reboot", "Reboots the computer that runs OctoPrint. A print OctoPrint is sending "
                                         "stops."),
    ("/api/system/commands/core/restart", "Restarts OctoPrint. A print OctoPrint is sending stops."),
    ("/api/system/commands/", "Runs one of OctoPrint's system commands."),
    ("/api/connection", "Connects or disconnects the printer. Disconnecting during a print stops it."),
    ("/api/printer/printhead", "Moves the print head. Check nothing is in the way."),
    ("/api/printer/tool", "Heats, extrudes or retracts, or changes the tool."),
    ("/api/printer/bed", "Heats the bed or switches it off."),
    ("/api/printer/chamber", "Heats the chamber or switches it off."),
    ("/api/printer/sd", "Works on the printer's SD card."),
    ("/api/settings", "Changes OctoPrint's settings."),
    ("/plugin/softwareupdate/", "Updates OctoPrint or its plugins. OctoPrint restarts, which stops a print it's "
                                "sending."),
    ("/api/plugin/softwareupdate", "Updates OctoPrint or its plugins. OctoPrint restarts, which stops a print it's "
                                   "sending."),
    ("/api/plugin/pluginmanager", "Installs, removes, enables or disables OctoPrint plugins."),
    ("/plugin/pluginmanager/", "Installs, removes, enables or disables OctoPrint plugins."),
)
OCTOPRINT_JOB = {"start": "Starts the selected file. Check that the bed is clear.",
                 "restart": "Starts the paused file again from the beginning. Check that the bed is clear.",
                 "cancel": "Cancels the print. It can't be resumed.", "pause": ""}
SERVERS = {
    "moonraker": {"label": "Moonraker", "kind": "MoonrakerPrinter", "other": "OctoPrint",
                  "allowed": ("/access/info",), "refused": ("/access",),
                  "refused_note": "Moonraker's sign-in, users and API keys aren't available to Claude; the user can "
                                  "manage them in Mainsail or Fluidd",
                  "always_ask": ("/printer/emergency_stop", "/printer/firmware_restart", "/printer/restart",
                                 "/printer/print/", "/printer/gcode/script", "/machine/reboot", "/machine/shutdown",
                                 "/server/restart"),
                  "actions": MOONRAKER_ACTIONS, "example": "/printer/objects/list"},
    "octoprint": {"label": "OctoPrint", "kind": "OctoPrintPrinter", "other": "Moonraker",
                  "allowed": (), "refused": ("/api/login", "/api/logout", "/api/access", "/api/users",
                                             "/api/currentuser", "/api/settings/apikey", "/api/auth",
                                             "/plugin/appkeys", "/api/plugin/appkeys", "/api/apps/auth"),
                  "refused_note": "OctoPrint's sign-in, users and API keys aren't available to Claude; the user can "
                                  "manage them in OctoPrint",
                  "always_ask": (), "actions": OCTOPRINT_ACTIONS, "example": "/api/printer"},
}
SERVER_MAX_CHARS = 40000
_SECRET_KEY = re.compile(r"(api_?key|apikey|password|passwd|passphrase|secret|token|private_?key|^key$)", re.I)


def _hide_secrets(value: Any) -> Any:
    """Replies with key-like fields hidden (OctoPrint's settings hold API keys, plugins keep tokens)."""
    if isinstance(value, dict):
        return {k: ("(hidden)" if _SECRET_KEY.search(str(k)) and v not in (None, "", [], {}) and
                    not isinstance(v, (dict, list, bool)) else _hide_secrets(v)) for k, v in value.items()}
    if isinstance(value, list):
        return [_hide_secrets(v) for v in value]
    return value


def _commands_in(kind: str, plain: str, params: Dict[str, Any], body: Any) -> List[str]:
    """The G-code lines a request sends, to show on its card."""
    b = body if isinstance(body, dict) else {}
    if kind == "moonraker" and plain == "/printer/gcode/script":
        return str(params.get("script") or b.get("script") or "").splitlines()
    if kind == "octoprint" and plain == "/api/printer/command":
        lines = b.get("commands") or ([b["command"]] if b.get("command") else [])
        if b.get("script"):
            lines = [f"(OctoPrint G-code script '{b['script']}')"]
        return [str(l) for l in lines]
    return []


def _server_warning(kind: str, plain: str, method: str, body: Any) -> str:
    if kind == "octoprint" and plain == "/api/job" and isinstance(body, dict):
        return OCTOPRINT_JOB.get(str(body.get("command")), "")
    if kind == "octoprint" and plain.startswith("/api/files/") and isinstance(body, dict) and body.get("print"):
        return "Starts printing this file. Check that the bed is clear."
    for prefix, text in SERVERS[kind]["actions"]:
        if plain.startswith(prefix) and text:
            return text
    if method == "DELETE":
        return "Deletes it on the printer. This can't be undone."
    return ""


def _server_call(kind: str, args: Dict[str, Any]) -> Dict[str, Any]:
    spec = SERVERS[kind]
    method = str(args.get("method") or "GET").upper()
    if method not in ("GET", "POST", "PUT", "PATCH", "DELETE"):
        raise ValueError("method is GET, POST, PUT, PATCH or DELETE")
    raw_path = str(args.get("path") or "").strip()
    if not raw_path:
        raise ValueError(f"give a path, e.g. {spec['example']}")
    params = args.get("params") or None
    body = args.get("body")
    if params is not None and not isinstance(params, dict):
        raise ValueError("params is an object of query arguments")
    if "?" in raw_path:  # a query written into the path counts like params
        raw_path, query = raw_path.split("?", 1)
        params = dict(dict(urllib.parse.parse_qsl(query, keep_blank_values=True)), **(params or {}))
    path = "/" + raw_path.lstrip("/").rstrip("/")
    plain = urllib.parse.unquote(path).lower()
    if ".." in plain.split("/") or "\\" in plain:
        raise ValueError("the path can't contain .. or backslashes")
    if plain not in spec["allowed"] and any(plain == r or plain.startswith(r + "/") for r in spec["refused"]):
        raise PermissionError(spec["refused_note"])
    name, printer = _pick_printer(str(args.get("printer", "")))
    if type(printer).__name__ != spec["kind"]:
        raise RuntimeError(f"{name} is connected through {spec['other']}, not {spec['label']}")
    full = printers.query_path(path, params)
    if method != "GET" or any(plain.startswith(p) for p in spec["always_ask"]):
        live = printer.status()
        lines = _commands_in(kind, plain, params or {}, body)
        if (kind == "moonraker" and plain == "/printer/gcode/script" or
                kind == "octoprint" and plain == "/api/printer/command") and not lines:
            raise ValueError("give the G-code: " + ("params {\"script\": \"G28\"} (lines separated by \\n)"
                                                    if kind == "moonraker" else
                                                    "body {\"commands\": [\"G28\", \"M104 S0\"]}"))
        # Every write is checked against the printer's state just before the card: during a print (or paused, or
        # when the state can't be read) the card says so first and asks to send it anyway.
        warning = _server_warning(kind, plain, method, body)
        state = live.get("state")
        busy = state in printers.BUSY
        unknown = not live.get("reachable") or state in (None, "offline", "error")
        if busy:
            now = (f"<b>A print is {_html(state)} on {_html(name)}: {_html(live.get('file') or 'unknown file')}"
                   + (f", {live['progress_pct']}% done" if live.get("progress_pct") else "") + ".</b>")
            if lines:
                warning = ("These commands run in between the print's own moves and can spoil it. " + warning).strip()
            else:
                warning = (warning + " It may affect the running print.").strip()
        elif unknown:
            now = ("<b>Couldn't check whether a print is running</b> (" +
                   _html(live.get("error") or live.get("message") or state or "no answer") + ").")
        else:
            now = f"Printer now: {_html(state)}, no print running."
        title = (f"A print is {_html(state)} on {_html(name)}. Send this to {spec['label']} anyway?" if busy else
                 f"Send this to {spec['label']} on {_html(name)}?")
        answer = request_approval(card(
            title,
            [now, _html(str(args.get("reason", ""))),
             ("G-code: <tt>" + "<br>".join(_html(l) for l in lines) + "</tt>") if lines else
             f"<tt>{_html(method)} {_html(full)}</tt>",
             f"<b>{_html(warning)}</b>" if warning else ""],
            detail=json.dumps(body, indent=2) if body is not None else "", detail_label="Request body",
            accept="Send anyway" if busy else "Send", decline="Don't send",
            approved="Sent.", declined="Not sent.")) if request_approval else None
        if not answer:
            return {"printer": name, "status": "the user didn't approve; nothing was sent"}
    reply = printer.api(method, path, params, body if method != "GET" else None,
                        timeout=float(args.get("timeout_s") or 60))
    out: Dict[str, Any] = {"printer": name, "request": f"{method} {full}", **reply}
    if "result" in out:
        out["result"] = _hide_secrets(out["result"])
    for key in ("result", "text"):
        if key in out:
            text = out[key] if isinstance(out[key], str) else json.dumps(out[key], separators=(",", ":"))
            if len(text) > SERVER_MAX_CHARS:
                out[key] = text[:SERVER_MAX_CHARS]
                out["truncated"] = (f"only the first {SERVER_MAX_CHARS} of {len(text)} characters; ask for less "
                                    "(fewer objects or fields, a count, a smaller file)")
    return out


def moonraker(args: Dict[str, Any]) -> Dict[str, Any]:
    return _server_call("moonraker", args)


def octoprint(args: Dict[str, Any]) -> Dict[str, Any]:
    return _server_call("octoprint", args)


# ---- other plugins: Post Processing scripts, installed plugins, automatic slicing ----------------------------------
# Plugins hook into Cura in three ways the tools here use: settings they add to Cura's setting tree (Arc Welder,
# Klipper Settings: set_settings changes those like any other setting), changes they make to the G-code when a
# file is written (OutputDeviceManager.writeStarted: Post Processing, Arc Welder, Klipper Settings; send_to_printer
# announces its write the same way), and Extensions-menu items that open their own windows (open_plugin_window).

def _ClaudeOutput():
    """A stand-in output device for plugins listening to writeStarted (they read its type and id at most)."""
    from UM.OutputDevice.OutputDevice import OutputDevice

    class AIPrintAssistantOutput(OutputDevice):
        def requestWrite(self, *args, **kwargs):
            raise NotImplementedError("AI Print Assistant writes G-code itself")
    device = AIPrintAssistantOutput("ai_print_assistant")
    device.setName("AI Print Assistant")
    return device


def _post_processing():
    """Main thread: Cura's Post Processing plugin object, with every script it knows loaded."""
    from UM.PluginRegistry import PluginRegistry
    try:
        pp = PluginRegistry.getInstance().getPluginObject("PostProcessingPlugin")
    except Exception:
        pp = None
    if pp is None or not hasattr(pp, "_script_list"):
        raise RuntimeError("Cura's Post Processing plugin isn't loaded (Extensions > Post Processing is missing)")
    pp.loadAllScripts()
    return pp


def _script_entry(script, index: int) -> Dict[str, Any]:
    data = script.getSettingData()
    values = {}
    for key in data.get("settings", {}):
        if script._stack is not None and script._stack.getProperty(key, "enabled") is False:
            continue
        values[key] = script.getSettingValueByKey(key)
    return {"index": index, "script": data.get("key"), "name": data.get("name"), "settings": values}


def _script_definitions(script_cls) -> List[Dict[str, Any]]:
    data = script_cls().getSettingData()
    out = []
    for key, d in data.get("settings", {}).items():
        entry = {"key": key, "label": d.get("label"), "type": d.get("type"), "default": d.get("default_value")}
        for field in ("unit", "minimum_value", "maximum_value", "enabled"):
            if d.get(field) not in (None, ""):
                entry[field if field != "enabled" else "shown_when"] = d[field]
        if d.get("options"):
            entry["options"] = d["options"]
        if d.get("description"):
            entry["description"] = re.sub(r"\s+", " ", str(d["description"]))[:240]
        out.append(entry)
    return out


def get_post_processing(args: Dict[str, Any]) -> Dict[str, Any]:
    want = str(args.get("script") or "").strip()

    def work():
        pp = _post_processing()
        out = {"printer": _stacks()[0].getName(),
               "active": [_script_entry(s, i) for i, s in enumerate(pp._script_list)],
               "available": [dict({"script": k, "name": pp._script_labels.get(k, k)},
                                  **({"deprecated": d} if (d := _script_deprecated(pp._loaded_scripts[k])) else {}))
                             for k in sorted(pp._loaded_scripts)]}
        if want:
            key = _script_key(pp, want)
            out["script_settings"] = {"script": key, "name": pp._script_labels.get(key, key),
                                      "settings": _script_definitions(pp._loaded_scripts[key])}
        return out
    return on_main(work)


def _script_deprecated(script_cls) -> str:
    """The replacement note of a script Cura keeps only as a stub (a single 'Deprecated/Obsolete' setting), or ''."""
    try:
        settings = script_cls().getSettingData().get("settings", {})
    except Exception:
        return ""
    for d in settings.values():
        if "deprecated" in str(d.get("label", "")).lower() or "obsolete" in str(d.get("label", "")).lower():
            return str(d.get("description") or "no longer works")
    return ""


def _script_key(pp, want: str) -> str:
    for key in pp._loaded_scripts:
        if want.lower() in (key.lower(), str(pp._script_labels.get(key, "")).lower()):
            return key
    raise ValueError(f"no post-processing script '{want}'; available: {sorted(pp._loaded_scripts)}")


def _set_script_values(script, values: Dict[str, Any]) -> List[str]:
    if script._definition is None or script._instance is None:
        raise RuntimeError("the script didn't initialise")
    changed = []
    for key, raw in (values or {}).items():
        defs = script._definition.findDefinitions(key=key)
        if not defs:
            raise ValueError(f"'{key}' is not a setting of {script.getSettingData().get('key')}; "
                             f"its settings: {list(script.getSettingData().get('settings', {}))}")
        value = _coerce(defs[0], raw)
        for limit, bad in (("minimum_value", lambda v, m: v < m), ("maximum_value", lambda v, m: v > m)):
            m = script._stack.getProperty(key, limit)
            if isinstance(value, (int, float)) and not isinstance(value, bool) and isinstance(m, (int, float)) \
                    and bad(value, m):
                raise ValueError(f"{key} = {value} is outside the script's limit ({limit.split('_')[0]} {m})")
        script._instance.setProperty(key, "value", value)
        changed.append(f"{key} = {value}")
    return changed


def set_post_processing(args: Dict[str, Any]) -> Dict[str, Any]:
    action = str(args.get("action", ""))
    if action not in ("add", "change", "remove", "move", "clear"):
        raise ValueError("action is one of add, change, remove, move, clear")

    def work():
        pp = _post_processing()
        scripts = pp._script_list

        def index_arg(name: str = "index") -> int:
            if args.get(name) is None:
                raise ValueError(f"give {name} (0-{len(scripts) - 1}) from get_post_processing")
            i = int(args[name])
            if not 0 <= i < len(scripts):
                raise ValueError(f"{name} {i} is out of range; there are {len(scripts)} active script(s)")
            return i

        did = ""
        if action == "add":
            key = _script_key(pp, str(args.get("script") or ""))
            note = _script_deprecated(pp._loaded_scripts[key])
            if note:
                raise ValueError(f"{pp._script_labels.get(key, key)} is deprecated in this Cura and does nothing: {note}")
            pp.addScriptToList(key)
            try:
                changed = _set_script_values(scripts[-1], args.get("settings") or {})
            except Exception:
                pp.removeScriptByIndex(len(scripts) - 1)
                raise
            did = f"added {pp._script_labels.get(key, key)}" + (f" ({', '.join(changed)})" if changed else "")
        elif action == "change":
            i = index_arg()
            if not args.get("settings"):
                raise ValueError("give settings to change")
            did = f"changed {scripts[i].getSettingData().get('name')}: " + \
                ", ".join(_set_script_values(scripts[i], args["settings"]))
        elif action == "remove":
            i = index_arg()
            name = scripts[i].getSettingData().get("name")
            pp.removeScriptByIndex(i)
            did = f"removed {name}"
        elif action == "move":
            i, j = index_arg(), index_arg("to_index")
            name = scripts[i].getSettingData().get("name")
            script = scripts.pop(i)
            scripts.insert(j, script)
            pp.scriptListChanged.emit()
            did = f"moved {name} to position {j}"
        else:
            count = len(scripts)
            while scripts:
                pp.removeScriptByIndex(len(scripts) - 1)
            did = f"removed all {count} script(s)"
        pp.writeScriptsToStack()  # stored with the printer, as the Post Processing window does when it closes
        pp.selectedIndexChanged.emit()
        _app().getGlobalContainerStack().propertyChanged.emit("post_processing_plugin", "value")  # re-slice
        return {"done": did, "printer": _stacks()[0].getName(),
                "active": [_script_entry(s, i) for i, s in enumerate(pp._script_list)],
                "note": "Scripts run in this order whenever this printer's G-code is saved, sent with "
                        "send_to_printer or printed from Cura; they stay until removed."}
    return on_main(work)


def _gcode_changes_on_write() -> List[str]:
    """Main thread: what plugins change in this printer's G-code when it's written, for the print card."""
    gs = _stacks()[0]
    out = []
    try:
        for s in _post_processing()._script_list:
            e = _script_entry(s, 0)
            text = ", ".join(f"{k} {v}" for k, v in e["settings"].items())
            out.append(f"{e['name']}" + (f" ({text[:110]}{'…' if len(text) > 110 else ''})" if text else ""))
    except Exception:  # Post Processing missing or different in this Cura version: nothing to list from it
        pass
    if gs.getProperty("arcwelder_enable", "value"):
        out.append("Arc Welder (G2/G3 arcs)")
    klipper = [d.label for d in gs.definition.findDefinitions()
               if d.key.startswith("klipper_") and d.key.endswith("_enable") and gs.getProperty(d.key, "value")]
    if klipper:
        out.append("Klipper Settings: " + ", ".join(klipper))
    return out


def _plugin_setting_keys(path: str) -> List[Dict[str, Any]]:
    """Setting keys a plugin adds, from the *.def.json files in its folder (Arc Welder, Klipper Settings, ...)."""
    found: List[Dict[str, Any]] = []

    def walk(tree: Dict[str, Any]):
        for key, d in tree.items():
            if not isinstance(d, dict):
                continue
            if "type" in d and d.get("type") != "category":
                found.append({"key": key, "label": d.get("label"), "type": d.get("type")})
            if isinstance(d.get("children"), dict):
                walk(d["children"])
    for root, _dirs, files in os.walk(path or ""):
        for f in files:
            if f.endswith(".def.json"):
                try:
                    with open(os.path.join(root, f), encoding="utf-8") as fh:
                        data = json.load(fh)
                except (OSError, ValueError):
                    continue
                walk(data.get("settings", data) if isinstance(data, dict) else {})
    return found


def _changes_gcode_on_write(path: str) -> bool:
    for root, _dirs, files in os.walk(path or ""):
        for f in files:
            if f.endswith(".py"):
                try:
                    with open(os.path.join(root, f), encoding="utf-8", errors="replace") as fh:
                        if "writeStarted" in fh.read():
                            return True
                except OSError:
                    pass
    return False


def list_plugins(_args: Dict[str, Any]) -> Dict[str, Any]:
    def work():
        from UM.PluginRegistry import PluginRegistry
        reg = PluginRegistry.getInstance()
        gs = _stacks()[0]
        plugins = []
        for pid in sorted(reg.getInstalledPlugins()):
            if pid == "AIPrintAssistant" or (reg.isBundledPlugin(pid) and pid != "PostProcessingPlugin"):
                continue
            meta = reg.getMetaData(pid).get("plugin", {})
            path = reg.getPluginPath(pid)
            entry = {"id": pid, "name": meta.get("name", pid), "version": meta.get("version"),
                     "description": meta.get("description"), "active": reg.isActivePlugin(pid)}
            if entry["active"]:
                try:
                    obj = reg.getPluginObject(pid)
                    items = obj.getMenuItemList() if hasattr(obj, "getMenuItemList") else []
                except Exception:
                    items = []
                if items:
                    entry["menu_items"] = items
            keys = _plugin_setting_keys(path)
            if keys:
                entry["settings"] = [dict(k, value=gs.getProperty(k["key"], "value")) for k in keys]
            if pid != "PostProcessingPlugin" and _changes_gcode_on_write(path):
                entry["changes_gcode_when_written"] = True
            plugins.append(entry)
        return {"plugins": plugins, "auto_slicing": bool(_app().getPreferences().getValue("general/auto_slice")),
                "applied_when_gcode_is_written_now": _gcode_changes_on_write()}
    return on_main(work)


def open_plugin_window(args: Dict[str, Any]) -> Dict[str, Any]:
    want = str(args.get("plugin", "")).strip().lower()
    item = str(args.get("menu_item", "")).strip()

    def work():
        from UM.PluginRegistry import PluginRegistry
        reg = PluginRegistry.getInstance()
        matches = [p for p in reg.getActivePlugins()
                   if want and (want == p.lower() or want == str(reg.getMetaData(p).get("plugin", {}).get("name", "")).lower())]
        if not matches:
            raise ValueError(f"no active plugin '{args.get('plugin')}'; see list_plugins")
        obj = reg.getPluginObject(matches[0])
        items = obj.getMenuItemList() if hasattr(obj, "getMenuItemList") else []
        if not items:
            raise ValueError(f"{matches[0]} has no window or menu item to open")
        chosen = next((i for i in items if i.lower() == item.lower()), None) if item else (items[0] if len(items) == 1 else None)
        if chosen is None:
            raise ValueError(f"give menu_item, one of {items}")
        obj.activateMenuItem(chosen)
        return {"opened": f"{matches[0]}: {chosen}", "note": "the window is the user's to use; you can't see it"}
    return on_main(work)


def auto_slicing(args: Dict[str, Any]) -> Dict[str, Any]:
    def work():
        prefs = _app().getPreferences()
        if args.get("enabled") is not None:
            prefs.setValue("general/auto_slice", bool(args["enabled"]))
        on = bool(prefs.getValue("general/auto_slice"))
        return {"auto_slicing": on,
                "note": "Cura re-slices after every change" if on else
                        "Cura slices only when asked (Slice button, slice_and_report, send_to_printer); "
                        "the Pause Backend plugin's button shows the same switch"}
    return on_main(work)


# ---- anti-warping tabs ("mouse ears") -----------------------------------------------------------------------------
# Thin discs at a model's corners on the plate, attached to the model (they move with it and go when it's removed).
# They are ordinary printed meshes: Cura's "Remove Mesh Intersection" keeps the overlap from being printed twice.

def _disc_mesh(radius: float, height: float, segments: int = 40):
    """A closed disc (cylinder) standing on y=0 in scene axes, with outward-facing triangles."""
    import math
    import numpy
    from UM.Mesh.MeshBuilder import MeshBuilder
    ring = [(radius * math.cos(2 * math.pi * i / segments), radius * math.sin(2 * math.pi * i / segments))
            for i in range(segments)]
    tris = []
    for i in range(segments):
        (x0, z0), (x1, z1) = ring[i], ring[(i + 1) % segments]
        tris += [((0, 0, 0), (x0, 0, z0), (x1, 0, z1)), ((0, height, 0), (x0, height, z0), (x1, height, z1)),
                 ((x0, 0, z0), (x1, 0, z1), (x1, height, z1)), ((x0, 0, z0), (x1, height, z1), (x0, height, z0))]
    centre = numpy.array([0, height / 2, 0])
    verts = []
    for tri in tris:
        a, b, c = (numpy.array(p, dtype=float) for p in tri)
        if numpy.dot(numpy.cross(b - a, c - a), (a + b + c) / 3 - centre) < 0:
            b, c = c, b
        verts += [a, b, c]
    mesh = MeshBuilder()
    mesh.setVertices(numpy.asarray(verts, dtype=numpy.float32))
    mesh.setIndices(numpy.arange(len(verts), dtype=numpy.int32).reshape(-1, 3))
    mesh.calculateNormals()
    return mesh.build()


def _hull(points):
    """Convex hull (counter-clockwise, monotone chain) of 2-D points."""
    pts = sorted(set(map(tuple, points)))
    if len(pts) < 3:
        return pts

    def cross(o, a, b):
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])
    lower, upper = [], []
    for p in pts:
        while len(lower) >= 2 and cross(lower[-2], lower[-1], p) <= 0:
            lower.pop()
        lower.append(p)
    for p in reversed(pts):
        while len(upper) >= 2 and cross(upper[-2], upper[-1], p) <= 0:
            upper.pop()
        upper.append(p)
    return lower[:-1] + upper[:-1]


def tab_positions(footprint, max_corner_deg: float = 130.0, reach: float = 5.0, min_gap: float = 10.0):
    """Corners of a footprint's convex hull worth a tab. Each hull point's angle is measured to the points `reach`
    mm along the outline on either side, so a rounded corner still counts as a corner and a circle has none. Keeps
    corners sharper than max_corner_deg, sharpest first, at least min_gap mm apart."""
    import math
    hull = [tuple(p) for p in _hull(footprint)]
    n = len(hull)
    if n < 3:
        return []
    edges = [math.hypot(hull[(i + 1) % n][0] - hull[i][0], hull[(i + 1) % n][1] - hull[i][1]) for i in range(n)]
    reach = min(reach, sum(edges) / 4)

    def along(i: int, step: int):
        """The point `reach` mm from hull[i] along the outline, forwards (step 1) or backwards (step -1)."""
        left, j = reach, i
        while True:
            k = (j + step) % n
            length = edges[j] if step == 1 else edges[k]
            if length >= left:
                t = left / length if length else 0
                return (hull[j][0] + (hull[k][0] - hull[j][0]) * t, hull[j][1] + (hull[k][1] - hull[j][1]) * t)
            left -= length
            j = k

    corners = []
    for i in range(n):
        p, a, b = hull[i], along(i, -1), along(i, 1)
        v1, v2 = (a[0] - p[0], a[1] - p[1]), (b[0] - p[0], b[1] - p[1])
        norm = math.hypot(*v1) * math.hypot(*v2)
        if norm == 0:
            continue
        angle = math.degrees(math.acos(max(-1.0, min(1.0, (v1[0] * v2[0] + v1[1] * v2[1]) / norm))))
        if angle < max_corner_deg:
            corners.append((angle, p))
    picked = []
    for _angle, p in sorted(corners, key=lambda c: c[0]):  # sharpest first
        if all(math.hypot(p[0] - q[0], p[1] - q[1]) >= min_gap for q in picked):
            picked.append(p)
    return picked


def add_tabs(args: Dict[str, Any]) -> Dict[str, Any]:
    import numpy
    diameter = float(args.get("diameter_mm", 10))
    if not 3 <= diameter <= 40:
        raise ValueError("diameter_mm is 3-40")
    given = args.get("positions_mm") or []

    def work():
        from UM.Math.Vector import Vector
        from UM.Operations.AddSceneNodeOperation import AddSceneNodeOperation
        from UM.Operations.GroupedOperation import GroupedOperation
        from UM.Operations.TranslateOperation import TranslateOperation
        from cura.Operations.SetParentOperation import SetParentOperation
        from cura.Scene.BuildPlateDecorator import BuildPlateDecorator
        from cura.Scene.CuraSceneNode import CuraSceneNode
        from cura.Scene.SliceableObjectDecorator import SliceableObjectDecorator
        parent = _find_one(str(args.get("name", "")), args.get("which"))
        if _node_kind(parent) != "model":
            raise ValueError("tabs go on a model, not on a region")
        gs, extruders = _stacks()
        height = float(args.get("height_mm") or 0) or \
            float(gs.getProperty("layer_height_0", "value")) + float(gs.getProperty("layer_height", "value"))
        if not 0.1 <= height <= 3:
            raise ValueError("height_mm is 0.1-3")
        verts, _faces = _mesh_in_printer_frame(parent)
        z0 = float(verts[:, 2].min())
        if z0 > 0.5:
            raise ValueError(f"{parent.getName()} isn't on the plate (lowest point {z0:.1f} mm)")
        foot = verts[verts[:, 2] <= z0 + 0.3][:, :2]
        if given:
            spots = [(float(p["x"]), float(p["y"])) for p in given]
        else:
            spots = tab_positions(numpy.round(foot, 2).tolist(), float(args.get("max_corner_deg", 130)),
                                  min_gap=diameter)
            if not spots:
                raise ValueError("the footprint has no sharp corners (round or blunt parts rarely lift there); "
                                 "give positions_mm to place tabs anyway")
        if len(spots) > 24:
            raise ValueError(f"{len(spots)} tabs is too many; give positions_mm or a lower max_corner_deg")
        op = GroupedOperation()
        names = []
        existing = sum(1 for n in _objects() if n.getParent() is parent and n.getName().startswith("Tab "))
        for i, (x, y) in enumerate(spots, start=existing + 1):
            node = CuraSceneNode()
            node.setName(f"Tab {i} ({parent.getName()})")
            node.setSelectable(True)
            node.setCalculateBoundingBox(True)
            node.setMeshData(_disc_mesh(diameter / 2, height))
            node.calculateBoundingBoxMesh()
            node.addDecorator(BuildPlateDecorator(_app().getMultiBuildPlateModel().activeBuildPlate))
            node.addDecorator(SliceableObjectDecorator())
            op.addOperation(AddSceneNodeOperation(node, _app().getController().getScene().getRoot()))
            op.addOperation(SetParentOperation(node, parent))
            op.addOperation(TranslateOperation(node, Vector(x, 0, -y), set_position=True))
            names.append(node.getName())
        op.push()
        _app().getController().getScene().sceneChanged.emit(parent)
        return {"added": names, "attached_to": parent.getName(), "diameter_mm": diameter, "height_mm": round(height, 2),
                "centres_mm": [{"x": round(x, 1), "y": round(y, 1)} for x, y in spots],
                "carve_multiple_volumes": gs.getProperty("carve_multiple_volumes", "value"),
                "undo": "Ctrl+Z in Cura, or remove_objects with the tab names",
                "note": "Tabs are printed as part of the model's first layers; the user trims them off after printing."}
    return on_main(work)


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
    ({"name": "transform_object",
      "description": "Move, rotate, scale or mirror an object on the plate, in the printer's frame (x right, y back, "
                     "z up; mm and degrees). Order: rotate (x, then y, then z, about the object's centre), mirror, "
                     "scale (about the centre), move, then drop onto the plate. Returns the new bounds and whether "
                     "it's still inside the build area. Each change is undoable in Cura with Ctrl+Z.",
      "inputSchema": {"type": "object", "properties": {
          "name": {"type": "string", "description": "Object name from get_scene"},
          "which": {"type": "integer", "description": "If several objects share the name: which one (0-based); default all"},
          "rotate_deg": {"type": "object", "properties": {"x": {"type": "number"}, "y": {"type": "number"},
                                                          "z": {"type": "number"}}, "additionalProperties": False},
          "mirror": {"type": "string", "enum": ["x", "y", "z"]},
          "scale_percent": {"description": "One number for uniform scaling, or {x, y, z} percentages",
                            "anyOf": [{"type": "number"}, {"type": "object", "properties": {
                                "x": {"type": "number"}, "y": {"type": "number"}, "z": {"type": "number"}},
                                "additionalProperties": False}]},
          "scale_to_mm": {"type": "object", "description": "Scale uniformly so the size along one axis becomes this, "
                                                           "e.g. {\"z\": 50}",
                          "properties": {"x": {"type": "number"}, "y": {"type": "number"}, "z": {"type": "number"}},
                          "additionalProperties": False},
          "move_to": {"type": "object", "description": "Put the object's centre here (mm from the plate centre)",
                      "properties": {"x": {"type": "number"}, "y": {"type": "number"}}, "additionalProperties": False},
          "move_by": {"type": "object", "properties": {"x": {"type": "number"}, "y": {"type": "number"}},
                      "additionalProperties": False},
          "drop_to_plate": {"type": "boolean", "description": "Put the bottom on the plate afterwards (default true)"}},
          "required": ["name"], "additionalProperties": False}}, transform_object),
    ({"name": "view_plate",
      "description": "Look at the build plate: pictures of Cura's 3D view (as the user sees it, with the plate and "
                     "build volume) from the current camera or Cura's standard views iso, front, top, left, right. "
                     "The user's camera is put back afterwards. Use it to check orientation, placement, supports "
                     "or what a model looks like. Also returns the object list.",
      "inputSchema": {"type": "object", "properties": {
          "views": {"type": "array", "items": {"type": "string",
                                               "enum": ["current", "iso", "front", "top", "left", "right"]},
                    "description": "Default ['iso']; up to 5"},
          "width": {"type": "integer", "description": "Picture width in pixels (default 1280)"},
          "quiet": {"type": "boolean", "description": "Don't show the picture in the chat"}},
          "additionalProperties": False}}, view_plate),
    ({"name": "check_model",
      "description": "Check a model on the plate: closed mesh, holes or bad edges, faces pointing the wrong way, "
                     "separate parts, size, volume, and wall thickness against the nozzle (thinnest, 5th percentile, "
                     "share of surface thinner than one or two line widths). Also scores orientations (resting on "
                     "each bounding-box side and its largest flat faces) by the support they need at the current "
                     "support angle. With orient=true it turns the model to the best one if that clearly saves "
                     "support, drops it on the plate, and shows before/after pictures (undoable with Ctrl+Z).",
      "inputSchema": {"type": "object", "properties": {
          "name": {"type": "string"}, "which": {"type": "integer"},
          "orient": {"type": "boolean", "description": "Apply the best orientation (default false: only report)"}},
          "required": ["name"], "additionalProperties": False}}, check_model),
    ({"name": "arrange_plate",
      "description": "Let Cura arrange all objects on the plate (its own Arrange All). Returns the plate afterwards.",
      "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False}}, arrange_plate),
    ({"name": "clear_plate",
      "description": "Remove every object from Cura's build plate (one step the user can undo with Ctrl+Z).",
      "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False}}, clear_plate),
    ({"name": "remove_objects",
      "description": "Remove the named objects from the build plate (names as get_scene reports them; undoable "
                     "with Ctrl+Z). If several objects share a name, all of them are removed.",
      "inputSchema": {"type": "object", "properties": {
          "names": {"type": "array", "items": {"type": "string"}}},
          "required": ["names"], "additionalProperties": False}}, remove_objects),
    ({"name": "calibration_tower",
      "description": "Make a calibration tower of labelled bands (bottom band first) and load it onto the plate: "
                     "temperature (°C), flow (%), speed (%), fan (%) or pressure_advance (Klipper). When it's sent "
                     "with send_to_printer, each band gets its own value. Typical PLA temperature tower: "
                     "[220, 215, 210, 205, 200, 195]. Afterwards tell the user what to look for in each band.",
      "inputSchema": {"type": "object", "properties": {
          "kind": {"type": "string", "enum": ["temperature", "flow", "speed", "fan", "pressure_advance"]},
          "values": {"type": "array", "items": {"type": "number"}, "description": "2-12 values, bottom first"},
          "band_height_mm": {"type": "number", "description": "Default 8"}},
          "required": ["kind", "values"], "additionalProperties": False}}, calibration_tower),
    ({"name": "list_changes",
      "description": "Everything changed from the active profile: unsaved overrides (whole print and per extruder, "
                     "with the profile's own value), objects with their own settings, and regions.",
      "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False}}, list_changes),
    ({"name": "list_profiles",
      "description": "The active printer's built-in quality profiles and the user's custom profiles, and which is active.",
      "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False}}, list_profiles),
    ({"name": "save_profile",
      "description": "Save the active profile plus all unsaved overrides as a new custom Cura profile with this name "
                     "and make it active (Cura's 'Create profile from current settings').",
      "inputSchema": {"type": "object", "properties": {"name": {"type": "string"}},
                      "required": ["name"], "additionalProperties": False}}, save_profile),
    ({"name": "use_profile",
      "description": "Switch the active printer to a built-in or custom profile by name (unsaved overrides stay).",
      "inputSchema": {"type": "object", "properties": {"name": {"type": "string"}},
                      "required": ["name"], "additionalProperties": False}}, use_profile),
    ({"name": "set_object_settings",
      "description": "Settings for one object only (Cura's Per Model Settings), e.g. more walls or infill, or a "
                     "different layer height for one part. Only settings Cura allows per object are accepted.",
      "inputSchema": {"type": "object", "properties": {
          "name": {"type": "string"}, "which": {"type": "integer", "description": "If several share the name"},
          "changes": {"type": "object", "description": "{setting_key: value}"}},
          "required": ["name", "changes"], "additionalProperties": False}}, set_object_settings),
    ({"name": "clear_object_settings",
      "description": "Remove per-object settings from an object (all, or the given keys).",
      "inputSchema": {"type": "object", "properties": {
          "name": {"type": "string"}, "which": {"type": "integer"},
          "keys": {"type": "array", "items": {"type": "string"}}},
          "required": ["name"], "additionalProperties": False}}, clear_object_settings),
    ({"name": "add_region",
      "description": "Add a box region attached to a model: support_blocker (no support inside), support_enforcer "
                     "(support here even if not needed), modifier (different settings inside, e.g. "
                     "{infill_sparse_density: 80} around screw holes), or cutting (cuts the model). Give its centre "
                     "and size in mm in the printer frame (x right, y back, z up from the plate). It moves with the "
                     "model; remove it with remove_objects or Ctrl+Z.",
      "inputSchema": {"type": "object", "properties": {
          "kind": {"type": "string", "enum": ["support_blocker", "support_enforcer", "modifier", "cutting"]},
          "attach_to": {"type": "string", "description": "Model name from get_scene"},
          "which": {"type": "integer"},
          "center_mm": {"type": "object", "properties": {"x": {"type": "number"}, "y": {"type": "number"},
                                                         "z": {"type": "number"}}, "required": ["x", "y", "z"]},
          "size_mm": {"type": "object", "properties": {"x": {"type": "number"}, "y": {"type": "number"},
                                                       "z": {"type": "number"}}, "required": ["x", "y", "z"]},
          "settings": {"type": "object", "description": "For a modifier: {setting_key: value} inside the box"},
          "label": {"type": "string"}},
          "required": ["kind", "attach_to", "center_mm", "size_mm"], "additionalProperties": False}}, add_region),
    ({"name": "get_machine_gcode",
      "description": "The active printer's start and end G-code (Machine Settings) and G-code flavor.",
      "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False}}, get_machine_gcode),
    ({"name": "change_machine_gcode",
      "description": "Replace the active printer's start or end G-code. The user sees a before/after diff and must "
                     "approve; the old text is backed up. Give the complete new G-code, keeping Cura's {placeholders}.",
      "inputSchema": {"type": "object", "properties": {
          "which": {"type": "string", "enum": ["start", "end"]},
          "new_gcode": {"type": "string"},
          "reason": {"type": "string", "description": "What changes and why, shown to the user"}},
          "required": ["which", "new_gcode", "reason"], "additionalProperties": False}}, change_machine_gcode),
    ({"name": "set_settings",
      "description": "Change print settings on the active printer, as if the user typed them into Cura's print settings "
                     "panel. Per-extruder settings go to the given extruder (default 0, or 'all'); global ones to the "
                     "printer. Values outside Cura's hard limits are refused; outside its recommended range they are "
                     "applied with a warning. Plain values only (no '=' formulas); machine_* settings are not allowed. "
                     "Returns old and new value per setting. Each call can be undone with undo_settings_change.",
      "inputSchema": {"type": "object", "properties": {
          "changes": {"type": "object", "description": "{setting_key: value}, e.g. {\"infill_sparse_density\": 20, "
                                                         "\"adhesion_type\": \"skirt\", \"support_enable\": true}"},
          "extruder": {"description": "Extruder position for per-extruder settings, or 'all' (default 0)",
                       "anyOf": [{"type": "integer"}, {"type": "string", "enum": ["all"]}]}},
          "required": ["changes"], "additionalProperties": False}}, set_settings),
    ({"name": "reset_settings",
      "description": "Remove overrides so settings go back to the profile's values (Cura's reset arrow). Give keys, or "
                     "['*'] for every override on the active printer. Can be undone with undo_settings_change.",
      "inputSchema": {"type": "object", "properties": {
          "keys": {"type": "array", "items": {"type": "string"}},
          "extruder": {"description": "Only this extruder (plus global), or 'all' (default)",
                       "anyOf": [{"type": "integer"}, {"type": "string", "enum": ["all"]}]}},
          "required": ["keys"], "additionalProperties": False}}, reset_settings),
    ({"name": "undo_settings_change",
      "description": "Undo the most recent set_settings or reset_settings call (repeatable, this Cura session only).",
      "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False}}, undo_settings_change),
    ({"name": "compare_slices",
      "description": "Slice the plate with up to 6 variants of setting changes (plus the current settings) and "
                     "compare print time, filament and cost. The settings are put back afterwards; use set_settings "
                     "to keep the chosen variant. Each slice takes as long as a normal slice.",
      "inputSchema": {"type": "object", "properties": {
          "variants": {"type": "array", "items": {"type": "object", "properties": {
              "label": {"type": "string"}, "changes": {"type": "object"},
              "extruder": {"anyOf": [{"type": "integer"}, {"type": "string", "enum": ["all"]}]}},
              "required": ["label", "changes"]}},
          "include_current": {"type": "boolean", "description": "Also slice the current settings (default true)"}},
          "required": ["variants"], "additionalProperties": False}}, compare_slices),
    ({"name": "find_models",
      "description": "Search for model files Cura can open whose file name contains all the given words, newest "
                     "first. Without a folder it searches the user's default model folders (set in the panel's "
                     "settings). Use it to turn a name like 'shell stand' into a file path.",
      "inputSchema": {"type": "object", "properties": {
          "folder": {"type": "string", "description": "A specific folder to search instead of the defaults"},
          "name": {"type": "string", "description": "Words that must appear in the file name (empty = list all)"},
          "limit": {"type": "integer", "description": "Max matches (default 30)"}},
          "additionalProperties": False}}, find_models),
    ({"name": "build_design",
      "description": "Design a part: save OpenSCAD source as <name>.scad in the designs folder, render it to "
                     "<name>.stl with OpenSCAD 2021.01 and load it onto Cura's plate. Building the same name again "
                     "replaces the previous build on the plate in the same place. Units are mm; the part's bottom "
                     "should sit on z=0. Put the main sizes at the top, one per line, as OpenSCAD Customizer "
                     "parameters `name = value; // [min:step:max] Label`: the user gets a slider for each. Returns OpenSCAD's ERROR/WARNING/ECHO lines, the build time and the plate.",
      "inputSchema": {"type": "object", "properties": {
          "name": {"type": "string", "description": "Short file-safe name, e.g. 'pipe_bracket_25mm'"},
          "scad": {"type": "string", "description": "Complete OpenSCAD source"},
          "replace": {"type": "boolean", "description": "Replace an earlier build with this name on the plate (default true)"},
          "timeout_s": {"type": "number", "description": "Give up after this many seconds (default 240, max 900)"}},
          "required": ["name", "scad"], "additionalProperties": False}}, build_design),
    ({"name": "read_design",
      "description": "The saved OpenSCAD source of a design, to change it (then build_design with the same name).",
      "inputSchema": {"type": "object", "properties": {"name": {"type": "string"}},
                      "required": ["name"], "additionalProperties": False}}, read_design),
    ({"name": "design_controls",
      "description": "Show a saved design's card with sliders for its sizes in the chat (and put it on the plate if "
                     "it isn't there). Use when the user wants to adjust an existing design.",
      "inputSchema": {"type": "object", "properties": {"name": {"type": "string"}},
                      "required": ["name"], "additionalProperties": False}}, design_controls),
    ({"name": "list_designs",
      "description": "Designs saved in the designs folder, newest first.",
      "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False}}, list_designs),
    ({"name": "open_model",
      "description": "Load a model file onto Cura's build plate (added to what is already there; .3mf projects load as "
                     "models only, never replacing the printer or profile). Returns the plate afterwards.",
      "inputSchema": {"type": "object", "properties": {
          "path": {"type": "string", "description": "Full path of the file"},
          "timeout_s": {"type": "number", "description": "Wait this long for loading (default 120)"}},
          "required": ["path"], "additionalProperties": False}}, open_model),
    ({"name": "search_marketplace",
      "description": "Search the Cura Marketplace for plugins (read-only): name, version, author, whether UltiMaker "
                     "verified it, downloads, last update, description, and the installed version if any.",
      "inputSchema": {"type": "object", "properties": {
          "query": {"type": "string"}, "limit": {"type": "integer", "description": "Max results (default 10, max 25)"}},
          "required": ["query"], "additionalProperties": False}}, search_marketplace),
    ({"name": "install_plugin",
      "description": "Ask the user to install a Marketplace plugin. Downloads it, checks its checksum, then shows the "
                     "user an approval card with the details and licence and waits for Install or Decline (up to "
                     "10 minutes). Only the user's click installs it; Cura loads it after a restart.",
      "inputSchema": {"type": "object", "properties": {
          "package_id": {"type": "string", "description": "From search_marketplace"},
          "reason": {"type": "string", "description": "One sentence on why it's needed, shown to the user"}},
          "required": ["package_id", "reason"], "additionalProperties": False}}, install_plugin),
    ({"name": "restart_cura",
      "description": "Ask the user to restart Cura (e.g. so a newly installed plugin loads). Shows a card with "
                     "Restart now / Not now. If approved, Cura closes when your reply ends and reopens by itself with "
                     "the plate's model files reloaded (positions are re-arranged) and this conversation resumable.",
      "inputSchema": {"type": "object", "properties": {
          "reason": {"type": "string", "description": "One sentence shown to the user"}},
          "required": ["reason"], "additionalProperties": False}}, restart_cura),
    ({"name": "send_to_printer",
      "description": "Slice the plate on the active printer and upload the G-code to it, through Moonraker (Klipper) or "
                     "OctoPrint, whichever Cura's connection plugins have it on. "
                     "With start=true (default) the user first gets a Start print / Don't print card showing time, "
                     "filament and temperatures; nothing is sent unless they approve. start=false only uploads the "
                     "file (no card). Refuses to start while the printer is printing or paused.",
      "inputSchema": {"type": "object", "properties": {
          "start": {"type": "boolean"}, "file_name": {"type": "string", "description": "Without .gcode; default the job name"}},
          "additionalProperties": False}}, send_to_printer),
    ({"name": "print_control",
      "description": "Pause, resume or cancel the print on a printer. The user approves each in the chat first.",
      "inputSchema": {"type": "object", "properties": {
          "printer": {"type": "string", "description": "Part of the printer's Cura name or host name"},
          "action": {"type": "string", "enum": ["pause", "resume", "cancel"]},
          "reason": {"type": "string"}},
          "required": ["printer", "action"], "additionalProperties": False}}, print_control),
    ({"name": "switch_printer",
      "description": "Make another printer set up in Cura the active one (e.g. to slice for a printer with a bigger "
                     "nozzle). The plate stays; settings follow that printer's profile.",
      "inputSchema": {"type": "object", "properties": {"printer": {"type": "string"}},
                      "required": ["printer"], "additionalProperties": False}}, switch_printer),
    ({"name": "printer_status",
      "description": "Live status of the real printers connected in Cura through Moonraker (Klipper) or OctoPrint "
                     "(read-only): connection and firmware state, print state (standby / printing / paused / "
                     "complete / cancelled / error / offline), whether it's ready for a new print, file, "
                     "progress, layer (Klipper), time printing and estimated time left, temperatures. Optionally one printer, matched "
                     "by part of its Cura name or host name.",
      "inputSchema": {"type": "object", "properties": {
          "printer": {"type": "string", "description": "Part of the printer's Cura name or host name; empty = all"}},
          "additionalProperties": False}}, printer_status),
    ({"name": "moonraker",
      "description": "Call any Moonraker endpoint on a Klipper printer connected in Cura (Moonraker's HTTP API, "
                     "https://moonraker.readthedocs.io/en/latest/web_api/). GET reads without asking. Anything that "
                     "does something (POST, DELETE, and G-code, printing, restarts, emergency stop, reboot, "
                     "shutdown) is shown to the user on a Send / Don't send card first. Useful reads: "
                     "/printer/info, /server/info, /machine/system_info, /machine/proc_stats, /printer/objects/list, "
                     "/printer/objects/query (params: object name -> comma-separated fields, or null for all, e.g. "
                     "{\"toolhead\": null, \"extruder\": \"temperature,target,pressure_advance\", "
                     "\"configfile\": \"settings\"}), /printer/gcode/help (every command and macro), "
                     "/server/gcode_store {count} (console), /server/temperature_store, /server/files/list "
                     "{root: gcodes|config}, /server/files/metadata {filename}, /server/files/gcodes/<path> or "
                     "/server/files/config/printer.cfg (a file's text), /server/history/list, "
                     "/server/history/totals, /server/job_queue/status, /machine/update/status, "
                     "/machine/device_power/devices, /server/database/list, /printer/query_endstops/status. "
                     "Actions: POST /printer/gcode/script {script} (any G-code or macro: homing, moving, "
                     "temperatures, PID/input-shaper/bed-mesh calibration, SAVE_CONFIG ...), POST "
                     "/printer/print/start {filename}, pause/resume/cancel, /printer/emergency_stop, "
                     "/printer/restart, /printer/firmware_restart, /server/files/move|copy|directory, DELETE "
                     "/server/files/gcodes/<path>, /server/job_queue/job, /machine/device_power/device {device, "
                     "action}, /machine/update/upgrade {name}, /machine/services/restart {service}. Uploading "
                     "G-code from Cura is send_to_printer. /access (sign-in, API keys) is refused.",
      "inputSchema": {"type": "object", "properties": {
          "printer": {"type": "string", "description": "Part of the printer's Cura name or host name; empty = active"},
          "method": {"type": "string", "enum": ["GET", "POST", "DELETE"]},
          "path": {"type": "string", "description": "e.g. /printer/objects/query"},
          "params": {"type": "object", "description": "Query arguments; null or \"\" for a bare key"},
          "body": {"type": "object", "description": "JSON body for POST endpoints that take one"},
          "reason": {"type": "string", "description": "One sentence shown on the card for actions"},
          "timeout_s": {"type": "number", "description": "Default 60; longer for slow G-code such as calibration"}},
          "required": ["path"], "additionalProperties": False}}, moonraker),
    ({"name": "octoprint",
      "description": "Call any OctoPrint endpoint on a printer connected in Cura through OctoPrint (OctoPrint's REST "
                     "API, https://docs.octoprint.org/en/master/api/, and its plugins' APIs). GET reads without "
                     "asking. Anything that does something (POST, PUT, PATCH, DELETE: G-code, moves, temperatures, "
                     "starting/cancelling, connecting, restarts, reboot, updates, plugin changes) is shown to the user "
                     "on a Send / Don't send card first. Useful reads: /api/version, /api/server, /api/connection, "
                     "/api/printer (state, temperatures, SD), /api/job, /api/files {recursive: true}, "
                     "/api/files/local/<path>, /downloads/files/local/<path> (a file's G-code), /api/printerprofiles, "
                     "/api/settings (keys hidden), /api/system/commands, /api/timelapse, /api/logs, "
                     "/plugin/pluginmanager/plugins, /api/plugin/<id> (a plugin's own API). Actions: POST "
                     "/api/printer/command {commands: [...]} (any G-code), /api/printer/printhead {command: jog|home, "
                     "...}, /api/printer/tool {command: target|extrude|select, ...}, /api/printer/bed {command: "
                     "target, target}, /api/job {command: start|cancel|restart|pause, action: pause|resume|toggle}, "
                     "/api/files/local/<path> {command: select|copy|move, print}, /api/connection {command: "
                     "connect|disconnect}, DELETE /api/files/local/<path>, /api/system/commands/core/"
                     "<restart|reboot|shutdown>, /api/plugin/<id> {command, ...}. Uploading G-code from Cura is "
                     "send_to_printer. Sign-in, users and API keys are refused; key-like fields in replies are hidden.",
      "inputSchema": {"type": "object", "properties": {
          "printer": {"type": "string", "description": "Part of the printer's Cura name or host name; empty = active"},
          "method": {"type": "string", "enum": ["GET", "POST", "PUT", "PATCH", "DELETE"]},
          "path": {"type": "string", "description": "e.g. /api/printer"},
          "params": {"type": "object", "description": "Query arguments"},
          "body": {"type": "object", "description": "JSON body; most OctoPrint actions take one"},
          "reason": {"type": "string", "description": "One sentence shown on the card for actions"},
          "timeout_s": {"type": "number", "description": "Default 60"}},
          "required": ["path"], "additionalProperties": False}}, octoprint),
    ({"name": "show_layer",
      "description": "Open Cura's Preview and move the layer slider to a layer (numbered from 1, as on the slider) "
                     "or to the layer at a height in mm; slices first if needed. from_layer sets the slider's bottom "
                     "to show a band of layers. Returns the layer's top Z and thickness and the layer count. With "
                     "look=true also returns a picture of the view (current camera, or views) so you can see it.",
      "inputSchema": {"type": "object", "properties": {
          "layer": {"type": "integer"}, "height_mm": {"type": "number"},
          "from_layer": {"type": "integer", "description": "Bottom of the shown range (default 1)"},
          "look": {"type": "boolean"},
          "views": {"type": "array", "items": {"type": "string",
                                               "enum": ["current", "iso", "front", "top", "left", "right"]}}},
          "additionalProperties": False}}, show_layer),
    ({"name": "get_post_processing",
      "description": "Cura's Post Processing scripts (Extensions > Post Processing > Modify G-Code) for the active "
                     "printer: the active scripts in run order with their settings, and every script available "
                     "(Pause at Height, Filament Change, Change at Z / Tweak at Z, Time Lapse, Insert at Layer "
                     "Change, Search and Replace, Display Progress on LCD, ...). Give script to also get that script's "
                     "settings (key, type, default, options, limits, when it's shown) before adding or changing it.",
      "inputSchema": {"type": "object", "properties": {
          "script": {"type": "string", "description": "Script key or name, e.g. 'PauseAtHeight'"}},
          "additionalProperties": False}}, get_post_processing),
    ({"name": "set_post_processing",
      "description": "Change the active printer's Post Processing scripts: add a script with settings, change an "
                     "active script's settings, remove or move one (index from get_post_processing), or clear all. "
                     "They're stored with the printer and run in order every time its G-code is written: saved in "
                     "Cura, sent with send_to_printer (listed on the Start print card) or printed from Cura.",
      "inputSchema": {"type": "object", "properties": {
          "action": {"type": "string", "enum": ["add", "change", "remove", "move", "clear"]},
          "script": {"type": "string", "description": "For add: script key or name"},
          "index": {"type": "integer", "description": "For change / remove / move: position in the active list"},
          "to_index": {"type": "integer", "description": "For move"},
          "settings": {"type": "object", "description": "For add / change: {setting key: value}; unset keys keep "
                                                         "the script's defaults"}},
          "required": ["action"], "additionalProperties": False}}, set_post_processing),
    ({"name": "list_plugins",
      "description": "The plugins installed in Cura (not the bundled ones, except Post Processing): version, whether "
                     "active, their Extensions-menu items, the settings they add with current values (change those "
                     "with set_settings, e.g. arcwelder_enable, klipper_pressure_advance_enable), and whether they "
                     "change the G-code when it's written. Also says what is applied to the G-code on write now and "
                     "whether automatic slicing is on.",
      "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False}}, list_plugins),
    ({"name": "open_plugin_window",
      "description": "Open an installed plugin's window from its Extensions-menu item (e.g. HellaFusion, or Post "
                     "Processing's 'Modify G-Code') for the user to work in. You can't see or operate the window.",
      "inputSchema": {"type": "object", "properties": {
          "plugin": {"type": "string", "description": "Plugin id or name from list_plugins"},
          "menu_item": {"type": "string", "description": "One of its menu_items; optional when it has only one"}},
          "required": ["plugin"], "additionalProperties": False}}, open_plugin_window),
    ({"name": "auto_slicing",
      "description": "Read or switch Cura's automatic slicing (re-slice after every change; the Pause Backend "
                     "plugin's button is the same switch). Turning it off helps with big models while many changes "
                     "are made; slice_and_report and send_to_printer still slice when called.",
      "inputSchema": {"type": "object", "properties": {"enabled": {"type": "boolean", "description": "Omit to read"}},
                      "additionalProperties": False}}, auto_slicing),
    ({"name": "add_tabs",
      "description": "Add anti-warping tabs (mouse ears): thin discs at the sharp corners of a model's outer "
                     "(convex) footprint on the plate, where corners lift; for inner corners or the ends of an L's "
                     "arms give positions_mm. Attached to the model (they move and go with it), printed with "
                     "its first layers, trimmed off afterwards. A built-in alternative to a brim around the whole part "
                     "and to the Tab+ AntiWarping plugin. Undo with Ctrl+Z or remove_objects.",
      "inputSchema": {"type": "object", "properties": {
          "name": {"type": "string", "description": "The model's name from get_scene"},
          "which": {"type": "integer", "description": "When several objects share the name"},
          "diameter_mm": {"type": "number", "description": "Default 10 (3-40); bigger holds better"},
          "height_mm": {"type": "number", "description": "Default two layers (first layer + one)"},
          "max_corner_deg": {"type": "number", "description": "Corners sharper than this get a tab (default 130)"},
          "positions_mm": {"type": "array", "description": "Tab centres instead of automatic corners (printer "
                                                           "frame, plate centre = 0)",
                           "items": {"type": "object", "properties": {"x": {"type": "number"}, "y": {"type": "number"}},
                                     "required": ["x", "y"]}}},
          "required": ["name"], "additionalProperties": False}}, add_tabs),
]

TOOL_DEFS = [t for t, _ in TOOLS]
_IMPL = {t["name"]: fn for t, fn in TOOLS}


def call_tool(name: str, arguments: Dict[str, Any]) -> Any:
    if name not in _IMPL:
        raise KeyError(f"unknown tool {name}")
    if name in compat.disabled_tools:
        raise RuntimeError(compat.disabled_tools[name])
    return _IMPL[name](arguments)
