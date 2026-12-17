"""Say what lies under pixels of a shot: the object, the point on its surface and the nearest vertex.

  pick MODEL --cameras shots/cameras.json --camera front --at 412,530 --at 600,522
Give the cameras.json beside the picture you read the pixel from, and the --pose and --hide of that `shots` run.
The xyz is in metres in the world: use it in `camera points`, or as the target side of a `wrap` pair;
`vertex` is the base side of a pair when MODEL is the human base: the nearest of the object's own vertices, where rig and
shape keys put it, or null when the object has none (a curve) or a modifier makes or renumbers vertices (mirror, array, bevel, thickness).
Where the ray meets a cut-out material (hair cards), the `parts` picture beside the cameras decides whether that pixel is a hole;
without one the answer is "ambiguous", with what lies along the ray.
"""
import argparse, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
from common import *


BENDS = {"ARMATURE", "CAST", "CLOTH", "CORRECTIVE_SMOOTH", "CURVE", "DISPLACE", "HOOK", "LAPLACIANDEFORM", "LAPLACIANSMOOTH", "LATTICE", "MESH_CACHE", "MESH_DEFORM", "SHRINKWRAP", "SIMPLE_DEFORM", "SMOOTH", "SOFT_BODY", "SURFACE_DEFORM", "WARP", "WAVE"}
SAME = BENDS | {"COLLISION", "DATA_TRANSFER", "NORMAL_EDIT", "TRIANGULATE", "UV_PROJECT", "UV_WARP", "VERTEX_WEIGHT_EDIT", "VERTEX_WEIGHT_MIX", "VERTEX_WEIGHT_PROXIMITY", "WEIGHTED_NORMAL"}  # every vertex keeps its number


def cage(o):
    """An object's own vertices in the world, bent as in the picture but not subdivided; None when they cannot be told apart."""
    live = [m for m in o.modifiers if m.show_viewport and m.type not in SAME and not (m.type == "NODES" and m.node_group and m.node_group.name.startswith("Smooth by Angle"))]
    if o.type != "MESH" or not len(o.data.vertices) or any(m.type not in ("SUBSURF", "MULTIRES") for m in live):
        return None
    off = live
    for m in off:
        m.show_viewport = False
    bpy.context.view_layer.update()
    V = Arrays(o).V
    for m in off:
        m.show_viewport = True
    bpy.context.view_layer.update()
    return V if len(V) == len(o.data.vertices) else None


def same_eye(p, q):
    """Whether two cameras put every point on the same pixel."""
    if not p or not q:
        return False
    flat = lambda c: np.array([c.get("f") or 0, c.get("ortho_px_per_m") or 0, *np.ravel(c["R"]), *c["t"], *(c.get("pp") or [x / 2 for x in c["size"]]), *c["size"]], float)
    return bool(np.abs(flat(p) - flat(q)).max() <= 1e-6)


def cut_out(m):
    """Whether a material has holes: the same rule by which `shots` draws them in the `parts` picture."""
    b = next(iter(shaders(m)), None)
    return bool(b) and b.inputs["Alpha"].is_linked and b.inputs["Transmission Weight"].default_value <= .5


def main():
    ap = argparse.ArgumentParser(prog="pick", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("model")
    ap.add_argument("--cameras", required=True)
    ap.add_argument("--camera", required=True)
    ap.add_argument("--at", action="append", required=True, help="x,y in pixels of that camera's image")
    ap.add_argument("--pose", help="as for shots: a file or JSON of joint turns")
    ap.add_argument("--hide", default="", help="as for shots: objects left out of the picture, separated by commas")
    a = ap.parse_args(argv())
    j = json.loads(Path(a.cameras).read_text(encoding="utf-8"))
    cams = j.get("cameras") or {"ref": j}
    if a.camera not in cams:
        raise SystemExit(f"no camera {a.camera!r}; have {sorted(cams)}")
    c = cams[a.camera]
    R, t, (w, h) = np.array(c["R"]), np.array(c["t"]), c["size"]
    pp = np.array(c.get("pp") or (w / 2, h / 2))
    from mathutils.bvhtree import BVHTree
    obs, hide = load(a.model), {n.strip() for n in a.hide.split(",")} - {""}
    if hide - set(bpy.data.objects.keys()):
        raise SystemExit(f"no object {sorted(hide - set(bpy.data.objects.keys()))}; have {sorted(o.name for o in obs)}")
    for n in hide:
        bpy.data.objects[n].hide_render = True
    obs = [o for o in obs if not o.hide_render]
    given = json.loads(Path(a.pose).read_text(encoding="utf-8") if Path(a.pose).is_file() else a.pose) if a.pose else {}
    if given:
        pose_rig(given, strands=False)
    sha, pose, warn = hashlib.sha256(Path(a.model).read_bytes()).hexdigest(), pose_of(obs, given), []
    seen = [r for n, r in j.get("files", {}).items() if n.split("__")[0] == a.camera and "pose" in r and "hide" in r]
    same = [r for r in seen if r.get("sha256") == sha]
    if same and not any(r["pose"] == pose and {n.strip() for n in r["hide"].split(",")} - {""} == hide for r in same):
        raise SystemExit(f"the pictures of camera {a.camera!r} show this model in another pose or with other objects hidden, so a pixel there is another point here: pass the --pose and --hide of that shots run (hidden there: {sorted({r['hide'] for r in same})})")
    old = sorted(n for n, r in j.get("files", {}).items() if n.split("__")[0] == a.camera and (r.get("sha256") != sha or r.get("pose") != pose or {x.strip() for x in r.get("hide", "").split(",")} - {""} != hide))
    if same and old:
        warn.append(f"{old} show another file, pose or choice of hidden objects than this: do not read pixels off them")
    if seen and not same:
        warn.append("the pictures beside these cameras show another file than MODEL: a pixel read from them may lie on something else here")
    if strand_objects():
        warn.append("hair strands are not hit: the answer is what lies under them")
    other = sorted(n for n, r in j.get("files", {}).items() if n.split("__")[0] == a.camera and not same_eye(r.get("camera"), c))
    if other:
        warn.append(f"{other} were taken through another camera of this name, so a pixel read from them is not this one: render them again with these cameras")
    A, cages = [Arrays(o) for o in obs], {}
    holes = [np.array([cut_out(m) for m in x.mats] or [False]) for x in A]
    shown, rec = None, j.get("files", {}).get(f"{a.camera}__parts.png", {})
    if same_eye(rec.get("camera"), c) and rec.get("sha256") == sha and rec.get("pose") == pose and {n.strip() for n in rec.get("hide", "").split(",")} - {""} == hide and rec.get("colours") and (f := Path(a.cameras).resolve().parent / f"{a.camera}__parts.png").is_file():
        g = bpy.data.images.load(str(f))
        g.colorspace_settings.name = "Non-Color"
        if tuple(g.size) == (w, h):
            shown = np.empty(w * h * 4, np.float32)
            g.pixels.foreach_get(shown)
            shown = np.round(shown.reshape(h, w, 4)[::-1, :, :3] * 255)
    B = [BVHTree.FromPolygons(x.V.tolist(), x.T.tolist()) for x in A]
    out = []
    for s in a.at:
        p = np.array([float(v) for v in s.split(",")])
        if c.get("ortho_px_per_m"):
            o, d = R.T @ (np.r_[(p - pp) / c["ortho_px_per_m"], 0] - t), R[2]
        else:
            o, d = -R.T @ t, R.T @ np.r_[(p - pp) / c["f"], 1]
        d, way = d / np.linalg.norm(d), []  # what the ray meets, up to the first thing without holes
        while len(way) < 100:
            hits = [(q[3], i, np.array(q[0]), q[2]) for i, b in enumerate(B) if (q := b.ray_cast(Vector(o), Vector(d)))[0]]
            if not hits:
                break
            _, i, x, k = min(hits, key=lambda q: q[0])
            way.append((i, x, bool(holes[i][min(int(A[i].PM[A[i].TP[k]]), len(holes[i]) - 1)])))
            if not way[-1][2]:
                break
            o = x + d * 1e-5
        else:
            way.append(None)
        if not way:
            out.append({"px": p.tolist(), "hit": None})
            continue
        if way[0][2]:
            seen = None
            if shown is not None and 0 <= p[0] < w and 0 <= p[1] < h:
                c3 = shown[int(p[1]), int(p[0])]
                seen = next((n for n, v in rec["colours"].items() if abs(c3 - np.array(v)).max() < 2), "nothing")
            if seen == "nothing":
                out.append({"px": p.tolist(), "hit": None})
                continue
            fits = [q for q in way if q and seen in (None, A[q[0]].name)]
            if seen is None or len(fits) != 1:
                out.append({"px": p.tolist(), "hit": "ambiguous", **({"object": seen} if seen else {}), "along_the_ray": [{"object": A[q[0]].name, "xyz": np.round(q[1], 5).tolist()} for q in way if q][:8],
                            "why": "several layers of this cut-out object lie here" if seen else "a cut-out material may have a hole here: render `parts` with these cameras and pass the cameras.json of that run"})
                continue
            way = fits
        i, x, _ = way[0]
        n = A[i].name
        if n not in cages:
            cages[n] = cage(bpy.data.objects[n])
        V = cages[n]
        k = int(np.linalg.norm(V - x, axis=1).argmin()) if V is not None else None
        out.append({"px": p.tolist(), "object": n, "xyz": np.round(x, 5).tolist(), "vertex": k, "vertex_off_mm": None if k is None else round(1000 * float(np.linalg.norm(V[k] - x)), 2)})
    result({"ok": all("xyz" in q for q in out), "points": out, **({"warnings": warn} if warn else {})})


guarded(main)
