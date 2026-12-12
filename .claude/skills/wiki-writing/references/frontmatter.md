# Frontmatter fields

Read on demand when writing or checking page frontmatter. `AGENTS.md` keeps the minimal schema; this file holds the allowed values and the optional fields. `scripts/lint.py` enforces all of it. Example frontmatter for each page type is in `body-templates.md`.

## Fields on every page

| Field | Required | Value |
|-------|----------|-------|
| `title` | yes | The canonical human title of the page. |
| `type` | yes | `source`, `entity`, `concept`, or `synthesis`. |
| `sources` | yes | A list of wiki-link strings: `[[raw/...]]` for raw files (including `[[raw/assets/...]]`), bare `[[slug]]` for supporting wiki pages. |
| `created_at` | yes | Creation date, `YYYY-MM-DD`. |
| `updated_at` | yes | Date of the last material edit, `YYYY-MM-DD`. Do not bump it for a typo or link fix. |

If page `A` lists `[[B]]` in `sources`, `A` depends on `B` for refresh. Body links never create that dependency.

## Fields on source pages only

| Field | Required | Value |
|-------|----------|-------|
| `source_role` | yes | How the source is used in research, not how prestigious it is: `primary` (main evidence or specification), `secondary` (interprets primary material), `reference` (definitions, background), `operational` (live procedures, runbooks), or `informal` (notes, threads, chats). |
| `raw_sha256` | yes | The SHA-256 of the single canonical raw file, set when the page is created. Compute it with `python3 -c "import hashlib,sys; print(hashlib.sha256(open(sys.argv[1],'rb').read()).hexdigest())" raw/<file>`. Later changes are reconciled by `python3 scripts/refresh.py` (see `wiki-maintenance`). |
| `source_format` | no | `paper`, `article`, `book`, `report`, `spec`, `documentation`, `dataset`, `benchmark`, `transcript`, `notes`, or `other`. |
| `authors` | no | A list of non-empty strings. |
| `published_at` | no | Publication date, `YYYY-MM-DD`. |
| `canonical_url` | no | Absolute `http` or `https` URL of the original. |
| `fetched_at` | no | UTC date the source was fetched from the web, `YYYY-MM-DD`. |
| `http_status` | no | Integer from 100 to 599: the HTTP status of that fetch. |

A `source` page lists exactly one `[[raw/...]]` file in `sources`. Keep the single-file source model: an appendix, a dataset card, a changelog, or a text extract of a PDF is its own raw file with its own `source` page.

None of the source-only fields may appear on `entity`, `concept`, or `synthesis` pages.

## What the template does not use

Do not add tags, status, confidence, scores, review dates, or other custom fields. The schema stays narrow on purpose; `CONTRIBUTING.md` lists the reasons under "Design boundaries".
