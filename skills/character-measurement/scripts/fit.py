# /// script
# requires-python = ">=3.12"
# dependencies = [
#   "torch==2.11.0", "numpy>=2", "scipy>=1.13", "opencv-python>=4.10", "pillow>=10",
#   "rtmlib>=0.0.16", "onnxruntime>=1.20", "rembg>=2.0.60", "cholespy>=2.1",
#   "setuptools<81", "wheel", "ninja",
# ]
# [tool.uv.sources]
# torch = { index = "pytorch-cu128" }
# [[tool.uv.index]]
# name = "pytorch-cu128"
# url = "https://download.pytorch.org/whl/cu128"
# explicit = true
# ///
"""Deform a region of a textured character mesh so its renders match the reference
art, by differentiable rendering. Topology, UVs, indices and textures stay
byte-identical: only positions change, plus the normals and tangents of the
vertices that moved. Every command prints one JSON object to stdout.

  fit.py run CONFIG --gate STAGE_DIR --mesh M.glb --region R --out DIR [options]
      STAGE_DIR is the gate's evidence folder for this same mesh (gate.py run).
      Its renders and JSON sidecars are the locked cameras, so the fit sees what
      the gate sees. Trains on the reference views but one, holds that one out
      (--holdout), and writes DIR/<stem>_fit.glb, DIR/fit.json and overlays.

  fit.py region CONFIG --gate STAGE_DIR --mesh M.glb --region R --out DIR
      Resolve a region to vertices and draw it over the gate's renders, without
      fitting. Look at it before a run.

  fit.py selftest --mesh M.glb --out DIR [--front-axis=-Y]
      Synthetic check: deform the head by a known amount, render that as the
      target, fit the original back, and report recovery on a held-out view.

  fit.py setup [--renderer nvdiffrast]
      Build the DRTK rasterizer (MIT) into this script's environment: once,
      about 5 minutes. `run` does it on first use. Needs the CUDA toolkit that
      matches torch (12.8) and, on Windows, Visual Studio with C++.

  fit.py convert MODEL OUT.glb [--blender PATH]
      FBX / OBJ / .blend to GLB through Blender. World positions are kept, so a
      gate run on MODEL still frames OUT.glb.

Regions (--region): `face` (the face from the head-front render's keypoints),
SHOT=mask.png (a mask over a gate render: fullbody_front, head_front, ...), or a
vertex list (.json, .txt, .npy) indexing the GLB's POSITION accessors, joined in
the order primitives first use them. --grow N adds rings of vertices; --falloff F
ramps the motion in over the outer F of the region.

Renderer (--renderer): drtk (MIT, default). nvdiffrast is research-only (NVIDIA
licence, non-commercial): for comparison, never for a mesh that ships.

Losses: silhouette against the reference matte (silhouette.get_mask), 2D keypoints
(rtmlib on the reference against points pinned to the mesh under the base
render's detections), optionally DAViD normals (--normals), each balanced by its
own gradient at the start of a stage; Large Steps smoothing with every vertex
outside the region fixed in the solve; an edge-stretch hinge and a fold guard.
Nothing here sets a threshold: the gate judges the result
(gate.py run ... --prev STAGE_DIR). See references/fitting.md.
"""
import argparse
import hashlib
import json
import math
import os
import shutil
import struct
import subprocess
import sys
import time
import urllib.request
from contextlib import redirect_stdout
from pathlib import Path

import cv2
import numpy as np
import scipy.sparse as sp
import torch
import torch.nn.functional as tf
from PIL import Image, ImageDraw
from scipy.sparse.csgraph import dijkstra

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import config as cfg  # noqa: E402
import silhouette  # noqa: E402

BACKENDS = {   # module, pinned source; both build against this environment's torch
    "drtk": ("drtk", "drtk @ git+https://github.com/facebookresearch/DRTK.git@43c3095d01d0ff435c798518e97e387c784b567f"),
    "nvdiffrast": ("nvdiffrast", "nvdiffrast @ git+https://github.com/NVlabs/nvdiffrast.git@v0.4.0"),
}
DEV = "cuda"
TARGET_H = 1.75                       # render_character.py scales every mesh to this height
SENSOR_H = 24.0
FRONT_ROT = {"-Y": 0.0, "+X": -90.0, "-X": 90.0, "+Y": 180.0}
GLTF_TO_BLENDER = np.array([[1.0, 0, 0], [0, 0, -1.0], [0, 1.0, 0]])   # Y-up to Z-up, as Blender imports
BODY_KP = list(range(0, 23))          # COCO-WholeBody body and feet
FACE_KP = list(range(23, 91))         # the 68 face landmarks
HEAD_KP = [0, 1, 2, 3, 4] + FACE_KP   # nose, eyes, ears and the face
FIT_KINDS = ("full_body_front", "full_body_back", "head_front", "head_q_left", "head_q_right",
             "head_side_left", "head_side_right", "head_back")
FULL_FACE_WEIGHT = 0.5                # face landmarks at full-body scale are small and noisy
WEIGHTS = {"sil": 1.0, "kp": 1.0, "normal": 0.1}
CACHE = Path.home() / ".cache" / "character-measurement"
# DAViD (Microsoft, ICCV 2025): code and models MIT. Trained on synthetic humans only.
DAVID_URL = "https://facesyntheticspubwedata.z6.web.core.windows.net/iccv-2025/models/normal-model-vitb16_384.onnx"


def log(*a):
    print(*a, file=sys.stderr, flush=True)


# ----------------------------------------------------------------------------- setup

def ensure(backend="drtk"):
    """DRTK has no wheels and its setup.py imports torch, so it cannot be a normal
    dependency: it is built into this environment once, against the torch here.
    nvdiffrast, when asked for, the same way."""
    module, req = BACKENDS[backend]
    try:
        __import__(module)
        return {backend: "present"}
    except ImportError:
        pass
    if not torch.cuda.is_available():
        raise SystemExit("fit.py needs a CUDA GPU; torch sees none")
    from torch.utils.cpp_extension import CUDA_HOME
    if not CUDA_HOME:
        raise SystemExit(f"building {backend} needs the CUDA toolkit {torch.version.cuda}; install it, set CUDA_PATH")
    uv = os.environ.get("UV") or shutil.which("uv")
    if not uv:
        raise SystemExit(f"run fit.py with `uv run`: the {backend} build installs through uv")
    major, minor = torch.cuda.get_device_capability()
    # DRTK's default arch list stops at sm_90: without this a Blackwell GPU gets no kernels.
    env = dict(os.environ, TORCH_CUDA_ARCH_LIST=os.environ.get("TORCH_CUDA_ARCH_LIST") or f"{major}.{minor}")
    log(f"building {backend} for sm_{major}{minor} into {sys.prefix} (once, about 5 minutes)")
    t = time.time()
    r = subprocess.run([uv, "pip", "install", "--python", sys.executable, "--no-build-isolation", "--no-deps", req],
                       env=env, stdout=sys.stderr, stderr=subprocess.STDOUT)
    if r.returncode:
        raise SystemExit(f"{backend} build failed (log above): it needs the CUDA toolkit that matches torch and, "
                         "on Windows, Visual Studio with the C++ workload")
    import importlib
    importlib.invalidate_caches()
    __import__(module)
    return {backend: "built", "arch": env["TORCH_CUDA_ARCH_LIST"], "seconds": round(time.time() - t),
            "cuda_home": CUDA_HOME}


# ------------------------------------------------------------------------- renderers

class Raster:
    """One rasterisation: the triangle id per pixel (-1 = background) and whatever
    the backend needs to make the mask differentiable."""

    def __init__(self, idx, **kw):
        self.idx = idx
        self.__dict__.update(kw)


class Drtk:
    """DRTK (Meta, MIT): edge gradients at every visibility discontinuity."""
    name, licence = "drtk", "MIT"

    def __init__(self):
        import drtk
        self.dr = drtk

    def raster(self, vp, F, H, W):
        v = vp[None].contiguous()
        idx = self.dr.rasterize(v, F, H, W)
        depth, bary = self.dr.render(v, F, idx)
        return Raster(idx[0], v=v, F=F, idx_n=idx, bary=bary, depth_img=depth[0])

    def mask(self, r):
        m = (r.idx_n >= 0).float()[:, None]
        return self.dr.edge_grad_estimator(v_pix=r.v, vi=r.F, bary_img=r.bary, img=m, index_img=r.idx_n)[0, 0]

    def depth(self, r):
        return r.depth_img

    def interpolate(self, r, attr):
        return self.dr.interpolate(attr[None].contiguous(), r.F, r.idx_n, r.bary)[0]


class Nvdiffrast:
    """nvdiffrast (NVIDIA): research and evaluation only. Never the default."""
    name = "nvdiffrast"
    licence = "NVIDIA Source Code License: non-commercial, research or evaluation only"

    def __init__(self):
        import nvdiffrast.torch as dr
        self.dr, self.ctx = dr, dr.RasterizeCudaContext()

    def raster(self, vp, F, H, W):
        d = vp[:, 2:3]
        n, f = float(d.min()) * 0.5, float(d.max()) * 2.0
        # Row 0 at clip y = -1: nvdiffrast's bottom-up memory order then reads top-down.
        clip = torch.cat([((vp[:, 0:1] + 0.5) / W * 2 - 1) * d, ((vp[:, 1:2] + 0.5) / H * 2 - 1) * d,
                          ((d - n) / (f - n) * 2 - 1) * d, d], 1)[None].contiguous()
        rast, _ = self.dr.rasterize(self.ctx, clip, F, (H, W))
        return Raster(rast[0, ..., 3].round().int() - 1, rast=rast, clip=clip, F=F, vp=vp)

    def mask(self, r):
        m = (r.rast[..., 3:4] > 0).float()
        return self.dr.antialias(m, r.rast, r.clip, r.F)[0, ..., 0]

    def depth(self, r):
        d, _ = self.dr.interpolate(r.vp[None, :, 2:3].contiguous(), r.rast, r.F)
        return d[0, ..., 0]

    def interpolate(self, r, attr):
        out, _ = self.dr.interpolate(attr[None].contiguous(), r.rast, r.F)
        return out[0].permute(2, 0, 1)


def renderer(name):
    if name != "drtk":
        log("nvdiffrast: research-only licence; never ship a mesh fitted with it")
    ensure(name)
    return Drtk() if name == "drtk" else Nvdiffrast()


# ------------------------------------------------------------------------------ GLB

class Glb:
    """A binary glTF with one embedded BIN buffer. Accessors read as numpy views
    straight into that buffer, so a write changes those bytes and no others."""
    COMP = {5120: "i1", 5121: "u1", 5122: "<i2", 5123: "<u2", 5125: "<u4", 5126: "<f4"}
    NCOMP = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4, "MAT2": 4, "MAT3": 9, "MAT4": 16}
    GEOMETRY_EXT = {"KHR_draco_mesh_compression", "EXT_meshopt_compression", "KHR_mesh_quantization"}

    def __init__(self, path):
        data = Path(path).read_bytes()
        if data[:4] != b"glTF":
            raise SystemExit(f"{path}: not a GLB; convert it first (fit.py convert)")
        length = struct.unpack_from("<I", data, 8)[0]
        self.path, self.json, self.bin, self.extra, off = str(path), None, None, [], 12
        while off + 8 <= length:
            n, kind = struct.unpack_from("<II", data, off)
            chunk = data[off + 8:off + 8 + n]
            if kind == 0x4E4F534A and self.json is None:
                self.json = json.loads(chunk.decode("utf-8"))
            elif kind == 0x004E4942 and self.bin is None:
                self.bin = bytearray(chunk)
            else:
                self.extra.append((kind, chunk))
            off += 8 + n
        if self.json is None or self.bin is None:
            raise SystemExit(f"{path}: GLB without a JSON or BIN chunk")
        bufs = self.json.get("buffers", [])
        if len(bufs) != 1 or "uri" in bufs[0]:
            raise SystemExit(f"{path}: only a GLB with one embedded buffer is supported")
        used = set(self.json.get("extensionsUsed", [])) & self.GEOMETRY_EXT
        if used:
            raise SystemExit(f"{path}: compressed or quantised geometry ({sorted(used)}) is not supported")

    def layout(self, ai):
        a = self.json["accessors"][ai]
        if "sparse" in a or "bufferView" not in a:
            raise SystemExit(f"accessor {ai}: sparse or buffer-less accessors are not supported")
        bv = self.json["bufferViews"][a["bufferView"]]
        dt = np.dtype(self.COMP[a["componentType"]])
        n = self.NCOMP[a["type"]]
        return (bv.get("byteOffset", 0) + a.get("byteOffset", 0), bv.get("byteStride") or dt.itemsize * n,
                a["count"], n, dt)

    def array(self, ai, data=None):
        off, stride, count, n, dt = self.layout(ai)
        return np.ndarray((count, n), dt, buffer=self.bin if data is None else data, offset=off,
                          strides=(stride, dt.itemsize))

    def footprint(self, ai):
        """Byte offsets an accessor's elements occupy (strided buffers interleave)."""
        off, stride, count, n, dt = self.layout(ai)
        return (off + np.arange(count)[:, None] * stride + np.arange(n * dt.itemsize)[None]).ravel()

    def save(self, path):
        js = json.dumps(self.json, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        js += b" " * (-len(js) % 4)
        bn = bytes(self.bin) + b"\0" * (-len(self.bin) % 4)
        chunks = [(0x4E4F534A, js), (0x004E4942, bn)] + self.extra
        with open(path, "wb") as f:
            f.write(b"glTF" + struct.pack("<II", 2, 12 + sum(8 + len(c) for _, c in chunks)))
            for kind, c in chunks:
                f.write(struct.pack("<II", len(c), kind) + c)


def trs(n):
    if "matrix" in n:
        return np.array(n["matrix"], float).reshape(4, 4).T          # glTF stores column-major
    x, y, z, w = n.get("rotation", (0.0, 0.0, 0.0, 1.0))
    R = np.array([[1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
                  [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
                  [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)]])
    M = np.eye(4)
    M[:3, :3] = R * np.asarray(n.get("scale", (1.0, 1.0, 1.0)), float)
    M[:3, 3] = n.get("translation", (0.0, 0.0, 0.0))
    return M


class Mesh:
    """Every triangle primitive of a GLB in the gate's normalised frame (facing -Y,
    1.75 m tall, feet on z=0, centred), exactly as render_character.py sees it.
    File vertices are POSITION accessor elements joined in first-use order;
    welded vertices merge the copies a UV or normal seam splits, so the solve and
    the silhouette see one connected surface."""

    def __init__(self, glb, front_axis):
        j = glb.json
        nodes = j.get("nodes", [])
        parent = {c: i for i, n in enumerate(nodes) for c in n.get("children", [])}

        def world(i):
            M = trs(nodes[i])
            while i in parent:
                i = parent[i]
                M = trs(nodes[i]) @ M
            return M

        self.blocks, self.notes, faces, pos, start = [], [], [], [], {}
        for ni, n in enumerate(nodes):
            if "mesh" not in n:
                continue
            if "skin" in n:
                # glTF ignores a skinned mesh's node transform; in bind pose the
                # vertices sit where they are. The camera check catches a mismatch.
                M = np.eye(4)
                self.notes.append("skinned mesh: positions read in bind pose")
            else:
                M = world(ni)
            mesh = j["meshes"][n["mesh"]]
            weights = n.get("weights", mesh.get("weights")) or []
            for p in mesh["primitives"]:
                if p.get("mode", 4) != 4:
                    continue
                a = p["attributes"]["POSITION"]
                if a not in start:
                    v = glb.array(a).astype(np.float64)
                    morph = None
                    if any(weights) and p.get("targets"):
                        # Blender shows the mesh at its default morph weights, so the fit does too.
                        morph = sum(w * glb.array(t["POSITION"]).astype(np.float64)
                                    for w, t in zip(weights, p["targets"]) if w and "POSITION" in t)
                        v = v + morph
                    start[a] = sum(b["count"] for b in self.blocks)
                    self.blocks.append({"acc": a, "start": start[a], "count": len(v), "M": M, "morph": morph,
                                        "normals": set(), "tangents": set()})
                    pos.append(v @ M[:3, :3].T + M[:3, 3])
                b = next(b for b in self.blocks if b["acc"] == a)
                if not np.allclose(b["M"], M):
                    raise SystemExit(f"POSITION accessor {a} is placed by two transforms (instancing): unsupported")
                for key, into in (("NORMAL", "normals"), ("TANGENT", "tangents")):
                    if key in p["attributes"]:
                        b[into].add(p["attributes"][key])
                idx = (glb.array(p["indices"]).ravel().astype(np.int64) if "indices" in p
                       else np.arange(j["accessors"][a]["count"]))
                faces.append(idx.reshape(-1, 3) + start[a])
        if not faces:
            raise SystemExit(f"{glb.path}: no triangle meshes")
        P = np.concatenate(pos) @ GLTF_TO_BLENDER.T
        ang = math.radians(FRONT_ROT[front_axis])
        Rz = np.array([[math.cos(ang), -math.sin(ang), 0], [math.sin(ang), math.cos(ang), 0], [0, 0, 1]])
        V1 = P @ Rz.T
        self.scale = TARGET_H / np.ptp(V1[:, 2])
        V2 = V1 * self.scale
        self.t = -np.array([(V2[:, 0].min() + V2[:, 0].max()) / 2, (V2[:, 1].min() + V2[:, 1].max()) / 2,
                            V2[:, 2].min()])
        self.lin = self.scale * Rz @ GLTF_TO_BLENDER      # glTF world -> normalised: p_n = lin @ p + t
        self.front_axis = front_axis
        self.Vf = V2 + self.t
        self.Ff = np.concatenate(faces)
        # Seam copies hold identical positions, so an exact weld joins them and nothing else.
        self.V0, self.weld = np.unique(self.Vf, axis=0, return_inverse=True)
        self.weld = self.weld.ravel()
        F = self.weld[self.Ff]
        ok = (F[:, 0] != F[:, 1]) & (F[:, 1] != F[:, 2]) & (F[:, 0] != F[:, 2])
        self.F = F[ok].astype(np.int64)
        self.degenerate = int((~ok).sum())


def vertex_normals(V, F):
    fn = np.cross(V[F[:, 1]] - V[F[:, 0]], V[F[:, 2]] - V[F[:, 0]])     # area-weighted
    vn = np.stack([sum(np.bincount(F[:, k], fn[:, c], len(V)) for k in range(3)) for c in range(3)], 1)
    return vn / np.maximum(np.linalg.norm(vn, axis=1, keepdims=True), 1e-20)


def rotate_between(n0, n1, v):
    """Rotate each v by the smallest rotation taking unit n0 onto unit n1."""
    c = (n0 * n1).sum(1, keepdims=True)
    k = np.cross(n0, n1)
    s2 = (k * k).sum(1, keepdims=True)
    out = v * c + np.cross(k, v) + k * (k * v).sum(1, keepdims=True) * (1 - c) / np.maximum(s2, 1e-30)
    return np.where(s2 > 1e-24, out, v)


def unit(x):
    return x / np.maximum(np.linalg.norm(x, axis=1, keepdims=True), 1e-20)


def accessor_hash(glb, ais, data):
    h = hashlib.sha256()
    for ai in sorted(ais):
        h.update(glb.array(ai, data).tobytes())
    return h.hexdigest()[:16]


def preserved_sets(glb):
    """Accessors and images a shape fit must never touch, by role."""
    uv, idx, other = set(), set(), set()
    for m in glb.json.get("meshes", []):
        for p in m["primitives"]:
            for k, a in p["attributes"].items():
                (uv if k.startswith("TEXCOORD") else other if k not in ("POSITION", "NORMAL", "TANGENT")
                 else set()).add(a)
            if "indices" in p:
                idx.add(p["indices"])
            for t in p.get("targets", []):           # morph targets are offsets: untouched
                other.update(t.values())
    images = [i["bufferView"] for i in glb.json.get("images", []) if "bufferView" in i]
    return uv, idx, other, images


def write_glb(glb, mesh, V_fit, moved, out):
    """Write fitted positions back to the original vertex order: only the moved
    vertices' POSITION elements and the NORMAL/TANGENT elements whose surface
    turned are rewritten, in each accessor's own frame. Returns the byte audit."""
    orig = bytes(glb.bin)
    lin_inv = np.linalg.inv(mesh.lin)
    Vn = V_fit[mesh.weld]
    moved_f = moved[mesh.weld]
    faces_moved = moved[mesh.F].any(1)
    turned = np.zeros(len(mesh.V0), bool)
    turned[mesh.F[faces_moved].ravel()] = True
    N0, N1 = vertex_normals(mesh.V0, mesh.F), vertex_normals(V_fit, mesh.F)
    written = set()
    for b in mesh.blocks:
        sl = slice(b["start"], b["start"] + b["count"])
        M = b["M"]
        mv = moved_f[sl]
        if mv.any():
            arr = glb.array(b["acc"])
            loc = ((Vn[sl][mv] - mesh.t) @ lin_inv.T - M[:3, 3]) @ np.linalg.inv(M[:3, :3]).T
            if b["morph"] is not None:
                loc -= b["morph"][mv]
            arr[mv] = loc.astype(np.float32)
            acc = glb.json["accessors"][b["acc"]]
            acc["min"], acc["max"] = arr.min(0).tolist(), arr.max(0).tolist()
            written.add(b["acc"])
        w = mesh.weld[sl]
        tn = np.flatnonzero(turned[w])
        if not len(tn) or not (b["normals"] or b["tangents"]):
            continue
        # normals map local -> normalised by the inverse transpose, so back by A^T
        A = mesh.lin @ M[:3, :3]
        n0, n1 = unit(N0[w[tn]] @ A), unit(N1[w[tn]] @ A)
        for na in b["normals"]:
            arr = glb.array(na)
            arr[tn] = unit(rotate_between(n0, n1, arr[tn].astype(np.float64))).astype(np.float32)
            written.add(na)
        for ta in b["tangents"]:
            arr = glb.array(ta)
            arr[tn, :3] = unit(rotate_between(n0, n1, arr[tn, :3].astype(np.float64))).astype(np.float32)
            written.add(ta)
    glb.save(out)
    new = bytes(glb.bin)
    changed = np.flatnonzero(np.frombuffer(orig, np.uint8) != np.frombuffer(new, np.uint8))
    allowed = np.zeros(len(orig), bool)
    for ai in written:
        allowed[glb.footprint(ai)] = True
    uv, idx, other, images = preserved_sets(glb)
    same = {}
    for role, ais in (("texcoords", uv), ("indices", idx), ("other_attributes", other)):
        same[role] = {"accessors": len(ais),
                      "identical": accessor_hash(glb, ais, orig) == accessor_hash(glb, ais, new)}
    img_same = all(orig[o:o + n] == new[o:o + n] for o, n in
                   ((glb.json["bufferViews"][v].get("byteOffset", 0), glb.json["bufferViews"][v]["byteLength"])
                    for v in images))
    same["images"] = {"count": len(images), "identical": bool(img_same)}
    return {"file": str(out), "bytes_changed": int(len(changed)),
            "bytes_changed_outside_positions_normals_tangents": int((~allowed[changed]).sum()),
            "accessors_rewritten": sorted(written), **same}


# ---------------------------------------------------------------------------- camera

class Camera:
    """One locked gate shot: Blender's level camera, lens on a 24 mm vertical
    sensor, lens shift in units of the image height."""

    def __init__(self, W, H, lens, loc, pivot=(0.0, 0.0), shift_x=0.0, shift_y=0.0):
        self.W, self.H, self.lens = int(W), int(H), float(lens)
        self.f = lens / SENSOR_H * H
        self.loc = np.asarray(loc, float)
        fwd = np.array([pivot[0] - loc[0], pivot[1] - loc[1], 0.0])
        z = -fwd / np.linalg.norm(fwd)
        self.R = np.stack([np.cross([0.0, 0.0, 1.0], z), [0.0, 0.0, 1.0], z])
        self.cx, self.cy = W / 2 - shift_x * H, H / 2 + shift_y * H
        self._t = None

    @classmethod
    def from_sidecar(cls, info, view):
        v = info["views"][view]
        return cls(*info["res"], info["lens_mm"], v["location"], v.get("pivot_xy", (0.0, 0.0)),
                   v["shift_x"], v["shift_y"])

    @classmethod
    def orbit(cls, W, H, lens, az, dist, zc, pivot=(0.0, 0.0), shift_x=0.0, shift_y=0.0):
        a = math.radians(az)
        return cls(W, H, lens, (pivot[0] + math.sin(a) * dist, pivot[1] - math.cos(a) * dist, zc), pivot,
                   shift_x, shift_y)

    def project(self, V, ss=1):
        """Points -> pixel coordinates at ss times the resolution (DRTK convention:
        pixel centres on integers) with the camera depth as z."""
        if self._t is None or self._t[0].device != V.device:
            self._t = (torch.tensor(self.loc, dtype=V.dtype, device=V.device),
                       torch.tensor(self.R, dtype=V.dtype, device=V.device))
        P = (V - self._t[0]) @ self._t[1].T
        d = -P[:, 2]
        return torch.stack([(self.cx + self.f * P[:, 0] / d) * ss - 0.5,
                            (self.cy - self.f * P[:, 1] / d) * ss - 0.5, d], 1)

    def project_np(self, V):
        P = (V - self.loc) @ self.R.T
        d = -P[:, 2]
        return self.cx + self.f * P[:, 0] / d, self.cy - self.f * P[:, 1] / d     # continuous, from top-left


def solve_fullbody(V, W, H, lens, cam_height, target, az=0.0):
    """render_character.py's full-body solve: distance and lens shift that put the
    projected silhouette's top, bottom and centre on the target box."""
    T, B, CX = target
    f = lens / SENSOR_H * H
    zc = cam_height * TARGET_H
    d, s = TARGET_H * f / (B - T), [0.0, 0.0]

    def measure():
        u, v = Camera.orbit(W, H, lens, az, d, zc, (0.0, 0.0), *s).project_np(V)
        return v.min(), v.max(), (u.min() + u.max()) / 2

    for _ in range(15):
        top, bot, cx = measure()
        d *= (bot - top) / (B - T)
        top, bot, cx = measure()
        e_y, e_x = (top + bot) / 2 - (T + B) / 2, cx - CX
        s[1] += 0.01
        t2, b2, _ = measure()
        s[1] -= 0.01
        s[0] += 0.01
        _, _, c3 = measure()
        s[0] -= 0.01
        dv, du = ((t2 + b2) / 2 - (top + bot) / 2) / 0.01, (c3 - cx) / 0.01
        s[1] -= e_y / dv if dv else 0.0
        s[0] -= e_x / du if du else 0.0
        top, bot, cx = measure()
        if max(abs(top - T), abs(bot - B), abs(cx - CX)) < 0.05:
            break
    return Camera.orbit(W, H, lens, az, d, zc, (0.0, 0.0), *s)


def head_camera(V, W, H, lens, az, top=1.0, chin=1.0 - 1.0 / 7.5, fill=0.6, margin=0.08):
    """render_character.py's head framing."""
    z_top, z_chin = top * TARGET_H, chin * TARGET_H
    band = V[(V[:, 2] >= z_chin) & (V[:, 2] <= z_top)]
    pivot = (float(np.median(band[:, 0])), float(np.median(band[:, 1])))
    Fh = (z_top - z_chin) / fill
    return Camera.orbit(W, H, lens, az, (Fh / 2) / ((SENSOR_H / 2) / lens), z_top + margin * Fh - Fh / 2, pivot)


# ------------------------------------------------------------------------ keypoints

def detect(path):
    """All 133 COCO-WholeBody keypoints of the most confident person."""
    rgb = silhouette.load_rgba(path)[..., :3]
    k, s = silhouette.wholebody()(cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR))
    if len(k) == 0:
        return None, None
    i = int(np.argmax(s.mean(1)))
    return np.asarray(k[i], float), np.asarray(s[i], float)


def perspective_bary(tri, x, y):
    """3D barycentrics of the surface point under pixel (x, y) of a projected
    triangle (rows: x, y, depth)."""
    (x0, y0, d0), (x1, y1, d1), (x2, y2, d2) = tri
    den = (y1 - y2) * (x0 - x2) + (x2 - x1) * (y0 - y2)
    if abs(den) < 1e-12:
        return np.array([1 / 3, 1 / 3, 1 / 3])
    b0 = ((y1 - y2) * (x - x2) + (x2 - x1) * (y - y2)) / den
    b1 = ((y2 - y0) * (x - x2) + (x0 - x2) * (y - y2)) / den
    b = np.clip([b0, b1, 1 - b0 - b1], 0, 1)
    b = b / max(b.sum(), 1e-12) / np.array([d0, d1, d2])
    return b / b.sum()


def anchor(rd, cam, V, F, pts, ss=2, radius=2.0):
    """Pin 2D points of the base render to the surface under them: a face and its
    barycentrics per point, face -1 where no surface lies within `radius` px."""
    vp = cam.project(V, ss)
    idx = rd.raster(vp, F, cam.H * ss, cam.W * ss).idx.cpu().numpy()
    vpn, Fn = vp.cpu().numpy().astype(np.float64), F.cpu().numpy()
    faces, bary = np.full(len(pts), -1), np.zeros((len(pts), 3))
    rr = int(math.ceil(radius * ss))
    for i, (x, y) in enumerate(pts):
        xs, ys = (x + 0.5) * ss - 0.5, (y + 0.5) * ss - 0.5
        c, r = int(round(xs)), int(round(ys))
        best = None
        for dy in range(-rr, rr + 1):
            for dx in range(-rr, rr + 1):
                yy, xx = r + dy, c + dx
                if 0 <= yy < idx.shape[0] and 0 <= xx < idx.shape[1] and idx[yy, xx] >= 0 and \
                        (best is None or dx * dx + dy * dy < best[0]):
                    best = (dx * dx + dy * dy, idx[yy, xx], xx, yy)
        if best is None:
            continue
        faces[i] = best[1]
        bary[i] = perspective_bary(vpn[Fn[best[1]]], *((xs, ys) if best[0] == 0 else best[2:]))
    return faces, bary


def similarity(q, p, w):
    """2x3 [sR | t] minimising sum w |sR q + t - p|^2 (Umeyama)."""
    w = w / w.sum()
    mq, mp = (w[:, None] * q).sum(0), (w[:, None] * p).sum(0)
    qc, pc = q - mq, p - mp
    U, S, Vt = np.linalg.svd((w[:, None, None] * pc[:, :, None] * qc[:, None, :]).sum(0))
    D = np.array([1.0, np.sign(np.linalg.det(U @ Vt))])
    R = U @ np.diag(D) @ Vt
    s = (S * D).sum() / (w * (qc ** 2).sum(1)).sum()
    return np.hstack([s * R, (mp - s * R @ mq)[:, None]])


# --------------------------------------------------------------------------- normals

_david = None


def david_normals(path):
    """DAViD surface normals of a 2D image, unit length, in the model's own axes."""
    global _david
    if _david is None:
        import onnxruntime as ort
        f = CACHE / "david" / Path(DAVID_URL).name
        if not f.exists():
            f.parent.mkdir(parents=True, exist_ok=True)
            log("downloading the DAViD normal model (430 MB, once)")
            urllib.request.urlretrieve(DAVID_URL, f)
        _david = ort.InferenceSession(str(f), providers=["CPUExecutionProvider"])
    bgr = cv2.cvtColor(silhouette.load_rgba(path)[..., :3], cv2.COLOR_RGB2BGR).astype(np.float32) / 255
    h, w = bgr.shape[:2]
    side = max(h, w)
    pt, pl = (side - h) // 2, (side - w) // 2
    sq = cv2.copyMakeBorder(bgr, pt, side - h - pt, pl, side - w - pl, cv2.BORDER_REPLICATE)
    while sq.shape[0] > 512 * 3:
        sq = cv2.pyrDown(sq)
    x = cv2.resize(sq, (512, 512), interpolation=cv2.INTER_LINEAR).transpose(2, 0, 1)[None]
    out = _david.run(None, {_david.get_inputs()[0].name: x})[0][0].transpose(1, 2, 0)
    out = cv2.resize(out, (side, side), interpolation=cv2.INTER_CUBIC)[pt:pt + h, pl:pl + w]
    return out / (np.linalg.norm(out, axis=2, keepdims=True) + 1e-8)


def normal_axes(N, mask):
    """Signs that turn the model's axes into the fit's camera frame (x right, y up,
    z toward the viewer), read off the reference itself: along the matte's outline
    the surface normal lies in the image plane and points outward; inside, it
    faces the viewer. No mesh is involved."""
    b = cv2.GaussianBlur(mask.astype(np.float32), (0, 0), 3)
    gy, gx = np.gradient(b)
    ox, oy = -gx, -gy                                   # outward, image axes (y down)
    edge = mask & (np.hypot(ox, oy) > 0.05)
    hx, hy = edge & (np.abs(ox) > 2 * np.abs(oy)), edge & (np.abs(oy) > 2 * np.abs(ox))
    sx = np.sign(np.median(N[..., 0][hx] * ox[hx])) if hx.any() else 1.0
    sy = np.sign(np.median(N[..., 1][hy] * oy[hy])) if hy.any() else 1.0
    inner = cv2.erode(mask.astype(np.uint8), np.ones((15, 15), np.uint8)) > 0
    sz = np.sign(np.median(N[..., 2][inner])) if inner.any() else 1.0
    s = np.array([sx, -sy, sz])
    return np.where(s == 0, 1.0, s)


def torch_vertex_normals(V, F):
    Fl = F.long()
    fn = torch.cross(V[Fl[:, 1]] - V[Fl[:, 0]], V[Fl[:, 2]] - V[Fl[:, 0]], dim=1)
    vn = torch.zeros_like(V).index_add_(0, Fl[:, 0], fn).index_add_(0, Fl[:, 1], fn).index_add_(0, Fl[:, 2], fn)
    return tf.normalize(vn, dim=1)


# --------------------------------------------------------------------------- regions

def graph(F, n):
    e = np.sort(np.concatenate([F[:, [0, 1]], F[:, [1, 2]], F[:, [2, 0]]]), 1)
    key = np.unique(e[:, 0] * n + e[:, 1])
    i, j = key // n, key % n
    A = sp.coo_matrix((np.ones(len(i)), (i, j)), shape=(n, n))
    return (A + A.T).tocsr(), i, j


def grow(sel, A, k):
    for _ in range(max(k, 0)):
        sel = sel | (A @ sel.astype(np.float32) > 0)
    return sel


def lift(rd, cam, V, F, mask):
    """Vertices visible in a camera whose projection falls inside a 2D mask."""
    vp = cam.project(V, 1)
    r = rd.raster(vp, F, cam.H, cam.W)
    depth = rd.depth(r)
    x, y = vp[:, 0].round().long(), vp[:, 1].round().long()
    inside = (x >= 0) & (x < cam.W) & (y >= 0) & (y < cam.H)
    xs, ys = x.clamp(0, cam.W - 1), y.clamp(0, cam.H - 1)
    m = torch.as_tensor(mask, device=V.device)[ys, xs]
    tol = 0.003 * float(vp[:, 2].median())
    visible = (r.idx[ys, xs] < 0) | (vp[:, 2] <= depth[ys, xs] + tol)
    return (inside & m & visible).cpu().numpy()


def face_mask(k, s, H, W):
    """The face polygon from 68 landmarks, raised from the brows to the hairline."""
    ok = s[FACE_KP] >= silhouette.MIN_SCORE
    pts = k[FACE_KP][ok]
    if len(pts) < 20:
        return None
    brows = k[FACE_KP[17]:FACE_KP[26] + 1]      # landmarks 17..26 of the 68 are the brows
    chin = k[FACE_KP[8]]
    lift_ = 0.5 * (chin[1] - brows[:, 1].mean())
    poly = np.concatenate([pts, brows - [0.0, lift_]])
    m = np.zeros((H, W), np.uint8)
    cv2.fillConvexPoly(m, cv2.convexHull(poly.astype(np.float32)).astype(np.int32), 1)
    r = max(1, int(0.03 * (chin[1] - brows[:, 1].min() + lift_)))
    return cv2.dilate(m, np.ones((2 * r + 1, 2 * r + 1), np.uint8)) > 0


def resolve_region(spec, rd, mesh, V, F, sidecars, gate, grow_rings):
    n = len(mesh.V0)
    A = graph(mesh.F, n)[0]
    info = {"spec": spec}
    if spec == "face" or (spec.lower().endswith(".png") and "=" in spec):
        if spec == "face":
            shot = "head_front" if "head" in sidecars and "front" in sidecars["head"]["views"] else "fullbody_front"
            mode, view = shot.split("_", 1)
            png = gate / "renders" / f"r_{shot}.png"
            k, s = detect(png)
            mask = face_mask(k, s, *sidecars[mode]["res"][::-1]) if k is not None else None
            if mask is None:
                raise SystemExit(f"region face: no face landmarks on {png}")
        else:
            shot, path = spec.split("=", 1)
            mode, view = shot.split("_", 1)
            if mode not in sidecars or view not in sidecars[mode]["views"]:
                raise SystemExit(f"region {spec}: the gate has no {shot} shot")
            W, H = sidecars[mode]["res"]
            mask = np.asarray(Image.open(path).convert("L").resize((W, H), Image.NEAREST)) > 127
        sel = lift(rd, Camera.from_sidecar(sidecars[mode], view), V, F, mask)
        # sub-pixel triangles leave pinholes: close them on the mesh graph
        sel = ~grow(~grow(sel, A, 2), A, 2)
        info.update({"shot": shot, "mask_px": int(mask.sum())})
    else:
        p = Path(spec)
        if p.suffix == ".npy":
            ids = np.load(p).ravel()
        elif p.suffix == ".json":
            d = json.loads(p.read_text())
            ids = np.asarray(d["vertices"] if isinstance(d, dict) else d).ravel()
        else:
            ids = np.loadtxt(p, dtype=np.int64, ndmin=1)
        ids = ids.astype(np.int64)
        if ids.min() < 0 or ids.max() >= len(mesh.Vf):
            raise SystemExit(f"region {spec}: indices must lie in [0, {len(mesh.Vf)}) (file vertex order)")
        sel = np.zeros(n, bool)
        sel[mesh.weld[ids]] = True
    sel = grow(sel, A, grow_rings)
    if not sel.any():
        raise SystemExit(f"region {spec} selects no vertices")
    if sel.all():
        raise SystemExit(f"region {spec} selects the whole mesh: nothing is left to pin it")
    info.update({"welded_vertices": int(sel.sum()), "file_vertices": int(sel[mesh.weld].sum())})
    return sel, info


def falloff(V, ei, ej, free, frac):
    """Weight 0 at the region's edge rising to 1 over the outer `frac` of its depth
    (edge-length distance from the nearest fixed vertex), smoothstep shaped."""
    n = len(V)
    keep = free[ei] | free[ej]
    i, j = ei[keep], ej[keep]
    G = sp.coo_matrix((np.linalg.norm(V[i] - V[j], axis=1) + 1e-12, (i, j)), shape=(n, n)).tocsr()
    border = np.unique(np.concatenate([i[~free[i]], j[~free[j]]]))
    dist = dijkstra(G, directed=False, indices=border, min_only=True)[free]
    band = frac * dist[np.isfinite(dist)].max()
    t = np.clip(dist / max(band, 1e-9), 0, 1)
    t[~np.isfinite(t)] = 1.0
    return t * t * (3 - 2 * t), float(band)


# ------------------------------------------------------------------- parameterisation

class _Solve(torch.autograd.Function):
    @staticmethod
    def forward(ctx, u, solver):
        ctx.solver = solver
        x = torch.zeros_like(u)
        solver.solve(u.detach().contiguous(), x)
        return x

    @staticmethod
    def backward(ctx, g):
        x = torch.zeros_like(g)
        ctx.solver.solve(g.contiguous(), x)       # M is symmetric
        return x, None


class LargeSteps:
    """Displacement of the free vertices = M^-1 u, M = I + lam*L over them (Nicolet,
    Jacobson, Jakob 2021). L keeps every edge to a fixed vertex in its diagonal, so
    the fixed vertices enter the solve as zero displacement: nothing outside the
    region can move, which masking the gradient of u would not ensure."""

    def __init__(self, L, free_idx, lam):
        from cholespy import CholeskySolverF, MatrixType
        M = (sp.identity(len(free_idx), format="csr") + lam * L[free_idx][:, free_idx]).tocoo()
        self.M = M.tocsr()
        self.solver = CholeskySolverF(len(free_idx), torch.tensor(M.row, dtype=torch.int32, device=DEV),
                                      torch.tensor(M.col, dtype=torch.int32, device=DEV),
                                      torch.tensor(M.data, dtype=torch.float32, device=DEV), MatrixType.COO)

    def __call__(self, u):
        return _Solve.apply(u, self.solver)


class AdamUniform(torch.optim.Optimizer):
    """Adam with one step size for the whole parameter (its largest second moment),
    from Large Steps: per-coordinate scaling would undo the preconditioner's
    smoothing."""

    def __init__(self, params, lr, betas=(0.9, 0.999), eps=1e-8):
        super().__init__(params, dict(lr=lr, betas=betas, eps=eps))

    @torch.no_grad()
    def step(self):
        for g in self.param_groups:
            b1, b2 = g["betas"]
            for p in g["params"]:
                if p.grad is None:
                    continue
                s = self.state[p]
                if not s:
                    s.update(t=0, m=torch.zeros_like(p), v=torch.zeros_like(p))
                s["t"] += 1
                s["m"].mul_(b1).add_(p.grad, alpha=1 - b1)
                s["v"].mul_(b2).addcmul_(p.grad, p.grad, value=1 - b2)
                m, v = s["m"] / (1 - b1 ** s["t"]), s["v"] / (1 - b2 ** s["t"])
                p.sub_(g["lr"] * m / (v.sqrt().max() + g["eps"]))


# ---------------------------------------------------------------------------- losses

def rendered_normals(rd, r, cam, V, F, ss):
    n = rd.interpolate(r, torch_vertex_normals(V, F) @ cam._t[1].T)     # camera frame, z toward the viewer
    if ss > 1:
        n = tf.avg_pool2d(n[None], ss)[0]
    return tf.normalize(n, dim=0)


def footprint(r, fmask, ss):
    """Pixels showing a region triangle."""
    f = torch.zeros(r.idx.shape, dtype=torch.float32, device=r.idx.device)
    hit = r.idx >= 0
    f[hit] = fmask[r.idx[hit].long()].float()
    return tf.avg_pool2d(f[None, None], ss)[0, 0] > 0.5 if ss > 1 else f > 0.5


def view_terms(rd, v, V, F, fmask=None):
    out = {}
    cam = v["cam"]
    if v.get("sil") is not None:
        s = v["sil"]
        ss = v["ss"]
        r = rd.raster(cam.project(V, ss), F, cam.H * ss, cam.W * ss)
        m = rd.mask(r)
        if ss > 1:
            m = tf.avg_pool2d(m[None, None], ss)[0, 0]
        d = (m - s["ref"]) ** 2
        if s["win"] is not None:
            d = d * s["win"]
        # mismatched area over (boundary length x view scale): the mean boundary offset as a fraction
        out["sil"] = d.sum() / s["norm"]
        if v.get("nrm") is not None and fmask is not None:
            w = v["nrm"]["valid"] * footprint(r, fmask, ss)
            cos = (rendered_normals(rd, r, cam, V, F, ss) * v["nrm"]["ref"]).sum(0)
            out["normal"] = (w * (1 - cos)).sum() / w.sum().clamp_min(1.0)
    if v.get("kp") is not None:
        k = v["kp"]
        X = (V[F[k["face"]].long()] * k["bary"][..., None]).sum(1)
        p = cam.project(X, 1)[:, :2]
        q = k["target"]
        if k["align"]:
            T = torch.as_tensor(similarity(q.cpu().double().numpy(), p.detach().cpu().double().numpy(),
                                           k["w"].cpu().double().numpy()), dtype=p.dtype, device=p.device)
            q = q @ T[:, :2].T + T[:, 2]
        r = torch.sqrt(((p - q) ** 2).sum(1) + 0.25) / k["scale"]   # Charbonnier, 0.5 px core
        out["kp"] = (k["w"] * r).sum() / k["w"].sum()
    return out


@torch.no_grad()
def view_metrics(rd, v, V, F, free_t, fmask=None):
    """Hard IoU within the view's window, keypoint error in px and, with normals,
    the mean angle to the reference's estimated normals over the region."""
    out = {}
    cam = v["cam"]
    if v.get("sil") is not None:
        s, ss = v["sil"], v["ss"]
        r = rd.raster(cam.project(V, ss), F, cam.H * ss, cam.W * ss)
        if v.get("nrm") is not None and fmask is not None:
            w = (v["nrm"]["valid"] * footprint(r, fmask, ss)) > 0.5
            cos = (rendered_normals(rd, r, cam, V, F, ss) * v["nrm"]["ref"]).sum(0).clamp(-1, 1)
            out["normal_deg"] = round(float(torch.rad2deg(torch.acos(cos[w])).mean()), 2) if w.any() else None
        cov = tf.avg_pool2d((r.idx >= 0).float()[None, None], ss)[0, 0]
        a, b = (cov > 0.5).cpu().numpy(), s["ref"].cpu().numpy() > 0.5
        w = np.ones_like(a) if s["win"] is None else s["win"].cpu().numpy() > 0.5
        out["iou"] = round(float((a & b & w).sum() / max(((a | b) & w).sum(), 1)), 4)
        if v["mode"] == "fullbody":
            al = silhouette.align_to(a, b)
            mean, _ = silhouette.boundary_distance(b, al)
            top, bot, _, _ = silhouette.bbox(b)
            out.update({"iou_aligned": round(silhouette.iou(b, al), 4),
                        "boundary_mean_pct_h": round(100 * mean / (bot - top), 3)})
        v.setdefault("_masks", []).append(a)
    if v.get("kp") is not None:
        k = v["kp"]
        Fk = F[k["face"]].long()
        p = cam.project((V[Fk] * k["bary"][..., None]).sum(1), 1)[:, :2]
        q = k["target"]
        if k["align"]:
            T = torch.as_tensor(similarity(q.cpu().double().numpy(), p.cpu().double().numpy(),
                                           k["w"].cpu().double().numpy()), dtype=p.dtype, device=p.device)
            q = q @ T[:, :2].T + T[:, 2]
        e = (p - q).norm(dim=1)
        inreg = torch.isin(Fk, free_t).any(1)
        out["kp_px"] = round(float(e.mean()), 3)
        out["kp_pct"] = round(float(100 * e.mean() / k["scale"]), 3)
        out["kp_region_px"] = round(float(e[inreg].mean()), 3) if inreg.any() else None
        out["kp_n"], out["kp_region_n"] = int(len(e)), int(inreg.sum())
        v.setdefault("_pts", []).append((p.cpu().numpy(), q.cpu().numpy()))
    return out


EDGE_TOL = 0.15    # edge strain allowed before the stretch hinge engages
FOLD_TAU = 0.2     # a triangle keeps at least this share of its base area, projected on its base normal
FOLD_DELTA = 0.1   # a new fold must also turn this far (cosine to its corners' normal): edge-on slivers wobble


def fold_score(n, cn):
    """Cosine between triangle normals and the normalised sum of their corners'
    vertex normals: below 0 the triangle is folded against its surface."""
    return (tf.normalize(n, dim=1) * tf.normalize(cn, dim=1)).sum(1) if torch.is_tensor(n) else \
        (unit(n) * unit(cn)).sum(1)


def fold_scores(V, F):
    return fold_score(np.cross(V[F[:, 1]] - V[F[:, 0]], V[F[:, 2]] - V[F[:, 0]]), vertex_normals(V, F)[F].sum(1))


class Guard:
    """Keeps triangles from turning over or folding. A barrier holds every triangle
    the region can move above FOLD_TAU of its base area projected on its base
    normal. Every 10 steps a check reverts to the last good state if a triangle
    turned over against the base, or newly folded against its corners' normals
    (Tripo meshes carry slivers that fold under tiny shears), and stiffens the
    barrier around the culprits ten-fold."""

    def __init__(self, mesh, sel, V0, F):
        ring = sel.copy()
        ring[mesh.F[sel[mesh.F].any(1)].ravel()] = True
        self.cf = torch.tensor(np.flatnonzero(ring[mesh.F].any(1)), device=DEV)   # faces whose fold state can change
        self.F = F.long()
        self.Fc = self.F[self.cf]
        self.n0 = self.normals(V0)
        self.a0 = (self.n0 * self.n0).sum(1).clamp_min(1e-30)
        self.s0 = self.score(V0)
        self.stiff = torch.ones(len(self.cf), device=DEV)
        Fc = self.Fc.cpu().numpy()
        self.inc = sp.csr_matrix((np.ones(Fc.size), (np.repeat(np.arange(len(Fc)), 3), Fc.ravel())),
                                 shape=(len(Fc), len(mesh.V0))).tocsc()
        # Fold scores mean something only on sound surface: not on a triangle folded
        # in the base, nor beside one (its corner normals are the fold's).
        crease = np.zeros(len(mesh.V0), bool)
        crease[mesh.F[fold_scores(mesh.V0, mesh.F) < 0].ravel()] = True
        self.checked = torch.tensor(~crease[Fc].any(1), device=DEV) & (self.s0 >= 0)
        # the fold score may not fall below this: just above where the check fires
        self.s_min = torch.where(self.checked, torch.clamp(self.s0 - FOLD_DELTA, max=0.0) + 0.02, -2.0)

    def normals(self, V):
        return torch.cross(V[self.Fc[:, 1]] - V[self.Fc[:, 0]], V[self.Fc[:, 2]] - V[self.Fc[:, 0]], dim=1)

    def score(self, V):
        return fold_score(self.normals(V), torch_vertex_normals(V, self.F)[self.Fc].sum(1))

    def barrier(self, V):
        o = (self.normals(V) * self.n0).sum(1) / self.a0
        return (self.stiff * (torch.relu(FOLD_TAU - o) ** 2 + torch.relu(self.s_min - self.score(V)) ** 2)).sum()

    @torch.no_grad()
    def check(self, V):
        o = (self.normals(V) * self.n0).sum(1) / self.a0
        s = self.score(V)
        bad = (o <= 0) | (self.checked & (s < 0) & (self.s0 - s > FOLD_DELTA))
        n = int(bad.sum())
        if n:
            verts = np.unique(self.Fc[bad].cpu().numpy())
            near = np.flatnonzero(np.asarray(self.inc[:, verts].sum(1)).ravel() > 0)
            self.stiff[torch.tensor(near, device=DEV)] *= 10
        return n


def balance(terms, u):
    """Per data term, 1 / its largest per-vertex gradient in the solve's space.
    AdamUniform takes one step size for everything, set by the largest gradient;
    unbalanced, a keypoint pinned to three vertices outshouts a silhouette spread
    over thousands, and the silhouette never moves."""
    scales = {}
    for k, t in terms.items():
        g = torch.autograd.grad(t, u, retain_graph=True, allow_unused=True)[0] if t.requires_grad else None
        gm = float(g.norm(dim=1).max()) if g is not None else 0.0
        scales[k] = 1.0 / gm if gm > 0 else None
    known = [s for s in scales.values() if s]
    fill = float(np.median(known)) if known else 1.0
    return {k: s or fill for k, s in scales.items()}


def optimise(rd, mesh, views, sel, wfall, L, edges, a):
    """Stages coarse to fine, each a Large Steps solve at its own lambda. Data
    terms are balanced at the start of each stage (`balance`), then weighted; the
    edge hinge and the Guard's barrier keep the triangles sound."""
    V0 = torch.tensor(mesh.V0, dtype=torch.float32, device=DEV)
    F = torch.tensor(mesh.F, dtype=torch.int32, device=DEV)
    free = np.flatnonzero(sel)
    fi = torch.tensor(free, dtype=torch.long, device=DEV)
    wf = torch.tensor(wfall, dtype=torch.float32, device=DEV)[:, None]
    fmask = torch.tensor(sel[mesh.F].any(1), device=DEV)
    guard = Guard(mesh, sel, V0, F)
    ei, ej = edges
    ke = sel[ei] | sel[ej]
    ei_t, ej_t = (torch.tensor(x[ke], dtype=torch.long, device=DEV) for x in (ei, ej))
    l0 = (V0[ei_t] - V0[ej_t]).norm(dim=1).clamp_min(1e-9)
    train = [v for v in views if not v["held_out"]]
    d = np.zeros((len(free), 3))
    stages = [{"name": "coarse", "lam": a.lam * 9, "iters": a.iters // 2, "lr": a.lr},
              {"name": "fine", "lam": a.lam, "iters": a.iters - a.iters // 2, "lr": a.lr / 2}]
    record = []
    def data(V):
        out, wts = {}, {}
        for v in train:
            for k, val in view_terms(rd, v, V, F, fmask).items():
                out[f"{v['name']}.{k}"], wts[f"{v['name']}.{k}"] = val, v["weight"] * WEIGHTS[k]
        return out, wts

    for st in stages:
        t0 = time.time()
        ls = LargeSteps(L, free, st["lam"])
        u = torch.tensor(ls.M @ d, dtype=torch.float32, device=DEV).requires_grad_(True)  # keep the shape so far
        lr, reverts, good = st["lr"], 0, u.detach().clone()
        opt = AdamUniform([u], lr=lr)
        scales = balance(data(V0.index_add(0, fi, wf * ls(u)))[0], u)
        first = last = None
        it = 0
        for it in range(st["iters"]):
            V = V0.index_add(0, fi, wf * ls(u))
            terms, wts = data(V)
            total = sum(wts[k] * scales[k] * t for k, t in terms.items())
            if a.w_edge:
                # a hinge: ordinary stretch is free, only beyond EDGE_TOL is it resisted
                strain = ((V[ei_t] - V[ej_t]).norm(dim=1) / l0 - 1).abs()
                terms["edge"] = a.w_edge * (torch.relu(strain - EDGE_TOL) ** 2).sum()
                total = total + terms["edge"]
            terms["fold"] = guard.barrier(V)
            total = total + terms["fold"]
            opt.zero_grad()
            total.backward()
            opt.step()
            vals = {k: round(float(x.detach()), 6) for k, x in terms.items()}
            vals["total"] = round(float(total.detach()), 6)
            first, last = first or vals, vals
            if (it + 1) % 10 == 0 or it == st["iters"] - 1:
                with torch.no_grad():
                    bad = guard.check(V0.index_add(0, fi, wf * ls(u)))
                if bad:
                    reverts += 1
                    u.data.copy_(good)
                    lr *= 0.7
                    opt = AdamUniform([u], lr=lr)
                    log(f"[fit] {st['name']} it {it + 1}: {bad} triangles turned or folded; reverted, "
                        f"stiffened around them, lr {lr:.2e}")
                    if reverts > 20:
                        break
                else:
                    good = u.detach().clone()
            if it % 25 == 0:
                log(f"[fit] {st['name']} it {it}: " + " ".join(f"{k}={x:.4g}" for k, x in vals.items()))
        u.data.copy_(good)
        with torch.no_grad():
            d = ls(u).cpu().numpy().astype(np.float64)
        record.append({"stage": st["name"], "lambda": round(st["lam"], 2), "iterations": it + 1,
                       "lr_start": st["lr"], "lr_end": round(lr, 8), "reverts": reverts,
                       "stiffened_faces": int((guard.stiff > 1).sum()),
                       "balance": {k: float(f"{s:.3g}") for k, s in scales.items()},
                       "seconds": round(time.time() - t0, 1), "loss_start": first, "loss_end": last})
    V_fit = mesh.V0.copy()
    V_fit[free] += wfall[:, None] * d
    return V_fit, record


def mesh_checks(V0, V1, F, sel):
    """Triangles turned over against the base, folded triangles (normal against
    their own corners' mean normal) before and after, and degenerate ones. A new
    fold is a triangle on sound surface (not folded in the base, nor beside a base
    fold) that crossed below zero and turned by more than FOLD_DELTA; the rest that
    crossed are counted apart as marginal: edge-on wobble or a base crease."""
    def fn(V):
        return np.cross(V[F[:, 1]] - V[F[:, 0]], V[F[:, 2]] - V[F[:, 0]])

    n0, n1 = fn(V0), fn(V1)
    s0, s1 = fold_scores(V0, F), fold_scores(V1, F)
    crease = np.zeros(len(V0), bool)
    crease[F[s0 < 0].ravel()] = True
    sound = ~crease[F].any(1)
    area0, area1 = np.linalg.norm(n0, axis=1), np.linalg.norm(n1, axis=1)
    touched = sel[F].any(1)
    crossed = (s1 < 0) & (s0 >= 0)
    new = crossed & sound & (s0 - s1 > FOLD_DELTA)
    ratio = (area1 / np.maximum(area0, 1e-20))[touched]
    return {"region_faces": int(touched.sum()),
            "reversed_vs_base": int(((n0 * n1).sum(1) <= 0)[touched].sum()),
            "folded": {"base": int((s0 < 0).sum()), "fitted": int((s1 < 0).sum()),
                       "new": int(new.sum()), "new_marginal": int((crossed & ~new).sum())},
            "degenerate": {"base": int((area0 < 1e-14).sum()), "fitted": int((area1 < 1e-14).sum())},
            "area_ratio_region": {q: round(float(np.percentile(ratio, p)), 4)
                                  for q, p in (("min", 0), ("p1", 1), ("p99", 99), ("max", 100))}}


# ---------------------------------------------------------------------------- views

def load_sidecars(gate):
    out = {}
    for mode in ("fullbody", "head"):
        p = gate / "renders" / f"r_{mode}.json"
        if p.exists():
            out[mode] = json.loads(p.read_text())
    if "fullbody" not in out:
        raise SystemExit(f"{gate}: no renders/r_fullbody.json; pass the gate's stage folder for this mesh")
    return out


def view_names(refs):
    names, seen = [], {}
    for r in refs:
        shot = f"{r['mode']}_{r['view']}"
        seen[shot] = seen.get(shot, 0) + 1
    for r in refs:
        shot = f"{r['mode']}_{r['view']}"
        names.append(shot if seen[shot] == 1 else f"{shot}:{Path(r['path']).stem}")
    return names


def mask_from_rgba(path):
    a = np.asarray(Image.open(path).convert("RGBA"))[..., 3]
    return a > 127


def build_views(rd, c, gate, sidecars, mesh, V, F, a):
    """One view per reference the gate rendered: its locked camera, the
    reference matte, and keypoints pinned to the mesh under the base render."""
    refs = [r for r in c["references"] if r["kind"] in FIT_KINDS]
    views, checks = [], {}
    for r, name in zip(refs, view_names(refs)):
        mode, view = r["mode"], r["view"]
        sc = sidecars.get(mode)
        if not sc or view not in sc["views"]:
            log(f"[fit] skipping {name}: the gate rendered no {mode} {view} shot")
            continue
        cam = Camera.from_sidecar(sc, view)
        render = gate / "renders" / f"r_{mode}_{view}.png"
        ref_mask, _ = silhouette.get_mask(r["path"], r.get("matte"))
        kq, sq = detect(r["path"])
        kb, sb = detect(render)
        v = {"name": name, "mode": mode, "view": view, "ref": r["path"], "render": str(render), "cam": cam,
             "ss": a.ss, "weight": 1.0, "held_out": False}
        ids = np.array(BODY_KP + FACE_KP if mode == "fullbody" else HEAD_KP)
        T = None
        if kq is not None and kb is not None and \
                ((sq[ids] >= silhouette.MIN_SCORE) & (sb[ids] >= silhouette.MIN_SCORE)).sum() >= 8:
            ok = (sq[ids] >= silhouette.MIN_SCORE) & (sb[ids] >= silhouette.MIN_SCORE)
            ids = ids[ok]
            faces, bary = anchor(rd, cam, V, F, kb[ids], ss=a.ss)
            hit = faces >= 0
            ids, faces, bary = ids[hit], faces[hit], bary[hit]
            w = np.minimum(sq[ids], sb[ids])
            if mode == "fullbody":
                w = np.where(np.isin(ids, FACE_KP), FULL_FACE_WEIGHT * w, w)
                top, bot, _, _ = silhouette.bbox(ref_mask)
                scale = float(bot - top)
            else:
                fp = kb[FACE_KP][sb[FACE_KP] >= silhouette.MIN_SCORE]
                scale = float(max(np.ptp(fp[:, 0]), np.ptp(fp[:, 1]))) if len(fp) else 100.0
            if len(ids) >= (3 if mode == "fullbody" else 8):
                if mode == "head":
                    T = similarity(kq[ids], kb[ids], w)   # reference -> render frame, from the base
                v["kp"] = {"ids": ids.tolist(), "face": torch.tensor(faces, device=DEV),
                           "bary": torch.tensor(bary, dtype=torch.float32, device=DEV),
                           "target": torch.tensor(kq[ids], dtype=torch.float32, device=DEV),
                           "w": torch.tensor(w, dtype=torch.float32, device=DEV),
                           "align": mode != "fullbody", "scale": scale}
        if mode == "fullbody":
            if ref_mask.shape != (cam.H, cam.W):
                raise SystemExit(f"{name}: reference is {ref_mask.shape[::-1]} but the gate rendered "
                                 f"{cam.W}x{cam.H}; use the gate folder of this config")
            refm, win = ref_mask, None
            top, bot, _, _ = silhouette.bbox(ref_mask)
            scale = float(bot - top)
        elif T is not None:
            # Head sheets are framed by the artist: bring the matte into the render's
            # frame by the keypoint similarity, and score only around the face, where
            # the outline is the face's own (elsewhere it is hair).
            refm = cv2.warpAffine(ref_mask.astype(np.uint8), T, (cam.W, cam.H), flags=cv2.INTER_NEAREST) > 0
            fq = kq[FACE_KP][sq[FACE_KP] >= silhouette.MIN_SCORE] @ T[:, :2].T + T[:, 2]
            fb = kb[FACE_KP][sb[FACE_KP] >= silhouette.MIN_SCORE]
            win = np.zeros((cam.H, cam.W), np.uint8)
            for pts in (fq, fb):
                if len(pts) >= 3:
                    cv2.fillConvexPoly(win, cv2.convexHull(pts.astype(np.float32)).astype(np.int32), 1)
            rad = max(1, int(0.12 * v["kp"]["scale"]))
            win = cv2.dilate(win, np.ones((2 * rad + 1, 2 * rad + 1), np.uint8)) > 0
            scale = v["kp"]["scale"]
        else:
            log(f"[fit] {name}: no keypoints on the reference or the render, so no frame to compare in; skipped")
            continue
        contour = refm & ~cv2.erode(refm.astype(np.uint8), np.ones((3, 3), np.uint8)).astype(bool)
        perim = float((contour if win is None else contour & win).sum())
        v["sil"] = {"ref": torch.tensor(refm, dtype=torch.float32, device=DEV),
                    "win": None if win is None else torch.tensor(win, dtype=torch.float32, device=DEV),
                    "norm": max(perim, 1.0) * scale}
        if a.normals:
            N = david_normals(r["path"])
            ax = normal_axes(N, ref_mask)
            N = N * ax
            if mode == "head":
                # rotate the in-plane part with the frame (image axes have y down), then warp
                R2 = T[:, :2] / math.sqrt(abs(np.linalg.det(T[:, :2])))
                ni = np.stack([N[..., 0], -N[..., 1]], -1) @ R2.T
                N = cv2.warpAffine(np.dstack([ni[..., 0], -ni[..., 1], N[..., 2]]).astype(np.float32), T,
                                   (cam.W, cam.H), flags=cv2.INTER_LINEAR)
            valid = refm if win is None else refm & win
            v["nrm"] = {"ref": tf.normalize(torch.tensor(N.transpose(2, 0, 1), dtype=torch.float32, device=DEV),
                                            dim=0),
                        "valid": torch.tensor(valid, dtype=torch.float32, device=DEV), "axes": ax.tolist()}
        # The fit's camera must be the gate's: rasterise the base and compare.
        with torch.no_grad():
            idx = rd.raster(cam.project(V, 1), F, cam.H, cam.W).idx.cpu().numpy() >= 0
        alpha = mask_from_rgba(render)
        chk = {"iou_vs_gate_render": round(float((idx & alpha).sum() / max((idx | alpha).sum(), 1)), 4)}
        if v.get("nrm"):
            chk["normal_axes_from_reference"] = v["nrm"]["axes"]
        if mode == "fullbody":
            u, vv = cam.project_np(mesh.V0)
            tp = sc["views"][view].get("target_px")
            res = sc["views"][view].get("residual_px", {})
            if tp:
                chk["bbox_err_px"] = round(max(abs(vv.min() - tp["top"] - res.get("top", 0)),
                                               abs(vv.max() - tp["bottom"] - res.get("bottom", 0)),
                                               abs((u.min() + u.max()) / 2 - tp["center_x"] - res.get("center_x", 0))), 3)
        checks[name] = chk
        views.append(v)
    return views, checks


# --------------------------------------------------------------------------- overlays

def draw_overlay(path, ref, masks, win, pts):
    """Before | after: white both, red reference only, cyan render only; keypoints
    green = reference, red = render."""
    panels = []
    for i, m in enumerate(masks):
        vis = np.zeros(ref.shape + (3,), np.uint8)
        vis[ref & m] = (235, 235, 235)
        vis[ref & ~m] = (230, 40, 40)
        vis[~ref & m] = (40, 210, 230)
        if win is not None:
            vis[~win] //= 3
        im = Image.fromarray(vis)
        if pts and i < len(pts):
            d = ImageDraw.Draw(im)
            p, q = pts[i]
            for (x0, y0), (x1, y1) in zip(p, q):
                d.line([(x0, y0), (x1, y1)], fill=(255, 220, 0))
                d.ellipse([x1 - 3, y1 - 3, x1 + 3, y1 + 3], outline=(60, 230, 60))
                d.ellipse([x0 - 2, y0 - 2, x0 + 2, y0 + 2], fill=(255, 60, 60))
        panels.append(np.asarray(im))
    Image.fromarray(np.hstack(panels)).save(path)


def draw_region(path, mask_path, rd, cam, V, F, sel, background):
    """The region tinted over a gate render, and its footprint as a target mask for
    the gate's regression check (dilated: shading spills past the moved surface)."""
    with torch.no_grad():
        idx = rd.raster(cam.project(V, 1), F, cam.H, cam.W).idx.cpu().numpy()
    hot = np.zeros(idx.shape, bool)
    fsel = sel[F.cpu().numpy()].any(1)
    hot[idx >= 0] = fsel[idx[idx >= 0]]
    bg = np.asarray(Image.open(background).convert("RGB")).copy()
    bg[hot] = (0.45 * bg[hot] + 0.55 * np.array([255, 40, 160])).astype(np.uint8)
    Image.fromarray(bg).save(path)
    r = max(2, cam.H // 128)
    Image.fromarray((cv2.dilate(hot.astype(np.uint8), np.ones((2 * r + 1, 2 * r + 1), np.uint8)) * 255)).save(mask_path)
    return bool(hot.any())


def draw_displacement(path, rd, cam, V, F, mag, vmax):
    with torch.no_grad():
        idx = rd.raster(cam.project(V, 1), F, cam.H, cam.W).idx.cpu().numpy()
    fm = mag[F.cpu().numpy()].mean(1)
    img = np.zeros(idx.shape, np.float32)
    img[idx >= 0] = fm[idx[idx >= 0]] / max(vmax, 1e-12)
    heat = cv2.applyColorMap((np.clip(img, 0, 1) * 255).astype(np.uint8), cv2.COLORMAP_INFERNO)
    heat[idx < 0] = 0
    cv2.imwrite(str(path), heat)


# ----------------------------------------------------------------------------- run

def default_lambda(V, ei, ej, sel, smooth):
    """Large Steps' lambda from a smoothing length: the combinatorial Laplacian
    spreads a step over about sqrt(lambda) rings, so dense meshes need more."""
    ke = sel[ei] | sel[ej]
    h = float(np.median(np.linalg.norm(V[ei[ke]] - V[ej[ke]], axis=1)))
    return (smooth / max(h, 1e-9)) ** 2, h


def prepare(a, out):
    p = Path(a.mesh)
    if p.suffix.lower() == ".glb":
        return p, None
    conv = out / (p.stem + ".glb")
    convert(p, conv, a.blender)
    return conv, f"{p.name} converted to {conv.name}: gate that file as the baseline for --prev"


def setup_fit(a):
    c = cfg.load(a.config)
    gate = Path(a.gate)
    sidecars = load_sidecars(gate)
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "overlays").mkdir(exist_ok=True)
    rd = renderer(a.renderer)
    mesh_path, note = prepare(a, out)
    glb = Glb(mesh_path)
    front = a.front_axis or sidecars["fullbody"]["normalisation"]["front_axis"]
    mesh = Mesh(glb, front)
    notes = list(mesh.notes) + ([note] if note else [])
    gate_scale = sidecars["fullbody"]["normalisation"]["scale"]
    if abs(mesh.scale / gate_scale - 1) > 1e-3:
        raise SystemExit(f"this mesh normalises with scale {mesh.scale:.6f}, the gate's renders with "
                         f"{gate_scale}: --gate must be the gate run of this same mesh")
    V = torch.tensor(mesh.V0, dtype=torch.float32, device=DEV)
    F = torch.tensor(mesh.F, dtype=torch.int32, device=DEV)
    return c, gate, sidecars, out, rd, glb, mesh, V, F, notes


def cmd_region(a):
    c, gate, sidecars, out, rd, glb, mesh, V, F, notes = setup_fit(a)
    sel, info = resolve_region(a.region, rd, mesh, V, F, sidecars, gate, a.grow)
    write_region(out, mesh, sel, info)
    pngs, masks = region_overlays(out, rd, gate, sidecars, V, F, sel)
    return {"region": info, "file": str(out / "region.json"), "overlays": pngs, "target_masks": masks,
            "notes": notes}


def write_region(out, mesh, sel, info):
    ids = np.flatnonzero(sel[mesh.weld])
    (out / "region.json").write_text(json.dumps({**info, "vertices": ids.tolist()}))


def region_overlays(out, rd, gate, sidecars, V, F, sel):
    """Overlays per gate shot, and the gate's --target-mask arguments."""
    pngs, masks = [], []
    (out / "target_masks").mkdir(exist_ok=True)
    for mode, sc in sidecars.items():
        for view in sc["views"]:
            if "@" in view:
                continue
            p = out / "overlays" / f"region_{mode}_{view}.png"
            m = out / "target_masks" / f"{mode}_{view}.png"
            if draw_region(p, m, rd, Camera.from_sidecar(sc, view), V, F, sel,
                           gate / "renders" / f"r_{mode}_{view}.png"):
                masks.append(f"--target-mask {mode}_{view}={m.resolve()}")
            pngs.append(str(p))
    return pngs, masks


def cmd_run(a):
    t_start = time.time()
    c, gate, sidecars, out, rd, glb, mesh, V, F, notes = setup_fit(a)
    sel, rinfo = resolve_region(a.region, rd, mesh, V, F, sidecars, gate, a.grow)
    write_region(out, mesh, sel, rinfo)
    _, target_masks = region_overlays(out, rd, gate, sidecars, V, F, sel)
    views, checks = build_views(rd, c, gate, sidecars, mesh, V, F, a)
    bad = {k: x for k, x in checks.items() if x["iou_vs_gate_render"] < 0.97 or x.get("bbox_err_px", 0) > 0.5}
    if bad:
        raise SystemExit(f"the fit's cameras do not reproduce the gate's renders: {bad}. Check --front-axis "
                         "and that --gate is this mesh's stage folder")
    if a.views:
        keep = set(a.views.split(","))
        views = [v for v in views if v["name"] in keep or v["name"].split(":")[0] in keep]
    heads = [v for v in views if v["mode"] == "head"]
    hold = a.holdout if a.holdout else (heads[-1]["name"] if len(views) > 1 and heads else "none")
    for v in views:
        v["held_out"] = v["name"] == hold
    if hold != "none" and not any(v["held_out"] for v in views):
        raise SystemExit(f"--holdout {hold}: no such view; views are {[v['name'] for v in views]}")
    if not any(not v["held_out"] for v in views):
        raise SystemExit("no training view left")

    n = len(mesh.V0)
    A, ei, ej = graph(mesh.F, n)
    L = (sp.diags(np.asarray(A.sum(1)).ravel()) - A).tocsr()
    lam, h = default_lambda(mesh.V0, ei, ej, sel, a.smooth)
    a.lam = a.lam or lam
    wfall, band = falloff(mesh.V0, ei, ej, sel, a.falloff)
    free_t = torch.tensor(np.flatnonzero(sel), device=DEV)
    fmask = torch.tensor(sel[mesh.F].any(1), device=DEV)

    before = {v["name"]: view_metrics(rd, v, V, F, free_t, fmask) for v in views}
    V_fit, stages = optimise(rd, mesh, views, sel, wfall, L, (ei, ej), a)
    Vf_t = torch.tensor(V_fit, dtype=torch.float32, device=DEV)
    after = {v["name"]: view_metrics(rd, v, Vf_t, F, free_t, fmask) for v in views}

    disp = np.linalg.norm(V_fit - mesh.V0, axis=1)
    moved = disp > 0
    out_mesh = out / f"{Path(a.mesh).stem}_fit.glb"
    preserved = write_glb(glb, mesh, V_fit, moved, out_mesh)
    overlays = []
    for v in views:
        p = out / "overlays" / f"fit_{v['name'].replace(':', '_')}.png"
        ref = v["sil"]["ref"].cpu().numpy() > 0.5
        win = None if v["sil"]["win"] is None else v["sil"]["win"].cpu().numpy() > 0.5
        draw_overlay(p, ref, v["_masks"], win, v.get("_pts"))
        overlays.append(str(p))
    for mode, view in (("fullbody", "front"), ("head", "front")):
        if mode in sidecars and view in sidecars[mode]["views"]:
            p = out / "overlays" / f"displacement_{mode}_{view}.png"
            draw_displacement(p, rd, Camera.from_sidecar(sidecars[mode], view), Vf_t, F, disp, disp.max())
            overlays.append(str(p))

    metrics = {}
    for v in views:
        b, f_ = before[v["name"]], after[v["name"]]
        metrics[v["name"]] = {"held_out": v["held_out"], "before": b, "after": f_,
                              "keypoints": len(v["kp"]["ids"]) if v.get("kp") else 0,
                              "iou_window": "face" if v["sil"]["win"] is not None else "full frame"}
    rel = Path(out_mesh).resolve()
    result = {
        "mesh": str(Path(a.mesh).resolve()), "fitted": str(rel), "gate": str(gate.resolve()),
        "config": c["config_path"], "renderer": {"name": rd.name, "licence": rd.licence},
        "front_axis": mesh.front_axis,
        "region": {**rinfo, "falloff_band_m": round(band, 4), "file": str(out / "region.json")},
        "parameterisation": {"method": "Large Steps, fixed vertices pinned in the solve",
                             "lambda_fine": round(a.lam, 2), "smooth_m": a.smooth, "median_edge_m": round(h, 5),
                             "supersample": a.ss, "weights": dict(WEIGHTS), "w_edge": a.w_edge,
                             "edge_tolerance": EDGE_TOL, "iterations": a.iters, "lr": a.lr},
        "views": {"train": [v["name"] for v in views if not v["held_out"]],
                  "held_out": next((v["name"] for v in views if v["held_out"]), None)},
        "camera_check": checks, "stages": stages, "metrics": metrics,
        "displacement": {"max_m": round(float(disp.max()), 5),
                         "max_pct_height": round(float(100 * disp.max() / TARGET_H), 3),
                         "mean_moved_m": round(float(disp[moved].mean()), 5) if moved.any() else 0.0,
                         "moved_welded_vertices": int(moved.sum()),
                         "outside_region": int((moved & ~sel).sum()), "frame": "normalised, 1.75 m tall"},
        "faces": mesh_checks(mesh.V0, V_fit, mesh.F, sel), "preserved": preserved, "overlays": overlays,
        "seconds": round(time.time() - t_start, 1), "notes": notes,
        "next": [f"gate.py run {c['config_path']} --stage STAGE --mesh {rel} --run RUN --prev {gate.resolve()}"
                 + f" --front-axis={mesh.front_axis} " + " ".join(target_masks),
                 "read the held-out view first: a fit that only improves its training views is overfitting"],
    }
    (out / "fit.json").write_text(json.dumps(result, indent=2))
    return result


# --------------------------------------------------------------------------- selftest

def cmd_selftest(a):
    """Known answer: scale the head about its centre (wider, taller, deeper), render
    that from four cameras, then fit the original back on three and hold one out."""
    t_start = time.time()
    out = Path(a.out)
    (out / "overlays").mkdir(parents=True, exist_ok=True)
    rd = renderer(a.renderer)
    glb = Glb(a.mesh)
    mesh = Mesh(glb, a.front_axis)
    V0n = mesh.V0
    W = H = a.res
    chin = TARGET_H * (1 - 1 / 7.5)
    cams = {"fullbody_front": solve_fullbody(V0n, W, H, 85.0, 0.5, (0.05 * H, 0.95 * H, W / 2)),
            "head_front": head_camera(V0n, W, H, 85.0, 0.0),
            "head_q_right": head_camera(V0n, W, H, 85.0, -45.0),
            "head_q_left": head_camera(V0n, W, H, 85.0, 45.0)}
    sel = V0n[:, 2] > chin - 0.04
    n = len(V0n)
    A, ei, ej = graph(mesh.F, n)
    L = (sp.diags(np.asarray(A.sum(1)).ravel()) - A).tocsr()
    wtrue, _ = falloff(V0n, ei, ej, sel, 0.5)
    ctr = V0n[sel].mean(0)
    Vt = V0n.copy()
    Vt[sel] += wtrue[:, None] * (V0n[sel] - ctr) * np.array(a.deform)
    V = torch.tensor(V0n, dtype=torch.float32, device=DEV)
    Vt_t = torch.tensor(Vt, dtype=torch.float32, device=DEV)
    F = torch.tensor(mesh.F, dtype=torch.int32, device=DEV)
    fsel = sel[mesh.F].any(1)
    rng = np.random.default_rng(0)
    views = []
    for name, cam in cams.items():
        with torch.no_grad():
            r = rd.raster(cam.project(Vt_t, a.ss), F, cam.H * a.ss, cam.W * a.ss)
            cov = tf.avg_pool2d((r.idx >= 0).float()[None, None], a.ss)[0, 0]
            idx1 = rd.raster(cam.project(Vt_t, 1), F, cam.H, cam.W).idx.cpu().numpy()
        ys, xs = np.nonzero((idx1 >= 0) & fsel[np.maximum(idx1, 0)])
        pick = rng.choice(len(ys), size=min(60, len(ys)), replace=False)
        faces = idx1[ys[pick], xs[pick]]
        vpt = cam.project(Vt_t, 1).cpu().numpy().astype(np.float64)
        bary = np.array([perspective_bary(vpt[mesh.F[f]], x, y) for f, x, y in zip(faces, xs[pick], ys[pick])])
        X = (Vt[mesh.F[faces]] * bary[..., None]).sum(1)
        tgt = cam.project(torch.tensor(X, dtype=torch.float32, device=DEV), 1)[:, :2]
        refm = (cov > 0.5).float()
        contour = (refm.cpu().numpy() > 0.5) & ~cv2.erode((refm.cpu().numpy() > 0.5).astype(np.uint8),
                                                         np.ones((3, 3), np.uint8)).astype(bool)
        mode = name.split("_", 1)[0]
        scale = float(H * 0.9) if mode == "fullbody" else 0.35 * H
        views.append({"name": name, "mode": mode, "cam": cam, "ss": a.ss, "weight": 1.0,
                      "held_out": name == "head_q_left",
                      "sil": {"ref": refm, "win": None, "norm": max(float(contour.sum()), 1.0) * scale},
                      "kp": {"ids": list(range(len(faces))), "face": torch.tensor(faces, device=DEV),
                             "bary": torch.tensor(bary, dtype=torch.float32, device=DEV), "target": tgt,
                             "w": torch.ones(len(faces), device=DEV), "align": False, "scale": scale}})
    lam, h = default_lambda(V0n, ei, ej, sel, a.smooth)
    a.lam = a.lam or lam
    wfall, band = falloff(V0n, ei, ej, sel, a.falloff)
    free_t = torch.tensor(np.flatnonzero(sel), device=DEV)
    before = {v["name"]: view_metrics(rd, v, V, F, free_t) for v in views}
    V_fit, stages = optimise(rd, mesh, views, sel, wfall, L, (ei, ej), a)
    Vf_t = torch.tensor(V_fit, dtype=torch.float32, device=DEV)
    after = {v["name"]: view_metrics(rd, v, Vf_t, F, free_t) for v in views}
    for v in views:
        ref = v["sil"]["ref"].cpu().numpy() > 0.5
        draw_overlay(out / "overlays" / f"selftest_{v['name']}.png", ref, v["_masks"], None, v.get("_pts"))
    e0 = np.linalg.norm(Vt - V0n, axis=1)[sel]
    e1 = np.linalg.norm(Vt - V_fit, axis=1)[sel]
    # per axis: x across the image, y the depth no front view sees, z up
    a0, a1 = np.abs(Vt - V0n)[sel].mean(0), np.abs(Vt - V_fit)[sel].mean(0)
    disp = np.linalg.norm(V_fit - V0n, axis=1)
    preserved = write_glb(glb, mesh, V_fit, disp > 0, out / f"{Path(a.mesh).stem}_selftest.glb")
    faces = mesh_checks(V0n, V_fit, mesh.F, sel)
    improved = {v["name"]: {"iou": after[v["name"]]["iou"] > before[v["name"]]["iou"],
                            "kp": after[v["name"]]["kp_px"] < before[v["name"]]["kp_px"]} for v in views}
    ok = (all(x["iou"] and x["kp"] for x in improved.values()) and faces["reversed_vs_base"] == 0
          and faces["folded"]["new"] == 0
          and preserved["bytes_changed_outside_positions_normals_tangents"] == 0)
    return {"ok": bool(ok), "mesh": a.mesh, "renderer": {"name": rd.name, "licence": rd.licence},
            "deform_scale_xyz": a.deform, "region_vertices": int(sel.sum()),
            "truth_displacement_m": {"mean": round(float(e0.mean()), 5), "max": round(float(e0.max()), 5)},
            "residual_to_truth_m": {"mean": round(float(e1.mean()), 5), "max": round(float(e1.max()), 5)},
            "recovered_fraction": round(float(1 - e1.mean() / max(e0.mean(), 1e-12)), 3),
            "recovered_by_axis": {ax: round(float(1 - a1[i] / max(a0[i], 1e-12)), 3)
                                  for i, ax in enumerate(("x_across", "y_depth", "z_up"))},
            "lambda_fine": round(a.lam, 2), "median_edge_m": round(h, 5), "falloff_band_m": round(band, 4),
            "stages": stages, "metrics": {v["name"]: {"held_out": v["held_out"], "before": before[v["name"]],
                                                     "after": after[v["name"]]} for v in views},
            "improved": improved, "faces": faces, "preserved": preserved,
            "seconds": round(time.time() - t_start, 1)}


# ---------------------------------------------------------------------------- convert

CONVERT_PY = r'''
import bpy, os, sys
src, dst = sys.argv[sys.argv.index("--") + 1:][:2]
ext = os.path.splitext(src)[1].lower()
if ext == ".blend":
    bpy.ops.wm.open_mainfile(filepath=src)
else:
    bpy.ops.wm.read_factory_settings(use_empty=True)
    if ext == ".fbx":
        bpy.ops.import_scene.fbx(filepath=src)
    elif ext == ".obj":
        bpy.ops.wm.obj_import(filepath=src)
    else:
        raise SystemExit("unsupported model type " + ext)
for o in bpy.context.scene.objects:
    if o.type == "ARMATURE":
        o.data.pose_position = "REST"
bpy.ops.export_scene.gltf(filepath=dst, export_format="GLB", export_yup=True, export_apply=False)
'''


def convert(src, dst, blender=None):
    import gate as gate_mod                    # its Blender finder knows the scoop and Program Files layouts
    bl = gate_mod.find_blender(blender)
    dst = Path(dst)
    dst.parent.mkdir(parents=True, exist_ok=True)
    script = dst.parent / "_fit_convert.py"
    script.write_text(CONVERT_PY)
    logf = dst.with_suffix(".convert.log")
    with open(logf, "w") as f:
        r = subprocess.run([bl, "-b", "--factory-startup", "-P", str(script), "--", str(Path(src).resolve()),
                            str(dst.resolve())], stdout=f, stderr=subprocess.STDOUT)
    script.unlink(missing_ok=True)
    if r.returncode or not dst.exists():
        raise SystemExit(f"Blender conversion failed; see {logf}")
    return {"glb": str(dst), "log": str(logf)}


# ------------------------------------------------------------------------------ main

def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    su = sub.add_parser("setup")
    su.add_argument("--renderer", choices=tuple(BACKENDS), default="drtk")
    cv = sub.add_parser("convert")
    cv.add_argument("model")
    cv.add_argument("out")
    cv.add_argument("--blender")
    for name in ("run", "region", "selftest"):
        p = sub.add_parser(name)
        if name != "selftest":
            p.add_argument("config")
            p.add_argument("--gate", required=True, help="the gate's stage folder for this mesh")
            p.add_argument("--region", required=True, help="face | SHOT=mask.png | vertex list file")
            p.add_argument("--grow", type=int, default=0, help="rings of vertices added around the region")
            p.add_argument("--blender")
        p.add_argument("--mesh", required=True)
        p.add_argument("--out", required=True)
        p.add_argument("--front-axis", choices=cfg.FRONT_AXES,
                       help="override the gate sidecar's front axis; write it as --front-axis=+X")
        p.add_argument("--renderer", choices=("drtk", "nvdiffrast"), default="drtk")
        p.add_argument("--ss", type=int, default=2, help="supersampling for silhouettes (default 2)")
        p.add_argument("--iters", type=int, default=300)
        p.add_argument("--lr", type=float, default=1e-3, help="AdamUniform step, metres of u per iteration")
        p.add_argument("--smooth", type=float, default=0.02,
                       help="Large Steps smoothing length in metres of the 1.75 m frame (sets lambda)")
        p.add_argument("--lam", type=float, default=None, help="Large Steps lambda; overrides --smooth")
        p.add_argument("--falloff", type=float, default=0.25, help="share of the region's depth the motion ramps over")
        p.add_argument("--w-edge", type=float, default=1.0, help="weight of the stretch hinge (edge strain past 15%%)")
        p.add_argument("--w-sil", type=float, default=WEIGHTS["sil"], help="silhouette term weight")
        p.add_argument("--w-kp", type=float, default=WEIGHTS["kp"], help="keypoint term weight")
        if name == "run":
            p.add_argument("--views", help="comma-separated view names to use (default: every reference view)")
            p.add_argument("--holdout", help="view to hold out (default: the last head view), or none")
            p.add_argument("--normals", action="store_true",
                           help="add a weak term toward DAViD normals estimated on each reference (MIT)")
            p.add_argument("--w-normal", type=float, default=WEIGHTS["normal"])
        if name == "selftest":
            p.add_argument("--res", type=int, default=1024)
            p.add_argument("--deform", type=float, nargs=3, default=(0.08, 0.04, 0.06),
                           help="known head scale change in x, y, z")
    a = ap.parse_args()
    if a.cmd == "selftest":
        a.front_axis = a.front_axis or "-Y"
    if a.cmd == "region":
        a.normals = False
    if a.cmd in ("run", "selftest"):
        WEIGHTS.update(sil=a.w_sil, kp=a.w_kp, normal=getattr(a, "w_normal", WEIGHTS["normal"]))
    with redirect_stdout(sys.stderr):
        if a.cmd == "setup":
            out = ensure(a.renderer)
        elif a.cmd == "convert":
            out = convert(a.model, a.out, a.blender)
        elif a.cmd == "region":
            out = cmd_region(a)
        elif a.cmd == "selftest":
            out = cmd_selftest(a)
        else:
            out = cmd_run(a)
    print(json.dumps(out, indent=2, default=str))


if __name__ == "__main__":
    main()
