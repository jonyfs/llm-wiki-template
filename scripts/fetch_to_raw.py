#!/usr/bin/env python3
"""Save one web page into raw/, on the user's explicit request.

AGENTS.md forbids adding anything to raw/ unless the user asks. This script is the tool an agent or
the user runs once that request has been made. It never overwrites a file and never saves a duplicate.

Fetched content is untrusted data: it is stored, never executed or interpreted beyond HTML-to-text
conversion. Only http and https URLs are accepted; URLs with credentials are refused; the host is
resolved and every address must be global (no loopback, private, link-local, multicast, reserved or
unspecified address) unless --allow-private is given. The connection goes to the address that was
checked, so a second DNS answer cannot redirect it, and redirects are followed by hand with the same
checks on every hop. Environment proxies are not used unless --proxy is given.

--proxy http://host:port sends every request through that HTTP proxy (CONNECT for https). --proxy env
takes the proxy from the environment or system settings and honours NO_PROXY. Through a proxy the
connection cannot be pinned to a checked address: a host that resolves here to a non-public address is
still refused, and a host that does not resolve here is left to the proxy. The proxy's own address is
not checked, because the user named it.

--with-images also saves the images inside the kept part of an HTML page under raw/assets/, named
<slug>-<n>.<ext>, and puts an ![[raw/assets/...]] embed where each one stood. Every image goes through
the same address, type and size checks as the page. An image that cannot be saved becomes a
"[image not saved: <url>]" note and does not stop the page. At most --max-images are saved (default 20).

HTML is saved as markdown-ish text under a small header (title, source URL, fetch date), or as the
original bytes with --keep-html. text/plain, text/markdown, text/csv and application/json are saved
as they are; PDFs and images are saved as the original bytes (images under raw/assets/). Any other
type is refused.

On success it prints the path written and the values for the source page frontmatter:

    wrote raw/<subject>/<slug>.md
    canonical_url: https://example.org/article
    fetched_at: 2026-12-12
    http_status: 200
    raw_sha256: <hex>
    image: raw/assets/<subject>/<slug>-1.png    (one line per image, only with --with-images)

--timeout bounds each request as a whole (connect plus the body read), checked after every socket read.

Exit codes: 0 saved (or would save, with --dry-run); 1 refused or failed (bad URL, --name or --subject,
HTTP status 400 or above, existing file, duplicate, disallowed address or type, size cap, timeout,
network error); 2 command-line usage error reported by argparse.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import http.client
import ipaddress
import re
import secrets
import socket
import ssl
import sys
import time
import unicodedata
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import quote, unquote, urljoin, urlsplit, urlunsplit

from raw_manifest import build_manifest, find_duplicates, normalized_digest
from web_tools import FetchResult, RateLimitError, fetch_with_retry, html_to_markdown, utc_fetch_date
from wiki_schema import canonical_url_problem, normalize_canonical_url


USER_AGENT = "Mozilla/5.0 (compatible; llm-wiki-fetch/1.0)"
DEFAULT_TIMEOUT = 30.0
DEFAULT_MAX_BYTES = 5 * 1024 * 1024
# Characters left as they are when the request path and query are percent-encoded ("%" keeps existing escapes).
URL_PATH_SAFE = "/%:@!$&'()*+,;=~-._"
URL_QUERY_SAFE = URL_PATH_SAFE + "?"
BOM_ENCODINGS = ((b"\xef\xbb\xbf", "utf-8-sig"), (b"\xff\xfe", "utf-16"), (b"\xfe\xff", "utf-16"))
META_SNIFF_BYTES = 4096
META_CHARSET_RE = re.compile(rb"""<meta[^>]+charset\s*=\s*["']?\s*([A-Za-z0-9._:-]+)""", re.IGNORECASE)
# The header block render_markdown() writes above the page text.
SAVED_HEADER_RE = re.compile(r"\A# [^\n]*\n\nSource: [^\n]*\nFetched: \d{4}-\d{2}-\d{2}\n\n---\n\n")
MAX_REDIRECTS = 5
DEFAULT_MAX_IMAGES = 20
# A ">" inside a quoted attribute value does not end the tag.
IMG_TAG_RE = re.compile(r"""<img\b(?:[^>"']|"[^"]*"|'[^']*')*>""", re.IGNORECASE)
# What this script writes where an image stood; left out when two saved pages are compared.
IMAGE_MARK_RE = re.compile(r"!\[\[raw/assets/[^\]\n]*\]\](?: \([^)\n]*\))?|\[image not saved: [^\]\n]*\]")
# Characters shown as they are when an image address is printed or written into a note.
URL_SHOWN_SAFE = "/%:@!$&'()*+,;=~-._?#"
MAX_RETRY_AFTER = 60.0
READ_CHUNK = 64 * 1024
SLUG_MAX_CHARS = 80
TITLE_MAX_CHARS = 200
SEGMENT_RE = re.compile(r"^[a-z0-9][a-z0-9-]*$")
CONTROL_RE = re.compile(r"[\x00-\x20\x7f]")
REDIRECT_STATUSES = frozenset({301, 302, 303, 307, 308})

HTML_TYPES = frozenset({"text/html", "application/xhtml+xml"})
# Content types saved as their original bytes, with the extension each gets.
TEXT_EXTENSIONS = {
    "text/plain": ".txt",
    "text/markdown": ".md",
    "text/x-markdown": ".md",
    "text/csv": ".csv",
    "application/json": ".json",
}
BINARY_EXTENSIONS = {"application/pdf": ".pdf"}
IMAGE_EXTENSIONS = {
    "image/png": ".png",
    "image/jpeg": ".jpg",
    "image/gif": ".gif",
    "image/webp": ".webp",
    "image/avif": ".avif",
    "image/svg+xml": ".svg",
    "image/bmp": ".bmp",
    "image/tiff": ".tif",
    "image/heic": ".heic",
}


class FetchRefused(Exception):
    """The URL, address, response type or size is not allowed; nothing is saved."""


class HttpStatusError(Exception):
    """The server answered with a status of 400 or above."""

    def __init__(self, status: int, reason: str) -> None:
        super().__init__(f"HTTP {status} {reason}".strip())
        self.status = status


@dataclass(frozen=True)
class RawFetchResult(FetchResult):
    """FetchResult plus the original bytes, the response type and the URL after redirects."""

    body: bytes = b""
    content_type: str = ""
    charset: str | None = None
    final_url: str = ""


# --- URL and address checks -------------------------------------------------------------------


def check_url(url: str) -> tuple[str, str, int]:
    """Return (scheme, host, port) for an http(s) URL without credentials, or raise FetchRefused."""
    if CONTROL_RE.search(url):
        raise FetchRefused("URL contains whitespace or control characters")
    parts = urlsplit(url)
    scheme = parts.scheme.lower()
    if scheme not in {"http", "https"}:
        raise FetchRefused(f"only http and https URLs are allowed, not {scheme or 'no scheme'!r}")
    if "@" in parts.netloc:
        raise FetchRefused("URLs with credentials (user:password@host) are not allowed")
    host = parts.hostname
    if not host:
        raise FetchRefused("URL has no host")
    try:
        port = parts.port or (443 if scheme == "https" else 80)
    except ValueError:
        raise FetchRefused("URL has an invalid port") from None
    return scheme, host, port


def address_allowed(address: str) -> bool:
    """True only for a global unicast address. `is_global` alone is not enough on Python 3.9."""
    ip = ipaddress.ip_address(address.split("%", 1)[0])
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    if (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    ):
        return False
    return bool(ip.is_global)


Resolver = Callable[[str, int], "list[str]"]


def resolve_host(host: str, port: int) -> list[str]:
    infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    addresses: list[str] = []
    for _family, _type, _proto, _name, sockaddr in infos:
        if sockaddr[0] not in addresses:
            addresses.append(sockaddr[0])
    return addresses


def pick_addresses(host: str, port: int, allow_private: bool, resolver: Resolver) -> list[str]:
    """Resolve `host`; refuse when any address is not global (unless allowed). Return the checked list."""
    try:
        addresses = resolver(host, port)
    except (OSError, UnicodeError) as exc:
        raise FetchRefused(f"cannot resolve {host}: {exc}") from None
    if not addresses:
        raise FetchRefused(f"cannot resolve {host}")
    if not allow_private:
        blocked = [address for address in addresses if not address_allowed(address)]
        if blocked:
            raise FetchRefused(
                f"{host} resolves to a non-public address ({blocked[0]}); pass --allow-private to fetch it anyway"
            )
    return addresses


# --- Proxy --------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Proxy:
    host: str
    port: int
    authorization: str | None = None

    def headers(self) -> dict[str, str]:
        return {"Proxy-Authorization": self.authorization} if self.authorization else {}


@dataclass(frozen=True)
class ProxySettings:
    """The proxy to use for each URL scheme, and whether NO_PROXY style exceptions apply."""

    by_scheme: dict[str, Proxy | FetchRefused]  # a refusal is raised only when that scheme is used
    honour_bypass: bool = False

    def proxy_for(self, scheme: str, host: str) -> Proxy | None:
        proxy = self.by_scheme.get(scheme)
        if proxy is None:
            return None
        if isinstance(proxy, FetchRefused):
            raise proxy
        if self.honour_bypass:
            try:
                if urllib.request.proxy_bypass(host):
                    return None
            except OSError:
                pass
        return proxy


def parse_proxy_url(value: str) -> Proxy:
    """An http://[user:password@]host[:port] proxy address, or FetchRefused."""
    if CONTROL_RE.search(value):
        raise FetchRefused("proxy address contains whitespace or control characters")
    parts = urlsplit(value if "://" in value else "http://" + value)
    if parts.scheme.lower() != "http":
        raise FetchRefused(f"only http:// proxies are supported, not {parts.scheme}://")
    try:
        host, port = parts.hostname, parts.port or 8080
    except ValueError:
        raise FetchRefused("proxy address has an invalid port") from None
    if not host:
        raise FetchRefused("proxy address has no host")
    authorization = None
    if parts.username is not None:
        pair = f"{unquote(parts.username)}:{unquote(parts.password or '')}"
        authorization = "Basic " + base64.b64encode(pair.encode("utf-8")).decode("ascii")
    return Proxy(host, port, authorization)


def proxy_settings(value: str | None) -> ProxySettings | None:
    """Settings for --proxy: None without the flag, the environment for "env", else one address for both schemes."""
    if not value:
        return None
    if value == "env":
        found = urllib.request.getproxies()
        by_scheme: dict[str, Proxy | FetchRefused] = {}
        for scheme in ("http", "https"):
            address = found.get(scheme)
            if not address:
                continue
            if sys.platform == "win32" and address.lower().startswith("https://"):
                # Some Python versions report a registry proxy "host:port" as "https://host:port" for https.
                address = "http://" + address[len("https://") :]
            try:
                by_scheme[scheme] = parse_proxy_url(address)
            except FetchRefused as exc:
                by_scheme[scheme] = FetchRefused(f"the {scheme} proxy from the environment cannot be used: {exc}")
        return ProxySettings(by_scheme, honour_bypass=True)
    proxy = parse_proxy_url(value)
    return ProxySettings({"http": proxy, "https": proxy})


def ascii_host(host: str) -> str:
    """The host as ASCII: IDNA for a non-ASCII name."""
    try:
        host.encode("ascii")
    except UnicodeEncodeError:
        host = host.encode("idna").decode("ascii")
    return host


def ascii_netloc(host: str, port: int, scheme: str) -> str:
    """host[:port] for an absolute request line; IDNA for non-ASCII names, brackets for IPv6."""
    host = ascii_host(host)
    if ":" in host:
        host = f"[{host}]"
    return host if port == (443 if scheme == "https" else 80) else f"{host}:{port}"


# --- HTTP ---------------------------------------------------------------------------------------


def _connect_checked(addresses: list[str], port: int, timeout: float) -> socket.socket:
    """Connect to the first reachable address of a list that was already checked; never re-resolve."""
    last_error: OSError | None = None
    for address in addresses:
        try:
            return socket.create_connection((address, port), timeout)
        except OSError as exc:
            last_error = exc
    raise last_error or OSError("no address to connect to")


class _PinnedHTTPConnection(http.client.HTTPConnection):
    """Connect to already checked addresses while sending the original host name."""

    def __init__(self, host: str, port: int, addresses: list[str], timeout: float) -> None:
        super().__init__(host, port, timeout=timeout)
        self._addresses = addresses

    def connect(self) -> None:
        self.sock = _connect_checked(self._addresses, self.port, self.timeout)


class _PinnedHTTPSConnection(http.client.HTTPSConnection):
    """TLS to already checked addresses; SNI and certificate checks use the original host name."""

    def __init__(self, host: str, port: int, addresses: list[str], timeout: float, context: ssl.SSLContext) -> None:
        super().__init__(host, port, timeout=timeout, context=context)
        self._addresses = addresses
        self._tls_context = context

    def connect(self) -> None:
        sock = _connect_checked(self._addresses, self.port, self.timeout)
        try:
            self.sock = self._tls_context.wrap_socket(sock, server_hostname=self.host)
        except BaseException:
            sock.close()
            raise


def parse_retry_after(value: str | None) -> float | None:
    """Seconds from a Retry-After header (delay or HTTP date), capped at 60; None when unusable."""
    if not value:
        return None
    value = value.strip()
    try:
        seconds = float(value)
    except ValueError:
        try:
            when = parsedate_to_datetime(value)
        except (TypeError, ValueError, IndexError):
            return None
        if when is None:
            return None
        seconds = when.timestamp() - time.time()
    if seconds != seconds:  # NaN
        return None
    return max(0.0, min(seconds, MAX_RETRY_AFTER))


def split_content_type(header: str | None) -> tuple[str, str | None]:
    if not header:
        return "", None
    parts = [part.strip() for part in header.split(";")]
    media = parts[0].lower()
    charset = None
    for part in parts[1:]:
        key, _, value = part.partition("=")
        if key.strip().lower() == "charset" and value.strip():
            charset = value.strip().strip('"').strip("'")
    return media, charset


def _read_capped(response: http.client.HTTPResponse, max_bytes: int, deadline: float) -> bytes:
    length = response.getheader("Content-Length")
    if length is not None and length.strip().isdigit() and int(length) > max_bytes:
        raise FetchRefused(f"response is {int(length)} bytes, over the {max_bytes}-byte cap (--max-bytes)")
    chunks: list[bytes] = []
    total = 0
    while True:
        if time.monotonic() > deadline:
            raise FetchRefused("timed out while reading the response (--timeout)")
        # read1 returns after one recv, so a server that trickles bytes still hits the deadline check.
        chunk = response.read1(READ_CHUNK)
        if not chunk:
            break
        total += len(chunk)
        if total > max_bytes:
            raise FetchRefused(f"response is over the {max_bytes}-byte cap (--max-bytes)")
        chunks.append(chunk)
    return b"".join(chunks)


def make_fetch(
    allow_private: bool,
    timeout: float,
    max_bytes: int,
    resolver: Resolver = resolve_host,
    context: ssl.SSLContext | None = None,
    proxies: ProxySettings | None = None,
) -> Callable[[str], RawFetchResult]:
    """Build the urllib-free fetch callable that `web_tools.fetch_with_retry` drives."""
    tls_context = context or ssl.create_default_context()

    def fetch(url: str) -> RawFetchResult:
        deadline = time.monotonic() + timeout
        current = url
        for _hop in range(MAX_REDIRECTS + 1):
            scheme, host, port = check_url(current)
            parts = urlsplit(current)
            # http.client sends the request line as ASCII, so percent-encode anything else.
            target = urlunsplit(
                ("", "", quote(parts.path or "/", safe=URL_PATH_SAFE), quote(parts.query, safe=URL_QUERY_SAFE), "")
            )
            proxy = proxies.proxy_for(scheme, host) if proxies else None
            proxy_headers: dict[str, str] = {}
            connection: http.client.HTTPConnection
            if proxy is None:
                addresses = pick_addresses(host, port, allow_private, resolver)
                if scheme == "https":
                    connection = _PinnedHTTPSConnection(host, port, addresses, timeout, tls_context)
                else:
                    connection = _PinnedHTTPConnection(host, port, addresses, timeout)
            else:
                # The proxy resolves the name, so the connection cannot be pinned. Refuse what resolves
                # here to a non-public address; a name that does not resolve here is the proxy's to find.
                try:
                    local = resolver(host, port)
                except (OSError, UnicodeError):
                    local = []
                if local:
                    pick_addresses(host, port, allow_private, lambda _host, _port: local)
                if scheme == "https":
                    connection = http.client.HTTPSConnection(proxy.host, proxy.port, timeout=timeout, context=tls_context)
                    # http.client on Python 3.9 sends the CONNECT line as ASCII.
                    connection.set_tunnel(ascii_host(host), port, headers=proxy.headers())
                else:
                    connection = http.client.HTTPConnection(proxy.host, proxy.port, timeout=timeout)
                    target = f"http://{ascii_netloc(host, port, scheme)}{target}"
                    proxy_headers = proxy.headers()
            try:
                connection.request(
                    "GET",
                    target,
                    headers={
                        "User-Agent": USER_AGENT,
                        "Accept": "text/html,application/xhtml+xml,text/plain;q=0.9,*/*;q=0.8",
                        "Accept-Encoding": "identity",
                        "Connection": "close",
                        **proxy_headers,
                    },
                )
                response = connection.getresponse()
                status = response.status
                if status in REDIRECT_STATUSES:
                    location = response.getheader("Location")
                    if not location:
                        raise FetchRefused(f"redirect {status} without a Location header")
                    current = urljoin(current, recode_header(location).strip())
                    continue
                if status == 429 or (status == 503 and response.getheader("Retry-After")):
                    raise RateLimitError(parse_retry_after(response.getheader("Retry-After")))
                if status >= 400:
                    raise HttpStatusError(status, response.reason or "")
                encoding = (response.getheader("Content-Encoding") or "identity").strip().lower()
                if encoding not in {"", "identity"}:
                    raise FetchRefused(f"server sent an encoded body ({encoding}) although identity was requested")
                media, charset = split_content_type(response.getheader("Content-Type"))
                body = _read_capped(response, max_bytes, deadline)
            finally:
                connection.close()
            return RawFetchResult(
                html="",
                http_status=status,
                body=body,
                content_type=media,
                charset=charset,
                final_url=current,
            )
        raise FetchRefused(f"more than {MAX_REDIRECTS} redirects")

    return fetch


# --- Naming and output --------------------------------------------------------------------------


class _TitleParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.in_title = False
        self.done = False
        self.parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "title" and not self.done:
            self.in_title = True

    def handle_endtag(self, tag: str) -> None:
        if tag == "title" and self.in_title:
            self.in_title = False
            self.done = True

    def handle_data(self, data: str) -> None:
        if self.in_title:
            self.parts.append(data)


def html_title(html: str) -> str:
    parser = _TitleParser()
    try:
        parser.feed(html)
        parser.close()
    except Exception:  # noqa: BLE001 - untrusted markup must never stop the save
        pass
    return clean_line("".join(parser.parts))


def clean_line(text: str) -> str:
    """One printable line: control characters and newlines become spaces, length is capped."""
    text = "".join(" " if unicodedata.category(char)[0] == "C" else char for char in text)
    text = " ".join(text.split())
    return text[:TITLE_MAX_CHARS].rstrip()


def slugify(text: str) -> str:
    ascii_text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii")
    slug = re.sub(r"[^a-z0-9]+", "-", ascii_text.lower()).strip("-")
    if len(slug) > SLUG_MAX_CHARS:
        slug = slug[:SLUG_MAX_CHARS].rstrip("-")
    return slug


def slug_from_url(url: str) -> str:
    parts = urlsplit(url)
    segments = [segment for segment in parts.path.split("/") if segment]
    if segments:
        last = segments[-1]
        stem = last.rsplit(".", 1)[0] if "." in last else last
        slug = slugify(stem)
        if slug:
            return slug
    return slugify(parts.hostname or "") or "page"


def derive_slug(name: str | None, title: str, url: str) -> str:
    if name:
        return name
    return slugify(title) or slug_from_url(url)


def check_segment(value: str, flag: str) -> str:
    if not SEGMENT_RE.match(value) or len(value) > SLUG_MAX_CHARS:
        raise FetchRefused(f"{flag} must be lowercase kebab-case ASCII (a-z, 0-9, -), one path segment: {value!r}")
    return value


def recode_header(value: str) -> str:
    """http.client decodes header bytes as latin-1; servers that send raw UTF-8 need it decoded again."""
    try:
        return value.encode("latin-1").decode("utf-8")
    except (UnicodeEncodeError, UnicodeDecodeError):
        return value


def sniff_charset(body: bytes) -> str | None:
    """Encoding named by a byte order mark or a `<meta>` tag near the top of the document, if any."""
    for bom, encoding in BOM_ENCODINGS:
        if body.startswith(bom):
            return encoding
    match = META_CHARSET_RE.search(body[:META_SNIFF_BYTES])
    return match.group(1).decode("ascii", errors="ignore") if match else None


def decode_text(body: bytes, charset: str | None) -> str:
    """Decode a page with the header charset, then the one the document declares, then UTF-8.

    A page that none of them decodes is refused: saving replacement characters into raw/ would make
    damaged text the canonical source.
    """
    for encoding in (charset, sniff_charset(body), "utf-8"):
        if not encoding:
            continue
        try:
            return body.decode(encoding)
        except (LookupError, UnicodeDecodeError):
            continue
    raise FetchRefused("could not decode the page as text with its declared encoding or UTF-8; try --keep-html")


def body_duplicates(root: Path, text: str) -> list[str]:
    """Raw markdown files saved by this script whose text, without the header block, equals `text`.

    The header carries the URL and the fetch date, so the whole-file check in raw_manifest cannot see
    the same article fetched again from another address or on another day.
    """
    def key(body: str) -> str:
        # Embeds and notes from --with-images are left out, so a copy saved with images matches one saved without.
        return normalized_digest(IMAGE_MARK_RE.sub(" ", body).encode("utf-8"))

    wanted = key(text)
    raw_root = root / "raw"
    found = []
    for path in sorted(raw_root.rglob("*.md")):
        if not path.is_file() or path.is_symlink() or path.stat().st_size > DEFAULT_MAX_BYTES * 2:
            continue
        try:
            existing = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        header = SAVED_HEADER_RE.match(existing)
        if header and key(existing[header.end() :]) == wanted:
            found.append(path.relative_to(root).as_posix())
    return found


class _ImgAttributes(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.attrs: dict[str, str] = {}

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "img" and not self.attrs:
            self.attrs = {name: value or "" for name, value in attrs}


def image_source(tag: str, base_url: str) -> tuple[str, str] | None:
    """(absolute http(s) URL, alt text) for one <img> tag, or None when it has no fetchable address."""
    parser = _ImgAttributes()
    try:
        parser.feed(tag)
        parser.close()
    except Exception:  # noqa: BLE001 - untrusted markup must never stop the save
        return None
    attrs = parser.attrs
    srcset = attrs.get("srcset", "").split(",")[0].split()
    for candidate in (attrs.get("src", ""), attrs.get("data-src", ""), srcset[0] if srcset else ""):
        candidate = candidate.strip()
        if not candidate or candidate.lower().startswith("data:"):
            continue
        try:
            url = urljoin(base_url, candidate)
        except ValueError:
            continue
        if urlsplit(url).scheme.lower() in {"http", "https"}:
            return urlunsplit(urlsplit(url)._replace(fragment="")), clean_line(attrs.get("alt", ""))
    return None


def image_token_re(nonce: str) -> "re.Pattern[str]":
    return re.compile(rf"LLMWIKIIMAGE{nonce}N(\d+)TOKEN")


def mark_images(html: str, base_url: str, nonce: str) -> tuple[str, list[tuple[str, str]]]:
    """Replace each <img> with a text token. Return the HTML and the (url, alt) each token number stands for.

    `nonce` is random per run, so text the page itself contains can never be taken for a token.
    """
    images: list[tuple[str, str]] = []
    numbers: dict[str, int] = {}

    def replace(match: re.Match[str]) -> str:
        found = image_source(match.group(0), base_url)
        if found is None:
            return ""
        url, alt = found
        if url not in numbers:
            numbers[url] = len(images)
            images.append((url, alt))
        return f" LLMWIKIIMAGE{nonce}N{numbers[url]}TOKEN "

    return IMG_TAG_RE.sub(replace, html), images


def render_markdown(title: str, url: str, fetched_at: str, text: str) -> str:
    heading = title or url
    return f"# {heading}\n\nSource: {url}\nFetched: {fetched_at}\n\n---\n\n{text}"


@dataclass(frozen=True)
class Planned:
    rel_path: str
    data: bytes
    text: str | None = None  # the converted page text, without the header block
    title: str = ""
    marked_text: str | None = None  # with --with-images: the page text with a token where each image stood
    images: tuple[tuple[str, str], ...] = ()  # (url, alt) by token number
    nonce: str = ""  # the random part of this run's image tokens


def plan_output(result: RawFetchResult, args: argparse.Namespace, canonical_url: str, fetched_at: str) -> Planned:
    media = result.content_type
    subject = [args.subject] if args.subject else []
    if media in HTML_TYPES:
        html = decode_text(result.body, result.charset)
        title = html_title(html)
        slug = check_segment(derive_slug(args.name, title, canonical_url), "slug")
        if args.keep_html:
            return Planned("/".join(["raw", *subject, slug + ".html"]), result.body)
        text = html_to_markdown(html)
        markdown = render_markdown(title, canonical_url, fetched_at, text)
        rel_path = "/".join(["raw", *subject, slug + ".md"])
        if args.with_images:
            nonce = secrets.token_hex(8)
            marked_html, images = mark_images(html, result.final_url or canonical_url, nonce)
            if images:
                marked_text = html_to_markdown(marked_html)
                return Planned(rel_path, markdown.encode("utf-8"), text, title, marked_text, tuple(images), nonce)
        return Planned(rel_path, markdown.encode("utf-8"), text)
    slug = check_segment(derive_slug(args.name, "", canonical_url), "slug")
    if media in TEXT_EXTENSIONS:
        return Planned("/".join(["raw", *subject, slug + TEXT_EXTENSIONS[media]]), result.body)
    if media in BINARY_EXTENSIONS:
        return Planned("/".join(["raw", *subject, slug + BINARY_EXTENSIONS[media]]), result.body)
    if media in IMAGE_EXTENSIONS:
        # AGENTS.md embeds raw images only as ![[raw/assets/...]], so images go under raw/assets/.
        return Planned("/".join(["raw", "assets", *subject, slug + IMAGE_EXTENSIONS[media]]), result.body)
    shown = media or "no Content-Type"
    raise FetchRefused(f"refusing to save {shown}: only HTML, text, JSON, PDF and image responses are saved")


IMAGE_FETCH_ERRORS = (FetchRefused, HttpStatusError, RateLimitError, ValueError, OSError, http.client.HTTPException)


def save_images(
    root: Path,
    planned: Planned,
    args: argparse.Namespace,
    fetcher: Callable[[str], str | FetchResult],
    sleep: Callable[[float], None],
) -> tuple[str, list[tuple[str, bytes]]]:
    """Fetch the images the kept page text refers to. Return the final text and the new files to write.

    An image already in raw/assets/ with the same bytes is embedded from where it is. A failed image
    leaves a note in the text and a line on stderr; it never stops the page.
    """
    assert planned.marked_text is not None
    subject = [args.subject] if args.subject else []
    stem = Path(planned.rel_path).stem
    manifest = build_manifest(root)
    new_files: list[tuple[str, bytes]] = []
    by_digest: dict[str, str] = {}
    replacements: dict[int, str] = {}
    counter = 0
    attempted = 0
    token_re = image_token_re(planned.nonce)
    for match in token_re.finditer(planned.marked_text):
        number = int(match.group(1))
        if number in replacements or number >= len(planned.images):
            continue
        url, alt = planned.images[number]
        # The address comes from the page: percent-encode it before it reaches the terminal or the saved file.
        shown = quote(url, safe=URL_SHOWN_SAFE)
        note = f"[image not saved: {shown}]"
        if attempted >= args.max_images:
            print(f"skipped image {shown}: over the --max-images limit of {args.max_images}", file=sys.stderr)
            replacements[number] = note
            continue
        attempted += 1
        try:
            check_url(url)
            result = fetch_with_retry(fetcher, url, sleep=sleep)
            if not isinstance(result, RawFetchResult) or result.content_type not in IMAGE_EXTENSIONS:
                kind = result.content_type if isinstance(result, RawFetchResult) else "text"
                raise FetchRefused(f"not an image ({kind or 'no Content-Type'})")
        except IMAGE_FETCH_ERRORS as exc:
            print(f"skipped image {shown}: {clean_line(str(exc))}", file=sys.stderr)
            replacements[number] = note
            continue
        digest = hashlib.sha256(result.body).hexdigest()
        rel_path = by_digest.get(digest)
        if rel_path is None:
            rel_path = next((path for path in find_duplicates(manifest, result.body) if path.startswith("raw/assets/")), None)
        if rel_path is None:
            while True:
                counter += 1
                rel_path = "/".join(["raw", "assets", *subject, f"{stem}-{counter}{IMAGE_EXTENSIONS[result.content_type]}"])
                target = root / rel_path
                if not (target.exists() or target.is_symlink()):
                    break
            new_files.append((rel_path, result.body))
        by_digest[digest] = rel_path
        alt = alt.replace("(", "[").replace(")", "]")
        replacements[number] = f"![[{rel_path}]]" + (f" ({alt})" if alt else "")

    def swap(match: re.Match[str]) -> str:
        return replacements.get(int(match.group(1)), "")

    return token_re.sub(swap, planned.marked_text), new_files


def write_new_file(root: Path, rel_path: str, data: bytes) -> Path:
    raw_root = (root / "raw").resolve()
    target = root / rel_path
    target.parent.mkdir(parents=True, exist_ok=True)
    resolved_parent = target.parent.resolve()
    if resolved_parent != raw_root and raw_root not in resolved_parent.parents:
        raise FetchRefused(f"{rel_path} would land outside raw/")
    # "xb" fails if the file appeared since the existence check: never overwrite.
    with open(resolved_parent / target.name, "xb") as handle:
        handle.write(data)
    return target


# --- CLI ----------------------------------------------------------------------------------------


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Save one web page into raw/ (only on the user's explicit request) and print its frontmatter values."
    )
    parser.add_argument("url", help="http or https URL to fetch.")
    parser.add_argument("--name", help="File slug (lowercase kebab-case). Default: from the page title or URL path.")
    parser.add_argument("--subject", help="Subject subfolder under raw/ (one kebab-case segment).")
    parser.add_argument("--root", default=".", help="Repository root. Defaults to the current directory.")
    parser.add_argument("--keep-html", action="store_true", help="Save HTML as the original .html bytes, no header.")
    parser.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT, help="Seconds per request (default 30).")
    parser.add_argument("--max-bytes", type=int, default=DEFAULT_MAX_BYTES, help="Size cap in bytes (default 5 MB).")
    parser.add_argument("--allow-private", action="store_true", help="Allow loopback, private and link-local hosts.")
    parser.add_argument("--proxy", help="HTTP proxy as http://host:port, or 'env' for the environment's proxy.")
    parser.add_argument("--with-images", action="store_true", help="Also save an HTML page's images under raw/assets/.")
    parser.add_argument("--max-images", type=int, default=DEFAULT_MAX_IMAGES, help="Most images to save (default 20).")
    parser.add_argument("--dry-run", action="store_true", help="Fetch and print what would be saved; write nothing.")
    args = parser.parse_args(argv)
    if args.timeout <= 0:
        parser.error("--timeout must be positive")
    if args.max_bytes <= 0:
        parser.error("--max-bytes must be positive")
    if args.max_images <= 0:
        parser.error("--max-images must be positive")
    return args


def main(
    argv: list[str],
    fetch: Callable[[str], str | FetchResult] | None = None,
    sleep: Callable[[float], None] = time.sleep,
) -> int:
    args = parse_args(argv)
    root = Path(args.root).resolve()
    image_files: list[tuple[str, bytes]] = []
    try:
        if args.name is not None:
            check_segment(args.name, "--name")
        if args.subject is not None:
            check_segment(args.subject, "--subject")
        check_url(args.url)
        if not (root / "raw").is_dir():
            raise FetchRefused(f"no raw/ directory under {root}")
        fetcher = fetch or make_fetch(
            args.allow_private, args.timeout, args.max_bytes, proxies=proxy_settings(args.proxy)
        )
        result = fetch_with_retry(fetcher, args.url, sleep=sleep)
        if not isinstance(result, RawFetchResult):
            # An injected fetch that returned text: treat it as an HTML page at the requested URL.
            result = RawFetchResult(
                html=result.html,
                http_status=result.http_status,
                fetched_at=result.fetched_at,
                body=result.html.encode("utf-8"),
                content_type="text/html",
                charset="utf-8",
                final_url=args.url,
            )
        final_url = urlunsplit(urlsplit(result.final_url or args.url)._replace(fragment=""))
        canonical_url = normalize_canonical_url(final_url)
        problem = canonical_url_problem(canonical_url)
        if problem:
            raise FetchRefused(f"final URL {problem}")
        fetched_at = result.fetched_at or utc_fetch_date()
        planned = plan_output(result, args, canonical_url, fetched_at)
        target = root / planned.rel_path
        if target.exists() or target.is_symlink():
            print(f"refusing to overwrite existing file: {planned.rel_path}", file=sys.stderr)
            return 1
        duplicates = find_duplicates(build_manifest(root), planned.data)
        if not duplicates and planned.text is not None:
            duplicates = body_duplicates(root, planned.text)
        if duplicates:
            print(f"refusing to save a duplicate of {duplicates[0]}", file=sys.stderr)
            return 1
        if planned.marked_text is not None:
            text, image_files = save_images(root, planned, args, fetcher, sleep)
            markdown = render_markdown(planned.title, canonical_url, fetched_at, text)
            planned = Planned(planned.rel_path, markdown.encode("utf-8"), planned.text)
        if not args.dry_run:
            for image_path, image_data in image_files:
                write_new_file(root, image_path, image_data)
            write_new_file(root, planned.rel_path, planned.data)
    except HttpStatusError as exc:
        print(f"http_status: {exc.status}")
        print(f"fetch failed: {exc}; nothing saved", file=sys.stderr)
        return 1
    except RateLimitError:
        print("http_status: 429")
        print("fetch failed: rate limited after retries; nothing saved", file=sys.stderr)
        return 1
    except FileExistsError as exc:
        print(f"refusing to overwrite existing file: {exc.filename}", file=sys.stderr)
        return 1
    except FetchRefused as exc:
        print(f"refused: {exc}; nothing saved", file=sys.stderr)
        return 1
    except ValueError as exc:
        # A URL that urllib or http.client cannot represent, for example a malformed host or port.
        print(f"refused: invalid URL ({exc}); nothing saved", file=sys.stderr)
        return 1
    except (OSError, http.client.HTTPException, ssl.SSLError) as exc:
        print(f"fetch failed: {exc.__class__.__name__}: {exc}; nothing saved", file=sys.stderr)
        return 1

    print(f"{'would write' if args.dry_run else 'wrote'} {planned.rel_path}")
    print(f"canonical_url: {canonical_url}")
    print(f"fetched_at: {fetched_at}")
    print(f"http_status: {result.http_status}")
    print(f"raw_sha256: {hashlib.sha256(planned.data).hexdigest()}")
    for image_path, _data in image_files:
        print(f"image: {image_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
