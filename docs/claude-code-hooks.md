# Claude Code hooks for a notebook (optional recipe)

Claude Code can run a shell command at fixed moments in a session. These commands are called hooks. This page is a recipe for two hooks that suit a notebook. The template does not ship them as active configuration: you add them yourself if you want them. Other assistants do not read these settings.

- A **Stop** hook runs lint when Claude finishes a turn and sends any failures back to Claude.
- A **SessionStart** hook shows Claude the notebook's purpose and the raw files that still have no source page.

The format below follows the Claude Code hooks reference at <https://code.claude.com/docs/en/hooks>, checked in December 2026. If something does not work, check that page first, because the format can change.

## Why not lint after every edit

Lint checks the whole wiki, and halfway through an ingest the wiki is briefly inconsistent. For example, a new page exists before its line in `wiki/index.md` does, and lint reports the missing index entry. A hook that ran lint after every single file edit would interrupt valid work with failures the next step was about to fix.

The Stop hook runs once, when Claude finishes responding. By then a single-source ingest is complete, so the noise is much lower. It is not zero: a batch ingest pauses for you between groups and updates the index only at the end, so a pause can still show missing index entries. The script below therefore reminds Claude once and then lets it stop.

## The two scripts

Save these in your notebook, for example in `.claude/hooks/`.

`.claude/hooks/wiki-stop-lint.sh`:

```bash
#!/usr/bin/env bash
# Stop hook: lint the wiki pages changed in git when Claude finishes a turn.
input=$(cat)
# After one reminder, let Claude stop instead of blocking again.
if printf '%s' "$input" | python3 -c 'import json, sys; sys.exit(0 if json.load(sys.stdin).get("stop_hook_active") else 1)'; then
  exit 0
fi
cd "${CLAUDE_PROJECT_DIR:-.}" || exit 0
python3 scripts/lint.py --changed-only --quiet && exit 0
python3 scripts/lint.py --changed-only --limit 20 >&2
exit 2
```

How it works:

- Claude Code passes the hook a JSON object on standard input. Its `stop_hook_active` field is `true` when Claude is already continuing because a Stop hook blocked it. The script then exits 0, so Claude gets one reminder per failure and can then stop.
- `lint.py --changed-only --quiet` prints nothing and only sets the exit status. When lint passes, the hook exits 0 and Claude stops as usual.
- When lint fails, the script runs lint again without `--quiet` to print the failures on standard error, then exits with status 2. For a Stop hook, exit status 2 keeps Claude from stopping, and Claude receives the standard error text as the reason to continue.

`.claude/hooks/wiki-session-start.sh`:

```bash
#!/usr/bin/env bash
# SessionStart hook: show the notebook's purpose and the raw files without a source page.
cd "${CLAUDE_PROJECT_DIR:-.}" || exit 0
awk '/^## /{p = ($0 == "## Purpose and focus")} p' wiki/index.md
python3 scripts/lint.py --format json --limit 0 --no-cache 2>/dev/null | python3 -c '
import json, sys
suffix = ": raw file is not backed by any source page"
todo = [w[: -len(suffix)] for w in json.load(sys.stdin)["warnings"] if w.endswith(suffix)]
if todo:
    print("Raw files without a source page:")
    print("\n".join("- " + path for path in todo))
'
python3 scripts/check_template_update.py --quiet 2>/dev/null
exit 0
```

For SessionStart, Claude Code adds what the hook prints on standard output to Claude's context. The script prints the `## Purpose and focus` block of `wiki/index.md` (nothing if the block is missing), then the raw files that lint reports as not backed by any source page. The last line prints two lines when the template has a newer release than this notebook, and nothing otherwise; it asks the template at most once a day and stays silent offline. It always exits 0, so it never blocks a session.

## The settings

Hooks go in the notebook's own `.claude/settings.json`. The template ships that file with one rule, which makes Claude ask before its file tools edit `raw/`. Add a `hooks` key next to it:

```json
{
  "permissions": {
    "ask": [
      "Edit(/raw/**)"
    ]
  },
  "hooks": {
    "Stop": [
      {
        "hooks": [
          {
            "type": "command",
            "command": "bash \"${CLAUDE_PROJECT_DIR}/.claude/hooks/wiki-stop-lint.sh\""
          }
        ]
      }
    ],
    "SessionStart": [
      {
        "hooks": [
          {
            "type": "command",
            "command": "bash \"${CLAUDE_PROJECT_DIR}/.claude/hooks/wiki-session-start.sh\""
          }
        ]
      }
    ]
  }
}
```

Notes:

- `${CLAUDE_PROJECT_DIR}` is the folder the session started in, the notebook's root.
- Stop has no matcher, so the group has none. SessionStart accepts one (`startup`, `resume`, `clear`, `compact` or `fork`). Without it, the hook runs every time a session starts, including after the context is compacted, which is when Claude most needs the purpose again.
- If you would rather keep the hooks to yourself, put the same `hooks` key in `.claude/settings.local.json`, Claude Code's file for personal project settings, and check that git ignores that file.
- The scripts need `bash` and `python3`. On Windows, run Claude Code where Git Bash is available, or rewrite the scripts in PowerShell.
