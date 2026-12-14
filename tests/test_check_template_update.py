"""scripts/check_template_update.py against a throwaway template with two releases and notebooks at different bases."""
from __future__ import annotations

import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "check_template_update.py"
ENV = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}
ENV.pop("LLM_WIKI_NO_UPDATE_CHECK", None)
ENV.pop("TEMPLATE_URL", None)

CHANGELOG_1_0 = "# Changelog\n\n## [Unreleased]\n\n## [1.0.0] - 2026-01-01\n\n### Added\n\n- First release.\n"
CHANGELOG_1_1 = (
    "# Changelog\n\n## [Unreleased]\n\n- Not released yet.\n\n## [1.1.0] - 2026-02-01\n\n### Added\n\n- A new script, `new_tool.py`.\n"
    "- A line with a control character \x1b[31mred\x07.\n\n### Fixed\n\n- The updater bug.\n\n## [1.0.0] - 2026-01-01\n\n### Added\n\n- First release.\n"
)


def git(cwd, *args):
    return subprocess.run(["git", *args], cwd=cwd, env=ENV, capture_output=True, text=True, check=True).stdout.strip()


def commit(repo: Path, message: str) -> str:
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", message)
    return git(repo, "rev-parse", "HEAD")


def remove_tree(path: Path) -> None:
    def retry(func, target, _exc):
        os.chmod(target, stat.S_IWRITE)
        func(target)

    if sys.version_info >= (3, 12):
        shutil.rmtree(path, onexc=retry)
    else:
        shutil.rmtree(path, onerror=retry)


class CheckTemplateUpdateTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(remove_tree, self.tmp)
        self.template = self.tmp / "template"
        self.template.mkdir()
        git(self.template, "init", "-q", "-b", "main")
        (self.template / "AGENTS.md").write_text("# Rules\n", encoding="utf-8")
        (self.template / "wiki").mkdir()
        (self.template / "wiki" / "index.md").write_text("# Index\n", encoding="utf-8")
        self.before = commit(self.template, "before any release")
        (self.template / "CHANGELOG.md").write_text(CHANGELOG_1_0, encoding="utf-8")
        self.v100 = commit(self.template, "release 1.0.0")
        git(self.template, "tag", "-a", "-m", "v1.0.0", "v1.0.0")
        (self.template / "CHANGELOG.md").write_text(CHANGELOG_1_1, encoding="utf-8")
        self.v110 = commit(self.template, "release 1.1.0")
        git(self.template, "tag", "-a", "-m", "v1.1.0", "v1.1.0")
        git(self.template, "tag", "nightly")
        (self.template / "AGENTS.md").write_text("# Rules\nmore\n", encoding="utf-8")
        self.head = commit(self.template, "after 1.1.0")

    def notebook(self, ref: str = "", name: str = "notebook") -> Path:
        book = self.tmp / name
        (book / "wiki").mkdir(parents=True)
        (book / ".agents").mkdir()
        (book / "AGENTS.md").write_text("# Rules\n", encoding="utf-8")
        if ref:
            (book / ".agents" / "template.lock").write_bytes(f"template={self.template}\r\nref={ref}\r\nupdated=2026-01-02\r\n".encode("utf-8"))
        git(book, "init", "-q", "-b", "main")
        commit(book, "start")
        return book

    def run_check(self, book: Path, *args: str, env: dict | None = None) -> subprocess.CompletedProcess:
        return subprocess.run([sys.executable, str(SCRIPT), "--root", str(book), *args], env=env or ENV, capture_output=True, text=True, encoding="utf-8")

    def test_reports_the_newer_release_with_its_changelog_and_the_dry_run_command(self) -> None:
        done = self.run_check(self.notebook(self.v100))
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("LLM Wiki Template 1.1.0 is available. This notebook is on 1.0.0.", done.stdout)
        self.assertIn("- A new script, `new_tool.py`.", done.stdout)
        self.assertIn("- The updater bug.", done.stdout)
        self.assertIn("bash scripts/update-llm-wiki.sh --ref v1.1.0", done.stdout)
        self.assertNotIn("First release.", done.stdout, "the release the notebook already has is not listed")
        self.assertNotIn("Not released yet.", done.stdout)

    def test_control_characters_from_the_changelog_are_removed(self) -> None:
        done = self.run_check(self.notebook(self.v100))
        self.assertIn("[31mred.", done.stdout)
        self.assertNotIn("\x1b", done.stdout)
        self.assertNotIn("\x07", done.stdout)

    def test_up_to_date_notebook_says_so_and_quiet_prints_nothing(self) -> None:
        book = self.notebook(self.head)
        done = self.run_check(book, "--exit-code")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("newest LLM Wiki Template release (1.1.0)", done.stdout)
        quiet = self.run_check(book, "--quiet", "--no-cache")
        self.assertEqual((quiet.returncode, quiet.stdout, quiet.stderr), (0, "", ""))

    def test_a_base_on_the_release_commit_itself_is_up_to_date_and_counts_unreleased_commits(self) -> None:
        done = self.run_check(self.notebook(self.v110), "--format", "json")
        result = json.loads(done.stdout)
        self.assertFalse(result["update_available"])
        self.assertEqual(result["current"], "1.1.0")
        self.assertEqual(result["unreleased_commits"], 1)

    def test_quiet_prints_two_lines_when_a_release_is_new(self) -> None:
        done = self.run_check(self.notebook(self.v100), "--quiet")
        self.assertEqual(done.returncode, 0)
        self.assertEqual(len(done.stdout.strip().splitlines()), 2)
        self.assertIn("1.1.0 is available", done.stdout)
        self.assertIn("/wiki-update", done.stdout)

    def test_json_lists_every_release_a_pre_release_copy_is_missing(self) -> None:
        done = self.run_check(self.notebook(self.before), "--format", "json", "--exit-code")
        self.assertEqual(done.returncode, 1, done.stderr)
        result = json.loads(done.stdout)
        self.assertTrue(result["base_known"])
        self.assertIsNone(result["current"])
        self.assertEqual([r["version"] for r in result["releases"]], ["1.1.0", "1.0.0"])
        self.assertEqual(result["releases"][0]["date"], "2026-02-01")
        self.assertEqual(result["latest_tag"], "v1.1.0")

    def test_markdown_starts_with_a_title_line_and_is_empty_when_nothing_is_new(self) -> None:
        done = self.run_check(self.notebook(self.v100), "--format", "markdown", "--exit-code")
        self.assertEqual(done.returncode, 1)
        self.assertEqual(done.stdout.splitlines()[0], "LLM Wiki Template 1.1.0 is available")
        self.assertIn("## How to update", done.stdout)
        current = self.run_check(self.notebook(self.head, "current"), "--format", "markdown", "--exit-code")
        self.assertEqual((current.returncode, current.stdout), (0, ""))

    def test_a_clone_without_a_lock_file_is_placed_by_its_own_history(self) -> None:
        book = self.tmp / "clone"
        git(self.tmp, "clone", "-q", str(self.template), str(book))
        git(book, "reset", "-q", "--hard", self.v100)
        git(book, "remote", "remove", "origin")
        (book / "wiki" / "mine.md").write_text("mine\n", encoding="utf-8")
        commit(book, "my own page")
        done = self.run_check(book, "--template-url", str(self.template), "--format", "json")
        result = json.loads(done.stdout)
        self.assertEqual((result["current"], result["latest"], result["update_available"]), ("1.0.0", "1.1.0", True))

    def test_a_copy_with_no_lock_and_no_shared_history_is_told_the_newest_release(self) -> None:
        done = self.run_check(self.notebook(), "--template-url", str(self.template))
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("The newest LLM Wiki Template release is 1.1.0.", done.stdout)
        self.assertIn("does not record which version", done.stdout)

    def test_the_answer_is_cached_inside_dot_git_and_the_tree_stays_clean(self) -> None:
        book = self.notebook(self.v100)
        first = self.run_check(book, "--quiet")
        self.assertIn("1.1.0 is available", first.stdout)
        self.assertTrue((book / ".git" / "llm-wiki-template-check.json").is_file())
        self.assertEqual(git(book, "status", "--porcelain"), "")
        remove_tree(self.template)
        again = self.run_check(book, "--quiet")
        self.assertEqual(again.stdout, first.stdout, "the second run answers from the cache without the template")
        fresh = self.run_check(book, "--quiet", "--no-cache")
        self.assertEqual((fresh.returncode, fresh.stdout), (0, ""), "without the cache an unreachable template is silent in quiet mode")

    def test_unreachable_template_is_an_error_unless_quiet(self) -> None:
        book = self.notebook(self.v100)
        missing = str(self.tmp / "nowhere")
        loud = self.run_check(book, "--template-url", missing, "--no-cache")
        self.assertEqual(loud.returncode, 2)
        self.assertIn("could not check the template", loud.stderr)
        quiet = self.run_check(book, "--template-url", missing, "--no-cache", "--quiet")
        self.assertEqual((quiet.returncode, quiet.stdout, quiet.stderr), (0, "", ""))

    def test_the_environment_switch_turns_the_quiet_check_off(self) -> None:
        done = self.run_check(self.notebook(self.v100), "--quiet", env={**ENV, "LLM_WIKI_NO_UPDATE_CHECK": "1"})
        self.assertEqual((done.returncode, done.stdout), (0, ""))

    def test_a_folder_that_is_not_a_notebook_is_refused(self) -> None:
        empty = self.tmp / "empty"
        empty.mkdir()
        done = self.run_check(empty)
        self.assertEqual(done.returncode, 2)
        self.assertIn("does not look like an LLM wiki notebook", done.stderr)


if __name__ == "__main__":
    unittest.main()
