from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPT_PATH = REPO_ROOT / "scripts" / "build_llms_full.py"
OUTPUT = REPO_ROOT / "github-pages" / "llms-full.txt"
sys.path.insert(0, str(REPO_ROOT / "scripts"))

import build_llms_full  # noqa: E402


class BuildLlmsFullTests(unittest.TestCase):
    def make_root(self) -> Path:
        root = Path(tempfile.mkdtemp(prefix="llms-full-"))
        self.addCleanup(lambda: shutil.rmtree(root, ignore_errors=True))
        (root / "README.md").write_text("# Readme\r\n\r\nHello.\r\n", encoding="utf-8")
        (root / "AGENTS.md").write_text("# Agents\n\nRules.\n", encoding="utf-8")
        skills = root / ".agents" / "skills"
        (skills / "beta").mkdir(parents=True)
        (skills / "beta" / "SKILL.md").write_text(
            '---\nname: beta\ndescription: "Use when: quoted, with a colon."\n---\n\nBody.\n', encoding="utf-8"
        )
        (skills / "alpha").mkdir()
        (skills / "alpha" / "SKILL.md").write_text(
            "---\nname: alpha\ndescription: |\n  First line of a block.\n  Second line.\nlicense: MIT\n---\n\nBody.\n",
            encoding="utf-8",
        )
        return root

    def run_build(self, root: Path, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, str(SCRIPT_PATH), "--root", str(root), *args],
            capture_output=True,
            text=True,
            check=False,
        )

    def test_frontmatter_reads_plain_quoted_and_block_scalar_descriptions(self) -> None:
        root = self.make_root()

        summaries = build_llms_full.skill_summaries(root)

        self.assertEqual(
            summaries,
            [
                ("alpha", "First line of a block. Second line.", "alpha"),
                ("beta", "Use when: quoted, with a colon.", "beta"),
            ],
        )

    def test_build_is_deterministic_and_contains_every_section(self) -> None:
        root = self.make_root()

        first = build_llms_full.build(root)
        second = build_llms_full.build(root)

        self.assertEqual(first, second)
        self.assertNotIn("\r", first)
        for marker in ("\nREADME.md\n", "\nAGENTS.md\n", "# Readme", "Rules.", "## alpha", "## beta"):
            self.assertIn(marker, first)
        self.assertLess(first.index("## alpha"), first.index("## beta"))

    def test_check_fails_when_missing_or_stale_and_passes_after_write(self) -> None:
        root = self.make_root()

        missing = self.run_build(root, "--check")
        self.assertEqual(missing.returncode, 1)
        self.assertIn("out of date", missing.stderr)

        written = self.run_build(root)
        self.assertEqual(written.returncode, 0, msg=written.stderr)
        self.assertEqual(self.run_build(root, "--check").returncode, 0)

        (root / "AGENTS.md").write_text("# Agents\n\nChanged rules.\n", encoding="utf-8")
        stale = self.run_build(root, "--check")
        self.assertEqual(stale.returncode, 1)

    def test_check_writes_nothing(self) -> None:
        root = self.make_root()

        self.run_build(root, "--check")

        self.assertFalse((root / "github-pages").exists())

    def test_missing_description_is_an_error(self) -> None:
        root = self.make_root()
        (root / ".agents" / "skills" / "beta" / "SKILL.md").write_text("---\nname: beta\n---\n", encoding="utf-8")

        result = self.run_build(root)

        self.assertEqual(result.returncode, 2)
        self.assertIn("no description", result.stderr)

    def test_committed_file_is_in_sync(self) -> None:
        # A notebook made from the template keeps its own README and site, so only the template checks this.
        if (REPO_ROOT / ".agents" / "template.lock").exists() or not OUTPUT.is_file():
            self.skipTest("notebook copy; github-pages/llms-full.txt belongs to the template")
        result = self.run_build(REPO_ROOT, "--check")
        self.assertEqual(result.returncode, 0, msg="run: python3 scripts/build_llms_full.py\n" + result.stderr)


if __name__ == "__main__":
    unittest.main()
