"""Follow print progress: keep Cura's Preview layer slider on the layer the active printer is printing.

It follows only while the plate matches the print: the same objects (by name, as Klipper's exclude_object lists them
or, for OctoPrint, as Cura's ;MESH: sections in the print file name them; the file name when there's no object list)
at the same size (each object's footprint and the print's height). The layer is the sliced layer containing the
printer's current Z: the toolhead's Z from Moonraker, or for OctoPrint the height of the layer at its position in the
file. A worker thread polls the printer every few seconds (printers.py); Cura's scene and slider are only touched on
the main thread (through cura_tools.on_main).

Following stops by itself when the print ends, the plate or the active printer changes, the user moves the slider or
leaves Preview, or the printer can't be reached for a while.
"""
import re
import threading
from typing import Any, Callable, Dict, List, Optional, Tuple

from . import cura_tools as t

POLL_S = 3.0
BUSY = ("printing", "paused")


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

    def _run(self) -> None:
        reason = ""
        try:
            reason = self._follow()
        except Exception as e:
            reason = f"stopped: {e}"
        finally:
            self._status(False, reason)

    def _follow(self) -> str:
        if t.compat.FOLLOW in t.compat.disabled_tools:
            return t.compat.disabled_tools[t.compat.FOLLOW]
        name, printer = t._pick_printer("")
        self._status(True, f"Checking {name}…")
        job = printer.follow_job()  # OctoPrint: downloads and reads the print file once
        if job["state"] not in BUSY:
            return f"{name} isn't printing ({job['state'] or 'unknown'})"
        file_name = job["file"]
        ok, why = match(t.on_main(_plate_models), job["objects"], file_name, job["height"])
        if not ok:
            return "Not following: " + why
        pos = printer.follow_position()
        if pos.get("z") is None:
            return f"Not following: {name} doesn't report where the print is"
        z = float(pos["z"])
        t.show_layer({"layer": 1})  # slices if needed, opens Preview and waits for the layer view
        heights = t.on_main(t._layer_heights)
        view = t.on_main(lambda: t._app().getController().getView("SimulationView"))

        def first_move(n=layer_for_z(heights, z)):
            view.setLayer(n - 1)
            return view.getCurrentLayer() + 1
        last_set, recent, failures = t.on_main(first_move), [z], 0
        plate = t.on_main(_plate_models)
        self._status(True, f"Following {name}: layer {last_set} of {len(heights)} ({z:.2f} mm)")
        while not self._stop.wait(POLL_S):
            try:
                pos = printer.follow_position()
                failures = 0
            except Exception:
                failures += 1
                if failures >= 5:
                    return f"stopped: {name} hasn't answered for {failures * POLL_S:.0f} s"
                continue
            if pos.get("file") != file_name or pos.get("state") not in BUSY:
                return f"stopped: the print on {name} ended ({pos.get('state')})"

            def check_cura():
                stage = t._app().getController().getActiveStage()
                if stage is None or stage.getPluginId() != "PreviewStage":
                    return "you left Preview"
                if t._stacks()[0].getName() != name:
                    return "the active printer changed"
                if _plate_models() != plate:
                    return "the plate changed"
                if view.getCurrentLayer() + 1 != last_set:
                    return "you moved the layer slider"
                return ""
            why = t.on_main(check_cura)
            if why:
                return "stopped: " + why
            if pos.get("z") is None:
                continue
            z = float(pos["z"])
            recent = (recent + [z])[-2:]
            layer = layer_for_z(heights, min(recent))  # the lower of two readings skips a Z-hop
            if layer != last_set:
                def move(n=layer):
                    view.setLayer(n - 1)
                    return view.getCurrentLayer() + 1
                last_set = t.on_main(move)
            paused = " (paused)" if pos.get("state") == "paused" else ""
            self._status(True, f"Following {name}: layer {last_set} of {len(heights)} ({z:.2f} mm){paused}")
        return "Stopped following"
