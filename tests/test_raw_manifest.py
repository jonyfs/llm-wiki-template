from __future__ import annotations

import hashlib
import json
import random
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock


REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPT_PATH = REPO_ROOT / "scripts" / "raw_manifest.py"
sys.path.insert(0, str(REPO_ROOT / "scripts"))

import raw_manifest  # noqa: E402


class RawManifestTests(unittest.TestCase):
    def make_root(self) -> Path:
        root = Path(tempfile.mkdtemp(prefix="manifest-"))
        self.addCleanup(lambda: shutil.rmtree(root, ignore_errors=True))
        (root / "raw" / "assets").mkdir(parents=True)
        (root / "wiki").mkdir()
        (root / "raw" / "alpha.md").write_text("# Alpha Title\n\nBody text about Alpha.\n", encoding="utf-8")
        (root / "raw" / "assets" / "chart.png").write_bytes(b"\x89PNG\r\n\x1a\n\x00binary")
        return root

    def run_manifest(self, root: Path, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, str(SCRIPT_PATH), "--root", str(root), *args],
            capture_output=True,
            text=True,
            check=False,
        )

    def test_manifest_lists_each_raw_file_with_digest_size_and_first_heading(self) -> None:
        root = self.make_root()

        entries = {entry["path"]: entry for entry in raw_manifest.build_manifest(root)}

        alpha = entries["raw/alpha.md"]
        self.assertEqual(alpha["first_heading"], "Alpha Title")
        self.assertEqual(alpha["size"], (root / "raw" / "alpha.md").stat().st_size)
        self.assertEqual(len(alpha["sha256"]), 64)
        self.assertIsNone(entries["raw/assets/chart.png"]["first_heading"])

    def test_manifest_is_written_under_wiki_and_raw_is_untouched(self) -> None:
        root = self.make_root()
        before = sorted((path.relative_to(root).as_posix(), path.read_bytes()) for path in (root / "raw").rglob("*") if path.is_file())

        result = self.run_manifest(root)

        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertIn("manifest ok: 2 raw files", result.stdout)
        payload = json.loads((root / "wiki" / ".manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(len(payload["files"]), 2)
        after = sorted((path.relative_to(root).as_posix(), path.read_bytes()) for path in (root / "raw").rglob("*") if path.is_file())
        self.assertEqual(before, after)

    def test_normalized_digest_ignores_case_and_whitespace(self) -> None:
        first = raw_manifest.normalized_digest(b"Alpha   Title\n\nBody")
        second = raw_manifest.normalized_digest(b"  alpha title body  ")

        self.assertEqual(first, second)

    STREAM_CASES = (
        b"",
        b"   \n\t ",
        b"#",
        b"# ",
        b"# Title",
        b"\xef\xbb\xbf# BOM heading\nbody\n",
        b"intro line\r\n# CRLF Heading\r\nnext\r\n",
        b"text\r# CR heading\rmore",
        "caf\u00e9 \u00e9t\u00e9 \U0001f600 # not heading\n# H\u00e9ading \u00df\n".encode("utf-8"),
        "line\u2028# after LS\u2029para\x85# after NEL\n".encode("utf-8"),
        "Stra\u00dfe STRASSE \u03a3\u03c3\u03c2 \u00a0nbsp\u3000ideographic".encode("utf-8"),
        b"# Heading first\nthen a bad byte \xff here\n",
        b"no heading, bad tail \xe2\x82",
        b"#not a heading\n #  indented\n## level two\n# Real one  \n",
        b"x" * 50 + b"\n# After a long line\n",
        b"\x89PNG\r\n\x1a\n\x00binary",
    )

    def assert_stream_matches(self, data: bytes, chunk_sizes=(1, 2, 3, 7, 64, raw_manifest.CHUNK_SIZE)) -> None:
        temp_dir = Path(tempfile.mkdtemp(prefix="manifest-stream-"))
        self.addCleanup(lambda: shutil.rmtree(temp_dir, ignore_errors=True))
        path = temp_dir / "file.bin"
        path.write_bytes(data)
        expected = (
            len(data),
            hashlib.sha256(data).hexdigest(),
            raw_manifest.normalized_digest(data),
            raw_manifest.first_heading(data),
        )
        for size in chunk_sizes:
            self.assertEqual(raw_manifest.file_digests(path, chunk_size=size), expected, msg=f"{data[:40]!r} chunk {size}")

    def test_chunked_digests_match_whole_file_functions(self) -> None:
        for data in self.STREAM_CASES:
            self.assert_stream_matches(data)

    def test_chunked_digests_match_on_random_text(self) -> None:
        rng = random.Random(1234)
        alphabet = ["a", "B", "#", " ", "\n", "\r", "\t", "\u00e9", "\u00df", "\u2028", "\x85", "\U0001f600", "\u3000"]
        for _ in range(150):
            text = "".join(rng.choice(alphabet) for _ in range(rng.randint(0, 40)))
            data = text.encode("utf-8")
            if rng.random() < 0.2:
                position = rng.randint(0, len(data))
                data = data[:position] + b"\xff" + data[position:]
            self.assert_stream_matches(data, chunk_sizes=(1, 2, 3, 5))

    def test_manifest_entry_reads_in_chunks(self) -> None:
        root = self.make_root()
        path = root / "raw" / "alpha.md"
        reads: list[int] = []
        original_open = Path.open

        def tracking_open(self_path, *args, **kwargs):
            handle = original_open(self_path, *args, **kwargs)
            original_read = handle.read

            def read(size=-1):
                reads.append(size)
                return original_read(size)

            handle.read = read
            return handle

        with mock.patch.object(Path, "open", tracking_open):
            entry = raw_manifest.manifest_entry(path, "raw/alpha.md")

        self.assertEqual(entry["first_heading"], "Alpha Title")
        self.assertTrue(reads)
        self.assertTrue(all(size == raw_manifest.CHUNK_SIZE for size in reads), msg=reads)

    def test_check_reports_duplicate_of_existing_raw_file(self) -> None:
        root = self.make_root()
        self.run_manifest(root)
        candidate = root / "candidate.md"
        candidate.write_text("# ALPHA   title\nbody TEXT about alpha.\n", encoding="utf-8")

        result = self.run_manifest(root, "--check", str(candidate))

        self.assertEqual(result.returncode, 1)
        self.assertIn("duplicate of raw/alpha.md", result.stdout)

    def test_check_passes_for_new_content(self) -> None:
        root = self.make_root()
        candidate = root / "candidate.md"
        candidate.write_text("Something else entirely.\n", encoding="utf-8")

        result = self.run_manifest(root, "--check", str(candidate))

        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertIn("no duplicate", result.stdout)

    def test_check_ignores_stale_manifest_when_raw_changed(self) -> None:
        root = self.make_root()
        self.run_manifest(root)
        (root / "raw" / "alpha.md").write_text("Changed after manifest.\n", encoding="utf-8")
        candidate = root / "candidate.md"
        candidate.write_text("# Alpha Title\n\nBody text about Alpha.\n", encoding="utf-8")

        result = self.run_manifest(root, "--check", str(candidate))

        self.assertEqual(result.returncode, 0, msg=result.stdout)
        self.assertIn("no duplicate", result.stdout)


if __name__ == "__main__":
    unittest.main()
