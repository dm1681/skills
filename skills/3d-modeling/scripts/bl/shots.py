"""Render a model through fixed cameras in several looks.

Looks: studio (neutral lights, Standard)   beauty (real environment light, AgX)   clay (form only)
       raking (clay, light skimming the surface: shows lumps)   flat (base colour, unlit: shows painted-in shadow)
       back (back faces red)   wire (edges on clay)   uv (checker: stretch and density)   normal (world normals)
       parts (one flat colour per object, listed in parts.json: for compare --part)
Files are <camera>__<look>.png with a transparent background, plus cameras.json.
Pass that cameras.json back with --cameras so later rounds use the very same shots.
"""
import argparse, hashlib, sys, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
from common import *

LOOKS = ["studio", "beauty", "clay", "raking", "flat", "back", "wire", "uv", "normal", "parts"]


def nodes(m):
    if not m.node_tree:
        m.use_nodes = True
    return m.node_tree


def emit(name, build):
    """Material whose surface is an emission of whatever `build` wires in."""
    m = bpy.data.materials.new(name)
    t = nodes(m)
    t.nodes.clear()
    e, o = t.nodes.new("ShaderNodeEmission"), t.nodes.new("ShaderNodeOutputMaterial")
    t.links.new(e.outputs[0], o.inputs["Surface"])
    build(t, e)
    return m


def mix(t, a, b):
    """Colour Mix node: returns (factor socket, result socket)."""
    n = t.nodes.new("ShaderNodeMix")
    n.data_type = "RGBA"
    s = {x.identifier: x for x in n.inputs}
    s["A_Color"].default_value, s["B_Color"].default_value = (*a, 1), (*b, 1)
    return s["Factor_Float"], next(x for x in n.outputs if x.identifier == "Result_Color")


def back(t, e):
    g = t.nodes.new("ShaderNodeNewGeometry")
    f, r = mix(t, (.55, .55, .55), (1, 0, 0))
    t.links.new(g.outputs["Backfacing"], f)
    t.links.new(r, e.inputs["Color"])


def normal(t, e):
    g, a = t.nodes.new("ShaderNodeNewGeometry"), t.nodes.new("ShaderNodeVectorMath")
    a.operation = "MULTIPLY_ADD"
    a.inputs[1].default_value = a.inputs[2].default_value = (.5, .5, .5)
    t.links.new(g.outputs["Normal"], a.inputs[0])
    t.links.new(a.outputs[0], e.inputs["Color"])


def checker(t, e):
    u, c = t.nodes.new("ShaderNodeTexCoord"), t.nodes.new("ShaderNodeTexChecker")
    c.inputs["Scale"].default_value = 64
    c.inputs["Color1"].default_value, c.inputs["Color2"].default_value = (.8, .35, .1, 1), (.1, .25, .5, 1)
    t.links.new(u.outputs["UV"], c.inputs["Vector"])
    t.links.new(c.outputs["Color"], e.inputs["Color"])


def wire():
    m = material("m3d_wire", (.55, .55, .55), .9)
    t = m.node_tree
    b = next(n for n in t.nodes if n.type == "BSDF_PRINCIPLED")
    w = t.nodes.new("ShaderNodeWireframe")
    w.use_pixel_size = True
    w.inputs[0].default_value = 1.0
    f, r = mix(t, (.55, .55, .55), (.02, .02, .05))
    t.links.new(w.outputs[0], f)
    t.links.new(r, b.inputs["Base Color"])
    return m


def flat_of(m):
    """Unlit copy of a material that shows its base colour and keeps its alpha."""
    c = m.copy()
    c.name = m.name + "_flat"
    t = nodes(c)
    b = next(iter(shaders(c)), None)
    out = next((n for n in t.nodes if n.type == "OUTPUT_MATERIAL" and n.is_active_output), None)
    if out and not b and any(n.type == "BSDF_HAIR_PRINCIPLED" for n in t.nodes):
        e = t.nodes.new("ShaderNodeEmission")
        e.inputs["Color"].default_value = (*hair_colour(m), 1)
        t.links.new(e.outputs[0], out.inputs["Surface"])
        return c
    if not b or not out:
        return c
    e = t.nodes.new("ShaderNodeEmission")
    s, al = b.inputs["Base Color"], b.inputs["Alpha"]
    if s.is_linked:
        t.links.new(s.links[0].from_socket, e.inputs["Color"])
    else:
        e.inputs["Color"].default_value = s.default_value
    sh = e.outputs[0]
    if al.is_linked or al.default_value < 1:
        mx, tr = t.nodes.new("ShaderNodeMixShader"), t.nodes.new("ShaderNodeBsdfTransparent")
        if al.is_linked:
            t.links.new(al.links[0].from_socket, mx.inputs[0])
        else:
            mx.inputs[0].default_value = al.default_value
        t.links.new(tr.outputs[0], mx.inputs[1])
        t.links.new(sh, mx.inputs[2])
        sh = mx.outputs[0]
    t.links.new(sh, out.inputs["Surface"])
    return c


class Stage:
    def __init__(s, obs, c, r, rig=None, key=None):
        s.obs, s.c, s.r, s.lights, s.rig, s.key = obs, c, r, [], rig, key
        obs = obs + strand_objects()
        s.orig = [(o, [sl.material for sl in o.material_slots]) for o in obs]
        for o in obs:  # objects that share one mesh still get their own colour in `parts`
            for sl in o.material_slots:
                sl.link = "OBJECT"
        s.sc = bpy.context.scene
        s.world = s.sc.world = bpy.data.worlds.new("m3d")
        for o in s.sc.objects:
            if o.type == "LIGHT":
                o.hide_render = True
        s.default = material("m3d_unassigned", (.5, .5, .5), .5)
        clay = material("m3d_clay", (.5, .5, .5), .85)
        s.fix = {"clay": clay, "raking": clay, "wire": wire(), "back": emit("m3d_back", back),
                 "normal": emit("m3d_normal", normal), "uv": emit("m3d_uv", checker)}
        s.flats, s.ids, s.cut, s.clays = {}, {}, {}, {}
        for i, o in enumerate(obs):
            k = i + 1
            rgb = [(k * 97) % 251 + 4, (k * 57) % 241 + 8, (k * 173) % 239 + 10]  # repeats only after 14 million objects
            lin = [(x / 255 / 12.92) if x / 255 <= .04045 else ((x / 255 + .055) / 1.055) ** 2.4 for x in rgb]
            s.ids[o.name] = (emit(f"m3d_id_{i}", lambda t, e, c=lin: setattr(e.inputs["Color"], "default_value", (*c, 1))), rgb)

    def env(s, strength, image=None):
        if not s.world.node_tree:
            s.world.use_nodes = True
        t = s.world.node_tree
        bg = next(n for n in t.nodes if n.type == "BACKGROUND")
        for l in list(bg.inputs[0].links):
            t.links.remove(l)
        bg.inputs[0].default_value, bg.inputs[1].default_value = (1, 1, 1, 1), strength
        if image:
            n = t.nodes.new("ShaderNodeTexEnvironment")
            n.image = bpy.data.images.load(str(Path(image).resolve()), check_existing=True)
            t.links.new(n.outputs[0], bg.inputs[0])

    def keyed(s, power, size):
        """One main light from a fixed direction in the world, such as the one `project --delight` reports."""
        l = bpy.data.lights.new("m3d", "AREA")
        l.shape, l.size, l.energy = "DISK", s.r * size, power * (s.r * 4) ** 2 * math.pi
        o = bpy.data.objects.new("m3d", l)
        s.sc.collection.objects.link(o)
        d = np.array(s.key) / np.linalg.norm(s.key)
        o.location, o.rotation_euler = s.c + d * s.r * 4, Vector(d).to_track_quat("Z", "Y").to_euler()
        s.lights.append(o)

    def light(s, cam, side, up, power, size):
        """Disk light placed relative to the camera, so every view of a turntable is lit the same way."""
        R = np.array(cam["R"])
        d = -R[2] * max(0.15, 1 - abs(side) * .5) + R[0] * side + Z * up
        p = s.c + d / np.linalg.norm(d) * s.r * 4
        l = bpy.data.lights.new("m3d", "AREA")
        l.shape, l.size = "DISK", s.r * size
        l.energy = power * (s.r * 4) ** 2 * math.pi  # irradiance at the subject does not depend on its size
        o = bpy.data.objects.new("m3d", l)
        s.sc.collection.objects.link(o)
        o.location, o.rotation_euler = p, Vector(s.c - p).to_track_quat("-Z", "Y").to_euler()
        s.lights.append(o)

    def part(s, o, m):
        """The object's own flat colour, with the holes that the material cuts."""
        b = next(iter(shaders(m)), None)
        al = b and b.inputs["Alpha"]
        if not al or not al.is_linked or b.inputs["Transmission Weight"].default_value > .5:
            return s.ids[o.name][0]
        k = (o.name, m.name)
        if k not in s.cut:
            c = s.cut[k] = flat_of(m)
            c.name = f"m3d_id_{o.name}_{m.name}"
            t = nodes(c)
            e = next(n for n in list(t.nodes)[::-1] if n.type == "EMISSION")  # the one that flat_of just made
            for l in list(e.inputs["Color"].links):
                t.links.remove(l)
            e.inputs["Color"].default_value = next(n for n in s.ids[o.name][0].node_tree.nodes if n.type == "EMISSION").inputs["Color"].default_value
            x = next(n for n in t.nodes if n.type == "OUTPUT_MATERIAL" and n.is_active_output).inputs["Surface"].links[0].from_node  # a half-open pixel belongs to one side: no blends in this picture
            g, src = t.nodes.new("ShaderNodeMath"), x.inputs[0].links[0].from_socket
            g.operation = "GREATER_THAN"
            g.inputs[1].default_value = .5
            t.links.new(src, g.inputs[0])
            t.links.new(g.outputs[0], x.inputs[0])
        return s.cut[k]

    def clay(s, m):
        """Clay, with the holes of cut-out cards: as full strips, hair would look like a helmet of paper."""
        b = next(iter(shaders(m)), None)
        if not b or not b.inputs["Alpha"].is_linked or b.inputs["Transmission Weight"].default_value > .5:
            return s.fix["clay"]
        if m.name not in s.clays:
            c = s.clays[m.name] = m.copy()
            t = nodes(c)
            b = shaders(c)[0]
            for x in b.inputs:
                if x.name != "Alpha":
                    for l in list(x.links):
                        t.links.remove(l)
            for k, v in {"Base Color": (.5, .5, .5, 1), "Roughness": .85, "Metallic": 0, "Subsurface Weight": 0, "Coat Weight": 0, "Sheen Weight": 0, "Emission Strength": 0}.items():
                b.inputs[k].default_value = v
        return s.clays[m.name]

    def flat(s, m):
        if m.name not in s.flats:
            s.flats[m.name] = flat_of(m)
        return s.flats[m.name]

    def look(s, name, cam, hdri):
        for o in s.lights:
            bpy.data.objects.remove(o)
        s.lights = []
        for o, ms in s.orig:
            if not ms and hasattr(o.data, "materials"):
                if not len(o.data.materials):
                    o.data.materials.append(s.default)
                o.material_slots[0].link = "OBJECT"  # two objects may share this mesh
                o.material_slots[0].material = s.default
                ms = [s.default]
            for i, m in enumerate(ms):
                m = m or s.default
                if name == "parts":
                    o.material_slots[i].material = s.part(o, m)
                    continue
                o.material_slots[i].material = m if name in ("studio", "beauty") else s.flat(m) if name == "flat" else s.clay(m) if name in ("clay", "raking") else s.fix[name]
        v = s.sc.view_settings
        v.view_transform, v.look, v.exposure, v.gamma = ("AgX" if name == "beauty" else "Standard"), "None", 0, 1
        if s.rig and name in ("studio", "beauty"):
            light_rig(s.rig)  # solved from a photo, so the plain transform that the solver assumed
            v.view_transform = "Standard"
            return
        for o in s.sc.objects:
            if o.name.startswith("m3d_sun"):
                o.hide_render = True
        s.sc.world = s.world
        # a grey card (albedo 0.18) facing the camera reads mid-grey in studio, clay and beauty
        s.env({"studio": .5, "wire": .6, "clay": .4, "raking": .05}.get(name, 0.0))
        if name == "beauty":
            s.env(.95, hdri)
        elif name == "studio" and s.key:
            s.keyed(4.2, 1.2)
        elif name in ("studio", "clay", "wire"):
            s.light(cam, -1.6, 1.0, 4.2, 1.2)
            s.light(cam, .9, .2, 1.1, 3.0)
            s.light(cam, .3, 1.6, .9, 2.0)
        elif name == "raking":
            s.light(cam, -6, .9, 3.5, .6)


def jittered(cams, deg, c):
    out = {}
    for k, v in cams.items():
        if v.get("jitter_of") or f"{k}_plus" in cams:  # from an earlier round: kept, so that both rounds look through the same cameras
            continue
        for sg, nm in ((1, "plus"), (-1, "minus")):
            th = math.radians(deg * sg)
            Q = np.array([[math.cos(th), -math.sin(th), 0], [math.sin(th), math.cos(th), 0], [0, 0, 1]])
            R = np.array(v["R"])
            out[f"{k}_{nm}"] = {**v, "R": (R @ Q).tolist(), "t": (R @ (c - Q @ c) + np.array(v["t"])).tolist(), "jitter_of": k}
    return out


def around(P, az, el, f, size, pad=1.08):
    """Camera on a circle, as close as it can be with every point of P in frame."""
    ce = (P.min(0) + P.max(0)) / 2
    az, el = math.radians(az), math.radians(el)
    d = np.array([math.sin(az) * math.cos(el), -math.cos(az) * math.cos(el), math.sin(el)])
    rr = np.linalg.norm(P - ce, axis=1).max()
    dist = rr * 3
    for _ in range(30):
        cam = look(ce + d * dist, ce, f, (size, size))
        uv, _z = project(cam, P)
        k = np.abs(uv - size / 2).max() / (size / 2) * pad
        dist = max(dist * (1 + (k - 1) * .9), rr * 1.05)
    return cam


def main():
    ap = argparse.ArgumentParser(prog="shots", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("model")
    ap.add_argument("--out", required=True)
    ap.add_argument("--looks", default="studio,clay")
    ap.add_argument("--cameras", help="cameras.json from camera, face-fit or an earlier shots run")
    ap.add_argument("--turntable", type=int, default=0, help="N level views; 8 is the standard set")
    ap.add_argument("--elevations", default="", help="extra three-quarter views, e.g. 35,-25")
    ap.add_argument("--focus", action="append", default=[], help="object name[:azimuth]: a close-up of that part; `face` frames the head of a rigged person")
    ap.add_argument("--jitter", type=float, default=0, help="also render each --cameras shot turned by +/- this many degrees (noise floor); in later rounds pass the cameras.json this writes, which keeps them")
    ap.add_argument("--size", type=int, default=768)
    ap.add_argument("--lens", type=float, default=85, help="35 mm equivalent on the image diagonal, as everywhere in this toolkit, for turntable and close-up cameras")
    ap.add_argument("--samples", type=int, default=64)
    ap.add_argument("--hdri", help="environment for beauty: an image, or the name of one that ships with Blender (forest, sunset, city, courtyard, interior, night, studio, sunrise); default interior")
    ap.add_argument("--pose", help='a file, or JSON {"shoulder": [0, 40, 0], "elbow_l": [...]}: degrees about the world axes for the left side, mirrored on the right unless _l or _r is given')
    ap.add_argument("--lights", help="lights.json from `lights`: the photo's own light, for studio and beauty")
    ap.add_argument("--key", help="x,y,z towards the main light, for studio; `project --delight` reports it as light_from")
    ap.add_argument("--frame", default="", help="comma list of objects that turntable and elevations are framed on; default all")
    ap.add_argument("--hide", default="", help="comma list of objects to leave out, such as the table")
    ap.add_argument("--ground", action="store_true", help="add a floor that catches contact shadows in studio and beauty")
    args = argv()
    for k in ("--key", "--elevations"):  # a negative first number would be read as an option
        if k in args[:-1]:
            i = args.index(k)
            args[i:i + 2] = [f"{k}={args[i + 1]}"]
    a = ap.parse_args(args)
    if a.jitter and not a.cameras:
        raise SystemExit("--jitter turns the cameras of a file: render once, then pass the cameras.json of that run with --cameras")
    looks = a.looks.split(",")
    if set(looks) - set(LOOKS):
        raise SystemExit(f"unknown look; choose from {LOOKS}")
    t0 = time.time()
    obs = load(a.model)
    if not obs:
        raise SystemExit("nothing to render")
    for n in filter(None, (a.hide + "," + a.frame).split(",")):
        if n not in bpy.data.objects:
            raise SystemExit(f"no object {n}; have {sorted(o.name for o in obs)}")
    for n in filter(None, a.hide.split(",")):
        bpy.data.objects[n].hide_render = True
    obs = [o for o in obs if not o.hide_render]
    given = json.loads(Path(a.pose).read_text(encoding="utf-8") if Path(a.pose).is_file() else a.pose) if a.pose else {}
    if a.pose:
        pose_rig(given)
    arr = {o.name: Arrays(o) for o in obs}
    lo, hi = bounds(arr.values())
    c, r = (lo + hi) / 2, float(np.linalg.norm(hi - lo) / 2)
    cams, stage, warn = {}, [*map(float, c), r], []
    if a.cameras:
        j = json.loads(Path(a.cameras).read_text(encoding="utf-8"))
        s = j.get("stage")  # the lights stay where they stood: a hat must not light the face anew
        if s and .5 < r / s[3] < 2 and np.linalg.norm(np.subtract(s[:3], c)) < s[3]:
            stage = s
        elif s and set(looks) & ({"clay", "raking", "wire"} | (set() if a.lights else {"studio"})):
            warn.append("this model has another size or place than the one those cameras lit, so the lamps were set anew: `compare --prev` gives no verdict on the face across the two")
        cams.update(j.get("cameras") or {"ref": j})
        if a.jitter:
            cams.update(jittered(cams, a.jitter, c))
    f = a.lens * math.hypot(a.size, a.size) / math.hypot(36, 24)
    pts = {**{k: x.V for k, x in arr.items() if len(x.V)}, **{o.name: strand_points(o) for o in strand_objects()}}
    allV = np.concatenate(list(pts.values()))
    thin = lambda V: np.concatenate([V[:: max(1, len(V) // 20000)], V[V.argmin(0)], V[V.argmax(0)]])
    Q = thin(allV)
    F = thin(np.concatenate([pts[n] for n in a.frame.split(",")])) if a.frame else Q
    for i in range(a.turntable):
        cams[f"az{round(360 * i / a.turntable):03d}"] = around(F, 360 * i / a.turntable, 0, f, a.size)
    for e in filter(None, a.elevations.split(",")):
        cams[f"el{e}"] = around(F, 35, float(e), f, a.size)
    for x in a.focus:
        n, _, az = x.partition(":")
        if n == "face" and n not in pts:
            rg = next((o for o in bpy.context.scene.objects if o.type == "ARMATURE"), None)
            hb = rg and joint_bones(rg).get("head")
            sk = [o for o in obs if hb and o.name in arr and o.find_armature() == rg]
            if sk:
                o = max(sk, key=lambda o: o.name == "body" or len(o.data.vertices) / 1e9)
                own = {g.index for g in o.vertex_groups if g.name in {hb.name, *[b.name for b in hb.children_recursive]}}
                on = [v.index for v in o.data.vertices if sum(g.weight for g in v.groups if g.group in own) > .5]
                if on:  # the cage in its rest place, moved as the head bone moves
                    pts[n] = np.array([rg.matrix_world @ hb.matrix @ hb.bone.matrix_local.inverted() @ rg.matrix_world.inverted() @ o.matrix_world @ o.data.vertices[i].co for i in on])
        if n not in pts:
            raise SystemExit(f"--focus {n}: no such object; have {sorted(pts)}")
        cams[f"close_{n}_{az or 25}"] = around(pts[n], float(az or 25), 8, f, a.size, 1.25)
    if not cams:
        raise SystemExit("give --cameras, --turntable, --elevations or --focus")
    for v in cams.values():  # compare turns pixels into mm with the depth of what this camera really sees
        uv, z = project(v, Q)
        on = (z > 0) & (uv > 0).all(1) & (uv < np.array(v["size"])).all(1)
        if on.any():
            v["subject_m"] = round(float(np.median(z[on])), 4)
    sc = bpy.context.scene
    sc.render.engine = "CYCLES"
    dev = gpu()
    sc.cycles.seed, sc.render.film_transparent, sc.render.use_persistent_data = 0, True, True
    sc.cycles.transparent_max_bounces = 64  # layers of hair or leaf cards; at the default of 8 they go black
    im = sc.render.image_settings
    im.file_format, im.color_mode, im.color_depth = "PNG", "RGBA", "8"
    sc.render.use_compositing = sc.render.use_sequencer = False
    hdri = a.hdri
    if not hdri or not Path(hdri).is_file():
        hit = [p for k in ("LOCAL", "SYSTEM") for p in Path(bpy.utils.resource_path(k) or ".").glob("datafiles/studiolights/world/*.exr")]
        if hdri and hdri not in [p.stem for p in hit]:
            raise SystemExit(f"--hdri {hdri}: no such file, and Blender ships {sorted(p.stem for p in hit)}")
        hdri = str(next((p for p in hit if p.stem == (hdri or "interior")), hit[0])) if hit else None
    st = Stage(obs, np.array(stage[:3]), stage[3], json.loads(Path(a.lights).read_text(encoding="utf-8")) if a.lights else None, [float(x) for x in a.key.split(",")] if a.key else None)
    fl = None
    if a.ground:
        me, g = bpy.data.meshes.new("floor"), r * 12
        me.from_pydata([(c[0] + x * g, c[1] + y * g, lo[2]) for x, y in ((-1, -1), (1, -1), (1, 1), (-1, 1))], [], [(0, 1, 2, 3)])
        me.materials.append(material("m3d_floor", (.4, .4, .4), .7))
        fl = bpy.data.objects.new("m3d_floor", me)
        sc.collection.objects.link(fl)
        fl.is_shadow_catcher = True
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    cob, files, before = None, [], {}
    stamp = {"sha256": hashlib.sha256(Path(a.model).read_bytes()).hexdigest(), "pose": pose_of(obs, given), "hide": a.hide}

    def lit_by(lk):
        """What lights this look, and where the lamps that stand round the model have their centre and reach."""
        real = lk in ("studio", "beauty")
        w = Path(a.lights).read_bytes() if a.lights and real else a.key.encode() if a.key and lk == "studio" else Path(hdri).stem.encode() if lk == "beauty" and hdri else b""
        return {"light": hashlib.sha256(w + (b"|ground" if a.ground and real else b"")).hexdigest()[:16], "stage": None if a.lights and real or lk not in ("studio", "clay", "raking", "wire") else [round(x, 5) for x in stage]}
    if (out / "cameras.json").is_file():
        before = json.loads((out / "cameras.json").read_text(encoding="utf-8")).get("files", {})
    for k, cam in cams.items():
        cob = set_camera(cam, cob)
        for lk in looks if not cam.get("jitter_of") else [x for x in looks if x in ("studio" if "studio" in looks else looks[0], "parts")]:
            lit = lk in ("studio", "beauty", "clay", "raking", "wire")
            st.look(lk, cam, hdri)
            if fl:
                fl.hide_render = lk not in ("studio", "beauty")
            sc.cycles.samples, sc.cycles.use_denoising = (a.samples, lk != "wire") if lit else (1 if lk == "parts" else 16, False)
            sc.cycles.filter_width = .01 if lk == "parts" else 1.5  # one object per pixel, no blending
            p = out / f"{k}__{lk}.png"
            sc.render.filepath = str(p.resolve())
            bpy.ops.render.render(write_still=True)
            files.append(p.name)
            before[p.name] = {**stamp, **lit_by(lk), "camera": cam, **({"colours": {n: c for n, (_, c) in st.ids.items()}} if lk == "parts" else {})}
    if "parts" in looks:
        (out / "parts.json").write_text(json.dumps({n: c for n, (_, c) in st.ids.items()}), encoding="utf-8")
    man = {"model": str(a.model), "sha256": stamp["sha256"], "looks": looks, "stage": stage, "cameras": cams, "files": {n: r for n, r in before.items() if (out / n).is_file()}}
    (out / "cameras.json").write_text(json.dumps(man, indent=1), encoding="utf-8")
    warn += ["--lights replaces --hdri and the light rig in studio and beauty, and turns AgX off: render without it to judge the model in another light"] if a.lights and "beauty" in looks else []
    result({"ok": True, "device": dev, **({"warnings": warn} if warn else {}), "out": str(out), "files": files, "cameras": str(out / "cameras.json"), "seconds": round(time.time() - t0, 1)})


guarded(main)
