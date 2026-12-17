"""Make clothes that fit a rigged human: cut to length, loose by a given ease, draped, seamed and skinned.

  garment MODEL OUT.blend --kind shirt|trousers|skirt|shoes [--set sleeve=0.35 --set ease_mm=22 ...]
Run it once per garment in the order they are put on: trousers or skirt, then shoes, then the shirt that hangs over them.
For a shirt tucked in, make the shirt first. What a new garment covers of the older ones and of the undersuit is removed.
shirt     sleeve  0 a cap over the shoulder .. 1 wrist (0.35)   hem_m  below the hip joint (0.08)   neck_mm  wider and lower (0)
trousers  leg     0 crotch .. 1 ankle (1.0)  rise_m above the hip joint (0.10)
skirt     length  0 hip .. 1 ankle (0.5)     rise_m (0.12)   flare  extra half width at the hem in m (0.08)
shoes     sole_mm (22)  heel_mm hollow under the arch in front of the heel (6)  shaft_mm above the ankle joint (15)
          lifts the person by the sole: give --cameras FILE to get camera files that follow (FILE_shod.json)
all       ease_mm  air between body and cloth   bridge_mm  hollows the cloth spans instead of following
          fullness extra cloth that turns into folds (0.01)   bend  0.5 silk, 4 cotton, 15 denim (4)
          frames  of draping; 0 = none (40)   cell_mm (12)   thick_mm (1.2)   colour  r,g,b linear   rough (0.85)
The result is a plausible block, not a copy of a garment: fit ease, length and fullness to the reference with
`shots` + `compare --part`, then model collars, plackets, pockets and laces as parts of their own.
"""
import argparse, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
from common import *
import bmesh
from mathutils.bvhtree import BVHTree

ALL = dict(ease_mm=14, bridge_mm=30, fullness=.01, bend=4, frames=40, cell_mm=12, thick_mm=1.2, colour="0.12,0.16,0.22", rough=.85)
KIND = {"shirt": dict(ALL, sleeve=.35, hem_m=.08, neck_mm=0), "trousers": dict(ALL, leg=1., rise_m=.10, ease_mm=12, bridge_mm=18),
        "skirt": dict(ALL, length=.5, rise_m=.12, flare=.08, ease_mm=8, bridge_mm=60), "shoes": dict(ALL, sole_mm=22, heel_mm=6, shaft_mm=15, ease_mm=4, bridge_mm=22, frames=0, cell_mm=5, thick_mm=1.8, colour="0.03,0.03,0.035", rough=.45)}


# ---------------------------------------------------------------- distance fields

class Field:
    """Signed distance on a regular grid: the place where an offset or a bridge over a hollow is one subtraction."""

    def __init__(s, lo, hi, h):
        s.h, s.o = h, np.floor(np.asarray(lo) / h) * h
        s.n = np.ceil((np.asarray(hi) - s.o) / h).astype(int) + 1

    def of(s, V, T, reach):
        import openvdb as vdb
        t = vdb.createLinearTransform(voxelSize=s.h)
        g = vdb.FloatGrid.createLevelSetFromPolygons(((V - s.o)).astype(np.float32), triangles=T.astype(np.uint32), transform=t, halfWidth=float(reach / s.h + 3))
        a = np.zeros(s.n, np.float32)
        g.copyToArray(a, ijk=(0, 0, 0))
        return a

    def surface(s, A, iso=0.):
        import openvdb as vdb
        g = vdb.FloatGrid(float(A.max()))
        g.transform = vdb.createLinearTransform(voxelSize=s.h)
        g.copyFromArray(A.astype(np.float32))
        P, Q = g.convertToQuads(isovalue=float(iso))
        return P.astype(float) + s.o, Q.astype(int)

    def axis(s, k):
        return (s.o[k] + s.h * np.arange(s.n[k])).reshape([-1 if i == k else 1 for i in range(3)])


def tris(Q):
    return np.concatenate([Q[:, [0, 1, 2]], Q[:, [0, 2, 3]]])


def bridged(F, A, r, ease):
    """Grow by r, then shrink back to `ease`: hollows narrower than 2 r are spanned, the way cloth spans them."""
    P, Q = F.surface(A, r)
    return F.of(P, tris(Q), r + ease + 2 * F.h) + r - ease


def solid(obs, drop=None, low=None):
    """One closed triangle soup of the body and everything worn so far; a worn shirt counts down to the height low."""
    Vs, Ts, n = [], [], 0
    for o in obs:
        bm = bmesh.new()
        bm.from_object(o, bpy.context.evaluated_depsgraph_get())
        bm.transform(o.matrix_world)
        if drop:
            bmesh.ops.delete(bm, geom=[f for f in bm.faces if drop(c := f.calc_center_median()) or low and o.get("m3d_garment") == "shirt" and c.z < low], context="FACES")
        bmesh.ops.holes_fill(bm, edges=[e for e in bm.edges if e.is_boundary], sides=0)  # sockets and cuffs, or the inside leaks out
        bmesh.ops.triangulate(bm, faces=bm.faces)
        bm.verts.index_update()
        Vs.append(np.array([v.co[:] for v in bm.verts]))
        Ts.append(np.array([[v.index for v in f.verts] for f in bm.faces]) + n)
        n += len(Vs[-1])
        bm.free()
    return np.concatenate(Vs), np.concatenate(Ts)


# ---------------------------------------------------------------- cutting and sewing

def cut(bm, where, p, n):
    """Trim what lies beyond the plane, only among faces that `where` accepts."""
    G = [f for f in bm.faces if where(f.calc_center_median())]
    geom = list({*G, *[e for f in G for e in f.edges], *[v for f in G for v in f.verts]})
    bmesh.ops.bisect_plane(bm, geom=geom, dist=1e-5, plane_co=p, plane_no=n)
    p, n = Vector(p), Vector(n)
    bmesh.ops.delete(bm, geom=[f for f in bm.faces if where(c := f.calc_center_median()) and (c - p).dot(n) > 0], context="FACES")


def islands(bm):
    seen, all_ = set(), []
    for f in bm.faces:
        if f in seen:
            continue
        todo, isl = [f], []
        seen.add(f)
        while todo:
            g = todo.pop()
            isl.append(g)
            for e in g.edges:
                for k in e.link_faces:
                    if k not in seen:
                        seen.add(k)
                        todo.append(k)
        all_.append(isl)
    return all_


def keep_big(bm, share=1.):
    """Drop loose scraps; share 1 keeps the largest piece only."""
    I = islands(bm)
    n = max(map(len, I), default=0)
    bmesh.ops.delete(bm, geom=[f for i in I if len(i) < share * n for f in i], context="FACES")


def skin(o, src, rig):
    """Give each vertex the bone weights of the nearest place on the body, smoothed, at most four bones."""
    me = o.data
    bones = {b.name for b in rig.data.bones if b.use_deform}
    names = [g.name for g in src.vertex_groups if g.name in bones]
    col = {src.vertex_groups[n].index: i for i, n in enumerate(names)}
    W = np.zeros((len(src.data.vertices), len(names)), np.float32)
    for v in src.data.vertices:
        for g in v.groups:
            if g.group in col:
                W[v.index, col[g.group]] = g.weight
    P = np.array([src.matrix_world @ v.co for v in src.data.vertices])
    me0 = src.data
    me0.calc_loop_triangles()
    T = np.array([t.vertices[:] for t in me0.loop_triangles])
    bvh = BVHTree.FromPolygons(P.tolist(), T.tolist())
    X, K = np.array([o.matrix_world @ v.co for v in me.vertices]), np.zeros((len(me.vertices), len(names)), np.float32)
    for i, x in enumerate(X):
        q, _, t, _ = bvh.find_nearest(Vector(x))
        d = 1 / (np.linalg.norm(P[T[t]] - np.array(q), axis=1) + 1e-5)
        K[i] = (d / d.sum()) @ W[T[t]]
    E = np.array([e.vertices[:] for e in me.edges])
    for _ in range(6):  # nearest points jump between arm and chest; cloth does not
        S, c = np.zeros_like(K), np.zeros(len(K), np.float32)
        np.add.at(S, E[:, 0], K[E[:, 1]]); np.add.at(S, E[:, 1], K[E[:, 0]])
        np.add.at(c, E.ravel(), 1)
        K = .5 * K + .5 * S / np.maximum(c, 1)[:, None]
    o.vertex_groups.clear()
    gs = [o.vertex_groups.new(name=n) for n in names]
    top = np.argsort(-K, 1)[:, :4]
    for i in range(len(K)):
        w = K[i, top[i]]
        w = np.where(w > .01, w, 0)
        for j, x in zip(top[i], w / max(w.sum(), 1e-9)):
            if x > 0:
                gs[j].add([i], float(x), "REPLACE")
    m = o.modifiers.new("Armature", "ARMATURE")
    m.object, o.parent = rig, rig
    o.matrix_parent_inverse = rig.matrix_world.inverted()


def drape(o, colliders, pins, frames, fullness, bend):
    """Let the cloth fall. Rest lengths a little longer than the pattern give it something to fold."""
    sc = bpy.context.scene
    for c in colliders:
        c.modifiers.new("m3d_hit", "COLLISION")
        c.collision.thickness_outer, c.collision.cloth_friction = .002, 12
    g = o.vertex_groups.new(name="m3d_pin")
    for i, w in enumerate(pins):
        if w > 0:
            g.add([i], float(w), "REPLACE")
    m = o.modifiers.new("m3d_cloth", "CLOTH")
    s, k = m.settings, m.collision_settings
    s.quality, s.mass, s.air_damping = 8, .25, 2.
    s.tension_stiffness, s.compression_stiffness, s.shear_stiffness, s.bending_stiffness = 30, 15, 10, bend
    s.vertex_group_mass, s.pin_stiffness = "m3d_pin", 1.
    s.shrink_min = s.shrink_max = -fullness
    k.collision_quality, k.distance_min, k.use_self_collision, k.self_distance_min = 4, .003, True, .003
    sc.frame_start, sc.frame_end = 1, frames
    m.point_cache.frame_start, m.point_cache.frame_end = 1, frames
    for f in range(1, frames + 1):
        sc.frame_set(f)
    e = o.evaluated_get(bpy.context.evaluated_depsgraph_get())
    V = np.empty(len(o.data.vertices) * 3, np.float32)
    e.data.vertices.foreach_get("co", V)
    o.modifiers.remove(m)
    o.vertex_groups.remove(g)
    for c in colliders:
        c.modifiers.remove(c.modifiers["m3d_hit"])
    sc.frame_set(1)
    return V.reshape(-1, 3)


def clear_of(V, bvh, gap):
    """Push points that ended inside, or closer than `gap`, back out."""
    n = 0
    for i, p in enumerate(V):
        q, no, _, d = bvh.find_nearest(Vector(p))
        s = (Vector(p) - q).dot(no)
        if s < gap and d < .05:
            V[i] = np.array(q + no * gap)
            n += 1
    return n


def cloth_material(name, rgb, rough):
    m = material(name, rgb, rough)
    t = m.node_tree
    b = next(n for n in t.nodes if n.type == "BSDF_PRINCIPLED")
    co, nz, mr, bp, wv = (t.nodes.new(x) for x in ("ShaderNodeAttribute", "ShaderNodeTexNoise", "ShaderNodeMapRange", "ShaderNodeBump", "ShaderNodeTexNoise"))
    nz.inputs["Scale"].default_value, wv.inputs["Scale"].default_value = 35, 900
    co.attribute_name = "rest"  # where the cloth lay at rest: the weave must not swim when the person moves
    t.links.new(co.outputs["Vector"], nz.inputs["Vector"]); t.links.new(co.outputs["Vector"], wv.inputs["Vector"])
    mr.inputs["To Min"].default_value, mr.inputs["To Max"].default_value = max(0, rough - .07), min(1, rough + .07)
    t.links.new(nz.outputs[0], mr.inputs[0]); t.links.new(mr.outputs[0], b.inputs["Roughness"])
    t.links.new(wv.outputs[0], bp.inputs["Height"]); t.links.new(bp.outputs[0], b.inputs["Normal"])
    bp.inputs["Distance"].default_value, bp.inputs["Strength"].default_value = .0002, .5
    if rough > .6:
        b.inputs["Sheen Weight"].default_value, b.inputs["Sheen Roughness"].default_value = .15, .5
    return m


def main():
    ap = argparse.ArgumentParser(prog="garment", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("model")
    ap.add_argument("out")
    ap.add_argument("--kind", choices=list(KIND), required=True)
    ap.add_argument("--name", help="object name; default is the kind")
    ap.add_argument("--set", action="append", default=[], metavar="KEY=VALUE")
    ap.add_argument("--body", default="body")
    ap.add_argument("--spec", help="the model's spec; default <model>.spec.json. A copy for OUT is written with the garment in it")
    ap.add_argument("--cameras", action="append", default=[], help="shoes only: camera files solved before the person was raised; corrected copies are written as NAME_shod.json")
    ap.add_argument("--under", default="outfit", help="undersuit that is trimmed to end where this garment ends; none = leave it")
    a = ap.parse_args(argv())
    P = dict(KIND[a.kind])
    for x in a.set:
        k, _, v = x.partition("=")
        if k not in P:
            raise SystemExit(f"--set {k}: {a.kind} has {sorted(P)}")
        P[k] = v if k == "colour" else float(v)
    load(a.model)
    name, body, rig = a.name or a.kind, bpy.data.objects.get(a.body), next((o for o in bpy.context.scene.objects if o.type == "ARMATURE"), None)
    if not body or not rig:
        raise SystemExit("this needs a skinned body and its armature (`human create`)")
    if name in bpy.data.objects:
        raise SystemExit(f"{name} exists already: pass --name")
    if a.kind == "shoes" and any(o.get("m3d_garment") == "shoes" for o in bpy.context.scene.objects):
        raise SystemExit("the person wears shoes already, and stands on their soles: start from the file without them")
    rig.data.pose_position = "REST"
    bpy.context.view_layer.update()
    J = {k: np.array(rig.matrix_world @ b.bone.head_local) for k, b in joint_bones(rig).items()}
    under = bpy.data.objects.get(a.under)
    worn = [o for o in meshes() if o.type == "MESH" and o is not body and any(m.type == "ARMATURE" for m in o.modifiers) and o.get("m3d_garment")]
    for o in [body, *worn]:
        for m in o.modifiers:
            if m.type == "SUBSURF":
                m.show_viewport = False
    bpy.context.view_layer.update()
    base = [body] if a.kind == "shoes" else [body, *(w for w in worn if a.kind == "shirt" or w.get("m3d_garment") != "shoes")]  # cloth goes over the cloth already worn, a tucked shirt included
    def arm(c):  # hands that hang beside the hips are not hips
        for s in "lr":
            A, e = J["elbow_" + s], J["wrist_" + s] - J["elbow_" + s]
            t = (np.array(c) - A) @ e / (e @ e)
            if t > -.8 and np.linalg.norm(np.array(c) - A - t * e) < .13:
                return True
        return False
    hipz = (J["hip_l"][2] + J["hip_r"][2]) / 2
    tuck = hipz + P["rise_m"] - .03 if a.kind in ("trousers", "skirt") else None  # what a tucked shirt hangs below this goes, bar a rim
    V, T = solid(base, None if a.kind == "shirt" else arm, tuck and tuck - .045)
    h, ease, r, floor = P["cell_mm"] / 1000, P["ease_mm"] / 1000, P["bridge_mm"] / 1000, float(V[:, 2].min())
    up, cuts = np.array([0, 0, 1.]), []
    if a.kind == "shirt":
        for s in "lr":
            A, B, C = J["shoulder_" + s], J["elbow_" + s], J["wrist_" + s]
            l1, l2 = np.linalg.norm(B - A), np.linalg.norm(C - B)
            d = np.clip(P["sleeve"], .02, 1) * (l1 + l2)
            p, n = (A + (B - A) * d / l1, (B - A) / l1) if d < l1 else (B + (C - B) * (d - l1) / l2, (C - B) / l2)
            sg = np.sign(A[0])
            cuts.append((lambda c, sg=sg, x=abs(A[0]) * .9, u=(C - A) / np.linalg.norm(C - A), A=A: c.x * sg > x and np.linalg.norm(np.cross(np.array(c) - A, u)) < .16, p, n))
        off_arm = lambda c: min(np.linalg.norm(np.cross(np.array(c) - J["shoulder_" + s], (u := J["wrist_" + s] - J["shoulder_" + s]) / np.linalg.norm(u))) for s in "lr") > .1
        cuts.append((lambda c: c.z < J["waist"][2] and off_arm(c), [0, 0, hipz - P["hem_m"]], -up))
        k = P["neck_mm"] / 1000
        cuts.append((lambda c: abs(c.x) < abs(J["shoulder_l"][0]) * .9 and c.z > J["waist"][2] + .1, J["neck"] + [0, 0, .012 - k], np.array([0, -math.sin(.55), math.cos(.55)])))
        lo, hi = [V[:, 0].min(), V[:, 1].min(), hipz - P["hem_m"] - .05], [V[:, 0].max(), V[:, 1].max(), J["head"][2]]
    elif a.kind in ("trousers", "skirt"):
        top = [0, 0, hipz + P["rise_m"]]
        cuts.append((lambda c: True, top, up))
        ank = (J["ankle_l"][2] + J["ankle_r"][2]) / 2
        f = P["leg"] if a.kind == "trousers" else P["length"]
        end = (hipz - .09) * (1 - f) + (ank - .025) * f if a.kind == "trousers" else hipz * (1 - f) + ank * f
        cuts.append((lambda c: True, [0, 0, end], -up))
        wide = max(abs(J["hip_l"][0]), abs(J["ankle_l"][0]), abs(J["knee_l"][0])) + .16
        lo, hi = [-wide, V[:, 1].min(), end - .05], [wide, V[:, 1].max(), top[2] + .05]
    else:
        z = max(J["ankle_l"][2], J["ankle_r"][2]) + P["shaft_mm"] / 1000
        cuts.append((lambda c: True, [0, 0, z], up))
        lo, hi = [V[:, 0].min(), V[:, 1].min(), floor], [V[:, 0].max(), V[:, 1].max(), z + .05]
        low = V[V[:, 2] < z]
        lo[0], hi[0], lo[1], hi[1] = low[:, 0].min(), low[:, 0].max(), low[:, 1].min(), low[:, 1].max()
    pad = r + ease + (P.get("flare", 0)) + 4 * h
    F = Field(np.array(lo) - pad, np.array(hi) + pad, h)
    D = F.of(V, T, r + ease + 2 * h)
    if a.kind in ("trousers", "shoes"):  # one leg at a time: cloth spans the hollow of a knee, not the gap between the legs
        x = F.axis(0)
        G = np.minimum(bridged(F, np.maximum(D, -x), r, ease), bridged(F, np.maximum(D, x), r, ease))
        if a.kind == "trousers":  # above the crotch it is one tube again
            z = F.axis(2)
            G = np.where(z > hipz - .02, np.minimum(G, bridged(F, D, r, ease)), G)
    elif a.kind == "skirt":
        # every level is at least as wide as the one above it, and flares on top of that
        G = bridged(F, D, r, ease)
        z = F.axis(2).ravel()
        G = np.where((z > top[2] + 2 * h)[None, None], G.max(), G)
        G = np.minimum.accumulate(G[:, :, ::-1], 2)[:, :, ::-1] - (P["flare"] * np.clip((hipz - z) / max(hipz - end, 1e-6), 0, 1))[None, None]
    else:
        G = bridged(F, D, r, ease)
    for _ in range(2):  # voxel steps out of the field, so the cloth has no terraces
        for k in range(3):
            G = (np.roll(G, 1, k) + 2 * G + np.roll(G, -1, k)) / 4
    X, Q = F.surface(G, 0.)
    bm = bmesh.new()
    vs = [bm.verts.new(v) for v in X]
    for q in Q:
        try:
            bm.faces.new([vs[i] for i in q])
        except ValueError:
            pass
    for w, p, n in cuts:
        cut(bm, w, p, n)
    if a.kind != "shoes":
        keep_big(bm)
    bmesh.ops.remove_doubles(bm, verts=list({v for e in bm.edges if e.is_boundary for v in e.verts}), dist=h * .3)
    bmesh.ops.delete(bm, geom=[v for v in bm.verts if not v.link_faces], context="VERTS")
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    if not bm.faces:
        raise SystemExit("nothing is left after the cuts: check the lengths")
    for _ in range(6 if a.kind != "shoes" else 2):  # no voxel steps
        bmesh.ops.smooth_vert(bm, verts=[v for v in bm.verts if not v.is_boundary], factor=.5, use_axis_x=True, use_axis_y=True, use_axis_z=True)
    me = bpy.data.meshes.new(name)
    bm.to_mesh(me)
    bm.free()
    o = bpy.data.objects.new(name, me)
    bpy.context.scene.collection.objects.link(o)
    X = np.array([v.co[:] for v in me.vertices])
    # one closed skin around everything worn: the inner wall of a trouser leg must not push cloth inwards
    EP, EQ = F.surface(bridged(F, D, max(.012, 2.5 * h), .0), 0.)
    env = bpy.data.meshes.new("m3d_hull")
    env.from_pydata(EP.tolist(), [], EQ.tolist())
    hull = bpy.data.objects.new("m3d_hull", env)
    bpy.context.scene.collection.objects.link(hull)
    bm = bmesh.new()
    bm.from_mesh(env)
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    bm.to_mesh(env)
    bm.free()
    allbvh = BVHTree.FromPolygons([v.co[:] for v in env.vertices], [p.vertices[:] for p in env.polygons])
    out = np.mean([(Vector(p.center) - allbvh.find_nearest(p.center)[0]).dot(p.normal) for p in list(me.polygons)[::25]])
    if out < 0:
        me.flip_normals()
    # side seams: front and back panels meet beside the limb's axis
    rep = {}
    if a.kind != "shoes":
        if P["frames"] > 0:
            zt = X[:, 2].max()
            pin = np.clip(1 - (zt - X[:, 2]) / .035, 0, 1) if a.kind != "shirt" else np.zeros(len(X))
            X = drape(o, [hull], pin, int(P["frames"]), P["fullness"], P["bend"])
        rep["pushed_out"] = clear_of(X, allbvh, .003)
        me.vertices.foreach_set("co", X.astype(np.float32).ravel())
        me.update()
        c = np.array([p.center[:] for p in me.polygons])
        ax = np.zeros(len(c))
        for s in "lr":
            m = c[:, 0] * J["hip_" + s][0] > 0
            chain = [J["shoulder_" + s], J["elbow_" + s], J["wrist_" + s]] if a.kind == "shirt" else [J["hip_" + s], J["knee_" + s], J["ankle_" + s]]
            if a.kind == "shirt":
                xs = np.abs([q[0] for q in chain])
                ax[m] = np.interp(np.abs(c[m, 0]), [0, *xs], [J["waist"][1], *[q[1] for q in chain]])
            else:
                ax[m] = np.interp(c[m, 2], [q[2] for q in chain[::-1]], [q[1] for q in chain[::-1]])
        front = c[:, 1] < ax
        ef = {}
        for p in me.polygons:
            for k in p.edge_keys:
                ef.setdefault(k, []).append(p.index)
        split = (c[:, 0] > 0) if a.kind == "trousers" else np.zeros(len(c), bool)
        seams = [len(q := ef.get(e.key, [])) == 2 and (front[q[0]] != front[q[1]] or split[q[0]] != split[q[1]]) for e in me.edges]
        unwrap(o, seams)
    else:
        rep["pushed_out"] = clear_of(X, allbvh, .002)
        me.vertices.foreach_set("co", X.astype(np.float32).ravel())
        unwrap(o)
    bpy.data.objects.remove(hull)
    me.shade_smooth()
    rgb = tuple(float(x) for x in P["colour"].split(","))
    me.materials.append(cloth_material(name, rgb, P["rough"]))
    made, had = [o], {x.name for x in bpy.context.scene.objects}
    if a.kind == "shoes":
        from mathutils.geometry import convex_hull_2d
        sole, heel = P["sole_mm"] / 1000, P["heel_mm"] / 1000
        for s in "lr":
            sg = np.sign(J["ankle_" + s][0])
            L = X[(X[:, 0] * sg > 0) & (X[:, 2] < floor + .03)]
            H = L[convex_hull_2d([tuple(p) for p in L[:, :2]])][:, :2]
            t = np.r_[0, np.cumsum(np.linalg.norm(np.roll(H, -1, 0) - H, axis=1))]
            u = np.linspace(0, t[-1], 72, endpoint=False)
            R = np.stack([np.interp(u, t, np.r_[H[:, k], H[0, k]]) for k in (0, 1)], 1)
            for _ in range(3):
                R = (np.roll(R, 1, 0) + 2 * R + np.roll(R, -1, 0)) / 4
            mid = R.mean(0)
            R = mid + (R - mid) * (1 + .0025 / np.linalg.norm(R - mid, axis=1).mean())
            y0, y1 = R[:, 1].min(), R[:, 1].max()
            # rings from the ground up: rounded foot of the sole, its wall, and a lip hidden inside the upper
            rings = [(.96, -sole, 1), (.99, -sole + .0015, 1), (1, -sole + .004, 1), (1, .006, 0), (.985, .009, 0), (.9, .010, 0)]
            VV = np.concatenate([np.column_stack([mid + (R - mid) * k, np.full(len(R), floor + z)]) for k, z, _ in rings])
            toe = np.clip((y0 + .22 * (y1 - y0) - VV[:, 1]) / (.22 * (y1 - y0)), 0, 1) ** 2 * .008  # the toe lifts off the ground
            low = np.repeat([b for _, _, b in rings], len(R))
            VV[:, 2] += toe * low
            N, K = len(R), len(rings)
            Fq = [[i * N + j, i * N + (j + 1) % N, (i + 1) * N + (j + 1) % N, (i + 1) * N + j] for i in range(K - 1) for j in range(N)] + [list(range(N))[::-1], [(K - 1) * N + j for j in range(N)]]
            ms = bpy.data.meshes.new(f"{name}_sole_{s}")
            ms.from_pydata(VV.tolist(), [], Fq)
            so = bpy.data.objects.new(ms.name, ms)
            bpy.context.scene.collection.objects.link(so)
            bm = bmesh.new(); bm.from_mesh(ms); bmesh.ops.recalc_face_normals(bm, faces=bm.faces); bm.to_mesh(ms); bm.free()
            if heel:
                k = (y1 - y0) ** -1
                for v in ms.vertices:  # hollow under the arch: the ball and the heel carry the weight, both on the ground
                    if v.co.z < floor - .003:
                        u = (v.co.y - y0) * k
                        v.co.z += min(heel, .6 * sole) * float(np.clip((u - .42) / .08, 0, 1) * np.clip((.72 - u) / .03, 0, 1))
            unwrap(so)
            ms.shade_smooth()
            ms.materials.append(material(f"{name}_sole", (.04, .038, .035), .7) if f"{name}_sole" not in bpy.data.materials else bpy.data.materials[f"{name}_sole"])
            be = so.modifiers.new("bevel", "BEVEL")
            be.width, be.segments, be.limit_method = .001, 2, "ANGLE"
            made.append(so)
    for x in made:
        skin(x, body, rig)
        x["m3d_garment"] = a.kind
    if a.kind != "shoes":
        su = o.modifiers.new("smooth", "SUBSURF")
        su.levels = su.render_levels = 1
        o.modifiers.move(len(o.modifiers) - 1, 0)
    sd = o.modifiers.new("thickness", "SOLIDIFY")
    sd.thickness, sd.offset, sd.use_rim, sd.use_even_offset = P["thick_mm"] / 1000, 1, True, False
    o.modifiers.move(len(o.modifiers) - 1, 1 if a.kind != "shoes" else 0)
    Y = np.array([v.co[:] for v in me.vertices])
    under_left = bool(under)
    if a.kind != "shoes":
        rep["strands_laid_over_it"] = sum(lay_over(o, Y, [p.vertices[:] for p in me.polygons], P["thick_mm"] / 1000 + .002) for o in long_hair())
    skin_of = BVHTree.FromPolygons(Y.tolist(), [p.vertices[:] for p in me.polygons])
    for x in ([under] if under and a.under != "none" else []) + ([] if a.kind == "shoes" else [w for w in worn if w.get("m3d_garment") != "shoes"]):  # trousers hang over shoes
        # older cloth that lies under the new one: gone, except for a rim that runs up inside it
        N, hid = x.matrix_world.to_3x3(), set()
        P3 = [x.matrix_world @ v.co for v in x.data.vertices]
        nv = [(N @ v.normal).normalized() for v in x.data.vertices]
        for k, (p, nn) in enumerate(zip(P3, nv)):
            if skin_of.ray_cast(p - nn * .004, nn, .06)[0] is not None or (skin_of.find_nearest(p, .012)[0] is not None and a.kind != "shirt"):
                hid.add(k)
        bm = bmesh.new()
        bm.from_mesh(x.data)
        if x is under and a.kind in ("shirt", "trousers", "skirt"):  # its own long sleeves and legs do not belong under these
            keep = (lambda z: z < hipz) if a.kind == "shirt" else (lambda z: z > hipz + P["rise_m"] - .03)
            hid |= {k for k, p in enumerate(P3) if not keep(p.z)}
        elif tuck and x.get("m3d_garment") == "shirt":
            hid |= {k for k, p in enumerate(P3) if p.z < tuck and not arm(p)}  # a wide shirt hangs out of reach of the test above
        bm.verts.ensure_lookup_table()
        for _ in range(1 if x is under else 2):
            hid = {k for k in hid if all(e.other_vert(bm.verts[k]).index in hid for e in bm.verts[k].link_edges)}
        bmesh.ops.delete(bm, geom=[f for f in bm.faces if any(v.index in hid for v in f.verts)], context="FACES")
        keep_big(bm, .1)
        bmesh.ops.delete(bm, geom=[v for v in bm.verts if not v.link_faces], context="VERTS")
        rep.setdefault("faces_left_of", {})[x.name] = len(bm.faces)
        bm.to_mesh(x.data)
        bm.free()
        if not len(x.data.polygons):
            if x in worn:
                worn.remove(x)
            under_left = under_left and x is not under
            bpy.data.objects.remove(x)
    for x in [w for w in worn if w.get("m3d_garment") != "shoes"] if a.kind == "shoes" else []:  # trousers were cut for a bare ankle: out over the shoe
        M, out_ = x.matrix_world, P["thick_mm"] / 1000 + .002
        for _ in range(2):
            for v in x.data.vertices:
                p = M @ v.co
                q, no, _, d = skin_of.find_nearest(p, .025)
                if q is not None and (s := (p - q).dot(no)) < out_ and (p - q - no * s).length < .003:
                    v.co = M.inverted() @ (p + no * (out_ - s))
                    rep["pushed_over_shoes"] = rep.get("pushed_over_shoes", 0) + 1
    if a.kind != "shoes":  # draping is never twice the same: what stays of older cloth may stand out through the new one, so tuck it in
        sd.show_viewport = False
        bpy.context.view_layer.update()
        A = Arrays(o)
        sd.show_viewport = True
        new = BVHTree.FromPolygons(A.V.tolist(), A.T.tolist())
        for x in ([under] if under_left and a.under != "none" else []) + [w for w in worn if w.get("m3d_garment") != "shoes"]:
            M, deep = x.matrix_world, .003 + sum(m.thickness for m in x.modifiers if m.type == "SOLIDIFY")
            for _ in range(2):
                for v in x.data.vertices:
                    p = M @ v.co
                    q, no, _, d = new.find_nearest(p, .02)
                    if q is not None and (s := (p - q).dot(no)) > -deep and (p - q - no * s).length < .002:
                        v.co = M.inverted() @ (p - no * (s + deep))
                        rep["tucked_in"] = rep.get("tucked_in", 0) + 1
    if a.kind == "shoes":
        for x in [x for x in bpy.context.scene.objects if x.parent is None and x.type not in ("LIGHT", "CAMERA")]:
            x.location.z += P["sole_mm"] / 1000
        up = P["sole_mm"] / 1000
        rep["person_raised_mm"] = round(1000 * up, 2)
        for f in a.cameras:  # solved with bare feet on the floor: in the picture nothing moves, so the camera rises with the person
            j = json.loads(Path(f).read_text(encoding="utf-8"))
            for c in (j.get("cameras") or {"ref": j}).values():
                c["t"] = (np.array(c["t"]) - np.array(c["R"]) @ [0, 0, up]).tolist()
            if j.get("stage"):
                j["stage"][2] += up  # the lamps rise too
            j.pop("files", None)  # those pictures show the person without shoes
            q = Path(f).resolve().with_name(Path(f).stem + "_shod.json")
            q.write_text(json.dumps(j, indent=1), encoding="utf-8")
            rep.setdefault("cameras", []).append(str(q))
        if not a.cameras:
            rep["warnings"] = [f"the person now stands {1000 * up:.0f} mm higher: cameras solved before are that much too low. Pass them with --cameras to get _shod copies"]
    rig.data.pose_position = "POSE"
    for x in [body, *worn]:
        for m in x.modifiers:
            if m.type == "SUBSURF":
                m.show_viewport = True
    bpy.context.view_layer.update()
    for x in made:
        if any(len(p.vertices) > 4 for p in x.data.polygons):  # left by the cuts, and they would fold differently in every pose
            bm = bmesh.new()
            bm.from_mesh(x.data)
            bmesh.ops.triangulate(bm, faces=[f for f in bm.faces if len(f.verts) > 4])
            bm.to_mesh(x.data)
            bm.free()
        at = x.data.attributes.get("rest") or x.data.attributes.new("rest", "FLOAT_VECTOR", "POINT")
        at.data.foreach_set("vector", np.array([v.co for v in x.data.vertices], np.float32).ravel())
    spec, out = a.spec or str(spec_path(a.model)), Path(a.out).resolve()
    if a.spec and not Path(spec).is_file():
        raise SystemExit(f"no such file: {spec}")
    out.parent.mkdir(parents=True, exist_ok=True)
    if Path(spec).is_file():
        j = json.loads(Path(spec).read_text(encoding="utf-8"))
        have = {x.name for x in bpy.context.scene.objects}
        touch = {body.name, *[w.name for w in worn], *([under.name] if under and a.under != "none" and under_left else [])}
        for x in made:
            old = j.setdefault("parts", {}).get(x.name) or {}  # what somebody wrote about this garment before it was made stands
            j["parts"][x.name] = {"floating": True, "loose_islands": True, **({} if "_sole_" in x.name else {"deforms": True}), **old, "intersects": sorted(set(old.get("intersects") or []) | {k for k in have if k != x.name and (k in touch or k in [m.name for m in made]) and k not in old.get("touches", []) and x.name not in (j["parts"].get(k) or {}).get("touches", [])})}  # a pair that somebody limited keeps its limit
        gone = had - have
        j["parts"] = {k: v for k, v in j["parts"].items() if k != "outfit" or k not in gone}  # only the undersuit was never promised to anyone
        if gone & set(j["parts"]):
            rep.setdefault("warnings", []).append(f"{sorted(gone & set(j['parts']))} lay wholly under the new cloth and was removed, but the spec still asks for it: take it out of the spec if that is right")
        if a.kind == "shoes" and j.get("size_m"):
            rep.setdefault("warnings", []).append(f"size_m in the spec is left as it was: it must be the height with shoes on, {1000 * up:.0f} mm more than barefoot")
        keep_promises(out, j, spec)
    bpy.ops.wm.save_as_mainfile(filepath=str(out), compress=True)
    result({"ok": True, "saved": str(out), "made": {x.name: len(x.data.polygons) for x in made}, "settings": P, **rep, "next": "look at it from four sides; compare --part against the garment's matte; then pose-test --garments " + ",".join(x.name for x in made)})


guarded(main)
