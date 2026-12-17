"""Export a .blend, read the file back in a separate Blender, and list what changed.

Blender's exporters say FINISHED even when maps, morphs or scale were lost, so
only the re-imported file counts as the deliverable.
"""
import argparse, re, subprocess, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
from common import *


def census(path):
    obs = load(path)
    A = [Arrays(o) for o in obs]
    lo, hi = bounds(A)
    P, w = [], []
    for a in A:  # area-weighted surface samples, the same for any vertex order
        n, ar = a.normals()
        k = ar > 0
        P.append(a.V[a.T[k]].mean(1))
        w.append(ar[k])
    P, w = np.concatenate(P), np.concatenate(w)
    mats = {s.material for o in obs for s in o.material_slots if s.material}
    maps = set()
    for m in mats:
        for b in shaders(m):
            for s in b.inputs:
                if s.is_linked:
                    maps.add(f"{plain(m)}: {s.name}")
    arm = [o for o in bpy.context.scene.objects if o.type == "ARMATURE"]
    return {"strands": sorted(o.name for o in bpy.context.scene.objects if o.type == "CURVES" and not o.hide_render), "bounds_m": [np.round(lo, 5).tolist(), np.round(hi, 5).tolist()], "area_m2": round(float(w.sum()), 6), "centroid": np.round((P * w[:, None]).sum(0) / w.sum(), 5).tolist(),
            "triangles": int(sum(len(a.T) for a in A)), "objects": sorted(o.name for o in obs), "materials": sorted(plain(m) for m in mats), "linked_inputs": sorted(maps),
            "scatter": sorted(plain(m) for m in mats for b in shaders(m) if b.inputs["Subsurface Weight"].default_value > 0),
            "deform": sorted({b.name for o in arm for b in o.data.bones if b.use_deform} | {o.parent_bone for o in obs if o.parent_type == "BONE"}),
            "images": sum(1 for i in bpy.data.images if i.size[0] > 0 and i.users), "uv_objects": sum(bool(a.uv) for a in A),
            "bones": sorted(b.name for o in arm for b in o.data.bones), "skinned": sum(any(m.type == "ARMATURE" for m in o.modifiers) for o in obs),
            "morphs": sorted({k.name for o in obs if o.type == "MESH" and o.data.shape_keys for k in o.data.shape_keys.key_blocks[1:]}), "actions": len(bpy.data.actions)}


def plain(m):
    """The name without the number that Blender adds to a second one."""
    return re.sub(r"\.\d{3}$", "", m.name)


def write(dst):
    e = dst.suffix.lower()
    vl = bpy.context.view_layer
    # Objects hidden from renders are not written, and not removed either: a hidden cutter still makes the hole in its part.
    out = [o.name for o in vl.objects if not o.hide_render or o.type in ("ARMATURE", "EMPTY")]
    for o in [o for o in bpy.data.objects if o.name not in out]:
        for c in o.children:
            m, c.parent = c.matrix_world.copy(), None
            c.matrix_world = m
    todo = [vl.layer_collection]
    while todo:
        k = todo.pop()
        k.hide_viewport = k.collection.hide_viewport = False
        todo += k.children
    for n in out:  # what is hidden in the viewport only cannot be selected
        bpy.data.objects[n].hide_viewport = bpy.data.objects[n].hide_render = False
        bpy.data.objects[n].hide_set(False)
    bpy.ops.object.select_all(action="DESELECT")
    for o in [o for o in bpy.context.scene.objects if o.type in ("CURVE", "SURFACE", "META", "FONT") and not o.hide_render]:
        o.select_set(True)  # the OBJ exporter writes a live curve twice
        bpy.context.view_layer.objects.active = o
    if bpy.context.selected_objects:
        bpy.ops.object.convert(target="MESH")
        out += [o.name for o in bpy.context.selected_objects if o.name not in out]  # metaballs come back under another name
    bpy.ops.object.select_all(action="DESELECT")
    out = [bpy.data.objects[n] for n in out if n in bpy.data.objects]
    for o in out:
        o.select_set(True)
    dst.parent.mkdir(parents=True, exist_ok=True)
    keys = any(o.type == "MESH" and o.data.shape_keys for o in out)
    rigged = any(o.type == "ARMATURE" for o in out)
    stuck = []
    for o in out if keys or e == ".fbx" and rigged else []:
        # with keys the exporters leave the modifiers of every object out, so bake those of the others here; the FBX one
        # writes the five or more bones that subdividing blends into a vertex, and engines drop what exceeds four
        live = [m for m in getattr(o, "modifiers", []) if m.type != "ARMATURE" and m.show_viewport]
        if o.type != "MESH":
            continue
        vl.objects.active = o
        if live and o.data.shape_keys:
            stuck.append(f"{o.name}: {', '.join(m.type.lower() for m in live)}")
        elif live:
            if o.data.users > 1:
                o.data = o.data.copy()
            for m in live:
                bpy.ops.object.modifier_apply(modifier=m.name)
        if rigged and len(o.vertex_groups) > 4 and any(m.type == "ARMATURE" for m in o.modifiers):
            four_bones(o)
    if e in (".glb", ".gltf"):
        # export_apply bakes modifiers, and silently drops shape keys; keep keys when there are any
        bpy.ops.export_scene.gltf(filepath=str(dst), export_format="GLB" if e == ".glb" else "GLTF_SEPARATE", export_apply=not keys, export_yup=True, export_morph=True, export_skins=True, export_tangents=False, use_renderable=True, use_selection=True)
    elif e == ".fbx":
        bpy.ops.export_scene.fbx(filepath=str(dst), use_selection=True, path_mode="COPY", embed_textures=True, add_leaf_bones=False, use_mesh_modifiers=not keys, mesh_smooth_type="FACE", apply_scale_options="FBX_SCALE_UNITS", use_armature_deform_only=rigged, bake_anim=bool(bpy.data.actions), object_types={"MESH", "ARMATURE", "EMPTY", "OTHER"})
    elif e == ".obj":
        bpy.ops.wm.obj_export(filepath=str(dst), export_selected_objects=True, export_pbr_extensions=True)
    elif e == ".stl":
        bpy.ops.wm.stl_export(filepath=str(dst), export_selected_objects=True, global_scale=1000.0)  # printers read STL as millimetres
    else:
        raise SystemExit(f"cannot export {e}; use .glb, .gltf, .fbx, .obj or .stl")
    return stuck


def main():
    ap = argparse.ArgumentParser(prog="export", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("model")
    ap.add_argument("out", help="deliverable: .glb .gltf .fbx .obj .stl; or - to take a census only")
    a = ap.parse_args(argv())
    if a.out == "-":
        result({"ok": True, **census(a.model)})
    before, dst = census(a.model), Path(a.out).resolve()
    stuck = write(dst)
    p = subprocess.run([bpy.app.binary_path, "-b", "--factory-startup", "--python-exit-code", "3", "-P", __file__, "--", str(dst), "-"], capture_output=True)
    line = next((l for l in p.stdout.decode("utf-8", "replace").splitlines() if l.startswith("@@")), None)
    if not line:
        result({"ok": False, "error": "the exported file does not import", "tail": p.stdout.decode("utf-8", "replace").splitlines()[-8:]}, code=2)
    after = json.loads(line[2:])
    if not after.get("ok"):
        result({"ok": False, "error": "the exported file does not import", "detail": after}, code=2)
    bad, note = [], []
    b, c = np.array(before["bounds_m"]), np.array(after["bounds_m"])
    d = float(np.linalg.norm(b[1] - b[0]))
    if np.abs(b - c).max() > max(1e-3 * d, 1e-5):
        bad.append(f"bounds moved by {np.abs(b - c).max() * 1000:.2f} mm: {b.tolist()} -> {np.round(c, 5).tolist()}")
    ar = after["area_m2"] / max(before["area_m2"], 1e-12)
    if abs(ar - 1) > .005:
        bad.append(f"surface area changed x{ar:.4f}")
    lost = lambda q: sorted(set(before[q]) - set(after[q]))
    if dst.suffix.lower() not in (".stl", ".obj"):
        for q, why in (("bones", "bones"), ("morphs", "shape keys"), ("materials", "materials")):
            if q == "bones" and (gone := sorted(set(before["deform"]) - set(after["bones"]))):
                bad.append(f"lost bones that skin or parts hang on: {gone[:12]}")
            if lost(q):
                (note if q == "bones" else bad).append(f"lost {why}: {lost(q)[:12]}" + (" (non-deforming bones are left out of FBX on purpose)" if q == "bones" else ""))
        if before["skinned"] and after["skinned"] < before["skinned"]:
            bad.append("skinning was lost")
        gone = [x for x in lost("linked_inputs")]
        if gone:
            (bad if any(x.endswith(("Base Color", "Normal", "Roughness", "Metallic", "Alpha")) for x in gone) else note).append(f"texture inputs that did not survive (bake procedural shaders to images first): {gone[:12]}")
    if lost("scatter"):
        note.append(f"light scattering under the surface is not in the file: {lost('scatter')[:12]}. Set the engine's own skin shader, and judge skin on the .blend")
    if lost("strands"):
        bad.append(f"hair strands are not in the file: {lost('strands')}. Run `portable` first; to leave them out on purpose, hide them from renders in a copy")
    if before["uv_objects"] > after["uv_objects"] and dst.suffix.lower() != ".stl":
        bad.append("UV maps were lost")
    if stuck and dst.suffix.lower() in (".glb", ".gltf", ".fbx"):
        bad.append(f"live modifiers on parts with shape keys are not in the file: {stuck}. Blender cannot apply them once there are keys: apply them first, then make the keys")
    if after["triangles"] != before["triangles"]:
        note.append(f"triangles {before['triangles']} -> {after['triangles']}")
    carry_spec(a.model, dst)
    result({"ok": not bad, "file": str(dst), "bytes": dst.stat().st_size, "problems": bad, "notes": note, "before": {q: v for q, v in before.items() if q not in ("bones", "deform", "linked_inputs")}, "after": {q: v for q, v in after.items() if q not in ("bones", "deform", "linked_inputs", "ok")},
            "next": "run lint and shots on this file, not on the .blend"})


guarded(main)
