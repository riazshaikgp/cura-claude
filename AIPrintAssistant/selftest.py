"""Self-test: run every Cura tool once against a small test part, then clean up.

Runs on a worker thread (the tools hand their Cura work to the main thread themselves). It adds a test part and a
support blocker to the plate and removes them again, changes one setting and undoes it, and leaves the user's own
objects and settings as they were. Read-only checks: printer status (Moonraker) and the Marketplace search.
"""
import json
import os
import subprocess
import time
from typing import Callable, List, Optional

from . import cura_tools as t
from . import follow
from . import settings as plugin_settings

TEST_NAME = "print_assistant_selftest"
# A "T": a stem with a wider plate on top. As built the plate overhangs, so the best orientation is upside down.
TEST_SCAD = """// AI Print Assistant self-test part (deleted after the test)
size = 20; // [10:1:40] Size
difference() {
    union() {
        translate([size / 4, size / 4, 0]) cube([size / 2, size / 2, 8]);
        translate([0, 0, 8]) cube([size, size, 3]);
    }
    translate([size / 2, size / 2, -1]) cylinder(d = 4, h = 14, $fn = 32);
}
"""


def run(report: Callable[[str], None], claude_exe: Optional[str] = None, mcp_url: str = "", mcp_token: str = "",
        workdir: str = "") -> List[str]:
    """report(line) is called after each step. Returns all lines. Lines start with ✓ (passed), ! (warning) or ✗."""
    lines: List[str] = []

    def step(label: str, fn, warn_only: bool = False):
        started = time.time()
        try:
            detail = fn() or ""
            line = f"✓ {label}" + (f": {detail}" if detail else "") + f" ({time.time() - started:.1f} s)"
        except Exception as e:
            line = ("! " if warn_only else "✗ ") + f"{label}: {str(e)[:200]}"
        lines.append(line)
        report(line)
        return line.startswith("✓")

    before_objects = sorted(n["name"] for n in t.get_scene({})["objects"])
    before_changes = json.dumps(t.list_changes({})["unsaved_overrides"], sort_keys=True, default=str)
    before_scripts = json.dumps(t.get_post_processing({})["active"], sort_keys=True, default=str)
    try:
        step("Cura compatibility", lambda: _compat(), warn_only=True)
        step("Printer and profile", lambda: t.get_printer({})["active_printer"])
        step("Plate", lambda: f"{t.get_scene({})['object_count']} object(s)")
        step("Read settings", lambda: f"layer height {t.get_settings({'keys': ['layer_height']})['layer_height']['value']} mm")
        step("Search settings", lambda: f"{len(t.search_settings({'query': 'infill'})['matches'])} matches for 'infill'")
        step("Changes summary", lambda: f"{len(t.list_changes({})['unsaved_overrides'])} unsaved override(s)")
        step("Profiles", lambda: f"active: {t.list_profiles({})['active']}")
        step("Printers (Moonraker / OctoPrint)", lambda: ", ".join(
            f"{n}: {p.get('state') if p.get('reachable') else 'unreachable'}"
            for n, p in t.printer_status({})["printers"].items()), warn_only=True)
        step("Marketplace search", lambda: f"{len(t.search_marketplace({'query': 'arc', 'limit': 3})['results'])} results",
             warn_only=True)
        step("Model folders", lambda: f"{len(t.find_models({'name': ''})['matches'])} model(s) found")
        if plugin_settings.openscad_path():
            built = step("OpenSCAD build and load", lambda: (
                lambda r: f"{r['build_seconds']} s, {len(r.get('_images', []))} preview(s), sliders: {r['parameters']}")(
                t.build_design({"name": TEST_NAME, "scad": TEST_SCAD, "quiet": True})))
        else:
            built = False
            lines.append("! OpenSCAD: not set up, design tools skipped")
            report(lines[-1])
        if built:
            part = TEST_NAME + ".stl"
            step("Rotate and move", lambda: (lambda r: ", ".join(r["changed"]))(
                t.transform_object({"name": part, "rotate_deg": {"z": 45}, "move_by": {"x": 5}})))
            step("Per-object setting", lambda: (
                t.set_object_settings({"name": part, "changes": {"wall_line_count": 3}}),
                "set and cleared" if not t.clear_object_settings({"name": part})["object_overrides_now"] else "not cleared")[1])
            step("Support blocker region", lambda: (lambda r: f"{r['added']} attached to {r['attached_to']}")(
                t.add_region({"kind": "support_blocker", "attach_to": part, "label": "Selftest blocker",
                              "center_mm": {"x": 0, "y": 0, "z": 4}, "size_mm": {"x": 5, "y": 5, "z": 5}})))
            step("Look at the plate", lambda: f"{len(t.view_plate({'views': ['current'], 'quiet': True})['_images'])} picture")
            step("Model check", lambda: (lambda r: f"problems: {', '.join(r['check']['problems'])}; "
                                                   f"thinnest wall {r['check']['wall thickness'].get('min_mm')} mm")(
                t.check_model({"name": part})))
            step("Automatic orientation", lambda: _auto_orient(part))
            step("Anti-warping tabs", lambda: _tabs(part))
            step("Undo this reply (snapshot and restore)", lambda: _snapshot_round_trip(part))
        step("Change a setting and undo", _change_and_undo)
        step("Installed plugins", lambda: ", ".join(p["name"] for p in t.list_plugins({})["plugins"]) or "none")
        step("Post Processing script: add, change, remove", _post_processing_round_trip)
        step("Automatic slicing", lambda: "on" if t.auto_slicing({})["auto_slicing"] else "off")
        step("Follow print: plate against the active printer's print", _follow_check, warn_only=True)
        sliced = step("Slice", _slice, warn_only=True)
        if sliced:
            step("Layer slider", _layer_slider)
        if claude_exe and mcp_url:
            step("Claude round trip (Haiku)", lambda: _claude_round_trip(claude_exe, mcp_url, mcp_token, workdir),
                 warn_only=True)
    finally:
        _clean_up(lines, report)
    after_objects = sorted(n["name"] for n in t.get_scene({})["objects"])
    after_changes = json.dumps(t.list_changes({})["unsaved_overrides"], sort_keys=True, default=str)
    after_scripts = json.dumps(t.get_post_processing({})["active"], sort_keys=True, default=str)
    ok = after_objects == before_objects and after_changes == before_changes and after_scripts == before_scripts
    lines.append(("✓ " if ok else "✗ ") + ("Plate, settings and scripts are as they were" if ok else
                                          "Plate, settings or post-processing scripts differ from before the test: check them"))
    report(lines[-1])
    failed = sum(l.startswith("✗") for l in lines)
    warned = sum(l.startswith("!") for l in lines)
    summary = f"Self-test finished: {len(lines) - failed - warned} passed, {warned} warning(s), {failed} failed."
    lines.append(summary)
    report(summary)
    return lines


def _auto_orient(part: str) -> str:
    r = t.check_model({"name": part, "orient": True, "quiet": True})
    applied = r.get("applied")
    if not isinstance(applied, dict):
        raise RuntimeError(f"expected the T-shaped part to be turned over, got: {applied}")
    before = r["orientation"]["current"]["support_volume_cm3"]
    after = r["orientation"]["best"]["support_volume_cm3"]
    if after >= before:
        raise RuntimeError(f"support didn't go down ({before} → {after} cm³)")
    return f"turned to '{applied['turned to']}', support {before} → {after} cm³, {len(r.get('_images', []))} pictures"


def _slice() -> str:
    # The Post Processing step just before makes Cura re-slice by itself; this must wait for that slice's result.
    r = t.slice_and_report({})
    if not r["print_time_s"]:
        raise RuntimeError("the slice reported 0 s: it returned before Cura finished slicing")
    return f"{r['print_time']}, {r['material_weight_g']} g"


def _layer_slider() -> str:
    """Move the Preview slider to layer 3, then to the layer at 2 mm, then back to the top, and Cura back to Prepare."""
    try:
        r = t.show_layer({"layer": 3})
        if r["layer"] != 3:
            raise RuntimeError(f"the slider is at layer {r['layer']}, not 3")
        by_height = t.show_layer({"height_mm": 2.0})
        if not by_height["layer_top_z_mm"] >= 2.0 > by_height["layer_top_z_mm"] - by_height["layer_thickness_mm"] - 1e-6:
            raise RuntimeError(f"layer {by_height['layer']} ({by_height['layer_top_z_mm']} mm) doesn't contain 2 mm")
        top = t.show_layer({"layer": r["total_layers"]})
    finally:
        t.on_main(lambda: t._app().getController().setActiveStage("PrepareStage"))
    return (f"layer 3 at {r['layer_top_z_mm']} mm, 2 mm is layer {by_height['layer']}, "
            f"top layer {top['layer']} of {top['total_layers']}")


def _compat() -> str:
    if t.compat.problems:
        raise RuntimeError(t.compat.summary())
    return "all features available"


def _follow_check() -> str:
    """Read-only: would "Follow print" follow now? The self-test part is left out of the plate."""
    name, printer = t._pick_printer("")
    job = printer.follow_job()
    if job["state"] not in follow.BUSY:
        return f"{name} isn't printing ({job['state']}); nothing to follow"
    models = [m for m in t.on_main(follow._plate_models) if not m["name"].startswith(TEST_NAME)]
    ok, why = follow.match(models, job["objects"], job["file"], job["height"])
    return f"{name} ({printer.kind}): " + ("would follow: " if ok else "wouldn't follow: ") + why


def _tabs(part: str) -> str:
    r = t.add_tabs({"name": part, "diameter_mm": 8})
    if len(r["added"]) != 4:
        raise RuntimeError(f"expected 4 tabs at the square footprint's corners, got {len(r['added'])}")
    t.remove_objects({"names": r["added"]})
    return f"{len(r['added'])} tabs, {r['height_mm']} mm high, added and removed"


def _post_processing_round_trip() -> str:
    before = len(t.get_post_processing({})["active"])
    added = t.set_post_processing({"action": "add", "script": "PauseAtHeight",
                                   "settings": {"pause_at": "layer_no", "pause_layer": 5}})
    index = len(added["active"]) - 1
    try:
        changed = t.set_post_processing({"action": "change", "index": index, "settings": {"pause_layer": 7}})
        value = changed["active"][index]["settings"].get("pause_layer")
        if int(value) != 7:
            raise RuntimeError(f"pause_layer is {value} after the change, not 7")
        on_write = t.on_main(t._gcode_changes_on_write)
        if not any("Pause" in line for line in on_write):
            raise RuntimeError(f"the print card wouldn't list the script: {on_write}")
    finally:
        t.set_post_processing({"action": "remove", "index": index})
    after = len(t.get_post_processing({})["active"])
    if after != before:
        raise RuntimeError(f"{after} active scripts after removing, was {before}")
    return f"Pause at Height added (layer 5 → 7) and removed; {before} script(s) active before and after"


def _snapshot_round_trip(part: str) -> str:
    def state():
        scene = t.get_scene({})["objects"]
        return (sorted(o["name"] for o in scene), {o["name"]: o["bounds_mm"] for o in scene},
                json.dumps(t.list_changes({})["unsaved_overrides"], sort_keys=True, default=str))
    before = state()
    snap = t.on_main(t.take_snapshot)
    key = "infill_sparse_density"
    value = t.get_settings({"keys": [key]})[key]["value"]
    t.set_settings({"changes": {key: float(value) + 2}})
    t.transform_object({"name": part, "move_by": {"x": 7}})
    t.add_region({"kind": "support_blocker", "attach_to": part, "label": "Selftest blocker 2",
                  "center_mm": {"x": 0, "y": 0, "z": 2}, "size_mm": {"x": 4, "y": 4, "z": 4}})
    if state() == before:
        raise RuntimeError("the test changes didn't take effect")
    result = t.on_main(lambda: t.restore_snapshot(snap))
    after = state()
    for label, a, b in (("objects", before[0], after[0]), ("positions", before[1], after[1]),
                        ("settings", before[2], after[2])):
        if a != b:
            raise RuntimeError(f"{label} differ after the restore: {result['done']}")
    return "; ".join(result["done"])


def _change_and_undo() -> str:
    key = "infill_sparse_density"
    original = t.get_settings({"keys": [key]})[key]["value"]
    t.set_settings({"changes": {key: float(original) + 1}})
    t.undo_settings_change({})
    now = t.get_settings({"keys": [key]})[key]["value"]
    if float(now) != float(original):
        raise RuntimeError(f"undo left {key} at {now}, was {original}")
    return f"{key} {original} → {float(original) + 1:g} → {now}"


def _claude_round_trip(claude_exe: str, url: str, token: str, workdir: str) -> str:
    config = json.dumps({"mcpServers": {"cura": {"type": "http", "url": url,
                                                 "headers": {"Authorization": f"Bearer {token}"}}}})
    cmd = [claude_exe, "-p", "Call the get_scene tool, then reply with only the number of objects on the plate.",
           "--output-format", "stream-json", "--verbose", "--model", "haiku", "--mcp-config", config,
           "--strict-mcp-config", "--tools", "", "--allowedTools", "mcp__cura"]
    proc = subprocess.run(cmd, cwd=workdir or None, stdin=subprocess.DEVNULL, capture_output=True, timeout=180,
                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    called, result, cost = False, "", 0.0
    for line in proc.stdout.decode("utf-8", errors="replace").splitlines():
        try:
            ev = json.loads(line)
        except ValueError:
            continue
        if ev.get("type") == "assistant":
            called |= any(b.get("type") == "tool_use" and b.get("name", "").endswith("get_scene")
                          for b in ev["message"].get("content", []))
        if ev.get("type") == "result":
            result, cost = str(ev.get("result", "")).strip(), float(ev.get("total_cost_usd") or 0)
    if not called:
        raise RuntimeError("Claude didn't call the tool (signed in? run 'claude auth status')"
                           + (f": {proc.stderr.decode('utf-8', 'replace')[-200:]}" if proc.stderr else ""))
    return f"tool called, answer '{result[:40]}', ≈ ${cost:.4f}"


def _clean_up(lines: List[str], report) -> None:
    try:
        names = [n["name"] for n in t.get_scene({})["objects"]]
        # removing the test part also removes the blocker attached to it
        leftovers = [TEST_NAME + ".stl"] if TEST_NAME + ".stl" in names else \
            [n for n in names if n.startswith("Selftest blocker")]
        if leftovers:
            t.remove_objects({"names": leftovers})
        folder = plugin_settings.designs_folder()
        paths = [os.path.join(folder, TEST_NAME + ".scad"), os.path.join(folder, TEST_NAME + ".stl")]
        previews = os.path.join(folder, "previews")
        if os.path.isdir(previews):
            paths += [os.path.join(previews, f) for f in os.listdir(previews) if f.startswith(TEST_NAME)]
        for path in paths:
            if os.path.exists(path):
                os.remove(path)
        lines.append("✓ Cleaned up the test part and its files")
    except Exception as e:
        lines.append(f"✗ Clean-up: {e}")
    report(lines[-1])
