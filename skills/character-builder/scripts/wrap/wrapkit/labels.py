"""Target labels: which generated faces are skin, hair, face features, trim, outfit,
accessories or paint on the skin.

Heuristic default (every choice is an argument in wrap.json):
  1. colour: a skin model (median chromaticity and luminance) learnt on bands where
     the target shows bare skin (shins by default); faces near it in chromaticity
     (shading-invariant) and in a luminance range are skin; non-skin faces in the
     trim colour rule are trim;
  2. connectivity: other non-skin faces form patches over the welded mesh; tiny
     patches stay skin;
  3. position: patches reaching the top of the head are hair (or an external
     per-face hair mask decides); large patches above the chin outside the face are
     hair too (beards); inside the face oval (MediaPipe on a head render) patches
     in the eye, brow, lip and nostril polygons are features, the rest is paint
     (tear streaks, gems); large patches with a centroid in the garment band are the
     outfit; the rest are accessories.
"""
import numpy as np
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components

from .glb import chroma, hsv, lin, luminance
from .ws import LABELS


def wmedian(x, w):
    o = np.argsort(x)
    cw = np.cumsum(w[o])
    return x[o][np.searchsorted(cw, 0.5 * cw[-1])]


def colour_classes(T, ws, hair=None):
    col = T.face_colors()
    L = lin(col)
    Y = luminance(L)
    ch = chroma(L)
    hue, sat, val = hsv(col)
    bands = ws.param("skin_seed_z")
    bands = [bands] if not isinstance(bands[0], (list, tuple)) else bands
    seed = np.zeros(len(T.F), bool)
    for lo, hi in bands:
        seed |= (T.c[:, 2] >= lo) & (T.c[:, 2] <= hi)
    if hair is not None:
        seed &= ~hair
    if seed.sum() < 100:
        raise SystemExit("skin seed band holds too few faces: set skin_seed_z")
    w = T.area
    tol_lo, tol_hi = ws.param("skin_chroma_tol")
    dark_r, black_r = ws.param("skin_dark_ratio"), ws.param("skin_black_ratio")
    m = seed.copy()
    for _ in range(3):                                  # robust: re-fit on the clear skin
        c_med = np.array([wmedian(ch[m, k], w[m]) for k in range(3)])
        y_med = wmedian(Y[m], w[m])
        dch = np.linalg.norm(ch - c_med, axis=1)
        ratio = Y / max(y_med, 1e-6)
        clear = (dch < tol_lo) & (ratio > dark_r)
        m = seed & clear
        if m.sum() < 100:
            m = seed
            break
    # skin variants (blush, lips, ears, shading) sit between the two chroma limits;
    # warmer variants (redder than the skin: ear tips, fingertips, lips) may go up to
    # skin_warm_tol; a different colour, a dark different colour, or black is not skin
    warm = (ch[:, 0] > c_med[0]) & (ch[:, 2] < c_med[2] + 0.02) & (ratio > dark_r)
    hi = np.where(warm, ws.param("skin_warm_tol"), tol_hi)
    nonskin = (dch > hi) | ((ratio < dark_r) & (dch > tol_lo)) | (ratio < black_r)
    skin = ~nonskin
    t_lo, t_hi = ws.param("trim_hue")
    # metal is bright: dark warm strokes (body hair) are not trim
    trim = ~skin & (hue > t_lo) & (hue < t_hi) & (sat > ws.param("trim_sat")) & (val > ws.param("trim_val"))
    trim &= ratio > ws.param("trim_min_ratio")
    info = {"skin_chroma": np.round(c_med, 4).tolist(), "skin_luminance": round(float(y_med), 4),
            "skin_srgb_median": np.round(np.median(col[m], 0)).astype(int).tolist(),
            "seed_faces": int(seed.sum())}
    return skin, trim, info


def components(nF, fa, fb, mask):
    """Connected patches of masked faces (face adjacency over welded edges)."""
    keep = mask[fa] & mask[fb]
    A = coo_matrix((np.ones(keep.sum()), (fa[keep], fb[keep])), shape=(nF, nF))
    _, lab = connected_components(A, directed=False)
    lab = np.where(mask, lab, -1)
    return lab


def label(T, ws, flags, finfo, hair_mask=None):
    nF = len(T.F)
    skin, trim, info = colour_classes(T, ws, hair_mask)
    fa, fb = T.welded_adjacency()
    area_cm2 = T.area * 1e4
    # small skin islands inside non-skin (cloth highlights) join their surroundings
    comp = components(nF, fa, fb, skin)
    fs = np.flatnonzero(skin)
    ids, inv = np.unique(comp[fs], return_inverse=True)
    s_area = np.bincount(inv, weights=area_cm2[fs])
    isl = s_area < ws.param("skin_island_cm2")
    skin[fs[isl[inv]]] = False
    other = ~skin & ~trim
    comp = components(nF, fa, fb, other)
    ids, inv = np.unique(comp[other], return_inverse=True)
    c_area = np.bincount(inv, weights=area_cm2[other])
    small = c_area < ws.param("min_component_cm2")
    fo = np.flatnonzero(other)
    skin[fo[small[inv]]] = True
    other[fo[small[inv]]] = False

    lab = np.zeros(nF, np.uint8)
    lab[trim] = LABELS["trim"]
    in_oval, in_feat = flags["in_oval"], flags["in_feature"]
    z_top = T.V[:, 2].max()
    chin = finfo.get("chin_z", np.nan)
    if not np.isfinite(chin):
        chin = z_top - 0.30
    # hair
    if hair_mask is not None:
        # an external mask is trusted outside the face oval (masks made from dark
        # colours also catch eyes, liner and lips)
        hair = hair_mask & ~in_oval
        skin &= ~hair
        other &= ~hair
    else:
        comp = components(nF, fa, fb, other)
        fo = np.flatnonzero(other)
        ids, inv = np.unique(comp[fo], return_inverse=True)
        c_area = np.bincount(inv, weights=area_cm2[fo])
        c_ztop = np.full(len(ids), -np.inf)
        np.maximum.at(c_ztop, inv, T.c[fo, 2])
        wz = np.bincount(inv, weights=area_cm2[fo] * T.c[fo, 2]) / np.maximum(c_area, 1e-9)
        oval_frac = np.bincount(inv, weights=area_cm2[fo] * in_oval[fo]) / np.maximum(c_area, 1e-9)
        cap = ws.param("hair_cap_mm") / 1000
        is_hair = (c_ztop > z_top - cap) | ((wz > chin - 0.03) & (c_area > ws.param("hair_min_cm2")) & (oval_frac < 0.5))
        hair = np.zeros(nF, bool)
        hair[fo[is_hair[inv]]] = True
        # hair patches may cross the face oval (beards) and the lip outline (moustaches),
        # never the eyes and brows
        hair &= ~(in_feat & ~flags.get("in_lips", np.zeros(nF, bool)))
        other &= ~hair
    lab[hair] = LABELS["hair"]
    # face: features and paint
    feat = other & in_feat
    paint = other & in_oval & ~in_feat
    lab[feat] = LABELS["feature"]
    lab[paint] = LABELS["paint"]
    other &= ~(feat | paint)
    # outfit vs accessories
    comp = components(nF, fa, fb, other)
    fo = np.flatnonzero(other)
    if len(fo):
        ids, inv = np.unique(comp[fo], return_inverse=True)
        c_area = np.bincount(inv, weights=area_cm2[fo])
        wz = np.bincount(inv, weights=area_cm2[fo] * T.c[fo, 2]) / np.maximum(c_area, 1e-9)
        oz = ws.param("outfit_z")
        is_out = (wz >= oz[0]) & (wz <= oz[1]) & (c_area >= ws.param("outfit_min_cm2"))
        lab[fo[is_out[inv]]] = LABELS["outfit"]
        lab[fo[~is_out[inv]]] = LABELS["accessory"]
    info["faces"] = {k: int((lab == v).sum()) for k, v in LABELS.items()}
    info["area_cm2"] = {k: round(float(area_cm2[lab == v].sum()), 1) for k, v in LABELS.items()}
    info["chin_z"] = round(float(chin), 3)
    return lab, info


def preview(T, lab, path, res=0.002):
    """Front and back point splats of the labels (no Blender): judge them by eye."""
    from PIL import Image
    pal = np.array([[214, 170, 150], [70, 60, 110], [230, 40, 60], [240, 200, 40], [40, 140, 230],
                    [40, 210, 140], [250, 120, 20]], np.uint8)
    rng = np.random.default_rng(0)
    p = T.area / T.area.sum()
    n = 1500000
    f = rng.choice(len(T.F), n, p=p)
    w = rng.dirichlet([1, 1, 1], n)
    P = np.einsum("nk,nkc->nc", w, T.V[T.F[f]])
    W, H = int(1.0 / res), int(1.8 / res)
    imgs = []
    for side in (1, -1):                       # front (looking +y), back (looking -y)
        img = np.full((H, W, 3), 20, np.uint8)
        u = ((side * P[:, 0] + 0.5) / res).astype(int)
        v = ((1.78 - P[:, 2]) / res).astype(int)
        ok = (u >= 0) & (u < W) & (v >= 0) & (v < H)
        d = side * P[:, 1]
        o = np.argsort(-d[ok])                  # far first, near overwrite
        uu, vv, ff = u[ok][o], v[ok][o], f[ok][o]
        img[vv, uu] = pal[lab[ff]]
        imgs.append(img)
    sheet = np.concatenate([imgs[0], np.zeros((H, 8, 3), np.uint8), imgs[1]], 1)
    Image.fromarray(sheet).save(path)
