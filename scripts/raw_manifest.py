#!/usr/bin/env python3
"""List raw/ files with digests and first headings, and check candidates for duplicates.

The manifest is written to wiki/.manifest.json (generated, git-ignored). raw/ is only ever read.
Duplicate detection compares normalized text (casefolded, whitespace collapsed), so the same article
under two URLs with different formatting is still caught.
"""
from __future__ import annotations

import argparse
import codecs
import hashlib
import json
import sys
from pathlib import Path

from wiki_schema import atomic_write_text


MANIFEST_VERSION = 1
MANIFEST_NAME = ".manifest.json"
# Files are hashed in chunks of this many bytes, so a large raw file is never held in memory whole.
CHUNK_SIZE = 1024 * 1024


def normalize_text(text: str) -> str:
    return " ".join(text.casefold().split())


def normalized_digest(data: bytes) -> str:
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return hashlib.sha256(data).hexdigest()
    return hashlib.sha256(normalize_text(text).encode("utf-8")).hexdigest()


def first_heading(data: bytes) -> str | None:
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return None
    for line in text.splitlines():
        if line.startswith("# "):
            return line[2:].strip()
    return None


class _StreamDigest:
    """Incremental `sha256`, `normalized_digest` and `first_heading` over a file read in chunks.

    Gives the same results as the whole-file functions: text is decoded as strict UTF-8 (a decode
    error anywhere makes the normalized digest the exact one and the heading None), casefolded and
    split on whitespace (a token cut by a chunk boundary is joined without a space), and scanned line
    by line for the first `# ` heading with the partial last line carried over.
    """

    def __init__(self) -> None:
        self.size = 0
        self.exact = hashlib.sha256()
        self.normal = hashlib.sha256()
        self.decoder = codecs.getincrementaldecoder("utf-8")()
        self.text_ok = True
        self.in_token = False
        self.wrote_token = False
        self.heading: str | None = None
        self.heading_done = False
        self.line_carry = ""
        self.skip_line = False

    def update(self, chunk: bytes, final: bool = False) -> None:
        self.size += len(chunk)
        self.exact.update(chunk)
        if not self.text_ok:
            return
        try:
            text = self.decoder.decode(chunk, final)
        except UnicodeDecodeError:
            self.text_ok = False
            return
        self._normalize(text)
        self._scan_heading(text, final)

    def _normalize(self, text: str) -> None:
        # str.casefold() and str.split() both work character by character, so they can run per chunk.
        # Only whether the previous chunk ended inside a token is carried, never the token itself.
        text = text.casefold()
        if not text:
            return
        tokens = text.split()
        if tokens:
            continues = self.in_token and not text[0].isspace()
            separator = "" if continues or not self.wrote_token else " "
            self.normal.update((separator + " ".join(tokens)).encode("utf-8"))
            self.wrote_token = True
        self.in_token = not text[-1].isspace()

    def _scan_heading(self, text: str, final: bool) -> None:
        if self.heading_done:
            return
        lines = (self.line_carry + text).splitlines(keepends=True)
        self.line_carry = ""
        if not final and lines and lines[-1].splitlines() == [lines[-1]]:
            self.line_carry = lines.pop()  # No line break yet: the line may continue in the next chunk.
        for line in lines:
            if self.skip_line:
                self.skip_line = False  # The rest of a long line already known not to be a heading.
                continue
            content = line.splitlines()[0]
            if content.startswith("# "):
                self.heading = content[2:].strip()
                self.heading_done = True
                return
        if self.skip_line:
            self.line_carry = ""
        elif len(self.line_carry) >= 2 and not self.line_carry.startswith("# "):
            # Not a heading whatever follows, so keep no text: a file with no line breaks stays small.
            self.line_carry = ""
            self.skip_line = True

    def result(self) -> tuple[int, str, str, str | None]:
        """(size, sha256, normalized sha256, first heading)."""
        exact = self.exact.hexdigest()
        if not self.text_ok:
            return self.size, exact, exact, None
        return self.size, exact, self.normal.hexdigest(), self.heading


def file_digests(path: Path, chunk_size: int = CHUNK_SIZE) -> tuple[int, str, str, str | None]:
    """(size, sha256, normalized sha256, first heading) of a file, read `chunk_size` bytes at a time.

    Equal to `len(data)`, `sha256(data)`, `normalized_digest(data)` and `first_heading(data)`.
    """
    stream = _StreamDigest()
    with path.open("rb") as handle:
        while True:
            chunk = handle.read(chunk_size)
            if not chunk:
                stream.update(b"", final=True)
                break
            stream.update(chunk)
    return stream.result()


def manifest_entry(path: Path, rel_path: str) -> dict[str, object]:
    size, exact, normal, heading = file_digests(path)
    return {
        "path": rel_path,
        "size": size,
        "sha256": exact,
        "normalized_sha256": normal,
        "first_heading": heading,
    }


def build_manifest(root: Path) -> list[dict[str, object]]:
    raw_root = root / "raw"
    entries = [
        manifest_entry(path, path.relative_to(root).as_posix())
        for path in sorted(raw_root.rglob("*"))
        if path.is_file() and not any(part.startswith(".") for part in path.relative_to(raw_root).parts)
    ]
    return entries


def write_manifest(root: Path, entries: list[dict[str, object]]) -> Path:
    path = root / "wiki" / MANIFEST_NAME
    payload = {"version": MANIFEST_VERSION, "files": entries}
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_text(path, json.dumps(payload, separators=(",", ":"), sort_keys=True) + "\n")
    return path


def find_duplicates(entries: list[dict[str, object]], candidate: bytes) -> list[str]:
    return matching_entries(entries, hashlib.sha256(candidate).hexdigest(), normalized_digest(candidate))


def matching_entries(entries: list[dict[str, object]], exact: str, normal: str) -> list[str]:
    """Paths of entries whose exact or normalized digest equals the candidate's."""
    return [
        str(entry["path"])
        for entry in entries
        if entry.get("sha256") == exact or entry.get("normalized_sha256") == normal
    ]


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Manifest of raw/ files and duplicate check for candidates.")
    parser.add_argument("--root", default=".", help="Repository root. Defaults to the current directory.")
    parser.add_argument("--check", metavar="FILE", help="Report raw/ files that duplicate FILE; exit 1 on a match.")
    return parser.parse_args(argv)


def main(argv: list[str]) -> int:
    args = parse_args(argv)
    root = Path(args.root).resolve()
    if args.check:
        entries = build_manifest(root)
        _, exact, normal, _ = file_digests(Path(args.check))
        duplicates = matching_entries(entries, exact, normal)
        if duplicates:
            for path in duplicates:
                print(f"duplicate of {path}")
            return 1
        print("no duplicate in raw/")
        return 0

    entries = build_manifest(root)
    write_manifest(root, entries)
    print(f"manifest ok: {len(entries)} raw files")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
