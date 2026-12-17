"""Shared helpers for the scripts that run outside Blender."""
import argparse
import json
import os
import sys
from pathlib import Path

import cv2
import numpy as np

import icc


def _plain(x):
    return x.item() if isinstance(x, np.generic) else x.tolist() if isinstance(x, np.ndarray) else str(x)


def done(obj, code=None):
    print(json.dumps(obj, default=_plain))
    sys.stdout.flush()
    sys.exit(code if code is not None else 0 if obj.get("ok", True) else 1)


def fail(msg):
    done({"ok": False, "error": msg}, 2)


def _crash(t, e, tb):  # exit 1 means "found faults", so a crash may not use it
    import traceback
    traceback.print_exception(t, e, tb)
    print(json.dumps({"ok": False, "error": f"{t.__name__}: {e}", "where": [x.strip() for x in traceback.format_tb(tb)[-2:]]}), flush=True)
    sys.stderr.flush()
    os._exit(2)


sys.excepthook = _crash
argparse.ArgumentParser.error = lambda p, m: fail(f"{p.prog}: {m}; see {p.prog} --help")


def weighted(B, path):
    """The base in the shape of a weights file: {"weights"} from the face tools, {"params"} with __ for / from search."""
    import re
    W, names = json.loads(Path(path).read_text(encoding="utf-8")), {str(n): i for i, n in enumerate(B["names"])}
    V = B["V"].astype(float)
    for k, x in (W["weights"] if "weights" in W else {k.replace("__", "/"): x for k, x in W.get("params", W).items()}).items():
        if x < 0 and k.startswith("macro/"):
            fail(f"{k}: {x} is negative; take the opposite target instead")
        hit = [names[k]] if k in names else [i for n, i in names.items() if re.sub(r"/[lr]-", "/", n) == k]  # without l- or r-: both sides
        if not hit:
            fail(f"the basis has no target {k!r}: build it with --groups all; a slider from search needs weights() in its build script")
        for i in hit:
            V = V + x * B["D"][i]
    return V


def read_mask(p):
    """True where a mask is white, or, on a see-through layer, where it is opaque."""
    m = imread(p)
    return (m[..., 3] if m.shape[2] == 4 and m[..., 3].min() < 128 else m[..., :3].max(2)) > 127


def imread(p):
    """BGR or BGRA uint8. Photos get their EXIF rotation applied."""
    if not Path(p).is_file():
        fail(f"no such file: {p}")
    b = np.fromfile(str(p), np.uint8)
    im = cv2.imdecode(b, cv2.IMREAD_UNCHANGED)
    if im is None:
        fail(f"cannot read image: {p}")
    if im.dtype == np.uint16:
        im = (im / 257).astype(np.uint8)
    if im.ndim == 3 and im.shape[2] == 4:  # OpenCV turns a picture only when it drops the alpha
        return {2: lambda x: x[:, ::-1], 3: lambda x: x[::-1, ::-1], 4: lambda x: x[::-1], 5: lambda x: x.swapaxes(0, 1), 6: lambda x: np.rot90(x, -1),
                7: lambda x: np.rot90(x, 2).swapaxes(0, 1), 8: np.rot90}.get(icc.turn(p), lambda x: x)(im).copy()
    return cv2.imdecode(b, cv2.IMREAD_COLOR)


def imwrite(p, im):
    Path(p).parent.mkdir(parents=True, exist_ok=True)
    cv2.imencode(Path(p).suffix or ".png", im)[1].tofile(str(p))


def over(im, bg=128):
    """Composite BGRA onto a flat background."""
    if im.shape[2] == 3:
        return im
    a = im[..., 3:].astype(np.float32) / 255
    return (im[..., :3] * a + np.float32(bg) * (1 - a)).round().astype(np.uint8)


def label(im, s, color=(255, 255, 255)):
    h = max(.45, im.shape[1] / 900)
    im = im.copy()
    cv2.rectangle(im, (0, 0), (im.shape[1], int(30 * h)), (30, 30, 30), -1)
    cv2.putText(im, s, (6, int(21 * h)), cv2.FONT_HERSHEY_SIMPLEX, .62 * h, color, max(1, int(1.4 * h)), cv2.LINE_AA)
    return im


def fit_in(im, cell):
    k = min(cell / im.shape[0], cell / im.shape[1])
    return cv2.resize(im, None, fx=k, fy=k, interpolation=cv2.INTER_AREA if k < 1 else cv2.INTER_CUBIC)


def ruled(im, box, title="", width=1400, lines=True):
    """A part of the image, enlarged, between rulers in pixels of the whole image. Returns it and its scale."""
    x0, y0, x1, y1 = box
    k = width / (x1 - x0)
    if (y1 - y0) * k > 1100:
        k = 1100 / (y1 - y0)
    c = cv2.resize(im[y0:y1, x0:x1], None, fx=k, fy=k, interpolation=cv2.INTER_CUBIC if k > 1 else cv2.INTER_AREA)
    step = next((s for s in (1, 2, 5, 10, 20, 50, 100, 200, 500) if s * k >= 60), 1000)
    g = np.full((c.shape[0] + 60, width + 60, 3), 25, np.uint8)
    g[60:, 60:60 + c.shape[1]] = c
    for x in range(-(-x0 // step) * step, x1, step):
        u = int((x - x0) * k) + 60
        cv2.line(g, (u, 50), (u, g.shape[0] if lines else 60), (200, 200, 200), 1)
        cv2.putText(g, str(x), (u - 14, 44), cv2.FONT_HERSHEY_SIMPLEX, .45, (255, 255, 255), 1, cv2.LINE_AA)
    for y in range(-(-y0 // step) * step, y1, step):
        q = int((y - y0) * k) + 60
        cv2.line(g, (50, q), (g.shape[1] if lines else 60, q), (200, 200, 200), 1)
        cv2.putText(g, str(y), (4, q + 5), cv2.FONT_HERSHEY_SIMPLEX, .45, (255, 255, 255), 1, cv2.LINE_AA)
    cv2.putText(g, title, (70, 20), cv2.FONT_HERSHEY_SIMPLEX, .55, (120, 220, 255), 1, cv2.LINE_AA)
    return g, k


def grid(ims, cols, cell):
    r = []
    for i in ims:
        j, c = fit_in(i, cell), np.full((cell, cell, 3), 40, np.uint8)
        y, x = (cell - j.shape[0]) // 2, (cell - j.shape[1]) // 2
        c[y:y + j.shape[0], x:x + j.shape[1]] = j[:cell, :cell]
        r.append(c)
    r += [np.full((cell, cell, 3), 40, np.uint8)] * (-len(r) % cols)
    return np.vstack([np.hstack(r[k:k + cols]) for k in range(0, len(r), cols)])


def load_cameras(p):
    j = json.loads(Path(p).read_text(encoding="utf-8"))
    return j.get("cameras") or {"ref": j}


def save_camera(path, name, cam):
    p = Path(path)
    j = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
    j.setdefault("cameras", {})[name] = cam
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(j, indent=1), encoding="utf-8")


def sha(path):
    import hashlib
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


_det = None


def landmarks(bgr):
    """478 MediaPipe face points in pixels, or None when no face is found. The detector misses a face under an eighth
    of the picture, which is every face of a full figure, and is coarse a little above: so look again closer up."""
    h, w = bgr.shape[:2]

    def window(x0, y0, x1, y1, flip=False):
        x0, y0, x1, y1 = (int(np.clip(v, 0, m)) for v, m in ((x0, w), (y0, h), (x1, w), (y1, h)))
        P = detect(bgr[y0:y1, x0:x1][:, ::-1 if flip else 1]) if min(x1 - x0, y1 - y0) > 40 else None
        return None if P is None else ([x1 - 1, y0] + P * [-1, 1] if flip else P + [x0, y0])

    def closer(P):
        """The same face in a tighter crop. None unless it is seen there again, and in the mirror or closer still (near profiles): a pattern is not."""
        (x, y), s = (P.min(0) + P.max(0)) / 2, np.ptp(P, 0).max()
        for r in (1.1, .8):
            b, m = (window(x - r * s, y - r * s, x + r * s, y + r * s, f) for f in (False, True))
            if b is None or np.median(np.linalg.norm(P - b, axis=1)) > .08 * s:
                continue
            if m is not None and max(np.abs(b.min(0) - m.min(0)).max(), np.abs(b.max(0) - m.max(0)).max()) < .12 * s:
                return b
            c = window(x - .65 * s, y - .65 * s, x + .65 * s, y + .65 * s)
            if c is not None and np.median(np.linalg.norm(c - b, axis=1)) < .03 * s:
                return b

    P = detect(bgr)
    if P is not None:
        b = closer(P)
        P = P if b is not None and np.ptp(P, 0).max() > .3 * max(h, w) else b
    for k in (2, 4, 7) if P is None else ():
        s, hits = max(h, w) / k, []
        for y in np.arange(0, max(h - s / 2, 1), s / 2):
            for x in np.arange(0, max(w - s / 2, 1), s / 2):
                a = window(x, y, x + s, y + s)
                b = closer(a) if a is not None else None
                if b is not None:
                    hits.append(b)
        if hits:
            P = max(hits, key=lambda q: np.ptp(q, 0).max())
            break
    return P


def detect(bgr):
    global _det
    if _det is None:
        import mediapipe as mp
        from mediapipe.tasks import python as P
        from mediapipe.tasks.python import vision as v
        own = Path.home() / ".cache/3d-modeling/face_landmarker.task"
        have = [Path(os.environ.get("M3D_FACE_MODEL", "-")), own]
        p = next((q for q in have if q.is_file()), None)
        if p is None:
            fail("the face detector's model is not on this machine: run `m3d setup`, which says what it would download")
        o = v.FaceLandmarkerOptions(base_options=P.BaseOptions(model_asset_buffer=p.read_bytes()), num_faces=1, min_face_detection_confidence=.2)
        _det = (mp, v.FaceLandmarker.create_from_options(o))
    mp, d = _det
    im = np.ascontiguousarray(cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB))
    r = d.detect(mp.Image(image_format=mp.ImageFormat.SRGB, data=im))
    if not r.face_landmarks:
        return None
    return np.array([[q.x * im.shape[1], q.y * im.shape[0]] for q in r.face_landmarks[0]])
