"""Pull a clean base mesh onto a scan or a generated mesh, keeping the base's vertices, topology, UVs and rig.

  wrap --base basis.npz --target head.obj --pairs pairs.json --out wrapped.npz
--base     .npz from `human basis` (V, F), or an .obj
--target   .obj or .npz; turn a .glb into .obj with `m3d.py export in.glb out.obj`
--pairs    {"points": [{"base": 4131, "target": [x, y, z]}, ...]}  base vertex number (or a face point name such as "nose tip"), target position
           in metres with Z up, as `pick` prints it: not the raw numbers of an .obj file, which has Y up
           6 or more well-spread points. They set scale, rotation and position, then hold their places early on.
--weights  start from a fitted person: without it, the body in the result is the untouched base
--only     keep only these base vertices free: "head" (default for a basis), "body", or "all"; the rest follow smoothly
--keep     names of basis vertex groups that move rigidly (the eye helpers do by default)
The output V fits `human create --verts`, at the size of the base.

Method: similarity from the pairs, then a non-rigid fit that moves each vertex towards the nearest compatible surface
point while a Laplacian term keeps the change smooth; stiffness falls in stages. Points are rejected when normals disagree
or the surface is too far away, so holes and a neck cut in the target roughly keep the base's own shape. Hair that lies close to the head passes for
skin: cut hair, glasses, clothes and made-up surfaces out of the target first.
"""
import argparse

import scipy.sparse as sp
from scipy.sparse.linalg import splu
from scipy.spatial import cKDTree
from util import *

NBODY = 13380


def read(p):
    p = Path(p)
    if p.suffix == ".npz":
        z = np.load(p)
        return z["V"].astype(float), z["F"], dict(z)
    if p.suffix.lower() != ".obj":
        fail(f"{p.name}: give .npz or .obj (m3d.py export in.glb out.obj)")
    V, F = [], []
    for ln in p.read_text(encoding="utf-8", errors="replace").splitlines():
        if ln.startswith("v "):
            V.append([float(x) for x in ln.split()[1:4]])
        elif ln.startswith("f "):
            q = [int(x.split("/")[0]) for x in ln.split()[1:]]
            F.append([i - 1 if i > 0 else len(V) + i for i in q])
    V = np.array(V)
    if len(V):
        V = np.stack([V[:, 0], -V[:, 2], V[:, 1]], 1)  # OBJ is written y-up; this toolkit works z-up
    tri = [(q[0], q[k], q[k + 1]) for q in F for k in range(1, len(q) - 1)]
    return V, np.array(F if len({len(q) for q in F}) == 1 else tri, np.int64), {}


def tris(F):
    if F.shape[1] == 3:
        return F
    T = np.concatenate([F[:, [0, 1, 2]], F[:, [0, 2, 3]]])
    return T[(T[:, 0] != T[:, 1]) & (T[:, 1] != T[:, 2]) & (T[:, 0] != T[:, 2])]


def normals(V, T):
    n, N = np.cross(V[T[:, 1]] - V[T[:, 0]], V[T[:, 2]] - V[T[:, 0]]), np.zeros_like(V)
    for k in range(3):
        np.add.at(N, T[:, k], n)
    return N / np.maximum(np.linalg.norm(N, axis=1, keepdims=True), 1e-15)


def similarity(A, B):
    a, b = A - A.mean(0), B - B.mean(0)
    U, S, W = np.linalg.svd(a.T @ b)
    d = 1. if np.linalg.det(U @ W) >= 0 else -1.
    R = (U @ np.diag([1, 1, d]) @ W).T
    s = (S * [1, 1, d]).sum() / (a ** 2).sum()
    return s, R, B.mean(0) - s * R @ A.mean(0)


def closest(P, V, T, near):
    """Closest point on the triangles around the nearest centroids (exact on those triangles)."""
    best, out, tri = np.full(len(P), np.inf), np.zeros_like(P), np.zeros(len(P), int)
    for k in range(near.shape[1]):
        t = T[near[:, k]]
        a, b, c = V[t[:, 0]], V[t[:, 1]], V[t[:, 2]]
        ab, ac, ap = b - a, c - a, P - a
        d1, d2, d3, d4, d5 = (ab * ab).sum(1), (ab * ac).sum(1), (ac * ac).sum(1), (ap * ab).sum(1), (ap * ac).sum(1)
        den = np.maximum(d1 * d3 - d2 * d2, 1e-30)
        v, w = (d3 * d4 - d2 * d5) / den, (d1 * d5 - d2 * d4) / den
        q = a + v[:, None] * ab + w[:, None] * ac
        bad = (v < 0) | (w < 0) | (v + w > 1)
        if bad.any():  # fall back to the nearest of the three edges
            e = np.full(len(P), np.inf)
            for x, y in ((a, b), (b, c), (a, c)):
                s = np.clip(((P - x) * (y - x)).sum(1) / np.maximum(((y - x) ** 2).sum(1), 1e-30), 0, 1)
                r = x + s[:, None] * (y - x)
                d = ((P - r) ** 2).sum(1)
                k2 = bad & (d < e)
                q[k2], e[k2] = r[k2], d[k2]
        d = ((P - q) ** 2).sum(1)
        m = d < best
        best[m], out[m], tri[m] = d[m], q[m], near[m, k]
    return out, np.sqrt(best), tri


def main():
    ap = argparse.ArgumentParser(prog="wrap", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--base", required=True)
    ap.add_argument("--start", help="start from this .npz V (same vertex order), e.g. an earlier fit")
    ap.add_argument("--weights", help="start from this fit (weights.json of face-fit, face-refine or search), so that the body already fitted is kept")
    ap.add_argument("--target", required=True)
    ap.add_argument("--pairs", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--only", choices=["head", "body", "all"])
    ap.add_argument("--keep", default="helper-l-eye,helper-r-eye,helper-upper-teeth,helper-lower-teeth,helper-tongue")
    ap.add_argument("--detail", type=float, default=.5, help="0 keeps the base's smoothness, 1 follows every bump of the target (and its noise)")
    a = ap.parse_args()
    V, F, B = read(a.base)
    if a.start:
        V = np.load(a.start)["V"].astype(float)
    if a.weights:
        if a.start or "D" not in B:
            fail("--weights needs a --base from `human basis`, and no --start")
        V = weighted(B, a.weights)
    X, G, _ = read(a.target)
    if not len(X) or not len(G):
        fail("the target has no vertices or no faces: a bare cloud of points must be meshed first")
    T, G, basis = tris(F), tris(G), "vg_body" in B
    J = json.loads(Path(a.pairs).read_text(encoding="utf-8"))["points"]
    if len(J) < 6:
        fail("give 6 or more pairs: both eye corners, nose tip, mouth corners and chin at least")
    rows, rhs = [], np.array([p["target"] for p in J], float)
    lmk = None
    for i, p in enumerate(J):
        if isinstance(p["base"], str):
            from face_fit import point_id
            lmk = lmk if lmk is not None else np.load(Path(__file__).parent.parent / "data" / "face_landmarks.npz")
            k = point_id(p["base"])
            rows += [(i, int(v), float(b)) for v, b in zip(lmk["tri"][k], lmk["b"][k])]
        else:
            rows.append((i, int(p["base"]), 1.0))
    L = sp.csr_matrix(([r[2] for r in rows], ([r[0] for r in rows], [r[1] for r in rows])), (len(J), len(V)))
    s, R, t = similarity(L @ V, rhs)
    fit = np.linalg.norm(s * (L @ V) @ R.T + t - rhs, axis=1) / s * 1000
    X = (X - t) @ R / s  # bring the target to the base: every distance below is in base metres
    rhs = (rhs - t) @ R / s
    size = np.ptp(L @ V, axis=0).max()
    only = a.only or ("head" if basis else "all")
    free = np.ones(len(V), bool)
    if basis:
        free = np.arange(len(V)) < NBODY
        if only == "head":
            low = (L @ V)[:, 2].min()
            free &= V[:, 2] > low - .02
            if V[:NBODY, 2].max() - low > .45:
                fail(f"--only head moves everything above the lowest pair, and base vertex {J[int((L @ V)[:, 2].argmin())]['base']} lies {V[:NBODY, 2].max() - low:.2f} m below the crown: drop the pairs below the neck, or use --only all")
    hold = np.full(len(V), 1e-3 if basis else 0.)  # what is not fitted follows its neighbours near the head, and stays put further down
    if basis and only == "head":
        hold[:NBODY] += 10 * np.clip((low - .02 - V[:NBODY, 2]) / .12, 0, 1) ** 2
    TX = X[G]
    NX = np.cross(TX[:, 1] - TX[:, 0], TX[:, 2] - TX[:, 0])
    NX /= np.maximum(np.linalg.norm(NX, axis=1, keepdims=True), 1e-15)
    kd = cKDTree(TX.mean(1))
    n = len(V)
    E = np.unique(np.sort(np.concatenate([T[:, [0, 1]], T[:, [1, 2]], T[:, [0, 2]]]), 1), axis=0)
    # separate shells (eyes, teeth, garment helper) hang on to the nearest body vertices
    if basis:
        hv = np.arange(NBODY, n)
        _, j = cKDTree(V[:NBODY]).query(V[hv], 3)
        E = np.concatenate([E, np.stack([np.repeat(hv, 3), j.ravel()], 1)])
    W = sp.coo_matrix((np.ones(len(E)), (E[:, 0], E[:, 1])), (n, n))
    W = (W + W.T).tocsr()
    Lap = sp.diags(np.asarray(W.sum(1)).ravel()) - W
    Lap = sp.diags(1 / np.maximum(np.asarray(W.sum(1)).ravel(), 1)) @ Lap
    LL = Lap.T @ Lap
    U, hist = np.zeros_like(V), []
    stages = np.geomspace(300, 3 * 10 ** (-1.2 * a.detail), 9)
    for si, al in enumerate(stages):
        for _ in range(4):
            P = V + U
            N = normals(P, T)
            q, d, ti = closest(P, X, G, kd.query(P, 8)[1])
            reach = size * np.interp(si, [0, len(stages) - 1], [.35, .06])
            ok = free & (d < reach) & ((N * NX[ti]).sum(1) > .5)
            w = ok * 1.0 / (1 + (d / (reach * .3)) ** 2)
            # move along the target's normal more than sideways, so vertices do not bunch up
            nn = NX[ti]
            D = q - V
            tgt = U + nn * ((D - U) * nn).sum(1, keepdims=True) * .9 + (D - U) * .1
            lw = 30 * .55 ** si
            fixed = (~free) * hold + 1e-6
            A = (sp.diags(w + fixed) + al * LL + lw * (L.T @ L)).tocsc()
            b = w[:, None] * tgt + lw * (L.T @ (rhs - L @ V))
            U = splu(A).solve(b)
        hist.append(round(1000 * float(np.median(d[ok])) if ok.any() else -1, 3))
    P = V + U
    for g in filter(None, a.keep.split(",")):
        if "vg_" + g in B:
            i = B["vg_" + g]
            c0, c1 = V[i].mean(0), P[i].mean(0)  # rotate about its own centre and move, never stretch
            P[i] = V[i] - c0 + c1 if g.endswith("-eye") else (V[i] - c0) @ similarity(V[i], P[i])[1].T + c1
    q, d, ti = closest(P, X, G, kd.query(P, 8)[1])
    ok = free & (d < size * .06) & ((normals(P, T) * NX[ti]).sum(1) > .5)
    if not ok.any():
        fail("nothing on the base found the target: check the pairs, the units and which way the target faces")
    a0, a1 = (np.linalg.norm(np.cross(Q[T[:, 1]] - Q[T[:, 0]], Q[T[:, 2]] - Q[T[:, 0]]), axis=1) for Q in (V, P))
    n0, n1 = (np.cross(Q[T[:, 1]] - Q[T[:, 0]], Q[T[:, 2]] - Q[T[:, 0]]) for Q in (V, P))
    tb = free[T].all(1)
    flip = int(((n0 * n1).sum(1)[tb] < 0).sum())
    ratio = a1[tb] / np.maximum(a0[tb], 1e-15)
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(a.out, V=P, F=F, covered=ok)
    warn = []
    if fit.max() > .06 * size * 1000:
        warn.append(f"pairs disagree by up to {fit.max():.1f} mm after alignment: check {[J[i]['base'] for i in np.argsort(-fit)[:3]]}")
    if flip > .002 * tb.sum():
        warn.append(f"{flip} triangles turned over: lower --detail or add pairs near the fold")
    if ok.sum() < .6 * free.sum():
        warn.append(f"only {ok.sum() / free.sum():.0%} of the free vertices found the target; the rest only follow their neighbours: compare them with the head before")
    done({"ok": not warn, "out": a.out, "target_times_base_size": round(s, 5), "surface_error_mm": {"median": round(1000 * float(np.median(d[ok])), 3), "p95": round(1000 * float(np.percentile(d[ok], 95)), 3)},
          "covered": round(float(ok.sum() / free.sum()), 3), "pairs_error_mm": round(1000 * float(np.linalg.norm(L @ P - rhs, axis=1).mean()), 2), "turned_over": flip, "area_ratio_p1_p99": np.percentile(ratio, [1, 99]).round(2).tolist(), "median_error_by_stage_mm": hist, "warnings": warn,
          "next": "human create --verts, then lint and compare; a small surface error alone does not show that eyelids and lips landed on eyelids and lips"})


if __name__ == "__main__":
    main()
