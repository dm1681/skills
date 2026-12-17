"""Recover the camera behind a reference image.

  camera exif IMAGE
  camera srgb IMAGE --out COPY.png            a phone's or a camera's wide colours brought to sRGB, which every tool here expects;
                                              upright, from JPEG, PNG, TIFF or WebP; --max-side 2500 shrinks a huge photo
  camera lines IMAGE --lines lines.json       {"x": [[[x0,y0],[x1,y1]], ...], "y": [...], "z": [...]}
                                              pixel segments that run parallel to each world axis
  camera points IMAGE --points points.json    [{"name": "seat corner", "xyz": [m,m,m], "px": [x,y]}, ...]
                                              6 or more points, not all in one plane
  camera circles IMAGE --circles circles.json {"circles": [{"name": "rim", "r": 0.032, "z": null, "px": [[x,y], ...]}, ...]}
                                              for cups, plates, bottles, wheels: circles round one upright axis (world Z).
                                              Rings do not show the turn about that axis. For several pictures add to each file
                                              "marks": [{"name": "handle", "px": [x,y], "at": [0.06,0,0.05]}]: the same places of the model in every picture.
                                              mark 6+ points on each visible edge. r and z in metres; null = solve it.
                                              At least one r must be known, and one z (0 for the lowest circle).

Writes a camera file that shots, search and compare read.
"""
import argparse

from scipy.optimize import least_squares
from scipy.spatial.transform import Rotation as Ro
import icc
from util import *


def px_per_mm(w, h):
    w, h = CROP[:2] if CROP else (w, h)  # a lens covers the whole photo
    return np.hypot(w, h) / np.hypot(36, 24)


def centre(w, h):
    """Where the lens axis meets the picture: the middle of the whole photo, also when this is a crop of it."""
    W, H, x0, y0 = CROP or (w, h, 0, 0)
    return [W / 2 - x0, H / 2 - y0]


def mm35(f, w, h):
    return f / px_per_mm(w, h)  # by the diagonal, which is what EXIF means by 35 mm equivalent


def exif(path, w, h):
    from PIL import Image
    try:
        e = Image.open(path).getexif()
        s = e.get_ifd(0x8769)
    except Exception:
        return None
    v, zoom = s.get(41989), s.get(41988)
    r = {"focal_35mm": float(v) if v else None, "mm35": float(v) if v else None, "digital_zoom": float(zoom) if zoom else None, "camera": e.get(272), "stored_size": [s.get(40962), s.get(40963)]}
    mm, per, unit, long = s.get(37386), s.get(41486), {None: 25.4, 2: 25.4, 3: 10, 4: 1, 5: .001}.get(s.get(41488)), max(r["stored_size"][0] or 0, r["stored_size"][1] or 0)
    if not v and mm and per and unit and long:  # cameras with changeable lenses: the lens itself, and how dense the sensor is
        full = CROP[:2] if CROP else (w, h)
        r["f_px"] = float(mm) * float(per) / unit * max(full) / long
        r["mm35"], r["from"] = round(mm35(r["f_px"], w, h), 1), f"{float(mm):g} mm and the sensor's pixel density"
    if v:
        r["f_px"] = float(v) * px_per_mm(w, h)
        if zoom and float(zoom) > 1.01:
            r["zoom_note"] = f"digital zoom {float(zoom):g}: some cameras leave it out of focal_35mm. Check the lens against a known distance or size before holding it fixed"
    so = r["stored_size"]
    w, h = CROP[:2] if CROP else (w, h)
    if so[0] and so[1] and max(so) > 1.02 * max(w, h):
        r["note"] = "smaller than the camera's own file: right if it was scaled down, wrong if it is a crop (then give --crop-of)"
    if all(so) and abs(max(so) / min(so) - max(w, h) / min(w, h)) > .01:
        r["warning"] = "shape differs from the EXIF size: the photo was cropped, so this focal length is wrong for it"
    return r


def srgb(path, out, most=None):
    """Copy with its colours in sRGB, upright in its pixels; the lens data stay. Returns what the colours were."""
    import io
    from PIL import Image, ImageCms, ImageOps
    try:
        was, im = icc.not_srgb(path), Image.open(path)
        e, p, kind = im.getexif(), im.info.get("icc_profile"), im.format
        s = e.get_ifd(0x8769)  # now: once the pixels are read, a TIFF is closed
        im = ImageOps.exif_transpose(im)
    except (OSError, SyntaxError) as x:
        fail(f"cannot read {path}: {x}. Save it as an 8-bit sRGB JPEG or PNG in an image editor")
    if kind not in ("JPEG", "MPO", "PNG"):
        was = icc.named(p) if p else None  # no profile means sRGB
        for k in [k for k in e if k not in (271, 272, 305, 306, 274, 0x8769, 0xA005)]:
            del e[k]  # how a TIFF is stored says nothing of the copy
    if im.mode[:1] in ("I", "F"):
        fail(f"{path} holds more than 8 bits per pixel in grey: save it as an 8-bit sRGB PNG in an image editor")
    if "transparency" in im.info or im.mode in ("LA", "PA", "La"):
        im = im.convert("RGBA")
    C = icc.chunks(Path(path).read_bytes())
    light = None
    if was and p:
        a = im.getchannel("A") if im.mode == "RGBA" else None
        k = {b"GRAY": "L", b"CMYK": "CMYK"}.get(p[16:20], "RGB")
        try:
            im = ImageCms.profileToProfile(im if im.mode == k else im.convert(k), ImageCms.ImageCmsProfile(io.BytesIO(p)), ImageCms.createProfile("sRGB"), outputMode="RGB")
        except ImageCms.PyCMSError as x:
            fail(f"the profile of {path} ({was}) cannot be converted: {x}. Save it as an 8-bit sRGB JPEG or PNG in an image editor")
        if a:
            im.putalpha(a)
    elif was:
        x = np.asarray(im.convert("RGB")) / 255.
        if was.startswith("Adobe"):  # Adobe RGB (1998), gamma 563/256
            light = x ** (563 / 256) @ np.array([[1.39836, -.39836, 0], [0, 1, 0], [0, -.04293, 1.04293]]).T
        elif C.get(b"cICP", b"")[:2] == b"\x0c\x0d":  # Display P3
            light = np.where(x <= .04045, x / 12.92, ((x + .055) / 1.055) ** 2.4) @ np.array([[1.22494, -.22494, 0], [-.04206, 1.04206, 0], [-.01964, -.07864, 1.09828]]).T
        elif b"cICP" not in C and b"gAMA" in C:
            light = x ** (1e5 / max(int.from_bytes(C[b"gAMA"][:4], "big"), 1))
        else:
            fail(f"the colours of {path} are {was}, and it holds no profile to convert with: save it as sRGB in an image editor")
        a, light = im.getchannel("A") if im.mode == "RGBA" else None, np.clip(light, 0, 1)
        im = Image.fromarray(np.round(255 * np.where(light <= .0031308, 12.92 * light, 1.055 * light ** (1 / 2.4) - .055)).astype(np.uint8))
        if a:
            im.putalpha(a)
    if most and max(im.size) > most:
        im = im.resize([max(1, round(x * most / max(im.size))) for x in im.size], Image.Resampling.LANCZOS)
    s[40961] = 1
    if e.pop(274, 1) > 4 and s.get(40962) and s.get(40963):  # a quarter turn
        s[40962], s[40963] = s[40963], s[40962]
    e.get_ifd(0xA005).clear()
    s.pop(0xA005, None)
    jpg = Path(out).suffix.lower() in (".jpg", ".jpeg")
    if jpg and im.mode == "RGBA" and im.getchannel("A").getextrema()[0] < 255:
        fail(f"{path} has transparent places, which a JPEG cannot hold: give --out a .png name")
    if im.mode not in ("RGB", "L") and (jpg or im.mode != "RGBA"):
        im = im.convert("RGB")  # an opaque screenshot, a palette
    Path(out).parent.mkdir(parents=True, exist_ok=True)
    im.save(out, exif=e, icc_profile=None, **({"quality": 97, "subsampling": 0} if Path(out).suffix.lower() in (".jpg", ".jpeg") else {}))
    if icc.not_srgb(out):
        fail(f"{out} did not come out as sRGB: convert the picture in an image editor")
    return was


def vanish(S):
    """Homogeneous vanishing point of pixel segments that are parallel in the world."""
    S = np.array(S, float)
    c = S.mean((0, 1))
    k = np.abs(S - c).max()
    Q = (S - c) / k
    h = np.concatenate([Q, np.ones((*Q.shape[:2], 1))], 2)
    l = np.cross(h[:, 0], h[:, 1])
    l *= (np.linalg.norm(Q[:, 0] - Q[:, 1], axis=1) / np.linalg.norm(l[:, :2], axis=1))[:, None]  # longer lines count more
    v = np.linalg.svd(l)[2][-1]
    return np.array([v[0] * k + c[0] * v[2], v[1] * k + c[1] * v[2], v[2]])


def from_lines(a, w, h):
    J = json.loads(Path(a.lines).read_text(encoding="utf-8"))
    pp = np.array(centre(w, h))
    V = {k: vanish(v) for k, v in J.items() if len(v) >= 2}
    if len(V) < 2:
        fail("need two or more lines along each of two different axes")
    est, K = [], list(V)
    for i, p in enumerate(K):
        for q in K[i + 1:]:
            A, B = V[p], V[q]
            if min(abs(A[2]), abs(B[2])) < 1e-9:
                continue
            A, B = A[:2] / A[2] - pp, B[:2] / B[2] - pp
            est.append({"axes": p + q, "f_px": float(np.sqrt(-A @ B)) if A @ B < 0 else None, "weak": bool(max(np.linalg.norm(A), np.linalg.norm(B)) / max(w, h) > 8)})
    good = [e["f_px"] for e in est if e["f_px"] and not e["weak"]] or [e["f_px"] for e in est if e["f_px"]]
    if not good:
        fail(f"these lines give no real focal length: the view is nearly parallel or a line is wrong. {est}")
    f = float(np.median(good))
    D = {}
    for k, v in V.items():
        d = np.array([v[0] - pp[0] * v[2], v[1] - pp[1] * v[2], v[2] * f])
        D[k] = d / np.linalg.norm(d)
    # signs: world z points up in the picture, world y points away from the camera
    if "z" in D:
        D["z"] *= -np.sign(D["z"][1]) or 1
    if "y" in D:
        D["y"] *= np.sign(D["y"][2]) or 1
    if "z" not in D:
        D["z"] = np.cross(D["x"], D["y"])
        D["z"] *= -np.sign(D["z"][1]) or 1
    if "y" not in D:
        D["y"] = np.cross(D["z"], D["x"])
        D["y"] *= np.sign(D["y"][2]) or 1
    M = np.stack([np.cross(D["y"], D["z"]), D["y"], D["z"]], 1)
    U, _, W = np.linalg.svd(M)
    R = U @ np.diag([1, 1, np.linalg.det(U @ W)]) @ W
    cam = {"size": [w, h], "f": f, "R": R.tolist(), "t": [0, 0, 2.0], "assumed": ["position: vanishing points fix direction only; run `camera points --f` to place the camera"]}
    return cam, {"f_px": f, "mm35": round(mm35(f, w, h), 1), "per_pair": est}


def pnp(X, P, f, w, h):
    """Best pose for one focal length: (cost, pose, residuals) or None."""
    K, c, best = np.array([[f, 0, centre(w, h)[0]], [0, f, centre(w, h)[1]], [0, 0, 1.]]), centre(w, h), None

    def res(x):
        C = X @ Ro.from_rotvec(x[:3]).as_matrix().T + x[3:]
        return f * C[:, :2] / np.maximum(C[:, 2:], 1e-6) + c - P
    for flag in (cv2.SOLVEPNP_SQPNP, cv2.SOLVEPNP_EPNP):
        try:
            ok, rv, t = cv2.solvePnP(X, P, K, None, flags=flag)
        except cv2.error:
            continue
        x = np.r_[rv.ravel(), t.ravel()] if ok else None
        if not ok or (X @ Ro.from_rotvec(x[:3]).as_matrix().T + x[3:])[:, 2].min() <= 0:
            continue
        g = least_squares(lambda q: res(q).ravel(), x, loss="soft_l1", f_scale=max(w, h) / 300, x_scale=np.r_[.1, .1, .1, np.full(3, max(abs(x[5]), 1e-3) * .1)])
        if best is None or g.cost < best[0]:
            best = (g.cost, g.x, res(g.x))
    return best


def from_points(a, w, h):
    J = json.loads(Path(a.points).read_text(encoding="utf-8"))
    J = J["points"] if isinstance(J, dict) else J
    X, P = np.array([p["xyz"] for p in J], float), np.array([p["px"] for p in J], float)
    if len(X) < (4 if a.f else 6):
        fail("need 6 points, or 4 with a known --f")
    s = np.linalg.svd(X - X.mean(0), compute_uv=False)
    D, C = max(w, h), []

    def tryf(f):
        g = pnp(X, P, f, w, h)
        C.append((float(f), float(np.sqrt((g[2] ** 2).sum(1).mean())) if g else 1e9, g))
    F = [a.f] if a.f else list(px_per_mm(w, h) * np.geomspace(14, 600, 60))
    for f in F:
        tryf(f)
    if min(c[1] for c in C) > 1e8:
        fail("no camera fits these points; check their order and units")
    if not a.f:
        i = int(np.argmin([c[1] for c in C]))
        for f in np.linspace(F[max(i - 1, 0)], F[min(i + 1, len(F) - 1)], 15):
            tryf(f)
    f, e, g = min(C, key=lambda c: c[1])
    # every focal length whose misfit could be marking error alone is equally good
    noise = max(a.click_px, e)
    ok = [c[0] for c in C if c[1] ** 2 <= e ** 2 + 4 * noise ** 2 / len(X)]
    rng, asm = [round(mm35(min(ok), w, h)), round(mm35(max(ok), w, h))], []
    if not a.f and rng[1] > 1.6 * rng[0]:
        asm.append(f"focal length: {rng[0]}-{rng[1]} mm all fit about equally well")
        if a.prefer_mm:
            f = float(np.clip(a.prefer_mm * px_per_mm(w, h), min(ok), max(ok)))
            g = pnp(X, P, f, w, h)
            e = float(np.sqrt((g[2] ** 2).sum(1).mean()))
            asm.append(f"chose {mm35(f, w, h):.0f} mm, the nearest to --prefer-mm in that range")
    if s[2] < .02 * s[0] and not a.f:
        asm.append("the points lie in one plane: the focal length is unreliable")
    R, r = Ro.from_rotvec(g[1][:3]).as_matrix(), g[2]
    o = np.argsort(-np.linalg.norm(r, axis=1))
    rep = {"f_px": round(f, 1), "mm35": round(mm35(f, w, h), 1), "mm35_that_fit": rng, "rms_px": round(e, 2), "rms_pct_of_image": round(100 * e / D, 3),
           "distance_m": round(float(np.linalg.norm(g[1][3:])), 3), "worst_points": [{"name": J[i].get("name", int(i)), "off_px": np.round(r[i], 1).tolist()} for i in o[:5]]}
    if a.overlay:
        im = over(imread(a.image)).copy()
        for i in range(len(P)):
            p, q = [tuple(int(v) for v in z) for z in (P[i], P[i] + r[i])]
            cv2.circle(im, p, max(3, w // 250), (0, 255, 0), 2)
            cv2.line(im, p, q, (0, 0, 255), max(1, w // 600))
            cv2.putText(im, str(J[i].get("name", i)), (p[0] + 6, p[1] + 6), cv2.FONT_HERSHEY_SIMPLEX, .5 * max(1, w / 1200), (0, 255, 255), 1)
        imwrite(a.overlay, im)
    return {"size": [w, h], "f": float(f), "R": R.tolist(), "t": g[1][3:].tolist(), "assumed": asm}, rep


def from_circles(a, w, h):
    """Circles round one axis: fit the projected curves to points marked along their visible edges."""
    J = json.loads(Path(a.circles).read_text(encoding="utf-8"))
    marks, J = J.get("marks") or [], J["circles"]
    if marks and max(np.hypot(*m["at"][:2]) for m in marks) < 1e-6:
        fail("marks on the axis itself show no turn: mark a handle, a spout, a seam or the edge of a label")
    if not any(c.get("r") for c in J) or not any(c.get("z") is not None for c in J):
        fail("give one circle its radius `r` and one its height `z`, in metres: nothing else in the picture sets the scale")
    P = [np.array(c["px"], float) for c in J]
    if min(map(len, P)) < 5:
        fail("mark 5 or more points on every circle, spread along it")
    known = next(c for c in J if c.get("r"))
    k0, th = J.index(known), np.linspace(0, 2 * np.pi, 361)
    kz = next(i for i, c in enumerate(J) if c.get("z") is not None)
    ring, up = np.stack([np.cos(th), np.sin(th), 0 * th], 1), -1 if a.from_below else 1
    (cx, cy), axes, _ = cv2.fitEllipse(P[k0].astype(np.float32))
    E = [cv2.fitEllipse(p.astype(np.float32)) for p in P]
    el0, span = float(np.arcsin(np.clip(min(axes) / max(axes), .05, .999))), max(axes) / 2
    free_r, free_z = [i for i, c in enumerate(J) if not c.get("r")], [i for i, c in enumerate(J) if c.get("z") is None]

    def setup(x):
        el, roll, d, ux, uy = x[0], x[1], x[2], x[3], x[4]
        z = np.array([0, np.cos(el), -np.sin(el)])
        R = np.stack([[1., 0, 0], np.cross(z, [1., 0, 0]), z])
        c, s = np.cos(roll), np.sin(roll)
        r, q = [c_.get("r") for c_ in J], [c_.get("z") for c_ in J]
        for i, v in zip(free_r, x[5:]):
            r[i] = v
        for i, v in zip(free_z, x[5 + len(free_r):]):
            q[i] = v
        return np.array([[c, -s, 0], [s, c, 0], [0, 0, 1.]]) @ R, np.array([ux, uy, 1.]) * d, r, q

    def res(x, f, parts=False):
        R, t, r, q = setup(x)
        out = []
        for i, p in enumerate(P):
            C = (ring * r[i] + [0, 0, q[i]]) @ R.T + t
            u = f * C[:, :2] / np.maximum(C[:, 2:], 1e-6) + centre(w, h)
            s, e = u[:-1], np.diff(u, axis=0)
            k = np.clip(((p[:, None] - s) * e).sum(2) / np.maximum((e ** 2).sum(1), 1e-12), 0, 1)
            v = p[:, None] - s - k[..., None] * e
            j = (v ** 2).sum(2).argmin(1)
            v = v[np.arange(len(p)), j]
            n = np.stack([e[j, 1], -e[j, 0]], 1)
            out.append((v * n).sum(1) / np.maximum(np.linalg.norm(n, axis=1), 1e-12))
        return out if parts else np.concatenate(out)

    def at(f):
        best, d = None, f * known["r"] / span
        for el in (el0, min(el0 + .25, 1.5), max(el0 - .25, .08)):
            el *= up
            # every circle starts at the size and height its own ellipse suggests, or it can settle on a wrong one
            # heights count from the circle whose height is given, which need not be the one whose radius is
            z0 = [c["z"] if c.get("z") is not None else J[kz]["z"] + (E[kz][0][1] - E[i][0][1]) * d / f / max(np.cos(el), .2) for i, c in enumerate(J)]
            lim = max(20 * known["r"], 3 * max(map(abs, z0)))
            x0 = np.r_[el, 0, d, (cx - centre(w, h)[0]) / f, (cy - centre(w, h)[1]) / f + z0[k0] * np.cos(el) / d, [max(E[i][1]) / 2 * d / f for i in free_r], [z0[i] for i in free_z]]
            sc = np.r_[.1, .05, d * .1, .02, .02, np.full(len(free_r) + len(free_z), known["r"] * .2)]
            lo = np.r_[.02 if up > 0 else -1.57, -.6, d * .2, -5, -5, np.full(len(free_r), known["r"] * .02), np.full(len(free_z), -lim)]
            hi = np.r_[1.57 if up > 0 else -.02, .6, d * 5, 5, 5, np.full(len(free_r), known["r"] * 50), np.full(len(free_z), lim)]
            g = least_squares(res, np.clip(x0, lo + 1e-9, hi - 1e-9), args=(f,), bounds=(lo, hi), x_scale=sc, loss="soft_l1", f_scale=2 * a.click_px, max_nfev=120)
            if best is None or g.cost < best[0]:
                best = (g.cost, g.x)
        return float(np.sqrt((res(best[1], f) ** 2).mean())), best[1]
    F = [a.f] if a.f else list(px_per_mm(w, h) * np.geomspace(18, 300, 22))
    C = [(f, *at(f)) for f in F]
    if not a.f:  # between the steps of the grid
        i = min(range(len(F)), key=lambda i: C[i][1])
        C += [(f, *at(f)) for f in np.geomspace(F[max(i - 1, 0)], F[min(i + 1, len(F) - 1)], 9)[1:-1]]
    f, e, x = min(C, key=lambda c: c[1])
    n, noise = sum(map(len, P)), max(a.click_px / 2, e)
    ok, asm = [c for c in C if c[1] ** 2 <= e ** 2 + 4 * noise ** 2 / n], []
    rng = [round(mm35(min(c[0] for c in ok), w, h)), round(mm35(max(c[0] for c in ok), w, h))]
    if not a.f and rng[1] > 1.3 * rng[0]:
        asm.append(f"focal length: {rng[0]}-{rng[1]} mm all fit about equally well")
        if a.prefer_mm:
            f = float(np.clip(a.prefer_mm * px_per_mm(w, h), min(c[0] for c in ok), max(c[0] for c in ok)))
            e, x = at(f)
    R, t, r, q = setup(x)
    if abs(x[0]) < .021:
        asm.append("the view is level with the circles, or on their other side: look at the overlay, and try " + ("without --from-below" if a.from_below else "--from-below"))
    parts = res(x, f, True)
    note, turned = "the camera was put on the -Y side: rings do not show the turn about their axis. For one picture turn the model to suit. For several give each file its `marks`, or every picture shows the model from the front", {}
    if marks:
        at3, px = np.array([m["at"] for m in marks], float), np.array([m["px"] for m in marks], float)
        about = lambda g: np.array([[np.cos(g), -np.sin(g), 0], [np.sin(g), np.cos(g), 0], [0, 0, 1.]])

        def seen(g):
            C = at3 @ (R @ about(g)).T + t
            return f * C[:, :2] / C[:, 2:] + centre(w, h)
        G = np.radians(np.arange(0, 360, .25))
        off = np.array([np.sqrt(((seen(g) - px) ** 2).sum(1).mean()) for g in G])
        b = int(off.argmin())
        low = [i for i in range(len(G)) if off[i] <= min(off[i - 1], off[(i + 1) % len(G)]) and off[i] < off[b] + 3 * a.click_px and abs((i - b + 720) % 1440 - 720) > 40]
        turned = {"turn_deg": round(float(np.degrees(G[b])), 1), "marks_off_px": round(float(off[b]), 1)}
        if low:
            asm.append(f"turn about the axis: {[float(np.degrees(G[i])) for i in low]} degrees fit the marks about as well as {turned['turn_deg']}. Mark a second place that is not opposite the first")
        if off[b] > .1 * span:
            asm.append(f"the marks stay {off[b]:.0f} px off at every turn: their `at` is wrong, or they are not the same place")
        shown, R, note = seen(G[b]), R @ about(G[b]), "the turn comes from the marks: keep one model, turned one way, for all pictures"
    rep = {**turned, "f_px": round(f, 1), "mm35": round(mm35(f, w, h), 1), "mm35_that_fit": rng, "rms_px": round(e, 2), "elevation_deg": round(float(np.degrees(x[0])), 1), "distance_m": round(float(np.linalg.norm(t)), 3),
           "circles": [{"name": c.get("name", i), "r": round(float(r[i]), 5), "z": round(float(q[i]), 5), "rms_px": round(float(np.sqrt((parts[i] ** 2).mean())), 2)} for i, c in enumerate(J)], "note": note}
    if a.overlay:
        im = over(imread(a.image)).copy()
        for i, p in enumerate(P):
            c3 = (ring * r[i] + [0, 0, q[i]]) @ R.T + t
            u = f * c3[:, :2] / c3[:, 2:] + centre(w, h)
            cv2.polylines(im, [np.round(u).astype(np.int32)], True, (0, 0, 255), max(1, w // 600), cv2.LINE_AA)
            for v in p:
                cv2.circle(im, tuple(int(k) for k in v), max(2, w // 300), (0, 255, 0), 1)
        for p, v in zip(px, shown) if marks else ():
            cv2.line(im, tuple(int(k) for k in p), tuple(int(k) for k in v), (0, 0, 255), max(1, w // 600))
            cv2.circle(im, tuple(int(k) for k in p), max(3, w // 200), (0, 255, 255), 2)
        imwrite(a.overlay, im)
    return {"size": [w, h], "f": float(f), "R": R.tolist(), "t": t.tolist(), "assumed": asm}, rep


a = argparse.ArgumentParser(prog="camera", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
a.add_argument("how", choices=["exif", "srgb", "lines", "points", "circles"])
a.add_argument("image")
a.add_argument("--lines")
a.add_argument("--points")
a.add_argument("--circles")
a.add_argument("--from-below", action="store_true", help="circles: the camera looks up at them (a hanging lamp)")
a.add_argument("--f", type=float, help="known focal length in pixels")
a.add_argument("--prefer-mm", type=float, help="35 mm equivalent to lean to when many fit: 85 portrait, 50 full figure or product")
a.add_argument("--click-px", type=float, default=2., help="how exactly the points were marked")
a.add_argument("--name", default="ref")
a.add_argument("--out")
a.add_argument("--overlay")
a.add_argument("--max-side", type=int, help="srgb: shrink the copy so that its longer side has this many pixels. Before any point is marked, never after")
a.add_argument("--crop-of", help="W,H,x0,y0: size of the uncropped photo and where this crop's corner lay in it")
a = a.parse_args()
CROP = [float(x) for x in a.crop_of.split(",")] if a.crop_of else None
if CROP and len(CROP) != 4:
    fail("--crop-of needs four numbers: W,H,x0,y0")
if a.how == "srgb":
    if not a.out:
        fail("srgb: --out is required")
    if not Path(a.image).is_file():
        fail(f"no such file: {a.image}")
    was = srgb(a.image, a.out, a.max_side)
    done({"ok": True, "was": was or "sRGB already", "out": a.out, "size": list(imread(a.out).shape[1::-1])})
im = imread(a.image)
h, w = im.shape[:2]
if a.how == "exif":
    r = exif(a.image, w, h) or {}
    if icc.refuse(a.image):
        r["colour_warning"] = icc.refuse(a.image)
    done({"ok": bool(r.get("f_px")), "size": [w, h], **r, **({} if r.get("f_px") else {"error": "no 35 mm focal length in the EXIF data"})})
if not getattr(a, a.how):
    fail(f"--{a.how} FILE is required")
cam, rep = {"lines": from_lines, "points": from_points, "circles": from_circles}[a.how](a, w, h)
if CROP:
    cam["pp"] = centre(w, h)
if a.out:
    save_camera(a.out, a.name, cam)
done({"ok": True, **rep, "assumed": cam["assumed"], "out": a.out})
