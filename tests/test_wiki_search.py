from __future__ import annotations

import contextlib
import io
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock


REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPT_PATH = REPO_ROOT / "scripts" / "wiki_search.py"
INDEX_SCRIPT_PATH = REPO_ROOT / "scripts" / "wiki_index.py"
FIXTURES_ROOT = REPO_ROOT / "tests" / "fixtures"
BENCHMARK_PATH = FIXTURES_ROOT / "search_benchmark.json"
sys.path.insert(0, str(REPO_ROOT / "scripts"))

import wiki_search  # noqa: E402


class WikiSearchTests(unittest.TestCase):
    def copy_fixture(self, name: str = "lint_valid_research") -> Path:
        temp_dir = Path(tempfile.mkdtemp(prefix="search-fixture-"))
        self.addCleanup(lambda: shutil.rmtree(temp_dir, ignore_errors=True))
        shutil.copytree(FIXTURES_ROOT / name, temp_dir, dirs_exist_ok=True)
        return temp_dir

    def run_search(self, root: Path, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, str(SCRIPT_PATH), "--root", str(root), *args],
            capture_output=True,
            text=True,
            check=False,
        )

    def build_index(self, root: Path) -> None:
        result = subprocess.run(
            [sys.executable, str(INDEX_SCRIPT_PATH), "--root", str(root)],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(result.returncode, 0, msg=result.stderr)

    def test_search_prints_slug_type_and_summary_only(self) -> None:
        root = self.copy_fixture()

        result = self.run_search(root, "rotation")

        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertEqual(result.stdout.splitlines()[0], "key-rotation [concept] Key rotation summary.")

    def test_search_type_filter_excludes_other_types(self) -> None:
        root = self.copy_fixture()

        result = self.run_search(root, "summary", "--type", "entity")

        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertEqual([line.split()[0] for line in result.stdout.splitlines()], ["wireguard"])

    def test_search_limit_caps_number_of_hits(self) -> None:
        root = self.copy_fixture()

        result = self.run_search(root, "summary", "--limit", "1")

        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertEqual(len([line for line in result.stdout.splitlines() if line]), 1)

    def test_search_snippet_is_bounded_to_200_characters(self) -> None:
        root = self.copy_fixture()
        path = root / "wiki" / "concepts" / "key-rotation.md"
        path.write_text(path.read_text(encoding="utf-8").replace("Key rotation summary.", "rotation " * 60), encoding="utf-8")

        result = self.run_search(root, "rotation")

        lines = result.stdout.splitlines()
        self.assertTrue(lines)
        for line in lines:
            self.assertLessEqual(len(line.split("] ", 1)[1]), 200, msg=line)

    def test_body_only_fact_is_found_and_shown_as_a_bounded_snippet(self) -> None:
        root = self.copy_fixture()
        path = root / "wiki" / "concepts" / "key-rotation.md"
        filler = "padding " * 80
        path.write_text(
            path.read_text(encoding="utf-8").replace(
                "Key rotation matters.", f"{filler}Rotating every ninety days limits exposure. {filler}"
            ),
            encoding="utf-8",
        )

        result = self.run_search(root, "ninety")

        self.assertEqual(result.returncode, 0, msg=result.stderr)
        lines = result.stdout.splitlines()
        self.assertEqual(len(lines), 1)
        slug, rest = lines[0].split(" [concept] ", 1)
        self.assertEqual(slug, "key-rotation")
        self.assertIn("ninety", rest)
        self.assertNotIn("Key rotation summary.", rest)
        self.assertLessEqual(len(rest), 200)

    def test_title_and_summary_hits_rank_above_body_mentions(self) -> None:
        root = self.copy_fixture()

        result = self.run_search(root, "wireguard")

        self.assertEqual(result.returncode, 0, msg=result.stderr)
        lines = result.stdout.splitlines()
        self.assertEqual(lines[0], "wireguard [entity] WireGuard summary.")
        self.assertGreater(len(lines), 1)

    def test_frontmatter_and_fenced_code_are_not_indexed(self) -> None:
        root = self.copy_fixture()
        path = root / "wiki" / "concepts" / "key-rotation.md"
        path.write_text(
            path.read_text(encoding="utf-8").replace(
                "Key rotation understanding.", "Key rotation understanding.\n\n```\nfencedonlyword\n```\n"
            ),
            encoding="utf-8",
        )

        for query in ("fencedonlyword", "Researcher"):  # "Researcher" appears only in alpha-source authors
            result = self.run_search(root, query)
            self.assertEqual(result.returncode, 1, msg=query)
            self.assertEqual(result.stdout, "", msg=query)

    def test_query_without_hits_prints_no_matches_and_exits_one(self) -> None:
        root = self.copy_fixture()

        result = self.run_search(root, "teleportation")

        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stdout, "")
        self.assertEqual(result.stderr.strip(), "no matches")

    def test_accented_and_unaccented_queries_match_each_other(self) -> None:
        root = self.copy_fixture()
        path = root / "wiki" / "concepts" / "key-rotation.md"
        path.write_text(
            path.read_text(encoding="utf-8").replace(
                "Key rotation tension.", "A rotação de chaves é útil. La revocacion tambien importa."
            ),
            encoding="utf-8",
        )

        for query in ("rotacao", "rotação", "util", "revocación", "también"):
            result = self.run_search(root, query)
            self.assertEqual(result.returncode, 0, msg=f"{query}: {result.stderr}")
            self.assertEqual(result.stdout.split()[0], "key-rotation", msg=query)

    def test_search_works_when_repo_path_contains_uri_special_characters(self) -> None:
        parent = Path(tempfile.mkdtemp(prefix="search-uri-"))
        self.addCleanup(lambda: shutil.rmtree(parent, ignore_errors=True))
        # Windows does not allow "?" in a folder name.
        names = ("wiki#hash", "wiki%20space") if os.name == "nt" else ("wiki#hash", "wiki%20space", "wiki?query")
        for name in names:
            root = parent / name
            shutil.copytree(FIXTURES_ROOT / "lint_valid_research", root)
            self.build_index(root)
            before = sorted(path.name for path in parent.iterdir())

            result = self.run_search(root, "rotation")

            self.assertEqual(result.returncode, 0, msg=f"{name}: {result.stderr}")
            self.assertNotIn("stale", result.stderr, msg=name)
            self.assertIn("key-rotation", result.stdout, msg=name)
            self.assertEqual(sorted(path.name for path in parent.iterdir()), before, msg=name)
            self.assertNotIn("Traceback", result.stderr)

    def test_sqlite_failure_is_one_line_error_not_traceback(self) -> None:
        root = self.copy_fixture()

        def no_fts5(connection: sqlite3.Connection, data: object) -> None:
            raise sqlite3.OperationalError("no such module: fts5")

        stderr = io.StringIO()
        original = wiki_search.materialize
        wiki_search.materialize = no_fts5
        try:
            with contextlib.redirect_stderr(stderr):
                code = wiki_search.main(["--root", str(root), "rotation"])
        finally:
            wiki_search.materialize = original

        self.assertEqual(code, 1)
        message = stderr.getvalue().strip()
        self.assertEqual(len(message.splitlines()), 1, msg=message)
        self.assertIn("FTS5", message)

    def test_index_from_older_version_is_rebuilt_in_memory_not_misread(self) -> None:
        root = self.copy_fixture()
        self.build_index(root)
        index_path = root / "wiki" / ".index.json"
        payload = json.loads(index_path.read_text(encoding="utf-8"))
        payload["version"] = 1
        index_path.write_text(json.dumps(payload), encoding="utf-8")

        result = self.run_search(root, "unmeasured")

        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertIn("index is stale", result.stderr)
        self.assertTrue(result.stdout.startswith("alpha-source [source] "))

    def test_query_without_searchable_terms_is_rejected(self) -> None:
        root = self.copy_fixture()

        result = self.run_search(root, "!!!")

        self.assertEqual(result.returncode, 2)
        self.assertIn("no searchable terms", result.stderr)

    def test_backlinks_lists_pages_that_link_to_slug(self) -> None:
        root = self.copy_fixture()

        result = self.run_search(root, "--backlinks", "wireguard")

        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertIn("alpha-source", result.stdout.split())

    def test_backlinks_unknown_slug_fails(self) -> None:
        root = self.copy_fixture()

        result = self.run_search(root, "--backlinks", "no-such-page")

        self.assertEqual(result.returncode, 1)
        self.assertIn("unknown slug", result.stderr)

    def test_path_finds_shortest_wiki_link_chain(self) -> None:
        root = self.copy_fixture()

        result = self.run_search(root, "--path", "alpha-source", "key-rotation")

        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertEqual(result.stdout.strip(), "alpha-source -> wireguard -> key-rotation")

    def test_path_from_a_page_to_itself_is_trivial(self) -> None:
        root = self.copy_fixture()

        result = self.run_search(root, "--path", "wireguard", "wireguard")

        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertEqual(result.stdout.strip(), "wireguard")

    def test_path_reports_when_no_chain_exists(self) -> None:
        root = self.copy_fixture()
        (root / "wiki" / "concepts" / "island.md").write_text(
            '---\ntitle: "Island"\ntype: "concept"\nsources:\n  - "[[raw/alpha.md]]"\n'
            'created_at: "2026-04-08"\nupdated_at: "2026-04-08"\n---\n\nIsolated lead.\n\n'
            "## Summary\nIsolated summary.\n",
            encoding="utf-8",
        )

        result = self.run_search(root, "--path", "island", "alpha-source")

        self.assertEqual(result.returncode, 1)
        self.assertIn("no path", result.stdout)

    def test_search_uses_built_index_and_warns_when_it_goes_stale(self) -> None:
        root = self.copy_fixture()
        self.build_index(root)
        path = root / "wiki" / "concepts" / "key-rotation.md"
        path.write_text(path.read_text(encoding="utf-8").replace("Key rotation summary.", "Rotation changed."), encoding="utf-8")
        stat = path.stat()
        os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns + 10_000_000_000))

        result = self.run_search(root, "changed")

        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertIn("key-rotation [concept] Rotation changed.", result.stdout)
        self.assertIn("index is stale", result.stderr)

    def test_wiki_works_without_any_index_and_creates_none(self) -> None:
        root = self.copy_fixture()

        result = self.run_search(root, "rotation")

        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertIn("key-rotation", result.stdout)
        self.assertFalse((root / "wiki" / ".index.json").exists())
        self.assertFalse((root / "wiki" / ".index.sqlite").exists())

    def test_small_wiki_without_an_index_prints_no_note(self) -> None:
        root = self.copy_fixture()

        result = self.run_search(root, "rotation")

        self.assertEqual(result.stderr, "")

    def test_large_wiki_without_an_index_says_how_to_save_one(self) -> None:
        root = self.copy_fixture()
        stderr = io.StringIO()
        with mock.patch.object(wiki_search, "LARGE_WIKI_PAGES", 1), contextlib.redirect_stderr(stderr):
            _data, connection = wiki_search.load_state(root, rebuild=False)
            connection.close()
        self.assertIn("no search index on disk", stderr.getvalue())
        self.assertIn("wiki_search.py --rebuild", stderr.getvalue())
        self.assertFalse((root / "wiki" / ".index.sqlite").exists(), "the note never writes the index itself")

        quiet = io.StringIO()
        with mock.patch.object(wiki_search, "LARGE_WIKI_PAGES", 1), contextlib.redirect_stderr(quiet):
            _data, connection = wiki_search.load_state(root, rebuild=False, write=False)
            connection.close()
        self.assertEqual(quiet.getvalue(), "", "--no-write is read-only use: no advice to write")

    def make_stale(self, root: Path) -> Path:
        path = root / "wiki" / "concepts" / "key-rotation.md"
        path.write_text(path.read_text(encoding="utf-8").replace("Key rotation summary.", "Rotation changed."), encoding="utf-8")
        stat = path.stat()
        os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns + 10_000_000_000))
        return path

    def test_stale_index_is_rebuilt_and_saved_so_the_next_query_is_fresh(self) -> None:
        root = self.copy_fixture()
        self.build_index(root)
        self.make_stale(root)

        first = self.run_search(root, "changed")
        second = self.run_search(root, "changed")

        self.assertEqual(first.returncode, 0, msg=first.stderr)
        self.assertIn("index is stale; rebuilt and saved", first.stderr)
        self.assertEqual(second.returncode, 0, msg=second.stderr)
        self.assertEqual(second.stderr, "")
        self.assertEqual(first.stdout, second.stdout)
        self.assertIn("key-rotation [concept] Rotation changed.", second.stdout)
        leftovers = [path.name for path in (root / "wiki").iterdir() if path.name.endswith(".tmp")]
        self.assertEqual(leftovers, [])

    def test_no_write_keeps_a_stale_index_in_memory_and_leaves_files_alone(self) -> None:
        root = self.copy_fixture()
        self.build_index(root)
        self.make_stale(root)
        artifacts = sorted((root / "wiki").glob(".*"))
        before = {path.name: path.read_bytes() for path in artifacts}

        result = self.run_search(root, "changed", "--no-write")

        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertIn("key-rotation [concept] Rotation changed.", result.stdout)
        self.assertIn("warning: search index is stale; run wiki_index.py or pass --rebuild", result.stderr)
        self.assertEqual({path.name: path.read_bytes() for path in sorted((root / "wiki").glob(".*"))}, before)

    def test_no_write_is_documented_in_help(self) -> None:
        result = self.run_search(Path("."), "--help")

        self.assertEqual(result.returncode, 0)
        self.assertIn("--no-write", result.stdout)
        self.assertIn("--strict", result.stdout)

    @unittest.skipIf(os.name == "nt" or (hasattr(os, "geteuid") and os.geteuid() == 0), "needs POSIX permissions")
    def test_unwritable_wiki_falls_back_to_in_memory_index_with_warning(self) -> None:
        root = self.copy_fixture()
        self.build_index(root)
        self.make_stale(root)
        wiki = root / "wiki"
        mode = wiki.stat().st_mode
        wiki.chmod(0o555)
        self.addCleanup(lambda: wiki.chmod(mode))

        result = self.run_search(root, "changed")

        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertIn("key-rotation [concept] Rotation changed.", result.stdout)
        self.assertIn("warning: search index is stale; run wiki_index.py or pass --rebuild", result.stderr)
        self.assertNotIn("Traceback", result.stderr)

    def test_strict_notices_an_edit_that_keeps_mtime_and_size(self) -> None:
        root = self.copy_fixture()
        self.build_index(root)
        path = root / "wiki" / "concepts" / "key-rotation.md"
        stat = path.stat()
        text = path.read_text(encoding="utf-8")
        path.write_text(text.replace("Key rotation summary.", "Key rotatioX summary."), encoding="utf-8")
        os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns))

        cheap = self.run_search(root, "rotatiox", "--no-write")
        strict = self.run_search(root, "rotatiox", "--strict", "--no-write")

        self.assertEqual(cheap.returncode, 1)  # the on-disk index still holds the old text
        self.assertNotIn("stale", cheap.stderr)
        self.assertEqual(strict.returncode, 0, msg=strict.stderr)
        self.assertIn("index is stale", strict.stderr)
        self.assertIn("key-rotation", strict.stdout)

    def test_automatic_rebuild_keeps_from_index_summaries(self) -> None:
        root = self.copy_fixture()
        result = subprocess.run(
            [sys.executable, str(INDEX_SCRIPT_PATH), "--root", str(root), "--from-index"],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.make_stale(root)

        result = self.run_search(root, "wireguard")

        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertIn("rebuilt and saved", result.stderr)
        payload = json.loads((root / "wiki" / ".index.json").read_text(encoding="utf-8"))
        self.assertTrue(payload["from_index"])
        summaries = {page["slug"]: page["summary"] for page in payload["pages"]}
        self.assertEqual(summaries["wireguard"], "Entity page for WireGuard as a stable protocol object in the corpus.")

    def test_rebuild_flag_writes_fresh_index(self) -> None:
        root = self.copy_fixture()

        result = self.run_search(root, "rotation", "--rebuild")

        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertTrue((root / "wiki" / ".index.json").is_file())
        self.assertTrue((root / "wiki" / ".index.sqlite").is_file())

    def test_rebuild_aborts_without_writing_when_a_page_is_unparseable(self) -> None:
        root = self.copy_fixture()
        (root / "wiki" / "concepts" / "broken.md").write_text("no frontmatter here\n", encoding="utf-8")

        result = self.run_search(root, "rotation", "--rebuild")

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("broken.md", result.stderr)
        self.assertFalse((root / "wiki" / ".index.json").exists())
        self.assertFalse((root / "wiki" / ".index.sqlite").exists())

    def test_benchmark_fixture_has_thirteen_questions_with_expected_slugs(self) -> None:
        payload = json.loads(BENCHMARK_PATH.read_text(encoding="utf-8"))

        questions = payload["questions"]
        self.assertEqual(len(questions), 13)
        for item in questions:
            self.assertTrue(item["question"].strip())
            self.assertTrue(item["expected"] or item.get("mode") in {"negative", "stderr"})
        body_only = [item for item in questions if item.get("capability", "").startswith("body-only")]
        self.assertGreaterEqual(len(body_only), 3)

    def test_fixture_benchmark_scores_every_question_including_body_only(self) -> None:
        root = self.copy_fixture()

        result = self.run_search(root, "--benchmark", str(BENCHMARK_PATH), "--limit", "5")

        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertIn("hit@5: 13/13", result.stdout)
        self.assertIn("mrr@5: 1.0000", result.stdout)
        self.assertNotIn("miss:", result.stdout)

    def test_benchmark_rejects_malformed_questions_with_exit_two(self) -> None:
        root = self.copy_fixture()
        benchmark = root / "benchmark.json"
        benchmark.write_text(json.dumps({"questions": [{"question": "rotation"}]}), encoding="utf-8")

        result = self.run_search(root, "--benchmark", str(benchmark))

        self.assertEqual(result.returncode, 2)
        self.assertIn("benchmark", result.stderr)
        self.assertNotIn("Traceback", result.stderr)

    def test_benchmark_scores_hits_at_limit(self) -> None:
        root = self.copy_fixture()
        benchmark = root / "benchmark.json"
        benchmark.write_text(
            json.dumps(
                {
                    "questions": [
                        {"question": "rotation", "expected": ["key-rotation"]},
                        {"question": "teleportation", "expected": ["alpha-source"]},
                    ]
                }
            ),
            encoding="utf-8",
        )

        result = self.run_search(root, "--benchmark", str(benchmark), "--limit", "5")

        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertIn("hit@5: 1/2", result.stdout)


if __name__ == "__main__":
    unittest.main()
