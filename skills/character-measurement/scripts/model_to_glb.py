"""Convert a model Blender can import (FBX, OBJ, .blend, glTF) into a static GLB. Runs inside Blender:

  blender -b --factory-startup -P model_to_glb.py -- IN OUT.glb

For the tools that read GLB only (clean.py's mesh checks). Armatures go to their rest
pose and shape keys to zero, then the meshes are written with their materials and
textures and without skin, morphs or animation: the rest-pose surface the engine shows
before any clip plays. Prints one JSON line starting with "[model_to_glb]".
"""
import json
import os
import sys

import bpy

argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
if len(argv) < 2:
    raise SystemExit(__doc__)
src, dst = os.path.abspath(argv[0]), os.path.abspath(argv[1])
ext = os.path.splitext(src)[1].lower()
if ext == ".blend":
    bpy.ops.wm.open_mainfile(filepath=src)
else:
    bpy.ops.wm.read_factory_settings(use_empty=True)
    if ext == ".fbx":
        bpy.ops.import_scene.fbx(filepath=src)
    elif ext in (".glb", ".gltf"):
        bpy.ops.import_scene.gltf(filepath=src)
    elif ext == ".obj":
        bpy.ops.wm.obj_import(filepath=src)
    else:
        raise SystemExit("unsupported model type " + ext)
sc = bpy.context.scene
for o in sc.objects:
    if o.type == "ARMATURE":
        o.data.pose_position = "REST"
meshes = [o for o in sc.objects if o.type == "MESH" and not o.hide_render]
for o in meshes:
    if o.data.shape_keys:
        for kb in o.data.shape_keys.key_blocks:
            kb.value = 0.0
bpy.context.view_layer.update()
for o in bpy.context.view_layer.objects:
    o.select_set(o in meshes)
bpy.ops.export_scene.gltf(filepath=dst, export_format="GLB", use_selection=True, export_apply=True,
                          export_animations=False, export_skins=False, export_morph=False, export_yup=True)
info = {"in": src, "out": dst, "bytes": os.path.getsize(dst), "meshes": [(o.name, len(o.data.vertices)) for o in meshes]}
print("[model_to_glb]", json.dumps(info))
