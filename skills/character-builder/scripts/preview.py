"""Render a rigged character's animation frames and a turntable as one sheet.

  blender -b --factory-startup -P preview.py -- MODEL OUT.png [--frames 8] [--turntable 8]
          [--size 512] [--front-axis -Y] [--anim MOTION.fbx]

--anim plays the action of another file on the model's armature (same bone names, e.g.
an existing idle clip for the same skeleton family); without it the model's own action
plays.

MODEL is an FBX or GLB. Row one of the sheet holds animation frames from the front,
spread evenly over the action; row two holds turntable views at the first frame.
OUT.json beside the sheet records the bones (and which of Unity Humanoid's 15
required bones their names suggest), the action and its frame range, whether the
animation moves (largest sampled vertex displacement from the first frame), and
whether the materials carry image textures. The same JSON is printed on one line
that starts with "[preview]".
"""
import argparse
import json
import math
import sys
from pathlib import Path

import bpy
import numpy as np
from mathutils import Vector

FRONT = {"-Y": (0, -1, 0), "+Y": (0, 1, 0), "-X": (-1, 0, 0), "+X": (1, 0, 0)}
# Unity Humanoid's required bones, matched loosely against common naming schemes.
REQUIRED = {
    "Hips": ("hips", "pelvis"), "Spine": ("spine", "spine01"), "Head": ("head",),
    "LeftUpperArm": ("leftupperarm", "leftarm", "l_upperarm", "upperarm_l", "arm_l"),
    "RightUpperArm": ("rightupperarm", "rightarm", "r_upperarm", "upperarm_r", "arm_r"),
    "LeftLowerArm": ("leftlowerarm", "leftforearm", "l_forearm", "forearm_l", "lowerarm_l"),
    "RightLowerArm": ("rightlowerarm", "rightforearm", "r_forearm", "forearm_r", "lowerarm_r"),
    "LeftHand": ("lefthand", "l_hand", "hand_l"), "RightHand": ("righthand", "r_hand", "hand_r"),
    "LeftUpperLeg": ("leftupperleg", "leftupleg", "leftthigh", "l_thigh", "thigh_l", "upperleg_l"),
    "RightUpperLeg": ("rightupperleg", "rightupleg", "rightthigh", "r_thigh", "thigh_r", "upperleg_r"),
    "LeftLowerLeg": ("leftlowerleg", "leftleg", "leftcalf", "l_calf", "calf_l", "lowerleg_l"),
    "RightLowerLeg": ("rightlowerleg", "rightleg", "rightcalf", "r_calf", "calf_r", "lowerleg_r"),
    "LeftFoot": ("leftfoot", "l_foot", "foot_l"), "RightFoot": ("rightfoot", "r_foot", "foot_r"),
}


def args():
    argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    ap = argparse.ArgumentParser(prog="preview.py")
    ap.add_argument("model")
    ap.add_argument("out")
    ap.add_argument("--frames", type=int, default=8)
    ap.add_argument("--turntable", type=int, default=8)
    ap.add_argument("--size", type=int, default=512)
    ap.add_argument("--front-axis", default="-Y", choices=tuple(FRONT))
    ap.add_argument("--anim", help="FBX or GLB whose action plays on the model's armature")
    return ap.parse_args(argv)


def import_any(path):
    path = str(Path(path).resolve())
    if path.lower().endswith(".fbx"):
        bpy.ops.import_scene.fbx(filepath=path)
    else:
        bpy.ops.import_scene.gltf(filepath=path)


def mesh_height(meshes, scene, frame):
    scene.frame_set(int(round(frame)))
    dg = bpy.context.evaluated_depsgraph_get()
    zs = [(o.evaluated_get(dg).matrix_world @ Vector(c)).z for o in meshes for c in o.evaluated_get(dg).bound_box]
    return max(zs) - min(zs)


def borrow_action(path, arms, meshes, scene):
    """Import MOTION, keep its longest action, delete its objects, play it on the model.
    Motion files often keep their axis fix on the armature object (e.g. a 90 degree X
    rotation from a Y-up export) and key the root bone against it; when the model's
    armature lacks that rotation the borrowed motion lays the character down, so the
    motion's object rotation is adopted whenever that keeps the character upright."""
    objs, acts = set(bpy.data.objects), set(bpy.data.actions)
    standing = mesh_height(meshes, scene, scene.frame_current)
    import_any(path)
    new_acts = [x for x in bpy.data.actions if x not in acts]
    new_arms = [o for o in bpy.data.objects if o not in objs and o.type == "ARMATURE"]
    if not new_acts or not arms:
        raise SystemExit("preview.py: --anim file has no action, or the model has no armature")
    act = max(new_acts, key=lambda x: x.frame_range[1] - x.frame_range[0])
    act.use_fake_user = True
    motion_rot = new_arms[0].rotation_euler.copy() if new_arms else None
    for o in [o for o in bpy.data.objects if o not in objs]:
        bpy.data.objects.remove(o, do_unlink=True)
    arm = arms[0]
    ad = arm.animation_data_create()
    ad.action = act
    if getattr(ad, "action_slot", "n/a") is None and getattr(act, "slots", None):
        ad.action_slot = act.slots[0]
    if motion_rot is not None and mesh_height(meshes, scene, act.frame_range[0]) < 0.7 * standing:
        arm.rotation_mode = "XYZ"
        arm.rotation_euler = motion_rot
    return act


def load(model):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    if Path(model).suffix.lower() not in (".fbx", ".glb", ".gltf"):
        raise SystemExit(f"preview.py: unsupported model type {Path(model).suffix}")
    import_any(model)


def find_action(arms, scene):
    for arm in arms:
        ad = arm.animation_data
        if ad and ad.action:
            return ad.action, tuple(ad.action.frame_range)
        for track in (ad.nla_tracks if ad else []):
            for strip in track.strips:
                if strip.action:
                    return strip.action, (strip.frame_start, strip.frame_end)
    return None, (scene.frame_current, scene.frame_current)


def world_points(obj, frame, scene, stride=None):
    scene.frame_set(int(round(frame)))
    oe = obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
    me = oe.to_mesh()
    co = np.empty(len(me.vertices) * 3, dtype=np.float64)
    me.vertices.foreach_get("co", co)
    oe.to_mesh_clear()
    pts = co.reshape(-1, 3)
    if stride:
        pts = pts[::stride]
    m = np.array(oe.matrix_world)
    return pts @ m[:3, :3].T + m[:3, 3]


def squash(name):
    """Compare bone names without prefixes, case or separators: mixamorig:LeftArm,
    Left_UpperArm and upperarm.L all reduce to plain lower-case letters and digits."""
    return "".join(ch for ch in name.split(":")[-1].lower() if ch.isalnum())


def bones_report(arms):
    names = [b.name for arm in arms for b in arm.data.bones]
    flat = [squash(n) for n in names]
    found = {}
    for bone, keys in REQUIRED.items():
        keys = [squash(k) for k in keys]
        hit = next((names[i] for i, n in enumerate(flat) if any(n == k or n.endswith(k) for k in keys)), None)
        if hit:
            found[bone] = hit
    return {"count": len(names), "names": names[:120], "humanoid_matched": found,
            "humanoid_missing": [b for b in REQUIRED if b not in found]}


def textured(meshes):
    for o in meshes:
        for slot in o.material_slots:
            mat = slot.material
            if mat and mat.use_nodes and any(n.type == "TEX_IMAGE" and n.image for n in mat.node_tree.nodes):
                return True
    return False


def setup_render(scene, size):
    scene.render.engine = "BLENDER_WORKBENCH"
    scene.display.shading.light = "STUDIO"
    scene.display.shading.color_type = "TEXTURE"
    scene.render.resolution_x = scene.render.resolution_y = size
    scene.render.resolution_percentage = 100
    scene.render.film_transparent = False
    scene.render.image_settings.file_format = "PNG"
    world = bpy.data.worlds.new("preview")
    world.color = (0.13, 0.13, 0.15)
    scene.world = world
    cam = bpy.data.objects.new("preview_cam", bpy.data.cameras.new("preview_cam"))
    cam.data.type = "ORTHO"
    scene.collection.objects.link(cam)
    scene.camera = cam
    return cam


def aim(cam, center, direction, distance, ortho_scale):
    loc = center + direction * distance
    cam.location = loc
    cam.rotation_euler = (center - loc).to_track_quat("-Z", "Y").to_euler()
    cam.data.ortho_scale = ortho_scale
    cam.data.clip_end = distance * 4


def render(scene, path):
    scene.render.filepath = str(path)
    bpy.ops.render.render(write_still=True)
    return path


def pixels(path):
    img = bpy.data.images.load(str(path))
    w, h = img.size
    px = np.empty(w * h * 4, dtype=np.float32)
    img.pixels.foreach_get(px)
    bpy.data.images.remove(img)
    return px.reshape(h, w, 4)


def compose(rows, out):
    width = max(r.shape[1] for r in rows)
    padded = []
    for r in rows:
        pad = np.zeros((r.shape[0], width - r.shape[1], 4), dtype=np.float32)
        pad[..., :3], pad[..., 3] = 0.13, 1.0
        padded.append(np.concatenate([r, pad], axis=1))
    sheet = np.concatenate(padded[::-1], axis=0)   # Blender stores rows bottom to top
    img = bpy.data.images.new("preview_sheet", sheet.shape[1], sheet.shape[0], alpha=True)
    img.pixels.foreach_set(sheet.ravel())
    img.filepath_raw = str(out)
    img.file_format = "PNG"
    img.save()


def main():
    a = args()
    out = Path(a.out).resolve()
    out.parent.mkdir(parents=True, exist_ok=True)
    frames_dir = out.parent / (out.stem + "_frames")
    frames_dir.mkdir(exist_ok=True)
    load(a.model)
    scene = bpy.context.scene
    arms = [o for o in scene.objects if o.type == "ARMATURE"]
    # The glTF importer adds a display mesh for bones (an icosphere): not part of the character.
    shapes = {pb.custom_shape for arm in arms for pb in arm.pose.bones if pb.custom_shape}
    for shape in shapes:
        bpy.data.objects.remove(shape, do_unlink=True)
    meshes = [o for o in scene.objects if o.type == "MESH"]
    if not meshes:
        raise SystemExit("preview.py: the model has no meshes")
    # CC5's eye overlays (tear line, eye occlusion) need CC5's eye shaders; Blender's FBX import
    # renders them as opaque white lids, so they stay out of the preview (they still animate)
    overlays = [o for o in meshes if "TearLine" in o.name or "EyeOcclusion" in o.name]
    for o in overlays:
        o.hide_render = True
    if a.anim:
        borrow_action(a.anim, arms, meshes, scene)
    action, (f0, f1) = find_action(arms, scene)
    frames = sorted({int(round(f)) for f in np.linspace(f0, f1, max(1, a.frames))}) if action else [int(f0)]

    # Frame the character from its extent over the sampled frames.
    big = max(meshes, key=lambda o: len(o.data.vertices))
    stride = max(1, len(big.data.vertices) // 20000)
    samples = {f: np.concatenate([world_points(o, f, scene, stride) for o in meshes]) for f in frames}
    allpts = np.concatenate(list(samples.values()))
    lo, hi = allpts.min(0), allpts.max(0)
    center = Vector(((lo + hi) / 2).tolist())
    extent = float(max(hi - lo))
    height = float(hi[2] - lo[2])
    first = world_points(big, frames[0], scene, stride)
    moves = max((float(np.linalg.norm(world_points(big, f, scene, stride) - first, axis=1).max())
                 for f in frames[1:]), default=0.0)

    cam = setup_render(scene, a.size)
    front = Vector(FRONT[a.front_axis])
    rows, frame_files, turn_files = [], [], []
    for f in frames:
        scene.frame_set(f)
        aim(cam, center, front, extent * 2, max(height, extent * 0.6) * 1.15)
        frame_files.append(render(scene, frames_dir / f"frame_{f:04d}.png"))
    scene.frame_set(frames[0])
    for k in range(max(1, a.turntable)):
        ang = 2 * math.pi * k / max(1, a.turntable)
        d = Vector((front.x * math.cos(ang) - front.y * math.sin(ang),
                    front.x * math.sin(ang) + front.y * math.cos(ang), 0))
        aim(cam, center, d, extent * 2, extent * 1.15)
        turn_files.append(render(scene, frames_dir / f"turn_{k:02d}.png"))
    rows.append(np.concatenate([pixels(p) for p in frame_files], axis=1))
    rows.append(np.concatenate([pixels(p) for p in turn_files], axis=1))
    compose(rows, out)

    report = {
        "sheet": str(out), "frames_dir": str(frames_dir), "model": str(Path(a.model).resolve()),
        "meshes": len(meshes), "textured": textured(meshes), "bones": bones_report(arms),
        "animation": {"action": action.name if action else None, "frame_range": [f0, f1],
                      "frames_rendered": frames, "max_vertex_move_m": round(moves, 4),
                      "moves": moves > 0.005},
        "height_m": round(height, 3),
        "hidden_eye_overlays": [o.name for o in overlays],
    }
    out.with_suffix(".json").write_text(json.dumps(report, indent=2))
    print("[preview] " + json.dumps(report))


main()
