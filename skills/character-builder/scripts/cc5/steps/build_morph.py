# cc5run step: build_morph | kind: shaping
"""Bring a wrapped shape into CC5 as a morph slider, set materials, strip, save a .ccAvatar.

Needs a fresh CC5 session or one with no export in it: shaping calls after an export
hang and leak memory (cc5run relaunches CC5 for this step when an export ran).

ARGS
  avatar        (required) .ccAvatar to load: the file the .ObjKey was exported from
  target_obj    (required) morph target in the keyed OBJ layout (transplant_key.py output)
  target_key    default: target_obj with the .ObjKey extension
  morph_name    (required) slider display name. Every CreateSlider call adds a permanent
                <timestamp>_<name>.ccCustomSlider to CC5's custom Avatar Control library (reruns
                pile up there); the new file's stem is the slider id
  slider_path   default "Actor\\Body\\Custom"; category default "Body". The slider then lists under
                the category "Actor/Body/Actor/Body/Custom" (category_path overrides that guess)
  adjust_bones  default true (refit the skeleton to the morph)
  weight        default 1.0 (auto-apply leaves new sliders at 0)
  slider_dir    folder for CreateSlider's output file (default: <save folder>/sliders)
  sliders       extra {slider id | "Category/Name" | unique name: weight}, resolved before
                CreateSlider and applied after the morph
  skin_diffuse  {"Std_Skin_Head": png, "Std_Skin_Body": png, "Std_Skin_Arm": png, "Std_Skin_Leg": png, ...}
                diffuse maps for CC_Base_Body materials (one per UDIM tile material)
  textures      [{"mesh": M, "material": MAT, "channel": "Diffuse|Normal|Opacity|...", "path": png}, ...]
  iris          {"color": "#rrggbb" | [r, g, b], "inner_color": optional, "cloudy_color": optional,
                 "brightness": optional, "maps": {"Std_Eye_R": png, "Std_Eye_L": png,
                 "Std_Cornea_R": png, "Std_Cornea_L": png}}, or the path of tint_iris.py's
                --json file (its "iris" block is used)
                The colour goes into the cornea's Digital_Human Eye shader (what CC5 renders);
                the maps (tint_iris.py) are what an FBX export carries. Without maps the
                exported irises stay CC5's default grey.
  normal_maps   {"mode": "neutral" | "file" | "remove", "materials": [names] (default
                Std_Skin_Body, Std_Skin_Arm, Std_Skin_Leg: the base's muscle relief lives there),
                "path": png (mode file, all materials) or "files": {material: png},
                "size": 1024 (neutral map size), "shader_textures": {texture name: "neutral" | png}}
  strip         {"clothes": true, "hair": true, "accessories": false, "keep": ["lash"]}
  renders       {"front": png, "face": png}
  save          (required) output .ccAvatar
RESULT: slider id, category and weight, texture statuses, iris parameters read back,
normal map operations, removed objects, saved file.
"""
import json
import os
import RLPy


def colour(v):
    if isinstance(v, str):
        h = v.lstrip("#")
        return [int(h[i:i + 2], 16) / 255.0 for i in (0, 2, 4)]
    v = [float(x) for x in v]
    return [x / 255.0 for x in v] if max(v) > 1.0 else v


av = load_avatar(ARGS["avatar"])
sh = av.GetAvatarShapingComponent()
mc = av.GetMaterialComponent()

# ---- morph slider
target = ARGS["target_obj"]
key = ARGS.get("target_key") or os.path.splitext(target)[0] + ".ObjKey"
for p in (target, key):
    if not os.path.exists(p):
        raise FileNotFoundError(p)
slider_dir = ARGS.get("slider_dir") or os.path.join(os.path.dirname(os.path.abspath(ARGS["save"])), "sliders")
os.makedirs(slider_dir, exist_ok=True)
name = ARGS["morph_name"]
slider_path = ARGS.get("slider_path", "Actor\\Body\\Custom")
# CreateSlider writes <timestamp>_<name>.ccCustomSlider into CC5's custom Avatar Control library;
# the file stem is the slider id. Reading it from the folder avoids shaping calls: a full scan of
# the slider categories right after CreateSlider hung and leaked memory in testing.
try:
    lib = RLPy.RApplication.GetCustomContentFolder(RLPy.ETemplateRootFolder_AvatarControl)
except Exception as e:
    lib = ""
    log("custom slider folder unavailable:", e)


def lib_files():
    return {f for f in os.listdir(lib) if f.lower().endswith(".cccustomslider")} if lib and os.path.isdir(lib) else set()


before = lib_files()
extra = {}
if ARGS.get("sliders"):     # resolve names now: scanning every category is fine before CreateSlider
    table = all_sliders(sh)
    extra = {k: resolve_slider(table, k) for k in ARGS["sliders"]}
s = RLPy.RMorphSliderSetting()
s.SetMorphName(name)
s.SetCategory(enum("ESetCategory_", ARGS.get("category", "Body")))
s.SetSliderPath(slider_path)
s.SetSourceBaseType(RLPy.EChooseBase_Current)
s.SetTargetFilePath(target)
s.SetTargetMorphChecksumFilePath(key)
s.SetAxisSettingForObj(RLPy.EAxisSetting_YUp)
s.SetAdjustBonesToFitMorph(bool(ARGS.get("adjust_bones", True)))
s.SetMorphValueRange(0.0, 100.0)
s.SetAutoApplyToCurrentCharacter(True)
st = timed("CreateSlider %s" % name, sh.CreateSlider, s, os.path.join(slider_dir, name))
new = sorted(lib_files() - before)
log("new slider file(s) in %s: %s" % (lib, new))
sid = os.path.splitext(new[-1])[0] if new else None
category = ARGS.get("category_path") or "Actor/%s/%s" % (ARGS.get("category", "Body"), slider_path.replace("\\", "/"))
if sid is None:     # fall back to the slider's own category only (not a scan of all categories)
    ids = timed("GetShapingMorphIDs %s" % category, sh.GetShapingMorphIDs, category)
    names = sh.GetShapingMorphDisplayNames(category)
    cand = sorted(i for i, n in zip(ids, names) if n == name)
    sid = cand[-1] if cand else None
if sid is None:
    raise RuntimeError("CreateSlider returned %s but no slider appeared. Check that the .ObjKey was exported from "
                       "this avatar file and that the target keeps the keyed OBJ's vertex order." % status_name(st))
wst = timed("SetShapingMorphWeight %s" % sid, sh.SetShapingMorphWeight, sid, float(ARGS.get("weight", 1.0)))
weight = timed("GetShapingMorphWeight", sh.GetShapingMorphWeight, sid)
RESULT["slider"] = {"id": sid, "category": category, "name": name, "library_file": os.path.join(lib, new[-1]) if new else None,
                    "weight_ok": ok(wst), "weight": float(weight), "create_status": status_name(st)}
log("slider", RESULT["slider"])
if extra:
    done = {}
    for k, sid2 in extra.items():
        st2 = timed("SetShapingMorphWeight %s" % k, sh.SetShapingMorphWeight, sid2, float(ARGS["sliders"][k]))
        done[k] = {"id": sid2, "ok": ok(st2)}
    RESULT["sliders"] = done

# ---- textures
tex = []
for mat, p in (ARGS.get("skin_diffuse") or {}).items():
    tex.append({"mesh": "CC_Base_Body", "material": mat, "channel": "Diffuse", "path": p})
tex += list(ARGS.get("textures") or [])
for t in tex:
    if not os.path.exists(t["path"]):
        raise FileNotFoundError(t["path"])
    r = mc.LoadImageToTexture(t["mesh"], t["material"], channel(t.get("channel", "Diffuse")), t["path"])
    t["ok"] = ok(r)
RESULT["textures"] = tex

# ---- iris colour: cornea shader (CC5's own render) + eye/cornea diffuse maps (what exports carry)
iris = ARGS.get("iris")
if isinstance(iris, str):           # tint_iris.py --json output: {"iris": {...}, "details": ..., "missing": ...}
    with open(iris, encoding="utf-8") as f:
        iris = json.load(f)
    iris = iris.get("iris", iris)
if iris:
    eye_mesh = iris.get("mesh", "CC_Base_Eye")
    c = colour(iris["color"])
    params = {"Iris Color": c,
              "Iris Inner Color": colour(iris["inner_color"]) if iris.get("inner_color")
              else [x + (1.0 - x) * 0.35 for x in c]}
    if iris.get("cloudy_color"):
        params["Iris Cloudy Color"] = colour(iris["cloudy_color"])
    if iris.get("brightness") is not None:
        params["Iris Color Brightness"] = [float(iris["brightness"])]
    rep = {}
    for side in ("R", "L"):
        mat = "Std_Cornea_" + side
        names = list(mc.GetShaderParameterNames(eye_mesh, mat))
        d = {"shader": mc.GetShader(eye_mesh, mat)}
        for pname, val in params.items():
            if pname not in names:
                d[pname] = "not a parameter of this shader"
                continue
            mc.SetShaderParameter(eye_mesh, mat, pname, RLPy.FloatVector(val))
            d[pname] = [round(x, 4) for x in mc.GetShaderParameter(eye_mesh, mat, pname)]
        rep[mat] = d
    for mat, p in (iris.get("maps") or {}).items():
        if not os.path.exists(p):
            raise FileNotFoundError(p)
        rep.setdefault(mat, {})["map"] = {"path": p, "ok": ok(mc.LoadImageToTexture(eye_mesh, mat, channel("Diffuse"), p))}
    if not iris.get("maps"):
        log("WARNING: iris colour set in the shader only; exported files will keep the default iris maps")
    RESULT["iris"] = rep
    log("iris", rep)

# ---- normal maps
nm = ARGS.get("normal_maps")
if nm:
    nmesh = nm.get("mesh", "CC_Base_Body")
    mode = nm.get("mode", "neutral")
    mats = nm.get("materials") or ["Std_Skin_Body", "Std_Skin_Arm", "Std_Skin_Leg"]
    flat = None
    if mode == "neutral" or "neutral" in (nm.get("shader_textures") or {}).values():
        size = int(nm.get("size", 1024))
        flat = write_png(os.path.join(os.path.dirname(os.path.abspath(ARGS["save"])), "neutral_normal_%d.png" % size),
                         size, size, (128, 128, 255))
    ops = []
    for mat in mats:
        if mode == "remove":
            r = mc.RemoveMaterialTexture(nmesh, mat, channel("Normal"))
            ops.append({"material": mat, "op": "remove", "ok": ok(r)})
            continue
        p = flat if mode == "neutral" else (nm.get("files") or {}).get(mat, nm.get("path"))
        if not p or not os.path.exists(p):
            raise FileNotFoundError("normal map for %s: %r" % (mat, p))
        ops.append({"material": mat, "op": mode, "path": p,
                    "ok": ok(mc.LoadImageToTexture(nmesh, mat, channel("Normal"), p))})
    shader_tex = {}
    for mat in mats:
        try:
            shader_tex[mat] = list(mc.GetShaderTextureNames(nmesh, mat))
        except Exception as e:
            shader_tex[mat] = "unavailable: %s" % e
    for tname, src in (nm.get("shader_textures") or {}).items():
        p = flat if src == "neutral" else src
        for mat in mats:
            if isinstance(shader_tex.get(mat), list) and tname in shader_tex[mat]:
                ops.append({"material": mat, "op": "shader_texture", "name": tname, "path": p,
                            "ok": ok(mc.LoadShaderTexture(nmesh, mat, tname, p))})
    RESULT["normal_maps"] = {"ops": ops, "shader_texture_names": shader_tex}
    log("normal maps", ops)

# ---- strip, render, save
if ARGS.get("strip"):
    RESULT["removed"] = strip(av, ARGS["strip"])
RESULT["renders"] = render_all(av, ARGS.get("renders"))
RESULT["saved"] = save_avatar(av, ARGS["save"])
