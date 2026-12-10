"""Skills the claude.ai account syncs are not also copied into ~/.claude/skills.

The account's plugins load in every Claude Code session, so a copy in the
user-scope Claude root is the same skill loaded twice. Detection is pure
(`account_synced`) and tested against fabricated probes; only the CLI call
behind `account_synced_skills` is not, for the reason `test_plugins` gives.
"""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
import unittest.mock
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import install  # noqa: E402

SKILL = "tdd"


def plugin_dir(base: Path, plugin: str, skill: str, nested: bool = False) -> Path:
    directory = base / plugin
    entry = directory / "skills" / skill if nested else directory
    entry.mkdir(parents=True)
    (entry / "SKILL.md").write_text(f"---\nname: {skill}\ndescription: x\n---\n", encoding="utf-8")
    return directory


def probe(**entries: dict) -> install.PluginProbe:
    return install.PluginProbe({f"{name}@synced": entry for name, entry in entries.items()}, frozenset())


class DetectionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.base = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: install.remove_path(self.base))

    def loaded(self, path: Path) -> dict:
        return {"enabled": True, "scope": "synced", "installPath": str(path)}

    def test_a_loaded_plugin_carrying_the_skill_counts(self) -> None:
        found = install.account_synced(probe(tdd=self.loaded(plugin_dir(self.base, "tdd", "tdd"))), [SKILL])
        self.assertEqual(found, {SKILL})

    def test_the_nested_plugin_layout_counts(self) -> None:
        path = plugin_dir(self.base, "tdd", "tdd", nested=True)
        self.assertEqual(install.account_synced(probe(tdd=self.loaded(path)), [SKILL]), {SKILL})

    def test_a_renamed_plugin_is_found_under_its_plugin_name(self) -> None:
        path = plugin_dir(self.base, "background-handoff", "claude-handoff")
        found = install.account_synced(probe(**{"background-handoff": self.loaded(path)}), ["claude-handoff"])
        self.assertEqual(found, {"claude-handoff"})

    def test_a_shadowed_plugin_is_not_loaded_and_does_not_count(self) -> None:
        # Claude Code reports a synced plugin hidden by a local one of the
        # same name with no installPath. Our local copy is then the only one.
        self.assertEqual(install.account_synced(probe(tdd={"enabled": True, "installPath": ""}), [SKILL]), set())

    def test_a_disabled_plugin_does_not_count(self) -> None:
        entry = {**self.loaded(plugin_dir(self.base, "tdd", "tdd")), "enabled": False}
        self.assertEqual(install.account_synced(probe(tdd=entry), [SKILL]), set())

    def test_a_same_named_plugin_carrying_another_skill_does_not_count(self) -> None:
        path = plugin_dir(self.base, "tdd", "something-else")
        self.assertEqual(install.account_synced(probe(tdd=self.loaded(path)), [SKILL]), set())

    def test_no_probe_means_nothing_is_synced(self) -> None:
        self.assertEqual(install.account_synced(None, [SKILL]), set())

    def test_the_switch_that_keeps_tests_off_the_cli_turns_detection_off(self) -> None:
        with unittest.mock.patch.object(install, "_ACCOUNT_SYNCED", None), \
                unittest.mock.patch.dict(os.environ, {install.PLUGIN_STATUS_ENV: "off"}), \
                unittest.mock.patch.object(install, "probe_plugins") as probed:
            self.assertEqual(install.account_synced_skills(), frozenset())
            probed.assert_not_called()

    def test_only_the_users_own_claude_root_is_affected(self) -> None:
        self.assertTrue(install.is_user_claude_root(Path.home() / ".claude" / "skills"))
        self.assertFalse(install.is_user_claude_root(Path.home() / ".agents" / "skills"))
        self.assertFalse(install.is_user_claude_root(self.base / ".claude" / "skills"))


class InstallTests(unittest.TestCase):
    """install_one, with the account answer fixed and a staged root."""

    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp()) / ".claude" / "skills"
        self.root.mkdir(parents=True)
        self.addCleanup(lambda: install.remove_path(self.root.parent.parent))
        patcher = unittest.mock.patch.object(install, "synced_from_account", lambda root, name: True)
        patcher.start()
        self.addCleanup(patcher.stop)

    def install(self) -> str:
        return install.install_one(install.SOURCE_ROOT / SKILL, self.root, "copy", False, False)

    def test_nothing_is_installed_for_a_synced_skill(self) -> None:
        message = self.install()
        self.assertTrue(message.startswith("synced"), message)
        self.assertFalse((self.root / SKILL).exists())

    def test_a_copy_this_collection_installed_is_backed_up_and_removed(self) -> None:
        with unittest.mock.patch.object(install, "synced_from_account", lambda root, name: False):
            install.install_one(install.SOURCE_ROOT / SKILL, self.root, "copy", False, False)
        install.write_receipt(self.root, [SKILL], "copy", False)
        message = self.install()
        self.assertTrue(message.startswith("removed"), message)
        self.assertFalse((self.root / SKILL).exists())
        self.assertNotIn(SKILL, install.receipt_skills(self.root))

    def test_a_copy_someone_else_put_there_is_left_alone(self) -> None:
        foreign = self.root / SKILL
        foreign.mkdir()
        (foreign / "SKILL.md").write_text("---\nname: tdd\ndescription: mine\n---\n", encoding="utf-8")
        message = self.install()
        self.assertIn("left in place", message)
        self.assertTrue((foreign / "SKILL.md").is_file())

    def test_a_dry_run_removes_nothing(self) -> None:
        with unittest.mock.patch.object(install, "synced_from_account", lambda root, name: False):
            install.install_one(install.SOURCE_ROOT / SKILL, self.root, "copy", False, False)
        install.write_receipt(self.root, [SKILL], "copy", False)
        message = install.install_one(install.SOURCE_ROOT / SKILL, self.root, "copy", False, True)
        self.assertTrue(message.startswith("would remove"), message)
        self.assertTrue((self.root / SKILL).exists())

    def test_a_source_outside_this_checkout_is_installed_normally(self) -> None:
        # An external collection's `tdd` is not the skill the account syncs.
        other = Path(tempfile.mkdtemp()) / SKILL
        self.addCleanup(lambda: install.remove_path(other.parent))
        other.mkdir()
        (other / "SKILL.md").write_text("---\nname: tdd\ndescription: theirs\n---\n", encoding="utf-8")
        message = install.install_one(other, self.root, "copy", False, False)
        self.assertTrue(message.startswith("installed"), message)


class StatusTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp()) / ".claude" / "skills"
        self.root.mkdir(parents=True)
        self.addCleanup(lambda: install.remove_path(self.root.parent.parent))
        for name, value in (("is_user_claude_root", lambda root: True),
                            ("account_synced_skills", lambda: frozenset({SKILL}))):
            patcher = unittest.mock.patch.object(install, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def state(self) -> install.SkillReport:
        return next(item for item in install.root_status(self.root).skills if item.name == SKILL)

    def test_a_recorded_synced_skill_with_no_copy_is_healthy(self) -> None:
        install.write_receipt(self.root, [SKILL], "copy", False)
        report = install.root_status(self.root)
        self.assertEqual(self.state().state, install.SYNCED)
        self.assertEqual(report.actionable(), [])

    def test_a_copy_beside_the_synced_plugin_is_work(self) -> None:
        install.write_receipt(self.root, [SKILL], "copy", False)
        with unittest.mock.patch.object(install, "synced_from_account", lambda root, name: False):
            install.install_one(install.SOURCE_ROOT / SKILL, self.root, "copy", False, False)
        self.assertEqual(self.state().state, install.DUPLICATE)
        self.assertIn(self.state(), install.root_status(self.root).actionable())


if __name__ == "__main__":
    unittest.main()
