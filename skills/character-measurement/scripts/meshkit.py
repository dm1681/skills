"""GLB geometry access for shape-edit harnesses (numpy only).

Reads every mesh primitive's positions, normals, UVs and indices into flat arrays,
converts between glTF world space and the measurement rig's frame (the exact
normalisation render_character.py applies: Blender axes, facing -Y, 1.75 m tall,
feet on z=0, centred), and writes edited positions and normals back INTO the
original buffers. Topology, UVs, materials and images are never re-encoded, so
every byte outside the edited accessors stays identical.

All rig-frame distances are in metres on the 1.75 m character; multiply by 1000
for "character millimetres", the unit the pass lines use.
"""
import hashlib
import json
import struct

import numpy as np

CT = {5120: np.int8, 5121: np.uint8, 5122: np.int16, 5123: np.uint16, 5125: np.uint32, 5126: np.float32}
NC = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4, "MAT4": 16}
TARGET_H = 1.75
FRONT_ROT = {"-Y": 0.0, "+X": -90.0, "-X": 90.0, "+Y": 180.0}


# ------------------------------------------------------------------------------- GLB

def _node_matrix(n):
    if "matrix" in n:
        return np.array(n["matrix"], dtype=np.float64).reshape(4, 4).T
    t = np.array(n.get("translation", [0, 0, 0]), dtype=np.float64)
    x, y, z, w = n.get("rotation", [0, 0, 0, 1])
    R = np.array([[1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
                  [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
                  [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)]])
    s = np.array(n.get("scale", [1, 1, 1]), dtype=np.float64)
    M = np.eye(4)
    M[:3, :3] = R * s
    M[:3, 3] = t
    return M


class GLB:
    """A GLB whose primitives are exposed as one concatenated mesh.

    P (world positions, float64), N (normals), UV, F (faces, global rows) and the
    per-primitive layout in `prims`. Edits go through set_positions/set_normals and
    land in the original float32 buffers; save() writes the file back."""

    def __init__(self, path):
        data = open(path, "rb").read()
        magic, _, _ = struct.unpack_from("<III", data, 0)
        if magic != 0x46546C67:
            raise ValueError(f"{path}: not a GLB")
        clen, _ = struct.unpack_from("<II", data, 12)
        self.js = json.loads(data[20:20 + clen])
        off = 20 + clen
        blen, _ = struct.unpack_from("<II", data, off)
        self.bin = bytearray(data[off + 8: off + 8 + blen])
        self.path = path
        self._layout()

    def view(self, acc_idx):
        """A writable numpy view of an accessor inside the BIN buffer (handles stride)."""
        a = self.js["accessors"][acc_idx]
        bv = self.js["bufferViews"][a["bufferView"]]
        dt = np.dtype(CT[a["componentType"]])
        n = NC[a["type"]]
        start = bv.get("byteOffset", 0) + a.get("byteOffset", 0)
        stride = bv.get("byteStride") or dt.itemsize * n
        base = np.frombuffer(self.bin, dtype=np.uint8)
        return np.ndarray(shape=(a["count"], n), dtype=dt, buffer=base, offset=start,
                          strides=(stride, dt.itemsize))

    def _layout(self):
        js = self.js
        parents = {}
        for i, n in enumerate(js.get("nodes", [])):
            for c in n.get("children", []):
                parents[c] = i

        def world(i):
            M = _node_matrix(js["nodes"][i])
            while i in parents:
                i = parents[i]
                M = _node_matrix(js["nodes"][i]) @ M
            return M

        mesh_node = {}
        for i, n in enumerate(js.get("nodes", [])):
            if "mesh" in n and n["mesh"] not in mesh_node:
                mesh_node[n["mesh"]] = world(i)
        self.prims, P, N, UV, F = [], [], [], [], []
        v0 = f0 = 0
        for mi, m in enumerate(js["meshes"]):
            M = mesh_node.get(mi, np.eye(4))
            for pi, p in enumerate(m["primitives"]):
                if p.get("mode", 4) != 4:
                    continue
                at = p["attributes"]
                pos = self.view(at["POSITION"]).astype(np.float64)
                nv = len(pos)
                P.append(pos @ M[:3, :3].T + M[:3, 3])
                nrm_m = np.linalg.inv(M[:3, :3]).T
                if "NORMAL" in at:
                    nn = self.view(at["NORMAL"]).astype(np.float64) @ nrm_m.T
                    N.append(nn / np.maximum(np.linalg.norm(nn, axis=1, keepdims=True), 1e-12))
                else:
                    N.append(np.zeros((nv, 3)))
                UV.append(self.view(at["TEXCOORD_0"]).astype(np.float64) if "TEXCOORD_0" in at
                          else np.zeros((nv, 2)))
                idx = (self.view(p["indices"]).reshape(-1).astype(np.int64) if "indices" in p
                       else np.arange(nv, dtype=np.int64))
                faces = idx.reshape(-1, 3) + v0
                F.append(faces)
                self.prims.append({"mesh": mi, "prim": pi, "matrix": M, "pos": at["POSITION"],
                                   "nrm": at.get("NORMAL"), "v0": v0, "nv": nv,
                                   "f0": f0, "nf": len(faces)})
                v0 += nv
                f0 += len(faces)
        self.P, self.N, self.UV = np.concatenate(P), np.concatenate(N), np.concatenate(UV)
        self.F = np.concatenate(F)

    def set_positions(self, P_world, rows=None):
        """Write world-space positions (all rows, or only `rows`) into the buffers."""
        rows = np.arange(len(self.P)) if rows is None else np.asarray(rows)
        self.P[rows] = P_world if len(P_world) == len(rows) else P_world[rows]
        for pr in self.prims:
            sel = rows[(rows >= pr["v0"]) & (rows < pr["v0"] + pr["nv"])]
            if not len(sel):
                continue
            Minv = np.linalg.inv(pr["matrix"])
            local = self.P[sel] @ Minv[:3, :3].T + Minv[:3, 3]
            self.view(pr["pos"])[sel - pr["v0"]] = local.astype(np.float32)
            acc = self.js["accessors"][pr["pos"]]
            allp = self.view(pr["pos"])
            acc["min"] = [float(v) for v in allp.min(0)]
            acc["max"] = [float(v) for v in allp.max(0)]

    def set_normals(self, N_world, rows):
        rows = np.asarray(rows)
        self.N[rows] = N_world if len(N_world) == len(rows) else N_world[rows]
        for pr in self.prims:
            if pr["nrm"] is None:
                continue
            sel = rows[(rows >= pr["v0"]) & (rows < pr["v0"] + pr["nv"])]
            if not len(sel):
                continue
            # normals transform with the inverse-transpose; back to local is the transpose
            local = self.N[sel] @ pr["matrix"][:3, :3]
            local /= np.maximum(np.linalg.norm(local, axis=1, keepdims=True), 1e-12)
            self.view(pr["nrm"])[sel - pr["v0"]] = local.astype(np.float32)

    # ------------------------------------------------- structural edits (patches)
    # A patch rewrites one index accessor and appends a primitive, a material and
    # images. Replaced and added buffer views are kept aside and the BIN chunk is
    # rebuilt on save, view by view in the original order, so every untouched
    # view's bytes (vertex data, images) are copied unchanged.

    def view_bytes(self, bv_idx):
        if bv_idx in getattr(self, "_views_new", {}):
            return self._views_new[bv_idx]
        bv = self.js["bufferViews"][bv_idx]
        o = bv.get("byteOffset", 0)
        return bytes(self.bin[o:o + bv["byteLength"]])

    def image_bytes(self, img_idx):
        return self.view_bytes(self.js["images"][img_idx]["bufferView"])

    def _views(self):
        if not hasattr(self, "_views_new"):
            self._views_new = {}
        return self._views_new

    def add_view(self, data, target=None):
        js = self.js
        bv = {"buffer": 0, "byteOffset": 0, "byteLength": len(data)}
        if target:
            bv["target"] = target
        js["bufferViews"].append(bv)
        i = len(js["bufferViews"]) - 1
        self._views()[i] = bytes(data)
        return i

    def add_accessor(self, arr, target=None, minmax=False):
        """Append an accessor holding `arr` (float32 VECn or uint16/uint32 SCALAR)."""
        arr = np.ascontiguousarray(arr)
        ct = {np.dtype(np.float32): 5126, np.dtype(np.uint32): 5125, np.dtype(np.uint16): 5123,
              np.dtype(np.uint8): 5121}[arr.dtype]
        n = 1 if arr.ndim == 1 else arr.shape[1]
        acc = {"bufferView": self.add_view(arr.tobytes(), target), "byteOffset": 0, "componentType": ct,
               "count": int(arr.shape[0]), "type": {1: "SCALAR", 2: "VEC2", 3: "VEC3", 4: "VEC4"}[n]}
        if minmax:
            a2 = arr.reshape(len(arr), -1)
            acc["min"] = [float(v) for v in a2.min(0)]
            acc["max"] = [float(v) for v in a2.max(0)]
        self.js["accessors"].append(acc)
        return len(self.js["accessors"]) - 1

    def set_indices(self, prim_entry, local_idx):
        """Replace a primitive's index data (faces deleted), keeping its component
        type. The old view is rewritten when no other accessor shares it, else a
        new view is added."""
        p = self.js["meshes"][prim_entry["mesh"]]["primitives"][prim_entry["prim"]]
        acc = self.js["accessors"][p["indices"]]
        dt = CT[acc["componentType"]]
        data = np.ascontiguousarray(np.asarray(local_idx).reshape(-1).astype(dt)).tobytes()
        shared = sum(1 for a in self.js["accessors"] if a.get("bufferView") == acc["bufferView"]) > 1
        if shared or acc.get("byteOffset", 0) or self.js["bufferViews"][acc["bufferView"]].get("byteStride"):
            acc["bufferView"] = self.add_view(data, 34963)
            acc["byteOffset"] = 0
        else:
            self._views()[acc["bufferView"]] = data
            self.js["bufferViews"][acc["bufferView"]]["byteLength"] = len(data)
        acc["count"] = int(len(data) // np.dtype(dt).itemsize)

    def drop_primitives(self, prim_entries):
        """Remove primitives (prims entries) from their meshes, e.g. ones a patch
        emptied. Their accessors stay in the file untouched; prims is stale after."""
        by_mesh = {}
        for pe in prim_entries:
            by_mesh.setdefault(pe["mesh"], []).append(pe["prim"])
        for m, idx in by_mesh.items():
            prims = self.js["meshes"][m]["primitives"]
            for i in sorted(idx, reverse=True):
                prims.pop(i)

    def add_image(self, data, mime, name=None):
        im = {"bufferView": self.add_view(data), "mimeType": mime}
        if name:
            im["name"] = name
        self.js.setdefault("images", []).append(im)
        return len(self.js["images"]) - 1

    def save(self, path):
        if getattr(self, "_views_new", None):
            out = bytearray()
            for i, bv in enumerate(self.js["bufferViews"]):
                if bv.get("buffer", 0) != 0:
                    raise ValueError("external buffers are not supported")
                data = self.view_bytes(i)
                out += b"\0" * (-len(out) % 4)
                bv["byteOffset"] = len(out)
                bv["byteLength"] = len(data)
                out += data
            self.js["buffers"][0]["byteLength"] = len(out)
            self.bin = out
            self._views_new = {}
        jb = json.dumps(self.js, separators=(",", ":")).encode("utf-8")
        jb += b" " * (-len(jb) % 4)
        binb = bytes(self.bin) + b"\0" * (-len(self.bin) % 4)
        with open(path, "wb") as f:
            f.write(struct.pack("<III", 0x46546C67, 2, 12 + 8 + len(jb) + 8 + len(binb)))
            f.write(struct.pack("<II", len(jb), 0x4E4F534A))
            f.write(jb)
            f.write(struct.pack("<II", len(binb), 0x004E4942))
            f.write(binb)

    def digest_except_geometry(self):
        """SHA-256 of everything but POSITION/NORMAL data: indices, UVs, images,
        materials. Equal digests mean a vertex-only edit touched nothing else."""
        skip = []
        for pr in self.prims:
            for acc in (pr["pos"], pr["nrm"]):
                if acc is None:
                    continue
                a = self.js["accessors"][acc]
                bv = self.js["bufferViews"][a["bufferView"]]
                skip.append((bv.get("byteOffset", 0), bv.get("byteOffset", 0) + bv["byteLength"]))
        h = hashlib.sha256()
        pos = 0
        for s, e in sorted(skip):
            h.update(self.bin[pos:s])
            pos = max(pos, e)
        h.update(self.bin[pos:])
        js = json.loads(json.dumps(self.js))
        for pr in self.prims:              # POSITION min/max legitimately change
            js["accessors"][pr["pos"]].pop("min", None)
            js["accessors"][pr["pos"]].pop("max", None)
        h.update(json.dumps(js, sort_keys=True).encode())
        return h.hexdigest()


# ----------------------------------------------------------------------------- frame

class Frame:
    """glTF world space <-> the rig frame of render_character.py (normalise())."""

    def __init__(self, P_world, front_axis="-Y"):
        a = np.radians(FRONT_ROT[front_axis])
        self.R = np.array([[np.cos(a), -np.sin(a), 0], [np.sin(a), np.cos(a), 0], [0, 0, 1]])
        V1 = self._blender(P_world) @ self.R.T
        self.s = TARGET_H / (V1[:, 2].max() - V1[:, 2].min())
        V2 = V1 * self.s
        self.t = np.array([-(V2[:, 0].min() + V2[:, 0].max()) / 2,
                           -(V2[:, 1].min() + V2[:, 1].max()) / 2, -V2[:, 2].min()])

    @staticmethod
    def _blender(p):
        return np.c_[p[:, 0], -p[:, 2], p[:, 1]]

    def to_rig(self, p):
        return (self._blender(p) @ self.R.T) * self.s + self.t

    def from_rig(self, v):
        b = ((v - self.t) / self.s) @ self.R
        return np.c_[b[:, 0], b[:, 2], -b[:, 1]]

    def vec_to_rig(self, n):
        return self._blender(n) @ self.R.T

    def vec_from_rig(self, n):
        b = n @ self.R
        return np.c_[b[:, 0], b[:, 2], -b[:, 1]]


# -------------------------------------------------------------------------- geometry

def face_normals(V, F):
    c = np.cross(V[F[:, 1]] - V[F[:, 0]], V[F[:, 2]] - V[F[:, 0]])
    a = np.linalg.norm(c, axis=1)
    return c / np.maximum(a, 1e-20)[:, None], 0.5 * a


def vertex_normals(V, F, rows):
    """Area-weighted normals for `rows`, from every face touching them."""
    rows = np.asarray(rows)
    fsel = np.flatnonzero(np.isin(F, rows).any(1))
    c = np.cross(V[F[fsel, 1]] - V[F[fsel, 0]], V[F[fsel, 2]] - V[F[fsel, 0]])
    acc = np.zeros((len(V), 3))
    for k in range(3):
        np.add.at(acc, F[fsel, k], c)
    n = acc[rows]
    return n / np.maximum(np.linalg.norm(n, axis=1, keepdims=True), 1e-20)


def min_angles_deg(V, F):
    a = np.linalg.norm(V[F[:, 1]] - V[F[:, 2]], axis=1)
    b = np.linalg.norm(V[F[:, 0]] - V[F[:, 2]], axis=1)
    c = np.linalg.norm(V[F[:, 0]] - V[F[:, 1]], axis=1)
    def ang(o, p, q):   # angle opposite o
        cosv = (p * p + q * q - o * o) / np.maximum(2 * p * q, 1e-30)
        return np.degrees(np.arccos(np.clip(cosv, -1, 1)))
    return np.minimum(np.minimum(ang(a, b, c), ang(b, a, c)), ang(c, a, b))


def edge_keys(F, nv):
    e = np.concatenate([F[:, [0, 1]], F[:, [1, 2]], F[:, [2, 0]]])
    lo, hi = np.minimum(e[:, 0], e[:, 1]), np.maximum(e[:, 0], e[:, 1])
    return lo * nv + hi, np.tile(np.arange(len(F)), 3)


def boundary_edge_count(F, nv):
    keys, _ = edge_keys(F, nv)
    _, counts = np.unique(keys, return_counts=True)
    return int((counts == 1).sum())


def coincident_rows(P):
    """Group id per row: rows with bit-identical positions (UV-seam copies) share one."""
    key = np.ascontiguousarray(P.astype(np.float32)).view(np.dtype((np.void, 12))).ravel()
    _, inv = np.unique(key, return_inverse=True)
    return inv.ravel()


def welded(P, F):
    """(groups, welded faces): faces re-indexed by position group, so UV seams
    and patch borders (which duplicate rows) do not count as open edges."""
    grp = coincident_rows(P)
    return grp, grp[F]


def open_edge_count(P, F):
    """Open (boundary) edges of the position-welded mesh: real holes and cracks,
    not UV seams."""
    grp, Fw = welded(P, F)
    return boundary_edge_count(Fw, int(grp.max()) + 1 if len(grp) else 0)


def expand_coincident(rows, groups):
    """Add every seam copy of the given rows, so an edit never opens a crack."""
    return np.flatnonzero(np.isin(groups, groups[np.asarray(rows)]))


def faces_touching(F, rows):
    return np.flatnonzero(np.isin(F, np.asarray(rows)).any(1))


def grow_faces(F, faces, rings, nv):
    """Grow a face set by `rings` vertex rings."""
    faces = np.asarray(faces)
    for _ in range(rings):
        verts = np.unique(F[faces])
        faces = faces_touching(F, verts)
    return faces


def dihedral_deg(V, F, faces, nv):
    """Dihedral angle between normals across every interior edge of `faces`
    (0 = flat, 180 = folded back). Returns (angles, edge_key)."""
    keys_all, fid_all = edge_keys(F, nv)
    order = np.argsort(keys_all, kind="stable")
    ks, fs = keys_all[order], fid_all[order]
    sub = F[np.asarray(faces)]
    k_sub, _ = edge_keys(sub, nv)
    k_sub = np.unique(k_sub)
    lo = np.searchsorted(ks, k_sub, "left")
    hi = np.searchsorted(ks, k_sub, "right")
    two = (hi - lo) == 2
    f1, f2 = fs[lo[two]], fs[lo[two] + 1]
    n, _ = face_normals(V, F)
    cosv = np.clip((n[f1] * n[f2]).sum(1), -1, 1)
    return np.degrees(np.arccos(cosv)), k_sub[two]
