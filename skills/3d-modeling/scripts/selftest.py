"""Prove on this machine that the instruments work: faults planted in a small model are found, a clean one passes.

    m3d.py selftest [--keep DIR] [--human] [--only NAME]

Run it once on a new machine and again after a Blender upgrade: a checker that a new
Blender silently broke looks exactly like a model without faults. --human also builds,
bends, dresses and exports a person and fits a face (needs MPFB; takes some minutes).
"""
import argparse
import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
LAMP = r'''
import bpy, math, sys
DEFECT = "__DEFECT__"
def mat(n, c, r, m=0.0):
    x = bpy.data.materials.new(n); x.use_nodes = True
    b = next(k for k in x.node_tree.nodes if k.type == "BSDF_PRINCIPLED")
    b.inputs["Base Color"].default_value = (*c, 1); b.inputs["Metallic"].default_value = m
    t = x.node_tree; nz = t.nodes.new("ShaderNodeTexNoise"); mr = t.nodes.new("ShaderNodeMapRange")
    mr.inputs["To Min"].default_value, mr.inputs["To Max"].default_value = r - .06, r + .06
    t.links.new(nz.outputs[0], mr.inputs[0]); t.links.new(mr.outputs[0], b.inputs["Roughness"])
    return x
def finish(o, m, w=.001):
    o.data.materials.append(m); o.data.shade_smooth()
    b = o.modifiers.new("bevel", "BEVEL"); b.width, b.segments, b.limit_method, b.harden_normals = w, 3, "ANGLE", False
    o.modifiers.new("wn", "WEIGHTED_NORMAL")
    bpy.context.view_layer.objects.active = o; bpy.ops.object.select_all(action="DESELECT"); o.select_set(True)
    bpy.ops.object.mode_set(mode="EDIT"); bpy.ops.mesh.select_all(action="SELECT"); bpy.ops.uv.smart_project(island_margin=.01); bpy.ops.object.mode_set(mode="OBJECT")
    return o
def build(base=.08, pole=.30, radius=.012, shade=.07):
    steel, paint = mat("steel", (.56, .55, .53), .35, 1.0), mat("paint", (.10, .22, .30), .45)
    bpy.ops.mesh.primitive_cylinder_add(vertices=128, radius=base, depth=.02, location=(0, 0, .01)); o = bpy.context.object; o.name = "base"; finish(o, steel)
    bpy.ops.mesh.primitive_cylinder_add(vertices=96, radius=radius, depth=pole, location=(0, 0, .02 + pole / 2)); o = bpy.context.object; o.name = "pole"; finish(o, steel)
    bpy.ops.mesh.primitive_cone_add(vertices=128, radius1=shade, radius2=.03, depth=.09, location=(0, 0, .02 + pole + .045)); o = bpy.context.object; o.name = "shade"; finish(o, paint)
    return {"top": (0, 0, .02 + pole + .09), "shade rim": (shade, 0, .02 + pole)}
def plant(d):
    D = bpy.data.objects; s = D["shade"]; me = s.data
    import bmesh
    bm = bmesh.new(); bm.from_mesh(me); bm.faces.ensure_lookup_table()
    if d == "inside_out": bmesh.ops.reverse_faces(bm, faces=bm.faces)
    if d == "normals_mixed": bmesh.ops.reverse_faces(bm, faces=bm.faces[10:30])
    if d == "open_edges": bmesh.ops.delete(bm, geom=bm.faces[5:9], context="FACES")
    if d == "non_manifold":
        e = list(bm.edges)[3]; v = bm.verts.new((.2, .2, .2)); bm.faces.new((e.verts[0], e.verts[1], v))
    if d == "loose": bm.verts.new((0, 0, .02))
    bm.to_mesh(me); bm.free()
    if d == "floating": s.location.z += .006
    if d == "penetration": s.location.z -= .03
    if d == "material_missing": me.materials.clear()
    if d.startswith("uv_"):  # UVs only matter once an image is read through them
        t = me.materials[0].node_tree; i = t.nodes.new("ShaderNodeTexImage"); i.image = bpy.data.images.new("x", 2048, 2048); i.image.pack()
        t.links.new(i.outputs[0], next(k for k in t.nodes if k.type == "BSDF_PRINCIPLED").inputs["Base Color"])
    if d == "uv_missing":
        while me.uv_layers: me.uv_layers.remove(me.uv_layers[0])
    if d == "uv_overlap":
        for l in me.uv_layers[0].data: l.uv = (l.uv[0] % .25, l.uv[1] % .25)
    if d == "unapplied_scale": s.scale = (2, 1, 1); s.data.transform(__import__("mathutils").Matrix.Diagonal((.5, 1, 1, 1)))
    if d == "faceting":
        for m in list(s.modifiers): s.modifiers.remove(m)
        D.remove(s); bpy.ops.mesh.primitive_cone_add(vertices=12, radius1=.07, radius2=.03, depth=.09, location=(0, 0, .365)); o = bpy.context.object; o.name = "shade"; finish(o, mat("paint2", (.1, .2, .3), .45))
    if d == "razor_edges": s.modifiers.remove(s.modifiers["bevel"])
    if d == "metallic":
        b = next(k for k in me.materials[0].node_tree.nodes if k.type == "BSDF_PRINCIPLED"); b.inputs["Metallic"].default_value = .5
    if d == "albedo":
        b = next(k for k in me.materials[0].node_tree.nodes if k.type == "BSDF_PRINCIPLED"); b.inputs["Base Color"].default_value = (1, 1, 1, 1)
    if d == "size":
        for o in list(D): o.location *= 100; o.scale = (100, 100, 100)
        bpy.ops.object.select_all(action="SELECT"); bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
    if d == "ground":
        for o in D: o.location.z += .05
    if d == "part_missing": D.remove(s)
    if d == "self_intersection":
        bpy.ops.mesh.primitive_uv_sphere_add(radius=.02, location=(.06, 0, .36)); o = bpy.context.object; o.data.materials.append(me.materials[0])
        bpy.ops.object.select_all(action="DESELECT"); o.select_set(True); s.select_set(True); bpy.context.view_layer.objects.active = s; bpy.ops.object.join()
    if d == "shading_normals":
        n = [tuple(-x for x in v) for v in (c.vector for c in me.corner_normals)]; me.normals_split_custom_set(n)
        for m in list(s.modifiers): s.modifiers.remove(m)
    if d == "balance":
        D["shade"].location.x += .02; D["pole"].location.x += .02
        D["base"].scale = (.2, .2, 1); D["base"].location.x -= .01; bpy.context.view_layer.update()
        bpy.ops.object.select_all(action="DESELECT"); D["base"].select_set(True); bpy.context.view_layer.objects.active = D["base"]; bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
if __name__ == "__main__":
    build()
    if DEFECT not in ("", "clean"): plant(DEFECT)
'''
SPEC = {"class": "hard", "closeup_px_per_mm": 3, "size_m": [.16, .16, .41], "ground": True, "stands": True,
        "parts": {"base": {"touches": ["pole"]}, "pole": {"touches": ["shade"]}, "shade": {}}}
DEFECTS = ["inside_out", "normals_mixed", "open_edges", "non_manifold", "loose", "floating", "penetration", "material_missing", "uv_missing", "uv_overlap", "unapplied_scale", "faceting", "razor_edges", "metallic", "albedo", "size", "ground", "part_missing", "balance", "self_intersection", "shading_normals"]


WORK = [None]


def m3d(*args):
    """Paths go in relative to the working folder, as an agent types them; scripts of `run` get theirs whole."""
    near = lambda x: os.path.relpath(x, WORK[0]) if args[0] != "run" and os.path.isabs(str(x)) and Path(x).is_relative_to(WORK[0]) else str(x)
    p = subprocess.run([sys.executable, str(HERE / "m3d.py"), *map(near, args)], capture_output=True, cwd=WORK[0])
    lines = [l for l in p.stdout.decode("utf-8", "replace").splitlines() if l.startswith("{")]
    try:
        return p.returncode, json.loads(lines[-1])
    except (IndexError, json.JSONDecodeError):
        return p.returncode, {"ok": False, "error": (p.stdout + p.stderr).decode("utf-8", "replace")[-600:]}


def main(more=None):
    """more(test, json_file, model, d, a) adds tests: the full suite of the skill's repository does."""
    ap = argparse.ArgumentParser(prog="selftest", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--keep", help="keep the working files here")
    ap.add_argument("--human", action="store_true")
    ap.add_argument("--only", help="run the tests whose name contains this, and the ones that make their input")
    a = ap.parse_args()
    d = Path(a.keep or tempfile.mkdtemp(prefix="m3d-selftest-")).resolve()
    d.mkdir(parents=True, exist_ok=True)
    WORK[0], rows = d, []

    def test(name, fn, feeds=False):
        if a.only and a.only not in name and not (feeds and not a.only.startswith(("lint", "run"))):
            return
        try:
            r = fn()
            ok, msg = r if isinstance(r, tuple) else (bool(r), "")
        except Exception as e:
            ok, msg = False, f"{type(e).__name__}: {e}"
        rows.append({"test": name, "ok": ok, **({"detail": str(msg)[:400]} if msg else {})})
        print(("PASS " if ok else "FAIL ") + name + (f"   {str(msg)[:300]}" if not ok else ""), file=sys.stderr, flush=True)
    (d / "spec.json").write_text(json.dumps(SPEC))
    (d / "lamp.py").write_text(LAMP.replace("__DEFECT__", "clean"))

    def json_file(n, x):
        (d / n).write_text(json.dumps(x))
        return d / n

    def model(x):
        if not (d / f"{x}.blend").exists():
            (d / f"s_{x}.py").write_text(LAMP.replace("__DEFECT__", x))
            c, r = m3d("run", d / f"s_{x}.py", "--save", d / f"{x}.blend")
            if not r.get("ok"):
                raise RuntimeError(r)
        return d / f"{x}.blend"

    def clean():
        c, r = m3d("lint", model("clean"), "--spec", d / "spec.json")
        bad = [f for f in r.get("findings", []) if f["severity"] in ("FAIL", "WARN")]
        return c == 0 and not bad, bad or r.get("error")

    def defect(x):
        def f():
            c, r = m3d("lint", model(x), "--spec", d / "spec.json")
            hit = {f["check"] for f in r.get("findings", []) if f["severity"] in ("FAIL", "WARN")}
            return x in hit, f"found {sorted(hit)} {r.get('error', '')}"
        return f
    for x in DEFECTS:
        test(f"lint: {x}", defect(x))

    def bad_script():
        (d / "bad.py").write_text("import bpy\nm=bpy.data.materials.new('a')\nm.use_nodes=True\nm.node_tree.nodes['Principled BSDF'].inputs['Specular'].default_value=1\n")
        c, r = m3d("run", d / "bad.py")
        return c != 0 and "Specular IOR Level" in json.dumps(r), r
    test("run: a wrong socket name gets the right one suggested", bad_script)

    def shots():
        c, r = m3d("shots", model("clean"), "--out", d / "ref", "--turntable", 4, "--elevations", 25, "--looks", "studio,clay", "--size", 480, "--samples", 16)
        c2, r2 = m3d("shots", model("clean"), "--out", d / "again", "--cameras", d / "ref/cameras.json", "--looks", "studio,clay", "--samples", 16, "--jitter", 2)
        return c == 0 and c2 == 0 and len(r["files"]) == 10, (r.get("error"), r2.get("error"))
    test("shots: renders, and repeats the same cameras", shots, feeds=True)

    def same():
        n = d / "again"
        c, r = m3d("compare", "--ref", d / "ref/el25__studio.png", "--render", n / "el25__studio.png", "--clay", n / "el25__clay.png", "--jitter", n / "el25_plus__studio.png", n / "el25_minus__studio.png", "--out", d / "cmp")
        return c == 0 and r["outline"]["iou"] > .999 and len(r["compared"]["jitter"]) == 2, r
    test("compare: the same model scores 1", same, feeds=True)

    def camera():
        import random
        cam = json.loads((d / "ref/cameras.json").read_text())["cameras"]["el25"]
        rnd, P = random.Random(1), []
        for x, y, z in [(-.08, 0, 0), (.08, 0, 0), (0, -.08, 0), (0, .08, 0), (0, 0, .41), (.07, 0, .32), (-.07, 0, .32), (0, -.07, .32)]:
            X = [sum(cam["R"][i][j] * (x, y, z)[j] for j in range(3)) + cam["t"][i] for i in range(3)]
            P.append({"xyz": [x, y, z], "px": [cam["f"] * X[0] / X[2] + 240 + rnd.gauss(0, .3), cam["f"] * X[1] / X[2] + 240 + rnd.gauss(0, .3)]})
        (d / "pts.json").write_text(json.dumps(P))
        c, r = m3d("camera", "points", d / "ref/el25__studio.png", "--points", d / "pts.json", "--click-px", .3, "--out", d / "cam.json")
        lo, hi = r["mm35_that_fit"]
        true = cam["f"] * math.hypot(36, 24) / math.hypot(480, 480)
        return c == 0 and r["rms_px"] < 1 and lo - 1 <= true <= hi + 1, (true, r)
    test("camera: solves a known camera and its range holds the true lens", camera)

    def search():
        T = {"params": {"base": [.05, .12, .10], "pole": [.2, .45, .38], "shade": [.04, .12, .10]}, "cameras": "ref/cameras.json",
             "views": [{"camera": "az000", "matte": "ref/az000__studio.png"}, {"camera": "el25", "matte": "ref/el25__studio.png", "held_out": True}]}
        (d / "task.json").write_text(json.dumps(T))
        c, r = m3d("search", d / "lamp.py", "--task", d / "task.json", "--out", d / "fit", "--optimise", 260, "--restarts", 1)
        b = r["best"]["params"]
        return c == 0 and abs(b["base"] - .08) < .002 and abs(b["pole"] - .30) < .004 and abs(b["shade"] - .07) < .002 and r["best"]["held_out"] < r["start"]["held_out"], r.get("best", r)
    test("search: finds three known dimensions, and the held-out view improves", search)

    def light():
        (d / "rig.json").write_text(json.dumps({"env": [.25, .25, .25], "suns": [{"dir": [-.7, -.5, .5], "rgb": [2.4, 2.2, 2.0], "angle_deg": 12}]}))
        m3d("shots", model("clean"), "--out", d / "lit", "--cameras", d / "ref/cameras.json", "--looks", "studio", "--samples", 32, "--lights", d / "rig.json")
        if len({json.loads((d / n / "cameras.json").read_text())["files"]["el25__studio.png"]["light"] for n in ("ref", "lit")}) != 2:
            return False, "another light is not noted"
        c, r = m3d("lights", model("clean"), "--ref", d / "lit/el25__studio.png", "--cameras", d / "ref/cameras.json", "--camera", "el25", "--out", d / "found.json")
        v = r["main_from"]
        m3d("shots", model("clean"), "--out", d / "tiny", "--turntable", 1, "--size", 120, "--looks", "studio", "--samples", 16, "--lights", d / "rig.json")
        c2, r2 = m3d("lights", model("clean"), "--ref", d / "tiny/az000__studio.png", "--cameras", d / "tiny/cameras.json", "--camera", "az000", "--out", d / "found2.json")
        if c2:
            return False, r2  # a picture smaller than the working size
        return c == 0 and r["error_of_255"] < 6 and sum(x * y for x, y in zip(v, (-.7, -.5, .5))) / .995 > .85, r
    test("lights: finds where the light of a picture came from", light)

    def bake():
        c, r = m3d("bake", model("clean"), d / "baked.blend", "--size", 256)
        c2, r2 = m3d("export", d / "baked.blend", d / "lamp.glb")
        c3, r3 = m3d("export", model("clean"), d / "lost.glb")
        return c == 0 and c2 == 0 and c3 == 1 and any("bake" in p for p in r3["problems"]), (r.get("error"), r2.get("problems"), r3.get("problems"))
    test("bake and export: baked maps survive, procedural ones are reported lost", bake)

    if a.human:
        def create():
            c, r = m3d("human", "basis", d / "basis.npz")
            json_file("w.json", {"weights": {"nose/nose-hump-incr": .7, "chin/chin-width-incr": .6, "mouth/mouth-scale-horiz-incr": .5, "head/head-square": .5}})
            json_file("look.json", {"hair": {"density": 0}})
            c2, r2 = m3d("human", "create", d / "h.blend", "--basis", d / "basis.npz", "--weights", d / "w.json", "--look", d / "look.json")
            c3, r3 = m3d("lint", d / "h.blend", "--spec", d / "h.spec.json")
            return c == c2 == c3 == 0, (r.get("error"), r2.get("error"), r3.get("findings"))
        test("human: builds and passes lint", create, feeds=True)

        def pose():
            c, r = m3d("pose-test", d / "h.blend")
            return c == 0 and len(r["poses"]) >= 9, (r.get("failed"), r.get("error"))
        test("human: survives the range of motion", pose)

        def outfit():
            c, r = m3d("garment", d / "h.blend", d / "o1.blend", "--kind", "trousers")
            c2, r2 = m3d("garment", d / "o1.blend", d / "o2.blend", "--kind", "shirt")
            c3, r3 = m3d("lint", d / "o2.blend", "--spec", d / "o2.spec.json")
            c4, r4 = m3d("pose-test", d / "o2.blend", "--skip", "sit")  # a long shirt sinks into the lap
            return c == c2 == c3 == c4 == 0, (r.get("error"), r2.get("error"), r3.get("findings"), r4.get("failed"))
        test("garment: trousers and shirt pass lint and move with the body", outfit)

        def cards():
            m3d("human", "create", d / "c1.blend", "--basis", d / "basis.npz", "--look", json_file("look_h.json", {"hair": {"density": .5}}))
            c, r = m3d("export", d / "c1.blend", d / "c1.glb")
            c2, r2 = m3d("portable", d / "c1.blend", d / "c2.blend", "--size", 512)
            c3, r3 = m3d("bake", d / "c2.blend", d / "c3.blend", "--size", 512)
            c4, r4 = m3d("export", d / "c3.blend", d / "c3.glb")
            c5, r5 = m3d("lint", d / "c3.glb", "--spec", d / "c2.spec.json")
            return c == 1 and c2 == c3 == c4 == c5 == 0, (r.get("problems"), r2.get("error"), r3.get("error"), r4.get("problems"), r5.get("findings"))
        test("portable: hair strands are reported lost, and cards reach the file", cards)

        def likeness():
            z = m3d("human", "create", d / "l.blend", "--basis", d / "basis.npz", "--weights", json_file("wl.json", {"weights": {"nose/nose-hump-incr": .7, "chin/chin-width-incr": .7, "head/head-oval": .8}}), "--look", d / "look.json")[1]["eye_centre"]
            C = {}
            for n, az in (("front", 2), ("left", 35), ("right", -33)):
                t = math.radians(az)
                R = [[math.cos(t), math.sin(t), 0], [0, 0, -1], [-math.sin(t), math.cos(t), 0]]
                e = [1.2 * math.sin(t), z[1] + .06 - 1.2 * math.cos(t), z[2] - .01]
                C[n] = {"size": [768, 768], "f": 2500, "R": R, "t": [-sum(R[i][j] * e[j] for j in range(3)) for i in range(3)]}
            m3d("shots", d / "l.blend", "--out", d / "lf", "--cameras", json_file("lc.json", {"cameras": C}), "--looks", "studio", "--samples", 32)
            c, r = m3d("face-fit", "--basis", d / "basis.npz", "--views", json_file("lv.json", [{"name": n, "image": f"lf/{n}__studio.png"} for n in C]), "--out", d / "lfit")
            turns = [v["turn_deg"] for v in r.get("views", {}).values()]
            return c == 0 and all(abs(x - y) < 5 for x, y in zip(turns, (2, 35, -33))), (turns, r.get("error"))
        test("face-fit: recovers head turns on a rendered face", likeness)

    if more:
        more(test, json_file, model, d, a)

    bad = [r for r in rows if not r["ok"]]
    if not a.keep and not bad:
        shutil.rmtree(d, ignore_errors=True)
    print(json.dumps({"ok": bool(rows) and not bad, "passed": len(rows) - len(bad), "failed": bad, **({"files": str(d)} if a.keep or bad else {})}))
    return 0 if rows and not bad else 1


if __name__ == "__main__":
    raise SystemExit(main())
