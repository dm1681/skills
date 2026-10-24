"""Iris colour: sampled from the reference art's eyes, written for the round trip, and
used to tint the base's iris textures."""
import json
import subprocess
import sys
from pathlib import Path

import numpy as np
from PIL import Image

from . import WRAP_DIR
from .glb import lin, srgb, luminance

IRIS = ((468, (469, 470, 471, 472)), (473, (474, 475, 476, 477)))


def detect_image(img, out_json):
    """Run lmk_detect.py (its own uv environment) on one picture."""
    cmd = ["uv", "run", "--quiet", str(WRAP_DIR / "lmk_detect.py"), "image", str(img), str(out_json)]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        print(r.stdout[-2000:], r.stderr[-2000:], file=sys.stderr)
        raise SystemExit("lmk_detect.py failed (see above)")
    return json.loads(Path(out_json).read_text())


def ring_samples(rgb_lin, centre, radius, r_in=0.35, r_out=0.85, n_r=8, n_a=48):
    # MediaPipe's iris circle sits inside the drawn iris on stylised art; sampling
    # beyond it picks up lids and skin, so the ring stays inside it
    """Bilinear samples on a polar grid between r_in and r_out iris radii."""
    H, W = rgb_lin.shape[:2]
    rr = np.linspace(r_in, r_out, n_r) * radius
    aa = np.linspace(0, 2 * np.pi, n_a, endpoint=False)
    R, A = np.meshgrid(rr, aa)
    x = np.clip(centre[0] + R.ravel() * np.cos(A.ravel()) - 0.5, 0, W - 1.001)
    y = np.clip(centre[1] + R.ravel() * np.sin(A.ravel()) - 0.5, 0, H - 1.001)
    x0, y0 = np.floor(x).astype(int), np.floor(y).astype(int)
    fx, fy = (x - x0)[:, None], (y - y0)[:, None]
    I = rgb_lin
    return (I[y0, x0] * (1 - fx) * (1 - fy) + I[y0, x0 + 1] * fx * (1 - fy) +
            I[y0 + 1, x0] * (1 - fx) * fy + I[y0 + 1, x0 + 1] * fx * fy)


def robust_iris_colour(samples_lin):
    """Median of the iris samples after dropping pupil/lash darks and specular
    highlights, weighted toward the saturated (coloured) half."""
    Y = luminance(samples_lin)
    mx, mn = samples_lin.max(1), samples_lin.min(1)
    sat = (mx - mn) / np.maximum(mx, 1e-6)
    ok = (Y > np.percentile(Y, 15)) & ~((Y > np.percentile(Y, 95)) & (sat < 0.15))
    s = samples_lin[ok]
    sat = sat[ok]
    if len(s) < 8:
        s, sat = samples_lin, (mx - mn) / np.maximum(mx, 1e-6)
    top = s[sat >= np.median(sat)]
    return np.median(top, 0)


def sample_reference(img_path, lmk):
    pts = np.asarray(lmk["landmarks"])
    im = Image.open(img_path)
    rgba = np.asarray(im.convert("RGBA")).astype(np.float64)
    rgb = lin(rgba[..., :3])
    cols, radii = [], []
    for c_i, b_i in IRIS:
        c = pts[c_i]
        r = float(np.mean(np.linalg.norm(pts[list(b_i)] - c, axis=1)))
        radii.append(r)
        cols.append(robust_iris_colour(ring_samples(rgb, c, r)))
    col = np.mean(cols, 0)
    return srgb(col), {"image": str(img_path), "iris_radius_px": [round(r, 2) for r in radii],
                       "eye_distance_px": round(float(np.linalg.norm(pts[468] - pts[473])), 1),
                       "per_eye_srgb": [np.round(srgb(c)).astype(int).tolist() for c in cols]}


def from_references(refs, work_dir):
    """Best iris colour over the reference pictures (largest eyes win)."""
    best = None
    for i, ref in enumerate(refs):
        out = Path(work_dir) / f"ref{i}_lmk.json"
        lmk = detect_image(ref, out)
        if not lmk:
            print("iris: no face in", ref)
            continue
        col, info = sample_reference(ref, lmk)
        info["srgb"] = np.round(col).astype(int).tolist()
        print("iris: reference", Path(ref).name, info["srgb"], "eye distance px", info["eye_distance_px"])
        if best is None or info["eye_distance_px"] > best[1]["eye_distance_px"]:
            best = (col, info)
    return best


def tint_eye_texture(img_u8, target_srgb, iris_lum=170):
    """Tint the iris of a Character Creator eye texture (iris centred, sclera
    outside) to target_srgb, keeping its fibre pattern and the pupil."""
    im = img_u8.astype(np.float64)
    H, W = im.shape[:2]
    yy, xx = np.mgrid[0:H, 0:W]
    rr = np.hypot(xx - W / 2, yy - H / 2) / (W / 2)
    lum = im.mean(2)
    prof = [np.median(lum[(rr >= k / 100) & (rr < (k + 1) / 100)]) for k in range(60)]
    r_iris = next((k / 100 for k in range(8, 60) if prof[k] > iris_lum), 0.3)
    L = lin(im)
    Y = luminance(L)
    ann = (rr > 0.5 * r_iris) & (rr < 0.95 * r_iris)
    Ym = max(float(np.median(Y[ann])), 1e-4)
    tgt = lin(np.asarray(target_srgb, np.float64))
    tinted = np.clip(tgt[None, None] * (Y / Ym)[..., None], 0, 1)
    w = np.clip((r_iris - rr) / 0.015, 0, 1)[..., None]
    out = w * srgb(tinted) + (1 - w) * im
    return np.clip(np.rint(out), 0, 255).astype(np.uint8), r_iris
