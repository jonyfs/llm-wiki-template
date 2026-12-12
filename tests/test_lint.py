from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock


REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPT_PATH = REPO_ROOT / "scripts" / "lint.py"
FIXTURES_ROOT = REPO_ROOT / "tests" / "fixtures"


class LintScriptTests(unittest.TestCase):
    def copy_fixture(self, name: str) -> Path:
        temp_dir = Path(tempfile.mkdtemp(prefix="lint-fixture-"))
        self.addCleanup(lambda: shutil.rmtree(temp_dir, ignore_errors=True))
        shutil.copytree(FIXTURES_ROOT / name, temp_dir, dirs_exist_ok=True)
        return temp_dir

    def run_lint(self, root: Path, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, str(SCRIPT_PATH), "--root", str(root), *args],
            capture_output=True,
            text=True,
            check=False,
        )

    def load_report(self, result: subprocess.CompletedProcess[str]) -> dict[str, object]:
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        return json.loads(result.stdout)

    def load_report_allowing_failure(self, result: subprocess.CompletedProcess[str]) -> dict[str, object]:
        self.assertIn(result.returncode, (0, 1), msg=result.stderr)
        return json.loads(result.stdout)

    def add_index_entry(self, root: Path, section: str, line: str) -> None:
        index = root / "wiki" / "index.md"
        text = index.read_text(encoding="utf-8")
        if section == "Concepts":
            text = text.replace("## Syntheses", f"{line}\n\n## Syntheses")
        else:
            text = text.rstrip("\n") + f"\n{line}\n"
        index.write_text(text, encoding="utf-8")

    def add_concept(self, root: Path, slug: str, title: str, body_extra: str = "") -> None:
        text = (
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
            "## Current understanding\nCurrent view.\n"
            f"{body_extra}"
            "\n## Related pages\n- [[research-overview]]\n\n"
            "## Open questions or tensions\nNone yet.\n"
        )
        (root / "wiki" / "concepts" / f"{slug}.md").write_text(text, encoding="utf-8")

    def replace_in_file(self, path: Path, old: str, new: str) -> None:
        text = path.read_text(encoding="utf-8")
        self.assertIn(old, text)
        path.write_text(text.replace(old, new), encoding="utf-8")

    def replace_everywhere(self, root: Path, old: str, new: str) -> None:
        for path in root.rglob("*.md"):
            text = path.read_text(encoding="utf-8")
            if old in text:
                path.write_text(text.replace(old, new), encoding="utf-8")

    def test_lint_passes_on_valid_research_fixture(self) -> None:
        root = self.copy_fixture("lint_valid_research")

        report = self.load_report(self.run_lint(root, "--format", "json"))

        self.assertEqual(report["page_count"], 4)
        self.assertEqual(report["violations"], [])
        self.assertEqual(report["warnings"], [])

    def test_lint_accepts_one_level_subject_subfolder(self) -> None:
        root = self.copy_fixture("lint_valid_research")
        subject_dir = root / "wiki" / "sources" / "topic"
        subject_dir.mkdir()
        source = root / "wiki" / "sources" / "alpha-source.md"
        source.rename(subject_dir / "alpha-source.md")

        result = self.run_lint(root, "--format", "json")

        self.assertEqual(result.returncode, 0, msg=result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report["violations"], [])

    def test_lint_rejects_deeply_nested_page(self) -> None:
        root = self.copy_fixture("lint_valid_research")
        deep_dir = root / "wiki" / "sources" / "a" / "b"
        deep_dir.mkdir(parents=True)
        source = root / "wiki" / "sources" / "alpha-source.md"
        source.rename(deep_dir / "alpha-source.md")

        result = self.run_lint(root)

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("nested directories deeper than one subject level", result.stderr)

    def test_lint_fails_when_source_role_is_missing(self) -> None:
        root = self.copy_fixture("lint_valid_research")
        path = root / "wiki" / "sources" / "alpha-source.md"
        self.replace_in_file(path, 'source_role: "primary"\n', "")

        result = self.run_lint(root)

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("must include `source_role`", result.stderr)

    def test_lint_fails_when_source_format_is_invalid(self) -> None:
        root = self.copy_fixture("lint_valid_research")
        path = root / "wiki" / "sources" / "alpha-source.md"
        self.replace_in_file(path, 'source_format: "paper"', 'source_format: "memo"')

        result = self.run_lint(root)

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("`source_format` must be one of", result.stderr)

    def test_lint_fails_when_authors_is_not_a_list(self) -> None:
        root = self.copy_fixture("lint_valid_research")
        path = root / "wiki" / "sources" / "alpha-source.md"
        self.replace_in_file(
            path,
            'authors:\n  - "Researcher One"\n  - "Researcher Two"\n',
            'authors: "Researcher One"\n',
        )

        result = self.run_lint(root)

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("`authors` must be a YAML list of non-empty strings", result.stderr)

    def test_lint_fails_when_published_at_is_invalid(self) -> None:
        root = self.copy_fixture("lint_valid_research")
        path = root / "wiki" / "sources" / "alpha-source.md"
        self.replace_in_file(path, 'published_at: "2026-04-08"', 'published_at: "2026-4-8"')

        result = self.run_lint(root)

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("`published_at` must use YYYY-MM-DD", result.stderr)

    def test_lint_fails_when_canonical_url_is_invalid(self) -> None:
        root = self.copy_fixture("lint_valid_research")
        path = root / "wiki" / "sources" / "alpha-source.md"
        self.replace_in_file(path, 'canonical_url: "https://example.com/alpha"', 'canonical_url: "example.com/alpha"')

        result = self.run_lint(root)

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("`canonical_url` must be an absolute http(s) URL", result.stderr)

    def test_lint_fails_when_required_heading_is_missing(self) -> None:
        root = self.copy_fixture("lint_valid_research")
        path = root / "wiki" / "sources" / "alpha-source.md"
        self.replace_in_file(
            path,
            '## Open questions\nAlpha question about what the source still leaves unmeasured.\n',
            "",
        )

        result = self.run_lint(root)

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("level-2 headings must be exactly", result.stderr)

    def test_lint_fails_when_filename_is_not_kebab_case(self) -> None:
        root = self.copy_fixture("lint_valid_research")
        old_path = root / "wiki" / "concepts" / "key-rotation.md"
        new_path = root / "wiki" / "concepts" / "Key_Rotation.md"
        old_path.rename(new_path)
        self.replace_everywhere(root, "[[key-rotation]]", "[[Key_Rotation]]")

        result = self.run_lint(root)

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("filename must use lowercase kebab-case", result.stderr)

    def test_lint_fails_when_title_is_duplicated_across_page_types(self) -> None:
        root = self.copy_fixture("lint_valid_research")
        path = root / "wiki" / "entities" / "wireguard.md"
        self.replace_in_file(path, 'title: "WireGuard"', 'title: "Alpha Source"')

        result = self.run_lint(root)

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("`title` must be unique across page types", result.stderr)

    def test_lint_fails_when_old_synthesis_heading_is_used(self) -> None:
        root = self.copy_fixture("lint_valid_research")
        path = root / "wiki" / "syntheses" / "research-overview.md"
        self.replace_in_file(path, "## Evidence base", "## Citations or supporting pages")

        result = self.run_lint(root)

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("use `## Evidence base` instead of `## Citations or supporting pages`", result.stderr)

    def test_lint_fails_when_evidence_subheading_is_invalid(self) -> None:
        root = self.copy_fixture("lint_valid_research")
        path = root / "wiki" / "syntheses" / "research-overview.md"
        self.replace_in_file(path, "### Supports", "### Mixed evidence")

        result = self.run_lint(root)

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("`## Evidence base` only allows", result.stderr)

    def test_lint_fails_when_evidence_bullet_is_not_claim_led(self) -> None:
        root = self.copy_fixture("lint_valid_research")
        path = root / "wiki" / "syntheses" / "research-overview.md"
        self.replace_in_file(
            path,
            "- Key rotation is central to the current explanation: [[key-rotation]] [[alpha-source]]",
            "- [[key-rotation]] [[alpha-source]]",
        )

        result = self.run_lint(root)

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("evidence bullets must begin with a short claim fragment", result.stderr)

    def test_lint_fails_when_index_entry_is_missing(self) -> None:
        root = self.copy_fixture("lint_valid_research")
        path = root / "wiki" / "index.md"
        self.replace_in_file(
            path,
            "- [[wireguard]] - Entity page for WireGuard as a stable protocol object in the corpus.\n",
            "",
        )

        result = self.run_lint(root)

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("missing `entity` index entry for `[[wireguard]]`", result.stderr)

    def test_lint_fails_when_related_pages_are_missing(self) -> None:
        root = self.copy_fixture("lint_valid_research")
        path = root / "wiki" / "concepts" / "key-rotation.md"
        self.replace_in_file(
            path,
            "## Related pages\n- [[research-overview]]\n",
            "## Related pages\nNo linked pages yet.\n",
        )

        result = self.run_lint(root)

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("`## Related pages` must include at least one wiki-page link", result.stderr)

    def test_lint_fails_when_unheaded_lead_is_missing(self) -> None:
        root = self.copy_fixture("lint_valid_research")
        path = root / "wiki" / "syntheses" / "research-overview.md"
        self.replace_in_file(
            path,
            "Research overview lead. This synthesis is bounded to the current fixture corpus and does not claim broader empirical coverage beyond these example pages.\n\n## Question or thesis",
            "## Question or thesis",
        )

        result = self.run_lint(root)

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("page body must begin with an unheaded lead", result.stderr)

    def test_lint_fails_when_created_at_is_after_updated_at(self) -> None:
        root = self.copy_fixture("lint_valid_research")
        path = root / "wiki" / "sources" / "alpha-source.md"
        self.replace_in_file(path, 'created_at: "2026-04-08"', 'created_at: "2026-04-09"')

        result = self.run_lint(root)

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("`created_at` must not be later than `updated_at`", result.stderr)

    def test_lint_fails_when_published_at_is_not_a_real_date(self) -> None:
        root = self.copy_fixture("lint_valid_research")
        path = root / "wiki" / "sources" / "alpha-source.md"
        self.replace_in_file(path, 'published_at: "2026-04-08"', 'published_at: "2026-02-30"')

        result = self.run_lint(root)

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("`published_at` must be a real calendar date", result.stderr)

    def test_lint_fails_when_canonical_url_embeds_credentials(self) -> None:
        root = self.copy_fixture("lint_valid_research")
        path = root / "wiki" / "sources" / "alpha-source.md"
        self.replace_in_file(
            path,
            'canonical_url: "https://example.com/alpha"',
            'canonical_url: "https://user:secret@example.com/alpha"',
        )

        result = self.run_lint(root)

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("`canonical_url` must not embed credentials", result.stderr)

    def test_lint_fails_when_canonical_url_carries_utm_tracking(self) -> None:
        root = self.copy_fixture("lint_valid_research")
        path = root / "wiki" / "sources" / "alpha-source.md"
        self.replace_in_file(
            path,
            'canonical_url: "https://example.com/alpha"',
            'canonical_url: "https://example.com/alpha?utm_source=news"',
        )

        result = self.run_lint(root)

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("`canonical_url` must not carry utm_* tracking parameters", result.stderr)

    def test_lint_fails_when_fetch_metadata_is_malformed(self) -> None:
        root = self.copy_fixture("lint_valid_research")
        path = root / "wiki" / "sources" / "alpha-source.md"
        self.replace_in_file(
            path,
            'canonical_url: "https://example.com/alpha"\n',
            'canonical_url: "https://example.com/alpha"\nfetched_at: "2026-02-30"\nhttp_status: "200 OK"\n',
        )

        result = self.run_lint(root)

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("`fetched_at` must be a real calendar date", result.stderr)
        self.assertIn("`http_status` must be an integer from 100 to 599", result.stderr)

    def test_lint_reports_superscript_http_status_without_crashing(self) -> None:
        root = self.copy_fixture("lint_valid_research")
        path = root / "wiki" / "sources" / "alpha-source.md"
        self.replace_in_file(
            path,
            'canonical_url: "https://example.com/alpha"\n',
            'canonical_url: "https://example.com/alpha"\nhttp_status: "\u00b200"\n',
        )

        result = self.run_lint(root)

        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn("Traceback", result.stderr)
        self.assertIn("`http_status` must be an integer from 100 to 599", result.stderr)

    def test_lint_accepts_valid_fetch_metadata(self) -> None:
        root = self.copy_fixture("lint_valid_research")
        path = root / "wiki" / "sources" / "alpha-source.md"
        self.replace_in_file(
            path,
            'canonical_url: "https://example.com/alpha"\n',
            'canonical_url: "https://example.com/alpha"\nfetched_at: "2026-04-09"\nhttp_status: 200\n',
        )

        result = self.run_lint(root)

        self.assertEqual(result.returncode, 0, msg=result.stderr)

    def recorded_hash(self, path: Path) -> str:
        match = re.search(r'^raw_sha256: "([^"]*)"$', path.read_text(encoding="utf-8"), re.MULTILINE)
        self.assertIsNotNone(match)
        return match.group(1)

    def test_lint_fails_when_raw_sha256_is_not_64_lowercase_hex(self) -> None:
        root = self.copy_fixture("lint_valid_research")
        path = root / "wiki" / "sources" / "alpha-source.md"
        recorded = self.recorded_hash(path)
        self.replace_in_file(path, recorded, recorded.upper())

        result = self.run_lint(root)

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("`raw_sha256` must be 64 lowercase hex characters", result.stderr)

    def test_lint_fails_when_raw_sha256_is_too_short(self) -> None:
        root = self.copy_fixture("lint_valid_research")
        path = root / "wiki" / "sources" / "alpha-source.md"
        recorded = self.recorded_hash(path)
        self.replace_in_file(path, recorded, recorded[:-1])

        result = self.run_lint(root)

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("`raw_sha256` must be 64 lowercase hex characters", result.stderr)

    def test_lint_fails_when_source_page_cites_another_source_page(self) -> None:
        root = self.copy_fixture("lint_valid_research")
        alpha = root / "wiki" / "sources" / "alpha-source.md"
        gamma_text = alpha.read_text(encoding="utf-8").replace("Alpha Source", "Gamma Source")
        gamma_text = gamma_text.replace(
            '  - "[[raw/alpha.md]]"\n', '  - "[[raw/alpha.md]]"\n  - "[[alpha-source]]"\n'
        )
        (root / "wiki" / "sources" / "gamma-source.md").write_text(gamma_text, encoding="utf-8")

        result = self.run_lint(root)

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("source pages must not cite other source pages", result.stderr)

    def test_lint_fails_when_page_cites_itself(self) -> None:
        root = self.copy_fixture("lint_valid_research")
        path = root / "wiki" / "sources" / "alpha-source.md"
        self.replace_in_file(path, '  - "[[raw/alpha.md]]"\n', '  - "[[raw/alpha.md]]"\n  - "[[alpha-source]]"\n')

        result = self.run_lint(root)

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("`sources` must not reference the page itself", result.stderr)

    def test_lint_fails_on_dependency_cycle_in_sources(self) -> None:
        root = self.copy_fixture("lint_valid_research")
        path = root / "wiki" / "concepts" / "key-rotation.md"
        self.replace_in_file(path, '  - "[[wireguard]]"\n', '  - "[[wireguard]]"\n  - "[[research-overview]]"\n')

        result = self.run_lint(root)

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("dependency cycle detected in `sources`", result.stderr)

    def test_lint_fails_on_broken_body_wikilink(self) -> None:
        root = self.copy_fixture("lint_valid_research")
        path = root / "wiki" / "concepts" / "key-rotation.md"
        self.replace_in_file(path, "Key rotation tension.", "Key rotation tension. See [[does-not-exist]].")

        result = self.run_lint(root)

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("broken wikilink `[[does-not-exist]]`", result.stderr)

    def test_lint_fails_when_raw_file_of_indexed_source_is_deleted(self) -> None:
        root = self.copy_fixture("lint_valid_research")
        (root / "raw" / "alpha.md").unlink()

        result = self.run_lint(root)

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("`sources` references missing raw file `raw/alpha.md`", result.stderr)

    def test_lint_fails_when_body_raw_link_points_outside_raw(self) -> None:
        root = self.copy_fixture("lint_valid_research")
        path = root / "wiki" / "concepts" / "key-rotation.md"
        self.replace_in_file(path, "Key rotation tension.", "Key rotation tension. See [[raw/../wiki/index.md]].")

        result = self.run_lint(root)

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("must point inside `raw/`", result.stderr)

    def test_lint_fails_when_body_raw_link_target_is_missing(self) -> None:
        root = self.copy_fixture("lint_valid_research")
        path = root / "wiki" / "concepts" / "key-rotation.md"
        self.replace_in_file(path, "Key rotation tension.", "Key rotation tension. See [[raw/missing.md]].")

        result = self.run_lint(root)

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("raw link `[[raw/missing.md]]` points to a missing file", result.stderr)

    def test_lint_fails_when_embedded_raw_asset_is_missing(self) -> None:
        root = self.copy_fixture("lint_valid_research")
        path = root / "wiki" / "concepts" / "key-rotation.md"
        self.replace_in_file(path, "Key rotation tension.", "Key rotation tension.\n\n![[raw/assets/none.png]]")

        result = self.run_lint(root)

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("embed references missing asset `[[raw/assets/none.png]]`", result.stderr)

    def test_lint_fails_when_footnote_cites_raw_file_missing_from_sources(self) -> None:
        root = self.copy_fixture("lint_valid_research")
        (root / "raw" / "other.md").write_text("Other raw text.\n", encoding="utf-8")
        path = root / "wiki" / "sources" / "alpha-source.md"
        self.replace_in_file(path, "[^1]: [[raw/alpha.md]], general discussion.", "[^1]: [[raw/alpha.md]], general discussion.\n[^2]: [[raw/other.md]], drift.")

        result = self.run_lint(root)

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("footnote cites raw file not listed in `sources`: `[[raw/other.md]]`", result.stderr)

    def test_lint_fails_when_wiki_has_unexpected_file(self) -> None:
        root = self.copy_fixture("lint_valid_research")
        (root / "wiki" / "notes.md").write_text("# Notes\n", encoding="utf-8")

        result = self.run_lint(root)

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("unexpected file under wiki/", result.stderr)

    def test_lint_fails_when_log_heading_format_is_wrong(self) -> None:
        root = self.copy_fixture("lint_valid_research")
        path = root / "wiki" / "log.md"
        self.replace_in_file(path, "## [2026-04-08] ingest | Alpha source", "## 2026-04-08 ingest | Alpha source")

        result = self.run_lint(root)

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("log heading must use `## [YYYY-MM-DD] operation | title`", result.stderr)

    def test_lint_fails_when_log_entry_is_in_the_future(self) -> None:
        root = self.copy_fixture("lint_valid_research")
        path = root / "wiki" / "log.md"
        path.write_text(path.read_text(encoding="utf-8") + "\n## [2999-01-01] ingest | Later\n", encoding="utf-8")

        result = self.run_lint(root)

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("entry dated 2999-01-01 is in the future", result.stderr)

    def test_lint_fails_when_log_entries_are_out_of_order(self) -> None:
        root = self.copy_fixture("lint_valid_research")
        path = root / "wiki" / "log.md"
        path.write_text(path.read_text(encoding="utf-8") + "\n## [2026-04-01] ingest | Earlier\n", encoding="utf-8")

        result = self.run_lint(root)

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("out of chronological order", result.stderr)

    def test_lint_fails_when_log_file_is_missing(self) -> None:
        root = self.copy_fixture("lint_valid_research")
        (root / "wiki" / "log.md").unlink()

        result = self.run_lint(root)

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("missing required log file", result.stderr)

    def test_lint_fails_when_learning_path_references_missing_page(self) -> None:
        root = self.copy_fixture("lint_valid_research")
        path = root / "wiki" / "index.md"
        self.replace_in_file(path, "[[research-overview]]\n", "[[research-overview]] -> [[missing-page]]\n")

        result = self.run_lint(root)

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("learning path references missing wiki page `[[missing-page]]`", result.stderr)

    def test_lint_reports_unparseable_page_as_violation_not_traceback(self) -> None:
        root = self.copy_fixture("lint_valid_research")
        path = root / "wiki" / "concepts" / "key-rotation.md"
        self.replace_in_file(path, 'title: "Key Rotation"', 'title: "Key Rotation"\ntitle: "Again"')

        result = self.run_lint(root)

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("wiki/concepts/key-rotation.md\n  - duplicate frontmatter key `title`", result.stderr)
        self.assertNotIn("Traceback", result.stderr)

    def test_lint_reports_unescaped_quote_as_violation_not_traceback(self) -> None:
        root = self.copy_fixture("lint_valid_research")
        path = root / "wiki" / "concepts" / "key-rotation.md"
        self.replace_in_file(path, 'title: "Key Rotation"', 'title: "Key "Rotation""')

        result = self.run_lint(root)

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("unescaped", result.stderr)
        self.assertNotIn("Traceback", result.stderr)

    def test_lint_warns_on_orphan_page_without_failing(self) -> None:
        root = self.copy_fixture("lint_valid_research")
        self.add_concept(root, "lonely-idea", "Lonely Idea")
        self.add_index_entry(root, "Concepts", "- [[lonely-idea]] - Concept with no inbound links.")

        report = self.load_report(self.run_lint(root, "--format", "json"))

        warnings = report["warnings"]
        self.assertTrue(any(w.startswith("wiki/concepts/lonely-idea.md: orphan page") for w in warnings), msg=warnings)

    def test_lint_warns_when_h1_differs_from_title(self) -> None:
        root = self.copy_fixture("lint_valid_research")
        path = root / "wiki" / "concepts" / "key-rotation.md"
        self.replace_in_file(path, "Key rotation tension.", "Key rotation tension.\n\n# Some Other Title")

        report = self.load_report(self.run_lint(root, "--format", "json"))

        self.assertTrue(
            any("wiki/concepts/key-rotation.md: `# ` heading differs from `title`" in w for w in report["warnings"]),
            msg=report["warnings"],
        )

    def test_lint_warns_on_overlong_sentence(self) -> None:
        root = self.copy_fixture("lint_valid_research")
        path = root / "wiki" / "concepts" / "key-rotation.md"
        long_sentence = " ".join(["word"] * 70) + "."
        self.replace_in_file(path, "Key rotation tension.", f"Key rotation tension. {long_sentence}")

        report = self.load_report(self.run_lint(root, "--format", "json"))

        self.assertTrue(
            any("sentence has 70 words (over 60)" in w for w in report["warnings"]),
            msg=report["warnings"],
        )

    def test_lint_warns_when_related_pages_duplicate_another_synthesis(self) -> None:
        root = self.copy_fixture("lint_valid_research")
        original = root / "wiki" / "syntheses" / "research-overview.md"
        copy_text = original.read_text(encoding="utf-8").replace('title: "Research Overview"', 'title: "Research Overview Copy"')
        (root / "wiki" / "syntheses" / "research-overview-copy.md").write_text(copy_text, encoding="utf-8")
        self.add_index_entry(root, "Syntheses", "- [[research-overview-copy]] - Copy used to test duplicate related lists.")

        report = self.load_report(self.run_lint(root, "--format", "json"))

        self.assertTrue(any("`## Related pages` duplicates" in w for w in report["warnings"]), msg=report["warnings"])

    def test_lint_warns_on_near_duplicate_normalized_titles(self) -> None:
        root = self.copy_fixture("lint_valid_research")
        self.replace_in_file(root / "wiki" / "entities" / "wireguard.md", 'title: "WireGuard"', 'title: "Wire-Guard!"')
        self.replace_in_file(root / "wiki" / "concepts" / "key-rotation.md", 'title: "Key Rotation"', 'title: "WIRE GUARD"')

        report = self.load_report(self.run_lint(root, "--format", "json"))

        self.assertTrue(any("near-duplicate title" in w for w in report["warnings"]), msg=report["warnings"])

    def test_lint_warns_on_slug_drift_from_title(self) -> None:
        root = self.copy_fixture("lint_valid_research")
        self.replace_in_file(root / "wiki" / "concepts" / "key-rotation.md", 'title: "Key Rotation"', 'title: "Quantum Entanglement Surveys"')

        report = self.load_report(self.run_lint(root, "--format", "json"))

        self.assertTrue(any("wiki/concepts/key-rotation.md: file name differs from title" in w for w in report["warnings"]))

    def test_lint_warns_on_raw_file_without_source_page(self) -> None:
        root = self.copy_fixture("lint_valid_research")
        (root / "raw" / "loose.md").write_text("Loose raw text.\n", encoding="utf-8")

        report = self.load_report(self.run_lint(root, "--format", "json"))

        self.assertTrue(any(w.startswith("raw/loose.md: raw file is not backed by any source page") for w in report["warnings"]))

    def test_lint_default_success_output_is_one_line(self) -> None:
        root = self.copy_fixture("lint_valid_research")

        result = self.run_lint(root)

        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertEqual(result.stdout, "lint ok: 4 pages, 0 violations\n")

    def test_lint_verbose_prints_json_report_on_success(self) -> None:
        root = self.copy_fixture("lint_valid_research")

        result = self.run_lint(root, "--verbose")

        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertIn('"page_count": 4', result.stdout)

    def test_lint_json_format_is_compact(self) -> None:
        root = self.copy_fixture("lint_valid_research")

        result = self.run_lint(root, "--format", "json")

        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertEqual(result.stdout.count("\n"), 1)
        self.assertNotIn('": ', result.stdout)

    def test_lint_limit_truncates_violation_list_with_count(self) -> None:
        root = self.copy_fixture("lint_valid_research")
        path = root / "wiki" / "sources" / "alpha-source.md"
        self.replace_in_file(path, 'source_role: "primary"\n', "")
        self.replace_in_file(path, 'source_format: "paper"', 'source_format: "memo"')

        report_result = self.run_lint(root, "--format", "json", "--limit", "1")

        self.assertEqual(report_result.returncode, 1)
        report = json.loads(report_result.stdout)
        self.assertEqual(len(report["violations"]), 1)
        self.assertGreater(report["violation_count"], 1)

    def test_lint_limit_text_output_shows_hidden_count(self) -> None:
        root = self.copy_fixture("lint_valid_research")
        path = root / "wiki" / "sources" / "alpha-source.md"
        self.replace_in_file(path, 'source_role: "primary"\n', "")
        self.replace_in_file(path, 'source_format: "paper"', 'source_format: "memo"')

        result = self.run_lint(root, "--limit", "1")

        self.assertEqual(result.returncode, 1)
        self.assertIn("... 2 more (use --limit 0 to show all)", result.stderr)

    def test_lint_groups_violations_by_file(self) -> None:
        root = self.copy_fixture("lint_valid_research")
        path = root / "wiki" / "sources" / "alpha-source.md"
        self.replace_in_file(path, 'source_role: "primary"\n', "")
        self.replace_in_file(path, 'source_format: "paper"', 'source_format: "memo"')

        result = self.run_lint(root)

        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stderr.count("wiki/sources/alpha-source.md"), 1)
        self.assertIn("must include `source_role`", result.stderr)

    def test_lint_quiet_prints_nothing_and_sets_exit_status(self) -> None:
        valid = self.copy_fixture("lint_valid_research")
        valid_result = self.run_lint(valid, "--quiet")
        self.assertEqual((valid_result.returncode, valid_result.stdout, valid_result.stderr), (0, "", ""))

        broken = self.copy_fixture("lint_valid_research")
        self.replace_in_file(broken / "wiki" / "sources" / "alpha-source.md", 'source_role: "primary"\n', "")
        broken_result = self.run_lint(broken, "--quiet")
        self.assertEqual((broken_result.returncode, broken_result.stdout, broken_result.stderr), (1, "", ""))

    def test_lint_summary_counts_violation_kinds(self) -> None:
        root = self.copy_fixture("lint_valid_research")
        self.replace_in_file(root / "wiki" / "sources" / "alpha-source.md", 'source_role: "primary"\n', "")

        result = self.run_lint(root, "--summary")

        self.assertEqual(result.returncode, 1)
        self.assertIn("1 source pages must include `…`", result.stderr)
        self.assertNotIn("alpha-source.md", result.stderr)

    def test_lint_output_is_deterministic(self) -> None:
        root = self.copy_fixture("lint_valid_research")
        self.replace_in_file(root / "wiki" / "sources" / "alpha-source.md", 'source_role: "primary"\n', "")

        first = self.run_lint(root)
        second = self.run_lint(root)

        self.assertEqual(first.stderr, second.stderr)

    def test_lint_changed_only_checks_only_git_changed_pages(self) -> None:
        root = self.copy_fixture("lint_valid_research")
        self.add_concept(root, "committed-broken", "Committed Broken")
        path = root / "wiki" / "concepts" / "committed-broken.md"
        self.replace_in_file(path, 'created_at: "2026-04-08"\n', "")
        self.add_index_entry(root, "Concepts", "- [[committed-broken]] - Broken on purpose.")
        git = ["git", "-c", "user.email=test@example.com", "-c", "user.name=test"]
        subprocess.run(["git", "init", "-q"], cwd=root, check=True)
        subprocess.run(["git", "add", "wiki", "raw"], cwd=root, check=True)
        subprocess.run([*git, "commit", "-qm", "init"], cwd=root, check=True)
        self.replace_in_file(root / "wiki" / "sources" / "alpha-source.md", 'source_role: "primary"\n', "")

        result = self.run_lint(root, "--changed-only")

        self.assertEqual(result.returncode, 1)
        self.assertIn("must include `source_role`", result.stderr)
        self.assertNotIn("wiki/concepts/committed-broken.md:", result.stderr)

    def init_git(self, root: Path) -> list[str]:
        git = ["git", "-c", "user.email=test@example.com", "-c", "user.name=test"]
        subprocess.run(["git", "init", "-q"], cwd=root, check=True)
        subprocess.run(["git", "add", "wiki", "raw"], cwd=root, check=True)
        subprocess.run([*git, "commit", "-qm", "init"], cwd=root, check=True)
        return git

    def test_lint_changed_only_reports_unchanged_page_linking_to_deleted_page(self) -> None:
        root = self.copy_fixture("lint_valid_research")
        self.init_git(root)
        (root / "wiki" / "concepts" / "key-rotation.md").unlink()
        self.replace_in_file(
            root / "wiki" / "index.md",
            "- [[key-rotation]] - Concept page for key rotation as a recurring mechanism and concern.\n",
            "",
        )

        result = self.run_lint(root, "--changed-only")

        self.assertEqual(result.returncode, 1)
        self.assertIn("wiki/entities/wireguard.md\n  - broken wikilink `[[key-rotation]]`", result.stderr)
        self.assertIn("`sources` references missing wiki page `[[key-rotation]]`", result.stderr)

    def test_lint_changed_only_reports_raw_hash_drift_of_unchanged_source_page(self) -> None:
        root = self.copy_fixture("lint_valid_research")
        self.init_git(root)
        raw_file = root / "raw" / "alpha.md"
        raw_file.write_text(raw_file.read_text(encoding="utf-8") + "Edited.\n", encoding="utf-8")

        result = self.run_lint(root, "--changed-only")

        self.assertEqual(result.returncode, 1)
        self.assertIn("`raw_sha256` does not match the SHA-256 of `raw/alpha.md`", result.stderr)

    def test_lint_fails_when_raw_sha256_does_not_match_raw_file(self) -> None:
        root = self.copy_fixture("lint_valid_research")
        raw_file = root / "raw" / "alpha.md"
        raw_file.write_text(raw_file.read_text(encoding="utf-8") + "Edited.\n", encoding="utf-8")

        result = self.run_lint(root)

        self.assertEqual(result.returncode, 1)
        self.assertIn(
            "wiki/sources/alpha-source.md\n  - `raw_sha256` does not match the SHA-256 of `raw/alpha.md`",
            result.stderr,
        )
        self.assertIn("scripts/refresh.py", result.stderr)

    def test_lint_valid_fixture_records_the_true_raw_hash(self) -> None:
        root = self.copy_fixture("lint_valid_research")
        expected = hashlib.sha256((root / "raw" / "alpha.md").read_bytes()).hexdigest()

        self.assertEqual(self.recorded_hash(root / "wiki" / "sources" / "alpha-source.md"), expected)

    def test_lint_skips_hash_comparison_when_raw_file_is_missing(self) -> None:
        root = self.copy_fixture("lint_valid_research")
        (root / "raw" / "alpha.md").unlink()

        result = self.run_lint(root)

        self.assertIn("`sources` references missing raw file `raw/alpha.md`", result.stderr)
        self.assertNotIn("does not match the SHA-256", result.stderr)

    def test_lint_accepts_page_with_utf8_byte_order_mark(self) -> None:
        root = self.copy_fixture("lint_valid_research")
        path = root / "wiki" / "concepts" / "key-rotation.md"
        path.write_bytes(b"\xef\xbb\xbf" + path.read_bytes())

        result = self.run_lint(root, "--format", "json")

        self.assertEqual(self.load_report(result)["violations"], [])

    def test_lint_reports_non_utf8_page_as_violation_not_traceback(self) -> None:
        root = self.copy_fixture("lint_valid_research")
        path = root / "wiki" / "concepts" / "key-rotation.md"
        path.write_bytes(path.read_bytes().replace(b"Key rotation tension.", b"Key rotation tension \xff."))

        result = self.run_lint(root)

        self.assertEqual(result.returncode, 1)
        self.assertIn("wiki/concepts/key-rotation.md\n  - page is not valid UTF-8", result.stderr)
        self.assertNotIn("Traceback", result.stderr)

    def test_lint_reports_non_utf8_index_as_violation_not_traceback(self) -> None:
        root = self.copy_fixture("lint_valid_research")
        index = root / "wiki" / "index.md"
        index.write_bytes(index.read_bytes() + b"\xff\n")

        result = self.run_lint(root)

        self.assertEqual(result.returncode, 1)
        self.assertIn("wiki/index.md\n  - page is not valid UTF-8", result.stderr)
        self.assertNotIn("Traceback", result.stderr)

    def test_lint_fails_when_sources_item_escapes_raw(self) -> None:
        root = self.copy_fixture("lint_valid_research")
        path = root / "wiki" / "concepts" / "key-rotation.md"
        self.replace_in_file(path, '  - "[[wireguard]]"\n', '  - "[[wireguard]]"\n  - "[[raw/../etc/passwd]]"\n')

        result = self.run_lint(root)

        self.assertEqual(result.returncode, 1)
        self.assertIn("`sources` item must point inside `raw/`: [[raw/../etc/passwd]]", result.stderr)

    def test_lint_reports_single_quoted_scalar_with_specific_message(self) -> None:
        root = self.copy_fixture("lint_valid_research")
        path = root / "wiki" / "concepts" / "key-rotation.md"
        self.replace_in_file(path, 'type: "concept"', "type: 'concept'")

        result = self.run_lint(root, "--format", "json", "--limit", "0")

        self.assertEqual(result.returncode, 1)
        violations = json.loads(result.stdout)["violations"]
        self.assertIn(
            "wiki/concepts/key-rotation.md: single-quoted scalar 'concept' is not supported; use double quotes",
            violations,
        )
        self.assertFalse(any("`type` must be one of" in item for item in violations), msg=violations)

    def test_lint_ignores_links_in_fence_that_contains_a_shorter_or_other_fence(self) -> None:
        root = self.copy_fixture("lint_valid_research")
        path = root / "wiki" / "concepts" / "key-rotation.md"
        blocks = (
            "````markdown\n```\n[[not-a-page]]\n```\n````\n\n"
            "```text\n~~~\n[[not-a-page-either]]\n~~~\n```\n\n"
            "```\ncode\n```\nAfter the fence [[still-checked]]."
        )
        self.replace_in_file(path, "Key rotation tension.", f"Key rotation tension.\n\n{blocks}")

        report = self.load_report_allowing_failure(self.run_lint(root, "--format", "json"))

        self.assertEqual(
            report["violations"], ["wiki/concepts/key-rotation.md: broken wikilink `[[still-checked]]`"]
        )

    def test_lint_accepts_en_and_em_dash_index_separators(self) -> None:
        root = self.copy_fixture("lint_valid_research")
        index = root / "wiki" / "index.md"
        self.replace_in_file(index, "- [[wireguard]] - Entity", "- [[wireguard]] \u2013 Entity")
        self.replace_in_file(index, "- [[key-rotation]] - Concept", "- [[key-rotation]] \u2014 Concept")

        report = self.load_report(self.run_lint(root, "--format", "json"))

        self.assertEqual(report["violations"], [])

    def test_check_raw_immutable_fails_on_modified_and_deleted_tracked_raw(self) -> None:
        root = self.copy_fixture("lint_valid_research")
        (root / "raw" / "other.md").write_text("Other raw text.\n", encoding="utf-8")
        self.init_git(root)
        (root / "raw" / "alpha.md").write_text("Rewritten.\n", encoding="utf-8")
        (root / "raw" / "other.md").unlink()

        result = self.run_lint(root, "--check-raw-immutable")

        self.assertEqual(result.returncode, 1)
        self.assertIn("raw/alpha.md\n  - tracked raw file was modified relative to HEAD", result.stderr)
        self.assertIn("raw/other.md\n  - tracked raw file was deleted relative to HEAD", result.stderr)

    def test_check_raw_immutable_counts_staged_changes(self) -> None:
        root = self.copy_fixture("lint_valid_research")
        self.init_git(root)
        (root / "raw" / "alpha.md").write_text("Rewritten.\n", encoding="utf-8")
        subprocess.run(["git", "add", "raw/alpha.md"], cwd=root, check=True)

        result = self.run_lint(root, "--check-raw-immutable")

        self.assertEqual(result.returncode, 1)
        self.assertIn("tracked raw file was modified relative to HEAD", result.stderr)

    def test_check_raw_immutable_allows_new_raw_files(self) -> None:
        root = self.copy_fixture("lint_valid_research")
        self.init_git(root)
        (root / "raw" / "untracked.md").write_text("New.\n", encoding="utf-8")
        (root / "raw" / "staged.md").write_text("New.\n", encoding="utf-8")
        subprocess.run(["git", "add", "raw/staged.md"], cwd=root, check=True)

        result = self.run_lint(root, "--check-raw-immutable", "--format", "json")

        self.assertEqual(self.load_report(result)["violations"], [])

    def test_check_raw_immutable_outside_git_prints_notice_and_skips(self) -> None:
        root = self.copy_fixture("lint_valid_research")
        env = dict(os.environ, GIT_CEILING_DIRECTORIES=str(root.parent))

        result = subprocess.run(
            [sys.executable, str(SCRIPT_PATH), "--root", str(root), "--check-raw-immutable"],
            capture_output=True,
            text=True,
            check=False,
            env=env,
        )

        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertIn("lint notice: --check-raw-immutable skipped", result.stderr)

    def test_check_raw_immutable_is_off_by_default(self) -> None:
        root = self.copy_fixture("lint_valid_research")
        self.init_git(root)
        (root / "raw" / "alpha.md").unlink()

        result = self.run_lint(root)

        self.assertNotIn("relative to HEAD", result.stderr)

    def test_lint_cache_is_written_under_dot_cache_and_invalidated_on_change(self) -> None:
        root = self.copy_fixture("lint_valid_research")
        self.assertEqual(self.run_lint(root).returncode, 0)
        self.assertTrue((root / ".cache" / "wiki-scripts.json").is_file())

        self.replace_in_file(root / "wiki" / "sources" / "alpha-source.md", 'source_role: "primary"\n', "")
        result = self.run_lint(root)

        self.assertEqual(result.returncode, 1)
        self.assertIn("must include `source_role`", result.stderr)

    def test_lint_no_cache_writes_no_cache_directory(self) -> None:
        root = self.copy_fixture("lint_valid_research")

        self.assertEqual(self.run_lint(root, "--no-cache").returncode, 0)

        self.assertFalse((root / ".cache").exists())

    def inject_violations(self, root: Path) -> None:
        source = root / "wiki" / "sources" / "alpha-source.md"
        self.replace_in_file(
            source,
            "[^1]: [[raw/alpha.md]], general discussion.",
            '[^1]: [[raw/alpha.md]], general discussion: "Alpha research source text"\n'
            '[^2]: [[raw/alpha.md]], "a sentence the raw file never had"',
        )
        self.replace_in_file(source, 'source_role: "primary"', 'source_role: "primarily"')
        concept = root / "wiki" / "concepts" / "key-rotation.md"
        self.replace_in_file(concept, "Key rotation tension.", "Key rotation tension. See [[gone-page]] and [[raw/nope.md]].")
        self.add_concept(root, "Bad_Slug", "Bad Slug")

    def test_warm_cache_report_matches_no_cache_report(self) -> None:
        root = self.copy_fixture("lint_valid_research")
        self.inject_violations(root)
        args = ("--format", "json", "--limit", "0")

        expected = self.load_report_allowing_failure(self.run_lint(root, "--no-cache", *args))
        cold = self.load_report_allowing_failure(self.run_lint(root, *args))
        warm = self.load_report_allowing_failure(self.run_lint(root, *args))
        with_reports = self.load_report_allowing_failure(self.run_lint(root, "--suggest", "--open-items", *args))
        expected_reports = self.load_report_allowing_failure(
            self.run_lint(root, "--no-cache", "--suggest", "--open-items", *args)
        )

        self.assertGreater(expected["violation_count"], 3)
        self.assertEqual(cold, expected)
        self.assertEqual(warm, expected)
        self.assertEqual(with_reports, expected_reports)

    def test_warm_cache_rechecks_quotes_and_hashes_when_only_the_raw_file_changes(self) -> None:
        root = self.copy_fixture("lint_valid_research")
        source = root / "wiki" / "sources" / "alpha-source.md"
        self.replace_in_file(
            source,
            "[^1]: [[raw/alpha.md]], general discussion.",
            '[^1]: [[raw/alpha.md]], general discussion: "Alpha research source text"',
        )
        self.replace_in_file(
            source,
            "35b43dbfbd97d25be7b3bc69b293aadc6021e0b59ef900018373972c61109afa",
            hashlib.sha256((root / "raw" / "alpha.md").read_bytes()).hexdigest(),
        )
        self.assertEqual(self.run_lint(root).returncode, 0, msg=self.run_lint(root, "--no-cache").stderr)

        (root / "raw" / "alpha.md").write_text("Entirely different raw text now.\n", encoding="utf-8")
        result = self.run_lint(root)

        self.assertEqual(result.returncode, 1)
        self.assertIn("quote not found in `raw/alpha.md`: Alpha research source text", result.stderr)
        self.assertIn("`raw_sha256` does not match the SHA-256 of `raw/alpha.md`", result.stderr)

    def test_changed_lint_rules_invalidate_cached_page_findings(self) -> None:
        root = self.copy_fixture("lint_valid_research")
        scripts = Path(tempfile.mkdtemp(prefix="lint-scripts-"))
        self.addCleanup(lambda: shutil.rmtree(scripts, ignore_errors=True))
        for name in ("lint.py", "wiki_schema.py"):
            shutil.copy(REPO_ROOT / "scripts" / name, scripts / name)
        self.replace_in_file(root / "wiki" / "concepts" / "key-rotation.md", "## Why it matters", "## Why it matters here")

        def lint_with(script_dir: Path, *args: str) -> dict[str, object]:
            result = subprocess.run(
                [sys.executable, str(script_dir / "lint.py"), "--root", str(root), "--format", "json", "--limit", "0", *args],
                capture_output=True,
                text=True,
                check=False,
                env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
            )
            return self.load_report_allowing_failure(result)

        lint_with(scripts)  # fills .cache/ with the current rule's message
        copied = scripts / "wiki_schema.py"
        copied.write_text(copied.read_text(encoding="utf-8").replace('"Why it matters"', '"Why it matters here"'), encoding="utf-8")

        warm = lint_with(scripts)

        self.assertEqual(warm, lint_with(scripts, "--no-cache"))
        self.assertFalse(any("level-2 headings" in item and "key-rotation" in item for item in warm["violations"]))

    def test_cache_keeps_page_findings_but_not_page_bodies(self) -> None:
        root = self.copy_fixture("lint_valid_research")

        self.assertEqual(self.run_lint(root).returncode, 0)

        cache_text = (root / ".cache" / "wiki-scripts.json").read_text(encoding="utf-8")
        self.assertIn("wiki/sources/alpha-source.md", cache_text)
        self.assertNotIn("Alpha evidence, including a direct note", cache_text)

    def test_unchanged_warm_run_does_not_rewrite_the_cache(self) -> None:
        root = self.copy_fixture("lint_valid_research")
        self.assertEqual(self.run_lint(root).returncode, 0)
        cache_path = root / ".cache" / "wiki-scripts.json"
        before = cache_path.stat()

        self.assertEqual(self.run_lint(root).returncode, 0)

        after = cache_path.stat()
        self.assertEqual((after.st_ino, after.st_mtime_ns), (before.st_ino, before.st_mtime_ns))

    def test_body_raw_link_through_symlink_out_of_raw_is_reported(self) -> None:
        root = self.copy_fixture("lint_valid_research")
        (root / "outside.md").write_text("outside\n", encoding="utf-8")
        try:
            os.symlink(root / "outside.md", root / "raw" / "escape.md")
        except (OSError, NotImplementedError):
            self.skipTest("symlinks are not available")
        path = root / "wiki" / "concepts" / "key-rotation.md"
        self.replace_in_file(path, "Key rotation tension.", "Key rotation tension. See [[raw/escape.md]].")

        for args in (("--no-cache",), (), ()):
            result = self.run_lint(root, *args)
            self.assertEqual(result.returncode, 1)
            self.assertIn("raw link `[[raw/escape.md]]` must point inside `raw/`", result.stderr)

    def test_body_raw_link_spelled_differently_follows_the_file_system(self) -> None:
        root = self.copy_fixture("lint_valid_research")
        path = root / "wiki" / "concepts" / "key-rotation.md"
        self.replace_in_file(
            path, "Key rotation tension.", "Key rotation tension. See [[raw/ALPHA.md]] and [[raw/./alpha.md]]."
        )

        result = self.run_lint(root)

        # Only the case-changed spelling can be missing, and only on a case-sensitive file system.
        missing = "raw link `[[raw/ALPHA.md]]` points to a missing file"
        if (root / "raw" / "ALPHA.md").is_file():
            self.assertNotIn(missing, result.stderr)
        else:
            self.assertIn(missing, result.stderr)
        self.assertNotIn("[[raw/./alpha.md]]", result.stderr)

    def test_lint_import_has_no_side_effects(self) -> None:
        code = (
            "import sys; sys.path.insert(0, sys.argv[1]); "
            "import lint, refresh, wiki_schema"
        )
        result = subprocess.run(
            [sys.executable, "-c", code, str(REPO_ROOT / "scripts")],
            capture_output=True,
            text=True,
            check=False,
        )

        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertEqual(result.stdout, "")


class LintModuleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        original_path = list(sys.path)
        cls.addClassCleanup(lambda: sys.path.__setitem__(slice(None), original_path))
        sys.path.insert(0, str(REPO_ROOT / "scripts"))
        import lint

        cls.lint = lint

    def copy_valid_fixture(self) -> Path:
        temp_dir = Path(tempfile.mkdtemp(prefix="lint-module-"))
        self.addCleanup(lambda: shutil.rmtree(temp_dir, ignore_errors=True))
        shutil.copytree(FIXTURES_ROOT / "lint_valid_research", temp_dir, dirs_exist_ok=True)
        return temp_dir

    def test_headings_validation_helpers_run_once_per_page(self) -> None:
        # perf items 47/48: find_section_ranges and validate_related_pages must
        # be computed once per page, not recomputed per check.
        root = self.copy_valid_fixture()
        with (
            mock.patch.object(self.lint, "find_section_ranges", wraps=self.lint.find_section_ranges) as ranges_spy,
            mock.patch.object(self.lint, "validate_related_pages", wraps=self.lint.validate_related_pages) as related_spy,
        ):
            report = self.lint.run(root, use_cache=False)

        self.assertEqual(report["violations"], [])
        self.assertEqual(ranges_spy.call_count, report["page_count"])
        self.assertEqual(related_spy.call_count, report["page_count"])

    def test_find_section_ranges_is_linear_and_bounds_each_level_two_section(self) -> None:
        lines = ["lead", "## A", "x", "### sub", "y", "## B", "z", "", ""]
        headings = [(2, "A", 2), (3, "sub", 4), (2, "B", 6)]

        ranges = self.lint.find_section_ranges(lines, headings)

        self.assertEqual(ranges, {"A": (2, 6), "B": (6, len(lines) + 1)})

    def test_learning_path_findings_warn_when_missing_on_large_wiki(self) -> None:
        errors, warnings = self.lint.learning_path_findings("# Index\n\n## Sources\n", {"a"}, page_count=12)

        self.assertEqual(errors, [])
        self.assertEqual(len(warnings), 1)
        self.assertIn("no `## Learning paths` section", warnings[0])

    def test_learning_path_findings_silent_on_small_wiki(self) -> None:
        errors, warnings = self.lint.learning_path_findings("# Index\n", {"a"}, page_count=4)

        self.assertEqual((errors, warnings), ([], []))

    def test_normalize_title_strips_case_punctuation_and_spaces(self) -> None:
        self.assertEqual(self.lint.normalize_title("Wire-Guard!"), self.lint.normalize_title("WIRE GUARD"))

    def test_stale_source_warning_is_off_without_a_limit(self) -> None:
        from datetime import date

        warnings = self.lint.stale_source_findings(
            [("a.md", "2010-01-01")], today=date(2026, 10, 22), max_age_years=None
        )

        self.assertEqual(warnings, [])

    def test_stale_source_warning_flags_sources_older_than_limit(self) -> None:
        from datetime import date

        warnings = self.lint.stale_source_findings(
            [("old.md", "2020-01-01"), ("new.md", "2026-01-01"), ("none.md", None)],
            today=date(2026, 10, 22),
            max_age_years=3,
        )

        self.assertEqual(len(warnings), 1)
        self.assertIn("old.md", warnings[0])
        self.assertIn("older than 3 year(s)", warnings[0])


if __name__ == "__main__":
    unittest.main()
