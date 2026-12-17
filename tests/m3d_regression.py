"""The full regression suite of the 3d-modeling skill: every fault that was ever found in its instruments, planted again.

    python tests/m3d_regression.py [--human] [--keep DIR] [--only NAME]

It runs the skill's own `selftest` first and needs Blender (with MPFB for --human), so `unittest discover`
leaves it alone. With --human it takes about a quarter of an hour on a fast GPU. Run it after every change to
a script of the skill. `--only` runs the tests whose name contains the word, and the ones that make their input.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills/3d-modeling/scripts"))
from selftest import *  # HERE is the folder of the skill's scripts


def more(test, json_file, model, d, a):
    def held():
        S = json.loads(json.dumps(SPEC))
        S["ground"] = False  # on a table top, say; balance is still judged
        (d / "spec_held.json").write_text(json.dumps(S))
        c, r = m3d("lint", model("ground"), "--spec", d / "spec_held.json")
        c2, r2 = m3d("lint", model("balance"), "--spec", d / "spec_held.json")
        return c == 0 and any(f["check"] == "balance" for f in r2["findings"]), (r.get("error"), r2.get("error"))
    test("lint: a thing off the floor still has its balance judged", held)

    def rails():  # two bars cross 10 mm deep and no corner of one lies in the other
        (d / "rails.py").write_text('''import bpy, sys
for n, s, z in (("x", (1, .04, .04), .5), ("y", (.04, 1, .04), .54 - float(sys.argv[-1]))):
    bpy.ops.mesh.primitive_cube_add(size=1, location=(0, 0, z)); o = bpy.context.object; o.name, o.scale = n, s
    bpy.ops.object.transform_apply(scale=True)
''')
        deep = []
        for k in (.01, .0, .0005, -.00025, -.003):
            m3d("run", d / "rails.py", "--save", d / "rails.blend", "--", k)
            r = m3d("lint", d / "rails.blend", "--spec", json_file("rails.json", {"parts": {"x": {"touches": ["y"]}, "y": {"intersects": ["x"]}}}))[1]  # the limit goes before the other's leave
            deep.append((r["contacts"]["x|y"]["depth_mm"], any(f["check"] == "penetration" for f in r["findings"]), r["contacts"]["x|y"]["gap_mm"], any(f["check"] == "detached" for f in r["findings"])))
        return abs(deep[0][0] - 10) < .1 and [x[1] for x in deep] == [True, False, False, False, False] and [x[3] for x in deep] == [False] * 4 + [True] and abs(deep[3][2] - .25) < .01 and abs(deep[4][2] - 3) < .01, deep
    test("lint: bars that cross are measured, bars that rest on each other are left alone", rails)

    def excused():
        S = {**SPEC, "allow": [{"check": "penetration", "why": "x"}, {"check": "part_missing", "why": "x"}, {"check": "metallic", "part": "shade", "why": "worn plating"}]}
        p = json_file("spec_allow.json", S)
        (c, r), (c2, r2) = (m3d("lint", model(x), "--spec", p) for x in ("part_missing", "metallic"))
        return c == 1 and c2 == 0 and not r2["counts"]["FAIL"] and any(f.get("allowed") for f in r2["findings"]), (r["counts"], r2["counts"])
    test("lint: a FAIL cannot be allowed away, a WARN can", excused)

    def spoken():
        S = {**SPEC, "size_m": dict(zip("xyz", SPEC["size_m"]))}
        n = m3d("lint", model("clean"))[1]["triangles"]
        run = lambda **x: [(f["check"], f["severity"]) for f in m3d("lint", model("clean"), "--spec", json_file("said.json", {**S, **x}))[1]["findings"] if f["check"] in ("spec", "budget")]
        got = [run(budget={"triangles": n}, note="x", _by="me"), run(budget={"triangles": n - 1}), run(budget={"tris": 9}), run(size_m={"height": 1}), run(colour="red"),
               run(parts={**SPEC["parts"], "shade": {"closd": True}}), run(parts={**SPEC["parts"], "shade": {"touches": ["bulb"]}}), run(allow=[{"check": "metallic", "reason": "x"}]), run(parts={**SPEC["parts"], "shade": {"symmetric": True}})]
        if run(parts={**SPEC["parts"], "shade": None}):
            return False, "a part given as null"
        return got == [[], [("budget", "FAIL")], *[[("spec", "FAIL")]] * 7], got
    test("lint: the triangle budget holds, and a word that no check reads is named", spoken)

    def hollow():
        (d / "em.py").write_text("import bpy\na = bpy.data.objects.new('rig', bpy.data.armatures.new('rig')); bpy.context.scene.collection.objects.link(a)\no = bpy.data.objects.new('nothing', bpy.data.meshes.new('nothing')); bpy.context.scene.collection.objects.link(o); o.modifiers.new('a', 'ARMATURE').object = a\n")
        m3d("run", d / "em.py", "--open", model("clean"), "--save", d / "em.blend")
        r = m3d("lint", d / "em.blend", "--spec", json_file("em.json", {**SPEC, "parts": {**SPEC["parts"], "nothing": {"symmetric": "x"}}}))[1]
        return ("FAIL", "empty", "nothing") in [(f["severity"], f["check"], f["part"]) for f in r.get("findings", [])], r
    test("lint: a part without a single face is named, and breaks no other check", hollow)

    def swallowed():
        (d / "sw.py").write_text("""import bpy, sys
hollow = sys.argv[-1] == "hollow"
bpy.ops.mesh.primitive_cube_add(size=1, location=(0, 0, .5)); o = bpy.context.object; o.name = "case"
if hollow:
    m = o.modifiers.new("s", "SOLIDIFY"); m.thickness = .1; m.offset = -1; bpy.ops.object.modifier_apply(modifier="s")
bpy.ops.mesh.primitive_cube_add(size=.2, location=(0, 0, .5)); bpy.context.object.name = "fitting"
""")
        got = []
        for k in ("solid", "hollow"):
            m3d("run", d / "sw.py", "--save", d / "sw.blend", "--", k)
            r = m3d("lint", d / "sw.blend", "--spec", json_file("sw.json", {"parts": {"case": {}, "fitting": {"floating": True}}}))[1]
            got.append((r["contacts"]["case|fitting"]["depth_mm"], any(f["check"] == "penetration" for f in r["findings"])))
        # under a lampshade of one wall, clear of it and then touching it: an open sheet has no inside
        (d / "sh.py").write_text("""import bpy, sys
bpy.ops.mesh.primitive_cone_add(vertices=48, radius1=.15, radius2=.08, depth=.2, end_fill_type='NOTHING', location=(0, 0, .5)); bpy.context.object.name = "shade"
bpy.ops.mesh.primitive_uv_sphere_add(radius=.03, location=(float(sys.argv[-1]), 0, .5)); bpy.context.object.name = "bulb"
""")
        for x in (0, .09):
            m3d("run", d / "sh.py", "--save", d / "sh.blend", "--", x)
            r = m3d("lint", d / "sh.blend", "--spec", json_file("sh.json", {"ground": False, "parts": {"shade": {"closed": False, "floating": True}, "bulb": {"floating": True}}}))[1]
            got.append((r["contacts"]["shade|bulb"], any(f["check"] == "penetration" for f in r["findings"])))
        return abs(got[0][0] - 400) < 1 and got[0][1] and not got[1][1] and not got[2][1] and got[3][0]["gap_mm"] == 0 and got[3][0]["depth_mm"] < 30, got
    test("lint: a part swallowed whole by a solid one is found, one in a hollow case or under a shade is left alone", swallowed)

    def shells():
        (d / "two_s.py").write_text("""import bpy, bmesh, sys
how = sys.argv[-1]
bpy.ops.mesh.primitive_uv_sphere_add(radius=.2, location=(0, 0, .2)); a = bpy.context.object
bpy.ops.mesh.primitive_uv_sphere_add(radius=.05, location=(0, 0, .2) if how == "cavity" else (.25, 0, .05)); b = bpy.context.object
if how != "sound": b.data.flip_normals()
a.select_set(True); bpy.context.view_layer.objects.active = a; bpy.ops.object.join(); a.name = "ball"
""")
        got = []
        for k in ("sound", "flipped", "cavity"):
            m3d("run", d / "two_s.py", "--save", d / "two_s.blend", "--", k)
            got.append(any(f["check"] == "inside_out" for f in m3d("lint", d / "two_s.blend", "--spec", json_file("two_s.json", {"parts": {"ball": {"loose_islands": True}}}))[1]["findings"]))
        return got == [False, True, False], got
    test("lint: a small shell that is inside out beside a big sound one is found, a cavity is left alone", shells)

    def slack():  # a limit of its own for the one part that may hang clear
        run = lambda p: sorted(f["part"] for f in m3d("lint", d / "rails.blend", "--spec", json_file("slack.json", {"ground": False, "parts": p}))[1]["findings"] if f["check"] == "detached")
        m3d("run", d / "rails.py", "--save", d / "rails.blend", "--", -.00075)  # bars of a metre: 1 mm where nobody said otherwise
        near = [run(p) for p in ({"x": {"touches": ["y"]}, "y": {}}, {"x": {"touches": ["y"], "contact_mm": .5}, "y": {"touches": ["x"], "contact_mm": 4}}, {"x": {"touches": ["y"], "contact_mm": .5}, "y": {}})]
        if near != [[], ["x"], ["x"]]:
            return False, ("0.75 mm apart", near)
        m3d("run", d / "rails.py", "--save", d / "rails.blend", "--", -.003)
        return run({"x": {"touches": ["y"]}, "y": {}}) == ["x"] and run({"x": {"touches": ["y"], "contact_mm": 4}, "y": {}}) == [] and run({"x": {"touches": ["y"]}, "y": {"contact_mm": 4}}) == ["x"] and run({"x": {"touches": ["y"], "contact_mm": 4}, "y": {"touches": ["x"], "contact_mm": 4}}) == [] and run({"x": {"touches": ["y"], "contact_mm": 4}, "y": {"touches": ["x"]}}) == ["x"] and run({"x": {"touches": ["y"], "contact_mm": .5}, "y": {"touches": ["x"], "contact_mm": 4}}) == ["x"], ""
    test("lint: bars, one with a contact limit of its own", slack)

    def cut():
        (d / "cut.py").write_text("""import bpy, sys, numpy as np
def save(n, a):
    g = bpy.data.images.new("o", 400, 300, alpha=True); g.alpha_mode = "STRAIGHT"; g.pixels.foreach_set(np.repeat(a[::-1, :, None], 4, 2).astype(np.float32).ravel()); g.filepath_raw = sys.argv[-1] + "/" + n; g.file_format = "PNG"; g.save()
a = np.zeros((300, 400)); a[40:200, 100:300] = 1; save("cut_r.png", a)
a[40:200, 100:307] = 1; save("cut_m.png", a)
a[:] = 0; a[:140] = 1; save("cut_i.png", a)
for n, x in (("r", 100), ("m1", 110), ("m2", 150), ("m3", 105)):
    a[:] = 0; a[40:160, 40:x] = 1; save(f"hid_{n}.png", a)
a[:] = 0; a[:, 105:] = 1; save("hid_i.png", a)
a[:] = 1; a[40:160, 40:100] = 0; save("inv_i.png", a)
for n, x in (("one_r", 100), ("one_m", 101)):
    a[:] = 0; a[100:200, x:x + 100] = 1; save(n + ".png", a)
for n, x in (("strap_r", 100), ("strap_m", 110)):
    a[:] = 0; a[100:200, x:x + 10] = 1; a[210:230, 100:200] = 1; save(n + ".png", a)
""")
        m3d("run", d / "cut.py", "--", d)
        c, r = m3d("compare", "--ref", d / "cut_r.png", "--render", d / "cut_m.png", "--ignore", d / "cut_i.png", "--out", d / "cut")
        hid = [m3d("compare", "--ref", d / "hid_r.png", "--render", d / f"hid_{k}.png", "--ignore", d / "hid_i.png", "--out", d / "cut")[1]["outline"] for k in ("m1", "m2", "m3")]
        if "iou" in m3d("compare", "--ref", d / "hid_r.png", "--render", d / "hid_m2.png", "--ignore", d / "inv_i.png", "--out", d / "cut")[1]["outline"]:
            return False, "an inverted matte as ignore mask hides that the model is too big"
        wide = m3d("compare", "--ref", d / "hid_r.png", "--render", d / "hid_m3.png", "--out", d / "cut")[1]["worst"]
        strap = m3d("compare", "--ref", d / "strap_r.png", "--render", d / "strap_m.png", "--out", d / "cut")[1]["worst"]
        if sorted((w["model_is"], w["by_px"]) for w in strap) != [("too big", 10.0), ("too small", 10.0)]:
            return False, ("a strap of 10 px, 10 px to the side", strap)
        if [w["by_px"] for w in wide] != [5.0]:
            return False, ("a strip of 5 px", wide)
        if hid[0] != hid[1] or hid[0] != hid[2]:
            return False, ("what lies behind the mask changes the score", hid)
        one = m3d("compare", "--ref", d / "one_r.png", "--render", d / "one_m.png", "--out", d / "cut")[1]["outline"]["boundary_mean_pct"]
        if not .45 < one < .55:
            return False, ("a square of 100 px, one pixel to the side, is half a pixel off on average", one)
        px = r["outline"]["boundary_mean_pct"] * 60 / 100  # 60 of 320 edge pixels are 6 off on either outline
        return c == 0 and .9 < px < 1.4, (px, r)
    test("compare: the edge that an ignore mask cuts is not taken for an outline", cut)

    def moved():
        m3d("shots", model("penetration"), "--out", d / "low", "--cameras", d / "again/cameras.json", "--looks", "studio,parts", "--samples", 16, "--jitter", 2)
        m3d("shots", model("penetration"), "--out", d / "low2", "--cameras", d / "ref/cameras.json", "--looks", "studio", "--samples", 16, "--jitter", 3)
        m3d("shots", model("clean"), "--out", d / "refp", "--cameras", d / "ref/cameras.json", "--looks", "parts")
        at = lambda n, s="": d / n / f"az000{s}__studio.png"
        run = lambda n, o, *x: m3d("compare", "--ref", at("ref"), "--render", at(n), "--jitter", at(n, "_plus"), at(n, "_minus"), "--out", d / o, "--cameras", d / "ref/cameras.json", "--camera", "az000", *x)
        run("again", "cmp1")
        # the shade's own matte, cut from the parts picture of the true model
        rgb = json.loads((d / "refp/parts.json").read_text())["shade"]
        (d / "cut.py").write_text("import bpy,sys\nimport numpy as np\ni=bpy.data.images.load(sys.argv[-2]);i.colorspace_settings.name='Non-Color'\nw,h=i.size;a=np.array(i.pixels[:]).reshape(h,w,4)\n"
                                  f"m=(np.abs(a[...,:3]*255-np.array({rgb})).max(2)<3)\na[...,:3]=m[...,None];a[...,3]=1\no=bpy.data.images.new('o',w,h);o.colorspace_settings.name='Non-Color';o.pixels=a.ravel().tolist();o.filepath_raw=sys.argv[-1];o.file_format='PNG';o.save()\n")
        m3d("run", d / "cut.py", "--", d / "refp/az000__parts.png", d / "shade_matte.png")
        c, r = run("low", "cmp2", "--prev", d / "cmp1/report.json", "--part", f"shade={d / 'shade_matte.png'}", "--parts-render", d / "low/az000__parts.png")
        w = r["worst"][0]
        m3d("shots", model("clean"), "--out", d / "low3", "--cameras", d / "again/cameras.json", "--looks", "studio,parts", "--samples", 16, "--jitter", 2)
        pt = lambda n: ("--part", f"shade={d / 'shade_matte.png'}", "--parts-render", d / n / "az000__parts.png")
        run("low3", "cmp7", *pt("low3"))
        ch = [run(n, "cmp8", "--prev", d / "cmp7/report.json", *pt(n))[1]["change"].get("shade: iou", {}).get("verdict") for n in ("low", "low3")]
        (d / "bury.py").write_text("import bpy\no = bpy.data.objects['shade']\no.scale = (.001,) * 3\no.location = (0, 0, .01)\n")  # out of sight inside the foot
        m3d("run", d / "bury.py", "--open", model("clean"), "--save", d / "buried.blend")
        m3d("shots", d / "buried.blend", "--out", d / "low5", "--cameras", d / "again/cameras.json", "--looks", "studio,parts", "--samples", 16, "--jitter", 2)
        rb = run("low5", "cmp9", "--prev", d / "cmp7/report.json", *pt("low5"))[1]
        ch += [rb["change"].get("shade: iou", {}).get("verdict"), rb["parts"]["shade"].get("missing"), run("low3", "cmp10", "--prev", d / "cmp9/report.json", *pt("low3"))[1]["change"].get("shade: iou", {}).get("verdict")]
        if ch != ["worse", "no change beyond noise", "worse", "in the render", "better"]:
            return False, ("a part's own score has no verdict", ch)
        if not run("low2", "cmp3", "--prev", d / "cmp1/report.json")[1]["change"]["iou"]["verdict"].startswith("UNMEASURED"):
            return False, "other jitter cameras were accepted"
        shutil.copytree(d / "low", d / "low4", dirs_exist_ok=True)
        j = json.loads((d / "low4/cameras.json").read_text())
        for k in j["cameras"].values():
            k["pp"] = [k["size"][0] / 2 + .01, k["size"][1] / 2]
        for q in j["files"].values():
            q["camera"]["pp"] = [q["camera"]["size"][0] / 2 + .01, q["camera"]["size"][1] / 2]
        (d / "low4/cameras.json").write_text(json.dumps(j))
        if not run("low4", "cmp4", "--prev", d / "cmp1/report.json")[1]["change"]["iou"]["verdict"].startswith("UNMEASURED"):
            return False, "a slightly moved camera was accepted"
        c, r5 = run("again", "cmp5", "--part", f"shade={d / 'shade_matte.png'}", "--parts-render", d / "refp/az000__parts.png")  # a black and white mask with a full alpha channel
        if r5["parts"]["shade"].get("iou", 0) < .98:
            return False, r5["parts"]
        if run("again", "cmp11", "--part", f"shade={d / 'shade_matte.png'}", "--parts-render", d / "low4/az000__parts.png")[0] != 2:
            return False, "a parts picture from another camera was accepted"
        # the part's masks from a folder of their own, with something hidden; its turned views count, and must be the same turns
        m3d("shots", model("clean"), "--out", d / "low7", "--cameras", d / "low3/cameras.json", "--looks", "parts", "--hide", "pole")
        g = [run("low3", o, "--prev", d / f"{p}/report.json", *pt("low7"))[1] for o, p in (("cmp13", "cmp7"), ("cmp15", "cmp13"))]
        if len(g[0]["compared"]["parts"]["shade"]["jitter"]) != 2 or not all(x.get("iou", 0) > .9 for x in g[0]["compared"]["parts"]["shade"]["jitter"]) or g[1]["change"]["shade: iou"]["verdict"] != "no change beyond noise":
            return False, ("turned parts of another folder were not used", g[1]["change"], g[0]["compared"]["parts"])
        # the same model with something hidden is no better and no worse: only what that picture measured is struck out
        m3d("shots", model("clean"), "--out", d / "low9", "--cameras", d / "low3/cameras.json", "--looks", "studio,parts", "--samples", 16, "--hide", "shade")
        v = lambda r: {k: "hidden" in x["verdict"] for k, x in r["change"].items() if k in ("iou", "shade: iou")}
        if v(g[0]) != {"iou": False, "shade: iou": True} or v(run("low9", "cmp16", "--prev", d / "cmp7/report.json")[1]) != {"iou": True} or "hidden" in g[1]["change"]["shade: iou"]["verdict"]:
            return False, ("hiding something passed for a change of the model", g[0]["change"])
        shutil.copytree(d / "low3", d / "low10", dirs_exist_ok=True)
        j = json.loads((d / "low10/cameras.json").read_text())
        for q in j["files"].values():
            q["pose"] = "0123456789abcdef"
        (d / "low10/cameras.json").write_text(json.dumps(j))
        c, r10 = run("low10", "cmp17", "--prev", d / "cmp7/report.json", *pt("low10"))
        if not all("the pose changed" in x["verdict"] for x in r10["change"].values()) or any("pose" in x["verdict"] for x in g[0]["change"].values()):
            return False, ("another pose passed for a better form", r10)
        for n, k in (("low13", "az000_plus__studio.png"), ("low14", "az000_minus__parts.png"), ("low15", "az000_plus__studio.png")):  # one turned picture that does not say what it shows, or from where
            shutil.copytree(d / "low3", d / n, dirs_exist_ok=True)
            j = json.loads((d / n / "cameras.json").read_text())
            del j["files"][k]["camera" if n == "low15" else "pose"]
            (d / n / "cameras.json").write_text(json.dumps(j))
        v = lambda r: {k: r["change"][k]["verdict"][:10] for k in ("iou", "shade: iou")}
        r13 = [v(run(n, "cmp18", "--prev", d / "cmp7/report.json", *pt(n))[1]) for n in ("low13", "low14")] + [v(run("low3", "cmp19", "--prev", d / "cmp18/report.json", *pt("low3"))[1])]
        shutil.copytree(d / "low", d / "low17", dirs_exist_ok=True)  # the folder's camera was changed after this picture was taken
        j = json.loads((d / "low17/cameras.json").read_text())
        for k in j["cameras"].values():
            k.update({q: 2 * k[q] for q in ("f", "ortho_px_per_m") if k.get(q)})
        (d / "low17/cameras.json").write_text(json.dumps(j))
        q = [run(n, "cmp21", "--cameras", d / n / "cameras.json")[1] for n in ("low", "low17")]
        mm = [[x.get("by_mm") for x in r["worst"]] for r in q]
        if run("low", "cmp22", "--camera", "nope")[0] == 0:
            return False, "a camera that is not in the file"
        if not mm[0] or None in mm[0] or mm[0] != mm[1] or "camera_note" in q[0] or "camera_note" not in q[1]:
            return False, ("millimetres by a camera that did not take the picture", mm)
        j = json.loads((d / "low3/cameras.json").read_text())
        j["stage"][3] *= 9
        said = [m3d("shots", model("clean"), "--out", d / "low16", "--cameras", json_file("far.json", j), "--looks", k, "--samples", 1)[1].get("warnings", []) for k in ("studio", "parts")]
        if not any("lamps were set anew" in x for x in said[0]) or said[1]:
            return False, ("lamps moved in silence", said)
        if not v(run("low15", "cmp20", "--prev", d / "cmp7/report.json", *pt("low15"))[1])["iou"] == "UNMEASURED":
            return False, "a picture without its camera spoke for the model"
        if r13[0]["iou"] != "UNMEASURED" or r13[1] != {"iou": "no change ", "shade: iou": "UNMEASURED"} or r13[2] != r13[1]:
            return False, ("a picture without its record spoke for the model", r13)
        if len({json.loads((d / n / "cameras.json").read_text())["files"]["az000__studio.png"]["light"] for n in ("ref", "low3", "low9")}) != 1:
            return False, "the same light has two names"
        # a tall pole beside the lamp: with the cameras of the first run its lamps stay where they stood, with bare cameras they move
        (d / "tall.py").write_text("import bpy\nbpy.ops.mesh.primitive_cube_add(size=.01, location=(.2, .2, .5)); bpy.context.object.name = 'far'\n")
        m3d("run", d / "tall.py", "--open", model("clean"), "--save", d / "tall.blend")
        j = json.loads((d / "low3/cameras.json").read_text())
        s0 = j.pop("stage")
        json_file("bare.json", j)
        S = []
        for n, f in (("low11", d / "low3/cameras.json"), ("low12", d / "bare.json")):
            m3d("shots", d / "tall.blend", "--out", d / n, "--cameras", f, "--looks", "studio", "--samples", 4)
            S.append(json.loads((d / n / "cameras.json").read_text())["files"]["az000__studio.png"]["stage"])
        if max(abs(x - y) for x, y in zip(S[0], s0)) > 1e-4 or max(abs(x - y) for x, y in zip(S[1], s0)) < .05:
            return False, ("the lamps did not stay, or their move is not noted", s0, S)
        m3d("shots", model("clean"), "--out", d / "low8", "--cameras", d / "ref/cameras.json", "--looks", "studio,parts", "--samples", 4, "--jitter", 3)
        for x in (pt("low8"), ("--clay", d / "ref/az090__clay.png")):
            c, r9 = run("low3", "cmp14", *x)
            if c != 2 or "another camera" not in r9.get("error", ""):
                return False, ("a look from another camera was accepted", x, r9)
        # a studio picture made again beside an older model's parts picture
        shutil.copytree(d / "low3", d / "low6", dirs_exist_ok=True)
        m3d("shots", d / "buried.blend", "--out", d / "low6", "--cameras", d / "again/cameras.json", "--looks", "studio", "--samples", 4, "--jitter", 2)
        c, r8 = run("low6", "cmp12", *pt("low6"))
        if c != 2 or "different models" not in r8.get("error", ""):
            return False, ("the parts of an older model spoke for the new one", r8)
        c, r6 = m3d("matte", "--check", d / "shade_matte.png", d / "ref/az000__studio.png", "--overlay", d / "ov.jpg")
        c, r7 = m3d("compare", "--ref", at("ref"), "--render", at("again"), "--regions", json_file("broken.json", {"shade": "x"}), "--out", d / "cmp6")
        if not .01 < r6["coverage"] < .3 or c != 2 or r7.get("ok") is not False:
            return False, (r6, c, r7)
        return r["outline"]["iou"] < .98 and r["extent_off_px"]["top"] > 5 and abs(w.get("by_mm", 0) - 30) < 15 and r["change"]["iou"]["verdict"] == "worse" and r["parts"]["shade"]["iou"] < .8, r
    test("compare: a shade 30 mm too low is found, sized and called worse", moved, feeds=True)

    def cropped():
        cam = json.loads((d / "ref/cameras.json").read_text())["cameras"]["el25"]
        P = []
        for i, p in enumerate([(.08, 0, .02), (-.08, 0, .02), (0, -.08, .02), (0, 0, .41), (.07, 0, .32), (-.07, 0, .32), (0, -.07, .32), (.03, 0, .41)]):
            X = [sum(cam["R"][k][j] * p[j] for j in range(3)) + cam["t"][k] for k in range(3)]
            P.append({"name": str(i), "xyz": p, "px": [cam["f"] * X[0] / X[2] + 240 + 300, cam["f"] * X[1] / X[2] + 240 + 100]})  # this picture is the part of a larger one that starts at -300, -100
        c, r = m3d("camera", "points", d / "ref/el25__studio.png", "--points", json_file("crop.json", P), "--crop-of", "480,480,-300,-100", "--click-px", .3, "--out", d / "crop_cam.json")
        q = json.loads((d / "crop_cam.json").read_text())["cameras"]["ref"]
        return c == 0 and q["pp"] == [540, 340] and abs(q["f"] / cam["f"] - 1) < .03 and r["rms_px"] < .5, r

    def cropped_lens():
        cam = json.loads((d / "ref/cameras.json").read_text())["cameras"]["el25"]
        # the same picture, taken as the middle third of a photo three times its size
        c, r = m3d("camera", "points", d / "ref/el25__studio.png", "--points", d / "pts.json", "--crop-of", "1440,1440,480,480", "--click-px", .3, "--out", d / "crop3.json")
        lo, hi = r["mm35_that_fit"]
        true = cam["f"] * math.hypot(36, 24) / math.hypot(1440, 1440)
        return c == 0 and lo - .5 <= true <= hi + .5, (true, r)
    test("camera: a crop's lens is told by the whole photo", cropped_lens)

    def lines():
        cam = json.loads((d / "ref/cameras.json").read_text())["cameras"]["el25"]

        def px(p):
            X = [sum(cam["R"][i][j] * p[j] for j in range(3)) + cam["t"][i] for i in range(3)]
            return [cam["f"] * X[0] / X[2] + 240, cam["f"] * X[1] / X[2] + 240]
        s = .2
        L = {"x": [[px((-s, y, z)), px((s, y, z))] for y in (-s, s) for z in (0, s)], "y": [[px((x, -s, z)), px((x, s, z))] for x in (-s, s) for z in (0, s)], "z": [[px((x, y, 0)), px((x, y, s))] for x in (-s, s) for y in (-s, s)]}
        (d / "lines.json").write_text(json.dumps(L))
        c, r = m3d("camera", "lines", d / "ref/el25__studio.png", "--lines", d / "lines.json")
        return c == 0 and abs(r["f_px"] / cam["f"] - 1) < .02, (cam["f"], r)
    test("camera: focal length from parallel lines", lines)

    def circles():
        cam = json.loads((d / "ref/cameras.json").read_text())["cameras"]["el25"]
        C = []
        for n, r, z in (("foot", .08, .02), ("rim", .07, .32), ("top", .03, .41)):
            P = []
            for k in range(9):
                p = (r * math.cos(k * .7), r * math.sin(k * .7), z)
                X = [sum(cam["R"][i][j] * p[j] for j in range(3)) + cam["t"][i] for i in range(3)]
                P.append([cam["f"] * X[0] / X[2] + 240 + .2 * (-1) ** k, cam["f"] * X[1] / X[2] + 240])
            C.append({"name": n, "r": r if n == "foot" else None, "z": z if n == "foot" else None, "px": P})
        (d / "circ.json").write_text(json.dumps({"circles": C}))
        c, r = m3d("camera", "circles", d / "ref/el25__studio.png", "--circles", d / "circ.json", "--click-px", .3)
        q = {x["name"]: x for x in r["circles"]}
        for deg in (0, 100, 200):  # the same thing from three sides: equal rings, another place of the handle
            g = math.radians(deg)
            R = [[w[0] * math.cos(g) + w[1] * math.sin(g), -w[0] * math.sin(g) + w[1] * math.cos(g), w[2]] for w in cam["R"]]
            X = [sum(R[i][j] * (.11, 0, .2)[j] for j in range(3)) + cam["t"][i] for i in range(3)]
            m = [{"name": "handle", "at": [.11, 0, .2], "px": [cam["f"] * X[0] / X[2] + 240, cam["f"] * X[1] / X[2] + 240]}]
            c3, r3 = m3d("camera", "circles", d / "ref/el25__studio.png", "--circles", json_file("turned.json", {"circles": C, "marks": m}), "--click-px", .3, "--out", d / "turned_cam.json", "--overlay", d / "turned.png")
            R3 = json.loads((d / "turned_cam.json").read_text())["cameras"]["ref"]["R"]
            if c3 or max(abs(x - y) for u, v in zip(R, R3) for x, y in zip(u, v)) > .03 or r3.get("marks_off_px", 99) > 3:
                return False, ("the turn of the picture", deg, R, R3, r3)
        return c == 0 and abs(q["rim"]["r"] - .07) < .001 and abs(q["rim"]["z"] - .32) < .01 and abs(q["top"]["r"] - .03) < .001, r
    test("camera: finds the sizes and heights of round parts from one known circle", circles)

    def stem():  # what is known is the width of the neck, and the height is zero at the other end
        cam = json.loads((d / "ref/cameras.json").read_text())["cameras"]["el25"]
        C = []
        for n, r, z in (("neck", .012, .41), ("belly", .05, .2), ("foot", .08, 0)):
            P = []
            for k in range(9):
                p = (r * math.cos(k * .7), r * math.sin(k * .7), z)
                X = [sum(cam["R"][i][j] * p[j] for j in range(3)) + cam["t"][i] for i in range(3)]
                P.append([cam["f"] * X[0] / X[2] + 240, cam["f"] * X[1] / X[2] + 240])
            C.append({"name": n, "r": r if n == "neck" else None, "z": 0 if n == "foot" else None, "px": P})
        c, r = m3d("camera", "circles", d / "ref/el25__studio.png", "--circles", json_file("stem.json", {"circles": C}), "--click-px", .3)
        q = {x["name"]: x for x in r["circles"]}
        if c or abs(q["neck"]["z"] - .41) > .02 or abs(q["foot"]["r"] - .08) > .004:
            return False, r
        C = []
        for n, r, z in (("rim", .15, 0), ("neck", .05, .2)):  # a lamp overhead, its camera 35 degrees below
            el, P = math.radians(-35), []
            for k in range(9):
                p = (r * math.cos(k * .7), r * math.sin(k * .7), z)
                P.append([600 * p[0] / (w := p[1] * math.cos(el) - p[2] * math.sin(el) + 1) + 240, 600 * (-p[1] * math.sin(el) - p[2] * math.cos(el)) / w + 240])
            C.append({"name": n, "r": r if n == "rim" else None, "z": 0 if n == "rim" else None, "px": P})
        r = m3d("camera", "circles", d / "ref/el25__studio.png", "--circles", json_file("below.json", {"circles": C}), "--click-px", .3, "--from-below")[1]
        return abs(r["elevation_deg"] + 35) < 1 and abs(r["circles"][1]["z"] - .2) < .005, r
    test("camera: a known neck and a foot on the ground give the height", stem)

    def matte():
        c, r = m3d("sheet", "x=" + str(d / "ref/el25__studio.png"), "--out", d / "flat.png", "--cell", 480)
        c, r = m3d("matte", d / "flat.png", "--out", d / "m.png", "--box", "100,40,420,470")
        c2, r2 = m3d("matte", d / "ref/el25__studio.png", "--out", d / "m2.png")
        c3, r3 = m3d("matte", d / "flat.png", "--polygons", json_file("poly.json", [[[100, 100], [199, 100], [199, 149], [100, 149]]]), "--out", d / "m3.png")
        c4, r4 = m3d("sheet", d / "flat.png", "--ruler", "--crop", "100,40,420,470", "--mark", "150,120", "--out", d / "ru.png")
        if c3 or c4 or r3["method"] != "polygons" or not (d / "ru.png").is_file() or r4["area"] != [100, 40, 420, 470]:
            return False, (r3, r4)
        return c == 0 and c2 == 0 and r2["method"] == "image alpha" and abs(r["coverage"] - r2["coverage"]) < .03, (r, r2)
    test("matte: cuts a plain background and reads alpha", matte)

    def mute():
        V = [{"camera": "az000", "matte": "ref/az000__studio.png"}]
        got = [m3d("search", d / "lamp.py", "--task", json_file("mute.json", {"params": {"base": [.07, .09, .08]}, "cameras": "ref/cameras.json", "views": V + x}), "--out", d / "mute", "--grid", 2) for x in
               ([], [{"camera": "el25", "mate": "ref/el25__studio.png", "held_out": True}], [{"camera": "el25"}], [{**V[0], "held_out": True}])]
        return [c for c, _ in got] == [0, 2, 2, 2] and "matte or points" in got[1][1]["error"] and "held out at once" in got[3][1]["error"], got
    test("search: a view without a matte or points is refused, and so is a judge that taught", mute)

    def covered():
        (d / "blot.py").write_text("import bpy,sys\nimport numpy as np\ni=bpy.data.images.load(sys.argv[-3]);i.colorspace_settings.name='Non-Color'\nw,h=i.size;a=np.array(i.pixels[:]).reshape(h,w,4);g=np.zeros((h,w,4));g[...,3]=1\n"
                                   "a[h//3:h//2,:w//3]=1;g[h//3-4:h//2+4,:w//3+4]=1\nfor x,p in ((a,sys.argv[-2]),(g,sys.argv[-1])):\n    o=bpy.data.images.new('o',w,h,alpha=True);o.colorspace_settings.name='Non-Color';o.pixels=x.ravel().tolist();o.filepath_raw=p;o.file_format='PNG';o.save()\n")
        m3d("run", d / "blot.py", "--", d / "ref/az000__studio.png", d / "cloaked.png", d / "cloak.png")
        out = []
        for n, v in (("plain", {"matte": "ref/az000__studio.png", "ignore": "cloak.png"}), ("cloaked", {"matte": "cloaked.png", "ignore": "cloak.png"})):
            T = {"params": {"base": [.07, .09, .08]}, "cameras": "ref/cameras.json", "views": [{"camera": "az000", **v}]}
            out.append(m3d("search", d / "lamp.py", "--task", json_file(f"t_{n}.json", T), "--out", d / f"f_{n}", "--grid", 3)[1])
        a_, b_ = (q["best"]["misfit"] for q in out)
        return abs(a_ - b_) < 1e-4, (a_, b_)
    test("search: what the ignore mask covers changes nothing", covered)

    def beside():
        (d / "dist.py").write_text(f"""import numpy as np
s = open({str(HERE / 'bl/search.py')!r}, encoding='utf-8').read()
exec(s[s.index('def distance'):s.index('class View')])
m = np.zeros((40, 60), bool); m[:, :30] = True
care = np.ones_like(m); care[:, 20:40] = False
D = distance(m, care)
assert D[20, 19] == 21 and D[20, 40] == 21, (D[20, 19], D[20, 40])  # the edge under the mask is not known, so it is not near
assert distance(m, np.ones_like(m))[20, 29] == 1
""")
        c, r = m3d("run", d / "dist.py")
        return c == 0, r.get("error")
    test("search: an edge under the ignore mask does not count as near", beside)

    def unseen():
        (d / "two.py").write_text(LAMP.replace("__DEFECT__", "clean").replace('shade=.07):', 'shade=.07, depth=0.):')
                                  + "\ndef penalty(base, depth): return max(0, .079 - base) * 10\n")
        T = {"params": {"base": [.05, .12, .09], "depth": [-.01, .01, 0]}, "cameras": "ref/cameras.json", "views": [{"camera": "az000", "matte": "ref/az000__studio.png"}]}
        (d / "task2.json").write_text(json.dumps(T))
        import os
        c, r = m3d("search", d / "two.py", "--task", d / "task2.json", "--out", d / "fit2", "--optimise", 160)
        return c == 0 and "depth" in r.get("undetermined", {}) and "base" not in r["undetermined"], r.get("undetermined", r)
    test("search: says which size one view cannot fix", unseen)

    def bake():
        c, r = m3d("bake", model("clean"), d / "baked.blend", "--size", 256)
        c2, r2 = m3d("export", d / "baked.blend", d / "lamp.glb")
        c3, r3 = m3d("export", model("clean"), d / "lost.glb")
        c4, r4 = m3d("lint", d / "lamp.glb", "--spec", d / "spec.json")
        if [f for f in r4["findings"] if f["check"] in ("albedo", "metallic")]:
            return False, r4["findings"]
        (d / "rusty.py").write_text("import bpy\nm = next(s.material for o in bpy.data.objects for s in o.material_slots if s.material)\nt = m.node_tree\nt.links.new(t.nodes.new('ShaderNodeTexNoise').outputs[0], next(n for n in t.nodes if n.type == 'BSDF_PRINCIPLED').inputs['Metallic'])\n")
        m3d("run", d / "rusty.py", "--open", model("clean"), "--save", d / "rusty.blend")
        c5, r5 = m3d("bake", d / "rusty.blend", d / "rusty_b.blend", "--size", 128, "--maps", "color,roughness,normal")
        if c5 == 0 or not any("add metallic to --maps" in p for p in r5["problems"]):
            return False, ("a map that was not asked for went missing in silence", r5)
        (d / "cable.py").write_text("import bpy\nc = bpy.data.curves.new('cable', 'CURVE'); c.dimensions = '3D'; c.bevel_depth = .003; s = c.splines.new('POLY'); s.points.add(1); s.points[1].co = (.1, 0, .1, 1)\n"
                                    "m = bpy.data.materials.new('rubber'); m.use_nodes = True; t = m.node_tree; t.links.new(t.nodes.new('ShaderNodeTexNoise').outputs[0], next(n for n in t.nodes if n.type == 'BSDF_PRINCIPLED').inputs['Roughness']); c.materials.append(m)\n"
                                    "o = bpy.data.objects.new('cable', c); bpy.context.scene.collection.objects.link(o)\n"
                                    "c = c.copy(); c.materials.clear(); m = bpy.data.materials.new('neon'); m.use_nodes = True; t = m.node_tree; t.links.new(t.nodes.new('ShaderNodeEmission').outputs[0], next(n for n in t.nodes if n.type == 'OUTPUT_MATERIAL').inputs[0]); c.materials.append(m)\n"
                                    "o = bpy.data.objects.new('tube', c); bpy.context.scene.collection.objects.link(o)\n")
        m3d("run", d / "cable.py", "--open", model("clean"), "--save", d / "cable.blend")
        got = [m3d("bake", d / "cable.blend", d / "cable_b.blend", "--size", 64, "--samples", 1, *x) for x in (("--objects", "cable"), ("--objects", "base,cable"), ())]
        if [x[0] for x in got] != [2, 2, 0] or not all("convert it to a mesh" in x[1]["error"] for x in got[:2]) or "convert" not in got[2][1]["skipped"].get("cable", "") or "mixes shaders" not in got[2][1]["skipped"].get("tube", ""):
            return False, ("a cable that was never baked", got)
        return c == 0 and c2 == 0 and c3 == 1 and any("bake" in p for p in r3["problems"]), (r.get("error"), r2.get("problems"), r3.get("problems"))
    test("bake and export: baked maps survive, procedural ones are reported lost", bake)

    def edited():
        (d / "nop.py").write_text("pass\n")
        shutil.copy(model("clean"), d / "sa.blend")
        A = {"size_m": {"z": .4}, "budget": {"triangles": 9000}, "parts": {"base": {"touches": ["pole"]}, "pole": {"hard": True}, "shade": {"closed": False, "intersects": ["pole"], "uv_shared": True}}, "allow": [{"check": "faceting", "part": "base", "why": "x"}]}

        def go(x, edit=None):
            if edit:
                j = json.loads((d / "sb.spec.json").read_text())
                edit(j)
                json_file("sb.spec.json", j)
            json_file("sa.spec.json", x)
            c, r = m3d("run", d / "nop.py", "--open", d / "sa.blend", "--save", d / "sb.blend")
            j = json.loads((d / "sb.spec.json").read_text())
            return {k: v for k, v in j.items() if k != "carried"}, r.get("spec_edits_kept", "")

        def by_hand(j):
            j["budget"] = {"triangles": 500}
            j["parts"]["base"].update(touches=[], contact_mm=2)
            del j["parts"]["shade"]["uv_shared"]
            j["parts"]["shade"]["intersects"].append("base")
            j["parts"]["knob"] = {"floating": True}
            j["allow"].append({"check": "ground", "part": "knob", "why": "hangs"})
        one, w1 = go(A)
        B = json.loads(json.dumps(A))
        B["size_m"]["z"] = .5
        del B["parts"]["pole"]
        two, w2 = go(B, by_hand)
        want = {"size_m": {"z": .5}, "budget": {"triangles": 500}, "parts": {"base": {"touches": [], "contact_mm": 2}, "shade": {"closed": False, "intersects": ["pole", "base"]}, "knob": {"floating": True}}, "allow": [*A["allow"], {"check": "ground", "part": "knob", "why": "hangs"}]}
        three, w3 = go(B)
        B["budget"]["triangles"], B["parts"]["shade"]["intersects"] = 7000, ["pole", "wire"]
        four, w4 = go(B)
        five, w5 = go(B)
        want4 = json.loads(json.dumps(want))
        want4["parts"]["shade"]["intersects"] = ["pole", "wire", "base"]
        # what was taken out stays out though the model drops it for a while; a limit set by hand stays so though the model comes to it for a while
        del B["parts"]["shade"]["uv_shared"]
        B["budget"]["triangles"] = 500
        go(B)
        B["parts"]["shade"]["uv_shared"], B["budget"]["triangles"] = True, 9000
        six, w6 = go(B)
        del B["parts"]["base"]
        seven, w7 = go(B)
        # one permission to cut in is taken out by hand while the model asks for another: only the other is given
        B["parts"]["shade"]["intersects"] = ["pole", "wire", "rim"]
        eight, w8 = go(B, lambda j: j["parts"]["shade"].update(intersects=["wire", "base"]))
        nine, w9 = go(B)
        if not eight["parts"]["shade"]["intersects"] == nine["parts"]["shade"]["intersects"] == ["wire", "rim", "base"]:
            return False, ("a permission came back", eight, w8, nine, w9)
        B["parts"]["shade"]["intersects"] = ["pole", "wire", "rim", "new"]
        ten, w10 = go(B, lambda j: j["parts"]["shade"].update(intersects=[]))
        if ten["parts"]["shade"].get("intersects") != ["new"]:
            return False, ("an emptied list", ten, w10)
        B["parts"]["shade"]["intersects"] = ["pole", "wire", "rim"]
        ok = [six == want4, seven["parts"].get("base") == {"touches": [], "contact_mm": 2} and "parts / base" in w7, one == A and not w1, two == want and not w2, three == want and not w3, four == want4 and "budget" in w4 and "intersects" not in w4, five == want4 and not w5]
        return all(ok), (ok, two, w2, four, w4, w5, six, w6, seven, w7)
    test("spec: what somebody wrote by hand stays when a model is made again, and what the model gave up goes", edited)

    def lace():
        (d / "lace.py").write_text("""import bpy, sys
bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.mesh.primitive_cube_add(size=.1, location=(0, 0, .05)); o = bpy.context.object; o.name = "lace"
bpy.ops.object.mode_set(mode="EDIT"); bpy.ops.mesh.select_all(action="SELECT"); bpy.ops.uv.smart_project(island_margin=.02); bpy.ops.object.mode_set(mode="OBJECT")
for i, how in enumerate(sys.argv[-1].split("-")):
    m = bpy.data.materials.new(how); m.use_nodes = True; t = m.node_tree; b = next(n for n in t.nodes if n.type == "BSDF_PRINCIPLED")
    b.inputs["Coat Roughness"].default_value = .1 + .5 * i; b.inputs["Subsurface Scale"].default_value = .01 + .1 * i
    n = t.nodes.new("ShaderNodeTexNoise"); n.inputs["Scale"].default_value = 4; g = t.nodes.new("ShaderNodeMath"); g.operation = "GREATER_THAN"; g.inputs[1].default_value = .5
    t.links.new(n.outputs[0], g.inputs[0]); t.links.new(n.outputs[1], b.inputs["Base Color"])
    if how != "solid": t.links.new((g if how == "cut" else n).outputs[0], b.inputs["Alpha"])
    o.data.materials.append(m)
for p in o.data.polygons: p.material_index = p.index % 2
""")
        got = {}
        for k in ("cut-cut", "cut-solid", "solid-cut", "clear-solid", "cut-clear"):
            m3d("run", d / "lace.py", "--save", d / "lace.blend", "--", k)
            c, r = m3d("bake", d / "lace.blend", d / "laceb.blend", "--size", 128)
            c2, r2 = m3d("export", d / "laceb.blend", d / "lace.glb")
            b = (d / "lace.glb").read_bytes()
            got[k] = (c, [m.get("alphaMode") for m in json.loads(b[20:20 + int.from_bytes(b[12:16], "little")])["materials"]])
        return got == {"cut-cut": (0, ["MASK"]), "cut-solid": (0, ["MASK"]), "solid-cut": (0, ["MASK"]), "clear-solid": (0, ["BLEND"]), "cut-clear": (1, ["BLEND"])}, got
    test("bake: what is cut out stays cut out, and settings of layers that are off do not matter", lace)

    def sculpt():
        (d / "sc.py").write_text("""import bpy
def ball(n, seg, bump):
    bpy.ops.mesh.primitive_uv_sphere_add(segments=seg, ring_count=seg // 2, radius=.05); o = bpy.context.object; o.name = n
    for v in o.data.vertices: v.co *= 1 + bump * __import__('math').sin(v.co.z * 600)
    o.data.shade_smooth(); return o
low = ball('low', 32, 0); m = bpy.data.materials.new('paint'); m.use_nodes = True
next(k for k in m.node_tree.nodes if k.type == 'BSDF_PRINCIPLED').inputs['Base Color'].default_value = (.1, .2, .7, 1); low.data.materials.append(m)
m2 = m.copy(); m2.name = 'gilt'; low.data.materials.append(m2)
for p in low.data.polygons: p.material_index = int(p.center.z > 0)
ball('high', 256, .01)
""")
        m3d("run", d / "sc.py", "--save", d / "sc.blend")
        c, r = m3d("bake", d / "sc.blend", d / "scb.blend", "--objects", "low", "--high", "high", "--maps", "normal", "--size", 512)
        (d / "sk.py").write_text("import bpy,sys\nbpy.ops.wm.open_mainfile(filepath=sys.argv[-1])\no=bpy.data.objects['low']\nassert len(o.material_slots)==2 and all(p.material_index==int(p.center.z>0) for p in o.data.polygons)\nfor s in o.material_slots:\n    b=next(k for k in s.material.node_tree.nodes if k.type=='BSDF_PRINCIPLED')\n    assert b.inputs['Normal'].is_linked and abs(b.inputs['Base Color'].default_value[2]-.7)<1e-3\n")
        c2, r2 = m3d("run", d / "sk.py", "--", d / "scb.blend")
        (d / "half.py").write_text("import bpy, bmesh\nm = bpy.data.objects['high'].data; b = bmesh.new(); b.from_mesh(m); bmesh.ops.delete(b, geom=[v for v in b.verts if v.co.z < -.01], context='VERTS'); b.to_mesh(m)\n")
        m3d("run", d / "half.py", "--open", d / "sc.blend", "--save", d / "sch.blend")  # a sculpt that does not reach everywhere
        c3, r3 = m3d("bake", d / "sch.blend", d / "schb.blend", "--objects", "low", "--high", "high", "--maps", "normal", "--size", 256)
        (d / "strip.py").write_text("import bpy, bmesh\nbpy.ops.wm.read_factory_settings(use_empty=True)\nbpy.ops.mesh.primitive_plane_add(size=.2); o = bpy.context.object; o.name = 'low'\nbpy.ops.mesh.primitive_grid_add(x_subdivisions=100, y_subdivisions=9, size=.2); h = bpy.context.object; h.name = 'high'; h.hide_render = True\n"
                                    "import sys\na, b = map(float, sys.argv[-1].split('_')); m = h.data; e = bmesh.new(); e.from_mesh(m); bmesh.ops.delete(e, geom=[f for f in e.faces if a < f.calc_center_median().x + .1 < b and (a != .05 or abs(f.calc_center_median().y) < .011)], context='FACES'); e.to_mesh(m)\n")
        (d / "mixed.py").write_text("""import bpy, sys
m = bpy.data.materials.new('layers'); m.use_nodes = True; t = m.node_tree
b = next(n for n in t.nodes if n.type == 'BSDF_PRINCIPLED'); o = next(n for n in t.nodes if n.type == 'OUTPUT_MATERIAL'); x = t.nodes.new('ShaderNodeMixShader')
t.links.new(b.outputs[0], x.inputs[1]); t.links.new(t.nodes.new('ShaderNodeBsdfGlossy').outputs[0], x.inputs[2]); t.links.new(x.outputs[0], o.inputs[0])
k = bpy.data.objects[sys.argv[-1]].data; k.materials.clear(); k.materials.append(m)
""")
        (d / "mixed2.py").write_text("import bpy,sys\nbpy.ops.wm.open_mainfile(filepath=sys.argv[-1])\nassert [m.name for m in bpy.data.objects['low'].data.materials] == ['layers']\n")
        mix = {}
        for k in ("low", "high"):
            m3d("run", d / "mixed.py", "--open", d / "sc.blend", "--save", d / "mx.blend", "--", k)
            mix[k] = m3d("bake", d / "mx.blend", d / f"mx_{k}.blend", "--objects", "low", "--high", "high", "--maps", "normal", "--size", 256)
        c4, r4 = m3d("run", d / "mixed2.py", "--", d / "mx_low.blend")
        if mix["low"][0] != 1 or c4 or not any("relief was not put on ['layers']" in p for p in mix["low"][1].get("problems", [])) or mix["high"][0] or m3d("run", d / "sk.py", "--", d / "mx_high.blend")[0]:
            return False, ("a mixed shader under or over the bake", mix, r4)
        (d / "rich.py").write_text("""import bpy
bpy.data.objects['low'].data.materials.clear()
m = bpy.data.materials.new('marble'); m.use_nodes = True; t = m.node_tree; b = next(n for n in t.nodes if n.type == 'BSDF_PRINCIPLED')
t.links.new(t.nodes.new('ShaderNodeTexNoise').outputs[1], b.inputs['Base Color']); b.inputs['Metallic'].default_value = 1; bpy.data.objects['high'].data.materials.append(m)
""")
        (d / "rich2.py").write_text("import bpy,sys\nbpy.ops.wm.open_mainfile(filepath=sys.argv[-1])\nb=next(n for n in bpy.data.objects['low'].active_material.node_tree.nodes if n.type=='BSDF_PRINCIPLED')\nassert b.inputs['Normal'].is_linked and not b.inputs['Base Color'].is_linked and b.inputs['Metallic'].default_value==0\n")
        m3d("run", d / "rich.py", "--open", d / "sc.blend", "--save", d / "rich.blend")
        c5, r5 = m3d("bake", d / "rich.blend", d / "richb.blend", "--objects", "low", "--high", "high", "--maps", "normal", "--size", 256)
        if c5 or m3d("run", d / "rich2.py", "--", d / "richb.blend")[0]:
            return False, ("a bake of the shape alone brought the sculpt's material along", r5)
        gap = {}
        for k, s in (("0_.02", "edge"), (".1_.104", "crack"), ("1_2", "none"), (".05_.06", "patch")):
            m3d("run", d / "strip.py", "--save", d / "st.blend", "--", k)
            cs, rs = m3d("bake", d / "st.blend", d / "stb.blend", "--objects", "low", "--high", "high", "--maps", "normal", "--size", 256)
            gap[s] = (cs, rs["baked"]["low"]["stats"]["normal"]["missed"] if "baked" in rs else rs)
        at = rs["baked"]["low"]["stats"]["normal"].get("missed_near") or [9, 9, 9]
        if not (gap["patch"][0] == 1 and gap["patch"][1] < .01 and abs(at[0] + .045) < .004 and abs(at[1]) < .01):
            return False, ("a small patch without sculpt", gap, at)
        if not (gap["edge"][0] == 1 and .08 < gap["edge"][1] < .12 and gap["crack"][0] == 1 and .012 < gap["crack"][1] < .03 and gap["none"] == (0, 0)):
            return False, ("a strip without sculpt", gap)
        if r["baked"]["low"]["stats"]["normal"]["missed"] > .005 or c3 != 1 or not any("met nothing" in p for p in r3["problems"]) or not .25 < r3["baked"]["low"]["stats"]["normal"]["missed"] < .55:
            return False, ("holes in the relief", r["baked"], r3)
        return c == c2 == 0 and r["baked"]["low"]["stats"]["normal"]["spread"] > .02, (r, r2.get("error"))
    test("bake: a bare sculpt gives its relief and the low model keeps its paint", sculpt)

    def project():
        (d / "views.json").write_text(json.dumps([{"camera": "el25", "image": "ref/el25__studio.png"}]))
        c, r = m3d("project", model("clean"), d / "proj.blend", "--views", d / "views.json", "--cameras", d / "ref/cameras.json", "--object", "shade", "--size", 512)
        m = r["median_colour_linear"]
        c2, r2 = m3d("lint", d / "proj.blend", "--spec", d / "spec.json")
        # shown unlit, the paint must come out in the colour it was measured in
        m3d("shots", d / "proj.blend", "--out", d / "pf", "--cameras", d / "ref/cameras.json", "--looks", "flat")
        c3, r3 = m3d("compare", "--ref", d / "ref/el25__studio.png", "--render", d / "pf/el25__flat.png", "--regions", json_file("shade.json", {"shade": [190, 90, 290, 170]}), "--out", d / "pc")
        c4, r4 = m3d("project", model("clean"), d / "proj5.blend", "--views", json_file("views5.json", [{"camera": "el25", "image": "ref/el25__studio.png"}, {"camera": "az000", "image": "ref/az000__studio.png", "held_out": True}]), "--cameras", d / "ref/cameras.json", "--object", "shade", "--size", 512, "--strength", .5)
        if abs(r4["mean_opacity"] / r["mean_opacity"] - .5) > .02 or "note" not in r4["views"]["az000"]:
            return False, r4
        off = max(map(abs, r3["regions"]["shade"]["Lab_model_minus_reference"]))
        return c == 0 and .1 < r["painted"] < .9 and m[2] > m[0] and off < 4, (off, r, r2.get("error"))
    test("project: paints the visible side in the picture's colour", project)

    def stacked():
        (d / "stack.py").write_text("import bpy\nfor l in bpy.data.objects['shade'].data.uv_layers.active.data: l.uv.x = min(l.uv.x, 1 - l.uv.x)\n")
        m3d("run", d / "stack.py", "--open", model("clean"), "--save", d / "stack.blend")
        W = [m3d("project", m, d / "stack2.blend", "--views", d / "views.json", "--cameras", d / "ref/cameras.json", "--object", "shade", "--size", 512)[1]["warnings"] for m in (model("clean"), d / "stack.blend")]
        return not W[0] and len(W[1]) == 1, W
    test("project: says when mirrored islands would share the photo", stacked)

    def cloth():
        (d / "cl.py").write_text("""import bpy, sys, numpy as np
bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.mesh.primitive_grid_add(x_subdivisions=12, y_subdivisions=12, size=1, location=(.5, .5, .5), calc_uvs=True)
o = bpy.context.object; o.name = "flag"; bpy.ops.object.transform_apply(); o.data.shade_smooth()
g = bpy.data.images.new("print", 256, 256); y, x = np.mgrid[:256, :256] / 255.
g.pixels.foreach_set(np.stack([x, y, 0 * x + .2, 0 * x + 1], 2).astype(np.float32).ravel()); g.pack()
m = bpy.data.materials.new("print"); m.use_nodes = True; t = m.node_tree; n = t.nodes.new("ShaderNodeTexImage"); n.image = g
t.links.new(n.outputs[0], next(k for k in t.nodes if k.type == "BSDF_PRINCIPLED").inputs["Base Color"]); o.data.materials.append(m)
s = o.modifiers.new("thickness", "SOLIDIFY"); s.thickness = .01
""")
        (d / "cl2.py").write_text("""import bpy, sys, numpy as np
bpy.ops.wm.open_mainfile(filepath=sys.argv[-1])
o = bpy.data.objects["flag"]; me = o.data; g = next(n for n in me.materials[0].node_tree.nodes if n.type == "TEX_IMAGE" and "color" in n.image.name).image
w, h = g.size; P = np.array(g.pixels[:]).reshape(h, w, 4); assert len(me.uv_layers) == 1
e = [np.abs(P[int(u[1] * h), int(u[0] * w), :2] - [f.center.x, f.center.y]).max() for f in me.polygons if abs(f.normal.z) > .9 for u in [np.mean([me.uv_layers[0].uv[l].vector for l in f.loop_indices], 0)]]
assert len(e) == 2 * 144 or len(e) == 2 * 121, len(e)
assert max(e) < .03, max(e)
""")
        m3d("run", d / "cl.py", "--save", d / "cl.blend")
        c, r = m3d("bake", d / "cl.blend", d / "clb.blend", "--size", 512)
        c2, r2 = m3d("run", d / "cl2.py", "--", d / "clb.blend")
        (d / "cl3.py").write_text("import bpy\no = bpy.data.objects['flag'].copy(); o.name = 'sculpt'; o.data = o.data.copy(); o.modifiers.clear(); bpy.context.scene.collection.objects.link(o)\n")
        m3d("run", d / "cl3.py", "--open", d / "cl.blend", "--save", d / "cls.blend")
        if "scramble" not in str(m3d("bake", d / "cls.blend", d / "clsb.blend", "--objects", "flag", "--high", "sculpt", "--maps", "normal", "--size", 256)[1].get("error")):
            return False, "normals baked onto a print whose map was replaced"
        (d / "cl4.py").write_text("import bpy\no = bpy.data.objects['flag']; b = bpy.data.objects['sculpt']\nbpy.context.view_layer.objects.active = o; bpy.ops.object.modifier_apply(modifier='thickness')\no.data.uv_layers.new(name='m3d_thick')\n")  # as `project` leaves thick cloth
        m3d("run", d / "cl4.py", "--open", d / "cls.blend", "--save", d / "clt.blend")
        if "scramble" not in str(m3d("bake", d / "clt.blend", d / "cltb.blend", "--objects", "flag", "--high", "sculpt", "--maps", "normal", "--size", 256)[1].get("error")):
            return False, "normals baked onto a print whose map was replaced earlier"
        c3, r3 = m3d("export", d / "clb.blend", d / "cl.glb")
        bad = [f["check"] for f in m3d("lint", d / "cl.glb")[1].get("findings", [{"check": "lint"}]) if f["check"] in ("lint", "uv_collapsed", "uv_overlap")]
        (d / "cl3.py").write_text("import bpy,sys,numpy as np\nP=[]\nfor p in sys.argv[-2:]:\n    g=bpy.data.images.load(p);P.append(np.array(g.pixels[:]))\nassert P[0].std()>.1 and np.abs(P[0]-P[1]).mean()<.01,(P[0].std(),np.abs(P[0]-P[1]).mean())\n")
        top = json_file("cltop.json", {"cameras": {"top": {"size": [400, 400], "f": 700, "R": [[1, 0, 0], [0, -1, 0], [0, 0, -1]], "t": [-.5, .5, 2.5]}}})
        m3d("shots", d / "cl.blend", "--out", d / "cla", "--cameras", top, "--looks", "flat")
        c4, r4 = m3d("project", d / "cl.blend", d / "clp.blend", "--views", json_file("clv.json", [{"camera": "top", "image": "cla/top__flat.png"}]), "--cameras", top, "--object", "flag", "--size", 256, "--strength", 0)
        m3d("shots", d / "clp.blend", "--out", d / "clb", "--cameras", top, "--looks", "flat")
        c5, r5 = m3d("run", d / "cl3.py", "--", d / "cla/top__flat.png", d / "clb/top__flat.png")
        if c4 or c5:
            return False, (r4.get("error"), r5.get("error"))
        return c == c2 == c3 == 0 and not bad, (r.get("error"), r.get("skipped"), r2.get("error"), r3.get("problems"), bad)
    test("bake, project: a print on thick cloth stays where it was, and inside and rim get room", cloth)

    def alone():
        V = json_file("al.json", [{"camera": "az000", "image": "s/az000__studio.png"}])
        c0, r0 = m3d("shots", model("clean"), "--out", d / "s", "--turntable", 1, "--size", 400, "--samples", 4, "--looks", "studio")
        c, r = m3d("project", model("clean"), d / "al.blend", "--views", V, "--cameras", d / "s/cameras.json", "--object", "pole", "--size", 256)
        (d / "al.py").write_text("import bpy,sys\nbpy.ops.wm.open_mainfile(filepath=sys.argv[-1])\nn={k:sum(x.type=='TEX_IMAGE' for x in bpy.data.objects[k].active_material.node_tree.nodes) for k in ('base','pole')}\nassert n=={'base':0,'pole':2},n\n")
        c2, r2 = m3d("run", d / "al.py", "--", d / "al.blend")
        (d / "al2.py").write_text("import bpy,sys\ng=bpy.data.images.new('o',400,400,alpha=True)\ng.pixels=([1.]*1600)*200+([0.,0.,0.,1.]*400)*200\ng.filepath_raw=sys.argv[-1];g.file_format='PNG';g.save()\n")
        m3d("run", d / "al2.py", "--", d / "al.png")
        c3, r3 = m3d("project", model("clean"), d / "al3.blend", "--views", json_file("al3.json", [{"camera": "az000", "image": "s/az000__studio.png", "ignore": "al.png"}]), "--cameras", d / "s/cameras.json", "--object", "pole", "--size", 256)
        (d / "al4.py").write_text("import bpy,sys\ng=bpy.data.images.new('o',400,400,alpha=True)\ng.pixels=([1.]*1600)*200+([0.,0.,0.,1.]*400)*7+([1.]*1600)*193\ng.filepath_raw=sys.argv[-1];g.file_format='PNG';g.save()\n")
        m3d("run", d / "al4.py", "--", d / "al4.png")
        c4, r4 = m3d("project", model("clean"), d / "al4.blend", "--views", json_file("al4.json", [{"camera": "az000", "image": "s/az000__studio.png", "ignore": "al4.png"}]), "--cameras", d / "s/cameras.json", "--object", "pole", "--size", 256)
        (d / "spare.py").write_text("""import bpy, sys
m = bpy.data.objects['pole'].active_material = bpy.data.objects['pole'].active_material.copy(); t = m.node_tree
old = next(n for n in t.nodes if n.type == 'BSDF_PRINCIPLED'); o = next(n for n in t.nodes if n.type == 'OUTPUT_MATERIAL')
new = t.nodes.new('ShaderNodeBsdfPrincipled' if sys.argv[-1] == 'spare' else 'ShaderNodeBsdfDiffuse'); t.links.new(new.outputs[0], o.inputs[0]); new.name = 'shown'; old.name = 'spare'
""")
        (d / "spare2.py").write_text("import bpy,sys\nbpy.ops.wm.open_mainfile(filepath=sys.argv[-1])\nn=bpy.data.objects['pole'].active_material.node_tree.nodes\nassert n['shown'].inputs['Base Color'].is_linked and not n['spare'].inputs['Base Color'].is_linked\n")
        two = []
        for k in ("spare", "none"):
            m3d("run", d / "spare.py", "--open", model("clean"), "--save", d / "spare.blend", "--", k)
            two.append(m3d("project", d / "spare.blend", d / f"spare_{k}.blend", "--views", V, "--cameras", d / "s/cameras.json", "--object", "pole", "--size", 256))
        c6, r6 = m3d("run", d / "spare2.py", "--", d / "spare_spare.blend")
        if two[0][0] or c6 or two[1][0] == 0 or "cannot show" not in two[1][1].get("error", ""):
            return False, ("paint on a shader that nobody sees", two, r6)
        (d / "badge.py").write_text("""import bpy, bmesh, sys
o = bpy.data.objects['pole']; m = o.data; b = bmesh.new(); b.from_mesh(m)
f = min((f for f in b.faces if abs(f.normal.z) < .1), key=lambda f: f.normal.y); n = f.normal.copy()
c = f.calc_center_median(); g = f
for s in (1, -1):  # a band of 30 mm out of one narrow strip: a tenth of a percent of the sides
    bmesh.ops.bisect_plane(b, geom=[g, *g.edges, *g.verts], plane_co=(0, 0, c.z + .015 * s), plane_no=(0, 0, 1))
    g = min(b.faces, key=lambda f: (f.calc_center_median() - c).length if abs(f.normal.dot(n)) > .999 and abs(f.calc_center_median().x - c.x) < 1e-4 else 9)
g.material_index = 1; b.to_mesh(m)
k = bpy.data.materials.new('badge'); k.use_nodes = True; t = k.node_tree
if sys.argv[-1] == 'mixed': t.links.new(t.nodes.new('ShaderNodeBsdfDiffuse').outputs[0], next(n for n in t.nodes if n.type == 'OUTPUT_MATERIAL').inputs[0])
m.materials.append(k)
""")
        two = []
        for k in ("plain", "mixed"):
            m3d("run", d / "badge.py", "--open", model("clean"), "--save", d / "badge.blend", "--", k)
            two.append(m3d("project", d / "badge.blend", d / f"badge_{k}.blend", "--views", V, "--cameras", d / "s/cameras.json", "--object", "pole", "--size", 1024))
        if two[0][0] or two[0][1].get("materials_changed") != 2 or two[1][0] == 0 or "badge" not in two[1][1].get("error", ""):
            return False, ("a small second material went unpainted", two)
        (d / "tile.py").write_text("import bpy\nfor l in bpy.data.objects['pole'].data.uv_layers.active.data: l.uv.x += 3\n")
        m3d("run", d / "tile.py", "--open", model("clean"), "--save", d / "tile.blend")
        c5, r5 = m3d("project", d / "tile.blend", d / "tile2.blend", "--views", V, "--cameras", d / "s/cameras.json", "--object", "pole", "--size", 256)
        (d / "tile3.py").write_text("import bpy\nm=bpy.data.objects['pole'].data\nfor i in m.polygons[3].loop_indices: m.uv_layers.active.data[i].uv.x += 1\n")
        m3d("run", d / "tile3.py", "--open", model("clean"), "--save", d / "tile3.blend")
        for r7 in (m3d("project", d / "tile3.blend", d / "tile4.blend", "--views", V, "--cameras", d / "s/cameras.json", "--object", "pole", "--size", 256), m3d("bake", d / "tile3.blend", d / "tile4.blend", "--objects", "pole", "--size", 64)):
            if r7[0] == 0 or "faces reach outside the 0..1 square" not in r7[1].get("error", ""):
                return False, ("one face outside the square", r7)
        (d / "uv2.py").write_text("import bpy\nm=bpy.data.objects['pole'].data\na=m.uv_layers[0].name\nm.uv_layers.new(name='packed')\nfor l in m.uv_layers[a].data: l.uv.x*=4\nm.uv_layers['packed'].active_render=True\n")
        (d / "uv3.py").write_text("import bpy,sys\nbpy.ops.wm.open_mainfile(filepath=sys.argv[-1])\nassert [l.name for l in bpy.data.objects['pole'].data.uv_layers]==['packed']\n")
        m3d("run", d / "uv2.py", "--open", model("clean"), "--save", d / "uv2.blend")
        c8, r8 = m3d("bake", d / "uv2.blend", d / "uv3.blend", "--objects", "pole", "--size", 64)
        if c8 == 2 or m3d("run", d / "uv3.py", "--", d / "uv3.blend")[0]:
            return False, ("a map that no picture uses stayed first", r8)
        if c4 == 0 or not any("lost to its soft edge" in x for x in r4.get("warnings", [r4.get("error", "")])) or r.get("warnings") or c5 == 0 or "0..1 square" not in r5.get("error", ""):
            return False, ("nothing to paint", r4, r5)
        return c == c2 == 0 and 0 < r3.get("painted", 9) < .75 * r["painted"], (r.get("error"), r2.get("error"), r.get("painted"), r3.get("painted", r3))
    test("project: paints one object, not those that share its material, and nothing under an ignore mask", alone)

    def holes():
        (d / "ho.py").write_text("""import bpy
bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.mesh.primitive_cube_add(size=.2, location=(0, 0, .1)); bpy.context.object.name = "box"
bpy.ops.mesh.primitive_plane_add(size=.2, location=(0, -.12, .1), rotation=(1.5707963, 0, 0)); o = bpy.context.object; o.name = "card"
g = bpy.data.images.new("a", 64, 64, alpha=True); g.pixels = ([.2, .1, .1, 1.] * 32 + [.2, .1, .1, 0.] * 32) * 64; g.pack()
m = bpy.data.materials.new("card"); m.use_nodes = True; t = m.node_tree; n = t.nodes.new("ShaderNodeTexImage"); n.image = g
b = next(k for k in t.nodes if k.type == "BSDF_PRINCIPLED"); t.links.new(n.outputs[0], b.inputs["Base Color"]); t.links.new(n.outputs[1], b.inputs["Alpha"]); o.data.materials.append(m)
""")
        (d / "ho2.py").write_text("import bpy,sys,json,numpy as np\nfrom pathlib import Path\np=Path(sys.argv[-1]);g=bpy.data.images.load(str(p/'az000__parts.png'));g.colorspace_settings.name='Non-Color'\nP=np.round(np.array(g.pixels[:]).reshape(-1,4)[:,:3]*255)\nn={k:int((np.abs(P-v).max(1)<2).sum()) for k,v in json.load(open(p/'parts.json')).items()}\nassert .4<n['card']/(n['card']+n['box'])<.6,n\n")
        m3d("run", d / "ho.py", "--save", d / "ho.blend")
        c, r = m3d("shots", d / "ho.blend", "--out", d / "ho", "--turntable", 1, "--size", 300, "--looks", "parts")
        c2, r2 = m3d("run", d / "ho2.py", "--", d / "ho")
        ask = lambda f: m3d("pick", d / "ho.blend", "--cameras", f, "--camera", "az000", "--at", "110,150", "--at", "190,150", "--at", "3,3")[1]["points"]
        p = ask(d / "ho/cameras.json"), ask(json_file("ho_bare.json", {"cameras": json.loads((d / "ho/cameras.json").read_text())["cameras"]}))
        if [q.get("object") for q in p[0]] != ["card", "box", None] or not all("xyz" in q for q in p[0][:2]) or [q["hit"] for q in p[1]] != ["ambiguous", "ambiguous", None] or any("xyz" in q for q in p[1]):
            return False, ("pick and holes", p)
        j = json.loads((d / "ho/cameras.json").read_text())
        j["cameras"]["az000"]["pp"] = [x - s for x, s in zip(j["cameras"]["az000"].get("pp") or [x / 2 for x in j["cameras"]["az000"]["size"]], (80, 0))]
        m3d("shots", d / "ho.blend", "--out", d / "ho", "--cameras", json_file("ho_moved.json", {"cameras": j["cameras"]}), "--looks", "studio", "--samples", 1)
        q = m3d("pick", d / "ho.blend", "--cameras", d / "ho/cameras.json", "--camera", "az000", "--at", "110,150")[1]
        if q["points"][0].get("hit") != "ambiguous" or not any("another camera" in x for x in q.get("warnings", [])):
            return False, ("an older parts picture spoke for a camera that moved", q)
        j = json.loads((d / "ho/cameras.json").read_text())
        j["files"]["az000__studio.png"]["sha256"] = "0"
        q = m3d("pick", d / "ho.blend", "--cameras", json_file("ho_old.json", j), "--camera", "az000", "--at", "110,150")[1]
        if not any("az000__studio.png" in x and "another file" in x for x in q.get("warnings", [])):
            return False, ("an older picture was not named", q)
        (d / "row.py").write_text("""import bpy
bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.mesh.primitive_cube_add(size=.1); o = bpy.context.object; o.name = "row"; m = o.modifiers.new("a", "ARRAY"); m.count = 3; m.relative_offset_displace = (1.5, 0, 0)
bpy.ops.mesh.primitive_cube_add(size=.1, location=(0, 0, .3)); o = bpy.context.object; o.name = "ball"; o.modifiers.new("s", "SUBSURF").levels = 2
m = bpy.data.meshes.new("e"); o = bpy.data.objects.new("grown", m); bpy.context.scene.collection.objects.link(o); o.location = (0, 0, -.3)
g = bpy.data.node_groups.new("grow", "GeometryNodeTree"); g.interface.new_socket("Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
c = g.nodes.new("GeometryNodeMeshCube"); c.inputs["Size"].default_value = (.1, .1, .1); z = g.nodes.new("NodeGroupOutput"); g.links.new(c.outputs["Mesh"], z.inputs[0]); o.modifiers.new("n", "NODES").node_group = g
""")
        m3d("run", d / "row.py", "--save", d / "row.blend")
        json_file("row.json", {"cameras": {"f": {"size": [400, 400], "ortho_px_per_m": 400, "R": [[1, 0, 0], [0, 0, -1], [0, 1, 0]], "t": [0, 0, 2]}}})
        q = m3d("pick", d / "row.blend", "--cameras", d / "row.json", "--camera", "f", "--at", "260,200", "--at", "205,82", "--at", "200,320")[1].get("points", [])
        if [(x.get("object"), x.get("vertex") is None) for x in q] != [("row", True), ("ball", False), ("grown", True)]:
            return False, ("vertices that a modifier made", q)
        return c == c2 == 0, (r.get("error"), r2.get("error"))
    test("shots: the holes of a hair card are holes in `parts` too", holes)

    def hidden():
        (d / "hid.py").write_text("import bpy,sys\nbpy.ops.wm.open_mainfile(filepath=sys.argv[-1])\nbpy.ops.mesh.primitive_cube_add(size=3)\nbpy.context.object.name='helper'\nbpy.context.object.hide_render=True\n")
        m3d("run", d / "hid.py", "--save", d / "hid.blend", "--", model("clean"))
        bad = {}
        (d / "cu.py").write_text("""import bpy
bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.mesh.primitive_cube_add(size=1); p = bpy.context.object; p.name = "plate"; p.scale = (.04, .04, .002); bpy.ops.object.transform_apply(scale=True)
bpy.ops.mesh.primitive_cylinder_add(vertices=64, radius=.002, depth=.02); c = bpy.context.object; c.name = "cutter"; c.hide_render = True; c.hide_set(True)
m = p.modifiers.new("hole", "BOOLEAN"); m.object = c
import sys
if sys.argv[-1] == "keys":  # another part with shape keys must not cost this one its hole
    bpy.ops.mesh.primitive_cube_add(size=.01, location=(.1, 0, 0)); k = bpy.context.object; k.name = "lid"; k.shape_key_add(name="Basis"); k.shape_key_add(name="blink").data[0].co.z += .002
""")
        (d / "cu2.py").write_text("""import bpy
dg = bpy.context.evaluated_depsgraph_get(); L = [o for o in bpy.context.scene.objects if o.type == "MESH"]
assert "cutter" not in [o.name for o in L] and len(L) < 3, [o.name for o in L]
hit, *_ = bpy.context.scene.ray_cast(dg, (.0003, .0002, 1), (0, 0, -1)); rim, *_ = bpy.context.scene.ray_cast(dg, (.0103, .0002, 1), (0, 0, -1))
assert rim and not hit, "the hole was filled"
""")
        m3d("run", d / "cu.py", "--save", d / "cu.blend")
        m3d("run", d / "cu.py", "--save", d / "cuk.blend", "--", "keys")
        for f, e in (("cu", "obj"), ("cu", "stl"), ("cu", "fbx"), ("cu", "glb"), ("cuk", "fbx"), ("cuk", "glb")):
            c, r = m3d("export", d / f"{f}.blend", d / f"{f}.{e}")
            c2, r2 = m3d("run", d / "cu2.py", "--open", d / f"{f}.{e}")
            if c or c2:
                bad[f"hole {f} {e}"] = (r.get("problems"), r2.get("error"))
        for e in ("obj", "stl", "fbx"):
            c, r = m3d("export", d / "hid.blend", d / f"hid.{e}")
            if [p for p in r.get("problems", [1]) if p == 1 or "bounds" in p or "area" in p]:
                bad[e] = r
        c, r = m3d("export", model("clean"), d / "mm.stl")
        size = [f for f in m3d("lint", d / "mm.stl", "--spec", json_file("mm.json", {"size_m": SPEC["size_m"]}))[1].get("findings", [{"check": "size"}]) if f["check"] == "size"]
        return not bad and c == 0 and not size, (bad, r.get("problems"), size)
    test("export: what is hidden from renders stays out of every format", hidden)

    def turned():  # the eight ways a camera may lay a picture down, read inside Blender
        (d / "tn.py").write_text("""import sys
from PIL import Image
im = Image.new("RGB", (140, 90), (30, 60, 200)); im.paste((250, 40, 40), (0, 0, 140, 30)); im.paste((40, 220, 40), (0, 0, 40, 60)); im.save(sys.argv[1] + "/tn0.png")
T = Image.Transpose
for k, t in {2: T.FLIP_LEFT_RIGHT, 3: T.ROTATE_180, 4: T.FLIP_TOP_BOTTOM, 5: T.TRANSPOSE, 6: T.ROTATE_90, 7: T.TRANSVERSE, 8: T.ROTATE_270}.items():
    e = Image.Exif(); e[274] = k; im.transpose(t).save(f"{sys.argv[1]}/tn{k}.jpg", exif=e, quality=98, subsampling=0)
    im.transpose(t).save(f"{sys.argv[1]}/tn{k}.png", exif=e); im.transpose(t).convert("RGBA").save(f"{sys.argv[1]}/tn{k}a.png", exif=e)
""")
        (d / "tnb.py").write_text(f"import sys\nsys.path.insert(0, {str(HERE / 'bl')!r})\nfrom common import *\nb = read_png(sys.argv[-1] + '/tn0.png')[..., :3]\nfor k in range(2, 9):\n  for e in ('.jpg', '.png', 'a.png'):\n    x = read_png(f'{{sys.argv[-1]}}/tn{{k}}{{e}}')[..., :3]\n    assert x.shape == b.shape and abs(x - b).mean() < .02, (k, e)\n")
        host = f"import sys\nsys.path.insert(0, {str(HERE / 'host')!r})\nfrom util import *\nb = imread(sys.argv[1] + '/tn0.png')[..., :3].astype(int)\nfor k in range(2, 9):\n  for e in ('.jpg', '.png', 'a.png'):\n    x = imread(f'{{sys.argv[1]}}/tn{{k}}{{e}}')[..., :3]\n    assert x.shape == b.shape and abs(x - b).mean() < 5, (k, e)\n"
        import m3d as M
        q = subprocess.run(M.python_for("pillow") + [str(d / "tn.py"), str(d)], capture_output=True, text=True)
        c, r = m3d("run", d / "tnb.py", "--", d)
        q2 = subprocess.run(M.python_for("numpy opencv-python-headless") + ["-c", host, str(d)], capture_output=True, text=True)
        return q.returncode == 0 and c == 0 and q2.returncode == 0, (q.stderr[-300:], q2.stderr[-300:], r)
    test("pictures: all eight ways up are read alike inside Blender and outside", turned)

    def colours():  # a phone's wide colours: no tool may read them as sRGB
        (d / "p3.py").write_text("""import io, struct, sys
import numpy as np
from PIL import Image, ImageCms
d = sys.argv[1]; b = bytearray(ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes())
T = {bytes(b[k:k + 4]): struct.unpack(">I", b[k + 4:k + 8])[0] for k in range(132, 132 + 12 * struct.unpack(">I", b[128:132])[0], 12)}
for k, v in {b"rXYZ": (.5151, .2412, -.0011), b"gXYZ": (.2920, .6922, .0419), b"bXYZ": (.1571, .0666, .7841)}.items():
    b[T[k] + 8:T[k] + 20] = struct.pack(">3i", *(round(65536 * x) for x in v))
p3 = bytes(b)
px = tuple(round(255 * x) for x in (.78, .58, .49)); im = Image.new("RGB", (64, 48), px); e = Image.Exif(); e[274] = 6; e.get_ifd(0x8769)[41989] = 26; e[0x8769] = 0  # a TIFF is written without the lens data unless this is set
im.save(d + "/p3.jpg", exif=e, icc_profile=bytes(b), quality=98); im.save(d + "/p3.png", icc_profile=bytes(b)); im.save(d + "/p3.tif", exif=e, icc_profile=bytes(b)); im.save(d + "/p3.webp", exif=e, icc_profile=bytes(b), lossless=True); im.save(d + "/plain.tif"); im.resize((640, 480)).save(d + "/big.jpg", exif=e, icc_profile=bytes(b), quality=98); z = im.convert("RGBA"); z.putalpha(40); z.save(d + "/p3a.webp", icc_profile=bytes(b), lossless=True); im.save(d + "/srgb.png", icc_profile=ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes())
e = Image.Exif(); e.get_ifd(0x8769)[0xA005] = {1: "R03"}; im.save(d + "/adobe.jpg", exif=e, quality=98)
b = bytearray(ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()); b[T[b"rTRC"]:T[b"rTRC"] + 12] = b"curv" + bytes(8)  # light itself, with sRGB's primaries
Image.new("RGB", (64, 48), (128,) * 3).save(d + "/lin.png", icc_profile=bytes(b))
b[T[b"rTRC"]:T[b"rTRC"] + 14] = b"curv" + bytes(7) + b"\\1\\2\\x33"; im.save(d + "/g22.png", icc_profile=bytes(b))  # gamma 2.2 is near enough
def tag(k, b): return k + bytes(4) + b
G = [(b"desc", tag(b"desc", struct.pack(">I", 5) + b"dot2\\0" + bytes(78))), (b"wtpt", tag(b"XYZ ", struct.pack(">3i", 63190, 65536, 54061))), (b"kTRC", tag(b"curv", struct.pack(">IH", 1, 461) + bytes(2)))]
o, I, D = 132 + 12 * len(G), b"", b""
for k, v in G: v += bytes(-len(v) % 4); I += k + struct.pack(">2I", o + len(D), len(v)); D += v
g = struct.pack(">I", o + len(D)) + bytes(4) + struct.pack(">I", 0x2400000) + b"mntrGRAYXYZ " + bytes(12) + b"acsp" + bytes(28) + struct.pack(">3i", 63190, 65536, 54061) + bytes(48) + struct.pack(">I", len(G)) + I + D
Image.new("L", (64, 48), 128).save(d + "/grey.png", icc_profile=g); Image.new("LA", (64, 48), (128, 255)).save(d + "/greya.png", icc_profile=g)  # a scan in gamma 1.8
im.convert("RGBA").save(d + "/shot.png", icc_profile=p3); z.save(d + "/clear.png", icc_profile=p3); im.convert("P").save(d + "/pal.png"); Image.new("I;16", (64, 48), 30000).save(d + "/deep.png")
import zlib
s = open(d + "/tagless.png", "wb+"); im.save(s, "PNG"); s.seek(0); s = s.read()
for n, k, v in (("gama", b"gAMA", struct.pack(">I", 100000)), ("cicp", b"cICP", bytes((12, 13, 0, 1))), ("cicp1", b"cICP", bytes((1, 13, 0, 1))), ("hdr", b"cICP", bytes((9, 16, 0, 1)))):
    open(f"{d}/{n}.png", "wb").write(s[:33] + struct.pack(">I", len(v)) + k + v + struct.pack(">I", zlib.crc32(k + v)) + s[33:])
""")
        import m3d as M
        q = subprocess.run(M.python_for("numpy pillow") + [str(d / "p3.py"), str(d)], capture_output=True, text=True)
        if q.returncode:
            return False, q.stderr[-500:]
        got = {}
        for n, o in (("p3.jpg", "p3_s.jpg"), ("p3.jpg", "p3_t.png"), ("lin.png", "lin_s.png"), ("g22.png", "g22_s.png"), ("cicp1.png", "cicp1_s.png"), ("gama.png", "gama_s.png"), ("cicp.png", "cicp_s.png"), ("hdr.png", "no.png"), ("p3.tif", "p3_tif.png"), ("p3.webp", "p3_webp.jpg"), ("plain.tif", "plain_s.png"), ("p3a.webp", "p3a_s.png"), ("grey.png", "grey_s.png"), ("greya.png", "greya_s.jpg"), ("shot.png", "shot_s.jpg"), ("clear.png", "clear_s.jpg"), ("pal.png", "pal_s.jpg"), ("deep.png", "deep_s.png"), ("p3.png", "p3_s.png"), ("srgb.png", "srgb_s.png"), ("adobe.jpg", "adobe_s.jpg")):
            c, r = m3d("camera", "srgb", d / n, "--out", d / o)
            got[n] = (c, r.get("was", r))
        m3d("camera", "srgb", d / "big.jpg", "--out", d / "big_s.jpg", "--max-side", 320)
        (d / "p3b.py").write_text(f'''import sys, json
sys.path.insert(0, {str(HERE / 'bl')!r})
from common import *
d = sys.argv[-1]
lin = lambda x: np.where(x <= .04045, x / 12.92, ((x + .055) / 1.055) ** 2.4)
for n in ("p3_t.png", "p3_s.jpg", "p3_tif.png", "p3_webp.jpg"): assert read_photo(d + "/" + n).shape[:2] == (64, 48), n
assert read_photo(d + "/big_s.jpg").shape[:2] == (320, 240) and abs(read_photo(d + "/p3a_s.png")[..., 3].mean() - 40 / 255) < .01
for n, want in (("p3_s.jpg", (.632, .284, .191)), ("p3_t.png", (.632, .284, .191)), ("lin_s.png", (.502,) * 3), ("p3_tif.png", (.632, .284, .191)), ("p3_webp.jpg", (.632, .284, .191)), ("cicp_s.png", (.632, .284, .191)), ("plain_s.png", (.571, .296, .205)), ("big_s.jpg", (.632, .284, .191)), ("gama_s.png", (.780, .580, .490)), ("grey_s.png", (.289,) * 3), ("greya_s.jpg", (.289,) * 3), ("shot_s.jpg", (.632, .284, .191)), ("pal_s.jpg", (.571, .296, .205)), ("p3_s.png", (.632, .284, .191)), ("srgb_s.png", (.571, .296, .205)), ("adobe_s.jpg", (.690, .302, .204))):
    v = lin(read_photo(f"{{d}}/{{n}}")[..., :3].mean((0, 1)).astype(float)); assert abs(v - want).max() < .012, (n, v.round(3).tolist())
for n in ("p3.jpg", "p3.png", "adobe.jpg", "lin.png", "gama.png", "cicp.png", "p3.tif", "plain.tif", "p3.webp"):
    try: read_photo(f"{{d}}/{{n}}")
    except SystemExit: continue
    raise AssertionError(n)
''')
        c, r = m3d("run", d / "p3b.py", "--", d)
        c2, r2 = m3d("compare", "--ref", d / "p3.png", "--render", d / "srgb.png", "--out", d / "cp3")
        e = m3d("camera", "exif", d / "p3_s.jpg")[1], m3d("camera", "exif", d / "p3.jpg")[1], m3d("camera", "exif", d / "p3_t.png")[1], *(m3d("camera", "exif", d / n)[1] for n in ("p3_tif.png", "p3_webp.jpg", "big_s.jpg"))
        if [got[k][0] for k in ("grey.png", "greya.png", "shot.png", "pal.png", "clear.png", "deep.png")] != [0, 0, 0, 0, 2, 2] or "transparent" not in got["clear.png"][1]["error"] or "8 bits" not in got["deep.png"][1]["error"]:
            return False, ("grey, opaque, palette, transparent, deep", {k: got[k] for k in ("grey.png", "greya.png", "shot.png", "pal.png", "clear.png", "deep.png")})
        if [got[k][0] for k in ("gama.png", "cicp.png", "hdr.png", "p3.tif")] != [0, 0, 2, 0] or [x.get("mm35") for x in e[3:]] != [26] * 3 or got["plain.tif"][1] != "sRGB already" or [got[k][1] for k in ("g22.png", "cicp1.png")] != ["sRGB already"] * 2 or e[2]["mm35"] != 26 or e[2]["size"] != [48, 64]:
            return False, (got, e)
        return c == 0 and c2 == 2 and "sRGB" in r2["error"] and got["srgb.png"][1] == "sRGB already" and got["adobe.jpg"][1].startswith("Adobe") and e[0]["mm35"] == 26 and e[0]["size"] == [48, 64] and "colour_warning" in e[1] and "colour_warning" not in e[0], (r, r2, got, e)
    test("pictures: wide colours are refused, and converted on request", colours)

    def lens():  # a camera that writes only the lens and its sensor's density: 85 mm on a sensor 22.3 mm wide
        (d / "lens.py").write_text("""import sys
from PIL import Image
im = Image.new("RGB", (1500, 1000)); e = Image.Exif(); s = e.get_ifd(0x8769)
s.update({37386: 85.0, 41486: 6000 / 22.3 * 25.4, 41488: 2, 40962: 6000, 40963: 4000})
im.save(sys.argv[1], exif=e)
""")
        import m3d as M
        q = subprocess.run(M.python_for("numpy scipy opencv-python-headless pillow") + [str(d / "lens.py"), str(d / "lens.jpg")], capture_output=True, text=True)
        if q.returncode:
            return False, q.stderr[-500:]
        c, r = m3d("camera", "exif", d / "lens.jpg")
        return c == 0 and abs(r["f_px"] / (85 / 22.3 * 1500) - 1) < .001 and r["mm35"] > 130, r
    test("camera: the focal length is read from a camera that gives no 35 mm figure", lens)

    def licence():
        ours = ["CharacterCreator5", "Character_Creator 4", "CC 5 base", "cc-4", "i-clone 8", "iClone", "Reallusion", "CC5.1", "CC4.4 base", "iclone8 rig"]
        fine = [("kit", "CC-BY-4.0"), ("hat", "CC BY 4.0"), ("cc 4.0 rocks", "CC0-1.0"), ("tree", "MIT, Acme Inc-owned"), ("2nd hat", "MIT"), ("rock I clone often", "MIT"), ("cc-by 3.0 moss", "CC-BY-3.0")]
        c6, r6 = m3d("licences", json_file("lic5.json", [{"name": n, "licence": "own work"} for n in ours] + [{"name": n, "licence": l, "credit": "x"} for n, l in fine] + [{"name": "nc", "licence": "CC BY NC 4.0"}, {"name": "sa", "licence": "CC BY-SA 4.0"}, {"name": "depth", "source": "MoGe-2", "licence": "MIT"}, {"name": "ras", "source": "nvdiffrast", "licence": "NVIDIA Source Code License"}, {"name": "res", "licence": "research use only"}, {"name": "hid", "licence": "own work", "covers": ["rig from CC5"]}]))
        if sorted({f["name"] for f in r6["findings"] if f["severity"] == "FAIL"}) != sorted([*ours, "nc", "sa", "hid", "depth", "ras", "res"]):
            return False, r6
        (d / "lic.json").write_text(json.dumps([{"name": "base", "licence": "CC0-1.0"}, {"name": "skin", "licence": "CC-BY-NC-4.0", "credit": "x"}]))
        c, r = m3d("licences", d / "lic.json")
        photo = {"name": "photo", "licence": "permission of the sitter"}
        names = [m3d("licences", json_file("lic8.json", [{"name": n, "licence": "CC0"}]))[1]["verdict"] for n in ("DECA head", "pixel3dmm", "mica flakes", "decal sheet")]
        if names != ["FAIL", "FAIL", "WARN", "PASS"]:
            return False, names
        if [m3d("licences", json_file("lic6.json", [{**photo, **x}]))[1]["verdict"] for x in ({}, {"read": "me, today"}, {"read": "me, today", "licence": "CC-BY-NC-4.0"})] != ["WARN", "PASS", "FAIL"]:
            return False, "a WARN is not lifted by read, or a ban is"
        full = ["Creative Commons Attribution-NoDerivatives 4.0 International", "CC BY-NoDerivs 3.0", "Attribution-NoDerivative Works", "Attribution-NonCommercial 4.0 International"]
        if [m3d("licences", json_file("lic7.json", [{**photo, "credit": "x", "read": "me, today", "licence": l}]))[1]["verdict"] for l in full] != ["FAIL"] * 4:
            return False, "a licence title written out in full is misread"
        if m3d("licences", json_file("lic9.json", [{"name": "TRELLIS 2 mesh", "licence": "MIT"}, {"name": "Arc-Face", "licence": "MIT", "grant": "x"}]))[1]["verdict"] != "WARN" or m3d("licences", json_file("lic10.json", [{"name": "Arc-Face", "licence": "MIT"}]))[1]["verdict"] != "FAIL":
            return False, "a known trap in another spelling passed"
        nv = {"name": "nvdiffrast", "licence": "Nvidia Source Code License (1-Way Commercial)", "read": "me, today"}
        if [m3d("licences", json_file("lic11.json", [{**nv, **x}]))[1]["verdict"] for x in ({}, {"grant": "agreement 12, 2026-01-05"})] != ["FAIL", "PASS"]:
            return False, "a review cleared a licence that forbids commercial use"
        mo = [m3d("licences", json_file("lic12.json", [{"name": n, "licence": "MIT"}]))[1]["verdict"] for n in ("MoGe-2 vitl", "MoGe", "BiRefNet", "BiRefNet-V2", "nvdiffrec (renderutils)")]
        if mo != ["FAIL", "WARN", "PASS", "WARN", "FAIL"]:
            return False, mo
        if m3d("licences", json_file("lic8.json", [{"name": "kit", "read": "me", "licence": "Creative Commons Attribution 4.0 International Licence"}]))[1]["verdict"] != "FAIL":
            return False, "attribution without credit passed"
        two = {"MIT + CC BY-SA 4.0": ("FAIL", "PASS"), "MIT + Creative Commons Attribution 4.0 International": ("FAIL", "PASS"), "MIT and Apache-2.0": ("PASS", "PASS"), "CC - BY 4.0": ("FAIL", "PASS"), "CC \u2013 BY 4.0": ("FAIL", "PASS"), "CC BY - SA 4.0": ("FAIL", "PASS"), "MIT + studio terms": ("PASS", "PASS"), "CC-BY-4.0 + studio terms": ("FAIL", "PASS"), "studio terms + CC-BY-4.0": ("FAIL", "PASS"), "Free for personal use, attribution required": ("FAIL", "FAIL"), "Creative Commons Zero": ("PASS", "PASS")}
        for l, want in two.items():
            got = tuple(m3d("licences", json_file("lic13.json", [{"name": "kit", "read": "me, today", "licence": l, **x}]))[1]["verdict"] for x in ({}, {"credit": "x"}))
            if got != want:
                return False, (l, got)
        half = {**dict.fromkeys(("MIT + studio terms", "CC-BY-4.0 + studio terms", "studio terms + CC-BY-4.0", "CC-BY-4.0 with content rules", "MIT / house rules", "MIT for members", "free of charge, attribution required", "CC-BY-4.0 (no AI)", "MIT (no AI)", "MIT, no AI", "CC0 (no ML)", "no AI", "Software License", "Public License", "Licence", "public", "version 2.0", "MIT + https://vendor.example/terms", "https://vendor.example/terms", "own work based on a shop model", "commissioned", "BSD 4-Clause", "free for commercial and non-commercial use", "GPL-3.0", "MIT (仅限非商业用途)", "MIT*", "MIT?", "CC0 except textures"), "WARN"),
                **dict.fromkeys(("no licence", "No license", "NA", "n/a", "not stated", "?", "licence unknown", "https://creativecommons.org/licenses/by/4.0/,CC-BY-NC-4.0", "CC-BY-ND-4.0"), "FAIL"),
                **dict.fromkeys(("CC-BY-4.0 + editorial use only", "MIT, not for commercial use"), "FAIL"),
                **dict.fromkeys(("CC-BY-4.0", "CC BY 3.0 US", "Creative Commons Attribution 4.0 International", "https://creativecommons.org/licenses/by/4.0/", "CC0 1.0 Universal (CC0 1.0) Public Domain Dedication", "MIT License", "BSD 3-Clause", "Apache License, Version 2.0", "MIT/Apache-2.0", "own work by the user", "public domain", "https://creativecommons.org/publicdomain/zero/1.0/", "CC0 (no attribution required)", "MIT No Attribution", "the MIT License", "Apache-2.0 OR MIT", "BSD 3-Clause New or Revised License", "SIL Open Font License 1.1", "CC BY 4.0 Deed", "CC0-1.0"), "PASS")}
        for l, want in half.items():
            got = m3d("licences", json_file("lic14.json", [{"name": "kit", "licence": l, "credit": "x"}]))[1]["verdict"]
            if got != want:
                return False, (l, got, want)
        lift = {"CC-BY-NC-4.0": "PASS", "CC-BY-NC-SA-4.0": "WARN", "CC-BY-NC-4.0 (no AI)": "WARN", "non-commercial; house terms": "WARN"}
        for l, want in lift.items():
            got = m3d("licences", json_file("lic15.json", [{"name": "kit", "licence": l, "credit": "x", "grant": "agreement 3"}]))[1]["verdict"]
            if got != want:
                return False, (l, got, want)
        c3, r3 = m3d("licences", json_file("lic2.json", {"parts": [{"name": "base", "licence": "CC0-1.0"}]}))
        c4, r4 = m3d("licences", json_file("lic3.json", [{"name": "body", "source": "Character Creator 5", "licence": "custom"}]))
        c5, r5 = m3d("licences", json_file("lic4.json", [{"name": "kit", "licence": "MIT", "parts": [{"name": "set", "licence": "MIT", "parts": [{"name": "rig", "source": "Reallusion CC5", "licence": "own work", "read": "me, today"}, {"name": "hat", "licence": "CC-BY-4.0"}]}]}]))
        return c == 1 and c3 == 0 and c4 == 1 and c5 == 1 and {f["name"] for f in r5["findings"]} >= {"rig", "hat"}, (r, r3, r4, r5)
    test("licences: non-commercial input fails a commercial project", licence)

    if a.human:
        def files():  # several weight files, and one target given by side and by pair
            (d / "two.py").write_text("""import json, sys
import numpy as np, bpy
from pathlib import Path
d = Path(sys.argv[-1])
P = {}
for k in ("one", "two", "pair", "same"):
    bpy.ops.wm.open_mainfile(filepath=str(d / f"w_{k}.blend"))
    o = bpy.data.objects["body"]; V = np.empty(len(o.data.vertices) * 3); o.data.vertices.foreach_get("co", V); P[k] = V
print("APART", *[round(1000 * float(np.abs(P[k] - P["one"]).max()), 4) for k in ("two", "pair", "same")])
assert max(np.abs(P[k] - P["one"]).max() for k in ("two", "pair", "same")) < 1e-6
""")
            L = "cheek/l-cheek-volume-incr"
            R_, both, decr = L.replace("/l-", "/r-"), L.replace("/l-", "/"), L[:-4] + "decr"
            say = lambda n, w: json_file(n, {"weights": w})
            one, wide = say("wa.json", {L: .2, R_: .4}), say("wb0.json", {both: .4})
            for k, fs in (("one", [one]), ("two", [wide, say("wc.json", {L: .2})]), ("pair", [say("wd.json", {both: .4, decr: .3}), one]), ("same", [wide, say("we.json", {both: .4}), say("wf.json", {L: .2})])):
                m3d("human", "create", d / f"w_{k}.blend", "--basis", d / "basis.npz", "--weights", *fs, "--rig", "none", "--look", d / "look.json")
            c4, r4 = m3d("run", d / "two.py", "--", d)
            return c4 == 0, r4
        test("human: weights add up the same however they are split over files", files)

        def bare():
            (d / "br.py").write_text("""import bpy, bmesh
for n, gone in (("body", lambda z: z < 1.0), ("outfit", lambda z: z > .8)):
    o = bpy.data.objects[n]; b = bmesh.new(); b.from_mesh(o.data)
    bmesh.ops.delete(b, geom=[v for v in b.verts if gone((o.matrix_world @ v.co).z)], context="VERTS"); b.to_mesh(o.data); b.free()
""")
            m3d("run", d / "br.py", "--open", d / "h.blend", "--save", d / "h_br.blend")
            c, r = m3d("pose-test", d / "h_br.blend")
            c2, r2 = m3d("human", "basis", d / "no.npz", "--groups", "macrodetails")
            return c in (0, 1) and "error" not in r and r["rest_poke_mm"] == {"outfit": None} and len(r["poses"]) > 5 and c2 == 2 and "choose from" in r2["error"], (r.get("error"), r.get("rest_poke_mm"), r2)
        test("pose-test: cloth whose skin was removed is reported as not measured", bare)

        def spoiled():
            (d / "bad_w.py").write_text("import bpy,sys\nbpy.ops.wm.open_mainfile(filepath=sys.argv[-2])\no=bpy.data.objects['body'];g=o.vertex_groups['lowerleg01.L']\n"
                                        "for v in o.data.vertices:\n    if v.co.z>1.35 and v.co.x<0: g.add([v.index],.4,'REPLACE')\nbpy.ops.wm.save_as_mainfile(filepath=sys.argv[-1])\n")
            m3d("run", d / "bad_w.py", "--", d / "h.blend", d / "h_bad.blend")
            c, r = m3d("pose-test", d / "h_bad.blend", "--out", d / "poses")
            if not all((d / f"poses/knee_bend{x}.png").is_file() for x in ("", "_rear")) or (d / "poses/knee_bend.png").read_bytes() == (d / "poses/knee_bend_rear.png").read_bytes():
                return False, ("a pose is not shown from both sides", r)
            return c == 1 and "knee bend" in r["failed"], (r.get("failed"), r.get("error"))
        test("pose-test: weights leaking to a far bone are found", spoiled)

        def one_side():  # the fault of one elbow must not be averaged away by the other: together they stay under the limit
            (d / "os.py").write_text("""import bpy
o = bpy.data.objects["body"]; rig = o.find_armature(); h = rig.matrix_world @ rig.data.bones["lowerarm01.L"].head_local
two = [o.vertex_groups[n] for n in ("upperarm02.L", "lowerarm01.L")]
for v in o.data.vertices:
    if ((o.matrix_world @ v.co) - h).length < .05:
        for g in list(v.groups): o.vertex_groups[g.group].remove([v.index])
        two[v.index % 2].add([v.index], 1, "REPLACE")
""")
            m3d("run", d / "os.py", "--open", d / "h.blend", "--save", d / "h_os.blend")
            c, r = m3d("pose-test", d / "h_os.blend")
            s = next(p for p in r["poses"] if p["pose"] == "elbow bend")["collapsed_turned_by_bone"]
            if not all(x > 110 for x in next(p for p in r["poses"] if p["pose"] == "elbow bend")["limb_swings_deg"].values()):
                return False, ("the elbow was twisted more than bent", r["poses"])
            for side in "LR":  # a limb that lost its bones on one side
                (d / "ol.py").write_text(f"""import bpy
o = next(o for o in bpy.data.objects if o.type == 'ARMATURE'); bpy.context.view_layer.objects.active = o; bpy.ops.object.mode_set(mode='EDIT')
for b in list(o.data.edit_bones):
    if b.name.endswith('.{side}') and ('arm' in b.name or 'leg' in b.name): o.data.edit_bones.remove(b)
bpy.ops.object.mode_set(mode='OBJECT')
""")
                m3d("run", d / "ol.py", "--open", d / "h.blend", "--save", d / f"h_no{side}.blend")
                c9, r9 = m3d("pose-test", d / f"h_no{side}.blend")
                if c9 != 1 or sum(n in x for x in r9["failed"] for n in ("arms up", "elbow bend", "sit", "knee bend")) < 4:
                    return False, ("missing bones passed", side, r9.get("failed"), r9.get("error"))
            return c == 1 and r["failed"] == ["elbow bend"] and sum(x[1] for x in s.values()) / 2 < 6, (r["failed"], s)
        test("pose-test: a fault at one elbow is not averaged away", one_side)

        def stiff():
            (d / "st.py").write_text("import bpy,sys\nbpy.ops.wm.open_mainfile(filepath=sys.argv[-2])\no=bpy.data.objects['body'];r=o.find_armature().data.bones\nroot=next(b.name for b in r if not b.parent)\nnames={b.name for b in r}\nfor g in [g for g in o.vertex_groups if g.name in names]: o.vertex_groups.remove(g)\no.vertex_groups.new(name=root).add(range(len(o.data.vertices)),1,'REPLACE')\nbpy.data.objects.remove(bpy.data.objects['outfit'])\nbpy.ops.wm.save_as_mainfile(filepath=sys.argv[-1])\n")
            c0, r0 = m3d("run", d / "st.py", "--", d / "h.blend", d / "h_st.blend")
            c, r = m3d("pose-test", d / "h_st.blend")
            return c0 == 0 and c == 1 and {"arms up", "sit", "knee bend"} <= set(r["failed"]), (r0.get("error"), r.get("failed"), r.get("error"))
        test("pose-test: a rig that moves no skin fails", stiff)

        def locked():
            (d / "lk.py").write_text("""import bpy
rig = next(o for o in bpy.data.objects if o.type == 'ARMATURE')
for b in rig.pose.bones:
    if 'lowerleg01' in b.name or 'calf' in b.name:
        c = b.constraints.new('LIMIT_ROTATION'); c.owner_space = 'LOCAL'; c.use_limit_x = c.use_limit_y = c.use_limit_z = True
""")
            m3d("run", d / "lk.py", "--open", d / "h.blend", "--save", d / "h_lk.blend")
            c, r = m3d("pose-test", d / "h_lk.blend")
            return c == 1 and "did not take the turn" in json.dumps(r), r
        test("pose-test: a joint that a constraint holds does not pass as tested", locked)

        def figure():
            m3d("human", "basis", d / "basis_b.npz", "--groups", "torso")
            (d / "body.py").write_text(f"""import sys, numpy as np; sys.path.insert(0, {str(HERE / 'bl')!r}); import human
B = dict(np.load({str(d / 'basis_b.npz')!r}))
def weights(**p): return human.targets(B, p)
def build(**p): human.body(B, weights(**p))
""")
            c, r = m3d("human", "create", d / "body1.blend", "--basis", d / "basis_b.npz", "--weights", json_file("wb.json", {"weights": {"torso/torso-scale-horiz-incr": .6, "torso/torso-scale-vert-decr": .5}}), "--look", json_file("lookb.json", {"hair": {"density": 0}}))
            if c:
                return False, r
            m3d("shots", d / "body1.blend", "--hide", "outfit", "--turntable", 1, "--elevations", "0", "--looks", "parts", "--size", 600, "--out", d / "bs")
            c, r = m3d("search", d / "body.py", "--task", json_file("body.json", {"params": {f"torso__torso-scale-{k}": [-1, 1] for k in ("horiz", "vert", "depth")}, "views": [{"camera": "az000", "matte": "bs/az000__parts.png"}], "cameras": "bs/cameras.json"}), "--out", d / "bf", "--optimise", 400)
            w = json.loads((d / "bf/best.json").read_text())["weights"]
            return c == 0 and abs(w.get("torso/torso-scale-horiz-incr", 0) - .6) < .1 and abs(w.get("torso/torso-scale-vert-decr", 0) - .5) < .1 and not any(v for k, v in w.items() if "depth" in k), (w, r.get("not_seen_so_left_at_start"), r.get("error"))
        test("search: a body from one outline, and what it cannot see stays on the base", figure)

        def posed():
            P = json_file("pose.json", {"waist": [6, 4, 8], "neck": [5, 0, 10], "head": [8, 5, 15], "shoulder": [0, 40, 0], "elbow_l": [0, 0, -60], "hip": [-60, 0, 0], "knee": [60, 0, 0]})
            m3d("shots", d / "h.blend", "--out", d / "posed", "--turntable", 1, "--size", 400, "--samples", 4, "--looks", "studio", "--pose", P)
            (d / "pb.py").write_text(f"import sys,json\nsys.path.insert(0, {str(HERE / 'bl')!r})\nimport human\ndef build(x=0):\n    return human.body({str(d / 'basis.npz')!r}, json.load(open({str(d / 'w.json')!r}))['weights'], pose=json.load(open({str(P)!r})))\nif __name__=='__main__': build()\n")
            c, r = m3d("run", d / "pb.py", "--save", d / "pb.blend")
            (d / "pv.py").write_text(f"""import sys, json
sys.path.insert(0, {str(HERE / 'bl')!r})
from common import *
import human
d = sys.argv[-1]; B = np.load(d + "/basis.npz"); P = json.load(open(d + "/pose.json")); bpy.ops.wm.open_mainfile(filepath=d + "/h.blend"); o = bpy.data.objects["body"]
for m in o.modifiers: m.show_viewport = m.type == "ARMATURE"
X = human.shape(B, json.load(open(d + "/w.json"))["weights"]); X[:, 2] -= X[:human.NBODY, 2].min()
P.update(wrist=[0, 0, 30], clavicle=[0, 8, 0], ankle=[20, 0, 0])
for k in P:
    pose_rig({{k: P[k]}}); e = np.linalg.norm(Arrays(o).V - human.posed(B, X, {{k: P[k]}})[:len(o.data.vertices)], axis=1) * 1000
    print("posed", k, np.percentile(e, [50, 95, 99, 100]).round(2)); assert np.percentile(e, 95) < .1, (k, np.percentile(e, 95))
""")
            c, r = m3d("run", d / "pv.py", "--", d)
            if c:
                return False, ("the rig and the search body turn about different points", r)
            m3d("shots", d / "pb.blend", "--out", d / "posed2", "--cameras", d / "posed/cameras.json", "--samples", 4, "--looks", "studio")
            c, r = m3d("compare", "--ref", d / "posed/az000__studio.png", "--render", d / "posed2/az000__studio.png", "--out", d / "pcmp")
            return c == 0 and r["outline"]["iou"] > .93 and r["outline"]["boundary_mean_pct"] < .5, r.get("outline", r)  # loose: one wears a suit; the vertices above are exact
        test("human: the rig and the search body take the same pose", posed)

        def marks():
            code = f"""import sys, numpy as np
sys.path.insert(0, {str(HERE / 'host')!r}); from pose_fit import undecided
up = lambda n: dict(wrist_l='elbow_l', elbow_l='shoulder_l').get(n)
C = lambda e, w: dict(shoulder_l=np.array([0, 0, 3.]), elbow_l=np.array([0, 0, 3 + e]), wrist_l=np.array([0, 0, 3 + w]))
can, cannot = undecided([C(.06, .2), C(-.06, .08)], up)  # the arm moves as one: the wrist keeps its place behind the elbow
assert set(can) == {{'elbow_l'}} and set(cannot) == {{'wrist_l'}}, (can, cannot)
"""
            import m3d as M
            q = subprocess.run(M.python_for("numpy scipy opencv-python-headless") + ["-c", code], capture_output=True, text=True)
            if q.returncode:
                return False, q.stderr[-600:]
            (d / "joints.py").write_text(f"""import sys, json, math
sys.path.insert(0, {str(HERE / 'bl')!r})
from common import *
import human
B = np.load({str(d / 'basis.npz')!r}); V = B['V'].astype(float); V[:, 2] -= V[:13380, 2].min()
true = {{'shoulder_l': [0, 40, -20], 'elbow_r': [-60, 0, 10], 'hip_l': [-35, 0, 0], 'knee_l': [50, 0, 0]}}
V = human.posed(B, V, true)
cam = look(np.array([1.6, -3.6, 1.1]), np.array([0, 0, .9]), 2400, (1200, 1600))
X = {{}}
for j, g in human.PIVOT.items():
    for s in ('_l', '_r') if '@' in g else ('',):
        X[j + s] = V[B['vg_' + g.replace('@', s[-1:])]].mean(0)
uv, z = project(cam, np.array(list(X.values())))
D = dict(zip(X, z.tolist())); up = {{'wrist': 'elbow', 'elbow': 'shoulder', 'ankle': 'knee', 'knee': 'hip'}}
n = [k for k in X if k[:-2] in up]
json.dump({{'size': [1200, 1600], 'f': 2400, 'points': {{k: p.tolist() for k, p in zip(X, uv) if k[:4] not in ('clav', 'wais')}}, 'nearer': [k for k in n if D[k] < D[up[k[:-2]] + k[-2:]] - .05], 'farther': [k for k in n if D[k] > D[up[k[:-2]] + k[-2:]] + .05]}}, open({str(d / 'joints.json')!r}, 'w'))
""")
            c0, r0 = m3d("run", d / "joints.py")
            c, r = m3d("pose-fit", "--basis", d / "basis.npz", "--joints", d / "joints.json", "--out", d / "pf2", "--starts", 8)
            p = r["pose"]
            # the same marks on a picture cut from a larger photo: the middle of the photo stays where it was
            j = json.loads((d / "joints.json").read_text())
            j.update(size=[900, 1500], crop_of=[1200, 1600, 200, 60], points={k: [x - 200, y - 60] for k, (x, y) in j["points"].items()})
            c2, r2 = m3d("pose-fit", "--basis", d / "basis.npz", "--joints", json_file("joints2.json", j), "--out", d / "pf3", "--starts", 8)
            if c2 or json.loads((d / "pf3/cameras.json").read_text())["cameras"]["ref"]["pp"] != [400, 740] or abs(r2["pose"]["knee_l"][0] - p["knee_l"][0]) > 3:
                return False, r2
            return c == 0 and abs(p["knee_l"][0] - 50) < 12 and abs(p["hip_l"][0] + 35) < 12 and abs(p["shoulder_l"][1] - 40) < 15, (p, r0.get("error"))
        test("pose-fit: finds a known pose from marked joints", marks)

        def builtin():
            (d / "bp.py").write_text(f"""import sys, json
sys.path.insert(0, {str(HERE / 'bl')!r})
import bpy, human
for n, w, p in json.loads(sys.argv[-1]):
    for o in list(bpy.data.objects): bpy.data.objects.remove(o)
    human.body({str(d / 'basis.npz')!r}, w, pose=p)
    bpy.ops.wm.save_as_mainfile(filepath=f"{str(d).replace(chr(92), '/')}/bp_{{n}}.blend")
""")
            P, Q, W = {"shoulder": [0, 40, 0]}, {"shoulder": [0, 25, 0]}, {"macro/weight-max": .2}
            # the first pose and a better one; another body in the same pose, whose turns are written side by side
            c, r = m3d("run", d / "bp.py", "--", json.dumps([["a", {}, P], ["b", {}, Q], ["c", W, {"shoulder_r": [0, -40, 0], "shoulder_l": [0, 40.0, 0], "elbow": [0, 0, 0]}], ["d", {}, None]]))
            if c:
                return False, r
            m3d("shots", d / "bp_a.blend", "--out", d / "bp_0", "--turntable", 1, "--size", 240, "--looks", "studio", "--samples", 4)
            if m3d("shots", d / "bp_a.blend", "--out", d / "bp_0", "--turntable", 1, "--size", 240, "--jitter", 2)[0] != 2:
                return False, "--jitter without --cameras did nothing, and said nothing"
            for i, n in enumerate("abcd"):
                m3d("shots", d / f"bp_{n}.blend", "--out", d / f"bp_{n}", *(("--cameras", d / "bp_0/cameras.json", "--jitter", 2) if not i else ("--cameras", d / "bp_a/cameras.json")), "--looks", "studio", "--samples", 4)
            m3d("shots", d / "h.blend", "--out", d / "bp_e", "--cameras", d / "bp_a/cameras.json", "--looks", "studio", "--samples", 4, "--pose", json.dumps(P))
            at = lambda n, s="": d / f"bp_{n}" / f"az000{s}__studio.png"
            run = lambda n, *x: m3d("compare", "--ref", at("b"), "--render", at(n), "--jitter", at(n, "_plus"), at(n, "_minus"), "--out", d / f"bpc_{n}", *x)[1]
            run("a")
            v = {n: "pose" in run(n, "--prev", d / "bpc_a/report.json")["change"]["iou"]["verdict"] for n in "bcde"}
            return v == {"b": True, "c": False, "d": True, "e": False}, v
        test("compare: a pose that is built into the vertices counts as a pose", builtin)

        def dressed():
            r = {}
            for i, (k, src) in enumerate((("trousers", "h"), ("shoes", "g_trousers"), ("shirt", "g_shoes"))):
                c, r = m3d("garment", d / f"{src}.blend", d / f"g_{k}.blend", "--kind", k)
                if c or k == "shoes" and "trousers" in r["faces_left_of"]:
                    return False, ("shoes must not cut trousers", r)
            c, r = m3d("lint", d / "g_shirt.blend", "--spec", d / "g_shirt.spec.json")
            c2, r2 = m3d("pose-test", d / "g_shirt.blend", "--skip", "sit")  # a long shirt sinks into the lap
            if c or c2:
                return False, ([f for f in r.get("findings", []) if f["severity"] != "NOTE"], r2.get("failed"))
            # and as a file for an engine: cloth has an inside and a rim, and each needs its own place on the map
            j = json.loads((d / "g_shirt.spec.json").read_text())
            j["parts"]["watch"] = {}  # promised and never made
            (d / "g_shirt.spec.json").write_text(json.dumps(j))
            (d / "pk.py").write_text("import bpy\nbpy.ops.mesh.primitive_cube_add(size=.02, location=(0, -2, 1)); bpy.context.object.name = 'badge'\n")
            m3d("run", d / "pk.py", "--open", d / "g_shirt.blend", "--save", d / "g_more.blend")  # the spec comes along
            if "watch" not in json.loads((d / "g_more.spec.json").read_text())["parts"]:
                return False, "run lost the spec"
            # a second run into the same file: what the model no longer promises goes, what was written there by hand stays
            j2 = json.loads((d / "g_more.spec.json").read_text())
            j2["parts"]["own"], j2["closeup_px_per_mm"] = {}, 3
            (d / "g_more.spec.json").write_text(json.dumps(j2))
            json_file("g_shirt.spec.json", {**j, "parts": {k: v for k, v in j["parts"].items() if k != "shoes"}})
            m3d("run", d / "pk.py", "--open", d / "g_shirt.blend", "--save", d / "g_more.blend")
            j2 = json.loads((d / "g_more.spec.json").read_text())
            json_file("g_shirt.spec.json", j)
            if "shoes" in j2["parts"] or "own" not in j2["parts"] or "watch" not in j2["parts"] or j2.get("closeup_px_per_mm") != 3:
                return False, ("a spec written twice", sorted(j2["parts"]), j2.get("closeup_px_per_mm"))
            if any(f["check"] == "unbound" for f in r["findings"]) or "not_moved_by_the_rig" in r2:
                return False, ("clothes on the rig called unbound", r["findings"], r2.get("not_moved_by_the_rig"))
            (d / "loose.py").write_text("import bpy, sys\no = bpy.data.objects['shirt']\nfor m in [m for m in o.modifiers if m.type == 'ARMATURE']: o.modifiers.remove(m)\n")
            m3d("run", d / "loose.py", "--open", d / "g_shirt.blend", "--save", d / "g_loose.blend")
            u = m3d("lint", d / "g_loose.blend", "--spec", d / "g_loose.spec.json")[1]
            j2 = json.loads((d / "g_loose.spec.json").read_text())  # the same promise, given by a pattern
            j2["parts"]["top"] = {**j2["parts"].pop("shirt"), "objects": "shir*"}
            json_file("g_loose.spec.json", j2)
            shutil.move(d / "g_loose.spec.json", d / "elsewhere.json")
            c6, u2 = m3d("pose-test", d / "g_loose.blend", "--skip", "sit", "--spec", d / "elsewhere.json")
            if m3d("pose-test", d / "g_loose.blend", "--skip", "sit", "--spec", d / "nowhere.json")[0] == 0:
                return False, "a spec that is not there passed"
            if [(f["severity"], f["part"]) for f in u["findings"] if f["check"] == "unbound"] != [("FAIL", "shirt")] or c6 == 0 or not any("shirt" in x and "stays behind" in x for x in u2["failed"]):
                return False, ("a shirt that no bone moves passed", u["verdict"], u2.get("failed"))
            (d / "swim.py").write_text(f"""import sys
sys.path.insert(0, {str(HERE / 'bl')!r})
from common import *
bpy.ops.wm.open_mainfile(filepath=sys.argv[-1]); o = bpy.data.objects["shirt"]
def rest():
    e = o.evaluated_get(bpy.context.evaluated_depsgraph_get()); m = e.to_mesh(); a = np.zeros(3 * len(m.vertices), np.float32); m.attributes["rest"].data.foreach_get("vector", a); return a.copy()
a = rest(); p = Arrays(o).V; pose_rig({{"shoulder": [0, 40, 0]}}); assert abs(Arrays(o).V - p).max() > .05 and abs(rest() - a).max() < 1e-5
assert not any(n.type == "TEX_COORD" for m in o.data.materials for n in m.node_tree.nodes)
""")
            c7, r7 = m3d("run", d / "swim.py", "--", d / "g_shirt.blend")
            if c7:
                return False, ("the weave swims", r7)
            (d / "pn.py").write_text("import bpy\no = bpy.data.objects['shirt']\nfor k in ('pin', 'mask'):\n    o.vertex_groups.new(name=k).add(range(len(o.data.vertices)), 1, 'REPLACE')\n")
            m3d("run", d / "pn.py", "--open", d / "g_shirt.blend", "--save", d / "g_pin.blend")  # groups for pinning and masks are not bones
            m3d("portable", d / "g_pin.blend", d / "gp.blend", "--size", 512)
            c3, r3 = m3d("bake", d / "gp.blend", d / "gb.blend", "--size", 512)
            c4, r4 = m3d("export", d / "gb.blend", d / "gb.glb")
            c5, r5 = m3d("lint", d / "gb.glb", "--spec", d / "gp.spec.json")
            odd = [(f["check"], f["part"]) for f in r5.get("findings", []) if f["severity"] == "FAIL" or f["check"] in ("uv_overlap", "uv_collapsed")]
            return c3 == c4 == 0 and odd == [("part_missing", "watch")], (r3.get("problems"), r3.get("error"), r4.get("problems"), odd, r5.get("error"))
        test("garment: shirt, trousers and shoes pass lint and move with the body", dressed)

        def skirted():
            shutil.copy(d / "h.blend", d / "hk.blend")
            j = json.loads((d / "h.spec.json").read_text())
            j["parts"]["skirt"] = {"touches": ["body"], "uniform_roughness": True}
            json_file("hk.spec.json", j)
            c, r = m3d("garment", d / "hk.blend", d / "hk2.blend", "--kind", "skirt")
            (d / "sk.py").write_text("import bpy,sys\nbpy.ops.wm.open_mainfile(filepath=sys.argv[-1])\no=bpy.data.objects['outfit']\nz=min((o.matrix_world@v.co).z for v in o.data.vertices)\nassert z>.6,z\n")
            c2, r2 = m3d("run", d / "sk.py", "--", d / "hk2.blend")
            p = json.loads((d / "hk2.spec.json").read_text())["parts"]["skirt"]
            return c == c2 == 0 and p.get("touches") == ["body"] and "body" not in p["intersects"], (r.get("error"), r2.get("error"), p)
        test("garment: a skirt leaves no undersuit on the shins, and keeps what the spec asked of it", skirted)

        def tucked():
            (d / "tu.py").write_text("""import bpy, sys
from mathutils.bvhtree import BVHTree
bpy.ops.wm.open_mainfile(filepath=sys.argv[-1])
P = {}
for k in ("shirt", sys.argv[-2]):
    o = bpy.data.objects[k]; P[k] = [o.matrix_world @ v.co for v in o.data.vertices], [p.vertices[:] for p in o.data.polygons], [v.normal.copy() for v in o.data.vertices]
V, F, _ = P[sys.argv[-2]]; b = BVHTree.FromPolygons(V, F); top = max(v.z for v in V)
low = [(p, n) for p, n in zip(P["shirt"][0], P["shirt"][2]) if p.z < top - .012 and abs(p.x) < .25]
assert low and min(p.z for p, n in low) > top - .09, (len(low), top, min([p.z for p, n in low] or [0]))
out = sum(b.ray_cast(p, n, .1)[0] is None for p, n in low); assert out < .03 * len(low), (out, len(low))
""")
            c, r = m3d("garment", d / "h.blend", d / "tu1.blend", "--kind", "shirt", "--set", "ease_mm=22")
            for k in ("skirt", "trousers"):
                c, r = m3d("garment", d / "tu1.blend", d / "tu2.blend", "--kind", k)
                c2, r2 = m3d("run", d / "tu.py", "--", k, d / "tu2.blend")
                if c or c2:
                    return False, (k, r.get("error"), r2.get("error"))
            return True, ""
        test("garment: a tucked shirt stays inside the waistband", tucked)

        def shod():
            (d / "shoes_c.json").write_text((d / "posed0/cameras.json").read_text()) if (d / "posed0/cameras.json").is_file() else m3d("shots", d / "h.blend", "--out", d / "posed0", "--turntable", 1, "--focus", "body", "--size", 400, "--samples", 4, "--looks", "parts")
            C = d / "posed0/cameras.json"
            shutil.copy(d / "h.blend", d / "hs.blend")
            json_file("hs.spec.json", {**json.loads((d / "h.spec.json").read_text()), "size_m": {"z": 1.8}})
            c, r = m3d("garment", d / "hs.blend", d / "h_shod.blend", "--kind", "shoes", "--cameras", C)
            if json.loads((d / "h_shod.spec.json").read_text())["size_m"] != {"z": 1.8} or not any("size_m" in w for w in r["warnings"]):
                return False, r
            j = json.loads((d / "h_shod.spec.json").read_text())
            j["size_m"], j["parts"]["shoes"]["contact_mm"] = {"z": 1.83}, 4
            json_file("h_shod.spec.json", j)
            c, r = m3d("garment", d / "hs.blend", d / "h_shod.blend", "--kind", "shoes", "--cameras", C)
            j2 = json.loads((d / "h_shod.spec.json").read_text())
            if j2["size_m"] != {"z": 1.83} or j2["parts"] != j["parts"]:
                return False, ("garment wrote over what was changed by hand", j2)
            (d / "so.py").write_text("import bpy,sys\nimport numpy as np\nbpy.ops.wm.open_mainfile(filepath=sys.argv[-1])\nfor o in [o for o in bpy.data.objects if '_sole_' in o.name]:\n    V=np.array([o.matrix_world@v.co for v in o.data.vertices]);y=V[V[:,2]<.002][:,1];s=np.ptp(V[:,1])\n    assert abs(V[:,2].min())<.001 and np.ptp(y)>.6*s,(V[:,2].min(),np.ptp(y)/s)\n")
            c0, r0 = m3d("run", d / "so.py", "--", d / "h_shod.blend")
            if c0:
                return False, r0
            m3d("shots", d / "h_shod.blend", "--out", d / "posed1", "--cameras", r["cameras"][0], "--samples", 4, "--looks", "parts")
            box = json_file("head.json", {"head": [0, 0, 400, 120]})
            c2, r2 = m3d("compare", "--ref", d / "posed0/az000__parts.png", "--render", d / "posed1/az000__parts.png", "--regions", box, "--out", d / "shcmp")
            return c == c2 == 0 and r2["regions"]["head"]["iou"] > .99, (r.get("error"), r2.get("regions", r2))
        test("garment: shoes raise the person, and the cameras follow", shod)

        def hair():
            json_file("hh.spec.json", {"closeup_px_per_mm": 2, "budget": {"triangles": 9}, "parts": {"watch": {}, "eye_patch": {}, "body": {"touches": ["chair"]}}})
            c, r = m3d("human", "create", d / "hh.blend", "--basis", d / "basis.npz", "--weights", d / "w.json", "--look", json_file("look2.json", {"hair": {"density": .5}, "skin": {"stubble": .5}}))
            s = json.loads((d / "hh.spec.json").read_text())
            if s.get("closeup_px_per_mm") != 2 or not {"watch", "eye_patch"} <= set(s["parts"]) or r.get("spec_still_asks_for") != ["eye_patch", "watch"] or s["parts"]["body"].get("touches") != ["chair"] or "eye_l" not in s["parts"]:
                return False, s
            shutil.copy(d / "hh.spec.json", d / "hj.spec.json")  # made again with another look: the stubble goes, and what was promised by hand does not
            r = m3d("human", "create", d / "hj.blend", "--basis", d / "basis.npz", "--weights", d / "w.json", "--look", json_file("look3.json", {"hair": {"density": .5}}))[1]
            s3 = json.loads((d / "hj.spec.json").read_text())
            if set(s["parts"]) - set(s3["parts"]) != {"stubble"} or r.get("spec_still_asks_for") != ["eye_patch", "watch"] or s3["parts"]["body"].get("touches") != ["chair"] or s3.get("closeup_px_per_mm") != 2:
                return False, ("a look that changed", sorted(set(s["parts"]) - set(s3["parts"])), r.get("spec_still_asks_for"))
            json_file("hh.spec.json", {"class": s["class"], "stands": True, "parts": {k: {x: y for x, y in v.items() if x != "touches"} for k, v in s["parts"].items() if k not in ("watch", "eye_patch")}})
            c1, r1 = m3d("export", d / "hh.blend", d / "hh.glb")
            c2, r2 = m3d("portable", d / "hh.blend", d / "hp.blend", "--size", 512)
            c3, r3 = m3d("bake", d / "hp.blend", d / "hb.blend", "--size", 512)
            c4, r4 = m3d("export", d / "hb.blend", d / "hb.glb")
            c5, r5 = m3d("lint", d / "hb.glb", "--spec", d / "hp.spec.json")
            j = json.loads((d / "hp.spec.json").read_text())
            near = [(f["check"], f["part"], f["message"]) for f in m3d("lint", d / "hb.glb", "--spec", json_file("hp4.json", {**j, "closeup_px_per_mm": 4}))[1]["findings"] if f["severity"] != "NOTE" and (f["check"] in ("self_intersection", "penetration") or f["part"].startswith(("hair", "lash", "brow")))]
            if near:
                return False, near
            odd = [(f["check"], f["part"], f["message"]) for f in r5.get("findings", [1]) if f == 1 or f["severity"] == "FAIL" or f["check"] in ("albedo", "metallic", "colour_space")]
            g = (d / "hb.glb").read_bytes()
            film = next(m for m in json.loads(g[20:20 + int.from_bytes(g[12:16], "little")])["materials"] if "cornea" in m["name"])["pbrMetallicRoughness"]["baseColorFactor"]
            if max(film[:3]) > .01:  # any colour here veils the pupil
                return False, film
            if odd or c5:
                return False, (odd, r5.get("error"))
            if not any("scattering" in n for n in r4["notes"]):
                return False, r4["notes"]
            card = next(k for k in j["parts"] if k.startswith("hair"))
            j["parts"][card]["contact_mm"], j["budget"] = 3, {"triangles": 77}
            json_file("hp.spec.json", j)
            m3d("portable", d / "hh.blend", d / "hp.blend", "--size", 512)
            j7 = json.loads((d / "hp.spec.json").read_text())
            if j7["parts"][card].get("contact_mm") != 3 or j7.get("budget") != {"triangles": 77} or set(j7["parts"]) != set(j["parts"]):
                return False, ("portable wrote over what was changed by hand", j7)
            c6, r6 = m3d("export", d / "hb.blend", d / "hb.fbx")  # the holes between the strands have to get there too
            (d / "two.py").write_text("""import bpy, sys
bpy.ops.wm.open_mainfile(filepath=sys.argv[-1])
at = lambda n: {tuple(round(x, 6) for x in p.center) for p in bpy.data.objects[n].data.polygons}
assert not at("eye_l") & at("cornea_l"), "white and cornea share faces"
""")
            c7, r7 = m3d("run", d / "two.py", "--", d / "hp.blend")
            if any(f["check"] == "influences" for f in m3d("lint", d / "hb.fbx")[1]["findings"]):
                return False, "more than four bones a vertex in the FBX"
            # the same with the subdivision applied by hand, as it has to be before the first expression
            (d / "keys.py").write_text("""import bpy, sys
far = lambda o: max(sum(g.weight > 1e-4 for g in v.groups) for v in o.data.vertices)
if sys.argv[-1].endswith(".fbx"):
    bpy.ops.wm.read_factory_settings(use_empty=True); bpy.ops.wm.fbx_import(filepath=sys.argv[-1]); o = bpy.data.objects["body"]
    ks = o.data.shape_keys.key_blocks; off = max((a.co - b.co).length for a, b in zip(ks[0].data, ks["blink"].data)) * o.matrix_world.median_scale
    assert abs(off - .01) < .001, ("the key did not arrive", off)
    assert far(o) <= 4, far(o)
    assert all(abs(sum(g.weight for g in v.groups) - 1) < .01 for v in o.data.vertices), "weights do not add up to 1"
else:
    bpy.ops.wm.open_mainfile(filepath=sys.argv[-1]); o = bpy.data.objects["body"]; bpy.context.view_layer.objects.active = o
    for m in [m for m in o.modifiers if m.type != "ARMATURE"]: bpy.ops.object.modifier_apply(modifier=m.name)
    assert far(o) > 4, "nothing to limit: this test proves nothing"
    o.shape_key_add(name="Basis"); k = o.shape_key_add(name="blink", from_mix=False)
    for i in range(50): k.data[i].co.z += .01
""")
            c, r = m3d("run", d / "keys.py", "--save", d / "hk.blend", "--", d / "hb.blend")
            c8, r8 = m3d("export", d / "hk.blend", d / "hk.fbx")
            c9, r9 = m3d("run", d / "keys.py", "--", d / "hk.fbx")
            if c or c8 or c9:
                return False, ("FBX with applied subdivision and a key", r.get("error"), r8.get("problems"), r8.get("error"), r9.get("error"))
            if c6 or b"TransparentColor" not in (d / "hb.fbx").read_bytes() or c7:
                return False, (r6.get("problems"), r7.get("error"))
            return c == 0 and c1 == 1 and c2 == c3 == c4 == 0, (r.get("error"), r1.get("problems"), r2.get("error"), r3.get("error"), r4.get("problems", r4))
        test("portable: strands are reported lost, and cards survive the export", hair)

        def long_hair():
            c, r = m3d("human", "create", d / "lh.blend", "--basis", d / "basis.npz", "--look", json_file("look_l.json", {"hair": {"density": .3, "length_mm": {"side": 300, "back": 350, "top": 200}}}))
            c1, r1 = m3d("garment", d / "lh.blend", d / "lhs.blend", "--kind", "shirt")
            (d / "hairlib.py").write_text(f"""import sys
sys.path.insert(0, {str(HERE / 'bl')!r})
from common import *
from mathutils import Vector
from mathutils.bvhtree import BVHTree
def outside(o):  # the cloth as one surface that faces out, and its thickness: its inner wall would count buried hair as free
    S = [m for m in o.modifiers if m.type == "SOLIDIFY"]; thick = sum(m.thickness for m in S)
    for m in S: m.show_viewport = False
    bpy.context.view_layer.update(); A = Arrays(o)
    return A.V, BVHTree.FromPolygons(A.V.tolist(), A.T.tolist()), thick
def under(P, F):
    n = 0
    for p in P[P[:, 2] < F[0][:, 2].max()]:
        h, k, _, _ = F[1].find_nearest(Vector(p), .05)
        if h is not None: v = Vector(p) - h; n += v.dot(k) < F[2] and (v - k * v.dot(k)).length < .001
    return n
def sink(P, F):
    hit = [F[1].find_nearest(Vector(p)) for p in P]
    return np.array([np.array(h - k * .005) for h, k, _, _ in hit])
""")
            (d / "lh.py").write_text("""import sys, os
sys.path.insert(0, os.path.dirname(os.path.abspath(sys.argv[-1])))
from hairlib import *
bpy.ops.wm.open_mainfile(filepath=sys.argv[-2]); F = outside(bpy.data.objects["shirt"])
bpy.ops.wm.open_mainfile(filepath=sys.argv[-1]); o = bpy.data.objects["hair"]; P = strand_points(o).astype(float)
end = np.cumsum(strand_index(o)[2]) - 1; tips, n, low = under(P[end], F), under(P, F), P[P[:, 2] < F[0][:, 2].max() - .03]
print("under", n, len(P), "tips", tips, len(end), "control", under(sink(low, F), F), len(low)); assert n < .002 * len(P) and tips < .002 * len(end), (n, tips)
assert len(low) < 100 or under(sink(low, F), F) > .8 * len(low), "planted hair under the shirt is not seen"
bpy.ops.mesh.primitive_torus_add(major_radius=.09, minor_radius=.004, location=(0, float(P[:, 1].mean()), float(P[:, 2].max()) - .09)); bpy.context.object.name = "headband"
bpy.ops.mesh.primitive_uv_sphere_add(radius=.03, location=P[P[:, 2].argmax()]); bpy.context.object.name = "eye_patch"
""")
            (d / "lt.py").write_text("""import sys, os
sys.path.insert(0, os.path.dirname(os.path.abspath(sys.argv[-1])))
from hairlib import *
bpy.ops.wm.open_mainfile(filepath=sys.argv[-1]); o = bpy.data.objects["hair"]; pts = strand_points if o.type == "CURVES" else lambda o: Arrays(o).V
P = pts(o).astype(float); A = Arrays(bpy.data.objects["body"]).V
pose_rig({"head": [20, 0, 35]}); Q = pts(o).astype(float); F = outside(bpy.data.objects["shirt"]); B = Arrays(bpy.data.objects["body"]).V
top, low, d = P[:, 2] > P[:, 2].max() - .05, P[:, 2] < P[:, 2].min() + .06, np.linalg.norm(Q - P, axis=1)
n = under(Q, F); print("turn", d[top].mean(), d[low].mean(), np.linalg.norm(B - A, axis=1).max(), n / len(Q)); assert d[top].mean() > .02 and d[low].mean() < .012 and n < (.002 if o.type == "CURVES" else .1) * len(Q), (d[top].mean(), d[low].mean(), n, len(Q))
""")
            turn = [m3d("run", d / "lt.py", "--", d / "lhs.blend")]
            (d / "lr.py").write_text("""import sys, os
sys.path.insert(0, os.path.dirname(os.path.abspath(sys.argv[-1])))
from hairlib import *
X = []
for f in sys.argv[-2:]: bpy.ops.wm.open_mainfile(filepath=f); X.append(strand_points(bpy.data.objects["hair"]).astype(float))
assert abs(X[0] - X[1]).max() < 1e-5, abs(X[0] - X[1]).max()
""")
            m3d("shots", d / "lhs.blend", "--out", d / "lhq", "--turntable", 1, "--size", 200, "--samples", 4, "--looks", "studio", "--pose", '{"head": [20, 0, 35]}')
            c4, r4 = m3d("project", d / "lhs.blend", d / "lhj.blend", "--views", json_file("lhv.json", [{"camera": "az000", "image": "lhq/az000__studio.png"}]), "--cameras", d / "lhq/cameras.json", "--object", "body", "--size", 256, "--pose", '{"head": [20, 0, 35]}')
            c5, r5 = m3d("run", d / "lr.py", "--", d / "lhs.blend", d / "lhj.blend")
            if c4 or c5:
                return False, ("project saved the hair of the pose", r4.get("error"), r5)
            before = m3d("run", d / "lh.py", "--", d / "lhs.blend", d / "lh.blend")[0]
            c2, r2 = m3d("run", d / "lh.py", "--save", d / "lhb.blend", "--", d / "lhs.blend", d / "lhs.blend")
            if c or c1 or c2 or not before or r1["strands_laid_over_it"] < 1000:
                return False, (before, r1, r2)
            j = json.loads((d / "lhs.spec.json").read_text())
            j["parts"].update(headband={}, veil={}, eye_patch={"in_size": False})  # the planted ball sticks out above the crown
            tall = m3d("lint", d / "lhs.blend")[1]["size_m"][2]
            j["size_m"] = {"z": [tall - .002, tall + .002]}
            json_file("lhb.spec.json", j)
            c3, r3 = m3d("portable", d / "lhb.blend", d / "lhp.blend", "--size", 256)
            j = json.loads((d / "lhp.spec.json").read_text())["parts"]
            turn.append(m3d("run", d / "lt.py", "--", d / "lhp.blend"))
            if [t[0] for t in turn] != [0, 0]:
                return False, ("hair does not follow neck and shoulders", turn)
            r = m3d("lint", d / "lhp.blend", "--spec", d / "lhp.spec.json")[1]
            full = json.loads((d / "lhp.spec.json").read_text())
            del full["parts"]["hair"]["in_size"]  # the same model with the hair counted must not pass
            r_ = m3d("lint", d / "lhp.blend", "--spec", json_file("lhp_hair.json", full))[1]
            size = [[f["check"] for f in q["findings"]].count("size") for q in (r, r_)]
            if size != [0, 1] or abs(r["size_counted_m"][2] - tall) > .002 or r_["size_counted_m"][2] < tall + .004:
                return False, ("hair counts as height", size, tall, r.get("size_counted_m"), r_.get("size_counted_m"))
            F = [str(f) for f in r.get("findings", []) if f["check"] == "penetration" and "hair" in str(f)]
            return c3 == 0 and "veil" in j and all(any(n in f for f in F) for n in ("headband", "eye_patch")) and not any(n in f for f in F for n in ("shirt", "body")), F
        test("garment: long hair lies over the cloth, and cards through something solid are reported", long_hair)

        def touch():
            c, r = m3d("shots", d / "h.blend", "--out", d / "pk", "--turntable", 1, "--size", 400, "--samples", 4, "--looks", "parts")
            c, r = m3d("pick", d / "h.blend", "--cameras", d / "pk/cameras.json", "--camera", "az000", "--at", "200,200", "--at", "2,2")
            s = json.dumps(r)
            R = [[1, 0, 0], [0, 0, -1], [0, 1, 0]]  # two parallel views from the front: before the person, and behind their back
            cam = lambda y: {"size": [400, 400], "ortho_px_per_m": 200, "R": R, "t": [0, 1, y]}
            json_file("par.json", {"cameras": {"before": cam(2), "behind": cam(-2)}})
            P = [m3d("pick", d / "h.blend", "--cameras", d / "par.json", "--camera", n, "--at", "200,200")[1]["points"][0].get("hit", "something") for n in ("before", "behind")]
            if P != ["something", None]:
                return False, ("a parallel view picked what lies behind it", P)
            # arms raised to the side: only with the pose of the picture is there something under those pixels
            P = json.dumps({"shoulder_l": [0, -50, 0], "shoulder_r": [0, 50, 0]})
            m3d("shots", d / "h.blend", "--out", d / "pk3", "--turntable", 1, "--size", 400, "--samples", 4, "--looks", "parts", "--pose", P)
            json_file("pk3b.json", {"cameras": json.loads((d / "pk3/cameras.json").read_text())["cameras"]})
            at = [x for u in range(30, 371, 10) for v in (90, 110, 130, 150) for x in ("--at", f"{u},{v}")]
            ask = lambda f, *x: m3d("pick", d / "h.blend", "--cameras", d / f, "--camera", "az000", *at, *x)
            (_, a0), (_, a1), (c2, a2), (_, a3) = ask("pk3b.json"), ask("pk3b.json", "--pose", P), ask("pk3/cameras.json"), ask("pk3/cameras.json", "--pose", P)
            new = [q for p, q in zip(a0["points"], a1["points"]) if not p.get("object") and q.get("object")]
            if len(new) < 5 or a1["points"] != a3["points"] or c2 != 2 or "another pose" not in a2["error"] or max(q["vertex_off_mm"] for q in a1["points"] if q.get("object") == "body") > 30:
                return False, ("pick in a pose", len(new), c2, a2, new[:3])
            return c == 1 and ("outfit" in s or "body" in s) and r["points"][1]["hit"] is None, r
        test("pick: names what lies under a pixel", touch)

        def wrapped():
            (d / "wt.py").write_text(f"""import sys, json
sys.path.insert(0, {str(HERE / 'bl')!r})
from common import *
import human
B = np.load({str(d / 'basis.npz')!r}); V = human.shape(B, json.load(open({str(d / 'w.json')!r}))['weights'])
k = 1.3 * V + [.2, .1, .3]
T = [q for q in B['F'].tolist() if max(q) < 13380]
human.new_mesh('scan', k[:13380], T)
at = np.argsort(-V[:13380, 2])[:4000][::400].tolist() + [int(V[:13380, 1].argmin())]
json.dump({{'points': [{{'base': i, 'target': k[i].tolist()}} for i in at]}}, open({str(d / 'pairs.json')!r}, 'w'))
z = np.load({str(HERE / 'data/face_landmarks.npz')!r})
json.dump({{'points': [{{'base': i, 'target': k[i].tolist()}} for i in at[:-1]] + [{{'base': n, 'target': (z['b'][i] @ k[z['tri'][i]]).tolist()}} for n, i in (('nose tip', 4), ('Chin', 152))]}}, open({str(d / 'pairs_head.json')!r}, 'w'))
np.savez({str(d / 'truth.npz')!r}, V=V)  # the result comes back at the base's size
""")
            m3d("run", d / "wt.py", "--save", d / "scan.blend")
            m3d("export", d / "scan.blend", d / "scan.obj")
            neg = json_file("neg.json", {"weights": {"macro/caucasian-female-old": -.2}})
            no = [m3d("wrap", "--base", d / "basis.npz", "--weights", neg, "--target", d / "scan.obj", "--pairs", d / "pairs_head.json", "--out", d / "wr0.npz"), m3d("face-fit", "--basis", d / "basis.npz", "--views", d / "fv.json", "--fixed", neg, "--out", d / "ff0")]
            if any(x[0] != 2 for x in no) or "negative" not in no[0][1]["error"] or "negative" not in no[1][1]["error"] and (d / "fv.json").is_file():
                return False, ("a negative macro weight", no)
            c, r = m3d("wrap", "--base", d / "basis.npz", "--target", d / "scan.obj", "--pairs", d / "pairs_head.json", "--out", d / "wr.npz")
            (d / "wc.py").write_text(f"""import sys, json, numpy as np
a, t = np.load({str(d / 'wr.npz')!r})['V'], np.load({str(d / 'truth.npz')!r})['V']
X, Y = a[13380:], t[13380:]
h = t[:13380][:, 2] > np.quantile(t[:13380, 2], .9)
e = np.linalg.norm((a[:13380] - a[:13380][h].mean(0)) - (t[:13380] - t[:13380][h].mean(0)), axis=1)[h] * 1000
eye = np.load({str(d / 'basis.npz')!r}); g = [k for k in eye.files if 'eye' in k and k.startswith('vg_helper')]
s = [np.ptp(a[eye[k]], 0)[0] / np.ptp(t[eye[k]], 0)[0] for k in g]
assert np.median(e) < 4 and all(.85 < x < 1.15 for x in s), (float(np.median(e)), s, g)
""")
            c2, r2 = m3d("run", d / "wc.py")
            json_file("wb.json", {"params": {"torso__torso-scale-horiz-incr": .8}})
            (d / "wk.py").write_text(f"""import sys, json, numpy as np
sys.path.insert(0, {str(HERE / 'bl')!r})
import human
B = np.load({str(d / 'basis_t.npz')!r}); a = np.load({str(d / 'wr2.npz')!r})['V'][:13380]; t = human.shape(B, {{'torso/torso-scale-horiz-incr': .8}})[:13380]
k = t[:, 2] < np.quantile(t[:, 2], .6)
assert np.abs(a[k] - t[k]).max() < 1e-4, np.abs(a[k] - t[k]).max()
""")
            m3d("human", "basis", d / "basis_t.npz", "--groups", "torso")
            c3, r3 = m3d("wrap", "--base", d / "basis_t.npz", "--weights", d / "wb.json", "--only", "head", "--target", d / "scan.obj", "--pairs", d / "pairs_head.json", "--out", d / "wr2.npz")
            c4, r4 = m3d("run", d / "wk.py")
            return c == c2 == c3 == c4 == 0, (r2.get("error"), r3.get("error"), r4.get("error"))
        test("wrap: follows a scan of another size, eyes included", wrapped)

        def fit():
            # a face well away from the base, or fitting could only make it worse
            w = json_file("wf.json", {"weights": {"nose/nose-hump-incr": .7, "chin/chin-width-incr": .7, "mouth/mouth-scale-horiz-incr": .6, "head/head-oval": .8, "head/head-scale-vert-incr": .35, "eyebrows/eyebrows-trans-down": .6, "forehead/forehead-trans-backward": .6, "eyes/l-eye-trans-in": .5, "eyes/r-eye-trans-in": .5}})
            z = m3d("human", "create", d / "hf.blend", "--basis", d / "basis.npz", "--weights", w, "--look", d / "look.json")[1]["eye_centre"]
            C = {}
            for n, az in (("front", 2), ("left", 35), ("right", -33), ("between", 17)):
                t = math.radians(az)
                tgt = [0, z[1] + .06, z[2] - .01]
                e = [tgt[0] + 1.2 * math.sin(t), tgt[1] - 1.2 * math.cos(t), tgt[2]]
                fw, rt = [-math.sin(t), math.cos(t), 0], [math.cos(t), math.sin(t), 0]
                R = [rt, [0, 0, -1], fw]
                C[n] = {"size": [768, 768], "f": 2500, "R": R, "t": [-sum(R[i][j] * e[j] for j in range(3)) for i in range(3)]}
            (d / "fc.json").write_text(json.dumps({"cameras": C}))
            m3d("shots", d / "hf.blend", "--out", d / "face", "--cameras", d / "fc.json", "--looks", "studio", "--samples", 32)
            (d / "fv.json").write_text(json.dumps([{"name": n, "image": f"face/{n}__studio.png"} for n in C]))
            V = json.loads((d / "fv.json").read_text())
            V[3]["held_out"] = True
            c9, r9 = m3d("face-fit", "--basis", d / "basis.npz", "--views", json_file("fv2.json", V), "--out", d / "ff2")
            if c9 or "held_out" not in r9 or any(k.split("/")[0] in ("macro", "torso", "arms") for k in json.loads((d / "ff2/weights.json").read_text())["weights"]):
                return False, r9
            V[3]["points"] = {k: p for k, p in json.loads((d / "ff2/points.json").read_text())[V[3]["name"]].items() if p}
            c8, r8 = m3d("face-fit", "--basis", d / "basis.npz", "--views", json_file("fv8.json", V), "--out", d / "ff8", "--detector-bias", 0)
            r1 = m3d("face-fit", "--basis", d / "basis.npz", "--views", d / "fv8.json", "--out", d / "ff81")[1]
            h8, h1 = ((x.get("held_out") or {}).get(V[3]["name"], {}).get("at_your_own_points", {}) for x in (r8, r1))
            if h8.get("base") != h1.get("base"):
                return False, ("the same head has two scores at the same hand-marked points", h8, h1)
            if not any("another place of the skin" in w for w in r8["warnings"]) or any("another place of the skin" in w for w in r9["warnings"]):
                return False, ("jaw points set by hand on a turned head", r8["warnings"], r9["warnings"])
            if c8 or not h8.get("fitted") or h8["points"] < 10 or h8["fitted"] >= h8["base"] or r8["views"][V[0]["name"]]["misfit_pct_of_eye_span"] == r9["views"][V[0]["name"]]["misfit_pct_of_eye_span"]:
                return False, ("without the detector's correction", h8, h1, r8)
            (d / "asbase.py").write_text("""import json, sys
import numpy as np
basis, marks, cams, name, views, out = sys.argv[-6:]
B, z, J = np.load(basis), np.load(marks), json.load(open(cams))
c, V = J.get("cameras", J)[name], B["V"].astype(float)
X = np.einsum("lk,lkd->ld", z["b"], V[z["tri"]]) - [0, 0, V[:13380, 2].min()]
Y = X @ np.array(c["R"]).T + c["t"]
uv = Y[:, :2] / Y[:, 2:] * c["f"] + c["pp"]
W = json.load(open(views))
W[3]["points"] = {str(i): uv[i].tolist() for i in range(0, 478, 30)}
json.dump(W, open(out, "w"))
""")  # hand-marked points that say the base, while the detector says the fitted head
            m3d("run", d / "asbase.py", "--", d / "basis.npz", HERE / "data/face_landmarks.npz", d / "ff2/cameras.json", V[3]["name"], d / "fv2.json", d / "fv10.json")
            rx = m3d("face-fit", "--basis", d / "basis.npz", "--views", d / "fv10.json", "--out", d / "ff10")[1]
            hx = (rx.get("held_out") or {}).get(V[3]["name"], {})
            if not hx.get("verdict", "").startswith("NO BETTER") or hx.get("verdict_by") != "at_your_own_points" or not hx["verdict_of_all_points"].startswith("the fit helps"):
                return False, ("hand-marked points and the detector disagree", hx, rx.get("error"))
            (d / "seen.py").write_text("""import json, sys
import numpy as np
basis, marks, fit, name, views, said = sys.argv[-6:]
B, z, W = np.load(basis), np.load(marks), json.load(open(fit + "/weights.json"))["weights"]
c, V = json.load(open(fit + "/cameras.json"))["cameras"][name], B["V"].astype(float)
for i, n in enumerate(B["names"]):
    V = V + W.get(str(n), 0) * B["D"][i]
X = np.einsum("lk,lkd->ld", z["b"], V[z["tri"]]) - [0, 0, V[:13380, 2].min()]
Y = X @ np.array(c["R"]).T + c["t"]
uv = Y[:, :2] / Y[:, 2:] * c["f"] + c["pp"]
P = json.load(open(views))[3]["points"]
e = np.median([np.linalg.norm(uv[int(i)] - p) for i, p in P.items()]) / (c["f"] * np.linalg.norm(X[33] - X[263]) / Y[:, 2].mean()) * 100
assert abs(e / float(said) - 1) < .1, (e, said)
""")  # the saved camera shows what the verdict went by
            c7, r7 = m3d("run", d / "seen.py", "--", d / "basis.npz", HERE / "data/face_landmarks.npz", d / "ff10", V[3]["name"], d / "fv10.json", hx["at_your_own_points"]["fitted"])
            if c7:
                return False, ("the saved camera is not the one of the verdict", r7)
            c, r = m3d("face-fit", "--basis", d / "basis.npz", "--views", d / "fv.json", "--out", d / "ff")
            turns = [r["views"][n]["turn_deg"] for n in C]
            if not any("mm35" in w for w in r["warnings"]):
                return False, r["warnings"]
            mis = max(v["misfit_pct_of_eye_span"]["eyes"] for v in r["views"].values())
            return c == 0 and all(abs(x - y) < 5 for x, y in zip(turns, (2, 35, -33, 17))) and mis < 2.5, (turns, mis, r.get("error"))
        test("face-fit: recovers head turns on a rendered face", fit)

        def painted():
            P = d / "pose.json"
            V = json_file("pv.json", [{"camera": "az000", "image": "posed/az000__studio.png"}])
            c, r = m3d("project", d / "h.blend", d / "pp1.blend", "--views", V, "--cameras", d / "posed/cameras.json", "--object", "body", "--size", 512, "--pose", P)
            c2, r2 = m3d("project", d / "h.blend", d / "pp2.blend", "--views", V, "--cameras", d / "posed/cameras.json", "--object", "body", "--size", 512)
            (d / "rest.py").write_text("import bpy,sys\nbpy.ops.wm.open_mainfile(filepath=sys.argv[-1])\nr=next(o for o in bpy.data.objects if o.type=='ARMATURE')\nassert all((b.matrix_basis.to_translation().length+abs(b.matrix_basis.to_quaternion().angle))<1e-4 for b in r.pose.bones)\n")
            c3, r3 = m3d("run", d / "rest.py", "--", d / "pp1.blend")
            c4, r4 = m3d("lights", d / "h.blend", "--ref", d / "posed/az000__studio.png", "--cameras", d / "posed/cameras.json", "--camera", "az000", "--pose", P, "--out", d / "pl.json")
            c5, r5 = m3d("lights", d / "h.blend", "--ref", d / "posed/az000__studio.png", "--cameras", d / "posed/cameras.json", "--camera", "az000", "--out", d / "pl2.json")
            return c == c3 == c4 == 0 and r["painted"] > 1.05 * r2["painted"] and r4["error_of_255"] < r5["error_of_255"], (r.get("painted"), r2.get("painted"), r3.get("error"), r4.get("error_of_255", r4), r5.get("error_of_255", r5))
        test("project and lights: a posed picture is met by the posed body", painted)

        def refusals():
            W = json.loads((d / "ff2/weights.json").read_text())
            k = next(n for n in W["weights"] if "/l-" in n)
            W["weights"][k] += .3
            shutil.copytree(d / "ff2", d / "ff3", dirs_exist_ok=True)
            (d / "ff3/weights.json").write_text(json.dumps(W))
            c, r = m3d("face-refine", "--basis", d / "basis.npz", "--views", d / "fv2.json", "--fit", d / "ff3", "--out", d / "fr3", "--rounds", 1)
            (d / "white.py").write_text("import bpy,sys\no=bpy.data.images.new('o',768,768,alpha=True)\no.pixels=[1.]*(768*768*4)\no.filepath_raw=sys.argv[-1];o.file_format='PNG';o.save()\n")
            m3d("run", d / "white.py", "--", d / "white.png")
            V = json.loads((d / "fv.json").read_text())[:1]
            V[0]["ignore"] = "white.png"
            c2, r2 = m3d("face-fit", "--basis", d / "basis.npz", "--views", json_file("fv4.json", V), "--out", d / "ff4")
            c3, r3 = m3d("face-refine", "--basis", d / "basis.npz", "--views", d / "fv2.json", "--fit", d / "ff", "--out", d / "fr4", "--rounds", 1)
            if c3 != 2 or "already fitted" not in r3["error"]:
                return False, r3
            return c == 2 and "asym" in r["error"] and c2 == 2 and "fewer than 6" in r2["error"], (r, r2)
        test("face tools: an uneven fit is not evened out silently, and masked places are no evidence", refusals)

        def small():  # the face of a standing figure is a tenth of the picture or less
            code = f"""import sys
sys.path.insert(0, {str(HERE / 'host')!r})
from util import *
im = over(imread({str(d / 'face/front__studio.png')!r}), 150).astype(np.uint8); L = landmarks(im); rng = np.random.default_rng(0)
for f in (.1, .05):
    s = f * 3000 / np.ptp(L[:, 1]); q = cv2.resize(im, None, fx=s, fy=s, interpolation=cv2.INTER_AREA)
    g = np.clip(cv2.resize(rng.normal(130, 25, (12, 9, 3)), (2200, 3000), interpolation=cv2.INTER_CUBIC), 0, 255).astype(np.uint8)
    assert landmarks(g) is None, 'a face in an empty picture'
    g[300:300 + q.shape[0], 900:900 + q.shape[1]] = q
    P = landmarks(g); assert P is not None, f
    e = np.median(np.linalg.norm(P - (L * s + [900, 300]), axis=1)) / (f * 3000)
    assert e < .01, (f, e)
"""
            import m3d as M
            q = subprocess.run(M.python_for("numpy opencv-python-headless mediapipe") + ["-c", code], capture_output=True, text=True)
            return q.returncode == 0, q.stderr[-500:]
        test("face tools: the small face of a full figure is found, and none where there is none", small)

        def masked():
            (d / "half.py").write_text("import bpy,sys\no=bpy.data.images.new('o',768,768,alpha=True)\no.pixels=[1.]*(768*1536)+[0.,0.,0.,1.]*(768*384)\no.filepath_raw=sys.argv[-1];o.file_format='PNG';o.save()\n")
            m3d("run", d / "half.py", "--", d / "half.png")
            x = ["compare", "--ref", d / "face/front__studio.png", "--render", d / "face/front__studio.png", "--face", "--out", d / "half"]
            f0, f1 = m3d(*x)[1]["face"], m3d(*x, "--ignore", d / "half.png")[1]["face"]
            for f in (f0, f1):  # a picture against itself
                if f["shape_only_pct_of_eye_span"] > .02 or any(abs(q["model_is_pct"]) > .2 for q in f["largest_ratio_gaps"]):
                    return False, f
            shutil.copytree(d / "face", d / "face_l", dirs_exist_ok=True)
            j = json.loads((d / "face_l/cameras.json").read_text())
            for q in j["files"].values():
                q["light"] = "0123456789abcdef"
            (d / "face_l/cameras.json").write_text(json.dumps(j))
            for n, f in (("near", .01), ("off", .3)):  # the lamps of one turned picture stood a little, or much, to the side
                shutil.copytree(d / "face", d / f"face_{n}", dirs_exist_ok=True)
                j = json.loads((d / "face/cameras.json").read_text())
                s = j["files"]["left__studio.png"]["stage"]
                s[0] += f * s[3]
                (d / f"face_{n}/cameras.json").write_text(json.dumps(j))
            x = lambda n, *o: m3d("compare", "--ref", d / "face/front__studio.png", "--render", d / n / "front__studio.png", "--jitter", d / n / "left__studio.png", d / n / "between__studio.png", "--face", "--out", d / "half_l", *o)[1]
            x("face"); shutil.copy(d / "half_l/report.json", d / "half_l0.json")
            ch = [{k: v["verdict"] for k, v in x(n, "--prev", d / "half_l0.json")["change"].items()} for n in ("face", "face_l", "face_near", "face_off")]
            if ch[0]["face"] != "no change beyond noise" or ch[2]["face"] != "no change beyond noise" or "light" not in ch[3]["face"] or "light" not in ch[1]["face"] or ch[1]["iou"] != "no change beyond noise":
                return False, ("a face score across two lights", ch)
            return "points_under_ignore" not in f0 and f1["points_under_ignore"] > 50 and "mouth" in f0["by_feature_pct"] and "mouth" not in f1["by_feature_pct"], (f0, f1)
        test("compare: what the ignore mask hides says nothing about the face", masked)

        def single():
            V = json.loads((d / "fv.json").read_text())[:1]
            p = json.loads((d / "ff/points.json").read_text())["front"]
            V[0].update(mm35=99.6, mm35_sigma=.03, points={"nose tip": p["nose tip"], "5": [p["nose tip"][0], p["nose tip"][1] - 12]})
            c, r = m3d("face-fit", "--basis", d / "basis.npz", "--views", json_file("fv5.json", V), "--out", d / "ff5")
            c2, r2 = m3d("face-refine", "--basis", d / "basis.npz", "--views", d / "fv5.json", "--fit", d / "ff5", "--look", d / "look.json", "--out", d / "fr5", "--rounds", 2)
            if c or c2:
                return False, (r.get("error"), r2)
            m3d("face-fit", "--basis", d / "basis.npz", "--views", d / "fv5.json", "--out", d / "ff5s", "--point-sigma", 8)
            shutil.copytree(d / "ff5", d / "ff5t", dirs_exist_ok=True)
            shutil.copy(d / "ff5s/settings.json", d / "ff5t/settings.json")  # the same start, the points trusted less
            V[0]["points"] = {k: [x, p["nose tip"][1] + 1.1 * (y - p["nose tip"][1])] for k, (x, y) in p.items()}  # 42 marks of a longer face: two equal runs differ by 1, these pull by 4
            far = []
            for k, fit, marks in (("none", "ff5", {}), ("exact", "ff5", V[0]["points"]), ("rough", "ff5t", V[0]["points"])):
                m3d("face-refine", "--basis", d / "basis.npz", "--views", json_file("fv5b.json", [{**V[0], "points": marks}]), "--fit", d / fit, "--look", d / "look.json", "--out", d / f"{k}_r", "--rounds", 1)
                far.append(json.loads((d / f"{k}_r/round1/weights.json").read_text())["weights"])
            far = [sum(abs(x.get(n, 0) - far[0].get(n, 0)) for n in {*x, *far[0]}) for x in far[1:]]  # how far the marks pull
            if far[1] > .6 * far[0]:
                return False, ("marks known to be rough pull as hard as exact ones", far)
            f = json.loads((d / "fr5/cameras.json").read_text())["cameras"]["front"]["f"]
            n = r2["rounds"][0]["views (flow: median and p90, % of the eye span)"]["front"]["points_held"]
            return r2["judged_by"] == "the fitted views" and any("no held-out" in w for w in r2["warnings"]) and abs(math.log(f / 2500)) < .1 and n == len(json.loads((d / "ff5/points.json").read_text())["front"]) + 1, (r2["judged_by"], r2["warnings"], f, n)
        test("face-refine: one photo is called unproven, its known lens holds, and every hand point counts", single)

        def again():
            (d / "far.py").write_text(f"""import sys, json
sys.path.insert(0, {str(HERE / 'bl')!r})
from common import *
import human
B = np.load({str(d / 'basis.npz')!r})
base, T, *X = (human.shape(B, json.load(open(p))['weights'])[:13380] for p in sys.argv[-4:])
top = T[:, 2] > np.quantile(T[:, 2], .93)
f = top & (T[:, 1] < np.median(T[top, 1]))
def off(x):  # after removing place, turn and size, which a photo does not settle
    a, g = x[f] - x[f].mean(0), T[f] - T[f].mean(0)
    U, s, W = np.linalg.svd(a.T @ g)
    return float(np.median(np.linalg.norm(a @ U @ W * s.sum() / (a ** 2).sum() - g, axis=1))) * 1000
e = [off(x) for x in (base, *X)]
print('mm: base, fit, refined', e)
assert e[2] < e[1] < e[0], e
""")
            c, r = m3d("face-refine", "--basis", d / "basis.npz", "--views", d / "fv2.json", "--fit", d / "ff2", "--look", d / "look.json", "--out", d / "fr", "--rounds", 3)
            if c or json.loads((d / "fr/look_bald.json").read_text())["hair"]["density"]:
                return False, r
            c, r2 = m3d("run", d / "far.py", "--", json_file("w0.json", {"weights": {}}), d / "wf.json", d / "ff2/weights.json", d / "fr/weights.json")
            return c == 0 and r["judged_by"] == "held-out views" and r["from_rounds"][0] > 0, (r["rounds"], r2.get("error"))
        test("face-refine: brings the shape nearer to the truth, not only to the pictures", again)

        def beard():
            (d / "beard.py").write_text(f"""import sys, json, numpy as np
from pathlib import Path
sys.path.insert(0, {str(HERE / 'bl')!r})
from common import *
import human
d = Path(sys.argv[-1]); B = np.load(d / "basis.npz"); X = human.shape(B, json.load(open(d / "wf.json"))["weights"])
X[:, 2] -= X[:human.NBODY, 2].min()  # the rendered person stands on the ground
L = human.landmark_points(X)
V, C, rng = json.load(open(d / "fv2.json")), json.load(open(d / "face/cameras.json"))["cameras"], np.random.default_rng(1)
L = L[[132, 172, 136, 176, 152, 400, 365, 397, 361, 426, 287, 17, 57, 206]]
for v in V:
    i = bpy.data.images.load(str(d / v["image"])); w, h = i.size; a = np.array(i.pixels[:], np.float32).reshape(h, w, 4)
    p = project(C[v["name"]], L)[0]; p[:, 1] = h - p[:, 1]; c = p.mean(0); y, x = np.mgrid[:h, :w] + .5
    # inside the convex hull: on the inner side of every edge
    s = sorted(set(map(tuple, p))); H = []
    for q in (s, s[::-1]):
        K = []
        for r in q:
            while len(K) > 1 and (K[-1][0] - K[-2][0]) * (r[1] - K[-2][1]) - (K[-1][1] - K[-2][1]) * (r[0] - K[-2][0]) <= 0: K.pop()
            K.append(r)
        H += K[:-1]
    m = np.ones((h, w), bool)
    for (x0, y0), (x1, y1) in zip(H, H[1:] + H[:1]): m &= (x1 - x0) * (y - y0) - (y1 - y0) * (x - x0) > 0
    n = rng.random((h // 8 + 1, w // 8 + 1)).repeat(8, 0).repeat(8, 1)[:h, :w]
    was = a.copy(); a[m] = np.stack([n * .6] * 3 + [n * 0 + 1], 2)[m]
    skin = (was[..., 0] > was[..., 2] + .1) & m
    assert skin.sum() > .5 * m.sum() > .01 * h * w, ("the beard is not on the face", v["name"], int(skin.sum()), int(m.sum()))
    k = np.ones((h, w, 4), np.float32); k[..., :3] = m[..., None]
    for t, z in (("beard", a), ("chin", k)):
        o = bpy.data.images.new(t, w, h, alpha=True); o.pixels.foreach_set(z.astype(np.float32).ravel()); o.filepath_raw = str(d / (v["name"] + "_" + t + ".png")); o.file_format = "PNG"; o.save()
    v["image"], v["ignore"] = v["name"] + "_beard.png", v["name"] + "_chin.png"
json.dump(V, open(d / "fvb.json", "w"))
""")
            c, r = m3d("run", d / "beard.py", "--", d)
            if c:
                return False, r
            # what is masked must not count at all: two different beards, one answer, to the last bit
            code = f"""import sys, numpy as np
sys.path.insert(0, {str(HERE / 'host')!r}); import face_refine as f
r = np.random.default_rng(0); import cv2
tex = lambda: cv2.GaussianBlur(r.integers(0, 255, (400, 400, 3), np.uint8), (0, 0), 3) * 1
ren = cv2.normalize(tex(), None, 0, 255, cv2.NORM_MINMAX); photo = np.roll(ren, 2, 1); known = np.ones((400, 400), bool); known[220:, 100:300] = False
X = np.array([[-1, -1, 0], [1, -1, 0], [1, 1, 0], [-1, 1, 0]], float); F = np.array([[0, 1, 2, 3], [3, 2, 1, 0]])
def go(noise, known):
    q = photo.copy(); q[220:, 100:300] = noise
    class cam: R, t, lf = np.diag([1., -1, -1]), np.array([0., 0, 4]), np.log(800.)
    return f.samples(q, ren, known.copy(), known, X, F, np.ones(2, bool), np.zeros(2, bool), cam, np.array([200., 200]), 500, np.random.default_rng(1))
same = lambda a, b: all(np.array_equal(a[k], b[k]) for k in a)
u, v = (r.integers(0, 255, (180, 200, 3)) for _ in "ab")
assert same(go(u, known), go(v, known)), "the beard pulls"
for k in (.37, .81, 1.3):  # and none of it may bleed over the edge of the mask when the crop changes size
    p, q = photo.copy(), photo.copy(); p[220:, 100:300], q[220:, 100:300] = u, v; n = (round(380 * k), round(390 * k))
    (a, s), (b, t), (c, _), (e, _) = (f.crop_photo(z, g, (10, 5, 390, 395), n, k) for z, g in ((p, ~known), (q, ~known), (p, None), (q, None)))
    assert np.array_equal(a, b) and np.array_equal(s, t) and .7 < s.mean() < .95, ("bleeds", k, s.mean())
    assert np.abs(a.astype(int) - c)[s].max() < 40 and not np.array_equal(c, e), "the crop is not the photo"
assert not same(go(u, known | True), go(v, known | True)), "this test sees nothing"
"""
            import m3d as M
            q = subprocess.run(M.python_for("numpy scipy opencv-python-headless") + ["-c", code], capture_output=True, text=True)
            if q.returncode:
                return False, q.stderr[-600:]
            c, r = m3d("face-refine", "--basis", d / "basis.npz", "--views", d / "fvb.json", "--fit", d / "ff2", "--look", d / "look.json", "--out", d / "frb", "--rounds", 1)  # a second round scatters
            if c:
                return False, r
            c, r2 = m3d("run", d / "far.py", "--", json_file("w0.json", {"weights": {}}), d / "wf.json", d / "ff2/weights.json", d / "frb/weights.json")
            return c == 0, (r["rounds"], r2.get("error"))
        test("face-refine: a masked beard does not pull at the skin beside it", beard)

        def shades():  # the profile is lost in the crop that goes to `lights`, so the photo itself is asked
            import struct
            import zlib
            V = json.loads((d / "fv2.json").read_text())
            s, k = (d / V[0]["image"]).read_bytes(), b"cICP" + bytes((12, 13, 0, 1))
            (d / "wide.png").write_bytes(s[:33] + struct.pack(">I", 4) + k + struct.pack(">I", zlib.crc32(k)) + s[33:])
            V = json_file("fvw.json", [{**V[0], "image": "wide.png"}, *V[1:]])
            r = [m3d("face-fit", "--basis", d / "basis.npz", "--views", V, "--out", d / "ffw"), m3d("face-refine", "--basis", d / "basis.npz", "--views", V, "--fit", d / "ff2", "--look", d / "look.json", "--out", d / "frw", "--rounds", 1)]
            return all(c == 2 and "camera srgb" in x.get("error", "") for c, x in r), r
        test("face-fit and face-refine: a photo in wide colours is refused", shades)

        def lost_outline():  # "drop": ["outline"] has to let go of the detector's outline points too
            V, n = json.loads((d / "fv5.json").read_text()), []
            for k, drop in (("a", []), ("b", ["outline"])):
                r = m3d("face-refine", "--basis", d / "basis.npz", "--views", json_file(f"fvd{k}.json", [{**V[0], "drop": drop}]), "--fit", d / "ff5", "--look", d / "look.json", "--out", d / f"frd{k}", "--rounds", 1)[1]
                if not r.get("ok"):
                    return False, r
                n.append(r["rounds"][0]["views (flow: median and p90, % of the eye span)"]["front"]["points_held"])
            return n[1] < n[0] - 5, n
        test("face-refine: a dropped outline holds nothing", lost_outline)

        def aside():  # a face near the edge of a wide picture is seen from another side than the lens axis says
            z = json.loads((d / "fc.json").read_text())["cameras"]["front"]
            up = math.radians(13)
            X = [[1, 0, 0], [0, math.cos(up), -math.sin(up)], [0, math.sin(up), math.cos(up)]]
            R = [[sum(X[i][k] * z["R"][k][j] for k in range(3)) for j in range(3)] for i in range(3)]
            t = [sum(X[i][k] * z["t"][k] for k in range(3)) for i in range(3)]
            m3d("shots", d / "hf.blend", "--out", d / "aside", "--cameras", json_file("as.json", {"cameras": {"front": {"size": [2200, 2200], "f": 2500, "R": R, "t": t}}}), "--looks", "studio", "--samples", 32)
            for n, image, size in (("asf", "aside", 2200), ("asc", "face", 768)):  # off the centre, and the same head in the middle
                c, r = m3d("face-fit", "--basis", d / "basis.npz", "--views", json_file(f"{n}.json", [{"name": "front", "image": f"{image}/front__studio.png", "mm35": 2500 * math.hypot(36, 24) / math.hypot(size, size), "mm35_sigma": .03}]), "--out", d / n)
                if c:
                    return False, r
            (d / "aside.py").write_text(f"""import json, sys
sys.path.insert(0, {str(HERE / 'host')!r})
from face_fit import *
ang = lambda c: np.degrees(turn(facing(Cam(np.array(c["R"]), np.array(c["t"]), 0.))))
Z = np.load({str(d / 'basis.npz')!r})
eye = np.array(sys.argv[-1].split(","), float)
def near(c): return {{"R": c["R"], "t": (np.array(c["R"]) @ eye + c["t"]).tolist()}}
A, B, C, D = (ang(near(json.load(open(p))["cameras"]["front"])) for p in sys.argv[-5:-1])
print(A, B, C, D)
assert (abs(A - B) < (.001, .001, .05)).all(), "the same view has two directions"
assert abs(C - D).max() < 1.5, "a face off the centre is fitted from another side than the same face in the middle"
""")
            import m3d as M
            eye = m3d("human", "create", d / "hf2.blend", "--basis", d / "basis.npz", "--weights", d / "wf.json", "--look", d / "look.json")[1]["eye_centre"]
            q = subprocess.run(M.python_for("numpy scipy opencv-python-headless") + [str(d / "aside.py"), str(d / "fc.json"), str(d / "as.json"), str(d / "asf/cameras.json"), str(d / "asc/cameras.json"), ",".join(map(str, eye))], capture_output=True, text=True)
            return q.returncode == 0, q.stdout[-300:] + q.stderr[-500:]
        test("face-fit: a face off the centre is taken from the side it is seen from", aside)


if __name__ == "__main__":
    raise SystemExit(main(more))
