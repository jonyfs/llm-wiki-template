# Citations and cross-links

Read on demand. Detailed footnote and link mechanics for normal prose. The core rules (bare [[slug]] for wiki pages, footnotes for raw support, ![[raw/assets/...]] embeds) remain in AGENTS.md.

## Citations and cross-links

- Footnotes are allowed on any page type.
- In normal prose, use bare `[[slug]]` links for wiki-page support.
- In normal prose, use Markdown footnotes for direct support from `raw/`.
- When embedding a downloaded image stored in the raw corpus, use a `![[raw/assets/...]]` wiki link rather than leaving a website image URL in place or using a plain relative Markdown path.
- When a sentence is supported by both wiki pages and raw material, prefer an inline bare `[[slug]]` link plus a raw-source footnote.
- Footnotes are for attribution and locator detail only, not for side arguments, caveats, definitions, or overflow explanation.
- In raw-source footnotes, put the direct `[[raw/...]]` link first, then add the shortest useful locator detail.
- These rules apply to normal prose only. They do not change frontmatter `sources`, `Related pages`, `wiki/index.md`, or other structural link areas, which continue using normal wiki links.
- In `synthesis` pages, `## Evidence base` should function as an evidence map rather than a flat bibliography.
- Use the fixed subgroup headings `### Supports`, `### Conflicts or tensions`, and `### Gaps or missing evidence` when they are relevant.
- Each evidence bullet should begin with a short claim fragment or question fragment, then a colon, then the supporting `[[slug]]` and `[[raw/...]]` links.
- `synthesis` pages should cite the supporting wiki pages and source pages they rely on, but the evidence section should make the reasoning traceable rather than merely listing links.
- Use `## Unresolved points` to preserve direct contradictions and evidentiary gaps. If `## Synthesized answer` privileges one interpretation over another, say why and keep the counterevidence explicit rather than deleting it from the page.
- New or materially updated pages should include meaningful links to the most relevant related pages whenever those relationships are known.
- Avoid isolated pages. If a page belongs in the wiki, it should usually connect to existing entities, concepts, or syntheses.

## Footnote behavior (wiki-writing)

- In normal prose, cite wiki pages inline with bare `[[slug]]` links.
- In normal prose, cite `raw/` materials with Markdown footnotes when the prose depends directly on them.
- Treat footnotes as attribution and locator detail only, not as a place for side arguments, caveats, definitions, or extra explanation.
- Use a raw footnote when a claim is quoted, dated, numerical, source-specific, potentially disputed, surprising, or otherwise grounded directly in `raw/` material.
- A raw footnote is optional for broad orienting statements that are immediately followed by a cited supporting sentence or paragraph.
- A raw footnote is discouraged for generic setup sentences and repeated restatements of a claim already cited in the same short paragraph.
- When adjacent sentences rely on the same raw source and the same locator or tight locator range, one footnote may cover them both. Split footnotes when the support shifts to a different section, page, source, or evidentiary strength.
- When a sentence is supported by both wiki pages and raw material, prefer an inline `[[slug]]` link plus a raw footnote.
- In raw-source footnotes, put the `[[raw/...]]` link first, then add the shortest useful locator detail.

## Verbatim quotes in raw footnotes

A raw footnote may carry a short verbatim quote from the raw file after the locator:

```md
Students who spaced their reviews recalled more after a month.[^1]

[^1]: [[raw/2024-spacing-study.md]], results section: "recalled 21% more items after 30 days"
```

- `scripts/lint.py` checks every double-quoted string (straight `"..."` or curly quotes) of 12 or more characters in a footnote whose first item is a `[[raw/...]]` link. The quote must occur in that raw file, or lint reports `quote not found in raw/...` as a violation. When one footnote cites a second raw file, the quotes after that link are checked against the second file. Quoted strings in `## Claims ledger` claim text are checked the same way.
- Before comparing, lint turns curly quotes and apostrophes into straight ones, collapses every whitespace run (line breaks included) into one space, and ignores trailing `, ; : . ! ?` inside the quote. Everything else must match exactly, including case.
- An ellipsis (`...`, `…`, `[...]`, or `[…]`) splits the quote into pieces. Each piece of 12 or more characters must occur in the raw file, in order, so you can drop words from the middle of a long passage: `"spaced reviews over two weeks ... after 30 days in the follow-up"`. Do not cut a quote so that its meaning changes.
- Only the footnote's definition line is read, not indented continuation lines. Text inside backticks is not checked.
- Only text raw files are checked (`.md`, `.txt`, `.html`, `.csv`, `.json`, and similar). PDFs and images are skipped, so a quote citing them is not verified.
- Add a quote for numerical, dated, disputed, or surprising claims, where a reader most needs the exact words. It is optional for other claims. Quotes shorter than 12 characters are not checked, so make a quote long enough to be distinctive.

## Claims ledger

A `source` page may end with an optional `## Claims ledger` section (after `## Open questions`). Each line is `- C<n>: <claim text> [[raw/...]]`, with ids `C1`, `C2`, and so on, unique within the page. Every claim cites the single canonical raw file listed in `sources`. Cite a ledger claim in other pages as `[[slug]] C<n>`. `lint.py` rejects malformed lines (wrong shape, blank text, indented bullet, trailing whitespace, or a second wikilink on the line), duplicate ids, a non-canonical raw file, an empty ledger, a duplicate `## Claims ledger` heading, a ledger that is not the last level-2 section, and a page whose frontmatter does not carry exactly one canonical `[[raw/...]]` source. Claim ids are append-only: never renumber or reuse a deleted id, because other pages cite claims by number.
