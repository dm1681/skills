"""Replace what no exporter can carry, so that the delivered file is not bald and blind.

  portable MODEL OUT.blend [--cards 500] [--size 2048] [--keep stubble]
Strands: up to 1500 of them (brows, lashes) become one thin ribbon each; more than that (a scalp)
become cards, each following a lock of neighbouring strands, with a painted cut-out texture.
Layered eyes: the white keeps its shader, the clear part becomes a thin transparent cornea.
Stubble is left out: paint it into the colour map. Run `bake` on the result, then `export`.
Render the result beside the source before you accept it: cards are a likeness of the strands, not the strands.
"""
import argparse, re, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
from common import *


def unit(v):
    return v / np.maximum(np.linalg.norm(v, axis=-1, keepdims=True), 1e-12)


def read(o):
    """Strands as (n, k, 3) in world space, every one resampled to k points, and their root radius."""
    c = o.data
    P = np.empty(len(c.points) * 3, np.float32)
    c.position_data.foreach_get("vector", P)
    M = np.array(o.matrix_world)
    P = P.reshape(-1, 3) @ M[:3, :3].T + M[:3, 3]
    off = np.empty(len(c.curves) + 1, np.int32)
    c.curve_offset_data.foreach_get("value", off)
    k = int(np.diff(off).max())
    if not (np.diff(off) == k).all():
        Q = np.empty((len(off) - 1, k, 3))
        for i, (a, b) in enumerate(zip(off[:-1], off[1:])):
            t = np.linspace(0, b - a - 1, k)
            Q[i] = np.stack([np.interp(t, np.arange(b - a), P[a:b, j]) for j in range(3)], 1)
        P = Q
    r = c.attributes.get("radius")
    rad = np.empty(len(c.points), np.float32)
    if r:
        r.data.foreach_get("value", rad)
    return P.reshape(-1, k, 3), float(np.median(rad[off[:-1]])) if r else 4e-5


def mesh(name, V, F, UV, mat, like, weights=None):
    me = bpy.data.meshes.new(name)
    me.from_pydata(V.tolist(), [], F.tolist())
    me.materials.append(mat)
    uv = me.uv_layers.new(name="UVMap")
    uv.data.foreach_set("uv", UV[F.ravel()].astype(np.float32).ravel())
    me.shade_smooth()
    o = bpy.data.objects.new(name, me)
    bpy.context.scene.collection.objects.link(o)
    if like.parent:
        o.parent, o.parent_type, o.parent_bone = like.parent, like.parent_type, like.parent_bone
        bpy.context.view_layer.update()
        o.matrix_world = Matrix.Identity(4)
    if weights:  # long hair is skinned: skull, neck and shoulders each take their part of it along
        names, K = weights
        top = np.argsort(-K, 1)[:, :4]
        w = np.take_along_axis(K, top, 1)
        w[w < .01] = 0
        w /= w.sum(1, keepdims=True)
        G = [o.vertex_groups.new(name=n) for n in names]
        for i in range(len(K)):
            for j, x in zip(top[i], w[i]):
                if x:
                    G[j].add([i], float(x), "REPLACE")
        rig = like.parent
        o.parent_type, o.parent_bone = "OBJECT", ""
        bpy.context.view_layer.update()
        o.matrix_world = Matrix.Identity(4)
        o.modifiers.new("Armature", "ARMATURE").object = rig
    return o


def ribbons(P, half, N, cols=2):
    """Strips along each centre line; half = half width (n, k), N = the way they should face (n, k, 3)."""
    n, k = P.shape[:2]
    T = unit(np.gradient(P, axis=1))
    S = unit(np.cross(T, N))
    u = np.linspace(-1, 1, cols)
    lift = (1 - u ** 2)[None, None, :, None] * half[:, :, None, None] * .25 * unit(np.cross(S, T))[:, :, None]
    V = P[:, :, None] + S[:, :, None] * (u[None, None, :, None] * half[:, :, None, None]) + lift
    i = np.arange(n * k * cols).reshape(n, k, cols)
    F = np.stack([i[:, :-1, :-1], i[:, :-1, 1:], i[:, 1:, 1:], i[:, 1:, :-1]], -1).reshape(-1, 4)
    return V.reshape(-1, 3), F, np.broadcast_to((u + 1) / 2, (n, k, cols)), np.broadcast_to(np.linspace(0, 1, k)[None, :, None], (n, k, cols))


def outward(P, bvh):
    """The scalp's normal under each root, kept along the strand and turned away from the head."""
    N = np.zeros_like(P)
    for i in range(len(P)):
        for j in range(P.shape[1]):
            hit = bvh.find_nearest(Vector(P[i, j]))
            N[i, j] = hit[1] if hit[1] else (0, 0, 1)
    return N


def strand_texture(name, size, rgb, lanes, rng):
    """Colour and cut-out of `lanes` locks side by side: root at the bottom, thinning to single hairs at the tip."""
    A, C = np.zeros((size, size), np.float32), np.ones((size, size), np.float32) * .55
    w = size // lanes
    y = np.arange(size) / size
    for L in range(lanes):
        n = int((150, 110, 75, 45)[L % 4] * size / 2048 * 1.6)
        for _ in range(n):
            x0, amp, ph, f = rng.uniform(.06, .94), rng.normal(0, .035), rng.uniform(0, 6.28), rng.uniform(.6, 1.6)
            end, th = rng.uniform(.55, 1.0) if rng.random() < .75 else rng.uniform(.3, .6), rng.uniform(.9, 2.3) * size / 2048
            x = (x0 + amp * np.sin(f * 6.28 * y + ph) * y + (.5 - x0) * .22 * y ** 2) * w + L * w
            shade = rng.uniform(.55, 1.45)
            r = th * np.clip((end - y) / .18, 0, 1) ** .6
            r[y < rng.uniform(0, .05)] = 0
            ok = np.where(r > .15)[0]
            for d in range(-3, 4):
                q = np.clip(np.round(x[ok]).astype(int) + d, L * w + 2, (L + 1) * w - 3)
                a = np.clip(r[ok] + .5 - np.abs(q + .0 - x[ok]), 0, 1)
                win = a > A[ok, q]
                A[ok[win], q[win]], C[ok[win], q[win]] = a[win], shade * (1 - .35 * (d / 3) ** 2) * (.75 + .25 * y[ok[win]] ** .5)
    px = np.ones((size, size, 4), np.float32)
    lin = np.clip(rgb[None, None] * C[..., None], 0, 1)
    px[..., :3] = np.where(lin <= .0031308, lin * 12.92, 1.055 * np.maximum(lin, 1e-9) ** (1 / 2.4) - .055)
    px[..., 3] = A
    g = bpy.data.images.new(name, size, size, alpha=True)
    g.alpha_mode = "CHANNEL_PACKED"
    g.pixels.foreach_set(px.ravel())
    return g


def card_material(name, g, rgb):
    m = material(name, (.1, .1, .1), .42)
    t = m.node_tree
    b = next(n for n in t.nodes if n.type == "BSDF_PRINCIPLED")
    i, c = t.nodes.new("ShaderNodeTexImage"), t.nodes.new("ShaderNodeMath")
    i.image, c.operation = g, "GREATER_THAN"  # exporters read this as cut-out alpha, not blended
    c.inputs[1].default_value = .4
    t.links.new(i.outputs["Color"], b.inputs["Base Color"])
    t.links.new(i.outputs["Alpha"], c.inputs[0])
    t.links.new(c.outputs[0], b.inputs["Alpha"])
    b.inputs["Specular IOR Level"].default_value = .3
    b.inputs["Specular Tint"].default_value = (*(.35 + .65 * rgb / max(rgb.max(), 1e-6)), 1)  # hair tints its highlight
    return m


def locks(P, n, rng):
    """Group strands that start and end together: k-means on root, middle and tip."""
    X = np.concatenate([P[:, 0], .6 * P[:, P.shape[1] // 2], .6 * P[:, -1]], 1)
    C = X[rng.choice(len(X), min(n, len(X)), False)]
    for _ in range(8):
        k = np.concatenate([((x[:, None] - C[None]) ** 2).sum(2).argmin(1) for x in np.array_split(X, max(1, len(X) // 2000))])
        for d in range(X.shape[1]):
            s = np.bincount(k, X[:, d], len(C))
            c = np.bincount(k, minlength=len(C))
            C[:, d] = np.where(c > 0, s / np.maximum(c, 1), C[:, d])
    return k


def main():
    ap = argparse.ArgumentParser(prog="portable", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("model")
    ap.add_argument("out")
    ap.add_argument("--cards", type=int, default=500, help="cards for each scalp-sized strand object")
    ap.add_argument("--size", type=int, default=2048, help="card texture")
    ap.add_argument("--keep", default="", help="comma list of strand objects to convert although their name says stubble")
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--spec", help="the model's spec; default <model>.spec.json. A copy for OUT is written with the new parts")
    a = ap.parse_args(argv())
    obs, rng, rep = load(a.model), np.random.default_rng(a.seed), {}
    from mathutils.bvhtree import BVHTree
    solid, trees, strand = [Arrays(o) for o in obs if o.type == "MESH"], {}, {o.name for o in strand_objects()}
    solid = [s for s in solid if len(s.T)]
    skull = next((s for s in solid if s.name == "body"), None)
    for o in [o for o in bpy.context.scene.objects if o.type == "CURVES" and not o.hide_render]:
        n0 = o.name
        if "stubble" in n0.lower() and n0 not in a.keep.split(","):
            rep[n0] = "left out: paint it into the colour map"
            bpy.data.objects.remove(o)
            continue
        P, r = read(o)
        big = skull or min(solid, key=lambda s: np.linalg.norm(s.V[::max(1, len(s.V) // 2000)] - P[:, 0].mean(0), axis=1).min(), default=None)
        if big and big.name not in trees:
            trees[big.name] = BVHTree.FromPolygons(big.V.tolist(), big.T.tolist())
        bvh = trees[big.name] if big else None  # what the hair grows on, and not the shirt
        rgb = hair_colour(o.material_slots[0].material if o.material_slots else None)
        K = None
        if len(P) <= 1500:
            N = outward(P, bvh) if bvh else np.broadcast_to([0, -1, 0], P.shape).astype(float)
            half = np.maximum(r * 1.5, 5e-5) * np.linspace(1, .2, P.shape[1])[None].repeat(len(P), 0)
            V, F, u, v = ribbons(P, half, N)
            m = material(n0 + "_ribbon", tuple(np.clip(rgb, 0, 1)), .45)
            rep[n0] = f"{len(P)} ribbons, {2 * len(F)} triangles"
        else:
            k = locks(P, a.cards, rng)
            ids = np.unique(k)
            Q = np.stack([P[k == i].mean(0) for i in ids])
            N = outward(Q, bvh) if bvh else np.broadcast_to([0, 0, 1], Q.shape).astype(float)
            S = unit(np.cross(unit(np.gradient(Q, axis=1)), N))
            half = np.stack([np.clip(2.0 * (((P[k == i] - Q[j]) * S[j]).sum(2)).std(0), .0035, .016) for j, i in enumerate(ids)])
            # averaging pulls a lock inwards: put its centre line back at the lock's own distance from the head
            for j, i in enumerate(ids):
                Q[j] += N[j] * np.percentile(((P[k == i] - Q[j]) * N[j]).sum(2), 65, axis=0)[:, None]
                back = unit(Q[j, 1] - Q[j, 0])  # start where the lock's first hairs start, or a parting turns into a zigzag
                Q[j, 0] -= back * 1.1 * np.std((P[k == i][:, 0] - Q[j, 0]) @ back)
            V, F, u, v = ribbons(Q, half, N, 4)
            if o.parent and o.parent.type == "ARMATURE" and bpy.data.objects.get("body"):
                K = hair_weights(Q, o.parent, bpy.data.objects["body"])
                K = K and (K[0], K[1].repeat(4, 1).reshape(-1, len(K[0])))
            lane = rng.integers(0, 4, len(ids))
            u = (u * .94 + .03 + lane[:, None, None]) / 4
            g = strand_texture(n0 + "_cards", a.size, rgb, 4, rng)
            m = card_material(n0 + "_cards", g, rgb)
            img = Path(a.out).resolve().with_name(f"{Path(a.out).stem}_{n0}_cards.png")
            img.parent.mkdir(parents=True, exist_ok=True)
            g.filepath_raw, g.file_format = str(img), "PNG"
            g.save()
            rep[n0] = f"{len(ids)} cards, {2 * len(F)} triangles, from {len(P)} strands"
        like, o.name = o, n0 + "_strands"
        mesh(n0, V, F, np.stack([u.ravel(), v.ravel() * .98 + .01], 1), m, like, K)
        bpy.data.objects.remove(like)
    # eyes made by `human create`: one shell whose clear part is a glass mix
    for o in [o for o in obs if o.name in bpy.data.objects and o.type == "MESH" and "limbus_m" in o]:
        src = o.material_slots[0].material
        if "eye_white" not in bpy.data.materials:
            w = src.copy()
            w.name, t = "eye_white", w.node_tree
            b, out = next(n for n in t.nodes if n.type == "BSDF_PRINCIPLED"), next(n for n in t.nodes if n.type == "OUTPUT_MATERIAL")
            t.links.new(b.outputs[0], out.inputs["Surface"])
            c = material("eye_cornea", (0, 0, 0), .03)  # black: any colour here is a milky film over the pupil, the highlight stays white
            cb = next(n for n in c.node_tree.nodes if n.type == "BSDF_PRINCIPLED")
            cb.inputs["Alpha"].default_value, cb.inputs["IOR"].default_value = .12, 1.376
            c.surface_render_method = "BLENDED"
            # the cornea enlarged the iris like a lens; without refraction the pattern has to be drawn larger
            iris = bpy.data.materials.get("eye_iris")
            t = iris and iris.node_tree
            for n in [n for n in t.nodes if n.type == "TEX_COORD"] if t else []:
                q = t.nodes.new("ShaderNodeMapping")
                q.inputs["Scale"].default_value = (1 / 1.18,) * 3
                for to in [k.to_socket for k in n.outputs["Object"].links]:
                    t.links.new(q.outputs[0], to)
                t.links.new(n.outputs["Object"], q.inputs[0])
        disc = bpy.data.objects.get(o.name.replace("eye_", "iris_"))
        if disc:  # and it reaches further out, or a slanting view looks past its rim into the dark
            if disc.data.users > 1:
                disc.data = disc.data.copy()
            for v in disc.data.vertices:
                v.co.x, v.co.z = v.co.x * 1.14, v.co.z * 1.14
        me, lim = o.data, o["limbus_m"]
        del o["limbus_m"]  # split once: a second run leaves it alone
        me.materials.clear()
        me.materials.append(bpy.data.materials["eye_white"])
        c = o.copy()
        c.data = me.copy()
        c.name = c.data.name = o.name.replace("eye_", "cornea_")
        bpy.context.scene.collection.objects.link(c)
        c.data.materials.clear()
        c.data.materials.append(bpy.data.materials["eye_cornea"])
        import bmesh
        for q, clear_part in ((o, False), (c, True)):
            bm = bmesh.new()
            bm.from_mesh(q.data)
            gone = [f for f in bm.faces if ((ce := f.calc_center_median()).y < 0 and math.hypot(ce.x, ce.z) < lim) != clear_part]  # each face goes to one of the two
            bmesh.ops.delete(bm, geom=gone, context="FACES")
            bm.to_mesh(q.data)
            bm.free()
            unwrap(q)  # its front and back shared their texels
        rep[o.name] = "white and cornea are separate parts now"
    if not rep:
        raise SystemExit("nothing here needs converting: no strands, no layered eyes")
    spec = a.spec or str(spec_path(a.model))
    if a.spec and not Path(spec).is_file():
        raise SystemExit(f"no such file: {spec}")
    out = Path(a.out).resolve()
    out.parent.mkdir(parents=True, exist_ok=True)
    if Path(spec).is_file():
        j, have = json.loads(Path(spec).read_text(encoding="utf-8")), {o.name for o in meshes()}
        j["parts"] = {k: v for k, v in (j.get("parts") or {}).items() if k not in strand - have}
        soft = {k for k in have if k in rep or re.fullmatch("(eye|iris|cornea)_[lr]", k) or k in ("body", "outfit") or bpy.data.objects[k].get("m3d_garment")}  # what hair lies on or in; glasses and hats are not among it
        for k in have:
            if k.startswith("cornea_"):
                j["parts"][k] = {"closed": False, "floating": True, "intersects": ["body", k.replace("cornea", "eye"), k.replace("cornea", "iris")], "uniform_roughness": True}
            elif k in rep and k.startswith("eye_"):
                j["parts"][k] = {**(j["parts"].get(k) or {}), "closed": False}
            elif k in rep:
                p = j["parts"][k] = j["parts"].get(k) or {}
                p.setdefault("in_size", False)  # a person's height is measured to the crown, not to the hair
                p.update(closed=False, floating=True, uv_shared=True, loose_islands=True, uniform_roughness=True, self_intersects=True, intersects=sorted((soft | set(p.get("intersects", []))) - {k}))
                al = j.setdefault("allow", [])
                for c, why in (("uv_stretch", "cards of any length share the same painted locks"), ("faceting", "cards are narrow strips")):
                    if not any(x.get("check") == c and x.get("part") == k for x in al):
                        al.append({"check": c, "part": k, "why": why})
        keep_promises(out, j, spec)
        spec = spec_path(out).as_posix()
    else:
        spec = None
    bpy.ops.wm.save_as_mainfile(filepath=str(out), compress=True)
    result({"ok": True, "saved": str(out), "spec": spec, **({} if spec else {"warnings": ["no spec beside the model: lint will call the opened eyes and the cards faults. Pass --spec"]}), "converted": rep, "next": "shots of this file beside the source, then bake, then export"})


guarded(main)
