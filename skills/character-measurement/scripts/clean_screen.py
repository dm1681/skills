"""Screen-space half of clean.py: locked close-up cameras, a ray-cast "flat" (unlit
base colour) and "clay" (stored normals, depth, back faces) for every shot, and the
screen detectors that run on them.

Nothing here needs Blender. The studio look is rendered by clean_render.py from the
same camera matrices, so a pixel means the same surface point in all three looks.

Units: shots are framed at a fixed screen scale (px per character millimetre at the
focus point). Pixel thresholds are written in millimetres and converted with that
scale; colour differences are CIE76 delta-E in CIE Lab (2.3 noticeable, 5 clear,
10 obvious).
"""
import math

import numpy as np

LENS_MM = 85.0
SENSOR_MM = 24.0
TARGET_H = 1.75
DE_NOTICEABLE, DE_CLEAR, DE_OBVIOUS = 2.3, 5.0, 10.0


# ------------------------------------------------------------------------- colour

def srgb_to_linear(c):
    c = np.asarray(c, np.float32)
    return np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4).astype(np.float32)


def linear_to_srgb(c):
    c = np.clip(np.asarray(c, np.float32), 0, 1)
    return np.where(c <= 0.0031308, c * 12.92, 1.055 * np.power(c, 1 / 2.4) - 0.055).astype(np.float32)


_M = np.array([[0.4124564, 0.3575761, 0.1804375],
               [0.2126729, 0.7151522, 0.0721750],
               [0.0193339, 0.1191920, 0.9503041]], np.float32)
_WHITE = np.array([0.95047, 1.0, 1.08883], np.float32)


def lab(rgb01):
    """sRGB in [0, 1] (any shape (..., 3)) -> CIE Lab (D65), float32."""
    lin = srgb_to_linear(rgb01)
    xyz = lin @ _M.T / _WHITE
    f = np.where(xyz > 0.008856, np.cbrt(xyz), 7.787 * xyz + 16 / 116)
    L = 116 * f[..., 1] - 16
    a = 500 * (f[..., 0] - f[..., 1])
    b = 200 * (f[..., 1] - f[..., 2])
    return np.stack([L, a, b], -1).astype(np.float32)


def luminance(rgb01):
    lin = srgb_to_linear(rgb01)
    return lin[..., 0] * 0.2126 + lin[..., 1] * 0.7152 + lin[..., 2] * 0.0722


# ------------------------------------------------------------------------- camera

def look_at(loc, target):
    """Camera-to-world matrix with -Z toward the target and +Y as close to world Z
    as possible: what Blender's to_track_quat('-Z', 'Y') gives."""
    loc, target = np.asarray(loc, float), np.asarray(target, float)
    f = target - loc
    f /= np.linalg.norm(f)
    r = np.cross(f, [0.0, 0.0, 1.0])
    if np.linalg.norm(r) < 1e-6:
        r = np.array([1.0, 0.0, 0.0])
    r /= np.linalg.norm(r)
    u = np.cross(r, f)
    M = np.eye(4)
    M[:3, 0], M[:3, 1], M[:3, 2], M[:3, 3] = r, u, -f, loc
    return M


def make_shot(name, focus, az, el, frame_mm, px_mm, kind="closeup", region=None, lens=LENS_MM):
    """A camera framing `frame_mm` (w, h) around `focus` at `px_mm` screen px per
    character mm, orbiting at azimuth `az` (toward the character's left) and
    elevation `el`, in degrees."""
    fw, fh = (frame_mm, frame_mm) if np.isscalar(frame_mm) else frame_mm
    W, H = int(round(fw * px_mm)), int(round(fh * px_mm))
    f_px = lens / SENSOR_MM * H
    d = f_px / px_mm / 1000.0
    a, e = math.radians(az), math.radians(el)
    focus = np.asarray(focus, float)
    loc = focus + d * np.array([math.sin(a) * math.cos(e), -math.cos(a) * math.cos(e), math.sin(e)])
    M = look_at(loc, focus)
    return {"name": name, "kind": kind, "region": region or name.split("_")[0],
            "focus": [round(float(v), 5) for v in focus], "azimuth_deg": float(az), "elevation_deg": float(el),
            "frame_mm": [float(fw), float(fh)], "px_per_mm": float(px_mm), "res": [W, H],
            "distance_m": round(d, 5), "lens_mm": lens, "sensor_mm": SENSOR_MM,
            "location": [round(float(v), 5) for v in loc], "matrix_world": M.tolist()}


def orbit_shot(shot, d_az, d_el=0.0, around=None, res=None, name=None):
    """The same camera turned d_az degrees about a point (default its focus),
    keeping distance and scale: the +-20 degree persistence views."""
    c = np.asarray(around if around is not None else shot["focus"], float)
    loc = np.asarray(shot["location"], float)
    v = loc - c
    r = np.linalg.norm(v)
    az = math.atan2(v[0], -v[1]) + math.radians(d_az)
    el = math.asin(np.clip(v[2] / r, -1, 1)) + math.radians(d_el)
    new = dict(shot)
    new["location"] = (c + r * np.array([math.sin(az) * math.cos(el), -math.cos(az) * math.cos(el),
                                         math.sin(el)])).tolist()
    new["matrix_world"] = look_at(new["location"], c).tolist()
    new["focus"] = c.tolist()
    if res is not None:
        new["res"] = list(res)
    new["name"] = name or f"{shot['name']}@{d_az:+g}"
    return new


def _tan(shot):
    W, H = shot["res"]
    tv = (shot.get("sensor_mm", SENSOR_MM) / 2) / shot.get("lens_mm", LENS_MM)
    return tv * W / H, tv


def project(shot, P):
    """(N, 3) rig points -> (N, 2) continuous pixel coords and (N,) camera depth."""
    M = np.asarray(shot["matrix_world"])
    q = (np.asarray(P, float) - M[:3, 3]) @ M[:3, :3]
    th, tv = _tan(shot)
    W, H = shot["res"]
    z = -q[:, 2]
    x = (q[:, 0] / np.maximum(z, 1e-9)) / th
    y = (q[:, 1] / np.maximum(z, 1e-9)) / tv
    return np.c_[(x + 1) / 2 * W, (1 - y) / 2 * H], z


def pixel_rays(shot, ss=1, window=None):
    """Unit rays (origins, dirs) through pixel centres, ss x ss per pixel. window =
    (x0, y0, x1, y1) restricts to a pixel box. Returns arrays shaped (h*ss, w*ss, 3)."""
    W, H = shot["res"]
    x0, y0, x1, y1 = window or (0, 0, W, H)
    th, tv = _tan(shot)
    xs = ((x0 + (np.arange((x1 - x0) * ss) + 0.5) / ss) / W * 2 - 1) * th
    ys = (1 - (y0 + (np.arange((y1 - y0) * ss) + 0.5) / ss) / H * 2) * tv
    M = np.asarray(shot["matrix_world"])
    R = M[:3, :3].astype(np.float32)
    # d = R @ (x, y, -1), built per axis without a 3-D meshgrid
    d = (xs.astype(np.float32)[None, :, None] * R[:, 0] + ys.astype(np.float32)[:, None, None] * R[:, 1]
         - R[:, 2])
    d /= np.sqrt((d * d).sum(-1, keepdims=True))
    o = np.broadcast_to(M[:3, 3].astype(np.float32), d.shape)
    return o, d


# ------------------------------------------------------------------------ shots

def landmarks(V, F=None):
    """Focus points from rig-frame vertices (1.75 m, facing -Y, feet on z=0)."""
    H = TARGET_H
    z_chin = H * (1 - 1 / 7.5)
    band = V[V[:, 2] >= z_chin]
    hp = np.median(band[:, :2], axis=0)
    out = {"head": [float(hp[0]), float(hp[1]), (H + z_chin) / 2 - 0.01], "chin_z": z_chin}
    arm = V[(V[:, 2] > 0.35 * H) & (V[:, 2] < 0.85 * H)]
    for side, sgn in (("hand_l", 1), ("hand_r", -1)):
        ext = arm[np.argmax(sgn * arm[:, 0])]
        near = arm[np.linalg.norm(arm - ext, axis=1) < 0.09]
        out[side] = np.median(near, axis=0).tolist()
    for name, zf in (("hips", 0.52), ("chest", 0.72)):
        sl = V[np.abs(V[:, 2] - zf * H) < 0.02]
        out[name] = [0.0, float(np.median(sl[:, 1])) if len(sl) else 0.0, zf * H]
    neck_z = z_chin - 0.05
    sl = V[np.abs(V[:, 2] - neck_z) < 0.015]
    sl = sl[np.abs(sl[:, 0] - hp[0]) < 0.08] if len(sl) else sl
    out["neck"] = [float(hp[0]), float(np.median(sl[:, 1])) if len(sl) else float(hp[1]), neck_z]
    low = V[V[:, 2] < 0.06 * H]
    for side, sgn in (("foot_l", 1), ("foot_r", -1)):
        s = low[sgn * low[:, 0] > 0.0]
        out[side] = (np.median(s, axis=0) + [0, 0, 0.02]).tolist() if len(s) else [sgn * 0.12, 0.0, 0.05]
    xy = V[:, :2]
    out["half_width"] = float(np.abs(xy).max())
    return out


def build_shots(V, px_mm=6.0, fast=False, sweep_px_mm=2.0):
    """The locked shot list (close-ups at px_mm, plus a coarse azimuth sweep)."""
    L = landmarks(V)
    hd = L["head"]
    s = []
    head = [("front", 0, 0), ("q_left", 45, 0), ("q_right", -45, 0)]
    if not fast:
        head += [("left", 90, 0), ("right", -90, 0), ("back", 180, 0), ("top", 0, 60), ("below", 0, -35)]
    for nm, az, el in head:
        s.append(make_shot(f"head_{nm}", hd, az, el, 260, px_mm, region="head"))
    hands = [("hand_l", 90, "back"), ("hand_r", -90, "back")] if not fast else [("hand_l", 90, "back")]
    if not fast:
        hands += [("hand_l", 30, "front"), ("hand_r", -30, "front")]
    for side, az, tag in hands:
        s.append(make_shot(f"{side}_{tag}", L[side], az, 0, 200, px_mm, region="hand"))
    s.append(make_shot("hips_front", L["hips"], 0, 0, 340, px_mm, region="hips"))
    if not fast:
        s.append(make_shot("hips_back", L["hips"], 180, 0, 340, px_mm, region="hips"))
        s.append(make_shot("hips_q_left", L["hips"], 45, 0, 340, px_mm, region="hips"))
        s.append(make_shot("chest_front", L["chest"], 0, 0, 340, px_mm, region="chest"))
        s.append(make_shot("neck_front", L["neck"], 0, -10, 200, px_mm, region="neck"))
        s.append(make_shot("neck_back", L["neck"], 180, 0, 200, px_mm, region="neck"))
        s.append(make_shot("foot_l", L["foot_l"], 25, 35, 240, px_mm, region="foot"))
        s.append(make_shot("foot_r", L["foot_r"], -25, 35, 240, px_mm, region="foot"))
        w = 2 * L["half_width"] * 1000 + 80
        for az in range(0, 360, 45):
            s.append(make_shot(f"sweep_{az:03d}", [0.0, 0.0, TARGET_H / 2], az, 0, (w, TARGET_H * 1000 + 50),
                               sweep_px_mm, kind="sweep", region="body"))
    return {s_["name"]: s_ for s_ in s}, L


# ---------------------------------------------------------------------- raycaster

class Caster:
    """Open3D ray casting on the rig-frame mesh: per-pixel face, depth, normals,
    UVs and base colour, through the same cameras the studio renders use."""

    def __init__(self, M, faces):
        import open3d as o3d
        self.o3d = o3d
        self.M = M                      # clean_mesh.Model
        self.faces = np.asarray(faces, np.int64)   # global face ids in the scene
        scn = o3d.t.geometry.RaycastingScene()
        tm = o3d.t.geometry.TriangleMesh()
        tm.vertex.positions = o3d.core.Tensor(M.V.astype(np.float32))
        tm.triangle.indices = o3d.core.Tensor(M.F[self.faces].astype(np.int32))
        scn.add_triangles(tm)
        self.scene = scn

    def cast(self, o, d):
        sh = d.shape[:-1]
        r = np.concatenate([o.reshape(-1, 3), d.reshape(-1, 3)], 1).astype(np.float32)
        ans = self.scene.cast_rays(self.o3d.core.Tensor(r))
        t = ans["t_hit"].numpy()
        pid = ans["primitive_ids"].numpy().astype(np.int64)
        hit = np.isfinite(t)
        face = np.where(hit, self.faces[np.where(hit, pid, 0)], -1)
        uvb = ans["primitive_uvs"].numpy()
        gn = ans["primitive_normals"].numpy()
        return {"t": np.where(hit, t, np.inf).reshape(sh), "face": face.reshape(sh),
                "bary": uvb.reshape(sh + (2,)), "gn": gn.reshape(sh + (3,)),
                "dir": d.reshape(sh + (3,)).astype(np.float32), "org": o.reshape(sh + (3,)).astype(np.float32)}


def _weights(h):
    b = h["bary"]
    w = np.empty(b.shape[:-1] + (3,), np.float32)
    w[..., 1:] = b
    w[..., 0] = 1 - b[..., 0] - b[..., 1]
    return w


def shade(caster, shot, ss=2, window=None):
    """Flat (unlit base colour), clay inputs and masks for one shot (or a pixel
    window of it). Geometry comes from one ray per pixel centre; colour is
    supersampled ss x ss (a box filter, like a render's anti-aliasing).
    Returns a dict of HxW arrays."""
    M = caster.M
    o, d = pixel_rays(shot, 1, window)
    h = caster.cast(o, d)
    face = h["face"]
    hit = face >= 0
    fs = np.where(hit, face, 0)
    w = _weights(h)
    nrm = np.einsum("hwij,hwi->hwj", M.fnrm[fs], w)
    gn = h["gn"]
    nn = np.linalg.norm(nrm, axis=-1, keepdims=True)
    nrm = np.where(nn > 1e-6, nrm / np.maximum(nn, 1e-12), gn)
    back = ((gn * h["dir"]).sum(-1) > 0) & hit
    out = {"face": face, "cls": np.where(hit, M.face_class_id[fs], -1),
           "depth": np.where(hit, h["t"], np.nan), "normal": np.where(hit[..., None], nrm, 0).astype(np.float32),
           "gnormal": gn, "back": back, "dir": h["dir"],
           "pos": h["org"] + h["dir"] * np.where(hit, h["t"], 0)[..., None]}
    if ss > 1:
        o2, d2 = pixel_rays(shot, ss, window)
        h2 = caster.cast(o2, d2)
        f2 = h2["face"]
        hit2 = f2 >= 0
        fs2 = np.where(hit2, f2, 0)
        uv2 = np.einsum("hwij,hwi->hwj", M.fuv[fs2], _weights(h2))
        col = M.sample_base(fs2, uv2)
        col[~hit2] = 0
        import cv2
        hh, ww = face.shape
        cov = cv2.resize(hit2.astype(np.float32), (ww, hh), interpolation=cv2.INTER_AREA)
        colm = cv2.resize(col, (ww, hh), interpolation=cv2.INTER_AREA)
        colm = colm / np.maximum(cov[..., None], 1e-6)
    else:
        uv = np.einsum("hwij,hwi->hwj", M.fuv[fs], w)
        colm = np.where(hit[..., None], M.sample_base(fs, uv), 0)
        cov = hit.astype(np.float32)
    out["cov"] = cov
    out["flat"] = np.clip(colm, 0, 1).astype(np.float32)
    return out


def clay_image(S):
    """A clay look from the stored normals: grey Lambert under a key and fill fixed
    to the camera, back faces red (a hole or fold seen from this camera)."""
    n = S["normal"]
    v = -S["dir"]
    n = np.where(((n * v).sum(-1) < 0)[..., None], -n, n)
    # light directions in world space, built from the view direction
    up = np.array([0.0, 0.0, 1.0])
    vv = v.reshape(-1, 3).mean(0)
    vv /= np.linalg.norm(vv)
    r = np.cross(up, vv)
    r = r / max(np.linalg.norm(r), 1e-9) if np.linalg.norm(r) > 1e-6 else np.array([1.0, 0, 0])
    u = np.cross(vv, r)
    key = vv * 0.75 + r * 0.45 + u * 0.5
    fill = vv * 0.8 - r * 0.55 + u * 0.1
    key /= np.linalg.norm(key)
    fill /= np.linalg.norm(fill)
    sh = 0.12 + 0.68 * np.clip((n * key).sum(-1), 0, 1) + 0.25 * np.clip((n * fill).sum(-1), 0, 1)
    base = np.array([0.62, 0.60, 0.58], np.float32)
    img = linear_to_srgb(sh[..., None] * srgb_to_linear(base))
    img = np.where(S["back"][..., None] > 0, np.array([1.0, 0.0, 0.0], np.float32), img)
    return np.where(S["cov"][..., None] > 0, img, 0.0).astype(np.float32)


def shaded_image(S):
    """Flat albedo under the clay light: a photo-like input for the face landmarker."""
    c = clay_image(S)
    shade_ = srgb_to_linear(c).mean(-1, keepdims=True) / srgb_to_linear(np.array([0.6], np.float32))
    return linear_to_srgb(np.clip(srgb_to_linear(S["flat"]) * shade_ * 0.9, 0, 1))


# ------------------------------------------------------------------ face features

FACE_MODEL_URL = ("https://storage.googleapis.com/mediapipe-models/face_landmarker/face_landmarker/float16/1/"
                  "face_landmarker.task")
_landmarker = {}


def face_landmarker():
    """MediaPipe FaceLandmarker (cached model under ~/.cache/character-measurement),
    or None when MediaPipe or the model is unavailable."""
    if "lm" in _landmarker:
        return _landmarker["lm"]
    _landmarker["lm"] = None
    try:
        import os
        import urllib.request
        from mediapipe.tasks import python as mpt
        from mediapipe.tasks.python import vision
        path = os.path.expanduser("~/.cache/character-measurement/mediapipe/face_landmarker.task")
        if not os.path.exists(path):
            os.makedirs(os.path.dirname(path), exist_ok=True)
            urllib.request.urlretrieve(FACE_MODEL_URL, path)
        opts = vision.FaceLandmarkerOptions(base_options=mpt.BaseOptions(model_asset_path=path), num_faces=1,
                                            min_face_detection_confidence=0.2, min_face_presence_confidence=0.2)
        _landmarker["lm"] = (vision.FaceLandmarker.create_from_options(opts), vision.FaceLandmarksConnections)
    except Exception as e:  # noqa: BLE001 -- report-only fallback, recorded by the caller
        _landmarker["error"] = repr(e)
    return _landmarker["lm"]


def face_feature_mask(img01, px_mm):
    """Eyes (+2.5 mm for lash line and liner), brows (+2 mm) and lips (+1.5 mm) as a
    pixel mask, from MediaPipe face landmarks; None when no face is found."""
    import cv2
    got = face_landmarker()
    if got is None:
        return None
    lm, C = got
    import mediapipe as mp
    img = np.ascontiguousarray((np.clip(img01, 0, 1) * 255).astype(np.uint8))
    res = lm.detect(mp.Image(image_format=mp.ImageFormat.SRGB, data=img))
    if not res.face_landmarks:
        return None
    H, W = img.shape[:2]
    pts = np.array([[p.x * W, p.y * H] for p in res.face_landmarks[0]], np.float32)
    mask = np.zeros((H, W), np.uint8)
    for conns, grow_mm in ((C.FACE_LANDMARKS_LEFT_EYE, 2.5), (C.FACE_LANDMARKS_RIGHT_EYE, 2.5),
                           (C.FACE_LANDMARKS_LEFT_EYEBROW, 2.0), (C.FACE_LANDMARKS_RIGHT_EYEBROW, 2.0),
                           (C.FACE_LANDMARKS_LIPS, 1.5)):
        idx = sorted({c.start for c in conns} | {c.end for c in conns})
        hull = cv2.convexHull(pts[idx]).astype(np.int32)
        m = np.zeros_like(mask)
        cv2.fillConvexPoly(m, hull, 1)
        k = max(1, int(round(grow_mm * px_mm)))
        m = cv2.dilate(m, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * k + 1, 2 * k + 1)))
        mask |= m
    return mask > 0




class FeaturePoints:
    """Face features (eyes, brows, lips) found by MediaPipe in the head shots, kept
    as rig-frame points so any other view can mask them by position."""

    def __init__(self):
        self.P = []
        self.tree = None

    def add(self, S, mask, step=3):
        ys, xs = np.nonzero(mask[::step, ::step])
        ys, xs = ys * step, xs * step
        ok = S["cov"][ys, xs] >= 0.999
        self.P.append(S["pos"][ys[ok], xs[ok]])
        self.tree = None

    def mask(self, S, radius_m=0.0015):
        if not self.P or not sum(len(p) for p in self.P):
            return None
        from scipy.spatial import cKDTree
        if self.tree is None:
            self.tree = cKDTree(np.concatenate(self.P))
        P = self.tree.data
        lo, hi = P.min(0) - 0.01, P.max(0) + 0.01
        pos = S["pos"]
        cand = (S["cov"] >= 0.5) & np.all((pos >= lo) & (pos <= hi), axis=-1)
        out = np.zeros(cand.shape, bool)
        ys, xs = np.nonzero(cand)
        if len(ys):
            d, _ = self.tree.query(pos[ys, xs], distance_upper_bound=radius_m)
            out[ys[np.isfinite(d)], xs[np.isfinite(d)]] = True
        return out


# ---------------------------------------------------------------------- detectors

def _disk(r):
    import cv2
    r = max(1, int(round(r)))
    return cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * r + 1, 2 * r + 1))


def _pairs(x, ax):
    """(previous, next) neighbours along an axis, cropped to the interior."""
    if ax == 0:
        return x[:-2, 1:-1], x[2:, 1:-1]
    return x[1:-1, :-2], x[1:-1, 2:]


def _pad(core, shape, fill=0):
    out = np.full(shape, fill, core.dtype)
    out[1:-1, 1:-1] = core
    return out


def skin_mask(S, M, labimg, px_mm):
    """Visible skin: the skin material (named meshes) or skin colour (single
    material; closed over 2 mm so painted lines and streaks inside skin count as
    skin), on fully covered pixels."""
    import cv2
    body = S["cov"] >= 0.999
    if not M.single_material:
        return (S["cls"] == 0) & body, "material"
    sk = M.skin_mask_colors(labimg) & body & (S["cls"] >= 0)
    sk = cv2.morphologyEx(sk.astype(np.uint8), cv2.MORPH_OPEN, _disk(1)) > 0
    sk = cv2.morphologyEx(sk.astype(np.uint8), cv2.MORPH_CLOSE, _disk(1.0 * px_mm)) > 0
    return sk & body, "colour"


def geometry_edges(S, px_mm, rules):
    """Where the geometry itself makes an edge: stored normals turning more than
    geo_edge_deg across 2 px, depth steps (occlusion), background, part borders."""
    import cv2
    N = S["normal"]
    sh = N.shape[:2]
    dmin = np.ones((sh[0] - 2, sh[1] - 2), np.float32)
    for ax in (0, 1):
        a, b = _pairs(N, ax)
        dmin = np.minimum(dmin, (a * b).sum(-1))              # smallest dot = largest turn
    ang = _pad(np.degrees(np.arccos(np.clip(dmin, -1, 1))).astype(np.float32), sh)
    D = np.nan_to_num(S["depth"], nan=1e3).astype(np.float32) * 1000
    jump = np.zeros_like(ang[1:-1, 1:-1])
    for ax in (0, 1):
        a, b = _pairs(D, ax)
        jump = np.maximum(jump, np.abs(a - b))
    jump = _pad(jump, sh)
    cls = S["cls"]
    part = np.zeros((sh[0] - 2, sh[1] - 2), bool)
    for ax in (0, 1):
        a, b = _pairs(cls, ax)
        part |= (a != b)
    part = _pad(part, sh, True)
    geo = (ang >= rules["geo_edge_deg"]) | (jump >= rules["depth_jump_mm"]) | part | (S["cov"] < 0.999)
    geo = cv2.dilate(geo.astype(np.uint8), _disk(max(2, round(0.34 * px_mm)))) > 0
    return geo, ang


def colour_edges(labimg):
    """CIE76 step between pixels two apart (x or y)."""
    sh = labimg.shape[:2]
    de = np.zeros((sh[0] - 2, sh[1] - 2), np.float32)
    for ax in (0, 1):
        a, b = _pairs(labimg, ax)
        d = a - b
        de = np.maximum(de, (d * d).sum(-1))
    return _pad(np.sqrt(de), sh)


def local_mean(x, m, sigma):
    """Mean of x over mask m within a Gaussian window (normalised convolution),
    computed at a quarter of the resolution."""
    import cv2
    H, W = m.shape
    f = 4 if min(H, W) >= 64 else 1
    small = (max(W // f, 1), max(H // f, 1))
    mf = cv2.resize(m.astype(np.float32), small, interpolation=cv2.INTER_AREA)
    w = cv2.GaussianBlur(mf, (0, 0), sigma / f)
    chans = x[..., None] if x.ndim == 2 else x
    out = []
    for c in range(chans.shape[-1]):
        xs = cv2.resize(chans[..., c] * m, small, interpolation=cv2.INTER_AREA)
        v = cv2.GaussianBlur(xs, (0, 0), sigma / f) / np.maximum(w, 1e-4)
        out.append(cv2.resize(v, (W, H), interpolation=cv2.INTER_LINEAR))
    return np.stack(out, -1) if x.ndim == 3 else out[0]


def detect(S, shot, M, rules, features=None):
    """Screen detectors on one shot. features: bool mask of face features (eyes,
    brows, lips) or None. Returns (stats, findings, overlay masks).

    Close-ups (6 px/mm) can resolve a 0.33 mm step, so a long spurious edge there
    is a FAIL; the coarse sweep cannot, so everything it finds needs review."""
    import cv2
    px_mm = shot["px_per_mm"]
    coarse = shot.get("kind") == "sweep"
    if coarse:   # the coarse sweep reports only what is large enough to read at 2 px/mm
        rules = {**rules, "edge_len_mm": 3 * rules["edge_len_mm"], "foreign_min_mm2": 4 * rules["foreign_min_mm2"],
                 "streak_len_mm": 2 * rules["streak_len_mm"]}
    labimg = lab(S["flat"])
    skin, how = skin_mask(S, M, labimg, px_mm)
    body = S["cov"] >= 0.999
    side = max(2, int(round(rules["edge_side_mm"] * px_mm)))
    skin2 = cv2.erode(skin.astype(np.uint8), _disk(side)) > 0          # skin on both sides
    feat = features if features is not None else np.zeros(skin.shape, bool)
    geo, ang = geometry_edges(S, px_mm, rules)
    de = colour_edges(labimg)
    stats = {"skin_px": int(skin.sum()), "skin_mask": how, "px_per_mm": px_mm,
             "face_feature_px": None if features is None else int(features.sum())}
    finds, masks = [], {"_skin": skin}
    soft = "NEEDS_REVIEW" if (features is not None or not shot["name"].startswith("head")) else "REPORT"

    def comps(mask, min_px):
        n, lab_, st, _ = cv2.connectedComponentsWithStats(mask.astype(np.uint8), connectivity=8)
        for i in range(1, n):
            if st[i, cv2.CC_STAT_AREA] < min_px:
                continue
            x0, y0, w, h = st[i, 0], st[i, 1], st[i, 2], st[i, 3]
            yield (lab_[y0:y0 + h, x0:x0 + w] == i), x0, y0, w, h

    def add(det, cm_, x0, y0, verdict, value, unit, severity, note, size_mm, extra=None):
        ys, xs = np.nonzero(cm_)
        cy, cx = ys.mean(), xs.mean()
        k = np.argmin((ys - cy) ** 2 + (xs - cx) ** 2)
        y, x = int(ys[k]) + y0, int(xs[k]) + x0
        f = {"check": det, "detector": det, "verdict": verdict, "value": round(float(value), 2), "unit": unit,
             "severity": int(severity), "size_mm": round(float(size_mm), 1), "note": note,
             "rig": [round(float(v), 4) for v in S["pos"][y, x]], "view": shot["name"], "px": [x, y],
             "bbox_px": [int(xs.min()) + x0, int(ys.min()) + y0, int(xs.max()) + x0 + 1, int(ys.max()) + y0 + 1],
             "in_face_feature": round(float(feat[ys + y0, xs + x0].mean()), 2)}
        if extra:
            f.update(extra)
        finds.append(f)

    def sub(a, x0, y0, w, h):
        return a[y0:y0 + h, x0:x0 + w]

    # 1. spurious edges: a colour edge with no geometry under it, skin on both sides
    spur = (de >= rules["edge_de"]) & ~geo & skin2
    keep = np.zeros(spur.shape, bool)
    for cm_, x0, y0, w, h in comps(spur, 3):
        length = max(w, h) / px_mm
        if length < rules["edge_len_mm"]:
            continue
        sub(keep, x0, y0, w, h)[cm_] = True
        dv = float(sub(de, x0, y0, w, h)[cm_].mean())
        in_feat = float(sub(feat, x0, y0, w, h)[cm_].mean())
        fail = length >= rules["spur_fail_len_mm"] and in_feat < 0.5 and not coarse
        add("spurious_edges", cm_, x0, y0, "FAIL" if fail else "NEEDS_REVIEW", dv, "delta-E",
            3 if dv > DE_OBVIOUS else 2,
            f"colour edge with no geometry edge under it, {length:.1f} mm long, skin on both sides"
            + (" (inside a face feature)" if in_feat >= 0.5 else "") + (" (coarse sweep)" if coarse else ""),
            length)
    masks["spurious_edges"] = keep
    stats["spurious_edge_mm"] = round(float(keep.sum()) / px_mm / 2, 1)

    # 2. foreign colour: obvious departure from the local skin colour (15 mm window)
    core = cv2.erode(skin.astype(np.uint8), _disk(1)) > 0
    loc = local_mean(labimg, core, rules["foreign_window_mm"] * px_mm / 2)
    dE = np.sqrt(((labimg - loc) ** 2).sum(-1))
    foreign = core & (dE > rules["foreign_de"]) & ~feat
    keep = np.zeros(foreign.shape, bool)
    for cm_, x0, y0, w, h in comps(foreign, int(rules["foreign_min_mm2"] * px_mm ** 2)):
        sub(keep, x0, y0, w, h)[cm_] = True
        area = cm_.sum() / px_mm ** 2
        add("foreign_colour", cm_, x0, y0, soft, float(sub(dE, x0, y0, w, h)[cm_].mean()), "delta-E from local skin",
            2, f"{area:.1f} mm^2 far from the surrounding skin colour", math.sqrt(area),
            {"lab": [round(float(v), 1) for v in sub(labimg, x0, y0, w, h)[cm_].mean(0)]})
    masks["foreign_colour"] = keep

    # 3. thin streaks, dark (tear streaks, liner smears) and bright (torn-paper ridges)
    g = labimg[..., 0] / 100.0
    streak = np.zeros(g.shape, bool)
    for w_mm in (0.5, 0.9, 1.5):
        w = max(3, int(round(w_mm * px_mm)) | 1)
        se = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (w, w))
        dark = cv2.morphologyEx(g, cv2.MORPH_CLOSE, se) - g
        bright = g - cv2.morphologyEx(g, cv2.MORPH_OPEN, se)
        streak |= ((dark > rules["streak_dL"] / 100) | (bright > rules["streak_dL"] / 100)) & core
    streak &= ~feat
    keep = np.zeros(streak.shape, bool)
    for cm_, x0, y0, w, h in comps(streak, 3):
        length = max(w, h) / px_mm
        width = cm_.sum() / max(max(w, h), 1) / px_mm
        if length < rules["streak_len_mm"] or width > 2.0:
            continue
        sub(keep, x0, y0, w, h)[cm_] = True
        Lc, Ll = sub(labimg[..., 0], x0, y0, w, h)[cm_], sub(loc[..., 0], x0, y0, w, h)[cm_]
        polarity = "dark" if Lc.mean() < Ll.mean() else "bright"
        add("thin_streaks", cm_, x0, y0, soft, float(np.abs(Lc - Ll).mean()), "L* from local", 2,
            f"thin {polarity} streak, {length:.1f} mm long, {width:.1f} mm wide", length)
    masks["thin_streaks"] = keep

    # 4. back faces of the closed surface seen from outside: a hole or a fold. The
    #    defect sits where the line of sight enters, at the depth of the front-facing
    #    surface around the patch, not on the inner wall it shows
    closed_id = 1 if M.single_material else 0
    back = S["back"] & (S["cls"] == closed_id)
    keep = np.zeros(back.shape, bool)
    cam = np.asarray(shot["location"], np.float32)
    for cm_, x0, y0, w, h in comps(back, 3):
        sub(keep, x0, y0, w, h)[cm_] = True
        area = cm_.sum() / px_mm ** 2
        m = 6
        X0, Y0 = max(x0 - m, 0), max(y0 - m, 0)
        X1, Y1 = min(x0 + w + m, back.shape[1]), min(y0 + h + m, back.shape[0])
        win = np.zeros((Y1 - Y0, X1 - X0), bool)
        win[y0 - Y0:y0 - Y0 + h, x0 - X0:x0 - X0 + w] = cm_
        ring = (cv2.dilate(win.astype(np.uint8), _disk(4)) > 0) & ~win & ~back[Y0:Y1, X0:X1] & \
            (S["cov"][Y0:Y1, X0:X1] >= 0.999)
        ys, xs = np.nonzero(cm_)
        cy, cx = int(ys.mean()) + y0, int(xs.mean()) + x0
        extra = None
        if ring.any():
            dep = float(np.nanmedian(S["depth"][Y0:Y1, X0:X1][ring]))
            extra = {"rig": [round(float(v), 4) for v in cam + S["dir"][cy, cx] * dep], "px": [cx, cy]}
        add("backfaces", cm_, x0, y0, "FAIL", float(area), "mm^2",
            3 if area * rules["display_px_mm"] ** 2 >= 1 else 2,
            f"inside of the surface visible from outside ({area:.2f} mm^2): a hole, a fold or flipped faces",
            math.sqrt(area), extra)
    masks["backfaces"] = keep
    stats["backface_mm2"] = round(float(keep.sum()) / px_mm ** 2, 2)

    # dense fields: six or more short findings of one detector whose masks touch
    # within dense_link_mm are texture (hair strands, pores, painted stipple), not
    # separate defects: one region finding for the reviewer. Long ones stay.
    for det in ("spurious_edges", "foreign_colour", "thin_streaks"):
        fs = [f for f in finds if f["detector"] == det and f["size_mm"] < rules["dense_keep_mm"]]
        if len(fs) < rules["dense_min"]:
            continue
        r = max(1, int(round(rules["dense_link_mm"] * px_mm / 2)))
        _, fld = cv2.connectedComponents((cv2.dilate(masks[det].astype(np.uint8), _disk(r)) > 0).astype(np.uint8))
        groups = {}
        for f in fs:
            groups.setdefault(int(fld[f["px"][1], f["px"][0]]), []).append(f)
        for members in groups.values():
            if len(members) < rules["dense_min"]:
                continue
            ids = {id(m) for m in members}
            finds[:] = [f for f in finds if id(f) not in ids]
            members.sort(key=lambda f: (f["verdict"] != "FAIL", -f["severity"], -f["size_mm"]))
            best = dict(members[0])
            bb = np.array([m["bbox_px"] for m in members])
            box = [int(bb[:, 0].min()), int(bb[:, 1].min()), int(bb[:, 2].max()), int(bb[:, 3].max())]
            ext = math.hypot(box[2] - box[0], box[3] - box[1]) / px_mm
            best.update(verdict="NEEDS_REVIEW" if any(m["verdict"] != "REPORT" for m in members) else "REPORT",
                        severity=min(best["severity"], 2), value=len(members), unit="findings in the field",
                        size_mm=round(ext, 1), bbox_px=box, dense=True,
                        note=f"{len(members)} short {det.replace('_', ' ')} in one {ext:.0f} mm field: dense "
                             "texture (hair, pores, painted detail) or one large defect; judge the region")
            finds.append(best)

    # 5. inner parts on show (teeth, tongue): an open mouth, or lips that do not close
    mouth = (S["cls"] == 3) & body
    stats["inner_parts_mm2"] = round(float(mouth.sum()) / px_mm ** 2, 2)
    if mouth.sum() / px_mm ** 2 >= rules["inner_min_mm2"]:
        for cm_, x0, y0, w, h in comps(mouth, int(rules["inner_min_mm2"] * px_mm ** 2)):
            area = cm_.sum() / px_mm ** 2
            add("inner_parts", cm_, x0, y0, "NEEDS_REVIEW", float(area), "mm^2", 2,
                f"teeth or tongue visible ({area:.1f} mm^2): an open mouth by design, or lips that do not close",
                math.sqrt(area))
    return stats, finds, masks
