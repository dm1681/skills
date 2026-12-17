"""Contact sheet: every image labelled with its file name, or with label=path.

With --ruler: one image, or its --crop, enlarged between rulers in pixels of the whole image. Read the position of a joint,
a circle or an outline there instead of guessing it; give the positions with --mark to see where they land.
"""
import argparse
from util import *

a = argparse.ArgumentParser(prog="sheet", description=__doc__)
a.add_argument("images", nargs="+", help="path or label=path")
a.add_argument("--out", required=True)
a.add_argument("--cols", type=int, default=4)
a.add_argument("--cell", type=int, default=480)
a.add_argument("--crop", help="x0,y0,x1,y1 in pixels, applied to every image")
a.add_argument("--ruler", action="store_true")
a.add_argument("--mark", action="append", default=[], metavar="X,Y", help="with --ruler: draw a cross here")
a = a.parse_args()
if a.ruler:
    if len(a.images) != 1:
        fail("--ruler takes one image")
    im = over(imread(a.images[0]), 110)
    h, w = im.shape[:2]
    x0, y0, x1, y1 = map(int, a.crop.split(",")) if a.crop else (0, 0, w, h)
    x0, y0, x1, y1 = max(x0, 0), max(y0, 0), min(x1, w), min(y1, h)
    if x0 >= x1 or y0 >= y1:
        fail(f"--crop lies outside the image, which is {w}x{h}")
    g, k = ruled(im, (x0, y0, x1, y1), Path(a.images[0]).name, lines=not a.mark)
    for i, m in enumerate(a.mark):
        u, q = (int((float(v) - o) * k) + 60 for v, o in zip(m.split(","), (x0, y0)))
        cv2.drawMarker(g, (u, q), (0, 255, 0), cv2.MARKER_CROSS, 18, 1, cv2.LINE_AA)
        cv2.putText(g, str(i + 1), (u + 8, q - 6), cv2.FONT_HERSHEY_SIMPLEX, .5, (0, 255, 255), 1, cv2.LINE_AA)
    imwrite(a.out, g)
    done({"ok": True, "out": a.out, "area": [x0, y0, x1, y1], "enlarged": round(k, 2)})
L = []
for x in a.images:
    n, eq, p = x.partition("=")
    p = p if eq else x
    im = over(imread(p), 110)
    if a.crop:
        x0, y0, x1, y1 = map(int, a.crop.split(","))
        im = im[y0:y1, x0:x1]
    L.append(label(fit_in(im, a.cell), n if eq else Path(p).stem))
imwrite(a.out, grid(L, min(a.cols, len(L)), a.cell))
done({"ok": True, "out": a.out, "images": len(L)})
