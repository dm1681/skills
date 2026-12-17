"""Cut a subject from a fairly plain background, or test a matte made elsewhere.

For a busy photo, make the matte with a segmentation tool the project may use
and pass it with --check. For one part, or an area to ignore, mark its outline on a
`sheet --ruler` and pass the points: --polygons FILE, JSON [[[x, y], ...], ...] in image pixels. An outline inside another cuts a hole in it.
"""
import argparse
from util import *


def cut(im, box):
    b, (h, w) = im[..., :3], im.shape[:2]
    lab = cv2.cvtColor(b, cv2.COLOR_BGR2LAB).astype(np.float32)
    e = max(3, min(h, w) // 60)
    rim = np.zeros((h, w), bool)
    rim[:e] = rim[:, :e] = rim[:, -e:] = True  # not the bottom edge: it often cuts the subject
    # model the background as a smooth gradient fitted to the rim
    yy, xx = np.mgrid[0:h, 0:w] / max(h, w)
    G, L, i = np.stack([np.ones_like(xx), xx, yy], 2).reshape(-1, 3), lab.reshape(-1, 3), rim.ravel()
    med = np.median(L[i], 0)
    keep = i & (np.linalg.norm(L - med, axis=1) < 25)
    bg = (G @ np.linalg.lstsq(G[keep], L[keep], rcond=None)[0]).reshape(h, w, 3) if keep.sum() > 50 else np.broadcast_to(med, lab.shape)
    d = np.linalg.norm(lab - bg, axis=2)
    t = max(8., 4 * float(np.percentile(d[rim], 60)))
    g = np.full((h, w), cv2.GC_PR_BGD, np.uint8)
    g[d > t], g[d > 3 * t] = cv2.GC_PR_FGD, cv2.GC_FGD
    g[(d < t / 3) & rim] = cv2.GC_BGD
    if box:
        x0, y0, x1, y1 = map(int, box.split(","))
        out = np.ones((h, w), bool)
        out[y0:y1, x0:x1] = False
        g[out] = cv2.GC_BGD
    if ((g == 1) | (g == 3)).sum() < 50 or not ((g == 0) | (g == 2)).any():
        fail("no subject stands out from the background; supply a matte with --check")
    cv2.grabCut(b.copy(), g, None, np.zeros((1, 65)), np.zeros((1, 65)), 4, cv2.GC_INIT_WITH_MASK)
    m = (g == 1) | (g == 3)
    n, lb, s, _ = cv2.connectedComponentsWithStats(m.astype(np.uint8))
    if n < 2:
        fail("no subject stands out from the background; supply a matte with --check")
    m = np.isin(lb, [k for k in range(1, n) if s[k, 4] > .01 * s[1:, 4].max()])
    return m, float(np.percentile(d[rim], 90)) > 2 * t


a = argparse.ArgumentParser(prog="matte", description=__doc__)
a.add_argument("image")
a.add_argument("--out", help="required unless --check")
a.add_argument("--box", help="x0,y0,x1,y1 around the subject")
a.add_argument("--check", help="existing matte to test instead of making one")
a.add_argument("--polygons", help="outlines to fill, instead of cutting by colour")
a.add_argument("--overlay")
a = a.parse_args()
if not (a.out or a.check):
    fail("--out is required")
im, warn = imread(a.image), []
h, w = im.shape[:2]
if a.check:
    m, how = read_mask(a.check), "supplied"
elif a.polygons:
    m, how = np.zeros((h, w), np.uint8), "polygons"
    P = json.loads(Path(a.polygons).read_text(encoding="utf-8"))
    P = P.get("polygons", []) if isinstance(P, dict) else P
    P = [P] if P and not isinstance(P[0][0], list) else P  # one outline by itself
    if not P or any(len(p) < 3 or len(q) != 2 for p in P for q in p):
        fail("--polygons: expected [[[x, y], [x, y], [x, y], ...], ...]")
    cv2.fillPoly(m, [np.round(np.array(p, float)).astype(np.int32) for p in P], 1)
    m = m > 0
elif im.shape[2] == 4 and (im[..., 3] < 10).mean() > .02:
    m, how = im[..., 3] > 127, "image alpha"
else:
    (m, busy), how = cut(im, a.box), "grabcut"
    if busy:
        warn.append("the background is not plain; check the overlay closely")
if m.shape != (h, w):
    fail(f"matte is {m.shape[1]}x{m.shape[0]}, image is {w}x{h}")
f, n = float(m.mean()), cv2.connectedComponents(m.astype(np.uint8))[0] - 1
cuts = [k for k, v in {"top": m[0], "left": m[:, 0], "right": m[:, -1], "bottom": m[-1]}.items() if v.mean() > .01]
if not .005 < f < .95:
    warn.append(f"matte covers {f:.1%} of the image")
if cuts:
    warn.append(f"subject is cut off at: {', '.join(cuts)}; the outline there is the frame, not the subject")
if n > 5:
    warn.append(f"{n} separate pieces")
if a.out:
    imwrite(a.out, (m * 255).astype(np.uint8))
k = over(im).copy()
k[~m] = (k[~m] * .35).astype(np.uint8)
cv2.drawContours(k, cv2.findContours(m.astype(np.uint8), cv2.RETR_LIST, cv2.CHAIN_APPROX_NONE)[0], -1, (0, 255, 0), max(1, w // 700))
ov = a.overlay or str(Path(a.out or a.check).with_suffix("")) + "_overlay.jpg"
imwrite(ov, k)
done({"ok": True, "out": a.out, "overlay": ov, "method": how, "coverage": round(f, 4), "pieces": n, "cut_at": cuts, "warnings": warn,
      "next": "look at the overlay at full size: hair, fingers, the gap between arm and body"})
