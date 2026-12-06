# /// script
# requires-python = ">=3.10"
# dependencies = ["numpy>=1.24", "scipy>=1.10", "pillow>=10.1"]
# ///
"""Self-test of the offline helpers on synthetic poses and wraps with known answers.

  selftest.py --out DIR [--obj BIND.obj]

Without --obj it builds a procedural CC5-like character (groups, UDIM skin materials,
eyes in lid rings, teeth, tongue, nails, tear lines). With --obj it uses a real CC5 bind
OBJ (export_base output). Everything it writes goes to DIR.

1. make_target: a known bind-space wrap (head +3% similarity, wider torso, thicker upper
   arms) is posed with linear-blend skinning (head tilt, arms lowered, elbows bent), put
   in another frame and units (metres, rotated, shifted), written as posed and wrapped
   GLBs without the tear lines; make_target must recover the wrap in the bind pose.
2. transplant_key: positions into a keyed layout, key copied, layout checks.
3. correct_target: a known "CC5 error" (legs off sideways, a placement offset, a gradient
   over the head) is read back in CC5's frame (Z up, front -Y); the correction must remove
   it, and the eyeballs must stay rigid where the old nearest-vertex rule bends them.
4. tint_iris: a synthetic eye map is recoloured to the asked colour; sclera and pupil kept.
Prints a JSON summary; exit code 1 when a check fails.
"""
import argparse
import json
import subprocess
import sys
from pathlib import Path

import numpy as np
from PIL import Image

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import cc5mesh as cm  # noqa: E402
import correct_target  # noqa: E402
import make_target  # noqa: E402


# ------------------------------------------------------------------ procedural character

def procedural_obj(path):
    V, VT, F = [], [], []          # F: (vidx list, vtidx list, material, group)

    def grid(fn, nu, nv, wrap, mat, grp, tile=0, rect=(0.0, 0.0, 1.0, 1.0)):
        """rect: (u0, v0, du, dv) inside UDIM tile `tile`; parts sharing a material get distinct rects."""
        base_v, base_t = len(V), len(VT)
        cols = nu if wrap else nu + 1
        for j in range(nv + 1):
            for i in range(cols):
                V.append(fn(i / nu, j / nv))
        u0, v0, du, dv = rect
        for j in range(nv + 1):
            for i in range(nu + 1):
                VT.append((tile + u0 + 0.98 * du * i / nu, v0 + 0.98 * dv * j / nv))
        for j in range(nv):
            for i in range(nu):
                i1 = (i + 1) % cols if wrap else i + 1
                vs = [base_v + j * cols + i, base_v + j * cols + i1, base_v + (j + 1) * cols + i1, base_v + (j + 1) * cols + i]
                ts = [base_t + j * (nu + 1) + i, base_t + j * (nu + 1) + i + 1, base_t + (j + 1) * (nu + 1) + i + 1,
                      base_t + (j + 1) * (nu + 1) + i]
                F.append((vs, ts, mat(i, j) if callable(mat) else mat, grp))

    def sphere(c, r, th0=0.08):
        c, r = np.asarray(c, float), np.broadcast_to(np.asarray(r, float), (3,))

        def fn(u, v):
            th = th0 * np.pi + v * (1 - 2 * th0) * np.pi
            ph = 2 * np.pi * u
            return c + r * np.array([np.sin(th) * np.cos(ph), np.cos(th), np.sin(th) * np.sin(ph)])
        return fn

    def tube(a, b, r):
        a, b = np.asarray(a, float), np.asarray(b, float)
        d = b - a
        e1 = np.cross(d, [0, 0, 1.0])
        e1 /= np.linalg.norm(e1)
        e2 = np.cross(d / np.linalg.norm(d), e1)
        return lambda u, v: a + v * d + r * (np.cos(2 * np.pi * u) * e1 + np.sin(2 * np.pi * u) * e2)

    def quad(p0, du, dv):
        p0, du, dv = (np.asarray(x, float) for x in (p0, du, dv))
        return lambda u, v: p0 + u * du + v * dv

    B = "CC_Base_Body"
    grid(sphere((0, 160, 0), 10), 96, 72, True, "Std_Skin_Head", B, 0)
    grid(tube((0, 95, 0), (0, 152, 0), 13), 48, 24, True, "Std_Skin_Body", B, 1)
    for s in (-1, 1):
        half = (0.0 if s < 0 else 0.5, 0.0, 0.5, 1.0)
        grid(tube((15 * s, 148, 0), (42 * s, 102, 0), 3.2), 16, 30, True, "Std_Skin_Arm", B, 2, half)
        grid(quad((42.5 * s - 0.6, 101.4, 0.8), (1.2, 0, 0), (0, -1.0, 0.4)), 2, 2, False, "Std_Nails", B, 0,
             (0.0 if s < 0 else 0.25, 0.0, 0.2, 0.2))
        grid(tube((8 * s, 95, 0), (9 * s, 6, 0), 5), 20, 30, True, "Std_Skin_Leg", B, 3, half)
        grid(quad((9 * s - 0.8, 1.5, 11.0), (1.6, 0, 0), (0, 0.4, 1.0)), 2, 2, False, "Std_Nails", B, 0,
             (0.5 if s < 0 else 0.75, 0.0, 0.2, 0.2))
        eye_c = np.array([3.0 * s, 161.8, 8.3])
        side = "L" if s > 0 else "R"
        grid(sphere(eye_c, 1.2, 0.02), 24, 16, True,
             lambda i, j, side=side: ("Std_Cornea_" + side) if (abs(i - 6) <= 2 and abs(j - 8) <= 2) else ("Std_Eye_" + side),
             "CC_Base_Eye", 0)
        grid(quad(eye_c + [-1.0 * s, 0.3, 1.0], (0.4 * s, 0, 0), (0, -0.6, 0)), 6, 1, False,
             "Std_Tearline_" + side, "CC_Base_TearLine", 0)
    grid(sphere((0, 155.9, 6.6), (1.6, 0.5, 0.7)), 12, 8, True, "Std_Upper_Teeth", "CC_Base_Teeth", 0)
    grid(sphere((0, 155.1, 6.6), (1.5, 0.5, 0.7)), 12, 8, True, "Std_Lower_Teeth", "CC_Base_Teeth", 0)
    grid(sphere((0, 154.9, 4.8), (1.1, 0.35, 1.7)), 12, 8, True, "Std_Tongue", "CC_Base_Tongue", 0)
    path = Path(path)
    lines = ["mtllib ./" + path.with_suffix(".mtl").name]
    lines += ["v %.6f %.6f %.6f" % tuple(v) for v in V]
    lines += ["vt %.6f %.6f" % tuple(t) for t in VT]
    order = sorted(range(len(F)), key=lambda k: (F[k][3] != B, F[k][3], F[k][2]))
    g = m = None
    for k in order:
        vs, ts, mat, grp = F[k]
        if grp != g:
            lines.append("g " + grp)
            g, m = grp, None
        if mat != m:
            lines.append("usemtl " + mat)
            m = mat
        lines.append("f " + " ".join("%d/%d" % (a + 1, b + 1) for a, b in zip(vs, ts)))
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    mats = sorted({f[2] for f in F})
    path.with_suffix(".mtl").write_text("".join("newmtl %s\nKd 1 1 1\n" % n for n in mats), encoding="utf-8")
    return path


# ------------------------------------------------------------------ synthetic pose, wrap, frames

def smooth(a, b, x):
    t = np.clip((x - a) / (b - a), 0, 1)
    return t * t * (3 - 2 * t)


def rot(axis, deg):
    axis = np.asarray(axis, float) / np.linalg.norm(axis)
    a = np.radians(deg)
    K = np.array([[0, -axis[2], axis[1]], [axis[2], 0, -axis[0]], [-axis[1], axis[0], 0]])
    return np.eye(3) + np.sin(a) * K + (1 - np.cos(a)) * K @ K


class Rig:
    """Linear-blend pose defined on the bind shape: head tilt, arms down, elbows bent."""

    def __init__(self, V, k):
        x, y = V[:, 0], V[:, 1]
        ax = np.abs(x)
        self.k = k
        self.side = np.sign(x)
        self.w_head = smooth(143 * k, 150 * k, y)
        arm = (y > 85 * k)
        self.w_sh = smooth(15.5 * k, 19 * k, ax) * arm
        self.w_el = smooth(26 * k, 30 * k, ax) * arm

    def pose(self, P):
        k, out = self.k, P.copy()
        Rh = rot([1, 0, 0], 8)
        piv = np.array([0, 146 * k, 0])
        out = (1 - self.w_head)[:, None] * out + self.w_head[:, None] * ((out - piv) @ Rh.T + piv)
        for s in (-1, 1):
            m = self.side == s
            e = np.array([28 * k * s, 126 * k, 0])
            Re = rot([0, 0, 1], -30 * s)
            we = self.w_el[m][:, None]
            q = out[m]
            q = (1 - we) * q + we * ((q - e) @ Re.T + e)
            sh = np.array([16 * k * s, 146 * k, 0])
            Rs = rot([0, 0, 1], -18 * s)
            ws = self.w_sh[m][:, None]
            out[m] = (1 - ws) * q + ws * ((q - sh) @ Rs.T + sh)
        return out


def wrap_bind(V, rig, head_c):
    """The known wrap, in the bind pose."""
    k = rig.k
    w_h = smooth(140 * k, 148 * k, V[:, 1])
    T = V + 0.03 * w_h[:, None] * (V - head_c)
    w_t = smooth(97 * k, 105 * k, V[:, 1]) * (1 - smooth(130 * k, 140 * k, V[:, 1])) * (1 - rig.w_sh)
    T[:, 0] += 0.04 * w_t * V[:, 0]
    up_arm = rig.w_sh * (1 - rig.w_el)
    for s in (-1, 1):
        m = rig.side == s
        a, b = np.array([16 * k * s, 146 * k, 0]), np.array([28 * k * s, 126 * k, 0])
        d = (b - a) / np.linalg.norm(b - a)
        rel = V[m] - a
        radial = rel - (rel @ d)[:, None] * d
        T[m] += 0.08 * up_arm[m][:, None] * radial
    return T


def glb_from_obj(obj, P, path, drop_groups=("CC_Base_TearLine",)):
    by_mat = {}
    for f, t, m, g in zip(obj.faces, obj.fvt, obj.fmat, obj.fgrp):
        if g in drop_groups:
            continue
        by_mat.setdefault(m, []).append((f, t))
    prims = []
    for m, fl in by_mat.items():
        key, rows, tris = {}, [], []
        for f, t in fl:
            ids = []
            for a, b in zip(f, t):
                if (a, b) not in key:
                    key[(a, b)] = len(rows)
                    rows.append((a, b))
                ids.append(key[(a, b)])
            for q in range(1, len(ids) - 1):
                tris.append((ids[0], ids[q], ids[q + 1]))
        rv = np.array([r[0] for r in rows])
        uv = obj.VT[[r[1] for r in rows]].copy()
        uv[:, 1] = 1.0 - uv[:, 1]
        prims.append({"name": m, "material": m + "_cm", "P": P[rv], "UV": uv, "F": np.array(tris)})
    cm.write_glb(path, prims)


def to_frame(P_cm, G):
    return (P_cm * 0.01) @ G[:3, :3].T + G[:3, 3]


def to_cc5(P_cm):
    return np.c_[P_cm[:, 0], -P_cm[:, 2], P_cm[:, 1]]


# ------------------------------------------------------------------ checks

def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--out", required=True)
    ap.add_argument("--obj")
    a = ap.parse_args(argv)
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    checks = {}

    def check(name, ok, **val):
        checks[name] = dict({"pass": bool(ok)}, **val)

    bind = Path(a.obj) if a.obj else procedural_obj(out / "proc_bind.obj")
    obj = cm.Obj(bind)
    fr = cm.Frame(obj)
    rig = Rig(obj.V, fr.k)
    T_true = wrap_bind(obj.V, rig, fr.head_c)
    G = np.eye(4)
    G[:3, :3] = rot([0, 1, 0], 10)
    G[:3, 3] = [0.1, 0.0, -0.2]
    posed_glb, wrapped_glb = out / "posed.glb", out / "wrapped.glb"
    glb_from_obj(obj, to_frame(rig.pose(obj.V), G), posed_glb)
    glb_from_obj(obj, to_frame(rig.pose(T_true), G), wrapped_glb)

    # 1. make_target
    _, T, rep = make_target.make_target(bind, posed_glb, wrapped_glb)
    target = obj.write(out / "target.obj", T)
    err = np.linalg.norm(T - T_true, axis=1)
    rigid_head = (obj.V[:, 1] > 152 * fr.k) & (obj.vgrp != "CC_Base_TearLine")
    for g in ("CC_Base_Eye", "CC_Base_Teeth", "CC_Base_Tongue"):
        rigid_head |= obj.vgrp == g
    hands = np.zeros(len(obj), bool)
    for b in cm.extremity_bands(obj, fr):
        hands[b["region"]] = True
    blend = (np.abs(np.abs(obj.V[:, 0]) - 28 * fr.k) < 5 * fr.k) | (np.abs(np.abs(obj.V[:, 0]) - 17 * fr.k) < 3 * fr.k)
    blend |= (np.abs(obj.V[:, 1] - 146 * fr.k) < 5 * fr.k)
    rest = ~rigid_head & ~hands & ~blend & (obj.vgrp != "CC_Base_TearLine")
    check("make_target_matched", rep["match_posed"]["matched"] >= len(obj) - (obj.vgrp == "CC_Base_TearLine").sum(),
          matched=rep["match_posed"]["matched"], verts=len(obj))
    check("make_target_unit_scale", abs(rep["unit_scale_obj_per_glb"] - 100) < 0.5, value=rep["unit_scale_obj_per_glb"])
    check("make_target_head_eyes_teeth_exact", err[rigid_head].max() < 0.01, max_cm=round(float(err[rigid_head].max()), 5))
    check("make_target_body_p90", np.percentile(err[rest], 90) < 0.05, p90_cm=round(float(np.percentile(err[rest], 90)), 4),
          max_cm=round(float(err[rest].max()), 4))
    check("make_target_overall_p90", np.percentile(err, 90) < 0.15, p90_cm=round(float(np.percentile(err, 90)), 4))
    eye = obj.vgrp == "CC_Base_Eye"
    s_e, R_e, t_e = cm.similarity(obj.V[eye], T[eye])
    check("make_target_eyes_scaled_not_rotated", abs(s_e - 1.03) < 0.002 and
          np.degrees(np.arccos(np.clip((np.trace(R_e) - 1) / 2, -1, 1))) < 0.05, scale=round(s_e, 4))
    checks["make_target_report"] = {k: rep[k] for k in ("eyes", "mouth", "extremities", "bind_to_posed_rotation_deg_p50_p90_max")}

    # 2. transplant_key
    keyed = out / "keyed.obj"
    keyed.write_text("\n".join(l for l in obj.lines if not l.startswith(("usemtl", "mtllib"))) + "\n", encoding="utf-8")
    keyed.with_suffix(".ObjKey").write_bytes(b"_RLZeus-test-key")
    r = subprocess.run([sys.executable, str(HERE / "transplant_key.py"), str(keyed), str(target), str(out / "target_k.obj"),
                        "--bind", str(bind)], capture_output=True, text=True)
    tk = cm.Obj(out / "target_k.obj")
    check("transplant_key", r.returncode == 0 and np.allclose(tk.V, T, atol=1e-5)
          and (out / "target_k.ObjKey").read_bytes() == b"_RLZeus-test-key"
          and not any(l.startswith("usemtl") for l in tk.lines), stdout=r.stdout[-300:], stderr=r.stderr[-300:])
    bad = out / "bad.obj"
    bad.write_text("\n".join(obj.lines[:-50]) + "\n", encoding="utf-8")
    r2 = subprocess.run([sys.executable, str(HERE / "transplant_key.py"), str(keyed), str(bad), str(out / "bad_k.obj")],
                        capture_output=True, text=True)
    check("transplant_key_rejects_other_layout", r2.returncode != 0, stderr=r2.stderr[-200:])

    # 3. correct_target: CC5 reproduces the target with a known error
    body_idx = np.unique(np.concatenate([f for f, g in zip(obj.faces, obj.fgrp) if g == "CC_Base_Body"]))
    E_shape = np.zeros_like(obj.V)
    E_shape[obj.V[:, 1] < 50 * fr.k, 0] += 0.8                    # lower legs off sideways
    head = obj.V[:, 1] > 150 * fr.k
    E_shape[head, 2] += 0.3 * (obj.V[head, 0] - fr.head_c[0]) / (10 * fr.k)   # a twist over the face
    E_shape -= E_shape[body_idx].mean(0)
    placement = np.array([0.3, -0.2, 0.5])                           # CC5 world, cm
    Po = to_cc5(rig.pose(obj.V))[body_idx]
    Pr = to_cc5(rig.pose(T_true + E_shape))[body_idx] + placement
    (out / "rb_base.json").write_text(json.dumps({"meshes": {"CC_Base_Body": Po.tolist()}}), encoding="utf-8")
    (out / "rb_result.json").write_text(json.dumps({"meshes": {"CC_Base_Body": Pr.tolist()}}), encoding="utf-8")
    cur, Tn, crep = correct_target.correct(bind, target, posed_glb, wrapped_glb, out / "rb_base.json",
                                           out / "rb_result.json")
    body = obj.vgrp == "CC_Base_Body"
    want = T - E_shape                                               # placement dropped, shape error removed
    m = body & ~hands & ~blend
    res = np.linalg.norm(Tn - want, axis=1)[m]
    check("correct_target_removes_error", np.percentile(res, 90) < 0.08,
          residual_p90_cm=round(float(np.percentile(res, 90)), 4),
          error_before_p90_cm=crep["error_cm_p50_p90_p99_max"][1])
    check("correct_target_base_readback_fit", crep["base_readback_vs_posed_export_mm_p50_p95_max"][1] < 0.1,
          mm=crep["base_readback_vs_posed_export_mm_p50_p95_max"])

    def rigid_residual(A, B):
        s, R, t = cm.similarity(A, B)
        return float(np.linalg.norm(s * A @ R.T + t - B, axis=1).max())

    from scipy.spatial import cKDTree
    D = T - Tn
    eye_new = eye_old = 0.0
    for side in (-1, 1):                                              # each eyeball on its own
        ev = np.flatnonzero(eye & (fr.side(obj.V) == side))
        eye_new = max(eye_new, rigid_residual(T[ev], Tn[ev]))
        _, j = cKDTree(obj.V[body]).query(obj.V[ev])                  # the old rule: nearest body vertex's correction
        eye_old = max(eye_old, rigid_residual(T[ev], T[ev] - D[np.flatnonzero(body)[j]]))
    check("correct_target_eyes_rigid", eye_new < 1e-4 and eye_old > 10 * max(eye_new, 1e-6),
          eye_distortion_new_cm=round(eye_new, 6), eye_distortion_old_rule_cm=round(eye_old, 4))
    teeth = obj.vgrp == "CC_Base_Teeth"
    check("correct_target_teeth_rigid", rigid_residual(T[teeth], Tn[teeth]) < 1e-4)

    # 4. tint_iris
    S = 256
    yy, xx = np.mgrid[0:S, 0:S]
    rr = np.hypot(xx - (S - 1) / 2, yy - (S - 1) / 2) / S
    rng = np.random.default_rng(1)
    lum = np.where(rr < 0.035, 5, np.where(rr < 0.115, 100 + 20 * rng.standard_normal((S, S)), 215))
    img = np.repeat(np.clip(lum, 0, 255)[..., None], 3, 2).astype(np.uint8)
    tex = out / "eye_tex"
    tex.mkdir(exist_ok=True)
    for mname in ("Std_Eye_R", "Std_Cornea_R"):
        Image.fromarray(img).save(tex / (mname + "_diffuse.png"))
    r3 = subprocess.run([sys.executable, str(HERE / "tint_iris.py"), "--src", str(tex), "--color", "#9c7fd6",
                         "--out", str(out / "iris")], capture_output=True, text=True)
    ok_t = r3.returncode == 0
    if ok_t:
        t = np.asarray(Image.open(out / "iris" / "Std_Eye_R_Diffuse.png").convert("RGB")).astype(float)
        ring = (rr > 0.05) & (rr < 0.10)
        mean = t[ring].mean(0)
        sclera_kept = np.abs(t[rr > 0.2] - img[rr > 0.2]).max() < 1
        pupil_dark = t[rr < 0.02].mean() < 20
        check("tint_iris", np.linalg.norm(mean - [0x9c, 0x7f, 0xd6]) < 12 and sclera_kept and pupil_dark,
              ring_mean=np.round(mean).tolist(), sclera_kept=bool(sclera_kept), pupil_dark=bool(pupil_dark))
    else:
        check("tint_iris", False, stderr=r3.stderr[-400:])

    failed = [k for k, v in checks.items() if isinstance(v, dict) and v.get("pass") is False]
    summary = {"bind": str(bind), "verts": len(obj), "failed": failed, "checks": checks}
    print(json.dumps(summary, indent=1, default=str))
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
