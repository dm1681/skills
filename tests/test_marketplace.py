"""The claude.ai marketplace manifest is generated from install.py's lists.

claude.ai follows this repository as a plugin marketplace and installs from
whatever `.claude-plugin/marketplace.json` says on `main`. A stale manifest is
therefore a skill that silently stops reaching claude.ai, and a personal skill
listed there is one that reaches a work machine signed in to the account.
"""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import build_marketplace  # noqa: E402
import install  # noqa: E402


class MarketplaceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.manifest = build_marketplace.build()
        self.plugins = self.manifest["plugins"]

    def test_committed_manifest_is_current(self) -> None:
        self.assertEqual(build_marketplace.check(), [])

    def test_committed_manifest_parses(self) -> None:
        committed = json.loads(build_marketplace.MANIFEST.read_text(encoding="utf-8"))
        self.assertEqual(committed, self.manifest)

    def test_every_non_personal_skill_is_offered(self) -> None:
        offered = {Path(entry["source"]).name for entry in self.plugins}
        expected = set(install.available_skills()) - install.PERSONAL_SKILLS
        self.assertEqual(offered, expected)

    def test_no_personal_skill_is_offered(self) -> None:
        offered = {Path(entry["source"]).name for entry in self.plugins}
        self.assertEqual(offered & install.PERSONAL_SKILLS, set())

    def test_each_plugin_is_one_skill_directory(self) -> None:
        for entry in self.plugins:
            with self.subTest(plugin=entry["name"]):
                self.assertTrue(entry["source"].startswith("./skills/"))
                self.assertTrue((ROOT / entry["source"] / "SKILL.md").is_file())
                self.assertIs(entry["strict"], False)
                self.assertEqual(entry["skills"], ["./"])
                self.assertTrue(entry["description"])

    def test_plugin_names_are_unique_and_not_reserved(self) -> None:
        names = [entry["name"] for entry in self.plugins]
        self.assertEqual(len(names), len(set(names)))
        for name in names:
            with self.subTest(plugin=name):
                self.assertFalse(name.startswith(build_marketplace.RESERVED_PREFIXES))
                self.assertLessEqual(len(name), 64)

    def test_renames_only_name_skills_that_exist(self) -> None:
        # A rename for a skill that was removed is dead weight that would
        # quietly reserve a plugin name nothing uses.
        self.assertLessEqual(set(build_marketplace.PLUGIN_NAMES), set(install.available_skills()))

    def test_version_follows_the_skill(self) -> None:
        for entry in self.plugins:
            skill = Path(entry["source"]).name
            with self.subTest(skill=skill):
                declared = install.skill_version(install.SOURCE_ROOT / skill)
                self.assertEqual(entry.get("version", ""), declared)


if __name__ == "__main__":
    unittest.main()
