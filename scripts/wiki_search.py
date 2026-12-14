#!/usr/bin/env python3
"""Search wiki pages by title, summary, and body text, follow backlinks, and find link paths.

Title and summary matches rank above body matches. A hit whose title and summary do not contain
any query term prints a short body snippet in place of the summary. A query with no hits prints
"no matches" to stderr and exits 1.

Uses wiki/.index.sqlite (FTS5) when fresh. Freshness is judged from each page's path, mtime and
size; `--strict` compares page contents instead. When the on-disk index is stale it is rebuilt and
saved back (atomically) so the next query is fast; `--no-write`, an unwritable wiki/ or an
unparseable page keeps the rebuild in memory, with a warning. Without any generated artifacts the
index is built in memory and nothing is written, so the wiki works with none at all. On a wiki of
300 pages or more that case prints a note on stderr with the command that saves an index.
"""
from __future__ import annotations

import argparse
import json
import re
import sqlite3
import sys
from collections import deque
from pathlib import Path

from wiki_index import (
    IndexData,
    artifact_paths,
    artifacts_exist,
    build_index,
    connect_readonly,
    describe_sqlite_error,
    load_index,
    materialize,
    stored_from_index,
    write_index,
)
from wiki_schema import PAGE_TYPE_DIRS, WikiSchemaError


SNIPPET_MAX_CHARS = 200
SNIPPET_TOKENS = 20
# bm25 column weights: slug (unindexed), title, summary, body. Body ranks below title and summary.
BM25_WEIGHTS = (0.0, 5.0, 1.0, 0.3)
HIT_START = "\x01"
TOKEN_RE = re.compile(r"\w+")


def open_database(root: Path, data: IndexData, from_disk: bool) -> sqlite3.Connection:
    db_path = artifact_paths(root)["db"]
    if from_disk and db_path.is_file():
        return connect_readonly(db_path)
    connection = sqlite3.connect(":memory:")
    try:
        materialize(connection, data)
    except sqlite3.Error:
        connection.close()
        raise
    return connection


STALE_WARNING = "warning: search index is stale; run wiki_index.py or pass --rebuild"
STALE_REBUILT_NOTE = "note: search index is stale; rebuilt and saved it"
# With no index on disk every query reads every page. From this many pages on, say how to save one.
LARGE_WIKI_PAGES = 300
NO_INDEX_NOTE = (
    "note: no search index on disk, so all {count} pages were read for this query; "
    "run `python3 scripts/wiki_search.py --rebuild` once to save an index and make later searches faster"
)


def load_state(
    root: Path, rebuild: bool, strict: bool = False, write: bool = True
) -> tuple[IndexData, sqlite3.Connection]:
    """(index data, connection). `strict` checks freshness by page content, not mtime and size.

    A stale on-disk index is rebuilt and written back when `write` is set and wiki/ is writable;
    otherwise (or when a page does not parse) the rebuild stays in memory, as with no index at all.
    """
    if rebuild:
        errors: list[str] = []
        data = build_index(root, errors)
        if errors:
            raise WikiSchemaError("unparseable pages; nothing written:\n" + "\n".join(errors))
        write_index(root, data)
        return data, open_database(root, data, from_disk=True)
    data = load_index(root, strict=strict)
    if data is not None:
        return data, open_database(root, data, from_disk=True)
    if not artifacts_exist(root):
        data = build_index(root)
        if write and len(data.records) >= LARGE_WIKI_PAGES:
            print(NO_INDEX_NOTE.format(count=len(data.records)), file=sys.stderr)
        return data, open_database(root, data, from_disk=False)
    if write:
        build_errors: list[str] = []
        # Keep the summary mode the stale index was built with (wiki_index.py --from-index).
        data = build_index(root, build_errors, from_index=stored_from_index(root))
        if not build_errors:
            try:
                write_index(root, data)
            except (OSError, sqlite3.Error):
                pass  # Read-only checkout or similar: fall back to the in-memory index below.
            else:
                print(STALE_REBUILT_NOTE, file=sys.stderr)
                return data, open_database(root, data, from_disk=True)
        if data.from_index:
            data = None  # The in-memory fallback has always used page-derived summaries.
    print(STALE_WARNING, file=sys.stderr)
    if data is None or not write:
        data = build_index(root)
    return data, open_database(root, data, from_disk=False)


def fts_query(query: str) -> str | None:
    tokens = TOKEN_RE.findall(query)
    if not tokens:
        return None
    return " ".join(f'"{token}"*' for token in tokens)


def search(
    connection: sqlite3.Connection, query: str, limit: int, page_type: str | None
) -> list[tuple[str, str, str]]:
    match = fts_query(query)
    if match is None:
        raise ValueError("no searchable terms in query")
    # highlight() marks matched terms in title (column 1) and summary (column 2); when neither has a
    # mark, the hit came from the body (column 3) and snippet() supplies the text to print.
    sql = (
        "SELECT p.slug, p.type, p.summary, "
        "highlight(pages_fts, 1, ?, ''), highlight(pages_fts, 2, ?, ''), "
        f"snippet(pages_fts, 3, '', '', '...', {SNIPPET_TOKENS}) "
        "FROM pages_fts JOIN pages p ON p.slug = pages_fts.slug "
        "WHERE pages_fts MATCH ?"
    )
    params: list[object] = [HIT_START, HIT_START, match]
    if page_type:
        sql += " AND p.type = ?"
        params.append(page_type)
    weights = ", ".join(str(weight) for weight in BM25_WEIGHTS)
    sql += f" ORDER BY bm25(pages_fts, {weights}) LIMIT ?"
    params.append(limit)
    hits: list[tuple[str, str, str]] = []
    for slug, kind, summary, title_marks, summary_marks, body_snippet in connection.execute(sql, params):
        if HIT_START in (title_marks or "") or HIT_START in (summary_marks or ""):
            text = summary
        else:
            text = _cap_snippet(body_snippet or "")
        hits.append((slug, kind, text[:SNIPPET_MAX_CHARS]))
    return hits


def _cap_snippet(text: str) -> str:
    text = " ".join(text.split())
    if len(text) > SNIPPET_MAX_CHARS:
        text = text[: SNIPPET_MAX_CHARS - 3].rstrip() + "..."
    return text


def backlinks(edges: dict[str, list[str]], slug: str) -> list[str]:
    return sorted(source for source, targets in edges.items() if slug in targets)


def _reconstruct_path(parents: dict[str, str | None], node: str) -> list[str]:
    path: list[str] = []
    current: str | None = node
    while current is not None:
        path.append(current)
        current = parents[current]
    return list(reversed(path))


def shortest_path(edges: dict[str, list[str]], start: str, goal: str) -> list[str] | None:
    """Breadth-first search over outbound wiki links, so the first path found is a shortest one.

    BFS expands the goal at enqueue time, skipping the rest of its distance level. Adjacency
    lists are sorted at build time, so among equal-length paths the result is deterministic;
    item 56's heapq does not apply because the graph is unweighted and a queue is exact.
    """
    parents: dict[str, str | None] = {start: None}
    queue: deque[str] = deque([start])
    while queue:
        node = queue.popleft()
        if node == goal:
            return _reconstruct_path(parents, node)
        for target in edges.get(node, []):
            if target in parents:
                continue
            parents[target] = node
            if target == goal:
                return _reconstruct_path(parents, goal)
            queue.append(target)
    return None


VALID_BENCHMARK_MODES = ("query", "backlinks", "path", "negative")


def _benchmark_item_ok(item: object) -> bool:
    if not isinstance(item, dict) or not isinstance(item.get("question"), str):
        return False
    if not isinstance(item.get("expected"), list) or not all(isinstance(x, str) for x in item["expected"]):
        return False
    mode = item.get("mode", "query")
    if mode not in VALID_BENCHMARK_MODES:
        return False
    if mode == "backlinks" and not (isinstance(item.get("target"), str) and item["target"]):
        return False
    if mode == "path":
        if not (isinstance(item.get("from"), str) and item["from"]
                and isinstance(item.get("to"), str) and item["to"]):
            return False
    if mode == "query" and "type" in item and item["type"] is not None and not isinstance(item["type"], str):
        return False
    if mode == "negative" and "type" in item and item["type"] is not None and not isinstance(item["type"], str):
        return False
    return True

def run_benchmark(connection: sqlite3.Connection, edges: dict[str, list[str]], benchmark: Path, limit: int) -> int:
    if benchmark.stat().st_size > 10 * 1024 * 1024:
        raise WikiSchemaError(f"benchmark file too large (>{10 * 1024 * 1024} bytes): {benchmark}")
    payload = json.loads(benchmark.read_text(encoding="utf-8"))
    questions = payload.get("questions") if isinstance(payload, dict) else None
    if not isinstance(questions, list) or not all(_benchmark_item_ok(item) for item in questions):
        raise WikiSchemaError(f"benchmark file must hold a `questions` list of question/expected objects: {benchmark}")
    hits = 0
    reciprocal_rank_sum = 0.0
    output_bytes = 0
    for item in questions:
        mode = item.get("mode", "query")
        expected = [str(x) for x in item["expected"]]
        if mode == "backlinks":
            returned = backlinks(edges, item["target"])
            hit = set(returned) == set(expected) if expected else not returned
            rendered = "\n".join(returned)
            reciprocal_rank_sum += 1.0 if hit else 0.0
        elif mode == "path":
            chain = shortest_path(edges, item["from"], item["to"])
            returned_list = chain if chain is not None else []
            hit = returned_list == expected
            rendered = " -> ".join(returned_list)
            reciprocal_rank_sum += 1.0 if hit else 0.0
        elif mode == "negative":
            try:
                rows = search(connection, item["question"], limit, item.get("type"))
            except ValueError:
                rows = []
            returned_slugs = [slug for slug, _, _ in rows]
            hit = not returned_slugs
            rendered = "\n".join(f"{slug} [{kind}] {summary}" for slug, kind, summary in rows)
            reciprocal_rank_sum += 1.0 if hit else 0.0
        else:  # query
            try:
                rows = search(connection, item["question"], limit, item.get("type"))
            except ValueError:
                rows = []
            returned_slugs = [slug for slug, _, _ in rows]
            returned_set = set(returned_slugs)
            if expected:
                hit = bool(returned_set & set(expected))
                rank = next((i + 1 for i, slug in enumerate(returned_slugs) if slug in expected), None)
                reciprocal_rank_sum += (1.0 / rank) if rank else 0.0
            else:
                hit = not returned_slugs
                reciprocal_rank_sum += 1.0 if hit else 0.0
            rendered = "\n".join(f"{slug} [{kind}] {summary}" for slug, kind, summary in rows)
        output_bytes += len(rendered.encode("utf-8"))
        if hit:
            hits += 1
        else:
            print(f"miss: {item['question']}")
    total = len(questions)
    print(f"hit@{limit}: {hits}/{total}")
    print(f"mrr@{limit}: {reciprocal_rank_sum / total:.4f}" if total else f"mrr@{limit}: 0.0000")
    print(f"output_bytes: {output_bytes}")
    return 0


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Search and navigate wiki pages without reading every page.")
    parser.add_argument("query", nargs="?", help="Words to search in page titles, summaries, and bodies.")
    parser.add_argument("--root", default=".", help="Repository root. Defaults to the current directory.")
    parser.add_argument("--limit", type=int, default=5, help="Maximum hits to print.")
    parser.add_argument("--type", choices=sorted(PAGE_TYPE_DIRS), help="Only return pages of this type.")
    parser.add_argument("--backlinks", metavar="SLUG", help="List pages that link to SLUG.")
    parser.add_argument("--path", nargs=2, metavar=("FROM", "TO"), help="Shortest wiki-link chain from FROM to TO.")
    parser.add_argument("--rebuild", action="store_true", help="Rebuild wiki/.index.* artifacts before searching.")
    parser.add_argument(
        "--strict",
        action="store_true",
        help=(
            "Judge index freshness by page content (reads every page) instead of path, mtime and size. "
            "Catches an edit that keeps a page's mtime and size."
        ),
    )
    parser.add_argument(
        "--no-write",
        action="store_true",
        help=(
            "Never write wiki/.index.*: a stale index is rebuilt in memory only, with a warning. "
            "For read-only use; without it a stale index is rebuilt and saved."
        ),
    )
    parser.add_argument("--benchmark", metavar="FILE", help="Score hit@LIMIT over a benchmark JSON file.")
    return parser.parse_args(argv)


def main(argv: list[str]) -> int:
    args = parse_args(argv)
    root = Path(args.root).resolve()
    if not any((args.query, args.backlinks, args.path, args.benchmark, args.rebuild)):
        print("give a query, --backlinks, --path, --benchmark, or --rebuild", file=sys.stderr)
        return 2
    try:
        data, connection = load_state(root, args.rebuild, strict=args.strict, write=not args.no_write)
    except (WikiSchemaError, OSError) as exc:
        print(f"search failed: {exc}", file=sys.stderr)
        return 1
    except sqlite3.Error as exc:
        print(f"search failed: {describe_sqlite_error(exc)}", file=sys.stderr)
        return 1

    try:
        return _run(args, data, connection)
    except sqlite3.Error as exc:
        print(f"search failed: {describe_sqlite_error(exc)}", file=sys.stderr)
        return 1
    finally:
        connection.close()


def _run(args: argparse.Namespace, data: IndexData, connection: sqlite3.Connection) -> int:
    if args.benchmark:
        try:
            return run_benchmark(connection, data.edges, Path(args.benchmark), args.limit)
        except (WikiSchemaError, OSError, json.JSONDecodeError) as exc:
            print(f"benchmark failed: {exc}", file=sys.stderr)
            return 2
    if args.backlinks:
        if args.backlinks not in data.edges:
            print(f"unknown slug: {args.backlinks}", file=sys.stderr)
            return 1
        for slug in backlinks(data.edges, args.backlinks):
            print(slug)
        return 0
    if args.path:
        start, goal = args.path
        unknown = [slug for slug in (start, goal) if slug not in data.edges]
        if unknown:
            print(f"unknown slug: {unknown[0]}", file=sys.stderr)
            return 1
        chain = shortest_path(data.edges, start, goal)
        if chain is None:
            print(f"no path: {start} -> {goal}")
            return 1
        print(" -> ".join(chain))
        return 0
    if args.query:
        try:
            hits = search(connection, args.query, args.limit, args.type)
        except ValueError as exc:
            print(str(exc), file=sys.stderr)
            return 2
        if not hits:
            print("no matches", file=sys.stderr)
            return 1
        for slug, kind, summary in hits:
            print(f"{slug} [{kind}] {summary}")
        return 0
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
