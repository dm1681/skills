# /// script
# requires-python = ">=3.12"
# dependencies = [
#   "torch>=2.7", "torchvision>=0.22", "dreamsim>=0.2.1", "lpips>=0.1.4", "timm>=1.0",
#   "numpy>=2", "scipy>=1.13", "opencv-python>=4.10", "pillow>=10",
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
"""A seconds-scale stand-in for the 10-minute gate's face check, for sweeps.

  face_screen.py screen --base B.glb --candidate C.glb --config CFG --evidence STAGE_DIR
                        [--front-axis=AXIS] [--threshold T]

Two stages:
1. Footprint: are any edited vertices visible inside the gate's tier-1 face box,
   from the gate's own full-body camera? If not, the face score cannot move:
   UNAFFECTED, no render.
2. Paired score: render the base (current best) and the candidate through the
   gate's cameras -- the front shot and its +-2 degree jitter shots, from the
   evidence folder's sidecar -- with identical render settings and seeds, score
   each with the tier-1 face pipeline, and compare them pairwise. Shared cameras
   and seeds cancel the jitter noise that two independent gate runs carry, so a
   difference far smaller than the gate's noise floor still shows.

Verdict: WORSE / BETTER when the mean paired change in DreamSim face distance
exceeds the threshold, else SAME. The default threshold is provisional until
calibrated against full gate runs (references/sweeps.md).
"""
import argparse
import json
import sys
from contextlib import redirect_stdout
from pathlib import Path

import numpy as np
from PIL import Image

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import bclient  # noqa: E402
import config as cfg  # noqa: E402

DEFAULT_THRESHOLD = 0.0015   # provisional: calibrate against full gate runs


def _border_rgb(path):
    rgb = np.asarray(Image.open(path).convert("RGB"))
    b = np.concatenate([rgb[0], rgb[-1], rgb[:, 0], rgb[:, -1]])
    return tuple(int(v) for v in np.median(b, axis=0))


class FaceScreen:
    """Bound to one MeshSession and one gate evidence folder."""

    def __init__(self, ms, config_path, evidence_dir, workdir, threshold=DEFAULT_THRESHOLD):
        import measure        # torch, DreamSim: loaded once per sweep
        import silhouette
        self.measure, self.sil = measure, silhouette
        self.ms, self.threshold = ms, threshold
        self.dir = Path(workdir)
        self.dir.mkdir(parents=True, exist_ok=True)
        c = cfg.load(config_path)
        self.ref = cfg.refs_of(c, "full_body_front")[0]["path"]
        self.bg = _border_rgb(self.ref)
        ev = Path(evidence_dir) / "renders"
        side = json.loads((ev / "r_fullbody.json").read_text())
        # older sidecars keep one top-level "res"; newer ones also store it per view
        self.cams = {k: dict(v, view=k, res=v.get("res", side.get("res")))
                     for k, v in side["views"].items() if k.startswith("front")}
        if "front" not in self.cams:
            raise SystemExit(f"{ev}: no full-body front camera in r_fullbody.json")
        with redirect_stdout(sys.stderr):
            lm = silhouette.landmarks(str(ev / "r_fullbody_front.png"))
        if not (lm and "head_box" in lm):
            raise SystemExit("no head box on the evidence full-body render")
        x, y, w, h = lm["head_box"]
        pad = 0.15 * w                               # a little margin around the face
        self.box = [x - pad, y - pad, x + w + pad, y + h + pad]
        self.best = self._score_current("best")

    def _score_current(self, tag):
        shots = [dict(camera=cam, look="studio", engine="cycles", res=cam["res"],
                      out=str(self.dir / f"{tag}_{k.replace('@', '_at')}.png"))
                 for k, cam in self.cams.items()]
        self.ms.render(shots)
        out = {}
        with redirect_stdout(sys.stderr):
            for k, s in zip(self.cams, shots):
                r = self.measure.compare(self.ref, s["out"], tier=1, bg=self.bg)
                out[k] = r.get("dreamsim_face")
        return out

    def rebase(self):
        """The session's current mesh becomes the new best (after accepting a variant)."""
        self.best = self._score_current("best")

    def screen(self, V, N, moved_rows):
        """A vertex edit of the session's mesh: footprint, then paired scores."""
        fp = self.ms.visible(moved_rows, self.cams["front"], self.box)
        out = {"footprint": {"edited_in_face_box": fp["in_box"], "visible": fp["visible"]}}
        if fp["visible"] == 0:
            out["verdict"] = "UNAFFECTED"
            return out
        self.ms.set(V, N)
        return self._paired(out)

    def screen_loaded(self, ms_c, changed_rows):
        """A candidate with its own topology (a patch), already loaded as session
        ms_c in the same server; changed_rows are its new or edited rows."""
        fp = ms_c.visible(changed_rows, self.cams["front"], self.box)
        out = {"footprint": {"edited_in_face_box": fp["in_box"], "visible": fp["visible"]}}
        if fp["visible"] == 0:
            out["verdict"] = "UNAFFECTED"
            return out
        return self._paired(out)

    def _paired(self, out):
        cand = self._score_current("cand")
        d = [cand[k] - self.best[k] for k in self.cams if cand[k] is not None and self.best[k] is not None]
        mean = float(np.mean(d)) if d else None
        out.update({"best": self.best, "candidate": cand,
                    "paired_delta": [round(x, 5) for x in d],
                    "mean_delta": None if mean is None else round(mean, 5),
                    "threshold": self.threshold})
        if mean is None:
            out["verdict"] = "NOT_RUN"
        elif mean > self.threshold:
            out["verdict"] = "WORSE"
        elif mean < -self.threshold:
            out["verdict"] = "BETTER"
        else:
            out["verdict"] = "SAME"
        return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("screen")
    s.add_argument("--base", required=True)
    s.add_argument("--candidate", required=True)
    s.add_argument("--config", required=True)
    s.add_argument("--evidence", required=True)
    s.add_argument("--front-axis", default="-Y")
    s.add_argument("--threshold", type=float, default=DEFAULT_THRESHOLD)
    s.add_argument("--workdir")
    s.add_argument("--blender")
    a = ap.parse_args()
    import meshkit as mk
    wd = Path(a.workdir or Path(a.candidate).with_suffix("").as_posix() + "_screen")
    with redirect_stdout(sys.stderr):
        with bclient.Server(a.blender, log=None) as srv:
            ms = bclient.MeshSession(srv, a.base, a.front_axis, workdir=wd / "session")
            fs = FaceScreen(ms, a.config, a.evidence, wd, a.threshold)
            gc = mk.GLB(a.candidate)
            V, N = ms.frame.to_rig(gc.P), ms.frame.vec_to_rig(gc.N)
            moved = np.flatnonzero(np.any(ms.g.P != gc.P, axis=1))
            r = fs.screen(V, N, moved)
    print(json.dumps(r, indent=2))


if __name__ == "__main__":
    main()
