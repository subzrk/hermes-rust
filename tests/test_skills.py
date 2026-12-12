"""Checks on the plugin's skills: registration matches the files, listing descriptions fit
Hermes' limit, referenced files exist, and nothing in them can trigger Hermes' inline-shell
expansion (`` !`cmd` ``), which a bare Rust macro name in a code span would."""

from __future__ import annotations

import importlib.util
import re
import sys
import types
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SKILLS = REPO_ROOT / "skills"
INLINE_SHELL = re.compile(r"!`([^`\n]+)`")  # agent/skill_preprocessing.py's pattern


def load_plugin():
    pkg = types.ModuleType("hermes_rust_under_test")
    pkg.__path__ = [str(REPO_ROOT)]
    sys.modules[pkg.__name__] = pkg
    spec = importlib.util.spec_from_file_location(f"{pkg.__name__}.plugin", REPO_ROOT / "__init__.py",
                                                  submodule_search_locations=[str(REPO_ROOT)])
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)
    return mod


class FakeCtx:
    def __init__(self):
        self.skills, self.tools = {}, {}

    def register_skill(self, name, path, description=""):
        assert Path(path).is_file(), path
        self.skills[name] = (Path(path), description)

    def register_tool(self, name, **kwargs):
        self.tools[name] = kwargs


class SkillTests(unittest.TestCase):
    def setUp(self):
        self.ctx = FakeCtx()
        load_plugin().register(self.ctx)

    def test_registers_three_skills_and_the_tool(self):
        self.assertEqual(set(self.ctx.skills), {"best-practices", "review", "port"})
        self.assertEqual(set(self.ctx.tools), {"rust_check"})

    def test_frontmatter_names_match_and_descriptions_fit(self):
        for name, (path, description) in self.ctx.skills.items():
            front = path.read_text().split("---")[1]
            self.assertIn(f"name: {name}\n", front)
            self.assertLessEqual(len(description), 60, name)

    def test_referenced_files_exist(self):
        for path, _ in self.ctx.skills.values():
            for ref in re.findall(r"`(references/[\w.-]+\.md)`", path.read_text()):
                self.assertTrue((path.parent / ref).is_file(), f"{path.parent.name}: {ref}")

    def test_no_inline_shell_sequences(self):
        hits = [f"{f.relative_to(REPO_ROOT)}: {m.group(0)}"
                for f in SKILLS.rglob("*.md") for m in INLINE_SHELL.finditer(f.read_text())]
        self.assertEqual(hits, [])


if __name__ == "__main__":
    unittest.main()
