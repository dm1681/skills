# /// script
# requires-python = ">=3.10"
# dependencies = ["numpy>=1.24", "scipy>=1.10"]
# ///
"""Turn a posed wrap into CC5's bind-pose morph target OBJ.

  make_target.py --bind BIND.obj --posed POSED.glb --wrapped WRAPPED.glb --out TARGET.obj
                 [--wrapped-rows ROWS.npy] [--wrapped-xform M.json] [--report R.json]
                 [--no-rigid-eyes] [--no-rigid-mouth] [--extremities similarity|translate|free]

BIND.obj     export_base's <name>_bind.obj (bind pose, cm, with materials)
POSED.glb    usd_to_glb.py output of export_base's <name>_posed.usd (the pose the wrap was made in)
WRAPPED.glb  the wrap result: POSED.glb with moved vertices, same materials and UVs, same frame
             and units. Instead, --wrapped-rows gives an (rows, 3) .npy aligned with POSED.glb's
             rows. --wrapped-xform maps the wrap's frame onto POSED.glb's when they differ.

Each OBJ vertex is matched to its GLB rows by material and UV. Its posed displacement
(wrapped - posed) is turned back into the bind pose by the rotation between its bind and
posed two-ring neighbourhoods (deformation transfer); units come from edge-length ratios.
Then, unless switched off:
- eyeballs follow their lid ring's translation and scale only (rotating them or fitting the
  socket's affine map makes the irises sit high); the tear-duct openings and two rings
  around them ride with the eyeball;
- teeth and tongue follow a similarity fitted to the head skin around them;
- hands and feet move rigidly, or the fingers contort: each takes the similarity (rotation,
  translation, scale clamped to 0.8-1.25) that best fits the wrap's displacement of the
  hand or foot, fading into the free displacement across the wrist or ankle band. A
  translation alone (--extremities translate, the old rule) kept a bodybuilder's hands and
  feet at the base's size and angle: the wrap had them 16-18% larger and turned 5-11 deg,
  which cost the round trip's gate silhouette most of what it lost against the wrap.
Unmatched vertices (eye occlusion, tear line) copy the nearest matched vertex's displacement.
Writes TARGET.obj in the bind OBJ's layout (+ .mtl). Feed it to transplant_key.py next.
Prints a JSON report (also to --report).
"""
import argparse
import json
import sys
import time
from pathlib import Path

import numpy as np
from scipy.spatial import cKDTree

sys.path.insert(0, str(Path(__file__).resolve().parent))
import cc5mesh as cm  # noqa: E402


def make_target(bind, posed, wrapped=None, wrapped_rows=None, xform=None, rigid_eyes=True, rigid_mouth=True,
                rigid_extremities=True, uv_tol=2e-4, extremities="similarity", extremity_scale=(0.8, 1.25)):
    t0 = time.time()
    obj = cm.Obj(bind)
    gp = cm.Glb(posed)
    rep = {"bind": str(bind), "posed": str(posed), "obj_verts": len(obj), "posed_rows": len(gp.P)}
    v2p, rep["match_posed"] = cm.match_rows(obj, gp, uv_tol)
    if wrapped_rows is not None:
        W = np.load(wrapped_rows).astype(float)
        if W.shape != gp.P.shape:
            raise SystemExit("--wrapped-rows has shape %s; POSED.glb has %s rows" % (W.shape, gp.P.shape))
        if xform is not None:
            X = cm.load_xform(xform)
            W = W @ X[:3, :3].T + X[:3, 3]
        valid = v2p >= 0
        Dp = np.zeros_like(obj.V)
        Dp[valid] = W[v2p[valid]] - gp.P[v2p[valid]]
    else:
        gw = cm.Glb(wrapped, xform=xform)
        v2w, rep["match_wrapped"] = cm.match_rows(obj, gw, uv_tol)
        valid = (v2p >= 0) & (v2w >= 0)
        Dp = np.zeros_like(obj.V)
        Dp[valid] = gw.P[v2w[valid]] - gp.P[v2p[valid]]
    if valid.sum() < 0.5 * len(obj):
        raise SystemExit("only %d of %d OBJ vertices matched GLB rows: wrong files, or materials/UVs changed?\n%s"
                         % (valid.sum(), len(obj), json.dumps(rep, indent=1)))
    s_u = cm.unit_scale(obj, gp.P, np.where(valid, v2p, -1))
    rep["unit_scale_obj_per_glb"] = round(s_u, 4)
    Pp = np.full_like(obj.V, np.nan)
    Pp[valid] = gp.P[v2p[valid]] * s_u
    Dp *= s_u
    # per-vertex bind -> posed rotation over the two-ring, then the displacement back to bind
    pairs = cm.two_ring_pairs(len(obj), obj.edges())
    R, okr, ang = cm.ring_rotations(obj.V, np.nan_to_num(Pp), pairs, valid)
    D = np.zeros_like(obj.V)
    D[valid] = np.einsum("nj,nji->ni", Dp[valid], R[valid])      # R^T d
    rep["bind_to_posed_rotation_deg_p50_p90_max"] = cm.pct(ang[okr], (50, 90, 100))
    fill = np.flatnonzero(~valid)
    if len(fill):
        dn, jn = cKDTree(obj.V[valid]).query(obj.V[fill])
        D[fill] = D[np.flatnonzero(valid)[jn]]
        rep["unmatched_filled_from_nearest"] = {"verts": int(len(fill)), "dist_p50_max": cm.pct(dn, (50, 100))}
    fr = cm.Frame(obj)
    rep["frame"] = {"up": fr.up.tolist(), "forward": np.round(fr.fwd, 3).tolist(), "height": round(fr.height, 2)}
    if rigid_extremities and extremities != "free":
        ext = []
        for b in cm.extremity_bands(obj, fr):
            reg = b["region"]
            w = b["w"][reg][:, None]
            info = {"part": b["part"], "side": b["side"], "verts": int(len(reg))}
            if extremities == "similarity":
                core = reg[b["w"][reg] > 0.999]                     # the hand or foot proper
                P0 = obj.V[core]
                s_, R_, t_ = cm.similarity(P0, P0 + D[core])
                s_c = float(np.clip(s_, *extremity_scale))
                c0 = P0.mean(0)
                Prig = (s_c * (obj.V[reg] - c0)) @ R_.T + (s_ * R_ @ c0 + t_)
                Drig = Prig - obj.V[reg]
                rot = float(np.degrees(np.arccos(np.clip((np.trace(R_) - 1) / 2, -1, 1))))
                res = np.linalg.norm(Prig[np.isin(reg, core)] - (P0 + D[core]), axis=1)
                info.update(scale=round(s_c, 4), scale_raw=round(float(s_), 4), rotate_deg=round(rot, 2),
                            residual_p50_p90=[round(float(np.median(res)), 3), round(float(np.percentile(res, 90)), 3)])
            else:
                Drig = np.repeat(D[b["band"]].mean(0)[None], len(reg), 0)
                info["band_mean"] = np.round(Drig[0], 3).tolist()
            D[reg] = w * Drig + (1 - w) * D[reg]
            ext.append(info)
        rep["extremities"] = {"rule": extremities, "parts": ext}
    T = obj.V + D
    if rigid_eyes:
        eyes = []
        for e in cm.eye_rigs(obj, fr):
            if len(e["lid"]) < 4:
                eyes.append({"side": e["side"], "skipped": "only %d lid vertices" % len(e["lid"])})
                continue
            riders = np.r_[e["eye"], e["duct"]]
            T[riders], info = cm.follow(obj.V, T, e["lid"], riders, "ts")
            info.update(side=e["side"], eye_verts=int(len(e["eye"])), duct_verts=int(len(e["duct"])))
            eyes.append(info)
        rep["eyes"] = eyes
    if rigid_mouth:
        mouth = []
        for m in cm.mouth_rigs(obj, fr):
            T[m["part"]], info = cm.follow(obj.V, T, m["anchors"], m["part"], "sim")
            info.update(group=m["group"], verts=int(len(m["part"])))
            mouth.append(info)
        rep["mouth"] = mouth
    mag = np.linalg.norm(T - obj.V, axis=1)
    rep["bind_displacement_p50_p90_p99_max"] = cm.pct(mag)
    rep["seconds"] = round(time.time() - t0, 1)
    return obj, T, rep


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--bind", required=True)
    ap.add_argument("--posed", required=True)
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--wrapped")
    g.add_argument("--wrapped-rows")
    ap.add_argument("--wrapped-xform")
    ap.add_argument("--out", required=True)
    ap.add_argument("--report")
    ap.add_argument("--uv-tol", type=float, default=2e-4)
    ap.add_argument("--no-rigid-eyes", action="store_true")
    ap.add_argument("--no-rigid-mouth", action="store_true")
    ap.add_argument("--extremities", default="similarity", choices=("similarity", "translate", "free"),
                    help="hands and feet: rigid similarity (default), rigid band-mean translation, or free")
    ap.add_argument("--no-rigid-extremities", action="store_true", help="same as --extremities free")
    a = ap.parse_args(argv)
    obj, T, rep = make_target(a.bind, a.posed, a.wrapped, a.wrapped_rows, a.wrapped_xform,
                              not a.no_rigid_eyes, not a.no_rigid_mouth, not a.no_rigid_extremities, a.uv_tol,
                              extremities=a.extremities)
    rep["out"] = str(obj.write(a.out, T))
    txt = json.dumps(rep, indent=1)
    if a.report:
        Path(a.report).write_text(txt, encoding="utf-8")
    print(txt)


if __name__ == "__main__":
    main()
