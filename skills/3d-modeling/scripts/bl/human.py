"""Adult human from the MPFB / MakeHuman base (CC0 mesh, targets and rigs).

  human basis  OUT.npz  [--groups head,nose,...] [--macro JSON]   base + every morph target, for face-fit, wrap and search
  human create OUT.blend [--basis B.npz] [--weights W.json] [--verts V.npz] [--look LOOK.json] [--rig default]
  human names  [--like nose]                                      list target names

W.json   {"weights": {"nose/nose-hump-incr": 0.4, ...}}  from face-fit, search or by hand; each 0..1
V.npz    V = (19158, 3) vertices in base order, from wrap
LOOK.json  any of these, defaults shown by `human create --look defaults -`:
  skin {tone, redness, oil, freckles, stubble}  eye {iris, iris2, pupil_mm}  brow {density, length_mm, colour}
  lash {length_mm, density}  hair {length_mm: {top, side, back, front}, part, comb, lift, curl, volume_mm, density, melanin, redness}
  outfit "bodysuit" | "none"
Also importable from a search build script:  import human; human.body(basis, weights) -> object
"""
import argparse, gzip, importlib, re, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
from common import *

NBODY, NALL, S = 13380, 19158, 0.1  # body vertices come first in the base; MakeHuman decimetres to metres
FACE = "head,forehead,eyebrows,eyes,nose,mouth,cheek,chin,ears,neck"
BODY = "torso,hip,stomach,buttocks,pelvis,arms,hands,legs,feet,neck,breast"
MACROS = {"gender-male": dict(gender=1.0), "gender-female": dict(gender=0.0), "age-older": dict(age=1.0), "weight-max": dict(weight=1.0), "weight-min": dict(weight=0.0),
          "muscle-max": dict(muscle=1.0), "muscle-min": dict(muscle=0.0), "height-max": dict(height=1.0), "height-min": dict(height=0.0),
          "proportions-ideal": dict(proportions=1.0), "proportions-uncommon": dict(proportions=0.0),
          "race-asian": dict(race=dict(asian=1.0, african=0.0, caucasian=0.0)), "race-african": dict(race=dict(asian=0.0, african=1.0, caucasian=0.0)),
          "race-caucasian": dict(race=dict(asian=0.0, african=0.0, caucasian=1.0))}
LOOK = {"skin": {"tone": [0.47, 0.29, 0.21], "redness": 0.5, "oil": 0.5, "freckles": 0.0, "stubble": 0.0},
        "eye": {"iris": [0.10, 0.055, 0.025], "iris2": [0.22, 0.12, 0.05], "pupil_mm": 3.5},
        "brow": {"density": 1.0, "length_mm": 8, "colour": None},
        "lash": {"length_mm": 9, "density": 1.0},
        "hair": {"length_mm": {"top": 90, "side": 45, "back": 50, "front": 100}, "part": "left", "comb": [1.0, 0.5], "lift": 0.35, "curl": 0.15, "volume_mm": 9, "density": 1.0, "melanin": 0.8, "redness": 0.3},
        "outfit": "bodysuit"}

PIVOT = {"wrist": "joint-@-hand", "elbow": "joint-@-elbow", "shoulder": "joint-@-shoulder", "clavicle": "joint-@-clavicle", "ankle": "joint-@-ankle", "knee": "joint-@-knee", "hip": "joint-@-upper-leg", "head": "joint-head", "neck": "joint-neck", "waist": "joint-spine-3"}


# ---------------------------------------------------------------- MPFB access

def find_mpfb(root=False):
    """Turn MPFB on inside this factory-settings session and return its module name."""
    import addon_utils
    names = [m.__name__ for m in addon_utils.modules() if m.__name__.split(".")[-1] == "mpfb"] or ["bl_ext.user_default.mpfb", "bl_ext.blender_org.mpfb"]
    for n in names:
        try:
            if n not in bpy.context.preferences.addons:
                bpy.ops.preferences.addon_enable(module=n)
            m = importlib.import_module(n)
            return (n, Path(m.__file__).parent) if root else n
        except Exception:
            continue
    raise RuntimeError("MPFB is not installed. Ask before installing it: `blender --online-mode --command extension install --sync --enable mpfb` with online access on, or extensions.blender.org/add-ons/mpfb")


def service(name):
    return getattr(importlib.import_module(f"{find_mpfb()}.services.{name.lower()}"), name)


def key_array(k, n):
    x = np.empty(n * 3, np.float64)
    k.data.foreach_get("co", x)
    return x.reshape(-1, 3)


def macro_mesh(macro, keep=False):
    """MPFB's base at a macro setting (gender, age, weight ...), as vertices at rest."""
    H, T = service("HumanService"), service("TargetService")
    m = T.get_default_macro_info_dict()
    for k, v in macro.items():
        m[k] = {**m["race"], **v} if k == "race" else v
    if m["age"] < 0.5:
        raise SystemExit("age below 0.5 (25 years) is refused: this tool builds adults only")
    o = H.create_human(macro_detail_dict=m, feet_on_ground=False)
    n, kb = len(o.data.vertices), o.data.shape_keys.key_blocks
    b = key_array(kb[0], n)
    V = b + sum(((key_array(k, n) - b) * k.value for k in kb[1:]), np.zeros_like(b))
    if keep:
        return V, o
    bpy.data.objects.remove(o)
    return V


def build_basis(groups, macro):
    ok = (FACE + "," + BODY).split(",")
    if set(groups) - set(ok):  # other folders hold whole bodies, children among them
        raise SystemExit(f"--groups: choose from {ok}, or face, body, all")
    n, root = find_mpfb(True)
    root = root / "data" / "targets"
    V, o = macro_mesh(macro, keep=True)
    names, D = [], []
    for g in groups:
        for f in sorted((root / g).glob("*.target.gz")):
            rows = [p for p in (ln.split() for ln in gzip.open(f, "rt", encoding="utf-8")) if len(p) == 4 and p[0].isdigit()]
            if not rows:
                continue
            d, full = np.array([[float(x) for x in r[1:]] for r in rows]) * S, np.zeros((len(V), 3), np.float32)
            full[[int(r[0]) for r in rows]] = np.stack([d[:, 0], -d[:, 2], d[:, 1]], 1)  # y-up to z-up
            D.append(full)
            names.append(f"{g}/{f.name[:-10]}")
    # prove the axis convention against MPFB's own loader
    i = next((k for k, x in enumerate(names) if np.abs(D[k]).max() > 1e-3), None)
    if i is not None:
        t = service("TargetService").load_target(o, str(root / (names[i] + ".target.gz")), weight=1.0)
        e = np.abs(key_array(t, len(V)) - key_array(o.data.shape_keys.key_blocks[0], len(V)) - D[i]).max()
        if e > 1e-5:
            raise RuntimeError(f"target axes disagree with MPFB by {e:.2e} m: this MPFB version changed its format")
    base = dict(macro)
    for k, kw in MACROS.items():
        D.append((macro_mesh({**base, **kw}) - V).astype(np.float32))
        names.append("macro/" + k)
    F = np.array([(list(p.vertices) * 2)[:4] if len(p.vertices) == 3 else list(p.vertices) for p in o.data.polygons], np.int32)
    vg = {g.index: g.name for g in o.vertex_groups}
    G = {}
    for v in o.data.vertices:
        for g in v.groups:
            if not vg[g.group].startswith("joint") or re.sub("-[lr]-", "-@-", vg[g.group]) in PIVOT.values():
                G.setdefault(vg[g.group], []).append(v.index)
    rig = service("HumanService").add_builtin_rig(o, "default")  # whose weights let `body` take the reference's pose
    P, ix = {}, {g.name: g.index for g in o.vertex_groups}
    for j, b in joint_bones(rig).items():
        own, w = {ix[c.name] for c in [b, *b.children_recursive] if c.name in ix}, np.zeros(len(V), np.float32)
        for v in o.data.vertices:
            t = sum(g.weight for g in v.groups if vg.get(g.group) is None)
            w[v.index] = sum(g.weight for g in v.groups if g.group in own) / t if t else 0
        P["pose_" + j] = w
    bpy.data.objects.remove(rig)
    bpy.data.objects.remove(o)
    return {"V": V, "F": F, "D": np.array(D, np.float32), "names": np.array(names), "macro": json.dumps(macro), **P, **{"vg_" + k: np.array(v, np.int32) for k, v in G.items()}}


def spread(B, w):
    """The same weights under the basis' own names: what is named without l-/r- goes to both sides."""
    names, W = {str(n): i for i, n in enumerate(B["names"])}, {}
    for k, x in (w or {}).items():
        hit = [k] if k in names else [n for n in names if re.sub(r"/[lr]-", "/", n) == k]
        if not hit:
            raise SystemExit(f"no target {k!r}; list them with `human names --like ...`. A slider from `search` needs `weights()` in its build script")
        if x < 0 and k.startswith("macro/"):
            raise SystemExit(f"{k}: {x} would run the {k[6:].split('-')[0]} past the other end of its range; these weights start at 0")
        for n in hit:
            W[n] = W.get(n, 0) + x
    return W


def shape(B, w):
    """Vertices for a {target name: weight} dictionary."""
    names = {str(n): i for i, n in enumerate(B["names"])}
    V = B["V"].astype(float).copy()
    for n, x in spread(B, w).items():
        V += x * B["D"][names[n]]
    return V


PAIRS = (("incr", "decr"), ("up", "down"), ("out", "in"), ("forward", "backward"), ("convex", "concave"), ("max", "min"), ("male", "female"), ("ideal", "uncommon"))


def sliders(names):
    """{"torso/torso-scale-depth": (name for above 0, name for below 0)} for every pair of opposite targets."""
    have = {re.sub(r"/[lr]-", "/", str(n)) for n in names} | {str(n) for n in names}
    return {n[:-len(a) - 1]: (n, n[:-len(a)] + b) for n in sorted(have) for a, b in PAIRS if n.endswith("-" + a) and n[:-len(a)] + b in have}


def targets(B, p):
    """Search parameters as target weights: "torso__torso-scale-depth": -0.4 becomes "torso/torso-scale-depth-decr": 0.4."""
    S, out = sliders(B["names"]), {}
    for k, v in p.items():
        k = k.replace("__", "/")
        out[S[k][v < 0] if k in S else k] = abs(v) if k in S else v
    return out


def posed(B, V, pose):
    """Turn joints on an unrigged body, with the default rig's weights and the joints where this shape has them."""
    from mathutils import Euler
    V = V.copy()
    for k, deg in pose_steps(pose):
        j, side = (k[:-2], k[-1]) if k[-2] == "_" else (k, "")
        g = "vg_" + PIVOT[j].replace("@", side)
        if "pose_" + k not in B or g not in B:
            raise SystemExit("this basis file was made by an older version: run `human basis` again")
        p = V[B[g]].mean(0)
        R = np.array(Euler([math.radians(d) for d in deg]).to_matrix())
        V += B["pose_" + k][:, None] * ((V - p) @ R.T + p - V)
    return V


def body(basis, weights=None, name="body", pose=None):
    """Body-only mesh for silhouettes and search: no helpers, no rig, feet on the floor.
    weights must hold everything already fitted (the face too): what is left out goes back to the base.
    pose, as in `shots --pose`, is the reference's pose, so that a bent arm is not fitted as anatomy."""
    B = np.load(basis) if isinstance(basis, (str, Path)) else basis
    V = shape(B, weights)
    V[:, 2] -= V[:NBODY, 2].min()  # before the pose, as in pose-fit and on the rig: the solved camera counts on it
    V = (posed(B, V, pose) if pose else V)[:NBODY]
    o = new_mesh(name, V, [q for q in B["F"].tolist() if max(q) < NBODY])
    o["m3d_pose"] = pose_key(pose)  # the turns are in the vertices now: `shots` notes them, so that `compare` does not take a new pose for a better form
    o.modifiers.new("subdivision", "SUBSURF").levels = 1  # the finished body is subdivided, which makes round parts thinner
    return o


# ---------------------------------------------------------------- geometry helpers

def new_mesh(name, V, F, smooth=True, mat=None):
    me = bpy.data.meshes.new(name)
    me.from_pydata(np.asarray(V).tolist(), [], [list(dict.fromkeys(q)) for q in F])
    me.validate()
    if smooth:
        me.shade_smooth()
    o = bpy.data.objects.new(name, me)
    bpy.context.scene.collection.objects.link(o)
    if mat:
        me.materials.append(mat)
    return o


def landmark_points(V):
    z = np.load(Path(__file__).parent.parent / "data" / "face_landmarks.npz")
    return np.einsum("lk,lkd->ld", z["b"].astype(float), V[z["tri"]])


def strands(name, P, radius, mat):
    """Hair curves from an (n, k, 3) array; radius at the root in metres, tapering to a point."""
    n, k = P.shape[:2]
    c = bpy.data.hair_curves.new(name)
    c.add_curves([k] * n)
    c.position_data.foreach_set("vector", P.astype(np.float32).ravel())
    r = (np.linspace(1, .15, k)[None] * np.broadcast_to(radius, (n,))[:, None]).astype(np.float32).ravel()
    (c.attributes.get("radius") or c.attributes.new("radius", "FLOAT", "POINT")).data.foreach_set("value", r)
    c.materials.append(mat)
    o = bpy.data.objects.new(name, c)
    bpy.context.scene.collection.objects.link(o)
    return o


def tree(V, F):
    from mathutils.bvhtree import BVHTree
    return BVHTree.FromPolygons(np.asarray(V).tolist(), [list(dict.fromkeys(q)) for q in F])


def push_out(bvh, P, clear):
    for i, p in enumerate(P):
        c, n, _f, _d = bvh.find_nearest(Vector(p))
        h = (Vector(p) - c).dot(n)
        if h < clear[i]:
            P[i] = np.array(c + n * clear[i]) if h < 0 or _d < 1e-9 else p + np.array(n) * (clear[i] - h)
    return P


# ---------------------------------------------------------------- materials

def principled(name):
    m = bpy.data.materials.new(name)
    if not m.node_tree:
        m.use_nodes = True
    t = m.node_tree
    return m, t, next(n for n in t.nodes if n.type == "BSDF_PRINCIPLED"), next(n for n in t.nodes if n.type == "OUTPUT_MATERIAL")


def nd(t, kind, inputs=None, **props):
    n = t.nodes.new(kind)
    for k, v in props.items():
        setattr(n, k, v)
    for k, v in (inputs or {}).items():
        s = n.inputs[k]
        if hasattr(v, "is_output"):
            t.links.new(v, s)
        else:
            s.default_value = v
    return n


def math2(t, op, a, b=0.0, c=None, clamp=False):
    return nd(t, "ShaderNodeMath", {0: a, 1: b, **({2: c} if c is not None else {})}, operation=op, use_clamp=clamp).outputs[0]


def mixc(t, f, a, b, mode="MIX"):
    n = nd(t, "ShaderNodeMix", data_type="RGBA", blend_type=mode)
    s = {x.identifier: x for x in n.inputs}
    for k, v in (("Factor_Float", f), ("A_Color", a), ("B_Color", b)):
        if hasattr(v, "is_output"):
            t.links.new(v, s[k])
        else:
            s[k].default_value = v if k == "Factor_Float" else (*v[:3], 1)
    return next(x for x in n.outputs if x.identifier == "Result_Color")


def skin_material(L):
    """Zoned colour and roughness from the `zones` attribute, two-scale bump, scattering in real millimetres."""
    m, t, b, _ = principled("skin")
    tone = np.array(L["tone"], float)
    z = nd(t, "ShaderNodeAttribute", attribute_name="zones")
    s = nd(t, "ShaderNodeSeparateColor", {0: z.outputs["Color"]})
    red, lips, oil = s.outputs
    co = nd(t, "ShaderNodeAttribute", attribute_name="rest").outputs["Vector"]  # rest position: stays put when posed
    blot = nd(t, "ShaderNodeTexNoise", {"Vector": co, "Scale": 45.0, "Detail": 4.0}).outputs[0]
    fine = nd(t, "ShaderNodeTexNoise", {"Vector": co, "Scale": 420.0, "Detail": 3.0}).outputs[0]
    col = mixc(t, math2(t, "MULTIPLY_ADD", blot, 1.4, -0.45, True), tone * [.93, .88, .86], tone * [1.06, 1.06, 1.05])
    col = mixc(t, math2(t, "MULTIPLY_ADD", fine, 1.2, -0.4, True), mixc(t, .10, col, tone * [.8, .6, .55]), col)
    col = mixc(t, math2(t, "MULTIPLY", red, .75 * L["redness"]), col, np.clip(tone * [1.0, .62, .58], 0, 1))
    if L["freckles"]:
        sp = nd(t, "ShaderNodeTexNoise", {"Vector": co, "Scale": 260.0, "Detail": 2.0}).outputs[0]
        col = mixc(t, math2(t, "MULTIPLY", math2(t, "MULTIPLY_ADD", sp, 9.0, -5.6, True), math2(t, "MULTIPLY", red, .8 * L["freckles"])), col, tone * [.62, .42, .34])
    if L["stubble"]:
        bd = nd(t, "ShaderNodeAttribute", attribute_name="beard").outputs[2]
        col = mixc(t, math2(t, "MULTIPLY", bd, .35 * L["stubble"]), col, tone * [.42, .45, .52])
    col = mixc(t, math2(t, "MULTIPLY", lips, .85), col, np.clip(tone * [.92, .52, .52], 0, 1))
    t.links.new(col, b.inputs["Base Color"])
    ro = math2(t, "MULTIPLY_ADD", oil, -.16 * (.4 + 1.2 * L["oil"]), .56)
    ro = math2(t, "ADD", math2(t, "MULTIPLY_ADD", lips, -.12, ro), math2(t, "MULTIPLY_ADD", fine, .14, -.07))
    t.links.new(ro, b.inputs["Roughness"])
    pores = nd(t, "ShaderNodeTexVoronoi", {"Vector": co, "Scale": 1500.0}, feature="SMOOTH_F1").outputs["Distance"]
    lines = nd(t, "ShaderNodeTexVoronoi", {"Vector": co, "Scale": 620.0}, feature="DISTANCE_TO_EDGE").outputs["Distance"]
    h = math2(t, "ADD", math2(t, "MULTIPLY", pores, .6), math2(t, "MINIMUM", lines, .25))
    b1 = nd(t, "ShaderNodeBump", {"Strength": .6, "Distance": .00015, "Height": h})
    b2 = nd(t, "ShaderNodeBump", {"Strength": .25, "Distance": .0006, "Height": nd(t, "ShaderNodeTexNoise", {"Vector": co, "Scale": 130.0, "Detail": 3.0}).outputs[0], "Normal": b1.outputs[0]})
    t.links.new(b2.outputs[0], b.inputs["Normal"])
    b.inputs["Subsurface Weight"].default_value = 1.0
    b.inputs["Subsurface Radius"].default_value = (1.0, .35, .2)
    b.inputs["Subsurface Scale"].default_value = .0032
    b.inputs["IOR"].default_value = 1.4
    return m


def eye_materials(L, r, rl):
    """Object space of an eye: origin at its centre, -Y towards the gaze. r = eyeball, rl = limbus radius."""
    outer, t, b, out = principled("eye_outer")
    x = nd(t, "ShaderNodeSeparateXYZ", {0: nd(t, "ShaderNodeTexCoord").outputs["Object"]}).outputs
    rad = math2(t, "SQRT", math2(t, "ADD", math2(t, "MULTIPLY", x[0], x[0]), math2(t, "MULTIPLY", x[2], x[2])))
    front = math2(t, "LESS_THAN", x[1], 0.0)
    edge = nd(t, "ShaderNodeMapRange", {0: rad, 1: rl * .93, 2: rl * 1.10}, interpolation_type="SMOOTHSTEP").outputs[0]
    white = math2(t, "MAXIMUM", edge, math2(t, "SUBTRACT", 1.0, front))  # 0 over the iris, 1 over the sclera
    ob = nd(t, "ShaderNodeTexCoord").outputs["Object"]
    vein = nd(t, "ShaderNodeTexNoise", {"Vector": ob, "Scale": 190.0, "Detail": 6.0, "Distortion": 1.6}).outputs[0]
    out_r = nd(t, "ShaderNodeMapRange", {0: rad, 1: rl * 1.2, 2: r}).outputs[0]
    vf = math2(t, "MULTIPLY", math2(t, "MULTIPLY_ADD", vein, 5.0, -2.7, True), math2(t, "MULTIPLY", out_r, .5))
    col = mixc(t, vf, mixc(t, math2(t, "MULTIPLY", out_r, .5), (.72, .68, .63), (.66, .50, .44)), (.50, .12, .09))
    t.links.new(mixc(t, edge, (.30, .27, .25), col), b.inputs["Base Color"])
    b.inputs["Roughness"].default_value, b.inputs["IOR"].default_value = .18, 1.376
    b.inputs["Subsurface Weight"].default_value, b.inputs["Subsurface Scale"].default_value = .6, .0015
    b.inputs["Coat Weight"].default_value, b.inputs["Coat Roughness"].default_value = 1.0, .02
    glass = nd(t, "ShaderNodeBsdfGlass", {"Roughness": 0.0, "IOR": 1.376})
    clear = nd(t, "ShaderNodeBsdfTransparent")
    lp = nd(t, "ShaderNodeLightPath")
    # shadow and diffuse rays pass straight through: otherwise the cornea blacks out the iris
    thru = math2(t, "MAXIMUM", lp.outputs["Is Shadow Ray"], lp.outputs["Is Diffuse Ray"])
    cornea = nd(t, "ShaderNodeMixShader", {0: thru, 1: glass.outputs[0], 2: clear.outputs[0]})
    mx = nd(t, "ShaderNodeMixShader", {0: white, 1: cornea.outputs[0], 2: b.outputs[0]})
    t.links.new(mx.outputs[0], out.inputs["Surface"])

    iris, t, b, _ = principled("eye_iris")
    ob = nd(t, "ShaderNodeTexCoord").outputs["Object"]
    x = nd(t, "ShaderNodeSeparateXYZ", {0: ob}).outputs
    rad = math2(t, "SQRT", math2(t, "ADD", math2(t, "MULTIPLY", x[0], x[0]), math2(t, "MULTIPLY", x[2], x[2])))
    ang = math2(t, "ARCTAN2", x[2], x[0])
    pol = nd(t, "ShaderNodeCombineXYZ", {0: math2(t, "COSINE", ang), 1: math2(t, "SINE", ang), 2: math2(t, "MULTIPLY", rad, 60.0)}).outputs[0]
    fib = nd(t, "ShaderNodeTexNoise", {"Vector": pol, "Scale": 11.0, "Detail": 5.0, "Distortion": .4}).outputs[0]
    u = nd(t, "ShaderNodeMapRange", {0: rad, 1: L["pupil_mm"] / 2000, 2: rl}).outputs[0]
    i1, i2 = np.array(L["iris"], float), np.array(L["iris2"], float)
    col = mixc(t, math2(t, "MULTIPLY_ADD", fib, 3.2, -1.1, True), i1, i2)
    col = mixc(t, nd(t, "ShaderNodeMapRange", {0: u, 1: .45, 2: .10}).outputs[0], col, i2 * [1.15, .95, .7])
    col = mixc(t, nd(t, "ShaderNodeMapRange", {0: u, 1: .78, 2: 1.0}).outputs[0], col, i1 * .18)
    col = mixc(t, nd(t, "ShaderNodeMapRange", {0: rad, 1: L["pupil_mm"] / 2000 * 1.06, 2: L["pupil_mm"] / 2000 * .97}).outputs[0], col, (.001, .001, .001))
    t.links.new(col, b.inputs["Base Color"])
    b.inputs["Roughness"].default_value = .6
    t.links.new(nd(t, "ShaderNodeBump", {"Strength": .5, "Distance": .0002, "Height": fib}).outputs[0], b.inputs["Normal"])
    return outer, iris


def hair_material(name, melanin, redness, colour=None):
    m, t, b, out = principled(name)
    h = t.nodes.new("ShaderNodeBsdfHairPrincipled")
    h.parametrization = "COLOR" if colour else "MELANIN"
    if colour:
        h.inputs["Color"].default_value = (*colour[:3], 1)
    else:
        h.inputs["Melanin"].default_value, h.inputs["Melanin Redness"].default_value = melanin, redness
        h.inputs["Random Color"].default_value = .25
    h.inputs["Roughness"].default_value, h.inputs["Radial Roughness"].default_value = .28, .35
    if "Random Roughness" in h.inputs:
        h.inputs["Random Roughness"].default_value = .2
    t.links.new(nd(t, "ShaderNodeHairInfo").outputs["Random"], h.inputs["Random"])
    t.links.new(h.outputs[0], out.inputs["Surface"])
    t.nodes.remove(b)
    return m


# ---------------------------------------------------------------- parts

def smooth(x, a, b):
    t = np.clip((x - a) / (b - a), 0, 1)
    return t * t * (3 - 2 * t)


def blob(V, pts, r):
    """Soft mask: 1 near the given points, 0 beyond r."""
    d = np.min(np.linalg.norm(V[:, None] - np.atleast_2d(pts)[None], axis=2), 1)
    return 1 - smooth(d, 0, r)


def paint(o, V, B, L, lm):
    """Vertex attributes that zone the skin: red = blood near the surface, green = lips, blue = oil."""
    n = len(V)
    red = np.maximum.reduce([blob(V, lm[[50, 280, 205, 425]], .034), .9 * blob(V, lm[[1, 4, 98, 327]], .018), .45 * blob(V, lm[[152, 199]], .018)])
    ears = np.zeros(n)
    ears[B["vg_ears"][B["vg_ears"] < n]] = .7
    red = np.maximum(red, ears * (V[:, 1] > lm[234][1] - .03))
    lips = np.zeros(n)
    lips[B["vg_lips"][B["vg_lips"] < n]] = 1
    oil = np.maximum.reduce([blob(V, lm[[1, 4, 5, 195, 6]], .02), .8 * blob(V, lm[[9, 151, 108, 337]], .035), .5 * blob(V, lm[[152, 199]], .02), .4 * blob(V, lm[[50, 280]], .022)])
    body_red = .5 * smooth(np.abs(V[:, 0]), .62, .72) * (V[:, 2] > .5)  # hands
    c = np.stack([np.maximum(red, body_red), lips, oil, np.ones(n)], 1)
    o.data.color_attributes.new("zones", "FLOAT_COLOR", "POINT").data.foreach_set("color", c.astype(np.float32).ravel())
    o.data.attributes.new("rest", "FLOAT_VECTOR", "POINT").data.foreach_set("vector", V.astype(np.float32).ravel())
    jaw = lm[[172, 136, 150, 149, 176, 148, 152, 377, 400, 378, 379, 365, 397, 58, 288, 132, 361]]
    up = lm[[164, 167, 393, 165, 391, 92, 322, 18, 200, 199]]
    bd = np.maximum(blob(V, jaw, .03), blob(V, up, .014)) * (1 - lips) * (V[:, 2] < lm[2][2]) * (V[:, 1] < lm[234][1] + .02)
    o.data.attributes.new("beard", "FLOAT", "POINT").data.foreach_set("value", bd.astype(np.float32))
    return bd


def make_eye(side, E, L):
    """Two-layer eye that fills the socket the lids were modelled around."""
    r, cx, cz = np.ptp(E[:, 0]) / 2, (E[:, 0].min() + E[:, 0].max()) / 2, (E[:, 2].min() + E[:, 2].max()) / 2
    cy, ry = (E[:, 1].min() + E[:, 1].max()) / 2, np.ptp(E[:, 1]) / 2
    k = r / .012  # the base's eyeball is larger than the real 12 mm one
    rl = .00585 * k * .97  # limbus
    n, rows = 64, []
    th = np.r_[np.linspace(0, .62, 22)[:-1], np.linspace(.62, math.pi, 26)]
    for a in th:
        x, y = r * math.sin(a), ry * math.cos(a)
        bulge = .0011 * k * (1 - smooth(np.array(x), 0, rl * 1.12)) if a < 1.2 else 0.0
        rows.append((x, -(y + float(bulge))))

    def revolve(rows, name, mat, cap):
        V, F = [], []
        for x, y in rows:
            V += [(x * math.cos(2 * math.pi * i / n), y, x * math.sin(2 * math.pi * i / n)) for i in range(n)]
        for j in range(len(rows) - 1):
            F += [(j * n + i, j * n + (i + 1) % n, (j + 1) * n + (i + 1) % n, (j + 1) * n + i) for i in range(n)]
        o = new_mesh(name, V, F, mat=mat)
        import bmesh
        bm = bmesh.new()
        bm.from_mesh(o.data)
        bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=1e-6)
        if cap:
            bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
        bm.to_mesh(o.data)
        bm.free()
        o.data.shade_smooth()
        o.location = (cx, cy, cz)
        uv = o.data.uv_layers.new(name="UVMap")  # looking straight at the pupil: the angle from the gaze is the radius
        for l in o.data.loops:
            x, y, z = o.data.vertices[l.vertex_index].co
            q = math.atan2(math.hypot(x, z), -y) / math.pi if cap else math.hypot(x, z) / (rl * 1.08)
            s = math.atan2(z, x)
            uv.data[l.index].uv = (.5 + .49 * q * math.cos(s), .5 + .49 * q * math.sin(s))
        return o
    outer, iris = bpy.data.materials.get("eye_outer"), bpy.data.materials.get("eye_iris")
    if not outer:
        outer, iris = eye_materials(L, r, rl)
    y0 = -(ry * math.cos(math.asin(min(rl / r, 1))) - .0009 * k)  # iris root, just behind the limbus
    a = revolve(rows, f"eye_{side}", outer, True)
    i = revolve([(1e-6, y0 - .0004 * k), (rl * .3, y0 - .0005 * k), (rl * .62, y0 - .0003 * k), (rl * .9, y0), (rl * 1.08, y0 + .0004 * k)], f"iris_{side}", iris, False)
    a["limbus_m"] = rl
    nrm = np.array([p.normal.y for p in i.data.polygons]).mean()
    if nrm > 0:
        i.data.flip_normals()
    return a, i


def make_lashes(side, up, I, V, F, c, L, mat, rng):
    """Strands along MakeHuman's lash strip: its inner edge is the lid margin, its outer edge the tips."""
    P = V[I]
    d = np.linalg.norm(P - c, axis=1)
    x = P[:, 0]
    root, tip = [], []
    for a, b in zip(np.linspace(x.min(), x.max(), 13)[:-1], np.linspace(x.min(), x.max(), 13)[1:]):
        k = np.where((x >= a - 1e-5) & (x <= b + 1e-5))[0]
        if len(k) > 1:
            root.append(P[k[d[k].argmin()]])
            tip.append(P[k[d[k].argmax()]])
    root, tip = np.array(root), np.array(tip)
    if len(root) < 4:
        return None
    n = int((110 if up else 60) * L["density"])
    if not n:
        return None
    u = np.sort(rng.uniform(0, len(root) - 1.001, n))
    i, f = u.astype(int), (u % 1)[:, None]
    ro, ti = root[i] * (1 - f) + root[i + 1] * f, tip[i] * (1 - f) + tip[i + 1] * f
    out = ro - c
    out /= np.linalg.norm(out, axis=1, keepdims=True)
    mid = np.sin(np.pi * np.clip((u + 1) / (len(root) + 1), 0, 1)) ** .5
    ln = L["length_mm"] / 1000 * (1 if up else .6) * mid * rng.uniform(.7, 1.05, n)
    fan = (ti - ro) / np.maximum(np.linalg.norm(ti - ro, axis=1, keepdims=True), 1e-9)
    e = (.75 * out + .45 * fan + rng.normal(0, .07, (n, 3)))
    e[:, 0] += .35 * (u / (len(root) - 1) - .5) * 1.2
    e /= np.linalg.norm(e, axis=1, keepdims=True)
    s = np.linspace(0, 1, 8)[None, :, None]
    curl = np.array([0, 0, 1.0 if up else -1.0])
    Q = ro[:, None] + e[:, None] * ln[:, None, None] * s + curl * (ln * (.55 if up else .25))[:, None, None] * s ** 2
    return strands(f"lash_{'upper' if up else 'lower'}_{side}", Q, 6.5e-5, mat)


def on_surface(V, F, weight, n, rng):
    """n random points on the faces, denser where the vertex weight is higher: positions, normals, weights."""
    T = np.array([t for q in F for t in ((q[0], q[1], q[2]), (q[0], q[2], q[3])) if len(set(t)) == 3])
    N = np.cross(V[T[:, 1]] - V[T[:, 0]], V[T[:, 2]] - V[T[:, 0]])
    ar = np.linalg.norm(N, axis=1)
    p = ar * weight[T].mean(1)
    k = rng.choice(len(T), n, p=p / p.sum())
    b = rng.dirichlet((1, 1, 1), n)
    return np.einsum("nk,nkd->nd", b, V[T[k]]), N[k] / np.maximum(ar[k], 1e-12)[:, None], np.einsum("nk,nk->n", b, weight[T[k]])


def make_brows(V, F, lm, L, mat, bvh, rng):
    out = []
    for side, up, lo in (("r", [70, 63, 105, 66, 107], [46, 53, 52, 65, 55]), ("l", [300, 293, 334, 296, 336], [276, 283, 282, 295, 285])):
        a, b = lm[up], lm[lo]  # tail to head
        n = int(420 * L["density"])
        if not n:
            continue
        u, v = rng.beta(1.15, .95, n) * 3.999, rng.beta(1.5, 1.5, n)
        i, f = u.astype(int), (u % 1)[:, None]
        P = (a[i] * (1 - f) + a[i + 1] * f) * v[:, None] + (b[i] * (1 - f) + b[i + 1] * f) * (1 - v)[:, None]
        along = (a[i] + b[i] - a[i + 1] - b[i + 1])
        along /= np.linalg.norm(along, axis=1, keepdims=True)  # head to tail
        rise = np.array([0, 0, 1.0]) * (u / 4)[:, None] ** 2 * 1.6 + np.array([0, 0, -.55]) * ((v - .35) * (1 - u / 5))[:, None]
        d = along + rise + rng.normal(0, .12, (n, 3))
        d /= np.linalg.norm(d, axis=1, keepdims=True)
        ln = L["length_mm"] / 1000 * rng.uniform(.6, 1.05, n) * (.65 + .35 * (u / 4))
        Q = np.zeros((n, 6, 3))
        for j, s in enumerate(np.linspace(0, 1, 6)):
            Q[:, j] = push_out(bvh, P + d * (ln * s)[:, None] + np.array([0, 0, -1.0]) * (ln * .12 * s ** 2)[:, None], np.full(n, -.0002 + .0011 * s))
        out.append(strands(f"brow_{side}", Q, 4e-5 * rng.uniform(.7, 1.2, n), mat))
    return out


def make_hair(V, F, B, lm, L, mat, bvh, rng):
    """Guides grown over the skull, then many strands interpolated between them."""
    w = np.zeros(len(V))
    w[B["vg_scalp"][B["vg_scalp"] < len(V)]] = 1
    top, brow = V[w > 0][:, 2].max(), lm[[105, 334]][:, 2].mean()
    c = np.array([0, V[w > 0][:, 1].mean(), brow + .01])
    hl, sc = L["length_mm"], (top - brow)
    ln4 = {k: hl.get(k, LOOK["hair"]["length_mm"][k]) / 1000 if isinstance(hl, dict) else hl / 1000 for k in ("top", "side", "back", "front")}

    def lengths(P):
        q = (P - c) / np.array([.075, .095, sc])
        wt = np.stack([np.clip(q[:, 2], 0, 1) ** 1.5 * 1.4, np.abs(q[:, 0]) ** 2 * (1 - np.clip(q[:, 2], 0, 1)), np.clip(q[:, 1], 0, 1) ** 1.5 * (1.1 - np.clip(q[:, 2], 0, 1)), np.clip(-q[:, 1], 0, 1) ** 2 * np.clip(q[:, 2] * 1.5, 0, 1) * 1.6], 1) + 1e-3
        return (wt * [ln4["top"], ln4["side"], ln4["back"], ln4["front"]]).sum(1) / wt.sum(1)
    px = {"left": .028, "right": -.028, "middle": 0.0}.get(L["part"])
    ng, steps = 1400, 18
    P, N, _ = on_surface(V, F, w, ng, rng)
    ln = lengths(P)

    def crown(P):  # a parting ends there; behind it hair falls straight down and covers the nape
        return 1 - smooth((P[:, 1] - c[1]) / .095, .15, .6)
    wall = lambda P: P + np.stack([0 * P[:, 0] if px is None else .05 * np.sign(P[:, 0] - px) * crown(P), 0 * P[:, 0], 0 * P[:, 0]], 1)
    if px is None:
        side = np.sign(P[:, 0]) * np.clip(np.abs(P[:, 0]) / .05, 0, 1)
    else:
        side = np.where(P[:, 0] > px, 1.0, -1.0) * crown(P)
    d = np.stack([side * L["comb"][0], np.full(ng, L["comb"][1]), -.15 - 1.1 * np.clip(1 - (P[:, 2] - brow) / sc, 0, 1)], 1)
    d -= N * (d * N).sum(1, keepdims=True)
    d = d / np.linalg.norm(d, axis=1, keepdims=True) + N * (L["lift"] * (.35 + 1.1 * np.clip((P[:, 2] - brow) / sc, 0, 1)))[:, None]
    d /= np.linalg.norm(d, axis=1, keepdims=True)
    G = np.zeros((ng, steps, 3))
    G[:, 0] = P - N * .0008
    ph = rng.uniform(0, 2 * np.pi, (ng, 2))
    layer = rng.uniform(.25, 1, ng) * L["volume_mm"] / 1000
    seg = ln / (steps - 1)
    for j in range(1, steps):
        s = j / (steps - 1)
        d = d + np.array([0, 0, -1.0]) * (seg / .012 * .34)[:, None]
        near = np.array([bvh.find_nearest(Vector(p))[1][:] for p in G[:, j - 1]])
        d -= near * np.minimum((d * near).sum(1), 0)[:, None] * .9  # slide along the scalp, never into it
        d /= np.linalg.norm(d, axis=1, keepdims=True)
        wv = L["curl"] * .9 * np.stack([np.sin(ph[:, 0] + s * ln / .02 * 2), np.cos(ph[:, 1] + s * ln / .023 * 2), np.sin(ph[:, 1] + s * ln / .03)], 1)
        e = d + wv
        G[:, j] = push_out(bvh, G[:, j - 1] + e / np.linalg.norm(e, axis=1, keepdims=True) * seg[:, None], layer * smooth(np.array(s), 0, .3) + .0006)
    n = int(60000 * L["density"])
    R, M, _ = on_surface(V, F, w, n, rng)
    from mathutils.kdtree import KDTree
    kd = KDTree(ng)
    for i, p in enumerate(wall(P)):
        kd.insert(Vector(p), i)  # a parting is a wall: never mix its two sides
    kd.balance()
    Q = np.zeros((n, steps, 3))
    J, W = np.zeros((n, 3), int), np.zeros((n, 3))
    for i, p in enumerate(wall(R)):
        h = kd.find_n(Vector(p), 3)
        J[i], W[i] = [x[1] for x in h], [1 / (x[2] + 1e-4) ** 2 for x in h]
    W[:, 0] *= 3  # lean to one guide, so locks form
    W /= W.sum(1, keepdims=True)
    off = np.einsum("nk,nkjd->njd", W, G[J] - G[J][:, :, :1])
    cut = rng.uniform(.82, 1.0, n) * np.where(rng.random(n) < .06, rng.uniform(.4, .9, n), 1)
    s = np.linspace(0, 1, steps)
    t = cut[:, None] * s[None] * (steps - 1)
    i0 = np.minimum(t.astype(int), steps - 2)
    fr = (t - i0)[..., None]
    off = np.take_along_axis(off, i0[..., None], 1) * (1 - fr) + np.take_along_axis(off, i0[..., None] + 1, 1) * fr
    clump = (R - P[J[:, 0]])[:, None] * (-.55 * smooth(s, .15, 1.0))[None, :, None]
    fly = rng.normal(0, 1, (n, 1, 3)) * (s ** 2)[None, :, None] * np.where(rng.random(n) < .05, .006, .0013)[:, None, None]
    Q = (R - M * .0008)[:, None] + off + clump + fly
    return strands("hair", Q, 4.2e-5 * rng.uniform(.8, 1.2, n), mat)


def limit_influences(o, bones, k):
    """Keep the k strongest bone weights of each vertex and make them sum to 1."""
    g = {x.index: x for x in o.vertex_groups if x.name in bones}
    for v in o.data.vertices:
        w = sorted(((x.weight, x.group) for x in v.groups if x.group in g), reverse=True)
        t = sum(x for x, _ in w[:k])
        for x, i in w[k:]:
            g[i].remove([v.index])
        for x, i in w[:k]:
            if t > 0:
                g[i].add([v.index], x / t, "REPLACE")


def macro(x):
    return json.loads(Path(x).read_text(encoding="utf-8") if Path(x).suffix == ".json" else x)


def create(a):
    look = json.loads(json.dumps(LOOK))
    if a.look:
        for k, v in json.loads(Path(a.look).read_text(encoding="utf-8")).items():
            look[k] = {**look[k], **v} if isinstance(v, dict) else v
    files = []
    for p in a.weights or []:  # face-fit writes {"weights"}, search writes {"params"} with __ for /
        W = json.loads(Path(p).read_text(encoding="utf-8"))
        files.append(W["weights"] if "weights" in W else {k.replace("__", "/"): x for k, x in W.get("params", W).items()})
    if a.basis:
        B = dict(np.load(a.basis))
    else:
        groups = sorted({k.split("/")[0] for f in files for k in f} - {"macro"})
        B = build_basis(groups, macro(a.macro))
    w = {}
    for f in files:
        f = spread(B, f)
        for n in f:  # a later file decides the whole slider, whichever of its two ends it names
            for p, q in PAIRS:
                for s, t in ((p, q), (q, p)):
                    if n.endswith("-" + s) and n[:-len(s)] + t not in f:
                        w.pop(n[:-len(s)] + t, None)
        w.update(f)
    V = shape(B, w)
    if a.verts and a.weights:
        raise SystemExit("--verts already holds the whole shape; give --weights or --verts, not both")
    if a.verts:
        V = np.load(a.verts)["V"].astype(float)
        if V.shape != (NALL, 3):
            raise SystemExit(f"--verts must hold {NALL} vertices in base order, got {V.shape}")
    V[:, 2] -= V[:NBODY, 2].min()
    clear()
    rng = np.random.default_rng(a.seed)
    # start from MPFB's own object so its UVs, groups and rig tools keep working
    _, o = macro_mesh(json.loads(str(B["macro"])), keep=True)
    o.shape_key_clear()
    o.data.vertices.foreach_set("co", V.astype(np.float32).ravel())
    o.data.update()
    o.name = o.data.name = "body"
    rig = None
    if a.rig != "none":
        rig = service("HumanService").add_builtin_rig(o, a.rig)
        rig.name = "rig"
    lm = landmark_points(V)
    skin = skin_material(look["skin"])
    parts = {}

    def split(name, idx, mat, keep_weights=True):
        """Copy a helper region out of the base as its own object, with UVs and weights."""
        c = o.copy()
        c.data = o.data.copy()
        c.name = c.data.name = name
        bpy.context.scene.collection.objects.link(c)
        import bmesh
        bm = bmesh.new()
        bm.from_mesh(c.data)
        s = set(int(i) for i in idx)
        bmesh.ops.delete(bm, geom=[v for v in bm.verts if v.index not in s], context="VERTS")
        bm.to_mesh(c.data)
        bm.free()
        for m in [m for m in c.modifiers if m.type == "MASK"]:
            c.modifiers.remove(m)
        c.data.materials.clear()
        c.data.materials.append(mat)
        c.data.shade_smooth()
        parts[name] = c
        return c
    teeth = material("teeth", (.72, .66, .54), .22)
    split("teeth_upper", B["vg_helper-upper-teeth"], teeth)
    split("teeth_lower", B["vg_helper-lower-teeth"], teeth)
    split("tongue", B["vg_helper-tongue"], material("tongue", (.45, .14, .13), .35))
    if look["outfit"] == "bodysuit":
        ti = B["vg_helper-tights"]
        P = V[ti]
        hand, foot = np.abs(P[:, 0]) < np.abs(V[:NBODY, 0]).max() * .80, P[:, 2] > .085
        g = split("outfit", ti[hand & foot], material("fabric", (.045, .05, .06), .85))
        bpy.ops.object.select_all(action="DESELECT")  # the helper's own UVs fill under 1% of the map
        g.select_set(True)
        bpy.context.view_layer.objects.active = g
        bpy.ops.object.mode_set(mode="EDIT")
        bpy.ops.mesh.select_all(action="SELECT")
        bpy.ops.uv.smart_project(angle_limit=math.radians(80), island_margin=.003)
        bpy.ops.object.mode_set(mode="OBJECT")
        g.modifiers.new("thickness", "SOLIDIFY").thickness = .0018
        g.modifiers["thickness"].offset = 1
    body_F = [q for q in B["F"].tolist() if max(q) < NBODY]
    bd = paint(o, V, B, look["skin"], lm)
    import bmesh
    bm = bmesh.new()
    bm.from_mesh(o.data)
    bmesh.ops.delete(bm, geom=[v for v in bm.verts if v.index >= NBODY], context="VERTS")
    bm.to_mesh(o.data)
    bm.free()
    for m in [m for m in o.modifiers if m.type == "MASK"]:
        o.modifiers.remove(m)
    o.data.materials.clear()
    o.data.materials.append(skin)
    o.data.shade_smooth()
    Vb = V[:NBODY]
    bvh = tree(Vb, body_F)
    eyes = {}
    for side in "lr":
        E = V[B[f"vg_helper-{side}-eye"]]
        eyes[side] = (E.min(0) + E.max(0)) / 2
        parts[f"eye_{side}"], parts[f"iris_{side}"] = make_eye(side, E, look["eye"])
    H = look["hair"] or {"density": 0, "melanin": .7, "redness": .3}
    hm = hair_material("hair", H["melanin"], H["redness"])
    bm_ = hair_material("brow", min(1, H["melanin"] + .05), H["redness"], look["brow"]["colour"])
    lam = hair_material("lash", .97, .2)
    for side in "lr":
        for k, up in (("1", False), ("2", True)):
            h = make_lashes(side, up, B[f"vg_helper-{side}-eyelashes-{k}"], V, None, eyes[side], look["lash"], lam, rng)
            if h:
                parts[h.name] = h
    for h in make_brows(Vb, body_F, lm, look["brow"], bm_, bvh, rng):
        parts[h.name] = h
    if H and H.get("density", 1) > 0 and H.get("length_mm"):
        parts["hair"] = make_hair(Vb, body_F, B, lm, H, hm, bvh, rng)
    if look["skin"]["stubble"]:
        n = int(9000 * look["skin"]["stubble"])
        P, N, _ = on_surface(Vb, body_F, bd[:NBODY], n, rng)
        e = N * .6 + np.array([0, -.1, -.6]) + rng.normal(0, .25, (n, 3))
        e /= np.linalg.norm(e, axis=1, keepdims=True)
        parts["stubble"] = strands("stubble", P[:, None] + e[:, None] * (rng.uniform(.0006, .0018, n))[:, None, None] * np.linspace(0, 1, 3)[None, :, None], 4e-5, bm_)
    for q in [o] + ([parts["outfit"]] if "outfit" in parts else []):
        s = q.modifiers.new("subdivision", "SUBSURF")
        s.levels, s.render_levels = min(1, a.subdiv), a.subdiv
    bpy.context.view_layer.update()  # new objects report an identity matrix until this runs
    if rig:
        head = next((b.name for b in rig.data.bones if b.name.lower() in ("head", "mixamorig:head")), None)
        for n, q in parts.items():
            if any(m.type == "ARMATURE" for m in q.modifiers) or not head:
                continue
            bone = next((b.name for b in rig.data.bones if n.startswith(("eye_", "iris_")) and b.name.lower() in (f"eye.{n[-1]}", f"eye_{n[-1]}", f"mixamorig:{dict(l='left', r='right')[n[-1]]}eye")), head)
            mw = q.matrix_world.copy()
            q.parent, q.parent_type, q.parent_bone = rig, "BONE", bone
            bpy.context.view_layer.update()
            q.matrix_world = mw
        for q in [o, *parts.values()]:  # engines read four influences per vertex
            if q.type == "MESH" and any(m.type == "ARMATURE" for m in q.modifiers):
                limit_influences(q, {b.name for b in rig.data.bones if b.use_deform}, 4)
    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    inner = [n for n in parts if n.startswith(("eye_", "iris_", "teeth", "tongue"))]
    spec = {"class": "organic", "stands": True, "parts": {n: {"deforms": True, "closed": False} for n in ("body", "outfit") if n == "body" or n in parts}}
    spec["parts"].update({n: {"closed": not n.startswith(("iris", "teeth")), "floating": True, "intersects": ["body", *[x for x in inner if x != n]], "uniform_roughness": True} for n in inner})
    spec["parts"].update({n: {"closed": False, "floating": True, "intersects": ["body"]} for n, q in parts.items() if q.type == "CURVES"})
    if "outfit" in parts:
        spec["parts"]["outfit"].update(intersects=["body"], uniform_roughness=True)
    spec = keep_promises(out, spec)  # size, budget and promised parts written before stay; stubble that the look no longer asks for does not
    still = sorted(n for n in spec["parts"] if n != "body" and n not in parts)
    bpy.context.view_layer.update()
    bpy.ops.wm.save_as_mainfile(filepath=str(out.resolve()), compress=True)
    e = (eyes["l"] + eyes["r"]) / 2
    result({"ok": True, "saved": str(out), "spec": str(out.with_suffix("")) + ".spec.json", "stature_m": round(float(np.ptp(Vb[:, 2])), 4), "eye_centre": np.round(e, 4).tolist(), "eye_span_mm": round(float(np.linalg.norm(lm[33] - lm[263])) * 1000, 1),
            "parts": sorted(["body", *parts]), "bones": len(rig.data.bones) if rig else 0, **({"spec_still_asks_for": still} if still else {}), "weights_used": len(w),
            "note": "hair, brows and lashes are curves and the shaders are procedural: run portable, then bake, before an export"})


def main():
    ap = argparse.ArgumentParser(prog="human", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("do", choices=["basis", "create", "names"])
    ap.add_argument("out", nargs="?")
    ap.add_argument("--groups", default=FACE, help="comma list, or 'face', 'body', 'all'")
    ap.add_argument("--macro", default="{}", help='MPFB macro values 0..1 as JSON or a .json file, e.g. {"gender":1,"age":0.6,"weight":0.5,"race":{"asian":1,"african":0,"caucasian":0}}')
    ap.add_argument("--like", default="")
    ap.add_argument("--basis")
    ap.add_argument("--weights", nargs="+", help="one or more files, body first; a later one wins where they overlap")
    ap.add_argument("--verts")
    ap.add_argument("--look")
    ap.add_argument("--rig", default="default", help="default, game_engine, mixamo or none")
    ap.add_argument("--subdiv", type=int, default=2)
    ap.add_argument("--seed", type=int, default=0)
    a = ap.parse_args(argv())
    if a.look == "defaults":
        result({"ok": True, "look": LOOK})
    g = {"face": FACE, "body": BODY, "all": FACE + "," + BODY}.get(a.groups, a.groups).split(",")
    g = list(dict.fromkeys(g))
    if a.do == "names":
        root = find_mpfb(True)[1] / "data" / "targets"
        N = [f"{d.name}/{f.name[:-10]}" for d in sorted(root.iterdir()) if d.is_dir() and d.name in (FACE + "," + BODY).split(",") for f in sorted(d.glob("*.target.gz")) if a.like in f"{d.name}/{f.name}"]
        result({"ok": True, "sliders": [k for k in sliders(N + ["macro/" + k for k in MACROS]) if a.like in k], "names": N + ["macro/" + k for k in MACROS if a.like in "macro/" + k]})
    if not a.out:
        raise SystemExit("give an output path")
    if a.do == "basis":
        clear()
        B = build_basis(g, macro(a.macro))
        Path(a.out).parent.mkdir(parents=True, exist_ok=True)
        np.savez_compressed(a.out, **B)
        result({"ok": True, "saved": a.out, "targets": len(B["names"]), "vertices": len(B["V"])})
    create(a)


if __name__ == "__main__":
    guarded(main)
