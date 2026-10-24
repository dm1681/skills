# cc5run step: base_build | kind: shaping
"""Start a character from a base avatar: load, set sliders, strip, pose, render, save.

ARGS
  base      (required) .ccAvatar to start from, e.g. a Neutral base from CC5's templates
  save      (required) output .ccAvatar
  sliders   {slider id | "Category/Display Name" | unique display name: weight}
  strip     {"clothes": true|[names], "hair": true|[names], "accessories": false|true|[names],
             "keep": ["lash"]}; omit to keep everything
  pose      {"file": .rlPose, "keys": [{"bone": B, "axis": [x,y,z], "deg": d}, ...]} or a JSON path.
            A .ccAvatar does not keep pose keys, so the pose is written to <save>.pose.json
            for export_base and posed_readback to apply again.
  renders   {"front": png, "face": png}
RESULT: saved file, slider weights, removed objects, pose file.
"""
import json
import os

av = load_avatar(ARGS["base"])
if ARGS.get("sliders"):
    RESULT["sliders"] = set_sliders(av.GetAvatarShapingComponent(), ARGS["sliders"])
if ARGS.get("strip"):
    RESULT["removed"] = strip(av, ARGS["strip"])
RESULT["saved"] = save_avatar(av, ARGS["save"])
pose = read_pose(ARGS.get("pose"))
if pose:
    pose_path = os.path.splitext(ARGS["save"])[0] + ".pose.json"
    with open(pose_path, "w", encoding="utf-8") as f:
        json.dump(pose, f, indent=1)
    RESULT["pose_file"] = pose_path
    apply_pose(av, pose, os.path.join(LOGDIR, SCRIPT + "_eval.png"))
RESULT["renders"] = render_all(av, ARGS.get("renders"))
RESULT["subdivision"] = subdivision_info(av)
