"""Pictures for judging the parameters.

  fit_overlay   front and side point splats: target (magenta; hair grey) and the
                wrapped base (green). No Blender. Written after every fit.
  sheet         close-up renders (resident Blender, studio light) of one or more GLBs
                that live in the target's glTF world, from identical physical cameras:
                head front and quarter, torso, hips front and back. Rows = GLBs.
"""
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

from .glb import frame_map, map_camera, mk
from .ws import LABELS


def _splat(P, img, colr, ax, res, x0, z0):
    H, W = img.shape[:2]
    u = ((P[:, ax] - x0) / res).astype(int)
    v = ((z0 - P[:, 2]) / res).astype(int)
    ok = (u >= 0) & (u < W) & (v >= 0) & (v < H)
    img[v[ok], u[ok]] = colr


def _surface(V, F, n, rng):
    a = 0.5 * np.linalg.norm(np.cross(V[F[:, 1]] - V[F[:, 0]], V[F[:, 2]] - V[F[:, 0]]), axis=1)
    f = rng.choice(len(F), n, p=a / a.sum())
    w = rng.dirichlet([1, 1, 1], n)
    return np.einsum("nk,nkc->nc", w, V[F[f]]), f


def fit_overlay(T, labels, X, F, path, res=0.002):
    rng = np.random.default_rng(0)
    PT, fT = _surface(T.V, T.F, 1200000, rng)
    PS, _ = _surface(X, F, 400000, rng)
    W, H = int(1.0 / res), int(1.85 / res)
    out = []
    for ax in (0, 1):
        img = np.full((H, W, 3), 25, np.uint8)
        hair = labels[fT] == LABELS["hair"]
        _splat(PT[hair], img, (90, 90, 110), ax, res, -0.5, 1.82)
        _splat(PT[~hair], img, (200, 80, 200), ax, res, -0.5, 1.82)
        _splat(PS, img, (60, 230, 90), ax, res, -0.5, 1.82)
        out.append(img)
    Image.fromarray(np.concatenate([out[0], np.zeros((H, 6, 3), np.uint8), out[1]], 1)).save(path)


def cameras(ws, X, reg, Tm):
    """Named close-up cameras in the target's rig frame, placed from the wrap itself."""
    eye = (reg["eye_c"] @ Tm[:3, :3].T + Tm[:3, 3]).mean(0)
    s = float(np.cbrt(np.linalg.det(Tm[:3, :3])))
    info = ws.derived("regions", {}).get("chest", {})
    zc = np.mean(info.get("band_z", [1.3, 1.4])) * s + Tm[2, 3]
    zh = info.get("crotch_z", 0.85) * s + Tm[2, 3] + 0.06
    cx, cy = float(np.median(X[:, 0])), float(np.median(X[:, 1]))
    res = [900, 900]
    return [
        ("head_front", {"azimuth_deg": 0.0, "distance_m": 0.75, "camera_z_m": float(eye[2]) - 0.03, "pivot_xy": [float(eye[0]), float(eye[1]) + 0.08], "res": res}),
        ("head_q", {"azimuth_deg": -40.0, "distance_m": 0.8, "camera_z_m": float(eye[2]) - 0.03, "pivot_xy": [float(eye[0]), float(eye[1]) + 0.08], "res": res}),
        ("torso", {"azimuth_deg": 0.0, "distance_m": 1.6, "camera_z_m": float(zc), "pivot_xy": [cx, cy], "res": res}),
        ("hips_front", {"azimuth_deg": 20.0, "distance_m": 1.6, "camera_z_m": float(zh), "pivot_xy": [cx, cy], "res": res}),
        ("hips_back", {"azimuth_deg": 160.0, "distance_m": 1.6, "camera_z_m": float(zh), "pivot_xy": [cx, cy], "res": res}),
    ]


def sheet(ws, glbs, cams, out_png, target_frame, samples=48, views=None):
    """Render each (label, glb) with the same physical cameras; one row per GLB."""
    import bclient
    out_png = Path(out_png)
    wd = out_png.with_suffix("")
    wd.mkdir(parents=True, exist_ok=True)
    cams = [c for c in cams if views is None or c[0] in views]
    rows = []
    with bclient.Server(None, log=str(wd / "server.log")) as srv:
        for gi, (label, g) in enumerate(glbs):
            G = mk.GLB(str(g))
            fg = mk.Frame(G.P, ws.input("target_front"))
            s, t = frame_map(target_frame, fg)
            srv.call(cmd="load", path=str(Path(g).resolve()), front_axis=ws.input("target_front"), samples=samples)
            shots = []
            for name, cam in cams:
                shots.append(dict(camera=map_camera(cam, s, t), look="studio", engine="cycles", samples=samples,
                                  res=cam["res"], out=str(wd / f"g{gi}_{name}.png")))
            srv.call(cmd="render", shots=shots)
            rows.append((label, [sh["out"] for sh in shots]))
    cw = 450
    pad = 24
    sh_ = Image.new("RGB", (cw * len(cams), (cw + pad) * len(rows)), (24, 24, 24))
    dr = ImageDraw.Draw(sh_)
    for i, (label, paths) in enumerate(rows):
        dr.text((8, i * (cw + pad) + 5), label, fill=(235, 235, 235))
        for j, p in enumerate(paths):
            im = Image.open(p).convert("RGBA")
            bg = Image.new("RGBA", im.size, (24, 24, 24, 255))
            sh_.paste(Image.alpha_composite(bg, im).convert("RGB").resize((cw, cw), Image.LANCZOS), (j * cw, i * (cw + pad) + pad))
    sh_.save(out_png)
    return [r[1] for r in rows]
