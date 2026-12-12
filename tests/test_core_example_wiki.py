from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[1]
EXAMPLE_ROOT = REPO_ROOT / "examples" / "populated-wiki"
LINT_PATH = REPO_ROOT / "scripts" / "lint.py"
REFRESH_PATH = REPO_ROOT / "scripts" / "refresh.py"


class PopulatedExampleTests(unittest.TestCase):
    """The example notebook is a self-contained wiki (raw/ plus wiki/) that passes the template's own checks."""

    def copy_example(self) -> Path:
        # Work on a copy so no `.cache/` or rewritten page ever lands in examples/.
        temp_dir = Path(tempfile.mkdtemp(prefix="example-wiki-"))
        self.addCleanup(lambda: shutil.rmtree(temp_dir, ignore_errors=True))
        shutil.copytree(EXAMPLE_ROOT, temp_dir, dirs_exist_ok=True)
        return temp_dir

    def run_script(self, script: Path, root: Path, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, str(script), "--root", str(root), *args],
            capture_output=True,
            text=True,
            check=False,
        )

    def test_example_has_notebook_layout(self) -> None:
        for rel_path in ("raw", "wiki/index.md", "wiki/log.md", "wiki/sources", "wiki/syntheses"):
            with self.subTest(path=rel_path):
                self.assertTrue((EXAMPLE_ROOT / rel_path).exists())

    def test_example_lints_with_zero_violations_and_warnings(self) -> None:
        root = self.copy_example()

        result = self.run_script(LINT_PATH, root, "--format", "json", "--limit", "0")

        self.assertEqual(result.returncode, 0, msg=result.stdout + result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report["violations"], [])
        self.assertEqual(report["warnings"], [])
        self.assertEqual(report["page_count"], 5)

    def test_example_raw_hashes_match_raw_files(self) -> None:
        root = self.copy_example()

        result = self.run_script(REFRESH_PATH, root, "--check", "--no-cache")

        self.assertEqual(result.returncode, 0, msg=result.stdout + result.stderr)
        for page in sorted((EXAMPLE_ROOT / "wiki" / "sources").glob("*.md")):
            text = page.read_text(encoding="utf-8")
            raw_ref = re.search(r'"\[\[(raw/[^\]]+)\]\]"', text).group(1)
            recorded = re.search(r'^raw_sha256: "([0-9a-f]{64})"$', text, re.MULTILINE).group(1)
            with self.subTest(page=page.name):
                self.assertEqual(recorded, hashlib.sha256((EXAMPLE_ROOT / raw_ref).read_bytes()).hexdigest())


if __name__ == "__main__":
    unittest.main()
