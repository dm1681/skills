"""clean.py selftest: inject known defects into a synthetic textured mesh and score
every detector on them (recall) and on a clean twin (false positives).

The synthetic character is a capsule normalised to the rig (1.75 m, facing -Y,
radius 50 mm) with a skin-coloured, tileable texture (low-frequency variation and
pore noise). A 300 mm band around the waist has ~1 mm edges and ~5-6 texels/mm, so
millimetre defects are resolved. Injected:

  holes          two deleted faces (front right); a full ring cut (back) that also
                 makes the crack
  cracks         the ring cut: two boundary loops 0.5 mm apart
  blob           a 2 mm Gaussian bump, sigma 2.5 mm (front left)
  self_inters.   a closed 6 mm skin cube half sunk into the surface (side): visible from
                 its close-up, so FAIL; and two interpenetrating 8 mm skin cubes deep
                 inside the body, which no camera sees: REPORT, never FAIL
  uv_seams       the texture's left edge darkened 8 L* (ramping off inward), so the
                 UV seam at the back steps by delta-E 8
  thin_streaks   a 1 mm wide, 40 mm long line 20 L* darker (front centre); also a
                 spurious edge and foreign colour
  baked_lighting L* + 5 cos(azimuth - 60 deg): a 10 L* swing with surface direction
  jpeg_blocking  the clean texture saved as JPEG quality 20 (its own variant)
  backfaces      the deleted faces, seen from outside (screen)

Both material set-ups run: a named CC5-style skin material and a single unnamed
material (raw Tripo style, colour-based skin mask).
"""
import io
import json
import math
import struct
import sys
import tempfile
import time
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import clean_mesh as cm  # noqa: E402
import clean_screen as cs  # noqa: E402

R = 0.05
H = 1.75
BAND = (0.725, 1.025)
TEX = 2048


# ------------------------------------------------------------------------ geometry

def zring_levels():
    """Ring heights of the cylinder part: 1 mm in the band, ~10 mm elsewhere."""
    lo = np.linspace(R, BAND[0], int((BAND[0] - R) / 0.01) + 1)
    mid = np.linspace(BAND[0], BAND[1], int((BAND[1] - BAND[0]) / 0.001) + 1)
    hi = np.linspace(BAND[1], H - R, int((H - R - BAND[1]) / 0.01) + 1)
    return np.unique(np.r_[lo, mid, hi])


def v_of_z(z):
    """glTF v (0 = top) for a height: the band gets 70% of the texture."""
    zs = [0.0, R, BAND[0], BAND[1], H - R, H]
    vs = [1.0, 0.95, 0.85, 0.15, 0.05, 0.0]
    return np.interp(z, zs, vs)


def capsule(nseg=314, cut_z=None, cut_gap=0.0005):
    """Rig-frame capsule, outward winding. Columns j = 0..nseg (the last duplicates
    the first: the UV seam runs down the back). Poles are triangle fans. With cut_z,
    everything above that ring uses its own copy of the ring, lifted cut_gap: two
    boundary loops side by side (a crack). Returns V, UV, F."""
    zs = zring_levels()
    phis = np.linspace(-math.pi, math.pi, nseg + 1)      # azimuth: 0 = front (-Y), +-pi = back
    ncap = 20
    a_b = np.linspace(0, math.pi / 2, ncap + 1)[1:-1]     # bottom cap rings, pole excluded
    cap_b = [(R - R * math.cos(a), R * math.sin(a)) for a in a_b]
    cap_t = [(H - R + R * math.cos(a), R * math.sin(a)) for a in a_b[::-1]]
    rings = cap_b + [(z, R) for z in zs] + cap_t
    nc = nseg + 1
    us = (phis / (2 * math.pi) + 0.5)
    us[0], us[-1] = 0.0, 1.0
    V, UV = [], []
    for z, rr in rings:
        ring = np.c_[rr * np.sin(phis), -rr * np.cos(phis), np.full(nc, z)]
        ring[-1] = ring[0]                         # the seam column: bit-identical positions
        V.append(ring)
        UV.append(np.c_[us, np.full(nc, v_of_z(z))])
    nr = len(rings)
    pole_b, pole_t = nr * nc, nr * nc + nc
    V += [np.c_[np.zeros(nc), np.zeros(nc), np.zeros(nc)], np.c_[np.zeros(nc), np.zeros(nc), np.full(nc, H)]]
    UV += [np.c_[us, np.ones(nc)], np.c_[us, np.zeros(nc)]]
    V, UV = np.concatenate(V), np.concatenate(UV)
    F = []
    for i in range(nr - 1):
        for j in range(nseg):
            a, b = i * nc + j, i * nc + j + 1
            c, d = (i + 1) * nc + j + 1, (i + 1) * nc + j
            F += [(a, b, c), (a, c, d)]
    for j in range(nseg):
        F.append((pole_b + j, j + 1, j))                                   # bottom fan, facing down
        top = (nr - 1) * nc
        F.append((pole_t + j, top + j, top + j + 1))                       # top fan, facing up
    F = np.array(F, np.int64)
    if cut_z is not None:
        ic = int(np.argmin(np.abs(np.array([z for z, _ in rings]) - cut_z)))
        cut_rows = np.arange(ic * nc, (ic + 1) * nc)
        new = np.arange(len(V), len(V) + nc)
        V = np.r_[V, V[cut_rows]]
        UV = np.r_[UV, UV[cut_rows]]
        zc = rings[ic][0]
        upper_rows = np.flatnonzero(V[:len(V) - nc, 2] > zc + 1e-7)
        up_faces = np.isin(F, upper_rows).any(1) & np.isin(F, cut_rows).any(1)
        remap = np.arange(len(V))
        remap[cut_rows] = new
        F[up_faces] = remap[F[up_faces]]
        V[np.r_[upper_rows, new], 2] += cut_gap
    return V, UV, F


def cube(center, normal, size, uv):
    """A closed cube centred on a surface point (half of it inside the body)."""
    n = np.asarray(normal, float) / np.linalg.norm(normal)
    t = np.cross(n, [0, 0, 1.0])
    t /= np.linalg.norm(t)
    b = np.cross(n, t)
    h = size / 2
    corners = np.array([[sx, sy, sz] for sx in (-h, h) for sy in (-h, h) for sz in (-h, h)])
    V = center + corners[:, 0:1] * n + corners[:, 1:2] * t + corners[:, 2:3] * b
    quads = [(0, 1, 3, 2), (4, 6, 7, 5), (0, 4, 5, 1), (2, 3, 7, 6), (0, 2, 6, 4), (1, 5, 7, 3)]
    F = []
    for q in quads:
        F += [(q[0], q[1], q[2]), (q[0], q[2], q[3])]
    F = np.array(F, np.int64)
    c = V.mean(0)
    fn = np.cross(V[F[:, 1]] - V[F[:, 0]], V[F[:, 2]] - V[F[:, 0]])
    flip = ((V[F].mean(1) - c) * fn).sum(1) < 0
    F[flip] = F[flip][:, ::-1]
    return V, np.tile(uv, (8, 1)), F


def vnormals(V, F):
    fn = np.cross(V[F[:, 1]] - V[F[:, 0]], V[F[:, 2]] - V[F[:, 0]])
    n = np.zeros_like(V)
    for k in range(3):
        for c in range(3):
            n[:, c] += np.bincount(F[:, k], weights=fn[:, c], minlength=len(V))
    # rows at one position (the UV seam) share a normal
    key = np.round(V, 9)
    _, inv = np.unique(key, axis=0, return_inverse=True)
    inv = inv.ravel()
    acc = np.zeros((inv.max() + 1, 3))
    np.add.at(acc, inv, n)
    n = acc[inv]
    return n / np.maximum(np.linalg.norm(n, axis=1, keepdims=True), 1e-12)


def nearest_row(V, p):
    return int(np.argmin(np.linalg.norm(V - np.asarray(p), axis=1)))


def on_surface(phi_deg, z):
    p = math.radians(phi_deg)
    return np.array([R * math.sin(p), -R * math.cos(p), z])


# ------------------------------------------------------------------------- texture

def periodic_blur(x, sigma):
    """Gaussian blur with wrap-around borders (FFT), so the texture tiles."""
    fy = np.fft.fftfreq(x.shape[0])[:, None]
    fx = np.fft.rfftfreq(x.shape[1])[None, :]
    g = np.exp(-2 * (math.pi * sigma) ** 2 * (fx ** 2 + fy ** 2))
    return np.fft.irfft2(np.fft.rfft2(x) * g, s=x.shape).astype(np.float32)


def base_texture(seed=0):
    rng = np.random.default_rng(seed)
    L = np.full((TEX, TEX), 70.0, np.float32)
    low = periodic_blur(rng.standard_normal((TEX, TEX)), 40)
    L += 2.0 * low / max(low.std(), 1e-6)
    fine = periodic_blur(rng.standard_normal((TEX, TEX)), 0.8)
    L += 0.8 * fine / max(fine.std(), 1e-6)
    return L


def lab_to_srgb8(L, a=14.0, b=17.0):
    fy = (L + 16) / 116
    fx, fz = fy + a / 500, fy - b / 200

    def finv(t):
        return np.where(t ** 3 > 0.008856, t ** 3, (t - 16 / 116) / 7.787)
    xyz = np.stack([finv(fx) * 0.95047, finv(fy), finv(fz) * 1.08883], -1)
    M = np.array([[3.2404542, -1.5371385, -0.4985314], [-0.9692660, 1.8760108, 0.0415560],
                  [0.0556434, -0.2040259, 1.0572252]])
    lin = np.clip(xyz @ M.T, 0, 1)
    srgb = np.where(lin <= 0.0031308, lin * 12.92, 1.055 * lin ** (1 / 2.4) - 0.055)
    return (srgb * 255 + 0.5).astype(np.uint8)


def texel_of(phi_deg, z):
    u = (math.radians(phi_deg) / (2 * math.pi) + 0.5) % 1.0
    return int(u * TEX), int(v_of_z(z) * TEX)


# ------------------------------------------------------------------------- GLB out

def write_glb(path, V, N, UV, F, png_bytes, mime, material):
    """Minimal glTF 2.0 binary: one primitive, one textured material. Input in the
    rig frame (z up, facing -Y); written in glTF axes (y up, facing +Z)."""
    P = np.c_[V[:, 0], V[:, 2], -V[:, 1]].astype(np.float32)
    Nn = np.c_[N[:, 0], N[:, 2], -N[:, 1]].astype(np.float32)
    T = UV.astype(np.float32)
    I = F.astype(np.uint32).ravel()
    blobs, views, acc = [], [], []

    def add(data, target=None):
        off = sum(len(b) for b in blobs)
        pad = (-off) % 4
        if pad:
            blobs.append(b"\0" * pad)
            off += pad
        blobs.append(data)
        v = {"buffer": 0, "byteOffset": off, "byteLength": len(data)}
        if target:
            v["target"] = target
        views.append(v)
        return len(views) - 1
    acc.append({"bufferView": add(P.tobytes(), 34962), "componentType": 5126, "count": len(P), "type": "VEC3",
                "min": P.min(0).tolist(), "max": P.max(0).tolist()})
    acc.append({"bufferView": add(Nn.tobytes(), 34962), "componentType": 5126, "count": len(P), "type": "VEC3"})
    acc.append({"bufferView": add(T.tobytes(), 34962), "componentType": 5126, "count": len(P), "type": "VEC2"})
    acc.append({"bufferView": add(I.tobytes(), 34963), "componentType": 5125, "count": len(I), "type": "SCALAR"})
    img_view = add(png_bytes)
    js = {"asset": {"version": "2.0", "generator": "clean_selftest"}, "scene": 0, "scenes": [{"nodes": [0]}],
          "nodes": [{"mesh": 0, "name": "body"}],
          "meshes": [{"primitives": [{"attributes": {"POSITION": 0, "NORMAL": 1, "TEXCOORD_0": 2}, "indices": 3,
                                      "material": 0}]}],
          "materials": [{"name": material, "pbrMetallicRoughness": {"baseColorTexture": {"index": 0},
                                                                    "metallicFactor": 0.0, "roughnessFactor": 0.5}}],
          "textures": [{"source": 0, "sampler": 0}], "samplers": [{}],
          "images": [{"bufferView": img_view, "mimeType": mime, "name": "base"}],
          "accessors": acc, "bufferViews": views}
    binb = b"".join(blobs)
    binb += b"\0" * ((-len(binb)) % 4)
    js["buffers"] = [{"byteLength": len(binb)}]
    jb = json.dumps(js, separators=(",", ":")).encode()
    jb += b" " * ((-len(jb)) % 4)
    with open(path, "wb") as f:
        f.write(struct.pack("<III", 0x46546C67, 2, 12 + 8 + len(jb) + 8 + len(binb)))
        f.write(struct.pack("<II", len(jb), 0x4E4F534A))
        f.write(jb)
        f.write(struct.pack("<II", len(binb), 0x004E4942))
        f.write(binb)


def encode(img, fmt, quality=95):
    from PIL import Image
    b = io.BytesIO()
    if fmt == "png":
        Image.fromarray(img).save(b, "PNG", compress_level=1)
        return b.getvalue(), "image/png"
    Image.fromarray(img).save(b, "JPEG", quality=quality, subsampling=0)
    return b.getvalue(), "image/jpeg"


# ------------------------------------------------------------------------- variants

DEFECTS = {
    "hole": (30.0, 0.80),
    "cut": (180.0, 1.15),
    "blob": (-30.0, 0.85),
    "pierce": (100.0, 0.78),
    "streak": (0.0, 0.90),
    "seam_z": 0.88,
}


def build(variant, material, out):
    """variant: clean | defects | blocky. Returns (glb path, expected positions)."""
    import cv2
    cut = DEFECTS["cut"][1] if variant == "defects" else None
    V, UV, F = capsule(cut_z=cut)
    L = base_texture()
    exp = {}
    if variant == "defects":
        # hole: delete the two faces nearest the point
        p = on_surface(*DEFECTS["hole"])
        cen = V[F].mean(1)
        d = np.linalg.norm(cen - p, axis=1)
        drop = np.argsort(d)[:2]
        exp["holes"] = [cen[drop].mean(0)]
        F = np.delete(F, drop, axis=0)
        # the ring cut: two full loops around the axis, and a crack between them
        exp["holes"] += [np.array([0.0, 0.0, cut]), np.array([0.0, 0.0, cut + 0.0005])]
        exp["cracks"] = [np.array([np.nan, np.nan, cut])]
        # blob: Gaussian bump along the radial direction
        b = on_surface(*DEFECTS["blob"])
        dist = np.linalg.norm(V - b, axis=1)
        radial = np.c_[V[:, 0], V[:, 1], np.zeros(len(V))]
        radial /= np.maximum(np.linalg.norm(radial, axis=1, keepdims=True), 1e-12)
        V = V + radial * (0.002 * np.exp(-dist ** 2 / (2 * 0.0025 ** 2)))[:, None]
        exp["blobs"] = [b + radial[nearest_row(V, b)] * 0.002]
        # piercing: a closed 6 mm skin cube half sunk into the surface
        q = on_surface(*DEFECTS["pierce"])
        i = nearest_row(V, q)
        Vc, UVc, Fc = cube(q, radial[i], 0.006, UV[i])
        F = np.r_[F, Fc + len(V)]
        V, UV = np.r_[V, Vc], np.r_[UV, UVc]
        exp["self_intersections"] = [q]
        # hidden: two interpenetrating cubes on the axis, 45 mm inside the surface
        for c, nrm in ((np.array([0.0, 0.0, 0.95]), [1.0, 0.3, 0.2]), (np.array([0.004, 0.002, 0.953]), [0.2, 1.0, 0.4])):
            Vh, UVh, Fh = cube(c, nrm, 0.008, UV[i])
            F = np.r_[F, Fh + len(V)]
            V, UV = np.r_[V, Vh], np.r_[UV, UVh]
        exp["self_intersections_hidden"] = [np.array([0.002, 0.001, 0.9515])]
        exp["backfaces"] = [exp["holes"][0]]
        # texture: seam step at the back, a streak, a directional bake
        u = (np.arange(TEX) + 0.5) / TEX
        ramp = np.clip((0.06 - u) / 0.045, 0, 1)
        L -= 8.0 * ramp[None, :]
        x0, y0 = texel_of(*DEFECTS["streak"])
        z_lo, z_hi = DEFECTS["streak"][1] - 0.02, DEFECTS["streak"][1] + 0.02
        v0, v1 = sorted((int(v_of_z(z_hi) * TEX), int(v_of_z(z_lo) * TEX)))
        w = max(2, int(round(0.001 * TEX / (2 * math.pi * R))))          # 1 mm in texels
        streak = np.zeros_like(L)
        streak[v0:v1, x0 - w // 2:x0 - w // 2 + w] = 20.0
        L -= cv2.GaussianBlur(streak, (0, 0), 0.7)
        phi_tex = (u - 0.5) * 2 * math.pi
        L += 5.0 * np.cos(phi_tex - math.radians(60))[None, :]
        sp = on_surface(*DEFECTS["streak"])
        exp["thin_streaks"] = [sp]
        exp["foreign_colour"] = [sp]
        exp["spurious_edges"] = [sp, np.array([0.0, R, np.nan])]   # the streak, and the seam line
        exp["uv_seams"] = [np.array([0.0, R, np.nan])]
        exp["baked_lighting"] = "FAIL"
    if variant == "blocky":
        # visible blocking needs something for the codec to quantise: broad ramps
        # of a few L* per block, as on shaded skin, saved at very low quality
        ramp = periodic_blur(np.random.default_rng(1).standard_normal((TEX, TEX)), 10)
        L += 8.0 * ramp / max(ramp.std(), 1e-6)
        exp["jpeg_blocking"] = "FAIL"
    img = lab_to_srgb8(L)
    if variant == "blocky":
        data, mime = encode(img, "jpeg", quality=8)
    else:
        data, mime = encode(img, "png")
    N = vnormals(V, F)
    path = Path(out) / f"selftest_{variant}_{material.split('_')[0]}.glb"
    write_glb(path, V, N, UV, F, data, mime, material)
    return path, exp


# ---------------------------------------------------------------------------- score

def near(f, e, tol_mm):
    p = np.asarray(f["rig"], float)
    e = np.asarray(e, float)
    m = np.isfinite(e)
    if m.all():
        return np.linalg.norm(p - e) * 1000 <= tol_mm
    if not m[2]:                                    # a line along z (the seam): x, y only
        return np.linalg.norm(p[:2] - e[:2]) * 1000 <= tol_mm and BAND[0] - 0.7 < p[2] < BAND[1] + 0.7
    return abs(p[2] - e[2]) * 1000 <= tol_mm       # a ring at height z (the cut)


TOL = {"holes": 6.0, "cracks": 5.0, "blobs": 6.0, "self_intersections": 10.0, "uv_seams": 6.0,
       "thin_streaks": 25.0, "foreign_colour": 25.0, "spurious_edges": 25.0, "backfaces": 6.0}


def score(finds, exp, det, verdicts=None):
    """(recalled, injected, false positives) for one detector."""
    fs = [f for f in finds if f["check"] == det and f["verdict"] in ("FAIL", "NEEDS_REVIEW")]
    e = exp.get(det, [])
    if isinstance(e, str):
        return None
    hit = [any(near(f, x, TOL[det]) for f in fs) for x in e]
    fp = [f for f in fs if not any(near(f, x, TOL[det]) for x in e)]
    return sum(hit), len(e), len(fp), fp


def screen_shots(exp):
    shots = {}
    for name, (phi, z) in (("hole", DEFECTS["hole"]), ("streak", DEFECTS["streak"]),
                           ("seam", (180.0, DEFECTS["seam_z"])), ("blob", DEFECTS["blob"]),
                           ("pierce", DEFECTS["pierce"])):
        shots[f"st_{name}"] = cs.make_shot(f"st_{name}", on_surface(phi, z), phi, 0, 120, 6.0, region="selftest")
    return shots


def run_variant(variant, material, out, rules):
    import clean
    path, exp = build(variant, material, out)
    M = cm.Model(str(path), "-Y")
    L = cs.landmarks(M.V)
    ctx = {"display": "inspect", "px_mm": 4.4, "desk_px_mm": 0.5, "inspect_px_mm": 4.4}
    shots = screen_shots(exp)
    checks, finds, extra = cm.run_static(M, ctx, rules, L, fast=False, shots=shots)
    caster = cs.Caster(M, np.arange(M.nf))
    sfinds = []
    for name, s in shots.items():
        S = cs.shade(caster, s, ss=2)
        _, fs, _ = cs.detect(S, s, M, rules, None)
        sfinds += fs
    for f in sfinds:
        f["check"] = f["detector"]
    sfinds = clean.merge_findings(sfinds, rules["merge_mm"])
    return path, exp, checks, finds + sfinds


def main(args):
    import clean
    t0 = time.time()
    out = Path(args.out) if getattr(args, "out", None) else Path(tempfile.mkdtemp(prefix="clean_selftest_"))
    out.mkdir(parents=True, exist_ok=True)
    rules = json.loads(json.dumps(clean.RULES))
    rules["display_px_mm"] = 4.4
    dets = ["holes", "cracks", "blobs", "self_intersections", "uv_seams", "thin_streaks", "foreign_colour",
            "spurious_edges", "backfaces"]
    table, ok = [], True
    for material in ("Std_Skin_Body", "tripo_material_0"):
        res = {v: run_variant(v, material, out, rules) for v in ("clean", "defects", "blocky")}
        _, exp, checks_d, finds_d = res["defects"]
        _, _, checks_c, finds_c = res["clean"]
        _, _, checks_b, _ = res["blocky"]
        setup = "named skin" if material.startswith("Std") else "single material"
        for det in dets:
            rec, inj, fp, fpl = score(finds_d, exp, det)
            _, _, fpc, fpcl = score(finds_c, {}, det)
            row = {"setup": setup, "detector": det, "injected": inj, "recalled": rec,
                   "false_pos_defect_mesh": fp, "false_pos_clean_mesh": fpc,
                   "pass": rec == inj and fpc == 0 and fp == 0}
            if fp:
                row["fp_at"] = [f["rig"] for f in fpl[:3]]
            if fpc:
                row["fp_clean_at"] = [f["rig"] for f in fpcl[:3]]
            table.append(row)
            ok &= row["pass"]
        # visibility: the sunk cube is seen from its close-up (FAIL), the buried pair by no camera (REPORT)
        vis = [f for f in finds_d if f["check"] == "self_intersections" and f["verdict"] == "FAIL"]
        hid = [f for f in finds_d if f["check"] == "self_intersections" and f["verdict"] == "REPORT"]
        for label, want_list, got_list in (("self_intersections visible -> FAIL", exp["self_intersections"], vis),
                                           ("self_intersections hidden -> REPORT", exp["self_intersections_hidden"],
                                            hid)):
            rec = sum(any(near(f, x, TOL["self_intersections"]) for f in got_list) for x in want_list)
            wrong = [f for f in got_list if not any(near(f, x, TOL["self_intersections"]) for x in want_list)]
            row = {"setup": setup, "detector": label, "injected": len(want_list), "recalled": rec,
                   "false_pos_defect_mesh": len(wrong), "false_pos_clean_mesh": "", "pass": rec == len(want_list)
                   and not wrong}
            table.append(row)
            ok &= row["pass"]
        for det, ch, want in (("baked_lighting", checks_d, "FAIL"), ("baked_lighting", checks_c, "PASS"),
                              ("jpeg_blocking", checks_b, "FAIL"), ("jpeg_blocking", checks_c, "PASS"),
                              ("uv_seams", checks_c, "PASS"), ("holes", checks_c, "PASS"),
                              ("faceting", checks_c, "PASS"), ("normals", checks_c, "PASS"),
                              ("mip_bleed", checks_c, "PASS"), ("self_intersections", checks_c, "PASS")):
            got = ch[det]["verdict"]
            mesh = "defects" if ch is checks_d else ("blocky" if ch is checks_b else "clean")
            row = {"setup": setup, "detector": det, "mesh": mesh, "expected": want, "got": got,
                   "value": ch[det].get("value"), "pass": got == want}
            table.append(row)
            ok &= row["pass"]
    # the whole pipeline once, without Blender
    smoke = None
    try:
        a = type("A", (), {})()
        a.mesh = str(out / "selftest_defects_Std.glb")
        a.out, a.front_axis, a.ref, a.prev, a.display = str(out / "run"), "-Y", None, None, "inspect"
        a.fast, a.rules, a.no_studio, a.blender, a.samples, a.design = True, None, True, None, 16, []
        r = clean.run(a)
        smoke = {"verdict": r["verdict"], "fails": sorted(c for c, e in r["checks"].items() if e["verdict"] == "FAIL"),
                 "pass": r["verdict"] == "FAIL" and {"holes", "cracks", "baked_lighting"} <= set(
                     c for c, e in r["checks"].items() if e["verdict"] == "FAIL")}
        ok &= smoke["pass"]
    except Exception as e:  # noqa: BLE001 -- recorded as a failed self-test
        smoke = {"error": repr(e), "pass": False}
        ok = False
    report = {"pass": bool(ok), "seconds": round(time.time() - t0, 1), "out": str(out), "table": table,
              "pipeline_smoke_run": smoke}
    (out / "selftest.json").write_text(json.dumps(report, indent=1, default=clean.jdefault))
    lines = ["| setup | detector | mesh | injected | recalled | FP defect mesh | FP clean mesh | expected | got | pass |",
             "|---|---|---|---|---|---|---|---|---|---|"]
    for t in table:
        lines.append(f"| {t['setup']} | {t['detector']} | {t.get('mesh', 'defects/clean')} | {t.get('injected', '')} | "
                     f"{t.get('recalled', '')} | {t.get('false_pos_defect_mesh', '')} | {t.get('false_pos_clean_mesh', '')}"
                     f" | {t.get('expected', '')} | {t.get('got', '')} | {t['pass']} |")
    (out / "selftest.md").write_text("\n".join(lines) + "\n")
    print("\n".join(lines), file=sys.stderr)
    print(json.dumps({"pass": report["pass"], "seconds": report["seconds"], "out": str(out / "selftest.json"),
                      "failed": [f"{t['setup']}/{t['detector']}" for t in table if not t["pass"]],
                      "smoke": smoke}, default=clean.jdefault))
    return report["pass"]
