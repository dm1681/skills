# /// script
# requires-python = ">=3.10"
# dependencies = ["numpy>=2", "scipy>=1.13", "open3d>=0.18"]
# ///
"""Separate skin pressed into skin in a CC5 morph target (bind-pose OBJ, level 0).

A wrap follows the source model, so where the source's thighs, glutes, toes or lips touch,
the morph pushes one side of the base's skin through the other. In the bind pose that is a
poke-through clean.py fails (a bodybuilder: inner thighs 20 mm, glute cleft 3.5 mm, toes
1-2 mm). This step labels the two sides of each contact on the untouched base and finds
every vertex of one side inside the other side's volume (a ray toward its own side leaves
the other surface through a back face). It moves both sides apart by half the depth plus a
gap, with a smooth falloff over the surrounding skin, and repeats until no vertex is deeper
than the tolerance.

Pairs:
  legs  left against right of the base's midline, below --legs-top of the height (inner
        thighs, glute cleft), pushed apart sideways
  toes  each pair of neighbouring toes of each foot (a toe is the skin nearest its toenail),
        pushed apart along the line between their nails
  lips  upper against lower lip, pushed apart vertically. Off by default: closed lips are
        base design (clean.py --base) and the mouth often carries the likeness

usage: uv run resolve_contacts.py --ref BASE_BIND.obj --obj TARGET.obj --out OUT.obj
          [--pairs legs,toes] [--gap-mm 0.4] [--toe-gap-mm 1.0] [--report R.json]
BASE_BIND.obj  the base's bind OBJ from export_base (labels only; same vertex layout as
               TARGET). Use the export of the avatar the morph is built on.
TARGET.obj     make_target.py's output. Run transplant_key.py on OUT.obj, not on TARGET.obj.
Done when every pair's last iteration reports max_depth_mm 0 (or below --tol-mm).
"""
import argparse
import json
import sys
from pathlib import Path

import numpy as np
import open3d as o3d

sys.path.insert(0, str(Path(__file__).resolve().parent))
from cc5mesh import BODY, HEAD_MAT, Frame, Obj  # noqa: E402

SKIN = ("Std_Skin_Head", "Std_Skin_Body", "Std_Skin_Arm", "Std_Skin_Leg", "Std_Nails")


def triangles(obj, vmask):
    """Body triangles (fan-split polygons) whose corners all lie in vmask."""
    tris = []
    for f, g, m in zip(obj.faces, obj.fgrp, obj.fmat):
        if g != BODY or m not in SKIN:
            continue
        for k in range(1, len(f) - 1):
            t = (f[0], f[k], f[k + 1])
            if vmask[list(t)].all():
                tris.append(t)
    return np.asarray(tris, np.int64).reshape(-1, 3)


def neighbours(obj, n):
    nb = [[] for _ in range(n)]
    for a, b in obj.edges(BODY):
        nb[a].append(b)
        nb[b].append(a)
    return nb


def spread(push, region, nb, falloff, rounds):
    """Smooth falloff around the pushed vertices: d = max(push, falloff * mean(d of neighbours))."""
    d = push.copy()
    idx = np.flatnonzero(region)
    for _ in range(rounds):
        m = np.array([np.mean(d[nb[i]]) if nb[i] else 0.0 for i in idx])
        d[idx] = np.maximum(push[idx], falloff * m)
    return d


def depth_inside(P, src, direction, tris_other, reach):
    """For vertices src: distance along `direction` to where the ray leaves the other side's
    surface through a back face (the vertex is inside that side); 0 when it is outside."""
    if not len(src) or not len(tris_other):
        return np.zeros(len(src))
    scene = o3d.t.geometry.RaycastingScene()
    mesh = o3d.t.geometry.TriangleMesh()
    mesh.vertex.positions = o3d.core.Tensor(P.astype(np.float32))
    mesh.triangle.indices = o3d.core.Tensor(tris_other.astype(np.int32))
    scene.add_triangles(mesh)
    dirs = np.broadcast_to(direction, (len(src), 3)) if direction.ndim == 1 else direction
    rays = np.concatenate([P[src], dirs], 1).astype(np.float32)
    ans = scene.cast_rays(o3d.core.Tensor(rays))
    t = ans["t_hit"].numpy()
    nrm = ans["primitive_normals"].numpy()
    hit = np.isfinite(t) & (t < reach)
    exits = hit & ((nrm * dirs).sum(1) > 0.05)
    return np.where(exits, t, 0.0)


def lip_sides(R, nb, region, rel_y, outer):
    """+1 upper lip, -1 lower lip, 0 outside the region: nearest seed set by edge-length
    Dijkstra inside the region (seeds: outer lip surface 5+ mm above / below the line)."""
    import heapq
    side = np.zeros(len(R), np.int64)
    dist = {}
    for s, seeds in ((1, np.flatnonzero(region & outer & (rel_y > 0.5))),
                     (-1, np.flatnonzero(region & outer & (rel_y < -0.5)))):
        d = np.full(len(R), np.inf)
        h = [(0.0, int(v)) for v in seeds]
        d[seeds] = 0.0
        heapq.heapify(h)
        while h:
            dv, v = heapq.heappop(h)
            if dv > d[v]:
                continue
            for w in nb[v]:
                if not region[w]:
                    continue
                nd = dv + float(np.linalg.norm(R[v] - R[w]))
                if nd < d[w]:
                    d[w] = nd
                    heapq.heappush(h, (nd, w))
        dist[s] = d
    reach = np.isfinite(dist[1]) | np.isfinite(dist[-1])
    side[region & reach] = np.where(dist[1][region & reach] <= dist[-1][region & reach], 1, -1)
    return side


def geodesic(R, nb, region, seeds):
    import heapq
    d = np.full(len(R), np.inf)
    d[seeds] = 0.0
    h = [(0.0, int(v)) for v in seeds]
    heapq.heapify(h)
    while h:
        dv, v = heapq.heappop(h)
        if dv > d[v]:
            continue
        for w in nb[v]:
            if not region[w]:
                continue
            nd = dv + float(np.linalg.norm(R[v] - R[w]))
            if nd < d[w]:
                d[w] = nd
                heapq.heappush(h, (nd, w))
    return d


def toe_pairs(ref, R, fr, nb, skin, hgt, lat, reach_cm):
    """Neighbouring toes of each foot: each toe is the skin nearest (geodesically) to one
    toenail, within reach_cm of it; pairs are neighbours by lateral order, pushed apart along
    the line between their nails (horizontal)."""
    nails = ref.material_mask("Std_Nails") & (ref.vgrp == BODY) & (hgt < 0.06 * fr.height)
    foot = (skin | nails) & (hgt < 0.08 * fr.height)
    # toenail components
    comp = -np.ones(len(R), np.int64)
    k = 0
    for v in np.flatnonzero(nails):
        if comp[v] >= 0:
            continue
        st = [v]
        while st:
            x = st.pop()
            if comp[x] >= 0:
                continue
            comp[x] = k
            st.extend(w for w in nb[x] if nails[w] and comp[w] < 0)
        k += 1
    out = []
    for s in (1, -1):
        ids = [c for c in range(k) if np.sign(lat[comp == c].mean()) == s]
        if len(ids) < 2:
            continue
        cen = {c: R[comp == c].mean(0) for c in ids}
        region_f = foot & (np.sign(lat) == s)
        dist = np.stack([geodesic(R, nb, region_f, np.flatnonzero(comp == c)) for c in ids])
        near = np.argmin(dist, 0)
        dmin = dist.min(0)
        toe_of = np.where(region_f & (dmin < reach_cm), np.array(ids)[near], -1)
        order = sorted(ids, key=lambda c: abs(cen[c] @ fr.lat - fr.mid))      # big toe first
        for a_, b_ in zip(order[:-1], order[1:]):
            ax = cen[b_] - cen[a_]
            ax -= (ax @ fr.up) * fr.up
            ax /= np.linalg.norm(ax)
            side = np.where(toe_of == b_, 1, np.where(toe_of == a_, -1, 0))
            out.append({"name": f"{'L' if s > 0 else 'R'}{order.index(a_) + 1}{order.index(b_) + 1}",
                        "side": side, "region": side != 0, "axis": ax})
    return out


def resolve(P, side, region_mask, axis, nb, gap, reach, falloff, rounds, iters, tol, obj):
    """side: +1 / -1 per vertex (0 = neither). Each side moves along +axis*side."""
    log = []
    A = np.flatnonzero(region_mask & (side > 0))
    B = np.flatnonzero(region_mask & (side < 0))
    mA = np.zeros(len(P), bool); mA[A] = True
    mB = np.zeros(len(P), bool); mB[B] = True
    tA, tB = triangles(obj, mA), triangles(obj, mB)
    total = np.zeros(len(P))
    for it in range(iters):
        dA = depth_inside(P, A, axis, tB, reach)
        dB = depth_inside(P, B, -axis, tA, reach)
        deep = max(dA.max(initial=0), dB.max(initial=0))
        log.append({"iter": it, "max_depth_mm": round(10 * float(deep), 3),
                    "inside_A": int((dA > 0).sum()), "inside_B": int((dB > 0).sum())})
        if deep * 10 <= tol:
            break
        push = np.zeros(len(P))
        push[A[dA > 0]] = dA[dA > 0] / 2 + gap / 2
        push[B[dB > 0]] = dB[dB > 0] / 2 + gap / 2
        d = spread(push, region_mask & (side != 0), nb, falloff, rounds)
        P = P + (d * side)[:, None] * axis[None, :]
        total += d
    return P, log, total


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--ref", required=True)
    ap.add_argument("--obj", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--pairs", default="legs,toes", help="comma list of legs, toes, lips")
    ap.add_argument("--gap-mm", type=float, default=0.4)
    ap.add_argument("--tol-mm", type=float, default=0.05)
    ap.add_argument("--midline-mm", type=float, default=0.5, help="legs: vertices this close to the base midline belong to neither side")
    ap.add_argument("--legs-top", type=float, default=0.58, help="legs region: below this fraction of the height")
    ap.add_argument("--toe-gap-mm", type=float, default=1.0)
    ap.add_argument("--toe-reach-cm", type=float, default=4.0)
    ap.add_argument("--falloff", type=float, default=0.8)
    ap.add_argument("--rounds", type=int, default=12)
    ap.add_argument("--iters", type=int, default=12)
    ap.add_argument("--report")
    a = ap.parse_args()

    ref, obj = Obj(a.ref), Obj(a.obj)
    assert len(ref) == len(obj), (len(ref), len(obj))
    fr = Frame(ref)
    n = len(obj)
    body = (ref.vgrp == BODY)
    skin = np.zeros(n, bool)
    for m in SKIN:
        skin |= ref.material_mask(m)
    skin &= body
    nb = neighbours(obj, n)
    R = ref.V
    lat = R @ fr.lat - fr.mid
    hgt = R @ fr.up - fr.floor
    P = obj.V.copy()
    report = {"ref": a.ref, "obj": a.obj, "out": a.out, "gap_mm": a.gap_mm, "pairs": {}}
    for pair in a.pairs.split(","):
        if pair == "legs":
            side = np.where(lat > a.midline_mm / 10, 1, np.where(lat < -a.midline_mm / 10, -1, 0))
            region = skin & (hgt < a.legs_top * fr.height)
            axis = fr.lat
        elif pair == "lips":
            up_t = np.flatnonzero(ref.material_mask("Std_Upper_Teeth"))
            lo_t = np.flatnonzero(ref.material_mask("Std_Lower_Teeth"))
            y0 = 0.5 * ((R[up_t] @ fr.up).min() + (R[lo_t] @ fr.up).max())
            front = (R[up_t] @ fr.fwd).max()
            head = ref.material_mask(HEAD_MAT) & body
            rel_y = R @ fr.up - y0
            region = head & (np.abs(lat) < 3.4) & (np.abs(rel_y) < 1.6) & (R @ fr.fwd > front - 1.5)
            # upper / lower lip by geodesic distance from seeds well above and below the lip line:
            # the lips meet only at the corners and inside the mouth, so the split follows the line
            side = lip_sides(R, nb, region, rel_y, R @ fr.fwd > front - 0.4)
            axis = fr.up
            report.setdefault("lips_frame", {"y0": round(float(y0), 3), "teeth_front": round(float(front), 3), "n": int(region.sum())})
        elif pair == "toes":
            for tp in toe_pairs(ref, R, fr, nb, skin, hgt, lat, a.toe_reach_cm):
                P, log, moved = resolve(P, tp["side"], tp["region"], tp["axis"], nb, a.toe_gap_mm / 10, 3.0,
                                        a.falloff, a.rounds, a.iters, a.tol_mm, obj)
                report["pairs"][f"toes_{tp['name']}"] = {"iters": log, "vertices_moved": int((moved > 1e-4).sum()),
                                                         "max_move_mm": round(10 * float(moved.max(initial=0)), 2),
                                                         "region_vertices": int(tp["region"].sum())}
            continue
        else:
            raise SystemExit(f"unknown pair {pair}")
        P, log, moved = resolve(P, side, region, axis, nb, a.gap_mm / 10, 6.0, a.falloff, a.rounds, a.iters,
                                a.tol_mm, obj)
        report["pairs"][pair] = {"iters": log, "vertices_moved": int((moved > 1e-4).sum()),
                                 "max_move_mm": round(10 * float(moved.max(initial=0)), 2),
                                 "region_vertices": int(region.sum())}
    obj.write(a.out, P)
    d = np.linalg.norm(P - obj.V, axis=1) * 10
    report["moved_mm"] = {"max": round(float(d.max()), 2), "p99": round(float(np.percentile(d[d > 0], 99)) if (d > 0).any() else 0, 2),
                          "count": int((d > 0.01).sum())}
    if a.report:
        Path(a.report).write_text(json.dumps(report, indent=1))
    print(json.dumps(report, indent=1))


if __name__ == "__main__":
    main()
