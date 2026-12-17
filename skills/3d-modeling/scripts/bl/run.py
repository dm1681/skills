"""Run an agent-written Blender script, and make failures easy to repair.

The script may define `check()` returning a list of problems (or raise).
Parts named with --expect must exist afterwards: a script "fixed" by deleting
the failing step does not pass.
"""
import argparse, ast, difflib, re, runpy, sys, time, traceback
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
from common import *


def tree(line):
    try:
        return ast.parse((line or "").strip().rstrip(":"))
    except SyntaxError:
        return ast.Module([], [])


def hints(e, tb, line=None):
    out = []
    frame = tb[-1].frame if tb else None
    msg = str(e)
    loc = {**frame.f_globals, **frame.f_locals} if frame else {}
    m = re.search(r"'(\w+)' object has no attribute '(\w+)'", msg)
    if m and hasattr(bpy.types, m.group(1)):
        names = [p.identifier for p in getattr(bpy.types, m.group(1)).bl_rna.properties] + [f.identifier for f in getattr(bpy.types, m.group(1)).bl_rna.functions]
        out.append({"attribute": m.group(2), "on": m.group(1), "closest": difflib.get_close_matches(m.group(2), names, 6, 0.4), "all": sorted(names) if len(names) < 90 else None})
    m = re.search(r'bpy_prop_collection\[key\]: key "(.+?)" not found', msg)
    if m:
        key = m.group(1)
        for k, v in loc.items():
            if hasattr(v, "bl_rna") and hasattr(v, "inputs"):
                nm = [s.name for s in v.inputs]
                out.append({"key": key, "node": v.bl_idname, "inputs": nm, "closest": difflib.get_close_matches(key, nm, 4, 0.3)})
        for s in ast.walk(tree(line)):  # look inside the collection that was indexed; calls are not repeated
            if isinstance(s, ast.Subscript) and isinstance(s.slice, ast.Constant) and s.slice.value == key and not any(isinstance(c, ast.Call) for c in ast.walk(s)):
                try:
                    c = eval(compile(ast.Expression(s.value), "hint", "eval"), loc)
                    nm = list(dict.fromkeys(getattr(x, "name", str(x)) for x in c))
                    out.append({"key": key, "collection": ast.unparse(s.value), "has": nm[:80], "closest": difflib.get_close_matches(key, nm, 4, 0.3)})
                except Exception:
                    pass
    m = re.search(r'enum "(.+?)" not found in \((.+)\)', msg)
    if m:
        out.append({"enum": m.group(1), "allowed": re.findall(r"'([^']*)'", m.group(2))})
    if "context is incorrect" in msg or "poll() failed" in msg:
        out.append("Operator needs a context that headless Blender lacks. Use bmesh/bpy.data, or bpy.context.temp_override(active_object=ob, selected_objects=[ob], object=ob).")
    return out


def main():
    a = argparse.ArgumentParser(prog="run")
    a.add_argument("script")
    a.add_argument("--open", help=".blend or model to load first")
    a.add_argument("--save", help="write the result as .blend (only when the run succeeds)")
    a.add_argument("--expect", default="", help="comma list of object names that must exist afterwards")
    a.add_argument("--addon", action="append", default=[])
    a.add_argument("rest", nargs="*", help="arguments passed to the script after --")
    a = a.parse_args(argv())
    if a.open:
        load(a.open)
    else:
        clear()
    for m in a.addon:
        bpy.ops.preferences.addon_enable(module=m)
    sys.argv = [a.script, *a.rest]
    sys.path.insert(0, str(Path(a.script).resolve().parent))
    t = time.time()
    try:
        g = runpy.run_path(a.script, run_name="__main__")
        probs = list(g["check"]() or []) if callable(g.get("check")) else []
    except SystemExit as e:
        g, probs = {}, ([f"script exited: {e.code}"] if e.code else [])
    except BaseException as e:
        tb = list(traceback.walk_tb(e.__traceback__))
        mine = [f for f in traceback.extract_tb(e.__traceback__) if f.filename.endswith(Path(a.script).name)]

        class F:
            pass
        fr = F()
        fr.frame = next((f for f, _ in reversed(tb) if f.f_code.co_filename.endswith(Path(a.script).name)), tb[-1][0])
        result({"ok": False, "error": f"{type(e).__name__}: {e}", "line": mine[-1].lineno if mine else None, "code": mine[-1].line if mine else None, "hints": hints(e, [fr], mine[-1].line if mine else None),
                "repair": "Repair the failing call; keep the step. Deleting it fails --expect or the spec's part list."}, code=2)
    bpy.context.view_layer.update()
    miss = [n for n in a.expect.split(",") if n and n not in bpy.data.objects]
    probs += [f"expected object missing: {n}" for n in miss]
    if a.save and not probs:
        Path(a.save).parent.mkdir(parents=True, exist_ok=True)
        bpy.ops.wm.save_as_mainfile(filepath=str(Path(a.save).resolve()), compress=True)
        if a.open:
            carry_spec(a.open, a.save)
    result({"ok": not probs, "problems": probs, "seconds": round(time.time() - t, 2), "objects": {o.name: list(np.round(o.dimensions, 4)) for o in meshes()}, "saved": a.save if a.save and not probs else None})


guarded(main)
