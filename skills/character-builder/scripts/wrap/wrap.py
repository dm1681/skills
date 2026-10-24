# /// script
# requires-python = ">=3.10"
# dependencies = ["numpy>=1.26", "scipy>=1.11", "pillow>=10", "open3d>=0.18"]
# ///
"""Wrap a Character Creator base mesh onto a generated character: the GLB stage.

  wrap.py init WS --target T.glb --target-front=+X --base BASE.glb [--base-front=-Y]
                  [--reference REF.png ...] [--hair-mask MASK.npy] [--set NAME=JSON ...]
  wrap.py label WS        label the target's faces (skin, hair, features, trim, outfit,
                          accessories, paint); head renders + MediaPipe for the face
  wrap.py align WS        similarity ICP base skin -> target skin; topology regions
  wrap.py fit WS [--marks] [--out NAME]   non-rigid wrap (stage stiffness schedule)
  wrap.py landmarks WS    render the first wrap, pair its landmarks with the target's
  wrap.py fair WS         fair sharp creases in the chest band (fair_region=chest)
  wrap.py write WS        the naked wrap GLB + the round-trip files (handoff/)
  wrap.py bake WS         project the target's colours onto the base skin tiles
                          (fills, de-lighting, paint removal, seams, iris colour)
  wrap.py composite WS [--onto MODEL.glb --out OUT.glb]
                          layer the target's hair, outfit, trim and accessories on top
                          (--onto: on another model in the base GLB's world, e.g. the
                          posed export of the finished CC5 character, for the gate)
  wrap.py run WS [--from STEP] [--to STEP]   the steps above in order
  wrap.py preview WS [--glb LABEL=GLB ...]   close-up renders for judging (README.md)
  wrap.py set WS NAME=JSON ...   change parameters (see README.md)
  wrap.py show WS         inputs, parameters (* = set), derived values, outputs

Front axes use '=' (--target-front=-Y): argparse reads a bare -Y as an option.
Every step reads and writes inside the workspace WS and records what it did in
WS/wrap.json. Nothing in the code is project-specific: inputs come from arguments.
"""
import argparse
import json
import sys
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from wrapkit.ws import PARAMS, Workspace  # noqa: E402

STEPS = ["label", "align", "fit0", "landmarks", "fit", "fair", "write", "bake", "composite"]


def parse_set(items):
    out = {}
    for it in items or []:
        k, v = it.split("=", 1)
        if k not in PARAMS:
            raise SystemExit(f"unknown parameter {k!r} (see README.md)")
        try:
            out[k] = json.loads(v)
        except json.JSONDecodeError:
            out[k] = v
    return out


# ------------------------------------------------------------------------ steps

def cmd_init(a):
    ws = Workspace(a.ws, create=True)
    ws.cfg["inputs"] = {"target": str(Path(a.target).resolve()), "target_front": a.target_front,
                        "base": str(Path(a.base).resolve()), "base_front": a.base_front,
                        "reference": [str(Path(r).resolve()) for r in (a.reference or [])],
                        "hair_mask": str(Path(a.hair_mask).resolve()) if a.hair_mask else None}
    ws.cfg["params"].update(parse_set(a.set))
    from wrapkit.models import Base
    b = Base(ws.input("base"), a.base_front)
    ws.set_derived("base", b.describe())
    ws.save()
    print(json.dumps(ws.cfg["derived"]["base"]["roles"], indent=1))
    print("workspace", ws.root)


def cmd_set(a):
    ws = Workspace(a.ws)
    ws.cfg["params"].update(parse_set(a.items))
    ws.save()
    print(json.dumps(ws.cfg["params"], indent=1))


def cmd_show(a):
    ws = Workspace(a.ws)
    print("inputs:", json.dumps(ws.cfg["inputs"], indent=1))
    print("parameters (* = set in wrap.json):")
    for k, (d, step, doc) in PARAMS.items():
        v = ws.param(k)
        print(f"  {'*' if k in ws.cfg['params'] else ' '} {step:9s} {k:20s} {json.dumps(v)}")
    d = {k: v for k, v in ws.cfg["derived"].items() if k != "base"}
    print("derived:", json.dumps(d, indent=1))
    print("outputs:", json.dumps(ws.cfg["outputs"], indent=1))


def load_target(ws):
    from wrapkit.models import Target
    return Target(ws.input("target"), ws.input("target_front"))


def load_base(ws):
    from wrapkit.models import Base
    return Base(ws.input("base"), ws.input("base_front"))


def cmd_label(a):
    from wrapkit import labels as lb, landmarks as lm
    ws = Workspace(a.ws)
    ws.begin("label")
    T = load_target(ws)
    hair = None
    if ws.input("hair_mask", required=False):
        hair = np.load(ws.input("hair_mask")).astype(bool)
        if hair.shape != (len(T.F),):
            raise SystemExit(f"hair mask has {hair.shape} entries, target has {len(T.F)} faces")
    skin, _, _ = lb.colour_classes(T, ws, hair)
    flags = {k: np.zeros(len(T.F), bool) for k in ("in_oval", "in_feature", "in_lips")}
    finfo = {}
    if not a.no_landmarks:
        cj, lj = ws.p("lmk", "target_cams.json"), ws.p("lmk", "target_lmk.json")
        if cj.exists() and lj.exists() and not a.rerender and \
                all(v["glb"] == str(Path(ws.input("target")).resolve()) for v in json.loads(cj.read_text()).values()):
            cams, lmk = json.loads(cj.read_text()), json.loads(lj.read_text())
            print("landmarks: reusing", cj.parent)
        else:
            cams, lmk = lm.target_views(ws, T, skin & ~hair if hair is not None else skin)
        flags, finfo = lm.target_face_flags(T, cams, lmk, ws)
    lab, info = lb.label(T, ws, flags, finfo, hair)
    np.save(ws.p("labels.npy"), lab)
    np.savez(ws.p("face_flags.npz"), in_oval=flags["in_oval"], in_feature=flags["in_feature"], in_lips=flags["in_lips"],
             target_eyes=finfo.get("target_eyes", np.full((2, 3), np.nan)),
             chin_z=finfo.get("chin_z", np.nan), iris_r=finfo.get("iris_r", np.nan))
    lb.preview(T, lab, ws.p("previews", "labels.png"))
    ws.set_output("labels", ws.p("labels.npy"))
    ws.set_output("face_flags", ws.p("face_flags.npz"))
    ws.set_output("labels_preview", ws.p("previews", "labels.png"))
    ws.set_derived("labels", info)
    print(json.dumps(info, indent=1))
    ws.end(info["faces"])


def cmd_align(a):
    from wrapkit import align as al, regions
    ws = Workspace(a.ws)
    ws.begin("align")
    T, base = load_target(ws), load_base(ws)
    labels = np.load(ws.output("labels"))
    Tm, info = al.similarity_icp(base, T, labels, ws)
    X0 = al.apply(Tm, base.S_V)
    reg, rinfo = regions.compute(base, ws)
    np.savez(ws.p("align.npz"), Tm=Tm, X0=X0, F=base.S_F, row2s=base.row2s, fsel=base.fsel)
    regions.save(ws.p("regions.npz"), reg)
    ws.set_output("align", ws.p("align.npz"))
    ws.set_output("regions", ws.p("regions.npz"))
    ws.set_derived("align", info)
    ws.set_derived("regions", rinfo)
    print(json.dumps(info, indent=1))
    print(json.dumps(rinfo, indent=1))
    ws.end({"after_mm_p50_p90_p99": info["after_mm_p50_p90_p99"], "scale": info["scale"]})


def _target_eyes(ws, marks=None):
    if marks is not None and "target_eyes" in marks:
        te = np.asarray(marks["target_eyes"])
        if np.isfinite(te).any():
            return te
    if ws.has_output("face_flags"):
        return np.load(ws.output("face_flags"))["target_eyes"]
    return None


def cmd_fit(a):
    from wrapkit import nicp, regions
    ws = Workspace(a.ws)
    out = a.out or ("fit" if a.marks else "fit0")
    ws.begin(out)
    T = load_target(ws)
    labels = np.load(ws.output("labels"))
    d = np.load(ws.output("align"))
    reg = regions.load(ws.output("regions"))
    marks = dict(np.load(ws.output("marks"))) if a.marks else None
    X, X0, info = nicp.fit(ws, T, labels, d["X0"], d["F"], reg, marks, _target_eyes(ws, marks))
    np.savez(ws.p(f"{out}.npz"), V=X, F=d["F"], row2s=d["row2s"], fsel=d["fsel"], X0=X0)
    ws.set_output(out, ws.p(f"{out}.npz"))
    from wrapkit import preview
    preview.fit_overlay(T, labels, X, d["F"], ws.p("previews", f"{out}_overlay.png"))
    ws.set_output(f"{out}_overlay", ws.p("previews", f"{out}_overlay.png"))
    ws.set_derived(out, {"residual_mm_p50_p90": info["residual_mm_p50_p90"], "marks": bool(a.marks),
                         "last": info["log"][-1]})
    print("residual mm p50/p90:", json.dumps(info["residual_mm_p50_p90"]))
    ws.end(info["residual_mm_p50_p90"])


def cmd_landmarks(a):
    from wrapkit import landmarks as lm, regions, write as wr
    ws = Workspace(a.ws)
    ws.begin("landmarks")
    T = load_target(ws)
    labels = np.load(ws.output("labels"))
    d = np.load(ws.output(a.src))
    al = np.load(ws.output("align"))
    reg = regions.load(ws.output("regions"))
    tmp = ws.p("lmk", f"{a.src}_wrap.glb")
    wr.write(ws, load_base(ws), al["Tm"], d["V"], d["X0"], reg, T.frame, tmp)
    cams, lmk, st = lm.wrap_views(ws, tmp, T.frame)
    tcams = json.loads(ws.p("lmk", "target_cams.json").read_text())
    tlmk = json.loads(ws.p("lmk", "target_lmk.json").read_text())
    s_al = float(np.cbrt(np.linalg.det(al["Tm"][:3, :3])))
    marks, summary = lm.lift_pairs(ws, T, labels, d["V"], d["X0"], d["F"], reg, s_al, tlmk, tcams, cams, lmk, st)
    np.savez(ws.p("marks.npz"), **marks)
    ws.set_output("marks", ws.p("marks.npz"))
    ws.set_derived("landmarks", summary)
    print(json.dumps(summary, indent=1))
    ws.end(summary)


def cmd_fair(a):
    from wrapkit import nicp, regions
    ws = Workspace(a.ws)
    ws.begin("fair")
    d = dict(np.load(ws.output(a.src)))
    reg = regions.load(ws.output("regions"))
    region = ws.param("fair_region")
    if region == "none":
        info = {"region": "none"}
    else:
        band = reg[{"chest": "fair_band"}.get(region, region)].astype(bool)
        d["V"], info = nicp.fair(d["V"], d["F"], band, ws.param("fair_deg"), ws.param("fair_rings"))
        info["region"] = region
    np.savez(ws.p("wrap.npz"), **d)
    ws.set_output("wrap", ws.p("wrap.npz"))
    ws.set_derived("fair", info)
    print(json.dumps(info))
    ws.end(info)


def cmd_write(a):
    import shutil
    from wrapkit import regions, write as wr
    ws = Workspace(a.ws)
    ws.begin("write")
    T = load_target(ws)
    d = np.load(ws.output("wrap"))
    al = np.load(ws.output("align"))
    reg = regions.load(ws.output("regions"))
    out = ws.p("out", "naked_geometry.glb")
    posed = ws.p("handoff", "wrapped_posed.glb")       # base GLB world: make_target.py --wrapped
    _, rep = wr.write(ws, load_base(ws), al["Tm"], d["V"], d["X0"], reg, T.frame, out, base_world_path=posed)
    ws.set_output("naked_geometry", out)
    ws.set_output("handoff_wrapped_posed", posed)
    # round-trip files: the posed wrap (welded skin), its marks and the alignment
    Tm = al["Tm"]
    s_al = float(np.cbrt(np.linalg.det(Tm[:3, :3])))
    shutil.copyfile(ws.output("wrap"), ws.p("handoff", "wrap.npz"))
    mk_ = dict(np.load(ws.output("marks"))) if ws.has_output("marks") else {}
    mk_.update(eye_c=reg["eye_c"] @ Tm[:3, :3].T + Tm[:3, 3], eye_r=reg["eye_r"] * s_al, pocket=reg["pocket"],
               ring_R=reg["ring_R"], ring_L=reg["ring_L"], mouth_c=reg["mouth_c"] @ Tm[:3, :3].T + Tm[:3, 3])
    if "target_eyes" not in mk_:
        te = _target_eyes(ws)
        if te is not None:
            mk_["target_eyes"] = te
    if "target_eyes" in mk_:
        mk_["tripo_eyes"] = mk_["target_eyes"]       # name the first round-trip scripts read
    np.savez(ws.p("handoff", "marks.npz"), **mk_)
    np.save(ws.p("handoff", "base_to_target_rig.npy"), Tm)
    ws.set_output("handoff_wrap", ws.p("handoff", "wrap.npz"))
    ws.set_output("handoff_marks", ws.p("handoff", "marks.npz"))
    ws.set_output("handoff_align", ws.p("handoff", "base_to_target_rig.npy"))
    ws.set_derived("write", rep)
    print(json.dumps(rep, indent=1))
    ws.end({"dropped": rep["dropped"]})


def build_parser():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("init")
    p.add_argument("ws")
    p.add_argument("--target", required=True)
    p.add_argument("--target-front", default="-Y", choices=["-Y", "+Y", "+X", "-X"])
    p.add_argument("--base", required=True)
    p.add_argument("--base-front", default="-Y", choices=["-Y", "+Y", "+X", "-X"])
    p.add_argument("--reference", nargs="*")
    p.add_argument("--hair-mask")
    p.add_argument("--set", nargs="*")
    p = sub.add_parser("set")
    p.add_argument("ws")
    p.add_argument("items", nargs="+")
    p = sub.add_parser("show")
    p.add_argument("ws")
    p = sub.add_parser("label")
    p.add_argument("ws")
    p.add_argument("--no-landmarks", action="store_true", help="features from colour only (no head renders)")
    p.add_argument("--rerender", action="store_true", help="render the head views again even if cached")
    p = sub.add_parser("align")
    p.add_argument("ws")
    p = sub.add_parser("fit")
    p.add_argument("ws")
    p.add_argument("--marks", action="store_true", help="use the landmark pairs (marks.npz)")
    p.add_argument("--out", help="output name (default fit0 without marks, fit with)")
    p = sub.add_parser("landmarks")
    p.add_argument("ws")
    p.add_argument("--src", default="fit0", help="which fit to render (default fit0)")
    p = sub.add_parser("fair")
    p.add_argument("ws")
    p.add_argument("--src", default="fit")
    p = sub.add_parser("write")
    p.add_argument("ws")
    p = sub.add_parser("bake")
    p.add_argument("ws")
    p = sub.add_parser("composite")
    p.add_argument("ws")
    p.add_argument("--onto", help="dress this GLB (base GLB world) instead of the wrap, e.g. a posed export of the "
                                  "finished CC5 character")
    p.add_argument("--out", help="output GLB (default WS/out/dressed.glb; required with --onto)")
    p = sub.add_parser("preview")
    p.add_argument("ws")
    p.add_argument("--glb", nargs="*", help="LABEL=PATH GLBs in the target's glTF world (default: naked, dressed)")
    p.add_argument("--views", help="comma list of head_front,head_q,torso,hips_front,hips_back")
    p.add_argument("--out")
    p = sub.add_parser("run")
    p.add_argument("ws")
    p.add_argument("--from", dest="start", default="label", choices=STEPS)
    p.add_argument("--to", dest="stop", default="composite", choices=STEPS)
    p.add_argument("--rerender", action="store_true")
    p.add_argument("--no-landmarks", action="store_true")
    return ap


def cmd_run(a):
    t0 = time.time()
    i0, i1 = STEPS.index(a.start), STEPS.index(a.stop)
    for step in STEPS[i0:i1 + 1]:
        ns = argparse.Namespace(ws=a.ws, rerender=a.rerender, no_landmarks=a.no_landmarks, marks=False, out=None,
                                src="fit0" if step == "landmarks" else "fit")
        if step == "fit0":
            cmd_fit(ns)
        elif step == "fit":
            ns.marks = not a.no_landmarks
            ns.out = "fit"
            cmd_fit(ns)
        elif step == "landmarks":
            if a.no_landmarks:
                continue
            cmd_landmarks(ns)
        else:
            COMMANDS[step](ns)
    print(f"[wrap] run finished in {time.time() - t0:.0f} s")


def cmd_preview(a):
    from wrapkit import preview, regions
    ws = Workspace(a.ws)
    T = load_target(ws)
    d = np.load(ws.output("wrap"))
    reg = regions.load(ws.output("regions"))
    Tm = np.load(ws.output("align"))["Tm"]
    glbs = [tuple(s.split("=", 1)) for s in a.glb] if a.glb else \
        [(k, str(ws.output(k))) for k in ("naked", "dressed") if ws.has_output(k)]
    out = a.out or str(ws.p("previews", "sheet.png"))
    views = a.views.split(",") if a.views else None
    preview.sheet(ws, glbs, preview.cameras(ws, d["V"], reg, Tm), out, T.frame, views=views)
    print(out)


def cmd_bake(a):
    from wrapkit import bake
    bake.run(Workspace(a.ws))


def cmd_composite(a):
    from wrapkit import composite
    onto, out = getattr(a, "onto", None), getattr(a, "out", None)
    if onto and not out:
        raise SystemExit("--onto needs --out (the wrap's own dressed.glb stays as it is)")
    composite.run(Workspace(a.ws), onto=onto, out=out)


COMMANDS = {"init": cmd_init, "set": cmd_set, "show": cmd_show, "label": cmd_label, "align": cmd_align,
            "fit": cmd_fit, "landmarks": cmd_landmarks, "fair": cmd_fair, "write": cmd_write, "bake": cmd_bake,
            "composite": cmd_composite, "run": cmd_run, "preview": cmd_preview}


def main():
    a = build_parser().parse_args()
    COMMANDS[a.cmd](a)


if __name__ == "__main__":
    main()
