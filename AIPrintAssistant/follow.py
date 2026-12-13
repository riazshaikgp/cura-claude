"""Follow print progress: keep Cura's Preview layer slider on the layer the active printer is printing.

It follows only while the plate matches the print: the same objects (by name, as Klipper's exclude_object lists them,
or the file name when the file has no object list) at the same size (each object's footprint and the print's height).
The layer is the sliced layer containing the printer's current Z (Klipper's own layer counter is usually empty for
Cura files). A worker thread polls Moonraker every few seconds; Cura's scene and slider are only touched on the main
thread (through cura_tools.on_main).

Following stops by itself when the print ends, the plate or the active printer changes, the user moves the slider or
leaves Preview, or the printer can't be reached for a while.
"""
import re
import threading
import urllib.parse
from typing import Any, Callable, Dict, List, Optional, Tuple

from . import cura_tools as t

POLL_S = 3.0
QUERY = ("/printer/objects/query?print_stats=state,filename&exclude_object=objects"
         "&gcode_move=gcode_position&webhooks=state")


def _norm(name: str) -> str:
    """Names as Klipper's exclude_object writes them: upper case, anything else than letters and digits as '_'."""
    return re.sub(r"[^A-Z0-9]+", "_", str(name).upper()).strip("_")


def _plate_models() -> List[Dict[str, Any]]:
    """Main thread: the printable models on the plate with their size (regions like support blockers left out)."""
    out = []
    for node in t._objects():
        if t._node_kind(node) != "model" or node.callDecoration("isGroup"):
            continue
        box = t._box(node)
        if box:
            out.append({"name": node.getName(), "x": box["size_mm"]["x"], "y": box["size_mm"]["y"],
                        "top": box["z"][1]})
    return out


def _close(a: float, b: float, abs_tol: float, rel_tol: float) -> bool:
    return abs(a - b) <= max(abs_tol, rel_tol * max(abs(a), abs(b)))


def match(models: List[Dict[str, Any]], objects: List[Dict[str, Any]], file_name: str,
          object_height: Optional[float]) -> Tuple[bool, str]:
    """Is the print (its objects, file name and height) the plate's models at the same size? (ok, reason)"""
    if not models:
        return False, "there's no model on the plate"
    if objects:
        want = sorted(_norm(o.get("name", "")) for o in objects)
        have = sorted(_norm(m["name"]) for m in models)
        if want != have:
            return False, ("the plate has " + ", ".join(m["name"] for m in models) + "; the printer is printing "
                           + ", ".join(o.get("name", "?") for o in objects))
        by_name = {_norm(m["name"]): m for m in models}
        for o in objects:
            poly = o.get("polygon") or []
            if len(poly) < 3:
                continue
            xs, ys = [p[0] for p in poly], [p[1] for p in poly]
            w, d = max(xs) - min(xs), max(ys) - min(ys)
            m = by_name[_norm(o["name"])]
            same = (_close(w, m["x"], 1.5, 0.03) and _close(d, m["y"], 1.5, 0.03)) or \
                   (_close(w, m["y"], 1.5, 0.03) and _close(d, m["x"], 1.5, 0.03))  # turned 90° on the plate
            if not same:
                return False, (f"{m['name']} is {m['x']:.1f} × {m['y']:.1f} mm on the plate but "
                               f"{w:.1f} × {d:.1f} mm in the print (different scale)")
    else:
        stem = _norm(file_name.rsplit(".", 1)[0])
        missing = [m["name"] for m in models if _norm(m["name"].rsplit(".", 1)[0]) not in stem]
        if missing:
            return False, f"the print file {file_name} doesn't name {', '.join(missing)} (and lists no objects)"
    if object_height:
        top = max(m["top"] for m in models)
        if not _close(top, object_height, 0.6, 0.02):
            return False, (f"the plate is {top:.1f} mm tall but the print is {object_height:.1f} mm "
                           "(different scale or orientation)")
    return True, "same objects at the same size"


def layer_for_z(heights: List[float], z: float) -> int:
    """The 1-based layer whose top is the first at or above z (the last layer above the print's top)."""
    for i, h in enumerate(heights, start=1):
        if h >= z - 0.01:
            return i
    return len(heights)


class Follower:
    def __init__(self, on_status: Callable[[bool, str], None]):
        self._on_status = on_status  # called from the worker thread: (following, status line)
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self) -> None:
        if self.running:
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="AIPrintAssistantFollow", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def _status(self, following: bool, text: str) -> None:
        try:
            self._on_status(following, text)
        except Exception:
            pass

    def _query(self, cfg) -> Dict[str, Any]:
        return t._moonraker_get(cfg["url"] + QUERY, cfg["api_key"])["result"]["status"]

    def _run(self) -> None:
        reason = ""
        try:
            reason = self._follow()
        except Exception as e:
            reason = f"stopped: {e}"
        finally:
            self._status(False, reason)

    def _follow(self) -> str:
        printer, cfg = t._pick_printer("")
        self._status(True, f"Checking {printer}…")
        st = self._query(cfg)
        state = st.get("print_stats", {}).get("state")
        if state not in ("printing", "paused"):
            return f"{printer} isn't printing ({state or 'unknown'})"
        file_name = st["print_stats"].get("filename") or ""
        meta = t._moonraker_get(cfg["url"] + "/server/files/metadata?filename=" + urllib.parse.quote(file_name),
                                cfg["api_key"]).get("result", {})
        objects = (st.get("exclude_object") or {}).get("objects") or []
        ok, why = match(t.on_main(_plate_models), objects, file_name, meta.get("object_height"))
        if not ok:
            return "Not following: " + why
        z = float(st["gcode_move"]["gcode_position"][2])
        t.show_layer({"layer": 1})  # slices if needed, opens Preview and waits for the layer view
        heights = t.on_main(t._layer_heights)
        view = t.on_main(lambda: t._app().getController().getView("SimulationView"))

        def first_move(n=layer_for_z(heights, z)):
            view.setLayer(n - 1)
            return view.getCurrentLayer() + 1
        last_set, recent, failures = t.on_main(first_move), [z], 0
        plate = t.on_main(_plate_models)
        self._status(True, f"Following {printer}: layer {last_set} of {len(heights)} ({z:.2f} mm)")
        while not self._stop.wait(POLL_S):
            try:
                st = self._query(cfg)
                failures = 0
            except Exception:
                failures += 1
                if failures >= 5:
                    return f"stopped: {printer} hasn't answered for {failures * POLL_S:.0f} s"
                continue
            ps = st.get("print_stats", {})
            if ps.get("filename") != file_name or ps.get("state") not in ("printing", "paused"):
                return f"stopped: the print on {printer} ended ({ps.get('state')})"

            def check_cura():
                stage = t._app().getController().getActiveStage()
                if stage is None or stage.getPluginId() != "PreviewStage":
                    return "you left Preview"
                if t._stacks()[0].getName() != printer:
                    return "the active printer changed"
                if _plate_models() != plate:
                    return "the plate changed"
                if view.getCurrentLayer() + 1 != last_set:
                    return "you moved the layer slider"
                return ""
            why = t.on_main(check_cura)
            if why:
                return "stopped: " + why
            z = float(st["gcode_move"]["gcode_position"][2])
            recent = (recent + [z])[-2:]
            layer = layer_for_z(heights, min(recent))  # the lower of two readings skips a Z-hop
            if layer != last_set:
                def move(n=layer):
                    view.setLayer(n - 1)
                    return view.getCurrentLayer() + 1
                last_set = t.on_main(move)
            paused = " (paused)" if ps.get("state") == "paused" else ""
            self._status(True, f"Following {printer}: layer {last_set} of {len(heights)} ({z:.2f} mm){paused}")
        return "Stopped following"
