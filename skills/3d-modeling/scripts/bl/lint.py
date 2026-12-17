"""Audit a model without rendering it. Every finding has a place, a number, a limit and a fix.

FAIL  breaks the asset or contradicts the spec.   WARN  usually wrong; fix or allow it in the spec with a reason.
NOTE  a measurement that has no universal limit.
"""
import argparse, fnmatch, functools, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
from common import *
from mathutils.bvhtree import BVHTree
from mathutils.geometry import convex_hull_2d

F = []


def add(sev, check, part, msg, value=None, limit=None, at=None, fix=None):
    F.append({k: v for k, v in dict(severity=sev, check=check, part=part, message=msg, value=value, limit=limit, at=None if at is None else np.round(np.asarray(at, float), 4).tolist(), fix=fix).items() if v is not None})


class Part:
    """One spec part: a single object, or several objects that share a name pattern."""

    def __init__(self, name, obs, spec):
        self.name, self.obs, self.spec = name, obs, spec
        self.A = [Arrays(o) for o in obs]
        n = 0
        V, T, PN = [], [], []
        for a in self.A:
            V.append(a.V); T.append(a.T + n); n += len(a.V); PN.append(a.PN)
        self.V = np.concatenate(V) if V else np.zeros((0, 3))
        self.finite = bool(np.isfinite(self.V).all())
        self.V = np.nan_to_num(self.V, posinf=0, neginf=0)
        self.T = np.concatenate(T) if T else np.zeros((0, 3), int)
        self.PN = np.concatenate(PN) if PN else np.zeros(0, int)
        self.diag = float(np.linalg.norm(np.ptp(self.V, 0))) if len(self.V) else 0.0
        # Weld by position: exporters split vertices at UV seams and sharp edges, and those are not holes.
        q = np.round(self.V / max(self.diag * 1e-6, 1e-9)).astype(np.int64)
        _, first, inv = np.unique(q, axis=0, return_index=True, return_inverse=True)
        self.W, self.WT = self.V[first], inv.reshape(-1)[self.T]
        ok = (self.WT[:, 0] != self.WT[:, 1]) & (self.WT[:, 1] != self.WT[:, 2]) & (self.WT[:, 0] != self.WT[:, 2])
        self.collapsed = int((~ok).sum())
        self.WT = self.WT[ok]
        a, b, c = (self.W[self.WT[:, i]] for i in range(3))
        n_ = np.cross(b - a, c - a)
        l = np.linalg.norm(n_, axis=1)
        self.N, self.Ar = n_ / np.maximum(l, 1e-30)[:, None], l / 2
        self.bvh = BVHTree.FromPolygons(self.W.tolist(), self.WT.tolist()) if len(self.WT) else None
        e = np.sort(np.concatenate([self.WT[:, [0, 1]], self.WT[:, [1, 2]], self.WT[:, [2, 0]]]), 1)
        d = np.concatenate([self.WT[:, 0] < self.WT[:, 1], self.WT[:, 1] < self.WT[:, 2], self.WT[:, 2] < self.WT[:, 0]])
        f = np.tile(np.arange(len(self.WT)), 3)
        self.E, ix, self.deg = np.unique(e, axis=0, return_inverse=True, return_counts=True) if len(e) else (e, np.zeros(0, int), np.zeros(0, int))
        o = np.argsort(ix.reshape(-1), kind="stable")
        ix, f, d = ix.reshape(-1)[o], f[o], d[o]
        st = np.searchsorted(ix, np.arange(len(self.E)))
        two = np.where(self.deg == 2)[0]
        self.two, self.f1, self.f2 = two, f[st[two]], f[st[two] + 1]
        self.same_dir = d[st[two]] == d[st[two] + 1]
        rim = self.W[self.E[self.deg == 1]]
        self.whole = len(rim) == 0  # no boundary at all
        # a bust open at the neck has an inside, a lampshade, a cup of one wall or a head of hair cards has none
        self.volume = self.whole or not spec.get("self_intersects") and float(np.linalg.norm(rim[:, 0] - rim[:, 1], axis=1).sum()) < 1.2 * self.diag

    @functools.cached_property
    def shells(self):
        return self.islands()

    def islands(self):
        if len(self.W) >= 400000:
            return None
        p = np.arange(len(self.W))
        def root(x):
            while p[x] != x:
                p[x] = p[p[x]]; x = p[x]
            return x
        for a, b in self.E:
            ra, rb = root(a), root(b)
            if ra != rb:
                p[ra] = rb
        return np.array([root(i) for i in range(len(p))])


def inside(bvh, p, dirs=((0.577, 0.51, 0.637), (-0.71, 0.31, 0.63), (0.2, -0.9, -0.387))):
    vote = 0
    for d in dirs:
        o, d, n = Vector(p), Vector(d).normalized(), 0
        while n < 200:
            h = bvh.ray_cast(o, d)
            if h[0] is None:
                break
            n += 1
            o = h[0] + d * 1e-6
        vote += n % 2
    return vote >= 2


def gap_and_depth(a, b, limit=4000, enough=0.0):
    """Smallest distance between two parts, and how deep one sits in the other."""
    best, at, deep, dat = 1e9, None, 0.0, None
    hit = bool(a.bvh.overlap(b.bvh))
    for p, q in ((a, b), (b, a)):
        lo, hi = q.W.min(0) - 0.02 * q.diag - 1e-3, q.W.max(0) + 0.02 * q.diag + 1e-3
        I = np.where(((p.W > lo) & (p.W < hi)).all(1))[0]
        if not len(I):
            I = np.array([np.linalg.norm(p.W - (lo + hi) / 2, axis=1).argmin()])
        if len(I) > limit:
            I = I[np.linspace(0, len(I) - 1, limit).astype(int)]
        sunk = q.volume and hit or q.whole and (p.W > q.W.min(0)).all() and (p.W < q.W.max(0)).all() and inside(q.bvh, p.W[0])  # swallowed whole, it crosses nothing
        for i in I:
            co, no, ix, d = q.bvh.find_nearest(Vector(p.W[i]))
            if co is None:
                continue
            if d < best:
                best, at = d, p.W[i]
            if sunk and d > deep and (Vector(p.W[i]) - co).dot(no) < 0 and inside(q.bvh, p.W[i]):
                deep, dat = d, p.W[i]
    if not hit and best > enough:  # crossing bars are nearest half way along their edges, far from any corner
        near = [(best, at)]
        for p, q in ((a, b), (b, a)):
            lo, hi = q.W.min(0) - best, q.W.max(0) + best
            E = p.E[((np.minimum(p.W[p.E[:, 0]], p.W[p.E[:, 1]]) < hi) & (np.maximum(p.W[p.E[:, 0]], p.W[p.E[:, 1]]) > lo)).all(1)]
            if len(E) > limit // 2:
                E = E[np.linspace(0, len(E) - 1, limit // 2).astype(int)]
            s, v = p.W[E[:, 0]], p.W[E[:, 1]] - p.W[E[:, 0]]
            with np.errstate(divide="ignore", invalid="ignore"):  # the stretch of each edge that passes the other part's box
                u = np.sort(np.stack([(lo - s) / v, (hi - s) / v]), 0)
            f, g = np.nan_to_num(u[0], nan=-1e9).max(1).clip(0, 1), np.nan_to_num(u[1], nan=1e9).min(1).clip(0, 1)
            for k in (.1, .5, .9):
                for x in (s + v * (f + (g - f) * k)[:, None])[f < g]:
                    near.append((q.bvh.find_nearest(Vector(x))[3], x))
        for _, x in sorted(near, key=lambda r: r[0])[:12]:
            x = Vector(x)
            for _ in range(40):  # to and fro between the two surfaces, each time to the nearest point
                y = b.bvh.find_nearest(x)[0]
                z, _, _, r = a.bvh.find_nearest(y)
                done, x = (z - x).length < 1e-7, z
                if done:
                    break
            if r < best:
                best, at = r, np.array(x)
    if hit:  # two bars can cross with no corner of one inside the other: follow the edges that go in and come out
        pairs = np.array(a.bvh.overlap(b.bvh))
        for p, q, F in ((a, b, pairs[:, 0]), (b, a, pairs[:, 1])):
            T = p.WT[np.unique(F)]
            E = np.unique(np.sort(np.concatenate([T[:, [0, 1]], T[:, [1, 2]], T[:, [2, 0]]]), 1), axis=0)
            if len(E) > limit:
                E = E[np.linspace(0, len(E) - 1, limit).astype(int)]
            for s, e in E:
                s, e = Vector(p.W[s]), Vector(p.W[e])
                L = (e - s).length
                if L < 1e-9:
                    continue
                d, t, cut = (e - s) / L, 0.0, []
                while len(cut) < 50:
                    h = q.bvh.ray_cast(s + d * t, d, L - t)
                    if h[0] is None:
                        break
                    t += h[3]
                    cut.append(t)
                    t += 1e-6
                    if t >= L:
                        break
                for u, v in zip(cut, cut[1:]):
                    m = s + d * ((u + v) / 2)
                    co, no, _, r = q.bvh.find_nearest(m)
                    if q.volume and r > deep and (m - co).dot(no) < 0 and inside(q.bvh, m):
                        deep, dat = r, np.array(m)
    return (0.0 if hit else best), at, deep, dat, hit


def geometry(p, px, cls):
    s = p.spec
    if not p.finite:
        add("FAIL", "finite", p.name, "coordinates contain NaN or infinity", fix="rebuild the part; a modifier or division produced invalid numbers")
        return
    if not len(p.T):
        add("FAIL", "empty", p.name, "part has no faces", fix="the object exists but its geometry was lost; rebuild it")
        return
    thin = int((p.Ar < (p.diag * 1e-6) ** 2).sum()) + p.collapsed
    if thin:
        add("WARN" if thin < 0.002 * len(p.T) else "FAIL", "degenerate", p.name, "zero-area triangles", thin, 0, fix="bmesh.ops.dissolve_degenerate, then weld by distance")
    closed = s.get("closed", True)
    op, nm = p.deg == 1, p.deg > 2
    if op.any() and closed:
        e = p.E[op]
        add("FAIL", "open_edges", p.name, "holes: boundary edges on a part declared closed", int(op.sum()), 0, p.W[e[0, 0]], 'close the hole, or set "closed": false with a reason (cloth, cards, planes)')
    if nm.any():
        add("FAIL", "non_manifold", p.name, "edges shared by more than two faces", int(nm.sum()), 0, p.W[p.E[nm][0, 0]], "remove internal faces left by joins or booleans")
    if len(p.two):
        bad = p.same_dir
        if bad.any():
            add("FAIL", "normals_mixed", p.name, "neighbouring faces point opposite ways", int(bad.sum()), 0, p.W[p.E[p.two[bad][0], 0]], "bmesh.ops.recalc_face_normals on the whole shell")
    if closed and not op.any() and not (len(p.two) and p.same_dir.any()):
        vt, bad = np.einsum("ij,ij->i", p.W[p.WT[:, 0]], np.cross(p.W[p.WT[:, 1]], p.W[p.WT[:, 2]])) / 6, None
        if vt.sum() < 0:
            bad = vt.sum()
        elif p.shells is not None:  # a big sound shell must not hide a small one that is inside out
            of = p.shells[p.WT[:, 0]]
            ids, ix = np.unique(of, return_inverse=True)
            vs = np.bincount(ix.reshape(-1), vt)
            for i in ids[vs < -1e-12][:50] if len(ids) > 1 else ():
                rest = BVHTree.FromPolygons(p.W.tolist(), p.WT[of != i].tolist())
                if not inside(rest, p.W[p.WT[of == i][0, 0]]):  # inside another shell it is the wall of a hollow
                    bad = vs[ids == i][0]
                    break
        if bad is not None:
            add("FAIL", "inside_out", p.name, "closed shell has inward normals", round(float(bad) * 1e6, 3), "> 0 cm3", fix="flip the normals; a negative object scale also causes this")
    for a in p.A:
        used = np.zeros(len(a.V), bool); used[a.T.ravel()] = True
        if (~used).sum():
            add("WARN", "loose", a.name, "vertices without faces", int((~used).sum()), 0, a.V[~used][0], "delete loose geometry")
    if len(p.two):
        na, nb = p.N[p.f1], p.N[p.f2]
        th = np.degrees(np.arctan2(np.linalg.norm(np.cross(na, nb), axis=1), (na * nb).sum(1)))
        E = p.E[p.two]; L = np.linalg.norm(p.W[E[:, 0]] - p.W[E[:, 1]], axis=1)
        sm = (th > 0.5) & (th < 40)
        if px and sm.any():  # flat facets on a surface meant to be round: chord x angle / 8, seen at the closest view
            w = 2 * np.minimum(p.Ar[p.f1], p.Ar[p.f2]) / np.maximum(L, 1e-12)  # the narrower side: a round next to a wide flat face is not a wide facet
            sag = w * np.radians(th) / 8 * 1000 * px
            frac = float(L[sm & (sag > 1)].sum() / L[sm].sum())
            if frac > 0.05:
                i = np.where(sm)[0][sag[sm].argmax()]
                add("WARN", "faceting", p.name, f"facets bulge over 1 px on {frac:.0%} of curved edge length at {px} px/mm", round(float(sag[sm].max()), 2), "1 px on 5%", p.W[E[i, 0]], "more segments or a subdivision level; n >= pi/acos(1-e/r) for radius r and error e")
        rz = th > 50
        seen = L * 1000 * (px or 1) > 8
        if (rz & seen).any():
            i = np.where(rz & seen)[0]
            add("NOTE" if cls == "organic" and not s.get("hard") else "WARN", "razor_edges", p.name, f"edges turn over 50 degrees with no bevel ({L[i].sum():.3f} m in total)", int(len(i)), 0, p.W[E[i[L[i].argmax()], 0]], "Bevel modifier, 2-3 segments, width from the real material; knives are allowed by name")
    quad = float((p.PN == 4).mean()) if len(p.PN) else 0
    if s.get("deforms"):
        ng = int((p.PN > 4).sum())
        if ng:
            add("FAIL", "ngons_deform", p.name, "n-gons in a deforming part", ng, 0, fix="retopologise; an n-gon triangulates differently in every pose")
        add("NOTE", "topology", p.name, "share of quads in a deforming part (flow is judged by pose-test)", round(quad, 3))


uncrossed = []  # parts too dense for that test


def crossing(p):
    """Faces of one part that cut through each other."""
    if not p.bvh or p.spec.get("self_intersects"):
        return
    if len(p.WT) > 400000:
        uncrossed.append(p.name)
        return
    q = np.array(p.bvh.overlap(p.bvh), int).reshape(-1, 2)
    q = q[q[:, 0] < q[:, 1]]
    if len(q):
        A, B = p.WT[q[:, 0]], p.WT[q[:, 1]]
        q = q[~(A[:, :, None] == B[:, None, :]).any((1, 2))]
    if len(q):
        bad = np.unique(q)
        share = p.Ar[bad].sum() / p.Ar.sum()
        add("WARN" if share > .001 else "NOTE", "self_intersection", p.name, f"faces cut through other faces of the same part ({share:.2%} of its area)", int(len(bad)), 0, p.W[p.WT[q[0, 0]]].mean(0), 'separate them, or union the shells; "self_intersects": true where it is meant')


def mirror(p):
    if not len(p.W):
        return
    k = "xyz".index(p.spec["symmetric"])
    from mathutils.kdtree import KDTree
    t = KDTree(len(p.W))
    for i, v in enumerate(p.W):
        t.insert(v, i)
    t.balance()
    M = p.W[:: max(1, len(p.W) // 4000)].copy()
    M[:, k] *= -1
    d = np.array([t.find(v)[2] for v in M])
    if np.percentile(d, 99) > max(.0005, .002 * p.diag):
        add("WARN", "asymmetric", p.name, f"declared symmetric across {'xyz'[k]} = 0, but is not", f"{np.percentile(d, 99) * 1000:.1f} mm", f"{max(.5, 2 * p.diag):.1f} mm", M[d.argmax()], "rebuild one side with a Mirror modifier")


def shading_normals(ob):
    ev = ob.evaluated_get(bpy.context.evaluated_depsgraph_get())
    me = ev.to_mesh()
    n = len(me.loops)
    if not n:
        return ev.to_mesh_clear()
    cn = np.empty(n * 3, np.float32); me.corner_normals.foreach_get("vector", cn); cn = cn.reshape(-1, 3)
    pn = np.empty(len(me.polygons) * 3, np.float32); me.polygons.foreach_get("normal", pn); pn = pn.reshape(-1, 3)
    lt = _get(me.polygons, "loop_total", len(me.polygons), np.int32)
    d = (cn * np.repeat(pn, lt, 0)).sum(1)
    ar = np.repeat(_get(me.polygons, "area", len(me.polygons), np.float32) / lt, lt)
    back = float(ar[d < 0].sum() / max(ar.sum(), 1e-12))  # by area: slivers do not show
    if back > 0.001:
        f = int(np.repeat(np.arange(len(lt)), lt)[np.where(d < 0, ar, 0).argmax()])
        add("FAIL", "shading_normals", ob.name, "stored normals point behind their face", round(back, 4), 0.001, ob.matrix_world @ me.polygons[f].center, "mark edges over 50 degrees sharp, or clear custom normals made before the last geometry edit")
    ev.to_mesh_clear()


from common import _get


def textures(p, px):
    """UV and material checks for one part."""
    for a, ob in zip(p.A, p.obs):
        imgs = []
        used = sorted(set(a.PM.tolist()))
        if not a.mats or any(i >= len(a.mats) or a.mats[i] is None for i in used):
            add("WARN", "material_missing", a.name, "faces without a material", fix="assign a material to every slot in use")
        for i in used:
            if i < len(a.mats) and a.mats[i]:
                imgs += [(i, im) for im in shader(a.mats[i], a.name, p.spec)]
        if not imgs:
            add("NOTE", "uv_unchecked", a.name, "no image textures yet, so its UVs were not looked at: lint again after `bake`")
            continue
        if not a.uv:
            add("FAIL", "uv_missing", a.name, "image textures but no UV map", fix="unwrap before texturing")
            continue
        uv = a.uv[a.uv_active or next(iter(a.uv))][a.TL]
        X = a.V[a.T]
        e1, e2 = X[:, 1] - X[:, 0], X[:, 2] - X[:, 0]
        A3 = np.linalg.norm(np.cross(e1, e2), axis=1) / 2
        u1, u2 = uv[:, 1] - uv[:, 0], uv[:, 2] - uv[:, 0]
        Au = np.abs(u1[:, 0] * u2[:, 1] - u1[:, 1] * u2[:, 0]) / 2
        ok = A3 > 1e-14
        dead = float(A3[ok & (Au < 1e-12)].sum() / max(A3.sum(), 1e-30))
        if dead > 0.001:
            add("FAIL", "uv_collapsed", a.name, "surface area with no UV area (one texel smeared over it)", round(dead, 4), 0.001, fix="unwrap those faces")
        g = ok & (Au > 1e-12)
        if not g.any():
            continue
        # singular values of the surface -> UV map: their ratio is the stretch
        x = e1[g] / np.linalg.norm(e1[g], axis=1, keepdims=True)
        n = np.cross(e1[g], e2[g]); n /= np.linalg.norm(n, axis=1, keepdims=True)
        y = np.cross(n, x)
        P = np.stack([np.stack([(e1[g] * x).sum(1), (e2[g] * x).sum(1)], 1), np.stack([(e1[g] * y).sum(1), (e2[g] * y).sum(1)], 1)], 1)
        sv = np.linalg.svd(np.stack([u1[g], u2[g]], 2) @ np.linalg.inv(P), compute_uv=False)
        r = sv[:, 0] / np.maximum(sv[:, 1], 1e-12)
        o = np.argsort(r); cw = np.cumsum(A3[g][o]) / A3[g].sum()
        st = float(r[o][np.searchsorted(cw, 0.95)])
        if st > 2:
            add("WARN", "uv_stretch", a.name, "texture is pulled out of shape on 5% of the surface", round(st, 2), 2, fix="add seams where the form turns, then unwrap again")
        W, H = max((im.size[0] * im.size[1], im.size[0], im.size[1]) for _, im in imgs)[1:]
        dens = np.sqrt(Au[g] * W * H / A3[g]) / 1000
        o = np.argsort(dens); cw = np.cumsum(A3[g][o]) / A3[g].sum()
        med, low = (float(dens[o][np.searchsorted(cw, q)]) for q in (0.5, 0.05))
        if px and med < px * 0.67:
            add("WARN", "texel_density", a.name, f"median {med:.2f} texels/mm under the {px} px/mm the closest view needs", round(med, 2), px, fix="larger map, more UV area, or a tiling detail layer")
        else:
            add("NOTE", "texel_density", a.name, "median and 5th-percentile texels per mm", [round(med, 2), round(low, 2)])
        ov = 0 if p.spec.get("uv_shared") else overlap(uv[g])
        if ov is None:
            add("WARN", "uv_overlap", a.name, "not measured: the UVs spread over more than eight tiles", fix='pack the islands, or declare "uv_shared": true for a tiled part')
        elif ov > 0.002:
            add("WARN", "uv_overlap", a.name, "UV area used by more than one face", round(ov, 4), 0.002, fix='separate the islands, or declare "uv_shared": true for mirrored or tiled parts')


def overlap(uv, n=1024):
    """Fraction of covered texel centres that lie in two or more triangles; None when they spread too far to count."""
    uv = (uv - np.floor(uv.min((0, 1)))) * n
    if uv.max() > 8 * n:
        return None
    w = int(np.ceil(uv.max())) + 1
    work = np.ptp(uv, 1).max(1) ** 2
    if work.sum() > 2e8 and n > 128:  # a quarter of a million hair cards: a coarser grid answers the same question
        return overlap(uv / n, n // 2)
    cnt = np.zeros(w * w, np.int32)
    lo, hi = np.floor(uv.min(1) - 0.5).astype(int) + 1, np.floor(uv.max(1) - 0.5).astype(int)
    sz = np.maximum(hi - lo + 1, 0).max(1)
    for k in sorted(set(2 ** np.ceil(np.log2(np.maximum(sz[sz > 0], 1))).astype(int))):
        I = np.where((sz > k // 2) & (sz <= k))[0]
        gx, gy = np.meshgrid(np.arange(k), np.arange(k))
        G = np.stack([gx.ravel(), gy.ravel()], 1)
        for J in np.array_split(I, max(1, len(I) * k * k // 4_000_000 + 1)):
            c = lo[J][:, None] + G[None]
            q = c + 0.5
            a, b, d = (uv[J, i][:, None] for i in range(3))
            cr = lambda p, r, s: (r[..., 0] - p[..., 0]) * (s[..., 1] - p[..., 1]) - (r[..., 1] - p[..., 1]) * (s[..., 0] - p[..., 0])
            s1, s2, s3 = cr(a, b, q), cr(b, d, q), cr(d, a, q)
            m = ((s1 > 0) & (s2 > 0) & (s3 > 0)) | ((s1 < 0) & (s2 < 0) & (s3 < 0))
            cc = c[m]
            np.add.at(cnt, cc[:, 1] * w + cc[:, 0], 1)
    return float((cnt > 1).sum() / max((cnt > 0).sum(), 1))


DATA = {"Roughness", "Metallic", "Normal", "Specular IOR Level", "Coat Weight", "Coat Roughness", "Sheen Weight", "Subsurface Weight", "Transmission Weight", "Alpha", "Anisotropic", "Height", "Fac", "Factor"}


def upstream(sock, seen=None, data=False):
    """(image node, output name, does it carry data here) for every image feeding a socket: a mask that mixes colours is data."""
    seen = set() if seen is None else seen
    for l in sock.links:
        n = l.from_node
        if n in seen:
            continue
        seen.add(n)
        if n.type == "TEX_IMAGE":
            yield n, l.from_socket.name, data
        for s in n.inputs:
            yield from upstream(s, seen, data or s.name in DATA or s.name in ("Vector", "Scale", "Strength"))



def texels(s):
    """A sample of the image wired straight into a socket, as linear values, or None."""
    if not s.is_linked:
        return None
    n, ch = s.links[0].from_node, None
    if n.type == "SEPARATE_COLOR" and n.inputs[0].is_linked:  # glTF packs roughness in green and metallic in blue
        ch = {"Red": 0, "Green": 1, "Blue": 2}.get(s.links[0].from_socket.name, 0)
        n = n.inputs[0].links[0].from_node
    if n.type != "TEX_IMAGE" or not n.image or not all(n.image.size):
        return None
    c = n.image.channels
    p = np.empty(n.image.size[0] * n.image.size[1] * c, np.float32)
    n.image.pixels.foreach_get(p)
    p = p.reshape(-1, c)[::max(1, len(p) // c // 50000)]
    if c == 4 and (p[:, 3] > .5).any():
        p = p[p[:, 3] > .5]
    p = p[:, :3] if c > 2 else np.repeat(p[:, :1], 3, 1)
    p = p if n.image.colorspace_settings.is_data else np.where(p <= .04045, p / 12.92, ((p + .055) / 1.055) ** 2.4)
    return p if ch is None else np.repeat(p[:, ch:ch + 1], 3, 1)


_shaded = {}


def shader(m, part, spec):
    k = m.name, bool(spec.get("uniform_roughness"))  # what one part may do, another that shares its material may not
    if k in _shaded:
        return _shaded[k]
    ims = _shaded[k] = []
    if not m.node_tree:
        return ims
    for b in shaders(m):
        g = lambda k: b.inputs.get(k)
        for s in b.inputs:
            for n, out, data in upstream(s):
                if not n.image:
                    add("FAIL", "image_missing", part, f"{m.name}: image node feeding {s.name} has no image", fix="load the file or remove the node")
                    continue
                if all(n.image.size):
                    ims.append(n.image)
                if n.image.source == "FILE" and not n.image.packed_file and not Path(bpy.path.abspath(n.image.filepath)).exists():
                    add("FAIL", "image_missing", part, f"{m.name}: file not found: {n.image.filepath}", fix="pack images or repair the path")
                cs = n.image.colorspace_settings
                if (data or s.name in DATA) and out == "Color" and not cs.is_data:
                    add("FAIL", "colour_space", part, f"{m.name}: {s.name} reads '{n.image.name}' as {cs.name}", cs.name, "Non-Color", fix="image.colorspace_settings.name = 'Non-Color'")
                if s.name in ("Base Color", "Emission Color") and not data and cs.is_data and out == "Color":
                    add("WARN", "colour_space", part, f"{m.name}: {s.name} reads '{n.image.name}' as data", cs.name, "sRGB", fix="use sRGB for 8-bit colour images")
        nn = g("Normal")
        if nn and nn.is_linked and nn.links[0].from_node.type == "TEX_IMAGE":
            add("FAIL", "normal_map_node", part, f"{m.name}: image wired straight into Normal", fix="put a Normal Map node between them")
        me, ba, ro = g("Metallic"), g("Base Color"), g("Roughness")
        if me and not me.is_linked and 0.05 < me.default_value < 0.95:
            add("WARN", "metallic", part, f"{m.name}: metallic {me.default_value:.2f} is neither metal nor not", round(me.default_value, 2), "0 or 1", fix="choose 0 or 1; mask dirt and paint with a texture")
        glass = g("Transmission Weight") and g("Transmission Weight").default_value > 0.5 or g("Alpha") and not g("Alpha").is_linked and g("Alpha").default_value < .5
        if ba and not ba.is_linked:
            c = np.array(ba.default_value[:3]); lum = float(c @ [0.2126, 0.7152, 0.0722])
            metal = me and not me.is_linked and me.default_value >= 0.95
            if not glass and (lum > (.98 if metal else .9) or (lum < 0.015 and not metal) or (metal and lum < 0.2)):
                add("WARN", "albedo", part, f"{m.name}: base colour luminance {lum:.3f} is outside real materials", round(lum, 3), "0.2-0.98 metal" if metal else "0.015-0.9", fix="coal is about 0.03, fresh snow 0.85; raise light, not albedo")
        px = texels(ba)
        if px is not None:  # a baked or exported model has images where the source had numbers
            lum = float(np.median(px[:, :3] @ [.2126, .7152, .0722]))
            m1 = texels(me)
            metal = float(me.default_value) > .95 if not me.is_linked else m1 is not None and np.median(m1[:, 0]) > .95
            if not glass and (lum > (.98 if metal else .9) or lum < (.2 if metal else .005)):
                add("WARN", "albedo", part, f"{m.name}: the colour map's median luminance is {lum:.3f}, outside real materials", round(lum, 3), "0.2-0.98 metal" if metal else "0.005-0.9", fix="check exposure and light left in the projected photo")
        px = texels(me) if me else None
        if px is not None and ((px[:, 0] > .1) & (px[:, 0] < .9)).mean() > .3:
            add("WARN", "metallic", part, f"{m.name}: a third of the metallic map is neither metal nor not", fix="threshold it")
        px = texels(ro) if ro else None
        if px is not None and px[:, 1].std() < .008 and not spec.get("uniform_roughness"):
            add("NOTE", "uniform_roughness", part, f"{m.name}: the roughness map is one flat value", round(float(px[:, 1].mean()), 2), fix="real surfaces vary by about +/-0.05 to 0.1")
        if ro and not ro.is_linked and not spec.get("uniform_roughness"):
            add("NOTE", "uniform_roughness", part, f"{m.name}: one roughness value everywhere; real surfaces vary", round(ro.default_value, 2), fix="drive it with a low-contrast map or noise, about +/-0.05 to 0.1")
        sw, ss = g("Subsurface Weight"), g("Subsurface Scale")
        if sw and ss and (sw.is_linked or sw.default_value > 0) and not ss.is_linked:
            r = max(g("Subsurface Radius").default_value) * ss.default_value * 1000
            if r > 25 or r < 0.2:
                add("WARN", "subsurface_scale", part, f"{m.name}: light travels {r:.1f} mm; skin is about 3.7 mm for red", round(r, 2), "0.2-25 mm", fix="Subsurface Scale is in metres: 0.003-0.004 for skin at real size")
    return ims


def rig(parts):
    arms = [o for o in bpy.context.scene.objects if o.type == "ARMATURE"]
    bound = [p for p in parts for o in p.obs if on_rig(o) == "skin" and len(p.V)]
    box = [f(np.stack([g(p.V, 0) for p in bound]), 0) for f, g in ((np.min, np.min), (np.max, np.max))] if bound else None
    for p in parts if arms else []:
        for o in p.obs:
            if o.type != "MESH" or on_rig(o) == "skin":
                continue
            other = [m.type for m in o.modifiers if m.show_render and m.type in ("SURFACE_DEFORM", "MESH_DEFORM", "LATTICE", "HOOK", "CLOTH", "SOFT_BODY", "SHRINKWRAP", "MESH_CACHE", "MESH_SEQUENCE_CACHE", "NODES")]
            if p.spec.get("deforms") and other:
                add("WARN", "unbound", o.name, f"bends by {other} and not by the rig: nothing here measures that", fix="look at it in `shots --pose`; an engine needs it baked or skinned")
            elif p.spec.get("deforms"):
                add("FAIL", "unbound", o.name, "declared to bend, but no armature modifier moves it: it stays behind when the rig moves", fix="add an Armature modifier with this rig, and weights from the body (data transfer). Weights alone do nothing")
            elif box and not on_rig(o) and len(p.V) and (p.V.min(0) < box[1]).all() and (p.V.max(0) > box[0]).all():
                add("WARN", "unbound", o.name, "lies on a rigged model, and no bone moves it: it stays behind when the rig moves", fix="parent it to a bone (hard things) or skin it (soft ones); something that stands by itself, `allow` it")
    for ar in arms:
        bad = [b.name for b in ar.pose.bones if any(abs(s - 1) > 1e-3 for s in b.scale)]
        if bad:
            add("FAIL", "bone_scale", ar.name, f"pose bones scaled: {bad[:5]}", len(bad), 0, fix="apply the scale; engines inherit it down the chain")
        if any(abs(s - 1) > 1e-3 for s in ar.scale):
            add("WARN", "bone_scale", ar.name, "the armature object is scaled", np.round(ar.scale, 4).tolist(), 1, fix="apply the scale of armature and meshes together")
        names = {b.name for b in ar.data.bones if b.use_deform}
        for o in bpy.context.scene.objects:
            if o.type != "MESH" or o.hide_render or not any(m.type == "ARMATURE" and m.object == ar for m in o.modifiers):
                continue
            gi = {g.index for g in o.vertex_groups if g.name in names}
            cnt, sm = np.zeros(len(o.data.vertices), int), np.zeros(len(o.data.vertices))
            for v in o.data.vertices:
                for g in v.groups:
                    if g.group in gi and g.weight > 1e-4:
                        cnt[v.index] += 1; sm[v.index] += g.weight
            used = np.zeros(len(cnt), bool); used[np.array([i for p in o.data.polygons for i in p.vertices], int)] = True
            if (cnt[used] == 0).any():
                i = np.where(used & (cnt == 0))[0]
                add("FAIL", "unweighted", o.name, "vertices no bone moves", int(len(i)), 0, o.matrix_world @ o.data.vertices[int(i[0])].co, "transfer weights from the nearest weighted surface")
            if (cnt > 4).any():
                add("WARN", "influences", o.name, "vertices with over 4 bones", int((cnt > 4).sum()), 0, fix="vertex_group_limit_total(group_select_mode='BONE_DEFORM', limit=4), then normalise; check the engine's limit")
            if (np.abs(sm[cnt > 0] - 1) > 0.01).any():
                add("WARN", "weight_sum", o.name, "weights that do not sum to 1", int((np.abs(sm[cnt > 0] - 1) > 0.01).sum()), 0, fix="vertex_group_normalize_all(group_select_mode='BONE_DEFORM', lock_active=False)")


def assembly(parts, spec):
    pen = spec.get("penetration_mm", 1.0) / 1000
    embed = spec.get("embed_mm", 5.0) / 1000

    def reach(a, b):
        """How far apart two parts may be and still meet. For a declared contact the parts that declare it say so, the strictest first:
        a shirt that may hang 4 mm off the skin does not let its button float."""
        rest = spec.get("contact_mm", max(.5, min(a.diag, b.diag)))  # 0.5 mm, or 0.1% of the smaller part; a limit that somebody gave holds as it is
        say = [p for p, q in ((a, b), (b, a)) if q.name in p.spec.get("touches", [])]
        return max((min if say else max)(p.spec.get("contact_mm", rest) for p in say or (a, b)) / 1000, 1e-6)
    G = {p.name: set() for p in parts}
    solid = [p for p in parts if p.bvh]
    say = {}
    for i, a in enumerate(solid):
        for b in solid[i + 1:]:
            t = reach(a, b)
            want = b.name in a.spec.get("touches", []) or a.name in b.spec.get("touches", [])
            if not want and ((a.W.min(0) - t > b.W.max(0)).any() or (b.W.min(0) - t > a.W.max(0)).any()):
                continue
            gap, at, deep, dat, hit = gap_and_depth(a, b, enough=t)
            say[f"{a.name}|{b.name}"] = {"gap_mm": round(gap * 1000, 3), "depth_mm": round(deep * 1000, 2)}
            if gap <= t:
                G[a.name].add(b.name); G[b.name].add(a.name)
            elif want:
                add("FAIL", "detached", a.name, f"does not touch {b.name}", f"{gap * 1000:.2f} mm gap", f"{t * 1000:.2f} mm", at, "move or extend the part into its mount; keep both parts")
            lim = embed if want else pen  # a mount is sunk in a little; a part sunk in deep is in the wrong place
            if deep > lim and (want or b.name not in a.spec.get("intersects", []) and a.name not in b.spec.get("intersects", [])):  # tools write `intersects` for cloth, eyes and hair: a limit that somebody set goes before it
                add("WARN", "penetration", a.name, f"cuts into {b.name}", f"{deep * 1000:.1f} mm", f"{lim * 1000:.1f} mm", dat, 'separate them, or declare it: "touches" allows embed_mm (default 5), "intersects" any depth')
    lo = min((p.W[:, 2].min() for p in solid), default=0)
    if spec.get("ground", True) and solid:
        if abs(lo) > 0.001:
            add("FAIL" if "ground" in spec else "WARN", "ground", "scene", "lowest point is off the floor", f"{lo * 1000:.1f} mm", "0 +/- 1 mm", fix='move the origin to the contact plane, or "ground": false for hung or held things')
        base = {p.name for p in solid if p.W[:, 2].min() < lo + 0.002}
    else:
        base = {next((p for p in solid if not p.spec.get("floating")), solid[0]).name} if solid else set()
    seen, todo = set(base), list(base)
    while todo:
        for n in G[todo.pop()]:
            if n not in seen:
                seen.add(n); todo.append(n)
    for p in solid:
        if p.name not in seen and not p.spec.get("floating"):
            add("FAIL" if spec.get("parts") else "WARN", "floating", p.name, "nothing connects this part to the rest", at=p.W.mean(0), fix='join it to its support, or "floating": true for parts that really hover')
    for p in solid:
        if p.spec.get("loose_islands") or (r := p.shells) is None:
            continue
        ids = np.unique(r)
        if 1 < len(ids) <= 60:
            T = r[p.WT[:, 0]]
            tr = {i: BVHTree.FromPolygons(p.W.tolist(), p.WT[T == i].tolist()) for i in ids if (T == i).any()}
            ids = list(tr)
            other = [q for q in solid if q is not p]
            for i in ids:
                V = p.W[r == i]
                S = V[np.linspace(0, len(V) - 1, min(len(V), 400)).astype(int)]
                t = max(p.spec.get("contact_mm", spec.get("contact_mm", max(.5, p.diag))) / 1000, 1e-6)
                if any(tr[i].overlap(tr[j]) for j in ids if j != i) or any(tr[i].overlap(q.bvh) for q in other):
                    continue
                d = min([x for b in [tr[j] for j in ids if j != i] + [q.bvh for q in other] for v in S if (x := b.find_nearest(Vector(v))[3]) is not None] + [9])
                if d > t and abs(V[:, 2].min()) > 0.001:
                    add("WARN", "floating_shell", p.name, "a loose shell inside this part touches nothing", f"{d * 1000:.2f} mm", f"{t * 1000:.2f} mm", V.mean(0), "attach it or delete it")
    if spec.get("stands") and solid:
        heavy = [p for p in solid if not (p.spec.get("closed") is False and p.spec.get("self_intersects"))] or solid  # layers of hair cards have much area and no mass
        c = np.concatenate([p.W[p.WT].mean(1) for p in heavy]); w = np.concatenate([p.Ar for p in heavy])
        com = (c * w[:, None]).sum(0) / w.sum()
        P = np.concatenate([p.W[p.W[:, 2] < lo + 0.003][:, :2] for p in solid])
        h = P[convex_hull_2d([tuple(x) for x in P])] if len(P) > 2 else P
        e = np.roll(h, -1, 0) - h
        s = e[:, 0] * (com[1] - h[:, 1]) - e[:, 1] * (com[0] - h[:, 0])
        if len(h) < 3 or not ((s >= 0).all() or (s <= 0).all()):
            add("WARN", "balance", "scene", "the centre of mass is outside the support area: it would fall over", at=com, fix="widen the base or move mass over it. Mass is estimated as thin shells: if a heavy base or light leaves explain it, `allow` it and say so")
    return say


KEYS = {"the spec": "class size_m closeup_px_per_mm stands ground budget parts allow contact_mm embed_mm penetration_mm carried", "budget": "triangles", "size_m": "x y z", "allow": "check part why",
        "a part": "in_size contact_mm objects touches intersects floating closed deforms hard class symmetric self_intersects loose_islands uniform_roughness uv_shared"}


def promises(spec, names):
    """Words in the spec that no check reads: each would be a promise that nobody keeps."""
    z = spec.get("size_m")
    for what, x in [("the spec", spec), ("budget", spec.get("budget")), ("size_m", z if isinstance(z, dict) else None), *(("allow", x) for x in spec.get("allow", [])), *(("a part", x) for x in (spec.get("parts") or {}).values())]:
        for k in x or {}:
            if k not in KEYS[what].split() and not k.startswith("_") and k not in ("note", "why"):
                add("FAIL", "spec", "scene", f"{what} says {k!r}, which no check reads", k, KEYS[what], fix='use one of the known words; a remark goes under "note" or a name that starts with _')
    for n, x in (spec.get("parts") or {}).items():
        x = x or {}
        if x.get("symmetric") not in (None, False, "x", "y", "z"):
            add("FAIL", "spec", n, "symmetric names the axis across which it mirrors", x["symmetric"], "x, y or z", fix='"symmetric": "x"')
        for m in x.get("touches", []):
            if m not in names:
                add("FAIL", "spec", n, f"must touch {m!r}, and no part is called that", m, sorted(names)[:20], fix="name the part as the spec does")


def main():
    ap = argparse.ArgumentParser(prog="lint")
    ap.add_argument("model")
    ap.add_argument("--spec", help="spec.json; without it, part, size and contact rules are guesses")
    ap.add_argument("--px-per-mm", type=float, help="pixels per mm in the closest view the model must survive")
    ap.add_argument("--out", help="write the full report here")
    a = ap.parse_args(argv())
    obs = load(a.model)
    spec = json.loads(Path(a.spec).read_text(encoding="utf-8")) if a.spec else {}
    px = a.px_per_mm or spec.get("closeup_px_per_mm")
    cls = spec.get("class")
    claimed, parts = set(), []
    for n, s in (spec.get("parts") or {}).items():
        s = s or {}
        m = [o for o in obs if fnmatch.fnmatchcase(o.name, s.get("objects", n)) and o.name not in claimed]
        hair = [o.name for o in strand_objects() if fnmatch.fnmatchcase(o.name, s.get("objects", n))]
        if hair and not m:
            add("NOTE", "strands", n, "hair strands: present, not measured, and no exporter carries them", fix="`portable` turns them into cards")
            continue
        if not m:
            add("FAIL", "part_missing", n, "declared part is not in the model", 0, 1, fix="build it; a part deleted to silence another finding is still missing")
            continue
        claimed |= {o.name for o in m}
        parts.append(Part(n, m, s))
    for o in obs:
        if o.name not in claimed:
            if spec.get("parts"):
                add("WARN", "part_undeclared", o.name, "object is not in the spec", fix="add it to the spec or remove it")
            parts.append(Part(o.name, [o], {}))
    if not parts:
        result({"ok": False, "error": "no renderable mesh objects"}, code=2)
    promises(spec, {p.name for p in parts} | set(spec.get("parts") or {}))
    for p in parts:
        geometry(p, px, p.spec.get("class", cls))
        textures(p, px)
        crossing(p)
        if p.spec.get("symmetric") in ("x", "y", "z"):
            mirror(p)
        for o in p.obs:
            if o.type == "MESH":
                shading_normals(o)
            if any(abs(s - 1) > 1e-4 for s in o.scale):
                add("FAIL" if min(o.scale) < 0 else "WARN", "unapplied_scale", o.name, "object scale is not 1", np.round(o.scale, 4).tolist(), 1, fix="apply scale; bevels, subsurface and physics read it wrongly otherwise")
    size, counted = (np.ptp(np.concatenate([p.V for p in q if len(p.V)] or [np.zeros((1, 3))]), 0) for q in (parts, [p for p in parts if p.spec.get("in_size", True)] or parts))
    for i, ax in enumerate("xyz"):
        z = spec.get("size_m") or {}
        z = z if isinstance(z, dict) else dict(zip("xyz", z))
        r = z.get(ax)
        if isinstance(r, (int, float)):  # one number means +/-2%
            r = [r * .98, r * 1.02]
        if r and not (r[0] <= counted[i] <= r[1]):
            add("FAIL", "size", "scene", f"{ax} size" + (", without the parts that are not in_size" if (counted != size).any() else ""), round(float(counted[i]), 4), r, fix="scale the geometry, not the camera; units are metres. A person: the height in macro.json, then a new basis")
    tris = sum(len(p.T) for p in parts)
    b = (spec.get("budget") or {}).get("triangles")
    if b and tris > b:
        add("FAIL", "budget", "scene", "triangles", tris, b, fix="spend triangles on the outline; move the rest to a normal map")
    contacts = assembly(parts, spec)
    rig(parts)
    of = {o.name: p.name for p in parts for o in p.obs}  # a rule may name the part or one of its objects
    for al in spec.get("allow", []):
        for f in F:
            if f["check"] == al["check"] and any(fnmatch.fnmatchcase(x, al.get("part", "*")) for x in (f["part"], of.get(f["part"], f["part"]))) and al.get("why"):
                if f["severity"] == "FAIL":
                    f["allow_refused"] = "a FAIL cannot be allowed: fix it, or declare it in the part's own field (closed, floating, intersects, deforms, ground)"
                else:
                    f.update(severity="NOTE", allowed=al["why"])
    loose = [p for p in parts if not p.spec.get("loose_islands")]
    huge = [p.name for p in parts if (p in loose or p.spec.get("closed", True)) and p.shells is None]
    many = [p.name for p in loose if p.shells is not None and len(np.unique(p.shells)) > 60]
    order = {"FAIL": 0, "WARN": 1, "NOTE": 2}
    F.sort(key=lambda f: order[f["severity"]])
    n = {k: sum(f["severity"] == k for f in F) for k in order}
    rep = {"model": a.model, "verdict": "FAIL" if n["FAIL"] else "WARN" if n["WARN"] else "PASS", "counts": n, "size_m": np.round(size, 4).tolist(), **({"size_counted_m": np.round(counted, 4).tolist()} if (counted != size).any() else {}), "triangles": tris, "parts": [p.name for p in parts], "contacts": contacts,
           "not_checked": [x for x, y in ((f"self-intersection of {uncrossed}: over 400,000 triangles", uncrossed), (f"loose pieces and shells turned inside out in {huge}: over 400,000 vertices", huge), (f"loose pieces of {many}: more than 60 pieces each", many), ("part list, size and contacts (no --spec)", not spec), ("faceting and texel density (no px-per-mm)", not px)) if y] + ["likeness, realism, edge flow"], "findings": F}
    if a.out:
        Path(a.out).parent.mkdir(parents=True, exist_ok=True)
        Path(a.out).write_text(json.dumps(rep, indent=1, default=str), encoding="utf-8")
    result({"ok": not n["FAIL"], **rep})


guarded(main)
