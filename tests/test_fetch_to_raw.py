from __future__ import annotations

import contextlib
import hashlib
import io
import re
import select
import shutil
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock


REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPT_PATH = REPO_ROOT / "scripts" / "fetch_to_raw.py"
sys.path.insert(0, str(REPO_ROOT / "scripts"))

import fetch_to_raw  # noqa: E402


ARTICLE = b"""<!doctype html><html><head><title>Spaced Repetition, Explained!</title>
<script>alert(1)</script></head><body><nav>Menu</nav>
<article><h1>Spaced Repetition</h1><p>Review material at growing intervals.</p></article>
<footer>Copyright</footer></body></html>"""
LATIN1_PAGE = (
    '<html><head><meta charset="iso-8859-1"><title>Rota\u00e7\u00e3o de chaves</title></head>'
    "<body><article><p>A rota\u00e7\u00e3o reduz a exposi\u00e7\u00e3o.</p></article></body></html>"
).encode("iso-8859-1")
PNG_A = b"\x89PNG\r\n\x1a\n" + b"picture a"
PNG_B = b"\x89PNG\r\n\x1a\n" + b"picture b"
GALLERY = b"""<html><head><title>Gallery</title></head><body><nav><img src="/img/menu.png"></nav>
<article><p>Before.</p><img src="/img/a.png" alt="First chart"><p>Middle.</p>
<img src="img/b.png"><img src="/img/a.png"><img src="data:image/png;base64,AAAA"><img src="/img/gone.png">
<img src="/notes.txt"><p>Literal LLMWIKIIMAGE0TOKEN stays.</p><p>After.</p></article></body></html>"""
TRICKY = b"""<html><head><title>Tricky</title></head><body><article><p>Start.</p>
<img alt="a > b (c)" src="/img/b.png"><img src="/no\x1b[31mRED.png"><img src="/x ]] ![[raw/assets/planted.png">
<p>End.</p></article></body></html>"""
PDF = b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\nbinary pdf body\n%%EOF\n"


class _Handler(BaseHTTPRequestHandler):
    hits: dict[str, int] = {}
    proxied: list[tuple[str, str | None]] = []

    def do_CONNECT(self) -> None:  # noqa: N802 - http.server naming
        _Handler.proxied.append(("CONNECT " + self.path, self.headers.get("Proxy-Authorization")))
        self._send(403, b"", None)

    def log_message(self, format: str, *args: object) -> None:  # noqa: A002 - silence the server
        pass

    def _send(self, status: int, body: bytes, content_type: str | None, extra: dict[str, str] | None = None) -> None:
        self.send_response(status)
        if content_type:
            self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        for key, value in (extra or {}).items():
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:  # noqa: N802 - http.server naming
        path = self.path.split("?", 1)[0]
        if path.startswith("http://"):
            # Absolute request line: this server is being used as a proxy.
            _Handler.proxied.append((path, self.headers.get("Proxy-Authorization")))
            path = "/" + path.split("/", 3)[3]
        _Handler.hits[path] = _Handler.hits.get(path, 0) + 1
        if path == "/gallery":
            self._send(200, GALLERY, "text/html; charset=utf-8")
            return
        if path == "/tricky":
            self._send(200, TRICKY, "text/html; charset=utf-8")
            return
        if path in {"/img/a.png", "/img/b.png", "/img/menu.png"}:
            self._send(200, PNG_B if path == "/img/b.png" else PNG_A, "image/png")
            return
        if path == "/article":
            self._send(200, ARTICLE, "text/html; charset=utf-8")
        elif path == "/other-article":
            self._send(200, ARTICLE.replace(b"growing", b"widening"), "text/html")
        elif path == "/article-mirror":
            self._send(200, ARTICLE, "text/html; charset=utf-8")
        elif path == "/latin1":
            self._send(200, LATIN1_PAGE, "text/html")
        elif path == "/undecodable":
            self._send(200, b"<html><head><title>Broken</title></head><body><p>caf\xe9 \xff\xfe</p></body></html>", "text/html")
        elif path == "/caf%C3%A9":
            self._send(200, b"accented path\n", "text/plain; charset=utf-8")
        elif path == "/redirect-accented":
            # Raw UTF-8 bytes in the header, as some servers send them.
            self._send(302, b"", None, {"Location": "/caf\u00e9".encode("utf-8").decode("latin-1")})
        elif path == "/redirect":
            self._send(302, b"", None, {"Location": "/article"})
        elif path == "/redirect-ftp":
            self._send(302, b"", None, {"Location": "ftp://example.org/file"})
        elif path == "/redirect-elsewhere":
            port = self.server.server_address[1]
            self._send(302, b"", None, {"Location": f"http://127.0.0.2:{port}/article"})
        elif path == "/missing":
            self._send(404, b"not here", "text/plain")
        elif path == "/big":
            self._send(200, b"x" * 4096, "text/plain")
        elif path == "/notes.txt":
            self._send(200, b"plain notes\n", "text/plain; charset=utf-8")
        elif path == "/paper.pdf":
            self._send(200, PDF, "application/pdf")
        elif path == "/blob":
            self._send(200, b"\x00\x01", "application/octet-stream")
        elif path == "/trickle":
            self.send_response(200)
            self.send_header("Content-Type", "text/plain")
            self.send_header("Content-Length", "100000")
            self.end_headers()
            for _ in range(40):
                try:
                    self.wfile.write(b"x")
                    self.wfile.flush()
                except OSError:
                    return
                time.sleep(0.25)
        elif path == "/limited":
            if _Handler.hits[path] == 1:
                self._send(429, b"slow down", "text/plain", {"Retry-After": "0"})
            else:
                self._send(200, b"after retry\n", "text/plain")
        else:
            self._send(404, b"", "text/plain")


class FetchToRawTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.base = f"http://127.0.0.1:{cls.server.server_address[1]}"

    @classmethod
    def tearDownClass(cls) -> None:
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=5)

    def setUp(self) -> None:
        _Handler.hits = {}
        _Handler.proxied = []

    def make_root(self) -> Path:
        root = Path(tempfile.mkdtemp(prefix="fetch-raw-"))
        self.addCleanup(lambda: shutil.rmtree(root, ignore_errors=True))
        (root / "raw").mkdir()
        (root / "wiki").mkdir()
        return root

    def run_fetch(self, root: Path, *args: str, allow_private: bool = True) -> subprocess.CompletedProcess[str]:
        command = [sys.executable, str(SCRIPT_PATH), *args, "--root", str(root), "--timeout", "10"]
        if allow_private:
            command.append("--allow-private")
        return subprocess.run(command, capture_output=True, text=True, check=False, timeout=60)

    @staticmethod
    def values(stdout: str) -> dict[str, str]:
        lines = stdout.strip().splitlines()
        values = {"path": lines[0].split(" ", 1)[1] if lines else ""}
        for line in lines[1:]:
            key, _, value = line.partition(": ")
            values[key] = value
        return values

    def raw_files(self, root: Path) -> list[str]:
        return sorted(path.relative_to(root).as_posix() for path in (root / "raw").rglob("*") if path.is_file())

    def test_html_page_is_saved_as_markdown_with_header_and_frontmatter_values(self) -> None:
        root = self.make_root()

        result = self.run_fetch(root, f"{self.base}/article")

        self.assertEqual(result.returncode, 0, msg=result.stderr)
        values = self.values(result.stdout)
        self.assertEqual(values["path"], "raw/spaced-repetition-explained.md")
        self.assertTrue(result.stdout.startswith("wrote raw/spaced-repetition-explained.md\n"))
        self.assertEqual(values["canonical_url"], f"{self.base}/article")
        self.assertRegex(values["fetched_at"], r"^\d{4}-\d{2}-\d{2}$")
        self.assertEqual(values["http_status"], "200")
        text = (root / values["path"]).read_text(encoding="utf-8")
        self.assertTrue(text.startswith("# Spaced Repetition, Explained!\n\n"))
        self.assertIn(f"Source: {self.base}/article\n", text)
        self.assertIn(f"Fetched: {values['fetched_at']}\n", text)
        self.assertIn("Review material at growing intervals.", text)
        for boilerplate in ("alert(1)", "Menu", "Copyright"):
            self.assertNotIn(boilerplate, text)

    def test_raw_sha256_equals_hash_of_saved_file(self) -> None:
        root = self.make_root()

        result = self.run_fetch(root, f"{self.base}/paper.pdf", "--subject", "papers")

        self.assertEqual(result.returncode, 0, msg=result.stderr)
        values = self.values(result.stdout)
        self.assertEqual(values["path"], "raw/papers/paper.pdf")
        saved = (root / values["path"]).read_bytes()
        self.assertEqual(saved, PDF)
        self.assertEqual(values["raw_sha256"], hashlib.sha256(saved).hexdigest())

    def test_keep_html_saves_original_bytes_without_header(self) -> None:
        root = self.make_root()

        result = self.run_fetch(root, f"{self.base}/article", "--keep-html", "--name", "spacing")

        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertEqual((root / "raw" / "spacing.html").read_bytes(), ARTICLE)

    def test_plain_text_is_saved_as_is_with_txt_extension(self) -> None:
        root = self.make_root()

        result = self.run_fetch(root, f"{self.base}/notes.txt")

        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertEqual((root / "raw" / "notes.txt").read_bytes(), b"plain notes\n")

    def test_unsupported_content_type_is_refused(self) -> None:
        root = self.make_root()

        result = self.run_fetch(root, f"{self.base}/blob")

        self.assertEqual(result.returncode, 1)
        self.assertIn("application/octet-stream", result.stderr)
        self.assertEqual(self.raw_files(root), [])

    def test_redirect_is_followed_and_final_url_reported(self) -> None:
        root = self.make_root()

        result = self.run_fetch(root, f"{self.base}/redirect", "--name", "redirected")

        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertEqual(self.values(result.stdout)["canonical_url"], f"{self.base}/article")
        self.assertEqual(self.raw_files(root), ["raw/redirected.md"])

    def test_redirect_to_non_http_scheme_is_refused(self) -> None:
        root = self.make_root()

        result = self.run_fetch(root, f"{self.base}/redirect-ftp")

        self.assertEqual(result.returncode, 1)
        self.assertIn("only http and https", result.stderr)
        self.assertEqual(self.raw_files(root), [])

    def test_each_redirect_hop_is_address_checked(self) -> None:
        root = self.make_root()
        allowed = {"127.0.0.1"}
        stdout, stderr = io.StringIO(), io.StringIO()

        with mock.patch.object(fetch_to_raw, "address_allowed", side_effect=lambda address: address in allowed):
            with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
                code = fetch_to_raw.main([f"{self.base}/redirect-elsewhere", "--root", str(root), "--timeout", "10"])

        self.assertEqual(code, 1)
        self.assertIn("127.0.0.2", stderr.getvalue())
        self.assertNotIn("/article", _Handler.hits)
        self.assertEqual(self.raw_files(root), [])

    def test_http_error_saves_nothing_and_prints_status(self) -> None:
        root = self.make_root()

        result = self.run_fetch(root, f"{self.base}/missing")

        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stdout.strip(), "http_status: 404")
        self.assertEqual(self.raw_files(root), [])

    def test_rate_limited_fetch_is_retried(self) -> None:
        root = self.make_root()

        result = self.run_fetch(root, f"{self.base}/limited")

        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertEqual((root / "raw" / "limited.txt").read_bytes(), b"after retry\n")
        self.assertEqual(_Handler.hits["/limited"], 2)

    def test_retry_after_is_capped_at_sixty_seconds(self) -> None:
        self.assertEqual(fetch_to_raw.parse_retry_after("3600"), 60.0)
        self.assertEqual(fetch_to_raw.parse_retry_after("2"), 2.0)
        self.assertEqual(fetch_to_raw.parse_retry_after("Wed, 21 Oct 2099 07:28:00 GMT"), 60.0)
        self.assertIsNone(fetch_to_raw.parse_retry_after("soon"))

    def test_size_cap_refuses_large_response(self) -> None:
        root = self.make_root()

        result = self.run_fetch(root, f"{self.base}/big", "--max-bytes", "1024")

        self.assertEqual(result.returncode, 1)
        self.assertIn("--max-bytes", result.stderr)
        self.assertEqual(self.raw_files(root), [])

    def test_timeout_bounds_a_trickling_response(self) -> None:
        root = self.make_root()
        command = [sys.executable, str(SCRIPT_PATH), f"{self.base}/trickle", "--root", str(root), "--allow-private", "--timeout", "1"]
        started = time.monotonic()

        result = subprocess.run(command, capture_output=True, text=True, check=False, timeout=60)

        self.assertEqual(result.returncode, 1)
        self.assertIn("timed out", result.stderr)
        self.assertLess(time.monotonic() - started, 6)
        self.assertEqual(self.raw_files(root), [])

    def test_loopback_address_is_refused_without_allow_private(self) -> None:
        root = self.make_root()

        result = self.run_fetch(root, f"{self.base}/article", allow_private=False)

        self.assertEqual(result.returncode, 1)
        self.assertIn("non-public address", result.stderr)
        self.assertNotIn("/article", _Handler.hits)
        self.assertEqual(self.raw_files(root), [])

    def test_address_classification(self) -> None:
        for address in ("127.0.0.1", "10.1.2.3", "192.168.0.1", "169.254.169.254", "::1", "fe80::1",
                        "::ffff:127.0.0.1", "0.0.0.0", "224.0.0.1", "100.64.0.1", "fc00::1"):
            self.assertFalse(fetch_to_raw.address_allowed(address), address)
        for address in ("93.184.216.34", "2606:4700:4700::1111"):
            self.assertTrue(fetch_to_raw.address_allowed(address), address)

    def test_credentials_in_url_are_refused(self) -> None:
        root = self.make_root()
        url = self.base.replace("http://", "http://user:secret@") + "/article"

        result = self.run_fetch(root, url)

        self.assertEqual(result.returncode, 1)
        self.assertIn("credentials", result.stderr)
        self.assertEqual(_Handler.hits, {})

    def test_non_http_scheme_is_refused(self) -> None:
        root = self.make_root()

        result = self.run_fetch(root, "file:///etc/passwd")

        self.assertEqual(result.returncode, 1)
        self.assertIn("only http and https", result.stderr)

    def test_existing_file_is_never_overwritten(self) -> None:
        root = self.make_root()
        existing = root / "raw" / "spaced-repetition-explained.md"
        existing.write_text("keep me\n", encoding="utf-8")

        result = self.run_fetch(root, f"{self.base}/article")

        self.assertEqual(result.returncode, 1)
        self.assertIn("refusing to overwrite", result.stderr)
        self.assertEqual(existing.read_text(encoding="utf-8"), "keep me\n")

    def test_duplicate_content_is_refused_naming_existing_file(self) -> None:
        root = self.make_root()
        (root / "raw" / "old-copy.pdf").write_bytes(PDF)

        result = self.run_fetch(root, f"{self.base}/paper.pdf")

        self.assertEqual(result.returncode, 1)
        self.assertIn("duplicate of raw/old-copy.pdf", result.stderr)
        self.assertEqual(self.raw_files(root), ["raw/old-copy.pdf"])

    def test_same_article_from_another_address_is_refused_as_duplicate(self) -> None:
        root = self.make_root()
        first = self.run_fetch(root, f"{self.base}/article")
        self.assertEqual(first.returncode, 0, msg=first.stderr)

        result = self.run_fetch(root, f"{self.base}/article-mirror", "--name", "copy-two")

        self.assertEqual(result.returncode, 1)
        self.assertIn("duplicate of raw/spaced-repetition-explained.md", result.stderr)
        self.assertEqual(self.raw_files(root), ["raw/spaced-repetition-explained.md"])

    def test_same_article_with_an_older_fetch_date_is_refused_as_duplicate(self) -> None:
        root = self.make_root()
        first = self.run_fetch(root, f"{self.base}/article")
        self.assertEqual(first.returncode, 0, msg=first.stderr)
        saved = root / "raw" / "spaced-repetition-explained.md"
        text = saved.read_text(encoding="utf-8")
        saved.write_text(re.sub(r"Fetched: \d{4}-\d{2}-\d{2}", "Fetched: 2020-01-01", text), encoding="utf-8")

        result = self.run_fetch(root, f"{self.base}/article", "--name", "copy-three")

        self.assertEqual(result.returncode, 1)
        self.assertIn("duplicate of raw/spaced-repetition-explained.md", result.stderr)

    def test_a_different_article_is_not_a_duplicate(self) -> None:
        root = self.make_root()
        self.assertEqual(self.run_fetch(root, f"{self.base}/article").returncode, 0)

        result = self.run_fetch(root, f"{self.base}/other-article", "--name", "other")

        self.assertEqual(result.returncode, 0, msg=result.stderr)

    def test_charset_declared_only_in_meta_tag_is_decoded(self) -> None:
        root = self.make_root()

        result = self.run_fetch(root, f"{self.base}/latin1")

        self.assertEqual(result.returncode, 0, msg=result.stderr)
        values = self.values(result.stdout)
        self.assertEqual(values["path"], "raw/rotacao-de-chaves.md")
        text = (root / values["path"]).read_text(encoding="utf-8")
        self.assertIn("A rota\u00e7\u00e3o reduz a exposi\u00e7\u00e3o.", text)
        self.assertNotIn("\ufffd", text)

    def test_page_that_cannot_be_decoded_is_refused(self) -> None:
        root = self.make_root()

        result = self.run_fetch(root, f"{self.base}/undecodable")

        self.assertEqual(result.returncode, 1)
        self.assertIn("could not decode the page", result.stderr)
        self.assertEqual(self.raw_files(root), [])

    def test_non_ascii_path_is_percent_encoded(self) -> None:
        root = self.make_root()

        result = self.run_fetch(root, f"{self.base}/caf\u00e9", "--name", "cafe")

        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        self.assertEqual((root / "raw" / "cafe.txt").read_text(encoding="utf-8"), "accented path\n")

    def test_redirect_to_non_ascii_location_is_followed(self) -> None:
        root = self.make_root()

        result = self.run_fetch(root, f"{self.base}/redirect-accented", "--name", "cafe")

        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertNotIn("Traceback", result.stderr)

    def test_dry_run_writes_nothing(self) -> None:
        root = self.make_root()

        result = self.run_fetch(root, f"{self.base}/article", "--dry-run")

        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertTrue(result.stdout.startswith("would write raw/spaced-repetition-explained.md\n"))
        self.assertIn("raw_sha256: ", result.stdout)
        self.assertEqual(self.raw_files(root), [])

    def test_name_and_subject_must_be_single_kebab_segments(self) -> None:
        root = self.make_root()

        for args in (("--name", "../escape"), ("--subject", "a/b"), ("--name", "Upper Case")):
            result = self.run_fetch(root, f"{self.base}/article", *args)
            self.assertEqual(result.returncode, 1, msg=args)
        self.assertEqual(self.raw_files(root), [])
        self.assertEqual(_Handler.hits, {})

    def test_slug_derivation(self) -> None:
        self.assertEqual(fetch_to_raw.slugify("Ação & Reação: um Guia!"), "acao-reacao-um-guia")
        self.assertEqual(fetch_to_raw.slugify("x" * 200), "x" * fetch_to_raw.SLUG_MAX_CHARS)
        self.assertEqual(fetch_to_raw.derive_slug(None, "", "https://example.org/blog/My_Post.html"), "my-post")
        self.assertEqual(fetch_to_raw.derive_slug(None, "", "https://example.org/"), "example-org")
        self.assertEqual(fetch_to_raw.derive_slug(None, "Title Here", "https://example.org/x"), "title-here")
        self.assertEqual(fetch_to_raw.derive_slug("chosen", "Title Here", "https://example.org/x"), "chosen")

    def test_untrusted_title_becomes_one_clean_line(self) -> None:
        self.assertEqual(fetch_to_raw.html_title("<title>Evil\n# Heading\x00\x1b[31m</title>"), "Evil # Heading [31m")

    def test_with_images_saves_them_under_assets_and_embeds_them(self) -> None:
        root = self.make_root()
        result = self.run_fetch(root, f"{self.base}/gallery", "--with-images", "--subject", "charts")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            self.raw_files(root),
            ["raw/assets/charts/gallery-1.png", "raw/assets/charts/gallery-2.png", "raw/charts/gallery.md"],
        )
        self.assertEqual((root / "raw/assets/charts/gallery-1.png").read_bytes(), PNG_A)
        self.assertEqual((root / "raw/assets/charts/gallery-2.png").read_bytes(), PNG_B)
        text = (root / "raw/charts/gallery.md").read_text(encoding="utf-8")
        self.assertIn("![[raw/assets/charts/gallery-1.png]] (First chart)", text)
        self.assertIn("![[raw/assets/charts/gallery-2.png]]", text)
        self.assertEqual(text.count("![[raw/assets/charts/gallery-1.png]]"), 2, "the repeated image is embedded twice, saved once")
        self.assertLess(text.index("Before."), text.index("gallery-1.png"))
        self.assertLess(text.index("gallery-1.png"), text.index("Middle."))
        self.assertIn(f"[image not saved: {self.base}/img/gone.png]", text)
        self.assertIn(f"[image not saved: {self.base}/notes.txt]", text)
        self.assertIn("Literal LLMWIKIIMAGE0TOKEN stays.", text, "text the page itself contains is never taken for a token")
        self.assertEqual(text.count("LLMWIKIIMAGE"), 1)
        self.assertNotIn("menu.png", text)
        self.assertNotIn("/img/menu.png", _Handler.hits, "images in dropped navigation are not fetched")
        self.assertIn("skipped image", result.stderr)
        self.assertIn("not an image (text/plain)", result.stderr)
        values = self.values(result.stdout)
        self.assertEqual(values["raw_sha256"], hashlib.sha256((root / "raw/charts/gallery.md").read_bytes()).hexdigest())
        self.assertEqual(result.stdout.count("image: raw/assets/charts/gallery-"), 2)

    def test_without_the_flag_no_image_is_fetched(self) -> None:
        root = self.make_root()
        result = self.run_fetch(root, f"{self.base}/gallery")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.raw_files(root), ["raw/gallery.md"])
        self.assertNotIn("/img/a.png", _Handler.hits)

    def test_with_images_reuses_an_image_already_in_assets(self) -> None:
        root = self.make_root()
        (root / "raw/assets").mkdir()
        (root / "raw/assets/known.png").write_bytes(PNG_A)
        result = self.run_fetch(root, f"{self.base}/gallery", "--with-images")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.raw_files(root), ["raw/assets/gallery-1.png", "raw/assets/known.png", "raw/gallery.md"])
        text = (root / "raw/gallery.md").read_text(encoding="utf-8")
        self.assertIn("![[raw/assets/known.png]] (First chart)", text)
        self.assertEqual((root / "raw/assets/gallery-1.png").read_bytes(), PNG_B)

    def test_with_images_does_not_overwrite_an_existing_asset_name(self) -> None:
        root = self.make_root()
        (root / "raw/assets").mkdir()
        (root / "raw/assets/gallery-1.png").write_bytes(b"something else")
        result = self.run_fetch(root, f"{self.base}/gallery", "--with-images")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((root / "raw/assets/gallery-1.png").read_bytes(), b"something else")
        self.assertEqual((root / "raw/assets/gallery-2.png").read_bytes(), PNG_A)

    def test_max_images_limits_what_is_fetched(self) -> None:
        root = self.make_root()
        result = self.run_fetch(root, f"{self.base}/gallery", "--with-images", "--max-images", "1")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.raw_files(root), ["raw/assets/gallery-1.png", "raw/gallery.md"])
        self.assertNotIn("/img/b.png", _Handler.hits)
        self.assertIn("over the --max-images limit of 1", result.stderr)

    def test_with_images_dry_run_writes_nothing(self) -> None:
        root = self.make_root()
        result = self.run_fetch(root, f"{self.base}/gallery", "--with-images", "--dry-run")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.raw_files(root), [])
        self.assertIn("would write raw/gallery.md", result.stdout)
        self.assertIn("image: raw/assets/gallery-1.png", result.stdout)

    def test_page_already_saved_without_images_is_still_a_duplicate(self) -> None:
        root = self.make_root()
        self.assertEqual(self.run_fetch(root, f"{self.base}/gallery").returncode, 0)
        result = self.run_fetch(root, f"{self.base}/gallery", "--with-images", "--name", "again")
        self.assertEqual(result.returncode, 1)
        self.assertIn("duplicate of raw/gallery.md", result.stderr)
        self.assertEqual(self.raw_files(root), ["raw/gallery.md"])

    def test_page_saved_with_images_is_a_duplicate_with_or_without_them(self) -> None:
        root = self.make_root()
        self.assertEqual(self.run_fetch(root, f"{self.base}/gallery", "--with-images").returncode, 0)
        before = self.raw_files(root)
        for extra in (["--with-images"], []):
            result = self.run_fetch(root, f"{self.base}/gallery", "--name", "again", *extra)
            self.assertEqual(result.returncode, 1, extra)
            self.assertIn("duplicate of raw/gallery.md", result.stderr)
        self.assertEqual(self.raw_files(root), before)

    def test_image_tag_with_an_angle_bracket_in_alt_is_still_saved(self) -> None:
        root = self.make_root()
        result = self.run_fetch(root, f"{self.base}/tricky", "--with-images")
        self.assertEqual(result.returncode, 0, result.stderr)
        text = (root / "raw/tricky.md").read_text(encoding="utf-8")
        self.assertIn("![[raw/assets/tricky-1.png]] (a > b [c])", text)

    def test_image_address_from_the_page_is_escaped_in_the_note_and_on_stderr(self) -> None:
        root = self.make_root()
        result = self.run_fetch(root, f"{self.base}/tricky", "--with-images")
        self.assertEqual(result.returncode, 0, result.stderr)
        text = (root / "raw/tricky.md").read_text(encoding="utf-8")
        self.assertNotIn("\x1b", text)
        self.assertNotIn("\x1b", result.stderr)
        self.assertIn("/no%1B%5B31mRED.png]", text)
        self.assertNotIn("![[raw/assets/planted.png", text, "a crafted address cannot plant an embed")
        self.assertEqual(text.count("![["), 1)

    def test_env_proxy_that_cannot_be_used_only_stops_its_own_scheme(self) -> None:
        env = {"http_proxy": "http://127.0.0.1:9", "https_proxy": "socks5://127.0.0.1:1080"}
        with mock.patch.dict("os.environ", env, clear=True):
            settings = fetch_to_raw.proxy_settings("env")
            self.assertEqual(settings.proxy_for("http", "other.test"), fetch_to_raw.Proxy("127.0.0.1", 9))
            with self.assertRaises(fetch_to_raw.FetchRefused) as caught:
                settings.proxy_for("https", "other.test")
            self.assertIn("https proxy from the environment", str(caught.exception))

    def test_proxy_receives_the_request_for_a_host_that_does_not_resolve_here(self) -> None:
        root = self.make_root()
        port = self.server.server_address[1]
        result = self.run_fetch(
            root, "http://notebook-source.invalid/article", "--proxy", f"http://user:p%40ss@127.0.0.1:{port}",
            allow_private=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.values(result.stdout)["canonical_url"], "http://notebook-source.invalid/article")
        self.assertEqual(_Handler.proxied, [("http://notebook-source.invalid/article", "Basic dXNlcjpwQHNz")])
        self.assertIn("Review material", (root / "raw/spaced-repetition-explained.md").read_text(encoding="utf-8"))

    def test_proxy_does_not_lift_the_private_address_check(self) -> None:
        root = self.make_root()
        port = self.server.server_address[1]
        result = self.run_fetch(
            root, f"{self.base}/article", "--proxy", f"http://127.0.0.1:{port}", allow_private=False
        )
        self.assertEqual(result.returncode, 1)
        self.assertIn("non-public address", result.stderr)
        self.assertEqual(_Handler.proxied, [])

    def test_https_goes_through_the_proxy_with_connect(self) -> None:
        root = self.make_root()
        port = self.server.server_address[1]
        result = self.run_fetch(
            root, "https://notebook-source.invalid/article", "--proxy", f"127.0.0.1:{port}", allow_private=False
        )
        self.assertEqual(result.returncode, 1)
        self.assertIn("fetch failed", result.stderr)
        self.assertEqual(_Handler.proxied, [("CONNECT notebook-source.invalid:443", None)])
        self.assertEqual(self.raw_files(root), [])

    def test_unsupported_proxy_scheme_is_refused(self) -> None:
        root = self.make_root()
        result = self.run_fetch(root, f"{self.base}/article", "--proxy", "socks5://127.0.0.1:1080")
        self.assertEqual(result.returncode, 1)
        self.assertIn("only http:// proxies are supported", result.stderr)

    def test_env_proxy_honours_no_proxy(self) -> None:
        with mock.patch.dict("os.environ", {"http_proxy": "http://127.0.0.1:9", "no_proxy": "example.org"}, clear=True):
            settings = fetch_to_raw.proxy_settings("env")
            self.assertIsNotNone(settings)
            self.assertEqual(settings.proxy_for("http", "other.test"), fetch_to_raw.Proxy("127.0.0.1", 9))
            self.assertIsNone(settings.proxy_for("http", "example.org"))
            self.assertIsNone(settings.proxy_for("https", "other.test"))



class _TunnelProxy(BaseHTTPRequestHandler):
    """A CONNECT proxy that relays bytes both ways and records what it was asked to reach."""

    tunnels: list[str] = []

    def log_message(self, format: str, *args: object) -> None:  # noqa: A002 - silence the server
        pass

    def do_CONNECT(self) -> None:  # noqa: N802 - http.server naming
        host, _, port = self.path.rpartition(":")
        _TunnelProxy.tunnels.append(self.path)
        try:
            upstream = socket.create_connection((host, int(port)), timeout=10)
        except OSError:
            self.send_error(502)
            return
        self.send_response(200, "Connection established")
        self.end_headers()
        self.close_connection = True
        pair = {self.connection: upstream, upstream: self.connection}
        try:
            while True:
                readable, _, _ = select.select(list(pair), [], [], 10)
                if not readable:
                    return
                for sock in readable:
                    data = sock.recv(65536)
                    if not data:
                        return
                    pair[sock].sendall(data)
        except OSError:
            return
        finally:
            upstream.close()


class HttpsThroughProxyTests(unittest.TestCase):
    """An https page fetched end to end: CONNECT through a proxy, then TLS checked against the origin's name."""

    @classmethod
    def setUpClass(cls) -> None:
        openssl = shutil.which("openssl")
        if not openssl:
            raise unittest.SkipTest("openssl not installed")
        cls.tmp = Path(tempfile.mkdtemp(prefix="fetch-tls-"))
        cert, key = cls.tmp / "cert.pem", cls.tmp / "key.pem"
        made = subprocess.run(
            [
                openssl, "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "2", "-subj", "/CN=localhost",
                "-addext", "subjectAltName=DNS:localhost", "-keyout", str(key), "-out", str(cert),
            ],
            capture_output=True, text=True, check=False,
        )
        if made.returncode != 0:
            shutil.rmtree(cls.tmp, ignore_errors=True)
            raise unittest.SkipTest(f"openssl could not make a test certificate: {made.stderr.strip()[:200]}")
        server_context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        server_context.load_cert_chain(str(cert), str(key))
        cls.origin = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        cls.origin.socket = server_context.wrap_socket(cls.origin.socket, server_side=True)
        cls.proxy = ThreadingHTTPServer(("127.0.0.1", 0), _TunnelProxy)
        cls.threads = [threading.Thread(target=server.serve_forever, daemon=True) for server in (cls.origin, cls.proxy)]
        for thread in cls.threads:
            thread.start()
        cls.client_context = ssl.create_default_context(cafile=str(cert))

    @classmethod
    def tearDownClass(cls) -> None:
        for server in (cls.origin, cls.proxy):
            server.shutdown()
            server.server_close()
        for thread in cls.threads:
            thread.join(timeout=5)
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def setUp(self) -> None:
        _TunnelProxy.tunnels = []

    def make_fetch(self):  # noqa: ANN201 - the fetch callable
        proxy = fetch_to_raw.Proxy("127.0.0.1", self.proxy.server_address[1])
        return fetch_to_raw.make_fetch(
            True, 10, 1024 * 1024, context=self.client_context, proxies=fetch_to_raw.ProxySettings({"https": proxy})
        )

    def test_https_page_arrives_through_the_tunnel(self) -> None:
        port = self.origin.server_address[1]
        result = self.make_fetch()(f"https://localhost:{port}/article")
        self.assertEqual(result.http_status, 200)
        self.assertEqual(result.body, ARTICLE)
        self.assertEqual(result.final_url, f"https://localhost:{port}/article")
        self.assertEqual(_TunnelProxy.tunnels, [f"localhost:{port}"])

    def test_https_redirect_is_followed_through_the_tunnel(self) -> None:
        port = self.origin.server_address[1]
        result = self.make_fetch()(f"https://localhost:{port}/redirect")
        self.assertEqual(result.body, ARTICLE)
        self.assertEqual(_TunnelProxy.tunnels, [f"localhost:{port}"] * 2)

    def test_certificate_is_checked_against_the_origin_name_not_the_proxy(self) -> None:
        port = self.origin.server_address[1]
        # The certificate names localhost only, so the same server reached as 127.0.0.1 must fail.
        with self.assertRaises(ssl.SSLCertVerificationError):
            self.make_fetch()(f"https://127.0.0.1:{port}/article")
        self.assertEqual(_TunnelProxy.tunnels, [f"127.0.0.1:{port}"])

    def test_connect_line_carries_a_non_ascii_host_as_idna(self) -> None:
        # The proxy cannot reach this name, so the fetch fails; what matters is the CONNECT line it received.
        with self.assertRaises(OSError):
            self.make_fetch()("https://caf\u00e9.invalid/article")
        self.assertEqual(_TunnelProxy.tunnels, ["xn--caf-dma.invalid:443"])


if __name__ == "__main__":
    unittest.main()
