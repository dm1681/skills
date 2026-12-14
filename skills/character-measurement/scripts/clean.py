# /// script
# requires-python = ">=3.12"
# dependencies = [
#   "numpy>=2", "scipy>=1.13", "open3d>=0.19", "opencv-python>=4.10", "pillow>=10",
#   "mediapipe>=0.10.22",
# ]
# ///
"""Clean at close range: is a 3D character free of the defects a viewer sees up close?
Holes, cracks, faceting, stale normals, self-intersections, blobs, UV and tile seams,
mip bleed, baked lighting, JPEG blocking, texel density, PBR mistakes, and texture
defects only visible on the surface (spurious edges, foreign colour, streaks).

  clean.py run MESH --out DIR [--front-axis=AXIS] [--ref ART.png] [--prev DIR]
               [--display inspect|desk] [--fast] [--rules RULES.json] [--no-studio]
               [--blender EXE] [--design 'NAME=REGION[,REGION...]' ...] [--base BASE]
  clean.py selftest [--out DIR]

run       writes DIR/clean.json (every check: value, unit, rule, verdict, evidence,
          located findings in rig coordinates), DIR/review.md (the findings list for
          a reviewer agent), DIR/contact_sheet.png, DIR/findings/<id>.png (studio |
          flat | clay crops), DIR/overlays/ and DIR/renders/ (+ shots.json: the
          locked cameras; --prev DIR reuses that run's cameras and reports findings
          removed, persisting and new, both mapped through the mesh's world when the
          two meshes share one). Prints one JSON summary. MESH is a GLB, or an FBX,
          OBJ or .blend that model_to_glb.py first writes as a rest-pose GLB in DIR.
          --design names a feature the reference art shows (body hair, face markings)
          and its regions: texture findings there are grouped and never gate.
          --base names the untouched base the character was morphed from, exported
          the same way (CC5: same subdivision level and export step, bind pose):
          self-intersections the base already has are base design (REPORT); only the
          ones the build adds can FAIL.
selftest  injects holes, a crack, a blob, a texture seam, a streak, a shading
          gradient, JPEG blocking, and self-intersections (a visible 3 mm poke-through,
          a visible 0.5 mm pressed contact, a hidden one) into a synthetic textured mesh
          and reports recall and false positives per detector (no Blender needed); then
          a base with a built-in contact and a morph that keeps it and adds a visible
          poke-through (--base).

Display scales (--display): inspect = the head fills ~1000 px (4.4 screen px per
character mm); desk = the whole 1.75 m body ~900 px tall (0.5 px/mm). Close-up
renders are made at 6 px/mm, finer than either, so the detectors resolve what the
display could show. See references/clean.md for every rule and its basis.
"""
import argparse
import copy
import hashlib
import json
import math
import os
import subprocess
import sys
import time
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import clean_mesh as cm  # noqa: E402
import clean_screen as cs  # noqa: E402

VERSION = 1
DISPLAYS = {"inspect": 4.4, "desk": 0.5}
RULES = {
    # hard geometry
    "crack_pair_mm": 2.0, "facet_px": 1.0, "facet_share_max": 0.05,
    "normal_dev_deg": 10.0, "normal_share_max": 0.01, "sliver_deg": 2.0, "fold_deg": 150.0,
    # --base: a piercing is base design when its vertices lie within this many edge rings of
    # vertices that pierce in the base; 4 = one edge of the level-0 cage a CC5 morph moves, at
    # subdivision level 2 (each level halves the edges); 2 at level 1, 1 at level 0
    "base_rings": 4,
    # a seen self-intersection no deeper than this (p95 of its buried vertices' distance to the
    # other surface) is surfaces pressed together: contact, REPORT. User tolerance (2026-10-26):
    # at the inspect scale (4.4 px/mm) surfaces within 1 mm of each other read as one crease
    "contact_depth_mm": 1.0,
    # soft geometry
    "blob": {"radius_mm": 7.0, "max_aniso": 2.2, "max_extent_mm": 16.0, "ring_coherence": 0.8,
             "min_height_mm": 0.3, "mirror_mm": 8.0, "midline_mm": 4.0, "max_findings": 12},
    # texture
    "seam_de": 5.0, "seam_mask_k": 3.0, "seam_len_px": 10.0, "bleed_de": 5.0, "baked_dir_dL": 5.0,
    "baked_ao_dL": 5.0,
    "block_share_max": 0.02, "block_px_min": 2.0, "texel_mag_fail": 1.5,
    # materials
    "metal_max": 0.1, "skin_rough": [0.3, 0.8], "albedo_srgb": [30, 240], "albedo_share_max": 0.05,
    "cornea_rough_max": 0.2, "gloss_clip_share_max": 0.01,
    # screen
    "render_px_mm": 6.0, "sweep_px_mm": 2.0,
    "edge_de": 5.0, "edge_len_mm": 3.0, "spur_fail_len_mm": 5.0, "edge_side_mm": 0.5, "geo_edge_deg": 15.0,
    "depth_jump_mm": 1.5, "foreign_de": 10.0, "foreign_window_mm": 15.0, "foreign_min_mm2": 2.0,
    "streak_dL": 6.0, "streak_len_mm": 4.0, "inner_min_mm2": 2.0,
    # findings
    "merge_mm": 5.0, "max_per_view": 8, "persist_deg": 20.0, "persist_mm": 3.0, "persist_max": 40,
    "dense_keep_mm": 15.0, "dense_link_mm": 6.0, "dense_min": 6, "dense_merge_mm": 25.0,
    "prev_match_mm": 5.0, "mirror_mm": 8.0, "ref_de": 10.0,
}
SCREEN_CHECKS = ("spurious_edges", "foreign_colour", "thin_streaks", "backfaces", "inner_parts")
VERDICT_RANK = {"FAIL": 0, "SETUP_ERROR": 0, "NEEDS_REVIEW": 1, "REPORT": 2, "PASS": 3, "NOT_RUN": 4}
T0 = time.time()


def log(*a):
    print(f"[clean {time.time() - T0:6.1f}s]", *a, file=sys.stderr, flush=True)


def jdefault(o):
    if isinstance(o, np.ndarray):
        return o.tolist()
    if isinstance(o, np.integer):
        return int(o)
    if isinstance(o, np.floating):
        return float(o)
    if isinstance(o, np.bool_):
        return bool(o)
    return str(o)


def merge_rules(path):
    rules = copy.deepcopy(RULES)
    if not path:
        return rules, None
    d = json.loads(Path(path).read_text(encoding="utf-8"))
    if not d.get("set_by"):
        raise SystemExit(f"{path}: rule overrides are a user decision -- record who set them in 'set_by'")
    for k, v in d.items():
        if k == "set_by":
            continue
        if isinstance(v, dict) and isinstance(rules.get(k), dict):
            rules[k].update(v)
        else:
            rules[k] = v
    return rules, d["set_by"]


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


# ------------------------------------------------------------------------- images

def save_png(path, img01_or_u8):
    import cv2
    a = img01_or_u8
    if a.dtype != np.uint8:
        a = (np.clip(a, 0, 1) * 255 + 0.5).astype(np.uint8)
    if a.ndim == 3:
        a = cv2.cvtColor(a, cv2.COLOR_RGB2BGR)
    cv2.imwrite(str(path), a)


def read_rgba(path):
    import cv2
    im = cv2.imread(str(path), cv2.IMREAD_UNCHANGED)
    if im is None:
        return None
    if im.shape[2] == 3:
        im = np.dstack([im, np.full(im.shape[:2], 255, np.uint8)])
    return np.dstack([cv2.cvtColor(im[..., :3], cv2.COLOR_BGR2RGB), im[..., 3]])


def on_black(rgba):
    if rgba is None:
        return None
    a = rgba[..., 3:4].astype(np.float32) / 255
    return (rgba[..., :3].astype(np.float32) * a).astype(np.uint8)


def label(img, text, scale=0.5):
    import cv2
    img = img.copy()
    cv2.rectangle(img, (0, 0), (img.shape[1], 18), (20, 20, 24), -1)
    cv2.putText(img, text[:60], (4, 13), cv2.FONT_HERSHEY_SIMPLEX, scale, (235, 235, 235), 1, cv2.LINE_AA)
    return img


VCOL = {"FAIL": (255, 60, 60), "NEEDS_REVIEW": (255, 170, 0), "REPORT": (120, 160, 255)}


# ----------------------------------------------------------------- reference art

def ref_palette(path, k=12):
    """Foreground colours of the reference art (k-means in Lab), background taken
    from alpha or the border colour."""
    import cv2
    rgba = read_rgba(path)
    if rgba is None:
        return None
    rgb = rgba[..., :3].astype(np.float32) / 255
    fg = rgba[..., 3] > 127
    if fg.all():
        border = np.concatenate([rgb[0], rgb[-1], rgb[:, 0], rgb[:, -1]])
        bg = np.median(border, 0)
        fg = np.linalg.norm(rgb - bg, axis=-1) > 0.08
    px = cs.lab(rgb[fg])
    if len(px) > 200_000:
        px = px[np.random.default_rng(0).choice(len(px), 200_000, replace=False)]
    if len(px) < k:
        return None
    crit = (cv2.TERM_CRITERIA_EPS + cv2.TERM_CRITERIA_MAX_ITER, 30, 0.5)
    _, _, centres = cv2.kmeans(px.astype(np.float32), k, None, crit, 3, cv2.KMEANS_PP_CENTERS)
    return centres


# ---------------------------------------------------------------------- findings

def region_name(p, L):
    x, y, z = p
    side = "left" if x > 0.012 else ("right" if x < -0.012 else "centre")
    fb = "front" if y < 0 else "back"
    for hand in ("hand_l", "hand_r"):
        if np.linalg.norm(np.asarray(p) - np.asarray(L[hand])) < 0.13:
            return f"{side} hand"
    if z >= L["chin_z"] - 0.005:
        return f"head, {side} {fb}"
    if z >= L["chin_z"] - 0.09:
        return f"neck, {side} {fb}"
    if z < 0.09:
        return f"{side} foot"
    if abs(x) > 0.2 and z > 0.75:
        return f"{side} arm"
    if z > 1.0:
        return f"torso, {side} {fb}"
    if z > 0.82:
        return f"hips, {side} {fb}"
    return f"{side} leg, {fb}"


def merge_findings(finds, radius):
    """Same detector within radius (rig mm) across views: one finding, the
    strongest instance kept, every view recorded."""
    from scipy.spatial import cKDTree
    out = []
    by = {}
    for f in finds:
        by.setdefault(f["detector"], []).append(f)
    for det, fs in by.items():
        P = np.array([f["rig"] for f in fs])
        lab_ = cm.cluster_points(P, radius / 1000)
        for c in np.unique(lab_):
            grp = [fs[i] for i in np.flatnonzero(lab_ == c)]
            grp.sort(key=lambda f: (VERDICT_RANK[f["verdict"]], -f["severity"], -(f.get("size_mm") or 0)))
            best = dict(grp[0])
            views = sorted({f.get("view") for f in grp if f.get("view")})
            if views:
                best["views"] = views
            best["merged"] = len(grp)
            out.append(best)
    return out


DESIGN_DETECTORS = ("spurious_edges", "thin_streaks", "foreign_colour")


def parse_design(specs):
    """--design 'NAME=REGION[,REGION...]' -> [(name, [set of words], ...)]. A region is a
    few words that must all appear in a finding's region name ('torso front' matches
    'torso, left front'; 'arm' matches 'left arm')."""
    import re
    out = []
    for s in specs or []:
        if "=" not in s:
            raise SystemExit(f"--design {s!r}: write NAME=REGION[,REGION...], e.g. 'body hair=torso front,arm,leg'")
        name, regs = s.split("=", 1)
        sets = [set(re.findall(r"[a-z]+", r.lower())) for r in regs.split(",") if r.strip()]
        if not name.strip() or not sets:
            raise SystemExit(f"--design {s!r}: needs a name and at least one region")
        out.append((name.strip(), sets))
    return out


def apply_design(finds, design):
    """Group soft texture findings (spurious edges, foreign colour, streaks) that lie in a
    region where the reference art shows a design feature (body hair, face markings): one
    REPORT finding per feature and region, never gating. Nothing else is touched."""
    import re
    if not design:
        return finds, {}
    groups, keep = {}, []
    for f in finds:
        words = set(re.findall(r"[a-z]+", (f.get("region") or "").lower()))
        hit = None
        if f["detector"] in DESIGN_DETECTORS and f["verdict"] != "PASS":
            hit = next((name for name, sets in design if any(s <= words for s in sets)), None)
        if hit:
            groups.setdefault((hit, f["region"]), []).append(f)
        else:
            keep.append(f)
    summary = {}
    for (name, region), fs in groups.items():
        fs.sort(key=lambda f: (VERDICT_RANK[f["verdict"]], -(f.get("size_mm") or 0)))
        g = {k: v for k, v in fs[0].items() if k not in ("dense", "lab", "colour_vs_ref_dE", "colour_in_ref", "prev")}
        by = {}
        for f in fs:
            by[f["detector"]] = by.get(f["detector"], 0) + 1
        was = {}
        for f in fs:
            was[f["verdict"]] = was.get(f["verdict"], 0) + 1
        g.update(check="design_features", detector="design", verdict="REPORT", severity=0, design=name,
                 value=len(fs), unit="findings grouped", grouped=by, grouped_verdicts=was,
                 views=sorted({v for f in fs for v in (f.get("views") or [f.get("view")]) if v}),
                 note=f"design: {name}, which the reference art shows ({', '.join(f'{n} {k}' for k, n in by.items())} "
                      f"grouped in {region}); judge once that it reads as in the art, not stroke by stroke")
        keep.append(g)
        summary.setdefault(name, {})[region] = {"findings": len(fs), "by_detector": by, "verdicts_before": was}
    return keep, summary


def mark_mirrored(finds, radius):
    from scipy.spatial import cKDTree
    by = {}
    for i, f in enumerate(finds):
        by.setdefault(f["detector"], []).append(i)
    for det, idx in by.items():
        P = np.array([finds[i]["rig"] for i in idx])
        tree = cKDTree(P)
        for k, i in enumerate(idx):
            p = P[k]
            if abs(p[0]) < 0.004:
                finds[i]["mirrored"] = None              # on the midline: no mirror test
                continue
            hits = [j for j in tree.query_ball_point(p * [-1, 1, 1], radius / 1000) if j != k]
            finds[i]["mirrored"] = bool(hits)


def best_view(p, shots, caster, tol_m=(0.004, 0.02)):
    """The shot that sees a rig point: in frame, the first surface along the ray
    within tol of the point (tried in order: exactly visible, then just under a
    nearer surface, as for a piercing inside a finger), largest px/mm, most central."""
    p = np.asarray(p, float)
    for tol in tol_m:
        best, key = None, None
        for name, s in shots.items():
            uv, z = cs.project(s, p[None])
            x, y = uv[0]
            W, H = s["res"]
            m = 0.06 * min(W, H)
            if z[0] <= 0 or not (m <= x < W - m and m <= y < H - m):
                continue
            o = np.asarray(s["location"], float)
            d = p - o
            dist = np.linalg.norm(d)
            h = caster.cast(o[None, None, :], (d / dist)[None, None, :])
            if not (np.isfinite(h["t"][0, 0]) and abs(h["t"][0, 0] - dist) < tol):
                continue
            k = (s["px_per_mm"], -abs(x - W / 2) - abs(y - H / 2))
            if key is None or k > key:
                best, key = name, k
        if best:
            return best
    return None


def crop_box(px, size_px, shape, lo=96, hi=420):
    H, W = shape[:2]
    s = int(np.clip(size_px, lo, hi))
    x0 = int(np.clip(px[0] - s // 2, 0, max(W - s, 0)))
    y0 = int(np.clip(px[1] - s // 2, 0, max(H - s, 0)))
    return x0, y0, min(x0 + s, W), min(y0 + s, H)


def triple(views, box, px, f, tile=260):
    """studio | flat | clay crops with the finding circled."""
    import cv2
    x0, y0, x1, y1 = box
    tiles = []
    for name in ("studio", "flat", "clay"):
        img = views.get(name)
        if img is None:
            t = np.full((tile, tile, 3), 40, np.uint8)
            cv2.putText(t, "not rendered", (60, tile // 2), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (200, 200, 200), 1)
        else:
            t = cv2.resize(np.ascontiguousarray(img[y0:y1, x0:x1]), (tile, tile), interpolation=cv2.INTER_AREA
                           if (x1 - x0) > tile else cv2.INTER_NEAREST)
            sx = tile / max(x1 - x0, 1)
            c = (int((px[0] - x0) * sx), int((px[1] - y0) * sx))
            r = int(max(10, (f.get("size_mm") or 2) * 0.5 * f.get("_px_mm", 6) * sx + 8))
            cv2.circle(t, c, min(r, tile // 2 - 2), VCOL.get(f["verdict"], (255, 255, 255)), 2, cv2.LINE_AA)
        tiles.append(label(t, name))
    head = np.full((22, tile * 3 + 4, 3), 20, np.uint8)
    cv2.putText(head, f"{f['id']} {f['verdict']} {f['check']}: {f.get('region', '')} ({f.get('view')})"[:90],
                (4, 15), cv2.FONT_HERSHEY_SIMPLEX, 0.45, (240, 240, 240), 1, cv2.LINE_AA)
    sep = np.full((tile, 2, 3), 20, np.uint8)
    return np.vstack([head, np.hstack([tiles[0], sep, tiles[1], sep, tiles[2]])])


# ---------------------------------------------------------------------------- run

def start_blender(args, mesh, shots_path, rdir):
    if args.no_studio:
        return None
    try:
        import bclient
        exe = bclient.find_blender(args.blender)
    except SystemExit as e:
        log("no Blender:", e)
        return None
    logf = open(rdir / "blender_studio.log", "w")
    cmd = [exe, "-b", "--factory-startup", "-P", str(HERE / "clean_render.py"), "--", str(mesh), str(shots_path),
           str(rdir), f"--front-axis={args.front_axis}", "--samples", str(args.samples)]
    return subprocess.Popen(cmd, stdout=logf, stderr=subprocess.STDOUT), logf


def as_glb(args, mesh, out, prefix=""):
    """The mesh checks read GLB. Any other model the gate takes (FBX, OBJ, .blend) is first
    written as a static rest-pose GLB with its materials (model_to_glb.py, in Blender)."""
    if mesh.suffix.lower() == ".glb":
        return mesh
    import bclient
    exe = bclient.find_blender(args.blender)
    dst = out / (prefix + mesh.stem + "_rest.glb")
    r = subprocess.run([exe, "-b", "--factory-startup", "-P", str(HERE / "model_to_glb.py"), "--", str(mesh), str(dst)],
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    if not dst.exists():
        raise SystemExit(f"could not convert {mesh.name} to GLB:\n{(r.stdout + r.stderr)[-2000:]}")
    log(f"converted {mesh.name} -> {dst.name} (rest pose, no skin or morphs)")
    return dst


def frame_of(M):
    """The rig frame of this run (rig = s * rotated world + t), saved so a later --prev run
    can anchor its cameras and finding positions to the mesh's world, not to its bbox."""
    return {"front_axis": M.front_axis, "s": float(M.frame.s), "t": [float(v) for v in M.frame.t]}


def prev_mapper(prev_frame, cur):
    """Map from the previous run's rig frame into this run's. Each run normalises its own
    mesh by its bounding box, so moving the feet or the hands shifts the whole rig frame
    (1 cm moved every finding past the 5 mm match). When both meshes share a world (same
    front axis, scale within 5 %, offset under 10 cm), map through that world instead.
    Returns (fn or None, info)."""
    if not prev_frame:
        return None, "previous run saved no frame (older clean.py): matching in rig frames"
    k = cur["s"] / prev_frame["s"]
    dt = np.asarray(cur["t"]) - np.asarray(prev_frame["t"]) * k
    if prev_frame.get("front_axis") != cur["front_axis"] or abs(k - 1) > 0.05 or np.linalg.norm(dt) > 0.10:
        return None, f"different worlds (scale ratio {k:.3f}, offset {np.linalg.norm(dt):.3f} m): matching in rig frames"
    tp, tc = np.asarray(prev_frame["t"]), np.asarray(cur["t"])

    def fn(r):
        return (k * (np.asarray(r, float) - tp) + tc).tolist()
    return fn, {"scale_ratio": round(k, 5), "shift_m": [round(float(v), 4) for v in (tc - tp * 1.0)]}


def map_shots(shots, fn):
    out = copy.deepcopy(shots)
    for s in out.values():
        for key in ("focus", "location"):
            if key in s:
                s[key] = fn(s[key])
        if "matrix_world" in s:
            m = s["matrix_world"]
            x, y, z = fn([m[0][3], m[1][3], m[2][3]])
            m[0][3], m[1][3], m[2][3] = x, y, z
    return out


def run(args):
    import cv2
    t_start = time.time()
    out = Path(args.out).resolve()
    rdir, odir, fdir = out / "renders", out / "overlays", out / "findings"
    for d in (out, rdir, odir, fdir):
        d.mkdir(parents=True, exist_ok=True)
    for old in fdir.glob("f*.png"):
        old.unlink()
    rules, set_by = merge_rules(args.rules)
    px_disp = DISPLAYS[args.display]
    rules["display_px_mm"] = px_disp
    ctx = {"display": args.display, "px_mm": px_disp, "desk_px_mm": DISPLAYS["desk"],
           "inspect_px_mm": DISPLAYS["inspect"]}
    src_path = Path(args.mesh).resolve()
    ctx["source_format"] = src_path.suffix.lower().lstrip(".")
    mesh = as_glb(args, src_path, out)
    M = cm.Model(str(mesh), args.front_axis)
    L = cs.landmarks(M.V)
    log(f"loaded {mesh.name}: {M.nf} faces, {len(M.mat_names)} primitives, single material: {M.single_material}")
    design = parse_design(args.design)
    # the untouched base the character was morphed from, exported the same way: its own
    # skin-into-skin contacts are base design in the self-intersection check
    Mb, base_rec = None, None
    if getattr(args, "base", None):
        bsrc = Path(args.base).resolve()
        bglb = as_glb(args, bsrc, out, prefix="base_")
        Mb = cm.Model(str(bglb), args.front_axis)
        base_rec = {"source": str(bsrc), "source_sha256": sha256(bsrc), "glb": str(bglb),
                    "source_format": bsrc.suffix.lower().lstrip("."), "faces": int(Mb.nf),
                    "rings": rules["base_rings"]}
        log(f"base {bglb.name}: {Mb.nf} faces")

    # locked cameras: --prev reuses the previous run's shots, anchored to the mesh's world
    prev, to_cur, anchor = None, None, None
    frame = frame_of(M)
    if args.prev:
        pdir = Path(args.prev)
        prev = json.loads((pdir / "clean.json").read_text()) if (pdir / "clean.json").exists() else None
        shots = json.loads((pdir / "renders" / "shots.json").read_text())["shots"]
        to_cur, anchor = prev_mapper((prev or {}).get("frame"), frame)
        if to_cur:
            shots = map_shots(shots, to_cur)
        log("prev frame:", anchor)
        if args.fast:
            shots = {k: v for k, v in shots.items() if k in cs.build_shots(M.V, fast=True)[0]} or shots
        shot_source = str(pdir / "renders" / "shots.json")
    else:
        shots, _ = cs.build_shots(M.V, px_mm=rules["render_px_mm"], fast=args.fast, sweep_px_mm=rules["sweep_px_mm"])
        shot_source = "built from this mesh"
    shots_path = rdir / "shots.json"
    shots_path.write_text(json.dumps({"source": shot_source, "front_axis": args.front_axis, "shots": shots}, indent=1))
    blender = start_blender(args, mesh, shots_path, rdir)

    # ------------------------------------------------------------- render-free
    closeup_shots = {k: v for k, v in shots.items() if v["kind"] == "closeup"}
    checks, finds, extra = cm.run_static(M, ctx, rules, L, fast=args.fast, shots=closeup_shots or None, base=Mb)
    for f in finds:
        f.setdefault("view", None)

    # ----------------------------------------------------------- screen space
    t_scr = time.time()
    caster = cs.Caster(M, np.flatnonzero(~np.isin(M.face_class, cm.NON_OPAQUE)))
    fp = cs.FeaturePoints()
    closeups = {k: v for k, v in shots.items() if v["kind"] == "closeup"}
    first = ("head_front", "head_q_left", "head_q_right")       # face features come from these
    order = [n for n in first if n in shots] + sorted(n for n in shots if n not in first)
    keep_imgs, screen_stats, screen_finds = {}, {}, []
    feat_found = {}
    for name in order:
        s = shots[name]
        S = cs.shade(caster, s, ss=1 if s["kind"] == "sweep" else 2)
        flat_u8 = (np.clip(S["flat"], 0, 1) * 255 + 0.5).astype(np.uint8)
        clay_u8 = (cs.clay_image(S) * 255 + 0.5).astype(np.uint8)
        save_png(rdir / f"{name}_flat.png", flat_u8)
        save_png(rdir / f"{name}_clay.png", clay_u8)
        feat = None
        if name in ("head_front", "head_q_left", "head_q_right"):
            feat = cs.face_feature_mask(cs.shaded_image(S), s["px_per_mm"])
            feat_found[name] = feat is not None
            if feat is not None:
                fp.add(S, feat)
        if feat is None:
            feat = fp.mask(S)
        st, fs_, masks = cs.detect(S, s, M, rules, feat)
        for f in fs_:
            f["_px_mm"] = s["px_per_mm"]
        screen_stats[name] = st
        screen_finds += fs_
        vis = flat_u8.copy()
        skin = masks.pop("_skin")
        for k, mk_ in masks.items():
            m2 = cv2.dilate(mk_.astype(np.uint8), np.ones((3, 3), np.uint8)) > 0
            col = {"spurious_edges": (0, 255, 255), "foreign_colour": (255, 0, 255), "thin_streaks": (255, 255, 0),
                   "backfaces": (255, 0, 0)}[k]
            vis[m2] = (0.3 * vis[m2] + 0.7 * np.array(col)).astype(np.uint8)
        if feat is not None:
            e = feat ^ (cv2.erode(feat.astype(np.uint8), np.ones((3, 3), np.uint8)) > 0)
            vis[e] = (0, 255, 0)
        # half resolution: the overlay locates; the crops and renders carry the detail
        save_png(odir / f"{name}_detectors.png",
                 cv2.resize(vis, (vis.shape[1] // 2, vis.shape[0] // 2), interpolation=cv2.INTER_AREA))
        keep_imgs[name] = {"flat": flat_u8, "clay": clay_u8,
                           "skin": skin if s["kind"] == "closeup" else None,
                           "eye": (S["cls"] == 2) if name.startswith("head_") else None, "cov": S["cov"] >= 0.5}
        log(f"screen {name}: {len(fs_)} candidates")
    # the sweep is for coverage: what a close-up sees, the close-up judges
    kept, covered = [], 0
    for f in screen_finds:
        if shots[f["view"]]["kind"] == "sweep" and closeups and \
                best_view(f["rig"], closeups, caster, tol_m=(0.004,)) is not None:
            covered += 1
            continue
        kept.append(f)
    screen_finds = kept
    t_scr = time.time() - t_scr

    # ---------------------------------------------------------------- studio
    studio = {}
    studio_info = None
    if blender is not None:
        proc, logf = blender
        proc.wait()
        logf.close()
        sj = rdir / "studio.json"
        if sj.exists():
            studio_info = json.loads(sj.read_text())
        for name in shots:
            rgba = read_rgba(rdir / f"{name}_studio.png")
            if rgba is not None:
                studio[name] = rgba
        log(f"studio renders: {len(studio)} of {len(shots)}")
    setup = {"studio_renders": len(studio), "shots": len(shots), "alignment": {}}
    align_ok = True
    for name, rgba in studio.items():
        a = rgba[..., 3] > 127
        b = keep_imgs[name]["cov"]
        iou = float((a & b).sum() / max((a | b).sum(), 1))
        setup["alignment"][name] = round(iou, 4)
        # cards (lashes, hair cards) render in studio but not in the ray-cast looks
        if iou < 0.97:
            align_ok = False
    if studio_info:
        setup["exposure_ev"] = studio_info.get("exposure_ev")
        setup["greycard_peak_Y_at_ev0"] = studio_info.get("greycard_peak_Y_at_ev0")
        nb = studio_info.get("rig_bbox")
        if nb:
            mine = [M.V[np.unique(M.F)].min(0).round(4).tolist(), M.V[np.unique(M.F)].max(0).round(4).tolist()]
            setup["rig_bbox_python"] = mine
            setup["rig_bbox_blender"] = nb
            if np.abs(np.array(mine) - np.array(nb)).max() > 0.002:
                align_ok = False
    checks["camera_alignment"] = cm.entry(
        "setup", min(setup["alignment"].values()) if setup["alignment"] else None, "silhouette IoU",
        "studio silhouette matches the ray-cast silhouette in every shot (IoU >= 0.97; cards render only in "
        "studio) and both normalise to the same rig box: otherwise crops are misaligned",
        ("PASS" if align_ok else "SETUP_ERROR") if studio else "NOT_RUN")

    # gloss at grey-card exposure (studio), eye catchlights
    gl = {}
    for name, rgba in studio.items():
        sk = keep_imgs[name]["skin"]
        if sk is None or not name.startswith(("head_front", "head_q", "hand")):
            continue
        core = cv2.erode(sk.astype(np.uint8), np.ones((5, 5), np.uint8)) > 0
        if core.sum() < 1000:
            continue
        rgb = rgba[..., :3]
        clip = (rgb.max(-1) >= 250) & core
        Ls = cs.lab(rgb[core].astype(np.float32) / 255)[:, 0]
        gl[name] = {"clipped_share": round(float(clip.sum() / core.sum()), 4),
                    "skin_L_p50_p99": [round(float(np.percentile(Ls, 50)), 1), round(float(np.percentile(Ls, 99)), 1)]}
        eye = keep_imgs[name]["eye"]
        if eye is not None and eye.sum() > 200:
            gl[name]["eye_max_L"] = round(float(np.percentile(cs.lab(rgb[eye].astype(np.float32) / 255)[:, 0], 99.5)), 1)
    if gl:
        worst = max(v["clipped_share"] for v in gl.values())
        checks["gloss"] = cm.entry("materials", worst, "share of skin clipped",
                                   f"<= {rules['gloss_clip_share_max']:.0%} of visible skin clips (sRGB >= 250) at "
                                   "grey-card exposure (an 18% grey sphere peaks at middle grey)",
                                   "FAIL" if worst > rules["gloss_clip_share_max"] else "PASS", shots=gl)
    else:
        checks["gloss"] = cm.entry("materials", None, None, "needs studio renders", "NOT_RUN")

    # ---------------------------------------------------- findings: merge, guard
    for f in screen_finds:
        f["check"] = f["detector"]
    n_screen_raw = len(screen_finds)
    dense = [f for f in screen_finds if f.get("dense")]
    single = [f for f in screen_finds if not f.get("dense")]
    allf = finds + merge_findings(single, rules["merge_mm"]) + merge_findings(dense, rules["dense_merge_mm"])
    mark_mirrored(allf, rules["mirror_mm"])
    palette = ref_palette(args.ref) if args.ref else None
    for f in allf:
        f["region"] = region_name(f["rig"], L)
        if palette is not None and "lab" in f:
            d = float(np.linalg.norm(palette - np.asarray(f["lab"]), axis=1).min())
            f["colour_vs_ref_dE"] = round(d, 1)
            f["colour_in_ref"] = d <= rules["ref_de"]
    # features the reference art shows (body hair, face markings): grouped, never gating
    allf, design_summary = apply_design(allf, design)

    # persistence over +-20 degrees for screen findings (re-detected in small windows)
    persist_n = 0
    if not args.fast:
        cand = [f for f in allf if f["detector"] in SCREEN_CHECKS and f.get("view") and not f.get("dense") and
                shots[f["view"]]["kind"] == "closeup"]
        cand.sort(key=lambda f: (VERDICT_RANK[f["verdict"]], -f["severity"]))
        for f in cand[:rules["persist_max"]]:
            s = shots[f["view"]]
            ok = []
            for d_az in (-rules["persist_deg"], rules["persist_deg"]):
                o = cs.orbit_shot(s, d_az, around=f["rig"])
                uv, _ = cs.project(o, np.asarray(f["rig"])[None])
                win = crop_box(uv[0], 320, (o["res"][1], o["res"][0]), lo=320, hi=320)
                Sw = cs.shade(caster, o, ss=2, window=win)
                fw = fp.mask(Sw)
                _, fs_w, _ = cs.detect(Sw, {**o, "name": f["view"]}, M, rules, fw)
                hit = any(g["detector"] == f["detector"] and
                          np.linalg.norm(np.asarray(g["rig"]) - f["rig"]) * 1000 <= rules["persist_mm"] + (f.get(
                              "size_mm") or 0) / 2 for g in fs_w)
                ok.append(hit)
            f["persists_20deg"] = bool(all(ok))
            persist_n += 1
            if not f["persists_20deg"] and f["verdict"] == "FAIL":
                f["verdict"] = "NEEDS_REVIEW"
                f["note"] = f["note"] + "; did not persist over +-20 deg"

    # screen check entries
    feat_ok = any(feat_found.values())
    for c in SCREEN_CHECKS:
        fs_ = [f for f in allf if f["detector"] == c]
        verd = "PASS"
        if fs_:
            verd = min((f["verdict"] for f in fs_), key=lambda v: VERDICT_RANK[v])
        rule = {
            "spurious_edges": f"no colour edge (delta-E >= {rules['edge_de']} across 2 px at {rules['render_px_mm']} px/mm) "
                              f"without a geometry edge under it, skin on both sides, longer than "
                              f"{rules['spur_fail_len_mm']} mm outside face features (shorter, or inside eyes/brows/"
                              "lips, or only in the coarse sweep: needs review)",
            "foreign_colour": f"skin patches >= {rules['foreign_min_mm2']} mm^2 more than delta-E {rules['foreign_de']} "
                              f"from the skin around them ({rules['foreign_window_mm']} mm window), outside face "
                              "features: needs review (paint, makeup or a projection error)",
            "thin_streaks": f"thin (< 2 mm) streaks >= {rules['streak_len_mm']} mm long, {rules['streak_dL']} L* darker "
                            "or brighter than the skin around them, outside face features: needs review",
            "backfaces": "no back face of the closed surface visible from outside in any shot",
            "inner_parts": f"teeth or tongue visible over >= {rules['inner_min_mm2']} mm^2: needs review",
        }[c]
        if c in ("foreign_colour", "thin_streaks") and not feat_ok and verd == "NEEDS_REVIEW":
            verd = "REPORT"
        checks[c] = cm.entry("screen", len(fs_), "findings", rule, verd)
    checks["spurious_edges"]["face_features"] = "MediaPipe face landmarks" if feat_ok else \
        f"unavailable ({cs._landmarker.get('error', 'no face found')})"
    dgroups = [f for f in allf if f.get("design")]
    checks["design_features"] = cm.entry(
        "screen", len(dgroups), "regions grouped",
        "report only: spurious edges, foreign colour and streaks in the regions where the reference art shows a "
        "declared design feature (--design: body hair, face markings) are grouped, one finding per feature and "
        "region; holes, seams, blobs and every other check are untouched",
        "REPORT" if dgroups else ("PASS" if design else "NOT_RUN"), declared=[n for n, _ in design] or None,
        groups=design_summary or None)

    # ids, views for static findings, crops
    allf.sort(key=lambda f: (VERDICT_RANK[f["verdict"]], -f["severity"], f["check"], -(f.get("size_mm") or 0)))
    for i, f in enumerate(allf, 1):
        f["id"] = f"f{i:03d}"
        if not f.get("view"):
            f["view"] = best_view(f["rig"], closeups or shots, caster)
        if f.get("view") and "px" not in f:
            uv, _ = cs.project(shots[f["view"]], np.asarray(f["rig"])[None])
            f["px"] = [int(uv[0][0]), int(uv[0][1])]
            f["_px_mm"] = shots[f["view"]]["px_per_mm"]
    per_view = {}
    for f in allf:
        if f["verdict"] in ("PASS",) or f.get("design") or f.get("base_design") or f.get("contact"):
            continue
        v = f.get("view") or "-"
        per_view.setdefault(v, []).append(f)
    listed = set()
    for v, fs_ in per_view.items():
        fs_.sort(key=lambda f: (VERDICT_RANK[f["verdict"]], -f["severity"], -(f.get("size_mm") or 0)))
        for f in fs_[:rules["max_per_view"]]:
            listed.add(f["id"])
    for f in allf:
        f["listed_in_review"] = f["id"] in listed
        if (f["id"] in listed or f.get("design") or f.get("base_design") or f.get("contact")) and f.get("view"):
            s = shots[f["view"]]
            imgs = {"studio": on_black(studio.get(f["view"])), "flat": keep_imgs[f["view"]]["flat"],
                    "clay": keep_imgs[f["view"]]["clay"]}
            size_px = (f.get("size_mm") or 3) * s["px_per_mm"] * 3
            box = crop_box(f["px"], size_px, imgs["flat"].shape)
            save_png(fdir / f"{f['id']}.png", triple(imgs, box, f["px"], f))
            f["crop"] = f"findings/{f['id']}.png"
    for f in allf:
        f.pop("_px_mm", None)

    # attach findings to checks
    for c, e in checks.items():
        ids = [f["id"] for f in allf if f["check"] == c]
        if ids:
            e["findings"] = ids
    for f in allf:
        if f["check"] == "materials":
            k = "cornea" if f["detector"] == "cornea" else "card_alpha"
            checks[k].setdefault("findings", []).append(f["id"])
    evidence = {"holes": ["overlays/*_detectors.png (red: back faces)"], "uv_seams": ["findings crops"],
                "faceting": ["renders/head_left_studio.png", "renders/head_q_left_clay.png"],
                "baked_lighting": ["renders/head_front_flat.png"], "spurious_edges": ["overlays/*_detectors.png (cyan)"],
                "foreign_colour": ["overlays/*_detectors.png (magenta)"],
                "thin_streaks": ["overlays/*_detectors.png (yellow)"], "gloss": ["renders/head_front_studio.png"]}
    for c, ev in evidence.items():
        if c in checks:
            checks[c]["evidence"] = ev

    # ------------------------------------------------------------------ --prev
    prev_out = None
    if prev:
        pf = [dict(f, rig=to_cur(f["rig"]) if to_cur else f["rig"])
              for f in prev.get("findings", []) if f["verdict"] in ("FAIL", "NEEDS_REVIEW")]
        cur = [f for f in allf if f["verdict"] in ("FAIL", "NEEDS_REVIEW")]
        # still there but no longer gating (a piercing that is now base design or contact):
        # within the match radius, or inside the current finding's own extent
        cur_report = [f for f in allf if f["verdict"] == "REPORT"]
        used = set()
        persisting, removed, reclassified = [], [], []
        for p in pf:
            best, bd = None, None
            for f in cur:
                if f["detector"] != p["detector"] or f["id"] in used:
                    continue
                d = np.linalg.norm(np.asarray(f["rig"]) - p["rig"]) * 1000
                if d <= rules["prev_match_mm"] and (bd is None or d < bd):
                    best, bd = f, d
            if best:
                used.add(best["id"])
                best["prev"] = {"id": p["id"], "distance_mm": round(float(bd), 1), "status": "persisting"}
                persisting.append({"id": best["id"], "prev_id": p["id"], "detector": p["detector"]})
                continue
            for f in cur_report:
                if f["check"] != p["check"]:
                    continue
                d = np.linalg.norm(np.asarray(f["rig"]) - p["rig"]) * 1000
                if d <= max(rules["prev_match_mm"], (f.get("size_mm") or 0) / 2) and (bd is None or d < bd):
                    best, bd = f, d
            if best:
                reclassified.append({"prev_id": p["id"], "detector": p["detector"], "verdict_before": p["verdict"],
                                     "id": best["id"], "now_detector": best["detector"],
                                     "now_verdict": best["verdict"], "distance_mm": round(float(bd), 1)})
            else:
                removed.append({"prev_id": p["id"], "detector": p["detector"], "rig": p["rig"],
                                "region": p.get("region"), "verdict": p["verdict"]})
        new = [f["id"] for f in cur if f["id"] not in used]
        for f in cur:
            if f["id"] not in used:
                f["prev"] = {"status": "new"}
        prev_out = {"dir": str(Path(args.prev).resolve()), "matched_within_mm": rules["prev_match_mm"],
                    "frame_anchor": anchor,
                    "removed": removed, "persisting": persisting, "new": new, "reclassified": reclassified,
                    "counts": {"removed": len(removed), "persisting": len(persisting), "new": len(new),
                               "reclassified": len(reclassified)},
                    "verdict_before": prev.get("verdict"),
                    "check_changes": {c: {"before": prev["checks"][c]["verdict"], "now": e["verdict"]}
                                      for c, e in checks.items() if c in prev.get("checks", {})
                                      and prev["checks"][c]["verdict"] != e["verdict"]}}

    # -------------------------------------------------------------- verdict
    gating = [e["verdict"] for e in checks.values()]
    if "SETUP_ERROR" in gating:
        verdict = "SETUP_ERROR"
    elif "FAIL" in gating:
        verdict = "FAIL"
    elif "NEEDS_REVIEW" in gating:
        verdict = "NEEDS_REVIEW"
    else:
        verdict = "PASS"
    counts = {}
    for e in checks.values():
        counts[e["verdict"]] = counts.get(e["verdict"], 0) + 1
    res = {"tool": "clean.py", "version": VERSION, "mesh": str(mesh), "mesh_sha256": sha256(mesh),
           "front_axis": args.front_axis, "frame": frame, "mode": "fast" if args.fast else "full",
           "display": {"name": args.display, "px_per_mm": px_disp, "desk_px_per_mm": DISPLAYS["desk"],
                       "render_px_per_mm": rules["render_px_mm"], "sweep_px_per_mm": rules["sweep_px_mm"]},
           "ref": str(Path(args.ref).resolve()) if args.ref else None,
           "source_format": ctx["source_format"],
           "base": base_rec,
           "design": {n: [" ".join(sorted(s)) for s in sets] for n, sets in design} or None,
           "verdict": verdict, "check_counts": counts, "checks": checks,
           "findings": allf, "finding_counts": {v: sum(f["verdict"] == v for f in allf) for v in VERDICT_RANK
                                                if any(f["verdict"] == v for f in allf)},
           "prev": prev_out, "setup": setup, "skin_mask": extra.get("skin_mask"),
           "inventory": {"faces": int(M.nf), "materials": extra.get("materials"), "images": extra.get("images")},
           "screen": {"shots": screen_stats, "sweep_findings_left_to_closeups": covered,
                      "candidates": n_screen_raw, "dense_clusters": len(dense), "face_features": feat_found},
           "rules": rules, "rules_set_by": set_by,
           "timing": {"static": extra.get("timing"), "screen_s": round(t_scr, 1), "persistence_checked": persist_n,
                      "total_s": round(time.time() - t_start, 1)}}
    (out / "clean.json").write_text(json.dumps(res, indent=1, default=jdefault))
    contact_sheet(out, shots, studio, keep_imgs, allf, res)
    write_review(out, res, shots)
    summary = {"verdict": verdict, "out": str(out / "clean.json"), "review": str(out / "review.md"),
               "fail": sorted(c for c, e in checks.items() if e["verdict"] == "FAIL"),
               "needs_review": sorted(c for c, e in checks.items() if e["verdict"] == "NEEDS_REVIEW"),
               "setup_error": sorted(c for c, e in checks.items() if e["verdict"] == "SETUP_ERROR"),
               "findings": res["finding_counts"], "prev": prev_out["counts"] if prev_out else None,
               "seconds": res["timing"]["total_s"]}
    if base_rec:
        si = checks["self_intersections"]
        summary["self_intersections"] = {k: si.get(k) for k in ("verdict", "value", "new_edges", "base_design_edges",
                                                               "visible_clusters", "fail_clusters",
                                                               "contact_clusters", "hidden_clusters",
                                                               "base_design_clusters")}
        summary["self_intersections"]["fallback"] = (si.get("base") or {}).get("fallback")
    if getattr(args, "cmd", None) == "run":
        print(json.dumps(summary))
    return res


# ---------------------------------------------------------------- contact sheet

def contact_sheet(out, shots, studio, keep, finds, res, th=300):
    import cv2
    tiles = []
    for name, s in shots.items():
        img = on_black(studio.get(name)) if name in studio else keep[name]["flat"]
        H, W = img.shape[:2]
        sc = th / H
        t = cv2.resize(img, (max(1, int(W * sc)), th), interpolation=cv2.INTER_AREA)
        for f in finds:
            if f.get("view") == name and f.get("px") and f["verdict"] in ("FAIL", "NEEDS_REVIEW"):
                c = (int(f["px"][0] * sc), int(f["px"][1] * sc))
                cv2.circle(t, c, 6, VCOL[f["verdict"]], 1, cv2.LINE_AA)
                if f.get("listed_in_review"):
                    cv2.putText(t, f["id"][1:], (c[0] + 5, c[1] - 3), cv2.FONT_HERSHEY_SIMPLEX, 0.32,
                                VCOL[f["verdict"]], 1, cv2.LINE_AA)
        tiles.append(label(t, name, 0.42))
    rows, row, w = [], [], 0
    maxw = 1900
    for t in tiles:
        if w + t.shape[1] > maxw and row:
            rows.append(row)
            row, w = [], 0
        row.append(t)
        w += t.shape[1] + 4
    if row:
        rows.append(row)
    lines = []
    for r_ in rows:
        width = sum(t.shape[1] + 4 for t in r_)
        line = np.full((th + 4, maxw, 3), 16, np.uint8)
        x = 0
        for t in r_:
            w_ = min(t.shape[1], maxw - x)
            line[2:2 + t.shape[0], x:x + w_] = t[:, :w_]
            x += t.shape[1] + 4
        lines.append(line)
    head = np.full((40, maxw, 3), 16, np.uint8)
    fc = res["finding_counts"]
    txt = (f"clean.py {Path(res['mesh']).name}  verdict {res['verdict']}  display {res['display']['name']} "
           f"({res['display']['px_per_mm']} px/mm)  findings {fc}")
    cv2.putText(head, txt[:150], (8, 26), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (240, 240, 240), 1, cv2.LINE_AA)
    save_png(out / "contact_sheet.png", np.vstack([head] + lines))


# ------------------------------------------------------------------- review.md

RUBRIC = """## Reviewer rubric

You are reviewing a 3D character that will be looked at up close all day. For each
finding listed above, open its crop (`findings/<id>.png`: studio | flat | clay) and,
when needed, the full shots in `renders/`.

- **Severity 0-4.** 0 not a defect; 1 visible only when searched for; 2 visible at the
  stated display scale; 3 obvious at that scale; 4 breaks the character.
- **A claim stands only if it**
  1. names its layer through the triple: visible in *flat* only = texture; in *clay*
     only = geometry; in *studio* only = material or lighting;
  2. persists over +-20 degrees (`persists_20deg`, or render the neighbouring view);
     a defect that vanishes when the camera turns is a render artefact;
  3. is not mirrored: a soft finding (blob, foreign colour, streak) with a twin at
     the mirrored position (`mirrored: true`) is usually deliberate anatomy, makeup
     or paint. Mirroring never excuses a hole, seam or crack;
  4. is visible at the stated scale (`display` above), not only in a 6 px/mm crop;
  5. has its colours checked against the reference art (`colour_vs_ref_dE` when the
     run had `--ref`): a colour that is in the reference may be intended art, so
     judge its placement, not its existence.
- **Design features.** Findings under `design_features` lie where the reference art
  shows a declared feature (`--design`: body hair, face markings). They come grouped,
  one per feature and region, and never gate: judge each group once, on whether the
  feature reads as it does in the art (placement, density, colour). Raise a group only
  if it looks wrong for that feature. Design never covers holes, cracks, seams, blobs or
  a feature the reference does not show; those keep their own findings.
- **Cap and merge.** At most 8 findings per view; findings within 5 mm of each other
  are one finding.
- **Refute.** A second agent then tries to refute every finding that stands, from the
  same evidence. Keep only what survives; record the refutation attempt.

Report per finding: id, layer (texture / geometry / material), severity, stands or
refuted, and one sentence of reason."""


def write_review(out, res, shots):
    L = []
    L.append(f"# Clean review: {Path(res['mesh']).name}")
    L.append("")
    L.append(f"Verdict **{res['verdict']}** (display `{res['display']['name']}`, {res['display']['px_per_mm']} screen "
             f"px per character mm; close-ups at {res['display']['render_px_per_mm']} px/mm). "
             f"Mode {res['mode']}. Contact sheet: `contact_sheet.png`.")
    if res.get("prev"):
        p = res["prev"]
        L.append("")
        L.append(f"Against `{p['dir']}` (was {p['verdict_before']}): {p['counts']['removed']} removed, "
                 f"{p['counts']['persisting']} persisting, {p['counts']['new']} new"
                 + (f", {p['counts']['reclassified']} still there but now report only (base design or contact)"
                    if p["counts"].get("reclassified") else "") + ".")
        for c, ch in p["check_changes"].items():
            L.append(f"- `{c}`: {ch['before']} -> {ch['now']}")
    L.append("")
    L.append("## Checks")
    L.append("")
    L.append("| Check | Group | Verdict | Value | Rule |")
    L.append("|---|---|---|---|---|")
    for c, e in sorted(res["checks"].items(), key=lambda kv: (VERDICT_RANK[kv[1]["verdict"]], kv[1]["group"])):
        v = e.get("value")
        v = "" if v is None else f"{v} {e.get('unit') or ''}".strip()
        L.append(f"| `{c}` | {e['group']} | {e['verdict']} | {v} | {e['rule'].replace('|', chr(92) + '|')} |")
    L.append("")
    L.append("## Findings")
    L.append("")
    fs = [f for f in res["findings"] if f.get("listed_in_review")]
    design = [f for f in res["findings"] if f.get("design")]
    based = [f for f in res["findings"] if f.get("base_design")]
    contact = [f for f in res["findings"] if f.get("contact")]
    hidden = [f for f in res["findings"] if not f.get("listed_in_review") and f["verdict"] != "PASS"
              and not f.get("design") and not f.get("base_design") and not f.get("contact")]
    L.append(f"{len(fs)} findings listed (at most 8 per view, merged within 5 mm); {len(hidden)} more in "
             "`clean.json`.")
    L.append("")
    for f in fs:
        bits = [f"**{f['id']}** {f['verdict']} `{f['check']}`", f"provisional severity {f['severity']}",
                f"{f.get('region')}", f"rig {f['rig']}"]
        if f.get("value") is not None:
            bits.append(f"{f['value']} {f.get('unit') or ''}".strip())
        L.append("- " + " | ".join(bits))
        extra = [f.get("note", "")]
        if f.get("views"):
            extra.append(f"views {', '.join(f['views'])}")
        elif f.get("view"):
            extra.append(f"view {f['view']}")
        if "persists_20deg" in f:
            extra.append(f"persists +-20 deg: {f['persists_20deg']}")
        if f.get("mirrored") is not None:
            extra.append(f"mirrored: {f['mirrored']}")
        if f.get("in_face_feature"):
            extra.append(f"inside face feature: {f['in_face_feature']:.0%}")
        if "colour_vs_ref_dE" in f:
            extra.append(f"colour vs reference: delta-E {f['colour_vs_ref_dE']}")
        if f.get("prev"):
            extra.append(f"vs prev: {f['prev']['status']}")
        if f.get("crop"):
            extra.append(f"crop `{f['crop']}`")
        L.append("  " + "; ".join(x for x in extra if x))
    if design:
        L.append("")
        L.append("## Design features (from the reference art)")
        L.append("")
        L.append(f"Declared with `--design`; {sum(f['value'] for f in design)} texture findings grouped into "
                 f"{len(design)} regions, report only. Judge each region once (see the rubric).")
        L.append("")
        for f in sorted(design, key=lambda f: (f["design"], f.get("region") or "")):
            by = ", ".join(f"{n} {k.replace('_', ' ')}" for k, n in f.get("grouped", {}).items())
            L.append(f"- **{f['id']}** {f['design']}: {f.get('region')} ({by}); view {f.get('view')}"
                     + (f"; crop `{f['crop']}`" if f.get("crop") else ""))
    si = res["checks"].get("self_intersections", {})

    def depth_txt(f):
        return (f"depth {f['depth_mm']} mm p95, {f['depth_max_mm']} mm max"
                + (" (rim only)" if f.get("depth_from") == "rim" else "")) if f.get("depth_mm") is not None else ""
    if contact:
        tol = si.get("contact_depth_mm", res["rules"].get("contact_depth_mm"))
        L.append("")
        L.append("## Contact (surfaces pressed together)")
        L.append("")
        L.append(f"Self-intersections a close-up sees whose penetration depth (p95) is at most {tol} mm: "
                 f"{si.get('contact_edges', 0)} edges in {si.get('contact_clusters', 0)} clusters, report only "
                 "(closed lips, touching toes, the crease between the glutes or inner thighs). Check each crop: a "
                 "crease is contact, skin poking out through skin is not. A max far above the p95 marks a spot to "
                 "look at.")
        L.append("")
        for f in sorted(contact, key=lambda f: -(f.get("depth_mm") or 0)):
            L.append(f"- **{f['id']}** {f.get('region')} | rig {f['rig']} | {f['value']} {f.get('unit') or ''} | "
                     f"{depth_txt(f)} | {f.get('size_mm')} mm; view {f.get('view')}"
                     + (f"; crop `{f['crop']}`" if f.get("crop") else ""))
    if si.get("base"):
        b = si["base"]
        L.append("")
        L.append("## Base design (contacts the untouched base already has)")
        L.append("")
        L.append(f"Base `{b['mesh']}`: {b['base_piercing_edges']} piercing edges in its bind pose. Piercings of "
                 f"this model whose vertices all lie within {b['rings']} rings of them: "
                 f"{si.get('base_design_edges', 0)} edges in {si.get('base_design_clusters', 0)} clusters, report "
                 f"only; {si.get('new_edges', 0)} edges are new and judged as before.")
        if b.get("fallback"):
            L.append("")
            L.append(f"**Not comparable:** {b['fallback']}.")
        L.append("")
        for f in based:
            L.append(f"- **{f['id']}** {f.get('region')} | rig {f['rig']} | {f['value']} {f.get('unit') or ''} | "
                     f"{depth_txt(f)} | {f.get('size_mm')} mm; view {f.get('view')}"
                     + (f"; crop `{f['crop']}`" if f.get("crop") else ""))
    L.append("")
    L.append(RUBRIC)
    (out / "review.md").write_text("\n".join(L) + "\n", encoding="utf-8")


# --------------------------------------------------------------------- selftest

def selftest(args):
    import clean_selftest
    return clean_selftest.main(args)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("mesh")
    r.add_argument("--out", required=True)
    r.add_argument("--front-axis", default="-Y", choices=("-Y", "+Y", "+X", "-X"))
    r.add_argument("--ref")
    r.add_argument("--prev")
    r.add_argument("--display", default="inspect", choices=tuple(DISPLAYS))
    r.add_argument("--fast", action="store_true")
    r.add_argument("--rules")
    r.add_argument("--no-studio", action="store_true")
    r.add_argument("--blender")
    r.add_argument("--samples", type=int, default=16)
    r.add_argument("--design", action="append", default=[], metavar="NAME=REGION[,REGION...]",
                   help="a feature the reference art shows (body hair, face markings) and the regions it covers, "
                        "e.g. 'body hair=torso front,arm,leg': texture findings there are grouped, never gate")
    r.add_argument("--base", metavar="BASE",
                   help="the untouched base the character was morphed from (CC5: its .ccAvatar exported the same "
                        "way as MESH: same subdivision level, same export step, bind pose): skin-into-skin contacts "
                        "the base already has are base design (REPORT), not FAIL")
    s = sub.add_parser("selftest")
    s.add_argument("--out")
    a = ap.parse_args()
    if a.cmd == "run":
        run(a)
    else:
        sys.exit(0 if selftest(a) else 1)


if __name__ == "__main__":
    main()
