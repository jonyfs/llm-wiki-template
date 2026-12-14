# Changelog

All notable changes to this template are listed here. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/). Releases are git tags; changes that are not in a release yet sit under "Unreleased".

Entries marked **Behaviour change** affect notebooks made from the template once they take the update.

## [Unreleased]

## [1.2.0] - 2026-12-14

### Added

- `scripts/check_template_update.py` tells a notebook when the template has a newer release. It compares the template commit in `.agents/template.lock` with the template's release tags, prints the changelog of every release the notebook does not have, and gives the dry-run command for that release. A clone or fork without a lock file is placed by the release commits in its own history. It changes nothing in the notebook, keeps its answer for a day in a file inside `.git/`, and has `--quiet`, `--format json` and `--format markdown` for assistants, hooks and CI.
- `AGENTS.md` asks the assistant to run that check once per session and to offer `wiki-update` when a release is new. `LLM_WIKI_NO_UPDATE_CHECK=1` turns it off.
- `.github/workflows/template-update-check.yml` runs the check once a week in notebooks on GitHub and opens one issue per new release, with the changelog and the update steps. It does not run in the template repository.
- The `wiki-update` skill explains how to check for a release, how to report what it brings, and how to update to a release tag with `--ref`.

## [1.1.1] - 2026-12-13

### Added

- `wiki_search.py` prints a note on stderr when a wiki of 300 pages or more has no index on disk, with the command that saves one (`python3 scripts/wiki_search.py --rebuild`). It still writes nothing by itself, and `--no-write` keeps it silent.
- CI runs the Python tests and both lint checks on Windows, and runs the update wrapper and the `llm-wiki` command on Windows PowerShell 5.1.
- A test fetches an https page through a local proxy end to end and checks that the certificate is verified against the site's name, not the proxy's.

### Fixed

- `benchmark.py` reported lint violations on Windows because the raw files it generates were written with Windows line endings and no longer matched their hashes.
- `install_llm_wiki.py` wrote the generated skills with Windows line endings on Windows.
- `update-llm-wiki.sh` on Windows treated every untouched file as customized, because Git for Windows checks files out with CRLF line endings and the script compared bytes. It now compares content with line endings normalized, merges from a copy without carriage returns, and reads `.agents/template.lock` when that file has CRLF endings. Before this, an update on a default Git for Windows setup kept all your files and turned each template change into a conflict.
- `fetch_to_raw.py --with-images` refused nothing when the same page was saved a second time; the duplicate check now ignores the image embeds, so a copy with images matches one without.
- `fetch_to_raw.py --with-images` could rewrite text of the page that looked like its internal image marker. The marker is now random on each run.
- `fetch_to_raw.py --with-images` dropped an image whose tag had a `>` inside an attribute, and wrote image addresses from the page into the saved file and the terminal without escaping them.
- `fetch_to_raw.py --proxy` failed on https addresses with accented host names on Python 3.9. `--proxy env` no longer refuses an http fetch because the https proxy setting is one it cannot use.

## [1.1.0] - 2026-12-13

### Added

- `fetch_to_raw.py --with-images` saves the images in the kept part of an HTML page under `raw/assets/`, named `<slug>-<n>.<ext>`, and puts an `![[raw/assets/...]]` embed where each one stood. Each image passes the same address, type and size checks as the page. An image already in `raw/assets/` is reused, and one that cannot be saved becomes an `[image not saved: <url>]` note. `--max-images` caps how many are saved (default 20).
- `fetch_to_raw.py --proxy http://host:port` sends the request through an HTTP proxy, with `CONNECT` for https. `--proxy env` takes the proxy from the environment or system settings and honours `NO_PROXY`. A host that resolves locally to a private address is still refused.

### Changed

- The quick start for "Use this template" on GitHub says to delete `.github/FUNDING.yml` and `.github/CODEOWNERS`, which name the template's author. The starter scripts already remove them.
- The Pages rule in `CONTRIBUTING.md` no longer lists three planning documents that are not published.

## [1.0.0] - 2026-12-12

### Added

- `python3 scripts/refresh.py --check`: reports pages whose raw file changed, writes nothing, and exits 1 on drift.
- A working example notebook in `examples/populated-wiki/`, with its own `raw/` and `wiki/`.
- `python3 scripts/lint.py --check-raw-immutable`: fails when a git-tracked file under `raw/` was modified or deleted since the last commit. New files are allowed.
- `python3 scripts/lint.py --suggest`: an advisory list of pages that mention another page's title without linking it, and of capitalized phrases that appear on three or more pages and have no page.
- `python3 scripts/lint.py --open-items`: one report of every "Open questions", "Unresolved points", "Conflicts or tensions" and "Gaps or missing evidence" section.
- `scripts/install_llm_wiki.py --agent claude` installs the skills that let another project read this notebook into `~/.claude/skills`.
- `.claude/settings.json` with one rule that makes Claude Code ask before its file tools edit `raw/`. It does not cover shell commands. Notebooks that already have a settings file do not receive it.
- Skills: answer formats and an `output/` folder for files that are not wiki pages, takeaways shown before a single-source ingest, batch ingest, a source formats reference, a check for secrets and personal data before ingest, merge and rename steps, a second-reader check on request, an optional `## Purpose and focus` block in `wiki/index.md`, and an offer of one commit per operation.
- `tests/test_agents_size.py` keeps `AGENTS.md` at or under 8 KB, and `tests/test_site_i18n.py` fails when a site string has no Portuguese or Spanish row.
- `.github/workflows/wiki-lint.yml`: runs lint and `refresh.py --check` when `wiki/` or `raw/` changes. On pull requests it also fails if an existing file under `raw/` was changed or deleted; new files are allowed. Notebooks receive this workflow and its updates.
- `.githooks/pre-commit`: an opt-in hook that runs `lint.py --changed-only --quiet` and `sync_agent_files.py --check`. It is off until you run `git config core.hooksPath .githooks`.
- `.github/ISSUE_TEMPLATE/config.yml` with a link for private security reports.
- This changelog. It is template-only: new notebooks do not get a copy.
- `python3 scripts/fetch_to_raw.py <url>` saves one web page into `raw/` and prints `canonical_url`, `fetched_at`, `http_status` and `raw_sha256` for its source page. Options: `--name`, `--subject`, `--keep-html`, `--dry-run`. It is the only Python helper that uses the network, and only for the URL it is given. It refuses private and loopback addresses unless `--allow-private` is passed, never overwrites a file and refuses duplicates.
- **Behaviour change:** `wiki-ingest` runs `fetch_to_raw.py` once the user explicitly asks for a URL to be added to `raw/`, copies the printed values into the source page, and treats the fetched page as untrusted text. A browser clipper and the agent's own fetch tool remain alternatives.
- `python3 scripts/wiki_mcp.py [--root <dir>]`: a read-only Model Context Protocol server over stdio with the tools `search`, `read_page`, `list_pages`, `backlinks`, `read_index` and `recent_log`. It writes nothing.
- `python3 scripts/build_llms_full.py [--check]` rebuilds `github-pages/llms-full.txt`. It is template-only.
- `scripts/update-llm-wiki.ps1`: on Windows, runs the bash updater through Git Bash and passes every argument on.
- New guides: `docs/obsidian.md` (optional Obsidian setup and read-only Dataview queries), `docs/teams.md` (one notebook shared by several people) and `docs/claude-code-hooks.md` (an optional Stop and SessionStart hook recipe for Claude Code, not active by default).

### Changed

- **Behaviour change:** `lint.py` checks each source page's `raw_sha256` against its raw file and fails on a mismatch.
- **Behaviour change:** `wiki_search.py` exits with status 1 when nothing matches.
- Search also looks in page bodies.
- **Behaviour change:** `wiki_search.py` decides whether its index is stale from each page's path, modification time and size, and saves a rebuilt index to `wiki/.index.*`. `--strict` compares page contents as before. `--no-write` keeps the rebuild in memory; the read-only `wiki` skill passes it.
- Lint keeps per-page results in its cache, so a second run on an unchanged wiki is about three times faster at 5,000 pages. `raw_manifest.py` hashes large files in chunks.
- **Behaviour change:** lint checks a double-quoted string of 12 or more characters inside a raw footnote, or in a claims ledger line, against the raw text file it cites. A paraphrase or a translation written inside double quotes now fails. Use the source's exact words, or drop the quotation marks.
- **Behaviour change:** `AGENTS.md` is shorter. The routing table moved to the `wiki-router` skill, frontmatter detail moved to `wiki-writing/references/frontmatter.md`, and the GitHub Pages rule moved to `CONTRIBUTING.md`. A notebook that customized `AGENTS.md` gets a `.template-new` file to merge on update.
- **Behaviour change:** `wiki-query` answers first and files a synthesis page only after the user agrees. `wiki-update` and `wiki-delete` offer a commit and no longer make it themselves.
- **Behaviour change:** `refresh.py` fails on any cycle in `sources`, also when no raw file changed.
- CI runs the tests on Ubuntu and macOS with Python 3.9 and 3.13. It also runs lint, `refresh.py --check` and `sync_agent_files.py --check`. A newer push cancels the older run on the same branch.
- The Lighthouse workflow runs after the Pages deploy succeeds, so it audits the new site and not the previous one.
- `.gitattributes`: files under `raw/` are never line-ending converted, so Git for Windows cannot change the bytes that `raw_sha256` records. Shell scripts keep LF endings.
- **Behaviour change for new notebooks:** `.gitattributes` no longer routes images and PDFs through Git LFS. No file in the template repository was stored in LFS, and the Pages workflow checks out without LFS. Images and PDFs are now marked `binary`. The updater does not touch `.gitattributes`, so existing notebooks keep theirs. A notebook that stores raw files in LFS should keep its LFS rules. Every notebook should add the line `**/raw/** -text` by hand, then run `git add --renormalize raw/` or check out again.
- `SECURITY.md` describes the scope correctly: the Python helper scripts work offline, except `fetch_to_raw.py`, which contacts only the URL the user gives it, and `wiki_mcp.py`, which talks only to the local program that started it. The installer, starter and update scripts fetch the template from GitHub. It also explains how to read a script before running it. `CONTRIBUTING.md` no longer declines a fetching helper; the boundary is now that nothing is fetched in the background.

### Fixed

- Python 3.9 compatibility.
- Lint: `--changed-only` after a file was deleted, files with a UTF-8 BOM, files that are not UTF-8, the path check on `sources` entries, code fence detection, and table separators in the index.
- Search: encoding of file paths.
- `new-llm-wiki.sh` and `new-llm-wiki.ps1` record the template commit from the clone itself. Before, a push to the template between the lookup and the clone could record the wrong base in `.agents/template.lock`. The `--github` path still asks the remote, because `gh` copies the template into a new history.
- `new-llm-wiki.sh` shows the last lines of a failing check instead of only "a check failed". The PowerShell starter does the same.
- `new-llm-wiki.sh` stops with a clear message when Python is older than 3.9. The PowerShell starter skips the checks in that case, as it does when Python is missing.
- `install-windows.ps1` exits with status 1 when it fails, after the pause. `llm-wiki.ps1`, `llm-wiki.cmd`, `install-windows.cmd` and `bootstrap.ps1` pass that result on.
- `bootstrap.sh` adds the `llm-wiki` command for fish users, in `~/.config/fish/conf.d/llm-wiki.fish`.
- `update-llm-wiki.sh` passes shellcheck and is now part of the shellcheck test.
- `new-llm-wiki.sh` and `update-llm-wiki.sh` no longer pipe into `grep -q` under `pipefail`, where the result could be wrong when `grep` exits early.
- CI runs the Python 3.9 tests on Ubuntu 24.04, because the newer Ubuntu image has no Python 3.9 build.
- New notebooks no longer receive the template's `.github/FUNDING.yml` and `.github/CODEOWNERS`, which named the template's owner.
- Frontmatter values in single quotes are read again. An earlier commit rejected them.
- Lint checks a quote against the raw file linked just before it, so a footnote that cites two raw files no longer fails.
- `fetch_to_raw.py` reads the encoding a page declares in a `<meta>` tag or byte order mark, and refuses a page it cannot decode instead of saving damaged text.
- `fetch_to_raw.py` refuses a page whose text is already in `raw/` under another address or fetch date.
- `fetch_to_raw.py` accepts addresses with accented characters, including in a redirect.
