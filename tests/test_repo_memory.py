"""Exercise the installed skill's read-only lookup contract on small Git checkouts."""

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

LOOKUP = Path(__file__).resolve().parents[1] / "skills/repo-memory/scripts/recall.py"


class RepoMemoryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / "docs/decisions").mkdir(parents=True)
        (self.root / "research").mkdir()
        (self.root / "AGENTS.md").write_text("See topic 407\n", encoding="utf-8")
        (self.root / "docs/decisions/history.md").write_text(
            "407 | keep [pulse]\n407 | exclude accent\n", encoding="utf-8"
        )
        (self.root / "research/other.md").write_text("407 outside\n", encoding="utf-8")
        (self.root / "docs/data.txt").write_text("407 data\n", encoding="utf-8")
        self.git("init", "-q")
        self.git("add", ".")
        (self.root / "docs/private.md").write_text("407 private\n", encoding="utf-8")

    def git(self, *args):
        return subprocess.check_output(["git", *args], cwd=self.root)

    def lookup(self, *args, expected=0):
        result = subprocess.run(
            [sys.executable, str(LOOKUP), *args], cwd=self.root / "docs",
            capture_output=True, encoding="utf-8",
        )
        self.assertEqual(result.returncode, expected, result.stderr)
        return result.stdout

    def test_finds_both_interpretations_without_graph_or_private_notes(self):
        before = self.git("status", "--porcelain")
        self.assertEqual(self.lookup("407").splitlines(), [
            "AGENTS.md:1:See topic 407",
            "docs/decisions/history.md:1:407 | keep [pulse]",
            "docs/decisions/history.md:2:407 | exclude accent",
        ])
        self.assertEqual(before, self.git("status", "--porcelain"))

    def test_working_tree_and_literal_alternatives(self):
        (self.root / "docs/decisions/history.md").write_text(
            "pulse\n[pulse] corrected\n--version\n", encoding="utf-8"
        )
        self.assertEqual(self.lookup("--", "[PULSE]", "--version").splitlines(), [
            "docs/decisions/history.md:2:[pulse] corrected",
            "docs/decisions/history.md:3:--version",
        ])
        self.assertIn("No matching", self.lookup("unrelated"))

    def test_scope_and_budget(self):
        self.assertEqual(self.lookup("407", "--path", "research"), "research/other.md:1:407 outside\n")
        result = self.lookup("407", "--path", "docs/decisions", "--limit", "1")
        self.assertIn("keep [pulse]", result)
        self.assertIn("1 more", result)
        self.assertNotIn("exclude accent", result)
        for invalid in ("../other", "/tmp", "C:\\", ":(exclude)docs", "*"):
            self.lookup("407", "--path", invalid, expected=2)
