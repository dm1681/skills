# /// script
# requires-python = ">=3.10"
# ///
"""Put a morph target's positions into the keyed OBJ layout and copy its .ObjKey.

  transplant_key.py KEYED.obj TARGET.obj OUT.obj [--bind BIND.obj]

CC5's CreateSlider returns Success but silently does nothing unless the target comes
with the .ObjKey that a GenerateDrmProtectedFile OBJ export writes. That keyed export
has no materials, while make_target.py needs materials, so the target is built on the
bind OBJ and its `v` lines are copied into the keyed file here. Both exports come from
the same avatar with the same flags apart from materials, so the vertex order matches;
this script checks the counts, the faces and (with --bind) that the keyed positions equal
the bind OBJ's. Writes OUT.obj and OUT.ObjKey. Prints a JSON report.
"""
import argparse
import json
import shutil
import sys
from pathlib import Path


def faces_of(lines):
    return [" ".join(t.split("/")[0] for t in l.split()[1:]) for l in lines if l.startswith("f ")]


def vlines(lines):
    return [i for i, l in enumerate(lines) if l.startswith("v ")]


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("keyed")
    ap.add_argument("target")
    ap.add_argument("out")
    ap.add_argument("--bind", help="bind OBJ the target was built on, to check the keyed vertex order")
    a = ap.parse_args(argv)
    key_src = Path(a.keyed).with_suffix(".ObjKey")
    if not key_src.exists():
        sys.exit("no %s next to the keyed OBJ (export it with GenerateDrmProtectedFile)" % key_src)
    K = Path(a.keyed).read_text(encoding="utf-8", errors="replace").splitlines()
    T = Path(a.target).read_text(encoding="utf-8", errors="replace").splitlines()
    ki, ti = vlines(K), vlines(T)
    rep = {"keyed_verts": len(ki), "target_verts": len(ti)}
    if len(ki) != len(ti):
        sys.exit("vertex counts differ: keyed %d, target %d" % (len(ki), len(ti)))
    fk, ft = faces_of(K), faces_of(T)
    rep["faces_identical"] = fk == ft or sorted(fk) == sorted(ft)
    if not rep["faces_identical"]:
        sys.exit("face lists differ between the keyed OBJ and the target: not the same layout")
    if a.bind:
        B = Path(a.bind).read_text(encoding="utf-8", errors="replace").splitlines()
        bi = vlines(B)
        if len(bi) != len(ki):
            sys.exit("bind OBJ has %d vertices, keyed %d" % (len(bi), len(ki)))
        dmax = 0.0
        for i, j in zip(ki, bi):
            a3 = [float(x) for x in K[i].split()[1:4]]
            b3 = [float(x) for x in B[j].split()[1:4]]
            dmax = max(dmax, max(abs(p - q) for p, q in zip(a3, b3)))
        rep["keyed_vs_bind_max_abs_diff"] = dmax
        if dmax > 1e-3:
            sys.exit("keyed and bind OBJ positions differ by up to %.4f: export both from the same avatar" % dmax)
    moved = 0
    for i, j in zip(ki, ti):
        if K[i].split()[1:4] != T[j].split()[1:4]:
            moved += 1
        K[i] = T[j]
    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(K) + "\n", encoding="utf-8")
    shutil.copyfile(key_src, out.with_suffix(".ObjKey"))
    rep.update(moved_verts=moved, out=str(out), key=str(out.with_suffix(".ObjKey")))
    print(json.dumps(rep, indent=1))


if __name__ == "__main__":
    main()
