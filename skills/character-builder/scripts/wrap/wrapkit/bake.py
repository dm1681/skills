"""Bake: the target's base colour on the base's UDIM skin tiles, without the
projection defects that show at close range.

Per skin tile, every texel's point on the wrapped skin casts a ray along its inward
normal; the first target face within reach decides:
  source    skin or face-feature face, not near an excluded label -> its colour
  covered   hair, outfit, trim, accessory or paint (or within exclude_grow_mm of one)
  miss      nothing within reach (under fused hair or cloth)
Then, over all tiles at once:
  de-light  a smooth gain per wrapped vertex removes the shading the target's texture
            has baked in: log luminance regressed on ambient occlusion (against the
            whole target, hair and cloth included) and the normal, on clean body skin
  paint     source texels much darker than the local skin (a robust surface median)
            inside the face oval but outside eyes/brows/lips/nostrils (tear streaks,
            painted liner smudges), or near hair and garments (cast shadow, ghosting),
            are dropped too
  fill      every dropped texel takes the colour of the neighbouring projected skin:
            a harmonic fill over the welded skin graph (UV seams and tile borders are
            one surface there), interpolated per texel; projected and filled skin
            meet across a feathered mask, and both get the base texture's fine grain
  seams     colours at every UV seam and tile border are matched (both sides move to
            their mean, the correction decays into each island): first per seam vertex,
            then per texel along every seam edge (seam_band_px), where a step that varies
            along an edge or hugs it (a stroke or streak running along the seam) survives
            the vertex pass; with seam_subd_glb the texel pass runs again on the UV seams
            of the subdivided deliverable
  graft     before the seams: the base's own skin, tone-matched, in the parts where the
            projection fails close up (graft_parts; see graft.py)
  iris      the reference art's iris colour (or the target's painted one) tints the
            base's iris textures and goes to wrap.json for the round trip
"""
import json
import re
from pathlib import Path

import numpy as np
from PIL import Image
from scipy import ndimage
from scipy.sparse import coo_matrix, diags
from scipy.sparse.linalg import spsolve
from scipy.spatial import cKDTree

from . import glb, graft, iris as irs, regions, use_cm
from .glb import Caster, lin, luminance, mk, srgb
from .models import Base, Target
from .ws import LABELS

use_cm()
import patchkit as pk  # noqa: E402

SOURCE = (LABELS["skin"], LABELS["feature"])
GARMENT = (LABELS["outfit"], LABELS["trim"], LABELS["accessory"])


def welded_normals(X, F):
    fn = np.cross(X[F[:, 1]] - X[F[:, 0]], X[F[:, 2]] - X[F[:, 0]])
    N = np.zeros_like(X)
    for k in range(3):
        np.add.at(N, F[:, k], fn)
    return N / np.maximum(np.linalg.norm(N, axis=1, keepdims=True), 1e-20)


def uniform_laplacian(F, n):
    E = np.concatenate([F[:, [0, 1]], F[:, [1, 2]], F[:, [2, 0]]])
    A = coo_matrix((np.ones(len(E) * 2), (np.r_[E[:, 0], E[:, 1]], np.r_[E[:, 1], E[:, 0]])), shape=(n, n)).tocsr()
    A.data[:] = 1.0
    return (diags(np.asarray(A.sum(1)).ravel()) - A).tocsr()


def harmonic_fill(L, vals, known):
    """Values at unknown vertices minimising the Dirichlet energy, known ones fixed."""
    out = vals.copy()
    u, k = np.flatnonzero(~known), np.flatnonzero(known)
    if not len(u) or not len(k):
        return out
    Luu = L[u][:, u].tocsc()
    Luk = L[u][:, k]
    # isolated unknown components (no path to a known vertex) stay at the mean
    reg = diags(np.full(len(u), 1e-8))
    rhs = -(Luk @ vals[k])
    sol = spsolve((Luu + reg).tocsc(), rhs)
    out[u] = sol.reshape(len(u), -1) if vals.ndim > 1 else sol
    return out


def ao_vertices(X, N, caster, n_rays, reach, seed=1):
    """Ambient occlusion (cosine-weighted hemisphere, 0 = closed) at points X."""
    rng = np.random.default_rng(seed)
    u1, u2 = rng.random(n_rays), rng.random(n_rays)
    r, phi = np.sqrt(u1), 2 * np.pi * u2
    local = np.c_[r * np.cos(phi), r * np.sin(phi), np.sqrt(1 - u1)]
    a = np.where(np.abs(N[:, :1]) < 0.9, np.array([[1.0, 0, 0]]), np.array([[0, 1.0, 0]]))
    t1 = np.cross(N, a)
    t1 /= np.maximum(np.linalg.norm(t1, axis=1, keepdims=True), 1e-20)
    t2 = np.cross(N, t1)
    occ = np.zeros(len(X))
    O = X + 0.003 * N
    for k in range(n_rays):
        D = local[k, 0] * t1 + local[k, 1] * t2 + local[k, 2] * N
        t, _, _ = caster.cast(O, D)
        occ += t < reach
    return 1.0 - occ / n_rays


def face_distance(T, labels, which, query, cap):
    """Distance from target face centroids `query` to the nearest face with a label
    in `which` (inf beyond cap)."""
    src = np.flatnonzero(np.isin(labels, which))
    out = np.full(len(query), np.inf)
    if len(src) and len(query):
        d, _ = cKDTree(T.c[src]).query(T.c[query], distance_upper_bound=cap)
        out = d
    return out


def detail_layer(img_u8, S, sigma, clip, feature_t=0.22):
    """Fine grain of the base texture: clipped high-pass of log luminance, with the
    base's own painted features (brows, makeup, jewels) suppressed."""
    im = Image.fromarray(img_u8).resize((S, S), Image.BICUBIC)
    Y = luminance(lin(np.asarray(im).astype(np.float64)))
    lY = np.log(np.maximum(Y, 1e-4))
    hp = lY - ndimage.gaussian_filter(lY, sigma)
    broad = np.abs(lY - ndimage.gaussian_filter(lY, 10 * sigma))
    feat = ndimage.binary_dilation(broad > 0.5 * feature_t, iterations=max(1, int(4 * sigma)))
    keep = 1.0 - ndimage.gaussian_filter(feat.astype(np.float64), 2 * sigma)
    return np.clip(hp, -clip, clip) * keep


def bake_tiles(ws, base, T, labels, flags, X):
    S = int(ws.param("tex_size"))
    out_m, reach = ws.param("ray_out_mm") / 1000, ws.param("ray_reach_mm") / 1000
    Fw = base.S_F
    Ns = welded_normals(X, Fw)
    cast_all = Caster(T.V, T.F)
    nF = len(T.F)
    # per target face: near an excluded label (grown), distance to hair / garments
    source = SOURCE + ((LABELS["paint"],) if ws.param("face_paint") == "keep" else ())
    src_faces = np.flatnonzero(np.isin(labels, source))
    near_ex = np.zeros(nF, bool)
    for name, g_mm in ws.param("exclude_grow_mm").items():
        if name == "paint" and ws.param("face_paint") == "keep":
            continue
        d = face_distance(T, labels, [LABELS[name]], src_faces, g_mm / 1000)
        near_ex[src_faces[np.isfinite(d)]] = True
    reach_d = ws.param("dark_reach_mm") / 1000
    d_hair = np.full(nF, np.inf)
    d_garm = np.full(nF, np.inf)
    d_hair[src_faces] = face_distance(T, labels, [LABELS["hair"]], src_faces, reach_d)
    d_garm[src_faces] = face_distance(T, labels, list(GARMENT) + [LABELS["paint"]], src_faces, reach_d)
    in_oval, in_feat = flags["in_oval"], flags["in_feature"]
    cast_src, lift = None, ws.param("under_lift_mm") / 1000
    if ws.param("project_under"):
        src_ok = src_faces[~near_ex[src_faces]]
        cast_src = Caster(T.V, T.F[src_ok])

    tiles = []
    for k in base.prim["skin"]:
        rows = glb.rows_of(base.g, k)
        pr = base.g.prims[k]
        Fl = base.g.F[pr["f0"]:pr["f0"] + pr["nf"]] - pr["v0"]
        UV = base.g.UV[rows].copy()
        UV[:, 0] -= np.floor(np.median(UV[:, 0]))
        wid = base.row2s[rows]
        pix, fl, bary = glb.rasterize(UV, Fl, S)
        W3 = wid[Fl[fl]]
        bp = np.einsum("nk,nkc->nc", bary, X[W3])
        bn = np.einsum("nk,nkc->nc", bary, Ns[W3])
        bn /= np.maximum(np.linalg.norm(bn, axis=1, keepdims=True), 1e-20)
        t, tri, tb = cast_all.cast(bp + out_m * bn, -bn)
        inwin = np.isfinite(t) & (np.abs(t - out_m) < reach)
        tri = np.where(inwin, tri, 0)
        src = inwin & np.isin(labels[tri], source) & ~near_ex[tri]
        if cast_src is not None:
            # hair or cloth hovering above the skin: project the skin found beneath it
            redo = np.flatnonzero(inwin & ~src & (t < out_m - lift))
            if len(redo):
                t2, tri2, tb2 = cast_src.cast(bp[redo] + out_m * bn[redo], -bn[redo])
                ok2 = np.isfinite(t2) & (np.abs(t2 - out_m) < reach)
                k2 = redo[ok2]
                tri[k2], tb[k2], t[k2] = src_ok[tri2[ok2]], tb2[ok2], t2[ok2]
                src[k2] = True
        col = np.zeros((len(pix), 3), np.float32)
        col[src] = lin(T.sample(tri[src], tb[src])).astype(np.float32)
        tile = dict(k=k, mat=base.mats[k], rows=rows, Fl=Fl, UV=UV, wid=wid, pix=pix.astype(np.int64), fl=fl,
                    bary=bary.astype(np.float32), W3=W3, src=src, inwin=inwin, col=col,
                    feat=src & in_feat[tri], oval=src & in_oval[tri],
                    near_hair=src & (d_hair[tri] < reach_d), near_garm=src & (d_garm[tri] < reach_d),
                    covered_by=np.where(inwin & ~src, labels[tri], 255).astype(np.uint8))
        tiles.append(tile)
        print(f"  {base.mats[k]}: texels {len(pix)}, source {src.mean():.3f}, covered {(inwin & ~src).mean():.3f}, "
              f"miss {(~inwin).mean():.3f}", flush=True)
    return tiles, Ns


def accumulate(tiles, nW, mask_key=None, value=None, extra_mask=None):
    """Per welded vertex: sum of barycentric weights (and weighted values) of texels."""
    wsum = np.zeros(nW)
    vsum = None if value is None else np.zeros((nW,) + value(tiles[0]).shape[1:])
    for tl in tiles:
        m = np.ones(len(tl["pix"]), bool) if mask_key is None else tl[mask_key].copy()
        if extra_mask is not None:
            m &= extra_mask(tl)
        W3, b = tl["W3"][m], tl["bary"][m].astype(np.float64)
        for j in range(3):
            wsum += np.bincount(W3[:, j], weights=b[:, j], minlength=nW)
        if value is not None:
            v = value(tl)[m].astype(np.float64)
            if v.ndim == 1:
                for j in range(3):
                    vsum += np.bincount(W3[:, j], weights=b[:, j] * v, minlength=nW)
            else:
                for j in range(3):
                    for c in range(v.shape[1]):
                        vsum[:, c] += np.bincount(W3[:, j], weights=b[:, j] * v[:, c], minlength=nW)
    return wsum, vsum


def interp(tl, vert_vals):
    return np.einsum("nk,nk...->n...", tl["bary"].astype(np.float64), vert_vals[tl["W3"]])


def delight(ws, tiles, X, Ns, T, labels, nW, Fw):
    """Smooth per-vertex gain undoing the target's baked shading."""
    strength = float(ws.param("delight"))
    if strength <= 0:
        return np.ones(nW), {"strength": 0}, None
    occ = np.flatnonzero(~np.isin(labels, [LABELS[k] for k in ws.param("ao_ignore")]))
    ao = ao_vertices(X, Ns, Caster(T.V, T.F[occ]), int(ws.param("ao_rays")), ws.param("ao_reach_mm") / 1000)
    fit_mask = lambda tl: ~tl["oval"] & ~tl["near_hair"] & ~tl["near_garm"]
    wsum, ysum = accumulate(tiles, nW, "src", lambda tl: luminance(tl["col"].astype(np.float64)), fit_mask)
    cov, _ = accumulate(tiles, nW)
    ok = (wsum > 0.6 * np.maximum(cov, 1e-9)) & (wsum > 0) & (ao > 0.15)
    Yv = ysum / np.maximum(wsum, 1e-12)
    yl = np.log(np.maximum(Yv, 1e-4))
    A = np.c_[np.ones(nW), ao, Ns]
    m = ok.copy()
    for _ in range(3):
        coef, *_ = np.linalg.lstsq(A[m] * np.sqrt(wsum[m])[:, None], yl[m] * np.sqrt(wsum[m]), rcond=None)
        r = yl - A @ coef
        sd = np.sqrt(np.average(r[m] ** 2, weights=wsum[m]))
        m = ok & (np.abs(r) < 2.5 * sd)
    ref = np.average(A[m], axis=0, weights=wsum[m])
    shade = (A - ref) @ np.r_[0.0, coef[1:]]
    lo, hi = ws.param("delight_clamp")
    gain = np.clip(np.exp(-strength * shade), lo, hi)
    r2 = 1 - np.average((yl[m] - A[m] @ coef) ** 2, weights=wsum[m]) / np.average((yl[m] - np.average(yl[m], weights=wsum[m])) ** 2, weights=wsum[m])
    info = {"strength": strength, "coef_ao": round(float(coef[1]), 3), "coef_n": np.round(coef[2:], 3).tolist(),
            "r2": round(float(r2), 3), "gain_p5_p50_p95": np.round(np.percentile(gain[ok], [5, 50, 95]), 3).tolist(),
            "ao_p5_p50_p95": np.round(np.percentile(ao, [5, 50, 95]), 3).tolist(), "fit_vertices": int(m.sum())}
    return gain, info, ao


def local_median(X, vals, weights, ok, radius):
    """Weighted median of vals (n,) or (n, k) over vertices within radius (a robust
    local reference)."""
    v2 = vals.reshape(len(vals), -1)
    tree = cKDTree(X[ok])
    idx_ok = np.flatnonzero(ok)
    nb = tree.query_ball_point(X, radius)
    out = np.full(v2.shape, np.nan)
    for i, lst in enumerate(nb):
        if len(lst) < 3:
            continue
        j = idx_ok[lst]
        w = weights[j]
        for c in range(v2.shape[1]):
            v = v2[j, c]
            o = np.argsort(v)
            cw = np.cumsum(w[o])
            out[i, c] = v[o][np.searchsorted(cw, 0.5 * cw[-1])]
    bad = ~np.isfinite(out[:, 0])
    if bad.any() and (~bad).any():
        _, jj = cKDTree(X[~bad]).query(X[bad])
        out[bad] = out[~bad][jj]
    return out.reshape(vals.shape)


def seam_level(ws, tiles, imgs, X, S, rounds=2, decay=0.04):
    """Move colours on both sides of every UV seam / tile border to their mean; the
    correction decays into each island (screened Laplace on the tile's row mesh)."""
    groups = {}
    for ti, tl in enumerate(tiles):
        for r, w in enumerate(tl["wid"]):
            groups.setdefault(int(w), []).append((ti, r))
    seam = {w: g for w, g in groups.items()
            if len({(ti, round(float(tiles[ti]["UV"][r, 0]), 5), round(float(tiles[ti]["UV"][r, 1]), 5)) for ti, r in g}) > 1}
    if not seam:
        return {"seam_vertices": 0}
    # incident faces per row, per tile
    inc = []
    for tl in tiles:
        d = {}
        for f, tri in enumerate(tl["Fl"]):
            for j in range(3):
                d.setdefault(int(tri[j]), []).append((f, j))
        inc.append(d)
    systems = []
    for ti, tl in enumerate(tiles):
        P = X[tl["wid"]]
        L, M = pk.cotan_laplacian(P, tl["Fl"])
        systems.append((L + diags(np.asarray(M).ravel() / decay ** 2)).tocsr())
    log = []
    for rnd in range(rounds):
        delta_rows = [dict() for _ in tiles]
        mism = []
        for w, g in seam.items():
            cols = []
            for ti, r in g:
                tl = tiles[ti]
                acc = []
                for f, j in inc[ti].get(r, []):
                    b = np.full(3, 0.15)
                    b[j] = 0.7
                    uv = b @ tl["UV"][tl["Fl"][f]]
                    x = min(max(int(uv[0] * S), 0), S - 1)
                    y = min(max(int(uv[1] * S), 0), S - 1)
                    acc.append(imgs[ti][y, x])
                cols.append(np.mean(acc, 0) if acc else None)
            okc = [c for c in cols if c is not None]
            if len(okc) < 2:
                continue
            tgt = np.mean(okc, 0)
            mism.append(np.ptp(np.array(okc), axis=0).max())
            for (ti, r), c in zip(g, cols):
                if c is not None:
                    delta_rows[ti][r] = tgt - c
        log.append({"round": rnd, "seam_vertices": len(mism), "mismatch_p50": round(float(np.median(mism)), 4),
                    "mismatch_p90": round(float(np.percentile(mism, 90)), 4)})
        for ti, tl in enumerate(tiles):
            if not delta_rows[ti]:
                continue
            n = len(tl["wid"])
            fixed = np.array(sorted(delta_rows[ti]))
            dfix = np.array([delta_rows[ti][r] for r in fixed])
            free = np.setdiff1d(np.arange(n), fixed)
            A = systems[ti]
            D = np.zeros((n, 3))
            D[fixed] = dfix
            if len(free):
                D[free] = np.stack([spsolve(A[free][:, free].tocsc(), -(A[free][:, fixed] @ dfix[:, c])) for c in range(3)], 1)
            dt = np.einsum("nk,nkc->nc", tl["bary"].astype(np.float64), D[tl["Fl"][tl["fl"]]])
            flat = imgs[ti].reshape(-1, 3)
            flat[tl["pix"]] = np.clip(flat[tl["pix"]] + dt, 0, 1)
    return {"seam_vertices": len(seam), "rounds": log}


def _bilinear(img, x, y):
    """(S, S, C) image at continuous texel-index coordinates (texel centres on integers)."""
    S = img.shape[0]
    x = np.clip(x, 0, S - 1.000001)
    y = np.clip(y, 0, S - 1.000001)
    x0, y0 = np.floor(x).astype(np.int64), np.floor(y).astype(np.int64)
    fx, fy = (x - x0)[:, None], (y - y0)[:, None]
    x1, y1 = np.minimum(x0 + 1, S - 1), np.minimum(y0 + 1, S - 1)
    return (img[y0, x0] * (1 - fx) * (1 - fy) + img[y0, x1] * fx * (1 - fy)
            + img[y1, x0] * (1 - fx) * fy + img[y1, x1] * fx * fy)


def _lab(lin_rgb):
    """CIE Lab (D65) of linear RGB, for reporting colour steps the way clean.py measures them."""
    M = np.array([[0.4124564, 0.3575761, 0.1804375], [0.2126729, 0.7151522, 0.0721750],
                  [0.0193339, 0.1191920, 0.9503041]])
    xyz = np.clip(lin_rgb, 0, 1) @ M.T / np.array([0.95047, 1.0, 1.08883])
    f = np.where(xyz > 0.008856, np.cbrt(xyz), 7.787 * xyz + 16 / 116)
    return np.stack([116 * f[..., 1] - 16, 500 * (f[..., 0] - f[..., 1]), 200 * (f[..., 1] - f[..., 2])], -1)


def seam_edges(tiles):
    """Welded skin edges whose two faces sit at different UVs (UV seams and tile borders).
    Per edge, both sides as (tile, row a, row b, opposite row), a and b in welded order."""
    occ = {}
    for ti, tl in enumerate(tiles):
        wid = tl["wid"]
        for r0, r1, r2 in tl["Fl"]:
            for a, b, o in ((r0, r1, r2), (r1, r2, r0), (r2, r0, r1)):
                wa, wb = int(wid[a]), int(wid[b])
                if wa > wb:
                    a, b = b, a
                occ.setdefault((min(wa, wb), max(wa, wb)), []).append((ti, int(a), int(b), int(o)))
    out = []
    for lst in occ.values():
        if len(lst) != 2:
            continue
        (ta, a0, a1, _), (tb, b0, b1, _) = lst
        if ta == tb and np.abs(tiles[ta]["UV"][[a0, a1]] - tiles[tb]["UV"][[b0, b1]]).max() < 1e-6:
            continue                                        # an ordinary interior edge
        out.append(lst)
    return out


def seam_band(ws, tiles, imgs, S, rounds=2, depths=(1.0, 2.5, 4.0), lateral=(-1.5, 0.0, 1.5), sigma=1.5,
              band_px=None):
    """Texel-level colour match across every welded UV seam and tile border.

    The vertex-level levelling matches colours at seam vertices only, from one texel per
    face, and interpolates the correction linearly along each edge: a step that varies along
    an edge or sits within a few texels of it (a hair stroke or a projection streak running
    along the seam) survives it. Here every edge is sampled at about one point per texel of
    its length; at each point the colour 1, 2.5 and 4 texels inside each side (three
    laterals, the way clean.py measures a seam) gives the step, and each side takes half of
    it: fully up to 4 texels in, fading to nothing at seam_band_px, smoothed across
    neighbouring points. Two rounds."""
    band = float(ws.param("seam_band_px") if band_px is None else band_px) * S / 4096.0
    edges = seam_edges(tiles)
    if band <= 0 or not edges:
        return {"seam_edges": len(edges), "band_px": band}
    full = max(depths)
    band = max(band, full + 2.0)
    covered, islands = [], []
    for tl in tiles:
        c = np.zeros(S * S, bool)
        c[tl["pix"]] = True
        c = c.reshape(S, S)
        covered.append(c)
        islands.append(ndimage.label(c, structure=np.ones((3, 3)))[0])
    U = [tl["UV"] * S for tl in tiles]

    def geom(side):
        ti, a, b, o = side
        pa, pb, po = U[ti][a], U[ti][b], U[ti][o]
        e = pb - pa
        L = float(np.linalg.norm(e))
        et = e / max(L, 1e-9)
        n = (po - pa) - float((po - pa) @ et) * et
        h = float(np.linalg.norm(n))
        return ti, pa, e, et, n / max(h, 1e-9), h, L

    G = [(geom(sa), geom(sb)) for sa, sb in edges]
    G = [g for g in G if g[0][6] > 1e-3 and g[1][6] > 1e-3 and g[0][5] > 0.2 and g[1][5] > 0.2]
    ks = [int(np.clip(np.ceil(max(ga[6], gb[6])), 2, 64)) for ga, gb in G]
    t_all = np.concatenate([(np.arange(k) + 0.5) / k for k in ks])
    e_all = np.repeat(np.arange(len(G)), ks)

    def side_arrays(j):
        ti = np.array([G[i][j][0] for i in range(len(G))])[e_all]
        pa = np.array([G[i][j][1] for i in range(len(G))])[e_all]
        ev = np.array([G[i][j][2] for i in range(len(G))])[e_all]
        et = np.array([G[i][j][3] for i in range(len(G))])[e_all]
        nn = np.array([G[i][j][4] for i in range(len(G))])[e_all]
        h = np.array([G[i][j][5] for i in range(len(G))])[e_all]
        return ti, pa + t_all[:, None] * ev, et, nn, h

    sides = [side_arrays(0), side_arrays(1)]

    def side_colour(ti, q, et, nn, h):
        out = np.zeros((len(q), 3))
        for t in np.unique(ti):
            s = ti == t
            acc = []
            for d in depths:
                dd = np.minimum(d, 0.45 * h[s])[:, None]
                for lt in lateral:
                    p = q[s] + nn[s] * dd + et[s] * lt
                    acc.append(_bilinear(imgs[t], p[:, 0] - 0.5, p[:, 1] - 0.5))
            out[s] = np.mean(acc, axis=0)
        return out

    log = []
    for rnd in range(rounds + 1):
        ca, cb = side_colour(*sides[0]), side_colour(*sides[1])
        dE = np.linalg.norm(_lab(ca) - _lab(cb), axis=1)
        entry = {"round": rnd, "points": int(len(dE)), "dE_p50": round(float(np.median(dE)), 2),
                 "dE_p90": round(float(np.percentile(dE, 90)), 2), "dE_p99": round(float(np.percentile(dE, 99)), 2),
                 "share_dE_gt_5": round(float((dE > 5).mean()), 4)}
        log.append(entry)
        if rnd == rounds:
            break
        half = (cb - ca) / 2.0
        for j, sign in ((0, 1.0), (1, -1.0)):
            ti, q, et, nn, h = sides[j]
            p = q + nn * np.minimum(0.5, 0.45 * h)[:, None]
            for t in np.unique(ti):
                s = ti == t
                x = np.clip(np.floor(p[s, 0]).astype(np.int64), 0, S - 1)
                y = np.clip(np.floor(p[s, 1]).astype(np.int64), 0, S - 1)
                ok = covered[t][y, x]
                if not ok.any():
                    continue
                flat = y[ok] * S + x[ok]
                cnt = np.bincount(flat, minlength=S * S).astype(np.float64)
                val = np.stack([np.bincount(flat, weights=sign * half[s][ok][:, c], minlength=S * S)
                                for c in range(3)], 1)
                seed = (cnt > 0).reshape(S, S)
                val = (val / np.maximum(cnt, 1)[:, None]).reshape(S, S, 3)
                dist, (iy, ix) = ndimage.distance_transform_edt(~seed, return_indices=True)
                w = np.where(dist <= full, 1.0,
                             np.where(dist < band, 0.5 * (1 + np.cos(np.pi * (dist - full) / (band - full))), 0.0))
                cov = covered[t]
                w *= cov & (islands[t] == islands[t][iy, ix])
                C = val[iy, ix] * w[..., None]
                den = ndimage.gaussian_filter(cov.astype(np.float64), sigma)
                Cs = np.stack([ndimage.gaussian_filter(C[..., c], sigma) for c in range(3)], -1) / \
                    np.maximum(den, 1e-6)[..., None]
                img = imgs[t]
                img[cov] = np.clip(img[cov] + Cs[cov], 0, 1)
    return {"seam_edges": len(G), "band_px": round(band, 1), "full_px": full, "rounds": log}


def subd_seams(ws, tiles, imgs, S):
    """The texel seam pass again, on the UV layout of the subdivided deliverable.

    The deliverable is exported at a subdivision level. Its UV seams follow the subdivided
    UV layout, which in tight places (finger webs, the inner eye corners) curves a few
    texels away from the cage's straight UV edges, so a step levelled beside the cage edge
    can sit right on the subdivided seam (clean.py samples 1-4 texels either side of it).
    seam_subd_glb is a GLB of the base at the deliverable's level (any pose: only its UVs
    and welds are read). Subdivision moves UVs by topology alone, so the untouched base's
    export serves every character built on it. Returns the report and, per tile, the
    subdivided layout's coverage (the gutter padding must keep it)."""
    path = Path(ws.param("seam_subd_glb"))
    if not path.is_file():
        raise SystemExit(f"seam_subd_glb: {path} not found")
    g = mk.GLB(str(path))
    _, mats = glb.prim_names(g)
    grp, _ = mk.welded(g.P, g.F)
    names = [tl["mat"][:-3] if tl["mat"].endswith("_cm") else tl["mat"] for tl in tiles]
    sub, owner = [], []
    for k, m in enumerate(mats):
        ti = next((i for i, n in enumerate(names) if m == n or m.startswith(n + "_") or m.startswith(n + ".")), None)
        if ti is None:
            continue
        if ti in owner:
            raise SystemExit(f"seam_subd_glb: more than one primitive with material {names[ti]}")
        rows = glb.rows_of(g, k)
        pr = g.prims[k]
        Fl = g.F[pr["f0"]:pr["f0"] + pr["nf"]] - pr["v0"]
        UV = g.UV[rows].copy()
        UV[:, 0] -= np.floor(np.median(UV[:, 0]))
        pix, _, _ = glb.rasterize(UV, Fl, S)
        sub.append({"UV": UV, "Fl": Fl, "wid": grp[rows], "pix": pix.astype(np.int64), "mat": m})
        owner.append(ti)
    missing = [names[i] for i in range(len(tiles)) if i not in owner]
    if missing:
        raise SystemExit(f"seam_subd_glb: no primitive for {missing} (is it the same base?)")
    # the subdivided islands reach a texel or two past the cage's: pad first, so the seam
    # samples there read the island's colour, not the empty gutter
    for i in owner:
        c = np.zeros(S * S, bool)
        c[tiles[i]["pix"]] = True
        imgs[i][:] = pad_gutters(imgs[i], c.reshape(S, S))
    rep = seam_band(ws, sub, [imgs[i] for i in owner], S, rounds=int(ws.param("seam_subd_rounds")),
                    band_px=float(ws.param("seam_subd_band_px")))
    rep["glb"] = str(path)
    cov = {}
    for tl, i in zip(sub, owner):
        c = np.zeros(S * S, bool)
        c[tl["pix"]] = True
        cov[i] = c.reshape(S, S)
    return rep, cov


def blur_values(tl, vals, S, sigma):
    """Per-texel values of a tile blurred in texture space over its source texels
    (normalised convolution: gutters and dropped texels do not darken the blur)."""
    if sigma <= 0:
        return vals
    img = np.zeros(S * S)
    wgt = np.zeros(S * S)
    m = tl["src"]
    img[tl["pix"][m]] = vals[m]
    wgt[tl["pix"][m]] = 1.0
    num = ndimage.gaussian_filter(img.reshape(S, S), sigma).ravel()
    den = ndimage.gaussian_filter(wgt.reshape(S, S), sigma).ravel()
    out = num[tl["pix"]] / np.maximum(den[tl["pix"]], 1e-6)
    return np.where(den[tl["pix"]] > 1e-3, out, vals)


def extend_detail(tl, S, extend, sigma, clip):
    """Fine detail (log-luminance high-pass) of the good projected texels, carried
    into dropped texels from the good texel mirrored about the nearest border point;
    returns (detail, fade) per texel of the tile (zero on good texels)."""
    n = len(tl["pix"])
    good = tl["good"]
    if extend <= 0 or not good.any() or good.all():
        return np.zeros(n), np.zeros(n)
    img = np.zeros(S * S)
    wgt = np.zeros(S * S)
    lY = np.log(np.maximum(luminance(tl["col"][good].astype(np.float64)), 1e-4))
    img[tl["pix"][good]] = lY
    wgt[tl["pix"][good]] = 1.0
    low = ndimage.gaussian_filter(img.reshape(S, S), sigma) / np.maximum(ndimage.gaussian_filter(wgt.reshape(S, S), sigma), 1e-6)
    hp = np.where(wgt.reshape(S, S) > 0, img.reshape(S, S) - low, 0.0)
    gimg = wgt.reshape(S, S) > 0
    dist, (iy, ix) = ndimage.distance_transform_edt(~gimg, return_indices=True)
    bad = np.flatnonzero(~good)
    py, px = tl["pix"][bad] // S, tl["pix"][bad] % S
    ny, nx = iy[py, px], ix[py, px]
    my, mx = np.clip(2 * ny - py, 0, S - 1), np.clip(2 * nx - px, 0, S - 1)
    use_m = gimg[my, mx]
    det = np.where(use_m, hp[my, mx], hp[ny, nx])
    f = np.clip(1.0 - dist[py, px] / extend, 0, 1)
    out, fade = np.zeros(n), np.zeros(n)
    out[bad] = np.clip(det, -clip, clip) * f
    fade[bad] = f
    return out, fade


def pad_gutters(img, covered):
    _, (iy, ix) = ndimage.distance_transform_edt(~covered, return_indices=True)
    return img[iy, ix]


def target_iris(T, labels, flags_npz):
    """The target's painted iris colour: samples on a ring around each iris centre."""
    te = flags_npz["target_eyes"]
    r = float(flags_npz["iris_r"]) if np.isfinite(flags_npz["iris_r"]) else 0.005
    use = np.flatnonzero(np.isin(labels, SOURCE + (LABELS["paint"],)))
    cs = Caster(T.V, T.F[use])
    cols = []
    for c in te:
        if not np.isfinite(c).all():
            continue
        a = np.linspace(0, 2 * np.pi, 48, endpoint=False)
        pts = []
        for rr in (0.45, 0.65, 0.85):
            pts.append(c + rr * r * np.c_[np.cos(a), np.zeros_like(a), np.sin(a)])
        pts = np.concatenate(pts)
        q, pid, bc = cs.closest(pts)
        cols.append(irs.robust_iris_colour(lin(T.sample(use[pid], bc))))
    if not cols:
        return None
    return srgb(np.mean(cols, 0))


def run(ws):
    ws.begin("bake")
    T = Target(ws.input("target"), ws.input("target_front"))
    base = Base(ws.input("base"), ws.input("base_front"))
    labels = np.load(ws.output("labels"))
    ff = np.load(ws.output("face_flags"))
    flags = {"in_oval": ff["in_oval"], "in_feature": ff["in_feature"]}
    d = np.load(ws.output("wrap"))
    X, Fw = d["V"], d["F"]
    nW = len(X)
    S = int(ws.param("tex_size"))
    report = {}

    tiles, Ns = bake_tiles(ws, base, T, labels, flags, X)
    cov, _ = accumulate(tiles, nW)

    # ---- de-lighting gain per vertex
    gain, report["delight"], ao = delight(ws, tiles, X, Ns, T, labels, nW, Fw)
    # face features keep their shading (eye sockets, nostrils, lip corners read as
    # features, not as baked occlusion): the gain fades out over them, per vertex
    fw_, _ = accumulate(tiles, nW, "feat")
    feat_frac = np.clip(fw_ / np.maximum(cov, 1e-9), 0, 1)
    feat_frac = np.clip(2.0 * feat_frac, 0, 1)
    gain = 1.0 + (gain - 1.0) * (1.0 - ws.param("delight_features_keep") * feat_frac)
    for tl in tiles:
        g = interp(tl, gain)
        tl["col"] = (tl["col"] * g[:, None]).astype(np.float32)
    print("  delight", json.dumps(report["delight"]), flush=True)

    # ---- paint and cast shadow: darker than the local skin where paint can be
    clean = lambda tl: ~tl["feat"] & ~tl["oval"] & ~tl["near_hair"] & ~tl["near_garm"]
    wsum, ysum = accumulate(tiles, nW, "src", lambda tl: np.c_[luminance(tl["col"].astype(np.float64)),
                                                                glb.chroma(tl["col"].astype(np.float64))], clean)
    YC = ysum / np.maximum(wsum, 1e-12)[:, None]
    okv = wsum > 0.3 * np.maximum(cov, 1e-9)
    loc = local_median(X, YC, wsum, okv & (wsum > 0), ws.param("local_mm") / 1000)
    drop, ctol = ws.param("dark_drop"), ws.param("paint_chroma")
    n_dark = 0
    for tl in tiles:
        c64 = tl["col"].astype(np.float64)
        Yt = luminance(c64)
        ref = interp(tl, loc)
        near = tl["near_hair"] | tl["near_garm"]
        face = tl["oval"] & ~tl["feat"] if ws.param("face_paint") == "remove" else np.zeros_like(near)
        # painted streaks in the face are thin: judged per texel; cast shadow and
        # ghosting next to hair and cloth are broad: judged on blurred luminance, so
        # fine dark strokes there (body hair) stay
        Yb = blur_values(tl, Yt, S, ws.param("shadow_blur_px") * S / 4096.0)
        dark = (face & (Yt < (1 - drop) * ref[:, 0])) | (near & ~tl["oval"] & (Yb < (1 - drop) * ref[:, 0]))
        # trim and cloth colour bleeding next to garments; warmer-than-skin variants
        # (pink ears, blush, knuckles) and the face oval are colour, not bleeding
        ch = glb.chroma(c64)
        chb = np.stack([blur_values(tl, ch[:, c], S, ws.param("shadow_blur_px") * S / 4096.0) for c in range(3)], 1)
        warm = (chb[:, 0] > ref[:, 1]) & (chb[:, 2] < ref[:, 3] + 0.02)
        off = tl["near_garm"] & ~tl["oval"] & ~warm & (np.linalg.norm(chb - ref[:, 1:], axis=1) > ctol)
        tl["dark"] = tl["src"] & ~tl["feat"] & (dark | off)
        tl["good"] = tl["src"] & ~tl["dark"]
        n_dark += int(tl["dark"].sum())

    # ---- fill field: harmonic over the welded skin from the good texels
    gw, gc = accumulate(tiles, nW, "good", lambda tl: tl["col"])
    known = (gw > 0.35 * np.maximum(cov, 1e-9)) & (gw > 0)
    Vcol = np.zeros((nW, 3))
    Vcol[known] = gc[known] / gw[known][:, None]
    Vcol = np.clip(harmonic_fill(uniform_laplacian(Fw, nW), Vcol, known), 0, 1)
    report["fill"] = {"known_vertices": int(known.sum()), "filled_vertices": int((~known).sum()), "dark_texels": n_dark}

    # ---- assemble tiles
    feather = ws.param("feather_px") * S / 4096.0
    sig = ws.param("detail_sigma_px") * S / 4096.0
    dg, fdg = ws.param("detail_gain"), ws.param("fill_detail")
    imgs, masks = [], []
    for tl in tiles:
        n = len(tl["pix"])
        fill = interp(tl, Vcol)
        bad = ~tl["good"]
        bad_img = np.zeros(S * S, bool)
        bad_img[tl["pix"][bad]] = True
        bad_img = ndimage.binary_dilation(bad_img.reshape(S, S), iterations=max(1, int(round(2 * S / 4096))))
        paint_img = np.zeros(S * S, bool)
        paint_img[tl["pix"][tl["dark"]]] = True
        g_px = int(round(ws.param("paint_grow_px") * S / 4096))
        if g_px > 0 and paint_img.any():
            # painted streaks have paler fringes: drop a margin around them too
            bad_img |= ndimage.binary_dilation(paint_img.reshape(S, S), iterations=g_px)
        dist = ndimage.distance_transform_edt(~bad_img).ravel()
        w = np.clip(dist[tl["pix"]] / max(feather, 1e-6), 0, 1)
        w[bad] = 0.0
        out = w[:, None] * tl["col"] + (1 - w[:, None]) * fill
        # continue the projected skin's own fine texture (pores, body hair) a little way
        # into the filled area, mirrored about the border and fading out
        ext, fade = extend_detail(tl, S, ws.param("fill_extend_px") * S / 4096.0, 4.0 * S / 4096.0,
                                  ws.param("detail_clip") * 2)
        out = out * np.exp((1 - w) * ext)[:, None]
        base_img = glb.base_color_image(base.g, tl["k"])
        if base_img is not None and (dg > 0 or fdg > 0):
            hp = detail_layer(base_img, S, sig, ws.param("detail_clip")).ravel()[tl["pix"]]
            out = out * np.exp((dg * w + fdg * (1 - w) * (1 - fade)) * hp)[:, None]
        img = np.zeros((S * S, 3))
        img[tl["pix"]] = np.clip(out, 0, 1)
        imgs.append(img.reshape(S, S, 3))
        m = np.zeros((S * S, 3), np.uint8)
        m[tl["pix"]] = (200, 200, 200)
        m[tl["pix"][tl["src"] & ~tl["dark"]]] = (90, 170, 90)
        m[tl["pix"][tl["dark"]]] = (230, 60, 200)
        m[tl["pix"][(tl["covered_by"] != 255)]] = (60, 110, 230)
        m[tl["pix"][~tl["inwin"]]] = (240, 160, 40)
        masks.append(m.reshape(S, S, 3))
        report.setdefault("tiles", {})[tl["mat"]] = {"texels": int(n), "source": round(float(tl["src"].mean()), 3),
                                                      "dark": round(float(tl["dark"].mean()), 4),
                                                      "covered": round(float((tl["covered_by"] != 255).mean()), 3),
                                                      "miss": round(float((~tl["inwin"]).mean()), 3)}

    # ---- graft: the base's own skin where the projection fails close up
    if ws.param("graft_parts"):
        reg = regions.load(ws.output("regions"))
        report["graft"] = graft.apply(ws, base, reg, tiles, imgs, S, accumulate, interp)
        print("  graft", json.dumps(report["graft"]["tiles"]), flush=True)

    # ---- seams and gutters
    sub_cov = {}
    if ws.param("seam_level"):
        report["seams"] = seam_level(ws, tiles, imgs, X, S)
        print("  seams", json.dumps(report["seams"]), flush=True)
        report["seam_band"] = seam_band(ws, tiles, imgs, S)
        print("  seam band", json.dumps(report["seam_band"]), flush=True)
        if ws.param("seam_subd_glb"):
            report["seam_subd"], sub_cov = subd_seams(ws, tiles, imgs, S)
            print("  seam subd", json.dumps(report["seam_subd"]), flush=True)
    G = mk.GLB(str(ws.output("naked_geometry")))
    _, gmats = glb.prim_names(G)
    tex_dir = ws.p("textures", "x").parent
    q = int(ws.param("jpeg_quality"))
    for ti, (tl, img, m) in enumerate(zip(tiles, imgs, masks)):
        covered = np.zeros(S * S, bool)
        covered[tl["pix"]] = True
        covered = covered.reshape(S, S)
        if ti in sub_cov:
            covered |= sub_cov[ti]
        out = pad_gutters(img, covered)
        u8 = np.clip(np.rint(srgb(out)), 0, 255).astype(np.uint8)
        name = tl["mat"][:-3] if tl["mat"].endswith("_cm") else tl["mat"]
        Image.fromarray(u8).save(tex_dir / f"{name}_Diffuse.png", compress_level=4)
        Image.fromarray(u8).resize((1024, 1024), Image.LANCZOS).save(ws.p("previews", f"tex_{name}.jpg"), quality=90)
        Image.fromarray(m).resize((1024, 1024), Image.NEAREST).save(ws.p("previews", f"mask_{name}.png"))
        k = gmats.index(tl["mat"])
        mat, _ = glb.base_color_info(G, k)
        glb.set_base_color(G, mat, glb.encode(u8, "JPEG", q), "image/jpeg", f"{name}_Projected")

    # ---- iris
    col = ws.param("iris")
    info = {}
    if col == "auto":
        best = irs.from_references(ws.input("reference", required=False) or [], ws.p("iris", "x").parent)
        if best is not None:
            col, info = best
            info["source"] = "reference"
        else:
            col = target_iris(T, labels, ff)
            info = {"source": "target painted iris"}
    else:
        info = {"source": "parameter"}
    if col is not None:
        col = np.asarray(col, float)
        info["srgb"] = np.round(col).astype(int).tolist()
        done = set()
        for k, mname in enumerate(gmats):
            if not any(re.match(base.roles[r], mname) for r in ("eye_R", "eye_L", "cornea")):
                continue
            mat, bct = glb.base_color_info(G, k)
            if bct is None:
                continue
            src = G.js["textures"][bct["index"]]["source"]
            if src in done:
                continue
            done.add(src)
            im = glb.decode_image(G, src)
            tinted, r_iris = irs.tint_eye_texture(im, col)
            G.js["images"][src]["bufferView"] = G.add_view(glb.encode(tinted, "PNG"))
            G.js["images"][src]["mimeType"] = "image/png"
            name = mname[:-3] if mname.endswith("_cm") else mname
            Image.fromarray(tinted).save(tex_dir / f"{name}_Diffuse.png")
            info.setdefault("tinted", []).append({"material": mname, "iris_radius_uv": r_iris})
    ws.set_derived("iris", info)
    report["iris"] = info
    out_glb = ws.p("out", "naked.glb")
    G.save(str(out_glb))
    ws.set_output("naked", out_glb)
    ws.set_output("textures", tex_dir)
    ws.set_derived("bake", report)
    ws.p("bake_report.json").write_text(json.dumps(report, indent=1))
    write_handoff(ws)
    print(json.dumps({k: v for k, v in report.items() if k != "seams"}, indent=1))
    ws.end({"iris": info.get("srgb"), "fill": report["fill"]})


def write_handoff(ws):
    """handoff/handoff.json: what the Character Creator round trip needs, in one place."""
    rel = lambda k: ws.cfg["outputs"].get(k)
    tex = {}
    tdir = ws.root / "textures"
    if tdir.is_dir():
        for f in sorted(tdir.glob("*_Diffuse.png")):
            tex[f.stem[:-len("_Diffuse")]] = f"textures/{f.name}"
    h = {
        "about": "GLB stage of the base-mesh wrap. Rig frames are meshkit.Frame(GLB positions, front axis): "
                 "facing -Y, 1.75 m tall, feet on z = 0.",
        "base_glb": ws.input("base"), "base_front": ws.input("base_front"),
        "target_glb": ws.input("target"), "target_front": ws.input("target_front"),
        "wrap_npz": rel("handoff_wrap"),
        "wrap_npz_fields": "V wrapped welded skin (target rig frame); X0 aligned rest; F welded faces; "
                           "row2s base GLB row -> welded vertex (-1: not skin); fsel skin faces of the base GLB",
        "marks_npz": rel("handoff_marks"),
        "base_to_target_rig": rel("handoff_align"),
        "naked_glb": rel("naked"), "naked_glb_world": "target glTF world (posed like the base GLB)",
        "wrapped_posed_glb": rel("handoff_wrapped_posed"),
        "wrapped_posed_glb_world": "the base GLB's own world and units (the align similarity undone): "
                                   "make_target.py --posed BASE.glb --wrapped this file",
        "textures": tex,
        "iris_srgb": ws.derived("iris", {}).get("srgb"), "iris_source": ws.derived("iris", {}).get("source"),
    }
    p = ws.p("handoff", "handoff.json")
    p.write_text(json.dumps(h, indent=1))
    ws.set_output("handoff", p)
