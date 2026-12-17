"""Find the light of a reference photo, so that the model can be judged under the same light.

  lights MODEL --ref photo.png --cameras cameras.json --camera NAME --matte matte.png --out lights.json
Renders the model once per candidate light (24 directions and an even sky), then solves how strong each one was,
with a single tint for all of them. Afterwards `shots --lights lights.json` uses it for studio and beauty.

Run it once the shape fits, with plain plausible materials on the model. What it cannot tell apart: a tint in the light from
the same tint in every material, and a dark material from a weak light. So give one thing whose colour you know
(white ceramic, paper, the white of an eye) its true colour first, and never fit materials and light in the same step.
"""
import argparse, shutil, sys, tempfile
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
from common import *


def nnls(A, b, steps=4000):
    """Least squares with no negative lights, by coordinate descent."""
    G, c, x = A.T @ A, A.T @ b, np.zeros(A.shape[1])
    for _ in range(steps):
        old = x.copy()
        for i in range(len(x)):
            x[i] = max(0., x[i] + (c[i] - G[i] @ x) / G[i, i])
        if np.abs(x - old).max() < 1e-7 * max(x.max(), 1e-9):
            break
    return x


def main():
    ap = argparse.ArgumentParser(prog="lights", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("model")
    for k in ("ref", "cameras", "out"):
        ap.add_argument("--" + k, required=True)
    ap.add_argument("--camera", default="ref")
    ap.add_argument("--pose", help="pose.json of pose-fit, for the cameras that it solved")
    ap.add_argument("--matte", help="white where the model is; default: wherever the model renders")
    ap.add_argument("--px", type=int, default=200, help="working size")
    ap.add_argument("--samples", type=int, default=48)
    a = ap.parse_args(argv())
    if not load(a.model):
        raise SystemExit("nothing to render")
    if a.pose:
        pose_rig(json.loads(Path(a.pose).read_text(encoding="utf-8") if Path(a.pose).is_file() else a.pose))
    j = json.loads(Path(a.cameras).read_text(encoding="utf-8"))
    cam = (j.get("cameras") or {a.camera: j}).get(a.camera)
    if not cam:
        raise SystemExit(f"no camera {a.camera} in {a.cameras}")
    sc, k = bpy.context.scene, min(1., a.px / max(cam["size"]))
    size = [round(x * k) for x in cam["size"]]
    small = {**cam, "size": size, **({"f": cam["f"] * k} if cam.get("f") else {}), **({"pp": [x * k for x in cam["pp"]]} if cam.get("pp") else {}), **({"ortho_px_per_m": cam["ortho_px_per_m"] * k} if cam.get("ortho_px_per_m") else {})}
    set_camera(small)
    sc.render.engine = "CYCLES"
    gpu()
    sc.cycles.samples, sc.cycles.use_denoising, sc.cycles.seed, sc.render.film_transparent = a.samples, True, 0, True
    sc.cycles.transparent_max_bounces = 64
    sc.render.use_persistent_data, sc.render.use_compositing = True, False
    im = sc.render.image_settings
    im.file_format, im.color_mode, im.color_depth = "OPEN_EXR", "RGBA", "32"
    tmp = Path(tempfile.mkdtemp())

    def shot(i, rig):
        light_rig(rig)
        sc.render.filepath = str(tmp / f"{i}.exr")
        bpy.ops.render.render(write_still=True)
        x = bpy.data.images.load(sc.render.filepath)
        p = np.empty(len(x.pixels), np.float32)
        x.pixels.foreach_get(p)
        return p.reshape(size[1], size[0], 4)[::-1].astype(float)

    def picture(path, read=read_photo):  # 0..1, shrunk to the working size by averaging
        p = read(path)
        if [p.shape[1], p.shape[0]] != [round(x) for x in cam["size"]]:
            raise SystemExit(f"{path} is {p.shape[1]}x{p.shape[0]}, and camera {a.camera} is for {cam['size'][0]}x{cam['size'][1]}")
        p = p.astype(float) / (255 if p.dtype == np.uint8 else 1)
        ys, xs = (np.arange(n + 1) * p.shape[d] / n for d, n in ((0, size[1]), (1, size[0])))
        C = np.pad(p.cumsum(0).cumsum(1), ((1, 0), (1, 0), (0, 0)))
        ys, xs = ys.round().astype(int), xs.round().astype(int)
        return (C[ys[1:]][:, xs[1:]] - C[ys[:-1]][:, xs[1:]] - C[ys[1:]][:, xs[:-1]] + C[ys[:-1]][:, xs[:-1]]) / (np.diff(ys)[:, None, None] * np.diff(xs)[None, :, None])
    ref, q = picture(a.ref), picture(a.matte, read_png) if a.matte else None  # before the renders: a wrong file is told at once
    R = np.array(cam["R"])
    # directions in the camera's frame (right, up, towards the camera), so that the set suits any view
    D = [np.array([math.sin(math.radians(z)) * math.cos(math.radians(e)), math.sin(math.radians(e)), math.cos(math.radians(z)) * math.cos(math.radians(e))]) for e, n in ((-20, 4), (15, 8), (45, 8), (72, 4)) for z in 360 / n * np.arange(n) + (45 if n == 4 else 0)]
    W = [d[0] * R[0] - d[1] * R[1] - d[2] * R[2] for d in D]
    rigs = [{"env": [1, 1, 1], "suns": []}] + [{"env": [0, 0, 0], "suns": [{"dir": w.tolist(), "rgb": [1, 1, 1], "angle_deg": 12}]} for w in W]
    S = [shot(i, r) for i, r in enumerate(rigs)]
    m = S[0][..., 3] > .98
    if a.matte:
        m &= (q[..., 3] if q.shape[2] == 4 and q[..., 3].min() < .5 else q[..., :3].max(2)) > .98
    lin = np.where(ref[..., :3] <= .04045, ref[..., :3] / 12.92, ((ref[..., :3] + .055) / 1.055) ** 2.4)
    ok = m & (ref[..., :3].max(2) < .97)  # clipped highlights say only "at least this bright"
    if ok.sum() < 300:
        raise SystemExit("under 300 usable pixels: check the camera and the matte")
    A, b, tint = np.stack([s[ok][:, :3] for s in S], 2), lin[ok], np.ones(3)
    w = 1 / (b.mean(1) + .05)  # so that shadows count too
    ridge = 1e-3 * np.eye(len(S)) * np.sqrt((A ** 2).mean() * len(A) * 3)
    for _ in range(12):
        x = nnls(np.concatenate([(A * tint[None, :, None] * w[:, None, None]).reshape(-1, len(S)), ridge]), np.r_[(b * w[:, None]).ravel(), np.zeros(len(S))])
        y = A @ x
        tint = ((y * b) * w[:, None] ** 2).sum(0) / np.maximum(((y * w[:, None]) ** 2).sum(0), 1e-12)
        tint /= tint.mean()
    y, g = A @ x * tint, lambda v: np.where(v <= .0031308, v * 12.92, 1.055 * np.maximum(v, 1e-9) ** (1 / 2.4) - .055)
    err, flat = np.abs(g(np.clip(y, 0, 1)) - g(b)).mean(), np.abs(g(b) - np.median(g(b), 0)).mean()
    keep = [i for i in range(1, len(S)) if x[i] > .02 * x[1:].max()] if x[1:].max() > 0 else []
    rig = {"env": (x[0] * tint).round(5).tolist(), "suns": sorted([{"dir": np.round(W[i - 1], 4).tolist(), "rgb": (x[i] * tint).round(5).tolist(), "angle_deg": 12} for i in keep], key=lambda s: -sum(s["rgb"]))}
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    Path(a.out).write_text(json.dumps(rig, indent=1), encoding="utf-8")
    n = np.abs(tint - 1).max()
    shutil.rmtree(tmp, ignore_errors=True)
    result({"ok": True, "out": a.out, "suns": len(rig["suns"]), "main_from": rig["suns"][0]["dir"] if keep else None, "sky_share": round(float(x[0] * np.pi / max(x[0] * np.pi + x[1:].sum(), 1e-9)), 2), "tint": tint.round(3).tolist(),
            "error_of_255": round(255 * float(err), 1), "error_of_one_flat_colour": round(255 * float(flat), 1), "pixels": int(ok.sum()), **({"warnings": ["strong tint: check it against something whose true colour is known"]} if n > .35 else {}),
            "next": "shots --lights " + a.out})


guarded(main)
