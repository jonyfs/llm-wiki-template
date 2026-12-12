from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPT_PATH = REPO_ROOT / "scripts" / "lint.py"
FIXTURES_ROOT = REPO_ROOT / "tests" / "fixtures"

# The raw text is hard-wrapped and uses a straight apostrophe, so the tests also cover normalization.
RAW_TEXT = """# Alpha study

The fixture reports that key rotation reduced exposure windows
in every simulated deployment we tested.

Operators said: "Rotation is cheap when it's automated."

Results were mixed for long-lived sessions, and the authors call for further measurement.
"""
ORIGINAL_FOOTNOTE = "[^1]: [[raw/alpha.md]], general discussion."


class VerbatimQuoteTests(unittest.TestCase):
    def setUp(self) -> None:
        temp_dir = Path(tempfile.mkdtemp(prefix="lint-quotes-"))
        self.addCleanup(lambda: shutil.rmtree(temp_dir, ignore_errors=True))
        shutil.copytree(FIXTURES_ROOT / "lint_valid_research", temp_dir, dirs_exist_ok=True)
        self.root = temp_dir
        self.source = self.root / "wiki" / "sources" / "alpha-source.md"
        raw = self.root / "raw" / "alpha.md"
        raw.write_text(RAW_TEXT, encoding="utf-8")
        digest = hashlib.sha256(raw.read_bytes()).hexdigest()
        text = re.sub(r'raw_sha256: "[0-9a-f]{64}"', f'raw_sha256: "{digest}"', self.source.read_text(encoding="utf-8"))
        self.source.write_text(text, encoding="utf-8")

    def set_footnote(self, footnote: str, path: Path | None = None) -> None:
        path = path or self.source
        text = path.read_text(encoding="utf-8")
        self.assertIn(ORIGINAL_FOOTNOTE, text)
        path.write_text(text.replace(ORIGINAL_FOOTNOTE, footnote), encoding="utf-8")

    def run_lint(self, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, str(SCRIPT_PATH), "--root", str(self.root), "--no-cache", "--format", "json", *args],
            capture_output=True,
            text=True,
            check=False,
        )

    def quote_violations(self, *args: str) -> list[str]:
        result = self.run_lint(*args)
        self.assertIn(result.returncode, (0, 1), msg=result.stderr)
        violations = json.loads(result.stdout)["violations"]
        quote_errors = [item for item in violations if "quote not found" in item]
        self.assertEqual(result.returncode, 1 if violations else 0)
        return quote_errors

    def test_valid_fixture_without_quotes_still_passes(self) -> None:
        self.assertEqual(self.run_lint().returncode, 0)

    def test_matching_quote_passes(self) -> None:
        self.set_footnote('[^1]: [[raw/alpha.md]], first paragraph: "key rotation reduced exposure windows"')

        self.assertEqual(self.quote_violations(), [])
        self.assertEqual(self.run_lint().returncode, 0)

    def test_fabricated_quote_is_an_error_with_a_60_character_excerpt(self) -> None:
        quote = "key rotation eliminated every exposure window in all of the production deployments"
        self.set_footnote(f'[^1]: [[raw/alpha.md]], first paragraph: "{quote}"')

        errors = self.quote_violations()

        self.assertEqual(errors, [f"wiki/sources/alpha-source.md: quote not found in `raw/alpha.md`: {quote[:60]}"])

    def test_text_output_names_the_page_and_raw_file(self) -> None:
        self.set_footnote('[^1]: [[raw/alpha.md]], first paragraph: "a sentence that the raw file never says"')

        result = subprocess.run(
            [sys.executable, str(SCRIPT_PATH), "--root", str(self.root), "--no-cache"],
            capture_output=True,
            text=True,
            check=False,
        )

        self.assertEqual(result.returncode, 1)
        self.assertIn(
            "wiki/sources/alpha-source.md\n  - quote not found in `raw/alpha.md`: a sentence that the raw file never says",
            result.stderr,
        )

    def test_curly_quotes_apostrophes_and_whitespace_are_normalized(self) -> None:
        # Curly outer quotes, a curly apostrophe, extra spaces, and a quote that spans a raw line break.
        self.set_footnote(
            "[^1]: [[raw/alpha.md]], operators: “Rotation is cheap when it’s   automated.” "
            "and “exposure windows in every simulated deployment”"
        )

        self.assertEqual(self.quote_violations(), [])

    def test_quote_after_a_second_raw_link_is_checked_against_that_file(self) -> None:
        (self.root / "raw" / "beta-notes.md").write_text("Beta notes.\n\nSessions were rotated every ninety days.\n", encoding="utf-8")
        self.set_footnote(
            '[^1]: [[raw/alpha.md]], first paragraph: "key rotation reduced exposure windows"; '
            '[[raw/beta-notes.md]], notes: "Sessions were rotated every ninety days"'
        )

        self.assertEqual(self.quote_violations("--limit", "0"), [])

    def test_fabricated_quote_after_a_second_raw_link_names_that_file(self) -> None:
        (self.root / "raw" / "beta-notes.md").write_text("Beta notes.\n", encoding="utf-8")
        self.set_footnote(
            '[^1]: [[raw/alpha.md]], first paragraph: "key rotation reduced exposure windows"; '
            '[[raw/beta-notes.md]], notes: "Sessions were rotated every ninety days"'
        )

        errors = self.quote_violations("--limit", "0")

        self.assertEqual(
            errors,
            ["wiki/sources/alpha-source.md: quote not found in `raw/beta-notes.md`: Sessions were rotated every ninety days"],
        )

    def test_curly_quote_that_is_fabricated_is_reported(self) -> None:
        self.set_footnote("[^1]: [[raw/alpha.md]], operators: “Rotation is expensive even when automated”")

        self.assertEqual(len(self.quote_violations()), 1)

    def test_case_differences_are_not_verbatim(self) -> None:
        self.set_footnote('[^1]: [[raw/alpha.md]], first paragraph: "KEY ROTATION REDUCED EXPOSURE WINDOWS"')

        self.assertEqual(len(self.quote_violations()), 1)

    def test_ellipsis_quote_is_checked_piece_by_piece_in_order(self) -> None:
        for ellipsis in ("...", "…", "[...]", "[…]"):
            with self.subTest(ellipsis=ellipsis):
                self.setUp()
                self.set_footnote(
                    f'[^1]: [[raw/alpha.md]], passim: "key rotation reduced exposure {ellipsis} call for further measurement"'
                )
                self.assertEqual(self.quote_violations(), [])

    def test_ellipsis_pieces_out_of_order_are_reported(self) -> None:
        self.set_footnote(
            '[^1]: [[raw/alpha.md]], passim: "call for further measurement ... key rotation reduced exposure"'
        )

        self.assertEqual(len(self.quote_violations()), 1)

    def test_ellipsis_with_a_fabricated_piece_is_reported(self) -> None:
        self.set_footnote(
            '[^1]: [[raw/alpha.md]], passim: "key rotation reduced exposure ... and every operator agreed with it"'
        )

        self.assertEqual(len(self.quote_violations()), 1)

    def test_short_quoted_word_is_ignored(self) -> None:
        self.set_footnote('[^1]: [[raw/alpha.md]], the "Methods" part and the "short one" too.')

        self.assertEqual(self.quote_violations(), [])

    def test_trailing_punctuation_inside_the_quote_is_ignored(self) -> None:
        self.set_footnote('[^1]: [[raw/alpha.md]], first paragraph: "key rotation reduced exposure windows,"')

        self.assertEqual(self.quote_violations(), [])

    def test_quote_inside_code_span_is_ignored(self) -> None:
        self.set_footnote('[^1]: [[raw/alpha.md]], key `"a long string that is not in the raw file"`.')

        self.assertEqual(self.quote_violations(), [])

    def test_footnote_without_a_leading_raw_link_is_not_checked(self) -> None:
        self.set_footnote('[^1]: See "a long string that is not in the raw file" in [[raw/alpha.md]].')

        self.assertEqual(self.quote_violations(), [])

    def test_binary_raw_file_is_skipped(self) -> None:
        (self.root / "raw" / "scan.pdf").write_bytes(b"%PDF-1.4\n\x00\xff\xfe binary body\n")
        concept = self.root / "wiki" / "concepts" / "key-rotation.md"
        text = concept.read_text(encoding="utf-8")
        text = text.replace('  - "[[wireguard]]"\n', '  - "[[wireguard]]"\n  - "[[raw/scan.pdf]]"\n')
        text = text.replace(
            "Key rotation understanding.\n",
            "Key rotation understanding.[^1]\n\n"
            '[^1]: [[raw/scan.pdf]], page 4: "a long quotation that only the scanned PDF could confirm"\n',
        )
        concept.write_text(text, encoding="utf-8")

        result = self.run_lint()

        report = json.loads(result.stdout)
        self.assertEqual([item for item in report["violations"] if "quote not found" in item], [])
        self.assertEqual(result.returncode, 0, msg=report["violations"])

    def test_undecodable_text_raw_file_is_skipped(self) -> None:
        (self.root / "raw" / "latin1.txt").write_bytes("Caf\xe9 notes written in Latin-1 encoding.".encode("latin-1"))
        concept = self.root / "wiki" / "concepts" / "key-rotation.md"
        text = concept.read_text(encoding="utf-8")
        text = text.replace('  - "[[wireguard]]"\n', '  - "[[wireguard]]"\n  - "[[raw/latin1.txt]]"\n')
        text = text.replace(
            "Key rotation understanding.\n",
            "Key rotation understanding.[^1]\n\n"
            '[^1]: [[raw/latin1.txt]], line 1: "a quotation that cannot be checked here"\n',
        )
        concept.write_text(text, encoding="utf-8")

        self.assertEqual(self.quote_violations(), [])

    def test_claims_ledger_quotes_are_checked(self) -> None:
        text = self.source.read_text(encoding="utf-8").rstrip("\n")
        self.source.write_text(
            text
            + "\n\n## Claims ledger\n"
            + '- C1: Operators found that "Rotation is cheap when it\'s automated." [[raw/alpha.md]]\n'
            + '- C2: The paper says "rotation removed every exposure window" outright. [[raw/alpha.md]]\n',
            encoding="utf-8",
        )

        errors = self.quote_violations()

        self.assertEqual(
            errors,
            ["wiki/sources/alpha-source.md: quote not found in `raw/alpha.md`: rotation removed every exposure window"],
        )

    def test_changed_only_checks_quotes_on_changed_pages(self) -> None:
        git = ["git", "-c", "user.email=test@example.com", "-c", "user.name=test"]
        subprocess.run(["git", "init", "-q"], cwd=self.root, check=True)
        subprocess.run(["git", "add", "wiki", "raw"], cwd=self.root, check=True)
        subprocess.run([*git, "commit", "-qm", "init"], cwd=self.root, check=True)
        self.set_footnote('[^1]: [[raw/alpha.md]], first paragraph: "a sentence that the raw file never says"')

        errors = self.quote_violations("--changed-only")

        self.assertEqual(
            errors, ["wiki/sources/alpha-source.md: quote not found in `raw/alpha.md`: a sentence that the raw file never says"]
        )

    def test_help_documents_the_quote_check(self) -> None:
        result = subprocess.run([sys.executable, str(SCRIPT_PATH), "--help"], capture_output=True, text=True, check=False)

        self.assertEqual(result.returncode, 0)
        self.assertIn("verbatim quotes", result.stdout)
        self.assertIn("quote not found in `raw/x.md`", result.stdout)


if __name__ == "__main__":
    unittest.main()
