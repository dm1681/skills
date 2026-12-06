"""A resident Blender for edit sweeps: the mesh stays loaded, edits are vertex
writes, and a crop renders in a fraction of a second instead of a cold launch.

  blender -b --factory-startup -P blender_server.py -- --port-file PORT.txt

Listens on 127.0.0.1 on an OS-assigned port (written to PORT.txt) for one JSON
object per line; replies with one JSON line. Commands:

  {"cmd": "load", "path": GLB, "front_axis": "-Y", "samples": 64}
      Import and normalise exactly as render_character.py does, and verify that
      Blender's vertices are the GLB's rows in order (the edit tools address rows).
  {"cmd": "set", "positions": NPY, "normals": NPY}
      Full (V, 3) arrays in the rig frame, as written by np.save: the new vertex
      positions and per-vertex normals (custom split normals, as in the GLB).
  {"cmd": "reset"}            back to the loaded positions and normals
  {"cmd": "dump", "path": NPY}  save the loaded rig-frame positions (order check)
  {"cmd": "render", "shots": [{"camera": SHOT, "look": "studio|clay|backface",
      "engine": "cycles|workbench", "samples": N, "res": [W, H],
      "border": [x0, y0, x1, y1] (px, optional), "out": PNG}]}
      SHOT is a view entry from a render_character.py JSON sidecar (the gate's own
      camera), so sweep crops line up pixel for pixel with the gate's shots.
  {"cmd": "visible", "rows": NPY, "camera": SHOT, "res": [W, H], "box": [x0,y0,x1,y1]}
      Which of these vertex rows project inside the box and are visible from the
      camera (a ray from the camera reaches them first).
  {"cmd": "project", "rows": NPY, "camera": SHOT, "res": [W, H]}
      Pixel bounding box [x0, y0, x1, y1] of these rows in that camera.
  {"cmd": "project_points", "rows": NPY, "camera": SHOT, "res": [W, H], "out": NPY}
      Pixel coordinates (x, y) of every row, saved as an (N, 2) array.
  {"cmd": "quit"}

Errors come back as {"error": "..."} and the server keeps running.
"""
import json
import os
import socket
import sys
import time

import bpy
import numpy as np
from mathutils import Matrix, Vector
from mathutils.bvhtree import BVHTree
from bpy_extras.object_utils import world_to_camera_view

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import render_character as rc  # noqa: E402  (its main() is guarded)

S = {}   # server state


class _Args:
    """The subset of render_character's parsed args that its helpers read."""
    def __init__(self, res=(1024, 1024), samples=64, look="studio", lens=85.0):
        self.res, self.samples, self.look, self.lens = tuple(res), samples, look, lens


def _mesh_objects():
    return rc.render_meshes(bpy.context.scene)


def cmd_load(m):
    rc.import_model(os.path.abspath(m["path"]))
    sc = bpy.context.scene
    V, norm = rc.normalise(sc, m.get("front_axis", "-Y"))
    a = _Args(samples=m.get("samples", 64), lens=m.get("lens", 85.0))
    rc.setup_render(sc, a)
    S["rig"] = rc.Rig(sc, a.lens)
    S["args"] = a
    objs = _mesh_objects()
    if len(objs) != 1:
        bpy.context.view_layer.objects.active = objs[0]
        for o in objs:
            o.select_set(True)
        bpy.ops.object.join()
        objs = _mesh_objects()
    ob = objs[0]
    # Bake the normalisation into the mesh so vertex coordinates ARE the rig frame.
    # Normals are not trusted after this: the orchestrator sends rig-frame normals
    # with its first "set".
    mw = ob.matrix_world.copy()
    ob.parent = None
    ob.data.transform(mw)
    ob.matrix_world = Matrix.Identity(4)
    me = ob.data
    co = np.empty(len(me.vertices) * 3)
    me.vertices.foreach_get("co", co)
    S.update(ob=ob, base_co=co.reshape(-1, 3).copy(), mats=[s.material for s in ob.material_slots])
    S["base_normals"] = _loop_normals_per_vertex(me)
    S["bvh"] = None
    for mat_name in ("CM_clay", "CM_backface"):
        S[mat_name] = _make_look_material(mat_name)
    return {"vertices": len(me.vertices), "faces": len(me.polygons), "normalisation": norm}


def _loop_normals_per_vertex(me):
    n = np.empty(len(me.loops) * 3)
    me.loops.foreach_get("normal", n)
    vi = np.empty(len(me.loops), dtype=np.int64)
    me.loops.foreach_get("vertex_index", vi)
    out = np.zeros((len(me.vertices), 3))
    out[vi] = n.reshape(-1, 3)
    return out


def _make_look_material(name):
    m = bpy.data.materials.new(name)
    m.use_nodes = True
    nt = m.node_tree
    if name == "CM_clay":
        b = nt.nodes["Principled BSDF"]
        b.inputs["Base Color"].default_value = (0.62, 0.60, 0.58, 1)
        b.inputs["Roughness"].default_value = 0.42
    else:
        out = next(n for n in nt.nodes if n.type == "OUTPUT_MATERIAL")
        geo = nt.nodes.new("ShaderNodeNewGeometry")
        mix = nt.nodes.new("ShaderNodeMixRGB")
        mix.inputs[1].default_value = (0.55, 0.55, 0.57, 1)
        mix.inputs[2].default_value = (1.0, 0.0, 0.0, 1)
        em = nt.nodes.new("ShaderNodeEmission")
        nt.links.new(geo.outputs["Backfacing"], mix.inputs[0])
        nt.links.new(mix.outputs["Color"], em.inputs["Color"])
        nt.links.new(em.outputs["Emission"], out.inputs["Surface"])
    return m


def _apply(co, normals):
    me = S["ob"].data
    me.vertices.foreach_set("co", co.astype(np.float32).ravel())
    me.update()
    # custom split normals per vertex, as the GLB stores them
    me.normals_split_custom_set_from_vertices(
        [tuple(v) for v in (normals / np.maximum(np.linalg.norm(normals, axis=1, keepdims=True), 1e-20))])
    # Workbench reads the mesh directly, but Cycles renders from the evaluated
    # depsgraph: without an explicit update it keeps the previous geometry.
    me.update_tag()
    S["ob"].update_tag()
    bpy.context.view_layer.update()
    S["bvh"] = None


def cmd_set(m):
    co = np.load(m["positions"], allow_pickle=False)
    nrm = np.load(m["normals"], allow_pickle=False) if m.get("normals") else S["base_normals"]
    if co.shape != S["base_co"].shape:
        raise ValueError(f"positions shape {co.shape} != mesh {S['base_co'].shape}")
    t = time.time()
    _apply(co, nrm)
    return {"set_s": round(time.time() - t, 3)}


def cmd_dump(m):
    """Save the loaded rig-frame positions, so the caller can check vertex order."""
    np.save(m["path"], S["base_co"])
    return {"dumped": m["path"]}


def cmd_reset(m):
    _apply(S["base_co"], S["base_normals"])
    return {"reset": True}


def _place(cam):
    rig, a = S["rig"], S["args"]
    rig.cam.data.shift_x = cam.get("shift_x", 0.0)
    rig.cam.data.shift_y = cam.get("shift_y", 0.0)
    pivot = tuple(cam.get("pivot_xy", (0.0, 0.0)))
    view = cam.get("view") or _view_from_azimuth(cam["azimuth_deg"])
    rig.place(view, cam["distance_m"], cam["camera_z_m"], pivot, look=a.look)


def _view_from_azimuth(az):
    base = min(rc.AZ, key=lambda k: abs(rc.AZ[k] - az))
    off = az - rc.AZ[base]
    return base if abs(off) < 1e-6 else f"{base}@{off:g}"


def _look(look):
    ob = S["ob"]
    if look == "studio":
        for slot, mat in zip(ob.material_slots, S["mats"]):
            slot.material = mat
    else:
        for slot in ob.material_slots:
            slot.material = S["CM_" + look]
    S["args"].look = look
    world = bpy.context.scene.world
    world.node_tree.nodes["Background"].inputs[0].default_value = \
        (0, 0, 0, 1) if look == "backface" else (0.05, 0.05, 0.06, 1)


def cmd_render(m):
    sc = bpy.context.scene
    done = []
    for shot in m["shots"]:
        t = time.time()
        look = shot.get("look", "studio")
        _look(look)
        res = shot.get("res") or shot["camera"].get("res") or [1024, 1024]
        sc.render.resolution_x, sc.render.resolution_y = res
        engine = shot.get("engine", "cycles")
        if engine == "workbench":
            sc.render.engine = "BLENDER_WORKBENCH"
            sc.display.shading.light = "STUDIO"
            sc.display.shading.color_type = "TEXTURE" if look == "studio" else "MATERIAL"
        else:
            sc.render.engine = "CYCLES"
            sc.cycles.samples = 1 if look == "backface" else shot.get("samples", S["args"].samples)
            sc.cycles.use_denoising = look != "backface"
        b = shot.get("border")
        sc.render.use_border = bool(b)
        sc.render.use_crop_to_border = bool(b)
        if b:
            x0, y0, x1, y1 = b
            sc.render.border_min_x, sc.render.border_max_x = x0 / res[0], x1 / res[0]
            sc.render.border_min_y, sc.render.border_max_y = 1 - y1 / res[1], 1 - y0 / res[1]
        _place(shot["camera"])
        sc.render.filepath = os.path.abspath(shot["out"])
        bpy.ops.render.render(write_still=True)
        done.append({"out": sc.render.filepath, "s": round(time.time() - t, 3)})
    return {"renders": done}


def cmd_visible(m):
    rows = np.load(m["rows"], allow_pickle=False).astype(np.int64)
    sc = bpy.context.scene
    res = m.get("res") or m["camera"].get("res") or [1024, 1024]
    sc.render.resolution_x, sc.render.resolution_y = res
    _place(m["camera"])
    bpy.context.view_layer.update()
    me = S["ob"].data
    if S["bvh"] is None:
        S["bvh"] = BVHTree.FromObject(S["ob"], bpy.context.evaluated_depsgraph_get())
    cam = S["rig"].cam
    origin = cam.matrix_world.translation
    x0, y0, x1, y1 = m["box"]
    inside, visible = [], []
    for r in rows:
        p = Vector(me.vertices[int(r)].co)
        ndc = world_to_camera_view(sc, cam, p)
        px, py = ndc.x * res[0], (1 - ndc.y) * res[1]
        if ndc.z <= 0 or not (x0 <= px <= x1 and y0 <= py <= y1):
            continue
        inside.append(int(r))
        d = (p - origin)
        dist = d.length
        hit, _, _, hd = S["bvh"].ray_cast(origin, d.normalized(), dist + 1e-4)
        if hit is not None and hd >= dist - 2e-4:   # 0.2 mm on the 1.75 m character
            visible.append(int(r))
    return {"in_box": len(inside), "visible": len(visible), "visible_rows": visible[:2000]}


def cmd_project(m):
    """Pixel bounding box of these vertex rows as seen by a camera."""
    rows = np.load(m["rows"], allow_pickle=False).astype(np.int64)
    sc = bpy.context.scene
    res = m.get("res") or m["camera"].get("res") or [1024, 1024]
    sc.render.resolution_x, sc.render.resolution_y = res
    _place(m["camera"])
    bpy.context.view_layer.update()
    me, cam = S["ob"].data, S["rig"].cam
    xs, ys = [], []
    for r in rows:
        ndc = world_to_camera_view(sc, cam, Vector(me.vertices[int(r)].co))
        if ndc.z > 0:
            xs.append(ndc.x * res[0])
            ys.append((1 - ndc.y) * res[1])
    if not xs:
        return {"box": None}
    return {"box": [min(xs), min(ys), max(xs), max(ys)]}


def cmd_project_points(m):
    """Pixel coordinates of these vertex rows (vectorised, for masks)."""
    rows = np.load(m["rows"], allow_pickle=False).astype(np.int64)
    sc = bpy.context.scene
    res = m.get("res") or m["camera"].get("res") or [1024, 1024]
    sc.render.resolution_x, sc.render.resolution_y = res
    _place(m["camera"])
    bpy.context.view_layer.update()
    me = S["ob"].data
    co = np.empty(len(me.vertices) * 3)
    me.vertices.foreach_get("co", co)
    x, y = S["rig"].project(co.reshape(-1, 3)[rows], res)
    np.save(m["out"], np.c_[x, y])
    return {"points": int(len(rows))}


COMMANDS = {"project_points": cmd_project_points, "project": cmd_project, "load": cmd_load, "set": cmd_set, "reset": cmd_reset, "render": cmd_render,
            "visible": cmd_visible, "dump": cmd_dump}


def serve(port_file):
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.bind(("127.0.0.1", 0))      # OS-assigned: avoids Windows' reserved port ranges
    srv.listen(1)
    with open(port_file, "w") as f:
        f.write(str(srv.getsockname()[1]))
    print("[BS] listening on", srv.getsockname()[1], flush=True)
    while True:
        conn, _ = srv.accept()
        f = conn.makefile("rwb")
        for line in f:
            try:
                msg = json.loads(line)
                if msg.get("cmd") == "quit":
                    f.write(b'{"bye": true}\n')
                    f.flush()
                    conn.close()
                    srv.close()
                    return
                out = COMMANDS[msg["cmd"]](msg)
            except Exception as e:  # report and keep serving
                out = {"error": f"{type(e).__name__}: {e}"}
            f.write((json.dumps(out) + "\n").encode())
            f.flush()
        conn.close()


if __name__ == "__main__":
    argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    pf = argv[argv.index("--port-file") + 1] if "--port-file" in argv else "blender_server.port"
    serve(pf)
