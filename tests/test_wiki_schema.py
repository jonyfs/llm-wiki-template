from __future__ import annotations

import os
import ast
import inspect
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock


REPO_ROOT = Path(__file__).resolve().parents[1]
FIXTURES_ROOT = REPO_ROOT / "tests" / "fixtures"
sys.path.insert(0, str(REPO_ROOT / "scripts"))

import wiki_schema  # noqa: E402
from wiki_schema import MarkdownPage, WikiSchemaError  # noqa: E402


ROUND_TRIP_TEXT = """---
title: "Coordenação de Ação — café \\"quoted\\" back\\\\slash"
type: "source"
source_role: "primary"
source_format: "paper"
authors:
  - "Ação Autora"
published_at: 2026-04-08
canonical_url: "https://example.com/alpha"
sources:
  - "[[raw/alpha.md]]"
raw_sha256: "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"
created_at: "2026-04-08"
updated_at: "2026-04-08"
---

Lead text for the round-trip page.

## Summary
Summary text.
"""


def page_from_text(text: str, label: str = "wiki/sources/round-trip.md") -> MarkdownPage:
    frontmatter, raw, body = wiki_schema.parse_frontmatter_with_raw(text, label)
    return MarkdownPage(
        path=Path(label),
        rel_path=label,
        slug="round-trip",
        page_type=str(frontmatter.get("type", "")),
        frontmatter=frontmatter,
        body=body,
        raw_frontmatter=raw,
    )


class ParseScalarTests(unittest.TestCase):
    def test_non_ascii_value_survives_quote_and_parse(self) -> None:
        value = "Coordenação de Ação — café"

        parsed = wiki_schema.parse_scalar(wiki_schema.quote_scalar(value))

        self.assertEqual(parsed, value)

    def test_only_backslash_and_quote_escapes_are_unescaped(self) -> None:
        self.assertEqual(wiki_schema.parse_scalar(r'"a \"b\" c\\d"'), 'a "b" c\\d')
        self.assertEqual(wiki_schema.parse_scalar(r'"tab\tx"'), r"tab\tx")

    def test_unescaped_quote_inside_quoted_scalar_is_rejected(self) -> None:
        with self.assertRaisesRegex(WikiSchemaError, "unescaped"):
            wiki_schema.parse_scalar('"a "b" c"')


class RoundTripTests(unittest.TestCase):
    def test_round_trip_is_byte_equal_for_representative_frontmatter(self) -> None:
        page = page_from_text(ROUND_TRIP_TEXT)

        self.assertEqual(wiki_schema.serialize_page(page), ROUND_TRIP_TEXT)

    def test_round_trip_keeps_original_key_order_and_unquoted_values(self) -> None:
        text = (
            "---\n"
            "updated_at: 2026-04-08\n"
            "created_at: 2026-04-08\n"
            "title: \"Odd Order\"\n"
            "type: \"concept\"\n"
            "sources:\n"
            "  - \"[[wireguard]]\"\n"
            "---\n\n"
            "Lead.\n"
        )
        page = page_from_text(text, label="wiki/concepts/odd-order.md")

        self.assertEqual(wiki_schema.serialize_page(page), text)

    def test_set_raw_sha256_inserts_key_before_created_at(self) -> None:
        text = ROUND_TRIP_TEXT.replace(
            'raw_sha256: "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"\n', ""
        )
        page = page_from_text(text)

        wiki_schema.set_raw_sha256(page, "f" * 64)
        rendered = wiki_schema.serialize_page(page)

        self.assertLess(rendered.index("raw_sha256:"), rendered.index("created_at:"))
        self.assertIn(f'raw_sha256: "{"f" * 64}"', rendered)

    def test_duplicate_frontmatter_key_is_rejected(self) -> None:
        text = '---\ntitle: "A"\ntitle: "B"\ntype: "concept"\n---\n\nLead.\n'

        with self.assertRaisesRegex(WikiSchemaError, "duplicate frontmatter key `title`"):
            wiki_schema.parse_frontmatter_with_raw(text, "wiki/concepts/dup.md")

    def test_parse_errors_use_relative_label_not_absolute_path(self) -> None:
        with self.assertRaisesRegex(WikiSchemaError, "^wiki/concepts/x.md: missing YAML frontmatter"):
            wiki_schema.parse_frontmatter_with_raw("no frontmatter\n", "wiki/concepts/x.md")


class RawTargetContainmentTests(unittest.TestCase):
    def test_raw_target_rejects_path_escaping_raw_directory(self) -> None:
        self.assertIsNone(wiki_schema.raw_target("[[raw/../../../../etc/hosts]]"))
        self.assertIsNone(wiki_schema.raw_target("[[raw/../wiki/index.md]]"))

    def test_raw_target_accepts_nested_file_inside_raw(self) -> None:
        self.assertEqual(wiki_schema.raw_target("[[raw/assets/a.png]]"), "raw/assets/a.png")


class CanonicalUrlNormalizationTests(unittest.TestCase):
    def test_utm_parameters_are_stripped_and_other_parameters_kept(self) -> None:
        url = "https://example.com/a?id=7&utm_source=news&UTM_medium=x&page=2&utm_campaign=y"
        self.assertEqual(wiki_schema.normalize_canonical_url(url), "https://example.com/a?id=7&page=2")

    def test_url_without_remaining_query_drops_question_mark(self) -> None:
        url = "https://example.com/a?utm_source=news"
        self.assertEqual(wiki_schema.normalize_canonical_url(url), "https://example.com/a")

    def test_url_without_tracking_parameters_is_unchanged(self) -> None:
        url = "https://example.com/a?id=7#top"
        self.assertEqual(wiki_schema.normalize_canonical_url(url), url)

    def test_empty_query_parts_are_not_treated_as_tracking(self) -> None:
        url = "https://example.com/a?x=1&"
        self.assertEqual(wiki_schema.normalize_canonical_url(url), url)


class ValidationHelperTests(unittest.TestCase):
    def test_date_problem_distinguishes_format_from_calendar_validity(self) -> None:
        self.assertIsNone(wiki_schema.date_problem("2026-02-28"))
        self.assertIn("YYYY-MM-DD", wiki_schema.date_problem("2026-4-8"))
        self.assertIn("real calendar date", wiki_schema.date_problem("2026-02-30"))

    def test_canonical_url_problem_rejects_credentials_and_missing_host(self) -> None:
        self.assertIsNone(wiki_schema.canonical_url_problem("https://example.com/alpha"))
        self.assertIn("credentials", wiki_schema.canonical_url_problem("https://user:pw@example.com/a"))
        self.assertIn("host", wiki_schema.canonical_url_problem("https://:80/a"))
        self.assertIn("absolute", wiki_schema.canonical_url_problem("example.com/a"))

    def test_find_dependency_cycle_reports_cycle_and_ignores_self_loops(self) -> None:
        cycle = wiki_schema.find_dependency_cycle({"a": {"b"}, "b": {"a"}, "c": set()})
        self.assertIsNotNone(cycle)
        self.assertEqual(set(cycle), {"a", "b"})

        self.assertIsNone(wiki_schema.find_dependency_cycle({"a": {"b"}, "b": set()}))
        self.assertIsNone(wiki_schema.find_dependency_cycle({"a": {"a"}}))

    def test_build_slug_map_reports_duplicates_without_raising_when_collecting(self) -> None:
        first = page_from_text(ROUND_TRIP_TEXT, label="wiki/sources/dup.md")
        first.slug = "dup"
        second = page_from_text(ROUND_TRIP_TEXT, label="wiki/concepts/dup.md")
        second.slug = "dup"
        errors: list[str] = []

        slug_map = wiki_schema.build_slug_map([first, second], errors)

        self.assertEqual(set(slug_map), {"dup"})
        self.assertEqual(len(errors), 1)
        self.assertIn("duplicate slug `dup`", errors[0])
        with self.assertRaisesRegex(WikiSchemaError, "duplicate slug"):
            wiki_schema.build_slug_map([first, second])


class PageLoadingTests(unittest.TestCase):
    @unittest.skipIf(sys.version_info < (3, 10), "dataclass slots need Python 3.10")
    def test_pages_are_slotted_dataclasses(self) -> None:
        page = page_from_text(ROUND_TRIP_TEXT)

        self.assertFalse(hasattr(page, "__dict__"))
        with self.assertRaises(AttributeError):
            page.unexpected_attribute = 1  # type: ignore[attr-defined]

    def test_discover_pages_parses_each_page_once(self) -> None:
        root = FIXTURES_ROOT / "lint_valid_research"
        original = wiki_schema.parse_frontmatter_with_raw

        with mock.patch.object(wiki_schema, "parse_frontmatter_with_raw", wraps=original) as spy:
            pages = wiki_schema.discover_pages(root)

        self.assertEqual(len(pages), 4)
        self.assertEqual(spy.call_count, 4)

    def test_iter_page_slugs_is_lazy_generator(self) -> None:
        result = wiki_schema.iter_page_slugs(FIXTURES_ROOT / "lint_valid_research")

        self.assertTrue(inspect.isgenerator(result))
        self.assertIn("wireguard", set(result))

    def test_iter_page_paths_is_single_scandir_pass_filtered_and_sorted(self) -> None:
        temp_dir = Path(tempfile.mkdtemp(prefix="walk-"))
        self.addCleanup(lambda: shutil.rmtree(temp_dir, ignore_errors=True))
        for directory in wiki_schema.CONTENT_DIRS:
            (temp_dir / "wiki" / directory).mkdir(parents=True)
        sources = temp_dir / "wiki" / "sources"
        (sources / "b.md").write_text("---\n---\n", encoding="utf-8")
        (sources / "a.md").write_text("---\n---\n", encoding="utf-8")
        (sources / ".hidden.md").write_text("---\n---\n", encoding="utf-8")
        (sources / "notes.txt").write_text("text\n", encoding="utf-8")
        (sources / "nested").mkdir()
        (sources / "nested" / "c.md").write_text("---\n---\n", encoding="utf-8")

        paths = wiki_schema.iter_page_paths(temp_dir)
        self.assertTrue(inspect.isgenerator(paths))
        rel_paths = [path.relative_to(temp_dir).as_posix() for path in paths]

        self.assertEqual(rel_paths, ["wiki/sources/a.md", "wiki/sources/b.md", "wiki/sources/nested/c.md"])

    @unittest.skipIf(sys.version_info < (3, 10), "dataclass slots need Python 3.10")
    def test_heading_is_slotted_dataclass(self) -> None:
        heading = wiki_schema.Heading(level=2, title="Summary", line_no=1)

        self.assertFalse(hasattr(heading, "__dict__"))
        with self.assertRaises(AttributeError):
            heading.unexpected_attribute = 1  # type: ignore[attr-defined]


class PythonCompatibilityTests(unittest.TestCase):
    def test_owned_scripts_parse_with_python_39_grammar(self) -> None:
        for name in ("wiki_schema.py", "lint.py", "refresh.py"):
            source = (REPO_ROOT / "scripts" / name).read_text(encoding="utf-8")
            with self.subTest(script=name):
                ast.parse(source, filename=name, feature_version=(3, 9))

    def test_dataclass_options_request_slots_only_where_supported(self) -> None:
        expected = {"slots": True} if sys.version_info >= (3, 10) else {}

        self.assertEqual(wiki_schema._DATACLASS_OPTIONS, expected)


class EncodingTests(unittest.TestCase):
    def make_page(self, data: bytes) -> tuple[Path, Path]:
        temp_dir = Path(tempfile.mkdtemp(prefix="encoding-"))
        self.addCleanup(lambda: shutil.rmtree(temp_dir, ignore_errors=True))
        (temp_dir / "wiki" / "concepts").mkdir(parents=True)
        path = temp_dir / "wiki" / "concepts" / "bom.md"
        path.write_bytes(data)
        return temp_dir, path

    def test_byte_order_mark_is_ignored_when_loading_a_page(self) -> None:
        root, path = self.make_page(b"\xef\xbb\xbf" + ROUND_TRIP_TEXT.encode("utf-8"))

        page = wiki_schema.load_page(path, root)

        self.assertEqual(page.page_type, "source")
        self.assertFalse(page.source_text.startswith("\ufeff"))

    def test_non_utf8_page_is_a_schema_error_and_collected_by_discover_pages(self) -> None:
        root, path = self.make_page(b'---\ntitle: "caf\xe9"\n---\n')

        with self.assertRaisesRegex(WikiSchemaError, "^wiki/concepts/bom.md: page is not valid UTF-8$"):
            wiki_schema.load_page(path, root)
        errors: list[str] = []
        self.assertEqual(wiki_schema.discover_pages(root, errors=errors), [])
        self.assertEqual(errors, ["wiki/concepts/bom.md: page is not valid UTF-8"])


class SingleQuotedScalarTests(unittest.TestCase):
    def test_single_quoted_scalar_is_parsed(self) -> None:
        self.assertEqual(wiki_schema.parse_scalar("'entity'"), "entity")

    def test_doubled_quote_inside_single_quoted_scalar_is_one_apostrophe(self) -> None:
        self.assertEqual(wiki_schema.parse_scalar("'Ada''s notes'"), "Ada's notes")

    def test_single_quoted_list_item_is_parsed(self) -> None:
        text = "---\ntitle: \"A\"\nsources:\n  - '[[raw/a.md]]'\n---\n"

        parsed = wiki_schema.parse_frontmatter_with_raw(text, "wiki/concepts/a.md")

        self.assertIn("[[raw/a.md]]", repr(parsed))

    def test_apostrophes_inside_unquoted_values_are_kept(self) -> None:
        self.assertEqual(wiki_schema.parse_scalar("Ada's notes"), "Ada's notes")


class FenceTests(unittest.TestCase):
    def visible(self, body: str) -> list[str]:
        return [line for _, line in wiki_schema.iter_body_lines(body)]

    def test_tilde_line_does_not_close_backtick_fence(self) -> None:
        body = "a\n```\n~~~\nhidden\n```\nb\n"

        self.assertEqual(self.visible(body), ["a", "b"])

    def test_shorter_backtick_run_does_not_close_longer_fence(self) -> None:
        body = "a\n````md\n```\nhidden\n```\n````\nb\n"

        self.assertEqual(self.visible(body), ["a", "b"])

    def test_longer_closing_run_closes_fence(self) -> None:
        self.assertEqual(self.visible("~~~\nhidden\n~~~~~\nb\n"), ["b"])

    def test_run_followed_by_text_does_not_close_fence(self) -> None:
        self.assertEqual(self.visible("```\n```python\nhidden\n```\nb\n"), ["b"])

    def test_inline_code_with_backticks_on_one_line_is_not_a_fence(self) -> None:
        self.assertEqual(self.visible("```code``` [[x]]\nb\n"), ["```code``` [[x]]", "b"])

    def test_headings_inside_fences_are_ignored(self) -> None:
        headings = wiki_schema.parse_headings("## A\n````\n```\n## Hidden\n````\n## B\n")

        self.assertEqual([heading.title for heading in headings], ["A", "B"])


class IndexEntryPatternTests(unittest.TestCase):
    def test_hyphen_en_dash_and_em_dash_separators_are_accepted(self) -> None:
        for separator in ("-", "\u2013", "\u2014"):
            with self.subTest(separator=separator):
                match = wiki_schema.INDEX_ENTRY_RE.match(f"- [[slug]] {separator} One-line summary.")
                self.assertIsNotNone(match)
                self.assertEqual(match.groups(), ("slug", "One-line summary."))

    def test_alias_links_and_missing_spaces_are_accepted(self) -> None:
        match = wiki_schema.INDEX_ENTRY_RE.match("- [[slug|Two Words]]\u2014summary")

        self.assertEqual(match.groups(), ("slug|Two Words", "summary"))

    def test_entry_without_summary_yields_blank_summary(self) -> None:
        # Lint then reports "index entry must include a one-line summary" for it.
        match = wiki_schema.INDEX_ENTRY_RE.match("- [[slug]] - ")

        self.assertEqual(match.group(2).strip(), "")

    def test_line_without_separator_does_not_match(self) -> None:
        self.assertIsNone(wiki_schema.INDEX_ENTRY_RE.match("- [[slug]] summary"))


class RawEscapeTests(unittest.TestCase):
    def test_escapes_raw_flags_only_traversing_raw_links(self) -> None:
        self.assertTrue(wiki_schema.escapes_raw("[[raw/../etc/passwd]]"))
        self.assertFalse(wiki_schema.escapes_raw("[[raw/a.md]]"))
        self.assertFalse(wiki_schema.escapes_raw("[[some-page]]"))

    def test_refresh_validation_rejects_sources_that_escape_raw(self) -> None:
        page = page_from_text(
            "---\ntitle: \"C\"\ntype: \"concept\"\nsources:\n  - \"[[raw/../etc/passwd]]\"\n---\n\nLead.\n",
            label="wiki/concepts/c.md",
        )

        with self.assertRaisesRegex(WikiSchemaError, "must point inside `raw/`"):
            wiki_schema.validate_refresh_pages([page], Path("."))


class AtomicWriteTests(unittest.TestCase):
    def test_atomic_write_replaces_content_and_keeps_mode(self) -> None:
        temp_dir = Path(tempfile.mkdtemp(prefix="atomic-"))
        self.addCleanup(lambda: shutil.rmtree(temp_dir, ignore_errors=True))
        target = temp_dir / "page.md"
        target.write_text("old\n", encoding="utf-8")
        target.chmod(0o644)

        wiki_schema.atomic_write_text(target, "new text é\n")

        self.assertEqual(target.read_text(encoding="utf-8"), "new text é\n")
        if os.name != "nt":  # Windows has no POSIX permission bits
            self.assertEqual(target.stat().st_mode & 0o777, 0o644)
        self.assertEqual(sorted(p.name for p in temp_dir.iterdir()), ["page.md"])


class ScriptCacheTests(unittest.TestCase):
    def make_root(self) -> Path:
        temp_dir = Path(tempfile.mkdtemp(prefix="cache-"))
        self.addCleanup(lambda: shutil.rmtree(temp_dir, ignore_errors=True))
        return temp_dir

    def test_digest_cache_is_saved_under_dot_cache(self) -> None:
        root = self.make_root()
        (root / "raw").mkdir()
        (root / "raw" / "a.md").write_text("alpha\n", encoding="utf-8")

        cache = wiki_schema.ScriptCache(root)
        digest = cache.digest(root / "raw" / "a.md", "raw/a.md")
        cache.save()

        saved = json.loads((root / ".cache" / "wiki-scripts.json").read_text(encoding="utf-8"))
        self.assertEqual(saved["digests"]["raw/a.md"]["sha256"], digest)

    def test_digest_is_recomputed_when_file_changes(self) -> None:
        root = self.make_root()
        (root / "raw").mkdir()
        raw_file = root / "raw" / "a.md"
        raw_file.write_text("alpha\n", encoding="utf-8")
        first = wiki_schema.ScriptCache(root)
        first_digest = first.digest(raw_file, "raw/a.md")
        first.save()

        raw_file.write_text("alpha, now longer\n", encoding="utf-8")
        second = wiki_schema.ScriptCache(root)

        self.assertNotEqual(second.digest(raw_file, "raw/a.md"), first_digest)
        self.assertEqual(second.digest(raw_file, "raw/a.md"), wiki_schema.sha256_file(raw_file))

    def test_disabled_cache_writes_nothing(self) -> None:
        root = self.make_root()
        (root / "raw").mkdir()
        raw_file = root / "raw" / "a.md"
        raw_file.write_text("alpha\n", encoding="utf-8")

        cache = wiki_schema.ScriptCache(root, enabled=False)
        cache.digest(raw_file, "raw/a.md")
        cache.save()

        self.assertFalse((root / ".cache").exists())

    def write_round_trip_page(self, root: Path) -> Path:
        path = root / "wiki" / "sources" / "round-trip.md"
        path.parent.mkdir(parents=True)
        path.write_text(ROUND_TRIP_TEXT, encoding="utf-8")
        return path

    def test_page_metadata_round_trips_with_key_order_and_original_quoting(self) -> None:
        root = self.make_root()
        path = self.write_round_trip_page(root)
        first = wiki_schema.ScriptCache(root)
        fresh = wiki_schema.load_page(path, root, first, need_body=False)
        first.save()

        cached = wiki_schema.load_page(path, root, wiki_schema.ScriptCache(root), need_body=False)

        self.assertIsNotNone(fresh.source_text)
        self.assertEqual(list(cached.frontmatter.items()), list(fresh.frontmatter.items()))
        self.assertEqual(cached.raw_frontmatter, fresh.raw_frontmatter)
        self.assertEqual(cached.raw_frontmatter["published_at"], "2026-04-08")  # unquoted in the file
        self.assertEqual((cached.body, cached.source_text), ("", None))
        cached.body = fresh.body
        self.assertEqual(wiki_schema.serialize_page(cached), ROUND_TRIP_TEXT)

    def test_default_load_page_always_returns_the_body(self) -> None:
        root = self.make_root()
        path = self.write_round_trip_page(root)
        first = wiki_schema.ScriptCache(root)
        wiki_schema.load_page(path, root, first)
        first.save()

        page = wiki_schema.load_page(path, root, wiki_schema.ScriptCache(root))

        self.assertIn("Lead text for the round-trip page.", page.body)
        self.assertNotIn("Lead text", (root / ".cache" / "wiki-scripts.json").read_text(encoding="utf-8"))

    def test_changed_page_misses_the_cache_and_drops_extras(self) -> None:
        root = self.make_root()
        path = self.write_round_trip_page(root)
        first = wiki_schema.ScriptCache(root)
        wiki_schema.load_page(path, root, first, need_body=False)
        first.put_extra("wiki/sources/round-trip.md", "lint", {"links": []})
        first.save()
        second = wiki_schema.ScriptCache(root)
        wiki_schema.load_page(path, root, second, need_body=False)
        self.assertEqual(second.get_extra("wiki/sources/round-trip.md", "lint"), {"links": []})

        path.write_text(ROUND_TRIP_TEXT + "\nMore text.\n", encoding="utf-8")
        third = wiki_schema.ScriptCache(root)
        page = wiki_schema.load_page(path, root, third, need_body=False)

        self.assertIn("More text.", page.body)
        self.assertIsNone(third.get_extra("wiki/sources/round-trip.md", "lint"))

    def test_cache_from_an_older_version_is_ignored(self) -> None:
        root = self.make_root()
        path = self.write_round_trip_page(root)
        (root / ".cache").mkdir()
        stat = path.stat()
        (root / ".cache" / "wiki-scripts.json").write_text(
            json.dumps(
                {
                    "version": 1,
                    "digests": {},
                    "pages": {
                        "wiki/sources/round-trip.md": {
                            "mtime_ns": stat.st_mtime_ns,
                            "size": stat.st_size,
                            "frontmatter": {"title": "Stale"},
                            "raw": {"title": '"Stale"'},
                            "body": "stale body",
                        }
                    },
                }
            ),
            encoding="utf-8",
        )

        page = wiki_schema.load_page(path, root, wiki_schema.ScriptCache(root), need_body=False)

        self.assertNotEqual(page.frontmatter["title"], "Stale")
        self.assertIn("Lead text", page.body)


class FastPathHelperTests(unittest.TestCase):
    def make_root(self) -> Path:
        temp_dir = Path(tempfile.mkdtemp(prefix="fastpath-"))
        self.addCleanup(lambda: shutil.rmtree(temp_dir, ignore_errors=True))
        return temp_dir

    def test_relative_posix_matches_relative_to(self) -> None:
        root = self.make_root()
        cases = [
            (root, root / "wiki" / "sources" / "a.md"),
            (root, root / "wiki" / "sources" / "subject" / "a.md"),
            (Path("."), Path("wiki") / "concepts" / "b.md"),
            (Path("repo"), Path("repo") / "raw" / "x.md"),
            (Path(root.anchor), root / "wiki" / "c.md"),
        ]
        for base, path in cases:
            self.assertEqual(wiki_schema.relative_posix(path, base), path.relative_to(base).as_posix(), msg=str(path))
        with self.assertRaises(ValueError):
            wiki_schema.relative_posix(Path("elsewhere") / "a.md", root)
        with self.assertRaises(ValueError):
            wiki_schema.relative_posix(Path(str(root) + "-sibling") / "a.md", root)

    def test_known_raw_files_lists_regular_files_without_following_symlinks(self) -> None:
        root = self.make_root()
        self.assertEqual(wiki_schema.known_raw_files(root), frozenset())
        (root / "raw" / "sub" / "deeper").mkdir(parents=True)
        (root / "raw" / "a.md").write_text("a\n", encoding="utf-8")
        (root / "raw" / ".hidden.md").write_text("h\n", encoding="utf-8")
        (root / "raw" / "sub" / "deeper" / "b.pdf").write_bytes(b"%PDF")
        expected = {"raw/a.md", "raw/.hidden.md", "raw/sub/deeper/b.pdf"}
        try:
            (root / "raw" / "link.md").symlink_to(root / "raw" / "a.md")
            (root / "raw" / "linkdir").symlink_to(root / "raw" / "sub", target_is_directory=True)
        except (OSError, NotImplementedError):
            pass

        self.assertEqual(wiki_schema.known_raw_files(root), frozenset(expected))

    def test_iter_page_files_matches_iter_page_paths(self) -> None:
        root = self.make_root()
        for rel in ("wiki/sources/a.md", "wiki/sources/subject/b.md", "wiki/concepts/c.md", "wiki/concepts/.d.md"):
            (root / rel).parent.mkdir(parents=True, exist_ok=True)
            (root / rel).write_text("x\n", encoding="utf-8")
        (root / "wiki" / "concepts" / "notes.txt").write_text("x\n", encoding="utf-8")

        paths = list(wiki_schema.iter_page_paths(root))
        files = list(wiki_schema.iter_page_files(root))

        self.assertEqual([path.relative_to(root).as_posix() for path in paths], [rel for _, rel in files])
        self.assertEqual([Path(path) for path, _ in files], paths)
        self.assertEqual([rel for _, rel in files], ["wiki/sources/a.md", "wiki/sources/subject/b.md", "wiki/concepts/c.md"])


if __name__ == "__main__":
    unittest.main()
