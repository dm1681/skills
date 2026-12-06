"""Write an engine-ready FBX from a rigged, animated GLB.

  blender -b --factory-startup -P export_fbx.py -- IN.glb OUT.fbx

Exports the armature, the meshes and the active animation, with the textures
embedded under proper file names. Make the FBX from the repaired GLB
(fix_rig_materials.py), never from Tripo's own FBX: that carries the same broken
normal map and embeds its textures without file extensions. Axes and scale follow
the usual Unity settings (-Z forward, Y up, scale applied, no leaf bones).
Prints one line starting with "[export_fbx]" and a JSON object.
"""
import json
import sys
from pathlib import Path

import bpy

args = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
if len(args) != 2:
    raise SystemExit(__doc__)
src, out = (str(Path(p).resolve()) for p in args)
bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.import_scene.gltf(filepath=src)
# The glTF importer adds a display mesh for bones (an icosphere); keep it out of the FBX.
for shape in {pb.custom_shape for o in bpy.data.objects if o.type == "ARMATURE"
              for pb in o.pose.bones if pb.custom_shape}:
    bpy.data.objects.remove(shape, do_unlink=True)
Path(out).parent.mkdir(parents=True, exist_ok=True)
bpy.ops.export_scene.fbx(
    filepath=out, object_types={"ARMATURE", "MESH"}, add_leaf_bones=False,
    bake_anim=True, bake_anim_use_all_actions=False, bake_anim_use_nla_strips=False,
    path_mode="COPY", embed_textures=True, axis_forward="-Z", axis_up="Y",
    apply_scale_options="FBX_SCALE_ALL", use_armature_deform_only=True)
arms = [o for o in bpy.data.objects if o.type == "ARMATURE"]
print("[export_fbx] " + json.dumps({
    "out": out, "bytes": Path(out).stat().st_size,
    "bones": sum(len(a.data.bones) for a in arms),
    "meshes": sum(o.type == "MESH" for o in bpy.data.objects),
    "images": [i.name for i in bpy.data.images]}))
