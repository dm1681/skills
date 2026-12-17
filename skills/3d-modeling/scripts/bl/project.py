"""Paint reference pictures onto a model's UVs through their solved cameras.

  project MODEL OUT.blend --views views.json --object body [--size 2048] [--delight] [--mirror]
views.json: [{"camera": "front", "image": "front.png", "matte": "front_skin_matte.png", "weight": 1}], cameras from --cameras
The matte says which pixels belong to this object: leave out hair, glasses, hands in front, and hard highlights.
An "ignore" mask, as in the views.json of face-fit, takes pixels away (white = do not paint).
--delight fits soft lighting to the visible surface and divides it out. Cast shadows and highlights stay: mask them.
--mirror fills the unseen side from the seen one (x = 0 symmetry); text, scars and moles get mirrored too.
Areas no picture shows keep the material that was there. Only do this once shape and camera pass compare:
a texture slipped by 2 mm paints nostrils on the lip.
"""
import argparse, sys, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
from common import *


def sample(im, p):
    h, w = im.shape[:2]
    x, y = np.clip(p[:, 0] - .5, 0, w - 1.001), np.clip(p[:, 1] - .5, 0, h - 1.001)
    i, j = x.astype(int), y.astype(int)
    u, v = (x - i)[:, None], (y - j)[:, None]
    return (im[j, i] * (1 - u) + im[j, i + 1] * u) * (1 - v) + (im[j + 1, i] * (1 - u) + im[j + 1, i + 1] * u) * v


def lin(c):
    return np.where(c <= .04045, c / 12.92, ((c + .055) / 1.055) ** 2.4)


def srgb(c):
    c = np.clip(c, 0, 1)
    return np.where(c <= .0031308, c * 12.92, 1.055 * c ** (1 / 2.4) - .055)


def sh(n):
    x, y, z = n.T
    return np.stack([np.ones_like(x), x, y, z, x * y, y * z, 3 * z * z - 1, x * z, x * x - y * y], 1)


def erode(m, k):
    for _ in range(k):
        p = np.pad(m, 1, constant_values=False)
        m = m & p[:-2, 1:-1] & p[2:, 1:-1] & p[1:-1, :-2] & p[1:-1, 2:]
    return m


def main():
    ap = argparse.ArgumentParser(prog="project", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("model")
    ap.add_argument("out")
    ap.add_argument("--views", required=True)
    ap.add_argument("--cameras", required=True)
    ap.add_argument("--object", required=True)
    ap.add_argument("--size", type=int, default=2048)
    ap.add_argument("--pose", help="pose.json of pose-fit, when the cameras are its own; the saved model is back at rest")
    ap.add_argument("--delight", action="store_true")
    ap.add_argument("--mirror", action="store_true")
    ap.add_argument("--strength", type=float, default=1.0)
    a = ap.parse_args(argv())
    t0 = time.time()
    load(a.model)
    ob = bpy.data.objects.get(a.object)
    if not ob:
        raise SystemExit(f"no object {a.object}; have {sorted(o.name for o in meshes())}")
    for b in [b for o in bpy.context.scene.objects if o.type == "ARMATURE" for b in o.pose.bones] if a.pose else []:
        b.matrix_basis.identity()  # a file saved in a pose: the mirror plane and the thickness belong to the rest
    bpy.context.view_layer.update()
    thick = thicken(ob, keep=pictured([s.material for s in ob.material_slots]))
    X0 = Arrays(ob).V
    if a.pose:
        pose_rig(json.loads(Path(a.pose).read_text(encoding="utf-8") if Path(a.pose).is_file() else a.pose), strands=False)  # only meshes cast shadows here, and the file is saved
    A = Arrays(ob)
    if not A.uv:
        raise SystemExit("the object has no UV map")
    one_tile(ob, A, A.uv_active or next(iter(A.uv)))
    uv = A.uv[A.uv_active or next(iter(A.uv))][A.TL]
    S = a.size
    ix, tr, B, shared = texels(uv, S)
    X, X0 = (np.einsum("nk,nkd->nd", B, v[A.T[tr]]) for v in (A.V, X0))
    fn, ar = A.normals()
    vn = np.zeros_like(A.V)
    for k in range(3):
        np.add.at(vn, A.T[:, k], fn * ar[:, None])
    N = np.einsum("nk,nkd->nd", B, vn[A.T[tr]])
    N /= np.maximum(np.linalg.norm(N, axis=1, keepdims=True), 1e-12)
    from mathutils.bvhtree import BVHTree
    solid = [A] + [Arrays(o) for o in meshes() if o is not ob and o.type == "MESH"]
    n0, Vs, Ts = 0, [], []
    for q in solid:
        Vs.append(q.V)
        Ts.append(q.T + n0)
        n0 += len(q.V)
    bvh = BVHTree.FromPolygons(np.concatenate(Vs).tolist(), np.concatenate(Ts).tolist())
    lo, hi = bounds([A])
    eps = float(np.linalg.norm(hi - lo)) * 4e-4
    cams = json.loads(Path(a.cameras).read_text(encoding="utf-8"))
    cams = cams.get("cameras") or {"ref": cams}
    base = Path(a.views).parent
    acc, wt, rep = np.zeros((len(ix), 3)), np.zeros(len(ix)), {}
    for v in json.loads(Path(a.views).read_text(encoding="utf-8")):
        if v.get("held_out"):
            rep[v.get("camera") or v["name"]] = {"note": "held out: not painted"}
            continue
        v["camera"] = v.get("camera") or v["name"]  # views.json of face-fit says "name"
        cam = cams[v["camera"]]
        im = read_photo(base / v["image"])
        if [im.shape[1], im.shape[0]] != list(cam["size"]):
            raise SystemExit(f"{v['image']} is {im.shape[1]}x{im.shape[0]}, its camera is {cam['size']}")
        m = read_png(base / v["matte"]) if v.get("matte") else im
        if m.shape[:2] != im.shape[:2]:
            raise SystemExit(f"{v['matte']} is {m.shape[1]}x{m.shape[0]}, its camera is {cam['size']}")
        m = (m[..., 3] if m[..., 3].min() < .5 else m[..., :3].max(2) if v.get("matte") else np.ones(m.shape[:2])) > .5
        if v.get("ignore"):
            g = read_png(base / v["ignore"])
            if g.shape[:2] != m.shape:
                raise SystemExit(f"{v['ignore']} is {g.shape[1]}x{g.shape[0]}, its camera is {cam['size']}")
            m &= ~((g[..., 3] if g[..., 3].min() < .5 else g[..., :3].max(2)) > .5)
        m = erode(m, max(2, cam["size"][0] // 400))
        eye = -np.array(cam["R"]).T @ np.array(cam["t"])
        D = eye - X
        dist = np.linalg.norm(D, axis=1)
        if cam.get("ortho_px_per_m"):  # parallel rays
            D, dist = np.repeat(-np.array(cam["R"])[2:3], len(X), 0), np.full(len(X), 1e3)
        else:
            D /= dist[:, None]
        cos = (N * D).sum(1)
        p, z = project(cam, X)
        i = np.clip(p.astype(int), 0, [cam["size"][0] - 1, cam["size"][1] - 1])
        ok = (cos > .25) & (z > 0) & (p > 1).all(1) & (p < np.array(cam["size"]) - 2).all(1) & m[i[:, 1], i[:, 0]]
        k = np.where(ok)[0]
        # visibility on a thinned set would leak at edges, so every candidate texel gets its own ray
        hit = np.fromiter((bvh.ray_cast(Vector(X[j] + N[j] * eps + D[j] * eps), Vector(D[j]), dist[j])[0] is not None for j in k), bool, len(k))
        k = k[~hit]
        if len(k) < 50:
            rep[v["camera"]] = {"texels": int(len(k)), "note": "sees almost nothing of this object"}
            continue
        c = lin(sample(im[..., :3], p[k]))
        info = {"coverage": round(len(k) / len(ix), 3)}
        if a.delight:
            lum = c @ [.2126, .7152, .0722]
            H, w = sh(N[k]), np.ones(len(k))
            for _ in range(8):  # robust: lips, brows and beard do not steer the light
                co = np.linalg.lstsq(H * w[:, None] + 0, np.log(np.maximum(lum, 1e-4)) * w, rcond=None)[0]
                e = np.log(np.maximum(lum, 1e-4)) - H @ co
                w = 1 / (1 + (e / .12) ** 2)
            sd = np.exp(H @ co)
            sd /= np.median(sd)
            c = c / np.clip(sd, .35, 2.5)[:, None]
            d = co[1:4] if np.linalg.norm(co[1:4]) > 1e-6 else np.array([0, 0, 1.])
            info["light_from"] = np.round(d / np.linalg.norm(d), 3).tolist()  # for `shots --key`
            info["light_removed_stops"] = round(float(np.log2(np.percentile(sd, 95) / np.percentile(sd, 5))), 2)
        both = wt[k] > 0
        if both.sum() > 200:  # match exposure and white balance to what is already painted
            g = np.median(acc[k][both] / wt[k][both][:, None], 0) / np.maximum(np.median(c[both], 0), 1e-4)
            c, info["gain"] = c * g, np.round(g, 3).tolist()
        w = cos[k] ** 4 * v.get("weight", 1.0)
        acc[k] += c * w[:, None]
        wt[k] += w
        rep[v["camera"]] = info
    if not (wt > 0).any():
        raise SystemExit("no texel was painted: check the cameras, the mattes and the object name")
    col, cov = np.where(wt[:, None] > 0, acc / np.maximum(wt, 1e-9)[:, None], 0), np.clip(wt / .06, 0, 1)
    if a.mirror:
        from mathutils.kdtree import KDTree
        s = np.where(cov > .5)[0]
        s = s[:: max(1, len(s) // 400000)]
        kd = KDTree(len(s))
        for q, j in enumerate(s):
            kd.insert(Vector(X0[j]), q)
        kd.balance()
        for j in np.where(cov < .5)[0]:
            _, q, d = kd.find(Vector((-X0[j][0], X0[j][1], X0[j][2])))
            if d < 12 * eps:
                f = 1 - cov[j]
                col[j], cov[j] = col[j] * (1 - f) + col[s[q]] * f, max(cov[j], cov[s[q]] * .999)
    img = np.zeros((S * S, 4), np.float32)
    img[ix, :3], img[ix, 3] = srgb(col), cov
    # spread colour into empty texels, so filtering at the edge does not pull in black
    I, M = img.reshape(S, S, 4), (img[:, 3] > 0).reshape(S, S)
    for _ in range(12):
        s, c = np.zeros((S, S, 3), np.float32), np.zeros((S, S), np.float32)
        for dy, dx in ((0, 1), (0, -1), (1, 0), (-1, 0)):
            r = np.roll(M, (dy, dx), (0, 1))
            s += np.roll(I[..., :3], (dy, dx), (0, 1)) * r[..., None]
            c += r
        g = ~M & (c > 0)
        I[..., :3][g] = s[g] / c[g][:, None]
        M |= g
    # soften the coverage edge
    k, occ = max(2, S // 256), np.zeros((S, S), np.float32)
    occ.ravel()[ix] = 1

    def box(al, ax):
        cs = np.cumsum(np.pad(al, [(k + 1, k) if q == ax else (0, 0) for q in (0, 1)], mode="edge"), ax)
        return (np.take(cs, range(2 * k + 1, cs.shape[ax]), ax) - np.take(cs, range(0, cs.shape[ax] - 2 * k - 1), ax)) / (2 * k + 1)
    # averaged over texels that belong to the surface, or the paint would fade along every UV seam
    al = box(box(I[..., 3], 0), 1) / np.maximum(box(box(occ, 0), 1), 1e-6)
    I[..., 3] = np.minimum(I[..., 3], np.clip(al * 2 - 1, 0, 1))
    M = occ > 0
    for _ in range(12):  # and carried past the seam, for filtering
        s, c = np.zeros((S, S), np.float32), np.zeros((S, S), np.float32)
        for dy, dx in ((0, 1), (0, -1), (1, 0), (-1, 0)):
            r = np.roll(M, (dy, dx), (0, 1))
            s += np.roll(I[..., 3], (dy, dx), (0, 1)) * r
            c += r
        g = ~M & (c > 0)
        I[..., 3][g] = s[g] / c[g]
        M |= g
    ob_mats, slot = [s.material for s in ob.material_slots], A.PM[A.TP[tr]]
    if not ob_mats:
        raise SystemExit(f"{a.object} has no material to paint on")
    gets = np.bincount(np.minimum(slot, len(ob_mats) - 1), (I[..., 3].ravel()[ix] > .02) & (B.min(1) >= 0), len(ob_mats)) > 0  # a badge of few texels counts like the rest
    if hid := sorted({m.name if m else "an empty slot" for m, g in zip(ob_mats, gets) if g and not surface(m)[0]}):
        raise SystemExit(f"the paint would fall on {hid}, where it cannot show: not a plain Principled shader that feeds the output. Give those faces one, or keep the paint off them with an `ignore` mask")
    I[..., 3] *= a.strength
    out = Path(a.out).resolve()
    out.parent.mkdir(parents=True, exist_ok=True)
    tex = []
    for nm, data, cs in (("color", np.concatenate([I[..., :3], np.ones((S, S, 1), np.float32)], 2), "sRGB"), ("coverage", np.repeat(I[..., 3:], 4, 2), "Non-Color")):
        g = bpy.data.images.new(f"{a.object}_projected_{nm}", S, S, alpha=False)
        g.colorspace_settings.name = cs
        g.pixels.foreach_set(np.ascontiguousarray(data, np.float32).ravel())
        g.filepath_raw, g.file_format = str(out.parent / f"{out.stem}_{g.name}.png"), "PNG"
        g.save()
        tex.append(g)
    done = 0
    own_materials(ob)
    for m in {s.material for s, g in zip(ob.material_slots, gets) if g and s.material}:
        t = m.node_tree
        b = surface(m)[0]
        n = [t.nodes.new("ShaderNodeTexImage") for _ in tex]
        uvn = t.nodes.new("ShaderNodeUVMap")
        uvn.uv_map = A.uv_active or next(iter(A.uv))
        for x, g in zip(n, tex):
            x.image = g
            t.links.new(uvn.outputs[0], x.inputs["Vector"])
        mx = t.nodes.new("ShaderNodeMix")
        mx.data_type = "RGBA"
        s = {x.identifier: x for x in mx.inputs}
        bc = b.inputs["Base Color"]
        if bc.is_linked:
            t.links.new(bc.links[0].from_socket, s["A_Color"])
        else:
            s["A_Color"].default_value = bc.default_value
        t.links.new(n[0].outputs["Color"], s["B_Color"])
        t.links.new(n[1].outputs["Color"], s["Factor_Float"])
        t.links.new(next(x for x in mx.outputs if x.identifier == "Result_Color"), bc)
        done += 1
    painted = cov > .5
    some = painted if painted.any() else cov >= cov.max()
    if a.pose:
        for b in next(o for o in bpy.context.scene.objects if o.type == "ARMATURE").pose.bones:
            b.matrix_basis.identity()
    bpy.ops.wm.save_as_mainfile(filepath=str(out), compress=True)
    carry_spec(a.model, out)
    warn = [f"{100 * shared:.1f}% of the used map belongs to more than one face (mirrored or stacked islands): what the photo shows on one is painted on the other as well. Give the surface a map of its own first"] if shared > .002 else []
    empty = I[..., 3].ravel()[ix].sum() < .5 * a.strength * cov.sum()
    if empty:
        warn.append("most of the paint was lost to its soft edge: what these views reach is too thin a strip, or seen too much from the side")
    result({"ok": done > 0 and not empty, "warnings": warn, "saved": str(out), "images": [g.filepath_raw for g in tex], "views": rep, "painted": round(float(painted.mean()), 3), "mean_opacity": round(float(I[..., 3].ravel()[ix].mean()), 3), "thickness_applied": thick, "median_colour_linear": np.round(np.median(col[some], 0), 4).tolist(),
            "note": "these maps hold the photo's pixels: what you may do with it must cover textures that are passed on, not only looking at it", "materials_changed": done, "seconds": round(time.time() - t0, 1), "next": "set the material under it to median_colour_linear so the seam disappears; then render flat: light that is still painted in shows there"})


guarded(main)
