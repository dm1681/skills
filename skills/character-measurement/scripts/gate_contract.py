"""Evidence and review invariants shared by the stage runner and finalizer."""
import hashlib
import json
from pathlib import Path

STAGES = ("generated", "cleanup", "texture", "rig")
ITEMS = {
    "back": "Back plausible, no hallucinated surfaces",
    "arms": "Arms separated from torso, no webbing",
    "hands": "Fingers distinct (minor fusing acceptable for rigs without finger bones)",
    "legs": "Legs separated and feet distinct",
    "islands": "No floating shards or islands",
    "seams": "Texture seams acceptable on face and chest",
    "visual": "No other visible defects (record notes below)",
}


def checklist_items(stage, regression):
    items = ITEMS.copy()
    if regression:
        items["heatmaps"] = "Reviewed every regression heatmap against the intended changes"
    if stage in ("cleanup", "texture"):
        items["silhouette"] = "Checked the silhouette against the previous stage"
    if stage == "rig":
        items["deformation"] = "Spot-checked deformation and verified the rest-pose head shots"
    return items


def checklist(character, stage, folder, regression):
    lines = [f"# Structural checklist -- {character} / {stage}", "",
             "After inspecting the evidence, mark each item [x] and keep its ID and wording.",
             f'Run `gate.py finalize "{folder}"` when finished.', ""]
    lines.extend(f"- [ ] {key} - {label}" for key, label in checklist_items(stage, regression).items())
    return "\n".join([*lines, "", "Notes", ""])


def unchecked(text, stage, regression):
    lines = [line.strip().replace("[X]", "[x]") for line in text.splitlines()]
    missing = []
    for key, label in checklist_items(stage, regression).items():
        item = f"{key} - {label}"
        if lines.count(f"- [x] {item}") != 1 and f"- [ ] {item}" not in lines:
            missing.append(item)
    missing.extend(line for line in lines if line.startswith("- [ ]"))
    return list(dict.fromkeys(missing))


def digest(path):
    path = Path(path)
    if not path.is_file():
        raise SystemExit(f"Missing file: {path}")
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def inputs(c):
    paths = [c["config_path"], *c["calibration"]["files"].values()]
    for ref in c["references"]:
        paths.extend(ref.get(k) for k in ("path", "matte", "tier1_evidence"))
    return {str(p): digest(p) for p in paths if p}


def artifacts(folder):
    return {p.relative_to(folder).as_posix(): digest(p)
            for name in ("renders", "gates", "overlays") for p in (folder / name).iterdir()
            if p.suffix in (".json", ".png")}


def verify(folder, summary):
    if not summary.get("artifacts") or not summary.get("inputs") or not summary.get("mesh_sha256"):
        raise SystemExit(f"{folder}: missing evidence manifest, rerun with a fresh run ID")
    if artifacts(folder) != summary["artifacts"]:
        raise SystemExit(f"{folder}: evidence changed or missing, rerun the stage")


def baseline(a, c, sources):
    if not a.prev:
        if a.stage != "generated":
            raise SystemExit(f"{a.stage} requires --prev with prior stage evidence")
        return None
    folder = Path(a.prev).resolve()
    path = folder / "summary.json"
    if not path.is_file():
        raise SystemExit(f"Missing baseline summary: {path}")
    s = json.loads(path.read_text())
    # Specialists can compare a revision to the same stage.
    i = STAGES.index(a.stage)
    if (s.get("character") != c["character"] or s.get("stage") not in STAGES[max(0, i-1):i+1]
            or s.get("inputs") != sources or s.get("verdict") == "SETUP_ERROR"):
        raise SystemExit(f"{folder}: incompatible character, inputs, stage or setup")
    verify(folder, s)
    return s


def masks_for(a, shots):
    masks = {}
    for spec in a.target_mask or []:
        name, sep, path = spec.partition("=")
        if not sep or name not in shots or name in masks or not Path(path).is_file():
            raise SystemExit(f"Invalid or duplicate --target-mask {spec}")
        masks[name] = path
    if a.stage == "texture" and not masks:
        raise SystemExit("texture requires --target-mask SHOT=MASK.png")
    if masks and not a.prev:
        raise SystemExit("--target-mask requires --prev")
    return masks


def validate_render(args):
    mesh, output = args[:2]
    mode = args[args.index("--mode") + 1]
    size = [int(x) for x in args[args.index("--res") + 1].split("x")]
    prefix = Path(output) / f"r_{mode}"
    side = prefix.with_suffix(".json")
    if not side.is_file():
        raise SystemExit(f"Missing camera sidecar: {side}")
    data = json.loads(side.read_text())
    if Path(data.get("model", "")).resolve() != Path(mesh).resolve() or data.get("mode") != mode:
        raise SystemExit(f"Camera sidecar mismatch: {side}")
    for view in args[args.index("--views") + 1].split(","):
        shot = data.get("views", {}).get(view, {})
        png = Path(f"{prefix}_{view}.png")
        if (not png.is_file() or not png.stat().st_size or shot.get("res") != size
                or Path(shot.get("file", "")).resolve() != png.resolve()):
            raise SystemExit(f"Missing or mismatched shot: {png}")
        from PIL import Image
        with Image.open(png) as im:
            if list(im.size) != size:
                raise SystemExit(f"Unexpected resolution: {png}")
            im.verify()


def compare_shots(prev, current, pose_changed):
    shots = []
    for mode in ("head", "fullbody"):
        if mode == "fullbody" and pose_changed:
            continue
        side = f"r_{mode}.json"
        old, new = [json.loads((p / "renders" / side).read_text()) for p in (prev, current)]
        if (old["views"].keys() != new["views"].keys()
                or any(old[k] != new[k] for k in ("look", "lens_mm", "view_transform", "samples"))):
            raise SystemExit(f"Incompatible render settings or views: {side}")
        for view, cam in new["views"].items():
            other = old["views"][view]
            keys = ["res", "azimuth_deg"]
            if mode == "head":
                keys.extend(["pivot_xy", "location", "shift_x", "shift_y"])
            if any(cam[k] != other[k] for k in keys):
                raise SystemExit(f"Incompatible {mode} camera for {view}")
            if "@" not in view:
                shots.append(f"{mode}_{view}")
    if not shots:
        raise SystemExit("No comparable shots")
    return shots
