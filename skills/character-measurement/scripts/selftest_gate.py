# /// script
# requires-python = ">=3.12"
# dependencies = [
#   "torch>=2.7", "torchvision>=0.22", "dreamsim>=0.2.1", "lpips>=0.1.4", "timm>=1.0",
#   "numpy>=2", "opencv-python>=4.10", "pillow>=10",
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
"""Exercise evidence and score decisions without Blender or pretrained models."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import numpy as np

import gate
import gate_contract as contract
import measure


class GateTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.d = Path(temp.name)
        self.config = self.d / "config.json"
        self.config.write_text(json.dumps({"character": "test", "references": [
            {"kind": "full_body_front", "path": "ref.png"}]}))
        self.mesh = self.d / "fixture.glb"
        self.mesh.write_bytes(b"fixture")
        (self.d / "ref.png").touch()
        self.args = SimpleNamespace(config=self.config, stage="generated", mesh=self.mesh,
                                    run="r", prev=None, target_mask=[], blender=None)
        self.metric = {"calibrated": True, "pass_at": .14, "fail_at": .16, "higher_is_same": False}

    def test_never_score_old_files(self):
        stage = self.d / "measure-out/test/r/generated"
        stage.mkdir(parents=True)
        old = stage / "summary.json"
        old.write_text("prior result")
        with patch.object(gate, "find_blender", return_value="test"), patch.object(gate, "blender") as render:
            with self.assertRaisesRegex(SystemExit, "already exists"):
                gate.run(self.args)
            self.mesh.unlink()
            with self.assertRaisesRegex(SystemExit, "Missing file"):
                gate.run(self.args)
            render.assert_not_called()
        self.assertEqual(old.read_text(), "prior result")

    def test_invalid_render(self):
        args = [str(self.mesh), str(self.d), "--mode", "head", "--res", "64x64", "--views", "front"]
        with patch.object(gate.subprocess, "run", return_value=SimpleNamespace(returncode=0)) as run:
            with self.assertRaisesRegex(SystemExit, "sidecar"):
                gate.blender("blender", args, self.d / "log")
            cmd = run.call_args.args[0]
            self.assertLess(cmd.index("--python-exit-code"), cmd.index("-P"))

    def test_review(self):
        for stage in contract.STAGES:
            regression = stage != "generated"
            done = contract.checklist("test", stage, self.d, regression).replace("[ ]", "[x]")
            for invalid in ("", done.replace("- [x]", "- [ ]", 1), done.replace("back -", "missing -")):
                self.assertTrue(contract.unchecked(invalid, stage, regression))
            self.assertFalse(contract.unchecked(done, stage, regression))

    def test_no_manual_promotion(self):
        gates = {"structural": {"verdict": "PASS"}, "face_tier1": {"verdict": "NOT_RUN"}}
        self.assertEqual(gate.overall_verdict("generated", gates), "NOT_RUN")
        gates["face_tier1"]["verdict"] = "REPORT"
        self.assertEqual(gate.overall_verdict("generated", gates), "REPORT")
        gates["face_tier1"]["verdict"] = "PASS"
        self.assertEqual(gate.overall_verdict("generated", gates), "PASS")
        self.assertEqual(gate.overall_verdict("cleanup", gates), "NOT_RUN")

    def test_baseline(self):
        self.args.stage = "cleanup"
        with self.assertRaisesRegex(SystemExit, "--prev"):
            gate.run(self.args)
        self.args.prev = self.d
        with self.assertRaisesRegex(SystemExit, "baseline"):
            gate.run(self.args)
        c = gate.cfg.load(self.config)
        sources = contract.inputs(c)
        for sub in ("renders", "gates", "overlays"):
            (self.d / sub).mkdir()
        artifact = self.d / "renders/r_head_front.png"
        artifact.write_bytes(b"example")
        summary = dict(inputs=sources, character="test", stage="generated", verdict="PASS",
                       artifacts=contract.artifacts(self.d), mesh_sha256=contract.digest(self.mesh))
        (self.d / "summary.json").write_text(json.dumps(summary))
        self.assertEqual(contract.baseline(self.args, c, sources), summary)
        with self.assertRaisesRegex(SystemExit, "incompatible"):
            contract.baseline(self.args, dict(character="different"), sources)
        artifact.unlink()
        with self.assertRaisesRegex(SystemExit, "evidence changed"):
            contract.baseline(self.args, c, sources)

    def test_boundary(self):
        for error, result in ((.1, "PASS"), (.4, "PASS"), (.8, "BORDERLINE")):
            self.assertEqual(gate.shape_verdict(error, None, .4, higher_is_same=False), result)

    def test_noise(self):
        score = dict(dreamsim_face=.10)
        score["noise_floor"] = gate.noise_floor(score, [dict(dreamsim_face=.18), {}])
        self.assertEqual(gate.face_verdict(score, {"dreamsim_face": self.metric})[0], "NOT_RUN")
        before = dict(dreamsim_face=.1, noise_floor={"dreamsim_face": 0})
        after = dict(before, dreamsim_face=.104)
        key = "tier1.dreamsim_face"
        self.assertEqual(gate.likeness_drops(before, after, "tier1")[key]["verdict"], "FAIL")
        self.assertEqual(gate.likeness_drops(before, score, "tier1")[key]["verdict"], "NOT_RUN")

    def test_tier(self):
        cal = self.d / "tier.json"
        cal.write_text('{"tier": 1, "face_px": 111}')
        with self.assertRaises(gate.cfg.ConfigError):
            gate.load_cal({"calibration": {"files": {"tier4": cal}}})
        score = dict(tier=4, dreamsim_face=.1, face_ref={"eye_dist_px": 39},
                     face_render={"eye_dist_px": 50}, noise_floor={"dreamsim_face": 0})
        self.assertEqual(gate.face_verdict(score, {"dreamsim_face": self.metric})[0], "REPORT")

    def test_derived(self):
        c = json.loads(self.config.read_text())
        c["references"].append(dict(kind="head_front_derived", path="head.png", approved_by="tester"))
        self.config.write_text(json.dumps(c))
        with self.assertRaises(gate.cfg.ConfigError):
            gate.cfg.load(self.config)
        proof = self.d / "score.json"
        c["references"][-1]["tier1_evidence"] = str(proof)
        self.config.write_text(json.dumps(c))
        score = dict(tier=1, face_px=111, ref=str(self.d / "ref.png"), render=str(self.d / "head.png"))
        cal = {"tier1": {"face_px": 111, "dreamsim_face": self.metric}}
        proof.write_text(json.dumps(dict(score, dreamsim_face=.19)))
        with self.assertRaises(gate.cfg.ConfigError):
            gate.validate_derived(gate.cfg.load(self.config), cal)
        proof.write_text(json.dumps(dict(score, dreamsim_face=.1)))
        gate.validate_derived(gate.cfg.load(self.config), cal)

    def test_hotspots(self):
        self.assertFalse(measure.hotspots(np.zeros((20, 20))).any())
        m = np.ones((20, 20))
        m[-1, -1] = 2
        hot = measure.hotspots(m)
        self.assertEqual(hot.sum(), 4)
        self.assertTrue(hot[-1, -1])


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(GateTests)
    result = unittest.TextTestRunner().run(suite)
    print(json.dumps({"pass": result.wasSuccessful(), "tests": result.testsRun}))
    raise SystemExit(0 if result.wasSuccessful() else 1)
