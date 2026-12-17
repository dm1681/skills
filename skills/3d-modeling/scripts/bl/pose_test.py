"""Bend a rigged model through a range of motion and measure what breaks, before anyone animates it.

Each test turns one joint (and its mirror) by a normal human amount, then reports:
  volume     change of the skinned body as a whole
  collapse   part of the skin around the joint squeezed under a quarter of its rest area
  turned     part of that skin whose faces point the wrong way: the surface folded through itself
  poke       how far a garment sinks below the patch of body it covers, at rest and in each pose
  dead       a joint that turns while the skin it should carry stays where it was
  stray      vertices that move although nothing near them should (weights leaking to the wrong bone)
--out DIR also renders each pose in clay, from the front and from behind (NAME.png, NAME_rear.png).
A rig without human joints gets its bones turned 25 degrees about two axes: the 40 that carry the most skin, 30 vertices or more. --poses FILE replaces all of it:
  [{"name": "hood open", "bone": "hood", "axis": "X", "degrees": -60}, ...]   world axes; a mirror bone (.L/.R, left/right) turns along
"""
import argparse, re, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
from common import *

# bone name patterns (MPFB default, game_engine, mixamo, rigify), axis in world space for the left side, degrees
TESTS = [("arms down", r"^(upperarm01|upperarm|(?:mixamorig:?)?leftarm|upper_arm)[._]?l?$", "Y", 45), ("arms up", r"^(upperarm01|upperarm|(?:mixamorig:?)?leftarm|upper_arm)[._]?l?$", "Y", -70),
         ("arms forward", r"^(upperarm01|upperarm|(?:mixamorig:?)?leftarm|upper_arm)[._]?l?$", "Z", -80),
         ("elbow bend", r"^(lowerarm01|lowerarm|(?:mixamorig:?)?leftforearm|forearm)[._]?l?$", "FLEX", 120),
         ("sit", r"^(upperleg01|thigh|(?:mixamorig:?)?leftupleg)[._]?l?$", "X", -90), ("leg to side", r"^(upperleg01|thigh|(?:mixamorig:?)?leftupleg)[._]?l?$", "Y", -40),
         ("knee bend", r"^(lowerleg01|calf|(?:mixamorig:?)?leftleg|shin)[._]?l?$", "X", 120), ("foot point", r"^(foot|(?:mixamorig:?)?leftfoot)[._]?l?$", "X", 35),
         ("head turn", r"^(head|(?:mixamorig:?)?head)$", "Z", 45), ("head down", r"^(head|(?:mixamorig:?)?head)$", "X", 35), ("jaw open", r"^jaw$", "X", 18)]


VOLUME, COLLAPSED, TURNED, POKE = 6, 5, 6, 4  # limits in %, %, % and mm; a sound MakeHuman body turns 3.5% when it sits


def vol(V, T):
    a, b, c = (V[T[:, i]] for i in range(3))
    return abs(float(np.einsum("ij,ij->i", a, np.cross(b, c)).sum() / 6))


def tri(V, T):
    n = np.cross(V[T[:, 1]] - V[T[:, 0]], V[T[:, 2]] - V[T[:, 0]])
    return n, np.linalg.norm(n, axis=1) / 2


def carries(o, bones):
    ids = {g.index for g in o.vertex_groups if g.name in bones}
    return bool(ids) and any(g.weight > .2 and g.group in ids for v in o.data.vertices for g in v.groups)


def main():
    ap = argparse.ArgumentParser(prog="pose-test", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("model")
    ap.add_argument("--spec", help="default: <model>.spec.json beside the model")
    ap.add_argument("--body", help="name of the skinned body; default: `body`, or else the skinned mesh with the most vertices")
    ap.add_argument("--garments", default="", help="comma list of skinned objects that must stay outside the body; default: every other skinned mesh")
    ap.add_argument("--out", help="render each pose here")
    ap.add_argument("--poses", help="JSON list of poses to use instead")
    ap.add_argument("--skip", default="", help="comma list of poses this model will never take")
    a = ap.parse_args(argv())
    obs = load(a.model)
    rig = next((o for o in bpy.context.scene.objects if o.type == "ARMATURE"), None)
    if not rig:
        raise SystemExit("no armature in this file")
    rig.hide_viewport = rig.hide_render = False
    rig.hide_set(False)
    rig.data.pose_position = "POSE"
    if rig.animation_data:
        rig.animation_data.action = None
    sk = [o for o in obs if o.type == "MESH" and any(m.type == "ARMATURE" for m in o.modifiers)]
    if not sk:
        raise SystemExit("no skinned mesh")
    body = bpy.data.objects[a.body] if a.body else next((o for o in sk if o.name == "body"), None) or max(sk, key=lambda o: len(o.data.vertices))
    hairy = r"lash|brow|hair|braid|pony.?tail|wig|(?<![a-z])bun(?![a-z])"
    inner = re.compile(r"teeth|tongue|eye|iris|cornea|" + hairy, re.I)
    gar = [bpy.data.objects[n] for n in a.garments.split(",") if n] or [o for o in sk if o is not body and not inner.search(o.name)]
    unseen = sorted(o.name for o in bpy.context.scene.objects if not o.hide_render and (o.type == "CURVES" or o.type == "MESH" and re.search(hairy, o.name, re.I)))
    for o in obs:  # measure the cage: subdivision only hides a collapse
        for m in o.modifiers:
            if m.type in ("SUBSURF", "MULTIRES"):
                m.show_viewport = False
    for b in rig.pose.bones:
        b.matrix_basis.identity()
        b.rotation_mode = "QUATERNION"
    bpy.context.view_layer.update()
    r0 = Arrays(body)
    T, v0 = r0.T, vol(r0.V, r0.T)
    n0, ar0 = tri(r0.V, T)
    H = float(np.ptp(r0.V, 0).max())
    g0 = {o.name: Arrays(o).V for o in gar}
    # skin removed under the clothes leaves an open body: its volume means nothing, and cloth there has no skin to sink into
    w_, at = np.unique(np.round(r0.V, 5), axis=0, return_inverse=True)
    e = np.sort(at.ravel()[np.concatenate([T[:, [0, 1]], T[:, [1, 2]], T[:, [2, 0]]])], 1)
    e, k = np.unique(e[e[:, 0] != e[:, 1]], axis=0, return_counts=True)
    rim = float(np.linalg.norm(w_[e[k == 1, 0]] - w_[e[k == 1, 1]], axis=1).sum())
    is_open = rim > .3 * H
    from mathutils.bvhtree import BVHTree
    from mathutils import Matrix, Quaternion

    # each garment point is judged against the patch of body it covers at rest, so a natural crease is not a fault
    f = Path(a.spec) if a.spec else spec_path(a.model)
    J = json.loads(f.read_text(encoding="utf-8")).get("parts", {}) if a.spec or f.is_file() else {}
    named = [n for n in a.garments.split(",") if n]
    still = [o.name for o in obs if o.type == "MESH" and not o.hide_render and not on_rig(o)]
    stay = [n for n in still if n in named or promised(J, n).get("deforms")]
    rest = BVHTree.FromPolygons(r0.V.tolist(), T.tolist())
    near = {n: [rest.find_nearest(Vector(p)) for p in V] for n, V in g0.items()}
    own_tri = {n: np.array([q[2] for q in Q]) for n, Q in near.items()}
    over_skin = {n: np.array([abs((p - q[0]).normalized().dot(q[1])) > .9 and q[3] < .015 or q[3] < .001 for p, q in zip(map(Vector, g0[n]), Q)]) if is_open else np.ones(len(Q), bool) for n, Q in near.items()}

    def poke(V):
        out, (n, ar) = {}, tri(V, T)
        n = n / np.maximum(2 * ar, 1e-15)[:, None]
        for o in gar:
            k = own_tri[o.name]
            h = ((Arrays(o).V - V[T[k]].mean(1)) * n[k]).sum(1)
            h = h[over_skin[o.name]]
            out[o.name] = round(float(max(0, -np.percentile(h, .5))) * 1000, 1) if len(h) else None  # no skin left under it to measure against
        return out
    p0 = poke(r0.V)
    bones = {b.name.lower(): b for b in rig.pose.bones}
    rows, bad, skipped, tests, auto, limited = [], [], [], TESTS, False, []
    if a.poses:
        J = json.loads(Path(a.poses).read_text(encoding="utf-8"))
        lost = [x["bone"] for x in J if x["bone"].lower() not in bones]
        if lost:
            raise SystemExit(f"--poses: no such bones {lost}; have {sorted(b.name for b in rig.pose.bones)[:80]}")
        tests = [(x["name"], re.escape(x["bone"].lower()) + "$", x["axis"].upper(), x["degrees"]) for x in J]
    elif sum(any(re.match(p, n) for n in [*bones, *(re.sub("right", "left", re.sub(r"([._])r$", r"\1l", n)) for n in bones)]) for _, p, _, _ in TESTS) < 4:  # a lost left side is no other kind of rig
        own, gn = {}, {g.index: g.name for g in body.vertex_groups}
        for v in body.data.vertices:
            for g in v.groups:
                if g.weight > .3:
                    own[gn[g.group]] = own.get(gn[g.group], 0) + 1
        big = sorted([n for n, k in own.items() if k >= 30 and n.lower() in bones], key=lambda n: -own[n])[:40]
        auto = True
        tests = [(f"{n} {x}", re.escape(n.lower()) + "$", x, 25) for n in big for x in "XY"]
    W3 = rig.matrix_world.to_3x3().normalized()
    joints = {b.name: j for j, b in joint_bones(rig).items()}

    def limb(q):
        """Which way the part that this bone carries runs: to the next joint, as imported bones may point anywhere."""
        j = joints.get(q.name, "")
        n = {"elbow": "wrist", "shoulder": "elbow", "hip": "knee", "knee": "ankle"}.get(j[:-2])
        e = next((b.head for b in q.children_recursive if n and joints.get(b.name) == n + j[-2:]), q.tail)
        return (rig.matrix_world.to_3x3() @ (e - q.head)).normalized()
    if a.out:
        Path(a.out).mkdir(parents=True, exist_ok=True)
        sc = bpy.context.scene
        sc.render.engine = "BLENDER_WORKBENCH"
        sc.display.shading.light, sc.display.shading.show_cavity = "STUDIO", True
        sc.render.film_transparent = True
        c = (r0.V.min(0) + r0.V.max(0)) / 2
        eyes = [(x, look(c + np.array(e) * H * .95, c, 1100, (700, 800))) for x, e in (("", [.9, -1.8, .25]), ("_rear", [-.9, 1.8, .25]))]
    if any(v is not None and v > POKE for v in p0.values()):
        bad.append("rest")
    bad += [f"{n}: no armature modifier, so it stays behind in every pose" for n in stay]
    if len(body.data.vertices) != len(r0.V):
        raise SystemExit(f"a modifier of {body.name} changes its vertices (Mirror, Solidify ...): apply it first, or the weights cannot be read")
    for name, pat, ax, deg in tests:
        if name in [x.strip() for x in a.skip.split(",")]:
            continue
        hit = [b for n, b in bones.items() if re.match(pat, n)]
        if not hit:
            skipped.append(name)
            continue
        b = hit[0]
        mate = bones.get(re.sub(r"left", "right", re.sub(r"([._])l$", r"\1r", b.name.lower())))
        todo = [(b, 1)] + ([(mate, -1 if ax in "YZ" else 1)] if mate and mate is not b else [])
        left = (rig.matrix_world @ b.head).x >= 0 or len(todo) == 1
        held = []
        pair = re.search(r"left|[._]l$", b.name.lower())
        if pair and len(todo) == 1 and not a.poses and not auto:
            held.append(f"{b.name} has no mirror bone: the other side was not tested")
        swing = {}
        for q, s in todo:
            h, way = q.matrix.copy(), limb(q)
            if ax == "FLEX":  # an elbow closes to the front, however the arm hangs
                rot = Matrix.Rotation(math.radians(deg), 3, way.cross(Vector((0, -1, 0))))
            else:
                rot = Matrix.Rotation(math.radians(deg * s * (1 if left else -1) if ax in "YZ" and len(todo) == 2 else deg), 3, ax)
            rot = (W3.inverted() @ rot @ W3).to_4x4()  # world axes, however the armature itself is turned
            want = Matrix.Translation(h.translation) @ rot @ Matrix.Translation(-h.translation) @ h
            q.matrix = want
            bpy.context.view_layer.update()
            swing[q.name] = round(math.degrees(way.angle(limb(q))))
            off = math.degrees(want.to_quaternion().rotation_difference(q.matrix.to_quaternion()).angle)
            if min(off, 360 - off) > 5:
                held.append(f"{q.name} did not take the turn, {min(off, 360 - off):.0f} degrees short: a constraint or driver holds it")
        if auto and held:  # nobody asked for this turn: a hinge that is limited on purpose is no fault
            limited.append(name)
            for q, _ in todo:
                q.matrix_basis.identity()
            bpy.context.view_layer.update()
            continue
        V = Arrays(body).V
        n, ar = tri(V, T)
        mv = np.linalg.norm(V - r0.V, axis=1)
        ratio = ar / np.maximum(ar0, 1e-12)
        dead, side = held, {}
        for q, _ in todo:
            turned = np.zeros(len(T), bool)
            ids = {g.index for g in body.vertex_groups if g.name in {q.name, *[c.name for c in q.children_recursive]}}
            wv = np.array([sum(g.weight for g in v.groups if g.group in ids) for v in body.data.vertices])
            wt = wv[T].mean(1)
            hd = np.array(rig.matrix_world @ q.bone.head_local)
            z = (wt > .03) & (np.linalg.norm(r0.V[T].mean(1) - hd, axis=1) < .12 * H)
            G = np.array(rig.matrix_world @ q.matrix @ q.bone.matrix_local.inverted() @ rig.matrix_world.inverted())
            s = wv > .2  # soft weights are fine: skin should make its share of the turn
            if not s.any():
                if not any(carries(o, {q.name, *[c.name for c in q.children_recursive]}) for o in sk if o is not body):
                    dead.append(f"no skin follows {q.name}")
            elif np.median(mv[s]) < .3 * np.median(wv[s] * np.linalg.norm(r0.V[s] @ G[:3, :3].T + G[:3, 3] - r0.V[s], axis=1)):
                dead.append(f"{q.name} turns and its skin stays behind")
            Q = (rig.matrix_world @ q.matrix @ q.bone.matrix_local.inverted() @ rig.matrix_world.inverted()).to_quaternion()
            for k in range(5):  # a face should turn with its share of the joint
                s = z & (np.clip((wt * 5).astype(int), 0, 4) == k)
                M = np.array(Quaternion().slerp(Q, (k + .5) / 5).to_matrix())
                turned[s] = ((n0[s] @ M.T) * n[s]).sum(1) < -.2 * np.linalg.norm(n0[s], axis=1) * np.linalg.norm(n[s], axis=1)
            za = float(ar0[z].sum())  # each side by itself: a sound elbow must not water down a broken one
            side[q.name] = [round(100 * float((ar0 * (z & m)).sum()) / za, 2) for m in (ratio < .25, turned)] if za else None
        col, flip = (max((v[i] for v in side.values() if v), default=None) for i in (0, 1))
        dv = 100 * (vol(V, T) / v0 - 1) if v0 else 0.0
        pk = poke(V)
        # a vertex across the body from every posed bone should stay put
        heads = np.array([rig.matrix_world @ q.bone.head_local for q, _ in todo])
        far = np.min([np.linalg.norm(r0.V - h, axis=1) for h in heads], 0)
        chain = set()
        for q, _ in todo:
            chain |= {q.name, *[c.name for c in q.children_recursive]}
        idx = {g.index for g in body.vertex_groups if g.name in chain}
        stray = 0
        if len(body.data.vertices) == len(V):
            own = np.array([sum(g.weight for g in v.groups if g.group in idx) for v in body.data.vertices])
            stray = int(((own > .02) & (own < .6) & (far > .28 * H) & (mv > .02 * H)).sum())
        fails = [f"volume {dv:+.1f}%"] * (abs(dv) > VOLUME and not is_open) + [f"{col or 0:.1f}% of the skin at the joint collapsed"] * ((col or 0) > COLLAPSED) + [f"{flip or 0:.1f}% of the skin at the joint turned over"] * ((flip or 0) > TURNED) + [f"{k} sinks {v} mm into the body" for k, v in pk.items() if v is not None and v > POKE] + [f"{stray} vertices pulled from far away"] * (stray > 20) + dead
        rows.append({"pose": name, "bone": b.name, "degrees": deg, "limb_swings_deg": swing, "volume_pct": None if is_open else round(dv, 1), "collapsed_pct": col, "turned_pct": flip, "collapsed_turned_by_bone": side, "poke_mm": pk, "stray": stray, "fails": fails})
        if fails:
            bad.append(name)
        if a.out:
            for x, e in eyes:
                set_camera(e)
                bpy.context.scene.render.filepath = str((Path(a.out) / (re.sub(r"[^\w.-]+", "_", name) + x + ".png")).resolve())
                bpy.ops.render.render(write_still=True)
        for q, _ in todo:
            q.matrix_basis.identity()
        bpy.context.view_layer.update()
    if not auto and not a.poses:
        bad += [f"{s}: no bone found, so not tested" for s in skipped if s not in ("jaw open", "foot point")]
    result({"ok": not bad and bool(rows), "rest_poke_mm": p0, "body": body.name, "garments": [o.name for o in gar], "failed": bad, "poses": rows, "skipped_no_bone": skipped, "skipped_by_request": [x.strip() for x in a.skip.split(",") if x.strip()], **({"not_moved_by_the_rig": still} if still else {}), **({"held_by_constraints": limited, "held_note": "not tested: turn these with --poses, within what their constraints allow"} if limited else {}), "not_judged": unseen, "renders": a.out, **({"open_body": "large holes, as when covered skin was removed: volume is not judged, and sinking only where skin remains. Test the full body before removing any"} if is_open else {}),
            "note": "numbers catch tearing and leaks; look at the renders, front and rear, for shoulders, elbows and the seat, where candy-wrapping can pass. Nothing here judges hair: look at it in a head turn with `shots --pose`"})


guarded(main)
