# /// script
# requires-python = ">=3.10"
# dependencies = ["numpy>=1.24", "scipy>=1.10", "pillow>=10.1"]
# ///
"""Front and side silhouette masks of a target mesh, for the fit_body step.

  silhouette_target.py TARGET.glb OUT.npz --front-axis=+X [--px 400] [--preview OUT.png]

Projects the target orthographically onto the front (x-z) and side (y-z) planes of
the rig frame (facing -Y, Z up, the character's left at +X, feet on z = 0, lengths
in target heights) and rasterises it. fit_body.py rasterises the CC5 avatar with the
same grid and code, so the two masks compare pixel for pixel without any camera.
Write the front axis with '=' (Tripo API models face +X).

OUT.npz: front, side (bool masks, row 0 = top), px (pixel size in target heights),
x0 / y0 / z_top (grid origin), height_model_units, front_axis, source path.
Prints a JSON summary.
"""
import argparse
import json
import sys
from pathlib import Path

import numpy as np
from scipy import ndimage

sys.path.insert(0, str(Path(__file__).resolve().parent))
import cc5mesh as cm  # noqa: E402

FRONT_ROT = {"-Y": 0.0, "+X": -90.0, "-X": 90.0, "+Y": 180.0}
# grid in target heights; fit_body.py uses the same constants
GRID = {"x": (-0.75, 0.75), "y": (-0.55, 0.55), "z": (-0.03, 1.07)}


def rig_points(P_gltf, front_axis):
    """glTF (Y up) -> Z up, rotated to face -Y."""
    B = np.c_[P_gltf[:, 0], -P_gltf[:, 2], P_gltf[:, 1]]
    a = np.radians(FRONT_ROT[front_axis])
    R = np.array([[np.cos(a), -np.sin(a), 0], [np.sin(a), np.cos(a), 0], [0, 0, 1]])
    return B @ R.T


def surface_samples(V, F):
    """Vertices, face centroids and edge midpoints: dense enough to rasterise by splatting."""
    a, b, c = V[F[:, 0]], V[F[:, 1]], V[F[:, 2]]
    return np.concatenate([V, (a + b + c) / 3.0, (a + b) / 2.0, (b + c) / 2.0, (c + a) / 2.0])


def raster(S, px, axis, close=2):
    """Bool mask of points S (target heights, feet on z = 0) seen along `axis` ('y' = front view,
    'x' = side view); columns follow x (front) or y (side), row 0 is the top."""
    h_lo, h_hi = GRID["x"] if axis == "y" else GRID["y"]
    z_lo, z_hi = GRID["z"]
    W = int(round((h_hi - h_lo) / px))
    H = int(round((z_hi - z_lo) / px))
    u = S[:, 0] if axis == "y" else S[:, 1]
    col = np.floor((u - h_lo) / px).astype(np.int64)
    row = np.floor((z_hi - S[:, 2]) / px).astype(np.int64)
    ok = (col >= 0) & (col < W) & (row >= 0) & (row < H)
    m = np.zeros((H, W), bool)
    m[row[ok], col[ok]] = True
    if close:
        m = ndimage.binary_closing(m, iterations=close)
    return ndimage.binary_fill_holes(m)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("target")
    ap.add_argument("out")
    ap.add_argument("--front-axis", default="-Y", choices=tuple(FRONT_ROT))
    ap.add_argument("--px", type=float, default=400.0, help="pixels per target height (default 400)")
    ap.add_argument("--preview")
    a = ap.parse_args(argv)
    g = cm.Glb(a.target)
    V = rig_points(g.P, a.front_axis)
    z0, z1 = V[:, 2].min(), V[:, 2].max()
    h = z1 - z0
    Vn = (V - np.array([0.0, 0.0, z0])) / h
    Vn[:, 0] -= (Vn[:, 0].min() + Vn[:, 0].max()) / 2.0
    Vn[:, 1] -= (Vn[:, 1].min() + Vn[:, 1].max()) / 2.0
    S = surface_samples(Vn, g.F)
    px = 1.0 / a.px
    front, side = raster(S, px, "y", close=1), raster(S, px, "x", close=1)
    np.savez_compressed(a.out, front=front, side=side, px=px, grid=json.dumps(GRID), height_model_units=h,
                        front_axis=a.front_axis, source=str(Path(a.target).resolve()))
    info = {"out": str(Path(a.out).resolve()), "verts": int(len(g.P)), "faces": int(len(g.F)),
            "height_model_units": round(float(h), 4), "front_px": list(front.shape), "side_px": list(side.shape),
            "front_area": int(front.sum()), "side_area": int(side.sum())}
    if a.preview:
        from PIL import Image
        im = np.concatenate([front, np.zeros((front.shape[0], 8), bool), side], 1)
        Image.fromarray((im * 255).astype(np.uint8)).save(a.preview)
        info["preview"] = a.preview
    print(json.dumps(info, indent=1))


if __name__ == "__main__":
    main()
