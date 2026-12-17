"""Checks for the 3d-modeling skill that need neither Blender nor packages.

`m3d_regression.py` beside this file covers the instruments, on a machine with Blender.
"""

import json
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SKILL = Path(__file__).resolve().parents[1] / "skills" / "3d-modeling"
SCRIPTS = SKILL / "scripts"
M3D = SCRIPTS / "m3d.py"


def m3d(*args):
    return subprocess.run([sys.executable, str(M3D), *map(str, args)], capture_output=True, text=True, encoding="utf-8")


def commands():
    sys.path.insert(0, str(SCRIPTS))
    try:
        import m3d as module
    finally:
        sys.path.pop(0)
    return module.BLENDER, module.HOST


class Toolkit(unittest.TestCase):
    def test_every_command_has_its_script(self):
        blender, host = commands()
        for folder, table in (("bl", blender), ("host", host)):
            for name, entry in table.items():
                self.assertTrue((SCRIPTS / folder / entry[0]).is_file(), name)

    def test_every_script_compiles(self):
        for path in SCRIPTS.rglob("*.py"):
            compile(path.read_text(encoding="utf-8"), str(path), "exec")

    def test_unknown_command_says_what_exists(self):
        done = m3d("nonsense")
        self.assertEqual(done.returncode, 2)
        self.assertIn("lint", json.loads(done.stdout)["commands"])

    def test_documents_name_only_real_commands_and_files(self):
        blender, host = commands()
        known = {*blender, *host, "selftest", "setup"}
        for doc in [SKILL / "SKILL.md", *(SKILL / "references").glob("*.md")]:
            text = doc.read_text(encoding="utf-8")
            for name in re.findall(r"(?:^|`)m3d ([a-z][a-z-]*)", text, re.MULTILINE):
                self.assertIn(name, known, f"{doc.name}: m3d {name}")
            for link in re.findall(r"\]\(([^)#:]+\.md)\)", text):
                self.assertTrue((doc.parent / link).is_file(), f"{doc.name}: {link}")

    def test_every_reference_is_reachable_from_the_entrypoint(self):
        entry = (SKILL / "SKILL.md").read_text(encoding="utf-8")
        for path in (SKILL / "references").glob("*.md"):
            self.assertIn(f"references/{path.name}", entry)


class Licences(unittest.TestCase):
    def check(self, *sources):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "sources.json"
            path.write_text(json.dumps(list(sources)), encoding="utf-8")
            return m3d("licences", path)

    def test_clean_sources_pass(self):
        done = self.check({"name": "base body", "licence": "CC0-1.0"})
        self.assertEqual(done.returncode, 0, done.stdout)

    def test_a_non_commercial_part_fails_the_whole(self):
        done = self.check({"name": "tool", "licence": "MIT", "parts": [{"name": "weights", "licence": "CC-BY-NC-4.0"}]})
        self.assertEqual(done.returncode, 1, done.stdout)


if __name__ == "__main__":
    unittest.main()
