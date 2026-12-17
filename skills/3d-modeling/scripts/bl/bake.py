"""Bake procedural or high-poly surfaces into image maps that exporters can carry.

  bake MODEL OUT.blend [--objects body,handle] [--maps color,roughness,normal] [--size 2048]
  Parts whose materials are constants or images already are left alone; smaller parts get smaller maps.
  bake MODEL OUT.blend --objects low --high high1,high2 [--cage-mm 3]       high-poly detail onto a low-poly mesh
Each object gets its own set of maps on its active UV map, and one clean material that reads them.
Colour, roughness, metallic and alpha are read off the shader inputs, so no light is ever baked in.
"""
import argparse, sys, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
from common import *

UNLIT = [254 / 255, 1 / 255, 252 / 255]  # a byte colour that no marking has by chance; pure magenta may be painted
INPUT = {"color": ("Base Color", "sRGB"), "roughness": ("Roughness", "Non-Color"), "metallic": ("Metallic", "Non-Color"), "alpha": ("Alpha", "Non-Color"), "normal": ("Normal", "Non-Color")}


def carried(m):
    """True when every input is a constant or a plain image already, so exporters take the material as it is."""
    b = surface(m)[0]
    if b is None:  # shaders that are mixed, or of another kind
        return False
    for s in b.inputs:
        if s.is_linked:
            n = s.links[0].from_node
            cut = lambda n: n.type == "MATH" and s.name == "Alpha" and n.operation == "GREATER_THAN" and not n.inputs[1].is_linked  # exporters know this one sum
            while (n.type in ("NORMAL_MAP", "SEPARATE_COLOR") or cut(n)) and any(i.is_linked for i in n.inputs):
                n = next(i for i in n.inputs if i.is_linked).links[0].from_node
            if n.type != "TEX_IMAGE":
                return False
            v = n.inputs["Vector"]
            while v.is_linked:  # a picture laid on by object coordinates or a projector is as procedural as noise
                q = v.links[0]
                if q.from_node.type == "MAPPING" and not any(i.is_linked for i in q.from_node.inputs if i.name != "Vector"):
                    v = q.from_node.inputs["Vector"]
                elif q.from_node.type == "UVMAP" or q.from_node.type == "TEX_COORD" and q.from_socket.name == "UV":
                    break
                else:
                    return False
    return True


def main():
    ap = argparse.ArgumentParser(prog="bake", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("model")
    ap.add_argument("out")
    ap.add_argument("--objects", help="default: every mesh whose materials are plain Principled shaders")
    ap.add_argument("--maps", help="default: color,roughness,normal, plus metallic and alpha where the materials use them")
    ap.add_argument("--size", type=int, default=2048)
    ap.add_argument("--high", help="high-poly source objects; baking goes from them to the single --objects mesh")
    ap.add_argument("--cage-mm", type=float, default=3.0, help="how far the rays start outside the low-poly mesh")
    ap.add_argument("--samples", type=int, default=16)
    a = ap.parse_args(argv())
    maps = (a.maps or "color,roughness,normal").split(",")
    if set(maps) - set(INPUT):
        raise SystemExit(f"maps must be from {list(INPUT)}")
    t0 = time.time()
    load(a.model)
    high = [bpy.data.objects[n] for n in (a.high or "").split(",") if n]
    want = [n for n in (a.objects or "").split(",") if n]
    obs, skipped = [], {}
    for o in [o for o in bpy.context.scene.objects if o.type == "MESH" and o not in high and not o.hide_render]:
        if want and o.name not in want:
            continue
        mats = [s.material for x in (high or [o]) for s in x.material_slots if s.material]
        if not o.data.uv_layers:
            skipped[o.name] = "no UV map"
        elif maps == ["normal"] and high:
            obs.append(o)  # only the sculpt's shape is asked for, whatever its shader is
        elif not mats or any(surface(m)[0] is None for m in mats):
            skipped[o.name] = "a material is missing, or mixes shaders (glass, eyes, hair): rebuild it for the target engine by hand"
        elif not high and not want and all(carried(m) for m in mats) and not (pictured(mats) and any(x.type == "SOLIDIFY" for x in o.modifiers)):
            skipped[o.name] = "exports as it is"
        else:
            obs.append(o)
    for o in bpy.context.scene.objects:
        if o.type in ("CURVE", "SURFACE", "META", "FONT") and not o.hide_render and (not want or o.name in want):
            mats = [s.material for s in o.material_slots if s.material]
            skipped[o.name] = "a material mixes shaders (glass, eyes, hair): rebuild it for the target engine by hand" if any(surface(m)[0] is None for m in mats) and not want else "exports as it is" if not want and all(carried(m) for m in mats) and not pictured(mats) else f"a {o.type.lower()} has no UV map of its own: convert it to a mesh and unwrap it, then bake"
    if want and (miss := sorted(set(want) - {o.name for o in obs})):
        raise SystemExit(f"cannot bake {miss}: {({n: skipped.get(n, 'hidden, the --high object itself, or not a mesh' if n in bpy.data.objects else 'no such object') for n in miss})}")
    if high and len(obs) != 1:
        raise SystemExit("--high needs exactly one low-poly mesh in --objects")
    if not obs and any(v != "exports as it is" for v in skipped.values()):
        raise SystemExit(f"nothing to bake: {skipped}")
    sc = bpy.context.scene
    sc.render.engine = "CYCLES"
    dev = gpu()
    sc.cycles.samples, sc.cycles.use_denoising = a.samples, False
    sc.render.bake.margin = max(4, a.size // 128)
    sc.render.bake.use_selected_to_active, sc.render.bake.cage_extrusion = bool(high), a.cage_mm / 1000
    sc.render.bake.max_ray_distance = a.cage_mm * 2 / 1000 if high else 0
    out = Path(a.out).resolve()
    out.parent.mkdir(parents=True, exist_ok=True)
    thick = []
    for o in obs:
        if not high:
            own_materials(o)
        elif o.data.users > 1:
            o.data = o.data.copy()
        painted = [m.name for m in o.data.materials if m and m.node_tree and any(n.type in ("TEX_IMAGE", "UVMAP", "TEX_COORD") for n in m.node_tree.nodes)]
        if thicken(o, keep=True):
            thick.append(o.name)
        if painted and maps == ["normal"] and "m3d_thick" in o.data.uv_layers and len(o.data.uv_layers) > 1:
            raise SystemExit(f"{o.name}: thick cloth gets a new UV map, which would scramble the pictures on {painted}. Run bake with all maps and without --high first, then bake the normals onto that result")
    fresh, bare, shape = [], {}, {o: Arrays(o) for o in obs}
    for o, s in shape.items():
        one_tile(o, s, s.uv_active or o.data.uv_layers.active.name)
    rep, area = {}, {o: float(s.normals()[1].sum()) for o, s in shape.items()}
    for o in obs:
        size = min(a.size, max(256, 2 ** math.ceil(math.log2(1.5 * a.size * math.sqrt(max(area[o], 1e-12) / max(*area.values(), 1e-12))))))
        src = high or [o]
        bpy.ops.object.select_all(action="DESELECT")
        for x in [*src, o]:
            x.hide_viewport = x.hide_render = False
            x.hide_set(False)
            x.select_set(True)
        bpy.context.view_layer.objects.active = o
        if "m3d_thick" not in o.data.uv_layers:  # Blender bakes into the active map and materials read the render one
            o.data.uv_layers.active_index = next((i for i, l in enumerate(o.data.uv_layers) if l.active_render), o.data.uv_layers.active_index)
        else:
            o.data.uv_layers.active = o.data.uv_layers["m3d_thick"]
        uses = {} if high and maps == ["normal"] else dict.fromkeys(s.material for x in src for s in x.material_slots if s.material)  # in the order of the slots; a sculpt that gives its shape alone gives no material
        own = [s.material for s in o.material_slots] if maps == ["normal"] and any(s.material for s in o.material_slots) else None
        which = [p.material_index for p in o.data.polygons]
        if high:
            o.data.materials.clear()
            o.data.materials.append(bpy.data.materials.new(o.name + "_bake"))
            o.data.materials[0].use_nodes = True
        use, lost = list(maps), []
        B = [(m.name, b) for m in uses if (b := surface(m)[0])]
        val = lambda s: "linked" if s.is_linked else tuple(np.round(s.default_value, 4)) if hasattr(s.default_value, "__len__") else round(float(s.default_value), 4) if isinstance(s.default_value, (int, float)) else s.default_value
        for s in B[0][1].inputs if B and not own else []:
            if not hasattr(s, "default_value") or not s.enabled:
                continue
            v = {val(b.inputs[s.name]) for _, b in B if s.name in b.inputs}
            k = next((q for q, (n, _) in INPUT.items() if n == s.name), None)
            if len(v) == 1 and "linked" not in v:
                continue
            if any(s.name.startswith(g) and s.name != w and all(w in b.inputs and val(b.inputs[w]) == 0 for _, b in B) for g, w in (("Subsurface", "Subsurface Weight"), ("Coat", "Coat Weight"), ("Sheen", "Sheen Weight"), ("Emission", "Emission Strength"))):
                continue  # the setting of a layer that is off
            if k:
                if k not in use and a.maps:
                    lost.append(f"{s.name} (add {k} to --maps)")
                elif k not in use:
                    use.append(k)
            elif s.name not in ("Tangent", "Coat Normal", "Weight"):
                lost.append(s.name)
        how = {("cut" if any(k.from_node.type == "MATH" and k.from_node.operation == "GREATER_THAN" for k in b.inputs["Alpha"].links) else "clear" if b.inputs["Alpha"].is_linked or b.inputs["Alpha"].default_value < 1 else "solid") for _, b in B if b}
        if {"cut", "clear"} <= how and not own:
            lost.append("Alpha (cut out in one material, see-through in another)")
        targets = {s.material for s in o.material_slots if s.material}
        ims, flat, missed, patch = {}, {}, 0, None
        if high:  # where do the rays meet no sculpt? the margin and the fill below would hide those holes, so a first bake goes without
            g = bpy.data.images.new("m3d_hits", size, size, alpha=False)
            g.colorspace_settings.name = "Non-Color"
            g.pixels.foreach_set(np.tile(np.array([*UNLIT, 1], np.float32), size * size))
            nodes = [(m.node_tree, m.node_tree.nodes.new("ShaderNodeTexImage")) for m in targets]
            for t, n in nodes:
                n.image = g
                t.nodes.active = n
            wide, sc.render.bake.margin, sc.cycles.samples = sc.render.bake.margin, 0, 1
            bpy.ops.object.bake(type="EMIT", use_clear=False)
            sc.render.bake.margin, sc.cycles.samples = wide, a.samples
            for t, n in nodes:
                t.nodes.remove(n)
            px = np.empty(size * size * 4, np.float32)
            g.pixels.foreach_get(px)
            hit = np.abs(px.reshape(-1, 4)[:, :3] - UNLIT).max(1) > 2e-3
            bpy.data.images.remove(g)
            s = Arrays(o)
            ix, tri, bc, _ = texels(s.uv[o.data.uv_layers.active.name][s.TL], size)
            own_px = np.zeros((size, size), bool)
            own_px.ravel()[ix[bc.min(1) >= 0]] = True
            core = own_px.copy()  # without the outermost texels, over which two rasterisers may differ
            for ax, r in ((0, 1), (0, -1), (1, 1), (1, -1)):
                core &= np.roll(own_px, r, ax)
            core = (core if core.any() else own_px).ravel()
            gone = core & ~hit
            missed, kw = float(gone.sum() / max(core.sum(), 1)), max(4, size // 64)
            cs = np.pad(gone.reshape(size, size).astype(np.int32).cumsum(0).cumsum(1), ((1, 0), (1, 0)))
            full = np.argwhere(cs[kw:, kw:] - cs[:-kw, kw:] - cs[kw:, :-kw] + cs[:-kw, :-kw] == kw * kw)  # a square of the map in which nothing was hit
            if len(full):
                y, x = full[len(full) // 2] + kw // 2
                at = np.searchsorted(ix, y * size + x)
                patch = np.round((s.V[s.T[tri[at]]] * bc[at][:, None]).sum(0), 4).tolist()
        for mp in use:
            sock, cs = INPUT[mp]
            g = bpy.data.images.new(f"{o.name}_{mp}", size, size, alpha=False, float_buffer=mp == "normal")
            g.colorspace_settings.name = cs
            g.pixels.foreach_set(np.tile(np.array([*UNLIT, 1], np.float32), size * size))  # marks what the bake never reached
            undo = []
            for m in uses:
                t = m.node_tree
                b, mo = surface(m)
                if mp != "normal":
                    e = t.nodes.new("ShaderNodeEmission")
                    s = b.inputs[sock]
                    if s.is_linked:
                        t.links.new(s.links[0].from_socket, e.inputs["Color"])
                    else:
                        d = s.default_value
                        e.inputs["Color"].default_value = tuple(d) if hasattr(d, "__len__") else (d, d, d, 1)
                    t.links.new(e.outputs[0], mo.inputs["Surface"])
                    undo.append((t, e, b, mo))
            nodes = []
            for m in targets:
                n = m.node_tree.nodes.new("ShaderNodeTexImage")
                n.image = g
                m.node_tree.nodes.active = n
                nodes.append((m.node_tree, n))
            bpy.ops.object.bake(type="NORMAL" if mp == "normal" else "EMIT", use_clear=False)
            for t, e, b, mo in undo:
                t.links.new(b.outputs[0], mo.inputs["Surface"])
                t.nodes.remove(e)
            for t, n in nodes:
                t.nodes.remove(n)
            px = np.empty(size * size * 4, np.float32)
            g.pixels.foreach_get(px)
            px = px.reshape(-1, 4)[:, :3]
            lit = np.abs(px - UNLIT).max(1) > 2e-3
            flat[mp] = {"filled": round(float(lit.mean()), 3), "mean": np.round(px[lit].mean(0), 3).tolist() if lit.any() else None, "spread": round(float(px[lit].std(0).max()), 4) if lit.any() else 0}
            if high:
                flat[mp].update(missed=round(missed, 5), missed_near=patch)
            if lit.any() and not lit.all():
                full = np.ones((len(px), 4), np.float32)
                full[:, :3] = np.where(lit[:, None], px, (.5, .5, 1) if mp == "normal" else np.median(px[lit][::97], 0))
                g.pixels.foreach_set(full.ravel())
            g.filepath_raw, g.file_format = str(out.parent / f"{out.stem}_{g.name}.png"), "PNG"
            g.save()
            ims[mp] = g
        if own:  # only the relief is new: colour and the rest of the low-poly material stay as they are
            o.data.materials.clear()
            for i, m0 in enumerate(own):
                b = surface(m0)[0] if m0 else None
                if b is None:
                    if min(i, len(own) - 1) in {min(k, len(own) - 1) for k in which}:
                        bare.setdefault(o.name, []).append(m0.name if m0 else "an empty slot")
                    o.data.materials.append(m0)
                    continue
                m = m0.copy()
                m.name = m0.name + "_baked"
                t, b = m.node_tree, surface(m)[0]
                n, nm = t.nodes.new("ShaderNodeTexImage"), t.nodes.new("ShaderNodeNormalMap")
                n.image = ims["normal"]
                t.links.new(n.outputs["Color"], nm.inputs["Color"])
                t.links.new(nm.outputs[0], b.inputs["Normal"])
                o.data.materials.append(m)
            o.data.polygons.foreach_set("material_index", which)
            rep[o.name] = {"maps": {k: g.filepath_raw for k, g in ims.items()}, "stats": flat, "not_carried": lost}
            continue
        old = surface(next(iter(uses)))[0] if uses else None
        keep = {s.name: (tuple(s.default_value) if hasattr(s.default_value, "__len__") else s.default_value) for s in old.inputs if hasattr(s, "default_value") and not s.is_linked and s.name != "Normal"} if old else {}
        m = bpy.data.materials.new(o.name + "_baked")
        if uses:
            m.surface_render_method = "BLENDED" if any(x.surface_render_method == "BLENDED" for x in uses) else "DITHERED"
        m.use_nodes = True
        t = m.node_tree
        b = next(n for n in t.nodes if n.type == "BSDF_PRINCIPLED")
        for k, v in keep.items():
            if k in b.inputs:  # the node also lists hidden sockets
                b.inputs[k].default_value = v
        for mp, g in ims.items():
            n = t.nodes.new("ShaderNodeTexImage")
            n.image = g
            if mp == "normal":
                nm = t.nodes.new("ShaderNodeNormalMap")
                t.links.new(n.outputs["Color"], nm.inputs["Color"])
                t.links.new(nm.outputs[0], b.inputs["Normal"])
            else:
                out_ = n.outputs["Color"]
                if mp == "alpha" and "cut" in how and "clear" not in how:  # cut out stays cut out; blended, it would flicker
                    cut = t.nodes.new("ShaderNodeMath")
                    cut.operation, cut.inputs[1].default_value = "GREATER_THAN", .5
                    t.links.new(out_, cut.inputs[0])
                    out_ = cut.outputs[0]
                t.links.new(out_, b.inputs[INPUT[mp][0]])
        o.data.materials.clear()
        o.data.materials.append(m)
        for p in o.data.polygons:
            p.material_index = 0
        fresh.append(o.name)
        rep[o.name] = {"maps": {k: g.filepath_raw for k, g in ims.items()}, "stats": flat, "not_carried": lost}
    for o in obs:
        k = "m3d_thick" if "m3d_thick" in o.data.uv_layers else o.data.uv_layers.active.name if o.name in fresh else None
        if k:  # the old maps have done their work: pictures were read through them, and engines take the first map for the only one
            for n in [u.name for u in o.data.uv_layers if u.name != k]:
                o.data.uv_layers.remove(o.data.uv_layers[n])
            t = o.data.uv_layers[k]
            t.name, t.active_render = "UVMap" if k == "m3d_thick" else k, True
    for x in high:
        x.hide_render = True
        x.hide_set(True)
    thin = {n: max(s["filled"] for s in r["stats"].values()) for n, r in rep.items() if r["stats"]}
    bad = [f"{n}: its UVs cover only {100 * v:.1f}% of the map, so nearly all of the resolution is wasted: unwrap or pack them first" for n, v in thin.items() if 0 < v < .1]
    bad += [f"{n}: the relief was not put on {v}: these are no plain Principled shaders, and stay as they were. Link the normal map into them by hand, or give them one" for n, v in bare.items()]
    bad += [f"{n}: {k} map is empty" for n, r in rep.items() for k, s in r["stats"].items() if not s["filled"]] + [f"{n}: its materials differ in, or texture, {r['not_carried']}, which the baked material holds as one value: name its map where one is offered, else split the object by material" for n, r in rep.items() if r["not_carried"]]
    bad += [f"{n}: in {100 * s['missed']:.2f}% of the texels of its UV map the rays met nothing of the --high object{', a whole patch of them near ' + str(s['missed_near']) if s['missed_near'] else ''}, and the maps were filled in there: raise --cage-mm, or fit the two shapes to each other" for n, r in rep.items() if r["stats"] and "missed" in (s := next(iter(r["stats"].values()))) and (s["missed"] > .01 or s["missed_near"])]
    bpy.ops.wm.save_as_mainfile(filepath=str(out), compress=True)
    carry_spec(a.model, out)
    result({"ok": not bad, "saved": str(out), "device": dev, "baked": rep, "thickness_applied": thick, "skipped": skipped, "problems": bad, "seconds": round(time.time() - t0, 1), "next": "render the baked file next to the source through the same cameras: they should match"})


guarded(main)
