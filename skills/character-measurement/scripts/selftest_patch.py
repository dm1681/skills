# /// script
# requires-python = ">=3.12"
# dependencies = ["numpy>=2", "scipy>=1.13", "pillow>=10", "open3d>=0.19", "mapbox-earcut>=1.0"]
# ///
"""Self-test for the patch contract on a synthetic textured sphere with a spike.

  uv run selftest_patch.py [--keep DIR]

Builds a closed, UV-mapped sphere GLB with a sharp spike on its front, selects
the spike with a recipe, fills it in chart and in disk mode, and asserts that
every fill passes check.py's patch contract (outside bytes identical, no new
open edges, no new slivers or creases), removes the spike, and writes a second
primitive with its own material and texture. Then stitches a differently
tessellated, differently textured sphere's front onto a plain sphere through a
seam plane and asserts the result is closed and passes the same contract.
Exits non-zero on any failure.
"""
import argparse
import io
import json
import struct
import sys
import tempfile
from pathlib import Path

import numpy as np
from PIL import Image

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import check as chk  # noqa: E402
import meshkit as mk  # noqa: E402
import patch  # noqa: E402


def sphere_glb(path, n_lat=60, n_lon=120, spike=True, radius=0.1, tint=(0, 0, 0)):
    """A textured UV sphere about (0, 1.6, 0) in glTF space; glTF +Z is the rig's
    front (-Y) under the -Y front axis, where the optional spike sits."""
    lat = np.linspace(0, np.pi, n_lat + 1)
    lon = np.linspace(0, 2 * np.pi, n_lon + 1)
    P, UV = [], []
    for i, a in enumerate(lat):
        for j, b in enumerate(lon):
            r = radius
            x, y, z = r * np.sin(a) * np.cos(b), r * np.cos(a), r * np.sin(a) * np.sin(b)
            P.append((x, y + 1.6, z))
            UV.append((j / n_lon, i / n_lat))
    P, UV = np.array(P), np.array(UV)
    if spike:
        # glTF +Z maps to rig -Y (the front): push a small cap near the equator out
        d = np.linalg.norm((P - [0, 1.6, 0]) / 0.1 - [0, 0, 1], axis=1)
        P[d < 0.08] += np.array([0, 0, 0.012])[None] * (1 - d[d < 0.08, None] / 0.08)
    F = []
    W = n_lon + 1
    for i in range(n_lat):
        for j in range(n_lon):
            a, b, c, d = i * W + j, i * W + j + 1, (i + 1) * W + j, (i + 1) * W + j + 1
            if i > 0:
                F.append((a, c, b))
            if i < n_lat - 1:
                F.append((b, c, d))
    F = np.array(F, np.uint32)
    # outward winding check (CCW seen from outside)
    cen = P[F].mean(1) - [0, 1.6, 0]
    nrm = np.cross(P[F[:, 1]] - P[F[:, 0]], P[F[:, 2]] - P[F[:, 0]])
    flip = (nrm * cen).sum(1) < 0
    F[flip] = F[flip][:, [0, 2, 1]]
    N = (P - [0, 1.6, 0])
    N /= np.linalg.norm(N, axis=1, keepdims=True)
    img = np.zeros((128, 256, 3), np.uint8)
    yy, xx = np.mgrid[0:128, 0:256]
    img[..., 0] = 120 + (xx // 16 % 2) * 60 + tint[0]
    img[..., 1] = 100 + (yy // 16 % 2) * 60 + tint[1]
    img[..., 2] = 180 + tint[2]
    buf = io.BytesIO()
    Image.fromarray(img).save(buf, format="PNG")
    png = buf.getvalue()
    parts = [png, P.astype(np.float32).tobytes(), N.astype(np.float32).tobytes(),
             UV.astype(np.float32).tobytes(), F.tobytes()]
    views, binb = [], b""
    for k, pbytes in enumerate(parts):
        pad = (-len(binb)) % 4
        binb += b"\0" * pad
        v = {"buffer": 0, "byteOffset": len(binb), "byteLength": len(pbytes)}
        if k in (1, 2, 3):
            v["target"] = 34962
        if k == 4:
            v["target"] = 34963
        views.append(v)
        binb += pbytes
    js = {"asset": {"version": "2.0"}, "scene": 0, "scenes": [{"nodes": [0]}], "nodes": [{"mesh": 0}],
          "meshes": [{"primitives": [{"attributes": {"POSITION": 0, "NORMAL": 1, "TEXCOORD_0": 2},
                                      "indices": 3, "material": 0, "mode": 4}]}],
          "materials": [{"name": "skin", "pbrMetallicRoughness": {"baseColorTexture": {"index": 0},
                                                                 "metallicFactor": 0.0}}],
          "textures": [{"source": 0, "sampler": 0}], "samplers": [{}],
          "images": [{"bufferView": 0, "mimeType": "image/png", "name": "tex.png"}],
          "accessors": [
              {"bufferView": 1, "componentType": 5126, "count": len(P), "type": "VEC3",
               "min": P.min(0).tolist(), "max": P.max(0).tolist()},
              {"bufferView": 2, "componentType": 5126, "count": len(P), "type": "VEC3"},
              {"bufferView": 3, "componentType": 5126, "count": len(P), "type": "VEC2"},
              {"bufferView": 4, "componentType": 5125, "count": int(F.size), "type": "SCALAR"}],
          "bufferViews": views, "buffers": [{"byteLength": len(binb)}]}
    jb = json.dumps(js).encode()
    jb += b" " * ((-len(jb)) % 4)
    binb += b"\0" * ((-len(binb)) % 4)
    with open(path, "wb") as f:
        f.write(struct.pack("<III", 0x46546C67, 2, 12 + 8 + len(jb) + 8 + len(binb)))
        f.write(struct.pack("<II", len(jb), 0x4E4F534A))
        f.write(jb)
        f.write(struct.pack("<II", len(binb), 0x004E4942))
        f.write(binb)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--keep")
    a = ap.parse_args()
    d = Path(a.keep or tempfile.mkdtemp(prefix="cm_patch_test_"))
    d.mkdir(parents=True, exist_ok=True)
    base = d / "sphere_spike.glb"
    sphere_glb(base)
    B = patch.Base(str(base))
    # the sphere's centre in the rig frame is the chart pivot
    c = B.frame.to_rig(np.array([[0.0, 1.6, 0.0]]))[0]
    R = float(np.median(np.hypot(B.V[:, 0] - c[0], B.V[:, 1] - c[1])))
    recipe = {"chart": {"type": "cylinder", "pivot": [float(c[0]), float(c[1])]},
              "steps": [{"op": "chart_box", "theta": [-25, 25], "z": [c[2] - 0.15, c[2] + 0.15]},
                        {"op": "height", "rel": "chart", "min_mm": R * 1000 + 8, "max_mm": 1e9},
                        {"op": "grow", "rings": 2}, {"op": "fix_pinches"}]}
    faces, chart, log = patch.run_recipe(B, recipe)
    info, loops, _ = patch.analyse(B, faces, chart)
    info.pop("_crossings", None)
    (d / "patch.json").write_text(json.dumps({"faces": faces.tolist(), "chart": chart.to_json()}))
    failures = []

    def expect(cond, what):
        print(("ok   " if cond else "FAIL ") + what, file=sys.stderr)
        if not cond:
            failures.append(what)

    expect(len(faces) > 20, f"recipe selects the spike ({len(faces)} faces)")
    expect(info["fillable"] and len(loops) == 1, "one simple rim loop on the chart")
    spike_h = chart.to_chart(B.V)[1].max() * 1000
    for mode in ("chart", "disk"):
        out = d / f"filled_{mode}.glb"
        rep = patch.run_fill(B, d / "patch.json", out, {"mode": mode})
        v = rep["check"]
        expect(v["verdict"] == "PASS", f"{mode}: check.py patch contract PASS")
        expect(v["bytes_outside_identical"]["verdict"] == "PASS", f"{mode}: outside bytes identical")
        expect(v["boundary_delta"]["value"] == 0, f"{mode}: no open edges")
        g = mk.GLB(str(out))
        expect(len(g.prims) == 2, f"{mode}: the fill is a second primitive")
        expect(len(g.js["images"]) == 2 and len(g.js["materials"]) == 2, f"{mode}: own material and texture")
        V2 = B.frame.to_rig(g.P)
        new = np.arange(g.prims[1]["v0"], g.prims[1]["v0"] + g.prims[1]["nv"])
        h_new = chart.to_chart(V2[new])[1].max() * 1000
        expect(h_new < spike_h - 5, f"{mode}: spike removed (peak {spike_h:.1f} -> {h_new:.1f} mm from the axis)")
        r = chk.check(str(base), str(out), patch=str(d / "patch.json"))
        expect(r["verdict"] == "PASS", f"{mode}: standalone check.py agrees")
    # Deliberate violations on copies of the positive fixtures.
    g.js["meshes"][0]["primitives"][0]["material"] = 1
    wrong = d / "wrong_material.glb"
    g.save(wrong)
    expect(chk.check(base, wrong, patch=d / "patch.json")["verdict"] == "FAIL",
           "reject a changed material binding outside the patch")
    np.save(d / "far.npy", np.full((1, 3), 100.0))
    expect(chk.check(base, base, target=d / "far.npy")["verdict"] == "FAIL",
           "target cannot pass with no edited faces")
    interleaved = d / "interleaved.glb"
    g = mk.GLB(base)
    view = g.add_view(np.c_[g.view(0), g.view(1), g.view(2)].astype("<f4").tobytes(), target=34962)
    g.js["bufferViews"][view]["byteStride"] = 32
    for i, offset in enumerate((0, 12, 24)):
        g.js["accessors"][i].update(bufferView=view, byteOffset=offset)
    g.save(interleaved)
    g = mk.GLB(interleaved)
    original = g.digest_except_geometry()
    g.view(0)[0, 0] += 1
    expect(g.digest_except_geometry() == original, "interleaved position edit permitted")
    g.view(2)[:, 0] = 1 - g.view(2)[:, 0]
    expect(g.digest_except_geometry() != original, "interleaved UV edit detected")

    # stitch: the front of a finer, tinted sphere onto a plain one
    plain, part = d / "sphere_plain.glb", d / "sphere_part.glb"
    sphere_glb(plain, n_lat=200, n_lon=400, spike=False)
    sphere_glb(part, n_lat=150, n_lon=300, spike=False, radius=0.1004, tint=(60, -40, -60))
    Bp = patch.Base(str(plain))
    c = Bp.frame.to_rig(np.array([[0.0, 1.6, 0.0]]))[0]
    Rr = float(np.median(np.linalg.norm(Bp.V - c, axis=1)))
    (d / "seams.json").write_text(json.dumps({"planes": [{"point": (c + [0, -0.5 * Rr, 0]).tolist(),
                                                           "normal": [0, -1, 0]}]}))
    out = d / "stitched.glb"
    rep = patch.run_stitch(Bp, part, d / "seams.json", out, {"gap_mm": 40, "reach_mm": 200})
    v = rep["check"]
    expect(v["verdict"] == "PASS", "stitch: check.py patch contract PASS")
    expect(v["boundary_delta"]["value"] == 0, "stitch: closed (no open edges)")
    expect(v["bytes_outside_identical"]["verdict"] == "PASS", "stitch: outside bytes identical")
    g = mk.GLB(str(out))
    expect(len(g.prims) == 3 and len(g.js["materials"]) == 3, "stitch: scaffold, part and seam primitives")
    expect(len(rep["bands"]) == 1, "stitch: one band")
    print(json.dumps({"pass": not failures, "failed": failures, "out": str(d)}))
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()
