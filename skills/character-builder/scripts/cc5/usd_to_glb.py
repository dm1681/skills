"""Convert CC5's static posed USD into a GLB (inside Blender; measuring tools and make_target read GLB).

  blender -b --factory-startup -P usd_to_glb.py -- IN.usd OUT.glb [--fbx SAME_AVATAR.fbx] [--keep-overlays]

CC5's static current-pose USD export (export_base) writes exactly the viewport pose,
without the per-mesh bind-pose offsets an FBX import shows in Blender. Its hair has no UVs
and its materials are MDL, so this script:
- copies UVs from an FBX export of the same avatar (--fbx) onto meshes that have none
  (the loop topology is identical);
- rebuilds each material as a plain Principled BSDF named <material>_cm with the base colour
  and opacity maps (from the FBX's texture folders when given, so the skin colour is baked in;
  otherwise from the USD's Materials/Textures folder);
- drops CC_Base_EyeOcclusion and CC_Base_TearLine (alpha-only overlays that render opaque
  without CC5's shader) unless --keep-overlays;
- for a USD exported at SubD level 1 or more, which holds each mesh once per level (the
  level-0 prim, then <mesh>_0 at level 1, <mesh>_1 at level 2, ...), keeps only the finest
  copy under the plain name (--keep-duplicates to keep them all).
The GLB is Y up, metres, no skin, no morphs. Prints the part extents and one JSON line
starting with "[usd_to_glb]".
"""
import json
import os
import sys

import bpy
import numpy as np

argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
if len(argv) < 2:
    raise SystemExit(__doc__)
src, dst = os.path.abspath(argv[0]), os.path.abspath(argv[1])
fbx = os.path.abspath(argv[argv.index("--fbx") + 1]) if "--fbx" in argv else None
keep_overlays = "--keep-overlays" in argv

bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.wm.usd_import(filepath=src)
sc = bpy.context.scene
for o in list(sc.objects):
    if o.type in ("CAMERA", "LIGHT"):
        bpy.data.objects.remove(o, do_unlink=True)
if not keep_overlays:
    for o in list(sc.objects):
        if o.type == "MESH" and (o.name.startswith("CC_Base_EyeOcclusion") or o.name.startswith("CC_Base_TearLine")):
            bpy.data.objects.remove(o, do_unlink=True)
# A USD exported at SubD level N (export_base posed_usd_subdiv) holds every mesh once per level:
# the level-0 prim, then <mesh>_0 (level 1), <mesh>_1 (level 2), ... Keep the finest copy under
# the plain name.
dropped_level0 = []
if "--keep-duplicates" not in argv:
    by_name = {o.name: o for o in sc.objects if o.type == "MESH"}
    for name, o in list(by_name.items()):
        copies = [by_name[name + "_%d" % k] for k in range(8) if name + "_%d" % k in by_name]
        if not copies:
            continue
        group = [o] + copies
        best = max(group, key=lambda m: len(m.data.vertices))
        if best is o:
            continue
        for m in group:
            if m is not best:
                bpy.data.objects.remove(m, do_unlink=True)
        best.name = name
        dropped_level0.append({"name": name, "kept_verts": len(best.data.vertices), "copies": len(group) - 1})
usd_objs = list(sc.objects)
tex_dirs = []
uv_copied = []
if fbx:
    bpy.ops.import_scene.fbx(filepath=fbx)
    fobjs = [o for o in sc.objects if o not in usd_objs]
    fmesh = {o.name.split(".")[0]: o for o in fobjs if o.type == "MESH"}
    for o in [o for o in usd_objs if o.type == "MESH"]:
        if o.data.uv_layers:
            continue
        f = fmesh.get(o.name.split(".")[0])
        if not f or len(f.data.loops) != len(o.data.loops) or not f.data.uv_layers:
            print("no UV donor for", o.name)
            continue
        a = np.zeros(len(o.data.loops), np.int64)
        b = np.zeros(len(f.data.loops), np.int64)
        o.data.loops.foreach_get("vertex_index", a)
        f.data.loops.foreach_get("vertex_index", b)
        if not np.array_equal(a, b):
            print("topology differs for", o.name)
            continue
        uv = np.zeros(len(f.data.loops) * 2)
        f.data.uv_layers[0].data.foreach_get("uv", uv)
        o.data.uv_layers.new(name="st0").data.foreach_set("uv", uv)
        uv_copied.append(o.name)
    for o in fobjs:
        bpy.data.objects.remove(o, do_unlink=True)
    base = os.path.splitext(fbx)[0]
    tex_dirs = [base + ".fbm", os.path.join(os.path.dirname(fbx), "textures")]
meshes = [o for o in sc.objects if o.type == "MESH"]
usd_tex = os.path.join(os.path.dirname(src), "Materials", "Textures")
FBX_NAME = {"BaseColor": "Diffuse", "Opacity": "Opacity"}


def texture(mat, kind):
    for d in tex_dirs:
        for m in (mat, mat + "_Transparency"):
            for ext in (".png", ".jpg"):
                p = os.path.join(d, m + "_" + FBX_NAME[kind] + ext)
                if os.path.exists(p):
                    return p
    for ext in (".png", ".jpg", ".tga"):
        p = os.path.join(usd_tex, mat, mat + "_" + kind + ext)
        if os.path.exists(p):
            return p
    return None


done = {}
for o in meshes:
    for slot in o.material_slots:
        m = slot.material
        if not m or m.name in done:
            continue
        base = m.name.split(".")[0]
        nm = bpy.data.materials.new(base + "_cm")
        nm.use_nodes = True
        nt = nm.node_tree
        bsdf = next(n for n in nt.nodes if n.type == "BSDF_PRINCIPLED")
        bc, op = texture(base, "BaseColor"), texture(base, "Opacity")
        if bc:
            n = nt.nodes.new("ShaderNodeTexImage")
            n.image = bpy.data.images.load(bc)
            nt.links.new(n.outputs["Color"], bsdf.inputs["Base Color"])
        if op:
            n2 = nt.nodes.new("ShaderNodeTexImage")
            n2.image = bpy.data.images.load(op)
            n2.image.colorspace_settings.name = "Non-Color"
            nt.links.new(n2.outputs["Color"], bsdf.inputs["Alpha"])
            try:
                nm.surface_render_method = "DITHERED"
            except Exception:
                pass
        bsdf.inputs["Roughness"].default_value = 0.6
        done[m.name] = (nm, bool(bc), bool(op))
    for slot in o.material_slots:
        if slot.material and slot.material.name in done:
            slot.material = done[slot.material.name][0]
dg = bpy.context.evaluated_depsgraph_get()


def extents(part):
    pts = []
    for o in meshes:
        if part in o.name:
            ev = o.evaluated_get(dg)
            me = ev.to_mesh()
            pts += [tuple(ev.matrix_world @ v.co) for v in me.vertices]
            ev.to_mesh_clear()
    if not pts:
        return None
    P = np.asarray(pts)
    return [np.round(P.min(0), 3).tolist(), np.round(P.max(0), 3).tolist()]


ext = {part: extents(part) for part in ("Body", "Eye", "Teeth", "Hair")}
bpy.ops.object.select_all(action="DESELECT")
for o in meshes:
    o.select_set(True)
bpy.ops.export_scene.gltf(filepath=dst, export_format="GLB", use_selection=True, export_apply=True,
                          export_animations=False, export_skins=False, export_morph=False, export_yup=True)
info = {"out": dst, "bytes": os.path.getsize(dst), "meshes": [(o.name, len(o.data.vertices)) for o in meshes],
        "materials": {k.split(".")[0]: {"base_color": v[1], "opacity": v[2]} for k, v in done.items()},
        "uv_copied": uv_copied, "level0_duplicates_dropped": dropped_level0, "extents_blender_zup": ext}
print("[usd_to_glb]", json.dumps(info))
