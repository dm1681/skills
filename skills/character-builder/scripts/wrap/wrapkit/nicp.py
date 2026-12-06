"""Non-rigid wrap of the base's welded skin onto the target (target rig frame, metres).

Energy per stage, solved per coordinate (area weighted):
  data     base vertex -> closest target point on the data labels (half point-to-plane);
           garment targets sit outfit_offset_mm inward and weigh outfit_weight
  attract  target samples -> closest point on the base (pulls it into ears, fingers)
  outside  base vertices outside the target volume go back onto its skin
  marks    optional landmark pairs (barycentric on the base -> target point)
  smooth   alpha * |S L (X - X0)|^2: cotan Laplacian of the base's rest shape, with a
           per-vertex stiffness S from the topology regions (eye and mouth blocks move
           near-affinely, hands and feet stiff, optional chest band)
Stiffness falls stage by stage (length scale ell -> alpha = ell^4).
"""
import json
import time

import numpy as np
from scipy.sparse import coo_matrix, csr_matrix, diags
from scipy.sparse.linalg import splu

from . import use_cm
from .glb import Caster
from .ws import LABELS

use_cm()
import patchkit as pk  # noqa: E402

DIRS = np.array([[1, 0, 0], [-1, 0, 0], [0, 1, 0], [0, -1, 0], [0, 0, 1], [0, 0, -1]], float) + \
    0.013 * np.array([[0, 1, 2], [2, 0, 1], [1, 2, 0], [0, 2, 1], [1, 0, 2], [2, 1, 0]])   # off-axis: no grazing
DIRS /= np.linalg.norm(DIRS, axis=1, keepdims=True)


def vnormals(X, F):
    fn = np.cross(X[F[:, 1]] - X[F[:, 0]], X[F[:, 2]] - X[F[:, 0]])
    N = np.zeros_like(X)
    for k in range(3):
        np.add.at(N, F[:, k], fn)
    return N / np.maximum(np.linalg.norm(N, axis=1, keepdims=True), 1e-20)


def taubin(X, F, w, rounds, lams=(0.5, -0.53)):
    n = len(X)
    E = np.concatenate([F[:, [0, 1]], F[:, [1, 2]], F[:, [2, 0]]])
    A = coo_matrix((np.ones(len(E) * 2), (np.r_[E[:, 0], E[:, 1]], np.r_[E[:, 1], E[:, 0]])), shape=(n, n)).tocsr()
    A.data[:] = 1.0
    deg = np.asarray(A.sum(1)).ravel()
    Xs = X.copy()
    for _ in range(rounds):
        for lam in lams:
            Xs = Xs + lam * w[:, None] * ((A @ Xs) / deg[:, None] - Xs)
    return Xs


def small_components(X0, F, k=8):
    """(vertex ids, nearest main-surface neighbours, IDW weights) of the skin's small
    disconnected pieces, or None."""
    from scipy.sparse.csgraph import connected_components
    from scipy.spatial import cKDTree
    n = len(X0)
    E = np.concatenate([F[:, [0, 1]], F[:, [1, 2]], F[:, [2, 0]]])
    _, lab = connected_components(coo_matrix((np.ones(len(E)), (E[:, 0], E[:, 1])), shape=(n, n)), directed=False)
    sizes = np.bincount(lab)
    main = np.argmax(sizes)
    idx_s = np.flatnonzero((lab != main) & (sizes[lab] < 0.05 * n))
    if not len(idx_s):
        return None
    idx_m = np.flatnonzero(lab == main)
    d, j = cKDTree(X0[idx_m]).query(X0[idx_s], k=k)
    w = 1.0 / np.maximum(d, 1e-4) ** 2
    return idx_s, idx_m[j], w / w.sum(1, keepdims=True)


def stiffness(ws, reg, n, with_marks=True):
    stiff = 1.0 + (ws.param("limb_stiff") - 1.0) * reg["limb"]
    data_w = 1.0 - (1.0 - ws.param("limb_data")) * reg["limb"]
    stiff = np.where(reg["chest"], np.maximum(stiff, ws.param("chest_stiff")), stiff)
    if ws.param("face_blocks") == "with_marks" and not with_marks:
        return stiff, data_w
    de = reg["eye_d"]
    (s_in, s_out), (r_in, r_out) = ws.param("eye_stiff"), ws.param("eye_stiff_r")
    stiff = np.where(de < r_in, np.maximum(stiff, s_in), np.where(de < r_out, np.maximum(stiff, s_out), stiff))
    n_in, n_out = ws.param("eye_nodata_r")
    data_w = np.where(de < n_in, 0.0, np.where(de < n_out, np.minimum(data_w, ws.param("eye_data_weak")), data_w))
    dm = reg["mouth_d"]
    stiff = np.where(dm < ws.param("mouth_stiff_r"), np.maximum(stiff, ws.param("mouth_stiff")), stiff)
    data_w = np.where(dm < ws.param("mouth_nodata_r"), np.minimum(data_w, ws.param("mouth_data")), data_w)
    data_w = np.where(reg["pocket"], 0.0, data_w)
    return stiff, data_w


def fit(ws, T, labels, X0, F, reg, marks=None, target_eyes=None):
    n = len(X0)
    data_lab = [LABELS[k] for k in ws.param("data_labels")]
    outfit = np.isin(labels, [LABELS[k] for k in ws.param("cloth_labels")])     # targets the skin sits under
    skin_lab = labels == LABELS["skin"]
    use_f = np.flatnonzero(np.isin(labels, data_lab))
    fnT = T.fn
    scnT = Caster(T.V, T.F[use_f])
    off = ws.param("outfit_offset_mm") / 1000
    w_out = ws.param("outfit_weight")
    agree = ws.param("normal_agree")

    rng = np.random.default_rng(0)
    aT = T.area[use_f]
    ns = int(ws.param("attract_samples"))
    fs = use_f[rng.choice(len(use_f), ns, p=aT / aT.sum())]
    bw = rng.dirichlet([1, 1, 1], ns)
    TS = np.einsum("nk,nkc->nc", bw, T.V[T.F[fs]]) - off * outfit[fs][:, None] * fnT[fs]
    TSn = fnT[fs]
    u_area = (aT.sum() / ns) * 0.5            # each sample stands for its share of the target's area
    if target_eyes is not None:
        te = target_eyes[np.isfinite(target_eyes).all(1)]
        if len(te):
            dte = np.min(np.linalg.norm(TS[:, None] - te[None], axis=2), axis=1)
            keep = dte > ws.param("iris_keepout_mm") / 1000
            TS, TSn = TS[keep], TSn[keep]

    X0_orig = X0.copy()
    if ws.param("presmooth"):
        X0 = taubin(X0, F, reg["presmooth_w"], int(ws.param("presmooth")))
        print("presmoothed chest: max move mm %.1f" % (np.linalg.norm(X0 - X0_orig, axis=1).max() * 1000))

    Lc, Mv = pk.cotan_laplacian(X0, F)
    Lc = csr_matrix(Lc)
    Mv = np.maximum(np.asarray(Mv).ravel(), 1e-12)
    Minv = diags(1.0 / Mv)
    stiff, data_w = stiffness(ws, reg, n, marks is not None)
    S = diags(np.sqrt(stiff))
    LtML = (Lc.T @ Minv @ S @ S @ Lc).tocsr()
    pocket = reg["pocket"] if (marks is not None or ws.param("face_blocks") == "always") else np.zeros(n, bool)

    scnAll = Caster(T.V, T.F)

    def outside(Xq):
        votes = np.zeros(len(Xq))
        for dv in DIRS:
            votes += scnAll.count(Xq, np.repeat(dv[None], len(Xq), 0)) % 2 == 0
        return votes >= 4

    # small separate skin pieces (bits inside the eye pockets) have no data and would
    # float free in the solve: they follow the displacement of the nearest main surface
    follow = small_components(X0, F)
    Bl = lam = mtg = None
    if marks is not None:
        mt, mb, mtg, mw = marks["tri"], marks["bary"], marks["tgt"], marks["w"]
        Bl = csr_matrix((mb.ravel(), (np.repeat(np.arange(len(mt)), 3), F[mt].ravel())), shape=(len(mt), n))
        lam = ws.param("mark_weight") * mw

    X = X0.copy()
    log = []
    t0 = time.time()
    for ell_mm, reach_mm, iters in ws.param("stages"):
        alpha = (ell_mm / 1000.0) ** 4
        reach = reach_mm / 1000.0
        for it in range(int(iters)):
            N = vnormals(X, F)
            q, pid, _ = scnT.closest(X)
            fi = use_f[pid]
            nq = fnT[fi]
            q = q - off * outfit[fi][:, None] * nq
            d_ = q - X
            dist = np.linalg.norm(d_, axis=1)
            ok = (dist < reach) & ((N * nq).sum(1) > agree)
            dn = (d_ * nq).sum(1, keepdims=True) * nq
            tgt = X + dn + 0.5 * (d_ - dn)
            w = np.where(ok, 1.0, 0.0) * data_w * np.where(outfit[fi], w_out, 1.0)
            n_out = 0
            if ws.param("outside_pull"):
                ov = outside(X) & (data_w > 0)
                if ov.any():
                    qa, fa, _ = scnAll.closest(X[ov])
                    da = np.linalg.norm(qa - X[ov], axis=1)
                    far = (da > 0.002) & skin_lab[fa]
                    io = np.flatnonzero(ov)[far]
                    tgt[io] = qa[far]
                    w[io] = np.maximum(w[io], 1.0)
                    n_out = int(ov.sum())
            A = diags(Mv * w)
            rhs = (Mv * w)[:, None] * tgt
            scnS = Caster(X, F)
            p2, tri, bary = scnS.closest(TS)
            d2 = np.linalg.norm(TS - p2, axis=1)
            fnS = np.cross(X[F[tri, 1]] - X[F[tri, 0]], X[F[tri, 2]] - X[F[tri, 0]])
            fnS /= np.maximum(np.linalg.norm(fnS, axis=1, keepdims=True), 1e-20)
            ok2 = (d2 < reach) & ((fnS * TSn).sum(1) > agree) & ~pocket[F[tri]].any(1)
            k2 = np.flatnonzero(ok2)
            Bm = csr_matrix((bary[k2].ravel(), (np.repeat(np.arange(len(k2)), 3), F[tri[k2]].ravel())), shape=(len(k2), n))
            A = A + u_area * (Bm.T @ Bm)
            rhs = rhs + u_area * (Bm.T @ TS[k2])
            if Bl is not None:
                A = A + Bl.T @ diags(lam) @ Bl
                rhs = rhs + Bl.T @ (lam[:, None] * mtg)
            if follow is not None:
                idx_s, nb, wnb = follow
                tgt_s = X0[idx_s] + (wnb[..., None] * (X[nb] - X0[nb])).sum(1)
                ws_ = np.zeros(n)
                ws_[idx_s] = Mv[idx_s] * 10.0
                A = A + diags(ws_)
                rhs[idx_s] += ws_[idx_s][:, None] * tgt_s
            K = (A + alpha * LtML).tocsc()
            rhs = rhs + alpha * (LtML @ X0)
            lu = splu(K)
            X = np.stack([lu.solve(rhs[:, c]) for c in range(3)], 1)
            log.append({"ell_mm": ell_mm, "it": it, "data_ok": int(ok.sum()), "attract_ok": int(len(k2)),
                        "outside": n_out,
                        "p50_mm": round(float(np.median(dist[ok])) * 1000, 2) if ok.any() else None,
                        "p90_mm": round(float(np.percentile(dist[ok], 90)) * 1000, 2) if ok.any() else None})
        print(json.dumps(log[-1]), f"{time.time() - t0:.0f}s", flush=True)

    q, _, _ = scnT.closest(X)
    dist = np.linalg.norm(q - X, axis=1)
    bits = reg["tile_bits"]
    res = {}
    for b, nm in ((1, "head"), (2, "body"), (4, "arm"), (8, "leg")):
        m = ((bits & b) > 0) & (reg["limb"] < 0.5) & (data_w > 0)
        if m.any():
            res[nm] = [round(float(np.median(dist[m])) * 1000, 2), round(float(np.percentile(dist[m], 90)) * 1000, 2)]
    m = reg["limb"] >= 0.5
    res["hands_feet"] = [round(float(np.median(dist[m])) * 1000, 2), round(float(np.percentile(dist[m], 90)) * 1000, 2)]
    return X, X0_orig, {"log": log, "residual_mm_p50_p90": res, "seconds": round(time.time() - t0, 1)}


def fair(X, F, band, deg, rings):
    """Re-solve vertices near sharp edges inside `band` (and `rings` around them) as a
    bi-Laplacian surface with everything else fixed."""
    from scipy.sparse.linalg import spsolve
    n = len(X)
    E = np.sort(np.concatenate([F[:, [0, 1]], F[:, [1, 2]], F[:, [2, 0]]]), 1)
    fi = np.tile(np.arange(len(F)), 3)
    key = E[:, 0] * n + E[:, 1]
    o = np.argsort(key)
    ks = key[o]
    same = np.flatnonzero(ks[1:] == ks[:-1])
    a, b = fi[o[same]], fi[o[same + 1]]
    fn = np.cross(X[F[:, 1]] - X[F[:, 0]], X[F[:, 2]] - X[F[:, 0]])
    fn /= np.maximum(np.linalg.norm(fn, axis=1, keepdims=True), 1e-20)
    ang = np.degrees(np.arccos(np.clip((fn[a] * fn[b]).sum(1), -1, 1)))
    ev = E[o[same]]
    inb = band[ev].all(1)
    seed = np.unique(ev[inb & (ang > deg)])
    Adj = coo_matrix((np.ones(len(E) * 2), (np.r_[E[:, 0], E[:, 1]], np.r_[E[:, 1], E[:, 0]])), shape=(n, n)).tocsr()
    reg = np.zeros(n, bool)
    reg[seed] = True
    for _ in range(int(rings)):
        reg |= (Adj @ reg.astype(float)) > 0
    free, fixed = np.flatnonzero(reg), np.flatnonzero(~reg)
    if not len(free):
        return X.copy(), {"seeds": 0, "faired": 0}
    L, M = pk.cotan_laplacian(X, F)
    K = (L.T @ diags(1.0 / np.maximum(M, 1e-12)) @ L).tocsr()
    Kff = K[free][:, free].tocsc()
    rhs = -(K[free][:, fixed] @ X[fixed])
    Xn = X.copy()
    Xn[free] = np.stack([spsolve(Kff, rhs[:, c]) for c in range(3)], 1)
    mv = np.linalg.norm(Xn - X, axis=1)
    return Xn, {"seeds": int(len(seed)), "faired": int(len(free)),
                "move_mm_p50": round(float(np.median(mv[free])) * 1000, 2), "move_mm_max": round(float(mv.max()) * 1000, 2)}


def cloth_clearance(ws, T, labels, X, F, rounds=3, reach=0.03):
    """Keep the skin under the outfit. Skin that pokes out through the cloth (the
    cloth surface lies inward along its normal, seen from the front) or sits less
    than cloth_clearance_mm under it moves inward; the correction is spread over the
    surface so it leaves no dents."""
    clear = ws.param("cloth_clearance_mm") / 1000
    cloth_f = np.flatnonzero(np.isin(labels, [LABELS["outfit"]]))
    if clear <= 0 or not len(cloth_f):
        return X.copy(), {"moved_verts": 0}
    cs = Caster(T.V, T.F[cloth_f])
    nF_ = T.fn[cloth_f]
    # cloth faces away from the cloth's border (> 10 mm): a skin vertex whose closest
    # one is less than the clearance under it (or in front of it) pokes through
    from scipy.spatial import cKDTree
    other = np.flatnonzero(~np.isin(labels, [LABELS["outfit"]]))
    d_b, _ = cKDTree(T.c[other]).query(T.c[cloth_f], distance_upper_bound=0.010)
    inner = cloth_f[~np.isfinite(d_b)]
    cs_in = Caster(T.V, T.F[inner]) if len(inner) else None
    n = len(X)
    E = np.concatenate([F[:, [0, 1]], F[:, [1, 2]], F[:, [2, 0]]])
    A = coo_matrix((np.ones(len(E) * 2), (np.r_[E[:, 0], E[:, 1]], np.r_[E[:, 1], E[:, 0]])), shape=(n, n)).tocsr()
    A.data[:] = 1.0
    deg = np.asarray(A.sum(1)).ravel()
    X = X.copy()
    moved = np.zeros(n, bool)
    for _ in range(rounds):
        N = vnormals(X, F)
        push = np.zeros(n)
        # outside the cloth: inward ray meets the cloth's front side
        t, tri, _ = cs.cast(X, -N)
        hit = np.isfinite(t) & (t < reach)
        front = hit & ((nF_[np.where(hit, tri, 0)] * -N).sum(1) < 0)
        push[front] = t[front] + clear
        # under the cloth but too close: outward ray meets its back side within clear
        t2, tri2, _ = cs.cast(X, N)
        hit2 = np.isfinite(t2) & (t2 < clear)
        back = hit2 & ((nF_[np.where(hit2, tri2, 0)] * N).sum(1) > 0) & ~front
        push[back] = np.maximum(push[back], clear - t2[back])
        if cs_in is not None:
            q, pid, _ = cs_in.closest(X)
            nq = T.fn[inner[pid]]
            dq = np.linalg.norm(X - q, axis=1)
            h = ((X - q) * nq).sum(1)
            poke = (dq < 0.015) & (h > -clear) & ((nq * N).sum(1) > 0.3)
            push[poke] = np.maximum(push[poke], (h[poke] + clear) / np.maximum((nq[poke] * N[poke]).sum(1), 0.3))
        need = push > 1e-5
        if not need.any():
            break
        corr = -push[:, None] * N
        mag = push.copy()
        for _ in range(6):                    # spread, never below the needed push
            sm = (A @ corr) / deg[:, None]
            keep = need & (mag > np.linalg.norm(sm, axis=1))
            corr = np.where(keep[:, None], corr, sm)
        X += corr
        moved |= np.linalg.norm(corr, axis=1) > 1e-5
    return X, {"moved_verts": int(moved.sum())}
