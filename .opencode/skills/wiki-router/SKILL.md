---
name: wiki-router
description: Use first when a request about this LLM wiki is unclear or when choosing which repo-local wiki skill applies. Holds the complete routing table and maps the request to exactly one playbook skill.
---

# Wiki Router

Use this skill to pick one playbook. It does not do the work itself, and it does not chain several skills.

## Route table

| Request | Load exactly this skill |
|---------|-------------------------|
| Write or revise wiki prose for any page type | `wiki-writing` |
| Add, ingest, or integrate one source already in `raw/` | `wiki-ingest` |
| Ingest many raw files at once, or every raw file that has no source page yet (batch) | `wiki-ingest` |
| Ask a question about the wiki's subject, with or without saving the answer | `wiki-query` |
| Make a table, diagram, slide deck, or chart from the wiki | `wiki-query` |
| Answer a question with no file changes allowed | `wiki` |
| Remove a subject, page, link, footnote, or index entry | `wiki-delete` |
| Check raw drift, run lint or a health check, find orphans or broken links | `wiki-maintenance` |
| Merge two duplicate pages, or rename a page's slug | `wiki-maintenance` |
| Second-reader check of a page before it is published or used for a decision | `wiki-maintenance` |
| Weekly review, open questions, or "what should I read next" | `wiki-maintenance` |
| Set or change the notebook's purpose, key questions, scope, or current focus | `wiki-maintenance` |
| Change a convention in `AGENTS.md` or a skill | `wiki-maintenance` |
| Update this notebook with the template's newer skills, scripts, tests and rules | `wiki-update` |
| Ask whether the template has a new release, or what a new release brings | `wiki-update` |
| Write or revise prose outside `wiki/` (`README.md`, `docs/`, commit or PR text) | `humanizer` |

`humanizer` also runs on top of every skill above that writes prose. Each playbook says when.

If no row fits, ask the user one clarifying question. Do not load several skills to cover the gap.

## Disambiguation

- A plain question with no write request goes to `wiki-query`. `wiki-query` answers first and then offers to file the answer; it never writes a page unless the user agrees.
- Read-only wording such as "do not write", "read-only", or "just tell me" overrides every other row and routes to `wiki`.
- A URL, PDF, or pasted text that is not in `raw/` is not an ingest request yet. Ask whether to add it to `raw/` first, and add it only on explicit instruction.
- A request to fix raw drift is `wiki-maintenance`, not `wiki-ingest`.
- Removing a subject is `wiki-delete`. Merging two pages about the same subject keeps the subject, so it is `wiki-maintenance`.
- Pulling in changes from the template (a fork or copy getting newer skills and scripts) is `wiki-update`, not `wiki-maintenance`.
- Using this wiki from another project is not a skill here. Tell the user to run `python3 scripts/install_llm_wiki.py --agent claude` (or `--agent opencode`, or `--target <dir>`) from this repository; it installs a read-only `llm-wiki` skill and an `llm-wiki-ingest` skill that point back to this wiki.

## Rules

- State the chosen route in one line before loading the skill.
- Each playbook loads its own dependencies. For example, `wiki-ingest` tells you when to also use `wiki-writing`. The router does not chain them.
