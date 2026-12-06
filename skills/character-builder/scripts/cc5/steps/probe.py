# cc5run step: probe | kind: neutral
"""Inventory an avatar and the CC5 API facts the other steps rely on. Changes nothing.

ARGS
  avatar    optional .ccAvatar to load first (default: the scene's avatar)
  shaping   true to also count shaping categories (a shaping call: do not run after an export)
  out       optional JSON path for the inventory (it is also the step's RESULT)
RESULT: product and version, meshes with vertex counts, materials with shader names,
shader parameter and texture names, clothes/hair/accessories, subdivision levels and
the export-related API names this CC5 build has.
"""
import json
import RLPy

av = avatar_from(ARGS)
info = {"product": product_info(), "avatar": av.GetName()}
for k in ("GetGeneration", "GetAvatarType"):
    try:
        info[k] = str(getattr(av, k)())
    except Exception as e:
        info[k] = "unavailable: %s" % e
info["meshes"] = {m.GetName(): {"verts": m.GetVerticesCount(), "faces": m.GetFacesCount()} for m in av.GetMeshes()}
mc = av.GetMaterialComponent()
mats = {}
for name in info["meshes"]:
    try:
        for mat in mc.GetMaterialNames(name):
            d = {"shader": mc.GetShader(name, mat)}
            try:
                d["params"] = list(mc.GetShaderParameterNames(name, mat))
                d["textures"] = list(mc.GetShaderTextureNames(name, mat))
            except Exception as e:
                d["err"] = str(e)
            mats[name + "/" + mat] = d
    except Exception as e:
        mats[name] = "unavailable: %s" % e
info["materials"] = mats
for key, getter in (("clothes", av.GetClothes), ("hairs", av.GetHairs), ("accessories", av.GetAccessories)):
    try:
        info[key] = [o.GetName() for o in getter()]
    except Exception as e:
        info[key] = "unavailable: %s" % e
info["subdivision"] = subdivision_info(av)
info["bones"] = len(list(av.GetSkeletonComponent().GetSkinBones()))
info["api"] = {
    "RExportFbxSetting": sorted(n for n in dir(RLPy.RExportFbxSetting) if not n.startswith("_")),
    "RSUsdExportOption": sorted(n for n in dir(RLPy.RSUsdExportOption) if n.startswith("b") or n.startswith("i")),
    "EExport3DFileOption": sorted(n for n in dir(RLPy) if n.startswith("EExport3DFileOption_")),
    "subdivision": sorted(n for n in dir(RLPy.RIAvatar) if "ubdiv" in n),
}
if ARGS.get("shaping"):
    sh = av.GetAvatarShapingComponent()
    cats = list(sh.GetShapingMorphCatergoryNames())
    info["shaping_categories"] = len(cats)
    info["custom_categories"] = [c for c in cats if "custom" in c.lower()]
RESULT.update(info)
if ARGS.get("out"):
    with open(ensure_dir(ARGS["out"]), "w", encoding="utf-8") as f:
        json.dump(info, f, indent=1, default=str)
log("probe:", json.dumps({k: info[k] for k in ("avatar", "subdivision", "bones")}, default=str))
