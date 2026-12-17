"""Move a build script's numbers until its model matches the references.

BUILD.py defines   build(**params)   which makes the objects in an empty scene, and may return
{"anchor name": (x, y, z), ...} for points that are marked in the pictures.
TASK.json:
{
 "params":  {"height": [0.08, 0.12], "belly": [0.0, 0.02, 0.005]},        low, high, start (left out: the middle, and the prior pulls towards it)
 "views":   [{"camera": "ref", "matte": "ref_matte.png", "points": {"handle top": [412, 190]}, "weight": 1,
              "ignore": "ref_ignore.png"},     white = does not count: an occluder, loose cloth over a body
             {"camera": "side", "matte": "side_matte.png", "held_out": true}],
 "cameras": "cameras.json"
}
Score = outline mismatch weighted by how far off it is + marked-point distance + prior towards the start.
A held-out view is scored and reported, and never steers the search.
BUILD.py may also define   weights(**params)   : what best.json is to hold for the next tool, as "weights".
BUILD.py may also define   penalty(**params)   : 0 when the numbers are possible, else how bad, in units of the misfit.
Modes: --grid N   N steps along each named --sweep parameter, all combinations, listed in log.jsonl
       --optimise N   N evaluations of CMA-ES over every parameter
"""
import argparse, itertools, runpy, sys, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
from common import *


def thin(a, k):
    """Every k-th pixel. Averaging and cutting at one half would trim all edges, and the search would fit a model too small."""
    return a[k // 2::k, k // 2::k][:a.shape[0] // k, :a.shape[1] // k]


def distance(m, care, cap=64):
    """Steps from each pixel to the nearest pixel of the other side that counts; plain numpy because Blender has no scipy."""
    out = np.zeros(m.shape, np.float32)
    for s in (m, ~m):
        x, d = s | ~care, np.zeros(m.shape, np.float32)
        for i in range(cap):
            if not (x & s).any():
                break
            d[x] += 1
            p = np.pad(x, 1, constant_values=True)
            x = x & p[:-2, 1:-1] & p[2:, 1:-1] & p[1:-1, :-2] & p[1:-1, 2:]
            if i % 2:  # alternate with the diagonal neighbours for a rounder distance
                x = x & p[:-2, :-2] & p[2:, 2:] & p[:-2, 2:] & p[2:, :-2]
        out[s] = d[s]
    return out


class View:
    def __init__(s, v, cams, base, px):
        s.name, s.held, s.w, s.cam = v["camera"], bool(v.get("held_out")), v.get("weight", 1.0), cams[v["camera"]]
        w, h = s.cam["size"]
        s.k = max(1, round(max(w, h) / px))
        s.small = {**s.cam, "size": [w // s.k, h // s.k], **({"ortho_px_per_m": s.cam["ortho_px_per_m"] / s.k} if s.cam.get("ortho_px_per_m") else {"f": s.cam["f"] / s.k})}
        s.small["pp"] = [(x - s.k // 2 - .5 + s.k / 2) / s.k for x in s.cam.get("pp") or (w / 2, h / 2)]  # the centre of a small pixel is that of the pixel taken
        s.mask = None
        if v.get("matte"):
            a = read_png(base / v["matte"])
            if (a.shape[1], a.shape[0]) != (w, h):
                raise SystemExit(f"{v['matte']} is {a.shape[1]}x{a.shape[0]} but camera {s.name} is {w}x{h}")
            a = a[..., 3] if a[..., 3].min() < .5 else a[..., :3].max(2)
            m = thin(a, s.k) > .5
            # Work on a canvas twice the picture's size. Without the margin, a part that grows out of the
            # frame costs nothing, and the search pushes parts out of the picture to hide their error.
            px, py = s.small["size"][0] // 2, s.small["size"][1] // 2
            s.care = np.ones((m.shape[0] + 2 * py, m.shape[1] + 2 * px), bool)
            if v.get("ignore"):
                g = read_png(base / v["ignore"])
                if (g.shape[1], g.shape[0]) != (w, h):
                    raise SystemExit(f"{v['ignore']} is not the size of camera {s.name}")
                s.care[py:py + m.shape[0], px:px + m.shape[1]] = thin(g[..., 3] if g[..., 3].min() < .5 else g[..., :3].max(2), s.k) <= .5
            seen = m | ~s.care[py:py + m.shape[0], px:px + m.shape[1]]  # what is ignored at the edge may go on outside too
            for edge, strip in ((seen[0], np.s_[:py]), (seen[-1], np.s_[-py:]), (seen[:, 0], np.s_[:, :px]), (seen[:, -1], np.s_[:, -px:])):
                if edge.any():  # cropped here: what lies beyond is unknown
                    s.care[strip] = False
            s.small["size"] = [s.small["size"][0] + 2 * px, s.small["size"][1] + 2 * py]
            s.small["pp"] = [s.small["pp"][0] + px, s.small["pp"][1] + py]
            s.mask = np.pad(m, ((py, py), (px, px)))
            s.dist = distance(s.mask, s.care, max(m.shape))
            if not (s.mask & s.care).any():
                raise SystemExit(f"{s.name}: the ignore mask leaves nothing of the matte to compare")
            if not (~s.mask & s.care).any():
                raise SystemExit(f"{s.name}: the ignore mask hides all background, so a model that is too big would cost nothing")
            s.h = max(1, np.ptp(np.where((s.mask & s.care).any(1))[0]))
        s.pts = v.get("points") or {}
        if s.mask is None and not s.pts:
            raise SystemExit(f"view {s.name}: give it a matte or points; with neither it would score a perfect 0. Read: {sorted(v)}")


def silhouette(V, T, cam):
    """Filled outline of a triangle soup, without rendering: scanlines in numpy."""
    w, h = cam["size"]
    uv, z = project(cam, V)
    t = T[(z[T] > 1e-6).all(1)]
    P = uv[t]
    lo, hi = P.min(1), P.max(1)
    k = (hi[:, 0] > 0) & (lo[:, 0] < w) & (hi[:, 1] > 0) & (lo[:, 1] < h)
    P, lo, hi = P[k], lo[k], hi[k]
    y0, y1 = np.clip(np.ceil(lo[:, 1] - .5), 0, h).astype(int), np.clip(np.floor(hi[:, 1] - .5) + 1, 0, h).astype(int)
    n = np.maximum(y1 - y0, 0)
    i = np.repeat(np.arange(len(P)), n)
    if not len(i):
        return np.zeros((h, w), bool)
    y = y0[i] + np.arange(len(i)) - np.repeat(np.cumsum(n) - n, n)
    xl, xr = np.full(len(i), np.inf), np.full(len(i), -np.inf)
    Y = y + .5
    for a, b in ((0, 1), (1, 2), (2, 0)):
        A, B = P[i, a], P[i, b]
        dy = B[:, 1] - A[:, 1]
        ok = (np.minimum(A[:, 1], B[:, 1]) <= Y) & (np.maximum(A[:, 1], B[:, 1]) >= Y) & (np.abs(dy) > 1e-12)
        x = A[:, 0] + (Y - A[:, 1]) / np.where(ok, dy, 1) * (B[:, 0] - A[:, 0])
        xl, xr = np.where(ok, np.minimum(xl, x), xl), np.where(ok, np.maximum(xr, x), xr)
    ok = np.isfinite(xl) & np.isfinite(xr)
    y, a, b = y[ok], np.clip(np.ceil(xl[ok] - .5), 0, w).astype(int), np.clip(np.floor(xr[ok] - .5) + 1, 0, w).astype(int)
    g = b > a
    D = np.zeros((h, w + 1), np.int32)
    np.add.at(D, (y[g], a[g]), 1)
    np.add.at(D, (y[g], b[g]), -1)
    return np.cumsum(D, 1)[:, :w] > 0


class Problem:
    def __init__(s, build, T, base, px):
        s.build, s.names = build, list(T["params"])
        B = [T["params"][n] for n in s.names]
        s.lo, s.hi = np.array([b[0] for b in B], float), np.array([b[1] for b in B], float)
        s.x0 = np.array([b[2] if len(b) > 2 else (b[0] + b[1]) / 2 for b in B], float)
        cams = json.loads((base / T["cameras"]).read_text(encoding="utf-8"))
        s.views = [View(v, cams.get("cameras") or {"ref": cams}, base, px) for v in T["views"]]
        if both := {v.name for v in s.views if v.held} & {v.name for v in s.views if not v.held}:
            raise SystemExit(f"{sorted(both)} is fitted and held out at once: a view that shaped the model cannot judge it")
        if (s.hi <= s.lo).any():
            raise SystemExit(f"low must be below high: {[n for n, l, h in zip(s.names, s.lo, s.hi) if h <= l]}")
        if not any(v.w > 0 and not v.held and (v.pts or v.mask is not None and v.care.any()) for v in s.views):
            raise SystemExit("nothing to fit to: give a view that is not held out a matte or points")
        s.prior, s.log = T.get("prior", 0.002), []

    def mesh(s, x):
        clear()
        an = s.build(**{n: float(v) for n, v in zip(s.names, x)}) or {}
        bpy.context.view_layer.update()
        A = [Arrays(o) for o in meshes()]
        k, V, T = 0, [], []
        for a in A:
            V.append(a.V)
            T.append(a.T + k)
            k += len(a.V)
        if not k:
            raise RuntimeError("build() made no mesh")
        return np.concatenate(V), np.concatenate(T), an

    def score(s, x, home=None):
        x = np.clip(x, s.lo, s.hi)
        r = {"params": {n: round(float(v), 6) for n, v in zip(s.names, x)}}
        try:
            V, T, an = s.mesh(x)
        except Exception as e:
            r.update(error=f"{type(e).__name__}: {e}", score=1e3, misfit=1e3)
            s.log.append(r)
            return r
        tot, wt, held = 0.0, 0.0, []
        for v in s.views:
            e, q = 0.0, {}
            if v.mask is not None:
                m = silhouette(V, T, v.small) & v.care
                ref = v.mask & v.care
                X = m ^ ref
                q["iou"] = round(float((m & ref).sum() / max((m | ref).sum(), 1)), 4)
                e += float((v.dist[X]).sum() / (v.h * max(ref.any(0).sum(), 1)) * 4) + .5 * (1 - q["iou"])
            if v.pts:
                miss = [k for k in v.pts if k not in an]
                if miss:
                    raise SystemExit(f"build() must return the anchors {miss}")
                uv, _ = project(v.cam, np.array([an[k] for k in v.pts]))
                d = np.linalg.norm(uv - np.array(list(v.pts.values()), float), axis=1) / (v.h * v.k if v.mask is not None else max(v.cam["size"]))
                q["points_pct"] = round(100 * float(d.mean()), 3)
                e += 2 * float(np.sqrt((d ** 2).mean()))
            q["score"] = round(e, 5)
            r.setdefault("views", {})[v.name + (" (held out)" if v.held else "")] = q
            if v.held:
                held.append(e)
            else:
                tot, wt = tot + v.w * e, wt + v.w
        more = float(s.penalty(**{n: float(v) for n, v in zip(s.names, x)})) if s.penalty else 0.
        r["misfit"] = round(tot / max(wt, 1e-9) + more, 6)
        if more:
            r["penalty"] = round(more, 5)
        r["score"] = round(r["misfit"] + s.prior * float((((x - (s.x0 if home is None else home)) / (s.hi - s.lo)) ** 2).mean()), 6)
        if held:
            r["held_out"] = round(float(np.mean(held)), 5)
        s.log.append(r)
        return r


def cma(P, budget, seed=0, sigma=.25):
    """CMA-ES in the unit box. Handles noise, coupling and steps that a gradient cannot see."""
    rng, n = np.random.default_rng(seed), len(P.names)
    # a later restart begins elsewhere and is drawn to its own start, so what the pictures leave open stays apart
    m = (P.x0 - P.lo) / (P.hi - P.lo) if not seed else rng.uniform(.15, .85, n)
    home = P.lo + m * (P.hi - P.lo)
    f = lambda u: P.score(P.lo + np.clip(u, 0, 1) * (P.hi - P.lo), home)["score"] + 10 * float(np.maximum(0, np.abs(u - .5) - .5).sum())
    lam = 4 + int(3 * math.log(n + 1)) * (2 if n > 3 else 1)
    mu = lam // 2
    w = np.log(mu + .5) - np.log(np.arange(1, mu + 1))
    w /= w.sum()
    me = 1 / (w ** 2).sum()
    cc, cs = (4 + me / n) / (n + 4 + 2 * me / n), (me + 2) / (n + me + 5)
    c1 = 2 / ((n + 1.3) ** 2 + me)
    cmu = min(1 - c1, 2 * (me - 2 + 1 / me) / ((n + 2) ** 2 + me))
    ds, ps, pc, C = 1 + cs + 2 * max(0, math.sqrt((me - 1) / (n + 1)) - 1), np.zeros(n), np.zeros(n), np.eye(n)
    chi, used = math.sqrt(n) * (1 - 1 / (4 * n) + 1 / (21 * n * n)), 1
    f(m)
    while used + lam <= budget and sigma > 1e-4:
        d, B = np.linalg.eigh(C)
        d = np.sqrt(np.maximum(d, 1e-14))
        Y = (rng.standard_normal((lam, n)) * d) @ B.T
        o = np.argsort([f(m + sigma * y) for y in Y])
        used += lam
        yw = w @ Y[o[:mu]]
        m = m + sigma * yw
        ps = (1 - cs) * ps + math.sqrt(cs * (2 - cs) * me) * (B @ ((B.T @ yw) / d))
        hs = np.linalg.norm(ps) / math.sqrt(1 - (1 - cs) ** (2 * used / lam)) < (1.4 + 2 / (n + 1)) * chi
        pc = (1 - cc) * pc + hs * math.sqrt(cc * (2 - cc) * me) * yw
        C = (1 - c1 - cmu) * C + c1 * np.outer(pc, pc) + cmu * (Y[o[:mu]].T * w) @ Y[o[:mu]]
        sigma *= math.exp((cs / ds) * (np.linalg.norm(ps) / chi - 1))
    f(m)


def main():
    ap = argparse.ArgumentParser(prog="search", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("build")
    ap.add_argument("--task", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--grid", type=int, metavar="N", help="instead of --optimise: try N values of every parameter; for one or two")
    ap.add_argument("--optimise", type=int, metavar="N")
    ap.add_argument("--restarts", type=int, default=2, help="independent starts; agreement between them is the evidence that the answer is determined")
    ap.add_argument("--px", type=int, default=320, help="working size of the outline test")
    a = ap.parse_args(argv())
    t0, out = time.time(), Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    sys.path.insert(0, str(Path(a.build).resolve().parent))
    g = runpy.run_path(a.build)
    if not callable(g.get("build")):
        raise SystemExit("the build script must define build(**params)")
    tp = Path(a.task).resolve()  # Blender loads the mattes, and reads a relative path its own way
    P = Problem(g["build"], json.loads(tp.read_text(encoding="utf-8")), tp.parent, a.px)
    P.penalty = g.get("penalty")  # optional penalty(**params) -> 0 when all is well: parts that must not cut into each other, sizes that must agree
    start, rep = P.score(P.x0), {}
    if "error" in start:
        raise SystemExit(f"build() fails at the starting values: {start['error']}")
    if a.grid:
        if a.grid ** len(P.names) > 400:
            raise SystemExit("more than 400 combinations: use --optimise")
        for c in itertools.product(*[np.linspace(lo, hi, a.grid) for lo, hi in zip(P.lo, P.hi)]):
            P.score(np.array(c))
    elif a.optimise:
        ends = []
        for k in range(a.restarts):
            i = len(P.log)
            cma(P, a.optimise // a.restarts, seed=k, sigma=.25 if k == 0 else .35)
            ends.append(min(P.log[i:], key=lambda r: r["score"]))
        rep["restart_scores"] = [e["misfit"] for e in ends]
        tied = [e for e in ends if e["misfit"] < 1.5 * min(rep["restart_scores"]) + 5e-4]  # 5e-4 is a small part of a pixel
        rep["restarts_tied"] = len(tied)
        if len(tied) > 1:
            sp = {n: round(float(np.ptp([e["params"][n] for e in tied]) / (P.hi[i] - P.lo[i])), 3) for i, n in enumerate(P.names)}
            rep["undetermined"] = {n: v for n, v in sp.items() if v > .1}
    else:
        raise SystemExit("choose --grid N or --optimise N")
    best = min(P.log, key=lambda r: r["misfit"] + P.prior * float((((np.array([r["params"][n] for n in P.names]) - P.x0) / (P.hi - P.lo)) ** 2).mean()))
    x = np.array([best["params"][n] for n in P.names])
    if a.optimise:  # what makes no difference to the pictures goes back to where it started
        most, back = best["misfit"] * 1.01 + 1e-5, []
        for i in np.argsort(-np.abs((x - P.x0) / (P.hi - P.lo))):
            if x[i] == P.x0[i]:
                continue
            y = x.copy()
            y[i] = P.x0[i]
            r = P.score(y)
            if r["misfit"] <= most and "error" not in r:
                x, best = y, r
                back.append(P.names[i])
        if back:
            rep["not_seen_so_left_at_start"] = back
    if g.get("weights"):
        best["weights"] = {k: round(float(v), 6) for k, v in g["weights"](**best["params"]).items()}
    at = [n for n, v, l, h in zip(P.names, x, P.lo, P.hi) if min(v - l, h - v) < .01 * (h - l)]
    P.mesh(x)
    bpy.ops.wm.save_as_mainfile(filepath=str((out / "best.blend").resolve()), compress=True)
    (out / "log.jsonl").write_text("\n".join(json.dumps(r) for r in P.log), encoding="utf-8")
    (out / "best.json").write_text(json.dumps(best, indent=1), encoding="utf-8")
    top = sorted(P.log, key=lambda r: r["score"])[:5]
    warn = []
    if at:
        warn.append(f"at the edge of its range: {at}; widen the range or question the model")
    if rep.get("undetermined"):
        warn.append("equally good restarts differ in the `undetermined` parameters: these pictures do not fix them; add a view or a marked point")
    if rep.get("restarts_tied") == 1 and a.restarts > 1:
        warn.append("only one restart reached this score: raise N, or narrow the ranges, before trusting it")
    if "held_out" in best and best["held_out"] > start["held_out"] and best["score"] < start["score"]:
        warn.append("the held-out view got worse while the others improved: overfitting, or a wrong camera")
    result({"ok": True, "start": start, "best": best, "top5": [{"score": r["score"], **r["params"]} for r in top], **rep, "warnings": warn, "evaluations": len(P.log), "seconds": round(time.time() - t0, 1), "saved": str(out / "best.blend"),
            "next": "render best.blend through the same cameras and read compare's overlay before accepting it"})


guarded(main)
