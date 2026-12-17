"""Find the pose of the person in a photo, and the camera, from joints you mark.

  pose-fit --basis B.npz --joints joints.json --out DIR [--weights body.json] [--cameras c.json --camera NAME]
joints.json: {"size": [w, h], "f": pixels or null, "points": {"shoulder_l": [x, y], "elbow_l": ..., "neck": ...}}
  joints: wrist elbow shoulder clavicle ankle knee hip (add _l or _r, the subject's own side), head neck waist.
  Mark the joint centre inside the limb, not the edge of the clothes. Skip what you cannot see.
  A picture cut from a larger photo also needs "crop_of": [photo width, photo height, x0, y0], where the cut began.
  --cameras keeps a camera that is already solved and finds the pose only.
Writes pose.json for `shots --pose` and `human.body(pose=...)`, and cameras.json.

One picture does not say whether a limb points towards or away from the camera. `ambiguous` lists the joints where another
pose fits as well: pass "nearer": ["wrist_l"] or "farther": [...] in joints.json (compared with the joint above it), and run again.
Twist along a limb, the hands and the tilt of the head are not visible in these points: set them by eye in pose.json.
"""
import argparse

from scipy.optimize import least_squares
from scipy.spatial.transform import Rotation as Ro
from util import *

ORDER = ["wrist", "elbow", "shoulder", "clavicle", "ankle", "knee", "hip", "head", "neck", "waist"]  # as common.pose_steps
VG = {"wrist": "joint-@-hand", "elbow": "joint-@-elbow", "shoulder": "joint-@-shoulder", "clavicle": "joint-@-clavicle", "ankle": "joint-@-ankle", "knee": "joint-@-knee", "hip": "joint-@-upper-leg", "head": "joint-head", "neck": "joint-neck", "waist": "joint-spine-3"}
UP = {"wrist": "elbow", "elbow": "shoulder", "ankle": "knee", "knee": "hip", "head": "neck", "neck": "waist"}
# joint: (what its turn moves in the picture, scatter in degrees of x, y, z, limits of x, y, z for the left side)
FREE = {"shoulder": ("elbow", (50, 50, 50), ((-170, 100), (-120, 80), (-130, 90))), "elbow": ("wrist", (40, 40, 60), ((-150, 60), (-90, 90), (-150, 40))), "clavicle": ("shoulder", (4, 10, 8), ((-15, 15), (-35, 12), (-20, 20))),
        "hip": ("knee", (45, 20, 15), ((-130, 40), (-70, 30), (-40, 40))), "knee": ("ankle", (50, 4, 4), ((-3, 150), (-10, 10), (-10, 10))), "waist": ("neck", (15, 12, 12), ((-30, 70), (-35, 35), (-40, 40))), "neck": ("head", (15, 10, 10), ((-40, 40), (-30, 30), (-30, 30)))}


def undecided(sols, up):
    """Solutions that fit alike, best first, as {joint: place seen from the camera}. Returns how far each joint moves between
    them: those that "nearer" or "farther" can settle, because the joint changes sides of the one it hangs on, and the others."""
    can, cannot = {}, {}
    for n in sols[0]:
        off = max(float(np.linalg.norm(C[n] - sols[0][n])) for C in sols)
        if off > .08:
            ds = [float(C[n][2] - C[up(n)][2]) for C in sols] if up(n) else [0]
            (can if min(ds) < 0 < max(ds) else cannot)[n] = round(off, 2)
    return can, cannot


def main():
    ap = argparse.ArgumentParser(prog="pose-fit", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--basis", required=True)
    ap.add_argument("--joints", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--weights")
    ap.add_argument("--cameras")
    ap.add_argument("--camera", default="ref")
    ap.add_argument("--px", type=float, help="how exactly the joints were marked; default 1%% of the height that the marked joints span, at least 1.5")
    ap.add_argument("--starts", type=int, default=12)
    a = ap.parse_args()
    B, J = np.load(a.basis), json.loads(Path(a.joints).read_text(encoding="utf-8"))
    V, names = B["V"].astype(float).copy(), [str(n) for n in B["names"]]
    if a.weights:
        V = weighted(B, a.weights)
    V[:, 2] -= V[:13380, 2].min()
    ids = [j + s for j in ORDER for s in (("_l", "_r") if "@" in VG[j] else ("",))]
    split = lambda n: (n[:-2], n[-1]) if n[-2:] in ("_l", "_r") else (n, "")
    if "pose_wrist_l" not in B or any("vg_" + VG[split(n)[0]].replace("@", split(n)[1]) not in B for n in ids):
        fail("this basis file was made by an older version: run `human basis` again")
    key = {n: B["vg_" + VG[split(n)[0]].replace("@", split(n)[1])] for n in ids}
    X0 = {n: V[k].mean(0) for n, k in key.items()}
    move = {n: {m: float(B["pose_" + n][key[m]].mean()) for m in ids} for n in ids}  # share of each turn that each joint follows
    P = {k: np.array(v, float) for k, v in J["points"].items()}
    if set(P) - set(ids):
        fail(f"unknown joints {sorted(set(P) - set(ids))}; use {ids}")
    if len(P) < 6:
        fail("mark at least 6 joints, the hips and shoulders among them")
    W, H = J["size"]
    pts, tall = np.array(list(P.values())), max(np.ptp([p[1] for p in P.values()]), 1)
    px = a.px or max(1.5, .01 * tall)
    cam = load_cameras(a.cameras).get(a.camera) if a.cameras else None
    if a.cameras and not cam:
        fail(f"no camera {a.camera} in {a.cameras}")
    whole = J.get("crop_of") or [W, H, 0, 0]  # the photo this is a piece of: its size, and where the piece begins
    if cam and not cam.get("f"):
        fail("pose-fit needs a camera with a lens, not a parallel view")
    f, assumed = (cam["f"] if cam else J.get("f")), []
    if not f:
        f = 50 * np.hypot(*whole[:2]) / np.hypot(36, 24)
        assumed.append("focal length: 50 mm equivalent; a marked figure does not fix it")
    pp = np.array(cam.get("pp") or [W / 2, H / 2]) if cam else np.array([whole[0] / 2 - whole[2], whole[1] / 2 - whole[3]])
    todo = [n for n in ids if split(n)[0] in FREE and (FREE[split(n)[0]][0] + (n[-2:] if split(n)[1] and split(n)[0] not in ("waist", "neck") else "")) in P]
    lim, sg = [], []
    for n in todo:
        j, s = split(n)
        _, sd, L = FREE[j]
        L = [L[0], *[(-h, -l) if s == "r" else (l, h) for l, h in L[1:]]]
        lim += L
        sg += sd
    lim, sg = np.array(lim, float).reshape(-1, 2), np.array(sg, float)
    nc = 0 if cam else 6

    def joints(q):
        X = {n: x.copy() for n, x in X0.items()}
        for n in ids:  # the same order and the same turns as `shots --pose`
            if n in todo:
                i = 3 * todo.index(n)
                R, c = Ro.from_euler("xyz", q[i:i + 3], degrees=True).as_matrix(), X[n].copy()
                for m in ids:
                    X[m] = X[m] + move[n][m] * (R @ (X[m] - c) + c - X[m])
        return X

    def view(x):
        return (np.array(cam["R"]), np.array(cam["t"])) if cam else (Ro.from_rotvec(x[:3]).as_matrix(), x[3:6])
    near = [(n, 1) for n in J.get("nearer", [])] + [(n, -1) for n in J.get("farther", [])]
    for n, _ in near:
        if split(n)[0] not in UP or n not in X0:
            fail(f"nearer/farther works for {list(UP)}, with _l or _r where there are two, not {n}")

    up = lambda n: UP[split(n)[0]] + (n[-2:] if split(n)[0] not in ("head", "neck") else "") if split(n)[0] in UP else None

    def res(x, full=False):
        X, (R, t) = joints(x[nc:]), view(x)
        C = {n: R @ p + t for n, p in X.items()}
        r = np.array([f * C[n][:2] / max(C[n][2], .05) + pp - p for n, p in P.items()])
        if full:
            return r, C
        order = [max(0., s * (C[n][2] - C[up(n)][2]) + .03) / .02 for n, s in near]
        return np.r_[r.ravel() / px, x[nc:] / sg * .5, order]
    Ay = np.array([[1, 0, 0], [0, 0, -1], [0, 1, 0.]])  # looks along +Y with Z up
    body = np.array([X0[n] for n in P])
    d = f * max(np.ptp(body[:, 2]), .3) / tall
    sols, rng = [], np.random.default_rng(0)
    lo, hi = np.r_[np.full(nc, -np.inf), lim[:, 0]], np.r_[np.full(nc, np.inf), lim[:, 1]]
    for k in range(a.starts):
        q = np.clip(rng.normal(0, .7, len(sg)) * sg if k else np.zeros(len(sg)), lim[:, 0] + .5, lim[:, 1] - .5)
        c = np.zeros(0)
        if not cam:
            R = Ay @ Ro.from_euler("z", [0, 180, 60, -60][k % 4], degrees=True).as_matrix()
            m = pts.mean(0) - pp
            c = np.r_[Ro.from_matrix(R).as_rotvec(), np.array([m[0] * d / f, m[1] * d / f, d]) - R @ body.mean(0)]
        s = least_squares(res, np.r_[c, q], bounds=(lo, hi), loss="soft_l1", x_scale=np.r_[np.full(min(nc, 3), .1), np.full(max(nc - 3, 0), .1 * d), np.full(len(q), 15.)], max_nfev=150)
        sols.append((s.cost, s.x))
    sols.sort(key=lambda s: s[0])
    best = sols[0][1]
    r, C = res(best, True)
    amb, hard = undecided([res(x, True)[1] for c, x in sols if c <= sols[0][0] + 3], up)
    pose = {n: np.round(best[nc + 3 * i:nc + 3 * i + 3], 1).tolist() for i, n in enumerate(todo)}
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "pose.json").write_text(json.dumps(pose, indent=1), encoding="utf-8")
    R, t = view(best)
    if not cam:
        save_camera(out / "cameras.json", a.camera, {"size": [W, H], "f": float(f), "R": R.tolist(), "t": t.tolist(), "pp": pp.tolist(), "assumed": assumed})
    at = [n for i, n in enumerate(todo) if ((best[nc + 3 * i:nc + 3 * i + 3] - lim[3 * i:3 * i + 3, 0] < .5) | (lim[3 * i:3 * i + 3, 1] - best[nc + 3 * i:nc + 3 * i + 3] < .5)).any()]
    o = np.argsort(-np.linalg.norm(r, axis=1))
    warn = [f"at a joint limit: {at}; check these marks"] if at else []
    if hard:
        warn.append("`undecided`: metres by which other joints move between those poses. " + ("Most follow once the ambiguous ones are marked" if amb else "No nearer or farther settles them") + ": look at the render, and turn what is still wrong in pose.json by hand")
    if amb:
        warn.append('`ambiguous`: metres between poses that fit equally well. Say which is "nearer" or "farther" in joints.json')
    done({"ok": True, "rms_px": round(float(np.sqrt((r ** 2).sum(1).mean())), 2), "marking_px": round(px, 1), "worst": [{list(P)[i]: np.round(r[i], 1).tolist()} for i in o[:4]], "pose": pose, "ambiguous": amb, "undecided": hard, "assumed": assumed, "warnings": warn,
          "files": [str(out / "pose.json")] + ([] if cam else [str(out / "cameras.json")]), "next": "shots --pose pose.json --cameras cameras.json, then compare against the matte"})


if __name__ == "__main__":
    main()
