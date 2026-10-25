"""Dress the wrapped base with the target's hair, outfit, trim and accessories: one
extra primitive with the target's material. Both files share the target's glTF world,
so no transform is needed.

Accessory and paint patches join only where they stand proud_mm higher off the
wrapped skin than the target skin around them (gems, chains); patches lying on the
skin (mislabelled skin, painted streaks) would only z-fight with it.

`onto`: dress another model instead, one in the base GLB's world (for example the
posed export of the finished CC5 character, usd_to_glb.py output). The dressing is
moved there through the inverse of the align similarity, and the composite's cloth
clearance (which needs the wrap's own topology) is skipped. This makes the finished,
naked character comparable with reference art that shows hair and clothes: the gate
frames the full-body shot on the silhouette's top row, so a bald model is scaled up.
A CC5 export does not sit exactly in the wrap's world (a morph with refit bones came out
1.2 cm behind and 0.4 cm below it), and hair, brows and beard placed for the wrap then
float off the face or sink into it. With onto_align 'head' (default) the dressing first
moves by the translation that fits the wrap's head skin onto the model's (point-to-surface
ICP, translation only), as the hair layer follows the head bone in an engine.
"""
import json

import numpy as np
from scipy.spatial import cKDTree

from . import glb
from .glb import Caster, mk
from .labels import components
from .bake import welded_normals
from .models import Base, Target
from .nicp import cloth_clearance
from .ws import LABELS


def head_skin(g):
    """(positions, faces) of a GLB's Std_Skin_Head primitives (any _cm or .001 suffix)."""
    _, mats = glb.prim_names(g)
    P, F, off = [], [], 0
    for k, m in enumerate(mats):
        if not m.startswith("Std_Skin_Head"):
            continue
        rows = glb.rows_of(g, k)
        P.append(g.P[rows])
        F.append(g.F[glb.faces_of(g, k)] - rows[0] + off)
        off += len(rows)
    return (np.concatenate(P), np.concatenate(F)) if P else (None, None)


def head_shift(ws, G, rounds=8):
    """Translation (base glTF world) that carries the wrap's head skin onto model G's."""
    W = mk.GLB(str(ws.output("handoff_wrapped_posed")))
    Pw, Fw = head_skin(W)
    Pg, _ = head_skin(G)
    if Pw is None or Pg is None:
        return np.zeros(3), {"skipped": "no Std_Skin_Head in the wrap or the model"}
    Q = Pg[np.linspace(0, len(Pg) - 1, min(6000, len(Pg))).astype(int)]
    cs = Caster(Pw, Fw)
    t = np.zeros(3)
    keep = np.ones(len(Q), bool)
    for r in range(rounds):
        q, _, _ = cs.closest(Q - t)
        d = Q - q
        res = np.linalg.norm(d - t, axis=1)
        if r >= 2:
            keep = res < max(3 * np.median(res), 0.002)       # drop parts the wrap does not share
        t = d[keep].mean(0)
    res = np.linalg.norm(Q - t - cs.closest(Q - t)[0], axis=1)
    return t, {"translation_mm": np.round(t * 1000, 2).tolist(), "points": int(keep.sum()),
               "residual_mm_p50_p90": [round(float(np.percentile(res, 50) * 1000), 2),
                                       round(float(np.percentile(res, 90) * 1000), 2)]}


def run(ws, onto=None, out=None):
    ws.begin("composite_onto" if onto else "composite")
    T = Target(ws.input("target"), ws.input("target_front"))
    labels = np.load(ws.output("labels"))
    d = np.load(ws.output("wrap"))
    X, F = d["V"], d["F"]
    want = [LABELS[k] for k in ws.param("dress_labels")]
    keep = np.isin(labels, [l for l in want if l not in (LABELS["accessory"], LABELS["paint"])])
    # proud test for accessory and paint patches
    test = np.isin(labels, [l for l in want + [LABELS["paint"]] if l in (LABELS["accessory"], LABELS["paint"])])
    info = {"tested_patches": 0, "kept_patches": 0}
    if test.any():
        fa, fb = T.welded_adjacency()
        comp = components(len(T.F), fa, fb, test)
        ft = np.flatnonzero(test)
        cs = Caster(X, F)
        fnX = np.cross(X[F[:, 1]] - X[F[:, 0]], X[F[:, 2]] - X[F[:, 0]])
        fnX /= np.maximum(np.linalg.norm(fnX, axis=1, keepdims=True), 1e-20)

        def offset(faces):
            """Signed height of target faces above the wrapped skin."""
            q, tri, _ = cs.closest(T.c[faces])
            return ((T.c[faces] - q) * fnX[tri]).sum(1)
        # proudness is measured against the target skin around each patch, so a
        # fit residual (wrap a little inside the target) does not make skin "proud"
        skin_f = np.flatnonzero(labels == LABELS["skin"])
        tree = cKDTree(T.c[skin_f])
        dn, jn = tree.query(T.c[ft], k=6, distance_upper_bound=0.015)
        ids, inv = np.unique(comp[ft], return_inverse=True)
        h_patch = offset(ft)
        area = np.bincount(inv, weights=T.area[ft])
        ok = np.zeros(len(ids), bool)
        nb_all = np.where(np.isfinite(dn), jn, -1)
        for i in range(len(ids)):
            m = inv == i
            nb = np.unique(nb_all[m][nb_all[m] >= 0])
            if not len(nb):
                ok[i] = True               # surrounded by non-skin (on cloth or hair): keep
                continue
            h_nb = offset(skin_f[nb[:400]])
            ok[i] = (np.median(h_patch[m]) - np.median(h_nb) > ws.param("proud_mm") / 1000) and \
                area[i] * 1e4 >= ws.param("dress_min_cm2")
        keep[ft[ok[inv]]] = True
        info = {"tested_patches": int(len(ids)), "kept_patches": int(ok.sum()),
                "kept_area_cm2": round(float(area[ok].sum() * 1e4), 1), "dropped_area_cm2": round(float(area[~ok].sum() * 1e4), 1)}
    fk = np.flatnonzero(keep)

    def same(P):
        return P

    to_dst, nrm_dst = same, same
    if onto:
        # target glTF world -> target rig -> base rig (inverse align similarity) -> base glTF world
        G = mk.GLB(str(onto))
        bf = Base(ws.input("base"), ws.input("base_front")).frame
        Ti = np.linalg.inv(np.load(ws.output("align"))["Tm"])

        shift = np.zeros(3)
        if ws.param("onto_align") == "head":
            shift, info["onto_align"] = head_shift(ws, G)

        def to_dst(P):
            return bf.from_rig(T.frame.to_rig(P) @ Ti[:3, :3].T + Ti[:3, 3]) + shift

        def nrm_dst(N):
            n = bf.vec_from_rig(T.frame.vec_to_rig(N) @ Ti[:3, :3].T)
            return n / np.maximum(np.linalg.norm(n, axis=1, keepdims=True), 1e-20)
        info["onto"] = str(onto)
        info["cloth_clearance"] = "skipped (another model's topology)"
    else:
        src = ws.output("naked") if ws.has_output("naked") else ws.output("naked_geometry")
        G = mk.GLB(str(src))
        # the composite's body only: skin poking through the outfit goes under it
        Xc, info["cloth_clearance"] = cloth_clearance(ws, T, labels, X, F)
    if not onto and info["cloth_clearance"]["moved_verts"]:
        base = Base(ws.input("base"), ws.input("base_front"))
        _, gm = glb.prim_names(G)
        Nc = welded_normals(Xc, F)
        for k in base.prim["skin"] + base.prim["nails"]:
            if base.mats[k] not in gm:
                continue
            rows_g = glb.rows_of(G, gm.index(base.mats[k]))
            wid = base.row2s[glb.rows_of(base.g, k)]
            G.set_positions(T.frame.from_rig(Xc[wid]), rows_g)
            Nw = T.frame.vec_from_rig(Nc[wid])
            G.set_normals(Nw / np.maximum(np.linalg.norm(Nw, axis=1, keepdims=True), 1e-20), rows_g)
    for k in np.unique(T.face_prim[fk]):
        sel = fk[T.face_prim[fk] == k]
        rows, Fl = np.unique(T.F[sel], return_inverse=True)
        Fl = Fl.reshape(-1, 3).astype(np.uint32)
        pj = glb.prim_json(T.g, k)
        mat = glb.copy_material(T.g, pj["material"], G) if "material" in pj else None
        attrs = {"POSITION": G.add_accessor(to_dst(T.g.P[rows]).astype(np.float32), 34962, minmax=True),
                 "NORMAL": G.add_accessor(nrm_dst(T.g.N[rows]).astype(np.float32), 34962),
                 "TEXCOORD_0": G.add_accessor(T.g.UV[rows].astype(np.float32), 34962)}
        prim = {"attributes": attrs, "indices": G.add_accessor(Fl.reshape(-1), 34963)}
        if mat is not None:
            prim["material"] = mat
        G.js["meshes"].append({"name": "Target_Dressing", "primitives": [prim]})
        G.js["nodes"].append({"name": "Target_Dressing", "mesh": len(G.js["meshes"]) - 1})
        G.js["scenes"][G.js.get("scene", 0)]["nodes"].append(len(G.js["nodes"]) - 1)
    out = out or ws.p("out", "dressed.glb")
    G.save(str(out))
    info["dressing_faces"] = int(len(fk))
    info["labels"] = {k: int((labels[fk] == v).sum()) for k, v in LABELS.items() if (labels[fk] == v).any()}
    if onto:
        info["out"] = str(out)
        ws.set_derived("composite_onto", info)
    else:
        ws.set_output("dressed", out)
        ws.set_derived("composite", info)
    print(json.dumps(info, indent=1))
    ws.end(info)
