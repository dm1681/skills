"""GLB, image, colour, raster and ray helpers shared by the steps."""
import io
import json

import numpy as np
from PIL import Image

from . import use_cm

use_cm()
import meshkit as mk  # noqa: E402,F401  (re-exported: `from .glb import mk`)


# ------------------------------------------------------------------------- GLB

def prim_json(g, k):
    pr = g.prims[k]
    return g.js["meshes"][pr["mesh"]]["primitives"][pr["prim"]]


def prim_names(g):
    """(mesh names, material names) per primitive."""
    meshes, mats = [], []
    for k, pr in enumerate(g.prims):
        meshes.append(g.js["meshes"][pr["mesh"]].get("name", ""))
        pj = prim_json(g, k)
        mats.append(g.js["materials"][pj["material"]].get("name", "") if "material" in pj else "")
    return meshes, mats


def rows_of(g, k):
    pr = g.prims[k]
    return np.arange(pr["v0"], pr["v0"] + pr["nv"])


def faces_of(g, k):
    pr = g.prims[k]
    return np.arange(pr["f0"], pr["f0"] + pr["nf"])


def face_prim(g):
    fp = np.zeros(len(g.F), np.int64)
    for k, pr in enumerate(g.prims):
        fp[pr["f0"]:pr["f0"] + pr["nf"]] = k
    return fp


def base_color_info(g, k):
    pj = prim_json(g, k)
    if "material" not in pj:
        return None, None
    mat = g.js["materials"][pj["material"]]
    return mat, mat.get("pbrMetallicRoughness", {}).get("baseColorTexture")


def decode_image(g, img_idx, mode="RGB"):
    im = Image.open(io.BytesIO(g.image_bytes(img_idx)))
    return np.asarray(im.convert(mode))


def base_color_image(g, k):
    """(H, W, 3) uint8 base colour of primitive k, or None."""
    _, bct = base_color_info(g, k)
    if bct is None:
        return None
    src = g.js["textures"][bct["index"]]["source"]
    return decode_image(g, src)


def face_colors(g):
    """Base-colour texel (sRGB 0..255) at every face's UV centroid."""
    col = np.zeros((len(g.F), 3))
    for k, pr in enumerate(g.prims):
        img = base_color_image(g, k)
        if img is None:
            continue
        H, W = img.shape[:2]
        f = faces_of(g, k)
        uv = g.UV[g.F[f]].mean(1)
        x = np.clip((np.mod(uv[:, 0], 1.0) * W).astype(int), 0, W - 1)
        y = np.clip((np.mod(uv[:, 1], 1.0) * H).astype(int), 0, H - 1)
        col[f] = img[y, x, :3]
    return col


def copy_material(src, mat_idx, dst):
    """Copy a material with its textures, samplers and images from src into dst."""
    js_s, js_d = src.js, dst.js
    mat = json.loads(json.dumps(js_s["materials"][mat_idx]))
    tex_map = {}

    def remap(info):
        ti = info["index"]
        if ti not in tex_map:
            t = js_s["textures"][ti]
            nt = {}
            if "source" in t:
                im = js_s["images"][t["source"]]
                nt["source"] = dst.add_image(src.image_bytes(t["source"]), im.get("mimeType", "image/png"), im.get("name"))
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


def drop_primitives(g, prim_indices):
    """Remove primitives (indices into g.prims). A mesh left without primitives is
    invalid glTF (importers then drop textures), so nodes stop referencing it."""
    by_mesh = {}
    for k in prim_indices:
        pr = g.prims[k]
        by_mesh.setdefault(pr["mesh"], []).append(pr["prim"])
    emptied = set()
    for m, idx in by_mesh.items():
        prims = g.js["meshes"][m]["primitives"]
        for i in sorted(idx, reverse=True):
            prims.pop(i)
        if not prims:
            emptied.add(m)
    if emptied:
        # nodes stop referencing the emptied meshes, which are then removed (a mesh
        # must have at least one primitive) and the other mesh indices remapped
        for n in g.js.get("nodes", []):
            if n.get("mesh") in emptied:
                del n["mesh"]
        keep = [i for i in range(len(g.js["meshes"])) if i not in emptied]
        remap = {old: new for new, old in enumerate(keep)}
        g.js["meshes"] = [g.js["meshes"][i] for i in keep]
        for n in g.js.get("nodes", []):
            if "mesh" in n:
                n["mesh"] = remap[n["mesh"]]
    return sorted(emptied)


def set_base_color(g, mat, data, mime, name):
    """Point a material's base colour at new image bytes (sampler kept)."""
    bct = mat["pbrMetallicRoughness"]["baseColorTexture"]
    old = g.js["textures"][bct["index"]]
    src = g.add_image(data, mime, name)
    nt = {"source": src}
    if "sampler" in old:
        nt["sampler"] = old["sampler"]
    g.js["textures"].append(nt)
    bct["index"] = len(g.js["textures"]) - 1


def encode(img_u8, fmt="PNG", quality=95):
    buf = io.BytesIO()
    im = Image.fromarray(img_u8)
    if fmt == "JPEG":
        im.save(buf, format="JPEG", quality=quality, subsampling=0)
    else:
        im.save(buf, format="PNG", optimize=False, compress_level=4)
    return buf.getvalue()


# ----------------------------------------------------------------------- colour

def lin(c):
    """sRGB (0..255 or 0..1 floats with scale) to linear 0..1."""
    c = np.asarray(c, np.float64) / 255.0
    return np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)


def srgb(v):
    """linear 0..1 to sRGB 0..255 floats."""
    v = np.clip(v, 0, 1)
    return 255.0 * np.where(v <= 0.0031308, v * 12.92, 1.055 * np.power(v, 1 / 2.4) - 0.055)


def luminance(lin_rgb):
    return lin_rgb @ np.array([0.2126, 0.7152, 0.0722])


def hsv(c255):
    col = np.asarray(c255, np.float64) / 255.0
    mx, mn = col.max(-1), col.min(-1)
    val, sat = mx, (mx - mn) / np.maximum(mx, 1e-6)
    r, g, b = np.moveaxis(col, -1, 0)
    hue = np.degrees(np.arctan2(np.sqrt(3) * (g - b), 2 * r - g - b)) % 360
    return hue, sat, val


def chroma(lin_rgb):
    s = np.maximum(lin_rgb.sum(-1, keepdims=True), 1e-6)
    return lin_rgb / s


def bilinear(img, uv):
    """Sample an (H, W, C) image at glTF UVs (v down), wrapping into [0, 1)."""
    H, W = img.shape[:2]
    u = np.mod(uv[:, 0], 1.0)
    v = np.mod(uv[:, 1], 1.0)
    x = np.clip(u * W - 0.5, 0, W - 1.001)
    y = np.clip(v * H - 0.5, 0, H - 1.001)
    x0, y0 = np.floor(x).astype(int), np.floor(y).astype(int)
    fx, fy = (x - x0)[:, None], (y - y0)[:, None]
    I = img
    return (I[y0, x0] * (1 - fx) * (1 - fy) + I[y0, x0 + 1] * fx * (1 - fy) +
            I[y0 + 1, x0] * (1 - fx) * fy + I[y0 + 1, x0 + 1] * fx * fy)


# ----------------------------------------------------------------------- raster

def rasterize(UV, F, S):
    """Texel centres covered by each triangle of a UV layout in [0, 1]^2.

    Returns (pix, face, bary): flat texel index y * S + x, the triangle (index into
    F) and barycentric weights; a texel covered twice keeps the first triangle."""
    U = UV * S
    pix, fid, bar = [], [], []
    for i, f in enumerate(F):
        a, b, c = U[f]
        x0, x1 = int(np.floor(min(a[0], b[0], c[0]))), int(np.ceil(max(a[0], b[0], c[0])))
        y0, y1 = int(np.floor(min(a[1], b[1], c[1]))), int(np.ceil(max(a[1], b[1], c[1])))
        x0, y0, x1, y1 = max(x0, 0), max(y0, 0), min(x1, S), min(y1, S)
        if x1 <= x0 or y1 <= y0:
            continue
        den = (b[1] - c[1]) * (a[0] - c[0]) + (c[0] - b[0]) * (a[1] - c[1])
        if abs(den) < 1e-12:
            continue
        xs, ys = np.meshgrid(np.arange(x0, x1) + 0.5, np.arange(y0, y1) + 0.5)
        qx, qy = xs.ravel(), ys.ravel()
        w0 = ((b[1] - c[1]) * (qx - c[0]) + (c[0] - b[0]) * (qy - c[1])) / den
        w1 = ((c[1] - a[1]) * (qx - c[0]) + (a[0] - c[0]) * (qy - c[1])) / den
        w2 = 1 - w0 - w1
        ins = (w0 >= -1e-6) & (w1 >= -1e-6) & (w2 >= -1e-6)
        if not ins.any():
            continue
        pix.append(qy[ins].astype(np.int64) * S + qx[ins].astype(np.int64))
        fid.append(np.full(int(ins.sum()), i, np.int64))
        bar.append(np.c_[w0[ins], w1[ins], w2[ins]])
    pix = np.concatenate(pix)
    fid = np.concatenate(fid)
    bar = np.clip(np.concatenate(bar), 0, 1)
    bar /= bar.sum(1, keepdims=True)
    pix, ui = np.unique(pix, return_index=True)
    return pix, fid[ui], bar[ui]


# ------------------------------------------------------------------------- rays

class Caster:
    """open3d ray casting / closest points on one triangle set."""

    def __init__(self, V, F):
        import open3d as o3d
        self.o3d = o3d
        self.scene = o3d.t.geometry.RaycastingScene()
        self.scene.add_triangles(o3d.core.Tensor(np.ascontiguousarray(V, np.float32)),
                                 o3d.core.Tensor(np.ascontiguousarray(F, np.uint32)))

    def cast(self, O, D):
        r = self.scene.cast_rays(self.o3d.core.Tensor(np.c_[O, D].astype(np.float32)))
        uv = r["primitive_uvs"].numpy().astype(np.float64)
        return (r["t_hit"].numpy().astype(np.float64), r["primitive_ids"].numpy().astype(np.int64),
                np.c_[1 - uv.sum(1), uv])

    def closest(self, X):
        a = self.scene.compute_closest_points(self.o3d.core.Tensor(np.ascontiguousarray(X, np.float32)))
        uv = a["primitive_uvs"].numpy().astype(np.float64)
        return (a["points"].numpy().astype(np.float64), a["primitive_ids"].numpy().astype(np.int64),
                np.c_[1 - uv.sum(1), uv])

    def count(self, O, D):
        r = np.c_[O, D].astype(np.float32)
        return self.scene.count_intersections(self.o3d.core.Tensor(r)).numpy()


def camera_rays(cam, pts, lens=85.0, sensor=24.0):
    """Rays through pixel coordinates of a render_character head/full camera
    (level camera at pivot + (sin a, -cos a) * distance, height camera_z_m)."""
    W, H = cam["res"]
    a = np.radians(cam["azimuth_deg"])
    dist, zc = cam["distance_m"], cam["camera_z_m"]
    px, py = cam.get("pivot_xy", [0.0, 0.0])
    Cp = np.array([px + np.sin(a) * dist, py - np.cos(a) * dist, zc])
    fwd = np.array([-np.sin(a), np.cos(a), 0.0])
    right = np.array([np.cos(a), np.sin(a), 0.0])
    up = np.array([0, 0, 1.0])
    f = lens / sensor * H
    u, v = pts[:, 0], pts[:, 1]
    D = fwd[None] + ((u - W / 2) / f)[:, None] * right[None] + ((H / 2 - v) / f)[:, None] * up[None]
    D /= np.linalg.norm(D, axis=1, keepdims=True)
    return np.repeat(Cp[None], len(pts), 0), D, -fwd


def project_points(cam, X, lens=85.0, sensor=24.0):
    """Pixel coordinates (u, v) and depth of rig-frame points in that camera."""
    W, H = cam["res"]
    a = np.radians(cam["azimuth_deg"])
    dist, zc = cam["distance_m"], cam["camera_z_m"]
    px, py = cam.get("pivot_xy", [0.0, 0.0])
    Cp = np.array([px + np.sin(a) * dist, py - np.cos(a) * dist, zc])
    fwd = np.array([-np.sin(a), np.cos(a), 0.0])
    right = np.array([np.cos(a), np.sin(a), 0.0])
    f = lens / sensor * H
    R = X - Cp
    depth = R @ fwd
    u = W / 2 + f * (R @ right) / depth
    v = H / 2 - f * R[:, 2] / depth
    return u, v, depth


def frame_map(fa, fb):
    """Similarity taking rig-frame coordinates of frame fa to those of frame fb
    (both meshkit Frames of the same glTF world and front axis): x_b = s x_a + t."""
    s = fb.s / fa.s
    t = fb.t - s * fa.t
    return s, t


def map_camera(cam, s, t):
    """A camera dict moved by the similarity x' = s x + t (same rotation)."""
    c = dict(cam)
    c["distance_m"] = cam["distance_m"] * s
    c["camera_z_m"] = cam["camera_z_m"] * s + t[2]
    px, py = cam.get("pivot_xy", [0.0, 0.0])
    c["pivot_xy"] = [px * s + t[0], py * s + t[1]]
    return c
