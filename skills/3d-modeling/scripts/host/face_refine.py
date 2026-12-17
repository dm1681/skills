"""Render the fitted face, see where every patch of skin would have to move to match the photo, refit, repeat.

  face-refine --basis basis.npz --views views.json --fit FITDIR --out DIR [--look look.json] [--rounds 4]
views.json and FITDIR (weights.json, cameras.json) are what `face-fit` read and wrote. A view may also name
  "ignore": "mask.png"     white where the photo shows something the model lacks: a beard, glasses, hair over the face, a hand
  "drop": ["mouth"]        as in face-fit: that region, and some skin round it, is left out here too
Points tell the solver about forty places; this uses thousands. Every round builds the person, renders the skin through the
solved cameras, and takes the dense optical flow from render to photo. Lightness is normalised locally first, so light and
skin tone need not match exactly, but shading is shape to this method: so each round first solves the light of every photo
(as `lights` does) and renders under it, and the points of face-fit stay in the solve as anchors. Give --look the person's
skin tone, brows and stubble. Views marked "held_out" in views.json only get their camera solved: their misfit says whether the shape improved or merely bent to the pictures.
Writes weights.json, cameras.json and flow_<view>.png: photo, render, and what is still off. The lowest misfit is not the best
face: in tests with known truth later rounds kept the misfit level while the shape drifted where no picture could see it. So
the result is the mean of the first two rounds that reach 65% of the gain, rendered and measured once more.
It moves only the face targets. It cannot add what the targets do not span, and it needs a start within a few percent
of the face height: run face-fit first, and correct its points. A round takes a minute or so; nearly all of the gain is in the first two.
"""
import argparse
import subprocess
from concurrent.futures import ThreadPoolExecutor

from scipy.optimize import lsq_linear
from face_fit import *

TALL = 900  # working height of the face crop in pixels


def m3d(*a):
    p = subprocess.run([sys.executable, str(Path(__file__).parent.parent / "m3d.py"), *map(str, a)], capture_output=True, text=True, encoding="utf-8", errors="replace")
    last = next((json.loads(q) for q in reversed(p.stdout.splitlines()) if q.startswith("{")), {"ok": False, "error": "no result"})
    if p.returncode:
        fail(f"{a[0]} failed: {last.get('error', last)}")
    return last


def crop_camera(c, uv, size):
    """The part of a camera's picture round the face, at a working size: (camera, x0, y0, x1, y1, scale)."""
    lo, hi = uv.min(0), uv.max(0)
    m = .12 * (hi - lo).max()
    x0, y0 = np.maximum(np.floor(lo - m), 0).astype(int)
    x1, y1 = np.minimum(np.ceil(hi + m), size).astype(int)
    if min(x1 - x0, y1 - y0) < 60:
        fail("the face is smaller than 60 px or outside the picture: refine from closer views")
    k = min(TALL / (y1 - y0), 1.5)
    w, h = int(round((x1 - x0) * k)), int(round((y1 - y0) * k))
    pp = c.get("pp") or [size[0] / 2, size[1] / 2]
    return {"size": [w, h], "f": c["f"] * k, "R": c["R"], "t": c["t"], "pp": [(pp[0] - x0) * k, (pp[1] - y0) * k]}, (x0, y0, x1, y1), k


def crop_photo(im, ignore, box, size, k):
    """The face cut from the photo at the working size, and which of its pixels hold nothing of what is masked."""
    x0, y0, x1, y1 = box
    im, how = im[y0:y1, x0:x1], cv2.INTER_AREA if k < 1 else cv2.INTER_CUBIC
    if ignore is None:
        return cv2.resize(im, size, interpolation=how), np.ones(size[::-1], bool)
    see, how = np.float32(~ignore[y0:y1, x0:x1].astype(bool)), cv2.INTER_AREA if k < 1 else cv2.INTER_LINEAR
    return cv2.resize((im * see[..., None]).astype(np.uint8), size, interpolation=how), cv2.resize(see, size, interpolation=how) > .999


def even(g, s, known):
    """Lightness with its local mean and contrast divided out, both taken from the known pixels alone."""
    g, k = cv2.cvtColor(g, cv2.COLOR_BGR2LAB)[..., 0].astype(np.float32), known.astype(np.float32)
    n = cv2.GaussianBlur(k, (0, 0), s) + 1e-4
    mu = cv2.GaussianBlur(g * k, (0, 0), s) / n
    return np.clip((g - mu) / (np.sqrt(cv2.GaussianBlur((g - mu) ** 2 * k, (0, 0), s) / n) + 15) * 48 + 128, 0, 255).astype(np.uint8)


def flow(a, b):
    d = cv2.DISOpticalFlow_create(cv2.DISOPTICAL_FLOW_PRESET_MEDIUM)
    d.setFinestScale(1)
    d.setPatchSize(12)
    d.setPatchStride(3)
    d.setVariationalRefinementIterations(8)
    f, g = d.calc(a, b, None), d.calc(b, a, None)
    h, w = a.shape
    y, x = np.mgrid[:h, :w].astype(np.float32)
    back = cv2.remap(g, x + f[..., 0], y + f[..., 1], cv2.INTER_LINEAR)
    return f, np.linalg.norm(f + back, axis=2)


def samples(photo, ren, skin, known, X, F, use, eyes, cam, pp, n, rng):
    """Surface points seen by this camera, where the photo has them, and how well each direction is pinned down."""
    h, w = skin.shape
    s = h / 38
    A, B = even(ren, s, known), even(photo, s, known)
    B[~known] = A[~known]  # beard, glasses or an open mouth must not pull at the skin beside them
    f, gap = flow(A, B)
    g = cv2.GaussianBlur(A, (0, 0), 1).astype(np.float32)
    gx, gy = cv2.Sobel(g, cv2.CV_32F, 1, 0) / 8, cv2.Sobel(g, cv2.CV_32F, 0, 1) / 8
    G = [cv2.GaussianBlur(q, (0, 0), 4) for q in (gx * gx, gx * gy, gy * gy)]
    uv, C = project(X, cam, pp)
    ids = np.zeros((h, w), np.int32)
    fr = (np.cross(X[F[:, 2]] - X[F[:, 0]], X[F[:, 3]] - X[F[:, 1]]) * (X[F].mean(1) + cam.R.T @ cam.t)).sum(1) < 0
    for i in np.argsort(-C[F][:, :, 2].mean(1)):  # far to near
        if (fr[i] or eyes[i]) and C[F[i], 2].min() > .05:
            cv2.fillConvexPoly(ids, np.round(uv[F[i]] * 16).astype(np.int32), int(i) + 1, shift=4)
    edge = cv2.erode(skin.astype(np.uint8), np.ones((5, 5), np.uint8))
    y, x = np.where((ids > 0) & (edge > 0) & (gap < 3))
    i = ids[y, x] - 1
    k = use[i]
    y, x, i = y[k], x[k], i[k]
    k = skin[np.clip(np.round(y + f[y, x, 1]).astype(int), 0, h - 1), np.clip(np.round(x + f[y, x, 0]).astype(int), 0, w - 1)]  # nor may it land in what is masked
    y, x, i = y[k], x[k], i[k]
    if len(y) < 200:
        return None
    k = rng.choice(len(y), min(n, len(y)), replace=False)
    y, x, i = y[k], x[k], i[k]
    P, q = np.stack([x, y], 1) + .5, uv[F[i]]

    def bary(t):
        a, b, c = (q[:, j] for j in t)
        cr = lambda u, v: u[:, 0] * v[:, 1] - u[:, 1] * v[:, 0]
        d = cr(b - a, c - a)
        d = np.where(np.abs(d) < 1e-9, 1e-9, d)
        u, v = cr(P - a, c - a) / d, cr(b - a, P - a) / d
        r = np.zeros((len(P), 4))
        r[:, t[0]], r[:, t[1]], r[:, t[2]] = 1 - u - v, u, v
        return r
    b1, b2 = bary((0, 1, 2)), bary((0, 2, 3))
    b = np.where((b1.min(1) >= b2.min(1))[:, None], b1, b2)
    ok = b.min(1) > -.3
    b = np.clip(b, 0, 1)
    b /= b.sum(1, keepdims=True)
    T = np.stack([np.stack([G[0][y, x], G[1][y, x]], 1), np.stack([G[1][y, x], G[2][y, x]], 1)], 1)
    e, U = np.linalg.eigh(T + np.eye(2) * 1e-9)
    M = np.einsum("nij,nj,nkj->nik", U, np.sqrt(e / (e + 6)), U) * np.sqrt(ok / (1 + gap[y, x] ** 2))[:, None, None]
    return {"F": F[i], "b": b, "to": P + f[y, x], "M": M, "off": np.linalg.norm(np.einsum("nij,nj->ni", M, f[y, x]), axis=1), "flow": f}


def solve(con, w, views, prior, M, sigma, home, iters=6, hub=2.5):
    """Bounded Gauss-Newton over one set of weights and the cameras; views with "held" set move only their camera."""
    nv, m = len(views), len(w)
    for _ in range(iters):
        X = con["V"] + np.tensordot(w, con["D"], 1)
        H, g = np.zeros((7 * nv + m,) * 2), np.zeros(7 * nv + m)
        for i, v in enumerate(views):
            s = v["s"]
            P = (X[s["F"]] * s["b"][:, :, None]).sum(1)
            uv, C = project(P, v["cam"], v["pp"])
            Jc, d = jac(P, v["cam"], C)
            v["z"] = C[:, 2].mean()
            r = np.einsum("nij,nj->ni", s["M"], uv - s["to"])
            t = 100 / (sigma * v["span"])  # pixels to standard deviations
            e = np.linalg.norm(r, axis=1) * t
            k = np.sqrt(np.where(e < hub, 1, hub / np.maximum(e, 1e-9)) * 400 / len(e)) * t
            J = np.zeros((len(P), 2, 7 * nv + m), np.float32)
            J[:, :, 7 * i:7 * i + 7] = np.einsum("nij,njk->nik", s["M"], Jc)
            if not v["held"]:
                dp = np.einsum("nc,mncd->nmd", s["b"], con["D"][:, s["F"]], optimize=True)
                J[:, :, 7 * nv:] = np.einsum("nij,njk,nmk->nim", s["M"], d @ v["cam"].R, dp, optimize=True)
            J, r = (J * k[:, None, None]).reshape(-1, 7 * nv + m).astype(float), (r * k[:, None]).ravel()
            H += J.T @ J
            g += J.T @ r
            # the flow alone barely sees the focal length: damp each step, and hold the sum of them to what was known of the lens
            H[7 * i + 6, 7 * i + 6] += 4 + 1 / v["fsig"] ** 2
            g[7 * i + 6] += (v["cam"].lf - np.log(v["f0"] * v["k"])) / v["fsig"] ** 2
            if not len(v["ai"]):
                continue
            P = (M["P0"] + np.tensordot(w, M["DP"], 1))[v["ai"]]
            uv, C = project(P, v["cam"], v["pp"])
            Jc, d = jac(P, v["cam"], C)
            Jc[:, :, 3:6] *= v["z"] / C[:, 2].mean()
            r = uv - v["at"]
            e = np.linalg.norm(r, axis=1) * v["aw"]
            k = np.sqrt(np.where(e < hub, 1, hub / np.maximum(e, 1e-9))) * v["aw"]
            J = np.zeros((len(P), 2, 7 * nv + m))
            J[:, :, 7 * i:7 * i + 7] = Jc
            if not v["held"]:
                J[:, :, 7 * nv:] = np.einsum("nij,mnj->nim", d @ v["cam"].R, M["DP"][:, v["ai"]])
            J, r = (J * k[:, None, None]).reshape(-1, 7 * nv + m), (r * k[:, None]).ravel()
            H += J.T @ J
            g += J.T @ r
        j = np.arange(7 * nv, 7 * nv + m)
        H[j, j] += 1 / prior ** 2
        g[j] += (w - home) / prior ** 2
        H += np.diag(np.diag(H)) * 1e-4 + np.eye(len(H)) * 1e-6
        U = np.linalg.cholesky(H).T
        x = lsq_linear(U, np.linalg.solve(U.T, -g), (np.r_[np.full(7 * nv, -np.inf), -w - 1e-9], np.r_[np.full(7 * nv, np.inf), 1 - w + 1e-9]), method="bvls", max_iter=300).x
        for i, v in enumerate(views):
            q = x[7 * i:7 * i + 7]
            v["cam"] = v["cam"].step(np.r_[q[:3], q[3:6] * v["z"], q[6]])
        w = np.clip(w + x[7 * nv:], 0, 1)
    return w


def refine_main():
    ap = argparse.ArgumentParser(prog="face-refine", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    for n in ("basis", "views", "fit", "out"):
        ap.add_argument("--" + n, required=True)
    ap.add_argument("--jobs", type=int, default=2, help="Blenders at once; 1 on a small GPU")
    ap.add_argument("--look", help="look.json for human create: skin tone, brows and lashes near the photo's help the flow")
    ap.add_argument("--sigma", type=float, default=.5, help="trust in the flow: its expected error in %% of the eye span; lower trusts it more")
    ap.add_argument("--rounds", type=int, default=4)
    ap.add_argument("--prior", type=float, default=.1, help="how far weights may stray from those of --fit")
    ap.add_argument("--samples", type=int, default=3000, help="surface points per view")
    ap.add_argument("--asym", action="store_true", help="let left and right differ; needs views of both sides")
    a = ap.parse_args()
    B, out, base = dict(np.load(a.basis)), Path(a.out), Path(a.views).parent
    W = json.loads((Path(a.fit) / "weights.json").read_text(encoding="utf-8"))["weights"]
    cams = load_cameras(Path(a.fit) / "cameras.json")
    ix = {str(n): i for i, n in enumerate(B["names"])}
    if set(W) - set(ix):
        fail(f"the basis lacks targets that the fit uses: {sorted(set(W) - set(ix))[:5]}; pass the same basis as face-fit")
    kept = {n: x for n, x in W.items() if n.split("/")[0] not in FACE}
    B["V"] = B["V"] + sum((x * B["D"][ix[n]] for n, x in kept.items()), np.zeros_like(B["V"]))
    M = prepare(B, a.asym)
    con = M["con"]
    w = np.array([np.mean([W.get(n, 0) for n in g]) for g in M["members"]])
    # eyeballs hide the sockets behind them: draw them into the visibility picture, but never sample them
    ev = np.unique(np.r_[B["vg_helper-l-eye"], B["vg_helper-r-eye"]])
    to = -np.ones(len(B["V"]), int)
    to[ev] = np.arange(len(ev)) + len(con["V"])
    E = to[B["F"]]
    E = E[(E >= 0).all(1)]
    con["V"], con["D"] = np.concatenate([con["V"], M["V"][ev] - M["eye"]]), np.concatenate([con["D"], M["D"][:, ev]], 1)
    F = con["F4"] = np.concatenate([con["F"], E])
    eyes = np.arange(len(F)) >= len(con["F"])
    use = np.r_[con["allow"][con["F"]].all(1), np.zeros(len(E), bool)]
    views = []
    for v in json.loads(Path(a.views).read_text(encoding="utf-8")):
        if icc.refuse(base / v["image"]):
            fail(icc.refuse(base / v["image"]))
        im = over(imread(base / v["image"]), 160)
        if v["name"] not in cams:
            fail(f"cameras.json of the fit has no {v['name']!r}")
        ig = None
        if v.get("ignore"):
            ig = read_mask(base / v["ignore"])
            if ig.shape != im.shape[:2]:
                fail(f"{v['name']}: ignore mask and image sizes differ")
        if any(q["name"] == v["name"] for q in views):
            fail(f"two views are called {v['name']!r}")
        if (odd := set(v.get("drop", [])) - set(FEATURES)):
            fail(f"{v['name']}: drop: {sorted(odd)} is not among {list(FEATURES)}")
        W0, H0 = (v.get("crop_of") or im.shape[1::-1])[:2]
        views.append({"name": v["name"], "im": im, "ignore": ig, "drop": v.get("drop", []), "held": bool(v.get("held_out")), "c": cams[v["name"]],
                      "f0": v.get("mm35", 85) * np.hypot(W0, H0) / np.hypot(36, 24), "fsig": v.get("mm35_sigma", .35)})
    tested = any(v["held"] for v in views)
    seen = Path(a.fit) / "fitted.json"
    seen = set(json.loads(seen.read_text(encoding="utf-8")).values()) if seen.is_file() else set()
    if (was := [v["name"] for v in json.loads(Path(a.views).read_text(encoding="utf-8")) if v.get("held_out") and sha(base / v["image"]) in seen]):
        fail(f"{was}: marked held out, but face-fit already fitted it, so it can judge nothing. Run face-fit again with this mark in views.json")
    if all(v["held"] for v in views):
        fail("every view is held out")
    drop = lambda w: -(M["V"][:NBODY] + np.tensordot(w, M["D"][:, :NBODY], 1))[:, 2].min()
    if not (Path(a.fit) / "points.json").is_file():
        fail("--fit must be a folder of face-fit: it holds no points.json")
    pts = json.loads((Path(a.fit) / "points.json").read_text(encoding="utf-8"))
    own = Path(a.fit) / "settings.json"
    own = json.loads(own.read_text(encoding="utf-8"))["point_sigma"] if own.is_file() else 1.
    hand = {v["name"]: {point_id(n): p for n, p in v.get("points", {}).items()} for v in json.loads(Path(a.views).read_text(encoding="utf-8"))}
    if not a.asym and any(abs(W.get(g[0], 0) - W.get(n, 0)) > 1e-3 for g in M["members"] for n in g[1:]):
        fail("this fit is asymmetric (face-fit --asym): pass --asym here too, or its left and right are averaged")
    L = json.loads(Path(a.look).read_text(encoding="utf-8")) if a.look else {}
    L["hair"] = {**(L.get("hair") or {}), "density": 0}  # the hair on the head would hide and shade the skin that is compared
    out.mkdir(parents=True, exist_ok=True)
    (out / "look_bald.json").write_text(json.dumps(L), encoding="utf-8")
    stubble = bool((L.get("skin") or {}).get("stubble"))  # thousands of hairs would riddle the skin mask
    log, past, picked, settled, home, rng = [], [], None, None, w.copy(), np.random.default_rng(0)

    def keep(w, pictures):
        (out / "weights.json").write_text(json.dumps({"weights": {n: round(float(x), 5) for g, x in zip(M["members"], w) for n in g if x > 5e-4} | kept}, indent=1), encoding="utf-8")
        (out / "cameras.json").write_text(json.dumps({"cameras": {v["name"]: v["c"] for v in views}}, indent=1), encoding="utf-8")
        for n, t in pictures.items():
            imwrite(out / f"flow_{n}.png", t)

    def moved():
        dz = drop(w)
        for v in views:
            c, cam, (x0, y0, _, _), k = v["c"], v["cam"], v["box"], v["k"]
            v["c"] = {**c, "f": float(np.exp(cam.lf) / k), "R": cam.R.tolist(), "t": (cam.t - cam.R @ (M["eye"] + [0, 0, dz])).tolist()}

    for r in range(a.rounds + 3):
        here = out / f"round{r}"
        here.mkdir(parents=True, exist_ok=True)
        WW = {n: round(float(x), 5) for g, x in zip(M["members"], w) for n in g if x > 5e-4} | kept
        (here / "weights.json").write_text(json.dumps({"weights": WW}, indent=1), encoding="utf-8")
        X, dz = con["V"] + np.tensordot(w, con["D"], 1), drop(w)
        shift = M["eye"] + [0, 0, dz]
        crops = {}
        for v in views:
            c = v["c"]
            R = np.array(c["R"])
            v["cam"] = Cam(R, np.array(c["t"]) + R @ shift, np.log(c["f"]))
            uv = project(X[:len(con["allow"])][con["allow"]], v["cam"], np.array(c.get("pp") or [x / 2 for x in c["size"]]))[0]
            crops[v["name"]], v["box"], v["k"] = crop_camera(c, uv, c["size"])
        (here / "crops.json").write_text(json.dumps({"cameras": crops}), encoding="utf-8")
        m3d("human", "create", here / "face.blend", "--basis", a.basis, "--weights", here / "weights.json", "--rig", "none", "--look", out / "look_bald.json")
        m3d("shots", here / "face.blend", "--out", here, "--cameras", here / "crops.json", "--looks", "parts", *(["--hide", "stubble"] if stubble else []))
        rgb = json.loads((here / "parts.json").read_text(encoding="utf-8"))["body"]
        now, tiles = {}, {}

        def lit(v):
            """The photo's face, the mask of skin both can see, and the model under the light solved from that skin."""
            c, (x0, y0, x1, y1), n = crops[v["name"]], v["box"], v["name"]
            size = tuple(c["size"])
            ph, known = crop_photo(v["im"], v["ignore"], v["box"], size, v["k"])
            ids = imread(here / f"{n}__parts.png")
            skin = (np.abs(ids[..., 2::-1].astype(int) - rgb).max(2) < 3) & (ids[..., 3] > 200)
            uv = project(M["P0"] + np.tensordot(w, M["DP"], 1), Cam(v["cam"].R, v["cam"].t, np.log(c["f"])), np.array(c["pp"]))[0]
            for d in set(v["drop"]) - {"outline"}:  # an open or smiling mouth moves the skin round it as well
                half = {"eyes": 16, "brows": 10}.get(d)  # left and right apart, or the bridge of the nose goes too
                for part in ([FEATURES[d][:half], FEATURES[d][half:]] if half else [FEATURES[d]]):
                    q = uv[list(part)]
                    q = cv2.convexHull(np.float32((q - q.mean(0)) * 1.6 + q.mean(0)))
                    no = np.zeros(skin.shape, np.uint8)
                    cv2.fillConvexPoly(no, np.round(q).astype(np.int32), 1)
                    known &= no == 0
            skin &= known
            imwrite(here / f"{n}_photo.png", ph)
            imwrite(here / f"{n}_skin.png", skin.astype(np.uint8) * 255)
            (here / f"{n}_crop.json").write_text(json.dumps({"cameras": {n: c}}), encoding="utf-8")
            q = m3d("lights", here / "face.blend", "--ref", here / f"{n}_photo.png", "--matte", here / f"{n}_skin.png", "--cameras", here / f"{n}_crop.json", "--camera", n, "--out", here / f"{n}_lights.json", "--samples", 24)
            m3d("shots", here / "face.blend", "--out", here / n, "--cameras", here / f"{n}_crop.json", "--looks", "studio", "--samples", 32, "--lights", here / f"{n}_lights.json")
            return ph, skin, known, q["error_of_255"]
        with ThreadPoolExecutor(a.jobs) as ex:
            got = list(ex.map(lit, views))
        for v, (ph, skin, known, dark) in zip(views, got):
            c, (x0, y0) = crops[v["name"]], v["box"][:2]
            ren = over(imread(here / v["name"] / f"{v['name']}__studio.png"), 160)
            cam = Cam(v["cam"].R, v["cam"].t, np.log(c["f"]))
            s = samples(ph, ren, skin, known, X, F, use, eyes, cam, np.array(c["pp"]), a.samples, rng)
            if s is None:
                fail(f"{v['name']}: hardly any skin in common between render and photo; check the fit's overlay.png first")
            v.update(s=s, cam=cam, pp=np.array(c["pp"]))
            span = np.exp(cam.lf) * np.linalg.norm(M["P0"][33] - M["P0"][263]) / (cam.R @ X[:100].T + cam.t[:, None])[2].mean()
            A = {**{NAMES[n]: (p, 3.) for n, p in pts.get(v["name"], {}).items()}, **{i: (p, own) for i, p in hand[v["name"]].items()}}
            lost = {i for d in set(v["drop"]) for i in FEATURES[d] if d != "outline" or i not in hand[v["name"]]}  # a chin that a hand marked stays, as in face-fit
            A = {i: q for i, q in A.items() if i not in lost}
            if v["ignore"] is not None:  # a masked place counts only where a hand marked it
                at = lambda p: v["ignore"][min(max(int(p[1]), 0), v["ignore"].shape[0] - 1), min(max(int(p[0]), 0), v["ignore"].shape[1] - 1)]
                A = {i: q for i, q in A.items() if i in hand[v["name"]] or not at(q[0])}
            v.update(span=span, ai=np.array(list(A), int), at=(np.array([p for p, _ in A.values()]).reshape(-1, 2) - [x0, y0]) * v["k"], aw=np.array([100 / (q * span) for _, q in A.values()]))
            now[v["name"]] = {"flow": [round(float(np.percentile(s["off"], q)) / span * 100, 2) for q in (50, 90)], "light_error_of_255": dark, "points_held": len(A)}
            vis = ren.copy()
            p = (project((X[s["F"]] * s["b"][:, :, None]).sum(1), cam, v["pp"])[0]).astype(int)
            for i in range(0, len(p), 6):
                d = s["to"][i] - p[i]
                cv2.line(vis, tuple(int(z) for z in p[i]), tuple(int(z) for z in p[i] + 4 * d), (0, 0, 255), 1)
            tiles[v["name"]] = np.hstack([label(ph, v["name"] + " photo"), label(ren, "render"), label(vis, "still off, x4")])
        fit = float(np.mean([now[v["name"]]["flow"][0] for v in views if not v["held"]]))
        test = [now[v["name"]]["flow"][0] for v in views if v["held"]]
        score = float(np.mean(test)) if test else fit
        log.append({"round": ("mean, cameras settled" if settled else "mean") if picked else r, "views (flow: median and p90, % of the eye span)": now})
        if picked:
            if settled is not None:  # the shape is the same; take the cameras that fit it better
                if score <= settled:
                    keep(w, tiles)
            elif score < past[0][0]:
                keep(w, tiles)
                settled = score
                frozen = [{**v, "held": True} for v in views]
                solve(con, w, frozen, a.prior, M, a.sigma, home=w)  # the shape stays: each camera settles on it
                for v, q in zip(views, frozen):
                    v["cam"] = q["cam"]
                moved()
                continue
            else:
                picked = picked[:1]
            break
        past.append((score, w.copy(), {v["name"]: v["c"] for v in views}, tiles))
        s = [q[0] for q in past]
        if r == a.rounds or r - int(np.argmin(s)) >= 2:
            picked = [i for i, x in enumerate(s) if x <= min(s) + .35 * (s[0] - min(s)) + 1e-9][:2]
            for v in views:
                v["c"] = past[picked[0]][2][v["name"]]
            w = past[picked[0]][1]
            keep(w, past[picked[0]][3])
            if len(picked) == 1:
                break
            w = np.mean([past[i][1] for i in picked], 0)
            continue
        w = solve(con, w, views, a.prior, M, a.sigma, home)
        moved()
    warn = []
    if not tested:
        warn.append("no held-out view: a falling misfit proves only that the model bends to these pictures")
    else:
        warn.append("the held-out views chose the round, so their misfit flatters it a little: judge the likeness on a picture used for neither")
    if picked[0] == 0:
        warn.append("no round beat the start: the look or the start is too far off, or the photos disagree")
    done({"ok": True, "from_rounds": picked, "saved": "shape and cameras of one round" if settled is None else "mean shape of these rounds, with its own cameras", "judged_by": "held-out views" if tested else "the fitted views", "rounds": log, "warnings": warn,
          "files": [str(out / n) for n in ("weights.json", "cameras.json", *[f"flow_{v['name']}.png" for v in views])], "next": "look at flow_*.png, then human create --weights and compare --face"})


if __name__ == "__main__":
    refine_main()
