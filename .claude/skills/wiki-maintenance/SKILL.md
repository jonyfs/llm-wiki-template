---
name: wiki-maintenance
description: Use when refreshing, linting, or auditing a wiki based on this template. Covers refresh versus lint boundaries, raw-drift interpretation, health-check tactics, merging and renaming pages, second-reader checks, the weekly review, the purpose block, schema changes, and when maintenance should or should not rewrite wiki content.
---

# Wiki Maintenance

Use this skill before refresh, lint, drift, or broader health-check work in a repository derived from this template.

## Purpose

The goal of maintenance work is to keep the wiki internally consistent, well linked, current against its raw corpus, and compliant with the repo contract without collapsing refresh and lint into the same operation.

## Commands

| Command | Writes | What it does |
|---------|--------|--------------|
| `python3 scripts/refresh.py --check` | nothing | Reports raw drift: source pages whose raw file no longer matches `raw_sha256`, or that have none, and the pages that depend on them through `sources`. Exits 1 on drift. Alias: `--dry-run`. |
| `python3 scripts/refresh.py` | `raw_sha256` on source pages | Prints the same report, then records the new hashes. Run it only after the dependent pages are handled, because it clears the drift signal. |
| `python3 scripts/lint.py` | `.cache/` | Schema, links, index, log, raw hashes, verbatim quotes in raw footnotes. Exits 1 on violations; warnings (such as raw files with no source page) do not fail. Add `--no-cache` to write nothing. |
| `python3 scripts/lint.py --changed-only` | `.cache/` | Full checks on pages changed in git; links, `sources` targets, and raw hashes still on every page. |
| `python3 scripts/lint.py --check-raw-immutable` | `.cache/` | Also fails when a git-tracked file under `raw/` was modified or deleted relative to `HEAD`. |
| `python3 scripts/lint.py --suggest` | `.cache/` | Advisory, never fails: unlinked mentions of other pages' titles, and wanted pages (capitalized phrases on 3 or more pages that have no page). |
| `python3 scripts/lint.py --open-items` | `.cache/` | Report, never fails: the content of every open question, tension, unresolved point, and missing-evidence section in the wiki. |

## Pick the right operation

Use refresh for raw-drift work:

- run `python3 scripts/refresh.py --check`, not `lint`
- reconcile `raw_sha256` on `source` pages
- identify changed source pages and downstream dependencies from `sources` frontmatter
- produce the deterministic ordered report of pages that should be refreshed next

Use lint for health-check work:

- contradictions between pages
- stale claims superseded by newer sources
- orphan pages or weak integration
- broken or ambiguous wikilinks
- missing or malformed frontmatter
- missing `source_role` or invalid `source_format`
- missing or malformed `raw_sha256`
- bad date formats
- bad filename hygiene or duplicate titles
- missing required section headings or missing unheaded leads
- prose that is technically valid but still assumes too much field familiarity or uses avoidably dense wording
- malformed synthesis `## Evidence base` structure
- missing index entries or index summaries
- weak `## Related pages` integration
- filename or directory violations
- index gaps, slug drift, or collision risk
- missing or stale learning paths for mature topic clusters
- mature clusters that need comparison syntheses or map syntheses
- research gaps worth surfacing

## Refresh workflow

1. Run `python3 scripts/refresh.py --check`. It writes nothing.
2. Read the report rather than treating refresh as a content rewrite. Confirm which source pages changed and which downstream pages were identified through `sources` links.
3. Read the changed raw files and rewrite only the reported pages that materially need revision. Update `updated_at` only where the content changed materially.
4. Run `python3 scripts/refresh.py` to record the new hashes.
5. Run `python3 scripts/lint.py` and fix what it reports.
6. Update `wiki/index.md` and `wiki/log.md` (`## [YYYY-MM-DD] refresh | <title>`) only if the wiki changed materially.

Dependency rules for refresh:

- If page `A` lists `[[B]]` in `sources`, `A` depends on `B`.
- Body wikilinks are navigational and never create refresh dependencies.
- `source` pages must carry exactly one canonical `[[raw/...]]` reference and a `raw_sha256`. Refresh can backfill a missing hash.

Refresh must not:

- rewrite dependent wiki pages directly
- treat body wikilinks as refresh dependencies
- rewrite `wiki/index.md` or `wiki/log.md` on its own

## Lint workflow

1. Run `python3 scripts/lint.py` (add `--check-raw-immutable` in a git repository) and fix violations first. They are contract breaks.
2. Run `python3 scripts/lint.py --suggest` and `python3 scripts/lint.py --open-items`. Treat their output as leads: change a page only when reading it confirms the problem.
3. Start from `wiki/index.md` and check whether learning paths still describe useful reading routes through the current page set.
4. Inspect the pages the scans flagged for structural defects, integration gaps, and stale or contradictory claims (`scripts/lint.py` also validates the optional `## Claims ledger` on source pages; treat it as schema, never strip it as a stray heading).
5. Identify page clusters that would be easier to learn from with a comparison synthesis or map synthesis.
6. End the report with the "Next sources and questions" block below.
7. Record the lint pass in `wiki/log.md` (`## [YYYY-MM-DD] lint | <title>`) only if it materially affects the wiki or future work.

### Next sources and questions

Every lint pass ends with this block in the report to the user:

```md
## Next sources and questions

- <question or candidate source> (raised by [[page-slug]]: <one-line reason>)
```

List 3 to 7 items. Each item names the page that raised it: an open question, a gap in an evidence section, a wanted page, or a claim that rests on one informal source. If you have web search, you may use it to find candidate sources and give their titles and URLs. Adding anything to `raw/` still needs the user's explicit approval.

## Cost-aware scan order

Prefer a cheap structural pass before broad manual reading:

1. `python3 scripts/lint.py` output and `wiki/index.md` for the current catalog and obvious gaps
2. `wiki/index.md` learning paths for stale, missing, or poorly ordered reading routes
3. `python3 scripts/lint.py --suggest` and `--open-items` output
4. `python3 scripts/wiki_search.py --backlinks <slug>` and targeted `rg` scans for weakly integrated pages
5. section-level reads from pages that the structural pass identified as risky
6. full-page reads only for the pages that still need editorial judgment after the cheaper scans

Do not treat broad manual reading as the default lint strategy.

## How to interpret issues

- Treat contradictions as signals to preserve, explain, or route for follow-up, not as proof that one page must be flattened into another.
- Treat weak integration as a page-shape problem: missing related links, missing index presence, or missing synthesis context.
- Treat missing learning paths as navigation debt when a cluster has enough pages that a reader needs a route.
- Treat missing comparison or map syntheses as learning-structure gaps, not schema gaps.
- Treat expert-only shorthand or needless density as a writing-quality issue when it blocks a careful newcomer from following an otherwise valid page.
- Treat malformed frontmatter and slug issues as contract violations, not editorial preferences.
- Treat missing `raw_sha256` on a `source` page as refresh-related maintenance, not as a reason to rewrite unrelated content.

## When maintenance should rewrite content

Rewrite pages after maintenance only when:

- the refresh report identifies them as drift-affected
- the lint pass exposes a real contradiction, stale claim, or integration gap that requires a content change
- fixing the issue materially improves correctness or navigability

Do not rewrite pages just because maintenance surfaced a question, a possible future improvement, or an editorial preference. Before rewriting a paragraph the human may have edited, check `git log -p -- <page>` and keep their edits.

## Merge and rename

To merge two pages about the same subject, or to change a page's slug, follow `references/merge-and-rename.md`. Show the user the plan (pages, links, and dependants to change) and wait for agreement before writing.

## Second-reader check (on request)

Use this when the user asks for it, typically for a page they will publish or base a decision on.

1. Start a fresh session or a subagent that did not write the page. Give it only the page and the raw files the page cites (its `sources` and footnotes).
2. Ask it to list two things: statements in the page that the cited sources do not support, and quotes cut so that their meaning changes. For each item it gives the sentence, the source location, and the problem.
3. The second reader fixes nothing and records no status field on the page. Show its list to the user, who decides what to change; changes then follow the normal writing rules.
4. When the check finds a material problem, note it in `wiki/log.md` as `## [YYYY-MM-DD] review | <page title>`.

## Weekly review (suggested)

A read-only pass the user can run once a week, for example through `/wiki-lint weekly review`:

1. `python3 scripts/lint.py --no-cache`
2. `python3 scripts/lint.py --no-cache --suggest`
3. `python3 scripts/lint.py --no-cache --open-items`
4. `grep "^## \[" wiki/log.md | tail -10`

Report violations, the strongest suggestions, open items that newer sources may now settle, and the "Next sources and questions" block. Write nothing; offer fixes for the user to approve.

## Purpose and focus block

`wiki/index.md` may open with a `## Purpose and focus` section: the notebook's purpose, its key questions, its scope (what is in and out), and its current focus, in at most about 150 words. Lint accepts it; it is not a catalog section. Ingest uses it to decide what to emphasize, and query uses it to frame answers.

When the user asks to set it, or when another skill offers it on a new notebook, run a short interview. Ask one question at a time and wait for each answer:

1. What is this notebook for?
2. Which questions do you want it to answer?
3. What is out of scope?
4. What are you focused on right now?

Then draft the block, show it, and write it only after the user approves. Update it with the user when their focus changes, and log the change as `## [YYYY-MM-DD] maintenance | Update purpose and focus`.

## Schema changes

The schema (`AGENTS.md` and the skills) should change as the user learns what works. When the user corrects a convention, or the same workaround has been needed twice:

1. Propose a small diff to `AGENTS.md` or the relevant `SKILL.md`, with one sentence on why.
2. Wait for approval. Apply only the approved diff.
3. Run `python3 scripts/sync_agent_files.py` so the agent copies match. Keep `AGENTS.md` under 8 KB; put detail in the skill instead.
4. Log it as `## [YYYY-MM-DD] schema | <title>`.

## Finishing

The lint checklist, pitfalls, and completion checklist are in `references/checklists.md`. Run the completion checklist before finishing any wiki-changing task. Then offer one commit whose message is the log heading text (for example `refresh | <title>`). Do not commit without the user's go-ahead.

## Common failure modes

- Using `lint` when the task is really raw drift
- Running `python3 scripts/refresh.py` before handling the dependent pages, which clears the drift report
- Letting refresh rewrite the wiki directly instead of producing the next-work report
- Treating body wikilinks as refresh dependencies
- Opening large numbers of full pages before a cheaper structural scan has identified which pages actually need attention
- Fixing page prose when the actual issue is an index or link-graph problem
- Treating every `--suggest` hit as a defect
- Ending a lint pass without the "Next sources and questions" block
- Adding a source to `raw/` that a lint pass suggested, without the user's approval
- Logging every maintenance scan even when it produced no material effect
