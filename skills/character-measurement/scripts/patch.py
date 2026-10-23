# /// script
# requires-python = ">=3.12"
# dependencies = [
#   "numpy>=2", "scipy>=1.13", "pillow>=10", "open3d>=0.19", "mapbox-earcut>=1.0",
#   "torch>=2.7", "torchvision>=0.22", "dreamsim>=0.2.1", "lpips>=0.1.4", "timm>=1.0",
#   "opencv-python>=4.10", "rtmlib>=0.0.16", "onnxruntime>=1.20", "rembg>=2.0.60",
# ]
# [tool.uv.sources]
# torch = { index = "pytorch-cu128" }
# torchvision = { index = "pytorch-cu128" }
# [[tool.uv.index]]
# name = "pytorch-cu128"
# url = "https://download.pytorch.org/whl/cu128"
# explicit = true
# ///
"""The patch contract: delete a declared set of faces and rebuild that region,
while every byte outside it stays identical.

  patch.py select --base B.glb --recipe RECIPE.json --out PATCH.json [--front-axis=AXIS]
                  [--evidence STAGE_DIR] [--target T.npz] [--preview PNG]
  patch.py fill   --base B.glb --patch PATCH.json --out NEW.glb [--front-axis=AXIS]
                  [--target T.npz|T.glb] [--params P.json] [--evidence STAGE_DIR]
  patch.py sweep  --base B.glb --patch PATCH.json --out DIR --evidence STAGE_DIR
                  [--params PARAMS.json] [--target T] [--config CFG] [--views ...]
  patch.py masks  --base B.glb --candidate C.glb [--patch PATCH.json] --evidence STAGE_DIR
                  --out DIR [--dilate-px 8]

select  turns a recipe of face selections into PATCH.json ({"faces": [...], "chart":
        {...}}) and reports what filling it would face: components, rim loops,
        pinches, and whether every rim projects to a simple loop on the chart.
fill    deletes the faces and builds the replacement as a height field over the
        chart (a cylinder about the head pivot, or a plane), so it cannot fold;
        fairs it with a thin-plate energy that includes the kept one-ring, so it
        meets the surface without a crease; optionally pulls it onto a target
        height field (a style-matched surface); gives it its own UV island and
        textures, transferred from the old surface along the normal (inpainted
        where nothing valid is hit); and writes it as an extra primitive with its
        own material. The original vertex buffers and images are copied byte for
        byte, and the original index buffer only loses the patch's triangles.
        Then it runs check.py's patch contract on the result.
masks   writes the gate's --target-mask files for a patched candidate: the deleted
        and the new faces projected through each gate camera, dilated. The gate's
        regression check then judges only what changed outside the patch.
sweep   fills every variant in PARAMS.json (a list of fill-param dicts, or {"grid":
        {...}}), renders each through the gate's head cameras in a resident Blender
        (clay, back-face and studio crops around the patch), runs the paired face
        screen with --config, and ranks them on one contact sheet (sweep.py's rules).

Recipe (references/patches.md has worked examples):
  {"chart": {"type": "cylinder", "pivot": [x, y] | "evidence"} | {"type": "plane"},
   "steps": [{"op": ..., "mode": "add" | "keep" | "remove", ...}, ...]}
  Faces are judged by their centroid; colours are the base-colour texel at the face's
  UV centroid. Source ops default to mode "add", filters to "keep".
  sources:
    chart_box    {"theta": [deg, deg], "z": [m, m]} (cylinder) | {"u": [..], "v": [..]}
                 | {"boxes": [[a0, a1, b0, b1], ...]}
    chart_poly   {"points": [[theta|u, z|v], ...]}
    box          {"min": [x, y, z], "max": [x, y, z]}  rig frame, metres
    faces, rows  {"ids": [...]} | {"file": F.npy | F.json}
    visible_back {"views": [...], "sidecar": "r_head.json"}  faces the gate's cameras
                 (--evidence) see from behind: what back-face renders paint red
    layers       {"theta"|"u", "z"|"v", "min_mm": -6, "max_mm": 25, "rel": "target",
                  "min_layers": 2, "dilate_mm": 2, "cell_mm": 0.4,
                  "outer_colors": [...], "outer_tol": 45, "outer_luma_min": L}
                 columns crossing two or more surfaces inside the height window
                 (folds, flaps, overhangs), dilated: swallow these whole and a chart
                 fill's rim lands on single-layer surface
  filters:
    height {"min_mm", "max_mm", "rel": "target" | "chart"}   luma {"min", "max"}
    color {"colors": ["#rrggbb", ...], "tol": 40}           facing {"min", "max"}
    covered {"max_mm": 2}  another surface within max_mm above (folded layers, but
                 also the skin just under a tight overhang)
    thin {"max_mm": 0.5}   the inward ray exits within max_mm (flaps; also the outer
                 skin lying on a hidden fold)
  growth:
    grow, shrink {"rings": n}     flood {"rings", "height", "luma", "facing"}: grow
                 through neighbours passing the tests (along a flap down to the skin)
    close {"max_faces": n}        absorb kept islands the patch surrounds
    drop_small {"min_faces": n}   fix_pinches {}  absorb kept faces at rim pinches

Fill params (--params P.json; sweep takes a list or {"grid": {...}} of these):
  mode "auto" | "chart" | "disk"   chart: a height field over the chart, needs every
        rim to project to a simple loop (select reports crossings); disk: each rim
        loop filled in 3D (minimum-area or Liepa triangulation, refinement, fairing,
        flips and tangential smoothing); auto: chart when it can
  target_mode "none" (thin plate across the rim; removes defects) | "file" (pull onto
        --target) | "envelope" (follow the old outer surface: remesh in place) |
        "mixed" (--target where the visible colour is skin, the envelope elsewhere:
        skin_colors [...], skin_tol 45, else skin_luma 120)
        default: "file" with --target, else "none"
  blend_mm 6        the rim's offset from the target fades out over about this
  target_offset_mm 0
  edge_mm | edge_scale 0.8   edge length, or this x the median edge around the rim
  density 1.0, improve_rounds 4, liepa_dihedral false   disk mode (Liepa's dihedral
        criterion helps when the rim's neighbours are clean, hurts when crumpled)
  texture "transfer" (old surface along the new normal; ray_out_mm 8, ray_in_mm 8,
        src_rings 3) | "inpaint" (rim colour diffused inward); tex_scale 1.0, pad_px 8
  rim_normals "blend" | "base" | "new"   rim rows keep the kept side's normals (no
        shading seam); blend eases the interior into them over normal_feather_mm 3
"""
import argparse
import io
import json
import sys
import time
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import meshkit as mk  # noqa: E402
import patchkit as pk  # noqa: E402

FILL_DEFAULTS = {
    "mode": "auto", "edge_mm": None, "edge_scale": 0.8, "smooth_iters": 4, "grade": 0.5,
    "liepa_dihedral": False, "density": 1.0, "improve_rounds": 4,
    "target_mode": None, "blend_mm": 6.0, "target_offset_mm": 0.0,
    "skin_colors": None, "skin_tol": 45.0, "skin_luma": 120.0, "feather_iters": 6,
    "texture": "transfer", "ray_out_mm": 8.0, "ray_in_mm": 8.0, "src_rings": 3, "tex_scale": 1.0, "pad_px": 8,
    "rim_normals": "blend", "normal_feather_mm": 3.0,
}


class PatchError(SystemExit):
    pass


# ----------------------------------------------------------------------- base


class Base:
    def __init__(self, path, front_axis="-Y"):
        self.path = str(path)
        self.g = mk.GLB(self.path)
        self.frame = mk.Frame(self.g.P, front_axis)
        self.V = self.frame.to_rig(self.g.P)
        self.F = self.g.F
        self.grp, self.Fw = mk.welded(self.g.P, self.F)
        self.nw = int(self.grp.max()) + 1
        rep = np.full(self.nw, -1, np.int64)
        rep[self.grp[::-1]] = np.arange(len(self.grp))[::-1]
        self.rep = rep                                  # first row of each welded vertex
        self.Vw = self.V[rep]
        self.face_prim = np.zeros(len(self.F), np.int64)
        for k, pr in enumerate(self.g.prims):
            self.face_prim[pr["f0"]:pr["f0"] + pr["nf"]] = k
        self._colors = None

    def prim_json(self, k):
        pr = self.g.prims[k]
        return self.g.js["meshes"][pr["mesh"]]["primitives"][pr["prim"]]

    def material(self, k):
        p = self.prim_json(k)
        return self.g.js["materials"][p["material"]] if "material" in p else {}

    def texture_image(self, tex_info):
        """Decoded image (H, W, C uint8) for a material textureInfo."""
        from PIL import Image
        js = self.g.js
        src = js["textures"][tex_info["index"]]["source"]
        im = Image.open(io.BytesIO(self.g.image_bytes(src)))
        im = im.convert("RGBA" if im.mode in ("RGBA", "LA", "P") else "RGB")
        return np.asarray(im)

    def face_colors(self):
        """Base-colour texel (RGB) at every face's UV centroid."""
        if self._colors is None:
            col = np.zeros((len(self.F), 3))
            for k, pr in enumerate(self.g.prims):
                bc = self.material(k).get("pbrMetallicRoughness", {}).get("baseColorTexture")
                if bc is None:
                    continue
                img = self.texture_image(bc)
                H, W = img.shape[:2]
                f = np.arange(pr["f0"], pr["f0"] + pr["nf"])
                uv = self.g.UV[self.F[f]].mean(1)
                x = np.clip((uv[:, 0] * W).astype(int), 0, W - 1)
                y = np.clip((uv[:, 1] * H).astype(int), 0, H - 1)
                col[f] = img[y, x, :3]
            self._colors = col
        return self._colors


def make_chart(spec, B, evidence=None, rim_w=None, faces=None):
    spec = dict(spec or {"type": "cylinder", "pivot": "evidence"})
    if spec["type"] == "cylinder":
        pv = spec.get("pivot", "evidence")
        if pv == "evidence":
            if not evidence:
                raise PatchError("a cylinder chart needs \"pivot\": [x, y] or --evidence (r_head.json pivot_xy)")
            js = json.loads((Path(evidence) / "renders" / "r_head.json").read_text())
            pv = js["views"]["front"]["pivot_xy"]
        R0 = spec.get("R0")
        if R0 is None:
            pts = B.Vw[rim_w] if rim_w is not None and len(rim_w) else B.V[B.F[faces].ravel()]
            R0 = float(np.median(np.hypot(pts[:, 0] - pv[0], pts[:, 1] - pv[1])))
        return pk.CylChart(pv, R0)
    if spec["type"] == "plane":
        if "origin" in spec:
            return pk.PlaneChart(spec["origin"], spec["e1"], spec["e2"])
        pts = B.V[np.unique(B.F[faces])]
        n, _ = mk.face_normals(B.V, B.F[faces])
        return pk.PlaneChart.fit(pts, n.mean(0))
    raise PatchError(f"unknown chart {spec}")


def load_target(path, chart, B):
    """A height function on the chart: (uv) -> h, NaN where undefined."""
    if path is None:
        return None
    p = Path(path)
    if p.suffix == ".npz":
        T = pk.RadialGridTarget(str(p))
        if chart.kind != "cylinder":
            raise PatchError("a radial grid target needs a cylinder chart")
        if T.pivot is not None and np.hypot(T.pivot[0] - chart.px, T.pivot[1] - chart.py) > 1e-6:
            raise PatchError(f"target pivot {T.pivot} differs from the chart pivot {(chart.px, chart.py)}")
        return lambda uv: T.height(chart, uv)
    if p.suffix.lower() == ".glb":
        gt = mk.GLB(str(p))
        sc = _make_scene(B.frame.to_rig(gt.P), gt.F)
        return lambda uv: cast_down(sc, chart, uv, 0.6)[0]
    raise PatchError("targets: a radial grid .npz or a .glb in the base's glTF space")


def _make_scene(V, F):
    import open3d as o3d
    m = o3d.t.geometry.TriangleMesh()
    m.vertex.positions = o3d.core.Tensor(V.astype(np.float32))
    m.triangle.indices = o3d.core.Tensor(F.astype(np.int32))
    sc = o3d.t.geometry.RaycastingScene()
    sc.add_triangles(m)
    return sc


def cast_down(scene, chart, uv, h_top):
    """Outermost surface below chart height h_top, along -height direction:
    (height, primitive id in the scene, barycentric uv); NaN / -1 where nothing
    is hit."""
    import open3d as o3d
    h_top = np.broadcast_to(np.asarray(h_top, float), (len(uv),))
    o = chart.lift(uv, h_top)
    rays = np.c_[o, -chart.height_dir(uv)].astype(np.float32)
    ans = scene.cast_rays(o3d.core.Tensor(rays))
    t = ans["t_hit"].numpy().astype(float)
    hit = np.isfinite(t)
    pid = np.where(hit, ans["primitive_ids"].numpy().astype(np.int64), -1)
    return np.where(hit, h_top - t, np.nan), pid, ans["primitive_uvs"].numpy()


def layer_counts(scene, chart, uv, h_lo, h_hi):
    """Surfaces crossed between chart heights h_lo and h_hi along the height
    direction: 1 on a single-layer surface, 3+ over a fold or an overhang."""
    import open3d as o3d
    h_lo = np.broadcast_to(np.asarray(h_lo, float), (len(uv),))
    h_hi = np.broadcast_to(np.asarray(h_hi, float), (len(uv),))
    o = chart.lift(uv, h_hi)
    rays = np.c_[o, -chart.height_dir(uv)].astype(np.float32)
    ans = scene.list_intersections(o3d.core.Tensor(rays))
    splits = ans["ray_splits"].numpy()
    t = ans["t_hit"].numpy()
    ids = np.repeat(np.arange(len(uv)), np.diff(splits))
    ok = t <= (h_hi - h_lo)[ids]
    return np.bincount(ids[ok], minlength=len(uv))


def sample_texture(img, uv):
    """Nearest texel of img (H, W, C) at glTF UVs."""
    H, W = img.shape[:2]
    return img[np.clip((uv[:, 1] * H).astype(int), 0, H - 1), np.clip((uv[:, 0] * W).astype(int), 0, W - 1)]


# --------------------------------------------------------------------- select


def _ids(step, n):
    if "ids" in step:
        return np.asarray(step["ids"], np.int64)
    f = Path(step["file"])
    if f.suffix == ".npy":
        return np.load(f, allow_pickle=False).astype(np.int64)
    d = json.loads(f.read_text())
    return np.asarray(d.get("faces", d.get("rows", d)), np.int64)


def _hex(c):
    c = c.lstrip("#")
    return np.array([int(c[i:i + 2], 16) for i in (0, 2, 4)], float)


def kept_components(B, mask):
    """Connected components (welded-edge adjacency) of the faces NOT in mask."""
    keep = np.flatnonzero(~mask)
    return keep, face_components(B, keep)


def face_components(B, faces):
    """Component label per face of `faces` (welded-edge adjacency)."""
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components
    Fw = B.Fw[faces]
    e = np.concatenate([Fw[:, [0, 1]], Fw[:, [1, 2]], Fw[:, [2, 0]]])
    key = np.minimum(e[:, 0], e[:, 1]) * B.nw + np.maximum(e[:, 0], e[:, 1])
    fi = np.tile(np.arange(len(faces)), 3)
    order = np.argsort(key, kind="stable")
    ks, fs = key[order], fi[order]
    same = ks[1:] == ks[:-1]
    a, b = fs[:-1][same], fs[1:][same]
    G = coo_matrix((np.ones(len(a)), (a, b)), shape=(len(faces), len(faces)))
    return connected_components(G, directed=False)[1]


def thickness(B, faces, reach=0.02):
    """Distance from each face's centroid along its inward normal to the next
    surface (m; `reach` where nothing is hit). Solid parts are millimetres thick;
    flaps, fins and folded layers are near zero."""
    import open3d as o3d
    scn = _scene(B)
    n, _ = mk.face_normals(B.V, B.F[faces])
    c = B.V[B.F[faces]].mean(1)
    o = c - n * 2e-6
    ans = scn.cast_rays(o3d.core.Tensor(np.c_[o, -n].astype(np.float32)))
    t = ans["t_hit"].numpy().astype(float)
    return np.where(np.isfinite(t), np.minimum(t, reach), reach)


def visible_back_faces(B, cam_locations):
    """Faces seen from any of these camera positions with their back to it: what
    the gates' back-face renders paint red."""
    import open3d as o3d
    scn = _scene(B)
    c = B.V[B.F].mean(1)
    nrm, _ = mk.face_normals(B.V, B.F)
    out = np.zeros(len(B.F), bool)
    for loc in cam_locations:
        o = np.asarray(loc, float)
        d = c - o
        dist = np.linalg.norm(d, axis=1)
        d /= dist[:, None]
        ans = scn.cast_rays(o3d.core.Tensor(np.c_[np.tile(o, (len(c), 1)), d].astype(np.float32)))
        pid = ans["primitive_ids"].numpy().astype(np.int64)
        seen = pid == np.arange(len(c))
        out |= seen & ((nrm * (o - c)).sum(1) < 0)
    return out


def cover_gap(B, chart, faces, reach=0.05):
    """Distance from each face's centroid outward along the chart's height
    direction to the next surface above it (m; `reach` when open to the outside).
    Folded layers lie a fraction of a millimetre under the layer above them."""
    import open3d as o3d
    c = B.V[B.F[faces]].mean(1)
    uvf, _ = chart.to_chart(c)
    d = chart.height_dir(uvf)
    ans = _scene(B).cast_rays(o3d.core.Tensor(np.c_[c + d * 2e-6, d].astype(np.float32)))
    t = ans["t_hit"].numpy().astype(float)
    return np.where(np.isfinite(t), np.minimum(t, reach), reach)


def _scene(B):
    if getattr(B, "_scn", None) is None:
        B._scn = _make_scene(B.V, B.F)
    return B._scn


def layers_footprint(B, chart, target, st):
    """Chart cells whose column holds two or more surfaces inside the height
    window, dilated by dilate_mm: the region a height-field patch must swallow
    whole, so that its rim lies on single-layer surface."""
    from scipy.ndimage import binary_dilation
    cell = st.get("cell_mm", 0.4) / 1000
    if "theta" in st:
        u0, u1 = (np.radians(np.asarray(st["theta"], float)) * chart.R0)
    else:
        u0, u1 = st["u"]
    v0, v1 = st.get("z", st.get("v"))
    us = np.arange(u0, u1 + 1e-12, cell)
    vs = np.arange(v0, v1 + 1e-12, cell)
    UU, VV = np.meshgrid(us, vs)
    uv = np.c_[UU.ravel(), VV.ravel()]
    if st.get("rel", "target") == "target":
        if target is None:
            raise PatchError("layers rel=target needs --target")
        ref = target(uv)
    else:
        ref = np.zeros(len(uv))
    lo = ref + st.get("min_mm", -6) / 1000
    hi = ref + st.get("max_mm", 25) / 1000
    cnt = layer_counts(_scene(B), chart, uv, lo, hi).reshape(UU.shape)
    foot = cnt >= st.get("min_layers", 2)
    if st.get("outer_colors") or "outer_luma_min" in st:
        # count a column only where its visible (outermost) surface has these colours
        _, pid, bu = cast_down(_scene(B), chart, uv, hi)
        col = _hit_colors(B, pid, bu)
        ok = np.ones(len(uv), bool)
        if st.get("outer_colors"):
            d = np.min([np.linalg.norm(col - _hex(c), axis=1) for c in st["outer_colors"]], axis=0)
            ok &= d <= st.get("outer_tol", 45)
        if "outer_luma_min" in st:
            ok &= col.mean(1) >= st["outer_luma_min"]
        foot &= np.nan_to_num(ok, nan=0).astype(bool).reshape(UU.shape)
    r = int(np.ceil(st.get("dilate_mm", 2.0) / 1000 / cell))
    if r > 0:
        yy, xx = np.mgrid[-r:r + 1, -r:r + 1]
        foot = binary_dilation(foot, structure=(xx * xx + yy * yy) <= r * r)
    return {"us": us, "vs": vs, "foot": foot, "lo": lo.reshape(UU.shape), "hi": hi.reshape(UU.shape),
            "counts": cnt}


def run_recipe(B, recipe, evidence=None, target_path=None):
    n = len(B.F)
    cen = B.V[B.F].mean(1)
    spec = recipe.get("chart", {"type": "cylinder", "pivot": "evidence"})
    sel = np.zeros(n, bool)
    chart, uv, h, target = None, None, None, None

    def ensure_chart():
        nonlocal chart, uv, h, target
        if chart is None:
            seed = np.flatnonzero(sel) if sel.any() else np.arange(min(n, 1000))
            chart = make_chart(spec, B, evidence, faces=seed)
            uv, h = chart.to_chart(cen)
            target = load_target(target_path, chart, B)
        return chart

    log = []
    for st in recipe["steps"]:
        op = st["op"]
        before = int(sel.sum())
        st_log = {}
        if op in ("chart_box", "chart_poly", "box", "faces", "rows", "layers", "visible_back"):
            mode = st.get("mode", "add")
            if op == "visible_back":
                ev = st.get("evidence", evidence)
                if not ev:
                    raise PatchError("visible_back needs --evidence (the gate's head cameras)")
                side = json.loads((Path(ev) / "renders" / st.get("sidecar", "r_head.json")).read_text())
                views = st.get("views") or [v for v in side["views"] if "@" not in v]
                m = visible_back_faces(B, [side["views"][v]["location"] for v in views])
                st_log = {"views": views}
            elif op == "layers":
                ensure_chart()
                fp = layers_footprint(B, chart, target, st)
                us, vs = fp["us"], fp["vs"]
                cell = us[1] - us[0] if len(us) > 1 else 1.0
                iu = np.round((uv[:, 0] - us[0]) / cell).astype(np.int64)
                iv = np.round((uv[:, 1] - vs[0]) / cell).astype(np.int64)
                inb = (iu >= 0) & (iu < len(us)) & (iv >= 0) & (iv < len(vs))
                m = np.zeros(n, bool)
                k = np.flatnonzero(inb)
                ok = fp["foot"][iv[k], iu[k]] & (h[k] >= fp["lo"][iv[k], iu[k]]) & (h[k] <= fp["hi"][iv[k], iu[k]])
                m[k[ok]] = True
                st_log = {"footprint_cells": int(fp["foot"].sum()), "multi_layer_cells":
                          int((fp["counts"] >= st.get("min_layers", 2)).sum())}
            elif op == "chart_box" and "boxes" in st:
                ensure_chart()
                m = np.zeros(n, bool)
                th = np.degrees(uv[:, 0] / chart.R0) if chart.kind == "cylinder" else uv[:, 0]
                for a0, a1, b0, b1 in st["boxes"]:
                    m |= (th >= a0) & (th <= a1) & (uv[:, 1] >= b0) & (uv[:, 1] <= b1)
            elif op == "chart_box":
                ensure_chart()
                if "theta" in st:
                    th = np.degrees(uv[:, 0] / chart.R0)
                    m = (th >= st["theta"][0]) & (th <= st["theta"][1]) & (uv[:, 1] >= st["z"][0]) & (uv[:, 1] <= st["z"][1])
                else:
                    m = (uv[:, 0] >= st["u"][0]) & (uv[:, 0] <= st["u"][1]) & (uv[:, 1] >= st["v"][0]) & (uv[:, 1] <= st["v"][1])
            elif op == "chart_poly":
                ensure_chart()
                poly = np.asarray(st["points"], float)
                if chart.kind == "cylinder":
                    poly = np.c_[np.radians(poly[:, 0]) * chart.R0, poly[:, 1]]
                m = pk.point_in_poly(uv, poly)
            elif op == "box":
                m = np.all((cen >= st["min"]) & (cen <= st["max"]), axis=1)
            elif op == "faces":
                m = np.zeros(n, bool)
                m[_ids(st, n)] = True
            else:
                m = np.isin(B.F, _ids(st, n)).any(1)
            sel = sel | m if mode == "add" else (sel & m if mode == "keep" else sel & ~m)
        elif op in ("height", "color", "facing", "luma", "thin", "covered"):
            mode = st.get("mode", "keep")
            if op == "height":
                ensure_chart()
                if st.get("rel", "target") == "target":
                    if target is None:
                        raise PatchError("height rel=target needs --target")
                    d = (h - target(uv)) * 1000
                else:
                    d = h * 1000
                m = np.isfinite(d) & (d >= st.get("min_mm", -np.inf)) & (d <= st.get("max_mm", np.inf))
            elif op == "covered":
                ensure_chart()
                m = np.zeros(n, bool)
                cand = np.flatnonzero(sel) if st.get("mode", "keep") == "keep" else np.arange(n)
                m[cand] = cover_gap(B, chart, cand) * 1000 <= st.get("max_mm", 2.0)
            elif op == "thin":
                m = np.zeros(n, bool)
                cand = np.flatnonzero(sel) if st.get("mode", "keep") == "keep" else np.arange(n)
                m[cand] = thickness(B, cand) * 1000 <= st.get("max_mm", 0.5)
            elif op == "luma":
                lum = B.face_colors().mean(1)
                m = (lum >= st.get("min", 0)) & (lum <= st.get("max", 255))
            elif op == "color":
                col = B.face_colors()
                tol = float(st.get("tol", 40))
                m = np.zeros(n, bool)
                for c in st["colors"]:
                    m |= np.linalg.norm(col - _hex(c), axis=1) <= tol
            else:
                ensure_chart()
                nrm, _ = mk.face_normals(B.V, B.F)
                d = (nrm * chart.height_dir(uv)).sum(1)
                m = (d >= st.get("min", -1.0)) & (d <= st.get("max", 1.0))
            sel = sel & m if mode == "keep" else (sel & ~m if mode == "remove" else sel | m)
        elif op in ("grow", "shrink"):
            for _ in range(int(st.get("rings", 1))):
                if op == "grow":
                    verts = np.unique(B.Fw[sel])
                    sel = np.isin(B.Fw, verts).any(1)
                else:
                    verts = np.unique(B.Fw[~sel])
                    sel = sel & ~np.isin(B.Fw, verts).any(1)
        elif op == "close":
            keep, comp = kept_components(B, sel)
            sizes = np.bincount(comp)
            touch = np.isin(B.Fw[keep], np.unique(B.Fw[sel])).any(1)
            main = np.argmax(sizes)
            cand = np.unique(comp[touch])
            absorb = [c for c in cand if c != main and sizes[c] <= st.get("max_faces", 10 ** 9)]
            # an island is surrounded when none of its vertices touch other kept components
            sel[keep[np.isin(comp, absorb)]] = True
        elif op == "drop_small":
            faces = np.flatnonzero(sel)
            comp = face_components(B, faces)
            sizes = np.bincount(comp)
            small = np.flatnonzero(sizes < st.get("min_faces", 50))
            sel[faces[np.isin(comp, small)]] = False
        elif op == "flood":
            # grow through neighbouring faces that pass the predicates, e.g. along a
            # protruding flap until it meets the skin
            ensure_chart()
            ok = np.ones(n, bool)
            if "height" in st:
                hp = st["height"]
                ref = target(uv) if (hp.get("rel", "target") == "target" and target is not None) else 0.0
                d = (h - ref) * 1000
                ok &= np.isfinite(d) & (d >= hp.get("min_mm", -np.inf)) & (d <= hp.get("max_mm", np.inf))
            if "luma" in st:
                lum = B.face_colors().mean(1)
                ok &= (lum >= st["luma"].get("min", 0)) & (lum <= st["luma"].get("max", 255))
            if "facing" in st:
                nrm, _ = mk.face_normals(B.V, B.F)
                fac = (nrm * chart.height_dir(uv)).sum(1)
                ok &= (fac >= st["facing"].get("min", -1)) & (fac <= st["facing"].get("max", 1))
            for it in range(int(st.get("rings", 20))):
                ring = ~sel & np.isin(B.Fw, np.unique(B.Fw[sel])).any(1) & ok
                if not ring.any():
                    break
                sel |= ring
            st_log = {"rings_used": it + 1}
        elif op == "fix_pinches":
            for _ in range(int(st.get("max_iter", 10))):
                _, probs = pk.rim_loops(B.Fw, sel)
                pin = [p["pinch"] for p in probs if "pinch" in p]
                bad = [p["edge"] for p in probs if "edge" in p]
                verts = np.array(pin + [v for e in bad for v in e], np.int64)
                if not len(verts):
                    break
                sel |= np.isin(B.Fw, verts).any(1)
        else:
            raise PatchError(f"unknown op {op}")
        log.append({"op": op, "selected": int(sel.sum()), "delta": int(sel.sum()) - before, **st_log})
    ensure_chart()
    return np.flatnonzero(sel), chart, log


def _chart_labels(chart, uv):
    """Chart points as readable coordinates: [theta deg, z m] on a cylinder."""
    if chart.kind == "cylinder":
        return [[round(float(np.degrees(u / chart.R0)), 2), round(float(v), 4)] for u, v in uv]
    return [[round(float(u), 4), round(float(v), 4)] for u, v in uv]


def analyse(B, faces, chart):
    """What filling this patch would face: components, rim loops and their chart
    projection."""
    mask = np.zeros(len(B.F), bool)
    mask[faces] = True
    loops, problems = pk.rim_loops(B.Fw, mask)
    comp = face_components(B, faces) if len(faces) else np.zeros(0, int)
    out = {"faces": int(len(faces)), "components": sorted(np.bincount(comp).tolist(), reverse=True)[:20],
           "loops": [], "problems": problems[:50], "n_problems": len(problems)}
    loops_uv = []
    for l in loops:
        P = B.Vw[l]
        uv, _ = chart.to_chart(P)
        L = np.linalg.norm(np.roll(P, -1, 0) - P, axis=1)
        cr = pk.crossing_points(uv)
        ent = {"vertices": len(l), "perimeter_mm": round(float(L.sum() * 1000), 1),
               "edge_mm_p50": round(float(np.median(L) * 1000), 2),
               "signed_area_mm2": round(pk.signed_area(uv) * 1e6, 1), "self_crossings": int(len(cr))}
        if len(cr):
            ent["crossings_at"] = _chart_labels(chart, cr[:12])
        out["loops"].append(ent)
        out.setdefault("_crossings", []).extend(cr.tolist())
        loops_uv.append(uv)
    ok = not problems and all(l["self_crossings"] == 0 for l in out["loops"])
    if loops_uv:
        groups = pk.group_loops(loops_uv)
        out["groups"] = [{"outer": o, "holes": hs} for o, hs in groups]
        for o, hs in groups:
            if pk.signed_area(loops_uv[o]) >= 0 or any(pk.signed_area(loops_uv[k]) <= 0 for k in hs):
                ok = False
                out.setdefault("orientation_errors", []).append(o)
    out["fillable"] = bool(ok and loops)
    return out, loops, loops_uv


def preview(B, faces, chart, loops, path, target=None, size=1400, crossings=None):
    """Chart-space picture: kept surface (painter's order, outermost on top) in
    texture colour, patch faces tinted red, rim loops in yellow."""
    from PIL import Image, ImageDraw
    cen = B.V[B.F].mean(1)
    uvc, hc = chart.to_chart(cen)
    puv, _ = chart.to_chart(B.V[B.F[faces]].reshape(-1, 3))
    lo, hi = puv.min(0), puv.max(0)
    span = hi - lo
    lo, hi = lo - 0.25 * span, hi + 0.25 * span
    near = np.flatnonzero(np.all((uvc >= lo) & (uvc <= hi), axis=1))
    near = near[np.argsort(hc[near])]
    k = size / max(hi - lo)
    W, H = int((hi - lo)[0] * k) + 1, int((hi - lo)[1] * k) + 1
    img = Image.new("RGB", (W, H), (20, 20, 24))
    d = ImageDraw.Draw(img)
    col = B.face_colors()
    inpatch = np.zeros(len(B.F), bool)
    inpatch[faces] = True
    tri_uv, _ = chart.to_chart(B.V[B.F[near]].reshape(-1, 3))
    tri_uv = tri_uv.reshape(-1, 3, 2)
    for f, t in zip(near, tri_uv):
        pts = [((x - lo[0]) * k, (hi[1] - y) * k) for x, y in t]
        c = col[f]
        if inpatch[f]:
            c = 0.45 * c + 0.55 * np.array([255, 40, 40])
        d.polygon(pts, fill=tuple(int(v) for v in c))
    for l in loops:
        uv, _ = chart.to_chart(B.Vw[l])
        pts = [((x - lo[0]) * k, (hi[1] - y) * k) for x, y in uv]
        d.line(pts + pts[:1], fill=(255, 230, 0), width=2)
    for x, y in crossings if crossings is not None else []:
        px, py = (x - lo[0]) * k, (hi[1] - y) * k
        d.ellipse([px - 5, py - 5, px + 5, py + 5], outline=(0, 255, 255), width=2)
    img.save(path)
    return str(path)


def cmd_select(a):
    B = Base(a.base, a.front_axis)
    recipe = json.loads(Path(a.recipe).read_text())
    faces, chart, log = run_recipe(B, recipe, a.evidence, a.target)
    info, loops, _ = analyse(B, faces, chart)
    out = {"faces": faces.tolist(), "chart": chart.to_json(), "base": B.path, "recipe": recipe,
           "analysis": {k: v for k, v in info.items() if k != "_crossings"}, "log": log}
    Path(a.out).write_text(json.dumps(out))
    cross = info.pop("_crossings", [])
    rep = {"patch": a.out, **info, "log": log}
    if a.preview:
        rep["preview"] = preview(B, faces, chart, loops, a.preview, crossings=cross)
    print(json.dumps(rep, indent=2))


# ----------------------------------------------------------------------- fill


def _texel_density(B, faces, img_shape):
    """Texels per metre (rig frame) over the given faces."""
    H, W = img_shape[:2]
    uv = B.g.UV[B.F[faces]]
    d1, d2 = uv[:, 1] - uv[:, 0], uv[:, 2] - uv[:, 0]
    a_uv = 0.5 * np.abs(d1[:, 0] * d2[:, 1] - d1[:, 1] * d2[:, 0]) * W * H
    _, a3 = mk.face_normals(B.V, B.F[faces])
    return float(np.sqrt(a_uv.sum() / max(a3.sum(), 1e-30)))


def _pack(sizes, pad):
    """Shelf-pack islands (w, h) in pixels; returns offsets and the atlas size
    (powers of two)."""
    order = np.argsort([-s[1] for s in sizes])
    total = sum((w + 2 * pad) * (h + 2 * pad) for w, h in sizes)
    width = max(max(w for w, _ in sizes) + 2 * pad, int(np.sqrt(total) * 1.15))
    x = y = shelf = 0
    off = [None] * len(sizes)
    for i in order:
        w, h = sizes[i]
        if x + w + 2 * pad > width:
            x, y, shelf = 0, y + shelf, 0
        off[i] = (x + pad, y + pad)
        x += w + 2 * pad
        shelf = max(shelf, h + 2 * pad)
    used_w, used_h = width, y + shelf
    p2 = lambda v: 1 << int(np.ceil(np.log2(max(v, 16))))  # noqa: E731
    return off, p2(used_w), p2(used_h)


def _bilinear(img, uv):
    H, W = img.shape[:2]
    x = uv[:, 0] * W - 0.5
    y = uv[:, 1] * H - 0.5
    x0 = np.clip(np.floor(x).astype(int), 0, W - 1)
    y0 = np.clip(np.floor(y).astype(int), 0, H - 1)
    x1, y1 = np.clip(x0 + 1, 0, W - 1), np.clip(y0 + 1, 0, H - 1)
    fx, fy = np.clip(x - x0, 0, 1)[:, None], np.clip(y - y0, 0, 1)[:, None]
    I = img.astype(np.float64)
    return ((I[y0, x0] * (1 - fx) + I[y0, x1] * fx) * (1 - fy) + (I[y1, x0] * (1 - fx) + I[y1, x1] * fx) * fy)


def _rasterize(uvpix, T, W, H):
    """Texel centres covered by each triangle: (texel_y, texel_x, tri, bary)."""
    ys, xs, ts, bs = [], [], [], []
    for t, (i, j, k) in enumerate(T):
        a, b, c = uvpix[i], uvpix[j], uvpix[k]
        x0, x1 = int(np.floor(min(a[0], b[0], c[0]))), int(np.ceil(max(a[0], b[0], c[0])))
        y0, y1 = int(np.floor(min(a[1], b[1], c[1]))), int(np.ceil(max(a[1], b[1], c[1])))
        gx, gy = np.meshgrid(np.arange(max(x0, 0), min(x1 + 1, W)), np.arange(max(y0, 0), min(y1 + 1, H)))
        px, py = gx.ravel() + 0.5, gy.ravel() + 0.5
        den = (b[1] - c[1]) * (a[0] - c[0]) + (c[0] - b[0]) * (a[1] - c[1])
        if abs(den) < 1e-12:
            continue
        l1 = ((b[1] - c[1]) * (px - c[0]) + (c[0] - b[0]) * (py - c[1])) / den
        l2 = ((c[1] - a[1]) * (px - c[0]) + (a[0] - c[0]) * (py - c[1])) / den
        l3 = 1 - l1 - l2
        m = (l1 >= -1e-6) & (l2 >= -1e-6) & (l3 >= -1e-6)
        ys.append(gy.ravel()[m]); xs.append(gx.ravel()[m]); ts.append(np.full(m.sum(), t))
        bs.append(np.c_[l1[m], l2[m], l3[m]])
    if not ys:
        return np.zeros(0, int), np.zeros(0, int), np.zeros(0, int), np.zeros((0, 3))
    ys, xs, ts, bs = np.concatenate(ys), np.concatenate(xs), np.concatenate(ts), np.concatenate(bs)
    key = ys * W + xs
    _, first = np.unique(key, return_index=True)
    return ys[first], xs[first], ts[first], bs[first]


def _inpaint(img, known, region):
    """Harmonic fill of img over `region & ~known` from the known texels
    (4-neighbour Laplace, Neumann at the region's edge)."""
    from scipy.sparse import coo_matrix
    from scipy.sparse.linalg import spsolve
    unk = region & ~known
    if not unk.any():
        return img
    H, W = unk.shape
    idx = -np.ones((H, W), np.int64)
    uy, ux = np.nonzero(unk)
    idx[uy, ux] = np.arange(len(uy))
    rows, cols, vals = [], [], []
    diag = np.zeros(len(uy))
    rhs = np.zeros((len(uy), img.shape[2]))
    for dy, dx in ((-1, 0), (1, 0), (0, -1), (0, 1)):
        ny, nx = uy + dy, ux + dx
        inb = (ny >= 0) & (ny < H) & (nx >= 0) & (nx < W)
        ny, nx = np.clip(ny, 0, H - 1), np.clip(nx, 0, W - 1)
        is_u = inb & unk[ny, nx]
        is_k = inb & known[ny, nx] & region[ny, nx]
        diag += is_u | is_k
        r = np.flatnonzero(is_u)
        rows.append(r); cols.append(idx[ny[r], nx[r]]); vals.append(-np.ones(len(r)))
        kk = np.flatnonzero(is_k)
        rhs[kk] += img[ny[kk], nx[kk]]
    A = coo_matrix((np.concatenate(vals + [diag + 1e-9]), (np.concatenate(rows + [np.arange(len(uy))]),
                                                          np.concatenate(cols + [np.arange(len(uy))]))),
                   shape=(len(uy), len(uy))).tocsc()
    out = img.copy()
    sol = spsolve(A, rhs)
    out[uy, ux] = sol.reshape(len(uy), -1)
    return out


def _dilate(img, covered, pad):
    from scipy.ndimage import distance_transform_edt
    d, (iy, ix) = distance_transform_edt(~covered, return_indices=True)
    m = (~covered) & (d <= pad)
    out = img.copy()
    out[m] = img[iy[m], ix[m]]
    return out


def _hit_colors(B, pid, bary):
    """Base colour at ray hits (scene over B.F): (N, 3); NaN rows where missed."""
    col = np.full((len(pid), 3), np.nan)
    ok = pid >= 0
    f = pid[ok]
    w1, w2 = bary[ok, 0], bary[ok, 1]
    Fh = B.F[f]
    uv = B.g.UV[Fh[:, 0]] * (1 - w1 - w2)[:, None] + B.g.UV[Fh[:, 1]] * w1[:, None] + B.g.UV[Fh[:, 2]] * w2[:, None]
    out = np.full((len(f), 3), np.nan)
    for k in np.unique(B.face_prim[f]):
        bc = B.material(int(k)).get("pbrMetallicRoughness", {}).get("baseColorTexture")
        if bc is None:
            continue
        m = B.face_prim[f] == k
        out[m] = sample_texture(B.texture_image(bc), uv[m])[:, :3]
    col[ok] = out
    return col


def _skin_weight(B, pid, bary, prm):
    """1 where the visible surface is skin (follow the skin target), 0 elsewhere
    (follow the envelope): by distance to skin_colors, or by luma."""
    col = _hit_colors(B, pid, bary)
    if prm.get("skin_colors"):
        d = np.min([np.linalg.norm(col - _hex(c), axis=1) for c in prm["skin_colors"]], axis=0)
        w = np.clip(1.5 - d / prm["skin_tol"], 0, 1)
    else:
        w = np.clip((col.mean(1) - prm["skin_luma"]) / 20 + 0.5, 0, 1)
    return np.where(np.isfinite(w), w, 0.0)


def _smooth_on_mesh(w, T, iters):
    from scipy.sparse import coo_matrix
    n = len(w)
    E = np.r_[T[:, [0, 1]], T[:, [1, 2]], T[:, [2, 0]]]
    A = coo_matrix((np.ones(2 * len(E)), (np.r_[E[:, 0], E[:, 1]], np.r_[E[:, 1], E[:, 0]])), shape=(n, n)).tocsr()
    deg = np.maximum(np.asarray(A.sum(1)).ravel(), 1)
    for _ in range(iters):
        w = 0.5 * w + 0.5 * (A @ w) / deg
    return w


def blend_rim_normals(X, T, nfix, n_rim, feather):
    """Vertex normals for a fill whose first nfix vertices carry fixed normals
    n_rim (the kept side's): geometric normals inside, plus the rim's correction
    diffused inward by a screened Laplace solve, gone after ~feather metres."""
    from scipy.sparse import diags
    from scipy.sparse.linalg import spsolve
    nP = len(X)
    Ng = np.zeros((nP, 3))
    c3 = np.cross(X[T[:, 1]] - X[T[:, 0]], X[T[:, 2]] - X[T[:, 0]])
    for k in range(3):
        np.add.at(Ng, T[:, k], c3)
    Ng /= np.maximum(np.linalg.norm(Ng, axis=1, keepdims=True), 1e-30)
    N = Ng.copy()
    N[:nfix] = n_rim
    if nP > nfix:
        Lc, Mc = pk.cotan_laplacian(X, T)
        A = (Lc + diags(Mc / feather ** 2)).tocsr()
        unk = np.arange(nfix, nP)
        delta = np.zeros((nP, 3))
        delta[:nfix] = n_rim - Ng[:nfix]
        rhs = -(A[unk][:, :nfix] @ delta[:nfix])
        delta[unk] = spsolve(A[unk][:, unk].tocsc(), rhs).reshape(len(unk), 3)
        Nn = Ng[nfix:] + delta[nfix:]
        N[nfix:] = Nn / np.maximum(np.linalg.norm(Nn, axis=1, keepdims=True), 1e-30)
    return N


def _srgb_to_lin(c):
    c = np.asarray(c, float) / 255.0
    return np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)


def _lin_to_srgb(v):
    v = np.clip(v, 0, 1)
    return 255.0 * np.where(v <= 0.0031308, v * 12.92, 1.055 * v ** (1 / 2.4) - 0.055)


def fair_and_improve(X, T, nfix, cons, ringT, outerX, rounds, target_fn=None, blend=None, rim_id=None):
    """Fair the free vertices (index >= nfix) of a fill (X, T) together with the kept
    one-ring (ringT indexes [X; outerX]), then clean the triangles (collapses, flips,
    tangential smoothing), fair again, and clean once more lightly. The first nfix
    points never move. Returns (X, T, ringT) with ringT re-indexed."""
    def solve(X, T, ringT):
        nP = len(X)
        X_all = np.r_[X, outerX]
        T_all = np.r_[T, ringT] if len(ringT) else T
        known = np.zeros(len(X_all), bool)
        known[:nfix] = True
        known[nP:] = True
        rows = _closed_rows(T_all, len(X_all), nP)
        out = pk.fair_positions(X_all, T_all, known, rows, iters=3, target_fn=target_fn, blend=blend)[:nP]
        out[:nfix] = X[:nfix]
        return out
    X0 = X[:nfix].copy()
    X = solve(X, T, ringT)
    for r, refair in ((rounds, True), (2, False)):
        if r <= 0:
            continue
        n_old = len(X)
        X, T = pk.improve_mesh(X, T, nfix, cons, rounds=r, rim_id=rim_id)
        X[:nfix] = X0
        if len(ringT):
            ringT = np.where(ringT >= n_old, ringT - n_old + len(X), ringT)
        if refair:
            X = solve(X, T, ringT)
    return X, T, ringT


def _closed_rows(T, n, n_patch):
    """Patch vertices (index < n_patch) whose triangle fan is closed in T."""
    keys, _ = mk.edge_keys(T, n)
    uk, cnt = np.unique(keys, return_counts=True)
    open_v = np.unique(np.r_[uk[cnt == 1] // n, uk[cnt == 1] % n])
    return np.setdiff1d(np.arange(n_patch), open_v)


def cmd_fill(a):
    prm = json.loads(Path(a.params).read_text()) if a.params else {}
    B = Base(a.base, a.front_axis)
    rep = run_fill(B, a.patch, a.out, prm, a.target, a.evidence, a.front_axis)
    print(json.dumps(rep, indent=2))
    return rep


def run_fill(B, patch_path, out_path, params=None, target_path=None, evidence=None, front_axis="-Y",
             check=True):
    """Fill one patch into OUT_PATH; returns the report (also written as OUT_PATH.json)."""
    t0 = time.time()
    tim = {}
    prm = {**FILL_DEFAULTS, **(params or {})}
    PJ = json.loads(Path(patch_path).read_text())
    faces = np.asarray(PJ["faces"], np.int64)
    mask = np.zeros(len(B.F), bool)
    mask[faces] = True
    prims = np.unique(B.face_prim[faces])
    if len(prims) != 1:
        raise PatchError(f"the patch spans primitives {prims.tolist()}: patch one primitive at a time")
    pi = int(prims[0])
    prj = B.prim_json(pi)
    extra = set(prj["attributes"]) - {"POSITION", "NORMAL", "TEXCOORD_0"}
    if extra or prj.get("targets"):
        raise PatchError(f"unsupported attributes on the patched primitive: {sorted(extra)}"
                         f"{' + morph targets' if prj.get('targets') else ''}")
    loops, problems = pk.rim_loops(B.Fw, mask)
    if problems:
        raise PatchError(json.dumps({"error": "rim problems: run select with fix_pinches / grow",
                                     "problems": problems[:20]}))
    rim_w = np.concatenate([np.asarray(l) for l in loops])
    chart = pk.chart_from_json(PJ["chart"]) if "chart" in PJ else make_chart(None, B, evidence, rim_w)
    info, loops, loops_uv = analyse(B, faces, chart)
    info.pop("_crossings", None)
    rim_w = np.concatenate([np.asarray(l) for l in loops])
    mode = prm["mode"]
    if mode == "auto":
        mode = "chart" if info["fillable"] else "disk"
    if mode == "chart" and not info["fillable"]:
        raise PatchError(json.dumps({"error": "the rim does not project to simple, correctly nested loops "
                                     "on this chart: use mode disk, or reshape the patch", "analysis": info}))
    target = load_target(target_path, chart, B)
    off_t = prm["target_offset_mm"] / 1000
    tmode = prm["target_mode"] or ("file" if target is not None else "none")
    if tmode in ("file", "mixed") and target is None:
        raise PatchError(f"target_mode {tmode} needs --target")
    h_top = float(chart.to_chart(B.V[np.unique(B.F[faces])])[1].max()) + 0.005

    def target_heights(uvq, T_smooth=None):
        """Target height per chart point (NaN: none) for the chosen target mode."""
        if tmode == "none":
            return None
        if tmode == "file":
            return target(uvq) + off_t
        he, pid, bu = cast_down(_scene(B), chart, uvq, h_top)
        if tmode == "envelope":
            return he + off_t
        w = _skin_weight(B, pid, bu, prm)
        if T_smooth is not None:
            w = _smooth_on_mesh(w, T_smooth, prm["feather_iters"])
        hf = target(uvq)
        w = np.where(np.isfinite(hf), w, 0.0)
        return np.where(np.isfinite(he), w * np.nan_to_num(hf) + (1 - w) * he, hf) + off_t
    tim["setup"] = round(time.time() - t0, 2)

    # ---- edge length; the kept one-ring outside the rim
    ring_f = np.flatnonzero(~mask & np.isin(B.Fw, rim_w).any(1))
    if prm["edge_mm"]:
        h = prm["edge_mm"] / 1000
    else:
        Fr = B.F[ring_f]
        e = np.r_[np.linalg.norm(B.V[Fr[:, 0]] - B.V[Fr[:, 1]], axis=1),
                  np.linalg.norm(B.V[Fr[:, 1]] - B.V[Fr[:, 2]], axis=1),
                  np.linalg.norm(B.V[Fr[:, 2]] - B.V[Fr[:, 0]], axis=1)]
        h = float(np.median(e)) * prm["edge_scale"]
    nfix = len(rim_w)
    ringF = B.Fw[ring_f]
    outer = np.setdiff1d(np.unique(ringF), rim_w)
    tgt = None
    t1 = time.time()
    if mode == "chart":
        # height field over the chart: cannot fold
        P2, T2, nfix = pk.triangulate(loops_uv, h, grade=prm["grade"], smooth_iters=prm["smooth_iters"])
        tim["triangulate"] = round(time.time() - t1, 2)
        nP = len(P2)
        t1 = time.time()
        pos_of = {int(w): k for k, w in enumerate(rim_w)}
        for j, w in enumerate(outer):
            pos_of[int(w)] = nP + j
        ringT = np.vectorize(pos_of.get)(ringF) if len(ringF) else np.zeros((0, 3), int)
        uv_out, h_out = chart.to_chart(B.Vw[outer])
        uv_all = np.r_[P2, uv_out]
        ok = pk.orient_rows(uv_all, ringT) > 0 if len(ringT) else np.zeros(0, bool)
        T_all = np.r_[T2, ringT[ok]]
        known = np.zeros(len(uv_all), bool)
        known[:nfix] = True
        known[nP:] = True
        h_known = np.zeros(len(uv_all))
        h_known[:nfix] = chart.to_chart(B.Vw[rim_w])[1]
        h_known[nP:] = h_out
        rows = _closed_rows(T_all, len(uv_all), nP)
        tgt = target_heights(uv_all, T_all)
        hs = pk.solve_heights(uv_all, T_all, h_known, known, target=tgt,
                              blend=prm["blend_mm"] / 1000 if tgt is not None else None, rows=rows)
        X = chart.lift(P2, hs[:nP])
        X[:nfix] = B.Vw[rim_w]
        uvsrc = P2
        if tgt is not None:
            tgt = tgt[:nP]
    else:
        # each rim loop filled as a disk in 3D, then faired with the kept one-ring
        interior = 0
        offs_l = np.cumsum([0] + [len(l) for l in loops])
        parts = []
        # normals of the kept faces across each rim edge: the fill starts continuous with them
        e_all = np.r_[B.Fw[:, [0, 1]], B.Fw[:, [1, 2]], B.Fw[:, [2, 0]]]
        f_all = np.tile(np.arange(len(B.Fw)), 3)
        kept_e = ~mask[f_all]
        de_face = dict(zip(map(tuple, e_all[kept_e].tolist()), f_all[kept_e].tolist()))
        fn_all, _ = mk.face_normals(B.V, B.F)
        for li, l in enumerate(loops):
            l = np.asarray(l)
            nxt = np.roll(l, -1)
            n_out = np.array([fn_all[de_face[(int(a_), int(b_))]] for a_, b_ in zip(l, nxt)])
            Lr = np.linalg.norm(B.Vw[nxt] - B.Vw[l], axis=1)
            sig = 0.5 * (Lr + np.roll(Lr, 1)) / max(prm["density"], 1e-3)
            Xl, Tl = pk.fill_loop(B.Vw[l], sigma=sig, n_out=n_out if prm["liepa_dihedral"] else None)
            parts.append((li, Xl, Tl))
            interior += len(Xl) - len(l)
        nP = nfix + interior
        X = np.zeros((nP, 3))
        X[:nfix] = B.Vw[rim_w]
        T2 = []
        cur = nfix
        for li, Xl, Tl in parts:
            n_l = len(loops[li])
            idx = np.r_[np.arange(offs_l[li], offs_l[li] + n_l), np.arange(cur, cur + len(Xl) - n_l)]
            X[cur:cur + len(Xl) - n_l] = Xl[n_l:]
            cur += len(Xl) - n_l
            T2.append(idx[Tl])
        T2 = np.concatenate(T2)
        tim["triangulate"] = round(time.time() - t1, 2)
        t1 = time.time()
        pos_of = {int(w): k for k, w in enumerate(rim_w)}
        for j, w in enumerate(outer):
            pos_of[int(w)] = nP + j
        ringT = np.vectorize(pos_of.get)(ringF) if len(ringF) else np.zeros((0, 3), int)
        tfn = None
        if tmode != "none":
            def tfn(Xq):
                uvq, _ = chart.to_chart(Xq)
                return chart.lift(uvq, target_heights(uvq))
        cons = {(min(int(offs_l[li]) + k, int(offs_l[li]) + (k + 1) % len(l)),
                 max(int(offs_l[li]) + k, int(offs_l[li]) + (k + 1) % len(l)))
                for li, l in enumerate(loops) for k in range(len(l))}
        X, T2, ringT = fair_and_improve(X, T2, nfix, cons, ringT, B.Vw[outer], prm["improve_rounds"],
                                        tfn, prm["blend_mm"] / 1000 if tfn is not None else None)
        nP = len(X)
        # UV source: a conformal flattening per filled loop
        uvsrc = np.zeros((nP, 2))
        from scipy.sparse import coo_matrix as _coo
        from scipy.sparse.csgraph import connected_components as _cc
        E2 = np.r_[T2[:, [0, 1]], T2[:, [1, 2]], T2[:, [2, 0]]]
        _, vc = _cc(_coo((np.ones(len(E2)), (E2[:, 0], E2[:, 1])), shape=(nP, nP)), directed=False)
        x0 = 0.0
        for ci in np.unique(vc):
            vs = np.flatnonzero(vc == ci)
            tm = np.isin(T2[:, 0], vs)
            loc = -np.ones(nP, np.int64)
            loc[vs] = np.arange(len(vs))
            uvl = pk.lscm(X[vs], loc[T2[tm]])
            if (pk.orient_rows(uvl, loc[T2[tm]]) <= 0).mean() > 0.5:
                uvl[:, 0] = -uvl[:, 0]
            uvsrc[vs] = uvl - uvl.min(0) + [x0, 0]
            x0 += np.ptp(uvl[:, 0]) + 0.01
        if tmode != "none":
            tgt = target_heights(chart.to_chart(X)[0])
    tim["fair"] = round(time.time() - t1, 2)

    # ---- quality of the new surface
    ang = mk.min_angles_deg(X, T2)
    nrm, area3 = mk.face_normals(X, T2)
    cuv, _ = chart.to_chart(X[T2].mean(1))
    facing = (nrm * chart.height_dir(cuv)).sum(1)
    quality = {"mode": mode, "vertices": int(nP), "new_vertices": int(nP - nfix), "triangles": int(len(T2)),
               "loops": len(loops), "edge_mm": round(h * 1000, 3),
               "min_angle_deg_p0_p1_p5": [round(float(x), 2) for x in np.percentile(ang, [0, 1, 5])],
               "slivers_lt_2deg": int((ang < 2).sum()),
               "facing_vs_chart_min_p1": [round(float(facing.min()), 3), round(float(np.percentile(facing, 1)), 3)],
               "area_mm2": round(float(area3.sum() * 1e6), 1)}
    if tgt is not None and len(tgt) >= nP:
        tgt = tgt[:nP]
        hcur = chart.to_chart(X)[1]
        dt = (hcur[nfix:] - tgt[nfix:]) * 1000
        dt = dt[np.isfinite(dt)]
        if len(dt):
            quality["height_minus_target_mm"] = {"median": round(float(np.median(dt)), 3),
                                                 "p05": round(float(np.percentile(dt, 5)), 3),
                                                 "p95": round(float(np.percentile(dt, 95)), 3),
                                                 "covered": round(len(dt) / max(nP - nfix, 1), 3)}

    # ---- normals
    N = np.zeros((nP, 3))
    c = np.cross(X[T2[:, 1]] - X[T2[:, 0]], X[T2[:, 2]] - X[T2[:, 0]])
    for k in range(3):
        np.add.at(N, T2[:, k], c)
    N /= np.maximum(np.linalg.norm(N, axis=1, keepdims=True), 1e-30)
    if prm["rim_normals"] in ("base", "blend"):
        # the rim rows carry the kept side's stored normals, so shading has no
        # seam; with "blend" the next rings ease from them into the new surface
        nb = B.frame.vec_to_rig(B.g.N[B.rep[rim_w]])
        nb /= np.maximum(np.linalg.norm(nb, axis=1, keepdims=True), 1e-30)
        N[:nfix] = nb
        if prm["rim_normals"] == "blend" and nP > nfix:
            # diffuse the rim's correction (stored minus geometric normal) into the
            # patch with a screened Laplace solve: smooth, and gone after ~feather
            from scipy.sparse import diags
            from scipy.sparse.linalg import spsolve
            Ng = N.copy()
            c3 = np.cross(X[T2[:, 1]] - X[T2[:, 0]], X[T2[:, 2]] - X[T2[:, 0]])
            Ng[:] = 0
            for k in range(3):
                np.add.at(Ng, T2[:, k], c3)
            Ng /= np.maximum(np.linalg.norm(Ng, axis=1, keepdims=True), 1e-30)
            Lc, Mc = pk.cotan_laplacian(X, T2)
            ell = prm["normal_feather_mm"] / 1000
            A = (Lc + diags(Mc / ell ** 2)).tocsr()
            unk = np.arange(nfix, nP)
            delta = np.zeros((nP, 3))
            delta[:nfix] = nb - Ng[:nfix]
            rhs = -(A[unk][:, :nfix] @ delta[:nfix])
            delta[unk] = spsolve(A[unk][:, unk].tocsc(), rhs).reshape(len(unk), 3)
            Nn = Ng[nfix:] + delta[nfix:]
            N[nfix:] = Nn / np.maximum(np.linalg.norm(Nn, axis=1, keepdims=True), 1e-30)

    # ---- UV islands, one per connected component of the new mesh
    t1 = time.time()
    mat = B.material(pi)
    pbr = mat.get("pbrMetallicRoughness", {})
    slots = {k: v for k, v in (("baseColorTexture", pbr.get("baseColorTexture")),
                                ("metallicRoughnessTexture", pbr.get("metallicRoughnessTexture")),
                                ("occlusionTexture", mat.get("occlusionTexture")),
                                ("emissiveTexture", mat.get("emissiveTexture"))) if v is not None}
    for k, v in slots.items():
        if v.get("texCoord", 0) != 0 or v.get("extensions"):
            raise PatchError(f"{k}: only texCoord 0 without texture transforms is supported")
    imgs = {k: B.texture_image(v) for k, v in slots.items()}
    ref_img = imgs.get("baseColorTexture", next(iter(imgs.values()), None))
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components
    E2 = np.r_[T2[:, [0, 1]], T2[:, [1, 2]], T2[:, [2, 0]]]
    ncomp, vcomp = connected_components(coo_matrix((np.ones(len(E2)), (E2[:, 0], E2[:, 1])), shape=(nP, nP)),
                                        directed=False)
    rho = (_texel_density(B, ring_f, ref_img.shape) if ref_img is not None else 1024 / 0.1) * prm["tex_scale"]
    pad = int(prm["pad_px"])
    sizes, boxes = [], []
    for ci in range(ncomp):
        pts = uvsrc[vcomp == ci]
        lo, hi = pts.min(0), pts.max(0)
        boxes.append((lo, hi))
        sizes.append((int(np.ceil((hi - lo)[0] * rho)) + 1, int(np.ceil((hi - lo)[1] * rho)) + 1))
    offs, TW, TH = _pack(sizes, pad)
    if max(TW, TH) > 8192:
        raise PatchError(f"patch texture would be {TW}x{TH}: lower tex_scale")
    uvpix = np.zeros((nP, 2))
    for ci in range(ncomp):
        m = vcomp == ci
        lo, hi = boxes[ci]
        uvpix[m, 0] = offs[ci][0] + (uvsrc[m, 0] - lo[0]) * rho
        uvpix[m, 1] = offs[ci][1] + (hi[1] - uvsrc[m, 1]) * rho
    UVn = uvpix / [TW, TH]

    # ---- texture: transfer along the normal from the old surface, inpaint the rest
    ys, xs, ts, bs = _rasterize(uvpix, T2, TW, TH)
    p3 = (X[T2[ts]] * bs[:, :, None]).sum(1)
    n3 = (N[T2[ts]] * bs[:, :, None]).sum(1)
    n3 /= np.maximum(np.linalg.norm(n3, axis=1, keepdims=True), 1e-30)
    covered = np.zeros((TH, TW), bool)
    covered[ys, xs] = True
    src_kept = np.flatnonzero(~mask & (B.face_prim == pi))
    near_rim = np.flatnonzero(np.isin(B.Fw[src_kept], np.unique(
        B.Fw[mk.grow_faces(B.Fw, ring_f, max(0, int(prm["src_rings"]) - 1), B.nw)])).any(1))
    src_kept = src_kept[near_rim]
    import open3d as o3d
    if prm["texture"] == "transfer":
        # the old surface along the new normal: what the cameras saw there
        src = np.r_[faces, src_kept]
        scn = _make_scene(B.V, B.F[src])
        d_out, d_in = prm["ray_out_mm"] / 1000, prm["ray_in_mm"] / 1000
        ans = scn.cast_rays(o3d.core.Tensor(np.c_[p3 + n3 * d_out, -n3].astype(np.float32)))
        th_ = ans["t_hit"].numpy()
        pid = ans["primitive_ids"].numpy().astype(np.int64)
        puv = ans["primitive_uvs"].numpy()
        fsrc = src[np.clip(pid, 0, len(src) - 1)]
        fn, _ = mk.face_normals(B.V, B.F[fsrc])
        valid = np.isfinite(th_) & (th_ <= d_out + d_in) & ((fn * n3).sum(1) > 0.2)
    else:
        # inpaint: a thin band along the rim takes the kept side's colour at the
        # closest point; everything inside is filled from that band
        offs_r = np.cumsum([0] + [len(l) for l in loops])
        segs = [uvpix[offs_r[i]:offs_r[i + 1]] for i in range(len(loops))]
        dpx, _ = pk.seg_dist(np.c_[xs + 0.5, ys + 0.5], np.concatenate(segs),
                             np.concatenate([np.roll(sg, -1, axis=0) for sg in segs]))
        src = src_kept
        scn = _make_scene(B.V, B.F[src])
        ans = scn.compute_closest_points(o3d.core.Tensor(p3.astype(np.float32)))
        pid = ans["primitive_ids"].numpy().astype(np.int64)
        puv = ans["primitive_uvs"].numpy()
        fsrc = src[np.clip(pid, 0, len(src) - 1)]
        valid = dpx <= 2.0
    w1, w2 = puv[:, 0], puv[:, 1]
    Fs = B.F[fsrc]
    suv = (B.g.UV[Fs[:, 0]] * (1 - w1 - w2)[:, None] + B.g.UV[Fs[:, 1]] * w1[:, None] + B.g.UV[Fs[:, 2]] * w2[:, None])
    known = np.zeros((TH, TW), bool)
    known[ys[valid], xs[valid]] = True
    new_imgs, stats = {}, {}
    from PIL import Image
    for k, img in imgs.items():
        C = img.shape[2]
        out = np.zeros((TH, TW, C))
        out[ys[valid], xs[valid]] = _bilinear(img, suv[valid])
        if not known.any():
            # nothing transferable: the kept one-ring's mean colour
            out[covered] = sample_texture(img, B.g.UV[B.F[ring_f]].mean(1)).astype(float).mean(0)
        else:
            out = _inpaint(out, known, covered)
        out = _dilate(out, covered, pad)
        new_imgs[k] = np.clip(np.rint(out), 0, 255).astype(np.uint8)
    stats = {"texels": int(covered.sum()), "transferred": round(float(valid.mean()) if len(valid) else 0.0, 3),
             "size": [TW, TH], "texels_per_mm": round(rho / 1000, 3), "sources": int(len(src))}
    tim["texture"] = round(time.time() - t1, 2)

    # ---- write: drop the patch triangles, append the new primitive
    t1 = time.time()
    g2 = mk.GLB(B.path)
    pr = g2.prims[pi]
    keep_local = (B.F[pr["f0"]:pr["f0"] + pr["nf"]] - pr["v0"])[~mask[pr["f0"]:pr["f0"] + pr["nf"]]]
    if len(keep_local):
        g2.set_indices(pr, keep_local)
    Minv = np.linalg.inv(pr["matrix"])
    # rim rows: the exact float32 local position of a row of the patched primitive,
    # so the new rows weld bit-for-bit to the kept surface
    rows_in_prim = np.arange(pr["v0"], pr["v0"] + pr["nv"])
    first_in_prim = np.full(B.nw, -1, np.int64)
    first_in_prim[B.grp[rows_in_prim][::-1]] = rows_in_prim[::-1]
    rim_rows = first_in_prim[rim_w]
    if (rim_rows < 0).any():
        raise PatchError("some rim vertices have no row in the patched primitive")
    pos_local = np.zeros((nP, 3), np.float32)
    pos_local[:nfix] = g2.view(pr["pos"])[rim_rows - pr["v0"]]
    Xw = B.frame.from_rig(X[nfix:])
    pos_local[nfix:] = (Xw @ Minv[:3, :3].T + Minv[:3, 3]).astype(np.float32)
    Nw = B.frame.vec_from_rig(N)
    Nl = Nw @ pr["matrix"][:3, :3]
    Nl /= np.maximum(np.linalg.norm(Nl, axis=1, keepdims=True), 1e-30)
    if prm["rim_normals"] == "base" and pr["nrm"] is not None:
        Nl[:nfix] = g2.view(pr["nrm"])[rim_rows - pr["v0"]]
    Tn = np.ascontiguousarray(T2.astype(np.uint32 if nP > 65535 else np.uint16))
    # no two consecutive triangles start with the same vertex (FB_ngon_encoding readers
    # would merge them into one polygon)
    for i in range(1, len(Tn)):
        if Tn[i, 0] == Tn[i - 1, 0]:
            Tn[i] = Tn[i, [1, 2, 0]]
    js = g2.js
    attrs = {"POSITION": g2.add_accessor(pos_local, 34962, minmax=True),
             "NORMAL": g2.add_accessor(Nl.astype(np.float32), 34962),
             "TEXCOORD_0": g2.add_accessor(UVn.astype(np.float32), 34962)}
    ind = g2.add_accessor(Tn.reshape(-1), 34963)
    newmat = json.loads(json.dumps(mat))
    newmat["name"] = (mat.get("name") or "material") + "_patch"
    newmat.pop("normalTexture", None)
    for k, arr in new_imgs.items():
        buf = io.BytesIO()
        Image.fromarray(arr).save(buf, format="PNG")
        old = slots[k]
        src_img = js["images"][js["textures"][old["index"]]["source"]]
        im_i = g2.add_image(buf.getvalue(), "image/png", (src_img.get("name") or k) + "_patch.png")
        tex = {"source": im_i}
        if "sampler" in js["textures"][old["index"]]:
            tex["sampler"] = js["textures"][old["index"]]["sampler"]
        js["textures"].append(tex)
        info_ = {kk: vv for kk, vv in old.items() if kk not in ("index", "texCoord")}
        info_["index"] = len(js["textures"]) - 1
        if k in ("baseColorTexture", "metallicRoughnessTexture"):
            newmat["pbrMetallicRoughness"][k] = info_
        else:
            newmat[k] = info_
    js["materials"].append(newmat)
    js["meshes"][pr["mesh"]]["primitives"].append({"attributes": attrs, "indices": ind, "mode": 4,
                                                   "material": len(js["materials"]) - 1})
    if not len(keep_local):
        g2.drop_primitives([pr])            # the patch took the whole primitive
    Path(out_path).parent.mkdir(parents=True, exist_ok=True)
    g2.save(out_path)
    tim["write"] = round(time.time() - t1, 2)

    # ---- verify the contract
    import check as chk
    t1 = time.time()
    v = chk.check(B.path, out_path, front_axis, patch=patch_path) if check else {"verdict": "NOT_RUN",
                                                                                  "checks": {}}
    tim["check"] = round(time.time() - t1, 2)
    tim["total"] = round(time.time() - t0, 2)
    rep = {"out": str(out_path), "patch": str(patch_path), "params": prm, "chart": chart.to_json(), "rim": info,
           "surface": quality, "texture": stats, "check": {"verdict": v["verdict"], **{
               k: {kk: vv for kk, vv in c.items()} for k, c in v["checks"].items()}},
           "timing_s": tim}
    rep["new_rows"] = [len(B.g.P), len(B.g.P) + int(nP)]       # rows of the new primitive
    Path(str(out_path) + ".json").write_text(json.dumps(rep, indent=2))
    return rep


STITCH_DEFAULTS = {"gap_mm": 8.0, "reach_mm": 25.0, "density": 1.0, "improve_rounds": 3,
                   "tex_scale": 1.0, "pad_px": 8, "normal_feather_mm": 3.0, "pair_max_mm": 60.0,
                   "protect": None, "region": "component", "cover_min": 0.5,
                   "color_match": True, "gain_clip": [0.6, 1.6]}


def copy_material(src, mat_idx, dst, image_override=None):
    """Copy a material with its textures, samplers and images from GLB src into
    GLB dst; returns the new material index in dst. image_override maps a source
    image index to replacement (bytes, mime)."""
    js_s, js_d = src.js, dst.js
    image_override = image_override or {}
    mat = json.loads(json.dumps(js_s["materials"][mat_idx]))
    tex_map = {}

    def remap(info):
        ti = info["index"]
        if ti not in tex_map:
            t = js_s["textures"][ti]
            nt = {}
            if "source" in t:
                im = js_s["images"][t["source"]]
                data, mime = image_override.get(t["source"], (src.image_bytes(t["source"]),
                                                              im.get("mimeType", "image/png")))
                nt["source"] = dst.add_image(data, mime, im.get("name"))
            if "sampler" in t:
                js_d.setdefault("samplers", []).append(json.loads(json.dumps(js_s["samplers"][t["sampler"]])))
                nt["sampler"] = len(js_d["samplers"]) - 1
            js_d.setdefault("textures", []).append(nt)
            tex_map[ti] = len(js_d["textures"]) - 1
        info["index"] = tex_map[ti]

    def walk(o):
        if isinstance(o, dict):
            for k, v in o.items():
                if k.endswith("Texture") and isinstance(v, dict) and "index" in v:
                    remap(v)
                else:
                    walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)
    walk(mat)
    for ext in mat.get("extensions", {}):
        used = js_d.setdefault("extensionsUsed", [])
        if ext not in used:
            used.append(ext)
    js_d.setdefault("materials", []).append(mat)
    return len(js_d["materials"]) - 1


def smooth_rim(Fw, mask, max_iter=20):
    """Grow the removed side (mask) over kept faces that stick into the hole: a
    kept face with two or three edges on the rim is a tooth of the staircase the
    face boundary makes, and a band bridged from a toothed rim folds there."""
    nv = int(Fw.max()) + 1
    e = np.concatenate([Fw[:, [0, 1]], Fw[:, [1, 2]], Fw[:, [2, 0]]])
    key = np.minimum(e[:, 0], e[:, 1]) * nv + np.maximum(e[:, 0], e[:, 1])
    f = np.tile(np.arange(len(Fw)), 3)
    order = np.argsort(key, kind="stable")
    ks, fs = key[order], f[order]
    same = np.flatnonzero(ks[1:] == ks[:-1])
    fa, fb = fs[same], fs[same + 1]               # face pairs sharing an edge
    for _ in range(max_iter):
        rim_a = ~mask[fa] & mask[fb]
        rim_b = mask[fa] & ~mask[fb]
        cnt = np.bincount(np.r_[fa[rim_a], fb[rim_b]], minlength=len(Fw))
        teeth = ~mask & (cnt >= 2)
        if not teeth.any():
            break
        mask = mask | teeth
    return mask


def _rim_fix(Fw, mask, max_iter=10):
    """Grow the masked (removed) side over rim pinches until the rim is clean.
    Returns (mask, loops, problems)."""
    for _ in range(max_iter):
        loops, probs = pk.rim_loops(Fw, mask)
        verts = [p["pinch"] for p in probs if "pinch" in p] + [v for p in probs if "edge" in p for v in p["edge"]]
        if not verts:
            return mask, loops, []
        mask = mask | np.isin(Fw, np.asarray(verts, np.int64)).any(1)
    loops, probs = pk.rim_loops(Fw, mask)
    return mask, loops, probs


def run_stitch(B, part_path, seams_path, out_path, params=None, front_axis="-Y", check=True):
    """Replace the scaffold region a registered part covers with the part, joined
    by faired bands across a gap at each seam plane."""
    from scipy.spatial import cKDTree
    t0 = time.time()
    prm = {**STITCH_DEFAULTS, **(params or {})}
    seams = json.loads(Path(seams_path).read_text())
    planes = []
    for p in seams["planes"]:
        nv = np.asarray(p["normal"], float)
        planes.append((np.asarray(p["point"], float), nv / np.linalg.norm(nv)) +
                      ((float(p["radius"]),) if p.get("radius") else ()))

    def side(Xq):
        # signed distance to the part's side of every plane; a plane with a radius
        # only counts within that distance of its axis
        out = np.full(len(Xq), np.inf)
        for pl in planes:
            p, nrm = pl[0], pl[1]
            d = (Xq - p) @ nrm
            if len(pl) > 2:
                rel = Xq - p
                r = np.linalg.norm(rel - np.outer(rel @ nrm, nrm), axis=1)
                d = np.where(r <= pl[2], d, np.inf)
            out = np.minimum(out, d)
        return out
    gap = prm["gap_mm"] / 1000
    # ---- the part: keep its side of every plane, by a half gap
    G = mk.GLB(str(part_path))
    if len(G.prims) != 1:
        raise PatchError(f"the part has {len(G.prims)} primitives: join them first")
    # cut the part exactly at the planes (moved half the gap into the part), so its
    # rim is a clean line; the part is new content, so its faces may be split
    Vp, Fc, (UV_cut,) = pk.cut_by_planes(B.frame.to_rig(G.P), G.F, [G.UV], planes, gap / 2)
    # snapping moved some vertices: world positions come back from the rig frame
    G.P, G.UV, G.F = B.frame.from_rig(Vp), UV_cut, Fc
    grp_p, Fw_p = mk.welded(G.P, G.F)
    keep_p = np.ones(len(G.F), bool)
    if not keep_p.any():
        raise PatchError("no part faces on the kept side of the seam planes")

    class _P:
        pass
    Pb = _P()
    Pb.Fw, Pb.nw = Fw_p, int(grp_p.max()) + 1
    kf = np.flatnonzero(keep_p)
    comp = face_components(Pb, kf)
    keep_p[:] = False
    keep_p[kf[comp == np.argmax(np.bincount(comp))]] = True
    for _ in range(10):
        loops_p, probs_p = pk.boundary_loops(Fw_p[keep_p])
        verts = [p_["pinch"] for p_ in probs_p if "pinch" in p_]
        if not probs_p or not verts:
            break
        keep_p &= ~np.isin(Fw_p, np.asarray(verts, np.int64)).any(1)
    if probs_p:
        raise PatchError(json.dumps({"error": "part rim problems", "problems": probs_p[:10]}))
    # ---- the scaffold: delete what the part replaces, a half gap past the planes
    cen = B.V[B.F].mean(1)
    cand = np.flatnonzero(side(cen) > -gap / 2)
    pv = np.unique(G.F[keep_p])
    d, _ = cKDTree(Vp[pv]).query(cen[cand])
    del_mask = np.zeros(len(B.F), bool)
    near = cand[d <= prm["reach_mm"] / 1000]
    if prm["region"] == "component":
        # the scaffold's pieces on the part's side of the planes that the part mostly
        # covers go whole (fingers posed differently, a cuff the part lacks), pieces it
        # barely touches (hair hanging past) stay
        comp_c = face_components(B, cand)
        is_near = np.isin(cand, near)
        cover = np.bincount(comp_c, weights=is_near) / np.bincount(comp_c)
        whole = cover[comp_c] >= prm["cover_min"]
        del_mask[cand[whole]] = True
        del_mask[near] = True
    else:
        del_mask[near] = True
    pro = prm.get("protect")
    if pro:
        # faces the part must not replace, e.g. hair lying on the body it covers:
        # {"luma_max": L} and/or {"colors": ["#rrggbb"], "tol": 40}
        col = B.face_colors()
        keep_safe = np.zeros(len(B.F), bool)
        if "luma_max" in pro:
            keep_safe |= col.mean(1) <= pro["luma_max"]
        for c_ in pro.get("colors", []):
            keep_safe |= np.linalg.norm(col - _hex(c_), axis=1) <= pro.get("tol", 40)
        if "above_part_mm" in pro:
            # lying well above the part's surface (along its outward normal): hair or
            # cloth over the body the part replaces, not the body itself
            import open3d as o3d
            kp = np.flatnonzero(keep_p)
            scn_k = _make_scene(Vp, G.F[kp])
            ans_k = scn_k.compute_closest_points(o3d.core.Tensor(cen.astype(np.float32)))
            fk = kp[ans_k["primitive_ids"].numpy().astype(np.int64)]
            fnk, _ = mk.face_normals(Vp, G.F[fk])
            sd = ((cen - ans_k["points"].numpy()) * fnk).sum(1)
            keep_safe |= sd * 1000 > pro["above_part_mm"]
        del_mask &= ~keep_safe
        # the protected faces may split the region: keep its largest piece
        fz = np.flatnonzero(del_mask)
        if len(fz):
            comp_d = face_components(B, fz)
            del_mask[:] = False
            del_mask[fz[comp_d == np.argmax(np.bincount(comp_d))]] = True
    del_mask = smooth_rim(B.Fw, del_mask)
    del_mask, loops_s, probs_s = _rim_fix(B.Fw, del_mask)
    if probs_s:
        raise PatchError(json.dumps({"error": "scaffold rim problems", "problems": probs_s[:10]}))
    faces = np.flatnonzero(del_mask)
    prims = [int(k) for k in np.unique(B.face_prim[faces])]
    if len({B.g.prims[k]["mesh"] for k in prims}) != 1:
        raise PatchError(f"the replaced region spans meshes with their own transforms: primitives {prims}")
    # the band's material follows the primitive most of the kept rim faces use
    ring_any = np.flatnonzero(~del_mask & np.isin(B.Fw, np.concatenate([np.asarray(l) for l in loops_s])).any(1))
    pi = int(np.bincount(B.face_prim[ring_any], minlength=len(B.g.prims)).argmax()) if len(ring_any) else prims[0]
    # ---- pair each scaffold rim with the part rim it meets
    VpW = np.zeros((Pb.nw, 3))
    VpW[grp_p] = Vp
    cs = [B.Vw[np.asarray(l)].mean(0) for l in loops_s]
    cp = [VpW[np.asarray(l)].mean(0) for l in loops_p]
    pairs, used, caps = [], set(), []
    for i, c in enumerate(cs):
        dist = [np.linalg.norm(c - q) if j not in used else np.inf for j, q in enumerate(cp)]
        j = int(np.argmin(dist)) if dist else -1
        if j < 0 or dist[j] > prm["pair_max_mm"] / 1000:
            caps.append(("s", i))              # e.g. a hair strand cut at the plane
            continue
        used.add(j)
        pairs.append((i, j))
    caps += [("p", j) for j in range(len(loops_p)) if j not in used]
    if not pairs:
        raise PatchError(json.dumps({"error": "no scaffold rim meets a part rim: check the planes",
                                     "scaffold_rims": [np.round(c, 4).tolist() for c in cs],
                                     "part_rims": [np.round(c, 4).tolist() for c in cp]}))
    t_cut = time.time() - t0
    # ---- bands
    t1 = time.time()
    fn_s, _ = mk.face_normals(B.V, B.F)
    band_X, band_T, band_meta = [], [], []
    for i, j in pairs:
        la, lb = np.asarray(loops_s[i]), np.asarray(loops_p[j])
        Xb, Tb = pk.bridge_loops(B.Vw[la], VpW[lb], sigma_scale=prm["density"])
        n, m = len(la), len(lb)
        # one-rings on both sides for the fairing
        ring_s = np.flatnonzero(~del_mask & np.isin(B.Fw, la).any(1))
        ring_p = np.flatnonzero(keep_p & np.isin(Fw_p, lb).any(1))
        pos = {("s", int(w)): k for k, w in enumerate(la)}
        pos.update({("p", int(w)): n + k for k, w in enumerate(lb)})
        outer, ringT = [], []
        for tag, Fw_x, rf, Vx in (("s", B.Fw, ring_s, B.Vw), ("p", Fw_p, ring_p, VpW)):
            for f in rf:
                tri = []
                for w in Fw_x[f]:
                    key = (tag, int(w))
                    if key not in pos:
                        pos[key] = ("o", len(outer))
                        outer.append(Vx[int(w)])
                    tri.append(pos[key])
                ringT.append(tri)
        nb = len(Xb)
        ringT = np.array([[t if isinstance(t, (int, np.integer)) else nb + t[1] for t in tri] for tri in ringT],
                         np.int64) if ringT else np.zeros((0, 3), np.int64)
        cons = {(min(k, (k + 1) % n), max(k, (k + 1) % n)) for k in range(n)}
        cons |= {(n + min(k, (k + 1) % m), n + max(k, (k + 1) % m)) for k in range(m)}
        Xb, Tb, _ = fair_and_improve(Xb, Tb, n + m, cons, ringT, np.asarray(outer).reshape(-1, 3),
                                     prm["improve_rounds"], rim_id=np.r_[np.zeros(n), np.ones(m)])
        band_X.append(Xb)
        band_T.append(Tb)
        band_meta.append({"scaffold_loop": i, "part_loop": j, "na": n, "nb": m, "la": la, "lb": lb})
    for tag, li in caps:
        lp = np.asarray(loops_s[li] if tag == "s" else loops_p[li])
        Vx, Fw_x = (B.Vw, B.Fw) if tag == "s" else (VpW, Fw_p)
        Xc, Tc = pk.fill_loop(Vx[lp])
        n = len(lp)
        rf = (np.flatnonzero(~del_mask & np.isin(B.Fw, lp).any(1)) if tag == "s"
              else np.flatnonzero(keep_p & np.isin(Fw_p, lp).any(1)))
        pos = {int(w): k for k, w in enumerate(lp)}
        outer = []
        ringT = []
        for f in rf:
            tri = []
            for w in Fw_x[f]:
                if int(w) not in pos:
                    pos[int(w)] = len(Xc) + len(outer)
                    outer.append(Vx[int(w)])
                tri.append(pos[int(w)])
            ringT.append(tri)
        ringT = np.array(ringT, np.int64) if ringT else np.zeros((0, 3), np.int64)
        cons = {(min(k, (k + 1) % n), max(k, (k + 1) % n)) for k in range(n)}
        Xc, Tc, _ = fair_and_improve(Xc, Tc, n, cons, ringT, np.asarray(outer).reshape(-1, 3),
                                     prm["improve_rounds"])
        band_X.append(Xc)
        band_T.append(Tc)
        band_meta.append({"cap": tag, "na": n if tag == "s" else 0, "nb": n if tag == "p" else 0,
                          "la": lp if tag == "s" else np.zeros(0, np.int64),
                          "lb": lp if tag == "p" else np.zeros(0, np.int64)})
    t_band = time.time() - t1
    # ---- write
    t1 = time.time()
    g2 = mk.GLB(B.path)
    emptied = []
    for k in prims:
        prk = g2.prims[k]
        loc = B.F[prk["f0"]:prk["f0"] + prk["nf"]] - prk["v0"]
        left = loc[~del_mask[prk["f0"]:prk["f0"] + prk["nf"]]]
        if len(left):
            g2.set_indices(prk, left)
        else:
            emptied.append(prk)              # wholly replaced: removed below, data untouched
    pr = g2.prims[pi]
    Minv = np.linalg.inv(pr["matrix"])
    to_local = lambda Pw: (Pw @ Minv[:3, :3].T + Minv[:3, 3]).astype(np.float32)  # noqa: E731
    js = g2.js
    # the part, re-indexed to its kept rows, in the scaffold's local frame
    prow = np.unique(G.F[keep_p])
    pmap = -np.ones(len(G.P), np.int64)
    pmap[prow] = np.arange(len(prow))
    part_pos = to_local(G.P[prow])
    Fp = pmap[G.F[keep_p]]
    pn = np.zeros((len(prow), 3))
    cpn = np.cross(part_pos[Fp[:, 1]] - part_pos[Fp[:, 0]], part_pos[Fp[:, 2]] - part_pos[Fp[:, 0]])
    for k in range(3):
        np.add.at(pn, Fp[:, k], cpn)
    pn /= np.maximum(np.linalg.norm(pn, axis=1, keepdims=True), 1e-30)
    pj = G.js["meshes"][G.prims[0]["mesh"]]["primitives"][G.prims[0]["prim"]]
    first_p_pre = np.full(Pb.nw, -1, np.int64)
    first_p_pre[grp_p[prow][::-1]] = prow[::-1]
    # colour match: one linear-light gain per channel makes the part's base colour
    # meet the body's at the seams (mean over the rim vertices on both sides)
    gain = np.ones(3)
    override = {}
    pmat_src = G.js["materials"][pj["material"]] if "material" in pj else {}
    pbc = pmat_src.get("pbrMetallicRoughness", {}).get("baseColorTexture")
    if prm["color_match"] and pbc is not None:
        from PIL import Image as _Im
        p_img_idx = G.js["textures"][pbc["index"]]["source"]
        p_img = np.asarray(_Im.open(io.BytesIO(G.image_bytes(p_img_idx))).convert("RGB"))
        a_cols, b_cols = [], []
        for m_ in band_meta:
            if "cap" in m_:
                continue
            ra = B.rep[m_["la"]]
            for q in np.unique(B.face_prim[np.isin(B.F, ra).any(1)]):
                bci = B.material(int(q)).get("pbrMetallicRoughness", {}).get("baseColorTexture")
                if bci is None:
                    continue
                img_q = B.texture_image(bci)
                pr_q = B.g.prims[int(q)]
                sel = ra[(ra >= pr_q["v0"]) & (ra < pr_q["v0"] + pr_q["nv"])]
                if len(sel):
                    a_cols.append(sample_texture(img_q, B.g.UV[sel])[:, :3])
            rb = np.array([int(r) for r in (first_p_pre[m_["lb"]]) if r >= 0])
            if len(rb):
                b_cols.append(sample_texture(p_img, G.UV[rb])[:, :3])
        if a_cols and b_cols:
            def robust(cols):
                # skin, not hair or shadow: drop texels much darker than the side's median
                c_ = np.concatenate(cols).astype(float)
                lum = c_.mean(1)
                keep = lum >= 0.6 * np.median(lum)
                return np.median(_srgb_to_lin(c_[keep] if keep.any() else c_), 0)
            gain = np.clip(robust(a_cols) / np.maximum(robust(b_cols), 1e-6), *prm["gain_clip"])
            out_img = _lin_to_srgb(_srgb_to_lin(p_img) * gain)
            buf = io.BytesIO()
            _Im.fromarray(np.rint(out_img).astype(np.uint8)).save(buf, format="JPEG", quality=95)
            override[p_img_idx] = (buf.getvalue(), "image/jpeg")
    pmat = copy_material(G, pj["material"], g2, override) if "material" in pj else None
    attrs = {"POSITION": g2.add_accessor(part_pos, 34962, minmax=True),
             "NORMAL": g2.add_accessor(pn.astype(np.float32), 34962),
             "TEXCOORD_0": g2.add_accessor(G.UV[prow].astype(np.float32), 34962)}
    idx_dt = np.uint32 if len(prow) > 65535 else np.uint16
    newp = {"attributes": attrs, "indices": g2.add_accessor(Fp.astype(idx_dt).reshape(-1), 34963), "mode": 4}
    if pmat is not None:
        newp["material"] = pmat
    js["meshes"][pr["mesh"]]["primitives"].append(newp)
    # first row per welded part vertex (for the band's part-side positions and normals)
    first_p = np.full(Pb.nw, -1, np.int64)
    first_p[grp_p[prow][::-1]] = prow[::-1]
    # the bands: rim A rows copy the scaffold's float32 positions (from whichever
    # primitive of this mesh holds them), rim B rows the part's
    same_mesh = [k for k, p_ in enumerate(g2.prims) if p_["mesh"] == pr["mesh"]]
    rows_in_mesh = np.concatenate([np.arange(g2.prims[k]["v0"], g2.prims[k]["v0"] + g2.prims[k]["nv"])
                                   for k in same_mesh])
    first_s = np.full(B.nw, -1, np.int64)
    first_s[B.grp[rows_in_mesh][::-1]] = rows_in_mesh[::-1]
    row_prim = np.zeros(len(B.g.P), np.int64)
    for k, p_ in enumerate(g2.prims):
        row_prim[p_["v0"]:p_["v0"] + p_["nv"]] = k

    def row_attr(rows, attr):
        out = np.zeros((len(rows), 3), np.float32)
        for k in np.unique(row_prim[rows]):
            p_ = g2.prims[int(k)]
            sel = row_prim[rows] == k
            if p_[attr] is None:
                continue
            out[sel] = g2.view(p_[attr])[rows[sel] - p_["v0"]]
        return out
    allX, allT, allN, allUV, off = [], [], [], [], 0
    uv_cols = []
    for Xb, Tb, meta in zip(band_X, band_T, band_meta):
        n, m = meta["na"], meta["nb"]
        posl = np.zeros((len(Xb), 3), np.float32)
        if n:
            posl[:n] = row_attr(first_s[meta["la"]], "pos")
        if m:
            posl[n:n + m] = part_pos[pmap[first_p[meta["lb"]]]]
        posl[n + m:] = to_local(B.frame.from_rig(Xb[n + m:]))
        nr = np.zeros((len(Xb), 3))
        c3 = np.cross(Xb[Tb[:, 1]] - Xb[Tb[:, 0]], Xb[Tb[:, 2]] - Xb[Tb[:, 0]])
        for k in range(3):
            np.add.at(nr, Tb[:, k], c3)
        nr /= np.maximum(np.linalg.norm(nr, axis=1, keepdims=True), 1e-30)
        nlocal = B.frame.vec_from_rig(nr) @ pr["matrix"][:3, :3]
        if n:
            na_ = row_attr(first_s[meta["la"]], "nrm")
            has_n = np.linalg.norm(na_, axis=1) > 0
            nlocal[:n][has_n] = na_[has_n]
        if m:
            nlocal[n:n + m] = pn[pmap[first_p[meta["lb"]]]]
        nlocal /= np.maximum(np.linalg.norm(nlocal, axis=1, keepdims=True), 1e-30)
        if n + m and len(Xb) > n + m:
            # rim normals stay (no shading seam); the band's interior eases into them
            Xl = posl.astype(float)
            nlocal = blend_rim_normals(Xl, Tb, n + m, nlocal[:n + m], prm["normal_feather_mm"] / 1000
                                       / max(B.frame.s, 1e-12) * 1.0)
        # band UV: s along the loop (arc length of the nearest rim-A point), t across
        if "cap" in meta:
            # a cap: one side only, laid out flat by a conformal map
            uvl = pk.lscm(Xb, Tb)
            if (pk.orient_rows(uvl, Tb) <= 0).mean() > 0.5:
                uvl[:, 0] = -uvl[:, 0]
            uvl -= uvl.min(0)
            meta["width_m"] = float(max(np.ptp(uvl[:, 1]), 1e-4))
            ss = uvl[:, 0]
            tt = uvl[:, 1] / meta["width_m"]
            meta["t_side"] = 0.0 if meta["cap"] == "s" else 1.0
            allX.append(Xb)
            allN.append(nlocal)
            allT.append(Tb + off)
            uv_cols.append(np.c_[ss, tt])
            allUV.append(posl)
            off += len(Xb)
            continue
        A_pts = Xb[:n]
        seg = np.linalg.norm(np.roll(A_pts, -1, 0) - A_pts, axis=1)
        sA = np.r_[0, np.cumsum(seg)[:-1]]
        L = float(seg.sum())
        _, ia = cKDTree(A_pts).query(Xb)
        dA, _ = cKDTree(A_pts).query(Xb)
        dB, _ = cKDTree(Xb[n:n + m]).query(Xb)
        tt = dA / np.maximum(dA + dB, 1e-12)
        ss = sA[ia]
        meta["width_m"] = float(np.median(dA + dB))
        # triangles across the s seam get duplicated corners with s + L
        TT = Tb.copy()
        Xd, Nd, Pd, Sd, Td_ = list(Xb), list(nlocal), list(posl), list(ss), list(tt)
        for f in range(len(TT)):
            sv = np.asarray([Sd[v] for v in TT[f]])
            if sv.max() - sv.min() > L / 2:
                for c in range(3):
                    v = TT[f, c]
                    if Sd[v] < L / 2:
                        Xd.append(Xd[v]); Nd.append(Nd[v]); Pd.append(Pd[v])
                        Sd.append(Sd[v] + L); Td_.append(Td_[v])
                        TT[f, c] = len(Xd) - 1
        allX.append(np.asarray(Xd))
        allN.append(np.asarray(Nd))
        allT.append(TT + off)
        uv_cols.append(np.c_[np.asarray(Sd), np.asarray(Td_)])
        allUV.append(np.asarray(Pd, np.float32))
        off += len(Xd)
    Xband = np.concatenate(allX)
    Tband = np.concatenate(allT)
    Nband = np.concatenate(allN).astype(np.float32)
    Pband = np.concatenate(allUV)
    # texture: one island per band, texel density from the scaffold around the rims
    mat = B.material(pi)
    pbr = mat.get("pbrMetallicRoughness", {})
    slots = {k: v for k, v in (("baseColorTexture", pbr.get("baseColorTexture")),
                                ("metallicRoughnessTexture", pbr.get("metallicRoughnessTexture")),
                                ("occlusionTexture", mat.get("occlusionTexture")),
                                ("emissiveTexture", mat.get("emissiveTexture"))) if v is not None}
    imgs = {k: B.texture_image(v) for k, v in slots.items()}
    ref_img = imgs.get("baseColorTexture", next(iter(imgs.values()), None))
    ring_all = np.flatnonzero(~del_mask & np.isin(B.Fw, np.concatenate([m_["la"] for m_ in band_meta] +
                                                                        [np.zeros(0, np.int64)])).any(1))
    ring_pi = ring_all[B.face_prim[ring_all] == pi]
    rho = (_texel_density(B, ring_pi if len(ring_pi) else ring_all, ref_img.shape)
           if ref_img is not None else 1024 / 0.1) * prm["tex_scale"]
    pad = int(prm["pad_px"])
    sizes, widths = [], []
    for uvc, meta in zip(uv_cols, band_meta):
        w_m = max(meta["width_m"], 1e-4)
        widths.append(w_m)
        sizes.append((int(np.ceil(uvc[:, 0].max() * rho)) + 1, int(np.ceil(w_m * rho)) + 2))
    offs, TW, TH = _pack(sizes, pad)
    uvpix = []
    for (ox, oy), uvc, w_m in zip(offs, uv_cols, widths):
        uvpix.append(np.c_[ox + uvc[:, 0] * rho, oy + uvc[:, 1] * w_m * rho])
    uvpix = np.concatenate(uvpix)
    UVn = (uvpix / [TW, TH]).astype(np.float32)
    ys, xs, ts, bs = _rasterize(uvpix, Tband, TW, TH)
    p3 = (Xband[Tband[ts]] * bs[:, :, None]).sum(1)
    tw_v = np.concatenate([u[:, 1] if "cap" not in m_ else np.full(len(u), m_["t_side"])
                           for u, m_ in zip(uv_cols, band_meta)])
    tw = (tw_v[Tband[ts]] * bs).sum(1)
    import open3d as o3d
    src_s = ring_all
    scn_s = _make_scene(B.V, B.F[src_s])
    ans_s = scn_s.compute_closest_points(o3d.core.Tensor(p3.astype(np.float32)))
    fs = src_s[ans_s["primitive_ids"].numpy().astype(np.int64)]
    ws = ans_s["primitive_uvs"].numpy()
    uv_s = (B.g.UV[B.F[fs, 0]] * (1 - ws[:, 0] - ws[:, 1])[:, None] + B.g.UV[B.F[fs, 1]] * ws[:, :1]
            + B.g.UV[B.F[fs, 2]] * ws[:, 1:2])
    ring_pf = np.flatnonzero(keep_p & np.isin(Fw_p, np.concatenate([m_["lb"] for m_ in band_meta] +
                                                                     [np.zeros(0, np.int64)])).any(1))
    scn_p = _make_scene(Vp, G.F[ring_pf])
    ans_p = scn_p.compute_closest_points(o3d.core.Tensor(p3.astype(np.float32)))
    fpp = ring_pf[ans_p["primitive_ids"].numpy().astype(np.int64)]
    wp = ans_p["primitive_uvs"].numpy()
    uv_p = (G.UV[G.F[fpp, 0]] * (1 - wp[:, 0] - wp[:, 1])[:, None] + G.UV[G.F[fpp, 1]] * wp[:, :1]
            + G.UV[G.F[fpp, 2]] * wp[:, 1:2])
    pmat_js = G.js["materials"][pj["material"]] if "material" in pj else {}
    ppbr = pmat_js.get("pbrMetallicRoughness", {})
    pslots = {"baseColorTexture": ppbr.get("baseColorTexture"),
              "metallicRoughnessTexture": ppbr.get("metallicRoughnessTexture"),
              "occlusionTexture": pmat_js.get("occlusionTexture"), "emissiveTexture": pmat_js.get("emissiveTexture")}
    w = np.clip(tw, 0, 1)
    w = w * w * (3 - 2 * w)
    covered = np.zeros((TH, TW), bool)
    covered[ys, xs] = True
    from PIL import Image
    newmat = json.loads(json.dumps(mat))
    newmat["name"] = (mat.get("name") or "material") + "_seam"
    newmat.pop("normalTexture", None)
    # each kept-side texel samples the material of the primitive its closest face is in
    face_prim_hit = B.face_prim[fs]
    slot_cache = {}

    def side_a(k, C):
        out = np.zeros((len(fs), C))
        for q in np.unique(face_prim_hit):
            sel = face_prim_hit == q
            m_ = B.material(int(q))
            info = (m_.get("pbrMetallicRoughness", {}).get(k) if k in ("baseColorTexture", "metallicRoughnessTexture")
                    else m_.get(k))
            if info is None:
                img_q = imgs[k]                      # the template's own map: its mean colour
                out[sel] = img_q.reshape(-1, img_q.shape[2])[:, :C].astype(float).mean(0)
                continue
            key = (int(q), k)
            if key not in slot_cache:
                slot_cache[key] = B.texture_image(info)
            im_q = slot_cache[key]
            if im_q.shape[2] < C:
                im_q = np.concatenate([im_q, np.full(im_q.shape[:2] + (C - im_q.shape[2],), 255, im_q.dtype)], 2)
            out[sel] = _bilinear(im_q, uv_s[sel])[:, :C]
        return out
    for k, img in imgs.items():
        C = img.shape[2]
        a_col = side_a(k, C)
        if pslots.get(k) is not None:
            pim = Image.open(io.BytesIO(G.image_bytes(G.js["textures"][pslots[k]["index"]]["source"])))
            pim = np.asarray(pim.convert("RGBA" if C == 4 else "RGB"))
            b_col = _bilinear(pim, uv_p)[:, :C]
            if k == "baseColorTexture" and prm["color_match"]:
                b_col[:, :3] = _lin_to_srgb(_srgb_to_lin(b_col[:, :3]) * gain)
        else:
            b_col = a_col
        out = np.zeros((TH, TW, C))
        out[ys, xs] = (1 - w)[:, None] * a_col + w[:, None] * b_col
        out = _dilate(out, covered, pad)
        buf = io.BytesIO()
        Image.fromarray(np.clip(np.rint(out), 0, 255).astype(np.uint8)).save(buf, format="PNG")
        old = slots[k]
        im_i = g2.add_image(buf.getvalue(), "image/png", k + "_seam.png")
        tex = {"source": im_i}
        if "sampler" in js["textures"][old["index"]]:
            tex["sampler"] = js["textures"][old["index"]]["sampler"]
        js["textures"].append(tex)
        info_ = {kk: vv for kk, vv in old.items() if kk not in ("index", "texCoord")}
        info_["index"] = len(js["textures"]) - 1
        if k in ("baseColorTexture", "metallicRoughnessTexture"):
            newmat["pbrMetallicRoughness"][k] = info_
        else:
            newmat[k] = info_
    js["materials"].append(newmat)
    battrs = {"POSITION": g2.add_accessor(Pband, 34962, minmax=True),
              "NORMAL": g2.add_accessor(Nband, 34962),
              "TEXCOORD_0": g2.add_accessor(UVn, 34962)}
    bidx = Tband.astype(np.uint32 if len(Pband) > 65535 else np.uint16).reshape(-1)
    js["meshes"][pr["mesh"]]["primitives"].append({"attributes": battrs, "indices": g2.add_accessor(bidx, 34963),
                                                   "mode": 4, "material": len(js["materials"]) - 1})
    g2.drop_primitives(emptied)
    Path(out_path).parent.mkdir(parents=True, exist_ok=True)
    g2.save(str(out_path))
    t_write = time.time() - t1
    patch_json = Path(str(out_path) + ".patch.json")
    # judge the stitch by its seam: the band primitive (the last one), not the part's own detail
    patch_json.write_text(json.dumps({"faces": faces.tolist(), "judge_last_prims": 1}))
    rep = {"out": str(out_path), "part": str(part_path), "seams": str(seams_path), "params": prm,
           "replaced_faces": int(len(faces)), "part_faces": int(keep_p.sum()),
           "bands": [{"scaffold_rim": len(m_["la"]), "part_rim": len(m_["lb"])} for m_ in band_meta
                     if "cap" not in m_],
           "caps": [{"side": "scaffold" if m_["cap"] == "s" else "part", "rim": int(m_["na"] or m_["nb"])}
                    for m_ in band_meta if "cap" in m_],
           "band_triangles": int(len(Tband)), "color_gain": [round(float(x), 3) for x in gain], "texture": {"size": [TW, TH], "texels_per_mm": round(rho / 1000, 3)},
           "patch": str(patch_json)}
    ang = mk.min_angles_deg(Xband, Tband)
    rep["band_min_angle_deg_p0_p1_p5"] = [round(float(x), 2) for x in np.percentile(ang, [0, 1, 5])]
    if check:
        import check as chk
        v = chk.check(B.path, str(out_path), front_axis, patch=str(patch_json))
        rep["check"] = {"verdict": v["verdict"], **v["checks"]}
    rep["timing_s"] = {"cut": round(t_cut, 2), "bands": round(t_band, 2), "write": round(t_write, 2),
                       "total": round(time.time() - t0, 2)}
    Path(str(out_path) + ".json").write_text(json.dumps(rep, indent=2, default=str))
    return rep


def cmd_stitch(a):
    prm = json.loads(Path(a.params).read_text()) if a.params else {}
    rep = run_stitch(Base(a.base, a.front_axis), a.part, a.seams, a.out, prm, a.front_axis)
    print(json.dumps(rep, indent=2, default=str))


def cmd_sweep(a):
    """Fill every parameter variant, render each through the gate's head cameras
    (clay, back-face and studio crops around the patch), screen the face, rank."""
    from contextlib import redirect_stdout
    import shutil
    import bclient
    import sweep as sw
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    vs = sw.variants(a.params) if a.params else [{}]
    B = Base(a.base, a.front_axis)
    faces = np.asarray(json.loads(Path(a.patch).read_text())["faces"], np.int64)
    crop_rows = np.unique(B.F[faces])
    report = {"base": a.base, "patch": a.patch, "target": a.target, "variants": [], "timing_s": {}}
    t0 = time.time()
    with redirect_stdout(sys.stderr):
        srv = bclient.Server(a.blender, log=str(out / "server.log"))
    ranked = []
    try:
        ms = bclient.MeshSession(srv, a.base, a.front_axis, workdir=out / "session")
        cams = sw.head_cams(a.evidence, a.views.split(","))
        looks = [("clay", "workbench"), ("backface", "cycles"), ("studio", "cycles")]
        cols = [f"{v} {lk}" for v in cams for lk, _ in looks]
        borders = {}
        for v, cam in cams.items():
            res = cam.get("res") or [1024, 1024]
            b = ms.project(crop_rows, cam)
            if b and not a.full_frame:
                cx, cy = (b[0] + b[2]) / 2, (b[1] + b[3]) / 2
                half = max(64.0, 0.75 * max(b[2] - b[0], b[3] - b[1]))
                borders[v] = [max(0, int(cx - half)), max(0, int(cy - half)),
                              min(res[0], int(cx + half)), min(res[1], int(cy + half))]
        report["crops"] = borders

        def shots_for(tag):
            sh = []
            for v, cam in cams.items():
                for lk, eng in looks:
                    s_ = dict(camera=cam, look=lk, engine=eng, samples=16, res=cam.get("res") or [1024, 1024],
                              out=str(out / tag / f"{v}_{lk}.png"))
                    if v in borders:
                        s_["border"] = borders[v]
                    sh.append(s_)
            return sh
        base_shots = shots_for("base")
        ms.render(base_shots)
        base_red = {v: sw.red_px(str(out / "base" / f"{v}_backface.png")) for v in cams}
        fs = None
        if a.config:
            with redirect_stdout(sys.stderr):
                import face_screen
                fs = face_screen.FaceScreen(ms, a.config, a.evidence, out / "face", a.face_threshold)
        report["timing_s"]["setup"] = round(time.time() - t0, 1)
        sheet_rows = [(["BASE", *(f"backface {v}: {n}px" for v, n in base_red.items())],
                       [s["out"] for s in base_shots])]
        for i, prm in enumerate(vs):
            t = time.time()
            tag = f"v{i:03d}"
            entry = {"id": tag, "params": prm}
            glb = out / f"{tag}.glb"
            try:
                with redirect_stdout(sys.stderr):
                    rep = run_fill(B, a.patch, glb, prm, a.target, a.evidence, a.front_axis)
            except PatchError as e:
                entry.update(fast_verdict="FAIL", error=str(e)[:2000])
                report["variants"].append(entry)
                sheet_rows.append(([tag, *(f"{k}={v}" for k, v in prm.items()), "fill error"], [None] * len(cols)))
                continue
            entry.update(glb=str(glb), fast_verdict=rep["check"]["verdict"], surface=rep["surface"],
                         texture=rep["texture"], checks={k: v for k, v in rep["check"].items() if k != "verdict"})
            pngs = [None] * len(cols)
            if entry["fast_verdict"] == "PASS" or a.render_failed:
                msv = bclient.MeshSession(srv, glb, a.front_axis, workdir=out / tag / "session")
                sh = shots_for(tag)
                msv.render(sh)
                pngs = [s_["out"] for s_ in sh]
                entry["visible_backface_px"] = {v: sw.red_px(str(out / tag / f"{v}_backface.png")) for v in cams}
                entry["backface_delta_px"] = sum(entry["visible_backface_px"][v] - base_red[v] for v in cams)
                if fs is not None:
                    entry["face"] = fs.screen_loaded(msv, np.arange(*rep["new_rows"]))
            entry["s"] = round(time.time() - t, 2)
            report["variants"].append(entry)
            sf = rep["surface"]
            label = [tag, *(f"{k}={v}" for k, v in prm.items()),
                     f"check {entry['fast_verdict']} ({sf['mode']})",
                     f"min angle {sf['min_angle_deg_p0_p1_p5'][0]} deg",
                     f"new creases {entry['checks'].get('new_creases', {}).get('value')}"]
            if "height_minus_target_mm" in sf:
                label.append(f"vs target {sf['height_minus_target_mm']['median']} mm")
            if "backface_delta_px" in entry:
                label.append(f"backface d {entry['backface_delta_px']:+d}px")
            if "face" in entry:
                label.append(f"face {entry['face']['verdict']} {entry['face'].get('mean_delta', '')}")
            sheet_rows.append((label, pngs))
            print(f"[patch sweep] {tag} {entry['fast_verdict']} {entry['s']}s", file=sys.stderr)
        ranked = sorted(report["variants"], key=sw.rank_key)
        report["ranking"] = [v["id"] for v in ranked]
        top = {v["id"] for v in ranked[: a.top]}
        report["sheet"] = sw.contact_sheet([sheet_rows[0]] + [r for r in sheet_rows[1:] if r[0][0] in top],
                                           cols, out / "sheet.png")
        if ranked and ranked[0]["fast_verdict"] == "PASS" and "glb" in ranked[0]:
            best = out / f"best_{ranked[0]['id']}.glb"
            shutil.copyfile(ranked[0]["glb"], best)
            report["best_glb"] = str(best)
        report["timing_s"]["total"] = round(time.time() - t0, 1)
    finally:
        srv.close()
    (out / "report.json").write_text(json.dumps(report, indent=2, default=str))
    summary = {k: report[k] for k in ("sheet", "ranking", "timing_s", "best_glb") if k in report}
    summary["top"] = [{k: v for k, v in x.items() if k in ("id", "params", "fast_verdict", "backface_delta_px",
                                                            "face", "s", "error")}
                      for x in ranked[: a.top]]
    summary["report"] = str(out / "report.json")
    print(json.dumps(summary, indent=2, default=str))


def cmd_masks(a):
    """Target masks for the gate's regression check: where a patch may change pixels."""
    from contextlib import redirect_stdout
    from PIL import Image, ImageDraw
    from scipy.ndimage import binary_dilation
    import bclient
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    B = Base(a.base, a.front_axis)
    gc = mk.GLB(a.candidate)
    import check as chk
    kb = chk.face_keys(B.g, B.V, B.F)
    kc = chk.face_keys(gc, B.frame.to_rig(gc.P), gc.F)
    if a.patch:
        faces = np.asarray(json.loads(Path(a.patch).read_text())["faces"], np.int64)
    else:
        # no patch file (e.g. several stitches in a row): the base faces that did not survive
        faces = np.flatnonzero(~np.isin(kb, kc))
    new_faces = np.flatnonzero(~np.isin(kc, kb))
    cams = {}
    ev = Path(a.evidence) / "renders"
    for side_name, prefix in (("r_head.json", "head_"), ("r_fullbody.json", "fullbody_")):
        if not (ev / side_name).exists():
            continue
        side = json.loads((ev / side_name).read_text())
        for v, cam in side["views"].items():
            if "@" not in v:
                cams[prefix + v] = dict(cam, view=v, res=cam.get("res", side.get("res")))
    masks = {k: np.zeros((c["res"][1], c["res"][0]), bool) for k, c in cams.items()}

    def paint(ms, F):
        for k, cam in cams.items():
            if not len(F):
                continue
            rows = np.unique(F)
            pts = ms.project_points(rows, cam)
            lut = dict(zip(rows.tolist(), range(len(rows))))
            img = Image.new("L", (cam["res"][0], cam["res"][1]), 0)
            d = ImageDraw.Draw(img)
            for t in F:
                p = pts[[lut[int(v)] for v in t]]
                if np.isfinite(p).all():
                    d.polygon([tuple(q) for q in p], fill=255)
            masks[k] |= np.asarray(img) > 0
    with redirect_stdout(sys.stderr):
        srv = bclient.Server(a.blender, log=str(out / "server.log"))
    try:
        paint(bclient.MeshSession(srv, a.base, a.front_axis, workdir=out / "s_base"), B.F[faces])
        paint(bclient.MeshSession(srv, a.candidate, a.front_axis, workdir=out / "s_cand"), gc.F[new_faces])
    finally:
        srv.close()
    r = int(a.dilate_px)
    yy, xx = np.mgrid[-r:r + 1, -r:r + 1]
    args, rep = [], {}
    for k, m in masks.items():
        m = binary_dilation(m, structure=(xx * xx + yy * yy) <= r * r) if r > 0 else m
        p = out / f"mask_{k}.png"
        Image.fromarray((m * 255).astype(np.uint8)).save(p)
        rep[k] = {"mask": str(p), "pixels": int(m.sum())}
        args += ["--target-mask", f"{k}={p}"]
    print(json.dumps({"masks": rep, "gate_args": args}, indent=2))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("select")
    s.add_argument("--base", required=True)
    s.add_argument("--recipe", required=True)
    s.add_argument("--out", required=True)
    s.add_argument("--front-axis", default="-Y", choices=tuple(mk.FRONT_ROT))
    s.add_argument("--evidence")
    s.add_argument("--target")
    s.add_argument("--preview")
    f = sub.add_parser("fill")
    f.add_argument("--base", required=True)
    f.add_argument("--patch", required=True)
    f.add_argument("--out", required=True)
    f.add_argument("--front-axis", default="-Y", choices=tuple(mk.FRONT_ROT))
    f.add_argument("--target")
    f.add_argument("--params")
    f.add_argument("--evidence")
    w = sub.add_parser("sweep")
    w.add_argument("--base", required=True)
    w.add_argument("--patch", required=True)
    w.add_argument("--out", required=True)
    w.add_argument("--evidence", required=True, help="gate evidence folder: its head cameras")
    w.add_argument("--params", help="list of fill-param dicts, or {\"grid\": {...}}")
    w.add_argument("--target")
    w.add_argument("--config", help="character config: adds the paired face screen")
    w.add_argument("--front-axis", default="-Y", choices=tuple(mk.FRONT_ROT))
    w.add_argument("--views", default="front,q_left,q_right")
    w.add_argument("--top", type=int, default=8)
    w.add_argument("--render-failed", action="store_true")
    w.add_argument("--full-frame", action="store_true")
    w.add_argument("--face-threshold", type=float, default=0.0015)
    w.add_argument("--blender")
    k = sub.add_parser("masks")
    k.add_argument("--base", required=True)
    k.add_argument("--candidate", required=True)
    k.add_argument("--patch", help="PATCH.json; without it, the base faces missing from the candidate")
    k.add_argument("--evidence", required=True, help="the gate evidence the candidate is compared with")
    k.add_argument("--out", required=True)
    k.add_argument("--dilate-px", type=int, default=8)
    k.add_argument("--front-axis", default="-Y", choices=tuple(mk.FRONT_ROT))
    k.add_argument("--blender")
    t = sub.add_parser("stitch")
    t.add_argument("--base", required=True, help="the scaffold: the whole character")
    t.add_argument("--part", required=True, help="a part registered into the scaffold's glTF space")
    t.add_argument("--seams", required=True, help='{"planes": [{"point": [..], "normal": [..]}]}, rig frame')
    t.add_argument("--out", required=True)
    t.add_argument("--params")
    t.add_argument("--front-axis", default="-Y", choices=tuple(mk.FRONT_ROT))
    a = ap.parse_args()
    {"select": cmd_select, "fill": cmd_fill, "sweep": cmd_sweep, "masks": cmd_masks,
     "stitch": cmd_stitch}[a.cmd](a)


if __name__ == "__main__":
    main()
