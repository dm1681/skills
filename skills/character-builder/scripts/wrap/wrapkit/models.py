"""The two models: the base (Character Creator topology) and the target (likeness).

Both are read with meshkit and put in their own rig frame (facing -Y, 1.75 m tall).
The fit runs in the target's rig frame; the base reaches it through the similarity
found by `align` (base rig -> target rig).
"""
import re

import numpy as np

from . import glb
from .glb import mk

# Base roles by material name. CC_Base_Body carries the skin tiles (UDIM head, body,
# arm, leg), nails and the eyelash shell; CC_Base_Eye the eyes and corneas.
BASE_ROLES = {
    "skin": r"^Std_Skin_(Head|Body|Arm|Leg)",
    "nails": r"^Std_Nails",
    "eye_R": r"^Std_Eye_R",
    "eye_L": r"^Std_Eye_L",
    "cornea": r"^Std_Cornea_[RL]",
    "upper_teeth": r"^Std_Upper_Teeth",
    "lower_teeth": r"^Std_Lower_Teeth",
    "tongue": r"^Std_Tongue",
}
TILE_NAMES = ("head", "body", "arm", "leg")
CORE_MESH = r"^CC_Base_"            # meshes always kept in the naked output


def role_prims(mats, regex):
    return [i for i, m in enumerate(mats) if re.match(regex, m)]


class Base:
    def __init__(self, path, front="-Y", roles=None):
        self.path = str(path)
        self.g = mk.GLB(self.path)
        self.frame = mk.Frame(self.g.P, front)
        self.V = self.frame.to_rig(self.g.P)            # every row, base rig frame
        self.meshes, self.mats = glb.prim_names(self.g)
        self.roles = dict(BASE_ROLES, **(roles or {}))
        self.prim = {k: role_prims(self.mats, rx) for k, rx in self.roles.items()}
        if not self.prim["skin"]:
            raise SystemExit(f"{path}: no skin materials match {self.roles['skin']!r}")
        # tile of each skin primitive, from the material name
        self.tile_of_prim = {}
        for k in self.prim["skin"]:
            m = re.match(self.roles["skin"], self.mats[k])
            name = (m.group(1) if m.groups() else self.mats[k]).lower()
            self.tile_of_prim[k] = TILE_NAMES.index(name) if name in TILE_NAMES else len(TILE_NAMES)
        self._skin_graph()

    def _skin_graph(self):
        """Welded skin graph (skin tiles + nails): UV seams and tile borders share
        welded vertices, so the fit and the colour fill see one surface."""
        g = self.g
        sk = self.prim["skin"] + self.prim["nails"]
        rows = np.concatenate([glb.rows_of(g, k) for k in sk])
        fsel = np.concatenate([glb.faces_of(g, k) for k in sk])
        grp, _ = mk.welded(g.P, g.F)
        wids = np.unique(grp[rows])
        remap = -np.ones(grp.max() + 1, np.int64)
        remap[wids] = np.arange(len(wids))
        self.S_F = remap[grp[g.F[fsel]]]
        self.S_V = np.zeros((len(wids), 3))
        self.S_V[remap[grp[rows]]] = self.V[rows]
        self.row2s = -np.ones(len(g.P), np.int64)
        self.row2s[rows] = remap[grp[rows]]
        self.fsel = fsel
        # tile bits per welded vertex (bit 4 = nails)
        self.tile_bits = np.zeros(len(wids), np.int64)
        for k in self.prim["skin"]:
            r = glb.rows_of(g, k)
            np.bitwise_or.at(self.tile_bits, self.row2s[r], 1 << self.tile_of_prim[k])
        for k in self.prim["nails"]:
            r = glb.rows_of(g, k)
            np.bitwise_or.at(self.tile_bits, self.row2s[r], 1 << 4)

    def rows(self, role):
        ks = self.prim[role]
        return np.concatenate([glb.rows_of(self.g, k) for k in ks]) if ks else np.zeros(0, np.int64)

    def kept_prims(self, keep_regex):
        """Primitive indices kept in the naked output: CC_Base_* meshes plus keep_regex."""
        keep = []
        for k, (me, ma) in enumerate(zip(self.meshes, self.mats)):
            if re.match(CORE_MESH, me) or (keep_regex and (re.search(keep_regex, me) or re.search(keep_regex, ma))):
                keep.append(k)
        return keep

    def describe(self):
        return {"vertices": int(len(self.g.P)), "skin_welded": int(len(self.S_V)),
                "primitives": [{"mesh": me, "material": ma} for me, ma in zip(self.meshes, self.mats)],
                "roles": {k: [self.mats[i] for i in v] for k, v in self.prim.items()}}


class Target:
    def __init__(self, path, front="-Y"):
        self.path = str(path)
        self.g = mk.GLB(self.path)
        self.frame = mk.Frame(self.g.P, front)
        self.V = self.frame.to_rig(self.g.P)
        self.F = self.g.F
        self.UV = self.g.UV
        self.face_prim = glb.face_prim(self.g)
        self.fn, self.area = mk.face_normals(self.V, self.F)
        self.c = self.V[self.F].mean(1)
        self._imgs = None
        self._col = None

    def images(self):
        """Base-colour image (float 0..255) per primitive (None without one)."""
        if self._imgs is None:
            self._imgs = []
            for k in range(len(self.g.prims)):
                im = glb.base_color_image(self.g, k)
                self._imgs.append(None if im is None else im.astype(np.float32))
        return self._imgs

    def face_colors(self):
        if self._col is None:
            self._col = glb.face_colors(self.g)
        return self._col

    def sample(self, faces, bary):
        """Base colour (sRGB 0..255) at barycentric points of target faces."""
        out = np.zeros((len(faces), 3))
        uv = (self.UV[self.F[faces]] * bary[:, :, None]).sum(1)
        imgs = self.images()
        fp = self.face_prim[faces]
        for k in np.unique(fp):
            if imgs[k] is None:
                continue
            m = fp == k
            out[m] = glb.bilinear(imgs[k], uv[m])[:, :3]
        return out

    def welded_adjacency(self):
        """Face-face adjacency across welded edges (UV seams do not split patches)."""
        grp, Fw = mk.welded(self.g.P, self.F)
        nv = int(grp.max()) + 1
        keys, fid = mk.edge_keys(Fw, nv)
        o = np.argsort(keys, kind="stable")
        ks, fs = keys[o], fid[o]
        same = np.flatnonzero(ks[1:] == ks[:-1])
        return fs[same], fs[same + 1]
