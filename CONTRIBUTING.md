# Contributing

Thanks for considering a contribution. This template stays small and dependency-free (Python stdlib only), so please keep changes aligned with that.

## Quick start

```bash
git clone https://github.com/jonyfs/llm-wiki-template.git
cd llm-wiki-template
python3 -m unittest discover -s tests -t .
python3 scripts/lint.py
python3 scripts/refresh.py --check
```

## Guidelines

- Run the test suite and lint before opening a PR; both must pass.
- Keep the always-loaded `AGENTS.md` under 8 KB (`tests/test_agents_size.py` checks it); move detail into skills, their `references/` files, or `docs/`.
- Edit `AGENTS.md` and `.agents/` only, then run `python3 scripts/sync_agent_files.py` to refresh the agent copies (`CLAUDE.md`, `.claude/skills`, `.opencode/`, and the others listed in `.agents/template-manifest`).
- Prefer updating existing pages/code over creating near-duplicates.
- Match the existing style: lowercase kebab-case slugs, YAML frontmatter, one logical line per paragraph.
- Do not add runtime dependencies; the zero-dependency rule is intentional.
- Do not write into `raw/` from tooling; it is a protected corpus.

## GitHub Pages synchronization

This rule applies to the template repository itself. Notebooks created with `scripts/new-llm-wiki.sh` or `.ps1` drop the site, and this section of `AGENTS.md`, unless you pass `--keep-pages` (`-KeepPages` in PowerShell).

- The project publishes a static site from `github-pages/index.html` via `.github/workflows/pages.yml`, which rebuilds on every push to `main`.
- Any change to documentation (`README.md`, `docs/`, `CHANGELOG.md`, `AGENTS.md` sections, or `wiki/` content surfaced on the site) must be checked for inclusion in the published site. If the change affects what visitors should see, update `github-pages/index.html` (or add the file to the `github-pages/` directory or the workflow's `_site` copy list) in the same change, so documentation and the site never drift.
- The workflow copies the entire `github-pages/` directory into `_site`, then copies `README.md`, `docs/`, and selected documentation files. Add new site assets under `github-pages/`; add new documentation files to the workflow copy list when they should be publicly readable.
- The humanizer pass (`.agents/skills/humanizer/`) covers the site copy in `github-pages/` too. Pages with translations (`github-pages/assets/i18n.js`) need the same pass in every language.
- After editing docs, verify the site still builds (workflow green) and that the live URL reflects the change. A doc change that is not reflected on the site is an incomplete change.
- If you fork the template and keep the site, keep this rule so your published docs stay current.

## Design boundaries

The template declines some features on purpose. Please do not propose them as defaults; a notebook owner can still add them locally.

- Confidence scores and status fields: they go stale silently and invite false precision; the wiki states uncertainty in prose and keeps contradictions in named sections.
- Typed link ontologies (for example `supports` or `contradicts` link kinds): plain `[[slug]]` links plus synthesis evidence sections carry the relation in words that a reader can check.
- Embeddings or a database as a dependency: the wiki must work with markdown, `wiki/index.md`, and stdlib scripts; `scripts/wiki_search.py` uses SQLite from the standard library and its index can always be rebuilt or skipped.
- Per-page review timers or expiry dates: `python3 scripts/refresh.py --check` detects real raw drift, and lint can warn about old sources with `--max-source-age-years`.
- Extra top-level memory or context folders: `raw/`, `wiki/`, `AGENTS.md`, and `.agents/skills/` are the whole model, and each extra folder is another place an agent must remember to read.
- Background fetching: no script fetches anything unless the user runs it for a specific URL. `scripts/fetch_to_raw.py` is the one helper that downloads: one page per run, from the URL it is given, plus that page's images when `--with-images` is passed. Nothing polls feeds, follows links or refreshes sources on its own, and `scripts/web_tools.py` only cleans HTML that someone else fetched.

## Reporting issues

Use the issue templates. For security issues, see `SECURITY.md`.

## License

By contributing, you agree your contributions are licensed under the MIT License.
