"""Regions on the base topology, measured from the base mesh itself.

No metre boxes: every region comes from material names and the base's own geometry,
so it holds for any Character Creator base and body type.

  eyes      eyeball centre and radius from the Std_Eye_* meshes; lid-margin ring and
            eye pocket as skin within a few eyeball radii (the lids fold into closed
            pockets around the eyeballs: there is no hole to fit)
  mouth     centre on the lip line (the most recessed point of the midline profile
            in front of the upper incisal edge), size from the upper teeth width
  hands,    nails tell fingers from toes (nearest arm or leg tile); each limb is
  feet      sliced along its forearm/shin axis and cut at the narrowest slice beyond
            the widest one (wrist, ankle)
  chest     band between the neck front (head|body tile border) and below the armpits
            (arm|body border), as wide as the armpits, front half of the torso
Distances are stored relative (eyeball radii, teeth half-widths), so they survive the
similarity that aligns the base to the target.
"""
import numpy as np
from scipy.spatial import cKDTree

HEAD, BODY, ARM, LEG, NAIL = 1, 2, 4, 8, 16


def _section(V, E, h, t, ax):
    """Cross-section of edges E at height t along ax (h = per-vertex height):
    (centroid, median radius) or (None, nan)."""
    a, b = E[:, 0], E[:, 1]
    cr = (h[a] - t) * (h[b] - t) < 0
    if cr.sum() < 3:
        return None, np.nan
    lam = (t - h[a[cr]]) / (h[b[cr]] - h[a[cr]])
    P = V[a[cr]] + lam[:, None] * (V[b[cr]] - V[a[cr]])
    cen = P.mean(0)
    rel = P - cen
    rel -= np.outer(rel @ ax, ax)
    return cen, float(np.median(np.linalg.norm(rel, axis=1)))


def limb_cut(V, F, L, tip, axis_win, flare, step=0.005):
    """Cut a limb (vertex ids L, faces F of the skin) at the wrist or ankle.

    The limb is cut by planes along the forearm/shin axis (through cross-section
    centroids within axis_win metres of the nail tips). Walking from the forearm/shin
    toward the tips, the section radius shrinks to the wrist/ankle and then flares into
    the palm/foot; the cut is the narrowest section before the radius exceeds `flare`
    times it. Returns (t per L vertex, t_cut, profile info)."""
    inL = np.zeros(len(V), bool)
    inL[L] = True
    Fl = F[inL[F].all(1)]
    E = np.unique(np.sort(np.concatenate([Fl[:, [0, 1]], Fl[:, [1, 2]], Fl[:, [2, 0]]]), 1), axis=0)
    d = np.linalg.norm(V[L] - tip, axis=1)
    a0, a1 = axis_win
    am = 0.5 * (a0 + a1)
    c1 = V[L[(d > a0) & (d < am)]].mean(0)
    c2 = V[L[(d > am) & (d < a1)]].mean(0)
    ax = (c2 - c1) / np.linalg.norm(c2 - c1)
    for _ in range(3):                  # refine through section centroids
        h = (V - tip) @ ax
        t1, t2 = (c1 - tip) @ ax, (c2 - tip) @ ax
        s1, _ = _section(V, E, h, t1, ax)
        s2, _ = _section(V, E, h, t2, ax)
        if s1 is None or s2 is None:
            break
        c1, c2 = s1, s2
        ax = (c2 - c1) / np.linalg.norm(c2 - c1)
    h = (V - tip) @ ax
    t_start = float((c1 - tip) @ ax)
    ts = np.arange(t_start, 0.0, -step)
    prof = np.array([_section(V, E, h, t, ax)[1] for t in ts])
    ok = np.flatnonzero(np.isfinite(prof))
    if not len(ok):
        raise SystemExit("limb cut: no cross-sections; adjust limb_axis_mm")
    k_min = ok[0]
    for k in ok:
        if prof[k] < prof[k_min]:
            k_min = k
        elif prof[k] > flare * prof[k_min]:
            break
    t_cut = float(ts[k_min])
    return h[L], t_cut, {"cut_t": round(t_cut, 4), "cut_radius_mm": round(float(prof[k_min]) * 1000, 1),
                         "start_radius_mm": round(float(prof[ok[0]]) * 1000, 1),
                         "axis": np.round(ax, 3).tolist()}


def compute(base, ws):
    V, F, bits = base.S_V, base.S_F, base.tile_bits
    n = len(V)
    info = {}
    out = {}

    # ---------------------------------------------------------------- eyes
    ring_r, pocket_r = ws.param("ring_r"), ws.param("pocket_r")
    eye_c, eye_r = [], []
    pocket = np.zeros(n, bool)
    eye_d = np.full(n, np.inf)
    for side in ("R", "L"):
        rows = base.rows("eye_" + side)
        if not len(rows):
            raise SystemExit(f"base has no eye_{side} material ({base.roles['eye_' + side]!r})")
        E = base.V[rows]
        c = E.mean(0)
        r = float(np.median(np.linalg.norm(E - c, axis=1)))
        rel = V - c
        d = np.linalg.norm(rel, axis=1)
        out["ring_" + side] = np.flatnonzero((d < r * (1 + ring_r)) & (-rel[:, 1] > 0.25 * r))
        pocket |= d < r * (1 + pocket_r)
        eye_d = np.minimum(eye_d, d / r)
        eye_c.append(c)
        eye_r.append(r)
        info[f"eye_{side}"] = {"centre": np.round(c, 4).tolist(), "radius_mm": round(r * 1000, 2),
                               "ring": int(len(out["ring_" + side]))}
    out["eye_c"], out["eye_r"], out["pocket"], out["eye_d"] = np.array(eye_c), np.array(eye_r), pocket, eye_d
    info["pocket_verts"] = int(pocket.sum())

    # ---------------------------------------------------------------- mouth
    up = base.V[base.rows("upper_teeth")]
    if not len(up):
        raise SystemExit(f"base has no upper teeth ({base.roles['upper_teeth']!r})")
    hw = float(up[:, 0].max() - up[:, 0].min()) / 2
    tip = up[np.argmin(up[:, 1])]                       # front-most incisor point (front = -Y)
    z_inc = float(up[up[:, 1] < tip[1] + 0.005, 2].min())   # upper incisal edge
    # lip line: the most recessed point of the midline front profile near the incisal edge
    mid = ((bits & HEAD) > 0) & (np.abs(V[:, 0] - tip[0]) < 0.004) & (V[:, 1] < tip[1])
    best = None
    for z in np.arange(z_inc - 0.008, z_inc + 0.008, 0.0015):
        m = mid & (np.abs(V[:, 2] - z) < 0.0015)
        if m.any():
            y = V[m, 1].min()
            if best is None or y > best[1]:
                best = (z, y)
    if best is None:
        raise SystemExit("mouth: no skin in front of the upper incisors")
    lip = np.array([tip[0], best[1], best[0]])
    mouth_c = lip + 0.5 * np.array([0.0, tip[1] - lip[1], 0.0])
    out["mouth_c"], out["teeth_hw"] = mouth_c, hw
    out["mouth_d"] = np.linalg.norm(V - mouth_c, axis=1) / hw
    info["mouth"] = {"centre": np.round(mouth_c, 4).tolist(), "teeth_half_width_mm": round(hw * 1000, 1),
                     "lip_front": np.round(lip, 4).tolist()}

    # ---------------------------------------------------------------- hands and feet
    nails = np.flatnonzero(bits & NAIL)
    limb_v = np.flatnonzero((bits & (ARM | LEG)) > 0)
    nonnail = limb_v[(bits[limb_v] & NAIL) == 0]
    tree = cKDTree(V[nonnail])
    _, j = tree.query(V[nails])
    nail_limb = np.where(bits[nonnail[j]] & ARM, ARM, LEG)
    axis_win = np.asarray(ws.param("limb_axis_mm")) / 1000
    flare = ws.param("limb_flare")
    blend = ws.param("limb_blend_mm") / 1000
    limb = np.zeros(n)
    info["limbs"] = {}
    for lb, lname in ((ARM, "hand"), (LEG, "foot")):
        for s, sname in ((-1, "R"), (1, "L")):
            g_n = nails[(nail_limb == lb) & (np.sign(V[nails, 0]) == s)]
            if len(g_n) < 10:
                raise SystemExit(f"no {lname} nails on side {sname}")
            tipc = V[g_n].mean(0)
            L = np.flatnonzero(((bits & lb) > 0) & (np.sign(V[:, 0]) == s))
            L = np.union1d(L, g_n)
            t, t_cut, prof = limb_cut(V, F, L, tipc, axis_win, flare)
            w = np.clip((t_cut + blend - t) / max(blend, 1e-6), 0, 1)
            fr = ws.param("foot_region")
            if lb == LEG and fr != "ankle":
                # stiff only near the toes (a raised heel on the target then still shapes the foot)
                dn, _ = cKDTree(V[g_n]).query(V[L])
                w = np.clip((fr / 1000 + blend - dn) / max(blend, 1e-6), 0, 1)
                prof["region"] = f"{fr} mm from the toenails"
            limb[L] = np.maximum(limb[L], w)
            prof["verts_stiff"] = int((w > 0.99).sum())
            info["limbs"][f"{lname}_{sname}"] = prof
    limb[nails] = 1.0
    out["limb"] = limb

    # ---------------------------------------------------------------- chest band
    def border(a, b):
        return np.flatnonzero(((bits & a) > 0) & ((bits & b) > 0))
    hb, ab, lb_ = border(HEAD, BODY), border(BODY, ARM), border(BODY, LEG)
    if not (len(hb) and len(ab) and len(lb_)):
        raise SystemExit("tile borders head|body, body|arm or body|leg not found on the base skin")
    z_neck = float(V[hb[np.argmin(V[hb, 1])], 2])
    arm_pts = []
    for s in (-1, 1):
        k = ab[np.sign(V[ab, 0]) == s]
        arm_pts.append(V[k[np.argmin(V[k, 2])]])
    z_arm = float(np.mean([p[2] for p in arm_pts]))
    x_arm = float(np.mean([abs(p[0]) for p in arm_pts]))
    z_crotch = float(V[lb_, 2].min())
    torso = z_neck - z_crotch
    z_hi = z_neck + ws.param("chest_above") * torso
    z_lo = z_arm - ws.param("chest_below") * torso
    x_half = ws.param("chest_x") * x_arm
    trunk = (bits & (HEAD | BODY)) > 0
    band_t = trunk & (V[:, 2] > z_lo) & (V[:, 2] < z_hi) & (np.abs(V[:, 0]) < x_half)
    y_c = float(np.median(V[band_t & ((bits & BODY) > 0), 1]))
    chest = band_t & (V[:, 1] < y_c)
    fair_band = trunk & (V[:, 2] > z_lo - 0.075 * torso) & (V[:, 2] < z_hi) & (np.abs(V[:, 0]) < x_half) & (V[:, 1] < y_c)
    zc, rz, rx = 0.5 * (z_lo + z_hi), 0.55 * (z_hi - z_lo), 1.1 * x_half
    pre_w = np.clip(1.5 - np.sqrt(((V[:, 2] - zc) / rz) ** 2 + (V[:, 0] / rx) ** 2), 0, 1) * (V[:, 1] < y_c + 0.05) * trunk
    out["chest"], out["fair_band"], out["presmooth_w"] = chest, fair_band, pre_w
    info["chest"] = {"neck_front_z": round(z_neck, 3), "armpit_z": round(z_arm, 3), "armpit_x": round(x_arm, 3),
                     "crotch_z": round(z_crotch, 3), "band_z": [round(z_lo, 3), round(z_hi, 3)],
                     "half_width": round(x_half, 3), "front_y_below": round(y_c, 3), "verts": int(chest.sum())}
    out["tile_bits"] = bits
    return out, info


def save(path, reg):
    np.savez(path, **{k: np.asarray(v) for k, v in reg.items()})


def load(path):
    d = np.load(path)
    return {k: d[k] for k in d.files}
