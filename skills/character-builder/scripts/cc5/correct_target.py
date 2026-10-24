# /// script
# requires-python = ">=3.10"
# dependencies = ["numpy>=1.24", "scipy>=1.10"]
# ///
"""One posed-error correction step for a CC5 morph target, with rigid eyes, teeth and tongue.

  correct_target.py --bind BIND.obj --target CUR_TARGET.obj --posed POSED.glb --wrapped WRAPPED.glb
                    --readback-base BASE.json --readback-result RESULT.json --out NEW_TARGET.obj
                    [--gain 1.0] [--wrapped-xform M.json] [--report R.json]

CC5 does not reproduce a morph target exactly: AdjustBonesToFitMorph moves the skeleton,
and the posed result drifts (a few cm on the lower legs were typical). This measures the
drift and subtracts it from the target.

BASE.json, RESULT.json  posed_readback output: CC_Base_Body world vertices in CC5 (cm) for the
             base avatar and for the avatar carrying the current morph, both posed exactly like
             the posed export POSED.glb came from.
CUR_TARGET   the target the current morph was made from (bind OBJ layout or keyed layout).

Steps: a similarity maps CC5 world onto POSED.glb, fitted on the base readback (it should
match to a fraction of a millimetre; a larger residual means the poses differ). The wanted
posed shape is WRAPPED.glb at the same vertices. The error (result - wanted) loses its
mean (placement), is rotated back to the bind pose per vertex (two-ring Kabsch from the
bind OBJ to the base readback) and subtracted, times the gain, from the body. Eyeballs then
follow their lid ring (translation and scale), the tear ducts ride with them, and teeth and
tongue follow a similarity of the head skin around them, so none of them distort; the eye
occlusion and tear line take the nearest body vertex's correction.
Writes NEW_TARGET (same layout as CUR_TARGET; run transplant_key.py again if it is not the keyed
file) and prints a JSON report with the error per body band.
"""
import argparse
import json
import sys
from pathlib import Path

import numpy as np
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


def correct(bind, target, posed, wrapped, base_json, result_json, gain=1.0, xform=None, uv_tol=2e-4):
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
           "match_posed": mp, "match_wrapped": mw, "gain": gain}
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
    body = np.flatnonzero(obj.vgrp == cm.BODY)
    have = np.zeros(n, bool)
    have[body_idx[ok]] = True
    rest = np.setdiff1d(np.arange(n), np.flatnonzero(have))
    if len(rest):
        _, j = cKDTree(obj.V[have]).query(obj.V[rest])
        D[rest] = D[np.flatnonzero(have)[j]]                              # others: nearest body vertex
    Tn = cur.V - gain * D
    fr = cm.Frame(obj)
    rig = {"eyes": [], "mouth": []}
    for e in cm.eye_rigs(obj, fr):
        if len(e["lid"]) >= 4:
            riders = np.r_[e["eye"], e["duct"]]
            Tn[riders], info = cm.follow(cur.V, Tn, e["lid"], riders, "ts")
            info["side"] = e["side"]
            rig["eyes"].append(info)
    for m in cm.mouth_rigs(obj, fr):
        Tn[m["part"]], info = cm.follow(cur.V, Tn, m["anchors"], m["part"], "sim")
        info["group"] = m["group"]
        rig["mouth"].append(info)
    rep["rigid_parts"] = rig
    rep["correction_cm_p50_p90_max"] = cm.pct(np.linalg.norm(Tn - cur.V, axis=1), (50, 90, 100))
    rep["body_correction_cm_p50_p90_max"] = cm.pct(np.linalg.norm((Tn - cur.V)[body], axis=1), (50, 90, 100))
    return cur, Tn, rep


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    for k in ("--bind", "--target", "--posed", "--wrapped", "--readback-base", "--readback-result", "--out"):
        ap.add_argument(k, required=True)
    ap.add_argument("--gain", type=float, default=1.0)
    ap.add_argument("--wrapped-xform")
    ap.add_argument("--report")
    a = ap.parse_args(argv)
    cur, Tn, rep = correct(a.bind, a.target, a.posed, a.wrapped, a.readback_base, a.readback_result,
                           a.gain, a.wrapped_xform)
    rep["out"] = str(cur.write(a.out, Tn))
    txt = json.dumps(rep, indent=1)
    if a.report:
        Path(a.report).write_text(txt, encoding="utf-8")
    print(txt)


if __name__ == "__main__":
    main()
