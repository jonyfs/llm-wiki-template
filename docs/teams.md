# Sharing one notebook with several people

Several people can work on one notebook through git. This page describes one way of working that keeps the wiki consistent. It is optional: the skills work the same way whether one person or ten use the notebook, and nothing here turns on a special mode.

## One branch and one pull request per pass

Do each ingest, and each maintenance pass such as lint fixes or a merge of two pages, on its own branch, and open one pull request for it. The skills already offer one commit per operation, named after the log entry, so a pull request usually holds one or a few commits that are easy to read.

Small pull requests also keep conflicts small. Two people who ingest different sources on the same day touch different pages, and they usually only meet in `wiki/index.md` and `wiki/log.md`.

## What the reviewer checks

- Read the diff of `wiki/`. Check that new claims cite their source, that pages a person wrote by hand were not rewritten, and that contradictions between sources are still on the page.
- Check that `raw/` only gained files. Sources in `raw/` never change after they are added. The `wiki-lint` workflow (`.github/workflows/wiki-lint.yml`) enforces this on pull requests: it fails when a file that was already in `raw/` was changed or deleted. It also runs lint and `refresh.py --check`.

## Resolving the usual conflicts

Two branches that both ingested something will each have added a line to `wiki/log.md` and to `wiki/index.md`. Git cannot know the right order, so it reports a conflict. Fix it by hand:

- `wiki/log.md`: keep both entries, in date order. Entries with the same date can stay in either order.
- `wiki/index.md`: keep both lines, each in its category (Sources, Entities, Concepts or Syntheses). If both branches created a page about the same subject, merge the two pages first. `wiki-maintenance` has merge steps for that.

Then run `python3 scripts/lint.py` before you commit the merge.

Do not set `merge=union` in `.gitattributes` for these files. A union merge stacks the lines from both sides in whatever order git meets them, so the log can end up out of date order, and lint fails on a log entry that is out of chronological order.

## Optional: CODEOWNERS

On GitHub, a `CODEOWNERS` file can ask for a review from different people for different folders. For example, the person who curates sources owns `raw/`, and the people who review the wiki own `wiki/`:

```text
/raw/   @source-curator
/wiki/  @wiki-reviewers
```

Replace the names with real GitHub users or teams. Branch protection must require code owner reviews for this to block a merge.

## People and the assistant editing the same page

People can edit wiki pages too. Before the assistant rewrites an existing paragraph, the skills tell it to check the page's git history (`git log -p -- <page>` and `git diff -- <page>`) and to keep a person's edits, adding to them rather than replacing them. If a pull request still undoes someone's edit, say so in the review.
