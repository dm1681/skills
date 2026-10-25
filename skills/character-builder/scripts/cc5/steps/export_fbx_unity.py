# cc5run step: export_fbx_unity | kind: export
"""Unity-preset FBX of a saved avatar: skeleton, facial blendshapes, PNG textures.

Make this the last call of a CC5 session: CC5 often crashes 2-15 s after a scripted FBX
export returns (the file on disk is complete), and shaping calls hang after any export.
One FBX per step; run the step twice for both variants.

ARGS
  avatar        .ccAvatar to load (omit to use the scene's avatar)
  out           (required) .fbx path; textures land beside it (<stem>.fbm and textures/)
  variant       "bind" (default: bind pose, no motion) or "current_pose" (the pose below,
                exported as a one-frame motion)
  pose          pose spec or .pose.json path, for variant current_pose
  subdivision   output subdivision level (default 2, the face-rig deliverable: level 1 left 18% of
                a CC5 body's edge length faceted at inspect scale; 1 stays available). 0 exports
                the base mesh as is
  eye_overlays  default true: keep CC_Base_TearLine and CC_Base_EyeOcclusion, the alpha-blended
                overlays of CC5's eye system that its Unity shaders use (wet lid margin, soft
                corner shadow). false adds RemoveTearLineAndOcclusion
  subdiv_mode   "auto" (default): SetExportLevel(N) when the avatar has HD SubD levels
                (GetMaxSubdivMeshLevel() >= N, the Unity Pipeline plugin's route), otherwise
                SwitchSubdivMeshLevel(N) for the export and back afterwards (works on CC3+
                bases, whose max level reads 0). Or force "export_level", "switch" or "bake"
                (smooth-mesh setting + EnableBakeSubdivision)
  texture_size  4096 (default), 2048, 1024, ... or "Original"
  texture_format "Png" (default), "Jpeg", "Tga", ...
  fbx_key       default true: also write the .fbxkey CC5 needs to read the FBX back
  bind_pose     default true (EnableBasicBindPose; made no geometric difference in testing)
  reset_bone_scale  default true: bake bone scale into the mesh (EExportFbxOptions2_ResetBoneScale).
                Without it the FBX keeps the avatar's proportions partly as bone scale, and
                Blender showed the Neutral base 5% taller with the jaw region off
  options, options2, options3   extra enum suffixes to OR in, e.g. ["ExportJson"] for options3
RESULT: file, subdivision method and levels, the option values used.
"""
import os
import RLPy

av = avatar_from(ARGS)
out = ARGS["out"]
ensure_dir(out)
variant = ARGS.get("variant", "bind")
o1 = ["ExportPbrTextureAsImageInOneDirectory"]
if not ARGS.get("eye_overlays", True):
    o1.append("RemoveTearLineAndOcclusion")
if ARGS.get("fbx_key", True):
    o1.append("FbxKey")
o2 = ["UnityPreset", "RenameDuplicateMaterialName"]
if ARGS.get("reset_bone_scale", True):
    # CC5 keeps part of the body shape as bone scale (90 bones on the Neutral base). Without this
    # flag Blender imports the mesh 5% taller (rest pose) and other tools mis-scale the jaw region;
    # Reallusion's own Unity Pipeline plugin exports with it.
    o2.append("ResetBoneScale")
o3 = []
o1 += ARGS.get("options", [])
o2 += ARGS.get("options2", [])
o3 += ARGS.get("options3", [])
s = RLPy.RExportFbxSetting()
s.SetOption(flags("EExportFbxOptions_", o1))
s.SetOption2(flags("EExportFbxOptions2_", o2))
s.SetOption3(flags("EExportFbxOptions3_", o3) if o3 else RLPy.EExportFbxOptions3__None)
s.EnableBasicBindPose(bool(ARGS.get("bind_pose", True)))
size = str(ARGS.get("texture_size", 4096))
s.SetTextureSize(enum("EExportTextureSize_", "Original" if size == "Original" else "Size_" + size))
s.SetTextureFormat(enum("EExportTextureFormat_", ARGS.get("texture_format", "Png")))

if variant == "current_pose":
    RESULT["pose"] = apply_pose(av, ARGS.get("pose"), os.path.join(LOGDIR, SCRIPT + "_eval.png"))
    fps = RLPy.RGlobal.GetFps()
    frame = fps.GetFrameIndex(RLPy.RGlobal.GetTime())
    s.EnableExportMotion(True)
    s.SetExportMotionFps(fps)
    s.SetExportMotionRange(RLPy.RRangePair(frame, frame))
elif variant == "bind":
    s.EnableExportMotion(False)
else:
    raise ValueError("variant must be 'bind' or 'current_pose'")

level = int(ARGS.get("subdivision", 2))
mode = ARGS.get("subdiv_mode", "auto")
sub = {"requested": level, "before": subdivision_info(av)}
keep = prev_level = None
if level > 0:
    max_hd = av.GetMaxSubdivMeshLevel()
    if mode == "export_level" or (mode == "auto" and isinstance(max_hd, int) and max_hd >= level):
        s.SetExportLevel(level)
        sub["method"] = "export_level: SetExportLevel(%d), the avatar has SubD levels up to %s" % (level, max_hd)
    elif mode in ("auto", "switch"):
        prev_level = switch_subdivision(av, level)
        sub["method"] = "switch: SwitchSubdivMeshLevel(%d) for the export (max level reads %s)" % (level, max_hd)
    elif mode == "bake":
        keep = set_object_subdivision(av, level)
        s.EnableBakeSubdivision(True)
        sub["method"] = "bake: smooth-mesh setting + EnableBakeSubdivision"
    else:
        raise ValueError("subdiv_mode must be auto, export_level, switch or bake")
    sub["after"] = subdivision_info(av)
else:
    s.SetExportLevel(0)
    sub["method"] = "none (SubD 0)"
RESULT["subdivision"] = sub
RESULT["options"] = {"options": o1, "options2": o2, "options3": o3, "variant": variant}
log("subdivision", sub)
timed("ExportFbxFile %s" % os.path.basename(out), RLPy.RFileIO.ExportFbxFile, av, out, s)
RESULT["fbx"] = file_info(out)
key_path = os.path.splitext(out)[0] + ".fbxkey"
RESULT["fbxkey"] = file_info(key_path)
if keep is not None:
    restore_object_subdivision(av, keep)
if prev_level is not None:
    switch_subdivision(av, prev_level)
if not RESULT["fbx"]["exists"]:
    raise RuntimeError("ExportFbxFile wrote nothing: %s" % out)
