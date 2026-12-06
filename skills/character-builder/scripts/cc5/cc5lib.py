"""Helpers for cc5run bridge scripts. Runs inside Character Creator 5's Python.

The bridge executes this file in each script's namespace before the script itself,
so steps call these names directly. `log` comes from the bridge. Every path is an
explicit argument: nothing here knows a character, a project or a user.

Rules the helpers enforce or log:
- `timed()` logs a line before and after each long CC5 call, so a hang names its call.
- Loads run in silent mode: element loads otherwise open modal dialogs (hair
  "Replace / Add") that block the bridge without any error.
- Pose keys are built from an identity transform and evaluated with a render
  before anything reads or exports the pose.
- Read RLPy pairs (GetShapingMorphMinMax returns a FloatPair) with pair() or by index.
  As shipped, list()/tuple() on them never ends and eats memory until CC5 dies; the
  bridge patches the pair classes at start, but scripts run elsewhere are not protected.
"""
import json
import math
import os
import struct
import time
import zlib

import RLPy

VIEWS = {"front": "Front", "face": "Face", "back": "Back", "left": "Left", "right": "Right", "all": "All"}


# ---------------------------------------------------------------- basics

def ok(status):
    """True when an RLPy call returned RStatus.Success (some calls return (status, value))."""
    s = status[0] if isinstance(status, (list, tuple)) and status else status
    try:
        return s == RLPy.RStatus.Success
    except Exception:
        return False


def status_name(status):
    s = status[0] if isinstance(status, (list, tuple)) and status else status
    if not isinstance(s, RLPy.RStatus):
        return repr(s)[:80]          # plain values: a float 1.0 would compare equal to RStatus.Failure
    for name in ("Success", "Failure", "InvalidParameter", "UnknownParameter", "NotImplemented",
                 "IncompatibleVersion", "LicenseFailure"):
        try:
            if s == getattr(RLPy.RStatus, name):
                return name
        except Exception:
            pass
    return repr(s)


def pair(p):
    """(first, second) of an RLPy pair proxy such as FloatPair, without iterating it."""
    return (p[0], p[1])


def timed(label, fn, *args, **kwargs):
    """Run one CC5 call with a log line before and after it."""
    log("%s ..." % label)
    t = time.time()
    r = fn(*args, **kwargs)
    log("%s: %s in %.1fs" % (label, status_name(r) if r is not None else "done", time.time() - t))
    return r


def enum(prefix, name):
    return getattr(RLPy, prefix + name)


def flags(prefix, names):
    """OR of RLPy enum values, e.g. flags("EExport3DFileOption_", ["AxisYUp", "FullBodyPart"])."""
    v = 0
    for n in names:
        v = v | getattr(RLPy, prefix + n)
    return v


def ensure_dir(path):
    d = os.path.dirname(os.path.abspath(path))
    os.makedirs(d, exist_ok=True)
    return path


def file_info(path):
    return {"path": path, "exists": os.path.exists(path),
            "bytes": os.path.getsize(path) if os.path.exists(path) else 0}


def product_info():
    out = {}
    for k in ("GetProductName", "GetProductEdition", "GetProductVersion"):
        try:
            v = getattr(RLPy.RApplication, k)()
            out[k] = list(v) if not isinstance(v, str) else v
        except Exception as e:
            out[k] = "unavailable: %s" % e
    try:
        out["trial_content_mode"] = bool(RLPy.RGlobal.IsTrialContentMode())
    except Exception:
        pass
    return out


class silent:
    """with silent(): ... -- CC5 answers its own dialogs with defaults."""

    def __enter__(self):
        RLPy.RGlobal.SetSilentMode(True)

    def __exit__(self, *exc):
        RLPy.RGlobal.SetSilentMode(False)
        return False


# ---------------------------------------------------------------- avatars

def avatars():
    return list(RLPy.RScene.GetAvatars())


def clear_avatars():
    for a in avatars():
        RLPy.RScene.RemoveObject(a)


def load_avatar(path, clear=True):
    """Load a .ccAvatar into a clean scene and select it."""
    if not os.path.isfile(path):
        raise FileNotFoundError(path)
    if clear:
        clear_avatars()
    with silent():
        timed("LoadFile %s" % os.path.basename(path), RLPy.RFileIO.LoadFile, path)
    avs = avatars()
    if not avs:
        raise RuntimeError("LoadFile left no avatar in the scene: %s" % path)
    av = avs[-1]
    RLPy.RScene.SelectObject(av)
    return av


def current_avatar():
    avs = avatars()
    if not avs:
        raise RuntimeError("no avatar in the scene (pass 'avatar' to load one)")
    av = avs[-1]
    RLPy.RScene.SelectObject(av)
    return av


def avatar_from(args, key="avatar"):
    p = args.get(key)
    return load_avatar(p) if p else current_avatar()


def mesh(av, name):
    for m in av.GetMeshes():
        if m.GetName() == name:
            return m
    raise KeyError("mesh %r not on the avatar (has %s)" % (name, [m.GetName() for m in av.GetMeshes()]))


def save_avatar(av, path):
    ensure_dir(path)
    s = RLPy.RSaveFileSetting()
    s.SetSaveType(RLPy.ESaveFileType_Character)
    timed("SaveFile %s" % os.path.basename(path), RLPy.RFileIO.SaveFile, av, s, path)
    if not os.path.exists(path):
        raise RuntimeError("SaveFile wrote nothing: %s" % path)
    return file_info(path)


def strip(av, spec):
    """Remove clothes, hair and accessories. spec: {"clothes": true|[names], "hair": true|[names],
    "accessories": false|true|[names], "keep": ["lash"]} (names match case-insensitively by substring)."""
    keep = [k.lower() for k in spec.get("keep", ["lash"])]
    removed = []

    def wanted(obj, sel):
        n = obj.GetName()
        if any(k in n.lower() for k in keep):
            return False
        if sel is True:
            return True
        if isinstance(sel, (list, tuple)):
            return any(s.lower() in n.lower() for s in sel)
        return False

    groups = (("clothes", lambda: av.GetClothes()), ("hair", lambda: av.GetHairs()),
              ("accessories", lambda: av.GetAccessories()))
    for key, getter in groups:
        sel = spec.get(key, key != "accessories")
        if not sel:
            continue
        try:
            objs = list(getter())
        except Exception as e:
            log("strip: cannot list %s: %s" % (key, e))
            continue
        for o in objs:
            if wanted(o, sel):
                name = o.GetName()
                st = RLPy.RScene.RemoveObject(o)
                removed.append({"kind": key, "name": name, "ok": ok(st)})
    log("strip removed", removed)
    return removed


# ---------------------------------------------------------------- pose

def _quat_mul(a, b):
    aw, ax, ay, az = a
    bw, bx, by, bz = b
    return (aw * bw - ax * bx - ay * by - az * bz, aw * bx + ax * bw + ay * bz - az * by,
            aw * by - ax * bz + ay * bw + az * bx, aw * bz + ax * by - ay * bx + az * bw)


def _axis_angle_quat(axis, deg):
    n = math.sqrt(sum(c * c for c in axis)) or 1.0
    h = math.radians(deg) / 2.0
    s = math.sin(h) / n
    return (math.cos(h), axis[0] * s, axis[1] * s, axis[2] * s)


def key_bone(av, bone_name, rotations):
    """Key one bone's local rotation at frame 0, built from identity.
    rotations: [[[x, y, z], degrees], ...] applied in order (bone local axes).
    Local Z swings an upper arm or thigh sideways (+ = outward on the left side)."""
    skc = av.GetSkeletonComponent()
    clip = skc.GetClip(0)
    bones = {b.GetName(): b for b in skc.GetSkinBones()}
    if bone_name not in bones:
        raise KeyError("bone %r not found" % bone_name)
    ctrl = clip.GetControl("Layer", bones[bone_name])
    ctrl.ClearKeys()
    q = (1.0, 0.0, 0.0, 0.0)
    for axis, deg in rotations:
        q = _quat_mul(q, _axis_angle_quat(axis, deg))
    w = max(-1.0, min(1.0, q[0]))
    ang = 2.0 * math.acos(w)
    s = math.sqrt(max(1e-12, 1.0 - w * w))
    axis = (q[1] / s, q[2] / s, q[3] / s) if ang > 1e-9 else (0.0, 0.0, 1.0)
    rq = RLPy.RQuaternion()
    rq.FromAxisAngle(RLPy.RVector3(*axis), ang)
    u = RLPy.RQuaternion()
    u.FromAxisAngle(RLPy.RVector3(0, 0, 1), 0.0)
    ctrl.SetValue(RLPy.RTime.FromValue(0), RLPy.RTransform(1.0, RLPy.RVector3(1, 1, 1), u, rq, RLPy.RVector3(0, 0, 0)))


def read_pose(pose):
    if not pose:
        return {}
    if isinstance(pose, str):
        with open(pose, encoding="utf-8") as f:
            return json.load(f)
    return dict(pose)


# ---------------------------------------------------------------- pose relative to the bind pose
#
# A Layer key is a rotation applied on top of the bone's current rest (local_posed =
# key * local_rest), and CC5's rest is a stance that differs from the bind pose
# (BasisTransform, what the skin is bound to) by a few degrees per bone. AdjustBonesToFitMorph
# moves the bind but not the stance: on a refit bodybuilder the thighs' stance-to-bind offset
# went from 1.4 to 3.3 deg, so the same keys swung the legs 3 deg further than on the base the
# wrap was made on (feet 3.6 cm out, 5 cm forward: the "lower-leg offset"). A skin rotation
# (posed world rotation times the inverse bind world rotation) is what the mesh follows, so a
# pose recorded as skin rotations reproduces the same deformation on any avatar refit from
# that base. Quaternions are (w, x, y, z); world = parent_world * local.

def _quat(rq):
    return (float(rq.W()), float(rq.X()), float(rq.Y()), float(rq.Z()))


def _quat_inv(q):
    w, x, y, z = q
    n = w * w + x * x + y * y + z * z or 1.0
    return (w / n, -x / n, -y / n, -z / n)


def _quat_angle_deg(q):
    n = math.sqrt(sum(c * c for c in q)) or 1.0
    return math.degrees(2.0 * math.acos(min(1.0, abs(q[0]) / n)))


class _Skeleton:
    """Bind (composed BasisTransform) and rest world rotations of an avatar's bones."""

    def __init__(self, av):
        self.skc = av.GetSkeletonComponent()
        self.skin = {b.GetName(): b for b in self.skc.GetSkinBones()}
        root = self.skc.GetRootBone()
        self.root_id = root.GetID() if root is not None else None
        self._bind = {}

    def top(self, node):
        return node.GetParent() is None or node.GetID() == self.root_id

    def world_bind(self, node):
        key = node.GetID()
        if key not in self._bind:
            if self.top(node):
                q = _quat(node.WorldTransform().R())     # never keyed: rest = bind = posed
            else:
                q = _quat_mul(self.world_bind(node.GetParent()), _quat(node.BasisTransform().R()))
            self._bind[key] = q
        return self._bind[key]


def skin_rotations(av):
    """{bone: [w, x, y, z]}: posed world rotation times inverse bind world rotation, for every
    skin bone of an avatar as it is now posed (call after the pose was rendered)."""
    sk = _Skeleton(av)
    return {n: [round(c, 7) for c in _quat_mul(_quat(b.WorldTransform().R()), _quat_inv(sk.world_bind(b)))]
            for n, b in sk.skin.items()}


def _key_layer(ctrl, q):
    ctrl.ClearKeys()
    if q[0] < 0:
        q = tuple(-c for c in q)
    w = max(-1.0, min(1.0, q[0]))
    ang = 2.0 * math.acos(w)
    s = math.sqrt(max(1e-12, 1.0 - w * w))
    axis = (q[1] / s, q[2] / s, q[3] / s) if ang > 1e-9 else (0.0, 0.0, 1.0)
    rq = RLPy.RQuaternion()
    rq.FromAxisAngle(RLPy.RVector3(*axis), ang)
    u = RLPy.RQuaternion()
    u.FromAxisAngle(RLPy.RVector3(0, 0, 1), 0.0)
    ctrl.SetValue(RLPy.RTime.FromValue(0), RLPy.RTransform(1.0, RLPy.RVector3(1, 1, 1), u, rq, RLPy.RVector3(0, 0, 0)))


def apply_skin_rotations(av, rots, eval_png):
    """Key every bone in `rots` so its skin rotation equals the recorded one, then check.
    Keys are computed from the unkeyed rest (existing layer keys are cleared first)."""
    sk = _Skeleton(av)
    clip = sk.skc.GetClip(0)
    ctrls = {}
    for name, b in sk.skin.items():
        c = clip.GetControl("Layer", b)
        if c is not None:                                   # some skin bones have no Layer control
            c.ClearKeys()
            ctrls[name] = c
    ensure_dir(eval_png)
    RLPy.RGlobal.RenderImage(eval_png)
    posed = {}

    def posed_world(node):
        key = node.GetID()
        if key not in posed:
            name = node.GetName()
            if sk.top(node):
                q = _quat(node.WorldTransform().R())
            elif name in rots and name in ctrls:
                q = _quat_mul(tuple(rots[name]), sk.world_bind(node))
            else:                                           # unkeyed: follows its parent
                q = _quat_mul(posed_world(node.GetParent()), _quat(node.LocalTransform().R()))
            posed[key] = q
        return posed[key]

    keys = {}
    for name, b in sk.skin.items():
        if name not in rots or name not in ctrls or sk.top(b):
            continue
        parent_q = posed_world(b.GetParent())
        keys[name] = _quat_mul(_quat_mul(_quat_inv(parent_q), posed_world(b)), _quat_inv(_quat(b.LocalTransform().R())))
    for name, q in keys.items():
        _key_layer(ctrls[name], q)
    RLPy.RGlobal.RenderImage(eval_png)
    got = skin_rotations(av)
    err = {n: _quat_angle_deg(_quat_mul(tuple(got[n]), _quat_inv(tuple(rots[n])))) for n in rots if n in got}
    worst = max(err, key=err.get) if err else None
    return {"mode": "skin_rotations", "bones_keyed": len(keys), "bones_missing": sorted(set(rots) - set(sk.skin))[:20],
            "no_layer_control": sorted(n for n in sk.skin if n not in ctrls)[:20],
            "max_error_deg": round(err[worst], 4) if worst else None, "worst_bone": worst,
            "max_key_deg": round(max((_quat_angle_deg(q) for q in keys.values()), default=0.0), 3)}


def apply_pose(av, pose, eval_png):
    """pose: {"file": optional .rlPose, "keys": [{"bone": B, "axis": [x,y,z], "deg": d} |
    {"bone": B, "rotations": [[[x,y,z], d], ...]}], "skin_rotations": optional {bone: [w,x,y,z]}}
    or a path to such a JSON file. With skin_rotations (pose_reference step, fit_body) every
    bone is keyed to reproduce those skin rotations and "keys" are ignored: this poses an
    avatar whose bones were refit (a morph with AdjustBonesToFitMorph) exactly like the base
    it came from. Keys are evaluated with a render, so later reads and exports see them."""
    pose = read_pose(pose)
    if not pose:
        return {}
    if pose.get("file"):
        RLPy.RScene.SelectObject(av)
        with silent():
            timed("LoadFile pose %s" % os.path.basename(pose["file"]), RLPy.RFileIO.LoadFile, pose["file"])
    if pose.get("skin_rotations"):
        info = apply_skin_rotations(av, pose["skin_rotations"], eval_png)
        info["source"] = pose.get("skin_rotations_source")
        log("pose applied as skin rotations", json.dumps(info)[:400])
        if info["max_error_deg"] is not None and info["max_error_deg"] > 0.05:
            log("WARNING: skin rotations reproduced only to %.3f deg (%s)" % (info["max_error_deg"], info["worst_bone"]))
        return info
    for k in pose.get("keys", []):
        rots = k.get("rotations") or [[k.get("axis", [0, 0, 1]), k["deg"]]]
        key_bone(av, k["bone"], rots)
    ensure_dir(eval_png)
    RLPy.RGlobal.RenderImage(eval_png)
    log("pose applied", json.dumps(pose)[:400])
    return pose


def bone_positions(av, names=None):
    out = {}
    for b in av.GetSkeletonComponent().GetSkinBones():
        if names is None or b.GetName() in names:
            t = b.WorldTransform().T()
            out[b.GetName()] = [round(t.x, 2), round(t.y, 2), round(t.z, 2)]
    return out


# ---------------------------------------------------------------- shaping

def all_sliders(sh):
    """{id: (category, display name)} over every shaping category."""
    out = {}
    for c in sh.GetShapingMorphCatergoryNames():
        try:
            for i, n in zip(sh.GetShapingMorphIDs(c), sh.GetShapingMorphDisplayNames(c)):
                out[i] = (c, n)
        except Exception:
            pass
    return out


def resolve_slider(table, key):
    """key: a slider id, "Category/Path/Display Name", or a display name that is unique."""
    if key in table:
        return key
    hits = [i for i, (c, n) in table.items() if c + "/" + n == key]
    if not hits:
        hits = [i for i, (c, n) in table.items() if n == key]
    if len(hits) == 1:
        return hits[0]
    if not hits:
        raise KeyError("no shaping slider matches %r" % key)
    raise KeyError("%r matches %d sliders; use the id or Category/Name: %s" % (key, len(hits), hits[:6]))


def set_sliders(sh, weights, table=None):
    table = table or all_sliders(sh)
    done = {}
    for key, w in weights.items():
        sid = resolve_slider(table, key)
        st = sh.SetShapingMorphWeight(sid, float(w))
        done[key] = {"id": sid, "weight": float(sh.GetShapingMorphWeight(sid)), "ok": ok(st)}
    log("sliders set", json.dumps(done)[:800])
    return done


# ---------------------------------------------------------------- render, images

def render(av, path, view="front"):
    ensure_dir(path)
    RLPy.RScene.SelectObject(av)
    cam = RLPy.RScene.GetCurrentCamera()
    cam.SetCameraLocation(enum("ECameraLocationType_", VIEWS[view]))
    RLPy.RGlobal.RenderImage(path)
    return path


def render_all(av, renders):
    """renders: {"front": path, "face": path, ...}"""
    return {view: render(av, p, view) for view, p in (renders or {}).items()}


def write_png(path, width, height, rgb):
    """Solid-colour 8-bit RGB PNG with the standard library (no PIL inside CC5 needed)."""
    ensure_dir(path)
    row = b"\x00" + bytes(bytearray(rgb)) * width
    raw = row * height

    def chunk(tag, data):
        return (struct.pack(">I", len(data)) + tag + data
                + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF))

    png = (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
           + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b""))
    with open(path, "wb") as f:
        f.write(png)
    return path


def channel(name):
    """Texture channel enum from a short name: Diffuse, Normal, Opacity, Roughness, ..."""
    return enum("EMaterialTextureChannel_", name)


# ---------------------------------------------------------------- subdivision

def subdivision_info(av):
    info = {}
    for k in ("GetSubdivMeshLevel", "GetMaxSubdivMeshLevel", "GetRenderSubdivMeshLevel"):
        try:
            info[k] = getattr(av, k)()
        except Exception as e:
            info[k] = "unavailable: %s" % e
    try:
        s = RLPy.RGlobal.GetObjectSubdivisionSetting(av)
        info["object_setting"] = {f: getattr(s, f) for f in
                                  ("bSmoothMesh", "bSubdivision", "uRealTimeLevel", "uFinalRenderLevel")}
    except Exception as e:
        info["object_setting"] = "unavailable: %s" % e
    return info


def switch_subdivision(av, level):
    """Set the avatar's SubD level; exporters then write that level (OBJ, USD and FBX).
    Works on CC3+ bases although GetMaxSubdivMeshLevel() reads 0 for them. Returns the
    previous level, to switch back after the export."""
    prev = av.GetSubdivMeshLevel()
    st = av.SwitchSubdivMeshLevel(int(level))
    now = av.GetSubdivMeshLevel()
    log("SwitchSubdivMeshLevel %d: %s, level now %s" % (level, status_name(st), now))
    if now != int(level):
        raise RuntimeError("SwitchSubdivMeshLevel(%d) left the avatar at level %s" % (level, now))
    return prev


def set_object_subdivision(av, level, smooth=True):
    """Turn on CC5's smooth-mesh subdivision for the avatar; returns the previous setting."""
    prev = RLPy.RGlobal.GetObjectSubdivisionSetting(av)
    keep = {f: getattr(prev, f) for f in ("bSmoothMesh", "bSubdivision", "uRealTimeLevel", "uFinalRenderLevel")}
    s = RLPy.RMeshSubdivisionSetting()
    s.bSmoothMesh = bool(smooth)
    s.bSubdivision = level > 0
    s.uRealTimeLevel = int(level)
    s.uFinalRenderLevel = int(level)
    st = RLPy.RGlobal.SetObjectSubdivisionSetting(av, s)
    log("SetObjectSubdivisionSetting level %d: %s" % (level, status_name(st)))
    return keep


def restore_object_subdivision(av, keep):
    s = RLPy.RMeshSubdivisionSetting()
    for f, v in keep.items():
        setattr(s, f, v)
    RLPy.RGlobal.SetObjectSubdivisionSetting(av, s)


def count_obj(path):
    n = {"v": 0, "vt": 0, "f": 0}
    with open(path, encoding="utf-8", errors="replace") as f:
        for ln in f:
            if ln.startswith("v "):
                n["v"] += 1
            elif ln.startswith("vt "):
                n["vt"] += 1
            elif ln.startswith("f "):
                n["f"] += 1
    return n
