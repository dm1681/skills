"""Geometry for the patch contract (numpy + scipy; mapbox-earcut for the first
triangulation). patch.py drives it; nothing here touches files.

A patch is a set of base faces that may be deleted and replaced. The replacement
is built as a height field over a 2D chart -- a cylinder around the head pivot
for a forehead, or a plane -- so it cannot fold: every new triangle is positively
oriented in the chart, and the lift is one-to-one. Steps:

  rim_loops      the hole's boundary loops, on the position-welded mesh, oriented
                 by the kept faces (the hole lies to their right)
  Chart          (u, v) on the chart plus a height h; lift() inverts it
  triangulate    earcut of the loops, graded Steiner points, Lawson flips to a
                 constrained Delaunay triangulation, smoothing; the rim vertices
                 and edges are never moved or split
  solve_heights  biharmonic fairing of the height across the hole (the kept
                 one-ring outside the rim enters the energy, so the patch meets
                 the surface without a crease), optionally pulled onto a target
                 height field
"""
import numpy as np

# ------------------------------------------------------------------------- charts


class CylChart:
    """u = R0 * theta (m), v = z (m), h = radial distance from the vertical axis
    through `pivot`. theta = atan2(x - px, -(y - py)): 0 faces -Y (the rig's
    front), positive toward +X, so (u, v) reads like a front view."""

    kind = "cylinder"

    def __init__(self, pivot, R0=0.1):
        self.px, self.py = float(pivot[0]), float(pivot[1])
        self.R0 = float(R0)

    def to_chart(self, P):
        th = np.arctan2(P[:, 0] - self.px, -(P[:, 1] - self.py))
        r = np.hypot(P[:, 0] - self.px, P[:, 1] - self.py)
        return np.c_[self.R0 * th, P[:, 2]], r

    def lift(self, uv, h):
        t = uv[:, 0] / self.R0
        return np.c_[self.px + h * np.sin(t), self.py - h * np.cos(t), uv[:, 1]]

    def height_dir(self, uv):
        t = uv[:, 0] / self.R0
        return np.c_[np.sin(t), -np.cos(t), np.zeros(len(t))]

    def to_json(self):
        return {"type": "cylinder", "pivot": [self.px, self.py], "R0": self.R0}


class PlaneChart:
    """(u, v) along two orthonormal axes, h along their normal (outward)."""

    kind = "plane"

    def __init__(self, origin, e1, e2):
        self.o = np.asarray(origin, float)
        self.e1 = np.asarray(e1, float) / np.linalg.norm(e1)
        e2 = np.asarray(e2, float)
        e2 = e2 - self.e1 * (e2 @ self.e1)
        self.e2 = e2 / np.linalg.norm(e2)
        self.n = np.cross(self.e1, self.e2)

    @classmethod
    def fit(cls, P, outward):
        """Best plane through points P; normal oriented along `outward`."""
        c = P.mean(0)
        _, _, vt = np.linalg.svd(P - c, full_matrices=False)
        n = vt[2] if vt[2] @ outward > 0 else -vt[2]
        e1 = vt[0]
        e2 = np.cross(n, e1)
        return cls(c, e1, e2)

    def to_chart(self, P):
        d = P - self.o
        return np.c_[d @ self.e1, d @ self.e2], d @ self.n

    def lift(self, uv, h):
        return self.o + uv[:, :1] * self.e1 + uv[:, 1:2] * self.e2 + h[:, None] * self.n

    def height_dir(self, uv):
        return np.tile(self.n, (len(uv), 1))

    def to_json(self):
        return {"type": "plane", "origin": self.o.tolist(), "e1": self.e1.tolist(), "e2": self.e2.tolist()}


def chart_from_json(d):
    if d["type"] == "cylinder":
        return CylChart(d["pivot"], d.get("R0", 0.1))
    if d["type"] == "plane":
        return PlaneChart(d["origin"], d["e1"], d["e2"])
    raise ValueError(f"unknown chart type {d['type']}")


class RadialGridTarget:
    """A target height field r(theta, z) on a regular grid (cylinder charts):
    npz keys coef (nz*nt radii, m, row-major by z), t0, t1, dt (deg), z0, z1, dz (m),
    optional pivot. NaN or outside the grid = no target there."""

    def __init__(self, path):
        from scipy.interpolate import RegularGridInterpolator
        d = np.load(path, allow_pickle=False)
        self.t0, self.t1, self.dt = float(d["t0"]), float(d["t1"]), float(d["dt"])
        self.z0, self.z1, self.dz = float(d["z0"]), float(d["z1"]), float(d["dz"])
        nt = int(round((self.t1 - self.t0) / self.dt)) + 1
        nz = int(round((self.z1 - self.z0) / self.dz)) + 1
        grid = np.asarray(d["coef"], float).reshape(nz, nt)
        self.pivot = tuple(float(x) for x in d["pivot"]) if "pivot" in d.files else None
        self.I = RegularGridInterpolator((np.linspace(self.z0, self.z1, nz), np.linspace(self.t0, self.t1, nt)),
                                         grid, bounds_error=False, fill_value=np.nan)

    def height(self, chart, uv):
        th = np.degrees(uv[:, 0] / chart.R0)
        return self.I(np.c_[uv[:, 1], th])


# ---------------------------------------------------------------------- the rim


def face_adjacency_welded(Fw):
    """Directed welded edge -> face, for faces Fw (welded vertex ids)."""
    e = np.concatenate([Fw[:, [0, 1]], Fw[:, [1, 2]], Fw[:, [2, 0]]])
    f = np.tile(np.arange(len(Fw)), 3)
    return e, f


def rim_loops(Fw, patch):
    """Boundary loops of the hole left by deleting `patch` (bool per face) from the
    welded mesh Fw. Each loop is a list of welded vertex ids ordered along the kept
    faces' edge direction, so the hole lies to the right of every step.

    Returns (loops, problems). Problems name rim vertices with more than one way
    out (pinches) and edges that do not border exactly one kept and one patch face."""
    e, f = face_adjacency_welded(Fw)
    kept = ~patch[f]
    nv = int(Fw.max()) + 1
    key = np.minimum(e[:, 0], e[:, 1]) * nv + np.maximum(e[:, 0], e[:, 1])
    order = np.argsort(key, kind="stable")
    ks = key[order]
    starts = np.r_[0, np.flatnonzero(np.diff(ks)) + 1]
    ends = np.r_[starts[1:], len(ks)]
    rim_dir = []
    problems = []
    for s, t in zip(starts, ends):
        idx = order[s:t]
        k_idx = idx[kept[idx]]
        p_idx = idx[~kept[idx]]
        if len(k_idx) and len(p_idx):
            if len(k_idx) != 1 or len(p_idx) != 1:
                problems.append({"edge": [int(e[idx[0], 0]), int(e[idx[0], 1])],
                                 "kept_faces": int(len(k_idx)), "patch_faces": int(len(p_idx))})
            for j in k_idx:
                rim_dir.append((int(e[j, 0]), int(e[j, 1])))
    loops, more = _chain(rim_dir)
    return loops, problems + more


def _chain(rim_dir):
    """Chain directed rim edges into loops; pinches and dead ends become problems."""
    problems = []
    nxt = {}
    pinches = set()
    for a, b in rim_dir:
        if a in nxt:
            pinches.add(a)
        nxt.setdefault(a, []).append(b)
    for a in pinches:
        problems.append({"pinch": int(a), "ways_out": len(nxt[a])})
    loops, used = [], set()
    for a0 in list(nxt):
        for b0 in nxt[a0]:
            if (a0, b0) in used:
                continue
            loop, a, b = [a0], a0, b0
            used.add((a, b))
            ok = True
            while b != a0:
                loop.append(b)
                outs = [c for c in nxt.get(b, []) if (b, c) not in used]
                if not outs:
                    ok = False
                    break
                a, b = b, outs[0]
                used.add((a, b))
            if ok:
                loops.append(loop)
            else:
                problems.append({"open_rim_at": int(b)})
    return loops, problems


def boundary_loops(Fw):
    """Open boundary loops of a welded face set (edges with exactly one face),
    each ordered so its face lies on the left of every step, like rim_loops."""
    e = np.concatenate([Fw[:, [0, 1]], Fw[:, [1, 2]], Fw[:, [2, 0]]])
    nv = int(Fw.max()) + 1
    key = np.minimum(e[:, 0], e[:, 1]) * nv + np.maximum(e[:, 0], e[:, 1])
    _, inv, cnt = np.unique(key, return_inverse=True, return_counts=True)
    one = cnt[inv.ravel()] == 1
    return _chain([(int(a), int(b)) for a, b in e[one]])


# ------------------------------------------------------------- 2D predicates


def orient(a, b, c):
    return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])


def incircle(a, b, c, d):
    """> 0 when d lies inside the circumcircle of CCW triangle (a, b, c)."""
    adx, ady = a[0] - d[0], a[1] - d[1]
    bdx, bdy = b[0] - d[0], b[1] - d[1]
    cdx, cdy = c[0] - d[0], c[1] - d[1]
    ad, bd, cd = adx * adx + ady * ady, bdx * bdx + bdy * bdy, cdx * cdx + cdy * cdy
    return (adx * (bdy * cd - bd * cdy) - ady * (bdx * cd - bd * cdx) + ad * (bdx * cdy - bdy * cdx))


def signed_area(poly):
    x, y = poly[:, 0], poly[:, 1]
    return 0.5 * float(np.dot(x, np.roll(y, -1)) - np.dot(np.roll(x, -1), y))


def crossing_points(poly, limit=200):
    """Locations where non-adjacent edges of a closed polygon cross."""
    n = len(poly)
    a, b = poly, np.roll(poly, -1, axis=0)
    out = []
    for i in range(n):
        p, q = a[i], b[i]
        j = np.arange(i + 2, n)
        if i == 0:
            j = j[j != n - 1]
        if not len(j):
            continue
        r, s = a[j], b[j]
        d1 = (q[0] - p[0]) * (r[:, 1] - p[1]) - (q[1] - p[1]) * (r[:, 0] - p[0])
        d2 = (q[0] - p[0]) * (s[:, 1] - p[1]) - (q[1] - p[1]) * (s[:, 0] - p[0])
        d3 = (s[:, 0] - r[:, 0]) * (p[1] - r[:, 1]) - (s[:, 1] - r[:, 1]) * (p[0] - r[:, 0])
        d4 = (s[:, 0] - r[:, 0]) * (q[1] - r[:, 1]) - (s[:, 1] - r[:, 1]) * (q[0] - r[:, 0])
        for k in np.flatnonzero((d1 * d2 < 0) & (d3 * d4 < 0)):
            t = d3[k] / (d3[k] - d4[k])
            out.append(p + t * (q - p))
            if len(out) >= limit:
                return np.array(out)
    return np.array(out).reshape(-1, 2)


def point_in_poly(pts, poly):
    """Even-odd test of many points against one closed polygon."""
    x, y = pts[:, 0], pts[:, 1]
    inside = np.zeros(len(pts), bool)
    px, py = poly[:, 0], poly[:, 1]
    qx, qy = np.roll(px, -1), np.roll(py, -1)
    for i in range(len(poly)):
        cond = (py[i] > y) != (qy[i] > y)
        xin = (qx[i] - px[i]) * (y - py[i]) / (qy[i] - py[i] + 1e-300) + px[i]
        inside ^= cond & (x < xin)
    return inside


def seg_dist(pts, A, B):
    """Distance from each point to the nearest of segments A[i]-B[i], and that
    segment's index."""
    from scipy.spatial import cKDTree
    mids = (A + B) / 2
    tree = cKDTree(mids)
    k = min(16, len(A))
    _, cand = tree.query(pts, k=k)
    cand = cand.reshape(len(pts), -1)
    best = np.full(len(pts), np.inf)
    arg = np.zeros(len(pts), np.int64)
    for j in range(cand.shape[1]):
        c = cand[:, j]
        a, b = A[c], B[c]
        ab = b - a
        t = np.clip(((pts - a) * ab).sum(1) / np.maximum((ab * ab).sum(1), 1e-300), 0, 1)
        d = np.linalg.norm(pts - (a + t[:, None] * ab), axis=1)
        m = d < best
        best[m], arg[m] = d[m], c[m]
    return best, arg


# ------------------------------------------------------------- triangulation


class CDT:
    """A small mutable 2D triangulation: point insertion and Lawson flips that
    never cross a constrained edge. Triangles are CCW; directed edge (a, b) maps
    to the triangle that owns it."""

    def __init__(self, pts, tris, constrained):
        n = len(pts)
        self.P = np.zeros((max(64, 4 * n), 2))
        self.P[:n] = pts
        self.n = n
        self.T = np.zeros((max(64, 8 * n), 3), np.int64)
        self.alive = np.zeros(len(self.T), bool)
        self.nt = 0
        self.de = {}
        self.cons = set(constrained)
        for a, b, c in tris:
            self._add(int(a), int(b), int(c))

    def _add(self, a, b, c):
        if self.nt == len(self.T):
            self.T = np.concatenate([self.T, np.zeros_like(self.T)])
            self.alive = np.concatenate([self.alive, np.zeros(len(self.alive), bool)])
        i = self.nt
        self.T[i] = (a, b, c)
        self.alive[i] = True
        self.nt += 1
        self.de[(a, b)] = i
        self.de[(b, c)] = i
        self.de[(c, a)] = i
        return i

    def _kill(self, i):
        a, b, c = (int(x) for x in self.T[i])
        self.alive[i] = False
        for e in ((a, b), (b, c), (c, a)):
            if self.de.get(e) == i:
                del self.de[e]

    def _point(self, x):
        if self.n == len(self.P):
            self.P = np.concatenate([self.P, np.zeros_like(self.P)])
        self.P[self.n] = x
        self.n += 1
        return self.n - 1

    def is_cons(self, a, b):
        return (min(a, b), max(a, b)) in self.cons

    def _third(self, i, a, b):
        for v in self.T[i]:
            v = int(v)
            if v != a and v != b:
                return v

    def _try_flip(self, a, b, p):
        """Triangle (a, b, p) owns edge a->b. Flip a-b to p-q when q, the vertex
        across it, lies inside the circumcircle and the quad is convex."""
        if self.is_cons(a, b):
            return None
        ta, tb = self.de.get((a, b)), self.de.get((b, a))
        if ta is None or tb is None:
            return None
        q = self._third(tb, a, b)
        P = self.P
        pa, pb, pp, pq = P[a], P[b], P[p], P[q]
        if incircle(pa, pb, pp, pq) <= 0:
            return None
        if orient(pa, pq, pp) <= 0 or orient(pq, pb, pp) <= 0:
            return None
        self._kill(ta)
        self._kill(tb)
        self._add(a, q, p)
        self._add(q, b, p)
        return q

    def legalize(self, a, b, p):
        stack = [(a, b, p)]
        while stack:
            a, b, p = stack.pop()
            q = self._try_flip(a, b, p)
            if q is not None:
                stack.append((a, q, p))
                stack.append((q, b, p))

    def locate(self, x):
        ids = np.flatnonzero(self.alive[:self.nt])
        T = self.T[ids]
        P = self.P
        a, b, c = P[T[:, 0]], P[T[:, 1]], P[T[:, 2]]
        w0 = (b[:, 0] - x[0]) * (c[:, 1] - x[1]) - (b[:, 1] - x[1]) * (c[:, 0] - x[0])
        w1 = (c[:, 0] - x[0]) * (a[:, 1] - x[1]) - (c[:, 1] - x[1]) * (a[:, 0] - x[0])
        w2 = (a[:, 0] - x[0]) * (b[:, 1] - x[1]) - (a[:, 1] - x[1]) * (b[:, 0] - x[0])
        area = w0 + w1 + w2
        rel = np.minimum(np.minimum(w0, w1), w2) / np.maximum(area, 1e-300)
        k = int(np.argmax(rel))
        return int(ids[k]), np.array([w0[k], w1[k], w2[k]]) / max(area[k], 1e-300), rel[k]

    def insert(self, x):
        """Insert point x inside the triangulated domain; returns its index, or -1
        when x is outside the domain or would split a constrained edge."""
        i, w, rel = self.locate(x)
        if rel < -1e-9:
            return -1
        a, b, c = (int(v) for v in self.T[i])
        if rel < 1e-7:
            # (almost) on an edge: split the edge and its two triangles
            u, v = [(b, c), (c, a), (a, b)][int(np.argmin(w))]
            if self.is_cons(u, v):
                return -1
            k = self._point(x)
            j = self.de.get((v, u))
            o1 = self._third(i, u, v)
            self._kill(i)
            self._add(u, k, o1)
            self._add(k, v, o1)
            edges = [(o1, u, k), (v, o1, k)]
            if j is not None:
                o2 = self._third(j, u, v)
                self._kill(j)
                self._add(v, k, o2)
                self._add(k, u, o2)
                edges += [(o2, v, k), (u, o2, k)]
            for e in edges:
                self.legalize(*e)
            return k
        k = self._point(x)
        self._kill(i)
        self._add(a, b, k)
        self._add(b, c, k)
        self._add(c, a, k)
        self.legalize(a, b, k)
        self.legalize(b, c, k)
        self.legalize(c, a, k)
        return k

    def triangles(self):
        return self.T[:self.nt][self.alive[:self.nt]].copy()

    def points(self):
        return self.P[:self.n].copy()

    def flip_all(self, max_rounds=100):
        """Lawson sweeps until every unconstrained edge is locally Delaunay."""
        for _ in range(max_rounds):
            flipped = 0
            for i in range(self.nt):
                if not self.alive[i]:
                    continue
                a, b, c = (int(v) for v in self.T[i])
                for (x, y, z) in ((a, b, c), (b, c, a), (c, a, b)):
                    if self._try_flip(x, y, z) is not None:
                        flipped += 1
                        break
            if not flipped:
                return


def _earcut(rings):
    import mapbox_earcut as me
    verts = np.concatenate(rings).astype(np.float64)
    ends = np.cumsum([len(r) for r in rings]).astype(np.uint32)
    return me.triangulate_float64(verts, ends).reshape(-1, 3)


def group_loops(loops_uv):
    """Nest loops: [(outer_index, [hole indices])]. Outer loops enclose their
    holes; the domain is inside an outer loop and outside its holes."""
    areas = [abs(signed_area(l)) for l in loops_uv]
    order = np.argsort(areas)[::-1]
    parent = {}
    for ii, i in enumerate(order):
        probe = loops_uv[i][:1]
        enclosing = [j for j in order[:ii] if point_in_poly(probe, loops_uv[j])[0]]
        parent[i] = enclosing[-1] if enclosing else None
    depth = {}
    for i in order:
        d, j = 0, parent[i]
        while j is not None:
            d, j = d + 1, parent[j]
        depth[i] = d
    groups = []
    for i in order:
        if depth[i] % 2 == 0:
            groups.append((int(i), [int(j) for j in order if parent[j] == i]))
    return groups


def triangulate(loops_uv, h, grade=0.5, smooth_iters=4, rng_seed=0):
    """Triangulate the domain bounded by loops (lists of (n, 2) chart points; the
    domain lies to the RIGHT of each loop's direction, as rim_loops orders them).

    Returns (pts, tris, nfixed): the first nfixed points are the loops' vertices in
    order (loop 0, then loop 1, ...), never moved; tris are CCW in the chart."""
    loops_uv = [np.asarray(l, float) for l in loops_uv]
    fixed = np.concatenate(loops_uv)
    nfixed = len(fixed)
    off = np.cumsum([0] + [len(l) for l in loops_uv])
    # normalise coordinates for well-scaled predicates
    c0 = fixed.mean(0)
    sc = 1.0 / max(np.ptp(fixed, axis=0).max(), 1e-12)
    norm = lambda x: (x - c0) * sc  # noqa: E731
    F_ = norm(fixed)
    hN = h * sc
    # rim edges (constrained) and their lengths
    A, B, cons = [], [], set()
    for li, l in enumerate(loops_uv):
        n = len(l)
        for k in range(n):
            i, j = off[li] + k, off[li] + (k + 1) % n
            A.append(F_[i]); B.append(F_[j])
            cons.add((min(i, j), max(i, j)))
    A, B = np.array(A), np.array(B)
    Lseg = np.linalg.norm(B - A, axis=1)
    # earcut per outer loop with its holes (earcut wants rings; orientation free)
    tris = []
    for outer, holes in group_loops(loops_uv):
        rings = [F_[off[outer]:off[outer + 1]]] + [F_[off[h_]:off[h_ + 1]] for h_ in holes]
        ids = np.concatenate([np.arange(off[outer], off[outer + 1])] +
                             [np.arange(off[h_], off[h_ + 1]) for h_ in holes])
        t = ids[_earcut(rings)]
        P = F_
        o = (P[t[:, 1], 0] - P[t[:, 0], 0]) * (P[t[:, 2], 1] - P[t[:, 0], 1]) - \
            (P[t[:, 1], 1] - P[t[:, 0], 1]) * (P[t[:, 2], 0] - P[t[:, 0], 0])
        t[o < 0] = t[o < 0][:, [0, 2, 1]]
        tris.append(t[o != 0])
    tris = np.concatenate(tris) if tris else np.zeros((0, 3), np.int64)
    cdt = CDT(F_, tris, cons)
    cdt.flip_all()
    # graded Steiner points: spacing grows from the local rim edge length to h
    lo, hi = F_.min(0), F_.max(0)
    hmin = max(float(np.percentile(Lseg, 10)) * 0.5, hN / 4)
    dx = hmin
    xs = np.arange(lo[0] - dx, hi[0] + dx, dx)
    ys = np.arange(lo[1] - dx, hi[1] + dx, dx * np.sqrt(3) / 2)
    GX, GY = np.meshgrid(xs, ys)
    GX = GX + (np.arange(len(ys))[:, None] % 2) * dx / 2
    cand = np.c_[GX.ravel(), GY.ravel()]
    inside = np.zeros(len(cand), bool)
    for outer, holes in group_loops(loops_uv):
        m = point_in_poly(cand, F_[off[outer]:off[outer + 1]])
        for h_ in holes:
            m &= ~point_in_poly(cand, F_[off[h_]:off[h_ + 1]])
        inside |= m
    cand = cand[inside]
    if len(cand):
        d, si = seg_dist(cand, A, B)
        size = np.minimum(hN, Lseg[si] + grade * d)
        keep = d > 0.6 * Lseg[si]
        cand, d, size = cand[keep], d[keep], size[keep]
        order = np.argsort(d, kind="stable")
        cand, size = cand[order], size[order]
        # greedy Poisson-disk acceptance on a hash grid
        cell = hN
        grid = {}
        for i, x in enumerate(F_):
            grid.setdefault((int(x[0] // cell), int(x[1] // cell)), []).append((x, 0.0))
        accepted = []
        for x, s in zip(cand, size):
            gx, gy = int(x[0] // cell), int(x[1] // cell)
            ok = True
            r = 0.85 * s
            for ix in (gx - 1, gx, gx + 1):
                for iy in (gy - 1, gy, gy + 1):
                    for y, sy in grid.get((ix, iy), ()):
                        lim = r if sy == 0.0 else 0.85 * min(s, sy)
                        if (x[0] - y[0]) ** 2 + (x[1] - y[1]) ** 2 < lim * lim:
                            ok = False
                            break
                    if not ok:
                        break
                if not ok:
                    break
            if ok:
                accepted.append(x)
                grid.setdefault((gx, gy), []).append((x, s))
        acc = np.asarray(accepted).reshape(-1, 2)
        if len(acc):
            # insert in a snake order over coarse rows so consecutive points are close
            row = np.floor((acc[:, 1] - lo[1]) / (4 * hN)).astype(int)
            col = np.where(row % 2 == 0, acc[:, 0], -acc[:, 0])
            for x in acc[np.lexsort((col, row))]:
                cdt.insert(x)
    cdt.flip_all()
    # smoothing: move Steiner points toward their neighbours' centroid when that
    # keeps every incident triangle CCW; re-flip after each pass
    for _ in range(smooth_iters):
        T = cdt.triangles()
        P = cdt.points()
        n = len(P)
        nb_sum = np.zeros((n, 2))
        nb_cnt = np.zeros(n)
        for k in range(3):
            a, b = T[:, k], T[:, (k + 1) % 3]
            np.add.at(nb_sum, a, P[b])
            np.add.at(nb_cnt, a, 1)
        free = np.arange(nfixed, n)
        if not len(free):
            break
        target = nb_sum[free] / np.maximum(nb_cnt[free], 1)[:, None]
        newP = P.copy()
        newP[free] = P[free] + 0.6 * (target - P[free])
        o = orient_rows(newP, T)
        bad = np.unique(T[o <= 0].ravel())
        newP[bad[bad >= nfixed]] = P[bad[bad >= nfixed]]
        if (orient_rows(newP, T) <= 0).any():
            break
        cdt.P[:len(newP)] = newP
        cdt.flip_all()
    P = cdt.points() / sc + c0
    P[:nfixed] = fixed
    return P, cdt.triangles(), nfixed


def orient_rows(P, T):
    a, b, c = P[T[:, 0]], P[T[:, 1]], P[T[:, 2]]
    return (b[:, 0] - a[:, 0]) * (c[:, 1] - a[:, 1]) - (b[:, 1] - a[:, 1]) * (c[:, 0] - a[:, 0])


# ------------------------------------------------------------------- fairing


def cotan_laplacian(P, T):
    """Cotangent Laplacian (positive semi-definite, L = D - W) and lumped
    barycentric mass of a 2D or 3D triangle mesh."""
    from scipy.sparse import coo_matrix
    n = len(P)
    if P.shape[1] == 2:
        P = np.c_[P, np.zeros(n)]
    I, J, W = [], [], []
    a, b, c = P[T[:, 0]], P[T[:, 1]], P[T[:, 2]]
    def cot(u, v):
        return (u * v).sum(1) / np.maximum(np.linalg.norm(np.cross(u, v), axis=1), 1e-30)
    for (i, j, k, pi, pj, pk) in ((0, 1, 2, a, b, c), (1, 2, 0, b, c, a), (2, 0, 1, c, a, b)):
        w = 0.5 * cot(pi - pk, pj - pk)          # angle at k, opposite edge (i, j)
        I += [T[:, i], T[:, j]]
        J += [T[:, j], T[:, i]]
        W += [w, w]
    I, J, W = np.concatenate(I), np.concatenate(J), np.concatenate(W)
    Wm = coo_matrix((W, (I, J)), shape=(n, n)).tocsr()
    d = np.asarray(Wm.sum(1)).ravel()
    from scipy.sparse import diags
    L = diags(d) - Wm
    area = 0.5 * np.linalg.norm(np.cross(b - a, c - a), axis=1)
    M = np.zeros(n)
    for k in range(3):
        np.add.at(M, T[:, k], area / 3)
    return L.tocsr(), M


def solve_heights(uv, T, h_known, known, target=None, blend=None, rows=None):
    """Heights for unknown vertices minimising the thin-plate energy
    sum_i (L h)_i^2 / M_i over `rows` (default: every vertex with a full
    neighbourhood), plus, with a target, alpha * sum_i M_i (h_i - target_i)^2 where
    alpha = 1 / blend^4: the patch follows the target beyond ~blend from the rim and
    blends into the rim's own height and slope inside it.

    uv, T: chart mesh (patch plus the kept one-ring outside the rim);
    h_known: heights for vertices with known=True."""
    from scipy.sparse import diags
    from scipy.sparse.linalg import spsolve
    L, M = cotan_laplacian(uv, T)
    n = len(uv)
    unk = np.flatnonzero(~known)
    kn = np.flatnonzero(known)
    rows = np.arange(n) if rows is None else np.asarray(rows)
    Mi = np.maximum(M[rows], 1e-30)
    Wr = diags(1.0 / np.sqrt(Mi))
    Lr = L[rows]
    A = Wr @ Lr[:, unk]
    b = -(Wr @ (Lr[:, kn] @ h_known[kn]))
    Q = (A.T @ A).tocsr()
    rhs = A.T @ b
    if target is not None and blend:
        alpha = 1.0 / blend ** 4
        t = target[unk]
        ok = np.isfinite(t)
        w = np.where(ok, alpha * M[unk], 0.0)
        Q = Q + diags(w)
        rhs = rhs + w * np.where(ok, t, 0.0)
    Q = Q + diags(np.full(len(unk), 1e-12 * float(Q.diagonal().mean() or 1.0)))
    h = h_known.copy()
    h[unk] = spsolve(Q.tocsc(), rhs)
    return h


# ------------------------------------------------- disk fill (any 3D rim loop)


def min_area_triangulation(X):
    """Minimum-area triangulation of a closed 3D polygon by dynamic programming
    (the first step of Liepa's hole filling). Returns triangles (i, k, j), i<k<j,
    over polygon indices."""
    n = len(X)
    if n < 3:
        return np.zeros((0, 3), np.int64)
    W = np.zeros((n, n))
    K = -np.ones((n, n), np.int64)
    for span in range(2, n):
        for i in range(0, n - span):
            j = i + span
            k = np.arange(i + 1, j)
            c = np.cross(X[k] - X[i], X[j] - X[i])
            tot = W[i, k] + W[k, j] + 0.5 * np.linalg.norm(c, axis=1)
            m = int(np.argmin(tot))
            W[i, j] = tot[m]
            K[i, j] = k[m]
    tris, stack = [], [(0, n - 1)]
    while stack:
        i, j = stack.pop()
        if j - i < 2:
            continue
        k = int(K[i, j])
        tris.append((i, k, j))
        stack.append((i, k))
        stack.append((k, j))
    return np.array(tris, np.int64)


def min_dihedral_triangulation(X, n_out):
    """Liepa's hole triangulation: dynamic programming over the closed polygon X
    (rim order, kept faces on the left of each step) minimising first the worst
    dihedral angle between neighbouring triangles -- including the kept faces
    across the rim, whose normals are n_out[i] for edge (i, i+1) -- then the area.
    Triangles come out oriented for the fill (rim edges reversed): (j, k, i)."""
    n = len(X)
    if n < 3:
        return np.zeros((0, 3), np.int64)
    n_out = np.asarray(n_out, float)
    n_out = n_out / np.maximum(np.linalg.norm(n_out, axis=1, keepdims=True), 1e-30)
    WD = np.zeros((n, n))                 # worst dihedral (rad) inside sub-polygon i..j
    WA = np.zeros((n, n))                 # area inside sub-polygon i..j
    NS = np.zeros((n, n, 3))              # normal of the triangle on edge (i, j)
    K = -np.ones((n, n), np.int64)
    for i in range(n - 1):
        NS[i, i + 1] = n_out[i]           # a rim edge: the kept face is the neighbour
    for span in range(2, n):
        for i in range(0, n - span):
            j = i + span
            k = np.arange(i + 1, j)
            c = np.cross(X[k] - X[j], X[i] - X[j])          # triangle (j, k, i)
            a2 = np.linalg.norm(c, axis=1)
            nt = c / np.maximum(a2, 1e-30)[:, None]
            d1 = np.arccos(np.clip((nt * NS[i, k]).sum(1), -1, 1))
            d2 = np.arccos(np.clip((nt * NS[k, j]).sum(1), -1, 1))
            wd = np.maximum(np.maximum(WD[i, k], WD[k, j]), np.maximum(d1, d2))
            if span == n - 1:             # the closing rim edge (n-1 -> 0) has a kept face too
                wd = np.maximum(wd, np.arccos(np.clip(nt @ n_out[n - 1], -1, 1)))
            wa = WA[i, k] + WA[k, j] + 0.5 * a2
            # lexicographic: worst dihedral to ~0.5 degree, then area
            m = int(np.lexsort((wa, np.round(wd / 0.0087)))[0])
            WD[i, j], WA[i, j], K[i, j] = wd[m], wa[m], k[m]
            NS[i, j] = nt[m]
    tris, stack = [], [(0, n - 1)]
    while stack:
        i, j = stack.pop()
        if j - i < 2:
            continue
        k = int(K[i, j])
        tris.append((j, k, i))
        stack.append((i, k))
        stack.append((k, j))
    return np.array(tris, np.int64)


class Mesh3:
    """A small mutable 3D triangle mesh for hole filling: centroid splits and
    edge flips, never across a constrained edge."""

    def __init__(self, X, T, constrained, rim_id=None):
        self.X = [np.asarray(x, float) for x in X]
        self.sig = [0.0] * len(self.X)
        self.t, self.alive, self.de = [], [], {}
        self.cons = set(constrained)
        # with rim ids (a band between rims), never make an edge between two
        # vertices of the same rim: such a chord lies flat along the rim
        self.rim_id = None if rim_id is None else [int(r) for r in rim_id] + [-1] * (len(self.X) - len(rim_id))
        for a, b, c in T:
            self._add(int(a), int(b), int(c))

    def _add(self, a, b, c):
        i = len(self.t)
        self.t.append((a, b, c))
        self.alive.append(True)
        for e in ((a, b), (b, c), (c, a)):
            self.de[e] = i
        return i

    def _kill(self, i):
        a, b, c = self.t[i]
        self.alive[i] = False
        for e in ((a, b), (b, c), (c, a)):
            if self.de.get(e) == i:
                del self.de[e]

    def _third(self, i, a, b):
        return [v for v in self.t[i] if v != a and v != b][0]

    def _angle(self, p, a, b):
        u, v = self.X[a] - self.X[p], self.X[b] - self.X[p]
        return np.arccos(np.clip(u @ v / max(np.linalg.norm(u) * np.linalg.norm(v), 1e-30), -1, 1))

    def try_flip(self, a, b):
        if (min(a, b), max(a, b)) in self.cons:
            return False
        ta, tb = self.de.get((a, b)), self.de.get((b, a))
        if ta is None or tb is None:
            return False
        p, q = self._third(ta, a, b), self._third(tb, a, b)
        if p == q or (p, q) in self.de or (q, p) in self.de:
            return False
        if self.rim_id is not None and self.rim_id[p] >= 0 and self.rim_id[p] == self.rim_id[q]:
            return False
        if self._angle(p, a, b) + self._angle(q, a, b) <= np.pi + 1e-9:
            return False
        # the two new triangles must keep facing the way the old pair faced
        X = self.X
        n_old = np.cross(X[b] - X[a], X[p] - X[a]) + np.cross(X[a] - X[b], X[q] - X[b])
        n1 = np.cross(X[q] - X[a], X[p] - X[a])
        n2 = np.cross(X[b] - X[q], X[p] - X[q])
        if n1 @ n_old <= 0 or n2 @ n_old <= 0:
            return False
        self._kill(ta)
        self._kill(tb)
        self._add(a, q, p)
        self._add(q, b, p)
        return True

    def relax(self, max_rounds=30):
        for _ in range(max_rounds):
            flipped = 0
            for i in range(len(self.t)):
                if not self.alive[i]:
                    continue
                a, b, c = self.t[i]
                for x, y in ((a, b), (b, c), (c, a)):
                    if self.try_flip(x, y):
                        flipped += 1
                        break
            if not flipped:
                return

    def refine(self, alpha=np.sqrt(2), max_rounds=40):
        """Liepa: split a triangle at its centroid while the centroid is farther
        than sigma/alpha from each corner (sigma interpolates the rim's edge length)."""
        for _ in range(max_rounds):
            split = 0
            for i in range(len(self.t)):
                if not self.alive[i]:
                    continue
                a, b, c = self.t[i]
                X = self.X
                cen = (X[a] + X[b] + X[c]) / 3
                sc = (self.sig[a] + self.sig[b] + self.sig[c]) / 3
                if any(alpha * np.linalg.norm(cen - X[m]) <= max(sc, self.sig[m]) for m in (a, b, c)):
                    continue
                k = len(self.X)
                self.X.append(cen)
                self.sig.append(sc)
                if self.rim_id is not None:
                    self.rim_id.append(-1)
                self._kill(i)
                self._add(a, b, k)
                self._add(b, c, k)
                self._add(c, a, k)
                for x, y in ((a, b), (b, c), (c, a)):
                    self.try_flip(x, y)
                split += 1
            self.relax()
            if not split:
                return

    def arrays(self):
        return np.array(self.X), np.array([t for t, al in zip(self.t, self.alive) if al], np.int64)

    def collapse_short(self, min_len, fixed, max_collapses=10000):
        """Collapse interior edges shorter than min_len (into the fixed end when
        one end is fixed, else to the midpoint) when the link condition holds and
        no remaining triangle turns over. Fixed vertices and constrained edges stay."""
        done = 0
        while done < max_collapses:
            vt = {}
            for i, t in enumerate(self.t):
                if self.alive[i]:
                    for v in t:
                        vt.setdefault(v, []).append(i)
            cand = []
            for (a, b), i in self.de.items():
                if a < b and (min(a, b), max(a, b)) not in self.cons and not (a in fixed and b in fixed):
                    L = np.linalg.norm(self.X[a] - self.X[b])
                    if L < min_len:
                        cand.append((L, a, b))
            if not cand:
                return done
            cand.sort()
            progressed = False
            for _, a, b in cand:
                if b in fixed:
                    a, b = b, a
                if (a, b) not in self.de and (b, a) not in self.de:
                    continue
                ta = [i for i in vt.get(a, []) if self.alive[i]]
                tb = [i for i in vt.get(b, []) if self.alive[i]]
                both = [i for i in tb if a in self.t[i]]
                nbr = lambda tri: {v for i in tri for v in self.t[i]}  # noqa: E731
                common = (nbr(ta) & nbr(tb)) - {a, b}
                opp = {v for i in both for v in self.t[i] if v not in (a, b)}
                if common != opp:
                    continue
                p = self.X[a] if a in fixed else 0.5 * (self.X[a] + self.X[b])
                ok = True
                for i in tb + ta:
                    if i in both:
                        continue
                    t = self.t[i]
                    old = [self.X[v] for v in t]
                    new = [p if v in (a, b) else self.X[v] for v in t]
                    n0 = np.cross(old[1] - old[0], old[2] - old[0])
                    n1 = np.cross(new[1] - new[0], new[2] - new[0])
                    if n0 @ n1 <= 0:
                        ok = False
                        break
                if not ok:
                    continue
                for i in both:
                    self._kill(i)
                for i in tb:
                    if i in both or not self.alive[i]:
                        continue
                    t = tuple(a if v == b else v for v in self.t[i])
                    self._kill(i)
                    self._add(*t)
                self.X[a] = p
                done += 1
                progressed = True
                break
            if not progressed:
                return done
        return done


def fill_loop(X_loop, sigma=None, n_out=None):
    """Fill one rim loop, ordered so the hole lies to the right of each step (as
    rim_loops gives it). n_out[i] is the normal of the kept face across rim edge
    (i, i+1): with it the first triangulation minimises dihedral angles (Liepa),
    without it the area. Returns (X, T); the first len(X_loop) points are the loop."""
    n = len(X_loop)
    if n_out is not None:
        T0 = min_dihedral_triangulation(X_loop, n_out)
    else:
        T0 = min_area_triangulation(X_loop)[:, [2, 1, 0]]   # rim edges run b->a in the fill
    cons = {(min(i, (i + 1) % n), max(i, (i + 1) % n)) for i in range(n)}
    m = Mesh3(X_loop, T0, cons)
    L = np.linalg.norm(np.roll(X_loop, -1, 0) - X_loop, axis=1)
    m.sig = list(0.5 * (L + np.roll(L, 1)) if sigma is None else np.broadcast_to(np.asarray(sigma, float), (n,)))
    m.relax()
    m.refine()
    return m.arrays()


def uniform_laplacian(n, T):
    from scipy.sparse import coo_matrix, diags
    E = np.r_[T[:, [0, 1]], T[:, [1, 2]], T[:, [2, 0]]]
    E = np.unique(np.sort(E, 1), axis=0)
    W = coo_matrix((np.ones(2 * len(E)), (np.r_[E[:, 0], E[:, 1]], np.r_[E[:, 1], E[:, 0]])),
                   shape=(n, n)).tocsr()
    return (diags(np.asarray(W.sum(1)).ravel()) - W).tocsr()


def fair_positions(X, T, known, rows, iters=2, target_fn=None, blend=None):
    """Thin-plate fairing in 3D: unknown vertices minimise sum_i |(L x)_i|^2 / M_i
    over `rows`. The first pass uses the uniform Laplacian (robust on a raw fill),
    later passes cotangent weights from the current shape. Optional pull onto a
    target surface: target_fn(X) -> target points (NaN where undefined), weighted
    by 1/blend^4 like solve_heights."""
    from scipy.sparse import diags
    from scipy.sparse.linalg import spsolve
    X = X.copy()
    unk = np.flatnonzero(~known)
    kn = np.flatnonzero(known)
    if not len(unk):
        return X
    for it in range(iters):
        if it == 0:
            L = uniform_laplacian(len(X), T)
            _, M = cotan_laplacian(X, T)
            M = np.full(len(X), max(float(np.median(M[unk])), 1e-30))
        else:
            L, M = cotan_laplacian(X, T)
        Wr = diags(1.0 / np.sqrt(np.maximum(M[rows], 1e-30)))
        Lr = L[rows]
        A = Wr @ Lr[:, unk]
        Q = (A.T @ A).tocsr()
        tpts = target_fn(X) if (target_fn is not None and blend) else None
        for d in range(3):
            rhs = A.T @ (-(Wr @ (Lr[:, kn] @ X[kn, d])))
            Qd = Q
            if tpts is not None:
                t = tpts[unk, d]
                ok = np.isfinite(t)
                w = np.where(ok, M[unk] / blend ** 4, 0.0)
                Qd = Q + diags(w)
                rhs = rhs + w * np.where(ok, t, 0.0)
            Qd = Qd + diags(np.full(len(unk), 1e-12 * float(Qd.diagonal().mean() or 1.0)))
            X[unk, d] = spsolve(Qd.tocsc(), rhs)
    return X


def improve_mesh(X, T, nfix, constrained, rounds=4, step=0.5, min_len=None, rim_id=None):
    """Triangle quality on a faired fill, the first nfix vertices (the rim) fixed:
    collapse edges far shorter than the typical edge, 3D Delaunay flips (never
    across a constrained edge), then tangential smoothing -- each free vertex moves
    toward its neighbours' centroid within its tangent plane, so the shape stays
    while slivers open up. Returns (X, T) with unused vertices dropped; rim
    indices are unchanged."""
    X = np.asarray(X, float).copy()
    fixed = set(range(nfix))
    for _ in range(rounds):
        m = Mesh3(X, T, constrained, rim_id)
        if min_len is None:
            E = np.r_[T[:, [0, 1]], T[:, [1, 2]], T[:, [2, 0]]]
            ml = 0.3 * float(np.median(np.linalg.norm(X[E[:, 0]] - X[E[:, 1]], axis=1)))
        else:
            ml = min_len
        m.collapse_short(ml, fixed)
        m.relax()
        X, T = m.arrays()
        n = len(X)
        nb = np.zeros((n, 3))
        cnt = np.zeros(n)
        for k in range(3):
            for j in (1, 2):
                np.add.at(nb, T[:, k], X[T[:, (k + j) % 3]])
                np.add.at(cnt, T[:, k], 1)
        vn = np.zeros((n, 3))
        c = np.cross(X[T[:, 1]] - X[T[:, 0]], X[T[:, 2]] - X[T[:, 0]])
        for k in range(3):
            np.add.at(vn, T[:, k], c)
        vn /= np.maximum(np.linalg.norm(vn, axis=1, keepdims=True), 1e-30)
        d = nb / np.maximum(cnt, 1)[:, None] - X
        d -= (d * vn).sum(1, keepdims=True) * vn
        Xn = X.copy()
        mov = np.arange(nfix, n)
        Xn[mov] += step * d[mov]
        # keep a move only if no incident triangle turns over
        n_old = np.cross(X[T[:, 1]] - X[T[:, 0]], X[T[:, 2]] - X[T[:, 0]])
        n_new = np.cross(Xn[T[:, 1]] - Xn[T[:, 0]], Xn[T[:, 2]] - Xn[T[:, 0]])
        bad = (n_old * n_new).sum(1) <= 0
        if bad.any():
            undo = np.unique(T[bad])
            Xn[undo] = X[undo]
        X = Xn
    m = Mesh3(X, T, constrained, rim_id)
    m.relax()
    X, T = m.arrays()
    used = np.zeros(len(X), bool)
    used[:nfix] = True
    used[np.unique(T)] = True
    remap = -np.ones(len(X), np.int64)
    remap[used] = np.arange(int(used.sum()))
    return X[used], remap[T]


def _loop_progress(X, axis, c):
    """Unwrapped turn (0 at the first point, about 1 after a full loop) of a
    closed loop of points around an axis through c."""
    u = np.cross(axis, [1.0, 0.0, 0.0])
    if np.linalg.norm(u) < 1e-6:
        u = np.cross(axis, [0.0, 1.0, 0.0])
    u /= np.linalg.norm(u)
    v = np.cross(axis, u)
    r = X - c
    th = np.unwrap(np.arctan2(r @ v, r @ u))
    return (th - th[0]) / (2 * np.pi)


def zipper(A, Bp):
    """Triangle strip between two closed loops of points that run the same way
    (A in rim order, Bp the other rim reversed); indices: A is 0..n-1, Bp is
    n..n+m-1. A triangle is (b, a', a) where A advances and (b, b', a) where Bp
    advances, so both loops' rim edges appear in the band reversed. The march
    follows each loop's turn around their common axis, so jagged (staircase)
    rims do not fold the strip."""
    n, m = len(A), len(Bp)
    k0 = int(np.argmin(np.linalg.norm(Bp - A[0], axis=1)))
    order = np.r_[np.arange(k0, m), np.arange(0, k0)]
    B = Bp[order]
    c = np.r_[A, B].mean(0)
    # the loops' axis: the normal of A's best-fit plane, signed by A's turning
    _, _, vt = np.linalg.svd(A - A.mean(0), full_matrices=False)
    axis = vt[2]
    if np.cross(A - c, np.roll(A, -1, 0) - c).sum(0) @ axis < 0:
        axis = -axis
    tA = np.r_[_loop_progress(A, axis, c), 1.0]
    tB = np.r_[_loop_progress(B, axis, c), 1.0]
    i = j = 0
    T = []
    while i < n or j < m:
        ai, ai1 = i % n, (i + 1) % n
        bj, bj1 = j % m, (j + 1) % m
        if i >= n:
            adv_a = False
        elif j >= m:
            adv_a = True
        else:
            # advance the side that is behind around the loop
            adv_a = tA[i + 1] <= tB[j + 1]
        if adv_a:
            T.append((n + order[bj], ai1, ai))
            i += 1
        else:
            T.append((n + order[bj], n + order[bj1], ai))
            j += 1
    return np.array(T, np.int64)


def cut_by_planes(V, F, attrs, planes, offset, snap=None):
    """Keep the part of triangle mesh (V, F) on the inner side of every plane
    (point, unit normal), shifted inward by `offset`: triangles crossing a plane
    are split exactly, so the cut edge lies on the plane. Vertices within `snap`
    of a plane are first moved onto it (default: a quarter of the median edge),
    so no sliver is left beside an old vertex. attrs: per-vertex arrays (UVs,
    world positions) interpolated like V. Returns (V, F, attrs)."""
    V = np.asarray(V, float).copy()
    attrs = [np.asarray(a, float).copy() for a in attrs]
    F = np.asarray(F, np.int64)
    if snap is None:
        e = np.linalg.norm(V[F[:, 0]] - V[F[:, 1]], axis=1)
        snap = 0.25 * float(np.median(e))
    for pl in planes:
        p, nrm = pl[0], pl[1]
        radius = pl[2] if len(pl) > 2 else None
        d = (V - p) @ nrm - offset
        if radius is not None:
            # the plane only cuts within `radius` of its axis (a disk, not a wall)
            rel = V - p
            r = np.linalg.norm(rel - np.outer(rel @ nrm, nrm), axis=1)
            d = np.where(r <= radius, d, np.abs(d) + snap * 4)
        near = np.abs(d) < snap
        if near.any():
            # slide snapped vertices onto the plane; attrs follow the same move
            # proportionally along the vertex's own normal-free offset
            V[near] -= d[near, None] * nrm
            d[near] = 0.0
        sgn = np.sign(d)                       # +1 inside, 0 on the plane, -1 outside
        fs = sgn[F]
        keep_all = (fs >= 0).all(1) & (fs > 0).any(1)
        drop_all = (fs <= 0).all(1)
        cross = ~keep_all & ~drop_all
        newV, newA, edge_pt = [], [[] for _ in attrs], {}
        nv0 = len(V)

        def ept(a, b):
            key = (min(a, b), max(a, b))
            if key not in edge_pt:
                t = d[a] / (d[a] - d[b])
                newV.append(V[a] + t * (V[b] - V[a]))
                for k, A in enumerate(attrs):
                    newA[k].append(A[a] + t * (A[b] - A[a]))
                edge_pt[key] = nv0 + len(newV) - 1
            return edge_pt[key]
        out = [F[keep_all]]
        tris = []
        for f in np.flatnonzero(cross):
            c3 = [int(x) for x in F[f]]
            s3 = [sgn[x] for x in c3]
            # rotate so the corners read (pivot, next, next-next) with a fixed pattern
            for _ in range(3):
                if s3.count(1) == 1 and s3[0] == 1:
                    break
                if s3.count(1) == 2 and s3[0] != 1:
                    break
                c3, s3 = c3[1:] + c3[:1], s3[1:] + s3[:1]
            a, b, c = c3
            sa, sb, sc = s3
            if s3.count(1) == 1:          # a inside; b, c outside or on the plane
                pb = b if sb == 0 else ept(a, b)
                pc = c if sc == 0 else ept(a, c)
                tris.append((a, pb, pc))
            else:                          # b, c inside; a outside or on the plane
                if sa == 0:
                    tris.append((a, b, c))
                else:
                    pab, pac = ept(a, b), ept(a, c)
                    tris.append((pab, b, c))
                    tris.append((pab, c, pac))
        if tris:
            out.append(np.array(tris, np.int64))
        F = np.concatenate(out)
        if newV:
            V = np.r_[V, np.array(newV)]
            attrs = [np.r_[A, np.array(nA)] for A, nA in zip(attrs, newA)]
        used = np.unique(F)
        remap = -np.ones(len(V), np.int64)
        remap[used] = np.arange(len(used))
        V, F = V[used], remap[F]
        attrs = [A[used] for A in attrs]
    return V, F, attrs


def bridge_loops(XA, XB, sigma_scale=1.0):
    """A band between two rim loops, each in its own rim order (its kept faces on
    the left of every step). Returns (X, T): the first len(XA) points are XA, the
    next len(XB) are XB, then the interior added by refinement."""
    n, m = len(XA), len(XB)
    T0 = zipper(XA, XB[::-1])
    # the zipper indexed the reversed XB; map back to XB's own order
    remap = np.r_[np.arange(n), n + (m - 1 - np.arange(m))]
    T0 = remap[T0]
    cons = {(min(i, (i + 1) % n), max(i, (i + 1) % n)) for i in range(n)}
    cons |= {(n + min(j, (j + 1) % m), n + max(j, (j + 1) % m)) for j in range(m)}
    mesh = Mesh3(np.r_[XA, XB], T0, cons, rim_id=np.r_[np.zeros(n), np.ones(m)])
    LA = np.linalg.norm(np.roll(XA, -1, 0) - XA, axis=1)
    LB = np.linalg.norm(np.roll(XB, -1, 0) - XB, axis=1)
    mesh.sig = list(np.r_[0.5 * (LA + np.roll(LA, 1)), 0.5 * (LB + np.roll(LB, 1))] / max(sigma_scale, 1e-3))
    mesh.relax()
    mesh.refine()
    return mesh.arrays()


def lscm(X, T, pin=None):
    """Least-squares conformal map of a disk-like triangle mesh to the plane
    (Levy et al. 2002), two boundary vertices pinned."""
    from scipy.sparse import coo_matrix
    from scipy.sparse.linalg import lsqr
    n = len(X)
    a, b, c = X[T[:, 0]], X[T[:, 1]], X[T[:, 2]]
    e1 = b - a
    l1 = np.linalg.norm(e1, axis=1)
    ex = e1 / np.maximum(l1, 1e-30)[:, None]
    nrm = np.cross(e1, c - a)
    area2 = np.linalg.norm(nrm, axis=1)
    ey = np.cross(nrm / np.maximum(area2, 1e-30)[:, None], ex)
    p = np.zeros((len(T), 3, 2))
    p[:, 1, 0] = l1
    p[:, 2, 0] = ((c - a) * ex).sum(1)
    p[:, 2, 1] = ((c - a) * ey).sum(1)
    s = 1.0 / np.sqrt(np.maximum(area2, 1e-30))
    rows, cols, vals = [], [], []
    r_re = np.arange(len(T)) * 2
    r_im = r_re + 1
    for j in range(3):
        k, l = (j + 1) % 3, (j + 2) % 3
        wr = (p[:, l, 0] - p[:, k, 0]) * s
        wi = (p[:, l, 1] - p[:, k, 1]) * s
        vj = T[:, j]
        rows += [r_re, r_re, r_im, r_im]
        cols += [vj, n + vj, vj, n + vj]
        vals += [wr, -wi, wi, wr]
    A = coo_matrix((np.concatenate(vals), (np.concatenate(rows), np.concatenate(cols))),
                   shape=(2 * len(T), 2 * n)).tocsc()
    if pin is None:
        vs = np.unique(T)
        sub = vs if len(vs) < 2000 else vs[:: max(1, len(vs) // 2000)]
        d = np.linalg.norm(X[sub][:, None] - X[sub][None], axis=2)
        i, j = np.unravel_index(np.argmax(d), d.shape)
        pin = (sub[i], sub[j])
    i0, i1 = pin
    fixed = np.array([i0, n + i0, i1, n + i1])
    fv = np.array([0.0, 0.0, 1.0, 0.0]) * np.linalg.norm(X[i1] - X[i0])
    free = np.setdiff1d(np.arange(2 * n), fixed)
    sol = lsqr(A[:, free], -(A[:, fixed] @ fv), atol=1e-12, btol=1e-12, iter_lim=50000)[0]
    x = np.zeros(2 * n)
    x[free] = sol
    x[fixed] = fv
    return np.c_[x[:n], x[n:]]
