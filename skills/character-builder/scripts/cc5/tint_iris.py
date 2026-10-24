# /// script
# requires-python = ">=3.10"
# dependencies = ["numpy>=1.24", "pillow>=10.1"]
# ///
"""Recolour CC5's iris textures, for exported files to carry the iris colour.

  tint_iris.py --obj BIND.obj --color "#9c7fd6" --out DIR [--json IRIS.json]
  tint_iris.py --src TEXTURE_DIR --color 156,127,214 --out DIR

CC5 renders the iris from the cornea's Digital_Human Eye shader, but FBX and OBJ exports
carry the eye and cornea diffuse maps, whose default iris is grey. This writes tinted
copies of Std_Eye_R/L and Std_Cornea_R/L diffuse maps. Sources come from the bind OBJ's
MTL (export_base writes the textures beside it) or from a folder holding
<material>_diffuse.* files.

The default maps are centred: pupil, grey iris ring, then the sclera where the brightness
jumps. The iris radius is found from that jump, and the ring is recoloured as
colour x (brightness / the ring's mean brightness), so its average is the asked colour
and its fibres, limbus and pupil keep their detail. Pass --radius (UV, 0-0.5) to override.
Prints a JSON block for build_morph's "iris" argument (also written to --json).
"""
import argparse
import json
from pathlib import Path

import numpy as np
from PIL import Image

MATS = ("Std_Eye_R", "Std_Eye_L", "Std_Cornea_R", "Std_Cornea_L")


def parse_colour(s):
    s = s.strip()
    if s.startswith("#"):
        return np.array([int(s[i:i + 2], 16) for i in (1, 3, 5)], float)
    v = np.array([float(x) for x in s.split(",")], float)
    return v * 255.0 if v.max() <= 1.0 else v


def maps_from_mtl(obj_path):
    obj_path = Path(obj_path)
    mtl = obj_path.with_suffix(".mtl")
    for ln in obj_path.read_text(encoding="utf-8", errors="replace").splitlines():
        if ln.startswith("mtllib "):
            mtl = obj_path.parent / ln.split(None, 1)[1].strip().replace("\\", "/").lstrip("./")
            break
    found, cur = {}, None
    for ln in mtl.read_text(encoding="utf-8", errors="replace").splitlines():
        ln = ln.strip()
        if ln.startswith("newmtl "):
            cur = ln.split(None, 1)[1].strip()
        elif ln.startswith("map_Kd ") and cur in MATS:
            found[cur] = mtl.parent / ln.split(None, 1)[1].strip().replace("\\", "/")
    return found


def maps_from_dir(d):
    found = {}
    for p in Path(d).iterdir():
        for m in MATS:
            if p.stem.lower() == (m + "_diffuse").lower():
                found[m] = p
    return found


def tint(img, rgb, radius=None):
    a = np.asarray(img.convert("RGB")).astype(float)
    H, W = a.shape[:2]
    yy, xx = np.mgrid[0:H, 0:W]
    rr = np.hypot(xx - (W - 1) / 2.0, yy - (H - 1) / 2.0) / W        # UV units, 0.5 at the edge midpoints
    lum = a.mean(2)
    if radius is None:
        prof = np.array([np.median(lum[(rr >= k / 200) & (rr < (k + 1) / 200)]) for k in range(100)])
        jump = [k for k in range(10, 90) if prof[k] > 150 and prof[k - 1] <= 150]
        radius = (jump[0] / 200.0) if jump else 0.12
    ring = (rr > 0.25 * radius) & (rr < radius - 0.01) & (lum > 15)
    mean_lum = float(lum[ring].mean()) if ring.any() else 100.0
    w = np.clip((radius - rr) / 0.01, 0, 1)[..., None]
    tinted = np.clip(rgb[None, None] * (lum / mean_lum)[..., None], 0, 255)
    out = w * tinted + (1 - w) * a
    return Image.fromarray(np.rint(out).astype(np.uint8)), radius, mean_lum


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--obj", help="bind OBJ whose MTL names the eye maps")
    src.add_argument("--src", help="folder with <material>_diffuse.* maps")
    ap.add_argument("--color", required=True, help='"#rrggbb", "r,g,b" (0-255) or "r,g,b" (0-1)')
    ap.add_argument("--out", required=True)
    ap.add_argument("--radius", type=float, help="iris radius in UV units (default: detected)")
    ap.add_argument("--json")
    a = ap.parse_args(argv)
    rgb = parse_colour(a.color)
    found = maps_from_mtl(a.obj) if a.obj else maps_from_dir(a.src)
    missing = [m for m in MATS if m not in found or not Path(found[m]).exists()]
    if len(missing) == len(MATS):
        raise SystemExit("no eye diffuse maps found (looked for %s)" % ", ".join(MATS))
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    maps, info = {}, {}
    for m, p in found.items():
        if not Path(p).exists():
            continue
        im, r, ml = tint(Image.open(p), rgb, a.radius)
        dst = out / (m + "_Diffuse.png")
        im.save(dst)
        maps[m] = str(dst)
        info[m] = {"source": str(p), "iris_radius_uv": round(r, 4), "ring_mean_brightness": round(ml, 1)}
    hexc = "#%02x%02x%02x" % tuple(int(round(x)) for x in np.clip(rgb, 0, 255))
    block = {"iris": {"color": hexc, "maps": maps}, "details": info, "missing": missing}
    txt = json.dumps(block, indent=1)
    if a.json:
        Path(a.json).write_text(txt, encoding="utf-8")
    print(txt)


if __name__ == "__main__":
    main()
