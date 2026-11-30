"""Graft: the base's own skin texture in parts where the projected colour fails close up.

Called by the bake just before the seam levelling, so the graft's borders are matched
across UV seams like the rest. Per part, the projected colour is replaced by the
untouched base's diffuse, tone-matched (per-channel gain in linear light, from a band
round the part) and blended over a smooth weight measured on the base's topology:

  hands, feet  the limb ramp beyond the wrists and ankles. The base's hands and feet are
               rigid parts; the target's painted finger and toe gaps and wrist creases
               never line up with them
  eyes         lids and socket round each eye, up to the brows. Brow paint (texels much
               darker than the skin round the eye, graft_brow_dark) is kept
  nose         the lower nose and nostrils (painted nostril shading)
  temples      the side of the head beyond the brow tails, ears included (bald scalp skin:
               hair is a later layer)
  unseen       skin the projection never reached (armpits, finger and toe webs), below
               the head
  legs_back    the backs of both legs, ankle to below the glutes, for a target whose
               generated texture invented detail there (the art shows only the front)

The base texture's fine detail (painted knuckle and lid creases with no geometry under
them) is softened to graft_detail of its amplitude.
"""
from pathlib import Path

import numpy as np
from PIL import Image
from scipy import ndimage

from . import glb
from .glb import lin, luminance
from .models import TILE_NAMES

PARTS = ("hands", "feet", "eyes", "nose", "temples", "unseen", "legs_back")


def smooth(x, a, b):
    """0 at a, 1 at b, smoothstep between (a > b gives a falling edge)."""
    t = np.clip((x - a) / (b - a), 0, 1)
    return t * t * (3 - 2 * t)


def part_weights(SV, reg, parts, leg_tile, legs_back_deg, hand_z=0.235):
    """Weight per welded skin vertex (base rig frame: z up, front -Y) for each part."""
    floor, top = SV[:, 2].min(), SV[:, 2].max()
    hgt = (SV[:, 2] - floor) / (top - floor)
    head = hgt > 0.8
    W, extra = {}, {}
    limb = reg["limb"]
    if "hands" in parts:
        W["hands"] = limb * (hgt > hand_z)
    if "feet" in parts:
        W["feet"] = limb * (hgt <= hand_z)
    ec, er = reg["eye_c"], reg["eye_r"]
    if "eyes" in parts:
        we, zr_all = np.zeros(len(SV)), np.full(len(SV), -9.0)
        for c, r in zip(ec, er):
            d = np.linalg.norm(SV - c, axis=1) / r
            zr = (SV[:, 2] - c[2]) / r
            w = smooth(d, 2.6, 1.7) * smooth(zr, 2.4, 1.6)
            we = np.maximum(we, w)
            zr_all = np.where(w > 0, np.maximum(zr_all, zr), zr_all)
        W["eyes"] = we * head
        extra["eyes_zr"] = zr_all
    if "nose" in parts:
        r = float(np.mean(er))
        zc = ec[:, 2].mean() - 0.7 * (ec[:, 2].mean() - reg["mouth_c"][2])
        slab = head & (np.abs(SV[:, 0]) < 1.6 * r) & (np.abs(SV[:, 2] - zc) < 1.2 * r)
        front = SV[slab, 1].min()
        sel = slab & (SV[:, 1] < front + 2.0 * r)
        cn = SV[sel].mean(0)
        d = np.linalg.norm(SV - cn, axis=1) / r
        W["nose"] = smooth(d, 2.0, 1.2) * head * (SV[:, 2] > reg["mouth_c"][2] + 0.9 * r)
    if "legs_back" in parts:
        wl = np.zeros(len(SV))
        leg = (hgt > 0.03) & (hgt < 0.47) & (np.abs(SV[:, 0]) > 0.01) & leg_tile  # hanging hands sit at thigh height
        zs = np.linspace(0.03, 0.47, 23)
        for s in (-1, 1):
            side = leg & (np.sign(SV[:, 0]) == s)
            for z0, z1 in zip(zs[:-1], zs[1:]):
                sl = side & (hgt >= z0) & (hgt < z1)
                if not sl.any():
                    continue
                # leg axis from a window twice the slice, so sparse slices still get a centre
                win = side & (hgt >= z0 - (z1 - z0) / 2) & (hgt < z1 + (z1 - z0) / 2)
                c = SV[win, :2].mean(0)
                ang = np.degrees(np.arctan2(SV[sl, 0] - c[0], SV[sl, 1] - c[1]))   # 0 = straight back (+y)
                wl[sl] = smooth(np.abs(ang), legs_back_deg[1], legs_back_deg[0])
        W["legs_back"] = wl * smooth(hgt, 0.03, 0.07) * smooth(hgt, 0.47, 0.41)
    if "temples" in parts:
        wt = np.zeros(len(SV))
        for c, r in zip(ec, er):
            lo = (SV[:, 0] - c[0]) * np.sign(c[0]) / r
            zr = (SV[:, 2] - c[2]) / r
            wt = np.maximum(wt, smooth(lo, 2.0, 2.7) * smooth(zr, -5.5, -4.5))
        W["temples"] = wt * head
    return W, extra


def unseen_weight(tiles, base, nW, rounds, accumulate):
    """Per welded vertex share of texels the projection missed, spread over the vertex's
    neighbours so both sides of a UV seam take the same weight; below the head only (the
    head is left to the eyes, nose and temples parts)."""
    cov, _ = accumulate(tiles, nW)
    mw, _ = accumulate(tiles, nW, "inwin")
    m = np.clip(1 - mw / np.maximum(cov, 1e-9), 0, 1)
    nb = [[] for _ in range(nW)]
    for f in base.S_F:
        for i in range(3):
            nb[f[i]].append(f[(i + 1) % 3])
            nb[f[(i + 1) % 3]].append(f[i])
    for _ in range(rounds):
        m = 0.5 * m + 0.5 * np.array([np.mean(m[n]) if n else m[i] for i, n in enumerate(nb)])
    floor, top = base.S_V[:, 2].min(), base.S_V[:, 2].max()
    hgt = (base.S_V[:, 2] - floor) / (top - floor)
    return smooth(m, 0.08, 0.35) * (hgt < 0.8)


def base_diffuse(ws, base, tl, name):
    """The untouched base's diffuse for one tile, as uint8 RGB: graft_textures/<name>_Diffuse.png
    when that folder is set, else the base GLB's own base-colour texture."""
    d = ws.param("graft_textures")
    if d:
        f = Path(d) / f"{name}_Diffuse.png"
        if not f.is_file():
            raise SystemExit(f"graft_textures: {f} not found")
        return np.asarray(Image.open(f).convert("RGB"))
    im = glb.base_color_image(base.g, tl["k"])
    if im is None:
        raise SystemExit(f"graft: the base GLB has no base-colour texture for {tl['mat']}; set graft_textures")
    return np.asarray(im)[..., :3]


def apply(ws, base, reg, tiles, imgs, S, accumulate, interp):
    """Replace the projected colour of the graft parts in imgs (linear, per tile) in place."""
    parts = list(ws.param("graft_parts"))
    bad = [p for p in parts if p not in PARTS]
    if bad:
        raise SystemExit(f"graft_parts: unknown {bad}; choose from {list(PARTS)}")
    nW = len(base.S_V)
    leg_bit = 1 << TILE_NAMES.index("leg")
    W, extra = part_weights(base.S_V, reg, set(parts), (base.tile_bits & leg_bit) > 0,
                            tuple(ws.param("graft_legs_back_deg")))
    if "unseen" in parts:
        W["unseen"] = unseen_weight(tiles, base, nW, int(ws.param("graft_unseen_rounds")), accumulate)
    detail = float(ws.param("graft_detail"))
    report = {"parts": parts, "detail": detail, "tiles": {}}
    for ti, tl in enumerate(tiles):
        name = tl["mat"][:-3] if tl["mat"].endswith("_cm") else tl["mat"]
        tw = {p: interp(tl, w) for p, w in W.items()}
        tw = {p: v for p, v in tw.items() if v.max() > 1e-3}
        if not tw:
            continue
        barr = base_diffuse(ws, base, tl, name).astype(np.float64)
        # pad the base texture's gutters from its islands first: upscaling and the detail
        # blur would otherwise pull gutter colour into every island border (seam steps)
        Sb = barr.shape[0]
        bpix, _, _ = glb.rasterize(tl["UV"], tl["Fl"], Sb)
        bcov = np.zeros(Sb * Sb, bool)
        bcov[bpix] = True
        _, (iy, ix) = ndimage.distance_transform_edt(~bcov.reshape(Sb, Sb), return_indices=True)
        barr = barr[iy, ix]
        if Sb != S:
            u8 = np.clip(np.round(barr), 0, 255).astype(np.uint8)
            barr = np.asarray(Image.fromarray(u8).resize((S, S), Image.BICUBIC), np.float64)
        B = lin(barr)
        sig = float(ws.param("graft_detail_sigma_px")) * S / 4096.0
        lo = np.stack([ndimage.gaussian_filter(B[..., c], sig) for c in range(3)], -1)
        B = (lo + detail * (B - lo)).reshape(-1, 3)
        flat = imgs[ti].reshape(-1, 3)
        pix = tl["pix"]
        rep = {}
        for p, Wt in tw.items():
            if p == "eyes":
                # keep the brows: dark paint in the upper part of the region
                Lc = luminance(flat[pix])
                zr = interp(tl, extra["eyes_zr"])
                ring = (Wt > 0.05) & (Wt < 0.6)
                skinL = np.median(Lc[ring]) if ring.any() else np.median(Lc)
                brow = (zr > 1.0) & (Lc < ws.param("graft_brow_dark") * skinL)
                bm = np.zeros(S * S)
                bm[pix[brow]] = 1.0
                bm = ndimage.grey_dilation(bm.reshape(S, S), size=int(3 * S / 4096) * 2 + 1)
                bm = ndimage.gaussian_filter(bm, 3.0 * S / 4096.0).ravel()
                Wt = Wt * (1 - np.clip(1.5 * bm[pix], 0, 1))
                rep["brow_texels_kept"] = int(brow.sum())
            band = (Wt > 0.08) & (Wt < 0.55)
            if band.sum() < 500:
                band = (Wt > 0.0) & (Wt < 0.9)
            gain = np.median(flat[pix[band]], 0) / np.maximum(np.median(B[pix[band]], 0), 1e-6)
            flat[pix] = Wt[:, None] * (gain * B[pix]) + (1 - Wt[:, None]) * flat[pix]
            rep[p] = {"texels": int((Wt > 0.5).sum()), "gain": [round(float(g), 3) for g in gain]}
        imgs[ti] = flat.reshape(S, S, 3)
        report["tiles"][name] = rep
    return report
