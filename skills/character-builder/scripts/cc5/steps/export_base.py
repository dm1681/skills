# cc5run step: export_base | kind: export
"""Everything the morph round trip needs from the base avatar, in one export session.

Run it on the exact avatar file that build_morph will load later: the .ObjKey only
works for the avatar it was exported from.

ARGS
  avatar            .ccAvatar to load first (omit to use the scene's avatar)
  out_dir           (required) output folder
  name              file stem, default "base"
  bind_obj          default true: <name>_bind.obj + .mtl + textures. Bind pose, Y up, cm,
                    with materials (make_target matches by material and UV; tint_iris reads
                    the eye maps from its texture folder)
  keyed_obj         default true: <name>_keyed.obj + <name>_keyed.ObjKey. Same vertex order,
                    no materials; CreateSlider silently does nothing without this key
  pose              pose spec or .pose.json path, applied before the posed exports
  posed_usd         default true: <name>_posed.usd, static, the current pose, character only.
                    This is the level-0 mesh make_target needs (convert with usd_to_glb.py)
  posed_usd_subdiv  0 (default) or N: also <name>_posed_sdN.usd at SubD level N, for checks.
                    That USD holds each mesh twice (level 0 and a <mesh>_0 copy at level N);
                    usd_to_glb.py keeps the subdivided copy
  subdiv_mode       "switch" (default): SwitchSubdivMeshLevel(N) for the export, then back.
                    "bake": the smooth-mesh setting plus bBakeSubdivision (had no effect on a
                    CC3+ base in CC5 5.13; kept for other avatar types)
  posed_fbx         default false: <name>_posed.fbx with the current pose, the UV donor for
                    hair in usd_to_glb.py. Written last: CC5 may crash 2-15 s after an FBX export
  usd_texture_size  default 2048
RESULT: each file with its size and the vertex counts.
"""
import os
import RLPy

out = ARGS["out_dir"]
name = ARGS.get("name", "base")
os.makedirs(out, exist_ok=True)
av = avatar_from(ARGS)
files = {}
BIND = ["AxisYUp", "FullBodyPart", "ResetToBindPose"]

if ARGS.get("bind_obj", True):
    p = os.path.join(out, name + "_bind.obj")
    timed("ExportObjFile bind", RLPy.RFileIO.ExportObjFile, av, p,
          flags("EExport3DFileOption_", BIND + ["ExportMaterial"]))
    files["bind_obj"] = dict(file_info(p), counts=count_obj(p) if os.path.exists(p) else None)
if ARGS.get("keyed_obj", True):
    p = os.path.join(out, name + "_keyed.obj")
    timed("ExportObjFile keyed", RLPy.RFileIO.ExportObjFile, av, p,
          flags("EExport3DFileOption_", BIND + ["GenerateDrmProtectedFile"]))
    files["keyed_obj"] = dict(file_info(p), counts=count_obj(p) if os.path.exists(p) else None)
    files["obj_key"] = file_info(os.path.splitext(p)[0] + ".ObjKey")
    if not files["obj_key"]["exists"]:
        log("WARNING: no .ObjKey next to the keyed OBJ; CreateSlider will not work with it")


def usd_option(bake):
    o = RLPy.RSUsdExportOption()
    for k, v in dict(bOmni=False, bTurnYUp=False, bIncludeLight=False, bIncludeIbl=False, bIncludeSwitchCamera=False,
                     bDeleteHiddenFace=False, bMultiMotion=False, bMotionOnly=False, bExportSelected=False,
                     bCharacterOnly=True, bStaticMesh=True, bIncludeMotion=False,
                     iMaxTextureSize=int(ARGS.get("usd_texture_size", 2048)), iFps=60, bOnlyIkBoneAnimation=False,
                     bRemoveFacialBoneAnimation=False, bExportA2fMesh=False, bBakeSubdivision=bool(bake),
                     bExportOrmTexture=False).items():
        setattr(o, k, v)
    return o


def export_usd(path, bake):
    timed("ExportUsdFile %s" % os.path.basename(path), RLPy.RFileIO.ExportUsdFile, path, name, 0.01,
          RLPy.EMaterialType_RTX_Real_Time, RLPy.EIncludeMotionType_Current_Pose, RLPy.EPostEffect__None,
          usd_option(bake))
    return file_info(path)


wants_posed = ARGS.get("posed_usd", True) or int(ARGS.get("posed_usd_subdiv", 0)) > 0 or ARGS.get("posed_fbx")
if wants_posed:
    RESULT["pose"] = apply_pose(av, ARGS.get("pose"), os.path.join(LOGDIR, SCRIPT + "_eval.png"))
    RESULT["bones"] = bone_positions(av, ("CC_Base_L_Hand", "CC_Base_R_Hand", "CC_Base_L_Foot", "CC_Base_Head"))
body_verts0 = mesh(av, "CC_Base_Body").GetVerticesCount()
if ARGS.get("posed_usd", True):
    files["posed_usd"] = export_usd(os.path.join(out, name + "_posed.usd"), False)

level = int(ARGS.get("posed_usd_subdiv", 0))
if level > 0:
    mode = ARGS.get("subdiv_mode", "switch")
    sub = {"requested": level, "before": subdivision_info(av), "body_verts_level0": body_verts0, "method": mode}
    p = os.path.join(out, "%s_posed_sd%d.usd" % (name, level))
    if mode == "switch":
        prev = switch_subdivision(av, level)
        files["posed_usd_subdiv"] = export_usd(p, True)
        switch_subdivision(av, prev)
    elif mode == "bake":       # smooth-mesh setting + bake flag: no effect on a CC3+ base in CC5 5.13
        keep = set_object_subdivision(av, level)
        files["posed_usd_subdiv"] = export_usd(p, True)
        restore_object_subdivision(av, keep)
    else:
        raise ValueError("subdiv_mode must be 'switch' or 'bake'")
    RESULT["subdivision"] = sub

if ARGS.get("posed_fbx"):
    p = os.path.join(out, name + "_posed.fbx")
    s = RLPy.RExportFbxSetting()
    s.SetOption(flags("EExportFbxOptions_", ["ExportPbrTextureAsImageInOneDirectory", "RemoveHiddenMesh",
                                             "RemoveTearLineAndOcclusion"]))
    s.SetOption2(RLPy.EExportFbxOptions2_RenameDuplicateMaterialName)
    s.SetOption3(RLPy.EExportFbxOptions3__None)
    s.EnableBasicBindPose(True)
    s.EnableExportMotion(True)
    s.EnableBakeDiffuseFromSkinColor(True)
    s.EnableBakeDiffuseSpecularFromShader(True)
    s.SetTextureSize(RLPy.EExportTextureSize_Size_2048)
    s.SetTextureFormat(RLPy.EExportTextureFormat_Png)
    timed("ExportFbxFile posed", RLPy.RFileIO.ExportFbxFile, av, p, s)
    files["posed_fbx"] = file_info(p)
RESULT["files"] = files
RESULT["body_verts"] = body_verts0
