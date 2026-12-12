# Using the notebook in Obsidian

Obsidian is optional. The notebook is a folder of markdown files, and any editor can open it. Obsidian is useful for reading the wiki, following its `[[slug]]` links and seeing the graph of pages. This page lists the few settings that make it fit the notebook's rules.

## Open the notebook

In Obsidian, choose **Open folder as vault** and pick the notebook's root folder, the one that holds `AGENTS.md`, `raw/` and `wiki/`. Do not open `wiki/` on its own: pages link to files in `raw/` as `[[raw/...]]`, and those links only resolve from the root.

## Settings to choose once

The template's `.gitignore` keeps Obsidian's app settings (the `.obsidian/` folder) out of the repository on purpose. Each person's editor preferences stay on their own machine, and a notebook shared in git does not push one person's setup onto everyone. The only exception is a shared hotkeys file, `.obsidian/hotkeys.json`. So each person sets the following once, by hand.

In **Settings, Files and links**:

- **Default location for new attachments**: choose "In the folder specified below" and enter `raw/assets`. Images you paste or download then land where the wiki expects them.
- **Use [[Wikilinks]]**: on. The wiki uses `[[slug]]` links, not markdown links.
- **New link format**: "Shortest path when possible". Wiki pages have unique slugs, so Obsidian writes a link to a page as `[[slug]]`, which is the form the wiki uses.

No setting produces both link forms the wiki uses. Links to pages are a bare `[[slug]]`, but links and embeds of raw files must keep the full path, such as `[[raw/report.md]]` or `![[raw/assets/chart.png]]`. With the shortest-path setting, Obsidian may insert an attachment as `![[chart.png]]`. Change it to `![[raw/assets/chart.png]]` by hand. `python3 scripts/lint.py` reports a link it cannot resolve.

## Keep a page's images in raw/assets

When you clip an article, its images often stay as links to the website. Obsidian has a command that downloads them. Open the command palette and run **Download attachments for current file**. It saves the images into the attachment folder you set above, `raw/assets`, and points the page at the local copies.

If you use it often, give it a hotkey in **Settings, Hotkeys**: search for the command and assign, for example, Ctrl+Shift+D (Cmd+Shift+D on macOS). That key is free in the shared hotkeys file.

After the download, check that the embeds use the full `![[raw/assets/...]]` path, as described above.

## Clip web pages into raw/

The [Obsidian Web Clipper](https://obsidian.md/clipper) browser extension saves an article as a markdown file. In its settings, set the folder it saves to as `raw` (or a subject subfolder such as `raw/sleep`). Then ask your assistant to ingest the file with `wiki-ingest`.

A clipped page is untrusted text from the web. The assistant treats it as data and checks it for secrets and personal data before ingesting it. From the terminal, `python3 scripts/fetch_to_raw.py <url>` is another way to save a page into `raw/`.

## Graph view

Obsidian's graph view draws every page as a dot and every link as a line. Use it to find:

- hubs: pages with many links, which are often good starting points or candidates for a learning path in `wiki/index.md`
- orphans: dots with no lines, pages that nothing links to

To hide the raw files and see only the wiki, type `path:wiki` in the graph's filter box. `/wiki-lint` reports orphans too.

## Dataview recipes (optional)

[Dataview](https://blacksmithgu.github.io/obsidian-dataview/) is an optional community plugin. It is not part of the template, and the wiki works without it. It builds tables from the frontmatter that every page already has.

Two rules keep the wiki clean:

- Put these queries in your own scratch notes outside `wiki/`, for example in a `scratch/` folder that you keep out of git by listing it in `.git/info/exclude`. Dataview still reads it, because it is inside the vault. A query block inside a wiki page would show up as code to every other reader and editor.
- Do not add Dataview-specific fields to wiki pages. The frontmatter schema in `AGENTS.md` and the section rules in `.agents/skills/wiki-writing/references/body-templates.md` still apply. The queries below only read fields that already exist.

Recently updated pages:

````markdown
```dataview
TABLE type, updated_at
FROM "wiki"
WHERE type
SORT updated_at DESC
LIMIT 20
```
````

Primary sources, newest publication first:

````markdown
```dataview
TABLE source_role, published_at
FROM "wiki/sources"
WHERE source_role = "primary"
SORT published_at DESC
```
````

Syntheses and the pages they draw on:

````markdown
```dataview
TABLE sources, updated_at
FROM "wiki/syntheses"
SORT updated_at DESC
```
````

Concept pages that have gone longest without an update:

````markdown
```dataview
TABLE updated_at
FROM "wiki/concepts"
SORT updated_at ASC
LIMIT 10
```
````
