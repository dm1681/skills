"""Mesh code shared by the offline CC5 helpers (numpy and scipy, no CC5 needed).

Conventions of the files these helpers read:
- CC5 bind OBJ (export_base step): centimetres, Y up, front +Z. Groups CC_Base_Body,
  CC_Base_Eye, CC_Base_Teeth, CC_Base_Tongue, CC_Base_EyeOcclusion, CC_Base_TearLine;
  eyelashes are material Std_Eyelash inside the body group; skin is split into UDIM
  materials (Std_Skin_Head, _Body, _Arm, _Leg) plus Std_Nails.
- GLB (usd_to_glb.py output, or a wrap written from it): metres, Y up, one row per
  (position, UV) corner, materials named <material>_cm.
OBJ vertices are matched to GLB rows by material and UV (u mod 1, v flipped), which is
exact for CC5 meshes; the frames never need to agree because every step that compares
them fits rotations or similarities locally.
"""
import json
import shutil
import struct
from pathlib import Path

import numpy as np
from scipy import sparse
from scipy.spatial import cKDTree

BODY, EYE, TEETH, TONGUE = "CC_Base_Body", "CC_Base_Eye", "CC_Base_Teeth", "CC_Base_Tongue"
HEAD_MAT, NAIL_MAT = "Std_Skin_Head", "Std_Nails"


def norm_mat(name):
    """Material name without Blender's .001 suffix or usd_to_glb's _cm suffix."""
    n = (name or "").strip()
    if len(n) > 4 and n[-4] == "." and n[-3:].isdigit():
        n = n[:-4]
    if n.endswith("_cm"):
        n = n[:-3]
    return n


# ------------------------------------------------------------------ OBJ

class Obj:
    """An OBJ kept line by line, so positions can be written back without touching the rest."""

    def __init__(self, path):
        self.path = Path(path)
        self.lines = self.path.read_text(encoding="utf-8", errors="replace").splitlines()
        V, VT, faces, fvt, fmat, fgrp, vline = [], [], [], [], [], [], []
        mat = grp = None
        for i, ln in enumerate(self.lines):
            if ln.startswith("v "):
                V.append([float(x) for x in ln.split()[1:4]])
                vline.append(i)
            elif ln.startswith("vt "):
                VT.append([float(x) for x in ln.split()[1:3]])
            elif ln.startswith("g "):
                grp = ln[2:].strip()
            elif ln.startswith("usemtl "):
                mat = ln.split(None, 1)[1].strip()
            elif ln.startswith("f "):
                vs, ts = [], []
                for tok in ln.split()[1:]:
                    p = tok.split("/")
                    a = int(p[0])
                    vs.append(a - 1 if a > 0 else len(V) + a)
                    if len(p) > 1 and p[1]:
                        b = int(p[1])
                        ts.append(b - 1 if b > 0 else len(VT) + b)
                    else:
                        ts.append(-1)
                faces.append(vs)
                fvt.append(ts)
                fmat.append(mat)
                fgrp.append(grp)
        self.V = np.asarray(V, float).reshape(-1, 3)
        self.VT = np.asarray(VT, float).reshape(-1, 2)
        self.faces, self.fvt, self.fmat, self.fgrp, self.vline = faces, fvt, fmat, fgrp, vline
        n = len(self.V)
        self.vgrp = np.full(n, "", dtype=object)
        for f, g in zip(faces, fgrp):
            self.vgrp[f] = g or ""
        self._matmask = {}

    def __len__(self):
        return len(self.V)

    def group(self, name):
        return np.flatnonzero(self.vgrp == name)

    def material_mask(self, name):
        """Vertices used by any face of this material (seam vertices count for both sides)."""
        if name not in self._matmask:
            m = np.zeros(len(self.V), bool)
            for f, fm in zip(self.faces, self.fmat):
                if fm == name:
                    m[f] = True
            self._matmask[name] = m
        return self._matmask[name]

    def edges(self, group=None):
        e = []
        for f, g in zip(self.faces, self.fgrp):
            if group is not None and g != group:
                continue
            for a in range(len(f)):
                e.append((f[a], f[(a + 1) % len(f)]))
        e = np.sort(np.asarray(e, np.int64).reshape(-1, 2), axis=1)
        return np.unique(e, axis=0)

    def boundary_vertices(self, group):
        e = []
        for f, g in zip(self.faces, self.fgrp):
            if g == group:
                for a in range(len(f)):
                    e.append(tuple(sorted((f[a], f[(a + 1) % len(f)]))))
        if not e:
            return np.zeros(0, np.int64)
        u, c = np.unique(np.asarray(e, np.int64), axis=0, return_counts=True)
        return np.unique(u[c == 1].ravel())

    def write(self, out_path, P, copy_mtl=True):
        """Write this OBJ with new vertex positions; copy the MTL beside it when there is one."""
        out_path = Path(out_path)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        P = np.asarray(P, float)
        assert P.shape == self.V.shape, (P.shape, self.V.shape)
        lines = list(self.lines)
        for k, i in enumerate(self.vline):
            lines[i] = "v %.6f %.6f %.6f" % tuple(P[k])
        mtl_src = None
        for i, ln in enumerate(lines):
            if ln.startswith("mtllib "):
                mtl_src = self.path.parent / ln.split(None, 1)[1].strip().replace("\\", "/").lstrip("./")
                if copy_mtl and mtl_src.exists():
                    lines[i] = "mtllib ./" + out_path.with_suffix(".mtl").name
                break
        out_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        if copy_mtl and mtl_src is not None and mtl_src.exists() and mtl_src.resolve() != out_path.with_suffix(".mtl").resolve():
            shutil.copyfile(mtl_src, out_path.with_suffix(".mtl"))
        return out_path


# ------------------------------------------------------------------ GLB

_COMP = {5120: np.int8, 5121: np.uint8, 5122: np.int16, 5123: np.uint16, 5125: np.uint32, 5126: np.float32}
_NCOMP = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4, "MAT4": 16}


def _quat_mat(q):
    x, y, z, w = q
    return np.array([[1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
                     [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
                     [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)]])


class Glb:
    """World-space triangle rows of a GLB: P (rows, 3), UV (rows, 2; NaN where missing),
    F (faces, 3), row material names (normalised), and per-primitive ranges."""

    def __init__(self, path, xform=None):
        data = Path(path).read_bytes()
        magic, _, length = struct.unpack_from("<4sII", data, 0)
        if magic != b"glTF":
            raise ValueError("%s is not a binary glTF" % path)
        off, self.js, self.bin = 12, None, b""
        while off < length:
            clen, ctype = struct.unpack_from("<II", data, off)
            off += 8
            chunk = data[off:off + clen]
            off += clen
            if ctype == 0x4E4F534A:
                self.js = json.loads(chunk.decode("utf-8"))
            elif ctype == 0x004E4942:
                self.bin = chunk
        js = self.js
        mats = [m.get("name", "") for m in js.get("materials", [])]
        P, UV, F, rmat, self.prims = [], [], [], [], []
        v0 = f0 = 0
        for node_i, M in self._world_matrices():
            node = js["nodes"][node_i]
            mesh = js["meshes"][node["mesh"]]
            for pi, prim in enumerate(mesh["primitives"]):
                if prim.get("mode", 4) != 4:
                    continue
                pos = self._accessor(prim["attributes"]["POSITION"]).astype(float)
                pos = pos @ M[:3, :3].T + M[:3, 3]
                nv = len(pos)
                if "TEXCOORD_0" in prim["attributes"]:
                    uv = self._accessor(prim["attributes"]["TEXCOORD_0"]).astype(float)
                else:
                    uv = np.full((nv, 2), np.nan)
                idx = (self._accessor(prim["indices"]).reshape(-1, 3).astype(np.int64) if "indices" in prim
                       else np.arange(nv).reshape(-1, 3))
                mname = mats[prim["material"]] if "material" in prim and prim["material"] < len(mats) else ""
                P.append(pos)
                UV.append(uv)
                F.append(idx + v0)
                rmat += [norm_mat(mname)] * nv
                self.prims.append({"node": node.get("name", ""), "mesh": mesh.get("name", ""), "prim": pi,
                                   "material": mname, "v0": v0, "nv": nv, "f0": f0, "nf": len(idx)})
                v0 += nv
                f0 += len(idx)
        self.P = np.concatenate(P) if P else np.zeros((0, 3))
        self.UV = np.concatenate(UV) if UV else np.zeros((0, 2))
        self.F = np.concatenate(F) if F else np.zeros((0, 3), np.int64)
        self.row_mat = np.asarray(rmat, dtype=object)
        if xform is not None:
            X = load_xform(xform)
            self.P = self.P @ X[:3, :3].T + X[:3, 3]

    def _accessor(self, i):
        a = self.js["accessors"][i]
        bv = self.js["bufferViews"][a["bufferView"]]
        dt = np.dtype(_COMP[a["componentType"]])
        nc = _NCOMP[a["type"]]
        stride = bv.get("byteStride") or dt.itemsize * nc
        start = bv.get("byteOffset", 0) + a.get("byteOffset", 0)
        arr = np.ndarray((a["count"], nc), dtype=dt, buffer=self.bin, offset=start,
                         strides=(stride, dt.itemsize)).copy()
        if a.get("normalized") and dt.kind in "iu":
            arr = arr.astype(float) / np.iinfo(dt).max
        return arr

    def _world_matrices(self):
        js = self.js
        nodes = js.get("nodes", [])

        def local(n):
            if "matrix" in n:
                return np.asarray(n["matrix"], float).reshape(4, 4).T
            M = np.eye(4)
            M[:3, :3] = _quat_mat(n.get("rotation", [0, 0, 0, 1])) * np.asarray(n.get("scale", [1, 1, 1]), float)
            M[:3, 3] = n.get("translation", [0, 0, 0])
            return M

        scene = js.get("scenes", [{}])[js.get("scene", 0)] if js.get("scenes") else {"nodes": list(range(len(nodes)))}
        out, stack = [], [(i, np.eye(4)) for i in scene.get("nodes", [])]
        while stack:
            i, parent = stack.pop()
            W = parent @ local(nodes[i])
            if "mesh" in nodes[i]:
                out.append((i, W))
            stack += [(c, W) for c in nodes[i].get("children", [])]
        return sorted(out, key=lambda t: t[0])

    def rows_of_mesh(self, name_part):
        return np.concatenate([np.arange(p["v0"], p["v0"] + p["nv"]) for p in self.prims
                               if name_part in p["mesh"] or name_part in p["node"]] or [np.zeros(0, np.int64)])


def load_xform(x):
    """4x4 matrix from an .npy, a JSON file (nested list or {"matrix": ...}) or a nested list."""
    if isinstance(x, (str, Path)):
        p = Path(x)
        if p.suffix == ".npy":
            M = np.load(p)
        else:
            d = json.loads(p.read_text(encoding="utf-8"))
            M = np.asarray(d["matrix"] if isinstance(d, dict) else d, float)
    else:
        M = np.asarray(x, float)
    if M.shape == (3, 4):
        M = np.vstack([M, [0, 0, 0, 1]])
    assert M.shape == (4, 4), M.shape
    return M


def write_glb(path, prims):
    """Minimal GLB writer: prims = [{"name", "material", "P" (n,3), "UV" (n,2) or None, "F" (m,3)}]."""
    js = {"asset": {"version": "2.0", "generator": "cc5mesh"}, "scene": 0, "scenes": [{"nodes": []}],
          "nodes": [], "meshes": [], "materials": [], "accessors": [], "bufferViews": [], "buffers": []}
    blob = bytearray()
    mat_idx = {}

    def add(arr, ctype, typ, target):
        arr = np.ascontiguousarray(arr)
        while len(blob) % 4:
            blob.append(0)
        js["bufferViews"].append({"buffer": 0, "byteOffset": len(blob), "byteLength": arr.nbytes, "target": target})
        blob.extend(arr.tobytes())
        acc = {"bufferView": len(js["bufferViews"]) - 1, "componentType": ctype, "count": len(arr), "type": typ}
        if typ == "VEC3":
            acc["min"], acc["max"] = arr.min(0).tolist(), arr.max(0).tolist()
        js["accessors"].append(acc)
        return len(js["accessors"]) - 1

    for pr in prims:
        m = pr.get("material", "")
        if m not in mat_idx:
            mat_idx[m] = len(js["materials"])
            js["materials"].append({"name": m})
        attrs = {"POSITION": add(np.asarray(pr["P"], np.float32), 5126, "VEC3", 34962)}
        if pr.get("UV") is not None:
            attrs["TEXCOORD_0"] = add(np.asarray(pr["UV"], np.float32), 5126, "VEC2", 34962)
        ind = add(np.asarray(pr["F"], np.uint32).ravel(), 5125, "SCALAR", 34963)
        js["meshes"].append({"name": pr.get("name", m), "primitives": [{"attributes": attrs, "indices": ind,
                                                                      "material": mat_idx[m], "mode": 4}]})
        js["nodes"].append({"name": pr.get("name", m), "mesh": len(js["meshes"]) - 1})
        js["scenes"][0]["nodes"].append(len(js["nodes"]) - 1)
    while len(blob) % 4:
        blob.append(0)
    js["buffers"].append({"byteLength": len(blob)})
    jb = json.dumps(js).encode("utf-8")
    jb += b" " * ((4 - len(jb) % 4) % 4)
    out = struct.pack("<4sII", b"glTF", 2, 12 + 8 + len(jb) + 8 + len(blob))
    out += struct.pack("<II", len(jb), 0x4E4F534A) + jb + struct.pack("<II", len(blob), 0x004E4942) + bytes(blob)
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_bytes(out)
    return path


# ------------------------------------------------------------------ matching

def match_rows(obj, glb, tol=2e-4):
    """OBJ vertex -> GLB row by (material, UV). Returns (v2row, stats); -1 where no row matched.
    The v flip is chosen by which convention matches better."""
    cv, ct, cm = [], [], []
    for f, t, m in zip(obj.faces, obj.fvt, obj.fmat):
        cv += f
        ct += t
        cm += [norm_mat(m)] * len(f)
    cv, ct, cm = np.asarray(cv), np.asarray(ct), np.asarray(cm, dtype=object)
    has_t = ct >= 0
    uv_g = glb.UV.copy()
    uv_g[:, 0] = np.mod(uv_g[:, 0], 1.0)
    trees = {}
    for m in set(cm.tolist()):
        rows = np.flatnonzero((glb.row_mat == m) & np.isfinite(uv_g).all(1))
        if len(rows):
            trees[m] = (cKDTree(uv_g[rows]), rows)

    def query(flip, sel):
        d = np.full(len(sel), np.inf)
        r = np.full(len(sel), -1)
        for m, (tree, rows) in trees.items():
            k = np.flatnonzero(cm[sel] == m)
            if not len(k):
                continue
            q = obj.VT[ct[sel][k]].copy()
            q[:, 0] = np.mod(q[:, 0], 1.0)
            if flip:
                q[:, 1] = 1.0 - q[:, 1]
            dd, jj = tree.query(q)
            d[k], r[k] = dd, rows[jj]
        return d, r

    sel = np.flatnonzero(has_t)
    probe = sel[np.linspace(0, len(sel) - 1, min(3000, len(sel))).astype(int)] if len(sel) else sel
    flip = bool(np.median(query(True, probe)[0]) <= np.median(query(False, probe)[0])) if len(probe) else True
    d, r = query(flip, sel)
    good = d < tol
    v2row = -np.ones(len(obj.V), np.int64)
    v2row[cv[sel][good]] = r[good]
    # consistency: every matched corner of a vertex should land on the same position
    dev = np.linalg.norm(glb.P[r[good]] - glb.P[v2row[cv[sel][good]]], axis=1)
    bad = np.unique(cv[sel][good][dev > 1e-4])
    missing = sorted(set(cm.tolist()) - set(trees))
    stats = {"verts": len(obj.V), "matched": int((v2row >= 0).sum()), "corner_misses": int((~good).sum()),
             "v_flipped": flip, "inconsistent_verts": int(len(bad)), "materials_missing_in_glb": missing,
             "uv_dist_p50_p99": [float(np.median(d[np.isfinite(d)])) if np.isfinite(d).any() else None,
                                 float(np.percentile(d[np.isfinite(d)], 99)) if np.isfinite(d).any() else None]}
    if len(bad):
        v2row[bad] = -1          # overlapping UVs: do not trust these
    return v2row, stats


def unit_scale(obj, P_rows, v2row):
    """OBJ units per GLB unit, from the length ratio of matched edges (stable under posing)."""
    e = obj.edges()
    ok = (v2row[e[:, 0]] >= 0) & (v2row[e[:, 1]] >= 0)
    e = e[ok]
    lb = np.linalg.norm(obj.V[e[:, 0]] - obj.V[e[:, 1]], axis=1)
    lp = np.linalg.norm(P_rows[v2row[e[:, 0]]] - P_rows[v2row[e[:, 1]]], axis=1)
    k = lp > 1e-9
    return float(np.median(lb[k] / lp[k]))


# ------------------------------------------------------------------ rotations, similarities

def two_ring_pairs(n, edges):
    i, j = edges[:, 0], edges[:, 1]
    A = sparse.csr_matrix((np.ones(2 * len(i)), (np.r_[i, j], np.r_[j, i])), shape=(n, n))
    A2 = (A + A @ A).tocoo()
    m = A2.row != A2.col
    return A2.row[m].astype(np.int64), A2.col[m].astype(np.int64)


def ring_rotations(Vb, Vp, pairs, valid):
    """Per-vertex rotation R with (posed - posed_i) ~ R (bind - bind_i) over its two-ring
    (Kabsch). Returns (R (n,3,3), ok mask, angle degrees)."""
    i, j = pairs
    m = valid[i] & valid[j]
    i, j = i[m], j[m]
    eb = Vb[j] - Vb[i]
    ep = Vp[j] - Vp[i]
    n = len(Vb)
    H = np.zeros((n, 3, 3))
    np.add.at(H, i, eb[:, :, None] * ep[:, None, :])
    cnt = np.bincount(i, minlength=n)
    ok = valid & (cnt >= 3)
    R = np.repeat(np.eye(3)[None], n, axis=0)
    U, S, Vt = np.linalg.svd(H[ok])
    D = np.ones((ok.sum(), 3))
    D[:, 2] = np.sign(np.linalg.det(np.transpose(Vt, (0, 2, 1)) @ np.transpose(U, (0, 2, 1))))
    R[ok] = np.transpose(Vt, (0, 2, 1)) @ (D[:, :, None] * np.transpose(U, (0, 2, 1)))
    ang = np.degrees(np.arccos(np.clip((np.trace(R, axis1=1, axis2=2) - 1) / 2, -1, 1)))
    return R, ok, ang


def similarity(A, B):
    """(s, R, t) with B ~ s R A + t (Umeyama)."""
    ma, mb = A.mean(0), B.mean(0)
    U, S, Vt = np.linalg.svd((A - ma).T @ (B - mb))
    D = np.diag([1, 1, np.sign(np.linalg.det(Vt.T @ U.T))])
    R = Vt.T @ D @ U.T
    s = float((S * np.diag(D)).sum() / max(((A - ma) ** 2).sum(), 1e-12))
    return s, R, mb - s * R @ ma


def follow(P_from, P_to, anchors, part, mode, clamp=(0.85, 1.15)):
    """Move `part` rigidly with its anchors. mode "ts": translation and uniform scale, no
    rotation (eyes: a rotated eyeball looks up or down); "sim": full similarity (teeth, tongue)."""
    a0, a1 = P_from[anchors], P_to[anchors]
    if mode == "ts":
        m0, m1 = a0.mean(0), a1.mean(0)
        s = float(np.sqrt(((a1 - m1) ** 2).sum(1).mean() / max(((a0 - m0) ** 2).sum(1).mean(), 1e-12)))
        s_c = float(np.clip(s, *clamp))
        return m1 + s_c * (P_from[part] - m0), {"mode": "ts", "scale": round(s_c, 4), "scale_raw": round(s, 4),
                                                "translate": np.round(m1 - m0, 3).tolist(), "anchors": int(len(anchors))}
    s, R, t = similarity(a0, a1)
    s_c = float(np.clip(s, *clamp))
    c0 = a0.mean(0)
    new = (s_c * (P_from[part] - c0)) @ R.T + (s * R @ c0 + t)
    ang = float(np.degrees(np.arccos(np.clip((np.trace(R) - 1) / 2, -1, 1))))
    return new, {"mode": "sim", "scale": round(s_c, 4), "scale_raw": round(s, 4), "rotate_deg": round(ang, 2),
                 "translate": np.round((s * R @ c0 + t) - c0, 3).tolist(), "anchors": int(len(anchors))}


# ------------------------------------------------------------------ body frame and parts

class Frame:
    """Up, forward and lateral axes of a standing CC5 bind OBJ, and its height (OBJ units)."""

    def __init__(self, obj):
        V = obj.V
        head = obj.material_mask(HEAD_MAT)
        body = obj.vgrp == BODY
        ext = np.ptp(V[body] if body.any() else V, axis=0)
        ax = 1 if ext[1] >= 0.8 * ext.max() else int(np.argmax(ext))   # CC5 OBJs are exported Y up
        up = np.zeros(3)
        up[ax] = 1.0
        if head.any() and (V[head] @ up).mean() < (V[body] @ up).mean():
            up = -up
        self.up = up
        self.height = float(ext[ax])
        self.k = self.height / 170.0                    # thresholds below are for a 170 cm adult
        self.head_c = V[head].mean(0) if head.any() else V.mean(0)
        eyes = obj.group(EYE)
        if len(eyes):
            f = V[eyes].mean(0) - self.head_c
            f -= (f @ up) * up
            fwd = f / max(np.linalg.norm(f), 1e-9)
        else:
            fwd = np.array([0.0, 0.0, 1.0])
        self.fwd = fwd
        self.lat = np.cross(up, fwd)
        self.mid = float((V[body] @ self.lat).mean()) if body.any() else 0.0
        self.floor = float((V @ up).min())

    def side(self, P):
        return np.sign(P @ self.lat - self.mid)


def eye_rigs(obj, fr, lid_pad=0.25, duct_reach=1.0, duct_rings=2):
    """Per eye: eyeball vertices, the lid-ring anchors (head skin hugging the eyeball's front)
    and the tear-duct openings plus rings, which ride with the eyeball."""
    V = obj.V
    eyes = obj.group(EYE)
    head_v = np.flatnonzero(obj.material_mask(HEAD_MAT))
    out = []
    if not len(eyes):
        return out
    bnd = obj.boundary_vertices(BODY)
    nb = None
    for side in (-1, 1):
        ev = eyes[fr.side(V[eyes]) == side]
        if not len(ev):
            continue
        c = V[ev].mean(0)
        r = float(np.linalg.norm(V[ev] - c, axis=1).max())
        rel = V[head_v] - c
        lid = head_v[(np.linalg.norm(rel, axis=1) < r + lid_pad * fr.k) & (rel @ fr.fwd > 0.3 * r)]
        duct = set(bnd[np.linalg.norm(V[bnd] - c, axis=1) < r + duct_reach * fr.k].tolist()) if len(bnd) else set()
        if duct:
            if nb is None:
                nb = [set() for _ in range(len(V))]
                for a, b in obj.edges(BODY):
                    nb[a].add(b)
                    nb[b].add(a)
            for _ in range(duct_rings):
                for q in list(duct):
                    duct |= nb[q]
        out.append({"side": "L" if side > 0 else "R", "eye": ev, "lid": lid,
                    "duct": np.array(sorted(duct), np.int64), "center": c, "radius": r})
    return out


def mouth_rigs(obj, fr, radius=5.0):
    """Teeth and tongue, each anchored to the head skin within `radius` (cm at 170 cm) of it."""
    V = obj.V
    head_v = np.flatnonzero(obj.material_mask(HEAD_MAT))
    out = []
    for g in (TEETH, TONGUE):
        part = obj.group(g)
        if not len(part) or not len(head_v):
            continue
        c = V[part].mean(0)
        anc = head_v[np.linalg.norm(V[head_v] - c, axis=1) < radius * fr.k]
        if len(anc) >= 4:
            out.append({"group": g, "part": part, "anchors": anc})
    return out


def extremity_bands(obj, fr, hands=(11.0, 14.0), feet=(13.0, 16.0)):
    """Hands and feet regions measured from the nails: (region, weights) where weight 1 moves
    with the wrist or ankle band and 0 keeps the vertex's own motion."""
    V = obj.V
    nails = np.flatnonzero(obj.material_mask(NAIL_MAT))
    body = obj.vgrp == BODY
    out = []
    if not len(nails):
        return out
    hgt = V @ fr.up - fr.floor
    for part, sel, (r_in, r_out) in (("hand", hgt[nails] > 0.235 * fr.height, hands),
                                     ("foot", hgt[nails] <= 0.235 * fr.height, feet)):
        for side in (-1, 1):
            nn = nails[sel & (fr.side(V[nails]) == side)]
            if not len(nn):
                continue
            d, _ = cKDTree(V[nn]).query(V)
            r_in_k, r_out_k = r_in * fr.k, r_out * fr.k
            region = body & (d < r_out_k) & (fr.side(V) == side)
            band = region & (d >= r_in_k)
            if band.sum() < 5:
                continue
            w = np.clip((r_out_k - d) / (r_out_k - r_in_k), 0, 1)
            out.append({"part": part, "side": "L" if side > 0 else "R", "region": np.flatnonzero(region),
                        "band": np.flatnonzero(band), "w": w})
    return out


def pct(x, q=(50, 90, 99, 100)):
    x = np.asarray(x, float)
    x = x[np.isfinite(x)]
    return [round(float(v), 3) for v in np.percentile(x, q)] if len(x) else None
