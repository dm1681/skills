# cc5run step: fit_body | kind: shaping
"""Fit a base avatar's pose and body sliders to a target's front and side silhouettes.

Run it before the wrap when the base and the generated model are far apart: the wrap's
first stage reaches about 80 mm, so arms posed differently or a much heavier or lighter
build are beyond it. Make the masks with silhouette_target.py from the same target the
wrap will use. No camera is involved: the avatar's posed vertices (GetVertices) are
projected onto the same grid as the target, so slider trials need no render (a few ms
each) and pose trials one render each (keys take effect only after a render).

The target's height includes its hair; the avatar's height maps to k target heights,
where k is searched at the start of every round. Masks are aligned at the feet and at
their area centroids. Score = weighted mean IoU of the views. Hair and loose clothes are
part of the target's silhouette: long hair or a skirt pulls the fit, so narrow `sliders`
or lower that view's weight for such a target and check the overlay. Head sliders are left
out by default for the same reason (hair and beards).

Order (each a coordinate descent with shrinking steps): pose on the base shape, sliders
with that pose, then save, reload and refit the pose alone. Re-keying a pose after slider
changes in the same session applied in a wrong frame in earlier sessions; a reloaded
avatar keys correctly.

Needs numpy in CC5's Python (Bin64/Lib/site-packages; scipy is used when present). Both were
there on the test machine (CC5 5.13.2031); without numpy the step fails at its first line.

ARGS
  avatar      (required) .ccAvatar to start from (a CC5 base, e.g. Neutral_M)
  masks       (required) silhouette_target.py output (.npz)
  save        (required) output .ccAvatar; the pose goes to <save>.pose.json (a .ccAvatar
              does not keep pose keys; export_base / posed_readback take that file as "pose").
              It holds the keys and the pose's skin rotations, which pose a morph of this
              avatar exactly like the avatar itself (see cc5lib.apply_pose)
  meshes      default ["CC_Base_Body"]: meshes rasterised for the avatar's silhouette
  strip       optional strip spec applied first (see base_build), e.g. hair the target lacks
  pose_params default {"arm": [-10, 45], "thigh": [-15, 15]}: degrees about the bones' local Z,
              mirrored left/right (upper arms, thighs); [] or {} to keep the default stance
  pose_steps  default [4, 2, 1, 0.5]
  sliders     {"slider key": [lo, hi], ...} (key: id, "Category/Name" or a unique display name);
              default: build and proportion sliders of CC5's Actor/Body categories (DEFAULT_SLIDERS
              below; names missing on the avatar are skipped and listed). Bounds are clipped to
              each slider's own range
  slider_steps default [0.25, 0.12, 0.06]
  views       default {"front": 1.0, "side": 1.0}: weights per view
  k_range     default [0.88, 1.04, 17]: candidate avatar-to-target height ratios
  renders     optional {"front": png, "face": png} after the fit
  out_json    optional path for the report (default <save>.fit.json); overlays go beside it
RESULT: IoU per view before and after each phase, pose, slider weights, skipped names, files.
"""
import json
import os
import time

import numpy as np
import RLPy

try:
    from scipy import ndimage
except Exception:          # pragma: no cover - CC5 without scipy
    ndimage = None

DEFAULT_SLIDERS = [
    "Body Bodybuilder", "Body Muscular A", "Body Fat B", "Body Thin",
    "Shoulder Width A", "Shoulder Scale", "Deltoid Outer Curve", "Deltoid Depth",
    "Chest Width", "Chest Scale", "Chest Depth", "Pectoral Scale",
    "Abdomen Scale", "Abdomen Depth",
    "Upper Arm Scale", "Forearm Scale", "Arm Length",
    "Hip Width A", "Hip Scale", "Glute Scale",
    "Leg Length", "Thigh Scale", "Hamstring Scale", "Lower Leg Scale", "Calf Scale B",
    "Actor/Head/Neck/General/Neck Scale",
]
POSE_BONES = {"arm": ("CC_Base_L_Upperarm", "CC_Base_R_Upperarm"), "thigh": ("CC_Base_L_Thigh", "CC_Base_R_Thigh")}

t_start = time.time()
M = np.load(ARGS["masks"])
GRID = json.loads(str(M["grid"]))
PX = float(M["px"])
TARGET = {"front": M["front"].astype(bool), "side": M["side"].astype(bool)}
VIEW_W = {k: float(v) for k, v in (ARGS.get("views") or {"front": 1.0, "side": 1.0}).items() if v}


def centroid_col(m):
    cols = np.nonzero(m)[1]
    return cols.mean() if len(cols) else 0.0


T_CENT = {v: centroid_col(TARGET[v]) for v in TARGET}


def close(m, it):
    if ndimage is not None:
        return ndimage.binary_fill_holes(ndimage.binary_closing(m, iterations=it))
    for _ in range(it):            # numpy fallback: 3x3 dilation then erosion
        p = np.pad(m, 1)
        m = np.zeros_like(m)
        for dy in (0, 1, 2):
            for dx in (0, 1, 2):
                m |= p[dy:dy + m.shape[0], dx:dx + m.shape[1]]
        p = np.pad(m, 1, constant_values=True)
        e = np.ones_like(m)
        for dy in (0, 1, 2):
            for dx in (0, 1, 2):
                e &= p[dy:dy + m.shape[0], dx:dx + m.shape[1]]
        m = e
    return m


def raster(S, view):
    """Same grid and code as silhouette_target.raster: 'front' looks along y, 'side' along x."""
    h_lo, h_hi = GRID["x"] if view == "front" else GRID["y"]
    z_lo, z_hi = GRID["z"]
    W, H = int(round((h_hi - h_lo) / PX)), int(round((z_hi - z_lo) / PX))
    u = S[:, 0] if view == "front" else S[:, 1]
    col = np.floor((u - h_lo) / PX).astype(np.int64)
    row = np.floor((z_hi - S[:, 2]) / PX).astype(np.int64)
    ok = (col >= 0) & (col < W) & (row >= 0) & (row < H)
    m = np.zeros((H, W), bool)
    m[row[ok], col[ok]] = True
    return close(m, 2)


def faces_of(meshes):
    tris, off = [], 0
    for m in meshes:
        for i in range(m.GetFacesCount()):
            f = m.GetFace(i)
            a, b, c = f[0] + off, f[1] + off, f[2] + off
            tris.append((a, b, c))
            if len(f) > 3 and f[3] >= 0 and f[3] != f[2]:
                tris.append((a, c, f[3] + off))
        off += m.GetVerticesCount()
    return np.asarray(tris, np.int64)


def verts(meshes):
    return np.asarray([[v.x, v.y, v.z] for m in meshes for v in m.GetVertices(True)], float)


def silhouettes(V, k):
    z0, h = V[:, 2].min(), np.ptp(V[:, 2])
    Vn = (V - np.array([0.0, 0.0, z0])) * (k / h)
    Vn[:, 0] -= (Vn[:, 0].min() + Vn[:, 0].max()) / 2.0
    Vn[:, 1] -= (Vn[:, 1].min() + Vn[:, 1].max()) / 2.0
    a, b, c = Vn[TRI[:, 0]], Vn[TRI[:, 1]], Vn[TRI[:, 2]]
    S = np.concatenate([Vn, (a + b + c) / 3.0, (a + b) / 2.0, (b + c) / 2.0, (c + a) / 2.0])
    out = {}
    for v in VIEW_W:
        m = raster(S, v)
        out[v] = np.roll(m, int(round(T_CENT[v] - centroid_col(m))), axis=1)
    return out


def score(V, k):
    sil = silhouettes(V, k)
    ious = {v: float((sil[v] & TARGET[v]).sum()) / max(1.0, float((sil[v] | TARGET[v]).sum())) for v in VIEW_W}
    total = sum(VIEW_W[v] * ious[v] for v in VIEW_W) / sum(VIEW_W.values())
    return total, ious


def best_k(V):
    lo, hi, n = ARGS.get("k_range", [0.88, 1.04, 17])
    cands = [(score(V, float(k))[0], float(k)) for k in np.linspace(lo, hi, int(n))]
    return max(cands)[1]


def overlay(V, k, path):
    from PIL import Image
    sil = silhouettes(V, k)
    tiles = []
    for v in VIEW_W:
        t, s = TARGET[v], sil[v]
        im = np.zeros(t.shape + (3,), np.uint8)
        im[t & s] = (235, 235, 235)
        im[t & ~s] = (230, 40, 40)      # target only
        im[s & ~t] = (40, 210, 230)     # avatar only
        tiles += [im, np.zeros((t.shape[0], 6, 3), np.uint8)]
    Image.fromarray(np.concatenate(tiles[:-1], 1)).save(ensure_dir(path))
    return path


def descend(params, steps, bounds, evaluate, label):
    best = evaluate(params)
    P = dict(params)
    hist = [{"phase": label, "round": "start", "score": round(best, 5)}]
    for step in steps:
        for name in list(P):
            for sgn in (1, -1):
                while True:
                    lo, hi = bounds[name]
                    c = dict(P)
                    c[name] = round(min(hi, max(lo, P[name] + sgn * step)), 4)
                    if c[name] == P[name]:
                        break
                    v = evaluate(c)
                    if v > best + 1e-5:
                        best, P = v, c
                    else:
                        break
        evaluate(P)
        hist.append({"phase": label, "step": step, "score": round(best, 5)})
        log("%s step %s: %.4f" % (label, step, best))
    return P, best, hist


def pose_spec(p):
    keys = []
    for name, deg in p.items():
        left, right = POSE_BONES[name]
        keys += [{"bone": left, "axis": [0, 0, 1], "deg": float(deg)},
                 {"bone": right, "axis": [0, 0, 1], "deg": -float(deg)}]
    return {"keys": keys}


EVAL_PNG = os.path.join(LOGDIR, SCRIPT + "_eval.png")


def apply_keys(av, p):
    for k in pose_spec(p)["keys"]:
        key_bone(av, k["bone"], [[k["axis"], k["deg"]]])
    RLPy.RGlobal.RenderImage(EVAL_PNG)


def setup(path):
    av = load_avatar(path)
    if ARGS.get("strip"):
        RESULT.setdefault("removed", strip(av, ARGS["strip"]))
    ms = [mesh(av, n) for n in ARGS.get("meshes", ["CC_Base_Body"])]
    return av, ms


save = ARGS["save"]
out_json = ARGS.get("out_json") or os.path.splitext(save)[0] + ".fit.json"
odir = os.path.dirname(os.path.abspath(out_json))
stem = os.path.splitext(os.path.basename(out_json))[0]
av, MESHES = setup(ARGS["avatar"])
TRI = faces_of(MESHES)
pose_bounds = ARGS.get("pose_params", {"arm": [-10, 45], "thigh": [-15, 15]}) or {}
pose = {k: 0.0 for k in pose_bounds}
history = []
if pose:
    apply_keys(av, pose)
else:
    RLPy.RGlobal.RenderImage(EVAL_PNG)
V = verts(MESHES)
k = best_k(V)
s0, i0 = score(V, k)
RESULT["start"] = {"score": round(s0, 4), "iou": {v: round(x, 4) for v, x in i0.items()}, "k": k}
overlay(V, k, os.path.join(odir, stem + "_start.png"))
log("start", RESULT["start"])

# ---- 1. pose on the base shape
if pose:
    def eval_pose(p):
        apply_keys(av, p)
        return score(verts(MESHES), k)[0]
    pose, sp, h = descend(pose, ARGS.get("pose_steps", [4, 2, 1, 0.5]), pose_bounds, eval_pose, "pose")
    history += h
    apply_keys(av, pose)

# ---- 2. sliders with that pose
sh = av.GetAvatarShapingComponent()
table = all_sliders(sh)
want = ARGS.get("sliders") or {n: [-1.0, 1.0] for n in DEFAULT_SLIDERS}
ids, bounds, skipped = {}, {}, {}
for key, b in want.items():
    try:
        sid = resolve_slider(table, key)
    except KeyError as e:
        skipped[key] = str(e)
        continue
    lo, hi = float(b[0]), float(b[1])
    try:
        mn, mx = pair(sh.GetShapingMorphMinMax(sid))
        lo, hi = max(lo, float(mn)), min(hi, float(mx))
    except Exception:
        pass
    ids[key], bounds[key] = sid, (lo, hi)
cur = {key: round(float(sh.GetShapingMorphWeight(sid)), 4) for key, sid in ids.items()}
start_w = dict(cur)


def set_w(p):
    for key, w in p.items():
        if cur[key] != w:
            sh.SetShapingMorphWeight(ids[key], float(w))
            cur[key] = w


def eval_sliders(p):
    set_w(p)
    return score(verts(MESHES), k)[0]


W = dict(start_w)
for step in ARGS.get("slider_steps", [0.25, 0.12, 0.06]):
    k = best_k(verts(MESHES))
    W, sw, h = descend(W, [step], bounds, eval_sliders, "sliders k=%.3f" % k)
    history += h
set_w(W)
V = verts(MESHES)
k = best_k(V)
s1, i1 = score(V, k)
RESULT["after_sliders"] = {"score": round(s1, 4), "iou": {v: round(x, 4) for v, x in i1.items()}, "k": k}
RESULT["saved"] = save_avatar(av, save)

# ---- 3. reload (sliders saved, no keys) and refit the pose alone
if pose:
    av, MESHES = setup(save)
    apply_keys(av, pose)
    k = best_k(verts(MESHES))

    def eval_pose2(p):
        apply_keys(av, p)
        return score(verts(MESHES), k)[0]
    pose, sp2, h = descend(pose, [2, 1, 0.5], pose_bounds, eval_pose2, "pose (reloaded)")
    history += h
    apply_keys(av, pose)
V = verts(MESHES)
k = best_k(V)
s2, i2 = score(V, k)
RESULT["final"] = {"score": round(s2, 4), "iou": {v: round(x, 4) for v, x in i2.items()}, "k": k}
overlay(V, k, os.path.join(odir, stem + "_final.png"))
pose_path = os.path.splitext(save)[0] + ".pose.json"
spec_out = pose_spec(pose)
# skin rotations of the fitted pose: later steps reproduce them on a morphed avatar whose
# bones AdjustBonesToFitMorph refit (the same keys would pose it differently)
spec_out["skin_rotations"] = skin_rotations(av)
spec_out["skin_rotations_source"] = {"avatar": save, "note": "fit_body final pose; skin rotation = posed world * "
                                     "inverse bind world"}
with open(pose_path, "w", encoding="utf-8") as f:
    json.dump(spec_out, f, indent=1)
RESULT["pose"] = {"degrees": pose, "file": pose_path}
RESULT["sliders"] = {key: {"id": ids[key], "weight": W[key], "start": start_w[key], "bounds": bounds[key]}
                     for key in ids if W[key] != start_w[key]}
RESULT["sliders_unchanged"] = sorted(key for key in ids if W[key] == start_w[key])
RESULT["skipped"] = skipped
RESULT["renders"] = render_all(av, ARGS.get("renders"))
RESULT["overlays"] = [os.path.join(odir, stem + "_start.png"), os.path.join(odir, stem + "_final.png")]
RESULT["seconds"] = round(time.time() - t_start, 1)
with open(ensure_dir(out_json), "w", encoding="utf-8") as f:
    json.dump(dict(RESULT, history=history), f, indent=1, default=str)
log("fit_body", json.dumps({k2: RESULT[k2] for k2 in ("start", "after_sliders", "final", "pose")}))
