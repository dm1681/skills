import contextlib
import importlib.util
import io
import json
import unittest
from pathlib import Path
from unittest import mock

SPEC = importlib.util.spec_from_file_location(
    "try_skill", Path(__file__).resolve().parents[1] / "scripts" / "try_skill.py"
)
try_skill = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(try_skill)


def tool_use(name, **arguments):
    return json.dumps(
        {"type": "assistant", "message": {"content": [{"type": "tool_use", "name": name, "input": arguments}]}}
    )


class LoadedSkillTests(unittest.TestCase):
    def test_reads_the_skill_from_the_tool_call_or_the_file(self):
        self.assertEqual(try_skill.loaded_skill(tool_use("Skill", skill="tdd:tdd")), "tdd:tdd")
        path = "C:\\Users\\x\\.claude\\skills\\tdd\\SKILL.md"
        self.assertEqual(try_skill.loaded_skill(tool_use("Read", file_path=path)), "tdd")

    def test_ignores_everything_else(self):
        for line in ("not json", "[]", tool_use("Read", file_path="README.md"),
                     json.dumps({"type": "user", "message": {"content": "tdd"}})):
            self.assertIsNone(try_skill.loaded_skill(line))

    def test_a_plugin_prefix_names_the_same_skill(self):
        self.assertTrue(try_skill.matches("tdd:tdd", "tdd"))
        self.assertFalse(try_skill.matches("none", "tdd"))
        self.assertFalse(try_skill.matches(None, "tdd"))


class MainTests(unittest.TestCase):
    def run_main(self, picks):
        out = io.StringIO()
        with mock.patch.object(try_skill.shutil, "which", return_value="claude"), \
                mock.patch.object(try_skill, "run_once", side_effect=lambda *a: picks[a[1]]), \
                contextlib.redirect_stdout(out):
            return try_skill.main(["tdd", *picks]), out.getvalue()

    def test_passes_when_every_request_picks_the_skill(self):
        self.assertEqual(self.run_main({"a": "tdd", "b": "tdd:tdd"})[0], 0)

    def test_fails_and_names_what_was_picked_instead(self):
        code, text = self.run_main({"a": "tdd", "b": "council"})
        self.assertEqual(code, 1)
        self.assertIn("0/3 picked tdd: b", text)
        self.assertIn("instead: council", text)


if __name__ == "__main__":
    unittest.main()
