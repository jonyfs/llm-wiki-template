from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPT_PATH = REPO_ROOT / "scripts" / "lint.py"
FIXTURES_ROOT = REPO_ROOT / "tests" / "fixtures"
EXAMPLE_ROOT = REPO_ROOT / "examples" / "populated-wiki"


class LintReportTestCase(unittest.TestCase):
    def setUp(self) -> None:
        temp_dir = Path(tempfile.mkdtemp(prefix="lint-reports-"))
        self.addCleanup(lambda: shutil.rmtree(temp_dir, ignore_errors=True))
        shutil.copytree(FIXTURES_ROOT / "lint_valid_research", temp_dir, dirs_exist_ok=True)
        self.root = temp_dir

    def page(self, rel_path: str) -> Path:
        return self.root / "wiki" / rel_path

    def replace(self, rel_path: str, old: str, new: str) -> None:
        path = self.page(rel_path)
        text = path.read_text(encoding="utf-8")
        self.assertIn(old, text)
        path.write_text(text.replace(old, new, 1), encoding="utf-8")

    def add_concept(self, slug: str, title: str, understanding: str = "Current view.", tensions: str = "None yet.") -> None:
        (self.root / "wiki" / "concepts" / f"{slug}.md").write_text(
            "---\n"
            f'title: "{title}"\n'
            'type: "concept"\n'
            "sources:\n"
            '  - "[[alpha-source]]"\n'
            'created_at: "2026-04-08"\n'
            'updated_at: "2026-04-08"\n'
            "---\n\n"
            f"Lead for {title}.\n\n"
            "## Summary\nSummary text.\n\n"
            "## Why it matters\nIt matters here.\n\n"
            f"## Current understanding\n{understanding}\n\n"
            "## Related pages\n- [[research-overview]]\n\n"
            f"## Open questions or tensions\n{tensions}\n",
            encoding="utf-8",
        )
        index = self.root / "wiki" / "index.md"
        text = index.read_text(encoding="utf-8")
        index.write_text(text.replace("\n## Syntheses", f"- [[{slug}]] - Concept page for {title}.\n\n## Syntheses"), encoding="utf-8")

    def run_lint(self, *args: str, root: Path | None = None) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, str(SCRIPT_PATH), "--root", str(root or self.root), "--no-cache", *args],
            capture_output=True,
            text=True,
            check=False,
        )

    def report(self, *args: str) -> dict[str, object]:
        result = self.run_lint("--format", "json", *args)
        self.assertIn(result.returncode, (0, 1), msg=result.stderr)
        return json.loads(result.stdout)


class SuggestTests(LintReportTestCase):
    def test_flag_is_off_by_default_and_json_keys_are_absent(self) -> None:
        report = self.report()

        self.assertNotIn("suggestions", report)
        self.assertNotIn("open_items", report)

    def test_unlinked_mention_of_another_title_is_suggested(self) -> None:
        self.replace("sources/alpha-source.md", "Alpha takeaway.", "Alpha takeaway about key   rotation in practice.")

        result = self.run_lint("--format", "json", "--suggest")
        report = json.loads(result.stdout)

        self.assertEqual(result.returncode, 0)
        self.assertEqual(report["warnings"], [])
        self.assertEqual(
            report["suggestions"]["unlinked_mentions"],
            [{"page": "wiki/sources/alpha-source.md", "title": "Key Rotation", "slug": "key-rotation"}],
        )
        self.assertEqual(report["suggestion_count"], 1)

    def test_linked_self_code_heading_and_footnote_mentions_are_not_suggested(self) -> None:
        # research-overview mentions "key rotation" but links [[key-rotation]] elsewhere on the page;
        # key-rotation mentions itself; the other mentions sit in code, a heading, a footnote or a link alias.
        self.replace(
            "sources/alpha-source.md",
            "Alpha takeaway.",
            "Alpha takeaway with `Key Rotation` in code and [[wireguard|Key Rotation]] as an alias.\n\n"
            "### Key Rotation notes\nPlain text.",
        )
        self.replace("sources/alpha-source.md", "general discussion.", "general discussion of Key Rotation.")

        report = self.report("--suggest")

        self.assertEqual(report["suggestions"]["unlinked_mentions"], [])

    def test_frontmatter_source_counts_as_a_link(self) -> None:
        # key-rotation lists [[wireguard]] in `sources` but never links it in the body.
        self.replace("concepts/key-rotation.md", "Key rotation lead.", "Key rotation lead for WireGuard.")

        report = self.report("--suggest")

        self.assertEqual(report["suggestions"]["unlinked_mentions"], [])

    def test_mention_must_match_whole_words(self) -> None:
        self.replace("sources/alpha-source.md", "Alpha takeaway.", "Alpha takeaway about WireGuards and preWireGuard.")
        self.replace("sources/alpha-source.md", "- [[wireguard]]", "- [[research-overview]]")
        self.replace("syntheses/research-overview.md", "## Related pages\n", "## Related pages\n- [[alpha-source]]\n")

        report = self.report("--suggest")

        self.assertEqual(report["suggestions"]["unlinked_mentions"], [])

    def test_short_or_common_single_word_titles_are_not_suggested(self) -> None:
        self.add_concept("overview", "Overview")
        self.add_concept("tls", "TLS")
        self.replace("sources/alpha-source.md", "Alpha takeaway.", "Alpha takeaway: an overview of TLS.")

        result = self.run_lint("--format", "json", "--suggest")
        report = json.loads(result.stdout)

        self.assertEqual(report["violations"], [])
        self.assertEqual(report["suggestions"]["unlinked_mentions"], [])

    def test_wanted_page_needs_three_pages_and_no_matching_title(self) -> None:
        for rel_path, old in (
            ("sources/alpha-source.md", "Alpha takeaway."),
            ("entities/wireguard.md", "WireGuard understanding."),
            ("concepts/key-rotation.md", "Key rotation understanding."),
        ):
            # "The" is stripped from the sentence start; "Research Overview" is an existing title.
            self.replace(rel_path, old, f"{old} The Noise Protocol Framework shapes it, says Research Overview.")
        self.replace("sources/alpha-source.md", "Alpha takeaway.", "Alpha takeaway. Only Here Twice appears.")
        self.replace("entities/wireguard.md", "WireGuard understanding.", "WireGuard understanding. Only Here Twice too.")

        result = self.run_lint("--format", "json", "--suggest")
        report = json.loads(result.stdout)

        self.assertEqual(result.returncode, 0)
        self.assertEqual(
            report["suggestions"]["wanted_pages"],
            [
                {
                    "phrase": "Noise Protocol Framework",
                    "page_count": 3,
                    "pages": [
                        "wiki/concepts/key-rotation.md",
                        "wiki/entities/wireguard.md",
                        "wiki/sources/alpha-source.md",
                    ],
                }
            ],
        )
        self.assertEqual(report["suggestions"]["wanted_pages_total"], 1)

    def test_wanted_pages_accept_accented_capitals(self) -> None:
        for rel_path, old in (
            ("sources/alpha-source.md", "Alpha takeaway."),
            ("entities/wireguard.md", "WireGuard understanding."),
            ("concepts/key-rotation.md", "Key rotation understanding."),
        ):
            self.replace(rel_path, old, f"{old} Ver Écoles Públicas para isso.")

        report = self.report("--suggest")

        self.assertEqual([item["phrase"] for item in report["suggestions"]["wanted_pages"]], ["Ver Écoles Públicas"])

    def test_wanted_pages_are_capped_and_the_text_output_says_so(self) -> None:
        phrases = [f"Topic {chr(ord('A') + n)}lpha Beta" for n in range(25)]
        sentence = " ".join(f"{phrase} matters." for phrase in phrases)
        for rel_path, old in (
            ("sources/alpha-source.md", "Alpha takeaway."),
            ("entities/wireguard.md", "WireGuard understanding."),
            ("concepts/key-rotation.md", "Key rotation understanding."),
        ):
            self.replace(rel_path, old, f"{old} {sentence}")

        report = self.report("--suggest")
        text = self.run_lint("--suggest")

        self.assertEqual(len(report["suggestions"]["wanted_pages"]), 20)
        self.assertEqual(report["suggestions"]["wanted_pages_total"], 25)
        self.assertEqual(text.returncode, 0)
        self.assertIn("wanted pages (top 20 of 25; capitalized phrases on 3+ pages with no page):", text.stdout)
        self.assertIn('  - "Topic Alpha Beta" on 3 pages: wiki/concepts/key-rotation.md,', text.stdout)

    def test_text_output_and_exit_status_with_violations(self) -> None:
        self.replace("sources/alpha-source.md", "Alpha takeaway.", "Alpha takeaway about Key Rotation.")
        self.replace("sources/alpha-source.md", 'source_role: "primary"\n', "")

        result = self.run_lint("--suggest")

        self.assertEqual(result.returncode, 1)
        self.assertIn("lint suggestions: 1 (advisory; exit status unchanged)", result.stdout)
        self.assertIn(
            "unlinked mentions: 1\nwiki/sources/alpha-source.md\n"
            '  - mentions "Key Rotation" without linking [[key-rotation]]',
            result.stdout,
        )

    def test_quiet_prints_nothing(self) -> None:
        self.replace("sources/alpha-source.md", "Alpha takeaway.", "Alpha takeaway about Key Rotation.")

        result = self.run_lint("--quiet", "--suggest", "--open-items")

        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stdout + result.stderr, "")

    def test_help_mentions_the_cap(self) -> None:
        result = subprocess.run([sys.executable, str(SCRIPT_PATH), "--help"], capture_output=True, text=True, check=False)

        self.assertIn("--suggest", result.stdout)
        self.assertIn("top 20", result.stdout)


class OpenItemsTests(LintReportTestCase):
    def test_collects_every_unresolved_section_with_a_count(self) -> None:
        report = self.report("--open-items")

        self.assertEqual(
            [(item["page"], item["heading"]) for item in report["open_items"]],
            [
                ("wiki/concepts/key-rotation.md", "## Open questions or tensions"),
                ("wiki/entities/wireguard.md", "## Open questions or tensions"),
                ("wiki/sources/alpha-source.md", "## Open questions"),
                ("wiki/syntheses/research-overview.md", "### Conflicts or tensions"),
                ("wiki/syntheses/research-overview.md", "### Gaps or missing evidence"),
                ("wiki/syntheses/research-overview.md", "## Unresolved points"),
            ],
        )
        self.assertEqual(report["open_item_count"], 6)
        self.assertEqual(report["open_items"][0]["text"], "Key rotation tension.")

    def test_placeholder_sections_are_skipped(self) -> None:
        for slug, placeholder in (("a-one", "None"), ("a-two", "None yet."), ("a-three", "N/A"), ("a-four", "-"), ("a-five", "- None.")):
            self.add_concept(slug, f"Placeholder {slug}", tensions=placeholder)

        report = self.report("--open-items")

        self.assertEqual(report["violations"], [])
        self.assertFalse([item for item in report["open_items"] if "/a-" in item["page"]])

    def test_heading_match_is_case_insensitive_at_any_level_and_skips_footnotes(self) -> None:
        self.add_concept(
            "deep-item",
            "Deep Item",
            understanding="Current view.[^1]\n\n#### OPEN QUESTIONS\nIs the nested one found?\n\n"
            "[^1]: [[raw/alpha.md]], general discussion.",
            tensions="First line.\n\n- Second point.",
        )
        self.replace("concepts/deep-item.md", '  - "[[alpha-source]]"\n', '  - "[[alpha-source]]"\n  - "[[raw/alpha.md]]"\n')

        report = self.report("--open-items")
        items = [item for item in report["open_items"] if item["page"] == "wiki/concepts/deep-item.md"]

        self.assertEqual(report["violations"], [])
        self.assertEqual(
            items,
            [
                {"page": "wiki/concepts/deep-item.md", "heading": "#### OPEN QUESTIONS", "text": "Is the nested one found?"},
                {
                    "page": "wiki/concepts/deep-item.md",
                    "heading": "## Open questions or tensions",
                    "text": "First line.\n\n- Second point.",
                },
            ],
        )

    def test_long_sections_are_trimmed_with_an_ellipsis(self) -> None:
        self.add_concept("long-item", "Long Item", tensions="word " * 300)

        report = self.report("--open-items")
        text = next(item["text"] for item in report["open_items"] if item["page"] == "wiki/concepts/long-item.md")

        self.assertEqual(len(text), 500)
        self.assertTrue(text.endswith("…"))

    def test_text_output_ends_with_the_count_and_keeps_the_exit_status(self) -> None:
        result = self.run_lint("--open-items")

        self.assertEqual(result.returncode, 0)
        self.assertTrue(result.stdout.startswith("lint ok: 4 pages, 0 violations\n"))
        self.assertIn("wiki/syntheses/research-overview.md: ## Unresolved points\n  Further empirical work", result.stdout)
        self.assertTrue(result.stdout.endswith("open items: 6 section(s) on 4 page(s)\n"))

        self.replace("sources/alpha-source.md", 'source_role: "primary"\n', "")
        failing = self.run_lint("--open-items")

        self.assertEqual(failing.returncode, 1)
        self.assertTrue(failing.stdout.endswith("open items: 6 section(s) on 4 page(s)\n"))

    def test_example_wiki_reports_open_items_and_no_suggestions(self) -> None:
        root = Path(tempfile.mkdtemp(prefix="lint-reports-example-"))
        self.addCleanup(lambda: shutil.rmtree(root, ignore_errors=True))
        shutil.copytree(EXAMPLE_ROOT, root, dirs_exist_ok=True)

        result = self.run_lint("--format", "json", "--suggest", "--open-items", root=root)
        report = json.loads(result.stdout)

        self.assertEqual(result.returncode, 0)
        self.assertEqual(report["warnings"], [])
        self.assertEqual(report["suggestion_count"], 0)
        self.assertEqual(report["open_item_count"], 7)


if __name__ == "__main__":
    unittest.main()
