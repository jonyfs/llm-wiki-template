# Merge and rename procedures

Read on demand when two pages cover the same subject, or when a page's slug must change. Both procedures change links across the wiki, so show the user the plan first and write only after they agree. Never touch `raw/`.

## Find every inbound reference

Run both, because neither covers everything:

- `python3 scripts/wiki_search.py --backlinks <slug>` lists content pages that link to the slug, in the body or in `sources` frontmatter, including claim citations such as `[[slug]] C3`.
- `rg -n "\[\[<slug>(\]\]|\||#)" wiki/` also finds `wiki/index.md` entries, learning paths, aliased links (`[[slug|text]]`), and section links (`[[slug#heading]]`). It also shows old `wiki/log.md` entries; leave those as they are, since the log is append-only history.

## Rename a slug

1. Pick the new slug: lowercase `kebab-case`, unique across all four content directories. Check with `python3 scripts/wiki_search.py "<new-slug>"` and `ls wiki/*/<new-slug>.md wiki/*/*/<new-slug>.md`.
2. Collect inbound references as above and show the list to the user.
3. Move the file: `git mv wiki/<type>/<old>.md wiki/<type>/<new>.md` (keeps history). Update `title` if the human title changes too.
4. Replace `[[old]]`, `[[old|`, and `[[old#` with the new slug in every page found, keeping aliases, section anchors, and claim ids (`C<n>`) unchanged.
5. Update the `sources` frontmatter of every dependant page. Set `updated_at` only on pages whose content changed materially; a pure link rename is not material.
6. Update the entry in `wiki/index.md` and any learning path that names the page.
7. Append `## [YYYY-MM-DD] maintenance | Rename <old> to <new>` to `wiki/log.md`.
8. Run `python3 scripts/lint.py`. A missing link target means a reference was missed.

## Merge two pages

1. Choose the surviving page: usually the older slug, the one with more inbound links, or the one whose title matches the subject's common name. For `source` pages, merge only if both cite the same raw file; two raw files mean two source pages, even when they overlap.
2. Collect inbound references to the page that will go away, and show the user the plan: surviving page, content to move, links and dependants to change.
3. Move the unique content into the surviving page: claims, examples, footnotes, related links, and every contradiction or open question. Keep both pages' `sources` entries, without duplicates. Set `updated_at`.
4. If the removed page is a `source` page with a `## Claims ledger`, append its claims to the surviving ledger under new ids, and rewrite citations `[[old]] C<n>` to the new ids. Never renumber the surviving page's existing claims.
5. Repoint every inbound link and `sources` entry from the removed slug to the surviving slug, as in the rename procedure.
6. Delete the removed page's file and its `wiki/index.md` entry. Fix learning paths.
7. Append `## [YYYY-MM-DD] maintenance | Merge <removed> into <surviving>` to `wiki/log.md`, listing the pages changed.
8. Run `python3 scripts/lint.py` and fix what it reports. Then offer one commit whose message is the log heading text.
