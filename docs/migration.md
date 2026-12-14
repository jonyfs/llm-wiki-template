# Migration for derived wikis

Read only when updating a wiki derived from an older version of this template.

If you are updating an existing wiki derived from an older version of this template:

- Rename `## Citations or supporting pages` to `## Evidence base` on synthesis pages.
- Add required `source_role` to every `source` page.
- Add optional `source_format` only when it adds real retrieval value.
- Keep related artifacts as separate `source` pages instead of bundling multiple canonical raw files into one page.
- Subject subfolders are optional. Existing flat wikis keep working unchanged; to adopt them, move pages under `wiki/<type>/<subject>/` (one level only) and update any hardcoded paths. Raw files may likewise be grouped under `raw/<subject>/`.

## Integrity checks and the wiki-lint workflow

These changes reach a notebook when it takes this update with `/wiki-update` or `scripts/update-llm-wiki.sh`.

- `python3 scripts/lint.py` now fails when a source page's `raw_sha256` does not match its raw file. Before you rely on lint again, run `python3 scripts/refresh.py --check`. It lists the source pages whose raw file changed, writes nothing, and exits with status 1 when there is drift. Review those pages, update any claims the new raw file no longer supports, then run `python3 scripts/refresh.py` to record the new hashes.
- Lint also checks quotes now. In a footnote that cites a raw text file, and in a `## Claims ledger` line, every double-quoted passage of 12 characters or more must appear in that raw file. Curly quotes count as straight ones and runs of spaces count as one space; otherwise the match is exact. To fix a failure, copy the words exactly from the source, or remove the quotation marks and paraphrase. PDFs, images and other binary raw files are skipped.
- `python3 scripts/wiki_search.py` now exits with status 1 and prints `no matches` when nothing is found. A script that called it and expected status 0 for an empty result needs to allow 1.
- The updater does not change `.gitattributes`, so add this line to yours by hand. It stops Git from converting line endings in `raw/`, which would change the bytes that `raw_sha256` records:

  ```text
  **/raw/** -text
  ```

  If the notebook was ever checked out on Windows with `core.autocrlf` turned on, run `git add --renormalize raw/` and commit the result, or check the files out again. If you keep raw files in Git LFS, keep your LFS rules as they are.
- `.github/workflows/wiki-lint.yml` arrives with the update. It runs lint and `refresh.py --check` when a push or pull request changes `wiki/` or `raw/`, and on a pull request it fails if a file already in `raw/` was changed or deleted. Fix any hash drift first, or its first run fails.
- `.githooks/pre-commit` also arrives with the update. It stays off until you run `git config core.hooksPath .githooks` in your clone.
- `AGENTS.md` is shorter. The skill routing table moved to the `wiki-router` skill, the frontmatter field detail moved to `.agents/skills/wiki-writing/references/frontmatter.md`, and the GitHub Pages rule moved to `CONTRIBUTING.md`. If you customized `AGENTS.md`, the updater leaves a `.template-new` file next to it. Merge your own rules into the new file and keep it at or under 8 KB, because `tests/test_agents_size.py` checks that size.
- `.claude/settings.json` reaches a notebook only when it has no settings file yet. To add the rule to an existing file, put `"Edit(/raw/**)"` in the `ask` list under `permissions`. Claude Code then asks before its file tools change anything in `raw/`. Shell commands are not covered, so keep `lint.py --check-raw-immutable` or the wiki-lint workflow as the check.
- `scripts/fetch_to_raw.py` arrives with the update. It saves one web page into `raw/` when you run it with a URL, and prints the `canonical_url`, `fetched_at`, `http_status` and `raw_sha256` values for the source page. It is the only Python helper that uses the network. `wiki-ingest` now uses it when you ask it to add a link to `raw/`.
- `scripts/wiki_mcp.py` arrives with the update. It is a read-only MCP server that lets MCP-capable tools search and read the notebook. It writes nothing, and it does nothing until a tool starts it.
- `scripts/check_template_update.py` arrives with the update. It reports when the template has a newer release than your notebook and prints the changelog in between. `AGENTS.md` asks the assistant to run it with `--quiet` once per session, and `.github/workflows/template-update-check.yml` opens one issue per new release on GitHub. Nothing is updated unless you ask. Set `LLM_WIKI_NO_UPDATE_CHECK=1` to turn the session check off, and disable or delete the workflow if you do not want the issues.
- On Windows, `scripts/update-llm-wiki.ps1` runs the bash updater through Git Bash, so later updates no longer need you to open Git Bash yourself.
- `wiki-query` now answers first and saves a synthesis page only after you agree. `wiki-update` and `wiki-delete` offer a commit and wait for your answer.
