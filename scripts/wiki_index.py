#!/usr/bin/env python3
"""Build generated search artifacts under wiki/: .index.json, .graph.json, .index.sqlite (FTS5).

The FTS5 table indexes each page's title, one-line summary, and body text (frontmatter and fenced
code removed). Page bodies live only in .index.sqlite, so .index.json stays compact.

The artifacts are derived from content pages, are git-ignored, and are optional: wiki_search
falls back to an in-memory build when they are absent or stale.
"""
from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import os
import re
import sqlite3
import stat
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from wiki_schema import (
    INDEX_ENTRY_RE,
    PAGE_HEADINGS,
    MarkdownPage,
    WikiSchemaError,
    discover_pages,
    iter_body_lines,
    iter_body_links,
    iter_page_files,
    link_target,
    parse_headings,
    wiki_target,
)


# Bump whenever the artifact layout changes, so older on-disk indexes are rebuilt, not misread.
# 2: FTS5 gained a `body` column; .index.sqlite records the version in PRAGMA user_version.
# 3: the fingerprint gained a `stat` digest (path, mtime, size only) for the cheap freshness check,
#    and .index.json records `from_index` so an automatic rebuild keeps the summary mode.
INDEX_VERSION = 3
SUMMARY_MAX_CHARS = 200
# Catalog entries ("- [[slug]] - one-line summary") are matched with wiki_schema.INDEX_ENTRY_RE, the
# pattern lint.py uses, so the two cannot drift. These are the index sections lint reads entries from.
CATALOG_SECTIONS = ("Sources", "Entities", "Concepts", "Syntheses")
INDEX_JSON_NAME = ".index.json"
GRAPH_JSON_NAME = ".graph.json"
INDEX_DB_NAME = ".index.sqlite"
HEADING_MARK_RE = re.compile(r"^\s{0,3}#{1,6}\s+")


@dataclass
class IndexData:
    records: list[dict[str, str]]
    edges: dict[str, list[str]]
    fingerprint: dict[str, object]
    # Searchable body text by slug. Only materialize() reads it; it is not written to .index.json.
    bodies: dict[str, str] = field(default_factory=dict)
    # True when summaries came from wiki/index.md (`--from-index`); recorded so rebuilds keep the mode.
    from_index: bool = False


def artifact_paths(root: Path) -> dict[str, Path]:
    wiki = root / "wiki"
    return {
        "index": wiki / INDEX_JSON_NAME,
        "graph": wiki / GRAPH_JSON_NAME,
        "db": wiki / INDEX_DB_NAME,
    }


def _cap(text: str) -> str:
    text = " ".join(text.split())
    if len(text) > SUMMARY_MAX_CHARS:
        text = text[: SUMMARY_MAX_CHARS - 3].rstrip() + "..."
    return text


def summarize(page: MarkdownPage) -> str:
    """First non-empty line under the page's first required heading, else the first body line."""
    lines = page.body.splitlines()
    required = PAGE_HEADINGS.get(page.page_type, [""])[0]
    anchor = next((heading for heading in parse_headings(page.body) if heading.title == required), None)
    text = ""
    if anchor is not None:
        for line in lines[anchor.line_no :]:
            if line.lstrip().startswith("#"):
                break
            if line.strip():
                text = line.strip()
                break
    else:
        text = next((line.strip() for line in lines if line.strip()), "")
    return _cap(text)


def body_text(page: MarkdownPage) -> str:
    """Page body as one line of searchable text: no frontmatter, no fenced code, no heading marks."""
    lines = (HEADING_MARK_RE.sub("", line) for _, line in iter_body_lines(page.body))
    return " ".join(" ".join(lines).split())


def index_md_summaries(root: Path) -> dict[str, str]:
    """Catalog one-line summaries from wiki/index.md entries, keyed by slug (item 74).

    Entries are read exactly as lint.py reads them: wiki_schema.INDEX_ENTRY_RE under the
    `## Sources`, `## Entities`, `## Concepts` and `## Syntheses` headings, for example
    "- [[slug]] - summary", "- [[slug]] – summary", "- [[slug]] — summary" or
    "- [[slug|Label]] - summary" (keyed by `slug`). Entries in other sections, such as
    `## Learning paths`, or with any other separator are dropped and fall back to the
    page-derived summary.
    """
    try:
        text = (root / "wiki" / "index.md").read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError):
        return {}
    summaries: dict[str, str] = {}
    in_catalog = False
    for raw_line in text.splitlines():
        line = raw_line.rstrip()
        if line.startswith("## "):
            in_catalog = line[3:].strip() in CATALOG_SECTIONS
            continue
        match = INDEX_ENTRY_RE.match(line) if in_catalog else None
        slug = link_target(match.group(1)) if match else None
        if slug:
            summaries[slug] = _cap(match.group(2))
    return summaries


def _page_stats(root: Path) -> tuple[list[tuple[str, str, os.stat_result]], os.stat_result | None]:
    """(path, relative posix path, stat) for each content page, sorted by relative path, and
    wiki/index.md's stat (None when it is not a file)."""
    index_md = root / "wiki" / "index.md"
    try:
        index_stat = os.stat(index_md)
    except OSError:
        index_stat = None
    if index_stat is not None and not stat.S_ISREG(index_stat.st_mode):
        index_stat = None
    entries = sorted(
        ((path, rel_path, os.stat(path)) for path, rel_path in iter_page_files(root)), key=lambda entry: entry[1]
    )
    return entries, index_stat


def _stat_digest(entries, index_stat) -> str:
    digest = hashlib.sha256()
    if index_stat is not None:
        digest.update(f"index.md\0{index_stat.st_mtime_ns}\0{index_stat.st_size}\0".encode("utf-8"))
    for _, rel_path, page_stat in entries:
        digest.update(f"{rel_path}\0{page_stat.st_mtime_ns}\0{page_stat.st_size}\0".encode("utf-8"))
    return digest.hexdigest()


def fingerprint(root: Path) -> dict[str, object]:
    """Freshness key: digests over wiki/index.md plus each content page's path, mtime and size.

    `sha256` also covers every file's content (`--strict` compares it); `stat` covers only the path,
    mtime and size, so checking it reads no page (the default check in wiki_search).

    index.md is covered because --from-index sources summaries from it; a catalog edit must mark
    the artifacts stale. In the default mode the extra input only risks a harmless false-stale.
    """
    entries, index_stat = _page_stats(root)
    digest = hashlib.sha256()
    if index_stat is not None:
        index_md = root / "wiki" / "index.md"
        digest.update(f"index.md\0{index_stat.st_size}\0".encode("utf-8"))
        digest.update(hashlib.sha256(index_md.read_bytes()).digest())
    for path, rel_path, page_stat in entries:
        digest.update(f"{rel_path}\0{page_stat.st_mtime_ns}\0{page_stat.st_size}\0".encode("utf-8"))
        with open(path, "rb") as handle:
            digest.update(hashlib.sha256(handle.read()).digest())
    return {"pages": len(entries), "sha256": digest.hexdigest(), "stat": _stat_digest(entries, index_stat)}


def stat_fingerprint(root: Path) -> dict[str, object]:
    """The cheap part of `fingerprint`: page count and the path/mtime/size digest, reading no file.

    An edit that keeps a page's mtime and size goes unnoticed; `fingerprint` (wiki_search --strict)
    catches it.
    """
    entries, index_stat = _page_stats(root)
    return {"pages": len(entries), "stat": _stat_digest(entries, index_stat)}


def build_index(root: Path, errors: list[str] | None = None, from_index: bool = False) -> IndexData:
    """Build records and edges. With from_index, summaries come from wiki/index.md catalog
    entries when present, falling back to the page-derived summary (item 74)."""
    # Fingerprint first: a page edited while the index builds then reads as stale, never as fresh.
    current = fingerprint(root)
    pages = discover_pages(root, errors=errors if errors is not None else [])
    catalog = index_md_summaries(root) if from_index else {}
    slugs = {page.slug for page in pages}
    records: list[dict[str, str]] = []
    edges: dict[str, list[str]] = {}
    bodies: dict[str, str] = {}
    for page in sorted(pages, key=lambda item: item.slug):
        bodies[page.slug] = body_text(page)
        records.append(
            {
                "slug": page.slug,
                "type": page.page_type,
                "title": str(page.frontmatter.get("title", page.slug)),
                "summary": catalog.get(page.slug) or summarize(page),
                "path": page.rel_path,
            }
        )
        targets: set[str] = set()
        for link in iter_body_links(page.body):
            if not link.embed and not link.footnote and not link.target.startswith("raw/"):
                targets.add(link.target)
        for item in page.frontmatter.get("sources", []) or []:
            target = wiki_target(str(item))
            if target:
                targets.add(target)
        edges[page.slug] = sorted(target for target in targets if target in slugs and target != page.slug)
    return IndexData(records=records, edges=edges, fingerprint=current, bodies=bodies, from_index=from_index)


def connect_readonly(db_path: Path) -> sqlite3.Connection:
    """Open an on-disk index read-only. Path.as_uri() percent-encodes '#', '%' and '?', which a
    hand-built "file:" URI would treat as URI syntax (and could create a stray file elsewhere)."""
    return sqlite3.connect(db_path.as_uri() + "?mode=ro", uri=True)


def db_version(db_path: Path) -> int | None:
    """PRAGMA user_version of an on-disk index, or None when it is missing or unreadable."""
    if not db_path.is_file():
        return None
    try:
        connection = connect_readonly(db_path)
        try:
            return int(connection.execute("PRAGMA user_version").fetchone()[0])
        finally:
            connection.close()
    except sqlite3.Error:
        return None


def materialize(connection: sqlite3.Connection, data: IndexData) -> None:
    connection.execute("CREATE TABLE pages (slug TEXT PRIMARY KEY, type TEXT, title TEXT, summary TEXT, path TEXT)")
    # Default unicode61 tokenizer (remove_diacritics 1) already folds accents, so "rotacao" matches
    # "rotação". No stemming: pages are written in English, Portuguese, and Spanish.
    connection.execute("CREATE VIRTUAL TABLE pages_fts USING fts5(slug UNINDEXED, title, summary, body)")
    connection.executemany(
        "INSERT INTO pages VALUES (:slug, :type, :title, :summary, :path)",
        data.records,
    )
    connection.executemany(
        "INSERT INTO pages_fts (slug, title, summary, body) VALUES (?, ?, ?, ?)",
        [
            (record["slug"], record["title"], record["summary"], data.bodies.get(record["slug"], ""))
            for record in data.records
        ],
    )
    connection.execute(f"PRAGMA user_version = {int(INDEX_VERSION)}")
    connection.commit()


def describe_sqlite_error(exc: sqlite3.Error) -> str:
    """One-line explanation of a SQLite failure, naming the missing-FTS5 case explicitly."""
    message = " ".join(str(exc).split())
    if "fts5" in message.lower():
        return f"this Python's SQLite has no FTS5 support ({message}); use wiki/index.md and rg instead"
    return f"sqlite error: {message}"


def write_index(root: Path, data: IndexData) -> dict[str, Path]:
    """Write the three artifacts, each through a uniquely named temp file and an atomic rename.

    The database goes first and .index.json, which holds the fingerprint, last: a failure part way
    leaves the old fingerprint in place, so readers see a stale index rather than a mismatched one.
    """
    paths = artifact_paths(root)
    paths["index"].parent.mkdir(parents=True, exist_ok=True)

    fd, temp_name = tempfile.mkstemp(prefix=f".{paths['db'].name}.", suffix=".tmp", dir=paths["db"].parent)
    os.close(fd)
    temp_db = Path(temp_name)
    try:
        connection = sqlite3.connect(temp_db)
        try:
            materialize(connection, data)
        finally:
            connection.close()
        os.chmod(temp_db, 0o644)
        os.replace(temp_db, paths["db"])
    except BaseException:
        with contextlib.suppress(OSError):
            temp_db.unlink()
        raise

    graph = {"version": INDEX_VERSION, "fingerprint": data.fingerprint, "edges": data.edges}
    _replace_text(paths["graph"], json.dumps(graph, separators=(",", ":"), sort_keys=True) + "\n")
    payload = {
        "version": INDEX_VERSION,
        "fingerprint": data.fingerprint,
        "from_index": data.from_index,
        "pages": data.records,
    }
    _replace_text(paths["index"], json.dumps(payload, separators=(",", ":"), sort_keys=True) + "\n")
    return paths


def _replace_text(path: Path, text: str) -> None:
    fd, temp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
        os.chmod(temp_name, 0o644)
        os.replace(temp_name, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(temp_name)
        raise


def stored_from_index(root: Path) -> bool:
    """The `from_index` mode recorded in an existing .index.json (False when absent or unreadable)."""
    try:
        payload = json.loads(artifact_paths(root)["index"].read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return isinstance(payload, dict) and payload.get("from_index") is True


def load_index(root: Path, strict: bool = True) -> IndexData | None:
    """Return the on-disk index only when its fingerprint matches the current content pages.

    `strict=True` compares content digests, reading every page; `strict=False` compares only each
    page's path, mtime and size (and index.md's), which reads no page and misses an edit that keeps both.
    """
    paths = artifact_paths(root)
    try:
        index = json.loads(paths["index"].read_text(encoding="utf-8"))
        graph = json.loads(paths["graph"].read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not (isinstance(index, dict) and isinstance(graph, dict)):
        return None
    if index.get("version") != INDEX_VERSION or graph.get("version") != INDEX_VERSION:
        return None
    stored = index.get("fingerprint")
    if not isinstance(stored, dict) or graph.get("fingerprint") != stored:
        return None
    current = fingerprint(root) if strict else stat_fingerprint(root)
    if any(stored.get(key) != value for key, value in current.items()):
        return None
    # The JSON alone holds no page bodies: without a matching database, treat the index as stale.
    if db_version(paths["db"]) != INDEX_VERSION:
        return None
    return IndexData(
        records=index["pages"], edges=graph["edges"], fingerprint=stored, from_index=index.get("from_index") is True
    )


def artifacts_exist(root: Path) -> bool:
    return any(path.exists() for path in artifact_paths(root).values())


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Build the generated wiki search index.")
    parser.add_argument("--root", default=".", help="Repository root. Defaults to the current directory.")
    parser.add_argument(
        "--from-index",
        action="store_true",
        help="Source summaries from wiki/index.md catalog entries when present, else from the page.",
    )
    return parser.parse_args(argv)


def main(argv: list[str]) -> int:
    args = parse_args(argv)
    root = Path(args.root).resolve()
    errors: list[str] = []
    try:
        data = build_index(root, errors, from_index=args.from_index)
    except (WikiSchemaError, OSError) as exc:
        print(f"index failed: {exc}", file=sys.stderr)
        return 1
    if errors:
        print("index failed: unparseable pages; nothing written", file=sys.stderr)
        for line in errors:
            print(line, file=sys.stderr)
        return 1
    try:
        write_index(root, data)
    except sqlite3.Error as exc:
        print(f"index failed: {describe_sqlite_error(exc)}", file=sys.stderr)
        return 1
    links = sum(len(targets) for targets in data.edges.values())
    print(f"index ok: {len(data.records)} pages, {links} links")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
