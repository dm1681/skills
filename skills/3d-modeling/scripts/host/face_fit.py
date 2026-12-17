"""Solve the cameras and the MakeHuman face targets that explain one or more photos of one adult face.

  face-fit --basis basis.npz --views views.json --out DIR
views.json:
[{"name": "front", "image": "front.png",
  "points": {"nose tip": [412, 530]},     corrected or hand-placed points, in pixels of this image (they outweigh the detector)
  "drop": ["mouth"],                      detector features to ignore: hidden, or not neutral
  "ignore": "front_not_skin.png",         white = hair, glasses, hand, beard: the detector's points there are dropped, yours are kept
  "mm35": 85, "mm35_sigma": 0.35,         focal length guess and its log uncertainty; 0.03 when EXIF is trusted
  "crop_of": [4000, 3000, 1200, 400],     this image was cut out of a 4000x3000 photo at (1200, 400); mm35 is then the photo's
  "held_out": false}]                     true: never steers the fit (not for the only view): only its camera is solved, and its misfit tests the shape
--fixed WEIGHTS.json (or search's best.json) holds body weights already fitted; they are kept, and written into the result with the face.
Writes weights.json (for `human create --weights`), cameras.json (for shots and compare), overlay.png, and for
correcting points: points.json (in pixels of each image) and marks_<view>.png (enlarged features with pixel rulers).
`face-fit --point-names -` lists the names that `points` accepts.

Expect, on held-out synthetic heads (median surface error after alignment):
base 2.2 mm; detector alone 1.6 mm from one view or three; three views and about 40 corrected points 0.8 mm
(over 30 heads; the table in humans.md has four others, at 1.0).
`face-refine` afterwards: 0.7 mm from corrected points, 0.9 mm from the detector's.
The detector is the limit, so correcting points on zoomed crops beats tuning the solver.
"""
import argparse

import scipy.sparse as sp
from scipy.optimize import lsq_linear
from scipy.spatial.transform import Rotation as Ro
from util import *

NBODY = 13380
TRUST = 3.  # multiplies the detector's measured scatter
FACE = ("head", "forehead", "eyebrows", "eyes", "nose", "mouth", "ears", "chin", "cheek")
# subject's own left and right; the left of a front view is the subject's right
NAMES = {"right eye outer": 33, "right eye inner": 133, "right upper lid": 159, "right lower lid": 145, "left eye inner": 362, "left eye outer": 263, "left upper lid": 386, "left lower lid": 374,
         "right mouth corner": 61, "left mouth corner": 291, "upper lip top": 0, "lower lip bottom": 17, "upper lip inner": 13, "lower lip inner": 14, "right cupid peak": 37, "left cupid peak": 267,
         "nose tip": 4, "nose base": 2, "nose bridge": 168, "nose dorsum": 195, "right nostril wing": 48, "left nostril wing": 278, "right nostril base": 98, "left nostril base": 327,
         "chin": 152, "chin dimple": 199, "forehead top": 10, "forehead middle": 151,
         "right brow tail": 70, "right brow peak": 105, "right brow head": 107, "left brow head": 336, "left brow peak": 334, "left brow tail": 300,
         "right jaw angle": 172, "left jaw angle": 397, "right jaw": 150, "left jaw": 379, "right cheek side": 234, "left cheek side": 454, "right cheekbone": 116, "left cheekbone": 345}
FEATURES = {"mouth": [61, 146, 91, 181, 84, 17, 314, 405, 321, 375, 291, 185, 40, 39, 37, 0, 267, 269, 270, 409, 78, 95, 88, 178, 87, 14, 317, 402, 318, 324, 308, 191, 80, 81, 82, 13, 312, 311, 310, 415],
            "brows": [70, 63, 105, 66, 107, 46, 53, 52, 65, 55, 300, 293, 334, 296, 336, 276, 283, 282, 295, 285],
            "eyes": [33, 7, 163, 144, 145, 153, 154, 155, 133, 173, 157, 158, 159, 160, 161, 246, 263, 249, 390, 373, 374, 380, 381, 382, 362, 398, 384, 385, 386, 387, 388, 466],
            "nose": [1, 2, 4, 5, 6, 168, 195, 197, 48, 278, 98, 327, 64, 294, 115, 344],
            "outline": [10, 338, 297, 332, 284, 251, 389, 356, 454, 323, 361, 288, 397, 365, 379, 378, 400, 377, 152, 148, 176, 149, 150, 136, 172, 58, 132, 93, 234, 127, 162, 21, 54, 103, 67, 109]}


# ------------------------------------------------------------ camera

class Cam:
    __slots__ = ("R", "t", "lf")

    def __init__(s, R, t, lf):
        s.R, s.t, s.lf = R, t, lf

    def step(s, d):
        return Cam(Ro.from_rotvec(d[:3]).as_matrix() @ s.R, s.t + d[3:6], s.lf + d[6])


def project(X, c, pp):
    C = X @ c.R.T + c.t
    return np.exp(c.lf) * C[:, :2] / C[:, 2:] + pp, C


def skew(v):
    o = 0 * v[:, 0]
    return np.stack([np.stack([o, -v[:, 2], v[:, 1]], 1), np.stack([v[:, 2], o, -v[:, 0]], 1), np.stack([-v[:, 1], v[:, 0], o], 1)], 1)


def jac(X, c, C):
    """d(pixel)/d(rotation, translation in units of depth, log focal) and d(pixel)/d(camera point)."""
    f, z = np.exp(c.lf), C[:, 2]
    d = np.zeros((len(X), 2, 3))
    d[:, 0, 0] = d[:, 1, 1] = f / z
    d[:, :, 2] = -f * C[:, :2] / z[:, None] ** 2
    return np.concatenate([np.einsum("lij,ljk->lik", d, -skew(X @ c.R.T)), d * z.mean(), (f * C[:, :2] / z[:, None])[:, :, None]], 2), d


def init_cam(P, o, pp, f0):
    """Pose of the neutral face for a fixed focal length, from seven starting turns."""
    best = None
    for yaw in (-1.4, -.9, -.45, 0, .45, .9, 1.4):
        R = np.array([[1, 0, 0], [0, 0, -1], [0, 1, 0.]]) @ Ro.from_euler("z", yaw).as_matrix()
        Y = P @ R.T
        z = f0 * np.linalg.norm(Y[:, :2] - Y[:, :2].mean(0), axis=1).mean() / np.linalg.norm(o - o.mean(0), axis=1).mean()
        c = Cam(R, np.r_[(o.mean(0) - pp) * z / f0 - Y[:, :2].mean(0), z - Y[:, 2].mean()], np.log(f0))
        lam = 1e-2
        for _ in range(40):
            uv, C = project(P, c, pp)
            J, r = jac(P, c, C)[0][:, :, :6].reshape(-1, 6), (uv - o).ravel()
            A = J.T @ J
            s = -np.linalg.solve(A + lam * np.diag(np.diag(A)), J.T @ r)
            n = c.step(np.r_[s[:3], s[3:6] * C[:, 2].mean(), 0])
            if (P @ n.R.T + n.t)[:, 2].min() > .02 and np.sum((project(P, n, pp)[0] - o) ** 2) < r @ r:
                c, lam = n, max(lam / 5, 1e-9)
            else:
                lam *= 8
        e = np.sum((project(P, c, pp)[0] - o) ** 2)
        if best is None or e < best[0]:
            best = (e, c)
    return best[1]


def facing(c):
    """The camera's turn as if it were aimed at the face: one at the edge of a picture is seen from another side than the lens axis says."""
    d = c.t / np.linalg.norm(c.t)  # the eyes are the origin
    v = np.cross(d, [0, 0, 1])
    s = np.linalg.norm(v)
    return (Ro.from_rotvec(v / s * np.arctan2(s, d[2])).as_matrix() if s > 1e-9 else np.eye(3)) @ c.R


def turn(R):
    """Head yaw and pitch in radians (yaw > 0 shows the subject's left side) and roll in the picture."""
    f, u = R.T @ [0, 0, 1], R @ [0, 0, 1]
    return np.arctan2(-f[0], f[1]), np.arcsin(np.clip(-f[2], -1, 1)), np.arctan2(u[0], -u[1])


def point_id(n):
    i = int(n) if n.isdigit() else NAMES.get(n.lower())
    if i is None or i > 477:
        fail(f"unknown point {n!r}; run `face-fit --point-names -`")
    return i


def describe(cam, v):
    return {"mm35": round(float(np.exp(cam.lf)) * np.hypot(36, 24) / v["diag"], 1), "turn_deg": round(float(np.degrees(turn(facing(cam))[0])), 1)}


def verdict(q, noise=0):
    """The fitted head against the untouched base; a difference within the noise of the points decides nothing."""
    if noise and abs(q["base"] - q["fitted"]) <= noise:
        return "UNDECIDED: the difference to the untouched base is no larger than the error of your points; mark more of them"
    return "the fit helps from a view it never saw" if q["fitted"] < q["base"] else "NO BETTER THAN THE BASE from an unseen view: the fit is wrong, or the pictures disagree"


def terms(yaw, pitch):
    return np.array([1, yaw, yaw ** 2, yaw ** 3, pitch, yaw * pitch])


def detector_bias(z, R):
    """How far the detector lands from the mesh point it stands for at this head turn, and how much it scatters
    (% of the eye span). Measured on rendered MakeHuman heads, where the true positions are known."""
    y, p, r = turn(R)
    y, p = np.clip(y, -1.1, 1.1), np.clip(p, -.3, .3)
    e = z["bias"] @ terms(y, p)
    c, s = np.cos(r), np.sin(r)
    return e @ np.array([[c, s], [-s, c]]), np.sqrt(np.maximum(z["var"] @ [1, y * y], .25))


# ------------------------------------------------------------ surface

def limit_matrix(F, n):
    """S @ V = where Catmull-Clark subdivision puts the cage vertices: the smooth surface that a render shows."""
    r, c, d, val = [], [], [], np.zeros(n)
    np.add.at(val, F.ravel(), 1)
    for k in range(4):
        for j, w in ((1, 2.), (3, 2.), (2, 1.)):
            r.append(F[:, k])
            c.append(F[:, (k + j) % 4])
            d.append(np.full(len(F), w))
    M = sp.csr_matrix((np.concatenate(d), (np.concatenate(r), np.concatenate(c))), (n, n))
    val = np.maximum(val, 1)
    A = sp.diags(1 / (val * (val + 5))) @ (M + sp.diags(val ** 2))
    bad = np.abs(np.asarray(A.sum(1)).ravel() - 1) > 1e-6  # open borders stay where they are
    return (sp.diags((~bad).astype(float)) @ A + sp.diags(bad.astype(float))).tocsr()


# ------------------------------------------------------------ joint solve

def fit(P0, DP, views, prior, k=3., iters=60, w0=None):
    """Bounded Gauss-Newton over every camera and one set of weights in 0..1.

    P0 (l,3) neutral landmarks; DP (m,l,3) what each target does to them. Each view holds
    obs (l,2) with NaN where unseen, sig (l,) in % of the eye span, pp, f0, fsig.
    """
    nv, m = len(views), len(DP)
    for v in views:
        ok = np.isfinite(v["obs"][:, 0])
        c = init_cam(P0[ok], v["obs"][ok], v["pp"], v["f0"])
        span = np.exp(c.lf) * np.linalg.norm(P0[33] - P0[263]) / (P0 @ c.R.T + c.t)[:, 2].mean()
        v.update(cam=c, px=100 / span, w=np.where(ok, 100 / span / v["sig"], 0) * np.sqrt(478 / max(ok.sum(), 40)), o=np.where(ok[:, None], v["obs"], 0))
    cams, w = [v["cam"] for v in views], np.zeros(m) if w0 is None else w0.copy()

    def cost(cams, w):
        X, c = P0 + np.tensordot(w, DP, 1), np.sum((w / prior) ** 2)
        for cam, v in zip(cams, views):
            a = np.linalg.norm(project(X, cam, v["pp"])[0] - v["o"], axis=1) * v["w"]
            c += np.where(a < k, a * a, 2 * k * a - k * k).sum() + ((cam.lf - np.log(v["f0"])) / v["fsig"]) ** 2
        return c
    n, lam, c0 = 7 * nv + m, 1e-3, cost(cams, w)
    for it in range(iters):
        X, J, r, z = P0 + np.tensordot(w, DP, 1), [], [], []
        for i, (cam, v) in enumerate(zip(cams, views)):
            uv, C = project(X, cam, v["pp"])
            Jc, d = jac(X, cam, C)
            a = np.linalg.norm(uv - v["o"], axis=1) * v["w"]
            h = np.where(a < k, 1, np.sqrt(k / np.maximum(a, 1e-9))) * v["w"]
            G = np.zeros((len(X), 2, n))
            G[:, :, 7 * i:7 * i + 7], G[:, :, 7 * nv:] = Jc, np.einsum("lij,mlj->lim", d, DP @ cam.R.T)
            J.append((G * h[:, None, None]).reshape(-1, n))
            r.append(((uv - v["o"]) * h[:, None]).ravel())
            z.append(C[:, 2].mean())
        A = np.zeros((m + nv, n))
        A[:m, 7 * nv:] = np.eye(m) / prior
        A[range(m, m + nv), [7 * i + 6 for i in range(nv)]] = [1 / v["fsig"] for v in views]
        J.append(A)
        r.append(np.r_[w / prior, [(c.lf - np.log(v["f0"])) / v["fsig"] for c, v in zip(cams, views)]])
        J, r = np.concatenate(J), np.concatenate(r)
        H, g, better = J.T @ J, J.T @ r, False
        for _ in range(8):
            U = np.linalg.cholesky(H + lam * np.diag(np.diag(H) + 1e-9)).T
            s = lsq_linear(U, np.linalg.solve(U.T, -g), (np.r_[np.full(7 * nv, -np.inf), -w - 1e-12], np.r_[np.full(7 * nv, np.inf), 1 - w + 1e-12]), method="bvls", max_iter=400).x
            nc = [c.step(np.r_[s[7 * i:7 * i + 3], s[7 * i + 3:7 * i + 6] * z[i], s[7 * i + 6]]) for i, c in enumerate(cams)]
            nw = np.clip(w + s[7 * nv:], 0, 1)
            c1 = cost(nc, nw)
            if c1 < c0:
                better = True
                break
            lam *= 10
        if not better:
            break
        stop = c0 - c1 < 1e-5 * c0
        cams, w, c0, lam = nc, nw, c1, max(lam / 5, 1e-7)
        if stop:
            break
    return cams, w, it + 1


def prepare(B, asym=False):
    """Landmarks, deltas and the smooth face surface of a basis file. Left and right targets move together unless asym."""
    import re
    names, pair = [str(x) for x in B["names"]], {}
    for i, n in enumerate(names):
        if n.split("/")[0] not in FACE:
            continue  # stature, weight, sex, age and the body come from `--fixed`: a face must not change them
        pair.setdefault(n if asym else re.sub(r"/[lr]-", "/", n), []).append(i)
    D = np.stack([B["D"][v].astype(float).sum(0) for v in pair.values()])
    z = np.load(Path(__file__).parent.parent / "data" / "face_landmarks.npz")
    T, b, V = z["tri"], z["b"].astype(float), B["V"].astype(float)
    eye = V[np.r_[B["vg_helper-l-eye"], B["vg_helper-r-eye"]]].mean(0)
    use = np.where((np.arange(len(V)) < NBODY) & (V[:, 2] > eye[2] - .30))[0]
    to = -np.ones(len(V), int)
    to[use] = range(len(use))
    F = to[B["F"]]
    F = F[(F >= 0).all(1)]
    F = F[[len(set(q)) == 4 for q in F.tolist()]]
    S = limit_matrix(F, len(use))
    V3 = S @ (V[use] - eye)
    con = {"V": V3, "D": np.stack([S @ d[use] for d in D]), "F": F,
           "allow": (V3[:, 2] < .075) & (V3[:, 2] > -.135) & (V3[:, 1] < .055)}  # face only: not hair, neck or the back of the ears
    return {"names": list(pair), "members": [[names[i] for i in v] for v in pair.values()], "eye": eye, "P0": np.einsum("lk,lkd->ld", b, V[T]) - eye, "DP": np.einsum("lk,mlkd->mld", b, D[:, T]), "con": con, "e": z["e"], "z": {"bias": z["bias"].astype(float), "var": z["var"].astype(float)}, "V": V, "D": D}


def ruler(im, pts, title, width=1400):
    """The area round some points, enlarged, with rulers in pixels of the whole image: once clean, once marked."""
    p = np.array(list(pts.values()))
    pad = max(12, .18 * np.ptp(p, 0).max())
    x0, y0 = np.maximum(np.floor(p.min(0) - pad), 0).astype(int)
    x1, y1 = np.minimum(np.ceil(p.max(0) + pad), [im.shape[1], im.shape[0]]).astype(int)
    out = []
    for marked in (False, True):
        g, k = ruled(im, (x0, y0, x1, y1), title + (": points in use" if marked else ": read positions here, in image pixels"), width, not marked)
        if marked:
            for n, (x, y) in pts.items():
                u, q = int((x - x0) * k) + 60, int((y - y0) * k) + 60
                cv2.drawMarker(g, (u, q), (0, 255, 0), cv2.MARKER_CROSS, 16, 1, cv2.LINE_AA)
                cv2.putText(g, n, (min(u + 9, g.shape[1] - 170), q - 5), cv2.FONT_HERSHEY_SIMPLEX, .42, (0, 255, 255), 1, cv2.LINE_AA)
        out.append(g)
    return out


def main():
    ap = argparse.ArgumentParser(prog="face-fit", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--basis")
    ap.add_argument("--views")
    ap.add_argument("--out")
    ap.add_argument("--prior", type=float, default=.15, help="how far weights may stray from 0; raise towards 0.3 only with corrected points in 3+ views")
    ap.add_argument("--detector-bias", type=float, default=1., help="share of the detector's known bias that is taken off. It was measured on renders: when a fit to photographs looks wrong, try 0 and compare the two by `at_your_own_points` of a held-out view (10 or more marked by hand), which no correction touches; its other score is corrected the same way")
    ap.add_argument("--point-sigma", type=float, default=1., help="scatter of your own points, in %% of the eye span")
    ap.add_argument("--asym", action="store_true", help="let left and right differ; needs corrected points")
    ap.add_argument("--fixed", help="weights.json of the body fit: run again with it whenever the body changes, or the cameras go stale")
    ap.add_argument("--point-names", nargs="?", const="-")
    a = ap.parse_args()
    if a.point_names:
        done({"ok": True, "points": list(NAMES), "note": "left and right are the subject's own; a MediaPipe index as text also works", "features_for_drop": list(FEATURES)})
    if not (a.basis and a.views and a.out):
        fail("--basis, --views and --out are required")
    B, kept, lost = dict(np.load(a.basis)), {}, []
    if a.fixed:
        import re
        J = json.loads(Path(a.fixed).read_text(encoding="utf-8"))
        ix = {str(n): i for i, n in enumerate(B["names"])}
        J = J["weights"] if "weights" in J else {k.replace("__", "/"): x for k, x in J.get("params", J).items()}
        for k, x in J.items():
            if x < 0 and k.startswith("macro/"):
                fail(f"--fixed: {k} is negative; take the opposite target instead")
            hit = [k] if k in ix else [n for n in ix if re.sub(r"/[lr]-", "/", n) == k]
            if not hit:
                fail(f"--fixed: the basis has no target {k!r}; build it with --groups all; a slider from search needs weights() in its build script")
            if k.split("/")[0] not in FACE:
                kept.update({n: kept.get(n, 0) + x for n in hit})
            elif abs(x) > .01:
                lost.append(k)
        B["V"] = B["V"] + sum((x * B["D"][ix[n]] for n, x in kept.items()), np.zeros_like(B["V"]))
        free = np.array([str(n) not in kept for n in B["names"]])
        B["names"], B["D"] = B["names"][free], B["D"][free]
    M, base = prepare(B, a.asym), Path(a.views).parent
    J, views, warn, out = json.loads(Path(a.views).read_text(encoding="utf-8")), [], [], Path(a.out)
    if lost:
        warn.append(f"--fixed keeps the body only: {len(lost)} face sliders in it are fitted anew here, {', '.join(lost[:4])}{' ...' if len(lost) > 4 else ''}")
    e = 1 / np.maximum(M["e"], 1.)
    if len({v["name"] for v in J}) < len(J):
        fail("two views have the same name; their cameras would overwrite each other")
    for v in J:
        if icc.refuse(base / v["image"]):
            fail(icc.refuse(base / v["image"]))
        im = over(imread(base / v["image"]), 160)
        h, w = im.shape[:2]
        det = landmarks(im)
        obs, sig, mine = np.full((478, 2), np.nan), np.full(478, 1e3), np.zeros(478, bool)
        if det is not None:
            obs, sig = det.copy(), 3 * np.sqrt(e.mean() / e)  # points that map loosely onto the mesh count less
            for d in v.get("drop", []):
                if d not in FEATURES:
                    fail(f"drop: {d!r} is not one of {list(FEATURES)}")
                if d in ("mouth", "eyes"):  # the list holds the contours; what lies between and just outside them moves as well
                    for part in ([FEATURES[d]] if d == "mouth" else [FEATURES[d][:16], FEATURES[d][16:]]):
                        q = det[part]
                        q = cv2.convexHull(np.float32((q - q.mean(0)) * 1.2 + q.mean(0)))
                        obs[[cv2.pointPolygonTest(q, (float(x), float(y)), False) >= 0 for x, y in det]] = np.nan
                obs[FEATURES[d]] = np.nan
            if v.get("ignore"):  # what the detector guesses behind glasses, beard or hand is not evidence
                g = read_mask(base / v["ignore"])
                if g.shape != (h, w):
                    fail(f"{v['name']}: ignore mask and image sizes differ")
                q = np.clip(np.nan_to_num(obs), 0, [w - 1, h - 1]).astype(int)
                obs[g[q[:, 1], q[:, 0]]] = np.nan
        else:
            warn.append(f"{v['name']}: the detector found no face; only your points are used")
        for n, p in v.get("points", {}).items():
            i = point_id(n)
            obs[i], sig[i], mine[i] = p, a.point_sigma, True
        if np.isfinite(obs[:, 0]).sum() < 6:
            fail(f"{v['name']}: fewer than 6 points; place more by hand")
        W, H, x0, y0 = v.get("crop_of") or (w, h, 0, 0)
        views.append({"name": v["name"], "held": bool(v.get("held_out")), "im": im, "size": (w, h), "pp": np.array([W / 2 - x0, H / 2 - y0]), "diag": float(np.hypot(W, H)), "obs": obs, "sig": sig, "det": det, "mine": mine, "hand": len(v.get("points", {})),
                      "f0": v.get("mm35", 85) * np.hypot(W, H) / np.hypot(36, 24), "fsig": v.get("mm35_sigma", .35), "blind": "mm35" not in v, "sha": sha(base / v["image"])})
    held, views = [v for v in views if v["held"]], [v for v in views if not v["held"]]
    if (twice := [v["name"] for v in held if v["sha"] in {q["sha"] for q in views}]):
        fail(f"held out and fitted at once: {twice} are the same pictures as fitted ones, so they test nothing")
    if not views:
        fail("every view is held out; keep at least one to fit")
    cams, w, it = fit(M["P0"], M["DP"], views, a.prior)
    for _ in range(2):  # the detector's bias depends on the head turn, which is known now
        for v, cam in zip(views, cams):
            if v["det"] is not None:
                b, s = detector_bias(M["z"], facing(cam))
                k = np.isfinite(v["obs"][:, 0]) & ~v["mine"]
                v["obs"][k], v["sig"][k] = (v["det"] - a.detector_bias * b / v["px"])[k], s[k] * TRUST
        cams, w, it = fit(M["P0"], M["DP"], views, a.prior)
    none, test = np.zeros((0, 478, 3)), {}
    for v in held:  # shape frozen: solve this camera alone, for the fitted shape and for the untouched base
        P1, d, by_hand, o0, s0 = M["P0"] + np.tensordot(w, M["DP"], 1), {}, {}, v["obs"].copy(), v["sig"].copy()
        own = v["mine"] & np.isfinite(o0[:, 0])
        if 0 < own.sum() < 10:
            warn.append(f"{v['name']}: held out with {own.sum()} points of your own; its verdict rests on them from 10 up, all over the face")
        for tag, P in (("fitted", P1), ("base", M["P0"])):
            if own.sum() >= 10:  # camera and score from the points that a hand placed, so that no setting of the detector moves them
                z = {**v, "obs": np.where(own[:, None], o0, np.nan), "sig": s0.copy()}
                ch = fit(P, none, [z], a.prior)[0][0]
                at = project(P, ch, v["pp"])[0]
                if tag == "fitted":
                    c_own, px_own = ch, z["px"]
                by_hand[tag], px0 = float(np.median(np.linalg.norm(at - o0, axis=1)[own])), z["px"]
            q = {**v, "obs": o0.copy(), "sig": s0.copy()}
            c = fit(P, none, [q], a.prior)[0][0]
            if v["det"] is not None:
                b, s = detector_bias(M["z"], facing(c))
                k = np.isfinite(q["obs"][:, 0]) & ~q["mine"]
                q["obs"][k], q["sig"][k] = (q["det"] - a.detector_bias * b / q["px"])[k], s[k] * TRUST
                c = fit(P, none, [q], a.prior)[0][0]
            d[tag] = round(float(np.nanmedian(np.linalg.norm(project(P, c, q["pp"])[0] - q["obs"], axis=1)) * q["px"]), 2)
            if tag == "fitted":
                v.update(obs=q["obs"], px=q["px"])
                c_all = c
        cams = cams + [c_own if by_hand else c_all]  # the camera that is saved is the one that the verdict goes by
        test[v["name"]] = {"misfit_pct_of_eye_span": d["fitted"], "of_the_untouched_base": d["base"], "verdict": verdict(d), "verdict_by": "all points, the detector's included"}
        if by_hand:  # what a person saw goes before what the detector says
            v["px"] = px_own
            face = o0 if v["det"] is not None else project(P1, c_own, v["pp"])[0]
            if (np.ptp(o0[own], axis=0) < .5 * (np.nanmax(face, 0) - np.nanmin(face, 0))).any():
                warn.append(f"{v['name']}: your points cover less than half of the face's width or height, so the verdict speaks for that part only")
            mine = {k: round(x * px0, 2) for k, x in by_hand.items()}
            noise = round(1.25 * a.point_sigma / np.sqrt(own.sum()), 2)  # standard error of a median
            test[v["name"]].update(verdict=verdict(mine, noise), verdict_by="at_your_own_points", verdict_of_all_points=verdict(d), at_your_own_points={"points": int(own.sum()), **mine, "decides_nothing_below": noise}, camera_of_all_points=describe(c_all, v))
            p, q = describe(c_own, v), describe(c_all, v)
            if abs(p["turn_deg"] - q["turn_deg"]) > 3 or not .9 < p["mm35"] / q["mm35"] < 1.1:
                warn.append(f"{v['name']}: your points and the detector's put the camera in two places ({p} and {q}): look at the overlay, mark more points, or give mm35")
    views = views + held
    dz = -(M["V"][:NBODY] + np.tensordot(w, M["D"][:, :NBODY], 1))[:, 2].min()  # human create puts the feet on z = 0
    C, rep, tiles = {}, {}, []
    X = M["P0"] + np.tensordot(w, M["DP"], 1)
    for cam, v in zip(cams, views):
        wpx = max(v["size"])
        C[v["name"]] = {"size": list(v["size"]), "f": float(np.exp(cam.lf)), "R": cam.R.tolist(), "t": (cam.t - cam.R @ (M["eye"] + [0, 0, dz])).tolist(), "pp": v["pp"].tolist(),
                        "assumed": [] if v["fsig"] < .1 else ["focal length comes mostly from the guess"]}
        uv, _ = project(X, cam, v["pp"])
        d = np.linalg.norm(uv - v["obs"], axis=1) * v["px"]
        side = [n for n, i in NAMES.items() if v["mine"][i] and ("jaw" in n or "cheek side" in n)]
        if side and abs(describe(cam, v)["turn_deg"]) > 10:
            warn.append(f"{v['name']}: the head is turned, and you marked {side}. The outline seen there is another place of the skin than in a front view: keep such a mark only if you know the same place in every view, not because it lies on the outline")
        rep[v["name"]] = {**describe(cam, v), "detected": v["det"] is not None, "hand_points": v["hand"],
                          "misfit_pct_of_eye_span": {k: round(float(np.nanmedian(d[i])), 2) for k, i in FEATURES.items() if np.isfinite(d[i]).any()}}
        im = v["im"].copy()
        r = max(1, wpx // 700)
        for p, q in zip(v["obs"], uv):
            if np.isfinite(p[0]):
                cv2.line(im, tuple(int(x) for x in p), tuple(int(x) for x in q), (0, 0, 255), r)
                cv2.circle(im, tuple(int(x) for x in p), r, (0, 255, 0), -1)
        lo, hi = np.maximum(uv.min(0) - 40, 0).astype(int), (uv.max(0) + 40).astype(int)
        tiles.append(label(im[lo[1]:hi[1], lo[0]:hi[0]], v["name"] + ": green = picture, red = to model"))
    imwrite(out / "overlay.png", grid(tiles, min(3, len(tiles)), 1000))
    marks = {}
    for v in views:
        if v["det"] is None and not v["mine"].any():
            continue
        P = {n: v["obs"][i] for n, i in NAMES.items() if np.isfinite(v["obs"][i, 0])}
        marks[v["name"]] = {n: np.round(p, 1).tolist() for n, p in P.items()}
        rows = []
        for title, pick in (("eyes and brows", ("eye", "lid", "brow")), ("nose", ("nose", "nostril")), ("mouth and chin", ("mouth", "lip", "cupid", "chin")), ("outline", ("jaw", "cheek", "forehead", "chin"))):
            q = {n: p for n, p in P.items() if any(k in n for k in pick)}
            if len(q) > 1:
                rows += ruler(v["im"], q, title)
        if rows:
            imwrite(out / f"marks_{v['name']}.png", np.vstack(rows))
    (out / "fitted.json").write_text(json.dumps({v["name"]: v["sha"] for v in views if not v["held"]}, indent=1), encoding="utf-8")  # face-refine asks which pictures shaped this face
    (out / "settings.json").write_text(json.dumps({"point_sigma": a.point_sigma}), encoding="utf-8")  # face-refine trusts your points as much
    (out / "points.json").write_text(json.dumps(marks, indent=1), encoding="utf-8")
    W = {n: round(float(x), 4) for g, x in zip(M["members"], w) for n in g if x > 5e-4}
    W.update(kept)
    (out / "weights.json").write_text(json.dumps({"weights": W}, indent=1), encoding="utf-8")
    (out / "cameras.json").write_text(json.dumps({"cameras": C}, indent=1), encoding="utf-8")
    lim = [n for n, x in zip(M["names"], w) if x > .98]
    if lim:
        warn.append(f"targets at their limit: {lim}; the base cannot reach this shape alone, so finish with wrap or a sculpted corrective")
    if any(v["blind"] for v in views):
        warn.append("no mm35 for " + ", ".join(v["name"] for v in views if v["blind"]) + ": the lens was taken as 85 mm. Set it from `camera exif` or the distance, or perspective is stored as a wrong face")
    if sum(not v["held"] for v in views) == 1:
        warn.append("one view: depth (nose and chin projection, forehead slope) is a guess from the base, not a measurement")
    if not any(v["hand"] for v in views):
        warn.append("no corrected points: " + ("right for one photo, go on with face-refine" if sum(not v["held"] for v in views) == 1 else "likeness stops at the detector's bias; zoom in, mark eye corners, lids, lip line, nostrils and chin, and run again"))
    done({"ok": True, "views": rep, **({"held_out": test} if test else {}), "targets_used": len(W), "strongest": dict(sorted(W.items(), key=lambda q: -q[1])[:10]), "iterations": it, "warnings": warn, "files": [str(out / n) for n in ("weights.json", "cameras.json", "overlay.png", "points.json", *[f"marks_{n}.png" for n in marks])],
          "next": "human create --weights, then shots --cameras on this cameras.json and compare --face"})


if __name__ == "__main__":
    main()
