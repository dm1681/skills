# /// script
# requires-python = ">=3.10"
# dependencies = ["numpy>=1.24", "scipy>=1.10"]
# ///
"""One posed-error correction step for a CC5 morph target, with rigid eyes, teeth, tongue,
hands and feet, smoothed and limited so it cannot fold the surface.

  correct_target.py --bind BIND.obj --target CUR_TARGET.obj --posed POSED.glb --wrapped WRAPPED.glb
                    --readback-base BASE.json --readback-result RESULT.json --out NEW_TARGET.obj
                    [--gain 1.0] [--smooth 10] [--max-turn 30] [--wrapped-xform M.json] [--report R.json]

Measure first. Most of the drift earlier runs corrected was not in the morph: posing a
morph whose bones AdjustBonesToFitMorph refit with the base's Layer keys swung its limbs 3 to
6 degrees further (CC5's rest stance and bind pose differ, and the refit changes the
difference). Pose both readbacks with skin rotations (the pose_reference step); with them a
bodybuilder morph matched its wrap to 3 mm p50 everywhere but the deliberately rigid hands
and feet, and needed no correction. Correct only a residual that the gate shows.

BASE.json, RESULT.json  posed_readback output: CC_Base_Body world vertices in CC5 (cm) for the
             base avatar and for the avatar carrying the current morph, both posed exactly like
             the posed export POSED.glb came from (the same skin-rotation pose file).
CUR_TARGET   the target the current morph was made from (bind OBJ layout or keyed layout).

Steps: a similarity maps CC5 world onto POSED.glb, fitted on the base readback (it should
match to a fraction of a millimetre; a larger residual means the poses differ). The wanted
posed shape is WRAPPED.glb at the same vertices. The error (result - wanted) loses its
mean (placement) and is rotated back to the bind pose per vertex (two-ring Kabsch from the
bind OBJ to the base readback). Hands and feet take the error of their wrist or ankle band
(make_target keeps them rigid on purpose, so their own error is a design difference, not
drift). The field is smoothed over the body (--smooth rounds of uniform Laplacian
smoothing: drift is low-frequency, a sharp correction is noise) and subtracted, times the
gain. A fold guard then compares the skin of the new target with the current one: where a
vertex normal (area-weighted) or a face that is not a needle (minimum angle 15 deg or more)
turns more than --max-turn degrees (an armpit or groin crease folding over), the correction
in a 2-ring around it is smoothed toward its neighbours' effective correction (rigid eyes,
ducts, teeth and tongue included, so their rims blend in), widening while it persists.
Needle triangles are reported, not guarded: their normal swings with sub-millimetre moves.
On the dry run's inputs the old step flipped 66 skin faces (armpits, crotch, fingers); this
one leaves 3 needles turned and no vertex normal past 30 deg.
Eyeballs follow their lid ring (translation and scale), the tear ducts ride with them, and
teeth and tongue follow a similarity of the head skin around them; the eye occlusion and
tear line take the nearest body vertex's correction.
Writes NEW_TARGET (same layout as CUR_TARGET; run transplant_key.py again if it is not the keyed
file) and prints a JSON report with the error per body band and the fold guard's work.
"""
import argparse
import json
import sys
from pathlib import Path

import numpy as np
from scipy import sparse
from scipy.spatial import cKDTree

sys.path.insert(0, str(Path(__file__).resolve().parent))
import cc5mesh as cm  # noqa: E402

BANDS = ((0.88, 1.01, "head"), (0.70, 0.88, "chest/shoulders"), (0.52, 0.70, "waist/hips"),
         (0.28, 0.52, "thighs/knees"), (0.0, 0.28, "shins/feet"))


def readback(path):
    d = json.loads(Path(path).read_text(encoding="utf-8"))
    if isinstance(d, dict):
        d = d["meshes"][cm.BODY]
    return np.asarray(d, float)


def band_report(P, E, ok):
    up = int(np.argmax(np.ptp(P, 0)))
    h = (P[:, up] - P[:, up].min()) / np.ptp(P[:, up])
    e = np.linalg.norm(E, axis=1)
    out = {}
    for lo, hi, name in BANDS:
        m = ok & (h >= lo) & (h < hi)
        if m.any():
            out[name] = {"p50": round(float(np.median(e[m])), 3), "p90": round(float(np.percentile(e[m], 90)), 3),
                         "mean_vector": np.round(E[m].mean(0), 3).tolist()}
    return out


def body_triangles(obj, skin_only=False):
    """Triangles of the body group (skin_only: Std_Skin_* faces, not lashes or nails)."""
    tri = []
    for f, g, m in zip(obj.faces, obj.fgrp, obj.fmat):
        if g == cm.BODY and (not skin_only or (m or "").startswith("Std_Skin")):
            for k in range(1, len(f) - 1):
                tri.append((f[0], f[k], f[k + 1]))
    return np.asarray(tri, np.int64).reshape(-1, 3)


def face_turn_deg(P0, P1, T):
    """Angle each triangle's normal turns between two vertex sets (180 = folded over)."""
    n0 = np.cross(P0[T[:, 1]] - P0[T[:, 0]], P0[T[:, 2]] - P0[T[:, 0]])
    n1 = np.cross(P1[T[:, 1]] - P1[T[:, 0]], P1[T[:, 2]] - P1[T[:, 0]])
    c = (n0 * n1).sum(1) / np.maximum(np.linalg.norm(n0, axis=1) * np.linalg.norm(n1, axis=1), 1e-20)
    return np.degrees(np.arccos(np.clip(c, -1, 1)))


def vertex_turn_deg(P0, P1, T, n):
    """Angle each vertex's area-weighted normal turns between two vertex sets (needle
    triangles weigh little, so a sliver flipping inside smooth surface does not count)."""
    out = []
    for P in (P0, P1):
        fn = np.cross(P[T[:, 1]] - P[T[:, 0]], P[T[:, 2]] - P[T[:, 0]])
        N = np.zeros((n, 3))
        for k in range(3):
            np.add.at(N, T[:, k], fn)
        out.append(N / np.maximum(np.linalg.norm(N, axis=1, keepdims=True), 1e-20))
    used = np.zeros(n, bool)
    used[T.ravel()] = True
    t = np.degrees(np.arccos(np.clip((out[0] * out[1]).sum(1), -1, 1)))
    return np.where(used, t, 0.0)


def min_angle_deg(P, T):
    a, b, c = P[T[:, 0]], P[T[:, 1]], P[T[:, 2]]

    def ang(u, v):
        return np.degrees(np.arccos(np.clip((u * v).sum(1) / np.maximum(np.linalg.norm(u, axis=1) *
                                                                         np.linalg.norm(v, axis=1), 1e-20), -1, 1)))
    return np.minimum(np.minimum(ang(b - a, c - a), ang(a - b, c - b)), ang(a - c, b - c))


def adjacency(n, edges):
    i, j = edges[:, 0], edges[:, 1]
    A = sparse.csr_matrix((np.ones(2 * len(i)), (np.r_[i, j], np.r_[j, i])), shape=(n, n))
    return A, np.asarray(A.sum(1)).ravel()


def smooth_field(D, A, deg, mask, rounds, lam=0.5):
    """Uniform Laplacian smoothing of a per-vertex field, moving only masked vertices."""
    upd = (mask & (deg > 0))[:, None]
    for _ in range(int(rounds)):
        avg = (A @ D) / np.maximum(deg, 1)[:, None]
        D = np.where(upd, D + lam * (avg - D), D)
    return D


def correct(bind, target, posed, wrapped, base_json, result_json, gain=1.0, xform=None, uv_tol=2e-4,
            smooth=10, max_turn=30.0, guard_rounds=30):
    obj = cm.Obj(bind)
    cur = cm.Obj(target)
    if cur.V.shape != obj.V.shape:
        raise SystemExit("target has %d vertices, bind OBJ %d" % (len(cur), len(obj)))
    n = len(obj)
    body_idx = np.unique(np.concatenate([f for f, g in zip(obj.faces, obj.fgrp) if g == cm.BODY]))
    Po, Pr = readback(base_json), readback(result_json)
    if len(Po) != len(body_idx) or len(Pr) != len(body_idx):
        raise SystemExit("readbacks have %d / %d body vertices; the bind OBJ body has %d"
                         % (len(Po), len(Pr), len(body_idx)))
    gp, gw = cm.Glb(posed), cm.Glb(wrapped, xform=xform)
    v2p, mp = cm.match_rows(obj, gp, uv_tol)
    v2w, mw = cm.match_rows(obj, gw, uv_tol)
    ok = (v2p[body_idx] >= 0) & (v2w[body_idx] >= 0)
    rep = {"body_verts": int(len(body_idx)), "matched_body_verts": int(ok.sum()),
           "match_posed": mp, "match_wrapped": mw, "gain": gain, "smooth_rounds": smooth, "max_turn_deg": max_turn}
    G = gp.P[v2p[body_idx[ok]]]
    s, R, t = cm.similarity(Po[ok], G)
    res = np.linalg.norm(s * Po[ok] @ R.T + t - G, axis=1) / s          # in CC5 units (cm)
    rep["base_readback_vs_posed_export_mm_p50_p95_max"] = cm.pct(res * 10, (50, 95, 100))
    if np.percentile(res, 95) > 0.2:
        rep["warning"] = ("the base readback does not match the posed export (p95 %.1f mm): pose them identically"
                          % (np.percentile(res, 95) * 10))
    want = ((gw.P[v2w[body_idx[ok]]] - t) / s) @ R                      # CC5 world
    E = np.full((len(body_idx), 3), np.nan)
    E[ok] = Pr[ok] - want
    Eg = E[ok].mean(0)
    Es = np.where(ok[:, None], E - Eg, 0.0)
    rep["placement_offset_dropped"] = np.round(Eg, 3).tolist()
    rep["error_cm_p50_p90_p99_max"] = cm.pct(np.linalg.norm(Es[ok], axis=1))
    rep["error_by_band"] = band_report(Po, Es, ok)
    # rotate the error back to the bind pose, per body vertex
    Pfull = np.zeros((n, 3))
    Pfull[body_idx] = Po
    valid = np.zeros(n, bool)
    valid[body_idx[ok]] = True
    Rv, okr, _ = cm.ring_rotations(obj.V, Pfull, cm.two_ring_pairs(n, obj.edges(cm.BODY)), valid)
    D = np.zeros((n, 3))
    D[body_idx[ok]] = np.einsum("nj,nji->ni", Es[ok], Rv[body_idx[ok]])
    have = np.zeros(n, bool)
    have[body_idx[ok]] = True
    fr = cm.Frame(obj)
    # hands and feet: the band's error (make_target keeps them rigid with their wrist/ankle)
    ext = []
    for b in cm.extremity_bands(obj, fr):
        Dm = D[b["band"]].mean(0)
        w = b["w"][b["region"]][:, None]
        D[b["region"]] = w * Dm + (1 - w) * D[b["region"]]
        ext.append({"part": b["part"], "side": b["side"], "band_mean_cm": np.round(Dm, 3).tolist()})
    rep["extremities"] = ext
    A, deg = adjacency(n, obj.edges(cm.BODY))
    body_mask = np.zeros(n, bool)
    body_mask[body_idx] = True
    D_raw = D.copy()
    D = smooth_field(D, A, deg, body_mask & have, smooth)
    rep["smoothing_change_cm_p50_p90_max"] = cm.pct(np.linalg.norm((D - D_raw)[body_idx], axis=1), (50, 90, 100))
    rest = np.setdiff1d(np.arange(n), np.flatnonzero(have))
    near = cKDTree(obj.V[have]).query(obj.V[rest])[1] if len(rest) else None
    T = body_triangles(obj, skin_only=True)
    eyes = [e for e in cm.eye_rigs(obj, fr) if len(e["lid"]) >= 4]
    mouths = cm.mouth_rigs(obj, fr)

    rigid = np.zeros(n, bool)                                            # eyes, ducts, teeth, tongue
    for e in eyes:
        rigid[np.r_[e["eye"], e["duct"]]] = True
    for m in mouths:
        rigid[m["part"]] = True

    def build():
        Dg = D.copy()
        if near is not None:
            Dg[rest] = Dg[np.flatnonzero(have)[near]]                   # others: nearest body vertex
        Tn = cur.V - gain * Dg
        rig = {"eyes": [], "mouth": []}
        for e in eyes:
            riders = np.r_[e["eye"], e["duct"]]
            Tn[riders], info = cm.follow(cur.V, Tn, e["lid"], riders, "ts")
            info["side"] = e["side"]
            rig["eyes"].append(info)
        for m in mouths:
            Tn[m["part"]], info = cm.follow(cur.V, Tn, m["anchors"], m["part"], "sim")
            info["group"] = m["group"]
            rig["mouth"].append(info)
        return Tn, rig

    sliver = min_angle_deg(cur.V, T) < 15.0                              # needles: normals are unstable
    Tn, rig = build()
    turn0 = face_turn_deg(cur.V, Tn, T)
    vturn0 = vertex_turn_deg(cur.V, Tn, T, n)
    guard = {"skin_faces": int(len(T)), "vertices_turned_before": int((vturn0 > max_turn).sum()),
             "faces_turned_before": int((turn0 > max_turn).sum()), "faces_flipped_before": int((turn0 > 90).sum()),
             "rounds": 0}
    touched = np.zeros(n, bool)
    for rnd in range(int(guard_rounds)):
        bad = vertex_turn_deg(cur.V, Tn, T, n) > max_turn
        bf = (face_turn_deg(cur.V, Tn, T) > max_turn) & ~sliver           # real faces, not needles
        bad[np.unique(T[bf])] = True
        if not bad.any():
            break
        region = bad.copy()
        for _ in range(2 + rnd // 3):                                    # 2-ring, widening if it persists
            region |= (A @ region.astype(float)) > 0
        region &= have & ~rigid
        # smooth the correction there toward its neighbours' effective correction, rigid parts
        # included, so a crease cannot fold and a rigid part's rim blends into the field
        Deff = (cur.V - Tn) / max(gain, 1e-9)
        D[region] = smooth_field(Deff, A, deg, region, 4)[region]
        touched |= region
        Tn, rig = build()
        guard["rounds"] = rnd + 1
    turn1 = face_turn_deg(cur.V, Tn, T)
    guard.update(vertices_turned_after=int((vertex_turn_deg(cur.V, Tn, T, n) > max_turn).sum()),
                 faces_turned_after=int((turn1 > max_turn).sum()), faces_flipped_after=int((turn1 > 90).sum()),
                 vertices_smoothed=int(touched.sum()))
    rep["fold_guard"] = guard
    rep["rigid_parts"] = rig
    body = np.flatnonzero(obj.vgrp == cm.BODY)
    rep["correction_cm_p50_p90_max"] = cm.pct(np.linalg.norm(Tn - cur.V, axis=1), (50, 90, 100))
    rep["body_correction_cm_p50_p90_max"] = cm.pct(np.linalg.norm((Tn - cur.V)[body], axis=1), (50, 90, 100))
    return cur, Tn, rep


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    for k in ("--bind", "--target", "--posed", "--wrapped", "--readback-base", "--readback-result", "--out"):
        ap.add_argument(k, required=True)
    ap.add_argument("--gain", type=float, default=1.0)
    ap.add_argument("--smooth", type=int, default=10, help="Laplacian smoothing rounds of the correction field")
    ap.add_argument("--max-turn", type=float, default=30.0,
                    help="fold guard: no body face may turn more than this (deg) against the current target")
    ap.add_argument("--wrapped-xform")
    ap.add_argument("--report")
    a = ap.parse_args(argv)
    cur, Tn, rep = correct(a.bind, a.target, a.posed, a.wrapped, a.readback_base, a.readback_result,
                           a.gain, a.wrapped_xform, smooth=a.smooth, max_turn=a.max_turn)
    rep["out"] = str(cur.write(a.out, Tn))
    txt = json.dumps(rep, indent=1)
    if a.report:
        Path(a.report).write_text(txt, encoding="utf-8")
    print(txt)


if __name__ == "__main__":
    main()
