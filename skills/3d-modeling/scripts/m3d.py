#!/usr/bin/env python3
"""One entry point for the 3d-modeling toolkit.

    python m3d.py <command> [options]      python m3d.py <command> --help

Blender commands run headless from factory settings, so a user's start-up
file and add-ons never change a result. Host commands run under `uv` with
pinned dependencies when uv exists, else under this interpreter.
Every command prints one JSON object last; exit 0 = ran without
a hard fault (read the verdict and the warnings too), 1 = found faults,
2 = could not run.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
BLENDER = {  # command: (file, what it does)
    "probe": ("probe.py", "Blender version, GPU, live node sockets, enum values and operators"),
    "run": ("run.py", "run your Blender script with error hints and postconditions"),
    "lint": ("lint.py", "render-free audit of a model against its spec"),
    "shots": ("shots.py", "locked renders: reference camera, turntable, close-ups, several looks"),
    "search": ("search.py", "sweep or optimise the parameters of a build script against references"),
    "human": ("human.py", "MPFB/MakeHuman base: create, fit, look-dev, rig"),
    "pick": ("pick.py", "what lies under a pixel of a shot: object, surface point, nearest vertex"),
    "garment": ("garment.py", "fit a shirt, trousers, skirt or shoes to a rigged human: cut, drape, seam, skin"),
    "lights": ("lights.py", "solve the light of the reference photo, for `shots --lights`"),
    "portable": ("portable.py", "turn strands into cards and layered eyes into plain parts, which exporters can carry"),
    "project": ("project.py", "paint reference pictures onto the UVs through solved cameras"),
    "bake": ("bake.py", "bake shaders or a high-poly mesh into image maps"),
    "pose-test": ("pose_test.py", "bend the main joints, or those you name, and measure what breaks"),
    "export": ("export.py", "export, re-import in a fresh process, compare"),
}
HOST = {
    "camera": ("camera.py", "recover the reference camera: EXIF, vanishing points, known points", "numpy scipy opencv-python-headless pillow"),
    "matte": ("matte.py", "cut a subject from a plain background, fill an outline you marked, or check a supplied matte", "numpy opencv-python-headless"),
    "compare": ("compare.py", "reference against render: outline, edges, landmarks, colour, overlays", "numpy scipy opencv-python-headless mediapipe"),
    "face-fit": ("face_fit.py", "solve cameras and MakeHuman face targets from photos", "numpy scipy opencv-python-headless mediapipe"),
    "face-refine": ("face_refine.py", "render the fitted face, measure the flow to each photo, refit, repeat", "numpy scipy opencv-python-headless mediapipe"),
    "pose-fit": ("pose_fit.py", "solve pose and camera from joints marked in a photo", "numpy scipy opencv-python-headless"),
    "wrap": ("wrap.py", "wrap a clean base onto a scan or generated mesh", "numpy scipy opencv-python-headless"),
    "sheet": ("sheet.py", "put images on one labelled contact sheet, or rulers round one (--ruler)", "numpy opencv-python-headless"),
    "licences": ("licences.py", "check sources.json for anything the project may not ship", ""),
}


# The versions every published number and the face detector's correction were measured with.
CACHE = Path.home() / ".cache/3d-modeling"
MODEL_URL = "https://storage.googleapis.com/mediapipe-models/face_landmarker/face_landmarker/float16/1/face_landmarker.task"
IMPORT = {"numpy": "numpy", "scipy": "scipy", "opencv-python-headless": "cv2", "mediapipe": "mediapipe", "pillow": "PIL"}
PINS = {"numpy": "2.5.5", "scipy": "1.18.1", "opencv-python-headless": "5.1.0.95", "mediapipe": "1.4.0", "pillow": "13.0.0"}


def find_blender() -> str | None:
    if (c := os.environ.get("BLENDER")) and Path(c).exists():
        return c
    roots = [Path(os.environ.get("ProgramFiles", "C:/Program Files")) / "Blender Foundation", Path("/Applications")]
    hits = [p for r in roots if r.is_dir() for pat in ("*/blender.exe", "Blender*.app/Contents/MacOS/Blender") for p in r.glob(pat)]
    best = str(max(hits, key=lambda p: ("5.1" in str(p), str(p)))) if hits else None  # the version this was tested on, before a newer one
    return best if best and "5.1" in best else shutil.which("blender") or best


GPU_FAULT = re.compile(r"in (CUDA|OptiX|HIP|Metal|oneAPI) (queue|device)|(CUDA|OPTIX|HIP)_ERROR|Illegal address|out of GPU memory", re.I)
REPAIR = "The graphics driver failed, not your model. Close other GPU work, or set M3D_CPU=1 to render on the processor (slower)."


def blender(file: str, args: list[str], again: bool = True) -> int:
    exe = find_blender()
    if not exe:
        print(json.dumps({"ok": False, "error": "Blender not found. Set BLENDER to its executable."}))
        return 2
    cmd = [exe, "-b", "--factory-startup", "--python-exit-code", "3", "-P", str(HERE / "bl" / file), "--", *args]
    env = dict(os.environ, PYTHONIOENCODING="utf-8")
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=env)
    out, seen = [], False
    noise = re.compile(r"^(Blender \d|Blender quit|Fra:|Saved:|\s*Time:|Read prefs|\d\d:\d\d\.\d+ +\w+ +\||Info:|Warning: region|\s*$)")
    for raw in p.stdout:
        line = raw.decode("utf-8", "replace").rstrip()
        if line.startswith("@@"):  # result marker written by bl/common.py
            if GPU_FAULT.search(line) and not json.loads(line[2:]).get("ok"):  # the graphics driver failed, not the model
                if again and file != "run.py":
                    p.wait()
                    print("graphics driver fault; trying once more", file=sys.stderr, flush=True)
                    return blender(file, args, False)
                line = "@@" + json.dumps({**json.loads(line[2:]), "repair": REPAIR})
            seen = True
            print(line[2:], flush=True)
        elif not noise.match(line):
            out.append(line)
            print(line, file=sys.stderr, flush=True)
    code = p.wait()
    if not seen:
        if again and file != "run.py" and GPU_FAULT.search("\n".join(out)):
            print("graphics driver fault; trying once more", file=sys.stderr, flush=True)
            return blender(file, args, False)
        print(json.dumps({"ok": False, "error": "Blender stopped without a result", "exit": code, "tail": out[-15:], **({"repair": REPAIR} if GPU_FAULT.search("\n".join(out)) else {})}))
        return 2
    return code if code in (0, 1, 2) else 2


def python_for(deps: str, offline: bool = True) -> list[str]:
    if deps and shutil.which("uv") and not os.environ.get("M3D_NO_UV"):
        return ["uv", "run", "-q", *(["--offline"] if offline else []), "--no-project", "--python", "3.12"] + [x for d in deps.split() for x in ("--with", f"{d}=={PINS[d]}")] + ["python"]
    return [sys.executable]


def ready(deps: str) -> bool:
    return not deps or subprocess.run(python_for(deps) + ["-c", "import " + ", ".join(IMPORT[d] for d in deps.split())], capture_output=True).returncode == 0


def host(file: str, deps: str, args: list[str]) -> int:
    mark = CACHE / ("ready-" + hashlib.sha1((deps + repr(PINS) + str(shutil.which("uv") and not os.environ.get("M3D_NO_UV") or sys.executable)).encode()).hexdigest()[:12])
    if deps and not mark.exists():
        if not ready(deps):
            print(json.dumps({"ok": False, "error": f"missing Python packages: {deps}. Run `m3d setup` to see what would be downloaded; it needs the user's yes."}))
            return 2
        CACHE.mkdir(parents=True, exist_ok=True)
        mark.touch()
    env = dict(os.environ, PYTHONIOENCODING="utf-8", GLOG_minloglevel="3", TF_CPP_MIN_LOG_LEVEL="3")
    return subprocess.call(python_for(deps) + [str(HERE / "host" / file), *args], env=env)


def setup(args: list[str]) -> int:
    """Say what is missing on this machine; download it only with --yes."""
    if {"-h", "--help"} & set(args):
        print("m3d setup [--yes]: list what is missing on this machine; with --yes also download it")
        return 0
    every = " ".join(PINS)
    have = [Path(os.environ.get("M3D_FACE_MODEL", "-")), CACHE / "face_landmarker.task"]
    need = []
    if not ready(every):
        need.append({"what": "Python packages " + ", ".join(f"{k} {v}" for k, v in PINS.items()) + ", and Python 3.12 if uv has none", "from": "pypi.org", "size": "about 250 MB", "to": "uv's cache"})
    if not any(p.is_file() for p in have):
        need.append({"what": "MediaPipe face landmark model (Apache-2.0)", "from": MODEL_URL, "size": "about 4 MB", "to": str(CACHE)})
    if need and "--yes" in args:
        import urllib.request
        if not ready(every) and not shutil.which("uv"):
            print(json.dumps({"ok": False, "error": "uv is not installed, so the Python packages cannot be fetched: install uv, or install them into this Python yourself", "packages": PINS}))
            return 2
        if not ready(every) and subprocess.call(python_for(every, offline=False) + ["-c", "pass"]):
            print(json.dumps({"ok": False, "error": "uv could not install the packages"}))
            return 2
        if not any(p.is_file() for p in have):
            CACHE.mkdir(parents=True, exist_ok=True)
            part = CACHE / "face_landmarker.part"  # a download that breaks off must not pass for the model
            try:
                urllib.request.urlretrieve(MODEL_URL, part)
            except Exception as e:
                print(json.dumps({"ok": False, "error": f"could not download the face model: {e}", "from": MODEL_URL}))
                return 2
            part.replace(CACHE / "face_landmarker.task")
        need = [] if ready(every) else need
    exe = find_blender()
    mpfb = ver = None
    if exe:
        p = subprocess.run([exe, "-b", "--factory-startup", "--python-expr", "import addon_utils;import bpy;import importlib.util as u;print('@@vdb', bool(u.find_spec('openvdb')));print('@@ver', bpy.app.version_string);print('@@mpfb', any(m.__name__.split('.')[-1] == 'mpfb' for m in addon_utils.modules()))"], capture_output=True, text=True, encoding="utf-8", errors="replace")
        mpfb = "@@mpfb True" in p.stdout
        ver = next((x[6:].strip() for x in p.stdout.splitlines() if x.startswith("@@ver")), None)
    tips = [] if shutil.which("uv") or ready(every) else ["no uv on this machine: install it, or install the packages into this Python yourself"]
    if ver and not ver.startswith("5.1"):
        tips.append(f"Blender {ver}: these tools were tested on 5.1 only, so run the whole `selftest` before you trust them")
    if exe and "@@vdb False" in p.stdout:
        tips.append("this build of Blender lacks openvdb, which `garment` needs: use the build from blender.org")
    if mpfb is False:
        tips.append("MPFB (people only) is not installed: with the user's yes, `blender --online-mode --command extension install --sync --enable mpfb`")
    print(json.dumps({"notes": tips, "mpfb": mpfb, "ok": not need and bool(exe), "blender": exe, "blender_version": ver, "uv": shutil.which("uv"), "to_download": need, **({"next": "ask the user, then run `m3d setup --yes`"} if need else {})}))
    return 0 if not need and exe else 1


def main() -> int:
    a = sys.argv[1:]
    if not a or a[0] in ("-h", "--help"):
        print(__doc__)
        for k, v in {"setup": ("", "what this machine lacks; downloads it only with --yes"), **BLENDER, **HOST, "selftest": ("", "tests with planted faults to find and clean models to pass")}.items():
            print(f"  {k:10} {v[1]}")
        return 0
    c, rest = a[0], a[1:]
    if c in BLENDER:
        return blender(BLENDER[c][0], rest)
    if c in HOST:
        return host(HOST[c][0], HOST[c][2], rest)
    if c == "setup":
        return setup(rest)
    if c == "selftest":
        return subprocess.call([sys.executable, str(HERE / "selftest.py"), *rest])
    print(json.dumps({"ok": False, "error": f"unknown command {c}", "commands": sorted([*BLENDER, *HOST, 'setup', 'selftest'])}))
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
