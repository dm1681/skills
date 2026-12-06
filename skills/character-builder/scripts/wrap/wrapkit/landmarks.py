"""Face landmarks: head renders (resident Blender), MediaPipe detection (its own uv
environment), and lifting the 2D points onto the meshes.

Cameras are render_character head cameras (level, 85 mm, vertical 24 mm sensor) in
the target's rig frame. A GLB written in the target's glTF world but normalised by
its own bounding box (the wrap) gets the same physical camera through frame_map().
"""
import json
import subprocess
import sys
from pathlib import Path

import numpy as np

from . import WRAP_DIR, use_cm
from .glb import Caster, camera_rays, frame_map, map_camera, mk, project_points

use_cm()

# MediaPipe 478-point indices
EYE_R = [33, 7, 163, 144, 145, 153, 154, 155, 133, 173, 157, 158, 159, 160, 161, 246]
EYE_L = [362, 382, 381, 380, 374, 373, 390, 249, 263, 466, 388, 387, 386, 385, 384, 398]
BROW_R = [70, 63, 105, 66, 107, 55, 65, 52, 53, 46]
BROW_L = [300, 293, 334, 296, 336, 285, 295, 282, 283, 276]
LIPS_OUTER = [61, 185, 40, 39, 37, 0, 267, 269, 270, 409, 291, 375, 321, 405, 314, 17, 84, 181, 91, 146]
NOSTRILS = [98, 97, 2, 326, 327, 294, 278, 344, 440, 275, 4, 45, 220, 115, 48, 64]
OVAL = [10, 338, 297, 332, 284, 251, 389, 356, 454, 323, 361, 288, 397, 365, 379, 378, 400, 377, 152,
        148, 176, 149, 150, 136, 172, 58, 132, 93, 234, 127, 162, 21, 54, 103, 67, 109]
LIPS = {61, 291, 0, 17, 37, 267, 84, 314}
INNER_LIPS = {78, 95, 88, 178, 87, 14, 317, 402, 318, 324, 308, 191, 80, 81, 82, 13, 312, 311, 310, 415}
EYE_KEY = {33, 133, 159, 145, 362, 263, 386, 374}
BROWS = set(BROW_R) | set(BROW_L)
NOSE = {1, 2, 4, 5, 6, 19, 94, 97, 98, 168, 195, 197, 326, 327, 64, 294, 48, 278, 115, 344}


# ------------------------------------------------------------------ cameras

def head_camera(T, skin, ws):
    """Head camera (no azimuth) for the target, from its front-facing skin near the top."""
    hc = ws.param("head_cam")
    if isinstance(hc, dict):
        return {"distance_m": hc.get("distance", ws.param("lmk_distance")), "camera_z_m": hc["z"],
                "pivot_xy": list(hc.get("pivot", [0.0, 0.0]))}
    z_top = T.V[:, 2].max()
    m = skin & (T.c[:, 2] > z_top - 0.27) & (T.fn[:, 1] < -0.4)
    if m.sum() < 50:
        m = (T.c[:, 2] > z_top - 0.27) & (T.fn[:, 1] < -0.4)
    w = T.area[m]
    cen = (T.c[m] * w[:, None]).sum(0) / w.sum()
    return {"distance_m": float(ws.param("lmk_distance")), "camera_z_m": float(cen[2]),
            "pivot_xy": [float(cen[0]), float(cen[1] + 0.09)]}


def shots(cam0, views, res):
    out = []
    for az in views:
        c = dict(cam0, azimuth_deg=float(az), res=[res, res])
        out.append((f"az{int(az)}", c))
    return out


def render(glb_path, front, cams, out_dir, tag, samples, look="studio", engine="cycles"):
    """Render (name, camera) pairs of one GLB; cameras are in that GLB's own rig frame."""
    import bclient
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    result = {}
    with bclient.Server(None, log=str(out_dir / f"{tag}_server.log")) as srv:
        srv.call(cmd="load", path=str(Path(glb_path).resolve()), front_axis=front, samples=samples)
        sh = []
        for name, cam in cams:
            p = str(out_dir / f"{tag}_{name}.png")
            res = cam["res"]
            sh.append(dict(camera=cam, look=look, engine=engine, samples=samples, res=res, out=p))
            result[f"{tag}_{name}"] = {"glb": str(Path(glb_path).resolve()), "front": front, "camera": cam,
                                       "image": p}
        srv.call(cmd="render", shots=sh)
    return result


def detect(cams_json, out_json):
    cmd = ["uv", "run", "--quiet", str(WRAP_DIR / "lmk_detect.py"), "renders", str(cams_json), str(out_json)]
    r = subprocess.run(cmd, capture_output=True, text=True)
    print("\n".join(l for l in r.stdout.splitlines() if l.strip()), flush=True)
    if r.returncode != 0:
        print(r.stderr[-3000:], file=sys.stderr)
        raise SystemExit("lmk_detect.py failed (see above)")
    return json.loads(Path(out_json).read_text())


def target_views(ws, T, skin):
    """Render the target's head views and detect landmarks -> (cams, lmk)."""
    cam0 = head_camera(T, skin, ws)
    d = ws.p("lmk")
    cams = render(ws.input("target"), ws.input("target_front"), shots(cam0, ws.param("lmk_views"), ws.param("lmk_res")),
                  d, "target", ws.param("lmk_samples"))
    cj = ws.p("lmk", "target_cams.json")
    cj.write_text(json.dumps(cams, indent=1))
    lmk = detect(cj, ws.p("lmk", "target_lmk.json"))
    return cams, lmk


# ------------------------------------------------------------------ target face flags

def _grow(poly, k):
    c = poly.mean(0)
    return c + (poly - c) * k


def _eye_zone(P, contour, c1, c2, gx, gu, gd):
    """The eye contour grown gx along the eye's axis, gu upward (lashes, lid paint)
    and gd downward (image coordinates, v down)."""
    poly = P[contour]
    c = poly.mean(0)
    ex = P[c2] - P[c1]
    ex /= max(np.linalg.norm(ex), 1e-9)
    ey = np.array([ex[1], -ex[0]])
    if ey[1] > 0:
        ey = -ey                                   # up in the image
    rel = poly - c
    dx, dy = rel @ ex, rel @ ey
    dy = np.where(dy > 0, gu * dy, gd * dy)
    return c + np.outer(gx * dx, ex) + np.outer(dy, ey)


def target_face_flags(T, cams, lmk, ws, key="target_az0"):
    """Per target face: inside the face oval / inside a face feature (eyes, brows,
    lips, nostrils), seen from the front head camera; plus 3D iris centres and
    the lifted oval (for the chin height)."""
    import patchkit as pk
    nF = len(T.F)
    flags = {"in_oval": np.zeros(nF, bool), "in_feature": np.zeros(nF, bool), "in_lips": np.zeros(nF, bool)}
    if key not in lmk:
        print("landmarks: no face found on the target's front view; features come from colour only")
        return flags, {}
    cam = cams[key]["camera"]
    P = np.asarray(lmk[key])
    u, v, depth = project_points(cam, T.c)
    W, H = cam["res"]
    near = (u > -50) & (u < W + 50) & (v > -50) & (v < H + 50) & (depth > 0)
    idx = np.flatnonzero(near)
    # visible from the camera: the ray to the centroid hits this face first
    O, D, _ = camera_rays(cam, np.c_[u[idx], v[idx]])
    cs = Caster(T.V, T.F)
    t, tri, _ = cs.cast(O, D)
    dist = np.linalg.norm(T.c[idx] - O, axis=1)
    vis = np.isfinite(t) & ((tri == idx) | (np.abs(t - dist) < 0.002))
    idx = idx[vis]
    q = np.c_[u[idx], v[idx]]
    oval = _grow(P[OVAL], ws.param("oval_shrink"))
    flags["in_oval"][idx[pk.point_in_poly(q, oval)]] = True
    g = ws.param("feature_grow")
    gx, gu, gd = ws.param("eye_zone")
    feat = np.zeros(len(idx), bool)
    feat |= pk.point_in_poly(q, _eye_zone(P, EYE_R, 33, 133, gx, gu, gd))
    feat |= pk.point_in_poly(q, _eye_zone(P, EYE_L, 362, 263, gx, gu, gd))
    for poly in (P[BROW_R], P[BROW_L]):
        feat |= pk.point_in_poly(q, _grow(poly, g))
    lips = pk.point_in_poly(q, _grow(P[LIPS_OUTER], ws.param("lip_grow")))
    feat |= lips
    flags["in_lips"][idx[lips]] = True
    feat |= pk.point_in_poly(q, _grow(P[NOSTRILS], 1.0))
    flags["in_feature"][idx[feat]] = True
    # 3D: iris centres and the oval, lifted onto the target
    O, D, _ = camera_rays(cam, P)
    t, tri, _ = cs.cast(O, D)
    hit = O + D * t[:, None]
    info = {}
    eyes = {}
    for i_ in (468, 473):
        if np.isfinite(t[i_]):
            eyes["R" if hit[i_, 0] < 0 else "L"] = hit[i_]
    info["target_eyes"] = np.array([eyes.get("R", [np.nan] * 3), eyes.get("L", [np.nan] * 3)])
    ov = np.array(OVAL)
    ok = np.isfinite(t[ov])
    info["chin_z"] = float(hit[ov[ok], 2].min()) if ok.any() else np.nan
    # iris radius in 3D (for sampling the painted iris)
    rads = []
    for c_i, b_i in ((468, [469, 470, 471, 472]), (473, [474, 475, 476, 477])):
        if np.isfinite(t[c_i]) and np.isfinite(t[b_i]).all():
            rads.append(float(np.mean(np.linalg.norm(hit[b_i] - hit[c_i], axis=1))))
    info["iris_r"] = float(np.mean(rads)) if rads else np.nan
    return flags, info


# ------------------------------------------------------------------ wrap views

def wrap_views(ws, glb_path, target_frame):
    """Render the wrap GLB (target glTF world) with the target's head cameras."""
    tc = json.loads(ws.p("lmk", "target_cams.json").read_text())
    g = mk.GLB(str(glb_path))
    fw = mk.Frame(g.P, ws.input("target_front"))
    s, t = frame_map(target_frame, fw)
    cams = []
    for k, v in tc.items():
        name = k.split("_", 1)[1]
        cams.append((name, map_camera(v["camera"], s, t)))
    out = render(glb_path, ws.input("target_front"), cams, ws.p("lmk"), "wrap", ws.param("lmk_samples"))
    cj = ws.p("lmk", "wrap_cams.json")
    cj.write_text(json.dumps(out, indent=1))
    lmk = detect(cj, ws.p("lmk", "wrap_lmk.json"))
    return out, lmk, (s, t)


def lift_pairs(ws, T, labels, X, X0, F, reg, s_al, target_lmk, target_cams, wrap_cams, wrap_lmk, st):
    """Landmark pairs: (triangle, barycentric) on the wrap <-> target points.

    X, X0: wrap and aligned rest positions of the welded skin (target rig frame).
    Eye-contour landmarks snap to the lid-margin ring (the lids have no hole), and
    their targets move toward the painted iris centre by eye_shrink."""
    from .ws import LABELS
    use_f = np.flatnonzero(np.isin(labels, [LABELS["skin"], LABELS["feature"], LABELS["paint"]]))
    csT = Caster(T.V, T.F[use_f])
    pocket = reg["pocket"]
    rings = {"R": reg["ring_R"], "L": reg["ring_L"]}
    vert_tri = np.full(len(X), -1, np.int64)
    for k in range(3):
        vert_tri[F[::-1, k]] = np.arange(len(F))[::-1]
    s, t = st
    Xg = X * s + t                                   # wrap in its GLB's own rig frame
    csC = Caster(Xg, F)
    shrink = ws.param("eye_shrink")
    rows = []
    target_eyes = {}
    views = [k.split("_", 1)[1] for k in target_cams]
    for view in views:
        kt, kc = f"target_{view}", f"wrap_{view}"
        if kt not in target_lmk or kc not in wrap_lmk:
            continue
        pt = np.asarray(target_lmk[kt])
        O, D, back = camera_rays(target_cams[kt]["camera"], pt)
        tt, tri, _ = csT.cast(O, D)
        hitT = O + D * tt[:, None]
        okT = np.isfinite(tt)
        nT = T.fn[use_f[np.where(okT, tri, 0)]]
        cosT = np.abs((nT * back).sum(1))
        if view == "az0":
            for i_ in (468, 473):
                if okT[i_]:
                    target_eyes["R" if hitT[i_, 0] < 0 else "L"] = hitT[i_]
        pc = np.asarray(wrap_lmk[kc])
        O2, D2, back2 = camera_rays(wrap_cams[kc]["camera"], pc)
        t2, tri2, bc2 = csC.cast(O2, D2)
        okC = np.isfinite(t2)
        tt_ = np.where(okC, tri2, 0)
        fnC = np.cross(Xg[F[tt_, 1]] - Xg[F[tt_, 0]], Xg[F[tt_, 2]] - Xg[F[tt_, 0]])
        fnC /= np.maximum(np.linalg.norm(fnC, axis=1, keepdims=True), 1e-20)
        cosC = np.abs((fnC * back2).sum(1))
        for idxs in (EYE_R, EYE_L):
            for i in idxs:
                if not okT[i] or i not in EYE_KEY:
                    continue
                side = "R" if hitT[i, 0] < 0 else "L"
                ring = rings[side]
                rel = Xg[ring] - O2[i]
                dd = np.linalg.norm(rel - np.outer(rel @ D2[i], D2[i]), axis=1)
                j = int(np.argmin(dd))
                if dd[j] > 0.004 * s:
                    continue
                v_ = int(ring[j])
                ti = vert_tri[v_]
                bc = (F[ti] == v_).astype(float)
                ce = target_eyes.get(side)
                tg = hitT[i] if ce is None else ce + shrink * (hitT[i] - ce)
                rows.append((ti, bc, tg, 3.0 * cosT[i] ** 2, i, view))
        ok = okT & okC & (cosT > 0.3) & (cosC > 0.3)
        ok[np.r_[EYE_R, EYE_L]] = False
        ok[468:] = False
        ok[list(INNER_LIPS)] = False
        for i in np.flatnonzero(ok):
            if pocket[F[tri2[i]]].any():
                continue
            grp_w = 3.0 if i in LIPS else 2.0 if (i in BROWS or i in NOSE) else 0.5 if i in OVAL else 1.0
            rows.append((tri2[i], bc2[i], hitT[i], grp_w * min(cosT[i], cosC[i]) ** 2, i, view))
    if not rows:
        raise SystemExit("landmarks: no pairs (no face found on the wrap renders?)")
    tri = np.array([r[0] for r in rows])
    bary = np.array([r[1] for r in rows])
    tgt = np.array([r[2] for r in rows])
    w = np.array([r[3] for r in rows])
    idx = np.array([r[4] for r in rows])
    views = np.array([r[5] for r in rows])
    cur = (X[F[tri]] * bary[..., None]).sum(1)
    err = np.linalg.norm(cur - tgt, axis=1) * 1000
    keep = err < ws.param("lmk_outlier_mm")
    summary = {"pairs": int(len(tri)), "dropped_outliers": int((~keep).sum())}
    tri, bary, tgt, w, idx, views, err = tri[keep], bary[keep], tgt[keep], w[keep], idx[keep], views[keep], err[keep]
    for nm, S in (("eyes", set(EYE_R) | set(EYE_L)), ("lips", LIPS), ("brows", BROWS), ("nose", NOSE), ("oval", set(OVAL))):
        m = np.isin(idx, list(S))
        if m.any():
            summary[nm] = {"pairs": int(m.sum()), "gap_mm_p50": round(float(np.median(err[m])), 1),
                           "gap_mm_p90": round(float(np.percentile(err[m], 90)), 1)}
    te = np.array([target_eyes.get("R", [np.nan] * 3), target_eyes.get("L", [np.nan] * 3)])
    marks = dict(tri=tri, bary=bary, tgt=tgt, w=w, idx=idx, view=views, target_eyes=te)
    return marks, summary
