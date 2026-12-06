# cc5run step: posed_readback | kind: neutral
"""World-space vertices of an avatar's meshes in a given pose (input for correct_target.py).

Pose the avatar exactly as the posed export was posed (same pose spec, same default
stance), so the readback of the base avatar matches its posed USD export.
GetVertices(True) returns CC_Base_Body in the bind OBJ's body-group order (sorted
vertex indices of the body faces), in CC5 world units (cm, Z up).

ARGS
  avatar   .ccAvatar to load (omit to use the scene's avatar)
  pose     pose spec or .pose.json path (omit for CC5's default stance)
  meshes   default ["CC_Base_Body"]
  out      (required) JSON path: {"avatar", "pose", "meshes": {name: [[x, y, z], ...]}}
"""
import json
import os
import RLPy

av = avatar_from(ARGS)
pose = apply_pose(av, ARGS.get("pose"), os.path.join(LOGDIR, SCRIPT + "_eval.png"))
RLPy.RGlobal.RenderImage(os.path.join(LOGDIR, SCRIPT + "_eval.png"))
data = {"avatar": ARGS.get("avatar", av.GetName()), "pose": pose, "units": "cm, CC5 world (Z up)", "meshes": {}}
for name in ARGS.get("meshes", ["CC_Base_Body"]):
    m = mesh(av, name)
    data["meshes"][name] = [[v.x, v.y, v.z] for v in m.GetVertices(True)]
with open(ensure_dir(ARGS["out"]), "w", encoding="utf-8") as f:
    json.dump(data, f)
RESULT["out"] = file_info(ARGS["out"])
RESULT["counts"] = {k: len(v) for k, v in data["meshes"].items()}
RESULT["bones"] = bone_positions(av, ("CC_Base_L_Hand", "CC_Base_R_Hand", "CC_Base_Head"))
