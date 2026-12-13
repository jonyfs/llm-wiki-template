#!/usr/bin/env python3
"""Install skills that let an assistant in another project read (and, on request, ingest into) this wiki.

Writes two skills into a skills directory: `llm-wiki` (read-only) and `llm-wiki-ingest` (writes only to the
wiki repository). Pick the directory with --agent, or give any directory with --target:

  python3 scripts/install_llm_wiki.py --agent claude                       # ~/.claude/skills, every project
  python3 scripts/install_llm_wiki.py --target ~/code/app/.claude/skills   # one project only
  python3 scripts/install_llm_wiki.py --agent opencode                     # ~/.config/opencode/skills (default)

It refuses to overwrite a skill it did not generate. Standard library only.
"""
from __future__ import annotations

import argparse
import os
import sys
import tempfile
from pathlib import Path


MARKER = "<!-- generated-by: install_llm_wiki -->"
HEADER_LINES = 8
AGENT_TARGETS = {
    "opencode": Path("~/.config/opencode/skills"),
    "claude": Path("~/.claude/skills"),
}
DEFAULT_AGENT = "opencode"
REPO_ROOT = Path(__file__).resolve().parents[1]

READ_ONLY_TEMPLATE = """---
name: llm-wiki
description: Read-only access to the shared LLM wiki at {wiki_root}. Use to answer questions about the subject that wiki covers, not general coding questions. Never writes, creates, updates, or deletes any file.
---

{marker}

# LLM Wiki (read-only)

This skill reads a shared LLM wiki maintained in another repository. Its root is:

`{wiki_root}`

## When to use it

Use this skill only when the question is about the subject the wiki covers, or when the user names the wiki. Do not read the wiki for general coding questions about the current project; that spends tokens and adds nothing.

## Reading order

1. Read `{wiki_root}/wiki/index.md`. Start with its `## Purpose and focus` block when present, to see what the wiki covers, then scan the catalog and learning paths.
2. Run `python3 {wiki_root}/scripts/wiki_search.py --root {wiki_root} "<terms>" --no-write` when that script exists, and add its hits to the pages picked from the index.
3. Read only the pages needed for the question: frontmatter and lead first, then the relevant sections.
4. Open `{wiki_root}/raw/` only to verify a claim that the wiki does not settle.

## Rules

- Read-only. Do not write, create, update, rename, or delete any file under that root.
- Follow the full playbook in `{wiki_skill}`, but ignore every write step in it.
- Cite wiki pages as `[[slug]]` so the user can find them, and say plainly when the wiki does not cover part of the question.
- To add material to the wiki, use the `llm-wiki-ingest` skill instead.
"""

INGEST_TEMPLATE = """---
name: llm-wiki-ingest
description: Ingest material into the shared LLM wiki at {wiki_root} by delegating to its wiki-ingest playbook. Writes only to that repository.
---

{marker}

# LLM Wiki Ingest (remote)

This skill ingests content into a shared LLM wiki maintained in another repository. Its root is:

`{wiki_root}`

## Rules

- Follow the playbook in `{ingest_skill}` exactly. It is the authority for ingest.
- Run every command from that playbook inside `{wiki_root}` (for example `cd {wiki_root}` first), so its `scripts/` paths resolve.
- All writes go to `{wiki_root}`, never to the current project.
- Source material must be placed in `{wiki_root}/raw/` only when the user explicitly asks for it. Never modify existing `raw/` files.
- Log every change in `{wiki_root}/wiki/log.md` and update `{wiki_root}/wiki/index.md`.
- Run `python3 scripts/lint.py --changed-only` from `{wiki_root}` after ingest and fix what it reports.
- Offer one commit in `{wiki_root}` whose message is the log heading text; never commit without the user's go-ahead.
"""


def fail(message: str) -> int:
    print(f"install-llm-wiki failed: {message}", file=sys.stderr)
    return 2


def is_generated(skill_file: Path) -> bool:
    if not skill_file.is_file() or skill_file.is_symlink():
        return False
    header = skill_file.read_text(encoding="utf-8").splitlines()[:HEADER_LINES]
    return MARKER in header


def atomic_write_text(path: Path, text: str) -> None:
    fd, temp_name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as handle:
            handle.write(text)
        os.replace(temp_name, path)
    except BaseException:
        if os.path.exists(temp_name):
            os.unlink(temp_name)
        raise


def render(wiki_root: Path) -> dict[str, str]:
    wiki_skill = wiki_root / ".agents" / "skills" / "wiki" / "SKILL.md"
    ingest_skill = wiki_root / ".agents" / "skills" / "wiki-ingest" / "SKILL.md"
    context = {
        "wiki_root": wiki_root.as_posix(),
        "wiki_skill": wiki_skill.as_posix(),
        "ingest_skill": ingest_skill.as_posix(),
        "marker": MARKER,
    }
    return {
        "llm-wiki": READ_ONLY_TEMPLATE.format(**context),
        "llm-wiki-ingest": INGEST_TEMPLATE.format(**context),
    }


def plan(target: Path, wiki_root: Path) -> tuple[dict[str, str], str | None]:
    for name in ("llm-wiki", "llm-wiki-ingest"):
        skill_file = target / name / "SKILL.md"
        if skill_file.is_symlink():
            return {}, f"{skill_file} is a symlink; refusing to write through it"
        if skill_file.exists() and not is_generated(skill_file):
            return {}, f"{skill_file} exists and was not generated by install_llm_wiki"
    return render(wiki_root), None


def run(target: Path, wiki_root: Path, dry_run: bool) -> int:
    if not (wiki_root / "wiki" / "index.md").is_file():
        return fail(f"{wiki_root} has no wiki/index.md; not a wiki root")
    if not (wiki_root / ".agents" / "skills" / "wiki-ingest" / "SKILL.md").is_file():
        return fail(f"{wiki_root} has no .agents/skills/wiki-ingest/SKILL.md")

    files, error = plan(target, wiki_root)
    if error is not None:
        return fail(error)

    for name, text in files.items():
        skill_file = target / name / "SKILL.md"
        if dry_run:
            print(f"would write {skill_file}")
            continue
        skill_file.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_text(skill_file, text)
        print(f"wrote {skill_file}")
    return 0


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Install read-only llm-wiki and remote llm-wiki-ingest skills that point to a shared wiki."
    )
    parser.add_argument(
        "--agent",
        choices=sorted(AGENT_TARGETS),
        default=DEFAULT_AGENT,
        help="Install into this agent's user skills directory: claude = ~/.claude/skills, opencode = ~/.config/opencode/skills (default).",
    )
    parser.add_argument(
        "--target",
        help="Skills directory to install into; overrides --agent. For one project only, use <project>/.claude/skills.",
    )
    parser.add_argument("--wiki-root", default=str(REPO_ROOT), help="Root of the shared LLM wiki repository.")
    parser.add_argument("--dry-run", action="store_true", help="Print planned writes without writing.")
    return parser.parse_args(argv)


def main(argv: list[str]) -> int:
    args = parse_args(argv)
    target = Path(args.target) if args.target else AGENT_TARGETS[args.agent]
    return run(target.expanduser().resolve(), Path(args.wiki_root).expanduser().resolve(), args.dry_run)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
