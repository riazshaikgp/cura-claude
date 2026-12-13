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
from . import settings as plugin_settings

TEST_NAME = "claude_selftest"
TEST_SCAD = """// Claude Assistant self-test part (deleted after the test)
size = 20; // [10:1:40] Size
difference() {
    cube([size, size, 8]);
    translate([size / 2, size / 2, -1]) cylinder(d = 5, h = 10, $fn = 32);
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
    try:
        step("Printer and profile", lambda: t.get_printer({})["active_printer"])
        step("Plate", lambda: f"{t.get_scene({})['object_count']} object(s)")
        step("Read settings", lambda: f"layer height {t.get_settings({'keys': ['layer_height']})['layer_height']['value']} mm")
        step("Search settings", lambda: f"{len(t.search_settings({'query': 'infill'})['matches'])} matches for 'infill'")
        step("Changes summary", lambda: f"{len(t.list_changes({})['unsaved_overrides'])} unsaved override(s)")
        step("Profiles", lambda: f"active: {t.list_profiles({})['active']}")
        step("Printers (Moonraker)", lambda: ", ".join(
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
        step("Change a setting and undo", _change_and_undo)
        step("Slice", lambda: (lambda r: f"{r['print_time']}, {r['material_weight_g']} g")(t.slice_and_report({})),
             warn_only=True)
        if claude_exe and mcp_url:
            step("Claude round trip (Haiku)", lambda: _claude_round_trip(claude_exe, mcp_url, mcp_token, workdir),
                 warn_only=True)
    finally:
        _clean_up(lines, report)
    after_objects = sorted(n["name"] for n in t.get_scene({})["objects"])
    after_changes = json.dumps(t.list_changes({})["unsaved_overrides"], sort_keys=True, default=str)
    ok = after_objects == before_objects and after_changes == before_changes
    lines.append(("✓ " if ok else "✗ ") + ("Plate and settings are as they were"
                                          if ok else "Plate or settings differ from before the test: check them"))
    report(lines[-1])
    failed = sum(l.startswith("✗") for l in lines)
    warned = sum(l.startswith("!") for l in lines)
    summary = f"Self-test finished: {len(lines) - failed - warned} passed, {warned} warning(s), {failed} failed."
    lines.append(summary)
    report(summary)
    return lines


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
            [n for n in names if n == "Selftest blocker"]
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
