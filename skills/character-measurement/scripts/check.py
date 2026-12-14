# /// script
# requires-python = ">=3.12"
# dependencies = ["numpy>=2", "scipy>=1.13", "open3d>=0.19"]
# ///
"""Render-free pass-line checks for a shape edit: a candidate GLB against its base.
Seconds, not minutes, so a sweep can reject a variant before rendering it.
Prints one JSON object to stdout.

  check.py BASE CANDIDATE [--front-axis=AXIS] [--region R.json] [--patch P.json]
           [--target T] [--rules RULES.json] [--self-intersect] [--out OUT.json]

Contracts:
  vertex-only (default)  indices, UVs, images and materials must be byte-identical;
                         the edit region is every vertex that moved (or --region).
  patch (--patch P.json) faces listed in P.json ({"faces": [base face ids]}) may be
                         deleted and replaced; every other base face must survive
                         with identical positions and UVs, the original vertex
                         buffers, images and materials must be byte-identical, and
                         each original index buffer may only lose patch triangles.

Checks (all differential: the base mesh's own defects are not counted):
  outside_unchanged   nothing outside the region moved or changed
  new_flips           faces whose normal reversed (vertex-only)
  new_turned          faces whose normal turned more than turned_deg (vertex-only)
  new_slivers         faces in the edit with a minimum angle below sliver_deg that
                      were not slivers before
  new_creases         interior edges in the edit sharper than crease_deg that
                      were not that sharp before
  boundary_delta      change in open edges of the position-welded mesh (holes or
                      cracks opened is positive; UV seams and patch borders, which
                      duplicate rows, are not open)
  new_self_intersect  self-intersecting triangle pairs in and around the edit
                      that the base did not have (--self-intersect; Open3D)
  target              share of edited vertices within target_mm of a target
                      surface (--target: a mesh, or .npz/.npy points, in the rig
                      frame unless the file says "frame": "gltf")

Units are character millimetres in the rig frame (the 1.75 m normalisation of
render_character.py), so a 1 mm rule means 1 mm on the 1.75 m character.
"""
import argparse
import json
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import meshkit as mk  # noqa: E402

RULES = {
    "new_flips": 0,
    "new_turned": 0, "turned_deg": 60.0,
    "new_slivers": 0, "sliver_deg": 2.0,
    "new_creases": 0, "crease_deg": 60.0,
    "boundary_delta_max": 0,
    "new_self_intersect": 0,
    "target_mm": 1.0, "target_fraction_min": 0.95,
}


def load_region(path, nv):
    p = Path(path)
    if p.suffix == ".npy":
        return np.load(p).astype(np.int64)
    d = json.loads(p.read_text())
    if "vertices" in d:
        return np.asarray(d["vertices"], dtype=np.int64)
    raise SystemExit(f"{path}: expected {{'vertices': [...]}} or a .npy of vertex rows")


def target_distances(points_rig, target, frame):
    """Unsigned distance (m) from each point to a target surface or point set."""
    from scipy.spatial import cKDTree
    t = Path(target)
    if t.suffix in (".npz", ".npy"):
        # Plain numeric/string arrays only: never unpickle a target file.
        d = np.load(t, allow_pickle=False)
        if t.suffix == ".npz":
            key = "points" if "points" in d.files else d.files[0]
            pts = d[key]
            if "frame" in d.files and str(d["frame"]) == "gltf":
                pts = frame.to_rig(pts)
        else:
            pts = d
        return cKDTree(pts).query(points_rig)[0], "points"
    # a mesh target: dense surface samples are a good-enough point-to-surface proxy
    g = mk.GLB(str(t)) if t.suffix.lower() == ".glb" else None
    if g is None:
        raise SystemExit("mesh targets must be .glb; convert others to .npz points")
    V = frame.to_rig(g.P)
    F = g.F
    _, area = mk.face_normals(V, F)
    n = int(min(4_000_000, max(200_000, area.sum() / (0.0003 ** 2))))
    rng = np.random.default_rng(0)
    fi = rng.choice(len(F), size=n, p=area / area.sum())
    r1, r2 = rng.random(n), rng.random(n)
    s = np.sqrt(r1)
    pts = (V[F[fi, 0]] * (1 - s)[:, None] + V[F[fi, 1]] * (s * (1 - r2))[:, None]
           + V[F[fi, 2]] * (s * r2)[:, None])
    return cKDTree(np.r_[pts, V]).query(points_rig)[0], "mesh samples"


def self_intersections(V, F, faces, rings=2):
    """Self-intersecting pairs among `faces` and their `rings`-ring (Open3D)."""
    import open3d as o3d
    sub_f = mk.grow_faces(F, faces, rings, len(V)) if rings else np.asarray(faces)
    verts, inv = np.unique(F[sub_f], return_inverse=True)
    m = o3d.geometry.TriangleMesh(o3d.utility.Vector3dVector(V[verts]),
                                  o3d.utility.Vector3iVector(inv.reshape(-1, 3).astype(np.int32)))
    return len(np.asarray(m.get_self_intersecting_triangles()))


def verdict(value, limit, higher_bad=True):
    if limit is None or value is None:
        return "REPORT"
    return "FAIL" if (value > limit if higher_bad else value < limit) else "PASS"


def vertex_checks(Vb, Vc, F, moved, rules=None, self_intersect=False, target=None):
    """Differential checks for a vertex-only edit on rig-frame arrays (shared
    topology F). `target` is an (M, 3) point array in the rig frame, or None."""
    R = {**RULES, **(rules or {})}
    C = {}
    faces = mk.faces_touching(F, moved) if len(moved) else np.zeros(0, np.int64)
    if not len(faces):
        return {"new_flips": {"value": 0, "verdict": "PASS"}}
    nb, _ = mk.face_normals(Vb, F[faces])
    nc, _ = mk.face_normals(Vc, F[faces])
    cosv = np.clip((nb * nc).sum(1), -1, 1)
    flips = int((cosv < 0).sum())
    turned = int((np.degrees(np.arccos(cosv)) > R["turned_deg"]).sum())
    C["new_flips"] = {"value": flips, "faces_in_edit": int(len(faces)),
                      "verdict": verdict(flips, R["new_flips"])}
    C["new_turned"] = {"value": turned, "deg": R["turned_deg"], "verdict": verdict(turned, R["new_turned"])}
    sb = mk.min_angles_deg(Vb, F[faces]) < R["sliver_deg"]
    sc = mk.min_angles_deg(Vc, F[faces]) < R["sliver_deg"]
    new_sl = int((sc & ~sb).sum())
    C["new_slivers"] = {"value": new_sl, "now": int(sc.sum()), "before": int(sb.sum()), "deg": R["sliver_deg"],
                        "verdict": verdict(new_sl, R["new_slivers"])}
    db, _ = mk.dihedral_deg(Vb, F, faces, len(Vb))
    dc, _ = mk.dihedral_deg(Vc, F, faces, len(Vc))      # same topology: same edge order
    new_cr = int(((dc > R["crease_deg"]) & (db <= R["crease_deg"])).sum())
    C["new_creases"] = {"value": new_cr, "now": int((dc > R["crease_deg"]).sum()),
                        "before": int((db > R["crease_deg"]).sum()),
                        "max_deg_now": round(float(dc.max()), 1) if len(dc) else 0.0,
                        "deg": R["crease_deg"], "verdict": verdict(new_cr, R["new_creases"])}
    if self_intersect:
        si_c, si_b = self_intersections(Vc, F, faces), self_intersections(Vb, F, faces)
        C["new_self_intersect"] = {"value": max(0, si_c - si_b), "now": si_c, "before": si_b,
                                   "verdict": verdict(max(0, si_c - si_b), R["new_self_intersect"])}
    if target is not None:
        from scipy.spatial import cKDTree
        rows_t = np.unique(F[faces])
        d = cKDTree(np.asarray(target)).query(Vc[rows_t])[0]
        frac = float((d * 1000 <= R["target_mm"]).mean())
        C["target"] = {"kind": "points", "within_mm": R["target_mm"], "fraction": round(frac, 4),
                       "median_mm": round(float(np.median(d) * 1000), 3),
                       "p95_mm": round(float(np.percentile(d, 95) * 1000), 3),
                       "verdict": verdict(frac, R["target_fraction_min"], higher_bad=False)}
    return C


def check(base, cand, front_axis="-Y", region=None, patch=None, target=None, rules=None,
          self_intersect=False):
    R = {**RULES, **(rules or {})}
    gb, gc = mk.GLB(base), mk.GLB(cand)
    frame = mk.Frame(gb.P, front_axis)        # the base fixes the frame for both
    Vb, Vc = frame.to_rig(gb.P), frame.to_rig(gc.P)
    out = {"base": str(base), "candidate": str(cand), "front_axis": front_axis,
           "contract": "patch" if patch else "vertex-only", "rules": R, "checks": {}}
    C = out["checks"]

    if not patch:
        same_topo = gb.F.shape == gc.F.shape and np.array_equal(gb.F, gc.F)
        same_rest = gb.digest_except_geometry() == gc.digest_except_geometry()
        if gb.P.shape != gc.P.shape:
            return {**out, "verdict": "FAIL", "note": "vertex count changed: use --patch"}
        moved = np.flatnonzero(np.any(gb.P != gc.P, axis=1))
        rows = moved if region is None else load_region(region, len(gb.P))
        outside_moved = int(np.setdiff1d(moved, rows).size) if region is not None else 0
        C["outside_unchanged"] = {
            "topology_identical": bool(same_topo), "uv_image_material_identical": bool(same_rest),
            "moved_outside_region": outside_moved,
            "verdict": "PASS" if (same_topo and same_rest and outside_moved == 0) else "FAIL"}
        if not same_topo:
            out["verdict"] = "FAIL"
            out["note"] = "topology changed: use --patch for a patch-contract edit"
            return out
        disp = np.linalg.norm(Vc[rows] - Vb[rows], axis=1) * 1000 if len(rows) else np.zeros(0)
        out["region"] = {"vertices": int(len(rows)),
                         "max_mm": round(float(disp.max()), 3) if len(disp) else 0.0,
                         "mean_mm": round(float(disp.mean()), 3) if len(disp) else 0.0}
        C.update(vertex_checks(Vb, Vc, gb.F, rows, R, self_intersect))
        faces = mk.faces_touching(gc.F, rows) if len(rows) else np.zeros(0, np.int64)
        F_b, F_c, faces_b = gb.F, gc.F, faces
    else:
        P = json.loads(Path(patch).read_text())
        del_faces = np.asarray(P["faces"], dtype=np.int64)
        keep = np.setdiff1d(np.arange(len(gb.F)), del_faces)
        kb = face_keys(gb, Vb, gb.F[keep])
        kc = face_keys(gc, Vc, gc.F)
        survived = np.isin(kb, kc)
        new_faces = np.flatnonzero(~np.isin(kc, kb))
        judge = P.get("judge_last_prims")
        if judge:
            # a stitch: judge only the seam (the last primitives), absolutely
            f_lo = gc.prims[-int(judge)]["f0"]
            new_faces = new_faces[new_faces >= f_lo]
        C["outside_unchanged"] = {
            "base_faces_outside_patch": int(len(keep)), "missing_or_changed": int((~survived).sum()),
            "verdict": "PASS" if survived.all() else "FAIL"}
        out["region"] = {"deleted_faces": int(len(del_faces)), "new_faces": int(len(new_faces))}
        C["new_flips"] = {"value": None, "verdict": "REPORT",
                          "note": "no per-face correspondence in a patch; folds show as creases"}
        C["new_turned"] = {"value": None, "verdict": "REPORT"}
        C["bytes_outside_identical"] = _patch_bytes(gb, gc, del_faces)
        # quality around the patch is judged on the welded mesh: the new faces use
        # their own rows along the border, so index topology would not see across it
        gw_b, Fw_b = mk.welded(gb.P, gb.F)
        gw_c, Fw_c = mk.welded(gc.P, gc.F)
        nwb, nwc = int(gw_b.max()) + 1, int(gw_c.max()) + 1
        faces = mk.grow_faces(Fw_c, new_faces, 1, nwc) if len(new_faces) else new_faces
        faces_b = mk.grow_faces(Fw_b, del_faces, 1, nwb) if len(del_faces) else del_faces
        if judge:
            faces_b = np.zeros(0, np.int64)
        Vb_w, Vc_w = np.zeros((nwb, 3)), np.zeros((nwc, 3))
        Vb_w[gw_b], Vc_w[gw_c] = Vb, Vc
        F_b, F_c = Fw_b, Fw_c
        Vb, Vc = Vb_w, Vc_w

    if out["contract"] == "patch":
        _patch_quality(C, R, Vb, Vc, F_b, F_c, faces, faces_b, self_intersect)
    bd = mk.open_edge_count(gc.P, gc.F) - mk.open_edge_count(gb.P, gb.F)
    C["boundary_delta"] = {"value": int(bd), "verdict": verdict(bd, R["boundary_delta_max"])}
    if target and not len(faces):
        C["target"] = {"verdict": "FAIL", "note": "no edited faces to compare with the target"}
    if target and len(faces):
        rows_t = np.unique(F_c[faces])
        d, kind = target_distances(Vc[rows_t], target, frame)
        frac = float((d * 1000 <= R["target_mm"]).mean())
        C["target"] = {"kind": kind, "within_mm": R["target_mm"], "fraction": round(frac, 4),
                       "median_mm": round(float(np.median(d) * 1000), 3),
                       "p95_mm": round(float(np.percentile(d, 95) * 1000), 3),
                       "verdict": verdict(frac, R["target_fraction_min"], higher_bad=False)}
    vs = [c["verdict"] for c in C.values()]
    out["verdict"] = "FAIL" if "FAIL" in vs else "PASS"
    return out


def face_keys(g, V, F):
    """A face as its three (position, uv) corners, rotated so the smallest leads:
    equal keys mean the same face, whatever its row indices."""
    corner = np.c_[np.round(V[F.reshape(-1)] * 1e7), np.round(g.UV[F.reshape(-1)] * 1e7)]
    c = corner.reshape(len(F), 3, 5)
    lead = np.argmin(c[:, :, 0] * 1e12 + c[:, :, 1] * 1e6 + c[:, :, 2], axis=1)
    rot = np.stack([c[np.arange(len(F)), (lead + k) % 3] for k in range(3)], 1)
    return np.ascontiguousarray(rot.reshape(len(F), -1)).view(
        np.dtype((np.void, rot.dtype.itemsize * 15))).ravel()


def _patch_bytes(gb, gc, del_faces):
    """Byte-level invariants of the patch contract on the original primitives."""
    out = {"vertex_buffers": True, "indices_only_lost_patch": True, "images": True, "materials": True}
    # match primitives by their POSITION accessor: patches only append accessors,
    # and a primitive the patch took whole is removed from its mesh
    by_pos = {gc.js["meshes"][pc["mesh"]]["primitives"][pc["prim"]]["attributes"]["POSITION"]: pc for pc in gc.prims}
    for pb in gb.prims:
        jb = gb.js["meshes"][pb["mesh"]]["primitives"][pb["prim"]]
        pc = by_pos.get(jb["attributes"]["POSITION"])
        if pc is None:
            whole = np.isin(np.arange(pb["f0"], pb["f0"] + pb["nf"]), del_faces).all()
            if not whole:
                out["indices_only_lost_patch"] = False
            continue
        jc = gc.js["meshes"][pc["mesh"]]["primitives"][pc["prim"]]
        if jb.get("material") != jc.get("material"):
            out["materials"] = False
        if set(jb["attributes"]) != set(jc["attributes"]):
            out["vertex_buffers"] = False
            continue
        for k in jb["attributes"]:
            ab, ac = gb.view(jb["attributes"][k]), gc.view(jc["attributes"][k])
            if ab.shape != ac.shape or ab.dtype != ac.dtype or not np.array_equal(ab, ac):
                out["vertex_buffers"] = False
        fb = gb.F[pb["f0"]:pb["f0"] + pb["nf"]]
        keep = ~np.isin(np.arange(pb["f0"], pb["f0"] + pb["nf"]), del_faces)
        fc = gc.F[pc["f0"]:pc["f0"] + pc["nf"]]
        if fc.shape != fb[keep].shape or not np.array_equal(fc - pc["v0"], fb[keep] - pb["v0"]):
            out["indices_only_lost_patch"] = False
    for i in range(len(gb.js.get("images", []))):
        if gb.image_bytes(i) != gc.image_bytes(i):
            out["images"] = False
    for table in ("textures", "samplers"):
        original = gb.js.get(table, [])
        if original != gc.js.get(table, [])[:len(original)]:
            out["materials"] = False
    nm = len(gb.js.get("materials", []))
    if json.dumps(gb.js.get("materials", []), sort_keys=True) != json.dumps(gc.js.get("materials", [])[:nm],
                                                                          sort_keys=True):
        out["materials"] = False
    out["verdict"] = "PASS" if all(v for k, v in out.items() if k != "verdict") else "FAIL"
    return out


def _patch_quality(C, R, Vb, Vc, F_b, F_c, faces, faces_b, self_intersect):
    """Patch contract: no face correspondence, so compare counts in and around the patch."""
    # slivers: count in the edited faces now vs the corresponding base faces
    sl_c = int((mk.min_angles_deg(Vc, F_c[faces]) < R["sliver_deg"]).sum()) if len(faces) else 0
    sl_b = int((mk.min_angles_deg(Vb, F_b[faces_b]) < R["sliver_deg"]).sum()) if len(faces_b) else 0
    C["new_slivers"] = {"value": max(0, sl_c - sl_b), "now": sl_c, "before": sl_b, "deg": R["sliver_deg"],
                        "verdict": verdict(max(0, sl_c - sl_b), R["new_slivers"])}
    # creases: sharp interior edges in the edit now vs before
    if len(faces):
        dc, _ = mk.dihedral_deg(Vc, F_c, faces, len(Vc))
        db, _ = mk.dihedral_deg(Vb, F_b, faces_b, len(Vb))
        cr_c, cr_b = int((dc > R["crease_deg"]).sum()), int((db > R["crease_deg"]).sum())
        C["new_creases"] = {"value": max(0, cr_c - cr_b), "now": cr_c, "before": cr_b,
                            "max_deg_now": round(float(dc.max()), 1) if len(dc) else 0.0,
                            "deg": R["crease_deg"], "verdict": verdict(max(0, cr_c - cr_b), R["new_creases"])}
    else:
        C["new_creases"] = {"value": 0, "verdict": "PASS"}
    if self_intersect and len(faces):
        lo = Vc[F_c[faces]].reshape(-1, 3).min(0) - 0.002
        hi = Vc[F_c[faces]].reshape(-1, 3).max(0) + 0.002
        near_c = np.flatnonzero(np.all((Vc[F_c].min(1) <= hi) & (Vc[F_c].max(1) >= lo), axis=1))
        near_b = np.flatnonzero(np.all((Vb[F_b].min(1) <= hi) & (Vb[F_b].max(1) >= lo), axis=1))
        si_c = self_intersections(Vc, F_c, near_c, rings=0)
        si_b = self_intersections(Vb, F_b, near_b, rings=0) if len(near_b) else 0
        C["new_self_intersect"] = {"value": max(0, si_c - si_b), "now": si_c, "before": si_b,
                                   "verdict": verdict(max(0, si_c - si_b), R["new_self_intersect"])}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("base")
    ap.add_argument("candidate")
    ap.add_argument("--front-axis", default="-Y", choices=tuple(mk.FRONT_ROT))
    ap.add_argument("--region")
    ap.add_argument("--patch")
    ap.add_argument("--target")
    ap.add_argument("--rules")
    ap.add_argument("--self-intersect", action="store_true")
    ap.add_argument("--out")
    a = ap.parse_args()
    rules = json.loads(Path(a.rules).read_text()) if a.rules else None
    r = check(a.base, a.candidate, a.front_axis, a.region, a.patch, a.target, rules, a.self_intersect)
    if a.out:
        Path(a.out).write_text(json.dumps(r, indent=2))
    print(json.dumps(r, indent=2))


if __name__ == "__main__":
    main()
