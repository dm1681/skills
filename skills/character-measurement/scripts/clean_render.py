"""Studio look for clean.py, inside Blender, through the locked cameras of shots.json.

  blender -b --factory-startup -P clean_render.py -- MODEL SHOTS.json OUTDIR
          [--front-axis=-Y] [--samples 16] [--only a,b]

Import, normalisation (1.75 m, facing -Y, feet on z=0), colour management and the
key/fill/rim rig come from render_character.py; the rig turns with each camera and
scales with its distance, as in the gate. Two things differ from the gate's studio
shot, both recorded in OUTDIR/studio.json:

  * the camera is the shot's own matrix (clean.py ray casts the flat and clay looks
    through the same matrix, so all three looks line up pixel for pixel);
  * exposure is set so an 18%-grey Lambert sphere, lit by the rig at the shot
    distance, peaks at middle grey (Y 0.184, L* 50). The gate rig overexposes
    close-ups by about two stops; at grey-card exposure a clipped skin pixel means
    a glossy material, not a hot light.

Writes OUTDIR/<shot>_studio.png (RGBA, transparent background) per shot.
"""
import json
import math
import os
import sys
import time

import bpy
import numpy as np
from mathutils import Matrix, Vector

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import render_character as rc  # noqa: E402

MID_GREY_Y = 0.184


def opt(opts, name, default):
    for a in opts:
        if a.startswith(name + "="):
            return type(default)(a.split("=", 1)[1])
    if name in opts:
        return type(default)(opts[opts.index(name) + 1])
    return default


def place(rig, shot):
    cam = rig.cam
    cam.matrix_world = Matrix(shot["matrix_world"])
    cam.data.lens = shot.get("lens_mm", 85.0)
    cam.data.sensor_fit = "VERTICAL"
    cam.data.sensor_height = shot.get("sensor_mm", 24.0)
    cam.data.shift_x = cam.data.shift_y = 0.0
    focus = Vector(shot["focus"])
    d = shot["distance_m"]
    a = math.radians(shot["azimuth_deg"])
    k = max(d / 3.2, 0.12)
    for ob, (_, off, energy) in zip(rig.lights, rc.RIG):
        x, y, z = off
        rx, ry = x * math.cos(a) - y * math.sin(a), x * math.sin(a) + y * math.cos(a)
        ob.location = focus + Vector((rx, ry, z)) * k
        ob.rotation_euler = Vector((rx, ry, z)).to_track_quat("Z", "Y").to_euler()
        ob.data.energy = energy * k * k
        ob.data.size = 3.0 * k
    bpy.context.view_layer.update()


def read_png_linear_y(path):
    img = bpy.data.images.load(path)
    img.colorspace_settings.name = "Non-Color"
    w, h = img.size
    px = np.array(img.pixels[:], np.float32).reshape(h, w, 4)
    bpy.data.images.remove(img)
    c = px[..., :3]
    lin = np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)
    y = lin[..., 0] * 0.2126 + lin[..., 1] * 0.7152 + lin[..., 2] * 0.0722
    return y, px[..., 3]


def grey_card_exposure(sc, rig, shot, out):
    """Exposure (stops) that puts an 18% grey Lambert sphere's peak at middle grey,
    lit by the rig as placed for `shot`, the sphere at the shot's focus."""
    meshes = rc.render_meshes(sc)
    for o in meshes:
        o.hide_render = True
    r = 0.25 * min(shot["frame_mm"]) / 1000.0
    bpy.ops.mesh.primitive_uv_sphere_add(radius=r, location=shot["focus"], segments=96, ring_count=48)
    sph = bpy.context.active_object
    bpy.ops.object.shade_smooth()
    m = bpy.data.materials.new("CLEAN_grey18")
    m.use_nodes = True
    b = m.node_tree.nodes["Principled BSDF"]
    b.inputs["Base Color"].default_value = (0.18, 0.18, 0.18, 1)
    b.inputs["Roughness"].default_value = 1.0
    if "Specular IOR Level" in b.inputs:
        b.inputs["Specular IOR Level"].default_value = 0.0
    sph.data.materials.append(m)
    res = (sc.render.resolution_x, sc.render.resolution_y)
    sc.render.resolution_x = sc.render.resolution_y = 256
    sc.view_settings.exposure = 0.0
    place(rig, {**shot, "res": [256, 256]})
    p = os.path.join(out, "_greycard.png")
    sc.render.filepath = p
    bpy.ops.render.render(write_still=True)
    y, a = read_png_linear_y(p)
    peak = float(np.percentile(y[a > 0.99], 99.5)) if (a > 0.99).any() else 1.0
    bpy.data.objects.remove(sph, do_unlink=True)
    for o in meshes:
        o.hide_render = False
    sc.render.resolution_x, sc.render.resolution_y = res
    os.remove(p)
    return math.log2(MID_GREY_Y / max(peak, 1e-6)), peak


def main():
    argv = sys.argv[sys.argv.index("--") + 1:]
    model, shots_path, out = os.path.abspath(argv[0]), argv[1], os.path.abspath(argv[2])
    opts = argv[3:]
    front = opt(opts, "--front-axis", "-Y")
    samples = opt(opts, "--samples", 16)
    only = [s for s in opt(opts, "--only", "").split(",") if s]
    os.makedirs(out, exist_ok=True)
    t0 = time.time()
    rc.import_model(model)
    sc = bpy.context.scene
    V, norm = rc.normalise(sc, front)
    lo, hi = V.min(0), V.max(0)

    class A:
        res, look, lens = (512, 512), "studio", 85.0
    A.samples = samples
    rc.setup_render(sc, A)
    sc.render.use_persistent_data = True
    sc.render.image_settings.compression = 90          # evidence on disk: smaller PNGs
    if sc.cycles.device == "GPU":
        # the OptiX denoiser runs on the GPU; the CPU default triples a close-up's time
        try:
            sc.cycles.denoiser = "OPTIX"
        except TypeError:
            if hasattr(sc.cycles, "denoising_use_gpu"):
                sc.cycles.denoising_use_gpu = True
    rig = rc.Rig(sc, 85.0)
    shots = json.load(open(shots_path))["shots"]
    names = [n for n in shots if not only or n in only]
    first = next((shots[n] for n in names if shots[n].get("kind") == "closeup"), shots[names[0]])
    ev, peak = grey_card_exposure(sc, rig, first, out)
    sc.view_settings.exposure = ev
    info = {"model": model, "blender": bpy.app.version_string, "normalisation": norm,
            "rig_bbox": [[round(float(v), 5) for v in lo], [round(float(v), 5) for v in hi]],
            "exposure_ev": round(ev, 4), "greycard_peak_Y_at_ev0": round(peak, 4),
            "samples": samples, "device": sc.cycles.device, "denoiser": sc.cycles.denoiser,
            "import_s": round(time.time() - t0, 2),
            "shots": {}}
    for name in names:
        s = shots[name]
        t = time.time()
        sc.render.resolution_x, sc.render.resolution_y = s["res"]
        place(rig, s)
        p = os.path.join(out, f"{name}_studio.png")
        sc.render.filepath = p
        bpy.ops.render.render(write_still=True)
        # projection check: where Blender's camera puts the shot focus
        dg = bpy.context.evaluated_depsgraph_get()
        P = np.array(rig.cam.calc_matrix_camera(dg, x=s["res"][0], y=s["res"][1]))
        W = np.array(rig.cam.matrix_world.inverted())
        h = P @ W @ np.r_[np.array(s["focus"]), 1.0]
        u = (h[0] / h[3] + 1) / 2 * s["res"][0]
        v = (1 - h[1] / h[3]) / 2 * s["res"][1]
        info["shots"][name] = {"file": p, "s": round(time.time() - t, 2), "focus_px": [round(u, 3), round(v, 3)]}
        print("[CLEAN-STUDIO]", name, round(time.time() - t, 2), flush=True)
    info["total_s"] = round(time.time() - t0, 2)
    with open(os.path.join(out, "studio.json"), "w") as f:
        json.dump(info, f, indent=2)
    print("[CLEAN-STUDIO] DONE", flush=True)


if __name__ == "__main__":
    main()
