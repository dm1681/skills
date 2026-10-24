# /// script
# requires-python = ">=3.10"
# dependencies = ["mediapipe>=0.10.14", "numpy>=1.26", "pillow>=10"]
# ///
"""MediaPipe face landmarks (478 points, iris included) in pixel coordinates.

  lmk_detect.py renders CAMS.json OUT.json [--model TASK]
      every image named in CAMS.json ({key: {"image": PNG, ...}}) -> {key: [[x, y], ...]}
  lmk_detect.py image IMG OUT.json [--model TASK]
      one picture (reference art); small faces are searched in upscaled crops ->
      {"landmarks": [[x, y], ...], "box": [x0, y0, x1, y1]} in IMG's pixels, or {} when
      no face is found.

Runs in its own environment (mediapipe does not share one with open3d). The model is
read from --model, $FACE_LANDMARKER_TASK, or ~/.cache/character-measurement/mediapipe/
face_landmarker.task, and downloaded there when missing.
"""
import argparse
import json
import os
import urllib.request
from pathlib import Path

import numpy as np
from PIL import Image

URL = "https://storage.googleapis.com/mediapipe-models/face_landmarker/face_landmarker/float16/1/face_landmarker.task"


def model_path(explicit):
    p = Path(explicit or os.environ.get("FACE_LANDMARKER_TASK") or
             Path.home() / ".cache" / "character-measurement" / "mediapipe" / "face_landmarker.task")
    if not p.is_file():
        p.parent.mkdir(parents=True, exist_ok=True)
        print("downloading", URL, "->", p)
        urllib.request.urlretrieve(URL, p)
    return str(p)


def detector(task):
    from mediapipe.tasks import python as mpp
    from mediapipe.tasks.python import vision
    return vision.FaceLandmarker.create_from_options(vision.FaceLandmarkerOptions(
        base_options=mpp.BaseOptions(model_asset_path=task), num_faces=1))


def detect_rgb(det, rgb):
    import mediapipe as mp
    img = mp.Image(image_format=mp.ImageFormat.SRGB, data=np.ascontiguousarray(rgb))
    r = det.detect(img)
    if not r.face_landmarks:
        return None
    H, W = rgb.shape[:2]
    return np.array([[p.x * W, p.y * H] for p in r.face_landmarks[0]])


def flatten(im, bg=(128, 128, 128)):
    im = im.convert("RGBA")
    base = Image.new("RGBA", im.size, bg + (255,))
    return np.asarray(Image.alpha_composite(base, im).convert("RGB"))


def cmd_renders(a):
    det = detector(model_path(a.model))
    cams = json.load(open(a.cams))
    out = {}
    for k, v in cams.items():
        pts = detect_rgb(det, flatten(Image.open(v["image"]), (13, 13, 15)))
        if pts is None:
            print(k, "no face")
            continue
        out[k] = pts.tolist()
        print(k, len(pts))
    json.dump(out, open(a.out, "w"))


def cmd_image(a):
    det = detector(model_path(a.model))
    rgb = flatten(Image.open(a.img))
    H, W = rgb.shape[:2]
    pts = detect_rgb(det, rgb)
    box = [0, 0, W, H]
    if pts is None:
        # small faces (full-body art): upscaled crops over the upper part of the picture
        best = None
        for frac in (0.18, 0.26, 0.36):
            s = int(frac * min(W, H))
            for cy in np.arange(s / 2, 0.6 * H, s / 3):
                for cx in np.arange(s / 2, W - s / 2 + 1, s / 3):
                    x0, y0 = int(cx - s / 2), int(cy - s / 2)
                    crop = rgb[max(y0, 0):y0 + s, max(x0, 0):x0 + s]
                    if crop.shape[0] < s // 2 or crop.shape[1] < s // 2:
                        continue
                    up = np.asarray(Image.fromarray(crop).resize((768, 768), Image.LANCZOS))
                    p = detect_rgb(det, up)
                    if p is None:
                        continue
                    p = p * (crop.shape[1] / 768.0, crop.shape[0] / 768.0) + (max(x0, 0), max(y0, 0))
                    span = np.ptp(p[:, 0])
                    # prefer the crop where the face is largest relative to the crop and fully inside
                    inside = (p[:, 0].min() > max(x0, 0) + 2) and (p[:, 0].max() < max(x0, 0) + crop.shape[1] - 2) \
                        and (p[:, 1].min() > max(y0, 0) + 2) and (p[:, 1].max() < max(y0, 0) + crop.shape[0] - 2)
                    score = span / crop.shape[1] + (1.0 if inside else 0.0)
                    if best is None or score > best[0]:
                        best = (score, p, [max(x0, 0), max(y0, 0), max(x0, 0) + crop.shape[1], max(y0, 0) + crop.shape[0]])
            if best is not None and best[0] > 1.0:
                break
        if best is None:
            json.dump({}, open(a.out, "w"))
            print("no face found")
            return
        _, pts, box = best
    json.dump({"landmarks": pts.tolist(), "box": box}, open(a.out, "w"))
    print("face found, eye distance px %.1f" % np.linalg.norm(pts[468] - pts[473]))


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("renders")
    r.add_argument("cams")
    r.add_argument("out")
    r.add_argument("--model")
    i = sub.add_parser("image")
    i.add_argument("img")
    i.add_argument("out")
    i.add_argument("--model")
    a = ap.parse_args()
    {"renders": cmd_renders, "image": cmd_image}[a.cmd](a)


if __name__ == "__main__":
    main()
