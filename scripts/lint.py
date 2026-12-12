#!/usr/bin/env python3
"""Lint wiki structure and page schema.

Besides the schema checks, lint verifies verbatim quotes against raw files (error level):

- A footnote definition whose first item is a `[[raw/...]]` link, for example
  `[^1]: [[raw/paper.md]], section 2: "the exact words from the source"`, has each double-quoted
  string (straight "..." or curly “...”) of at least 12 characters checked against that raw file.
- A `## Claims ledger` line, `- C<n>: <claim> [[raw/...]]`, has quoted strings in its claim text
  checked against its raw file the same way.
- Both sides are normalized first: curly quotes and apostrophes become straight ones, every
  whitespace run (line breaks included) becomes one space, and the ends are trimmed. Matching is
  otherwise exact and case-sensitive. Trailing `, ; : . ! ?` inside a quote are ignored.
- A quote with an ellipsis (`...`, `…`, `[...]` or `[…]`) is checked piece by piece: every piece of at
  least 12 characters must occur in the raw file, in order. Shorter pieces are not checked.
- Only the definition line is read, not indented continuation lines. Text inside backticks is ignored.
- Only text raw files are checked (.md, .txt, .html, .csv, .json and similar, decoded as UTF-8). PDFs,
  images, other binary files and files that do not decode are skipped silently.
- A miss is reported as: quote not found in `raw/x.md`: <first 60 characters of the quote>

`--suggest` and `--open-items` add advisory report sections and never change the exit status.
"""
from __future__ import annotations

import argparse
import difflib
import hashlib
import json
import re
import subprocess
import sys
from collections import Counter, defaultdict
from datetime import date, timedelta
from pathlib import Path

from wiki_schema import (
    CLAIM_LED_EVIDENCE_RE,
    CONTENT_DIRS,
    FOOTNOTE_DEF_RE,
    HEADING_RE,
    INDEX_ENTRY_RE,
    PAGE_HEADINGS,
    PAGE_TYPE_DIRS,
    RAW_SHA256_RE,
    REQUIRED_FRONTMATTER_KEYS,
    REQUIRED_WIKI_FILES,
    SOURCE_FORMAT_VALUES,
    SOURCE_ROLE_VALUES,
    SYNTHESIS_EVIDENCE_SUBHEADINGS,
    WIKILINK_ANY_RE,
    BodyLink,
    ScriptCache,
    WikiSchemaError,
    build_slug_map,
    canonical_url_problem,
    date_problem,
    normalize_canonical_url,
    discover_pages,
    ensure_list,
    escapes_raw,
    find_dependency_cycle,
    first_nonempty_body_line,
    iter_body_lines,
    iter_body_links,
    known_raw_files,
    link_target,
    load_page,
    parse_headings,
    read_page_text,
    raw_target,
    relative_posix,
    sha256_file,
    split_wikilink,
    wiki_target,
)


KEBAB_CASE_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
HTTP_STATUS_RE = re.compile(r"[0-9]{3}")
INDEX_SECTIONS = {
    "Sources": "source",
    "Entities": "entity",
    "Concepts": "concept",
    "Syntheses": "synthesis",
}
LOG_HEADING_RE = re.compile(r"^## \[(\d{4}-\d{2}-\d{2})\] ([a-z][a-z-]*) \| (\S.*?)\s*$")
RELATED_LINK_RE = re.compile(r"\[\[([^\]]+)\]\]")
CLAIM_LINE_RE = re.compile(r"^- (C[1-9][0-9]*): (\S(?:.*\S)?) \[\[(raw/[^\]|#]+)\]\]$")
CLAIMS_LEDGER_HEADING = "Claims ledger"
H1_RE = re.compile(r"^#\s+(.+?)\s*$")
NON_WORD_RE = re.compile(r"[\W_]+")
BACKTICK_SPAN_RE = re.compile(r"`[^`]*`")
BRACKET_LINK_RE = re.compile(r"\[\[[^\]]*\]\]")
DIGITS_RE = re.compile(r"\d+")
SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+")
LIST_MARKER_RE = re.compile(r"^\s*(?:[-*+]|\d+\.)\s+")
LEARNING_PATHS_HEADING = "Learning paths"
LEARNING_PATH_MIN_PAGES = 10
MAX_SENTENCE_WORDS = 60
SLUG_DRIFT_MIN_SIMILARITY = 0.5
DEFAULT_LIMIT = 50
INDEX_PATH = "wiki/index.md"

# Verbatim quote check (see the module docstring).
QUOTE_MIN_CHARS = 12
QUOTE_EXCERPT_CHARS = 60
FOOTNOTE_RAW_FIRST_RE = re.compile(r"^\[\^[^\]]+\]:[ \t]*\[\[([^\]]+)\]\]")
RAW_LINK_IN_TEXT_RE = re.compile(r"\[\[(raw/[^\]|#]+)[^\]]*\]\]")
STRAIGHT_QUOTE_RE = re.compile(r'"([^"\n]+)"')
CURLY_QUOTE_RE = re.compile("“([^“”\n]+)”")
QUOTE_ELLIPSIS_RE = re.compile(r"\[(?:\.\.\.|…)\]|\.\.\.|…")
QUOTE_CHAR_MAP = str.maketrans({"“": '"', "”": '"', "‘": "'", "’": "'"})
QUOTE_TRAILING_PUNCTUATION = ",;:.!?"
WHITESPACE_RE = re.compile(r"\s+")
TEXT_RAW_SUFFIXES = frozenset(
    {
        ".md", ".markdown", ".mdx", ".txt", ".text", ".rst", ".org", ".adoc", ".tex",
        ".html", ".htm", ".xhtml", ".xml", ".csv", ".tsv", ".json", ".jsonl", ".yaml", ".yml",
        ".srt", ".vtt", ".log",
    }
)

# --open-items: headings the page templates use for unresolved matters (body-templates.md, citations.md).
OPEN_ITEM_HEADINGS = (
    "Open questions",  # source pages
    "Open questions or tensions",  # entity and concept pages
    "Unresolved points",  # synthesis pages
    "Conflicts or tensions",  # `###` subgroup under a synthesis `## Evidence base`
    "Gaps or missing evidence",  # `###` subgroup under a synthesis `## Evidence base`
)
OPEN_ITEM_KEYS = frozenset(title.casefold() for title in OPEN_ITEM_HEADINGS)
OPEN_ITEM_PLACEHOLDERS = frozenset(
    {
        "", "-", "–", "—", "none", "none yet", "none so far", "none known", "n/a", "na",
        "nothing", "nothing yet", "no open questions", "no open questions yet", "no unresolved points",
    }
)
OPEN_ITEM_MAX_CHARS = 500

# --suggest
WANTED_PAGES_LIMIT = 20
WANTED_PAGES_MIN_PAGES = 3
WANTED_PHRASE_MIN_WORDS = 2
WANTED_PHRASE_MAX_WORDS = 4
MENTION_TITLE_MIN_CHARS = 4
FUNCTION_WORDS = frozenset(
    """a about above after again against all also an and any are as at be because been before being
    below between both but by can could did do does during each either every few for from further had
    has have he her here his how i if in into is it its just many may me might more most much must my
    neither no nor not now of off on once only or other our out over own same she should since so some
    such than that the their them then there these they this those though through thus to too under
    until up upon very was we were what when where whether which while who whom whose why will with
    within without would yet you your""".split()
)
# Single-word titles this common are too noisy to report as unlinked mentions.
COMMON_TITLE_WORDS = FUNCTION_WORDS | frozenset(
    """background context data evidence example examples index introduction method methods model notes
    overview process result results summary system time use work""".split()
)
WORD_TOKEN_RE = re.compile(r"[^\W\d_][\w'’-]*")
PROSE_BREAK = " | "  # replaces removed markup so a phrase never spans a link or code span
PROSE_REMOVE_RES = (
    re.compile(r"!?\[\[[^\]]*\]\]"),
    BACKTICK_SPAN_RE,
    re.compile(r"\[\^[^\]]+\]"),
    re.compile(r"<[^>\n]+>"),
    re.compile(r"https?://\S+"),
)
MARKDOWN_LINK_RE = re.compile(r"\[([^\]]*)\]\([^)]*\)")


def add_error(errors: list[str], page_path: str, message: str) -> None:
    errors.append(f"{page_path}: {message}")


def normalize_title(text: str) -> str:
    return NON_WORD_RE.sub("", text.casefold())


def source_items(page) -> list[str]:
    value = page.frontmatter.get("sources")
    if isinstance(value, list):
        return [str(item) for item in value]
    return []


def find_section_ranges(lines: list[str], headings: list[tuple[int, str, int]]) -> dict[str, tuple[int, int]]:
    ranges: dict[str, tuple[int, int]] = {}
    open_title: str | None = None
    open_start = 0
    for level, title, line_no in headings:
        if level != 2:
            continue
        if open_title is not None:
            ranges[open_title] = (open_start, line_no)
        open_title, open_start = title, line_no
    if open_title is not None:
        ranges[open_title] = (open_start, len(lines) + 1)
    return ranges


def validate_frontmatter(
    page,
    slug_map,
    root: Path,
    errors: list[str],
    cache: ScriptCache | None = None,
    raw_files: frozenset[str] | None = None,
) -> None:
    sources = frontmatter_local_findings(page, root, errors)
    if sources is not None:
        frontmatter_cross_findings(page, sources, slug_map, root, errors, cache, raw_files)


def frontmatter_local_findings(page, root: Path, errors: list[str]) -> list[str] | None:
    """The frontmatter checks that read only the page itself (the lint cache keeps their result).

    Returns the `sources` list when the cross-file checks should run too, else None.
    """
    if page.page_type not in PAGE_TYPE_DIRS:
        add_error(errors, page.rel_path, f"`type` must be one of {', '.join(sorted(PAGE_TYPE_DIRS))}")
        return None

    if not KEBAB_CASE_RE.match(page.slug):
        add_error(errors, page.rel_path, "filename must use lowercase kebab-case")

    expected_dir = PAGE_TYPE_DIRS[page.page_type]
    rel_parts = relative_posix(page.path, root).split("/")
    # Allow one optional subject subfolder: wiki/<type>/<subject>/<slug>.md
    location_ok = (
        len(rel_parts) >= 3
        and rel_parts[0] == "wiki"
        and rel_parts[1] == expected_dir
        and rel_parts[-1].endswith(".md")
        and len(rel_parts) <= 4
    )
    if not location_ok:
        add_error(errors, page.rel_path, f"`{page.page_type}` pages must live in `wiki/{expected_dir}/` (optionally `wiki/{expected_dir}/<subject>/`)")

    for key in REQUIRED_FRONTMATTER_KEYS[page.page_type]:
        if key not in page.frontmatter:
            add_error(errors, page.rel_path, f"missing required frontmatter field `{key}`")

    dates: dict[str, date] = {}
    for date_key in ("created_at", "updated_at"):
        value = page.frontmatter.get(date_key)
        if value is None:
            continue
        problem = date_problem(value)
        if problem:
            add_error(errors, page.rel_path, f"`{date_key}` {problem}")
        else:
            dates[date_key] = date.fromisoformat(str(value))
    if "created_at" in dates and "updated_at" in dates and dates["created_at"] > dates["updated_at"]:
        add_error(errors, page.rel_path, "`created_at` must not be later than `updated_at`")

    try:
        sources = ensure_list(page.rel_path, "sources", page.frontmatter.get("sources", []))
    except WikiSchemaError as exc:
        add_error(errors, page.rel_path, str(exc).split(": ", 1)[1])
        return None

    if page.page_type == "source":
        if "raw_sha256" not in page.frontmatter:
            add_error(errors, page.rel_path, "source pages must include `raw_sha256`")
        elif not RAW_SHA256_RE.fullmatch(str(page.frontmatter["raw_sha256"])):
            add_error(errors, page.rel_path, "`raw_sha256` must be 64 lowercase hex characters")
        # The same `raw/...` targets check_source_references returns, whether or not the files exist.
        raw_links = [target for target in (raw_target(item) for item in sources) if target]
        if len(raw_links) != 1:
            add_error(errors, page.rel_path, "source pages must contain exactly one canonical `[[raw/...]]` reference")
        source_role = page.frontmatter.get("source_role")
        if source_role is None:
            add_error(errors, page.rel_path, "source pages must include `source_role`")
        elif str(source_role) not in SOURCE_ROLE_VALUES:
            add_error(errors, page.rel_path, f"`source_role` must be one of {', '.join(SOURCE_ROLE_VALUES)}")

        source_format = page.frontmatter.get("source_format")
        if source_format is not None and str(source_format) not in SOURCE_FORMAT_VALUES:
            add_error(errors, page.rel_path, f"`source_format` must be one of {', '.join(SOURCE_FORMAT_VALUES)}")

        authors = page.frontmatter.get("authors")
        if authors is not None:
            if not isinstance(authors, list) or not all(isinstance(item, str) and item.strip() for item in authors):
                add_error(errors, page.rel_path, "`authors` must be a YAML list of non-empty strings")

        published_at = page.frontmatter.get("published_at")
        if published_at is not None:
            problem = date_problem(published_at)
            if problem:
                add_error(errors, page.rel_path, f"`published_at` {problem}")

        canonical_url = page.frontmatter.get("canonical_url")
        if canonical_url is not None:
            problem = canonical_url_problem(str(canonical_url))
            if problem:
                add_error(errors, page.rel_path, f"`canonical_url` {problem}")
            elif normalize_canonical_url(str(canonical_url)) != str(canonical_url):
                add_error(errors, page.rel_path, "`canonical_url` must not carry utm_* tracking parameters")

        fetched_at = page.frontmatter.get("fetched_at")
        if fetched_at is not None:
            problem = date_problem(fetched_at)
            if problem:
                add_error(errors, page.rel_path, f"`fetched_at` {problem}")

        http_status = page.frontmatter.get("http_status")
        if http_status is not None and not (
            HTTP_STATUS_RE.fullmatch(str(http_status)) and 100 <= int(str(http_status)) <= 599
        ):
            add_error(errors, page.rel_path, "`http_status` must be an integer from 100 to 599")
    else:
        for key in (
            "raw_sha256",
            "source_role",
            "source_format",
            "authors",
            "published_at",
            "canonical_url",
            "fetched_at",
            "http_status",
        ):
            if key in page.frontmatter:
                add_error(errors, page.rel_path, f"`{key}` is only valid on source pages")
    return sources


def frontmatter_cross_findings(
    page,
    sources: list[str],
    slug_map,
    root: Path,
    errors: list[str],
    cache: ScriptCache | None = None,
    raw_files: frozenset[str] | None = None,
) -> None:
    """The frontmatter checks that depend on other pages or on raw files; they run on every lint."""
    raw_links = check_source_references(page, sources, slug_map, root, errors, raw_files)
    for item in sources:
        wiki_ref = wiki_target(item)
        if wiki_ref is None or wiki_ref not in slug_map:
            continue
        if wiki_ref == page.slug:
            add_error(errors, page.rel_path, "`sources` must not reference the page itself")
        elif page.page_type == "source" and slug_map[wiki_ref].page_type == "source":
            add_error(errors, page.rel_path, "source pages must not cite other source pages in `sources`")
    if page.page_type == "source":
        check_raw_hash(page, raw_links, root, errors, cache, raw_files)


def check_source_references(
    page, sources: list[str], slug_map, root: Path, errors: list[str], raw_files: frozenset[str] | None = None
) -> list[str]:
    """Report `sources` items that are not wiki links, escape `raw/`, or point to missing targets.

    Returns the item's `raw/...` targets. These checks depend on other files, so `--changed-only`
    runs them on every page.
    """
    raw_links = []
    for item in sources:
        if not split_wikilink(item):
            add_error(errors, page.rel_path, f"`sources` item must be a wiki link: {item}")
            continue
        if escapes_raw(item):
            add_error(errors, page.rel_path, f"`sources` item must point inside `raw/`: {item}")
            continue
        raw_ref = raw_target(item)
        if raw_ref:
            if not raw_file_exists(root, raw_ref, raw_files):
                add_error(errors, page.rel_path, f"`sources` references missing raw file `{raw_ref}`")
            raw_links.append(raw_ref)
            continue
        wiki_ref = wiki_target(item)
        if wiki_ref is not None and wiki_ref not in slug_map:
            add_error(errors, page.rel_path, f"`sources` references missing wiki page `[[{wiki_ref}]]`")
    return raw_links


def raw_file_exists(root: Path, raw_ref: str, raw_files: frozenset[str] | None = None) -> bool:
    """`(root / raw_ref).is_file()`, answered from `known_raw_files` when the target is listed there."""
    if raw_files is not None and raw_ref in raw_files:
        return True
    return (root / raw_ref).is_file()


def check_raw_hash(
    page,
    raw_links: list[str],
    root: Path,
    errors: list[str],
    cache: ScriptCache | None,
    raw_files: frozenset[str] | None = None,
) -> None:
    """Report a source page whose well-formed `raw_sha256` differs from its raw file's SHA-256.

    Skipped when the hash is absent or malformed, the raw reference is not unique, or the raw file is
    missing: each of those is reported on its own.
    """
    expected = str(page.frontmatter.get("raw_sha256", ""))
    if page.page_type != "source" or not RAW_SHA256_RE.fullmatch(expected) or len(raw_links) != 1:
        return
    raw_path = root / raw_links[0]
    if not raw_file_exists(root, raw_links[0], raw_files):
        return
    digest = cache.digest(raw_path, raw_links[0]) if cache is not None else sha256_file(raw_path)
    if digest != expected:
        add_error(
            errors,
            page.rel_path,
            f"`raw_sha256` does not match the SHA-256 of `{raw_links[0]}`; "
            "review the raw change, then run `python3 scripts/refresh.py` to record the new hash",
        )


def stale_source_findings(
    entries: list[tuple[str, object]], today: date, max_age_years: int | None
) -> list[str]:
    """Warn for each (rel_path, published_at) older than `max_age_years`; disabled when None."""
    if max_age_years is None:
        return []
    cutoff = today - timedelta(days=round(365.25 * max_age_years))
    findings: list[str] = []
    for rel_path, published_at in entries:
        if published_at is None or date_problem(published_at) is not None:
            continue
        if date.fromisoformat(str(published_at)) < cutoff:
            findings.append(
                f"{rel_path}: source is older than {max_age_years} year(s) by `published_at` {published_at}"
            )
    return findings


def validate_headings(page, errors: list[str]) -> tuple[str, ...]:
    """Check heading layout once and return the page's `## Related pages` wiki links."""
    lines = page.body.splitlines()
    first_line = first_nonempty_body_line(page.body)
    if first_line is None:
        add_error(errors, page.rel_path, "page body must include an unheaded lead before section headings")
        return ()
    _, line = first_line
    if line.lstrip().startswith("#"):
        add_error(errors, page.rel_path, "page body must begin with an unheaded lead before the first section heading")

    heading_objs = parse_headings(page.body)
    headings = [(heading.level, heading.title, heading.line_no) for heading in heading_objs]
    h2_titles = [title for level, title, _ in headings if level == 2]
    if page.page_type == "source":
        h2_titles = [title for title in h2_titles if title != CLAIMS_LEDGER_HEADING]
    expected_titles = PAGE_HEADINGS.get(page.page_type, [])

    if page.page_type == "synthesis" and "Citations or supporting pages" in h2_titles:
        add_error(errors, page.rel_path, "use `## Evidence base` instead of `## Citations or supporting pages`")

    if h2_titles != expected_titles:
        add_error(
            errors,
            page.rel_path,
            f"level-2 headings must be exactly: {', '.join(f'`## {title}`' for title in expected_titles)}",
        )

    section_ranges = find_section_ranges(lines, headings)
    related = validate_related_pages(page, lines, section_ranges, errors)
    if page.page_type == "synthesis":
        validate_evidence_base(page, lines, headings, section_ranges, errors)
    if page.page_type == "source":
        validate_claims_ledger(page, lines, headings, section_ranges, errors)
    return related


def validate_claims_ledger(page, lines: list[str], headings, section_ranges, errors: list[str]) -> None:
    """Check the optional `## Claims ledger` section of a source page."""
    ledger_range = section_ranges.get(CLAIMS_LEDGER_HEADING)
    if ledger_range is None:
        return

    # find_section_ranges keys ranges by title, so a duplicated heading would
    # validate only the last block; reject the duplicate outright.
    ledger_lines = [line_no for level, title, line_no in headings if level == 2 and title == CLAIMS_LEDGER_HEADING]
    if len(ledger_lines) > 1:
        add_error(errors, page.rel_path, "page must not carry more than one `## Claims ledger` heading")
    if any(
        level == 2 and title != CLAIMS_LEDGER_HEADING and line_no > max(ledger_lines)
        for level, title, line_no in headings
    ):
        add_error(errors, page.rel_path, "`## Claims ledger` must be the last level-2 section")

    start, end = ledger_range
    raw_refs = {target for target in (raw_target(item) for item in source_items(page)) if target}
    canonical = next(iter(raw_refs)) if len(raw_refs) == 1 else None
    if canonical is None:
        add_error(
            errors,
            page.rel_path,
            f"claims ledger requires exactly one canonical `[[raw/...]]` source (found {len(raw_refs)})",
        )
    claim_ids: set[str] = set()
    saw_content = False
    for line_no in range(start + 1, end):
        line = lines[line_no - 1]
        if not line.strip():
            continue
        saw_content = True
        match = CLAIM_LINE_RE.match(line)
        if not match or len(RELATED_LINK_RE.findall(line)) > 1:
            add_error(errors, page.rel_path, f"line {line_no}: claims ledger entries must read `- C<n>: <claim> [[raw/...]]`")
            continue
        claim_id, claim_raw = match.group(1), match.group(3)
        if claim_id in claim_ids:
            add_error(errors, page.rel_path, f"line {line_no}: claim id {claim_id} is duplicated")
        claim_ids.add(claim_id)
        if canonical is not None and claim_raw != canonical:
            add_error(errors, page.rel_path, f"line {line_no}: claim {claim_id} must cite the canonical raw file in `sources`")
    if not saw_content:
        add_error(errors, page.rel_path, "claims ledger must contain at least one claim")


def validate_related_pages(page, lines: list[str], section_ranges, errors: list[str]) -> tuple[str, ...]:
    related_range = section_ranges.get("Related pages")
    if related_range is None:
        return ()

    start, end = related_range
    related_links: set[str] = set()
    for line_no in range(start + 1, end):
        line = lines[line_no - 1].strip()
        if not line or not line.startswith("- "):
            continue
        match = RELATED_LINK_RE.search(line)
        if not match:
            continue
        target = link_target(match.group(1))
        if target and not target.startswith("raw/"):
            related_links.add(target)

    if not related_links:
        add_error(errors, page.rel_path, "`## Related pages` must include at least one wiki-page link")
    return tuple(sorted(related_links))


def validate_evidence_base(page, lines: list[str], headings, section_ranges, errors: list[str]) -> None:
    evidence_range = section_ranges.get("Evidence base")
    if evidence_range is None:
        return

    evidence_start, evidence_end = evidence_range
    current_h2 = None
    current_h3 = None
    for level, title, line_no in headings:
        if line_no < evidence_start or line_no >= evidence_end:
            continue
        if level == 2:
            current_h2 = title
            current_h3 = None
            continue
        if level == 3:
            if current_h2 != "Evidence base":
                add_error(errors, page.rel_path, f"`### {title}` is only allowed under `## Evidence base`")
                continue
            if title not in SYNTHESIS_EVIDENCE_SUBHEADINGS:
                add_error(
                    errors,
                    page.rel_path,
                    f"`## Evidence base` only allows {', '.join(f'`### {item}`' for item in SYNTHESIS_EVIDENCE_SUBHEADINGS)}",
                )
                continue
            current_h3 = title
            continue
        if level > 3 and current_h2 == "Evidence base":
            add_error(errors, page.rel_path, "`## Evidence base` only allows the fixed level-3 subgroup headings")

    for line_no in range(evidence_start + 1, evidence_end):
        line = lines[line_no - 1]
        if not line.strip():
            continue
        if line.startswith("### "):
            current_h3 = line[4:].strip()
            continue
        if line.startswith("## "):
            current_h3 = None
            continue
        if line.lstrip().startswith("- "):
            if current_h3 not in SYNTHESIS_EVIDENCE_SUBHEADINGS:
                add_error(errors, page.rel_path, "evidence bullets must appear under an allowed `## Evidence base` subgroup heading")
                continue
            if not CLAIM_LED_EVIDENCE_RE.match(line):
                add_error(errors, page.rel_path, "evidence bullets must begin with a short claim fragment followed by `:` and at least one wikilink")


def check_body_links(
    page,
    slug_map,
    root: Path,
    errors: list[str],
    links,
    source_raw: set[str],
    local_checks: bool = True,
    raw_files: frozenset[str] | None = None,
) -> None:
    """Check body wikilinks and embeds; `local_checks=False` keeps only the target-existence checks.

    A raw target listed in `raw_files` (see `known_raw_files`) is a file inside `raw/`, so it skips
    `resolve()`; any other target is resolved against the file system as before.
    """
    raw_root = None
    for link in links:
        if not link.target.startswith("raw/"):
            if link.target not in slug_map:
                add_error(errors, page.rel_path, f"broken wikilink `[[{link.target}]]`")
            continue
        if raw_files is not None and link.target in raw_files:
            if local_checks and link.footnote and link.target not in source_raw:
                add_error(errors, page.rel_path, f"footnote cites raw file not listed in `sources`: `[[{link.target}]]`")
            continue
        if raw_root is None:
            raw_root = (root / "raw").resolve()
        resolved = (root / link.target).resolve()
        if not resolved.is_relative_to(raw_root):
            add_error(errors, page.rel_path, f"raw link `[[{link.target}]]` must point inside `raw/`")
            continue
        if not resolved.is_file():
            if link.embed:
                add_error(errors, page.rel_path, f"embed references missing asset `[[{link.target}]]`")
            else:
                add_error(errors, page.rel_path, f"raw link `[[{link.target}]]` points to a missing file")
        if local_checks and link.footnote and link.target not in source_raw:
            add_error(errors, page.rel_path, f"footnote cites raw file not listed in `sources`: `[[{link.target}]]`")


def normalize_quote_text(text: str) -> str:
    return WHITESPACE_RE.sub(" ", text.translate(QUOTE_CHAR_MAP)).strip()


def extract_quotes(text: str) -> list[str]:
    """Return the normalized double-quoted strings of at least QUOTE_MIN_CHARS characters, in order."""
    text = BRACKET_LINK_RE.sub(PROSE_BREAK, BACKTICK_SPAN_RE.sub(PROSE_BREAK, text))
    found = [(match.start(), match.group(1)) for match in STRAIGHT_QUOTE_RE.finditer(text)]
    found += [(match.start(), match.group(1)) for match in CURLY_QUOTE_RE.finditer(text)]
    quotes = (normalize_quote_text(quote) for _, quote in sorted(found))
    return [quote for quote in quotes if len(quote) >= QUOTE_MIN_CHARS]


def quote_found(quote: str, raw_text: str) -> bool:
    """True when every ellipsis-separated piece of QUOTE_MIN_CHARS or more occurs in `raw_text`, in order."""
    position = 0
    for piece in QUOTE_ELLIPSIS_RE.split(quote):
        piece = piece.strip().rstrip(QUOTE_TRAILING_PUNCTUATION).strip()
        if len(piece) < QUOTE_MIN_CHARS:
            continue
        index = raw_text.find(piece, position)
        if index < 0:
            return False
        position = index + len(piece)
    return True


def raw_quote_text(root: Path, target: str, raw_texts: dict[str, str | None]) -> str | None:
    """Normalized text of a raw file, or None when it is missing, outside `raw/`, binary or not UTF-8."""
    if target in raw_texts:
        return raw_texts[target]
    text = None
    path = root / target
    if raw_target(f"[[{target}]]") is not None and path.suffix.lower() in TEXT_RAW_SUFFIXES:
        try:
            if path.resolve().is_relative_to((root / "raw").resolve()) and path.is_file():
                data = path.read_bytes()
                if b"\x00" not in data:
                    text = normalize_quote_text(data.decode("utf-8-sig"))
        except (OSError, UnicodeDecodeError):
            text = None
    raw_texts[target] = text
    return text


def check_verbatim_quotes(page, root: Path, errors: list[str], raw_texts: dict[str, str | None]) -> None:
    """Report quoted strings in raw-first footnotes and claims ledger lines that the raw file lacks."""
    check_quote_items(page.rel_path, verbatim_quote_items(page), root, errors, raw_texts)


def check_quote_items(
    rel_path: str, items, root: Path, errors: list[str], raw_texts: dict[str, str | None]
) -> None:
    """Check (raw target, quotes) pairs from `verbatim_quote_items` against the raw files."""
    for target, quotes in items:
        raw_text = raw_quote_text(root, target, raw_texts)
        if raw_text is None:
            continue
        for quote in quotes:
            if not quote_found(quote, raw_text):
                add_error(errors, rel_path, f"quote not found in `{target}`: {quote[:QUOTE_EXCERPT_CHARS]}")


def verbatim_quote_items(page) -> list[tuple[str, list[str]]]:
    """(raw target, quotes) for each raw-first footnote or claims ledger line that quotes its source."""
    items: list[tuple[str, list[str]]] = []
    current_h2 = None
    for _, line in iter_body_lines(page.body):
        heading = HEADING_RE.match(line)
        if heading:
            if len(heading.group(1)) == 2:
                current_h2 = heading.group(2).strip()
            continue
        footnote = FOOTNOTE_RAW_FIRST_RE.match(line)
        claim = CLAIM_LINE_RE.match(line) if current_h2 == CLAIMS_LEDGER_HEADING else None
        if footnote:
            target, text = link_target(footnote.group(1)), line[footnote.end() :]
        elif claim:
            target, text = claim.group(3), claim.group(2)
        else:
            continue
        if not target or not target.startswith("raw/"):
            continue
        # A footnote may cite more than one raw file: each quote belongs to the nearest raw link before it.
        segments: list[tuple[str, str]] = []
        start = 0
        if footnote:
            for later in RAW_LINK_IN_TEXT_RE.finditer(text):
                segments.append((target, text[start : later.start()]))
                target, start = later.group(1), later.end()
        segments.append((target, text[start:]))
        for segment_target, segment_text in segments:
            quotes = extract_quotes(segment_text)
            if quotes:
                items.append((segment_target, quotes))
    return items


def prose_lines(page) -> list[str]:
    """Body prose for --suggest: no fenced code, headings or footnote definitions; links and code removed."""
    lines: list[str] = []
    for _, line in iter_body_lines(page.body):
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or FOOTNOTE_DEF_RE.match(stripped):
            continue
        for pattern in PROSE_REMOVE_RES:
            stripped = pattern.sub(PROSE_BREAK, stripped)
        lines.append(MARKDOWN_LINK_RE.sub(r"\1", stripped))
    return lines


def page_title(page) -> str:
    return " ".join(str(page.frontmatter.get("title", "")).split())


def unlinked_mention_findings(pages, scope, links_by_slug) -> list[dict[str, str]]:
    """Pages in `scope` whose prose names another page's full title but never links to that page."""
    titles: dict[str, tuple[str, str]] = {}
    for page in pages:
        title = page_title(page)
        if len(title) < MENTION_TITLE_MIN_CHARS or (" " not in title and title.lower() in COMMON_TITLE_WORDS):
            continue
        titles.setdefault(title.lower(), (title, page.slug))
    if not titles:
        return []
    alternatives = sorted(titles.values(), key=lambda item: (-len(item[0]), item[0]))
    pattern = re.compile(
        r"(?<!\w)(?:"
        + "|".join(r"\s+".join(re.escape(word) for word in title.split(" ")) for title, _ in alternatives)
        + r")(?!\w)",
        re.IGNORECASE,
    )
    findings: list[dict[str, str]] = []
    for page in sorted(scope, key=lambda item: item.rel_path):
        linked = {link.target for link in links_by_slug[page.slug]}
        linked.update(target for target in (wiki_target(item) for item in source_items(page)) if target)
        reported: set[str] = set()
        for line in prose_lines(page):
            for match in pattern.finditer(line):
                entry = titles.get(" ".join(match.group(0).split()).lower())
                if entry is None:
                    continue
                title, slug = entry
                if slug == page.slug or slug in linked or slug in reported:
                    continue
                reported.add(slug)
                findings.append({"page": page.rel_path, "title": title, "slug": slug})
    return findings


def capitalized_phrases(text: str) -> set[str]:
    """Maximal runs of 2-4 capitalized words separated only by spaces, minus leading function words."""
    phrases: set[str] = set()
    run: list[str] = []

    def flush() -> None:
        words = list(run)
        while words and words[0].lower() in FUNCTION_WORDS:
            words.pop(0)
        if WANTED_PHRASE_MIN_WORDS <= len(words) <= WANTED_PHRASE_MAX_WORDS:
            phrases.add(" ".join(words))

    last_end = 0
    for match in WORD_TOKEN_RE.finditer(text):
        word = match.group(0)
        gap = text[last_end : match.start()]
        if word[0].isupper() and run and gap and not gap.strip(" \t"):
            run.append(word)
        else:
            flush()
            run = [word] if word[0].isupper() else []
        last_end = match.end()
    flush()
    return phrases


def wanted_page_findings(pages) -> tuple[list[dict[str, object]], int]:
    """Capitalized phrases on WANTED_PAGES_MIN_PAGES or more pages that match no title or slug.

    Returns the top WANTED_PAGES_LIMIT by page count (ties by phrase) and the total number found.
    """
    known = {normalize_title(page_title(page)) for page in pages} | {normalize_title(page.slug) for page in pages}
    pages_by_key: dict[str, set[str]] = defaultdict(set)
    forms: dict[str, Counter] = defaultdict(Counter)
    for page in pages:
        for line in prose_lines(page):
            for phrase in capitalized_phrases(line):
                key = phrase.lower()
                pages_by_key[key].add(page.rel_path)
                forms[key][phrase] += 1
    wanted = []
    for key, paths in pages_by_key.items():
        if len(paths) < WANTED_PAGES_MIN_PAGES or normalize_title(key) in known:
            continue
        phrase = sorted(forms[key].items(), key=lambda pair: (-pair[1], pair[0]))[0][0]
        wanted.append({"phrase": phrase, "page_count": len(paths), "pages": sorted(paths)})
    wanted.sort(key=lambda item: (-item["page_count"], str(item["phrase"]).lower()))
    return wanted[:WANTED_PAGES_LIMIT], len(wanted)


def is_open_item_placeholder(text: str) -> bool:
    if "\n" in text.strip():
        return False
    value = LIST_MARKER_RE.sub("", text.strip()).strip().rstrip(".!").strip().casefold()
    return value in OPEN_ITEM_PLACEHOLDERS


def open_item_findings(pages) -> list[dict[str, str]]:
    """Content of the sections that record unresolved matters, page by page, placeholders skipped."""
    items: list[dict[str, str]] = []
    for page in sorted(pages, key=lambda item: item.rel_path):
        lines = page.body.splitlines()
        headings = parse_headings(page.body)
        for position, heading in enumerate(headings):
            if heading.title.casefold() not in OPEN_ITEM_KEYS:
                continue
            end = next(
                (other.line_no for other in headings[position + 1 :] if other.level <= heading.level),
                len(lines) + 1,
            )
            kept = [
                lines[line_no - 1].rstrip()
                for line_no in range(heading.line_no + 1, end)
                if not FOOTNOTE_DEF_RE.match(lines[line_no - 1].strip())
            ]
            text = re.sub(r"\n{3,}", "\n\n", "\n".join(kept)).strip()
            if is_open_item_placeholder(text):
                continue
            if len(text) > OPEN_ITEM_MAX_CHARS:
                text = text[: OPEN_ITEM_MAX_CHARS - 1].rstrip() + "…"
            items.append(
                {"page": page.rel_path, "heading": f"{'#' * heading.level} {heading.title}", "text": text}
            )
    return items


def check_prose_density(page, warnings: list[str]) -> None:
    for _, line in iter_body_lines(page.body):
        stripped = line.strip()
        if not stripped or stripped.startswith(("#", "|")) or FOOTNOTE_DEF_RE.match(stripped):
            continue
        text = LIST_MARKER_RE.sub("", stripped)
        for sentence in SENTENCE_SPLIT_RE.split(text):
            words = len(sentence.split())
            if words > MAX_SENTENCE_WORDS:
                warnings.append(
                    f"{page.rel_path}: sentence has {words} words (over {MAX_SENTENCE_WORDS}); consider splitting"
                )


def check_title_heading(page, warnings: list[str]) -> None:
    title = str(page.frontmatter.get("title", "")).strip()
    for _, line in iter_body_lines(page.body):
        match = H1_RE.match(line)
        if match and match.group(1).strip() != title:
            warnings.append(f"{page.rel_path}: `# ` heading differs from `title`")
            return


def check_slug_drift(page, warnings: list[str]) -> None:
    title = str(page.frontmatter.get("title", "")).strip()
    if not title:
        return
    similarity = difflib.SequenceMatcher(None, normalize_title(page.slug), normalize_title(title)).ratio()
    if similarity < SLUG_DRIFT_MIN_SIMILARITY:
        warnings.append(f"{page.rel_path}: file name differs from title (similarity {similarity:.2f})")


def inbound_links(pages, links_by_slug) -> dict[str, set[str]]:
    inbound: dict[str, set[str]] = defaultdict(set)
    for page in pages:
        targets = {link.target for link in links_by_slug[page.slug] if not link.target.startswith("raw/")}
        targets.update(target for target in (wiki_target(item) for item in source_items(page)) if target)
        for target in targets:
            if target != page.slug:
                inbound[target].add(page.slug)
    return inbound


def warn_near_duplicate_titles(pages, warnings: list[str]) -> None:
    groups: dict[str, dict[str, list[str]]] = defaultdict(lambda: defaultdict(list))
    for page in pages:
        title = str(page.frontmatter.get("title", "")).strip()
        normalized = normalize_title(title)
        if normalized:
            groups[normalized][title.casefold()].append(page.rel_path)
    for by_exact in groups.values():
        if len(by_exact) < 2:
            continue
        all_paths = sorted(path for paths in by_exact.values() for path in paths)
        for path in all_paths:
            others = ", ".join(other for other in all_paths if other != path)
            warnings.append(f"{path}: near-duplicate title; normalized form also used by {others}")


def validate_duplicate_titles(pages, errors: list[str]) -> None:
    titles: dict[str, list[str]] = {}
    for page in pages:
        title = str(page.frontmatter.get("title", "")).strip()
        if not title:
            continue
        titles.setdefault(title.casefold(), []).append(page.rel_path)
    for paths in titles.values():
        if len(paths) > 1:
            joined = ", ".join(sorted(paths))
            for path in paths:
                add_error(errors, path, f"`title` must be unique across page types; duplicate set: {joined}")


def warn_synthesis_related_duplicates(scope, related_by_slug: dict[str, tuple[str, ...]], warnings: list[str]) -> None:
    groups: dict[tuple[str, ...], list[str]] = defaultdict(list)
    for page in scope:
        if page.page_type == "synthesis" and related_by_slug.get(page.slug):
            groups[related_by_slug[page.slug]].append(page.slug)
    for slugs in groups.values():
        if len(slugs) < 2:
            continue
        for slug in slugs:
            others = ", ".join(f"[[{other}]]" for other in slugs if other != slug)
            warnings.append(f"{slug}: `## Related pages` duplicates {others}")


def read_index(root: Path) -> str | None:
    index_path = root / "wiki" / "index.md"
    if not index_path.is_file():
        return None
    return read_page_text(index_path, INDEX_PATH)


def parse_index(index_text: str) -> dict[str, dict[str, str]]:
    sections = {page_type: {} for page_type in INDEX_SECTIONS.values()}
    current_type = None
    for raw_line in index_text.splitlines():
        line = raw_line.rstrip()
        if line.startswith("## "):
            current_type = INDEX_SECTIONS.get(line[3:].strip())
            continue
        if current_type is None:
            continue
        match = INDEX_ENTRY_RE.match(line)
        if not match:
            continue
        slug = match.group(1).split("|", 1)[0].split("#", 1)[0].strip()
        summary = match.group(2).strip()
        sections[current_type][slug] = summary

    return sections


def validate_index(index_text: str, pages, slug_map, errors: list[str]) -> None:
    sections = parse_index(index_text)

    for page in pages:
        summary = sections.get(page.page_type, {}).get(page.slug)
        if summary is None:
            add_error(errors, INDEX_PATH, f"missing `{page.page_type}` index entry for `[[{page.slug}]]`")
        elif not summary.strip():
            add_error(errors, INDEX_PATH, f"`[[{page.slug}]]` index entry must include a one-line summary")

    for page_type, entries in sections.items():
        for slug, summary in entries.items():
            if slug not in slug_map:
                add_error(errors, INDEX_PATH, f"index entry references missing wiki page `[[{slug}]]`")
                continue
            if slug_map[slug].page_type != page_type:
                add_error(errors, INDEX_PATH, f"`[[{slug}]]` is listed under the wrong index section")
            if not summary.strip():
                add_error(errors, INDEX_PATH, f"`[[{slug}]]` index entry must include a one-line summary")


def learning_path_findings(index_text: str | None, slugs: set[str], page_count: int) -> tuple[list[str], list[str]]:
    errors: list[str] = []
    warnings: list[str] = []
    if index_text is None:
        return errors, warnings

    in_section = False
    found = False
    for line in index_text.splitlines():
        if line.startswith("## "):
            in_section = line[3:].strip() == LEARNING_PATHS_HEADING
            found = found or in_section
            continue
        if not in_section or "->" not in line:
            continue
        for match in WIKILINK_ANY_RE.finditer(line):
            target = link_target(match.group(2))
            if target and target not in slugs:
                add_error(errors, INDEX_PATH, f"learning path references missing wiki page `[[{target}]]`")

    if page_count >= LEARNING_PATH_MIN_PAGES and not found:
        warnings.append(f"{INDEX_PATH}: no `## {LEARNING_PATHS_HEADING}` section for {page_count} pages")
    return errors, warnings


def validate_dependency_cycles(pages, slug_map, errors: list[str]) -> None:
    dependencies = {
        page.slug: {
            target
            for target in (wiki_target(item) for item in source_items(page))
            if target and target in slug_map and target != page.slug
        }
        for page in pages
    }
    cycle = find_dependency_cycle(dependencies)
    if cycle:
        first = slug_map[cycle[0]].rel_path
        add_error(errors, first, f"dependency cycle detected in `sources`: {' -> '.join(cycle)}")


def validate_log(root: Path, errors: list[str], today: date) -> None:
    log_path = root / "wiki" / "log.md"
    if not log_path.is_file():
        add_error(errors, "wiki/log.md", "missing required log file")
        return

    try:
        log_text = read_page_text(log_path, "wiki/log.md")
    except WikiSchemaError as exc:
        errors.append(str(exc))
        return
    previous: date | None = None
    for line_no, line in enumerate(log_text.splitlines(), start=1):
        if not line.startswith("## "):
            continue
        match = LOG_HEADING_RE.match(line)
        if not match:
            add_error(errors, "wiki/log.md", f"line {line_no}: log heading must use `## [YYYY-MM-DD] operation | title`")
            continue
        day_text = match.group(1)
        problem = date_problem(day_text)
        if problem:
            add_error(errors, "wiki/log.md", f"line {line_no}: `{day_text}` {problem}")
            continue
        day = date.fromisoformat(day_text)
        if day > today:
            add_error(errors, "wiki/log.md", f"line {line_no}: entry dated {day_text} is in the future")
        if previous is not None and day < previous:
            add_error(errors, "wiki/log.md", f"line {line_no}: entry dated {day_text} is out of chronological order")
        previous = day


def validate_wiki_layout(root: Path, errors: list[str]) -> None:
    wiki = root / "wiki"
    if not wiki.is_dir():
        return
    for entry in sorted(wiki.iterdir(), key=lambda path: path.name):
        if entry.name.startswith("."):
            continue
        if entry.is_dir():
            if entry.name not in CONTENT_DIRS:
                add_error(errors, f"wiki/{entry.name}", "unexpected directory under wiki/")
                continue
            for child in sorted(entry.iterdir(), key=lambda path: path.name):
                if child.name.startswith("."):
                    continue
                if child.is_dir():
                    # One level of subject subfolders is allowed.
                    for grand in sorted(child.iterdir(), key=lambda path: path.name):
                        if grand.name.startswith("."):
                            continue
                        if grand.is_dir():
                            add_error(errors, f"wiki/{entry.name}/{child.name}/{grand.name}", "nested directories deeper than one subject level are not allowed")
                        elif grand.suffix != ".md":
                            add_error(errors, f"wiki/{entry.name}/{child.name}/{grand.name}", "only `.md` pages belong here")
                elif child.suffix != ".md":
                    add_error(errors, f"wiki/{entry.name}/{child.name}", "only `.md` pages belong here")
        elif entry.name not in REQUIRED_WIKI_FILES:
            add_error(errors, f"wiki/{entry.name}", "unexpected file under wiki/")


def validate_raw_coverage(root: Path, pages, warnings: list[str]) -> None:
    raw_dir = root / "raw"
    if not raw_dir.is_dir():
        return
    covered = {
        target
        for page in pages
        if page.page_type == "source"
        for target in (raw_target(item) for item in source_items(page))
        if target
    }
    for path in sorted(raw_dir.rglob("*")):
        if not path.is_file():
            continue
        rel_path = relative_posix(path, root)
        parts = relative_posix(path, raw_dir).split("/")
        if parts[0] == "assets" or any(part.startswith(".") for part in parts):
            continue
        if rel_path not in covered:
            warnings.append(f"{rel_path}: raw file is not backed by any source page")


def git_changed_paths(root: Path) -> set[str]:
    def git(*args: str) -> list[str]:
        result = subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, check=False)
        if result.returncode != 0:
            raise WikiSchemaError("--changed-only requires a git repository")
        return [line for line in result.stdout.splitlines() if line]

    has_head = subprocess.run(
        ["git", "-C", str(root), "rev-parse", "--verify", "-q", "HEAD"],
        capture_output=True,
        text=True,
        check=False,
    ).returncode == 0
    tracked = git("diff", "--name-only", "--relative", "HEAD") if has_head else git("ls-files")
    untracked = git("ls-files", "--others", "--exclude-standard")
    return set(tracked) | set(untracked)


RAW_IMMUTABLE_STATUS = {"M": "modified", "D": "deleted", "T": "changed type"}


def raw_immutability_findings(root: Path) -> tuple[list[str], list[str]]:
    """Return (errors, notices) for tracked files under raw/ modified or deleted relative to HEAD.

    Staged and unstaged changes both count. New files (untracked or newly added) are allowed. Outside a
    git work tree, or without git, the check is skipped with a notice.
    """
    def git(*args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, check=False)

    skipped = "--check-raw-immutable skipped: {}"
    try:
        inside = git("rev-parse", "--is-inside-work-tree")
    except OSError:
        return [], [skipped.format("git is not available")]
    if inside.returncode != 0 or inside.stdout.strip() != "true":
        return [], [skipped.format(f"{root} is not inside a git work tree")]
    if git("rev-parse", "--verify", "-q", "HEAD").returncode != 0:
        return [], []  # No commit yet, so no raw file is tracked in HEAD.

    result = git("diff", "--name-status", "--no-renames", "--relative", "-z", "HEAD", "--", "raw")
    if result.returncode != 0:
        raise WikiSchemaError(f"--check-raw-immutable: git diff failed: {result.stderr.strip()}")
    errors: list[str] = []
    fields = result.stdout.split("\0")
    for status, path in zip(fields[0::2], fields[1::2]):
        change = RAW_IMMUTABLE_STATUS.get(status[:1])
        if change:
            add_error(errors, path, f"tracked raw file was {change} relative to HEAD; files in `raw/` are immutable")
    return errors, []


LINT_CACHE_KEY = "lint"
_RULES_DIGEST: str | None = None


def rules_digest() -> str:
    """Digest of the code that produces cached findings (lint.py, wiki_schema.py, Python version).

    Cached page findings carry it, so editing or upgrading the lint rules invalidates them.
    """
    global _RULES_DIGEST
    if _RULES_DIGEST is None:
        import wiki_schema

        digest = hashlib.sha256(repr(sys.version_info[:2]).encode("utf-8"))
        for module_file in (__file__, wiki_schema.__file__):
            try:
                digest.update(Path(module_file).read_bytes())
            except OSError:
                digest.update(str(module_file).encode("utf-8"))
        _RULES_DIGEST = digest.hexdigest()[:16]
    return _RULES_DIGEST


def page_local_findings(page, root: Path) -> dict[str, object]:
    """Everything lint derives from a page's own file: the checks that need no other page or raw file.

    These are cached per page, keyed by the page's (mtime_ns, size), so an unchanged page skips them.
    """
    errors: list[str] = []
    warnings: list[str] = []
    sources_ok = frontmatter_local_findings(page, root, errors) is not None
    related = validate_headings(page, errors)
    check_prose_density(page, warnings)
    check_title_heading(page, warnings)
    check_slug_drift(page, warnings)
    return {
        "errors": errors,
        "warnings": warnings,
        "sources_ok": sources_ok,
        "related": related,
        "quotes": verbatim_quote_items(page),
    }


def _facts_from_cache(value: object, need_local: bool) -> dict[str, object] | None:
    """Rebuild cached page facts from their JSON form; None when any part is missing or malformed."""
    if not isinstance(value, dict) or value.get("rules") != rules_digest():
        return None
    try:
        facts: dict[str, object] = {"rules": rules_digest(), "links": [BodyLink(int(a), bool(b), str(c), bool(d)) for a, b, c, d in value["links"]]}
        local = value.get("local")
        if local is not None:
            facts["local"] = {
                "errors": [str(item) for item in local["errors"]],
                "warnings": [str(item) for item in local["warnings"]],
                "sources_ok": bool(local["sources_ok"]),
                "related": tuple(str(item) for item in local["related"]),
                "quotes": [(str(target), [str(quote) for quote in quotes]) for target, quotes in local["quotes"]],
            }
    except (KeyError, TypeError, ValueError):
        return None
    if need_local and "local" not in facts:
        return None
    return facts


def page_facts(page, root: Path, cache: ScriptCache, need_local: bool) -> dict[str, object]:
    """Body links for every page, plus `page_local_findings` when `need_local`, from the cache if fresh."""
    cached = cache.get_extra(page.rel_path, LINT_CACHE_KEY)
    facts = _facts_from_cache(cached, need_local)
    if facts is not None:
        return facts
    previous = _facts_from_cache(cached, False) or {}
    # A page served from the cache has no body (`source_text` is None); read it once to fill the gap.
    full = page if page.source_text is not None else load_page(page.path, root)
    facts = {"rules": rules_digest(), "links": previous.get("links") or list(iter_body_links(full.body))}
    if need_local:
        facts["local"] = page_local_findings(full, root)
    elif "local" in previous:
        facts["local"] = previous["local"]
    cache.put_extra(page.rel_path, LINT_CACHE_KEY, facts)
    return facts


def run(
    root: Path,
    changed_only: bool = False,
    use_cache: bool = True,
    today: date | None = None,
    max_source_age_years: int | None = None,
    check_raw_immutable: bool = False,
    suggest: bool = False,
    open_items: bool = False,
) -> dict[str, object]:
    today = today or date.today()
    cache = ScriptCache(root, enabled=use_cache)
    errors: list[str] = []
    warnings: list[str] = []
    notices: list[str] = []
    if check_raw_immutable:
        immutable_errors, notices = raw_immutability_findings(root)
        errors.extend(immutable_errors)

    # --suggest and --open-items read every page body; otherwise unchanged pages come from the cache.
    pages = discover_pages(root, errors=errors, cache=cache, need_body=suggest or open_items)
    slug_map = build_slug_map(pages, errors)
    changed = git_changed_paths(root) if changed_only else None
    scope = [page for page in pages if changed is None or page.rel_path in changed]
    in_scope = {page.rel_path for page in scope}
    raw_files = known_raw_files(root)

    facts_by_path = {page.rel_path: page_facts(page, root, cache, page.rel_path in in_scope) for page in pages}
    links_by_slug = {page.slug: facts_by_path[page.rel_path]["links"] for page in pages}
    inbound = inbound_links(pages, links_by_slug)
    related_by_slug: dict[str, tuple[str, ...]] = {}
    for page in pages:
        if page.rel_path in in_scope:
            continue
        # Pages outside the changed set can still break when a page or raw file they point to is
        # deleted, renamed, or edited, so their link targets and raw hash are checked on every run.
        try:
            sources = ensure_list(page.rel_path, "sources", page.frontmatter.get("sources", []))
        except WikiSchemaError:
            sources = []
        raw_links = check_source_references(page, sources, slug_map, root, errors, raw_files)
        check_raw_hash(page, raw_links, root, errors, cache, raw_files)
        check_body_links(
            page, slug_map, root, errors, links_by_slug[page.slug], set(), local_checks=False, raw_files=raw_files
        )
    raw_texts: dict[str, str | None] = {}
    for page in scope:
        local = facts_by_path[page.rel_path]["local"]
        errors.extend(local["errors"])
        warnings.extend(local["warnings"])
        if local["sources_ok"]:
            sources = ensure_list(page.rel_path, "sources", page.frontmatter.get("sources", []))
            frontmatter_cross_findings(page, sources, slug_map, root, errors, cache, raw_files)
        related_by_slug[page.slug] = local["related"]
        source_raw = {target for target in (raw_target(item) for item in source_items(page)) if target}
        check_body_links(page, slug_map, root, errors, links_by_slug[page.slug], source_raw, raw_files=raw_files)
        check_quote_items(page.rel_path, local["quotes"], root, errors, raw_texts)
        if not inbound.get(page.slug):
            warnings.append(f"{page.rel_path}: orphan page: no inbound links from other pages")
    validate_duplicate_titles(pages, errors)
    warn_near_duplicate_titles(pages, warnings)
    warn_synthesis_related_duplicates(scope, related_by_slug, warnings)

    index_text = None
    try:
        index_text = read_index(root)
        if index_text is None:
            add_error(errors, INDEX_PATH, "missing required index file")
        else:
            validate_index(index_text, pages, slug_map, errors)
    except WikiSchemaError as exc:
        errors.append(str(exc))
    path_errors, path_warnings = learning_path_findings(index_text, set(slug_map), len(pages))
    errors.extend(path_errors)
    warnings.extend(path_warnings)

    stale_entries = [
        (page.rel_path, page.frontmatter.get("published_at"))
        for page in scope
        if page.page_type == "source"
    ]
    warnings.extend(stale_source_findings(stale_entries, today, max_source_age_years))
    validate_dependency_cycles(pages, slug_map, errors)
    validate_log(root, errors, today)
    validate_wiki_layout(root, errors)
    validate_raw_coverage(root, pages, warnings)
    cache.save()

    errors.sort()
    warnings.sort()
    report: dict[str, object] = {
        "page_count": len(pages),
        "violation_count": len(errors),
        "violations": errors,
        "warning_count": len(warnings),
        "warnings": warnings,
    }
    if notices:
        report["notices"] = notices
    if suggest:
        mentions = unlinked_mention_findings(pages, scope, links_by_slug)
        wanted, wanted_total = wanted_page_findings(pages)
        report["suggestion_count"] = len(mentions) + len(wanted)
        report["suggestions"] = {
            "unlinked_mentions": mentions,
            "wanted_pages": wanted,
            "wanted_pages_total": wanted_total,
        }
    if open_items:
        items = open_item_findings(pages)
        report["open_item_count"] = len(items)
        report["open_items"] = items
    return report


def summary_kind(item: str) -> str:
    _, _, message = item.partition(": ")
    message = BACKTICK_SPAN_RE.sub("`…`", message)
    message = BRACKET_LINK_RE.sub("[[…]]", message)
    return DIGITS_RE.sub("N", message)


def render_items(items: list[str], limit: int, summary: bool) -> list[str]:
    if summary:
        counts = Counter(summary_kind(item) for item in items)
        return [f"{count:>4} {kind}" for kind, count in sorted(counts.items(), key=lambda pair: (-pair[1], pair[0]))]
    shown = items if limit == 0 else items[:limit]
    lines: list[str] = []
    current = None
    for item in shown:
        path, _, message = item.partition(": ")
        if path != current:
            lines.append(path)
            current = path
        lines.append(f"  - {message}")
    hidden = len(items) - len(shown)
    if hidden:
        lines.append(f"... {hidden} more (use --limit 0 to show all)")
    return lines


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Lint wiki structure and page schema.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "verbatim quotes (error level):\n"
            "  In a footnote whose first item is a [[raw/...]] link, and in a `## Claims ledger` line,\n"
            "  every double-quoted string (\"...\" or “...”) of 12+ characters must occur in that raw\n"
            "  file. Curly quotes and apostrophes are read as straight ones and whitespace runs as one\n"
            "  space; matching is otherwise exact and case-sensitive; trailing , ; : . ! ? inside the\n"
            "  quote are ignored. With an ellipsis (... … [...] […]) each piece of 12+ characters must\n"
            "  occur, in order. Only text raw files (.md, .txt, .html, .csv, .json and similar, UTF-8)\n"
            "  are checked; PDFs, images and other binary files are skipped. Error:\n"
            "    quote not found in `raw/x.md`: <first 60 characters>\n"
            "\n"
            "--suggest (advisory, stdout, exit status unchanged):\n"
            "  unlinked mentions: prose that names another page's full title (4+ characters, not a\n"
            "  single common word, case-insensitive, whole words) on a page that never links to it.\n"
            "  wanted pages: runs of 2-4 capitalized words found in the prose of 3+ pages that match\n"
            f"  no title or slug; only the top {WANTED_PAGES_LIMIT} by page count are listed.\n"
            "  Prose excludes fenced code, headings, footnote definitions, wikilinks and code spans.\n"
            "  With --changed-only, unlinked mentions cover changed pages; wanted pages cover all pages.\n"
            "\n"
            "--open-items (report, stdout, exit status unchanged):\n"
            "  lists the content of every `Open questions`, `Open questions or tensions`, `Unresolved\n"
            "  points`, `Conflicts or tensions` and `Gaps or missing evidence` section (any level, any\n"
            "  case) on every page, skipping placeholders such as `None`, `None yet`, `N/A` or `-`.\n"
            f"  Sections longer than {OPEN_ITEM_MAX_CHARS} characters are cut with an ellipsis."
        ),
    )
    parser.add_argument(
        "--root",
        default=".",
        help="Repository root to scan. Defaults to the current working directory.",
    )
    parser.add_argument("--format", choices=("text", "json"), default="text", help="Output format; json is one compact object.")
    parser.add_argument("--verbose", action="store_true", help="On success, also print the full JSON report.")
    parser.add_argument("--quiet", action="store_true", help="Print nothing; set the exit status only.")
    parser.add_argument("--summary", action="store_true", help="Print counts per violation kind instead of each message.")
    parser.add_argument("--limit", type=int, default=DEFAULT_LIMIT, help="Maximum messages per section; 0 shows all.")
    parser.add_argument(
        "--changed-only",
        action="store_true",
        help=(
            "Run the full checks only on pages changed in git. Link targets, `sources` targets and raw "
            "hashes are still checked on every page, so deleting or renaming a page is caught."
        ),
    )
    parser.add_argument(
        "--check-raw-immutable",
        action="store_true",
        help=(
            "Also fail when a file under raw/ that is tracked in git is modified or deleted relative to HEAD "
            "(staged or unstaged). New raw files, untracked or newly added, are allowed. Outside a git work "
            "tree, or without git, the check is skipped with a notice on stderr."
        ),
    )
    parser.add_argument("--no-cache", action="store_true", help="Do not read or write the .cache/ parse cache.")
    parser.add_argument(
        "--max-source-age-years",
        type=int,
        default=None,
        help="Warn about source pages whose published_at is older than N years. Off by default.",
    )
    parser.add_argument(
        "--suggest",
        action="store_true",
        help=(
            "Also list advisory suggestions: unlinked mentions of other page titles, and wanted pages "
            f"(capitalized phrases on {WANTED_PAGES_MIN_PAGES}+ pages with no page; top {WANTED_PAGES_LIMIT}). "
            "Never changes the exit status."
        ),
    )
    parser.add_argument(
        "--open-items",
        action="store_true",
        help="Also list every open question, tension and unresolved point section in the wiki, with a count. "
        "Never changes the exit status.",
    )
    return parser.parse_args(argv)


def main(argv: list[str]) -> int:
    args = parse_args(argv)
    try:
        report = run(
            Path(args.root).resolve(),
            changed_only=args.changed_only,
            use_cache=not args.no_cache,
            max_source_age_years=args.max_source_age_years,
            check_raw_immutable=args.check_raw_immutable,
            suggest=args.suggest,
            open_items=args.open_items,
        )
    except WikiSchemaError as exc:
        if not args.quiet:
            print(f"lint failed: {exc}", file=sys.stderr)
        return 1

    if not args.quiet:
        for notice in report.get("notices", []):
            print(f"lint notice: {notice}", file=sys.stderr)

    failed = report["violation_count"] > 0
    if args.quiet:
        return 1 if failed else 0

    if args.format == "json":
        payload = dict(report)
        payload["violations"] = render_limit(report["violations"], args.limit)
        payload["warnings"] = render_limit(report["warnings"], args.limit)
        print(json.dumps(payload, separators=(",", ":")))
        return 1 if failed else 0

    if failed:
        print(f"lint failed: {report['violation_count']} violation(s)", file=sys.stderr)
        for line in render_items(report["violations"], args.limit, args.summary):
            print(line, file=sys.stderr)
        if report["warnings"]:
            print(f"lint warnings: {report['warning_count']}", file=sys.stderr)
            for line in render_items(report["warnings"], args.limit, args.summary):
                print(line, file=sys.stderr)
        print_reports(report, args.limit)
        return 1

    note = f", {report['warning_count']} warning(s)" if report["warning_count"] else ""
    print(f"lint ok: {report['page_count']} pages, 0 violations{note}")
    if args.verbose:
        print(json.dumps(report, indent=2))
    if report["warnings"]:
        print(f"lint warnings: {report['warning_count']}", file=sys.stderr)
        for line in render_items(report["warnings"], args.limit, args.summary):
            print(line, file=sys.stderr)
    print_reports(report, args.limit)
    return 0


def print_reports(report: dict[str, object], limit: int) -> None:
    """Print the optional --suggest and --open-items sections to stdout."""
    suggestions = report.get("suggestions")
    if isinstance(suggestions, dict):
        mentions = suggestions["unlinked_mentions"]
        wanted = suggestions["wanted_pages"]
        print(f"lint suggestions: {report['suggestion_count']} (advisory; exit status unchanged)")
        if mentions:
            print(f"unlinked mentions: {len(mentions)}")
            items = [f"{item['page']}: mentions \"{item['title']}\" without linking [[{item['slug']}]]" for item in mentions]
            for line in render_items(items, limit, False):
                print(line)
        if wanted:
            total = suggestions["wanted_pages_total"]
            shown = f"top {len(wanted)} of {total}" if total > len(wanted) else str(total)
            print(f"wanted pages ({shown}; capitalized phrases on {WANTED_PAGES_MIN_PAGES}+ pages with no page):")
            for item in wanted:
                print(f"  - \"{item['phrase']}\" on {item['page_count']} pages: {', '.join(item['pages'])}")
    items = report.get("open_items")
    if isinstance(items, list):
        for item in items:
            print(f"{item['page']}: {item['heading']}")
            for line in str(item["text"]).splitlines():
                print(f"  {line}" if line else "")
        pages = len({item["page"] for item in items})
        print(f"open items: {len(items)} section(s) on {pages} page(s)")


def render_limit(items: list[str], limit: int) -> list[str]:
    return items if limit == 0 else items[:limit]


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
