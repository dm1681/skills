"""Measure a render against its reference, through the same camera.

Reports what is wrong, where, by how much and in which direction:
  outline   overlap (IoU), boundary distance as % of subject height, the worst places
  regions   the same numbers inside named boxes, so a torso cannot hide a wrong hand
  edges     interior edges of the reference against edges of the clay render
  face      the same detector on both images; proportions as signed differences
  colour    mean Lab inside the shared area (report only: lighting differs)
  parts     each named part against its own reference matte, also inside the outline (--part)
  change    better or worse than --prev; a change counts only when it keeps its sign in every --jitter camera
"""
import argparse
import hashlib

from scipy.ndimage import distance_transform_edt
from scipy.spatial import cKDTree
import icc
from util import *

RATIOS = {  # name: (pair, pair) measured on MediaPipe points; four numbers mean the average of the two sides
    "face width / face height": ((234, 454), (10, 152)),
    "jaw width / face width": ((172, 397), (234, 454)),
    "chin width / jaw width": ((149, 378), (172, 397)),
    "eye width / eye span": ((33, 133, 362, 263), (33, 263)),
    "eye gap / eye span": ((133, 362), (33, 263)),
    "eye opening / eye width": ((159, 145, 386, 374), (33, 133, 362, 263)),
    "brow height / eye span": ((105, 159, 334, 386), (33, 263)),
    "nose width / eye span": ((98, 327), (33, 263)),
    "nose length / face height": ((168, 2), (10, 152)),
    "upper lip length / face height": ((2, 0), (10, 152)),
    "mouth width / eye span": ((61, 291), (33, 263)),
    "lip height / mouth width": ((0, 17), (61, 291)),
    "chin height / face height": ((17, 152), (10, 152)),
    "eye line height / face height": ((168, 152), (10, 152)),
}
PARTS = {"jaw": [234, 93, 132, 58, 172, 136, 150, 149, 176, 148, 152, 377, 400, 378, 379, 365, 397, 288, 361, 323, 454],
         "right brow": [70, 63, 105, 66, 107], "left brow": [336, 296, 334, 293, 300],  # the subject's own sides
         "right eye": [33, 160, 158, 133, 153, 144, 159, 145], "left eye": [362, 385, 387, 263, 373, 380, 386, 374],
         "nose": [168, 6, 197, 195, 5, 4, 1, 2, 98, 327, 48, 278], "mouth": [61, 40, 37, 0, 267, 270, 291, 321, 314, 17, 84, 91, 13, 14]}


def boundary(m):
    c = cv2.findContours(m.astype(np.uint8), cv2.RETR_LIST, cv2.CHAIN_APPROX_NONE)[0]
    p = np.concatenate([q[:, 0] for q in c]) if c else np.zeros((0, 2), int)
    h, w = m.shape
    return p[(p[:, 0] > 1) & (p[:, 1] > 1) & (p[:, 0] < w - 2) & (p[:, 1] < h - 2)]  # the frame is not an outline


def outline(R, M, mm=None, keep=None, places=True):
    """Overlap and boundary distances; signed so + means the model sticks out too far.

    keep: False where the reference is unknown. The edge that this mask cuts is no outline of either, so contours come from
    the whole silhouettes; near the mask a distance counts only as far as the mask, behind which the true edge may lie."""
    keep = np.ones(R.shape, bool) if keep is None else keep
    R0, M0, R, M = R, M, R & keep, M & keep
    inter, uni = (R & M).sum(), (R | M).sum()
    H = np.ptp(np.where(R.any(1))[0]) + 1
    a, b, ca, cb = boundary(R0), boundary(M0), np.inf, np.inf
    a0, b0 = a, b
    if not keep.all():
        to = distance_transform_edt(keep)
        a, b = (p[to[p[:, 1], p[:, 0]] > 2] for p in (a, b))
        ca, cb = (to[p[:, 1], p[:, 0]] - 1 for p in (a, b))  # the last visible pixel may be the true edge
    if not keep.all() and not len(a) and R0.any():  # too big and right would score the same
        return {"outline": "not measurable: the mask hides every edge of the reference. Leave known background round it visible"}, []
    if not len(a) or not len(b):
        return {"iou": round(float(inter / uni), 4), "boundary": "not measurable: a mask fills or misses this area"}, []
    d = np.r_[np.minimum(cKDTree(a0).query(b)[0], cb), np.minimum(cKDTree(b0).query(a)[0], ca)]  # outline to outline: a shift of one pixel counts as one
    out = {"iou": round(float(inter / uni), 4), "boundary_mean_pct": round(100 * float(d.mean()) / H, 3), "boundary_p95_pct": round(100 * float(np.percentile(d, 95)) / H, 3)}
    worst = []
    if not places:
        return out, worst
    for X, side in ((M & ~R, "too big"), (R & ~M, "too small")):  # apart: a shifted strap is one of each, side by side
        if not X.any():
            continue
        (y0, y1), (x0, x1) = ((max(q[0] - 1, 0), q[-1] + 2) for q in (np.where(X.any(1))[0], np.where(X.any(0))[0]))
        X = X[y0:y1, x0:x1]  # a phone photo is large, and what differs is not
        n, lb, st, ce = cv2.connectedComponentsWithStats(X.astype(np.uint8))
        depth = distance_transform_edt(X.repeat(2, 0).repeat(2, 1))[::2, ::2]  # at twice the size, the greatest depth of a strip is its width
        for i in range(1, n):
            if st[i, 4] < 12:
                continue
            x, y, w, h, ar = st[i]
            own = depth[y:y + h, x:x + w] * (lb[y:y + h, x:x + w] == i)
            t = float(own.max())
            yy, xx = np.unravel_index(own.argmax(), (h, w))
            e = {"at": [int(x0 + x + xx), int(y0 + y + yy)], "model_is": side, "by_px": round(t, 1), "area_px": int(ar)}
            if mm:
                e["by_mm"] = round(t * mm, 1)
            worst.append(e)
    worst.sort(key=lambda e: -e["by_px"])
    return out, worst[:8]


def edge_map(im, m):
    g = cv2.GaussianBlur(cv2.cvtColor(im, cv2.COLOR_BGR2GRAY), (0, 0), 1.2)
    v = g[m]
    hi = max(25., 1.1 * float(np.std(v))) if len(v) else 60
    e = cv2.Canny(g, hi * .5, hi, L2gradient=True) > 0
    return e & cv2.erode(m.astype(np.uint8), np.ones((9, 9))).astype(bool)


def chamfer(A, B):
    if A.sum() < 20 or B.sum() < 20:
        return None
    return float(distance_transform_edt(~B)[A].mean()), float(distance_transform_edt(~A)[B].mean())


def align(P, Q, ok):
    """Similarity transform taking P onto Q, from the points marked ok."""
    p, q = P[ok].mean(0), Q[ok].mean(0)
    a, b = P[ok] - p, Q[ok] - q
    z = (a[:, 0] + 1j * a[:, 1]).conj() @ (b[:, 0] + 1j * b[:, 1]) / (np.abs(a[:, 0] + 1j * a[:, 1]) ** 2).sum()
    R = np.array([[z.real, -z.imag], [z.imag, z.real]])
    return (P - p) @ R.T + q


def face(ref, ren, keep):
    A, B = landmarks(ref), landmarks(ren)
    if A is None or B is None:
        return {"found": {"reference": A is not None, "render": B is not None}, "note": "profiles, strong stylisation and faces of few pixels defeat the detector; use outline and regions there"}, None
    q = np.clip(A, 0, [keep.shape[1] - 1, keep.shape[0] - 1]).astype(int)
    ok = keep[q[:, 1], q[:, 0]]
    if ok.sum() < 60:
        return {"found": {"reference": True, "render": True}, "note": "the ignore mask hides nearly the whole face"}, None
    span = np.linalg.norm(A[33] - A[263])
    d = np.linalg.norm(B - A, axis=1) / span * 100
    Bs = align(B, A, ok)
    ds = np.linalg.norm(Bs - A, axis=1) / span * 100
    L = lambda P, ij: np.mean([np.linalg.norm(P[i] - P[j]) for i, j in zip(ij[::2], ij[1::2])])
    ra = [{"ratio": k, "reference": round(float(L(A, n) / L(A, m)), 3), "model": round(float(L(B, n) / L(B, m)), 3), "model_is_pct": round(float((L(B, n) / L(B, m)) / (L(A, n) / L(A, m)) - 1) * 100, 1)} for k, (n, m) in RATIOS.items() if ok[[*n, *m]].all()]
    ra.sort(key=lambda r: -abs(r["model_is_pct"]))
    return {"eye_span_px": round(float(span), 1), "in_place_pct_of_eye_span": round(float(np.median(d[ok])), 2), "shape_only_pct_of_eye_span": round(float(np.median(ds[ok])), 2),
            "by_feature_pct": {k: round(float(ds[v][ok[v]].mean()), 2) for k, v in PARTS.items() if ok[v].mean() > .5}, "largest_ratio_gaps": ra[:6], **({"points_under_ignore": int((~ok).sum())} if not ok.all() else {}),
            "caution": "the detector smooths faces towards an average: agreement here is necessary, not proof of likeness"}, (A[ok], B[ok])


def score_set(R, M, refc, renc, want_face, keep):
    s = {k: v for k, v in outline(R, M, None, keep, False)[0].items() if isinstance(v, float)}
    if want_face:
        s["face"] = face(refc, renc, keep)[0].get("shape_only_pct_of_eye_span")
    return s


def manifest(p):
    f = Path(p).parent / "cameras.json"
    return json.loads(f.read_text(encoding="utf-8")) if f.is_file() else {}


def taken_of(p):
    """Which model in which pose a render shows, and what was hidden, as shots noted it."""
    r = manifest(p).get("files", {}).get(Path(p).name)
    if not r or not {"sha256", "pose", "hide"} <= set(r) or not r.get("camera"):  # the folder's own list of cameras may be younger than the picture
        return None
    return r["sha256"], r["pose"] or "rest", ",".join(sorted(filter(None, r["hide"].split(",")))), [Path(p).stem.split("__")[-1] + " " + r["light"], r["stage"]] if r.get("light") and "stage" in r else None


def same_light(x, y):
    """Lamps stand four radii away: a centre or radius that moved by a twentieth of one changes the light by some 2%, which no score notices."""
    if not x or not y or len(x) != len(y) or None in x or None in y:
        return False
    return all(a[0] == b[0] and (a[1] is None) == (b[1] is None) and (a[1] is None or np.abs(np.subtract(a[1], b[1])).max() <= .05 * a[1][3]) for a, b in zip(x, y))


def seen_by(p):
    """The camera that shots wrote beside a render, as numbers to compare."""
    return eye_of(manifest(p).get("files", {}).get(Path(p).name, {}).get("camera"))


def eye_of(c):
    return [float(x) for x in np.r_[c["f"] if c.get("f") else 0, c.get("ortho_px_per_m") or 0, np.ravel(c["R"]), c["t"], c.get("pp") or [x / 2 for x in c["size"]], c["size"]]] if c else None


def same_eye(p, q):
    return len(p) == len(q) and np.abs(np.subtract(p, q)).max() <= 1e-6


def part_masks(render, shape):
    """Every part's own pixels in a `parts` render."""
    I, names = imread(render), manifest(render).get("files", {}).get(Path(render).name, {}).get("colours") or json.loads((Path(render).parent / "parts.json").read_text(encoding="utf-8"))
    if I.shape[:2] != shape:
        fail(f"{render} has another size than the render")
    return {n: (np.abs(I[..., :3].astype(int) - np.array(c)[::-1]).max(2) < 3) & (I[..., 3] > 127 if I.shape[2] == 4 else True) for n, c in names.items()}


def digest(*files):
    h = hashlib.sha256()
    for f in files:
        h.update(Path(f).read_bytes() if f else b"-")
    return h.hexdigest()[:16]


a = argparse.ArgumentParser(prog="compare", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
a.add_argument("--ref", required=True)
a.add_argument("--matte", help="reference matte; not needed when --ref has alpha")
a.add_argument("--render", required=True, help="transparent-background render through the reference camera (studio or flat)")
a.add_argument("--clay", help="clay render of the same shot, for interior edges")
a.add_argument("--jitter", nargs="*", default=[], help="the _plus and _minus renders of the same shot")
a.add_argument("--regions", help='JSON {"left hand": [x0,y0,x1,y1], ...} in reference pixels')
a.add_argument("--part", action="append", default=[], metavar="NAME=MATTE", help="reference matte of one visible part; needs --parts-render")
a.add_argument("--parts-render", help="the `parts` look of the same shot; its parts.json lies beside it")
a.add_argument("--ignore", help="image, white where the reference should not count (occluder, unmodelled hair)")
a.add_argument("--cameras", help="cameras.json, to convert pixels to mm: in perspective at the model's median depth, so roughly for what is nearer or farther")
a.add_argument("--camera", help="its name there; default: ref")
a.add_argument("--distance", type=float, help="metres from camera to subject, when the cameras file has no subject_m (shots writes it)")
a.add_argument("--face", action="store_true")
a.add_argument("--prev", help="an earlier compare JSON: report what changed, against the noise")
a.add_argument("--out", required=True, help="folder for report.json and overlay images")
a = a.parse_args()
if icc.refuse(a.ref):
    fail(icc.refuse(a.ref))
ref, ren = imread(a.ref), imread(a.render)
h, w = ref.shape[:2]
if ren.shape[2] != 4:
    fail("--render needs a transparent background (shots writes one)")
if ren.shape[:2] != (h, w):
    fail(f"render is {ren.shape[1]}x{ren.shape[0]}, reference is {w}x{h}: render through the reference camera")
if a.matte:
    R = read_mask(a.matte)
elif ref.shape[2] == 4 and ref[..., 3].min() < 128:
    R = ref[..., 3] > 127
else:
    fail("give --matte (make one with `matte`), or a reference with alpha")
M = ren[..., 3] > 127
if R.shape != M.shape:
    fail("matte and render sizes differ")
keep = np.ones((h, w), bool)
if a.ignore:
    keep = ~read_mask(a.ignore)
    if keep.shape != (h, w):
        fail("ignore mask and reference sizes differ")
R0, M0, R, M = R, M, R & keep, M & keep
if not R.any() or not M.any():
    fail("nothing to compare: the matte or the render is empty")
mm = None
if a.camera and a.cameras and a.camera not in load_cameras(a.cameras):
    fail(f"no camera {a.camera} in {a.cameras}")
a.camera = a.camera or "ref"
seen, given = manifest(a.render).get("files", {}).get(Path(a.render).name, {}).get("camera"), load_cameras(a.cameras).get(a.camera) if a.cameras else None
if a.cameras or seen and (seen.get("ortho_px_per_m") or a.distance or seen.get("subject_m")):
    c = seen or given or fail(f"no camera {a.camera} in {a.cameras}")  # the folder's list, or the camera named, may be another than took this picture
    if c.get("size") and list(c["size"]) != [w, h]:
        fail(f"{Path(a.render).name} is {w}x{h}, its camera is {c['size']}")
    mm = 1000 / c["ortho_px_per_m"] if c.get("ortho_px_per_m") else 1000 * (a.distance or c.get("subject_m") or fail("this camera has no subject_m: use the cameras.json that shots wrote, or give --distance")) / c["f"]
refc, renc = over(ref, 160), over(ren, 160)  # the same grey, or the face detector reads one face two ways
o, worst = outline(R0, M0, mm, keep)
yr, ym = np.where(R.any(1))[0], np.where(M.any(1))[0]
xr, xm = np.where(R.any(0))[0], np.where(M.any(0))[0]
frame = {"top": int(ym[0] - yr[0]), "bottom": int(ym[-1] - yr[-1]), "left": int(xm[0] - xr[0]), "right": int(xm[-1] - xr[-1])}
rep = {"outline": o, "extent_off_px": frame, "worst": worst}
if seen and given and not same_eye(eye_of(seen), eye_of(given)):
    rep["camera_note"] = f"{Path(a.render).name} was not taken through camera {a.camera!r} of {a.cameras}: millimetres are by the camera it was taken with"
if a.regions:
    rep["regions"] = {}
    for k, (x0, y0, x1, y1) in json.loads(Path(a.regions).read_text(encoding="utf-8")).items():
        r, m = R[y0:y1, x0:x1], M[y0:y1, x0:x1]
        cut = [x[y0:y1, x0:x1] for x in (R0, M0)]
        rep["regions"][k] = {"missing": True} if r.any() and not m.any() else outline(*cut, None, keep[y0:y1, x0:x1], False)[0] if r.any() else {"note": "empty in the reference"}
        if (r & m).sum() > 100:  # where a colour is off, and which way
            p, q = (np.median(cv2.cvtColor(np.float32(i[y0:y1, x0:x1]) / 255, cv2.COLOR_BGR2LAB)[r & m], 0) for i in (refc, renc))
            rep["regions"][k]["Lab_model_minus_reference"] = np.round(q - p, 1).tolist()
if a.clay:
    both, clay = R & M, over(imread(a.clay), 160)
    if clay.shape != renc.shape:
        fail(f"--clay is {clay.shape[1]}x{clay.shape[0]}, the render is {w}x{h}")
    D = np.hypot(np.ptp(yr), np.ptp(xr))
    A, B = edge_map(refc, both), edge_map(clay, both)
    q = chamfer(A, B)
    rep["edges"] = {"reference_edges_off_pct": round(100 * q[0] / D, 3), "model_edges_off_pct": round(100 * q[1] / D, 3), "note": "reference edges include print and shadow; read the overlay before acting"} if q else {"note": "too few interior edges to compare"}
    e = np.full((h, w, 3), 30, np.uint8)
    e[A], e[B] = (60, 60, 255), (255, 200, 0)
    e[A & B] = (255, 255, 255)
    imwrite(Path(a.out) / "edges.png", label(e, "red = reference only   blue = model only"))
pts = None
if a.face:
    rep["face"], pts = face(refc, renc, keep)
both = R & M
if both.sum() > 100:
    la, lb = (cv2.cvtColor(np.float32(i) / 255, cv2.COLOR_BGR2LAB)[both] for i in (refc, renc))
    rep["colour"] = {"reference_Lab": [round(float(x), 1) for x in la.mean(0)], "model_Lab": [round(float(x), 1) for x in lb.mean(0)], "mean_difference": round(float(np.linalg.norm(la.mean(0) - lb.mean(0))), 1)}
if a.part:
    if not a.parts_render:
        fail("--part needs --parts-render")
    names = part_masks(a.parts_render, R.shape)
    rep["parts"] = {}
    for x in a.part:
        n, _, f = x.partition("=")
        if n not in names:
            fail(f"--part {n}: no such object; have {sorted(names)}")
        T, m = read_mask(f), names[n]
        if T.shape != R.shape:
            fail(f"{f} is {T.shape[1]}x{T.shape[0]}, the reference is {w}x{h}")
        q, ws = outline(T, m, mm, keep) if (T & keep).any() else ({"missing": "in the reference"}, [])
        if (T & keep).any() and not (m & keep).any():  # sunk out of sight: an overlap of zero, which is a score
            q["missing"] = "in the render"
        rep["parts"][n] = {**q, "worst": ws[:3]}
        if (T & m & keep).sum() > 100:
            p, q = (np.median(cv2.cvtColor(np.float32(i) / 255, cv2.COLOR_BGR2LAB)[T & m & keep], 0) for i in (refc, renc))
            rep["parts"][n]["Lab_model_minus_reference"] = np.round(q - p, 1).tolist()


# the turned parts lie beside --parts-render, which may be another folder: the iris is masked with the cornea hidden
turned = [Path(a.parts_render).with_name(Path(p).name.split("__")[0] + "__parts.png") for p in a.jitter] if a.part else []
looks = {"picture": [a.render, *a.jitter], "parts": [a.parts_render, *[f for f in turned if f.is_file()]] if a.part else [], "clay": [a.clay] if a.clay else []}
shown = {str(p): taken_of(p) for ps in looks.values() for p in ps}
if len({x[:2] for x in shown.values() if x}) > 1 or any(len({shown[str(p)][2] for p in ps if shown[str(p)]}) > 1 for ps in looks.values()):
    fail("these renders show different models, poses or hidden objects, so one cannot speak for another: " + ", ".join(f"{Path(p).parent.name}/{Path(p).name}" for p in shown) + ". A studio picture made again leaves the old parts picture beside it: render all looks in one `shots` run")
eyes = [seen_by(p) for p in looks["picture"]]
for p, e in [*zip([a.parts_render, *turned] if a.part else [], eyes), *([(a.clay, eyes[0])] if a.clay else [])]:
    q = seen_by(p) if Path(p).is_file() else None
    if q and e and not same_eye(q, e):
        fail(f"{Path(p).parent.name}/{Path(p).name} was taken through another camera than the picture it belongs to: give both `shots` runs the same --cameras, the turned ones included")
if not all(manifest(p) for ps in looks.values() for p in ps):
    rep["warning"] = "no cameras.json beside some of these renders: nothing shows through which camera, or of which model, they were taken"
elif any(x is None for x in shown.values()):
    rep["warning"] = f"cameras.json does not say which model or pose these show, or through which camera, so --prev gives no verdict on them: {sorted(Path(p).name for p, x in shown.items() if x is None)}. Render them again with `shots`"
whole = {k: bool(ps) and all(shown[str(p)] and seen_by(p) is not None for p in ps) for k, ps in looks.items()}  # one picture without its record speaks for nothing
TURNED = []  # each part again in the turned views, for the noise of its own score
for f in turned:
    s, K = {}, part_masks(f, R.shape) if f.is_file() else {}
    for x in a.part:
        n, _, t = x.partition("=")
        T = read_mask(t)
        if n in K and (T & keep).any():
            s[n] = {k: v for k, v in outline(T, K[n], None, keep, False)[0].items() if k in ("iou", "boundary_mean_pct")}
    TURNED.append(s)
if len(a.jitter) > len({str(e) for e in eyes[1:]} - {str(eyes[0])}) and None not in eyes:
    fail("--jitter needs the _plus and _minus renders of this shot: two of the pictures were taken through the same camera")
rep["compared"] = {"cameras": eyes, "hidden": {k: shown[str(ps[0])][2] if whole[k] else None for k, ps in looks.items()}, "pose": shown[str(a.render)][1] if whole["picture"] else None, "light": [(shown[str(p)] or [None] * 4)[3] for p in looks["picture"]], "inputs": digest(a.ref, a.matte, a.ignore), "jitter": [score_set(R0, J[..., 3] > 127, refc, over(J, 160), a.face, keep) for J in map(imread, a.jitter)], "parts": {n: {"matte": digest(f), "now": {k: rep["parts"][n].get(k) for k in ("iou", "boundary_mean_pct")}, "jitter": [s.get(n, {}) for s in TURNED]} for n, _, f in (x.partition("=") for x in a.part)}}
if a.prev:
    P = json.loads(Path(a.prev).read_text(encoding="utf-8"))
    if P.get("compared", {}).get("inputs") != rep["compared"]["inputs"]:
        fail("--prev was measured against another reference, matte or ignore mask, so the two cannot be compared")
    now, old = {**o, "face": rep.get("face", {}).get("shape_only_pct_of_eye_span")}, {**P["outline"], "face": P.get("face", {}).get("shape_only_pct_of_eye_span")}
    was = P["compared"].get("cameras")
    moved = not was or len(was) != len(eyes) or any(x is None or y is None or len(x) != len(y) or np.abs(np.subtract(x, y)).max() > 1e-6 for x, y in zip(was, eyes))
    other = {k for k, x in rep["compared"]["hidden"].items() if x is None or x != P["compared"].get("hidden", {}).get(k)}
    new = {n for n, ok in (("pose", rep["compared"]["pose"] and rep["compared"]["pose"] == P["compared"].get("pose")), ("light", same_light(rep["compared"]["light"], P["compared"].get("light")))) if not ok}
    J0, J1 = ([dict(x) for x in r["compared"]["jitter"]] for r in (P, rep))
    rep["change"] = {}
    for n, p in rep["compared"]["parts"].items():  # a pocket that moved leaves the whole outline as it was
        q = P["compared"].get("parts", {}).get(n)
        if q and q["matte"] == p["matte"]:
            for k in p["now"]:
                now[f"{n}: {k}"], old[f"{n}: {k}"] = p["now"][k], q["now"][k]
                for J, r in ((J0, q), (J1, p)):
                    for x, y in zip(J, r["jitter"]):
                        x[f"{n}: {k}"] = y.get(k)
        else:
            rep["change"][n] = {"verdict": "UNMEASURED: the earlier report has no score of this part against the same matte"}
    for k in now:
        if not (isinstance(now[k], float) and isinstance(old.get(k), float)):
            continue
        sg, few = 1 if k.endswith("iou") else -1, .0005 if k == "iou" else .002 if k.endswith("iou") else .01
        g = [sg * (now[k] - old[k])] + [sg * (y[k] - x[k]) for x, y in zip(J0, J1) if x.get(k) is not None and y.get(k) is not None]
        v = "UNMEASURED: pass --jitter in both runs" if len(g) < 3 else "UNMEASURED: the cameras differ between the two runs; pass the first round's cameras.json to shots" if moved else "UNMEASURED: other objects were hidden in the two runs, or it is not known which; render the older model again with the same --hide" if ("parts" if ": " in k else "picture") in other else "UNMEASURED: the pose changed, or is not known, so this says nothing of the form: render the older model in the new pose as well. For the pose itself read gain_per_camera" if "pose" in new else "UNMEASURED: the light or the look changed, or is not known, and the face detector reads shading: render the older model in the new light as well" if k == "face" and "light" in new else "better" if min(g) > 0 and g[0] > few else "worse" if max(g) < 0 and g[0] < -few else "no change beyond noise"
        rep["change"][k] = {"was": old[k], "now": now[k], "verdict": v, "gain_per_camera": [round(x, 4) for x in g]}
v = (cv2.cvtColor(cv2.cvtColor(refc, cv2.COLOR_BGR2GRAY), cv2.COLOR_GRAY2BGR) * .6 + 60).astype(np.uint8)
v[M & ~R], v[R & ~M] = (255, 220, 0), (40, 40, 255)
for i, e in enumerate(worst[:5]):
    cv2.circle(v, tuple(e["at"]), max(8, w // 60), (0, 255, 255), max(1, w // 500))
    cv2.putText(v, str(i + 1), (e["at"][0] + w // 50, e["at"][1]), cv2.FONT_HERSHEY_SIMPLEX, w / 1100, (0, 255, 255), max(1, w // 600))
tiles = [label(refc, "reference"), label(renc, "model"), label(v, "cyan = model too big   red = model too small")]
if pts:
    f = refc.copy()
    for p, q in zip(*pts):
        cv2.line(f, tuple(int(x) for x in p), tuple(int(x) for x in q), (0, 0, 255), 1)
        cv2.circle(f, tuple(int(x) for x in p), 1, (0, 255, 0), -1)
    P = np.concatenate(pts)
    x0, y0 = np.maximum(P.min(0) - 20, 0).astype(int)
    x1, y1 = (P.max(0) + 20).astype(int)
    tiles.append(label(cv2.resize(f[y0:y1, x0:x1], None, fx=3, fy=3, interpolation=cv2.INTER_CUBIC), "green = reference, red line = to model"))
imwrite(Path(a.out) / "overlay.png", grid(tiles, len(tiles) if len(tiles) < 4 else 2, min(1000, max(h, w))))
rep = {"ok": True, **rep, "overlay": str(Path(a.out) / "overlay.png")}
(Path(a.out) / "report.json").write_text(json.dumps(rep, indent=1, default=str), encoding="utf-8")
done(rep)
