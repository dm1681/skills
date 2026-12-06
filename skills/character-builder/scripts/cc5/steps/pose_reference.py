# cc5run step: pose_reference | kind: neutral
"""Record a pose as skin rotations, so an avatar refit from the same base poses identically.

The mesh follows each bone's skin rotation (posed world rotation times the inverse of the
bind world rotation). Layer keys rotate a bone from CC5's rest stance, and the stance's
offset from the bind pose changes when AdjustBonesToFitMorph refits the bones, so the same
keys pose a morph differently from its base (3 to 6 deg on a bodybuilder's legs). Run this
on the avatar the wrap reference was exported from (the base) with the pose that export
used; pass the output as `pose` to every later step on the morphed avatar (posed_readback,
export_base). fit_body writes skin rotations itself; this step upgrades older pose files.

ARGS
  avatar   (required) the avatar the pose was made on (the base)
  pose     (required) pose spec or .pose.json with legacy "keys" (any skin_rotations in it
           are ignored and re-measured)
  out      (required) JSON path: the pose with "skin_rotations" added
RESULT: bones recorded, the largest skin rotation, the output file.
"""
import json
import os
import RLPy

av = avatar_from(ARGS)
ref_pose = read_pose(ARGS["pose"])
ref_pose.pop("skin_rotations", None)
ref_pose.pop("skin_rotations_source", None)
apply_pose(av, ref_pose, os.path.join(LOGDIR, SCRIPT + "_eval.png"))
rec = skin_rotations(av)
ref_pose["skin_rotations"] = rec
ref_pose["skin_rotations_source"] = {"avatar": ARGS["avatar"], "pose": ARGS["pose"] if isinstance(ARGS["pose"], str)
                                     else "inline", "note": "skin rotation = posed world * inverse bind world"}
with open(ensure_dir(ARGS["out"]), "w", encoding="utf-8") as f:
    json.dump(ref_pose, f, indent=1)
big = sorted(((round(_quat_angle_deg(q), 2), n) for n, q in rec.items()), reverse=True)[:8]
RESULT["bones"] = len(rec)
RESULT["largest_deg"] = big
RESULT["out"] = file_info(ARGS["out"])
log("pose_reference", json.dumps({"bones": len(rec), "largest": big}))
