"""Write the wrapped base as a GLB in the target's glTF world.

Skin rows take the wrapped positions. Each eyeball (and cornea) takes the affine map
of its socket (the skin pocket around it): rigid or scaled re-seats sink the eyes and
show the lid lining. Teeth and tongue take the similarity of the skin around the
mouth. Lashes and any other kept mesh follow the skin's displacement field. Meshes
outside the keep rule (clothes, hair cards, beards, brows) are dropped: the naked base.
"""
import re

import numpy as np
from scipy.spatial import cKDTree

from . import glb


def similarity(P, Q):
    """(s, R, t) with Q ~ s R P + t."""
    mp, mq = P.mean(0), Q.mean(0)
    H = (P - mp).T @ (Q - mq)
    U, S, Vt = np.linalg.svd(H)
    D = np.diag([1, 1, np.sign(np.linalg.det(Vt.T @ U.T))])
    R = Vt.T @ D @ U.T
    s = (S * np.diag(D)).sum() / ((P - mp) ** 2).sum()
    return s, R, mq - s * R @ mp


def vnorm(V, Fx, nv):
    fn = np.cross(V[Fx[:, 1]] - V[Fx[:, 0]], V[Fx[:, 2]] - V[Fx[:, 0]])
    N = np.zeros((nv, 3))
    for k in range(3):
        np.add.at(N, Fx[:, k], fn)
    return N / np.maximum(np.linalg.norm(N, axis=1, keepdims=True), 1e-20)


def write(ws, base, Tm, X, X0, reg, target_frame, out_path, base_world_path=None):
    """out_path: the naked wrap in the target's glTF world. base_world_path (optional): the
    same wrap in the base GLB's own world (its frame and units; the similarity `align`
    found is undone), which is what make_target.py --wrapped compares with the posed base."""
    g = base.g
    A = base.V @ Tm[:3, :3].T + Tm[:3, 3]                  # every base row, aligned
    s_al = float(np.cbrt(np.linalg.det(Tm[:3, :3])))
    new = A.copy()
    skin_rows = np.flatnonzero(base.row2s >= 0)
    new[skin_rows] = X[base.row2s[skin_rows]]
    disp = X - X0
    tree = cKDTree(X0)
    eye_c = reg["eye_c"] @ Tm[:3, :3].T + Tm[:3, 3]
    eye_r = reg["eye_r"] * s_al
    keep = set(base.kept_prims(ws.param("keep")))
    skin_set = set(base.prim["skin"] + base.prim["nails"])
    teeth_set = set(base.prim["upper_teeth"] + base.prim["lower_teeth"] + base.prim["tongue"])
    report = {"eyes": {}, "teeth": {}, "dropped": [], "kept": []}
    for k, pr in enumerate(g.prims):
        if k in skin_set:
            continue
        rows = glb.rows_of(g, k)
        mesh = base.meshes[k]
        c0 = A[rows].mean(0)
        if re.match(r"^CC_Base_Eye$", mesh):
            side = 0 if c0[0] < 0 else 1                     # subject's right is -x
            de = np.linalg.norm(X0 - eye_c[side], axis=1) / eye_r[side]
            sock = np.flatnonzero(reg["pocket"] & (de < 1.8))
            Hm = np.c_[X0[sock], np.ones(len(sock))]
            Aff = np.linalg.lstsq(Hm, X[sock], rcond=None)[0]
            # a socket squeezed by the fit can make the map degenerate (an eyeball
            # stretched into a spike): clamp its stretches around their median
            U, sv, Vt = np.linalg.svd(Aff[:3])
            lo, hi = ws.param("eye_stretch")
            med = float(np.median(sv))
            sv_c = np.clip(sv, lo * med, hi * med)
            Aff[:3] = U @ np.diag(sv_c) @ Vt
            Aff[3] = (X[sock] - X0[sock] @ Aff[:3]).mean(0)
            new[rows] = np.c_[A[rows], np.ones(len(rows))] @ Aff
            report["eyes"][base.mats[k]] = {"socket_verts": int(len(sock)), "singular_values": np.round(sv, 3).tolist(),
                                            "clamped": np.round(sv_c, 3).tolist(),
                                            "residual_mm": round(float(np.linalg.norm(Hm @ Aff - X[sock], axis=1).mean()) * 1000, 2)}
        elif k in teeth_set:
            nb = tree.query_ball_point(c0, ws.param("teeth_ball") * reg["teeth_hw"] * s_al)
            s, R, t = similarity(X0[nb], X[nb])
            new[rows] = (s * (R @ A[rows].T)).T + t
            report["teeth"][base.mats[k]] = {"skin_verts": int(len(nb)), "scale": round(float(s), 4)}
        else:
            dk, ik = tree.query(A[rows], k=8)
            w = 1.0 / np.maximum(dk, 1e-4) ** 2
            new[rows] = A[rows] + (w[..., None] * disp[ik]).sum(1) / w.sum(1)[:, None]
    # normals: skin from the welded wrap (no seams at material splits), the rest per primitive
    Nr = np.zeros_like(new)
    Ns = vnorm(X, base.S_F, len(X))
    Nr[skin_rows] = Ns[base.row2s[skin_rows]]
    for k, pr in enumerate(g.prims):
        if k in skin_set:
            continue
        rows = glb.rows_of(g, k)
        f = g.F[pr["f0"]:pr["f0"] + pr["nf"]] - pr["v0"]
        Nr[rows] = vnorm(new[rows], f, len(rows))
    g.set_positions(target_frame.from_rig(new))
    Nw = target_frame.vec_from_rig(Nr)
    g.set_normals(Nw / np.maximum(np.linalg.norm(Nw, axis=1, keepdims=True), 1e-20), np.arange(len(new)))
    drop = [k for k in range(len(g.prims)) if k not in keep]
    report["dropped"] = sorted({base.meshes[k] for k in drop})
    report["kept"] = sorted({base.meshes[k] for k in keep})
    if drop:
        glb.drop_primitives(g, drop)
    g.save(str(out_path))
    if base_world_path is not None:
        # target rig -> base rig (inverse of the align similarity) -> base glTF world
        Ti = np.linalg.inv(Tm)
        g.set_positions(base.frame.from_rig(new @ Ti[:3, :3].T + Ti[:3, 3]))
        Nb = base.frame.vec_from_rig(Nr @ Ti[:3, :3].T)
        g.set_normals(Nb / np.maximum(np.linalg.norm(Nb, axis=1, keepdims=True), 1e-20), np.arange(len(new)))
        g.save(str(base_world_path))
        report["base_world_glb"] = str(base_world_path)
    return new, report
