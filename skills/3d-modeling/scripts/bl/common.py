"""Shared helpers for scripts that run inside Blender (bundled Python + numpy only)."""
import argparse
import hashlib
import json
import math
import sys
import traceback
from pathlib import Path

import bpy
import numpy as np
sys.path.append(str(Path(__file__).parent.parent / "host"))
import icc
from mathutils import Matrix, Vector

Z = np.array([0.0, 0.0, 1.0])
SAY = {}  # what a helper has to tell the caller: it goes into the result line


def _bad_arguments(parser, message):  # into the JSON result, where a caller looks, and not only on stderr
    raise SystemExit(f"{parser.prog}: {message}; see {parser.prog} --help")


argparse.ArgumentParser.error = _bad_arguments


def argv():
    return sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []


def result(obj, ok=None, code=None):
    """Print the JSON result line the runner looks for, then exit."""
    if ok is not None:
        obj = {"ok": ok, **obj}
    obj = {**obj, **SAY}
    print("@@" + json.dumps(obj, default=_plain), flush=True)
    sys.stdout.flush()
    import os
    os._exit(code if code is not None else (0 if obj.get("ok", True) else 1))


def _plain(x):
    if isinstance(x, np.generic):
        return x.item()
    if isinstance(x, np.ndarray):
        return x.tolist()
    return str(x)


def spec_path(model):
    return Path(Path(model).with_suffix("").as_posix() + ".spec.json")


def _leaves(spec):
    """A spec as {path: value}: each field of a part, each allowance and each other word is one promise."""
    F = {}
    for k, v in spec.items():
        if k == "parts":
            for n, q in (v or {}).items():
                F["parts", n] = {}
                for f, x in (q or {}).items():
                    if f == "intersects" and isinstance(x, list) and all(isinstance(m, str) for m in x):  # each permission by itself: one taken out by hand must not come back with the next
                        F.update({("parts", n, f, m): True for m in x})
                    else:
                        F["parts", n, f] = x
        elif k == "allow":
            for x in v or []:
                q = ("allow", str(x.get("check")), str(x.get("part")))
                while q in F:
                    q += ("+",)
                F[q] = x
        elif k != "carried":
            F[k,] = v
    return F


def keep_promises(out, new, src=None):
    """Write NEW, what a command promises about OUT, as OUT's spec, and return it. `carried` holds a hash of every promise that a command
    wrote. One that still has its hash is renewed, or goes when the model no longer makes it; one that somebody wrote, changed or took
    out stays so, and is named when the model has since changed it as well. SRC is the spec that NEW was made from."""
    b = spec_path(out)
    old = json.loads(b.read_text(encoding="utf-8")) if b.is_file() else {}
    tag = lambda x: hashlib.sha256(json.dumps(x, sort_keys=True).encode()).hexdigest()[:8]
    N, O, base = _leaves(json.loads(json.dumps(new, default=_plain))), _leaves(old), old.get("carried") or {}
    here = bool(src) and Path(src).resolve() == b.resolve()  # NEW holds every edit already: only its owner is asked
    R, C, odd = {}, {}, []
    for k in [*N, *[k for k in O if k not in N]]:
        s = " / ".join(k)
        mine = k in O and base.get(s) != tag(O[k])
        if here:
            if k in N:
                R[k] = N[k]
                if not (mine and N[k] == O[k]):
                    C[s] = tag(N[k])
                elif s in base:
                    C[s] = base[s]
        elif k not in N:
            if mine:
                R[k] = O[k]
                if s in base:
                    odd.append(s)
        elif k not in O and (s in base or k[0] == "parts" and k[:2] not in O and " / ".join(k[:2]) in base):  # taken out by hand
            C[s] = tag(N[k])
            if base.get(s, C[s]) != C[s]:
                odd.append(s)
        elif not mine or N[k] == O[k]:
            R[k] = N[k]
            if not mine:
                C[s] = tag(N[k])
            elif s in base:  # the model has come to what somebody wrote: it is still their word
                C[s] = base[s]
        else:
            R[k] = O[k]
            if s in base:
                C[s] = tag(N[k])
            if base.get(s) != tag(N[k]):
                if s in base:
                    odd.append(s)
    C.update({s: x for s, x in base.items() if s not in C and s not in {" / ".join(k) for k in O}})  # what was taken out by hand stays known as such
    odd += sorted({"parts / " + k[1] for k in R if k[0] == "parts" and len(k) > 2 and ("parts", k[1]) not in R})  # the model gave this part up, and somebody had written about it
    j = {"parts": {}}
    for k, v in R.items():
        if k[0] == "parts" and len(k) > 1:
            q = j["parts"].setdefault(k[1], {})
            if len(k) > 3:
                q[k[2]] = [*(q[k[2]] if isinstance(q.get(k[2]), list) else []), k[3]]
            elif len(k) > 2:
                q[k[2]] = v
        elif k[0] == "allow" and len(k) > 1:
            j.setdefault("allow", []).append(v)
        else:
            j[k[0]] = v
    b.write_text(json.dumps({**j, "carried": C}, indent=1), encoding="utf-8")
    if odd:
        SAY["spec_edits_kept"] = f"{b.name} was edited by hand where the model now says something else, and your words were kept: {odd}. Check them"
    return j


def carry_spec(model, out):
    """What was promised about a model is promised about the next file too."""
    a = spec_path(model)
    if a.is_file() and a.resolve() != spec_path(out).resolve():
        keep_promises(out, json.loads(a.read_text(encoding="utf-8")), a)


def promised(parts, name):
    """What the parts of a spec say of one object, by its name or by a pattern in `objects`."""
    import fnmatch
    return next((q or {} for n, q in (parts or {}).items() if fnmatch.fnmatchcase(name, (q or {}).get("objects", n))), {})


def guarded(fn):
    """Run a command's main; turn any exception into a readable result."""
    try:
        fn()
    except SystemExit as e:
        if e.code not in (0, None):
            result({"ok": False, "error": str(e.code)}, code=2)
        result({"ok": True})
    except Exception as e:
        result({"ok": False, "error": f"{type(e).__name__}: {e}", "where": traceback.format_exc().splitlines()[-6:]}, code=2)


def clear():
    for c in (bpy.data.objects, bpy.data.meshes, bpy.data.materials, bpy.data.cameras, bpy.data.lights, bpy.data.armatures, bpy.data.actions, bpy.data.curves):
        for x in list(c):
            c.remove(x)


def load(path, keep=False):
    """Load .blend/.glb/.gltf/.fbx/.obj/.stl/.ply; return the visible mesh-like objects."""
    p = Path(path)
    if not p.exists():
        raise FileNotFoundError(p)
    e = p.suffix.lower()
    if e == ".blend":
        bpy.ops.wm.open_mainfile(filepath=str(p), load_ui=False)
    else:
        if not keep:
            clear()
        op = {".glb": lambda: bpy.ops.import_scene.gltf(filepath=str(p)), ".gltf": lambda: bpy.ops.import_scene.gltf(filepath=str(p)),
              ".fbx": lambda: bpy.ops.wm.fbx_import(filepath=str(p)) if hasattr(bpy.ops.wm, "fbx_import") else bpy.ops.import_scene.fbx(filepath=str(p)),
              ".obj": lambda: bpy.ops.wm.obj_import(filepath=str(p)), ".stl": lambda: bpy.ops.wm.stl_import(filepath=str(p), global_scale=.001),  # STL carries no unit; printers and `export` take it as mm
             
              ".ply": lambda: bpy.ops.wm.ply_import(filepath=str(p))}.get(e)
        if not op:
            raise ValueError(f"unsupported format {e}")
        op()
        shapes = {b.custom_shape for o in bpy.data.objects if o.type == "ARMATURE" for b in o.pose.bones if b.custom_shape}
        for o in shapes:  # the glTF importer adds an icosphere per armature
            bpy.data.objects.remove(o)
    if bpy.context.object and bpy.context.object.mode != "OBJECT":
        bpy.ops.object.mode_set(mode="OBJECT")
    bpy.context.view_layer.update()
    return meshes()


def meshes():
    return [o for o in bpy.context.scene.objects if o.type in ("MESH", "CURVE", "SURFACE", "FONT", "META") and not o.hide_render]



def strand_objects():
    """Hair curves. They have no triangles, so `meshes` leaves them out."""
    return [o for o in bpy.context.scene.objects if o.type == "CURVES" and not o.hide_render]


def strand_points(o):
    P = np.empty(len(o.data.points) * 3, np.float32)
    o.data.position_data.foreach_get("vector", P)
    M = np.array(o.matrix_world)
    return P.reshape(-1, 3) @ M[:3, :3].T + M[:3, 3]


# joint: bone name in MPFB's default rig, game engines, Mixamo and Rigify; {s} = l or r, {S} = left or right
JOINTS = {"wrist": r"(wrist[._]{s}|hand[._]{s}|(?:mixamorig:?)?{S}hand)", "elbow": r"(lowerarm01[._]{s}|lowerarm[._]{s}|forearm[._]{s}|(?:mixamorig:?)?{S}forearm)",
          "shoulder": r"(upperarm01[._]{s}|upperarm[._]{s}|upper_arm[._]{s}|(?:mixamorig:?)?{S}arm)", "clavicle": r"(clavicle[._]{s}|shoulder[._]{s}|(?:mixamorig:?)?{S}shoulder)",
          "ankle": r"(foot[._]{s}|(?:mixamorig:?)?{S}foot)", "knee": r"(lowerleg01[._]{s}|calf[._]{s}|shin[._]{s}|(?:mixamorig:?)?{S}leg)", "hip": r"(upperleg01[._]{s}|thigh[._]{s}|(?:mixamorig:?)?{S}upleg)",
          "head": r"(mixamorig:?)?head", "neck": r"(neck01|neck_01|neck|(?:mixamorig:?)?neck)", "waist": r"(spine03|spine_02|spine\.00[23]|(?:mixamorig:?)?spine1)"}


def joint_bones(rig):
    """{"shoulder_l": bone, ..., "head": bone} for whatever this rig has."""
    import re
    out = {}
    for j, p in JOINTS.items():
        for s, S in (("l", "left"), ("r", "right")) if "{s}" in p else (("", ""),):
            m = next((b for b in rig.pose.bones if re.fullmatch(p.replace("{s}", s).replace("{S}", S), b.name, re.I)), None)
            if m:
                out[f"{j}_{s}" if s else j] = m
    return out


def pose_steps(pose):
    """Expand a pose to single joints, outermost first: each turn is about the world axes of the rest pose."""
    out = {}
    for k, (x, y, z) in pose.items():
        j = k[:-2] if k[-2:] in ("_l", "_r") else k
        if j not in JOINTS:
            raise SystemExit(f"pose: {k!r} is not one of {list(JOINTS)} (add _l or _r for one side)")
        if j != k:
            out[k] = (x, y, z)
        elif "{s}" in JOINTS[j]:
            out[j + "_l"], out[j + "_r"] = (x, y, z), (x, -y, -z)
        else:
            out[j] = (x, y, z)
    return [(k, out[k]) for j in JOINTS for k in (j, j + "_l", j + "_r") if k in out]


def long_hair():
    return [o for o in strand_objects() if not o.name.startswith(("brow", "lash", "stubble"))]


def strand_index(o):
    """For every point of a hair object its strand and its place on it; and each strand's length and first point."""
    ln = np.empty(len(o.data.curves), int)
    o.data.curves.foreach_get("points_length", ln)
    st = np.cumsum(ln) - ln
    c = np.repeat(np.arange(len(ln)), ln)
    return c, np.arange(ln.sum()) - st[c], ln, st


def set_strand_points(o, P):
    M = np.linalg.inv(np.array(o.matrix_world))
    o.data.position_data.foreach_set("vector", (P @ M[:3, :3].T + M[:3, 3]).astype(np.float32).ravel())
    o.data.update_tag()


def lay_over(o, Y, F, gap, only=None):
    """Lay strands that would run inside or under a surface over it. Y, F: the surface; gap: its thickness and some air.
    Returns how many strands moved. What lies above the surface's edge follows gently, so that no strand gets a kink."""
    from mathutils.bvhtree import BVHTree
    Y = np.asarray(Y, float)
    tree, top = BVHTree.FromPolygons(Y.tolist(), [list(dict.fromkeys(q)) for q in F]), Y[:, 2].max() + .01
    c, k, ln, st = strand_index(o)
    P = strand_points(o).astype(float)
    P0, layer = P.copy(), np.random.default_rng(0).uniform(0, .006, len(ln))
    for soft in (True, False):
        D = np.zeros_like(P)
        for i in np.where((P[:, 2] < top) & (k > 0) & (True if only is None else only))[0]:
            h, n, _, _ = tree.find_nearest(Vector(P[i]), .08)
            if h is None:
                continue
            v = Vector(P[i]) - h
            s = v.dot(n)
            if s < gap + layer[c[i]] and (v - n * s).length < .003:  # beyond an edge the nearest point says nothing about inside
                D[i] = n * (gap + layer[c[i]] - s)
        if soft:
            for j in range(int(ln.max()) - 2, 0, -1):
                i = (st + j)[ln > j + 1]
                a, b = np.linalg.norm(D[i], axis=1), D[i + 1] * .6
                D[i] = np.where((a < np.linalg.norm(b, axis=1))[:, None], b, D[i])
        P += D
    set_strand_points(o, P)
    return len(np.unique(c[np.linalg.norm(P - P0, axis=1) > .001]))


def hair_weights(P, rig, body):
    """Which bones hanging hair follows: P (strands, points, 3) at rest. The skull down to the jaw, then what it lies next to:
    neck, shoulders, back; never the arms. Returns bone names and (strands, points, bones), or None for hair too short to matter."""
    from mathutils.kdtree import KDTree
    J = joint_bones(rig)
    if "head" not in J or body is None or not len(body.vertex_groups):
        return None
    head, pivot = J["head"].name, float((rig.matrix_world @ J["head"].bone.head_local).z)
    low = P[..., 2] < pivot + .02
    if not low.any():
        return None
    up = {}
    for b in rig.data.bones:
        line = [b, *b.parent_recursive]
        arm = [i for i, q in enumerate(line) if q.name in {J[s].name for s in ("shoulder_l", "shoulder_r") if s in J}]
        up[b.name] = head if any(q.name == head for q in line) else line[arm[-1] + 1].name if arm and arm[-1] + 1 < len(line) else b.name
    names = [head] + sorted({n for b, n in up.items() if rig.data.bones[b].use_deform and n != head})
    W = np.zeros((len(body.data.vertices), len(names)), np.float32)
    col = {g.index: names.index(up[g.name]) for g in body.vertex_groups if g.name in up and up[g.name] in names}
    for v in body.data.vertices:
        for g in v.groups:
            if g.group in col:
                W[v.index, col[g.group]] += g.weight
    X = np.array([body.matrix_world @ v.co for v in body.data.vertices])
    ok = np.where((W.sum(1) > .5) & (X[:, 2] > P[..., 2].min() - .1))[0]
    kd = KDTree(len(ok))
    for i in ok:
        kd.insert(Vector(X[i]), int(i))
    kd.balance()
    K = np.zeros((*P.shape[:2], len(names)), np.float32)
    K[..., 0] = 1
    for i, j in zip(*np.where(low)):
        K[i, j] = W[[q[1] for q in kd.find_n(Vector(P[i, j]), 4)]].mean(0)
    for _ in range(6):  # nearest places jump from jaw to shoulder; hair does not
        K[:, 1:-1] = .5 * K[:, 1:-1] + .25 * (K[:, 2:] + K[:, :-2])
        K[:, -1] = .5 * (K[:, -1] + K[:, -2])
    return names, K / np.maximum(K.sum(2, keepdims=True), 1e-6)


def on_rig(o):
    """How the rig moves an object: "skin" by an armature modifier, "bone" as a whole, None not at all."""
    if any(m.type == "ARMATURE" and m.object and m.show_render for m in o.modifiers):
        return "skin"
    while o:
        if o.parent and o.parent_type == "BONE":
            return "bone"
        o = o.parent
    return None


def pose_key(pose):
    """A pose as text: the same turns give the same text, however they were written; "" is the rest pose."""
    S = [[k, [round(float(x), 2) + 0. for x in d]] for k, d in pose_steps(pose or {})]
    S = [s for s in S if any(s[1])]
    return json.dumps(S) if S else ""


def pose_of(obs, given):
    """The pose in which the model is seen: what --pose turned, what `human.body` built into the vertices, what the file's rig holds."""
    P = {pose_key(given)} | {o.get("m3d_pose", "") for o in obs}
    if not given:
        for g in {o.find_armature() for o in obs} - {None}:
            if g.data.pose_position == "POSE":
                M = {b.name: np.round(np.array(b.matrix_basis), 3) + 0. for b in g.pose.bones}
                P.add(json.dumps({k: m.tolist() for k, m in sorted(M.items()) if abs(m - np.eye(4)).max() > 2e-3} or "").strip('"'))
    P = sorted(P - {""})
    return hashlib.sha256("|".join(P).encode()).hexdigest()[:16] if P else None


def pose_rig(pose, strands=True):
    """Turn joints, from the rest pose. Strands cannot take an Armature modifier, so long ones are carried along here and laid over
    body and cloth again. That rewrites their points: a tool that saves the file passes strands=False."""
    from mathutils import Euler
    rig = next((o for o in bpy.context.scene.objects if o.type == "ARMATURE"), None)
    if not rig:
        raise SystemExit("--pose: this model has no armature")
    rig.data.pose_position, hair = "REST", []
    bpy.context.view_layer.update()
    body = bpy.data.objects.get("body")
    for o in long_hair() if strands else []:
        ln = strand_index(o)[2]
        if len(ln) and o.parent is rig and (ln == ln[0]).all():
            P = strand_points(o).astype(float).reshape(len(ln), ln[0], 3)
            K = hair_weights(P, rig, body)
            if K:
                hair.append((o, P, *K))
    rig.data.pose_position, have = "POSE", joint_bones(rig)
    for b in rig.pose.bones:
        b.matrix_basis.identity()
    bpy.context.view_layer.update()
    W = rig.matrix_world.to_3x3().normalized()
    for k, deg in pose_steps(pose):
        if k not in have:
            raise SystemExit(f"--pose: this rig has no bone for {k}; it has {sorted(have)}")
        b = have[k]
        rot = W.inverted() @ Euler([math.radians(d) for d in deg]).to_matrix() @ W
        h = b.matrix.copy()
        b.matrix = Matrix.Translation(h.translation) @ rot.to_4x4() @ Matrix.Translation(-h.translation) @ h
        bpy.context.view_layer.update()
    for o, P, names, K in hair:
        G = [np.array(rig.matrix_world @ rig.pose.bones[n].matrix @ rig.data.bones[n].matrix_local.inverted() @ rig.matrix_world.inverted()) for n in names]
        Q = sum(K[..., [i]] * (P @ g[:3, :3].T + g[:3, 3]) for i, g in enumerate(G)).reshape(-1, 3)
        set_strand_points(o, Q)
        free = (K[..., 0] < .99).ravel()
        for x in [body] + [x for x in meshes() if x.get("m3d_garment") or x.name == "outfit"]:
            solid = [m for m in x.modifiers if m.type == "SOLIDIFY" and m.show_viewport]
            for m in solid:
                m.show_viewport = False
            bpy.context.view_layer.update()
            A = Arrays(x)
            lay_over(o, A.V, A.T.tolist(), .002 + sum(m.thickness for m in solid), free)
            for m in solid:
                m.show_viewport = True
    bpy.context.view_layer.update()


def pictured(mats):
    """True when some input is read through a UV map: a print, a scanned cloth, a pattern that follows the UVs."""
    return any(n.type in ("TEX_IMAGE", "UVMAP") or n.type == "TEX_COORD" and n.outputs["UV"].is_linked for m in mats if m and m.node_tree for n in m.node_tree.nodes)


def unwrap(o, seams=None):
    me = o.data
    if seams is not None:
        me.attributes.new("uv_seam", "BOOLEAN", "EDGE") if "uv_seam" not in me.attributes else None
        for e, s in zip(me.edges, seams):
            e.use_seam = bool(s)
    for x in bpy.context.view_layer.objects:
        x.select_set(False)
    o.hide_set(False)
    o.select_set(True)
    bpy.context.view_layer.objects.active = o
    bpy.ops.object.mode_set(mode="EDIT")
    bpy.ops.mesh.select_all(action="SELECT")
    bpy.ops.uv.smart_project(island_margin=.004) if seams is None else bpy.ops.uv.unwrap(method="ANGLE_BASED", margin=.004)
    bpy.ops.object.mode_set(mode="OBJECT")


def four_bones(o):
    """What engines take for each vertex. The object must be active."""
    bpy.ops.object.vertex_group_limit_total(group_select_mode="BONE_DEFORM", limit=4)
    bpy.ops.object.vertex_group_normalize_all(group_select_mode="BONE_DEFORM", lock_active=False)


def own_materials(o):
    """Give an object its own mesh and materials, so that a change to them stays on this object."""
    if o.data.users > 1:
        o.data = o.data.copy()
    new = {}
    for s in o.material_slots:
        m = s.material
        if m and m.users > 1 + m.use_fake_user and any(q is not o and m in [t.material for t in q.material_slots] for q in bpy.data.objects):
            s.material = new[m] = new.get(m) or m.copy()


def thicken(o, keep=False):
    """Apply a live Solidify and give the cloth's inside and its rim room of their own on the UV map.

    Live, the modifier copies the outside's UVs: a bake then writes both sides into the same texels, and the rim gets none.
    keep: leave the old UV map in place, still the one that pictures are read through; the new map, `m3d_thick`, becomes the active one."""
    sd = next((m.name for m in o.modifiers if m.type == "SOLIDIFY"), None)
    if not sd or not o.data.uv_layers:
        return False
    if o.data.shape_keys:
        raise SystemExit(f"{o.name} has shape keys and a live Solidify: apply the thickness before making the keys")
    if o.data.users > 1:
        o.data = o.data.copy()
    for x in bpy.context.view_layer.objects:
        x.select_set(False)
    o.hide_set(False)
    o.select_set(True)
    bpy.context.view_layer.objects.active = o
    for m in list(o.modifiers)[:o.modifiers.find(sd)]:
        if m.type != "ARMATURE":
            if m.type == "SUBSURF":
                m.levels = m.render_levels
            bpy.ops.object.modifier_apply(modifier=m.name)
    if len(o.vertex_groups) > 4 and any(m.type == "ARMATURE" for m in o.modifiers):  # subdividing blends more bones into a vertex than engines take
        four_bones(o)
    n, nv, nl = len(o.data.polygons), len(o.data.vertices), len(o.data.loops)
    bpy.ops.object.modifier_apply(modifier=sd)
    me = o.data
    if len(me.polygons) < 2 * n or len(me.vertices) != 2 * nv:
        return True  # rim only, or another solidify mode
    me.calc_loop_triangles()
    X, C, N = np.empty(6 * nv, np.float32), np.empty(3 * len(me.polygons), np.float32), np.empty(3 * len(me.polygons), np.float32)
    me.vertices.foreach_get("co", X); me.polygons.foreach_get("center", C); me.polygons.foreach_get("normal", N)
    X, C, N = X.reshape(-1, 3), C.reshape(-1, 3), N.reshape(-1, 3)
    uv = np.empty(2 * len(me.loops), np.float32)
    lay = src = next((l for l in me.uv_layers if l.active_render), me.uv_layers.active)
    lay.uv.foreach_get("vector", uv)
    uv = uv.reshape(-1, 2)
    T = np.array([t.loops[:] for t in me.loop_triangles if t.polygon_index < n])
    e, f = uv[T[:, 1]] - uv[T[:, 0]], uv[T[:, 2]] - uv[T[:, 0]]
    area = sum(p.area for p in me.polygons[:n])
    uv[:2 * nl] *= math.sqrt(area / max(float(np.abs(e[:, 0] * f[:, 1] - e[:, 1] * f[:, 0]).sum() / 2), 1e-12))  # in metres now
    A = np.array([p.area for p in me.polygons[:n]])
    first_is_out = float((((C[:n] - np.average(C[:n], 0, A)) * N[:n]).sum(1) * A).sum()) >= 0  # on a flat sheet either side will do
    inner = np.s_[nl:2 * nl] if first_is_out else np.s_[:nl]
    uv[inner] = uv[inner] * .35 + [3, 0]  # seen at the cuffs and the neck, if at all
    at, todo = {}, {}
    for p in me.polygons[2 * n:]:
        v = [k for k in p.vertices if k < nv]
        if len(v) == 2:
            todo[p.index] = v
            for k in v:
                at.setdefault(k, []).append(p.index)
    row = 0
    while todo:  # the rim as strips of at most 30 cm
        q, (s, _) = next(iter(todo.items()))
        u = 0.0
        while q is not None and u < .3:
            a, b = todo.pop(q)
            t = b if a == s else a
            w = u + float(np.linalg.norm(X[t] - X[s]))
            for l in me.polygons[q].loop_indices:
                k = me.loops[l].vertex_index
                uv[l] = [u if k % nv == s else w, 6 + .01 * row + (float(np.linalg.norm(X[k] - X[k - nv])) if k >= nv else 0)]
            u, s = w, t
            q = next((k for k in at[s] if k in todo), None)
        row += 1
    if keep:
        if len(me.uv_layers) > 7:
            raise SystemExit(f"{o.name} has {len(me.uv_layers)} UV maps and Blender holds 8: remove one, so that the cloth's inside can get its own")
        src = src.name
        lay = me.uv_layers.new(name="m3d_thick", do_init=False)
        me.uv_layers.active, me.uv_layers[src].active_render = lay, True
    me.uv_layers.active = lay  # the one that gets packed
    lay.uv.foreach_set("vector", uv.astype(np.float32).ravel())
    bpy.ops.object.mode_set(mode="EDIT")
    bpy.ops.mesh.select_all(action="SELECT")
    bpy.ops.uv.select_all(action="SELECT")
    bpy.ops.uv.pack_islands(rotate=True, scale=True, margin_method="FRACTION", margin=.002)
    bpy.ops.object.mode_set(mode="OBJECT")
    return True


def light_rig(rig):
    """Light the scene with {"env": [r,g,b], "suns": [{"dir": towards the light, "rgb", "angle_deg"}]} and nothing else."""
    sc = bpy.context.scene
    for o in [o for o in bpy.data.objects if o.type == "LIGHT" and o.name.startswith("m3d_sun")]:
        bpy.data.objects.remove(o)
    for o in sc.objects:
        if o.type == "LIGHT":
            o.hide_render = True
    w = sc.world = bpy.data.worlds.get("m3d_sky") or bpy.data.worlds.new("m3d_sky")
    if not w.node_tree:
        w.use_nodes = True
    b = next(n for n in w.node_tree.nodes if n.type == "BACKGROUND")
    b.inputs[0].default_value, b.inputs[1].default_value = (*rig["env"], 1), 1
    for s in rig["suns"]:
        l = bpy.data.lights.new("m3d_sun", "SUN")
        e = max(max(s["rgb"]), 1e-9)
        l.energy, l.color, l.angle = e, [x / e for x in s["rgb"]], math.radians(s.get("angle_deg", 12))
        o = bpy.data.objects.new("m3d_sun", l)
        sc.collection.objects.link(o)
        o.rotation_euler = Vector(s["dir"]).to_track_quat("Z", "Y").to_euler()


def surface(m):
    """The Principled node that feeds the output directly, or None for a mixed shader."""
    if not m or not m.node_tree:
        return None, None
    o = next((n for n in m.node_tree.nodes if n.type == "OUTPUT_MATERIAL" and n.is_active_output), None)
    s = o.inputs["Surface"] if o else None
    b = s.links[0].from_node if s and s.is_linked else None
    return (b, o) if b and b.type == "BSDF_PRINCIPLED" else (None, o)


def shaders(m):
    """The Principled nodes that reach the output in use, the nearest first. One that hangs loose in the tree shows nowhere."""
    o = surface(m)[1]
    todo, seen = [o] if o else [], []
    while todo:
        n = todo.pop(0)
        if n not in seen:
            seen.append(n)
            todo += [l.from_node for s in n.inputs for l in s.links]
    return [n for n in seen if n.type == "BSDF_PRINCIPLED"]


def hair_colour(m):
    """Linear colour that makes cards look like a head of strands with this shader: fitted on matched renders at melanin 0.2 to 0.95."""
    h = next((n for n in m.node_tree.nodes if n.type == "BSDF_HAIR_PRINCIPLED"), None) if m and m.node_tree else None
    if not h:
        b = next(iter(shaders(m)), None)
        return np.array(b.inputs["Base Color"].default_value[:3]) if b else np.array([.05, .03, .02])
    if h.parametrization == "COLOR":
        return np.array(h.inputs["Color"].default_value[:3])
    mel, red = h.inputs["Melanin"].default_value, h.inputs["Melanin Redness"].default_value
    q = -math.log(max(1 - mel, 1e-4))
    s = q * (1 - red) * np.array([.506, .841, 1.653]) + q * red * np.array([.343, .733, 1.924])
    return np.clip(.019 + 1.995 * np.exp(-4.96 * np.sqrt(s)), 0, .8)


def one_tile(ob, A, layer):
    """Stop before a picture is made for faces that it cannot hold: it covers the 0..1 square and nothing else."""
    uv = A.uv[layer][A.TL]
    out = len(np.unique(A.TP[((uv < -1e-4) | (uv > 1 + 1e-4)).any((1, 2))]))
    if out:
        raise SystemExit(f"{ob.name}: {out} of {len(A.PN)} faces reach outside the 0..1 square of the UV map {layer!r}; they would stay bare or repeat what lies inside it. Pack the islands into the square. Where a picture repeats on purpose, keep that map for it (a UV Map node names it), and make a second, packed one the map for render")


def texels(uv, size):
    """(texel index, triangle, barycentric) for every texel centre covered by a UV triangle, plus a one-texel rim."""
    P = uv * size
    lo, hi = np.floor(P.min(1) - 1).astype(int), np.ceil(P.max(1) + 1).astype(int)
    lo, hi = np.clip(lo, 0, size), np.clip(hi, 0, size)
    w, h = hi[:, 0] - lo[:, 0], hi[:, 1] - lo[:, 1]
    n = w * h
    out = []
    order = np.argsort(n)
    k = 0
    while k < len(order):  # blocks of triangles, so that large UV faces do not exhaust memory
        j = k + max(1, np.searchsorted(np.cumsum(n[order[k:]]), 4_000_000))
        t = order[k:j]
        k = j
        c = n[t]
        i = np.repeat(t, c)
        if not len(i):
            continue
        q = np.arange(len(i)) - np.repeat(np.cumsum(c) - c, c)
        x, y = lo[i, 0] + q % np.maximum(w[i], 1), lo[i, 1] + q // np.maximum(w[i], 1)
        a, b, d = P[i, 0], P[i, 1], P[i, 2]
        X = np.stack([x + .5, y + .5], 1)
        den = (b[:, 0] - a[:, 0]) * (d[:, 1] - a[:, 1]) - (b[:, 1] - a[:, 1]) * (d[:, 0] - a[:, 0])
        ok = np.abs(den) > 1e-12
        den = np.where(ok, den, 1)
        v = ((X[:, 0] - a[:, 0]) * (d[:, 1] - a[:, 1]) - (X[:, 1] - a[:, 1]) * (d[:, 0] - a[:, 0])) / den
        u = ((b[:, 0] - a[:, 0]) * (X[:, 1] - a[:, 1]) - (b[:, 1] - a[:, 1]) * (X[:, 0] - a[:, 0])) / den
        B = np.stack([1 - v - u, v, u], 1)
        pad = .75 / np.sqrt(np.maximum(np.abs(den), 1e-6))
        ok &= (B > -np.minimum(pad, 1)[:, None]).all(1)
        out.append((y[ok] * size + x[ok], i[ok], B[ok]))
    if not sum(len(o[0]) for o in out):
        raise SystemExit("no face of this object lies inside the 0..1 square of its UV map: unwrap it, or move its UV tile there")
    ix, tr, B = (np.concatenate([o[k] for o in out]) for k in range(3))
    inside = B.min(1)
    o = np.lexsort((-inside, ix))
    f = np.r_[True, np.diff(ix[o]) > 0]
    clear = inside > .02  # well inside a triangle, so neighbours along an edge do not count
    n = np.bincount(ix[clear], minlength=1)
    return ix[o][f], tr[o][f], B[o][f], float((n > 1).sum() / max((n > 0).sum(), 1))


class Arrays:
    """World-space triangles of one evaluated object."""

    def __init__(self, ob, dg=None):
        dg = dg or bpy.context.evaluated_depsgraph_get()
        ev = ob.evaluated_get(dg)
        me = ev.to_mesh()
        self.name = ob.name
        n = len(me.vertices)
        v = np.empty(n * 3, np.float32)
        me.vertices.foreach_get("co", v)
        M = np.array(ob.matrix_world)
        self.V = v.reshape(-1, 3).astype(float) @ M[:3, :3].T + M[:3, 3]
        me.calc_loop_triangles()
        t = len(me.loop_triangles)
        self.T = _get(me.loop_triangles, "vertices", t * 3, np.int32).reshape(-1, 3)
        self.TL = _get(me.loop_triangles, "loops", t * 3, np.int32).reshape(-1, 3)
        self.TP = _get(me.loop_triangles, "polygon_index", t, np.int32)
        if np.linalg.det(M[:3, :3]) < 0:
            self.T, self.TL = self.T[:, ::-1], self.TL[:, ::-1]
        self.E = _get(me.edges, "vertices", len(me.edges) * 2, np.int32).reshape(-1, 2)
        self.PN = _get(me.polygons, "loop_total", len(me.polygons), np.int32)
        self.PM = _get(me.polygons, "material_index", len(me.polygons), np.int32)
        self.PS = _get(me.polygons, "use_smooth", len(me.polygons), bool)
        self.uv = {}
        for l in me.uv_layers:
            self.uv[l.name] = _get(l.data, "uv", len(me.loops) * 2, np.float32).reshape(-1, 2)
        self.uv_active = "m3d_thick" if "m3d_thick" in self.uv else next((l.name for l in me.uv_layers if l.active_render), None)  # see thicken
        self.mats = [s.material for s in ob.material_slots]
        ev.to_mesh_clear()

    def normals(self):
        a, b, c = (self.V[self.T[:, i]] for i in range(3))
        n = np.cross(b - a, c - a)
        ar = np.linalg.norm(n, axis=1)
        return n / np.maximum(ar, 1e-30)[:, None], ar / 2


def _get(coll, attr, n, dt):
    a = np.empty(n, dt)
    if n:
        coll.foreach_get(attr, a)
    return a


def gpu():
    """Turn Cycles GPU on; factory settings leave it on CPU."""
    import os
    s = bpy.context.scene
    try:
        if os.environ.get("M3D_CPU"):
            raise RuntimeError("the processor was asked for")
        pr = bpy.context.preferences.addons["cycles"].preferences
        for kind in ("OPTIX", "CUDA", "HIP", "METAL", "ONEAPI"):
            try:
                pr.compute_device_type = kind
            except TypeError:
                continue
            pr.get_devices()
            d = [x for x in pr.devices if x.type == kind]
            if d:
                for x in pr.devices:
                    x.use = x.type == kind
                s.cycles.device = "GPU"
                return f"{kind}: {d[0].name}"
    except Exception:
        pass
    s.cycles.device = "CPU"
    return "CPU"


# Cameras are stored the OpenCV way: x right, y down, z forward, X_cam = R X + t, pixels from the top left.
def set_camera(cam, ob=None):
    """Make the scene camera match a camera dict {size, f | ortho_px_per_m, R, t, pp?}."""
    s = bpy.context.scene
    w, h = cam["size"]
    s.render.resolution_x, s.render.resolution_y, s.render.resolution_percentage = int(w), int(h), 100
    s.render.pixel_aspect_x = s.render.pixel_aspect_y = 1
    if ob is None:
        ob = bpy.data.objects.new("m3d_cam", bpy.data.cameras.new("m3d_cam"))
        s.collection.objects.link(ob)
    c = ob.data
    R, t = np.array(cam["R"], float), np.array(cam["t"], float)
    M = np.eye(4)
    M[:3, :3] = R.T @ np.diag([1, -1, -1])
    M[:3, 3] = -R.T @ t
    ob.matrix_world = Matrix(M.tolist())
    c.sensor_fit, c.sensor_width = "HORIZONTAL", 36.0
    px, py = cam.get("pp") or (w / 2, h / 2)
    c.shift_x, c.shift_y = -(px - w / 2) / w, (py - h / 2) / w
    if cam.get("ortho_px_per_m"):
        c.type, c.ortho_scale = "ORTHO", w / cam["ortho_px_per_m"]
    else:
        c.type, c.lens = "PERSP", cam["f"] * 36.0 / w
    z = [float(R[2] @ np.array(o.matrix_world @ Vector(q)) + t[2]) for o in s.objects if o.type in ("MESH", "CURVES", "CURVE", "SURFACE", "FONT", "META") and not o.hide_render for q in o.bound_box]
    far = max([1e-3, *z]) * 2  # t[2] is the depth of the world origin, which says nothing about the subject
    c.clip_start, c.clip_end = max(far * 1e-4, min(z, default=0) * .5), far
    s.camera = ob
    return ob


def look(eye, target, f, size, up=Z):
    eye, target = np.asarray(eye, float), np.asarray(target, float)
    z = target - eye
    z /= np.linalg.norm(z)
    if abs(z @ up) > 0.999:
        up = np.array([0.0, 1.0, 0.0])
    x = np.cross(z, up)
    x /= np.linalg.norm(x)
    R = np.stack([x, np.cross(z, x), z])
    return {"size": list(size), "f": float(f), "R": R.tolist(), "t": (-R @ eye).tolist()}


def project(cam, X):
    C = np.asarray(X, float) @ np.array(cam["R"]).T + np.array(cam["t"])
    w, h = cam["size"]
    pp = np.array(cam.get("pp") or (w / 2, h / 2))
    if cam.get("ortho_px_per_m"):
        return C[:, :2] * cam["ortho_px_per_m"] + pp, C[:, 2]
    return cam["f"] * C[:, :2] / C[:, 2:] + pp, C[:, 2]


def bounds(arrs):
    P = np.concatenate([a.V for a in arrs if len(a.V)])
    return P.min(0), P.max(0)


def material(name, color=(0.8, 0.8, 0.8), rough=0.5, metallic=0.0):
    m = bpy.data.materials.new(name)
    if not m.node_tree:
        m.use_nodes = True
    b = next(n for n in m.node_tree.nodes if n.type == "BSDF_PRINCIPLED")
    b.inputs["Base Color"].default_value = (*color, 1)
    b.inputs["Roughness"].default_value = rough
    b.inputs["Metallic"].default_value = metallic
    return m


def read_photo(path):
    """read_png for a picture whose colours count."""
    if icc.refuse(path):
        raise SystemExit(icc.refuse(path))
    return read_png(path)


def read_png(path):
    """Image file -> float array (h, w, 4), top row first, stored values unchanged."""
    im = bpy.data.images.load(str(Path(path).resolve()), check_existing=False)  # Blender reads a bare path from the open .blend's folder
    im.colorspace_settings.name = "Non-Color"
    w, h = im.size
    a = np.empty(w * h * 4, np.float32)
    im.pixels.foreach_get(a)
    bpy.data.images.remove(im)
    a = a.reshape(h, w, 4)[::-1]
    # Blender ignores the rotation a phone writes into its pictures; the tools outside Blender apply it
    return {2: lambda x: x[:, ::-1], 3: lambda x: x[::-1, ::-1], 4: lambda x: x[::-1], 5: lambda x: x.swapaxes(0, 1), 6: lambda x: np.rot90(x, -1),
            7: lambda x: np.rot90(x, 2).swapaxes(0, 1), 8: np.rot90}.get(icc.turn(path), lambda x: x)(a)
