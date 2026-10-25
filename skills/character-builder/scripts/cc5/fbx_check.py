"""Check a CC5 FBX export inside Blender: skeleton, blendshapes, materials, irises, teeth and eyes.

  blender -b --factory-startup -P fbx_check.py -- IN.fbx OUT_PREFIX [--ref-obj BIND.obj]
          [--iris "#rrggbb"] [--base-verts N [--level L]] [--no-render]

Writes OUT_PREFIX.json, and OUT_PREFIX_full.png, _face.png, _face_expr.png (Workbench,
textured) unless --no-render. Prints one line starting with "[fbx_check]".

Checks
- skeleton: bone count and the CC bones a humanoid needs;
- meshes: vertices (with --base-verts, the level-0 body count, the subdivision ratio; with
  --level, whether it is within 15% of 4^level), skin weights, shape keys with known
  expression and viseme names, and the eye overlays (tear line, eye occlusion) when exported;
- materials: textures per material; skin normal maps' flatness (a neutral map reads as
  mean (0.5, 0.5, 1.0) with no spread);
- irises: mean colour of the iris ring in each eye and cornea base-colour map ("grey"
  when unsaturated, unless within 20 of --iris: grey-blue art tints to an unsaturated
  colour on purpose), and the distance to --iris;
- placement in the rest pose: the share of teeth and tongue vertices visible from the
  front through the closed lips (rays against the body), and each eyeball's offset from
  its lid opening. With --ref-obj (CC5's own bind OBJ of the same avatar, which is the
  ground truth for placement) the same numbers for the reference and the difference;
- bone scale: CC5 builds proportions partly with bone scale; an FBX exported without
  ResetBoneScale keeps it on the bones, which Blender drops from the rest pose (the Neutral
  base imported 5% taller) and compounds differently when posed;
- bind poses: each skin cluster's bind matrix against the file's BindPose. A mesh bound in
  another pose (often hair) imports displaced in Blender, which keeps one rest pose, while
  Unity keeps per-mesh bind poses.
"""
import json
import math
import os
import sys

import bpy
import numpy as np
from mathutils import Vector
from mathutils.bvhtree import BVHTree

argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
if len(argv) < 2:
    raise SystemExit(__doc__)
fbx, out = os.path.abspath(argv[0]), os.path.abspath(argv[1])


def opt(name, default=None):
    return argv[argv.index(name) + 1] if name in argv else default


ref_obj = opt("--ref-obj")
iris_want = opt("--iris")
base_verts = int(opt("--base-verts", 0))
level = int(opt("--level")) if opt("--level") is not None else None
render = "--no-render" not in argv
os.makedirs(os.path.dirname(out) or ".", exist_ok=True)
info = {"fbx": fbx}

bpy.ops.wm.read_factory_settings(use_empty=True)
try:
    bpy.ops.import_scene.fbx(filepath=fbx)
    info["importer"] = "import_scene.fbx"
except Exception as e:  # newer Blender builds ship a C++ importer
    bpy.ops.wm.fbx_import(filepath=fbx)
    info["importer"] = "wm.fbx_import (legacy failed: %s)" % e
sc = bpy.context.scene
meshes = [o for o in sc.objects if o.type == "MESH"]
arms = [o for o in sc.objects if o.type == "ARMATURE"]
for a in arms:
    a.data.pose_position = "REST"
for o in meshes:
    if o.data.shape_keys:
        for kb in o.data.shape_keys.key_blocks:
            kb.value = 0.0
bpy.context.view_layer.update()
dg = bpy.context.evaluated_depsgraph_get()


def find_mesh(*parts):
    for p in parts:
        for o in meshes:
            if o.name.split(".")[0] == p:
                return o
    for p in parts:
        for o in meshes:
            if p.lower() in o.name.lower():
                return o
    return None


def world_mesh(o):
    ev = o.evaluated_get(dg)
    me = ev.to_mesh()
    co = np.zeros(len(me.vertices) * 3)
    me.vertices.foreach_get("co", co)
    co = co.reshape(-1, 3)
    M = np.array(ev.matrix_world)
    co = co @ M[:3, :3].T + M[:3, 3]
    polys = [tuple(p.vertices) for p in me.polygons]
    ev.to_mesh_clear()
    return co, polys


# ---------------------------------------------------------------- skeleton and meshes
NEED_BONES = ("CC_Base_Hip", "CC_Base_Spine01", "CC_Base_NeckTwist01", "CC_Base_Head", "CC_Base_JawRoot",
              "CC_Base_L_Eye", "CC_Base_R_Eye", "CC_Base_L_Upperarm", "CC_Base_R_Upperarm", "CC_Base_L_Hand",
              "CC_Base_R_Hand", "CC_Base_L_Thigh", "CC_Base_R_Thigh", "CC_Base_L_Foot", "CC_Base_R_Foot")
if arms:
    a = max(arms, key=lambda o: len(o.data.bones))
    names = {b.name for b in a.data.bones}
    scaled = [pb.name for pb in a.pose.bones if any(abs(s - 1.0) > 1e-3 for s in pb.scale)]
    info["armature"] = {"name": a.name, "bones": len(names), "missing_cc_bones": [b for b in NEED_BONES if b not in names],
                        "bones_with_scale": len(scaled), "sample_scaled_bones": scaled[:6]}
    if scaled:
        info["armature"]["warning"] = ("bones carry scale: Blender drops it from the rest pose and compounds it "
                                       "differently in the pose, so proportions and the jaw region look wrong outside "
                                       "CC5. Export with ResetBoneScale (export_fbx_unity's default).")
else:
    info["armature"] = None
EXPR = ("Eye_Blink_L", "Eye_Blink_R", "Mouth_Smile_L", "Mouth_Smile_R", "Jaw_Open", "Brow_Raise_Inner_L",
        "V_Open", "V_Explosive", "V_Tight_O", "V_Wide")
info["meshes"] = []
for o in meshes:
    keys = [k.name for k in o.data.shape_keys.key_blocks] if o.data.shape_keys else []
    d = {"name": o.name, "verts": len(o.data.vertices), "faces": len(o.data.polygons), "shape_keys": max(0, len(keys) - 1),
         "vertex_groups": len(o.vertex_groups), "armature_modifier": any(m.type == "ARMATURE" for m in o.modifiers),
         "materials": [s.material.name for s in o.material_slots if s.material]}
    if keys:
        d["expression_keys_found"] = [k for k in EXPR if k in keys]
        d["sample_keys"] = keys[1:9]
    info["meshes"].append(d)
info["eye_overlays"] = [{"name": o.name, "verts": len(o.data.vertices),
                         "shape_keys": max(0, len(o.data.shape_keys.key_blocks) - 1) if o.data.shape_keys else 0}
                        for o in meshes if "TearLine" in o.name or "EyeOcclusion" in o.name]
body = find_mesh("CC_Base_Body", "Body")
if body:
    info["body"] = {"name": body.name, "verts": len(body.data.vertices)}
    if base_verts:
        info["body"]["subdivision_ratio"] = round(len(body.data.vertices) / base_verts, 2)
        if level is not None:
            # Catmull-Clark on a quad base: about 4x the vertices per level
            info["body"]["subdivision_expected"] = 4 ** level
            info["body"]["subdivision_ok"] = abs(len(body.data.vertices) / base_verts / 4 ** level - 1) < 0.15


# ---------------------------------------------------------------- materials, normal maps, irises
def image_array(img, size=512):
    img = img.copy()
    if max(img.size) > size:
        img.scale(size, size)
    w, h = img.size
    px = np.zeros(w * h * 4, np.float32)
    img.pixels.foreach_get(px)
    bpy.data.images.remove(img)
    return px.reshape(h, w, 4)


def linked_images(mat):
    res = {}
    if not mat.use_nodes:
        return res
    for link in mat.node_tree.links:
        n = link.from_node
        if n.type == "TEX_IMAGE" and n.image:
            to = link.to_node
            if to.type == "NORMAL_MAP":
                res["normal"] = n.image
            elif to.type == "BSDF_PRINCIPLED":
                res[link.to_socket.name.lower().replace(" ", "_")] = n.image
            else:
                res.setdefault(to.type.lower(), n.image)
    return res


def iris_colour(img):
    a = image_array(img)[..., :3]
    a = np.clip(a, 0, 1) ** (1 / 2.2) if img.colorspace_settings.name == "sRGB" and img.is_float else a
    H, W = a.shape[:2]
    yy, xx = np.mgrid[0:H, 0:W]
    rr = np.hypot(xx - (W - 1) / 2, yy - (H - 1) / 2) / W
    lum = a.mean(2) * 255
    prof = np.array([np.median(lum[(rr >= k / 200) & (rr < (k + 1) / 200)]) for k in range(100)])
    jump = [k for k in range(10, 90) if prof[k] > 150 and prof[k - 1] <= 150]
    r = jump[0] / 200 if jump else 0.12
    ring = (rr > 0.3 * r) & (rr < r - 0.01) & (lum > 15)
    c = a[ring].mean(0) if ring.any() else a.reshape(-1, 3).mean(0)
    sat = float((c.max() - c.min()) / max(c.max(), 1e-6))
    return {"rgb": [int(round(x * 255)) for x in c], "saturation": round(sat, 3), "iris_radius_uv": r,
            "grey": sat < 0.12}


mats = {}
iris = {}
for o in meshes:
    for s in o.material_slots:
        m = s.material
        if not m or m.name in mats:
            continue
        imgs = linked_images(m)
        d = {k: os.path.basename(v.filepath or v.name) for k, v in imgs.items()}
        base = m.name.split(".")[0]
        if "normal" in imgs and base.startswith("Std_Skin"):
            px = image_array(imgs["normal"], 256)[..., :3]
            d["normal_mean"] = np.round(px.reshape(-1, 3).mean(0), 3).tolist()
            d["normal_spread"] = round(float(px.reshape(-1, 3).std(0).mean()), 4)
            d["normal_flat"] = d["normal_spread"] < 0.01
        if any(base.startswith(p) for p in ("Std_Eye_R", "Std_Eye_L", "Std_Cornea_R", "Std_Cornea_L")) and "base_color" in imgs:
            iris[base] = iris_colour(imgs["base_color"])
        mats[m.name] = d
info["materials"] = mats
if iris_want:
    h = iris_want.lstrip("#")
    want = np.array([int(h[i:i + 2], 16) for i in (0, 2, 4)], float)
    for v in iris.values():
        v["distance_to_wanted"] = round(float(np.linalg.norm(np.array(v["rgb"]) - want)), 1)
        # "grey" means CC5's untinted default; an iris tinted to a wanted colour that is itself
        # grey-blue or hazel-grey is unsaturated too, so judge it against the wanted colour
        v["matches_wanted"] = v["distance_to_wanted"] <= 20.0
        if v["grey"] and v["matches_wanted"]:
            v["grey"] = False
            v["note"] = "unsaturated, but within 20 of the wanted colour"
info["iris"] = iris


# ---------------------------------------------------------------- placement
def placement(body_co, body_polys, parts, fwd, up):
    tree = BVHTree.FromPolygons([Vector(v) for v in body_co], body_polys, all_triangles=False)
    H = float(np.ptp(body_co @ up))
    res = {}
    for name, co in parts.items():
        if co is None or not len(co):
            continue
        vis = 0
        for p in co:
            o = Vector(p + fwd * 0.5 * H)
            hit = tree.ray_cast(o, Vector(-fwd), 0.5 * H)
            if hit[0] is None or hit[3] > 0.5 * H - 1e-4 * H:
                vis += 1
        res[name] = {"verts": int(len(co)), "visible_from_front": round(vis / len(co), 4)}
    return res


def eye_offsets(body_co, eyes_co, fwd, up, lat):
    out = {}
    if eyes_co is None or not len(eyes_co):
        return out
    H = float(np.ptp(body_co @ up))
    head_c = body_co[(body_co @ up) > (body_co @ up).max() - 0.13 * H].mean(0)
    for side_name, sel in (("L", (eyes_co - head_c) @ lat > 0), ("R", (eyes_co - head_c) @ lat <= 0)):
        ev = eyes_co[sel]
        if not len(ev):
            continue
        c = ev.mean(0)
        r = float(np.linalg.norm(ev - c, axis=1).max())
        rel = body_co - c
        lid = (np.linalg.norm(rel, axis=1) < r + 0.0025 * H / 1.7) & (rel @ fwd > 0.3 * r)
        if lid.sum() < 4:
            continue
        lc = body_co[lid].mean(0)
        d = c - lc
        out[side_name] = {"eye_minus_lid_forward_mm": round(float(d @ fwd) * 1000 / (H / 1.7), 2),
                          "eye_minus_lid_up_mm": round(float(d @ up) * 1000 / (H / 1.7), 2),
                          "lid_verts": int(lid.sum())}
    return out


def frame_of(body_co, eyes_co):
    up = np.array([0.0, 0.0, 1.0])
    head_c = body_co[(body_co @ up) > (body_co @ up).max() - 0.13 * np.ptp(body_co @ up)].mean(0)
    if eyes_co is not None and len(eyes_co):
        f = eyes_co.mean(0) - head_c
        f[2] = 0.0
        fwd = f / max(np.linalg.norm(f), 1e-9)
    else:
        fwd = np.array([0.0, -1.0, 0.0])
    return fwd, up, np.cross(up, fwd)


def part_co(name):
    o = find_mesh(name)
    return world_mesh(o)[0] if o else None


if body:
    bco, bpolys = world_mesh(body)
    eyes = part_co("CC_Base_Eye")
    fwd, up, lat = frame_of(bco, eyes)
    parts = {"teeth": part_co("CC_Base_Teeth"), "tongue": part_co("CC_Base_Tongue")}
    plc = {"fbx": {"visibility": placement(bco, bpolys, parts, fwd, up), "eyes": eye_offsets(bco, eyes, fwd, up, lat),
                   "height_m": round(float(np.ptp(bco @ up)), 4)}}
    if ref_obj:
        V, faces, grp, cur = [], [], {}, None
        for ln in open(ref_obj, encoding="utf-8", errors="replace"):
            if ln.startswith("v "):
                x, y, z = (float(t) for t in ln.split()[1:4])
                V.append((x * 0.01, -z * 0.01, y * 0.01))      # OBJ (Y up, cm) -> Blender (Z up, m)
            elif ln.startswith("g "):
                cur = ln[2:].strip()
            elif ln.startswith("f "):
                grp.setdefault(cur, []).append([int(t.split("/")[0]) - 1 for t in ln.split()[1:]])
        V = np.asarray(V)

        def group_co(g):
            if g not in grp:
                return None
            return V[np.unique(np.concatenate([np.asarray(f) for f in grp[g]]))]

        bidx = np.unique(np.concatenate([np.asarray(f) for f in grp.get("CC_Base_Body", [])]))
        remap = -np.ones(len(V), np.int64)
        remap[bidx] = np.arange(len(bidx))
        rpolys = [tuple(remap[f]) for f in grp.get("CC_Base_Body", [])]
        rbody = V[bidx]
        reyes = group_co("CC_Base_Eye")
        rf, ru, rl = frame_of(rbody, reyes)
        rparts = {"teeth": group_co("CC_Base_Teeth"), "tongue": group_co("CC_Base_Tongue")}
        plc["reference"] = {"visibility": placement(rbody, rpolys, rparts, rf, ru),
                            "eyes": eye_offsets(rbody, reyes, rf, ru, rl), "height_m": round(float(np.ptp(rbody @ ru)), 4)}
        delta = {}
        for side in ("L", "R"):
            a, b = plc["fbx"]["eyes"].get(side), plc["reference"]["eyes"].get(side)
            if a and b:
                delta["eye_" + side] = {k: round(a[k] - b[k], 2) for k in a if k.endswith("_mm")}
        for p in ("teeth", "tongue"):
            a, b = plc["fbx"]["visibility"].get(p), plc["reference"]["visibility"].get(p)
            if a and b:
                delta[p + "_visible_from_front"] = round(a["visible_from_front"] - b["visible_from_front"], 4)
        plc["fbx_minus_reference"] = delta
    info["placement"] = plc


# ---------------------------------------------------------------- bind poses per mesh
def bind_pose_check(path):
    try:
        from io_scene_fbx import parse_fbx
    except Exception as e:
        return {"skipped": "io_scene_fbx parser unavailable: %s" % e}
    try:
        root, _ = parse_fbx.parse(path)
    except Exception as e:
        return {"skipped": "not a binary FBX the parser reads: %s" % e}

    def child(e, name):
        for c in e.elems:
            if c.id == name:
                return c
        return None

    objs = child(root, b"Objects")
    conns = child(root, b"Connections")
    if objs is None or conns is None:
        return {"skipped": "no Objects/Connections"}
    kind, name, tlink = {}, {}, {}
    for e in objs.elems:
        uid = e.props[0]
        nm = e.props[1].split(b"\x00\x01")[0].decode("utf-8", "replace") if len(e.props) > 1 else ""
        sub = e.props[2] if len(e.props) > 2 else b""
        kind[uid] = (e.id, sub)
        name[uid] = nm
        if e.id == b"Deformer" and sub == b"Cluster":
            t = child(e, b"TransformLink")
            if t is not None:
                tlink[uid] = np.array(t.props[0], float).reshape(4, 4)
    parent, children = {}, {}
    for c in conns.elems:
        if c.props[0] == b"OO":
            parent.setdefault(c.props[1], []).append(c.props[2])
            children.setdefault(c.props[2], []).append(c.props[1])
    bind = {}                                   # the file's global BindPose: bone uid -> matrix
    for e in objs.elems:
        if e.id == b"Pose":
            for pn in e.elems:
                if pn.id == b"PoseNode":
                    nd, mx = child(pn, b"Node"), child(pn, b"Matrix")
                    if nd is not None and mx is not None:
                        bind[nd.props[0]] = np.array(mx.props[0], float).reshape(4, 4)
    per_mesh, worst, compared = {}, [], 0
    for cl, M in tlink.items():
        bone = next((ch for ch in children.get(cl, []) if kind.get(ch, (b"",))[0] == b"Model"), None)
        skin = next((p for p in parent.get(cl, []) if kind.get(p, (b"", b""))[1] == b"Skin"), None)
        geom = next((p for p in parent.get(skin, []) if kind.get(p, (b"",))[0] == b"Geometry"), None)
        model = next((p for p in parent.get(geom, []) if kind.get(p, (b"",))[0] == b"Model"), None)
        if bone is None or model is None or bone not in bind:
            continue
        compared += 1
        dt = float(np.linalg.norm(M[3, :3] - bind[bone][3, :3]))
        mesh_name = name[model]
        per_mesh[mesh_name] = max(per_mesh.get(mesh_name, 0.0), dt)
        if dt > 0.05:
            worst.append({"bone": name[bone], "mesh": mesh_name, "offset_fbx_units": round(dt, 3),
                          "offset_vector": np.round(M[3, :3] - bind[bone][3, :3], 3).tolist()})
    worst.sort(key=lambda d: -d["offset_fbx_units"])
    return {"clusters_compared_with_bind_pose": compared, "mismatches": len(worst),
            "max_offset_per_mesh_fbx_units": {k: round(v, 4) for k, v in per_mesh.items()},
            "meshes_with_other_bind_pose": sorted({w["mesh"] for w in worst}), "worst": worst[:12]}


info["bind_poses"] = bind_pose_check(fbx)


# ---------------------------------------------------------------- renders
if render and body:
    sc.render.engine = "BLENDER_WORKBENCH"
    sc.display.shading.light = "STUDIO"
    sc.display.shading.color_type = "TEXTURE"
    sc.render.resolution_x = sc.render.resolution_y = 900
    w = bpy.data.worlds.new("w")
    sc.world = w
    w.color = (0.25, 0.25, 0.28)
    cam_d = bpy.data.cameras.new("cam")
    cam = bpy.data.objects.new("cam", cam_d)
    sc.collection.objects.link(cam)
    sc.camera = cam
    zmin, zmax = float(bco[:, 2].min()), float(bco[:, 2].max())
    H = zmax - zmin
    cx, cy = float(bco[:, 0].mean()), float(bco[:, 1].mean())
    look = Vector((-fwd[0], -fwd[1], 0.0))

    # the eye overlays need CC5's eye shaders: Blender's import draws them as opaque white lids
    for o in meshes:
        if "TearLine" in o.name or "EyeOcclusion" in o.name:
            o.hide_render = True
            info.setdefault("renders_hide", []).append(o.name)

    def shot(path, zc, dist, lens):
        cam_d.lens = lens
        cam.location = Vector((cx, cy, zc)) + Vector((fwd[0], fwd[1], 0.0)) * dist
        cam.rotation_euler = look.to_track_quat("-Z", "Y").to_euler()
        sc.render.filepath = path
        bpy.ops.render.render(write_still=True)

    shot(out + "_full.png", zmin + 0.5 * H, 3.4 * H, 50)
    shot(out + "_face.png", zmax - 0.07 * H, 0.55 * H, 85)
    if body.data.shape_keys:
        on = []
        for kb in body.data.shape_keys.key_blocks:
            if kb.name in ("Mouth_Smile_L", "Mouth_Smile_R", "Brow_Raise_Inner_L", "Brow_Raise_Inner_R"):
                kb.value = 1.0
                on.append(kb.name)
        info["expression_render_keys"] = on
        shot(out + "_face_expr.png", zmax - 0.07 * H, 0.55 * H, 85)
    info["renders"] = [out + s for s in ("_full.png", "_face.png", "_face_expr.png") if os.path.exists(out + s)]

with open(out + ".json", "w", encoding="utf-8") as f:
    json.dump(info, f, indent=1, default=str)
print("[fbx_check]", json.dumps({k: info.get(k) for k in ("armature", "body", "iris", "placement", "bind_poses")},
                                default=str)[:3000])
