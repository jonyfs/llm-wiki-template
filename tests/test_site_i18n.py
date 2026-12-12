"""Every visible English string on the site has a Portuguese and a Spanish row in assets/i18n.js.

i18n.js translates by exact text: it walks the text nodes of <body>, trims each one and looks the result up
in I18N_ROWS. It skips text inside script, style, code, pre and textarea, and anything inside an element with
the class "qs" (command examples). It also translates the attributes data-i18n-aria and data-i18n-ph, and the
page title. This test collects the same strings from index.html, so a new or edited sentence without its rows
fails here instead of showing up in English on the Portuguese and Spanish pages.
"""
import json
import re
import unittest
from html.parser import HTMLParser
from pathlib import Path

SITE = Path(__file__).resolve().parent.parent / "github-pages"
SKIP_TAGS = {"script", "style", "code", "pre", "textarea"}
VOID_TAGS = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr"}
ATTRS = ("data-i18n-aria", "data-i18n-ph")


def load_rows():
    js = (SITE / "assets" / "i18n.js").read_text(encoding="utf-8")
    match = re.search(r"const I18N_ROWS = (\[.*?\]);\n", js, re.S)
    if not match:
        raise AssertionError("I18N_ROWS not found in i18n.js")
    title = re.search(r'const EN_TITLE = "([^"]*)"', js)
    return json.loads(match.group(1)), title.group(1) if title else None


class _Collector(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.stack = []  # (tag, inside a skipped area)
        self.in_body = False
        self.strings = []

    def _attrs(self, attrs):
        for name in ATTRS:
            value = attrs.get(name)
            if value:
                self.strings.append(value)

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "body":
            self.in_body = True
        self._attrs(attrs)
        if tag in VOID_TAGS:
            return
        skipped = tag in SKIP_TAGS or "qs" in (attrs.get("class") or "").split()
        inherited = bool(self.stack) and self.stack[-1][1]
        self.stack.append((tag, skipped or inherited))

    def handle_startendtag(self, tag, attrs):
        self._attrs(dict(attrs))

    def handle_endtag(self, tag):
        for i in range(len(self.stack) - 1, -1, -1):
            if self.stack[i][0] == tag:
                del self.stack[i:]
                return

    def handle_data(self, data):
        text = data.strip()
        if not self.in_body or not text:
            return
        if self.stack and self.stack[-1][1]:
            return
        self.strings.append(text)


def page_strings(name):
    collector = _Collector()
    collector.feed((SITE / name).read_text(encoding="utf-8"))
    collector.close()
    return list(dict.fromkeys(s for s in collector.strings if re.search(r"[A-Za-z]", s)))


class SiteTranslationTest(unittest.TestCase):
    def test_rows_have_three_non_empty_strings(self):
        rows, _ = load_rows()
        for row in rows:
            self.assertEqual(len(row), 3, row)
            for text in row:
                self.assertIsInstance(text, str, row)
                self.assertTrue(text.strip(), f"empty translation in row {row}")

    def test_every_visible_string_has_portuguese_and_spanish(self):
        rows, title = load_rows()
        keys = {row[0] for row in rows}
        strings = page_strings("index.html")
        self.assertGreater(len(strings), 100, "the parser found too few strings; check the collector")
        if title:
            strings.append(title)
        missing = [s for s in strings if s not in keys]
        self.assertFalse(missing, "add [English, Portuguese, Spanish] rows to github-pages/assets/i18n.js for:\n" + "\n".join(missing))


if __name__ == "__main__":
    unittest.main()
