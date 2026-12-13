"""Model check and orientation search, on plain numpy arrays in the printer frame (x right, y back, z up; mm).

Kept free of Cura so it can be tested on its own. Uses trimesh (bundled with Cura 5.11 as 3.9.36) for mesh
repair checks and the convex hull, and a small numpy ray test for wall thickness (Cura doesn't ship Rtree, which
trimesh's own ray casting needs).
"""
import math
from typing import Any, Dict, List, Optional, Tuple

import numpy
import trimesh

PLATE_TOL = 0.2  # mm: faces this close to the lowest point rest on the plate


def build_mesh(vertices: numpy.ndarray, faces: Optional[numpy.ndarray]) -> trimesh.Trimesh:
    vertices = numpy.asarray(vertices, dtype=numpy.float64)
    if faces is None:  # triangle soup: every three vertices are a face
        faces = numpy.arange(len(vertices)).reshape(-1, 3)
    return trimesh.Trimesh(vertices=vertices, faces=numpy.asarray(faces, dtype=numpy.int64), process=True)


# ---- checks ------------------------------------------------------------------------------------------------------

def _ray_hits(origins: numpy.ndarray, directions: numpy.ndarray, triangles: numpy.ndarray,
              chunk: int = 2048) -> numpy.ndarray:
    """Distance along each ray to the nearest triangle hit (Möller–Trumbore), inf if none."""
    v0, v1, v2 = triangles[:, 0], triangles[:, 1], triangles[:, 2]
    e1, e2 = v1 - v0, v2 - v0
    best = numpy.full(len(origins), numpy.inf)
    for start in range(0, len(triangles), chunk):
        s = slice(start, start + chunk)
        a, b, c = v0[s], e1[s], e2[s]
        p = numpy.cross(directions[:, None, :], c[None, :, :])               # rays x tris x 3
        det = numpy.einsum("tk,rtk->rt", b, p)
        ok = numpy.abs(det) > 1e-12
        inv = numpy.where(ok, 1.0 / numpy.where(ok, det, 1.0), 0.0)
        tvec = origins[:, None, :] - a[None, :, :]
        u = numpy.einsum("rtk,rtk->rt", tvec, p) * inv
        q = numpy.cross(tvec, b[None, :, :])
        v = numpy.einsum("rk,rtk->rt", directions, q) * inv
        t = numpy.einsum("tk,rtk->rt", c, q) * inv
        hit = ok & (u >= 0) & (v >= 0) & (u + v <= 1) & (t > 1e-4)
        t = numpy.where(hit, t, numpy.inf)
        best = numpy.minimum(best, t.min(axis=1))
    return best


def wall_thickness(mesh: trimesh.Trimesh, samples: int = 300, seed: int = 1) -> Dict[str, Any]:
    """Thickness measured inward from points spread over the surface (area-weighted)."""
    if not mesh.is_watertight or len(mesh.faces) == 0:
        return {"measured": False, "reason": "the mesh isn't closed, so thickness can't be measured"}
    rng = numpy.random.default_rng(seed)
    areas = mesh.area_faces
    pick = rng.choice(len(mesh.faces), size=min(samples, len(mesh.faces)), replace=False,
                      p=areas / areas.sum()) if len(mesh.faces) > samples else numpy.arange(len(mesh.faces))
    normals = mesh.face_normals[pick]
    if mesh.volume < 0:  # inverted mesh: normals point inward
        normals = -normals
    origins = mesh.triangles_center[pick] - normals * 1e-3
    tris = mesh.triangles
    if len(tris) * len(pick) > 60_000_000:  # keep it to a few seconds
        pick = pick[: max(50, 60_000_000 // len(tris))]
        origins, normals = origins[: len(pick)], normals[: len(pick)]
    d = _ray_hits(origins, -normals, tris)
    d = d[numpy.isfinite(d)]
    if len(d) == 0:
        return {"measured": False, "reason": "no inward hits"}
    return {"measured": True, "samples": int(len(d)), "min_mm": round(float(d.min()), 2),
            "p5_mm": round(float(numpy.percentile(d, 5)), 2), "median_mm": round(float(numpy.median(d)), 2),
            "_all": d}


def broken_faces(faces: numpy.ndarray) -> numpy.ndarray:
    """Indices of faces with an edge not shared by exactly two faces (holes, open or non-manifold edges).
    Plain numpy: trimesh's own version needs networkx, which some Cura versions (5.1) don't include."""
    faces = numpy.asarray(faces, dtype=numpy.int64)
    if len(faces) == 0:
        return numpy.zeros(0, dtype=numpy.int64)
    edges = numpy.sort(faces[:, [0, 1, 1, 2, 2, 0]].reshape(-1, 2), axis=1)
    _unique, inverse, counts = numpy.unique(edges, axis=0, return_inverse=True, return_counts=True)
    bad_edge = counts[inverse.reshape(-1)] != 2
    return numpy.unique(numpy.nonzero(bad_edge.reshape(-1, 3).any(axis=1))[0])


def body_count(vertex_count: int, faces: numpy.ndarray) -> int:
    """Groups of connected vertices (separate parts), by union-find over the faces' edges; plain numpy."""
    faces = numpy.asarray(faces, dtype=numpy.int64)
    used = numpy.unique(faces) if len(faces) else numpy.zeros(0, dtype=numpy.int64)
    parent = numpy.arange(vertex_count, dtype=numpy.int64)

    def root(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i
    for a, b in numpy.unique(numpy.sort(faces[:, [0, 1, 1, 2]].reshape(-1, 2), axis=1), axis=0):
        ra, rb = root(a), root(b)
        if ra != rb:
            parent[ra] = rb
    return len({root(i) for i in used})


def check(mesh: trimesh.Trimesh, nozzle_mm: float) -> Dict[str, Any]:
    broken = broken_faces(mesh.faces)
    bodies = body_count(len(mesh.vertices), mesh.faces)
    thick = wall_thickness(mesh)
    out = {
        "faces": int(len(mesh.faces)),
        "closed (watertight)": bool(mesh.is_watertight),
        "consistent face directions": bool(mesh.is_winding_consistent),
        "inside out": bool(mesh.is_watertight and mesh.volume < 0),
        "faces at holes or bad edges": int(len(broken)),
        "separate parts": int(bodies),
        "size_mm": [round(float(x), 2) for x in mesh.extents],
        "volume_cm3": round(abs(float(mesh.volume)) / 1000, 2) if mesh.is_watertight else None,
    }
    if thick.get("measured"):
        d = thick.pop("_all")
        thick["thinner than one line (%.2g mm), %% of surface" % nozzle_mm] = round(100 * float((d < nozzle_mm).mean()), 1)
        thick["thinner than two lines (%.2g mm), %% of surface" % (2 * nozzle_mm)] = \
            round(100 * float((d < 2 * nozzle_mm).mean()), 1)
    out["wall thickness"] = thick
    problems = []
    if not out["closed (watertight)"]:
        problems.append("the mesh has holes or open edges (Cura may slice it wrongly)")
    if not out["consistent face directions"]:
        problems.append("some faces point the wrong way")
    if out["inside out"]:
        problems.append("the whole model is inside out")
    if bodies > 1:
        problems.append(f"it's {bodies} separate parts")
    if thick.get("measured") and thick["p5_mm"] < nozzle_mm:
        problems.append(f"some walls are thinner than the {nozzle_mm} mm nozzle (they may not print)")
    out["problems"] = problems or ["none found"]
    return out


# ---- orientation -------------------------------------------------------------------------------------------------

def support_score(mesh: trimesh.Trimesh, rotation: numpy.ndarray, support_angle_deg: float) -> Dict[str, float]:
    """Overhangs for the mesh rotated by rotation (3x3), resting on z=0. Lower support_volume is better."""
    normals = mesh.face_normals @ rotation.T
    if mesh.is_watertight and mesh.volume < 0:
        normals = -normals
    centers = mesh.triangles_center @ rotation.T
    verts = mesh.vertices @ rotation.T
    zmin = verts[:, 2].min()
    face_zmin = (mesh.triangles @ rotation.T)[:, :, 2].min(axis=1)
    on_plate = face_zmin < zmin + PLATE_TOL
    down = -normals[:, 2]
    needs = (down > math.sin(math.radians(support_angle_deg))) & ~on_plate
    area = mesh.area_faces
    projected = area * numpy.clip(down, 0, 1)
    flat_down = (down > 0.99) & on_plate
    return {"support_area_mm2": round(float(projected[needs].sum()), 1),
            "support_volume_cm3": round(float((projected[needs] * (centers[needs, 2] - zmin)).sum()) / 1000, 2),
            "contact_area_mm2": round(float(area[flat_down].sum()), 1),
            "height_mm": round(float(verts[:, 2].max() - zmin), 2)}


def _align_down(normal: numpy.ndarray) -> numpy.ndarray:
    return trimesh.geometry.align_vectors(normal, [0.0, 0.0, -1.0])[:3, :3]


def best_orientation(mesh: trimesh.Trimesh, support_angle_deg: float, max_candidates: int = 30
                     ) -> Tuple[numpy.ndarray, Dict[str, float], List[Dict[str, Any]]]:
    """Try resting the model on each side of its bounding box and on its largest flat hull faces."""
    candidates: List[Tuple[str, numpy.ndarray]] = [("as it is", numpy.eye(3))]
    for label, n in (("x+ down", [1, 0, 0]), ("x- down", [-1, 0, 0]), ("y+ down", [0, 1, 0]),
                     ("y- down", [0, -1, 0]), ("upside down", [0, 0, 1])):
        candidates.append((label, _align_down(numpy.array(n, dtype=float))))
    try:
        hull = mesh.convex_hull
        order = numpy.argsort(-hull.facets_area)[: max_candidates]
        for i in order:
            candidates.append((f"flat face of {hull.facets_area[i]:.0f} mm² down", _align_down(hull.facets_normal[i])))
    except Exception:
        pass
    results = []
    for label, rot in candidates:
        s = support_score(mesh, rot, support_angle_deg)
        results.append({"orientation": label, "rotation": rot, **s})
    # least support first, then the biggest contact with the plate, then the lowest height
    results.sort(key=lambda r: (round(r["support_volume_cm3"], 1), -r["contact_area_mm2"], r["height_mm"]))
    best = results[0]
    current = next(r for r in results if r["orientation"] == "as it is")
    table = [{k: v for k, v in r.items() if k != "rotation"} for r in results[:6]]
    return best["rotation"], {"best": {k: v for k, v in best.items() if k != "rotation"},
                              "current": {k: v for k, v in current.items() if k != "rotation"}}, table
