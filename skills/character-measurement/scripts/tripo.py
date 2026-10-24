# /// script
# requires-python = ">=3.12"
# dependencies = ["requests>=2.31"]
# ///
"""Drive the Tripo API (V3) and keep the provenance beside every result.
The key comes from the TRIPO_API_KEY environment variable and is never printed.
Every command prints one JSON object to stdout.

  tripo.py balance
  tripo.py usage                          recent tasks with their credits
  tripo.py image-to-model IMAGE --out DIR [generation options]
  tripo.py multiview-to-model --front F [--left L] [--back B] [--right R] --out DIR [generation options]
  tripo.py multiview-to-model --task MV_TASK --out DIR [generation options]
  tripo.py image-to-image IMAGE [IMAGE ...] --prompt TEXT --out DIR [image options]
  tripo.py image-to-multiview IMAGE --out DIR
  tripo.py edit-multiview (--task MV_TASK | IMAGE) --edit VIEW=PROMPT [--edit ...] --out DIR
  tripo.py texture (MODEL | --task ID) --out DIR [texture options]
  tripo.py segment (MODEL | --task ID) --out DIR [--seg-model M] [--granularity G] [--no-split] [--ref-image I]
  tripo.py complete --task SEGMENT_TASK --out DIR [--part NAME ...] [--mode ai_completion|quick_cap]
  tripo.py import MODEL --out DIR         normalise an external mesh; reports normalize_scale
  tripo.py rig-check (MODEL | --task ID) --out DIR     output.riggable and the suggested rig_type
  tripo.py rig (MODEL | --task ID) --out DIR [rig options]
  tripo.py retarget --task RIG_TASK --out DIR [--animation PRESET ...] [--in-place]
  tripo.py task TASK_ID --out DIR         resume: poll an existing task and download it

Options (generation):
  --model ID               default v3.1-20260211 (H3.1); P1-20260311 / P2-20260801 for low-poly
  --texture-quality Q      fast | standard | detailed (default) | extreme (8K, extra credits)
  --texture-version V      pin the texture model (v3.5-20260815 enables fast and --no-delight)
  --geometry-quality Q     standard (default) | detailed (Ultra, finer geometry)
  --face-limit N           cap the polycount (default: adaptive)
  --model-seed N / --texture-seed N   reproducible geometry / texture
  --no-pbr                 base colour only (default: PBR maps)
  --no-texture             geometry only
  --autofix                let Tripo enhance a weak input image first (image-to-model)
Options (image-to-image):
  --model M                seedream_v5 (default) | chat_image_2.5_sunburst (keeps untouched
                           pixels closest) | chat_image_2.5_flare | chat_image_2 | banana_pro | ...
  --size WxH  --quality low|medium|high|xhigh|max  --background auto|opaque|transparent
  --template t_pose|character_completion|3d_enhance|variants|figure
  With several images the prompt refers to them as image[1], image[2], ...
Options (texture):
  --text T [--style-image I] | --image I | --front F --left L [--back B] [--right R]
  --texture-model V (default v3.0-20250812) --texture-quality Q --texture-seed N
  --alignment original_image|geometry  --part NAME ...  --no-pbr  --no-bake  --no-delight
Options (rig, retarget):
  --rig-model V            v3.0-20260909 (default; humanoids) | v1.0-20240301 (biped, 90+
                           presets) | v2.5-20260210 (creatures)
  --rig-type T             biped (default) | quadruped | hexapod | octopod | avian | serpentine
                           | aquatic | others
  --spec S                 biped skeleton convention: unity (default) | mixamo | actorcore |
                           unreal | vrm | tripo
  --animation PRESET       repeat up to 5 (default preset:idle); v2.5/v3.0 rigs know preset:idle,
                           walk, run, dive, climb, jump, slash, shoot, hurt, fall, turn
  --out-format F           fbx (default) | glb
Options (all):
  --ledger FILE            append one JSON line per call: endpoint, task, status, credits
  --timeout SEC            polling limit (default 1200)

Writes into DIR every file the task returns (<stem>_<task>.glb, <stem>_<task>_preview.*,
<stem>_<task>_<output>.png for images and views) and <stem>_<task>.json: inputs with
their SHA-256, every request parameter, the task record, the non-URL outputs (e.g.
normalize_scale, part lists), credits consumed, balance before and after. Output URLs
expire after about 5 minutes, so files are downloaded the moment the task succeeds.

Tripo exports X-forward by default: gate the result with front axis +X. Post-processing
an uploaded mesh (texture, segment, import) normalises it first: divide by the recorded
normalize_scale to get back to the original size.
Each call spends credits; `balance` first. Charged in October 2026 (credits_consumed):
image-to-model or multiview-to-model with detailed texture 40 (standard geometry) or 60
(--geometry-quality detailed); texture 20; segment 40; complete 50; edit-multiview 15;
image-to-multiview 10; image-to-image 10 (chat_image_2.5_sunburst, quality medium) or 5
(seedream_v5); import 0; rig-check 0; rig 25; retarget 10 (one preset). A rigged or
retargeted FBX keeps the +X facing and Tripo's scale (about 1 m tall); the v3.0 rig
with --spec unity names its bones the Unity Humanoid way (Hips, Left_UpperArm, ...).
Rig and retarget outputs put the base-colour image in the normal-map slot and drop
the metallic-roughness map: repair them (character-builder's fix_rig_materials.py)
before rendering or gating, or lit renders come out dark and blotchy.
Content moderation runs at submission (code 2008): a rejected input costs nothing, and
it is not deterministic, so an identical resubmission sometimes passes. Never edit an
image to get it past moderation.
Segment re-unwraps every part and re-bakes its textures at 64-1024 px; texture with
--part keeps geometry and UVs and replaces only that part's maps (vertex order changes).
"""
import argparse
import datetime as dt
import hashlib
import json
import os
import sys
import time
from pathlib import Path

import requests

BASE = "https://openapi.tripo3d.ai/v3"
DONE = {"success", "failed", "cancelled", "banned", "expired"}
PRESIGN_ABOVE = 60 * 1024 * 1024    # the docs recommend presigned upload above 60 MB
VIEWS = ("front", "left", "back", "right")
UPLOADED = {}                       # file_token -> portable path, to scrub tokens from records


class TripoError(RuntimeError):
    pass


def key():
    k = os.environ.get("TRIPO_API_KEY")
    if not k and sys.platform == "win32":
        # A user variable set after this shell started is in the registry only.
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as h:
                k = winreg.QueryValueEx(h, "TRIPO_API_KEY")[0]
        except OSError:
            k = None
    if not k:
        raise TripoError("TRIPO_API_KEY is not set")
    return k


def call(method, path, *, json_body=None, files=None, retries=5):
    """One API call with backoff on 429/5xx. Raises TripoError with Tripo's code."""
    url = path if path.startswith("http") else BASE + path
    for attempt in range(retries):
        r = requests.request(method, url, headers={"Authorization": f"Bearer {key()}"},
                             json=json_body, files=files, timeout=120)
        if r.status_code == 429 or r.status_code >= 500:
            wait = int(r.headers.get("Retry-After", 0)) or 2 ** attempt
            time.sleep(min(wait, 60))
            continue
        try:
            body = r.json()
        except ValueError:
            raise TripoError(f"HTTP {r.status_code}: non-JSON response")
        if r.status_code != 200 or body.get("code") != 0:
            raise TripoError(f"HTTP {r.status_code} code {body.get('code')}: {body.get('message')}"
                             + (f" ({body['suggestion']})" if body.get("suggestion") else ""))
        return body["data"]
    raise TripoError(f"{method} {path}: still rate-limited after {retries} attempts")


def balance():
    return call("GET", "/account/balance")


def upload(path):
    if Path(path).stat().st_size > PRESIGN_ABOVE:
        d = call("POST", "/files/presign", json_body={"format": Path(path).suffix.lstrip(".").lower()})
        with open(path, "rb") as f:
            r = requests.put(d["presigned_url"], data=f, timeout=1800,
                             headers={"Content-Type": "application/octet-stream"})
        r.raise_for_status()
        token = d["file_token"]
    else:
        with open(path, "rb") as f:
            token = call("POST", "/files", files={"file": (Path(path).name, f)})["file_token"]
    UPLOADED[token] = portable(path)
    return token


def portable(path):
    """Records may be committed: keep paths relative to where the command ran."""
    try:
        return Path(path).resolve().relative_to(Path.cwd().resolve()).as_posix()
    except ValueError:
        return Path(path).as_posix()


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def provenance(path):
    return {"path": portable(path), "sha256": sha256(path)}


def scrub(obj):
    """Request bodies as records: uploaded file tokens become the paths they came from."""
    if isinstance(obj, dict):
        return {k: scrub(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [scrub(v) for v in obj]
    return f"file:{UPLOADED[obj]}" if isinstance(obj, str) and obj in UPLOADED else obj


def poll(task_id, timeout):
    t0 = time.time()
    while True:
        task = call("GET", f"/tasks/{task_id}")
        if task.get("status") in DONE:
            return task
        if time.time() - t0 > timeout:
            raise TripoError(f"task {task_id} still {task.get('status')} after {timeout}s; "
                             f"resume with: tripo.py task {task_id} --out DIR")
        time.sleep(2)   # the docs ask for at most one query per second


def download(url, dest):
    with requests.get(url, stream=True, timeout=300) as r:
        r.raise_for_status()
        with open(dest, "wb") as f:
            for chunk in r.iter_content(1 << 20):
                f.write(chunk)
    return str(dest)


def is_url(v):
    return isinstance(v, str) and v.startswith("http")


def split_output(output):
    """(non-URL fields, {key: url}). Multiview tasks nest their four view URLs one level
    down (output.generate_multiview_image.front_view_url, ...); signed URLs never go
    into a record."""
    fields, urls = {}, {}
    for k, v in output.items():
        if is_url(v):
            urls[k] = v
        elif isinstance(v, dict):
            f, u = split_output(v)
            urls.update(u)
            if f:
                fields[k] = f
        else:
            fields[k] = v
    return fields, urls


def finish(task, out_dir, stem, record):
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    tid = task["task_id"].replace("task_", "")[:12]
    fields, urls = split_output(task.get("output") or {})
    result = {"task_id": task["task_id"], "type": task.get("type"), "status": task.get("status"),
              "credits_consumed": task.get("credits_consumed"), "files": {}, "output": fields}
    if task.get("status") == "success":
        for k, url in urls.items():
            name = {"model_url": "model", "rendered_image_url": "preview"}.get(k, k.removesuffix("_url"))
            ext = Path(url.split("?")[0]).suffix or (".glb" if "model" in k else ".png")
            suffix = "" if name == "model" else f"_{name}"
            result["files"][name] = download(url, out_dir / f"{stem}_{tid}{suffix}{ext}")
    else:
        result["error"] = {"code": task.get("error_code"), "message": task.get("error_message")}
        if task.get("status") == "banned":
            result["error"]["hint"] = "content policy rejected the input: record it and move on"
    record = {**record, "task": {k: v for k, v in task.items() if k != "output"}, "result": result}
    try:
        record["balance_after"] = balance()
    except TripoError as e:
        record["balance_after"] = f"unavailable: {e}"
    rec_path = out_dir / f"{stem}_{tid}.json"
    rec_path.write_text(json.dumps(record, indent=2))
    result["record"] = str(rec_path)
    result["balance_after"] = record["balance_after"]
    return result


def submit(a, endpoint, body, inputs, stem, **extra):
    before = balance()
    task_id = call("POST", endpoint, json_body=body)["task_id"]
    record = {"endpoint": endpoint, "params": scrub({k: v for k, v in body.items() if k not in ("input", "inputs")}),
              "inputs": inputs, "balance_before": before, **extra}
    return finish(poll(task_id, a.timeout), a.out, stem, record)


def model_source(a):
    """A mesh input: a local file (uploaded) or a previous task's output."""
    if a.task:
        return a.task, {"task_id": a.task}, a.task.replace("task_", "t")[:9]
    if not a.model_file:
        raise TripoError("pass a model file or --task")
    return upload(a.model_file), {"model": provenance(a.model_file)}, Path(a.model_file).stem


# ---------------------------------------------------------------------------- commands

def gen_params(a):
    p = {"model": a.model, "texture": not a.no_texture, "pbr": not (a.no_pbr or a.no_texture)}
    if not a.no_texture:
        p["texture_quality"] = a.texture_quality
        if a.texture_version:
            p["texture_version"] = a.texture_version
        if a.texture_seed is not None:
            p["texture_seed"] = a.texture_seed
    p["geometry_quality"] = a.geometry_quality
    if a.cmd == "image-to-model":
        p["enable_image_autofix"] = a.autofix
    if a.face_limit:
        p["face_limit"] = a.face_limit
    if a.model_seed is not None:
        p["model_seed"] = a.model_seed
    if a.model.startswith("v2"):
        p.pop("geometry_quality")   # the docs: never with v2.5
    return p


def generate(a):
    params = gen_params(a)
    if a.cmd == "image-to-model":
        inputs = {"image": provenance(a.image)}
        body = {**params, "input": upload(a.image)}
        endpoint, stem = "/generation/image-to-model", Path(a.image).stem
    elif a.task:
        if any(getattr(a, v) for v in VIEWS):
            raise TripoError("--task replaces the view images: pass one or the other")
        inputs = {"multiview_task": a.task}
        body = {**params, "inputs": [{"task_id": a.task.removeprefix("task_")}]}
        endpoint, stem = "/generation/multiview-to-model", "mv_" + a.task.replace("task_", "")[:8]
    else:
        views = {v: getattr(a, v) for v in VIEWS if getattr(a, v)}
        if "front" not in views or len(views) < 2:
            raise TripoError("multiview needs the front view plus at least one more")
        inputs = {v: provenance(p) for v, p in views.items()}
        body = {**params, "inputs": [{v: upload(p)} for v, p in views.items()]}
        endpoint, stem = "/generation/multiview-to-model", Path(a.front).stem + "_mv"
    return submit(a, endpoint, body, inputs, stem, export_orientation="+x (Tripo default)")


def image_to_image(a):
    tokens = [upload(p) for p in a.images]
    body = {"model": a.model, "prompt": a.prompt, "output_format": a.format}
    body.update({"input": tokens[0]} if len(tokens) == 1 else {"inputs": tokens})
    for k in ("size", "quality", "background", "template", "aspect_ratio"):
        if getattr(a, k):
            body[k] = getattr(a, k)
    inputs = {f"image[{i + 1}]": provenance(p) for i, p in enumerate(a.images)}
    return submit(a, "/generation/image-to-image", body, inputs, Path(a.images[0]).stem + "_i2i")


def image_to_multiview(a):
    body = {"input": upload(a.image)}
    return submit(a, "/generation/image-to-multiview", body, {"image": provenance(a.image)},
                  Path(a.image).stem + "_mv")


def edit_multiview(a):
    edits = []
    for e in a.edit:
        view, _, prompt = e.partition("=")
        if view not in VIEWS or not prompt:
            raise TripoError(f"--edit takes VIEW=PROMPT with VIEW one of {VIEWS}; got {e!r}")
        edits.append({"prompt": prompt, "view": view})
    if a.task:
        src, inputs, stem = a.task, {"multiview_task": a.task}, "mv_" + a.task.replace("task_", "")[:8]
    elif a.image:
        src, inputs, stem = upload(a.image), {"image": provenance(a.image)}, Path(a.image).stem
    else:
        raise TripoError("pass a multiview image or --task")
    return submit(a, "/generation/edit-multiview", {"input": src, "prompts": edits}, inputs, stem + "_edit")


def texture(a):
    src, inputs, stem = model_source(a)
    prompt = {}
    views = {v: getattr(a, v) for v in VIEWS if getattr(a, v)}
    if sum(bool(x) for x in (a.text, a.image, views)) > 1:
        raise TripoError("--text, --image and the view images are mutually exclusive")
    if a.text:
        prompt["text"] = a.text
        if a.style_image:
            prompt["style_image"] = {"file_token": upload(a.style_image)}
            inputs["style_image"] = provenance(a.style_image)
    elif a.image:
        prompt["image"] = {"file_token": upload(a.image)}
        inputs["image"] = provenance(a.image)
    elif views:
        if "front" not in views or len(views) < 2:
            raise TripoError("texture views need the front view plus at least one more")
        prompt["images"] = [{v: {"file_token": upload(p)}} for v, p in views.items()]
        inputs.update({v: provenance(p) for v, p in views.items()})
    body = {"input": src, "model": a.texture_model, "texture_quality": a.texture_quality,
            "pbr": not a.no_pbr, "bake": not a.no_bake, "texture_alignment": a.alignment}
    if prompt:
        body["texture_prompt"] = prompt
    if a.texture_seed is not None:
        body["texture_seed"] = a.texture_seed
    if a.part:
        body["part_names"] = a.part
    if a.texture_model.startswith("v3.5"):
        body["delight"] = not a.no_delight
    return submit(a, "/models/texture", body, inputs, stem + "_tex")


def segment(a):
    src, inputs, stem = model_source(a)
    body = {"input": src, "model": a.seg_model}
    if a.seg_model.startswith("v2"):
        if a.ref_image:
            body["ref_image"] = upload(a.ref_image)
            inputs["ref_image"] = provenance(a.ref_image)
        else:
            body["segmentation_granularity"] = a.granularity
            body["split_by_connectivity"] = not a.no_split
    return submit(a, "/mesh/segment", body, inputs, stem + "_seg")


def complete(a):
    body = {"input": a.task, "completion_mode": a.mode}
    if a.part:
        body["part_names"] = a.part
    return submit(a, "/mesh/complete", body, {"segment_task": a.task},
                  "c_" + a.task.replace("task_", "")[:8])


def import_model(a):
    return submit(a, "/models/import", {"input": upload(a.model_file)},
                  {"model": provenance(a.model_file)}, Path(a.model_file).stem + "_import")


def rig_check(a):
    src, inputs, stem = model_source(a)
    return submit(a, "/animations/rig-check", {"input": src}, inputs, stem + "_rigcheck")


def rig(a):
    src, inputs, stem = model_source(a)
    body = {"input": src, "model": a.rig_model, "rig_type": a.rig_type, "out_format": a.out_format}
    if a.rig_type == "biped":
        body["spec"] = a.spec
    return submit(a, "/animations/rig", body, inputs, stem + "_rig")


def retarget(a):
    animations = a.animation or ["preset:idle"]
    if len(animations) > 5:
        raise TripoError("retarget takes at most 5 animations per call")
    body = {"input": a.task, "out_format": a.out_format, "animate_in_place": a.in_place}
    body.update({"animation": animations[0]} if len(animations) == 1 else {"animations": animations})
    return submit(a, "/animations/retarget", body, {"rig_task": a.task},
                  "anim_" + a.task.replace("task_", "")[:8])


def ledger(path, cmd, out):
    """One line per call, so a budget can be checked without opening every record."""
    line = {"time": dt.datetime.now().isoformat(timespec="seconds"), "cmd": cmd,
            "task_id": out.get("task_id"), "status": out.get("status"),
            "credits_consumed": out.get("credits_consumed"), "record": out.get("record"),
            "error": out.get("error")}
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(line) + "\n")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("balance")
    sub.add_parser("usage")
    i = sub.add_parser("image-to-model")
    i.add_argument("image")
    m = sub.add_parser("multiview-to-model")
    for v in VIEWS:
        m.add_argument(f"--{v}")
    m.add_argument("--task", help="reuse the four views of an image-to-multiview or edit-multiview task")
    ii = sub.add_parser("image-to-image")
    ii.add_argument("images", nargs="+")
    ii.add_argument("--prompt", required=True)
    ii.add_argument("--model", default="seedream_v5")
    ii.add_argument("--format", default="png", choices=("png", "jpeg"))
    for k in ("size", "quality", "background", "template", "aspect_ratio"):
        ii.add_argument("--" + k.replace("_", "-"), dest=k)
    imv = sub.add_parser("image-to-multiview")
    imv.add_argument("image")
    em = sub.add_parser("edit-multiview")
    em.add_argument("image", nargs="?")
    em.add_argument("--task")
    em.add_argument("--edit", action="append", required=True, metavar="VIEW=PROMPT")
    tx = sub.add_parser("texture")
    sg = sub.add_parser("segment")
    rc = sub.add_parser("rig-check")
    rg = sub.add_parser("rig")
    for p in (tx, sg, rc, rg):
        p.add_argument("model_file", nargs="?")
        p.add_argument("--task")
    rg.add_argument("--rig-model", default="v3.0-20260909")
    rg.add_argument("--rig-type", default="biped", choices=("biped", "quadruped", "hexapod", "octopod",
                                                           "avian", "serpentine", "aquatic", "others"))
    rg.add_argument("--spec", default="unity", choices=("unity", "mixamo", "actorcore", "unreal", "vrm", "tripo"))
    rt = sub.add_parser("retarget")
    rt.add_argument("--task", required=True, help="the rig task id")
    rt.add_argument("--animation", action="append", help="a preset id; repeat up to 5 (default preset:idle)")
    rt.add_argument("--in-place", action="store_true", help="play the animation without displacement")
    for p in (rg, rt):
        p.add_argument("--out-format", default="fbx", choices=("fbx", "glb"))
    tx.add_argument("--text")
    tx.add_argument("--style-image")
    tx.add_argument("--image")
    for v in VIEWS:
        tx.add_argument(f"--{v}")
    tx.add_argument("--texture-model", default="v3.0-20250812")
    tx.add_argument("--texture-quality", default="detailed", choices=("fast", "standard", "detailed", "extreme"))
    tx.add_argument("--texture-seed", type=int)
    tx.add_argument("--alignment", default="original_image", choices=("original_image", "geometry"))
    tx.add_argument("--no-pbr", action="store_true")
    tx.add_argument("--no-bake", action="store_true")
    tx.add_argument("--no-delight", action="store_true")
    sg.add_argument("--seg-model", default="v1.0-20250506", help="v2.0-20260430 (Beta) labels parts")
    sg.add_argument("--granularity", default="balanced", choices=("simple", "balanced", "detailed"))
    sg.add_argument("--no-split", action="store_true", help="v2: do not split by connectivity")
    sg.add_argument("--ref-image", help="v2: a segmentation-mask image")
    cp = sub.add_parser("complete")
    cp.add_argument("--task", required=True, help="a mesh/segment task id")
    cp.add_argument("--mode", default="ai_completion", choices=("ai_completion", "quick_cap"))
    for p in (tx, cp):
        p.add_argument("--part", action="append", help="part name from the segment task (repeat)")
    im = sub.add_parser("import")
    im.add_argument("model_file")
    t = sub.add_parser("task")
    t.add_argument("task_id")
    spending = (i, m, ii, imv, em, tx, sg, cp, im, rc, rg, rt, t)
    for p in spending:
        p.add_argument("--out", required=True)
        p.add_argument("--timeout", type=int, default=1200)
        p.add_argument("--ledger", default=os.environ.get("TRIPO_LEDGER"))
    for p in (i, m):
        p.add_argument("--model", default="v3.1-20260211")
        p.add_argument("--texture-quality", default="detailed",
                       choices=("fast", "standard", "detailed", "extreme"))
        p.add_argument("--texture-version")
        p.add_argument("--geometry-quality", default="standard", choices=("standard", "detailed"))
        p.add_argument("--face-limit", type=int)
        p.add_argument("--model-seed", type=int)
        p.add_argument("--texture-seed", type=int)
        p.add_argument("--no-pbr", action="store_true")
        p.add_argument("--no-texture", action="store_true")
        p.add_argument("--autofix", action="store_true")
    a = ap.parse_args()
    run = {"image-to-model": generate, "multiview-to-model": generate, "image-to-image": image_to_image,
           "image-to-multiview": image_to_multiview, "edit-multiview": edit_multiview,
           "texture": texture, "segment": segment, "complete": complete, "import": import_model,
           "rig-check": rig_check, "rig": rig, "retarget": retarget}
    try:
        if a.cmd == "balance":
            out = balance()
        elif a.cmd == "usage":
            out = call("GET", "/account/usage")
        elif a.cmd == "task":
            out = finish(poll(a.task_id, a.timeout), a.out, a.task_id.replace("task_", "t"),
                         {"resumed": True})
        else:
            out = run[a.cmd](a)
    except (TripoError, requests.RequestException) as e:
        out = {"error": str(e)}
        if "code 2008" in str(e):
            # Rejected at submission, so nothing was charged. Record it and move on:
            # never edit an image to get it past moderation.
            out["hint"] = ("content policy rejected the input (no credits charged). An identical "
                           "resubmission sometimes passes; never edit the image. If it keeps failing, "
                           "regenerating in Tripo Studio is a manual step")
        if getattr(a, "ledger", None):
            ledger(a.ledger, a.cmd, {**out, "status": "rejected" if "code 2008" in str(e) else "error",
                                     "credits_consumed": 0})
        print(json.dumps(out, indent=2))
        sys.exit(1)
    if getattr(a, "ledger", None) and a.cmd not in ("balance", "usage"):
        ledger(a.ledger, a.cmd, out)
    print(json.dumps(out, indent=2))


if __name__ == "__main__":
    main()
