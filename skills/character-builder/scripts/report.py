# /// script
# requires-python = ">=3.12"
# dependencies = ["pillow>=10.1"]
# ///
"""Write a milestone sheet and its status.md section for a character build.

  report.py --run RUN --milestone NAME [--stage-dir STAGE_DIR] [--image PNG ...]
            [--state WORKING|DONE|STOPPED|WAITING] [--note TEXT]

The sheet puts the reference beside the gate's renders (full body, head front,
head three-quarter) and the silhouette overlay, then any extra images (such as a
preview.py sheet), with the scores in plain words underneath. It goes to
RUN/sheets/NAME.png. A section for the milestone is appended to RUN/status.md,
whose first line is set to the state. Credits come from RUN/ledger.jsonl and hours
from the first report of the run. Prints one JSON object.
"""
import argparse
import datetime as dt
import json
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

STATES = ("WORKING", "DONE", "STOPPED", "WAITING")
TILE_H = 480
BG = (34, 34, 38)
FG = (230, 230, 230)


def font(size):
    for name in ("arial.ttf", "DejaVuSans.ttf"):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            pass
    return ImageFont.load_default(size=size)


def load_json(path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def tile(path, label):
    im = Image.open(path)
    if im.mode in ("RGBA", "LA", "P"):
        im = im.convert("RGBA")
        bg = Image.new("RGBA", im.size, BG + (255,))
        bg.alpha_composite(im)
        im = bg
    im = im.convert("RGB")
    im = im.resize((max(1, round(im.width * TILE_H / im.height)), TILE_H), Image.LANCZOS)
    out = Image.new("RGB", (im.width, TILE_H + 36), BG)
    out.paste(im, (0, 0))
    ImageDraw.Draw(out).text((8, TILE_H + 6), label, fill=FG, font=font(20))
    return out


def row(tiles, gap=12):
    w = sum(t.width for t in tiles) + gap * (len(tiles) - 1)
    out = Image.new("RGB", (w, max(t.height for t in tiles)), BG)
    x = 0
    for t in tiles:
        out.paste(t, (x, 0))
        x += t.width + gap
    return out


def scores(stage):
    """Plain-words lines from a character-measurement stage folder."""
    lines = []
    s = load_json(stage / "summary.json")
    if not s:
        return lines, {}
    gates = s.get("gates", {})
    cfg = load_json(s.get("config", "")) if s.get("config") else {}
    tol = cfg.get("tolerances", {})
    lines.append(f"Stage '{s.get('stage')}' overall: {s.get('verdict')}")
    sil = load_json(stage / "gates" / "silhouette_front.json")
    if sil:
        line = f"Outline match (IoU, 1 = identical): {sil.get('iou_aligned')}"
        if "iou_aligned" in tol:
            line += f", your line {tol['iou_aligned']}"
        lines.append(line + f" -> {gates.get('silhouette_front', {}).get('verdict')}")
    f1 = load_json(stage / "gates" / "face_tier1.json")
    if f1:
        noise = (f1.get("noise_floor") or {}).get("dreamsim_face")
        lines.append(f"Face at full-body scale (DreamSim, lower = closer): {f1.get('dreamsim_face')}"
                     + (f" +/- {noise} noise" if noise is not None else "")
                     + f" -> {gates.get('face_tier1', {}).get('verdict')}")
    for name, g in gates.items():
        if name.startswith("face_tier4"):
            d = load_json(stage / "gates" / f"{name}.json")
            view = name.removeprefix("face_tier4_")
            lines.append(f"Head close-up {view} (DreamSim): {d.get('dreamsim_face')} -> {g.get('verdict')}")
    if "dreamsim_full" in gates:
        lines.append(f"Whole image (DreamSim): {gates['dreamsim_full'].get('value')} -> REPORT")
    reg = gates.get("regression")
    if reg:
        drops = reg.get("likeness_drops") or {}
        worst = max(drops.items(), key=lambda kv: (kv[1].get("worse_by") or 0) - (kv[1].get("allowed") or 0),
                    default=None)
        line = f"Against the previous version: {reg.get('verdict')}"
        if worst and (worst[1].get("worse_by") or 0) > 0:
            line += (f" (largest drop: {worst[0]} worse by {worst[1].get('worse_by')}, "
                     f"allowed {worst[1].get('allowed')})")
        elif worst:
            line += " (no face score got worse)"
        lines.append(line)
    st = gates.get("structural")
    if st:
        lines.append(f"Structural checklist: {st.get('verdict')}, {len(st.get('open_items') or [])} open items")
    report_only = [n for n, g in gates.items() if g.get("verdict") == "REPORT"]
    if report_only:
        lines.append("Report-only (no calibrated line): " + ", ".join(report_only))
    refs = {"ref_full": sil.get("ref") or f1.get("ref")}
    t4 = load_json(stage / "gates" / "face_tier4_head_front.json")
    if t4.get("ref"):
        refs["ref_head"] = t4["ref"]
    return lines, refs


def spend(run):
    credits = 0.0
    ledger = run / "ledger.jsonl"
    if ledger.exists():
        for line in ledger.read_text(encoding="utf-8").splitlines():
            try:
                credits += float(json.loads(line).get("credits_consumed") or 0)
            except (ValueError, TypeError):
                pass
    started_file = run / ".started"
    now = dt.datetime.now()
    if not started_file.exists():
        started_file.write_text(now.isoformat(timespec="seconds"))
    started = dt.datetime.fromisoformat(started_file.read_text().strip())
    return round(credits, 1), round((now - started).total_seconds() / 3600, 2), started


def sheet(run, milestone, stage, extra, lines, refs):
    rows = []
    if stage:
        r = stage / "renders"
        top = [(refs.get("ref_full"), "reference"), (r / "r_fullbody_front.png", "model, full body"),
               (stage / "overlays" / "silhouette_front.png", "outline overlay")]
        head = [(refs.get("ref_head"), "head reference"), (r / "r_head_front.png", "head front"),
                (r / "r_head_q_right.png", "head 3/4")]
        for group in (top, head):
            tiles = [tile(p, label) for p, label in group if p and Path(p).exists()]
            if tiles:
                rows.append(row(tiles))
    for p in extra:
        rows.append(tile(p, Path(p).stem))
    width = max([r.width for r in rows] + [1400])
    f = font(22)
    text_h = 30 * (len(lines) + 2)
    out = Image.new("RGB", (width, sum(r.height + 12 for r in rows) + text_h + 60), BG)
    d = ImageDraw.Draw(out)
    d.text((12, 12), f"{run.parent.name} / {run.name} / {milestone}", fill=FG, font=font(28))
    y = 56
    for r in rows:
        out.paste(r, (0, y))
        y += r.height + 12
    for line in lines:
        d.text((12, y), line, fill=FG, font=f)
        y += 30
    dest = run / "sheets" / f"{milestone}.png"
    dest.parent.mkdir(parents=True, exist_ok=True)
    out.save(dest)
    return dest


def update_status(run, state, milestone, note, lines, credits, hours, started, sheet_path):
    path = run / "status.md"
    body = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
    if body and body[0].strip() in STATES:
        body = body[1:]
    if not body:
        body = [f"# {run.parent.name}, run {run.name}", f"Started {started:%Y-%m-%d %H:%M}.", "",
                "## Milestones"]
    body += ["", f"### {milestone} ({dt.datetime.now():%Y-%m-%d %H:%M})",
             f"State: {state}. Spent so far: {credits} credits, {hours} h."]
    if note:
        body.append(note)
    body += [f"- {line}" for line in lines]
    body.append(f"Sheet: {sheet_path.relative_to(run).as_posix()}")
    path.write_text("\n".join([state] + body) + "\n", encoding="utf-8")
    return path


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--run", required=True)
    ap.add_argument("--milestone", required=True)
    ap.add_argument("--stage-dir")
    ap.add_argument("--image", action="append", default=[])
    ap.add_argument("--state", default="WORKING", choices=STATES)
    ap.add_argument("--note", default="")
    a = ap.parse_args()
    run = Path(a.run).resolve()
    run.mkdir(parents=True, exist_ok=True)
    stage = Path(a.stage_dir).resolve() if a.stage_dir else None
    lines, refs = scores(stage) if stage else ([], {})
    credits, hours, started = spend(run)
    dest = sheet(run, a.milestone, stage, a.image, lines, refs)
    status = update_status(run, a.state, a.milestone, a.note, lines, credits, hours, started, dest)
    print(json.dumps({"sheet": str(dest), "status": str(status), "state": a.state,
                      "credits_spent": credits, "hours": hours, "scores": lines}, indent=2))


if __name__ == "__main__":
    main()
