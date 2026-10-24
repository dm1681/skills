# /// script
# requires-python = ">=3.12"
# dependencies = [
#   "torch>=2.7", "torchvision>=0.22", "dreamsim>=0.2.1", "lpips>=0.1.4", "timm>=1.0",
#   "numpy>=2", "scipy>=1.13", "open3d>=0.19", "opencv-python>=4.10", "pillow>=10",
#   "rtmlib>=0.0.16", "onnxruntime>=1.20", "rembg>=2.0.60",
# ]
# [tool.uv.sources]
# torch = { index = "pytorch-cu128" }
# torchvision = { index = "pytorch-cu128" }
# [[tool.uv.index]]
# name = "pytorch-cu128"
# url = "https://download.pytorch.org/whl/cu128"
# explicit = true
# ///
"""Sweep one parameterised shape edit over many variants in a single call, so an
agent spends one turn per idea instead of one turn per attempt.

  sweep.py run --base BASE.glb --edit EDIT.py --params PARAMS.json --out DIR
               [--front-axis=AXIS] [--config CFG --evidence STAGE_DIR]
               [--rules RULES.json] [--target T] [--self-intersect]
               [--views front,q_left,q_right] [--top N] [--write-best]

EDIT.py defines
    def region(ctx): -> GLB rows the edit may move            (optional)
    def apply(ctx, **params): -> new rig-frame positions, all rows (V, 3),
                                 or a dict {row: xyz}; ctx.V is the base, never modify it
ctx carries V, N (rig frame), F, UV, groups (UV-seam copies), frame, mk (meshkit),
np, rows (from region()), target (points, when --target is given) and log (a dict
the edit may fill; it is copied into the report).

PARAMS.json is a list of dicts, or {"grid": {"name": [values, ...], ...}}.

Per variant: apply -> seam copies synced -> render-free checks (check.py rules)
-> renders through the gate's head cameras (clay, back-face, studio) -> visible
back-face pixels -> paired face screen (with --config/--evidence). Variants that
fail the render-free checks are not rendered. Writes DIR/report.json (ranked) and
DIR/sheet.png (base on top, one row per variant), and with --write-best the top
variant's GLB, with UVs, indices and textures byte-identical to the base.
"""
import argparse
import importlib.util
import itertools
import json
import sys
import time
from contextlib import redirect_stdout
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import bclient  # noqa: E402
import check as chk  # noqa: E402
import meshkit as mk  # noqa: E402


class Ctx:
    pass


def load_edit(path):
    spec = importlib.util.spec_from_file_location("cm_edit", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    if not hasattr(mod, "apply"):
        raise SystemExit(f"{path}: needs def apply(ctx, **params)")
    return mod


def variants(params_path):
    p = json.loads(Path(params_path).read_text())
    if isinstance(p, dict) and "grid" in p:
        keys = list(p["grid"])
        return [dict(zip(keys, vals)) for vals in itertools.product(*(p["grid"][k] for k in keys))]
    return list(p)


def sync_seams(V_new, V_base, groups):
    """Every UV-seam copy of a moved vertex gets the same position (no cracks)."""
    moved = np.flatnonzero(np.any(V_new != V_base, axis=1))
    if not len(moved):
        return V_new, moved, 0
    pos = {}
    for r in moved:
        pos[groups[r]] = V_new[r]
    members = np.flatnonzero(np.isin(groups, list(pos)))
    synced = 0
    for r in members:
        p = pos[groups[r]]
        if np.any(V_new[r] != p):
            V_new[r] = p
            synced += 1
    return V_new, np.flatnonzero(np.any(V_new != V_base, axis=1)), synced


def red_px(path):
    a = np.asarray(Image.open(path).convert("RGBA")).astype(int)
    return int(((a[..., 0] > 200) & (a[..., 1] < 60) & (a[..., 3] > 0)).sum())


def head_cams(evidence, views):
    side = Path(evidence) / "renders" / "r_head.json"
    if not side.exists():
        raise SystemExit(f"{side} not found: sweeps render through the gate's own head cameras")
    js = json.loads(side.read_text())
    return {v: dict(js["views"][v], view=v, res=js["views"][v].get("res", js.get("res")))
            for v in views if v in js["views"]}


def font(sz):
    for f in ("C:/Windows/Fonts/segoeui.ttf", "C:/Windows/Fonts/arial.ttf",
              "/System/Library/Fonts/Supplemental/Arial.ttf"):
        try:
            return ImageFont.truetype(f, sz)
        except OSError:
            pass
    return ImageFont.load_default()


def contact_sheet(rows, cols, out, cell=256):
    """rows: [(label_lines, [png or None per col])]."""
    lab_w = 300
    W, H = lab_w + cell * len(cols), 28 + cell * len(rows)
    sheet = Image.new("RGB", (W, H), (18, 18, 22))
    d = ImageDraw.Draw(sheet)
    for j, c in enumerate(cols):
        d.text((lab_w + j * cell + 6, 6), c, fill=(230, 230, 235), font=font(15))
    for i, (lines, pngs) in enumerate(rows):
        y = 28 + i * cell
        d.rectangle([0, y, lab_w - 1, y + cell - 1], fill=(30, 30, 36))
        for k, ln in enumerate(lines[:12]):
            d.text((8, y + 6 + k * 20), str(ln)[:44], fill=(235, 235, 240), font=font(14))
        for j, p in enumerate(pngs):
            if p and Path(p).exists():
                im = Image.open(p).convert("RGB")
                k = cell / max(im.size)            # crops are small: scale up to fill the cell
                im = im.resize((max(1, round(im.width * k)), max(1, round(im.height * k))), Image.LANCZOS)
                sheet.paste(im, (lab_w + j * cell, y))
            d.rectangle([lab_w + j * cell, y, lab_w + (j + 1) * cell - 1, y + cell - 1], outline=(70, 70, 80))
    sheet.save(out)
    return str(out)


def run(a):
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    edit = load_edit(a.edit)
    vs = variants(a.params)
    rules = {**chk.RULES, **(json.loads(Path(a.rules).read_text()) if a.rules else {})}
    report = {"base": a.base, "edit": a.edit, "variants": [], "timing_s": {}}
    t0 = time.time()
    with redirect_stdout(sys.stderr):
        srv = bclient.Server(a.blender, log=str(out / "server.log"))
    try:
        ms = bclient.MeshSession(srv, a.base, a.front_axis, workdir=out / "session")
        ctx = Ctx()
        ctx.V, ctx.N, ctx.F, ctx.UV = ms.V, ms.N, ms.g.F, ms.g.UV
        ctx.groups = mk.coincident_rows(ms.g.P)
        ctx.frame, ctx.mk, ctx.np, ctx.log = ms.frame, mk, np, {}
        ctx.target = None
        if a.target:
            d = np.load(a.target, allow_pickle=False)
            ctx.target = d["points"] if hasattr(d, "files") else d
        ctx.rows = np.asarray(edit.region(ctx)) if hasattr(edit, "region") else None
        cams = head_cams(a.evidence, a.views.split(",")) if a.evidence else {}
        looks = [("clay", "workbench"), ("backface", "cycles"), ("studio", "cycles")]
        cols = [f"{v} {lk}" for v in cams for lk, _ in looks]
        fs = None
        if a.config and a.evidence:
            with redirect_stdout(sys.stderr):
                import face_screen
                fs = face_screen.FaceScreen(ms, a.config, a.evidence, out / "face", a.face_threshold)
        report["timing_s"]["setup"] = round(time.time() - t0, 1)

        # Crop every shot to the edit region: a 12 mm repair is invisible in a
        # whole-head thumbnail. The box comes from projecting the region (or the
        # first variant's moved rows) through each gate camera.
        crop_rows = ctx.rows
        if crop_rows is None and vs:
            first = edit.apply(ctx, **vs[0])
            Vt = ms.V.copy()
            if isinstance(first, dict):
                for r, p in first.items():
                    Vt[int(r)] = p
            else:
                Vt = np.array(first, dtype=np.float64)
            crop_rows = np.flatnonzero(np.any(Vt != ms.V, axis=1))
        borders = {}
        for v, cam in cams.items():
            res = cam.get("res") or [1024, 1024]
            b = ms.project(crop_rows, cam) if crop_rows is not None and len(crop_rows) else None
            if b and not a.full_frame:
                cx, cy = (b[0] + b[2]) / 2, (b[1] + b[3]) / 2
                half = max(64.0, 0.75 * max(b[2] - b[0], b[3] - b[1]))
                borders[v] = [max(0, int(cx - half)), max(0, int(cy - half)),
                              min(res[0], int(cx + half)), min(res[1], int(cy + half))]
        report["crops"] = borders

        def shots_for(tag):
            sh = []
            for v, cam in cams.items():
                for lk, eng in looks:
                    s_ = dict(camera=cam, look=lk, engine=eng, samples=16,
                              res=cam.get("res") or [1024, 1024], out=str(out / tag / f"{v}_{lk}.png"))
                    if v in borders:
                        s_["border"] = borders[v]
                    sh.append(s_)
            return sh

        ms.reset()
        base_shots = shots_for("base")
        if cams:
            ms.render(base_shots)
        base_red = {v: red_px(str(out / "base" / f"{v}_backface.png")) for v in cams}
        sheet_rows = [(["BASE", *(f"backface {v}: {n}px" for v, n in base_red.items())],
                       [s["out"] for s in base_shots])]

        for i, params in enumerate(vs):
            t = time.time()
            tag = f"v{i:03d}"
            ctx.log = {}
            res = edit.apply(ctx, **params)
            V = ms.V.copy()
            if isinstance(res, dict):
                for r, p in res.items():
                    V[int(r)] = p
            else:
                V = np.array(res, dtype=np.float64)
            V, moved, synced = sync_seams(V, ms.V, ctx.groups)
            if ctx.rows is not None:
                stray = np.setdiff1d(moved, np.r_[ctx.rows, np.flatnonzero(np.isin(ctx.groups, ctx.groups[ctx.rows]))])
            else:
                stray = np.zeros(0, np.int64)
            N = ms.N.copy()
            ring = np.unique(ms.g.F[mk.faces_touching(ms.g.F, moved)]) if len(moved) else moved
            if len(ring):
                N[ring] = mk.vertex_normals(V, ms.g.F, ring)
            entry = {"id": tag, "params": params, "moved": int(len(moved)), "seam_copies_synced": synced,
                     "outside_region_moved": int(len(stray)), "edit_log": ctx.log}
            fast = chk.vertex_checks(ms.V, V, ms.g.F, moved, rules, self_intersect=a.self_intersect,
                                     target=ctx.target)
            entry["checks"] = fast
            entry["fast_verdict"] = "FAIL" if (len(stray) or any(c.get("verdict") == "FAIL"
                                                                for c in fast.values())) else "PASS"
            pngs = [None] * len(cols)
            if entry["fast_verdict"] == "PASS" or a.render_failed:
                ms.set(V, N)
                sh = shots_for(tag)
                if cams:
                    ms.render(sh)
                    pngs = [s["out"] for s in sh]
                    entry["visible_backface_px"] = {v: red_px(str(out / tag / f"{v}_backface.png")) for v in cams}
                    entry["backface_delta_px"] = sum(entry["visible_backface_px"][v] - base_red[v] for v in cams)
                if fs is not None:
                    entry["face"] = fs.screen(V, N, moved)
                if a.write_all:
                    entry["glb"] = write_variant(ms, V, N, moved, out / f"{tag}.glb")
            entry["s"] = round(time.time() - t, 2)
            report["variants"].append(entry)
            label = [tag, *(f"{k}={v}" for k, v in params.items()),
                     f"fast {entry['fast_verdict']} moved {entry['moved']}"]
            if "backface_delta_px" in entry:
                label.append(f"backface d {entry['backface_delta_px']:+d}px")
            if "face" in entry:
                f = entry["face"]
                label.append(f"face {f['verdict']} {f.get('mean_delta', '')}")
            sheet_rows.append((label, pngs))
            print(f"[sweep] {tag} {entry['fast_verdict']} {entry['s']}s", file=sys.stderr)

        ranked = sorted(report["variants"], key=rank_key)
        report["ranking"] = [v["id"] for v in ranked]
        top = ranked[: a.top]
        report["sheet"] = contact_sheet([sheet_rows[0]] + [r for r in sheet_rows[1:]
                                                           if r[0][0] in {v["id"] for v in top}],
                                        cols or ["(no evidence: no renders)"], out / "sheet.png")
        if a.write_best and ranked and ranked[0]["fast_verdict"] == "PASS":
            best = ranked[0]
            ctx.log = {}
            res = edit.apply(ctx, **best["params"])
            V = ms.V.copy()
            if isinstance(res, dict):
                for r, p in res.items():
                    V[int(r)] = p
            else:
                V = np.array(res, dtype=np.float64)
            V, moved, _ = sync_seams(V, ms.V, ctx.groups)
            N = ms.N.copy()
            ring = np.unique(ms.g.F[mk.faces_touching(ms.g.F, moved)])
            N[ring] = mk.vertex_normals(V, ms.g.F, ring)
            report["best_glb"] = write_variant(ms, V, N, moved, out / f"best_{best['id']}.glb")
        report["timing_s"]["total"] = round(time.time() - t0, 1)
    finally:
        srv.close()
    (out / "report.json").write_text(json.dumps(report, indent=2, default=str))
    return report


def rank_key(v):
    """PASS first; then fewest new visible back-face pixels; then face screen
    (BETTER < SAME < UNAFFECTED < WORSE); then the target fraction."""
    face_order = {"BETTER": 0, "SAME": 1, "UNAFFECTED": 1, "NOT_RUN": 2, "WORSE": 3}
    tgt = v.get("checks", {}).get("target", {}).get("fraction", 0.0)
    return (v["fast_verdict"] != "PASS", v.get("backface_delta_px", 10 ** 9),
            face_order.get(v.get("face", {}).get("verdict"), 2), -tgt)


def write_variant(ms, V_rig, N_rig, moved, path):
    """Positions and normals for the moved rows and their 1-ring, written into a
    copy of the base GLB's buffers: everything else stays byte-identical."""
    g = mk.GLB(ms.g.path)
    ring = np.unique(ms.g.F[mk.faces_touching(ms.g.F, moved)]) if len(moved) else moved
    g.set_positions(ms.frame.from_rig(V_rig[moved]), moved)
    if len(ring):
        n = ms.frame.vec_from_rig(N_rig[ring])
        g.set_normals(n / np.maximum(np.linalg.norm(n, axis=1, keepdims=True), 1e-20), ring)
    g.save(str(path))
    return str(path)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--base", required=True)
    r.add_argument("--edit", required=True)
    r.add_argument("--params", required=True)
    r.add_argument("--out", required=True)
    r.add_argument("--front-axis", default="-Y", choices=tuple(mk.FRONT_ROT))
    r.add_argument("--config")
    r.add_argument("--evidence", help="gate evidence folder: its cameras and face scores")
    r.add_argument("--rules")
    r.add_argument("--target", help=".npz with 'points' (rig frame) or .npy")
    r.add_argument("--self-intersect", action="store_true")
    r.add_argument("--views", default="front,q_left,q_right")
    r.add_argument("--top", type=int, default=8)
    r.add_argument("--write-best", action="store_true")
    r.add_argument("--write-all", action="store_true")
    r.add_argument("--render-failed", action="store_true")
    r.add_argument("--full-frame", action="store_true", help="render whole head shots, not region crops")
    r.add_argument("--face-threshold", type=float, default=0.0015)
    r.add_argument("--blender")
    a = ap.parse_args()
    rep = run(a)
    summary = {k: rep[k] for k in ("sheet", "ranking", "timing_s") if k in rep}
    summary["top"] = [{k: v for k, v in x.items() if k in ("id", "params", "fast_verdict", "moved",
                                                            "backface_delta_px", "face", "s")}
                      for x in sorted(rep["variants"], key=rank_key)[: a.top]]
    if "best_glb" in rep:
        summary["best_glb"] = rep["best_glb"]
    summary["report"] = str(Path(a.out) / "report.json")
    print(json.dumps(summary, indent=2, default=str))


if __name__ == "__main__":
    main()
