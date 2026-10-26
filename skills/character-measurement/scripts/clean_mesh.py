"""Render-free half of clean.py: geometry, texture and material checks on a GLB.

Every line is absolute: character millimetres on the 1.75 m rig, screen pixels at a
stated display scale, CIE76 delta-E, L*, or a PBR range. Nothing is fitted to the mesh
under test; the test meshes are fixtures, and detector parameters are validated with
injected defects (clean.py selftest).
"""
import io
import math
import sys
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import meshkit as mk  # noqa: E402
from clean_screen import lab, srgb_to_linear, linear_to_srgb, DE_CLEAR, DE_NOTICEABLE, DE_OBVIOUS  # noqa: E402

CLASSES = ("skin", "surface", "eye", "mouth", "nail", "card", "overlay")
CARD_WORDS = ("lash", "brow", "hair", "card", "opacity", "transparency")
# thin alpha-blended overlays of a CC eye system: the tear line (wet lid margin) and the eye
# occlusion (soft shadow in the eye corners). Not skin, not cards: never part of the closed
# surface, transparent to every look but the studio render, and BLEND is their design
OVERLAY_WORDS = ("occlusion", "tearline", "tear_line")
NON_OPAQUE = ("card", "overlay")
T0 = time.time()


def log(*a):
    print(f"[clean {time.time() - T0:6.1f}s]", *a, file=sys.stderr, flush=True)


def material_class(name, alpha_mode="OPAQUE"):
    n = name.lower()
    if any(w in n for w in OVERLAY_WORDS):
        return "overlay"
    if any(w in n for w in CARD_WORDS):
        return "card"
    if "eye" in n or "cornea" in n:
        return "eye"
    if "skin" in n:
        return "skin"
    if "teeth" in n or "tongue" in n or "tooth" in n:
        return "mouth"
    if "nail" in n:
        return "nail"
    return "surface"


def bilinear(img, uv):
    """Sample an (H, W, C) uint8 image at glTF UVs (origin top-left, REPEAT wrap).
    Returns float32 in [0, 1]."""
    H, W = img.shape[:2]
    out = np.empty((len(uv), img.shape[2]), np.float32)
    for s in range(0, len(uv), 2_000_000):
        u = uv[s:s + 2_000_000]
        x = u[:, 0] * W - 0.5
        y = u[:, 1] * H - 0.5
        x0, y0 = np.floor(x), np.floor(y)
        fx, fy = (x - x0)[:, None].astype(np.float32), (y - y0)[:, None].astype(np.float32)
        x0 = x0.astype(np.int64) % W
        y0 = y0.astype(np.int64) % H
        x1, y1 = (x0 + 1) % W, (y0 + 1) % H
        c = (img[y0, x0] * ((1 - fx) * (1 - fy)) + img[y0, x1] * (fx * (1 - fy))
             + img[y1, x0] * ((1 - fx) * fy) + img[y1, x1] * (fx * fy))
        out[s:s + 2_000_000] = c / 255.0
    return out


class Model:
    """A GLB in the rig frame of render_character.py, with per-face material class,
    textures and welded topology."""

    def __init__(self, path, front_axis="-Y"):
        self.path = str(path)
        self.front_axis = front_axis
        g = mk.GLB(self.path)
        self.g, self.js = g, g.js
        ref = np.unique(g.F)
        # Blender's importer drops rows no face uses; normalise on the rows it keeps
        self.frame = mk.Frame(g.P[ref], front_axis)
        self.V = self.frame.to_rig(g.P)
        n = self.frame.vec_to_rig(g.N)
        nl = np.linalg.norm(n, axis=1, keepdims=True)
        self.has_n = nl[:, 0] > 0.5
        self.N = np.where(nl > 1e-9, n / np.maximum(nl, 1e-12), 0.0)
        self.UV, self.F = g.UV, g.F
        self.nf = len(self.F)
        # per-face corner arrays (float32) for fast per-pixel interpolation
        self.fuv = self.UV[self.F].astype(np.float32)
        self.fnrm = self.N[self.F].astype(np.float32)
        self.face_prim = np.zeros(self.nf, np.int64)
        for k, pr in enumerate(g.prims):
            self.face_prim[pr["f0"]:pr["f0"] + pr["nf"]] = k
        self.mats, self.mat_names, self.prim_class, self.prim_base, self.prim_factor = [], [], [], [], []
        for k, pr in enumerate(g.prims):
            p = self.js["meshes"][pr["mesh"]]["primitives"][pr["prim"]]
            m = self.js["materials"][p["material"]] if "material" in p and self.js.get("materials") else {}
            self.mats.append(m)
            name = m.get("name", f"prim{k}")
            self.mat_names.append(name)
            self.prim_class.append(material_class(name, m.get("alphaMode", "OPAQUE")))
            pbr = m.get("pbrMetallicRoughness", {})
            self.prim_base.append(self.tex_source(m, "base"))
            self.prim_factor.append(np.array(pbr.get("baseColorFactor", [1, 1, 1, 1]), np.float32)[:3])
        self.face_class = np.array(self.prim_class, dtype=object)[self.face_prim]
        self.face_class_id = np.array([CLASSES.index(c) for c in self.prim_class], np.int16)[self.face_prim]
        self.single_material = len(set(self.mat_names)) == 1 and self.prim_class[0] == "surface"
        self._img = {}
        self.face_src = np.array([(-1 if s is None else s) for s in self.prim_base], np.int64)[self.face_prim]
        # welded topology: UV seams and material borders duplicate rows
        self.grp, self.Fw = mk.welded(g.P, self.F)
        self.nw = int(self.grp.max()) + 1
        rep = np.full(self.nw, -1, np.int64)
        rep[self.grp[::-1]] = np.arange(len(self.grp))[::-1]
        self.rep = rep
        self.Vw = self.V[rep]
        self.fn, self.farea = mk.face_normals(self.Vw, self.Fw)
        self.farea_mm2 = self.farea * 1e6
        self.skin_ref = None            # Lab of the face-centre skin (single-material meshes)

    # ---------------------------------------------------------------- materials
    def tex_source(self, m, slot):
        pbr = m.get("pbrMetallicRoughness", {})
        ti = {"base": pbr.get("baseColorTexture"), "mr": pbr.get("metallicRoughnessTexture"),
              "normal": m.get("normalTexture")}[slot]
        if ti is None:
            return None
        return self.js["textures"][ti["index"]].get("source")

    def image(self, src):
        if src not in self._img:
            from PIL import Image
            im = Image.open(io.BytesIO(self.g.image_bytes(src)))
            self._img[src] = np.asarray(im.convert("RGBA"))
        return self._img[src]

    def rgb(self, src):
        """Contiguous RGB uint8 copy of an image (cached: remap needs contiguity)."""
        key = ("rgb", src)
        if key not in self._img:
            self._img[key] = np.ascontiguousarray(self.image(src)[..., :3])
        return self._img[key]

    def lightness(self, src):
        """L* of an image (cached), via a 256-entry linearisation table."""
        key = ("L", src)
        if key not in self._img:
            lut = srgb_to_linear(np.arange(256, dtype=np.float32) / 255.0)
            c = self.rgb(src)
            Y = lut[c[..., 0]] * 0.2126 + lut[c[..., 1]] * 0.7152 + lut[c[..., 2]] * 0.0722
            self._img[key] = np.where(Y > 0.008856, 116 * np.cbrt(Y) - 16, 903.3 * Y).astype(np.float32)
        return self._img[key]

    def image_name(self, src):
        return self.js["images"][src].get("name") or f"image{src}"

    def sample_base(self, faces, uv):
        """Base colour (sRGB 0..1) at UVs of the given faces: the image that feeds
        baseColorTexture times baseColorFactor (in linear light). Bilinear, REPEAT
        wrap (UDIM-style tile offsets fold back into the image)."""
        import cv2
        sh = faces.shape
        faces, uv = faces.reshape(-1), uv.reshape(-1, 2)
        out = np.full((len(faces), 3), 0.8, np.float32)
        prim = self.face_prim[faces]
        for k in np.unique(prim):
            sel = np.flatnonzero(prim == k)
            src = self.prim_base[k]
            fac = self.prim_factor[k]
            if src is None:
                out[sel] = linear_to_srgb(fac)
                continue
            img = self.rgb(src)
            H, W = img.shape[:2]
            u = uv[sel].astype(np.float32)
            n = len(sel)
            cols = 4096
            rows = -(-n // cols)
            mx = np.zeros(rows * cols, np.float32)
            my = np.zeros(rows * cols, np.float32)
            mx[:n] = (u[:, 0] - np.floor(u[:, 0])) * W - 0.5
            my[:n] = (u[:, 1] - np.floor(u[:, 1])) * H - 0.5
            c = cv2.remap(img, mx.reshape(rows, cols), my.reshape(rows, cols),
                          cv2.INTER_LINEAR, borderMode=cv2.BORDER_WRAP)
            c = c.reshape(-1, 3)[:n].astype(np.float32) / 255.0
            if np.any(np.abs(fac - 1) > 1e-6):
                c = linear_to_srgb(srgb_to_linear(c) * fac)
            out[sel] = c
        return out.reshape(sh + (3,))

    def face_colors(self, faces):
        """Base colour at each face's UV centroid (sRGB 0..1)."""
        uvc = self.UV[self.F[faces]].mean(1)
        return self.sample_base(np.asarray(faces), uvc)

    def skin_mask_colors(self, lab_cols):
        """Skin-likeness for single-material meshes: within delta-E 20 of the
        face-centre skin colour, lightness weighted by half (shading and baked
        occlusion move L* more than hue)."""
        if self.skin_ref is None:
            return np.ones(lab_cols.shape[:-1], bool)
        d = lab_cols - self.skin_ref
        return np.sqrt((0.5 * d[..., 0]) ** 2 + d[..., 1] ** 2 + d[..., 2] ** 2) < 20.0

    def estimate_skin_ref(self, landmarks):
        """Median Lab of the front of the face (cheeks and nose, below the eyes):
        the skin colour for meshes whose materials carry no names."""
        hd = landmarks["head"]
        c = self.Vw[self.Fw].mean(1)
        zc = landmarks["chin_z"]
        top = 1.75
        sel = ((c[:, 2] > zc + 0.25 * (top - zc)) & (c[:, 2] < zc + 0.5 * (top - zc))
               & (np.abs(c[:, 0] - hd[0]) < 0.035) & (self.fn[:, 1] < -0.6) & (c[:, 1] < hd[1]))
        f = np.flatnonzero(sel)
        if len(f) < 20:
            return None
        L = lab(self.face_colors(f))
        self.skin_ref = np.median(L, axis=0).astype(np.float32)
        return self.skin_ref

    def skin_faces(self):
        """Boolean per face: skin material, or skin-coloured on a single-material mesh."""
        if not self.single_material:
            return self.face_class == "skin"
        if not hasattr(self, "_skin_faces"):
            L = lab(self.face_colors(np.arange(self.nf)))
            self._skin_faces = self.skin_mask_colors(L)
        return self._skin_faces

    def closed_class_faces(self):
        """Faces of materials that must form a closed surface."""
        return (self.face_class == "surface") if self.single_material else (self.face_class == "skin")

    def scene(self, kind="noncard"):
        """(Open3D raycasting scene on the welded mesh, its global face ids), cached.
        kind: 'noncard' (everything but hair/lash cards and eye overlays), 'closed', or
        'opaque' (also without corneas: what blocks a line of sight)."""
        key = ("scene", kind)
        if key not in self._img:
            import open3d as o3d
            if kind == "closed":
                faces = np.flatnonzero(self.closed_class_faces())
            else:
                keep = ~np.isin(self.face_class, NON_OPAQUE)
                if kind == "opaque":
                    clear = np.array(["cornea" in n.lower() for n in self.mat_names], bool)[self.face_prim]
                    keep &= ~clear
                faces = np.flatnonzero(keep)
            scn = o3d.t.geometry.RaycastingScene()
            tm = o3d.t.geometry.TriangleMesh()
            tm.vertex.positions = o3d.core.Tensor(self.Vw.astype(np.float32))
            tm.triangle.indices = o3d.core.Tensor(self.Fw[faces].astype(np.int32))
            scn.add_triangles(tm)
            self._img[key] = (scn, faces)
        return self._img[key]

    def cast(self, origins, dirs, kind="noncard", with_uv=False):
        """Closest hit per ray: (t, global face id or -1, geometric normal[, uv])."""
        import open3d as o3d
        scn, faces = self.scene(kind)
        ans = scn.cast_rays(o3d.core.Tensor(np.c_[origins, dirs].astype(np.float32)))
        t = ans["t_hit"].numpy()
        pid = ans["primitive_ids"].numpy().astype(np.int64)
        hit = np.isfinite(t)
        out = (t, np.where(hit, faces[np.where(hit, pid, 0)], -1), ans["primitive_normals"].numpy())
        return out + (ans["primitive_uvs"].numpy(),) if with_uv else out


# ============================================================================ results

def entry(group, value, unit, rule, verdict, **extra):
    """One check in clean.json."""
    d = {"group": group, "value": value, "unit": unit, "rule": rule, "verdict": verdict}
    d.update({k: v for k, v in extra.items() if v is not None})
    return d


def finding(check, detector, verdict, rig, severity, **extra):
    d = {"check": check, "detector": detector, "verdict": verdict,
         "rig": [round(float(v), 4) for v in rig], "severity": int(severity)}
    d.update({k: v for k, v in extra.items() if v is not None})
    return d


def r(x, n=3):
    return None if x is None else round(float(x), n)


def cluster_points(P, radius):
    """Connected components of points closer than radius: a label per point."""
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components
    from scipy.spatial import cKDTree
    if len(P) == 0:
        return np.zeros(0, np.int64)
    pairs = cKDTree(P).query_pairs(radius, output_type="ndarray")
    G = coo_matrix((np.ones(len(pairs)), (pairs[:, 0], pairs[:, 1])), shape=(len(P), len(P))) \
        if len(pairs) else coo_matrix((len(P), len(P)))
    return connected_components(G, directed=False)[1]


def summarise_clusters(P, weight, labels, top=12):
    """Per cluster: a member point nearest the weighted mean, extent, total weight."""
    out = []
    for c in np.unique(labels):
        s = np.flatnonzero(labels == c)
        w = weight[s]
        cen = (P[s] * w[:, None]).sum(0) / max(w.sum(), 1e-12)
        near = P[s][np.argmin(np.linalg.norm(P[s] - cen, axis=1))]
        ext = float(np.linalg.norm(P[s].max(0) - P[s].min(0))) * 1000 if len(s) > 1 else 0.0
        out.append({"at": near, "n": int(len(s)), "weight": float(w.sum()), "extent_mm": ext})
    out.sort(key=lambda d: -d["weight"])
    return out[:top] if top else out


# =========================================================================== geometry

class Edges:
    """Welded edge table: every face-corner edge, grouped by welded vertex pair."""

    def __init__(self, M):
        F, grp, nw = M.F, M.grp, M.nw
        self.rows = np.concatenate([F[:, [0, 1]], F[:, [1, 2]], F[:, [2, 0]]])
        self.face = np.tile(np.arange(M.nf), 3)
        self.opp = np.concatenate([F[:, 2], F[:, 0], F[:, 1]])
        ew = grp[self.rows]
        self.lo, self.hi = np.minimum(ew[:, 0], ew[:, 1]), np.maximum(ew[:, 0], ew[:, 1])
        key = self.lo * nw + self.hi
        self.order = np.argsort(key, kind="stable")
        ks = key[self.order]
        self.starts = np.r_[0, np.flatnonzero(ks[1:] != ks[:-1]) + 1]
        self.counts = np.diff(np.r_[self.starts, len(ks)])
        pair = self.counts == 2
        self.i1 = self.order[self.starts[pair]]
        self.i2 = self.order[self.starts[pair] + 1]
        self.f1, self.f2 = self.face[self.i1], self.face[self.i2]
        cosd = np.clip((M.fn[self.f1] * M.fn[self.f2]).sum(1), -1, 1)
        self.dih = np.arccos(cosd)                                     # radians, 0 = flat
        self.len_mm = np.linalg.norm(M.Vw[self.lo[self.i1]] - M.Vw[self.hi[self.i1]], axis=1) * 1000
        self.bnd = self.order[self.starts[self.counts == 1]]          # boundary edge entries
        self.nonmanifold = self.order[self.starts[self.counts > 2]]
        self.uniq = self.order[self.starts]                            # one entry per welded edge


def check_holes(M, E, ctx):
    """Open boundary loops and non-manifold edges on materials that must be closed."""
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components
    closed = M.closed_class_faces()
    bnd = E.bnd[closed[E.face[E.bnd]]]
    bw = np.c_[E.lo[bnd], E.hi[bnd]]
    loops, finds = [], []
    if len(bw):
        uniq, inv = np.unique(bw.ravel(), return_inverse=True)
        ij = inv.reshape(-1, 2)
        G = coo_matrix((np.ones(len(ij)), (ij[:, 0], ij[:, 1])), shape=(len(uniq), len(uniq)))
        nc, lab_ = connected_components(G, directed=False)
        elen = np.linalg.norm(M.Vw[bw[:, 0]] - M.Vw[bw[:, 1]], axis=1) * 1000
        comp = lab_[ij[:, 0]]
        per = np.bincount(comp, weights=elen, minlength=nc)
        ne = np.bincount(comp, minlength=nc)
        for c in range(nc):
            sel_e = comp == c
            vs = np.unique(bw[sel_e])
            nrm = M.fn[E.face[bnd[sel_e]]].sum(0)
            nrm = nrm / max(np.linalg.norm(nrm), 1e-12)
            loops.append({"edges": int(ne[c]), "perimeter_mm": r(per[c], 2),
                          "diameter_mm": r(per[c] / math.pi, 2),
                          "class": str(M.face_class[E.face[bnd[sel_e][0]]]),
                          "at": M.Vw[vs].mean(0), "normal": nrm, "vertices": vs})
        loops.sort(key=lambda d: -d["perimeter_mm"])
        # what a viewer sees through the hole: a surface facing out right behind it
        # (an eyeball, a tear-duct shell) seals it; the inside of the body does not
        if loops:
            cen = np.array([lp["at"] for lp in loops])
            nrm = np.array([lp["normal"] for lp in loops])
            pts, dirs, owner, offs = [], [], [], []
            for i, lp in enumerate(loops):
                ring = M.Vw[lp["vertices"]]
                off = float(np.clip(lp["diameter_mm"] / 2000, 0.0003, 0.002))
                for f_ in (0.0, 0.4):
                    for p in (cen[i] * (1 - f_) + ring[:: max(1, len(ring) // 6)] * f_):
                        pts.append(p + nrm[i] * off)
                        dirs.append(-nrm[i])
                        owner.append(i)
                        offs.append(off)
            dirs = np.array(dirs)
            t, hf, gn = M.cast(np.array(pts), dirs)
            owner, offs = np.array(owner), np.array(offs)
            facing = (gn * dirs).sum(1) < 0
            for i, lp in enumerate(loops):
                s = owner == i
                rim = np.isin(M.Fw[np.maximum(hf[s], 0)], lp["vertices"]).any(1)     # the hole's own border
                # "right behind": within half the hole's diameter (at least 0.5 mm) past its plane
                seal = (hf[s] >= 0) & facing[s] & ~rim & (t[s] < offs[s] + max(0.0005, lp["diameter_mm"] / 2000))
                lp["backed_by"] = sorted({M.mat_names[M.face_prim[f_]] for f_ in hf[s][seal]})
                lp["backed"] = bool(seal.mean() >= 0.6)
            # can any outside viewpoint see into the loop at all? An opening tucked inside a
            # pocket (CC5's tear ducts, behind the eyeball in the inner eye corner) shows nothing
            for lp in loops:
                if not lp["backed"]:
                    lp["outside_view"] = loop_outside_view(M, lp)
    nm = E.nonmanifold[closed[E.face[E.nonmanifold]]]
    for lp in loops:
        px = lp["diameter_mm"] * ctx["px_mm"]
        hidden = not lp["backed"] and lp.get("outside_view", {}).get("seen", 1) == 0
        lp["hidden"] = hidden
        if lp["backed"]:
            finds.append(finding("holes", "open_loop_sealed", "NEEDS_REVIEW", lp["at"], 1, size_mm=lp["diameter_mm"],
                                 value=lp["perimeter_mm"], unit="mm perimeter",
                                 note=f"opening in {lp['class']} with {', '.join(lp['backed_by'])[:60]} facing out "
                                      f"right behind it ({px:.1f} px across): sealed if that surface meets its rim"))
        elif hidden:
            ov = lp["outside_view"]
            finds.append(finding("holes", "open_loop_hidden", "NEEDS_REVIEW", lp["at"], 1, size_mm=lp["diameter_mm"],
                                 value=lp["perimeter_mm"], unit="mm perimeter",
                                 note=f"opening in {lp['class']} that no outside viewpoint sees into: 0 of "
                                      f"{ov['rays']} rays from the whole sphere of directions reach it past the "
                                      f"surface ({px:.1f} px across): hidden by design if it stays covered when "
                                      "the face animates (CC5's tear ducts sit behind the eyeball)"))
        else:
            finds.append(finding("holes", "open_loop", "FAIL", lp["at"], 3 if px >= 1 else 2,
                                 size_mm=lp["diameter_mm"], value=lp["perimeter_mm"], unit="mm perimeter",
                                 note=f"open boundary loop, {lp['edges']} edges on {lp['class']}, "
                                      f"{px:.1f} px across at the display scale"))
    if len(nm):
        P = (M.Vw[E.lo[nm]] + M.Vw[E.hi[nm]]) / 2
        lab_ = cluster_points(P, 0.005)
        for cl in summarise_clusters(P, np.ones(len(P)), lab_):
            finds.append(finding("holes", "nonmanifold_edge", "FAIL", cl["at"], 2, value=cl["n"],
                                 unit="edges", note="edge shared by more than two faces"))
    open_ = [lp for lp in loops if not lp["backed"] and not lp["hidden"]]
    n_bad = len(open_) + int(len(nm))
    cls = "surface (single material)" if M.single_material else "skin"
    verdict = "FAIL" if n_bad else ("NEEDS_REVIEW" if loops else "PASS")
    e = entry("hard_geometry", len(open_), "open loops",
              f"0 open boundary loops and 0 non-manifold edges on closed {cls} materials (NEEDS_REVIEW instead: a "
              "loop with a surface facing out within half its diameter behind it, an opening sealed by design; a "
              "loop no outside viewpoint sees into, an opening hidden by design)",
              verdict, nonmanifold_edges=int(len(nm)), backed_loops=sum(lp["backed"] for lp in loops),
              hidden_loops=sum(lp["hidden"] for lp in loops),
              loops=[{k: ([r(x, 4) for x in v] if k in ("at", "normal") else v) for k, v in lp.items()
                      if k != "vertices"} for lp in loops[:20]])
    return e, finds, loops


def loop_outside_view(M, lp, ndir=1000, tol=0.0005, seed=0):
    """Rays from the whole sphere of directions, starting far outside the model, aimed at
    points inside the loop (its centre and six points 40% of the way to its rim): how many
    reach their point without first meeting an opaque surface (cards, eye overlays and
    corneas let light through). 0 means no viewpoint shows the opening."""
    rng = np.random.default_rng(seed)
    d = rng.standard_normal((ndir, 3))
    d /= np.linalg.norm(d, axis=1, keepdims=True)
    cen = np.asarray(lp["at"], float)
    ring = M.Vw[lp["vertices"]]
    pts = [cen] + [cen + 0.4 * (q - cen) for q in ring[::max(1, len(ring) // 6)][:6]]
    far = 2.0 * float(np.linalg.norm(M.Vw.max(0) - M.Vw.min(0))) + 1.0
    seen = 0
    for p in pts:
        t, _, _ = M.cast(p[None] + d * far, -d, kind="opaque")
        seen += int((~(t < far - tol)).sum())
    return {"rays": int(ndir * len(pts)), "seen": seen}


def check_cracks(M, loops, ctx, pair_mm=2.0):
    """Two boundary loops of the closed material running side by side: a weld that
    opened (a wrap's material border, a split island) shows background through."""
    from scipy.spatial import cKDTree
    rule = f"0 boundary vertex pairs from different loops of the closed material closer than {pair_mm} mm"
    if len(loops) < 2:
        return entry("hard_geometry", 0, "crack pairs", rule, "PASS"), []
    vs = np.concatenate([lp["vertices"] for lp in loops])
    lid = np.concatenate([np.full(len(lp["vertices"]), i) for i, lp in enumerate(loops)])
    P = M.Vw[vs]
    pairs = cKDTree(P).query_pairs(pair_mm / 1000, output_type="ndarray")
    finds = []
    if len(pairs):
        pairs = pairs[lid[pairs[:, 0]] != lid[pairs[:, 1]]]
    if len(pairs):
        gap = np.linalg.norm(P[pairs[:, 0]] - P[pairs[:, 1]], axis=1) * 1000
        mid = (P[pairs[:, 0]] + P[pairs[:, 1]]) / 2
        lab_ = cluster_points(mid, 0.005)
        for cl in summarise_clusters(mid, np.ones(len(mid)), lab_):
            finds.append(finding("cracks", "crack", "FAIL", cl["at"], 3, value=r(float(np.median(gap)), 3),
                                 unit="mm gap", size_mm=r(cl["extent_mm"], 1),
                                 note=f"{cl['n']} vertex pairs across two loops within {pair_mm} mm"))
    return entry("hard_geometry", int(len(pairs)), "crack pairs", rule, "FAIL" if len(pairs) else "PASS"), finds


def check_faceting(M, E, ctx, rules):
    """Polygonal silhouette: an edge of length L turning by angle t deviates from
    the arc it approximates by the sagitta L*t/8, judged in screen pixels at the
    display scale."""
    group = M.closed_class_faces()
    sel = group[E.f1] & group[E.f2]
    L, th = E.len_mm[sel], E.dih[sel]
    sag_px = L * th / 8.0 * ctx["px_mm"]
    w = L / max(L.sum(), 1e-9)
    share = float(w[sag_px > rules["facet_px"]].sum())
    srt = np.argsort(sag_px)
    cum = np.cumsum(w[srt])
    p95 = float(sag_px[srt][min(np.searchsorted(cum, 0.95), len(srt) - 1)]) if len(srt) else 0.0
    verdict = "FAIL" if share > rules["facet_share_max"] else "PASS"
    note = None
    if verdict == "FAIL" and M.nf < 200_000:
        note = ("a low-poly base (subdivision level 0?): if the engine subdivides it, run clean.py on the "
                "subdivided mesh")
    return entry("hard_geometry", r(share, 4), "share of edge length",
                 f"<= {rules['facet_share_max']:.0%} of closed-surface edge length with a sagitta over "
                 f"{rules['facet_px']} px at {ctx['px_mm']} px/mm", verdict,
                 sagitta_px_p50_p95_p99=[r(np.percentile(sag_px, q), 2) for q in (50, 95, 99)] if len(L) else None,
                 sagitta_px_p95_length_weighted=r(p95, 2), median_edge_mm=r(np.median(L), 2) if len(L) else None,
                 evidence_hint="silhouettes in renders/head_left_studio.png and head_q_left", note=note)


def vertex_normals_geo(M, faces=None):
    """Area-weighted geometric normal per welded vertex, over all faces or a face mask."""
    nrep = np.zeros((M.nw, 3))
    Fw, wn = M.Fw, M.fn * M.farea[:, None]
    if faces is not None:
        Fw, wn = Fw[faces], wn[faces]
    for k in range(3):
        for c in range(3):
            nrep[:, c] += np.bincount(Fw[:, k], weights=wn[:, c], minlength=M.nw)
    return nrep / np.maximum(np.linalg.norm(nrep, axis=1, keepdims=True), 1e-20)


def check_normals(M, E, ctx, rules):
    """Stored vertex normals against the geometry on smooth surface: stale normals
    after a wrap or deform shade the old shape; flipped ones shade inside out."""
    vgeo = vertex_normals_geo(M)
    vmax = np.zeros(M.nw)
    np.maximum.at(vmax, E.lo[E.i1], E.dih)
    np.maximum.at(vmax, E.hi[E.i1], E.dih)
    onb = np.zeros(M.nw, bool)
    onb[E.lo[E.bnd]] = True
    onb[E.hi[E.bnd]] = True
    row_closed = np.zeros(len(M.V), bool)
    row_closed[M.F[M.closed_class_faces()].ravel()] = True
    smooth = (vmax[M.grp] < math.radians(20)) & M.has_n & ~onb[M.grp] & row_closed
    dev = np.degrees(np.arccos(np.clip((M.N * vgeo[M.grp]).sum(1), -1, 1)))
    d = dev[smooth]
    share = float((d > rules["normal_dev_deg"]).mean()) if len(d) else 0.0
    flipped = int((d > 90).sum())
    verdict = "FAIL" if (share > rules["normal_share_max"] or flipped) else "PASS"
    finds = []
    bad = np.flatnonzero(smooth & (dev > rules["normal_dev_deg"]))
    if len(bad) and verdict == "FAIL":
        P = M.V[bad]
        lab_ = cluster_points(P, 0.005)
        for cl in summarise_clusters(P, dev[bad], lab_, top=8):
            finds.append(finding("normals", "stale_normal", "FAIL", cl["at"], 2, value=cl["n"], unit="rows",
                                 note=f"stored normal deviates from the surface by more than "
                                      f"{rules['normal_dev_deg']} deg"))
    order = np.argsort(M.grp, kind="stable")
    gs = M.grp[order]
    st = np.r_[0, np.flatnonzero(gs[1:] != gs[:-1]) + 1]
    cnt = np.diff(np.r_[st, len(gs)])
    a, b = order[st[cnt > 1]], order[st[cnt > 1] + 1]
    sm = smooth[a] & smooth[b]
    split = np.degrees(np.arccos(np.clip((M.N[a] * M.N[b]).sum(1), -1, 1)))[sm]
    return entry("hard_geometry", r(share, 4), "share of smooth-surface rows",
                 f"<= {rules['normal_share_max']:.0%} of stored normals on smooth closed surface deviate more than "
                 f"{rules['normal_dev_deg']} deg from the geometry; none flipped (> 90 deg)", verdict,
                 rows_judged=int(smooth.sum()), flipped=flipped,
                 deviation_deg_p50_p95_p99=[r(np.percentile(d, q), 2) for q in (50, 95, 99)] if len(d) else None,
                 shading_seams={"split_positions": int(sm.sum()), "over_3deg": int((split > 3).sum()),
                                "note": "split normals at one position on smooth surface; report only"}), finds


def intersection_visibility(M, P, shots, tol=0.0005, margin=0.06):
    """Per point: the close-up shots that see it, i.e. the first opaque surface along the
    camera ray lies within tol of the point (an intersection point lies on both surfaces,
    so a visible one is where the ray stops). Shots: clean_screen shot dicts."""
    import clean_screen as cs
    seen = [[] for _ in range(len(P))]
    if not len(P):
        return seen
    for name, s in shots.items():
        uv, z = cs.project(s, P)
        W, H = s["res"]
        m = margin * min(W, H)
        inf = (z > 0) & (uv[:, 0] >= m) & (uv[:, 0] < W - m) & (uv[:, 1] >= m) & (uv[:, 1] < H - m)
        idx = np.flatnonzero(inf)
        if not len(idx):
            continue
        o = np.asarray(s["location"], float)
        d = P[idx] - o
        dist = np.linalg.norm(d, axis=1)
        t, _, _ = M.cast(np.repeat(o[None], len(idx), 0), d / dist[:, None], kind="opaque")
        for i in idx[~(t < dist - tol)]:          # nothing opaque in front of the point
            seen[i].append(name)
    return seen


def find_piercings(M, E):
    """Closed-surface edges that pierce a non-adjacent closed-surface triangle. Every
    intersecting, non-coplanar triangle pair has an edge of one piercing the other, so
    every welded edge is cast as a segment (both directions, Embree via Open3D); a hit on
    a face that shares no vertex with the edge is a piercing. Returns per piercing point:
    P (rig), edge (index into the cast edges), a and b (the edge's welded vertices) and
    face (the pierced face), plus n_cast (edges cast)."""
    closedf = M.closed_class_faces()
    none = {"P": np.zeros((0, 3)), "edge": np.zeros(0, np.int64), "a": np.zeros(0, np.int64),
            "b": np.zeros(0, np.int64), "face": np.zeros(0, np.int64), "n_cast": 0}
    if not closedf.any():
        return none
    ent = E.uniq[closedf[E.face[E.uniq]]]
    a, b = E.lo[ent], E.hi[ent]
    pa, pb = M.Vw[a], M.Vw[b]
    eps = 1e-4
    pts, eids, faces = [], [], []
    for p0, p1 in ((pa, pb), (pb, pa)):
        dvec = (p1 - p0) * (1 - 2 * eps)
        org = p0 + eps * (p1 - p0)
        t, hface, gn, uv = M.cast(org, dvec, kind="closed", with_uv=True)
        idx = np.flatnonzero(np.isfinite(t) & (t > 1e-3) & (t < 1 - 1e-3))
        hf = hface[idx]
        fv = M.Fw[hf]
        adj = (fv == a[idx, None]).any(1) | (fv == b[idx, None]).any(1)
        # a ray lying in the plane of coplanar faces (flat strips) returns garbage
        # hits: keep a hit only if it crosses the face at an angle and the point the
        # ray reaches is the point the barycentrics give on that face
        tri = M.Vw[fv]
        w = np.c_[1 - uv[idx].sum(1), uv[idx]]
        p_face = (tri * w[:, :, None]).sum(1)
        p_ray = org[idx] + dvec[idx] * t[idx, None]
        dn = dvec[idx] / np.maximum(np.linalg.norm(dvec[idx], axis=1, keepdims=True), 1e-20)
        cross_ok = np.abs((gn[idx] * dn).sum(1)) > 1e-3
        same_pt = np.linalg.norm(p_face - p_ray, axis=1) < np.maximum(2e-6, 1e-3 * np.linalg.norm(dvec[idx], axis=1))
        keep = ~adj & cross_ok & same_pt
        pts.append(p_ray[keep])
        eids.append(idx[keep])
        faces.append(hf[keep])
    eid = np.concatenate(eids)
    return {"P": np.concatenate(pts), "edge": eid, "a": a[eid], "b": b[eid], "face": np.concatenate(faces),
            "n_cast": int(len(ent))}


# ------------------------------------------------------------------ penetration depth
# Skin pressed into skin (closed lips, touching toes, the crease between the glutes) and
# geometry poking through other geometry both leave an intersection curve, and a close-up
# can see both. Depth tells them apart. Inside the curve, each surface runs through the
# other's volume: the two surfaces wall a lens where the volumes overlap. A vertex on a wall
# is buried, and its depth is its distance to the other wall, which it would have to cross
# to get out.

def fib_dirs(n, seed=0):
    """n unit directions spread over the sphere, turned by a fixed random rotation so that
    no direction lines up with the mesh's axes or symmetry planes."""
    i = np.arange(n) + 0.5
    z = 1 - 2 * i / n
    ph = math.pi * (1 + 5 ** 0.5) * i
    s = np.sqrt(1 - z * z)
    q, _ = np.linalg.qr(np.random.default_rng(seed).standard_normal((3, 3)))
    return np.c_[s * np.cos(ph), s * np.sin(ph), z] @ q.T


def winding_outside(M, verts, nrm, eps=1e-5, ndir=13, seed=0):
    """Winding number of the closed surface at the point eps (m) outside each vertex along
    its normal: per direction, the surfaces a ray to infinity leaves minus those it enters;
    the median of ndir directions, so that a ray through a hole in the surface does not
    decide. 0 is outside the body; 1 or more is inside another part of it (buried)."""
    import open3d as o3d
    if not len(verts):
        return np.zeros(0)
    scn, faces = M.scene("closed")
    D = fib_dirs(ndir, seed)
    org = np.repeat(M.Vw[verts] + eps * nrm, ndir, 0)
    dirs = np.tile(D, (len(verts), 1))
    ans = scn.list_intersections(o3d.core.Tensor(np.c_[org, dirs].astype(np.float32)))
    rid = ans["ray_ids"].numpy().astype(np.int64)
    pid = ans["primitive_ids"].numpy().astype(np.int64)
    leave = np.sign((dirs[rid] * M.fn[faces[pid]]).sum(1))     # +1 leaves a volume, -1 enters one
    w = np.bincount(rid, weights=leave, minlength=len(org)).reshape(len(verts), ndir)
    return np.median(w, axis=1)


def cone_dirs(n, angles_deg=(25.0, 45.0), k=6):
    """Per unit normal: the inward normal -n, and k directions on each cone of the given
    half-angles around it (the rings turned half a step against each other)."""
    a = np.where(np.abs(n[:, :1]) < 0.9, np.array([[1.0, 0.0, 0.0]]), np.array([[0.0, 1.0, 0.0]]))
    t1 = np.cross(n, a)
    t1 /= np.maximum(np.linalg.norm(t1, axis=1, keepdims=True), 1e-20)
    t2 = np.cross(n, t1)
    out = [-n]
    for j, ang in enumerate(angles_deg):
        al = math.radians(ang)
        for i in range(k):
            ph = 2 * math.pi * (i + 0.5 * j) / k
            out.append(-math.cos(al) * n + math.sin(al) * (math.cos(ph) * t1 + math.sin(ph) * t2))
    return np.stack(out, 1)


def wall_depth(M, verts, nrm):
    """Distance (m) from each buried vertex to the other surface: over 26 rays from the
    vertex, 13 within 45 deg of its inward normal (across the lens to its other wall) and 13
    within 45 deg of its outward normal (where the other volume ends just outside the
    vertex), the nearest first hit that leaves a volume through a back face. Hits on the
    vertex's own faces are skipped (a ray meets them only at the vertex), so a vertex buried
    by a few micrometres still meets the wall just across it. A ray whose first hit enters a
    volume (a front face) does not count. nan where no ray qualifies."""
    import open3d as o3d
    if not len(verts):
        return np.zeros(0)
    scn, faces = M.scene("closed")
    D = np.concatenate([cone_dirs(nrm), cone_dirs(-nrm)], 1)
    N, K = D.shape[:2]
    d = D.reshape(-1, 3)
    vr = np.repeat(verts, K)
    ans = scn.list_intersections(o3d.core.Tensor(np.c_[M.Vw[vr], d].astype(np.float32)))
    rid = ans["ray_ids"].numpy().astype(np.int64)
    t = ans["t_hit"].numpy().astype(np.float64)
    fg = faces[ans["primitive_ids"].numpy().astype(np.int64)]
    keep = ~(M.Fw[fg] == vr[rid, None]).any(1) & (t > 0)
    rid, t, fg = rid[keep], t[keep], fg[keep]
    o = np.lexsort((t, rid))
    rid, t, fg = rid[o], t[o], fg[o]
    first = np.r_[True, rid[1:] != rid[:-1]] if len(rid) else np.zeros(0, bool)
    rid, t, fg = rid[first], t[first], fg[first]
    back = (d[rid] * M.fn[fg]).sum(1) > 0
    best = np.full(N * K, np.inf)
    best[rid[back]] = t[back]
    dep = best.reshape(N, K).min(1)
    return np.where(np.isfinite(dep), dep, np.nan)


def lens_depths(M, E, pc, reach=0.06, eps=1e-5, max_buried=300_000):
    """Penetration depth at the piercings of find_piercings().

    Each piercing's inner end, the end of the edge that lies behind the pierced face, is
    buried. From the inner ends a flood runs over the closed surface without crossing a
    piercing edge (the intersection curve). It keeps a vertex when the body's winding number
    just outside it is 1 or more (winding_outside), and it stops `reach` (m) from the
    nearest piercing point. The connected pieces it keeps are lens walls. Every wall vertex
    gets its distance to the other wall (wall_depth), at most its distance to the nearest
    piercing point of its own wall: the curve lies on the other surface too.

    Returns per piercing point `inner` (welded vertex) and `rim` (m, how far the inner end
    lies behind the pierced face's plane: what the edge alone shows next to the curve); per
    welded vertex `wall` (wall id, -1 if not buried), `depth` (m, nan where not measured)
    and `bounded` (no ray met the other wall, so the curve bound set the depth); and `info`
    for clean.json."""
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components
    from scipy.spatial import cKDTree
    t0 = time.time()
    P, a, b, f = pc["P"], pc["a"], pc["b"], pc["face"]
    nf = M.fn[f]
    sa = ((M.Vw[a] - P) * nf).sum(1)
    sb = ((M.Vw[b] - P) * nf).sum(1)
    inner = np.where(sa <= sb, a, b)
    rim = np.maximum(-np.minimum(sa, sb), 0.0)
    closedf = M.closed_class_faces()
    nrm = vertex_normals_geo(M, closedf)
    nw = M.nw
    ent = E.uniq[closedf[E.face[E.uniq]]]
    lo, hi = E.lo[ent], E.hi[ent]
    curve = np.isin(lo * nw + hi, np.unique(a * nw + b))       # find_piercings gives a < b
    lo, hi = lo[~curve], hi[~curve]
    A = coo_matrix((np.ones(len(lo), np.int8), (lo, hi)), shape=(nw, nw)).tocsr()
    A = (A + A.T).tocsr()
    tree = cKDTree(P)
    state = np.zeros(nw, np.int8)                       # 0 untested, 1 buried, 2 not buried or out of reach
    front = np.unique(inner)
    rounds, capped = 0, False
    while len(front):
        rounds += 1
        dist, _ = tree.query(M.Vw[front], distance_upper_bound=reach)
        near = np.isfinite(dist)
        state[front] = 2
        cand = front[near]
        bur = cand[winding_outside(M, cand, nrm[cand], eps) >= 1]
        state[bur] = 1
        if int((state == 1).sum()) > max_buried:
            capped = True
            break
        nb = np.unique(A[bur].indices)
        front = nb[state[nb] == 0]
    buried = state == 1
    sel = buried[lo] & buried[hi]
    G = coo_matrix((np.ones(int(sel.sum()), np.int8), (lo[sel], hi[sel])), shape=(nw, nw))
    _, lab = connected_components(G, directed=False)
    wall = np.where(buried, lab, -1)
    depth = np.full(nw, np.nan)
    bv = np.flatnonzero(buried)
    ray = wall_depth(M, bv, nrm[bv])
    # the intersection curve lies on the other surface too, so a wall vertex lies no deeper
    # than its distance to the nearest curve point of its own wall: a bound on any ray that
    # misses the other wall
    curve = np.full(len(bv), np.inf)
    w_pt, wv = wall[inner], wall[bv]
    for w in np.unique(wv):
        pts, sel = P[w_pt == w], np.flatnonzero(wv == w)
        if len(pts):
            curve[sel] = cKDTree(pts).query(M.Vw[bv[sel]])[0]
    dep = np.fmin(ray, curve)
    depth[bv] = np.where(np.isfinite(dep), dep, np.nan)
    bounded = np.zeros(nw, bool)
    bounded[bv] = ~(ray <= curve)                       # no ray reached the wall: the curve bound decides
    info = {"buried_vertices": int(len(bv)), "walls": int(len(np.unique(lab[bv]))) if len(bv) else 0,
            "measured_vertices": int(np.isfinite(depth[bv]).sum()), "curve_bound_vertices": int(bounded.sum()),
            "flood_rounds": rounds, "reach_mm": reach * 1000, "capped_at": max_buried if capped else None,
            "seconds": r(time.time() - t0, 1)}
    return {"inner": inner, "rim": rim, "wall": wall, "depth": depth, "bounded": bounded, "info": info}


# ------------------------------------------------------------- base-relative contacts
# A CC5 character is a morph of a base whose bind pose already has skin pressed into skin
# (closed lips, inner eye corners, toes). Those contacts are the base's design. With the
# untouched base exported the same way, a piercing whose vertices all lie near vertices
# that pierce in the base is base design (REPORT); what the build adds is judged as before.

def mesh_parts(M):
    """Per glTF mesh (named after its node, as the source objects were: CC_Base_Body, ...):
    its primitives in file order with their material, rows and faces."""
    js = M.js
    node_name = {}
    for n in js.get("nodes", []):
        if "mesh" in n and n["mesh"] not in node_name:
            node_name[n["mesh"]] = n.get("name")
    parts = {}
    for k, pr in enumerate(M.g.prims):
        mi = pr["mesh"]
        name = node_name.get(mi) or js["meshes"][mi].get("name") or f"mesh{mi}"
        parts.setdefault(name, []).append({"material": M.mat_names[k], "v0": pr["v0"], "nv": pr["nv"],
                                           "f0": pr["f0"], "nf": pr["nf"]})
    return parts


def grow_rings(M, E, mask, rings):
    """Grow a welded-vertex mask by `rings` edge rings over the closed surface."""
    from scipy.sparse import coo_matrix
    sel = M.closed_class_faces()[E.face]
    lo, hi = E.lo[sel], E.hi[sel]
    A = coo_matrix((np.ones(len(lo), np.float32), (lo, hi)), shape=(M.nw, M.nw)).tocsr()
    A = A + A.T
    m = mask.copy()
    for _ in range(int(rings)):
        m |= (A @ m.astype(np.float32)) > 0
    return m


def base_relative(M, E, Mb, rings, uv_tol=1e-6, uv_share_min=0.999):
    """Where M (the deliverable) touches itself the way its untouched base Mb already does.

    A CC5 morph keeps the topology, so rows correspond by index within each mesh of the same
    name, once both were exported the same way (same subdivision level, same export step,
    bind pose). A mesh corresponds only when every primitive has the same material, row and
    face count and at least 99.9% of its rows carry the same UV (a morph leaves UVs alone; an
    offset or reordering shows up here). Triangle agreement is recorded too: Blender splits a
    few concave quads along the other diagonal, which leaves the rows as they are.

    Base contact vertices are the welded vertices of every piercing in the base: the edge's
    two ends and the pierced face's three corners. Mapped into M and grown by `rings` edge
    rings over M's closed surface, they mark where a contact of the base may sit after the
    morph. Returns {"near": bool per welded vertex of M, "comparable": bool per welded vertex
    of M (its mesh corresponds), "info": what clean.json records}."""
    t0 = time.time()
    Eb = Edges(Mb)
    pc = find_piercings(Mb, Eb)
    cb = np.zeros(Mb.nw, bool)
    if len(pc["P"]):
        cb[pc["a"]] = True
        cb[pc["b"]] = True
        cb[Mb.Fw[pc["face"]].ravel()] = True
    row_contact_b = cb[Mb.grp]
    contact = np.zeros(M.nw, bool)
    comparable = np.zeros(M.nw, bool)
    parts, parts_b = mesh_parts(M), mesh_parts(Mb)
    closed = M.closed_class_faces()
    meshes, unmatched = {}, []
    for name, pd in parts.items():
        if not any(closed[p["f0"]:p["f0"] + p["nf"]].any() for p in pd):
            continue                                  # no closed surface: never pierces
        pb = parts_b.get(name)
        rec = {"rows": int(sum(p["nv"] for p in pd)),
               "base_rows": None if pb is None else int(sum(p["nv"] for p in pb))}
        if pb is None:
            rec.update(matched=False, reason="the base has no mesh of this name")
        elif [(p["material"], p["nv"], p["nf"]) for p in pd] != [(p["material"], p["nv"], p["nf"]) for p in pb]:
            rec.update(matched=False, reason="vertex counts differ (rows, faces or materials per primitive: "
                       + "; ".join(f"{p['material']} {p['nv']}/{p['nf']}" for p in pd) + " vs base "
                       + "; ".join(f"{p['material']} {p['nv']}/{p['nf']}" for p in pb) + ")")
        else:
            uv_ok, tri_ok = 0, 0
            for x, y in zip(pd, pb):
                du = np.abs(M.UV[x["v0"]:x["v0"] + x["nv"]] - Mb.UV[y["v0"]:y["v0"] + y["nv"]]).max(1)
                uv_ok += int((du <= uv_tol).sum())
                fd = M.F[x["f0"]:x["f0"] + x["nf"]] - x["v0"]
                fb = Mb.F[y["f0"]:y["f0"] + y["nf"]] - y["v0"]
                tri_ok += int((fd == fb).all(1).sum())
            rec["uv_equal_share"] = r(uv_ok / max(rec["rows"], 1), 6)
            rec["triangles_equal_share"] = r(tri_ok / max(sum(p["nf"] for p in pd), 1), 6)
            if uv_ok / max(rec["rows"], 1) < uv_share_min:
                rec.update(matched=False, reason=f"rows do not correspond: only {rec['uv_equal_share']:.4f} of rows "
                                                 f"carry the base's UV (needs {uv_share_min})")
            else:
                rec["matched"] = True
                n0 = int(contact.sum())
                for x, y in zip(pd, pb):
                    rd = np.arange(x["v0"], x["v0"] + x["nv"])
                    hit = row_contact_b[y["v0"]:y["v0"] + y["nv"]]
                    contact[M.grp[rd[hit]]] = True
                    comparable[M.grp[rd]] = True
                rec["base_contact_vertices"] = int(contact.sum()) - n0
        if not rec["matched"]:
            unmatched.append(name)
        meshes[name] = rec
    near = grow_rings(M, E, contact, rings) & comparable
    info = {"mesh": Mb.path, "base_piercing_edges": int(len(np.unique(pc["edge"]))),
            "base_piercing_points": int(len(pc["P"])), "base_contact_vertices": int(cb.sum()),
            "rings": int(rings), "near_vertices": int(near.sum()), "meshes": meshes,
            "unmatched_meshes": unmatched or None, "seconds": r(time.time() - t0, 1)}
    if unmatched:
        info["fallback"] = (f"{', '.join(unmatched)}: not comparable with the base ({meshes[unmatched[0]]['reason']}); "
                            "piercings there are judged by the rule without a base (visible FAIL, hidden REPORT)")
    return {"near": near, "comparable": comparable, "info": info}


def check_self_intersections(M, E, ctx, shots=None, rules=None, base=None):
    """Closed-surface triangles that pass through each other (find_piercings).

    With the locked close-up shots, each cluster can FAIL only when one of them sees a
    point of its intersection curve (the first opaque surface along the camera ray is
    the intersection itself): interpenetration a viewer can see. Clusters no close-up
    sees (inside a crease, between touching toes, lips meeting inside the closed mouth)
    are REPORT. Without shots every cluster counts as seen.

    Every cluster gets its penetration depth (lens_depths: p95 and max of the distances of
    its buried vertices to the other surface). A seen cluster no deeper (p95) than
    rules["contact_depth_mm"] is surfaces pressed together (closed lips, touching toes, the
    crease between the glutes): contact, REPORT, listed on its own. A deeper seen cluster
    pokes through: FAIL.

    With base (base_relative(): the untouched base the character was morphed from), a
    piercing whose edge ends and pierced-face corners all lie near the base's own
    piercings is base design: REPORT, clustered and listed on its own. The rest (what the
    build adds, and anything on a mesh that does not correspond to the base) is judged as
    above."""
    t0 = time.time()
    tol_mm = float((rules or {}).get("contact_depth_mm", 1.0))
    closedf = M.closed_class_faces()
    cls = "surface" if M.single_material else "skin x skin"
    vis_rule = (", visible in a locked close-up (the first surface along a camera ray is the intersection "
                "itself); hidden ones are REPORT") if shots else ""
    contact_rule = (f"; contact (REPORT): seen clusters whose penetration depth (p95 of their buried vertices' "
                    f"distance to the other surface) is at most {tol_mm:g} mm, surfaces pressed together")
    base_rule = ""
    if base is not None:
        base_rule = (f"; base design (REPORT): piercings whose vertices all lie within {base['info']['rings']} "
                     "rings of vertices that pierce in the untouched base (--base), matched by vertex index per mesh")
    rule = f"0 {cls} edges piercing a non-adjacent triangle of the same surface{vis_rule}{contact_rule}{base_rule}"
    if not closedf.any():
        return entry("hard_geometry", 0, "piercing edges", rule, "PASS"), []
    pc = find_piercings(M, E)
    P, E_id = pc["P"], pc["edge"]
    n_edges = int(len(np.unique(E_id)))
    is_base = np.zeros(len(P), bool)
    on_unmatched = np.zeros(len(P), bool)
    if base is not None and len(P):
        vs = np.c_[pc["a"], pc["b"], M.Fw[pc["face"]]]
        on_unmatched = ~base["comparable"][vs].all(1)
        is_base = base["near"][vs].all(1)
    finds = []
    n_cl = 0
    stats = {}
    if len(P):
        n_cl = int(len(np.unique(cluster_points(P, 0.005))))
        seen = intersection_visibility(M, P, shots) if shots else None
        dep = lens_depths(M, E, pc)
        bv = np.flatnonzero(dep["wall"] >= 0)
        b_wall, b_depth, b_bound = dep["wall"][bv], dep["depth"][bv], dep["bounded"][bv]

        def depth_of(s):
            """Penetration depth of the cluster with points s: over the lens walls its inner
            ends lie on; without a measured wall, over the rim (inner end behind the pierced
            face), which is all an edge shows next to the curve."""
            walls = np.unique(dep["wall"][dep["inner"][s]])
            on = np.isin(b_wall, walls[walls >= 0]) & np.isfinite(b_depth)
            dv = b_depth[on]
            rim = dep["rim"][s]
            vals, src = (dv, "lens") if len(dv) else (rim, "rim")
            return {"depth_mm": float(np.percentile(vals, 95)) * 1000, "depth_max_mm": float(vals.max()) * 1000,
                    "depth_from": src, "depth_samples": int(len(vals)),
                    "depth_bounded": int(b_bound[on].sum()) if len(dv) else 0,
                    "rim_depth_mm": [r(np.percentile(rim, 95) * 1000, 2), r(rim.max() * 1000, 2)]}

        def clusters(sel):
            idx = np.flatnonzero(sel)
            out = []
            if not len(idx):
                return out
            lab_ = cluster_points(P[idx], 0.005)
            for c in np.unique(lab_):
                s = idx[lab_ == c]
                cen = P[s].mean(0)
                at = P[s][np.argmin(np.linalg.norm(P[s] - cen, axis=1))]
                ext = float(np.linalg.norm(P[s].max(0) - P[s].min(0))) * 1000 if len(s) > 1 else 0.0
                cl = {"at": at, "n": int(len(s)), "edges": int(len(np.unique(E_id[s]))), "extent_mm": ext,
                      "unmatched": int(on_unmatched[s].sum())}
                cl.update(depth_of(s))
                if seen is not None:
                    views = {}
                    for i in s:
                        for v in seen[i]:
                            views[v] = views.get(v, 0) + 1
                    cl["views"] = views
                    cl["visible_points"] = int(sum(1 for i in s if seen[i]))
                out.append(cl)
            out.sort(key=lambda d: -d["n"])
            return out

        def depth_fields(cl):
            return {"depth_mm": r(cl["depth_mm"], 2), "depth_max_mm": r(cl["depth_max_mm"], 2),
                    "depth_from": cl["depth_from"], "depth_samples": cl["depth_samples"],
                    "depth_bounded": cl["depth_bounded"], "rim_depth_mm": cl["rim_depth_mm"]}

        def depth_note(cl):
            return (f"penetration depth {cl['depth_mm']:.2f} mm p95, {cl['depth_max_mm']:.2f} mm max"
                    + (" (rim only: no buried vertex measured)" if cl["depth_from"] == "rim" else "")
                    + (f" ({cl['depth_bounded']} of {cl['depth_samples']} samples are curve bounds: no ray met "
                       "the other wall)" if cl["depth_bounded"] else ""))
        new_cl = clusters(~is_base)
        vis_cl = [c for c in new_cl if seen is None or c["views"]]
        hid_cl = [c for c in new_cl if seen is not None and not c["views"]]
        deep_cl = [c for c in vis_cl if c["depth_mm"] > tol_mm]
        con_cl = [c for c in vis_cl if c["depth_mm"] <= tol_mm]
        base_cl = clusters(is_base)
        added = " (a contact the base does not have)" if base is not None else ""
        for cl in deep_cl[:20]:
            note = "closed-surface triangles pass through each other" + added + f", {depth_note(cl)}, deeper than " \
                   f"the {tol_mm:g} mm of pressed contact"
            extra = {}
            if cl.get("views"):
                best = max(cl["views"], key=cl["views"].get)
                note += f"; visible in {len(cl['views'])} close-up(s) ({cl['visible_points']} of {cl['n']} points)"
                extra["view"] = best
            if cl["unmatched"]:
                note += f"; {cl['unmatched']} points on a mesh that does not correspond to the base"
            finds.append(finding("self_intersections", "piercing", "FAIL", cl["at"],
                                 3 if cl["extent_mm"] * ctx["px_mm"] >= 2 else 2, value=cl["edges"],
                                 points=cl["n"], unit="piercing edges", size_mm=r(cl["extent_mm"], 1), note=note,
                                 **depth_fields(cl), **extra))
        for cl in con_cl[:20]:
            note = (f"contact: surfaces pressed together{added}, {depth_note(cl)}, within the {tol_mm:g} mm of "
                    "pressed contact")
            extra = {}
            if cl.get("views"):
                extra["view"] = max(cl["views"], key=cl["views"].get)
                note += f"; visible in {len(cl['views'])} close-up(s) ({cl['visible_points']} of {cl['n']} points)"
            if cl["unmatched"]:
                note += f"; {cl['unmatched']} points on a mesh that does not correspond to the base"
            finds.append(finding("self_intersections", "piercing_contact", "REPORT", cl["at"], 1, value=cl["edges"],
                                 points=cl["n"], unit="piercing edges", size_mm=r(cl["extent_mm"], 1), contact=True,
                                 note=note, **depth_fields(cl), **extra))
        for cl in hid_cl[:12]:
            finds.append(finding("self_intersections", "piercing_hidden", "REPORT", cl["at"], 1, value=cl["edges"],
                                 points=cl["n"], unit="piercing edges", size_mm=r(cl["extent_mm"], 1),
                                 note="closed-surface triangles pass through each other" + added + " where no "
                                      "locked close-up sees it (inside a crease, between touching parts, inside "
                                      f"the closed mouth); {depth_note(cl)}", **depth_fields(cl)))
        for cl in base_cl[:20]:
            seen_in = ""
            extra = {}
            if cl.get("views"):
                extra["view"] = max(cl["views"], key=cl["views"].get)
                seen_in = f", visible in {len(cl['views'])} close-up(s)"
            finds.append(finding("self_intersections", "piercing_base_design", "REPORT", cl["at"], 0, value=cl["edges"],
                                 points=cl["n"], unit="piercing edges", size_mm=r(cl["extent_mm"], 1), base_design=True,
                                 note=f"base design: the untouched base has this contact in its bind pose (every "
                                      f"vertex within {base['info']['rings']} rings of its own piercings){seen_in}; "
                                      f"{depth_note(cl)}", **depth_fields(cl), **extra))
        stats = {"visible_clusters": len(vis_cl), "fail_clusters": len(deep_cl), "contact_clusters": len(con_cl),
                 "hidden_clusters": len(hid_cl),
                 "visible_edges": int(sum(c["edges"] for c in vis_cl)),
                 "fail_edges": int(sum(c["edges"] for c in deep_cl)),
                 "contact_edges": int(sum(c["edges"] for c in con_cl)),
                 "hidden_edges": int(sum(c["edges"] for c in hid_cl)),
                 "contact_depth_mm": tol_mm,
                 "depth": dict(dep["info"], method=(
                     "per cluster, p95 and max over its buried vertices (the inner ends of its piercing edges and "
                     "the vertices joined to them without crossing the intersection curve, where the body's winding "
                     "number just outside the vertex is 1 or more) of the distance to the other surface: the "
                     "nearest back-face first hit of 26 rays within 45 deg of the inward or outward normal, at most "
                     "the distance to the nearest point of the wall's intersection curve; without a buried vertex, "
                     "the inner ends' distance behind the pierced face's plane")),
                 "visibility": f"{len(shots)} close-up shots" if shots else "not tested (no shots): all seen"}
        if base is not None:
            stats.update(base_design_clusters=len(base_cl), base_design_edges=int(len(np.unique(E_id[is_base]))),
                         new_edges=int(len(np.unique(E_id[~is_base]))),
                         unmatched_points=int(on_unmatched.sum()),
                         base_design_visible_clusters=sum(1 for c in base_cl if c.get("views")))
    if base is not None:
        stats["base"] = base["info"]
    # without shots every new cluster counts as seen; contact, hidden and base design never gate
    verdict = ("FAIL" if stats.get("fail_clusters") else "REPORT") if n_edges else "PASS"
    note = None
    if base is not None and base["info"].get("fallback"):
        note = base["info"]["fallback"]
    return entry("hard_geometry", n_edges, "piercing edges", rule, verdict, clusters_5mm=n_cl,
                 edges_cast=pc["n_cast"], seconds=r(time.time() - t0, 1), note=note, **stats), finds


def check_slivers_folds(M, E, ctx, rules):
    closed = M.closed_class_faces()
    ang = mk.min_angles_deg(M.Vw, M.Fw)
    sl = np.flatnonzero(closed & (ang < rules["sliver_deg"]))
    sel = closed[E.f1] & closed[E.f2] & (E.dih > math.radians(rules["fold_deg"]))
    fold_len = float(E.len_mm[sel].sum())
    finds = []
    if sel.any():
        P = (M.Vw[E.lo[E.i1[sel]]] + M.Vw[E.hi[E.i1[sel]]]) / 2
        lab_ = cluster_points(P, 0.005)
        for cl in summarise_clusters(P, E.len_mm[sel], lab_, top=12):
            finds.append(finding("folds", "fold", "NEEDS_REVIEW", cl["at"], 2, value=r(cl["weight"], 1),
                                 unit=f"mm of edge folded past {rules['fold_deg']:.0f} deg",
                                 size_mm=r(cl["extent_mm"], 1),
                                 note="adjacent faces nearly back to back: a crumple, or a deep crease"))
    if len(sl):
        P = M.Vw[M.Fw[sl]].mean(1)
        lab_ = cluster_points(P, 0.005)
        for cl in summarise_clusters(P, np.ones(len(P)), lab_, top=8):
            finds.append(finding("slivers", "sliver", "REPORT", cl["at"], 1, value=cl["n"], unit="faces",
                                 note=f"minimum angle under {rules['sliver_deg']} deg"))
    e_sl = entry("hard_geometry", int(len(sl)), "faces",
                 f"closed-surface faces with a minimum angle under {rules['sliver_deg']} deg (report only: they "
                 "shade badly only where their normals disagree)", "REPORT")
    e_fo = entry("hard_geometry", r(fold_len, 1), "mm",
                 f"closed-surface edges whose faces turn more than {rules['fold_deg']:.0f} deg (needs review: deep "
                 "creases between toes or at nostrils are legitimate)", "NEEDS_REVIEW" if fold_len > 0 else "PASS",
                 edges=int(sel.sum()))
    return e_sl, e_fo, finds


def check_blobs(M, E, ctx, rules):
    """Droplet-like bumps. Gaussian curvature K = k1 k2 (angle deficit) is large and
    positive on a spherical cap, ~0 on ridges and strands, negative on saddles; sqrt(K)
    is 1/radius, so the line is in millimetres. Guards: compact (not a ridge or strand
    tip), small, standing above a ring of coherent normals (not a fingertip or nose
    tip), on skin, and without a mirror twin (bilateral anatomy comes in pairs)."""
    from scipy.sparse import coo_matrix, csr_matrix
    from scipy.sparse.csgraph import connected_components
    from scipy.spatial import cKDTree
    B = rules["blob"]
    Vw, Fw, nw = M.Vw, M.Fw, M.nw
    a_, b_, c_ = Vw[Fw[:, 0]], Vw[Fw[:, 1]], Vw[Fw[:, 2]]

    def _ang(u, w):
        nu = u / np.maximum(np.linalg.norm(u, axis=1), 1e-20)[:, None]
        nw_ = w / np.maximum(np.linalg.norm(w, axis=1), 1e-20)[:, None]
        return np.arccos(np.clip((nu * nw_).sum(1), -1, 1))
    angs = [_ang(b_ - a_, c_ - a_), _ang(a_ - b_, c_ - b_), _ang(a_ - c_, b_ - c_)]
    tot, Av = np.zeros(nw), np.zeros(nw)
    for k in range(3):
        tot += np.bincount(Fw[:, k], weights=angs[k], minlength=nw)
        Av += np.bincount(Fw[:, k], weights=M.farea / 3, minlength=nw)
    K = (2 * math.pi - tot) / np.maximum(Av, 1e-20)
    onb = np.zeros(nw, bool)
    onb[E.lo[E.bnd]] = True
    onb[E.hi[E.bnd]] = True
    skinf = M.skin_faces()
    vskin = np.zeros(nw, bool)
    vskin[Fw[skinf].ravel()] = True
    vbad = np.zeros(nw, bool)
    vbad[Fw[~skinf].ravel()] = True                  # touches a non-skin face: not judged
    cand = (K > 1 / (B["radius_mm"] / 1000) ** 2) & ~onb & vskin & ~vbad
    rej = {"elongated": 0, "too_large": 0, "ring_incoherent": 0, "flat_vs_ring": 0, "mirrored": 0}
    out = []
    ci = np.flatnonzero(cand)
    if len(ci):
        E2 = np.c_[E.lo[E.uniq], E.hi[E.uniq]]
        both = cand[E2[:, 0]] & cand[E2[:, 1]]
        ce = E2[both]
        G = coo_matrix((np.ones(len(ce)), (ce[:, 0], ce[:, 1])), shape=(nw, nw))
        _, lab_all = connected_components(G, directed=False)
        _, comp = np.unique(lab_all[ci], return_inverse=True)
        nc = int(comp.max()) + 1
        Mem = csr_matrix((np.ones(len(ci)), (comp, ci)), shape=(nc, nw))
        A = csr_matrix((np.ones(2 * len(E2)), (np.r_[E2[:, 0], E2[:, 1]], np.r_[E2[:, 1], E2[:, 0]])),
                       shape=(nw, nw))
        R1 = Mem @ A + Mem                          # members and their 1-ring
        R2 = R1 @ A + R1                            # ... and 2-ring
        R2.data[:] = 1
        Ring = (R2 - Mem.multiply(R2)).tocsr()
        Ring.eliminate_zeros()
        Ring.data[:] = 1
        vn = vertex_normals_geo(M)
        cnt = np.asarray(Ring.sum(1)).ravel()
        nsum = Ring @ vn
        coh = np.linalg.norm(nsum, axis=1) / np.maximum(cnt, 1)
        nrm = nsum / np.maximum(np.linalg.norm(nsum, axis=1, keepdims=True), 1e-20)
        c0 = (Ring @ Vw) / np.maximum(cnt, 1)[:, None]
        msz = np.bincount(comp, minlength=nc)
        mean = np.zeros((nc, 3))
        for d in range(3):
            mean[:, d] = np.bincount(comp, weights=Vw[ci, d], minlength=nc) / np.maximum(msz, 1)
        X = Vw[ci] - mean[comp]
        C = np.zeros((nc, 3, 3))
        for i in range(3):
            for j in range(3):
                C[:, i, j] = np.bincount(comp, weights=X[:, i] * X[:, j], minlength=nc) / np.maximum(msz, 1)
        ev = np.sqrt(np.maximum(np.linalg.eigvalsh(C), 0))[:, ::-1]      # s1 >= s2 >= s3
        h = ((Vw[ci] - c0[comp]) * nrm[comp]).sum(1)
        hmax = np.full(nc, -np.inf)
        np.maximum.at(hmax, comp, h)
        rr, rc_ = Ring.nonzero()
        hr = ((Vw[rc_] - c0[rr]) * nrm[rr]).sum(1)
        o = np.lexsort((hr, rr))
        rr, hr = rr[o], hr[o]
        st = np.r_[0, np.flatnonzero(rr[1:] != rr[:-1]) + 1]
        cnt_r = np.diff(np.r_[st, len(rr)])
        med = np.zeros(nc)
        if len(rr):                                 # no ring at all: every candidate is a closed part
            med[rr[st]] = hr[st + cnt_r // 2]       # (a lone cube); cnt < 6 rejects those below
        height = (hmax - med) * 1000
        kmax = np.zeros(nc)
        np.maximum.at(kmax, comp, K[ci])
        aniso = ev[:, 0] / np.maximum(ev[:, 1], 1e-12)
        multi = msz >= 3
        el = multi & (aniso > B["max_aniso"])
        big = multi & ~el & (2 * ev[:, 0] * 1000 > B["max_extent_mm"])
        inco = ~el & ~big & (coh < B["ring_coherence"])
        flat = ~el & ~big & ~inco & (height < B["min_height_mm"])
        keep = ~el & ~big & ~inco & ~flat & (cnt >= 6)
        rej.update(elongated=int(el.sum()), too_large=int(big.sum()), ring_incoherent=int(inco.sum()),
                   flat_vs_ring=int(flat.sum()))
        idx = np.flatnonzero(keep)
        if len(idx):
            cen = mean[idx]
            # mirror twin: another kept blob near (-x, y, z); points on the midline pair
            # with nothing (their mirror is themselves), so a midline bump stays a finding
            tree = cKDTree(cen)
            twin = np.zeros(len(idx), bool)
            for t, p in enumerate(cen):
                if abs(p[0]) < B["midline_mm"] / 1000:
                    continue
                for j in tree.query_ball_point(p * [-1, 1, 1], B["mirror_mm"] / 1000):
                    if j != t and abs(cen[j][0]) >= B["midline_mm"] / 1000:
                        twin[t] = True
                        break
            rej["mirrored"] = int(twin.sum())
            for t, i in enumerate(idx):
                if not twin[t]:
                    out.append({"at": cen[t], "vertices": int(msz[i]), "radius_mm": r(1000 / math.sqrt(kmax[i]), 2),
                                "height_mm": r(height[i], 2), "ring_coherence": r(coh[i], 3)})
    out.sort(key=lambda d: -d["height_mm"])
    finds = [finding("blobs", "blob", "NEEDS_REVIEW", b["at"], 2 if b["height_mm"] >= 0.6 else 1,
                     size_mm=b["radius_mm"], value=b["height_mm"], unit="mm above ring",
                     note=f"compact bump, radius {b['radius_mm']} mm, {b['height_mm']} mm high, no mirror twin")
             for b in out[:B["max_findings"]]]
    rule = (f"K > 1/({B['radius_mm']} mm)^2 on skin, s1/s2 <= {B['max_aniso']}, extent <= {B['max_extent_mm']} mm, "
            f"ring normal coherence >= {B['ring_coherence']}, >= {B['min_height_mm']} mm above the ring, no mirror "
            f"twin within {B['mirror_mm']} mm")
    return entry("soft_geometry", len(out), "blobs", rule, "NEEDS_REVIEW" if out else "PASS",
                 candidate_vertices=int(cand.sum()), rejected=rej), finds


# ============================================================================ texture

def judged_classes(M):
    return ("surface",) if M.single_material else ("skin",)


def image_groups(M):
    """Base-colour images used by opaque parts -> set of classes using them."""
    groups = {}
    for k, src in enumerate(M.prim_base):
        if src is None or M.prim_class[k] in NON_OPAQUE:
            continue
        groups.setdefault(src, set()).add(M.prim_class[k])
    return groups


def coverage_mask(M, src):
    """Texels any triangle using this image covers (one UDIM tile offset per triangle)."""
    import cv2
    H, W = M.image(src).shape[:2]
    faces = np.flatnonzero(M.face_src == src)
    uv = M.fuv[faces].astype(np.float64)
    uv = uv - np.floor(uv.min(1, keepdims=True))
    p = np.empty_like(uv)
    p[..., 0], p[..., 1] = uv[..., 0] * W - 0.5, uv[..., 1] * H - 0.5
    tri = np.round(p * 16).astype(np.int32)
    m = np.zeros((H, W), np.uint8)
    for i in range(0, len(tri), 200_000):
        cv2.fillPoly(m, tri[i:i + 200_000], 255, lineType=cv2.LINE_8, shift=4)
    return m > 0


def texel_density(M):
    """Texels per character millimetre for every face (nan without a texture)."""
    W = np.zeros(M.nf)
    H = np.zeros(M.nf)
    for src in np.unique(M.face_src):
        if src < 0:
            continue
        h, w = M.image(int(src)).shape[:2]
        s = M.face_src == src
        W[s], H[s] = w, h
    u = M.fuv
    uva = 0.5 * np.abs((u[:, 1, 0] - u[:, 0, 0]) * (u[:, 2, 1] - u[:, 0, 1])
                       - (u[:, 2, 0] - u[:, 0, 0]) * (u[:, 1, 1] - u[:, 0, 1]))
    tpm = np.sqrt(uva * W * H / np.maximum(M.farea_mm2, 1e-12))
    tpm[(M.face_src < 0) | (M.farea_mm2 < 1e-6)] = np.nan
    return tpm


def wquant(x, w, q):
    o = np.argsort(x)
    c = np.cumsum(w[o]) / max(w.sum(), 1e-12)
    return float(x[o][min(np.searchsorted(c, q), len(o) - 1)]) if len(o) else float("nan")


def check_texel_density(M, tpm, ctx, rules, landmarks):
    """Texture magnification at the display scale: one texel per screen pixel or
    better is sharp; past half an octave (1.5x) the texture visibly softens."""
    skin = M.skin_faces() & np.isfinite(tpm)
    zc = M.Vw[M.Fw].mean(1)[:, 2]
    head = zc >= landmarks["chin_z"] - 0.06
    regions, worst = {}, 1.0
    for name, s in (("head_and_neck", head), ("body", ~head)):
        sel = skin & s
        a = M.farea_mm2[sel]
        if a.sum() < 100:
            continue
        p10, p50 = wquant(tpm[sel], a, 0.10), wquant(tpm[sel], a, 0.50)
        mag = ctx["px_mm"] / max(p50, 1e-9)
        worst = max(worst, mag)
        regions[name] = {"area_mm2": r(a.sum(), 0), "texels_per_mm_p10_p50": [r(p10, 2), r(p50, 2)],
                         "magnification_at_display": r(mag, 2)}
    verdict = "FAIL" if worst >= rules["texel_mag_fail"] else ("REPORT" if worst > 1.0 else "PASS")
    return entry("texture", r(worst, 2), "x magnification",
                 f"median skin texel density >= {ctx['px_mm']} texels/mm (1 texel per screen px at the display "
                 f"scale); FAIL at >= {rules['texel_mag_fail']}x magnification (half an octave: visibly soft), "
                 "REPORT between", verdict, regions=regions)


def blocking_stats(L, interior):
    """JPEG 8x8 blocking: the L* step across block borders vs mid-block, absolute.
    A visible block edge is a >= 2.3 L* (noticeable) step on the 8-texel grid where
    the neighbouring steps are under 1 L* (smooth context)."""
    on_s, off_s = [], []
    counts = {"on_smooth": 0, "on_visible": 0, "mid_smooth": 0, "mid_visible": 0}
    for A, m in ((L, interior), (L.T, interior.T)):
        d = np.abs(np.diff(A, axis=0))
        valid = m[:-1] & m[1:]
        n = d.shape[0]
        for phase, key in ((7, "on"), (3, "mid")):
            i = np.arange(phase, n - 1, 8)
            i = i[i >= 1]
            s, v = d[i], valid[i] & valid[i - 1] & valid[i + 1]
            ctxs = np.maximum(d[i - 1], d[i + 1])
            sm = v & (ctxs < 1.0)
            counts[f"{key}_smooth"] += int(sm.sum())
            counts[f"{key}_visible"] += int((sm & (s >= DE_NOTICEABLE)).sum())
            (on_s if key == "on" else off_s).append(s[v])
    on = np.concatenate(on_s) if on_s else np.zeros(0)
    off = np.concatenate(off_s) if off_s else np.zeros(0)
    sh_on = counts["on_visible"] / max(counts["on_smooth"], 1)
    sh_mid = counts["mid_visible"] / max(counts["mid_smooth"], 1)
    return {"mean_step_on_grid": r(on.mean(), 3) if len(on) else None,
            "mean_step_mid_block": r(off.mean(), 3) if len(off) else None,
            "ratio": r(on.mean() / max(off.mean(), 1e-6), 3) if len(on) and len(off) else None,
            "visible_edge_share_on_grid": r(sh_on, 4), "visible_edge_share_mid_block": r(sh_mid, 4),
            "excess_share": r(sh_on - sh_mid, 4)}


def mip_bleed(rgb, cov, level):
    """Colour error a mip level carries at island borders: the block average the
    GPU samples vs the island-only average (what perfect padding would give)."""
    import cv2
    b = 2 ** level
    H, W = cov.shape
    H2, W2 = H // b * b, W // b * b
    if H2 < b or W2 < b:
        return None

    def pool(x):
        return cv2.resize(np.ascontiguousarray(x[:H2, :W2]), (W2 // b, H2 // b), interpolation=cv2.INTER_AREA)
    c = pool(cov.astype(np.float32))
    allc = pool(rgb)
    inn = pool(rgb * cov[..., None]) / np.maximum(c[..., None], 1e-6)
    part = (c >= 0.25) & (c <= 0.95)
    if part.sum() < 20:
        return {"level": level, "border_blocks": int(part.sum())}
    de = np.linalg.norm(lab(allc[part]) - lab(inn[part]), axis=-1)
    return {"level": level, "block_texels": b, "border_blocks": int(part.sum()),
            "dE_p50_p95": [r(np.percentile(de, 50), 2), r(np.percentile(de, 95), 2)],
            "share_dE_gt_5": r((de > DE_CLEAR).mean(), 4)}


def effective_resolution(L, interior):
    """How far the texture downsamples and restores within 1 L*: upsampled or
    projected content survives large factors; native detail does not."""
    import cv2
    H, W = L.shape
    inner = cv2.erode(interior.astype(np.uint8), np.ones((25, 25), np.uint8)) > 0
    if inner.sum() < 5000:
        return None
    # the 1024 px window with the most interior texels keeps this cheap
    win = 1024
    if H > win and W > win:
        sm = cv2.resize(inner.astype(np.float32), (W // 64, H // 64), interpolation=cv2.INTER_AREA)
        k = win // 64
        box = cv2.blur(sm, (k, k))
        y, x = np.unravel_index(np.argmax(box), box.shape)
        y0 = int(np.clip((y - k // 2) * 64, 0, H - win))
        x0 = int(np.clip((x - k // 2) * 64, 0, W - win))
        L, inner = L[y0:y0 + win, x0:x0 + win], inner[y0:y0 + win, x0:x0 + win]
    curve, eff = {}, 1.0
    h, w = L.shape
    for s in (1.5, 2, 3, 4, 6, 8):
        d = cv2.resize(L, (max(int(w / s), 1), max(int(h / s), 1)), interpolation=cv2.INTER_AREA)
        u = cv2.resize(d, (w, h), interpolation=cv2.INTER_CUBIC)
        p95 = float(np.percentile(np.abs(L - u)[inner], 95))
        curve[f"x{s:g}"] = r(p95, 3)
        if p95 <= 1.0:
            eff = s
    return {"residual_L_p95_by_factor": curve, "factor_within_1L": eff}


def check_textures(M, ctx, rules, tpm):
    """Per base-colour image: blocking, mip bleed at island borders, albedo range,
    effective resolution."""
    import cv2
    groups = image_groups(M)
    judged = judged_classes(M)
    imgs, verdicts = {}, {"blocking": "PASS", "bleed": "PASS", "albedo": "PASS"}
    for src, classes in sorted(groups.items()):
        img = M.image(src)
        H, W = img.shape[:2]
        rgb = M.rgb(src).astype(np.float32) / 255.0
        cov = coverage_mask(M, src)
        if not cov.any():
            continue
        interior = cv2.erode(cov.astype(np.uint8), np.ones((3, 3), np.uint8), iterations=2) > 0
        faces = np.flatnonzero(M.face_src == src)
        ok = np.isfinite(tpm[faces])
        dens = wquant(tpm[faces][ok], M.farea_mm2[faces][ok], 0.5) if ok.any() else float("nan")
        is_judged = bool(set(classes) & set(judged))
        e = {"name": M.image_name(src), "size": [W, H], "classes": sorted(classes),
             "mime": M.js["images"][src].get("mimeType"), "uv_coverage": r(cov.mean(), 4),
             "texels_per_mm_p50": r(dens, 2)}
        L = M.lightness(src) if (is_judged or len(groups) <= 4) else None
        if L is not None and interior.any():
            bs = blocking_stats(L, interior)
            block_px = 8 / max(dens, 1e-9) * ctx["px_mm"] if np.isfinite(dens) else 0.0
            bs["block_px_at_display"] = r(block_px, 2)
            vis = (bs["excess_share"] or 0) >= rules["block_share_max"] and block_px >= rules["block_px_min"]
            bs["verdict"] = "FAIL" if (vis and is_judged) else ("REPORT" if vis else "PASS")
            e["blocking"] = bs
            if bs["verdict"] == "FAIL":
                verdicts["blocking"] = "FAIL"
        # mip bleed: the desk view samples the coarsest level, so padding is judged there
        if np.isfinite(dens) and not cov.all():
            lvl_desk = int(np.floor(np.log2(max(dens / ctx["desk_px_mm"], 2.0))))
            lvl_disp = int(np.floor(np.log2(max(dens / ctx["px_mm"], 2.0))))
            levels = sorted({max(1, lvl_disp), max(1, lvl_desk)})
            mb = {f"level_{lv}": mip_bleed(rgb, cov, lv) for lv in levels}
            e["mip_bleed"] = mb
            worst = mb.get(f"level_{max(levels)}") or {}
            p95 = (worst.get("dE_p50_p95") or [0, 0])[1]
            bad = p95 > rules["bleed_de"]
            e["mip_bleed_verdict"] = ("FAIL" if is_judged else "REPORT") if bad else "PASS"
            if bad and is_judged:
                verdicts["bleed"] = "FAIL"
        if is_judged and interior.any():
            pix = img[..., :3][interior]
            if M.single_material and M.skin_ref is not None:
                lab_px = lab(pix[::7].astype(np.float32) / 255.0)
                pix = pix[::7][M.skin_mask_colors(lab_px)]
            if len(pix):
                mx = pix.max(1)
                lo, hi = rules["albedo_srgb"]
                dark, bright = float((mx < lo).mean()), float((mx > hi).mean())
                bad = max(dark, bright) > rules["albedo_share_max"]
                e["albedo"] = {"share_below_%d_srgb" % lo: r(dark, 4), "share_above_%d_srgb" % hi: r(bright, 4),
                               "texels": int(len(pix)), "verdict": "FAIL" if bad else "PASS",
                               "judged": "skin-coloured texels" if M.single_material else "all covered texels"}
                if bad:
                    verdicts["albedo"] = "FAIL"
            if L is not None:
                e["effective_resolution"] = effective_resolution(L, interior)
                er = e["effective_resolution"]
                if er and np.isfinite(dens):
                    er["effective_texels_per_mm"] = r(dens / er["factor_within_1L"], 2)
        imgs[str(src)] = e
        log(f"texture {src} {e['name']} {W}x{H}")
    return imgs, verdicts


def check_seams(M, E, ctx, rules):
    """Colour step across UV seams and tile borders where both sides are the same
    material class: sampled 1, 2 and 3 texels inward on each side at three points
    along every seam edge (median), CIE76."""
    i1, i2, f1, f2 = E.i1, E.i2, E.f1, E.f2
    r1a, r1b = E.rows[i1, 0], E.rows[i1, 1]
    r2a, r2b = E.rows[i2, 0], E.rows[i2, 1]
    flip = M.grp[r2a] != M.grp[r1a]
    r2a, r2b = np.where(flip, r2b, r2a), np.where(flip, r2a, r2b)
    UV = M.UV
    uv_diff = (np.abs(UV[r1a] - UV[r2a]).max(1) > 1e-6) | (np.abs(UV[r1b] - UV[r2b]).max(1) > 1e-6)
    s1, s2 = M.face_src[f1], M.face_src[f2]
    seam = (uv_diff | (s1 != s2)) & (s1 >= 0) & (s2 >= 0)
    judged = judged_classes(M)
    same = np.isin(M.face_class[f1], judged) & np.isin(M.face_class[f2], judged)
    sidx = np.flatnonzero(seam & same)
    rule = (f"no run of same-class seam stepping more than {rules['seam_mask_k']}x the texture's local L* spread "
            f"(contrast masking) with over {rules['seam_len_px']} px at the display scale above delta-E "
            f"{rules['seam_de']} (clear: FAIL); runs above delta-E {DE_NOTICEABLE} (noticeable) need review")
    if not len(sidx):
        return entry("texture", 0, "mm", rule, "PASS", seam_mm=0), []
    sizes = {}
    for src in np.unique(np.r_[s1[sidx], s2[sidx]]):
        h, w = M.image(int(src)).shape[:2]
        sizes[int(src)] = (w, h)
    o1, o2 = E.opp[i1[sidx]], E.opp[i2[sidx]]
    des, side_lab = [], []

    def side_patch(ra, rb, ro, ff, t):
        """Mean Lab and L* spread of a 3x3 texel patch 1-4 texels inside one side."""
        src = M.face_src[ff]
        wh = np.array([sizes[int(s)] for s in src], float)
        p = UV[ra] * (1 - t) + UV[rb] * t
        dpx = (UV[ro] - p) * wh
        n = np.maximum(np.linalg.norm(dpx, axis=1), 1e-9)
        nin = dpx / n[:, None]
        epx = (UV[rb] - UV[ra]) * wh
        ed = epx / np.maximum(np.linalg.norm(epx, axis=1), 1e-9)[:, None]
        cols = []
        for depth in (1.0, 2.5, 4.0):
            st = np.minimum(depth, 0.45 * n)[:, None]
            for lat in (-1.5, 0.0, 1.5):
                cols.append(lab(M.sample_base(ff, p + (nin * st + ed * lat) / wh)))
        cols = np.stack(cols, 1)
        return cols.mean(1), cols[..., 0].std(1)

    sides = ((r1a[sidx], r1b[sidx], o1, f1[sidx]), (r2a[sidx], r2b[sidx], o2, f2[sidx]))
    contrast = np.zeros(len(sidx))
    for t in (0.25, 0.5, 0.75):
        (ca, sa), (cb, sb) = side_patch(*sides[0], t), side_patch(*sides[1], t)
        des.append(np.linalg.norm(ca - cb, axis=1))
        side_lab.append((ca, cb))
        contrast = np.maximum(contrast, np.maximum(sa, sb))
    de = np.median(np.stack(des, 1), axis=1)
    L = E.len_mm[sidx]
    ok = np.ones(len(sidx), bool)
    if M.single_material and M.skin_ref is not None:
        # one material: judge only seams with skin colour on both sides
        ok = M.skin_mask_colors(side_lab[1][0]) & M.skin_mask_colors(side_lab[1][1])
    # contrast masking: a step must stand out from the texture's own local contrast
    masked = ok & (de > rules["seam_mask_k"] * contrast)
    bad = masked & (de > rules["seam_de"])                 # clear (delta-E 5)
    seen = masked & (de > DE_NOTICEABLE)                   # noticeable (delta-E 2.3)
    finds = []
    runs_out = []
    fail_mm = 0.0
    if seen.any():
        from scipy.sparse import coo_matrix
        from scipy.sparse.csgraph import connected_components
        b = np.flatnonzero(seen)
        va, vb = E.lo[i1[sidx[b]]], E.hi[i1[sidx[b]]]
        uniq, inv = np.unique(np.r_[va, vb], return_inverse=True)
        ia, ib = inv[:len(b)], inv[len(b):]
        G = coo_matrix((np.ones(len(b)), (ia, ib)), shape=(len(uniq), len(uniq)))
        _, lab_v = connected_components(G, directed=False)
        run = lab_v[ia]
        mids = (M.Vw[va] + M.Vw[vb]) / 2
        for c in np.unique(run):
            s = np.flatnonzero(run == c)
            length = float(L[b][s].sum())
            clear = bad[b][s]
            clear_mm = float(L[b][s][clear].sum())
            if clear_mm * ctx["px_mm"] >= rules["seam_len_px"]:
                verdict_, med = "FAIL", float(np.median(de[b][s][clear]))
                fail_mm += clear_mm
            elif length * ctx["px_mm"] >= rules["seam_len_px"]:
                verdict_, med = "NEEDS_REVIEW", float(np.median(de[b][s]))
            else:
                continue
            cen = mids[s].mean(0)
            at = mids[s][np.argmin(np.linalg.norm(mids[s] - cen, axis=1))]
            mats = sorted({M.mat_names[M.face_prim[f1[sidx[b][j]]]] for j in s} |
                          {M.mat_names[M.face_prim[f2[sidx[b][j]]]] for j in s})
            runs_out.append({"length_mm": r(length, 1), "clear_mm": r(clear_mm, 1), "dE_median": r(med, 2),
                             "verdict": verdict_, "at": [r(x, 4) for x in at], "materials": mats})
            finds.append(finding("uv_seams", "seam", verdict_, at,
                                 3 if med > DE_OBVIOUS else (2 if verdict_ == "FAIL" else 1),
                                 value=r(med, 2), unit="delta-E", size_mm=r(length, 1),
                                 note=f"seam colour step ({'clear' if verdict_ == 'FAIL' else 'noticeable'}) over "
                                      f"{r(length, 0)} mm ({' | '.join(mats)[:80]})"))
    runs_out.sort(key=lambda d: (d["verdict"] != "FAIL", -d["length_mm"]))
    finds.sort(key=lambda d: (d["verdict"] != "FAIL", -d["size_mm"]))
    total_bad = fail_mm
    verdict = "FAIL" if any(f["verdict"] == "FAIL" for f in finds) else ("NEEDS_REVIEW" if finds else "PASS")
    by_mat = {}
    border = s1[sidx] != s2[sidx]
    for a_, b_ in set(zip(M.face_prim[f1[sidx]][border], M.face_prim[f2[sidx]][border])):
        s = border & (M.face_prim[f1[sidx]] == a_) & (M.face_prim[f2[sidx]] == b_)
        k = " | ".join(sorted((M.mat_names[a_], M.mat_names[b_])))
        prev = by_mat.setdefault(k, {"seam_mm": 0.0, "mm_dE_gt_5": 0.0, "dE": []})
        prev["seam_mm"] += float(L[s].sum())
        prev["mm_dE_gt_5"] += float(L[s][de[s] > DE_CLEAR].sum())
        prev["dE"] += list(de[s])
    tile_borders = {k: {"seam_mm": r(v["seam_mm"], 0), "mm_dE_gt_5": r(v["mm_dE_gt_5"], 0),
                        "dE_p50_p95": [r(np.percentile(v["dE"], 50), 2), r(np.percentile(v["dE"], 95), 2)]}
                    for k, v in by_mat.items()}
    return entry("texture", r(total_bad, 1), "mm of seam over the line", rule, verdict,
                 seam_mm=r(L.sum(), 0), judged_mm=r(L[ok].sum(), 0),
                 mm_dE_gt=[r(L[ok & (de > x)].sum(), 0) for x in (DE_NOTICEABLE, DE_CLEAR, DE_OBVIOUS)],
                 mm_dE_gt_thresholds=[DE_NOTICEABLE, DE_CLEAR, DE_OBVIOUS],
                 dE_p50_p95=[r(np.percentile(de[ok], 50), 2), r(np.percentile(de[ok], 95), 2)] if ok.any() else None,
                 runs_fail=sum(x["verdict"] == "FAIL" for x in runs_out),
                 runs_review=sum(x["verdict"] == "NEEDS_REVIEW" for x in runs_out),
                 tile_borders=tile_borders or None, runs=runs_out[:12]), finds


def ambient_occlusion(M, faces, nray=24, reach=0.04, seed=0):
    """Share of cosine-weighted rays from each face that escape within `reach` m,
    with cards (lashes, hair cards) excluded from the occluders."""
    rng = np.random.default_rng(seed)
    n = M.fn[faces]
    cen = M.Vw[M.Fw[faces]].mean(1)
    u1, u2 = rng.random((len(faces), nray)), rng.random((len(faces), nray))
    rr, phi = np.sqrt(u1), 2 * np.pi * u2
    lx, ly, lz = rr * np.cos(phi), rr * np.sin(phi), np.sqrt(1 - u1)
    tref = np.where(np.abs(n[:, :1]) < 0.9, np.array([[1.0, 0, 0]]), np.array([[0, 1.0, 0]]))
    t1 = np.cross(n, tref)
    t1 /= np.linalg.norm(t1, axis=1, keepdims=True)
    t2 = np.cross(n, t1)
    d = lx[..., None] * t1[:, None] + ly[..., None] * t2[:, None] + lz[..., None] * n[:, None]
    o = np.repeat((cen + n * 2e-5)[:, None], nray, 1)
    t, _, gn = M.cast(o.reshape(-1, 3), d.reshape(-1, 3))
    hit = t.reshape(len(faces), nray)
    gn = gn.reshape(len(faces), nray, 3)
    # a ray that meets the back of a face started inside a closed surface (a flipped
    # or buried face): no ambient light reaches that face's albedo either way
    inside = (hit < reach) & ((gn * d).sum(-1) > 0)
    ao = (hit > reach).mean(1)
    return ao, inside.mean(1)


def check_baked_lighting(M, ctx, rules, max_faces=150_000, nray=24):
    """Albedo must not depend on which way the surface faces or how occluded it is.
    Per skin face: L* = a + b.n + c.ao (area-weighted least squares, two passes with
    3-MAD outliers dropped, so painted features do not steer the fit). 2|b| is the
    lit-vs-unlit swing; c/2 the step from open skin to a half-occluded crease."""
    rng = np.random.default_rng(0)
    cand = np.flatnonzero(M.skin_faces() & (M.face_src >= 0))
    if len(cand) < 200:
        return entry("texture", None, "L*", "too few skin faces to fit", "REPORT")
    if len(cand) > max_faces:
        cand = rng.choice(cand, max_faces, replace=False, p=M.farea[cand] / M.farea[cand].sum())
        w = np.ones(len(cand))
    else:
        w = M.farea_mm2[cand]
    L = lab(M.face_colors(cand))[:, 0]
    ao, inside = ambient_occlusion(M, cand, nray=nray)
    use = inside < 0.5
    # centred, so a surface with no occlusion anywhere (AO constant) gets c = 0
    X = np.c_[np.ones(len(cand)), M.fn[cand], ao - ao[use].mean()]
    keep = use.copy()
    coef = np.zeros(5)
    for _ in range(2):
        sw = np.sqrt(w[keep])
        coef, *_ = np.linalg.lstsq(X[keep] * sw[:, None], L[keep] * sw, rcond=None)
        res = L - X @ coef
        mad = np.median(np.abs(res[keep] - np.median(res[keep]))) * 1.4826
        keep = use & (np.abs(res) < 3 * max(mad, 0.5))
    pred = X @ coef
    ww = w[keep]
    ss_res = float((ww * (L[keep] - pred[keep]) ** 2).sum())
    ss_tot = float((ww * (L[keep] - np.average(L[keep], weights=ww)) ** 2).sum())
    b = coef[1:4]
    amp = 2 * float(np.linalg.norm(b))
    ao_step = float(coef[4]) / 2
    v_dir = "FAIL" if amp > rules["baked_dir_dL"] else ("REPORT" if amp > DE_NOTICEABLE else "PASS")
    v_ao = "FAIL" if ao_step > rules["baked_ao_dL"] else ("REPORT" if ao_step > DE_NOTICEABLE else "PASS")
    order = ["PASS", "REPORT", "FAIL"]
    verdict = order[max(order.index(v_dir), order.index(v_ao))]
    return entry("texture", r(max(amp, ao_step), 2), "L*",
                 f"skin albedo L* swing with surface direction (2|b|) <= {rules['baked_dir_dL']} and step from open "
                 f"skin to half occlusion (c/2) <= {rules['baked_ao_dL']} (delta-E 5 = clear); REPORT above 2.3",
                 verdict, directional_swing_L=r(amp, 2), directional_verdict=v_dir,
                 lit_from_rig=[r(x, 3) for x in (b / max(np.linalg.norm(b), 1e-9))],
                 ao_half_step_L=r(ao_step, 2), ao_verdict=v_ao, ao_slope_open_minus_occluded=r(coef[4], 2),
                 faces=int(len(cand)), faces_fitted=int(keep.sum()), faces_inside=int((~use).sum()),
                 ao_p10_p50=[r(np.percentile(ao[use], 10), 3), r(np.percentile(ao[use], 50), 3)],
                 L_mean=r(np.average(L[keep], weights=ww), 2), r2=r(1 - ss_res / max(ss_tot, 1e-9), 3))


# ========================================================================== materials

def check_materials(M, ctx, rules):
    """PBR sanity per material: metallic on dielectrics, skin roughness, corneas,
    alpha mode of cards. A converted FBX, OBJ or .blend carries no glTF alpha mode (the
    importer picks one), so card alpha is REPORT there: the engine's material decides."""
    out, finds = {}, []
    verdict = {"metallic": "PASS", "skin_roughness": "PASS", "cornea": "PASS", "card_alpha": "PASS"}
    src_fmt = (ctx.get("source_format") or "glb").lower().lstrip(".")
    alpha_known = src_fmt in ("glb", "gltf")
    unknown_cards = []
    skinf = M.skin_faces()
    seen = {}
    for k, name in enumerate(M.mat_names):
        seen.setdefault(name, []).append(k)
    for name, prims in seen.items():
        m = M.mats[prims[0]]
        cls = M.prim_class[prims[0]]
        pbr = m.get("pbrMetallicRoughness", {})
        mf, rf = float(pbr.get("metallicFactor", 1.0)), float(pbr.get("roughnessFactor", 1.0))
        faces = np.concatenate([np.arange(M.g.prims[k]["f0"], M.g.prims[k]["f0"] + M.g.prims[k]["nf"])
                                for k in prims])
        e = {"class": cls, "alpha_mode": m.get("alphaMode", "OPAQUE"), "double_sided": bool(m.get("doubleSided")),
             "metallic_factor": mf, "roughness_factor": rf, "faces": int(len(faces)), "flags": []}
        mr = M.tex_source(m, "mr")
        met = np.full(len(faces), mf)
        rou = np.full(len(faces), rf)
        if mr is not None:
            img = M.image(mr)
            uvc = M.fuv[faces].mean(1)
            t = bilinear(img, uvc)
            met, rou = t[:, 2] * mf, t[:, 1] * rf
            e["metallic_p50_p99"] = [r(np.percentile(met, 50), 3), r(np.percentile(met, 99), 3)]
            e["roughness_p10_p50_p90"] = [r(np.percentile(rou, q), 3) for q in (10, 50, 90)]
        a = M.farea_mm2[faces]
        share_met = float(a[met > rules["metal_max"]].sum() / max(a.sum(), 1e-9))
        e["area_share_metallic_over_%g" % rules["metal_max"]] = r(share_met, 4)
        if share_met > 0.01:
            e["flags"].append(f"metallic > {rules['metal_max']} on {share_met:.1%} of a dielectric (skin, eyes, "
                              "cloth and hair are not metals)")
            verdict["metallic"] = "FAIL"
        sk = skinf[faces]
        if sk.sum() > 10:
            p50 = wquant(rou[sk], a[sk], 0.5)
            e["skin_roughness_p50"] = r(p50, 3)
            lo, hi = rules["skin_rough"]
            if not (lo <= p50 <= hi):
                e["flags"].append(f"skin roughness {p50:.2f} outside the PBR range {lo}-{hi}")
                verdict["skin_roughness"] = "FAIL"
        if cls == "eye" and "cornea" in name.lower() and e["alpha_mode"] == "OPAQUE" \
                and float(np.median(rou)) > rules["cornea_rough_max"]:
            e["flags"].append("cornea opaque and rough: no catchlight, a painted-on eye")
            verdict["cornea"] = "FAIL"
            cen = M.Vw[M.Fw[faces]].mean(1).mean(0)
            finds.append(finding("materials", "cornea", "FAIL", cen, 2, value=r(np.median(rou), 2),
                                 unit="roughness", note=f"{name}: OPAQUE, roughness {np.median(rou):.2f}"))
        if cls == "card" and not alpha_known:
            e["alpha_mode_source"] = f"{src_fmt.upper()} importer default (the file stores no glTF alpha mode)"
            unknown_cards.append(f"{name} ({e['alpha_mode']} on import)")
        elif cls == "card" and e["alpha_mode"] == "BLEND":
            e["flags"].append("alpha BLEND on a card: per-object sorting flickers in-engine; use MASK (alpha "
                              "test) or dithered alpha")
            verdict["card_alpha"] = "FAIL"
            cen = M.Vw[M.Fw[faces]].mean(1).mean(0)
            finds.append(finding("materials", "card_alpha", "FAIL", cen, 2, value=None,
                                 note=f"{name}: alphaMode BLEND"))
        if cls == "overlay":
            e["note"] = "eye overlay (tear line or eye occlusion): alpha-blended by design, not a card"
        out[name] = e
    if unknown_cards:
        verdict["card_alpha"] = "REPORT"
        verdict["card_alpha_note"] = (f"the model was converted from {src_fmt.upper()}, which stores no glTF alpha "
                                      f"mode: {', '.join(unknown_cards)[:200]} shows Blender's import choice, not "
                                      "what the engine will use; set the card materials to alpha test (MASK) or "
                                      "dithered alpha in the engine and check them there")
    return out, verdict, finds


# ================================================================================ run

def run_static(M, ctx, rules, landmarks, fast=False, shots=None, base=None):
    """Every render-free check. Returns (checks, findings, extras). shots: the locked
    close-up cameras; self-intersections they cannot see are REPORT instead of FAIL.
    base: the untouched base Model the character was morphed from (same export): its
    own contacts become base design (REPORT) in the self-intersection check."""
    checks, finds, extra, t = {}, [], {}, {}

    def tick(name, t0):
        t[name] = round(time.time() - t0, 2)
        log(f"{name} done ({t[name]} s)")

    t0 = time.time()
    if M.single_material:
        ref = M.estimate_skin_ref(landmarks)
        extra["skin_mask"] = {"method": "colour", "skin_ref_lab": None if ref is None else [r(v, 1) for v in ref],
                              "rule": "within delta-E 20 of the face-centre skin colour (L* weighted 0.5)"}
    else:
        extra["skin_mask"] = {"method": "material names", "skin_materials": sorted(
            {n for n, c in zip(M.mat_names, M.prim_class) if c == "skin"})}
    E = Edges(M)
    tick("edges", t0)

    t0 = time.time()
    checks["holes"], f, loops = check_holes(M, E, ctx)
    finds += f
    checks["cracks"], f = check_cracks(M, loops, ctx, rules["crack_pair_mm"])
    finds += f
    checks["faceting"] = check_faceting(M, E, ctx, rules)
    checks["normals"], f = check_normals(M, E, ctx, rules)
    finds += f
    checks["slivers"], checks["folds"], f = check_slivers_folds(M, E, ctx, rules)
    finds += f
    tick("hard_geometry", t0)
    t0 = time.time()
    rel = base_relative(M, E, base, rules["base_rings"]) if base is not None else None
    checks["self_intersections"], f = check_self_intersections(M, E, ctx, shots=shots, rules=rules, base=rel)
    finds += f
    tick("self_intersections", t0)
    t0 = time.time()
    checks["blobs"], f = check_blobs(M, E, ctx, rules)
    finds += f
    tick("blobs", t0)

    t0 = time.time()
    tpm = texel_density(M)
    checks["texel_density"] = check_texel_density(M, tpm, ctx, rules, landmarks)
    checks["uv_seams"], f = check_seams(M, E, ctx, rules)
    finds += f
    tick("seams", t0)
    t0 = time.time()
    imgs, tv = check_textures(M, ctx, rules, tpm)
    extra["images"] = imgs
    judged = [s for s, e in imgs.items() if set(e["classes"]) & set(judged_classes(M))]
    checks["jpeg_blocking"] = entry(
        "texture", max([(imgs[s].get("blocking") or {}).get("excess_share") or 0 for s in judged] or [0]),
        "share of smooth block borders", f"visible 8x8 block edges (>= {DE_NOTICEABLE} L* step on the grid, "
        f"neighbours < 1 L*) on <= {rules['block_share_max']:.0%} more smooth borders than mid-block, unless "
        f"8 texels span under {rules['block_px_min']} px at the display scale", tv["blocking"],
        images={s: imgs[s].get("blocking") for s in judged})
    checks["mip_bleed"] = entry(
        "texture", max([((imgs[s].get("mip_bleed") or {}).get(sorted(imgs[s]["mip_bleed"])[-1]) or {})
                        .get("dE_p50_p95", [0, 0])[1] for s in judged if imgs[s].get("mip_bleed")] or [0]),
        "delta-E p95", f"island-border mip texels at the desk view's level within delta-E {rules['bleed_de']} (p95) "
        "of the island-only colour: padding wide enough that far views do not pull in gutter colour",
        tv["bleed"], images={s: imgs[s].get("mip_bleed") for s in judged})
    checks["albedo_range"] = entry(
        "materials", max([max((imgs[s].get("albedo") or {}).get(k, 0) or 0 for k in (imgs[s].get("albedo") or {})
                              if k.startswith("share")) for s in judged] or [0]),
        "share of texels", f"<= {rules['albedo_share_max']:.0%} of skin texels with max channel outside "
        f"{rules['albedo_srgb'][0]}-{rules['albedo_srgb'][1]} sRGB (PBR albedo range)", tv["albedo"],
        images={s: imgs[s].get("albedo") for s in judged})
    checks["effective_resolution"] = entry(
        "texture", min([((imgs[s].get("effective_resolution") or {}).get("effective_texels_per_mm") or 1e9)
                        for s in judged] or [None]) if judged else None, "texels/mm",
        "report only: texel density after removing what survives a down-and-up resample within 1 L*", "REPORT",
        images={s: imgs[s].get("effective_resolution") for s in judged})
    if checks["effective_resolution"]["value"] == 1e9:
        checks["effective_resolution"]["value"] = None
    tick("textures", t0)
    t0 = time.time()
    checks["baked_lighting"] = check_baked_lighting(M, ctx, rules, max_faces=60_000 if fast else 150_000,
                                                    nray=12 if fast else 24)
    tick("baked_lighting", t0)
    mats, mv, f = check_materials(M, ctx, rules)
    finds += f
    extra["materials"] = mats
    checks["metallic"] = entry("materials", mv["metallic"], None, f"metallic <= {rules['metal_max']} on >= 99% of "
                               "every dielectric material's area", mv["metallic"])
    checks["skin_roughness"] = entry("materials", mv["skin_roughness"], None, f"skin roughness median within "
                                     f"{rules['skin_rough'][0]}-{rules['skin_rough'][1]}", mv["skin_roughness"])
    checks["cornea"] = entry("materials", mv["cornea"], None, f"corneas transparent or glossy (roughness <= "
                             f"{rules['cornea_rough_max']})", mv["cornea"])
    checks["card_alpha"] = entry("materials", mv["card_alpha"], None, "hair and lash cards use alphaMode MASK or "
                                 "dithering, not BLEND (REPORT when the model came from a format without glTF "
                                 "alpha modes)", mv["card_alpha"], note=mv.get("card_alpha_note"))
    for k in ("metallic", "skin_roughness", "cornea", "card_alpha"):
        checks[k]["value"] = None
    extra["timing"] = t
    return checks, finds, extra

