# Security Policy

## Supported versions

Only the latest commit on `main` is supported. There are no long-term support branches.

## Reporting a vulnerability

Please report security issues privately through GitHub's private vulnerability reporting: open the [Security tab](https://github.com/jonyfs/llm-wiki-template/security/advisories/new) and choose "Report a vulnerability". You can also email the maintainer. Do not open a public issue for a security problem.

## Scope

The template is markdown plus scripts. It has no third-party dependencies and no runtime services.

- The Python helper scripts in `scripts/` (`lint.py`, `refresh.py`, `wiki_search.py` and the others) use only the standard library and work offline. They read and write files inside the repository. There are two exceptions:
  - `fetch_to_raw.py` makes a network call when you run it, and only to the URL you give it. It saves that one page into `raw/`. It refuses private and loopback addresses unless you pass `--allow-private`, ignores proxy settings from the environment unless you pass `--proxy`, never overwrites a file and refuses a duplicate. With `--with-images` it also fetches the images that page shows, under the same checks. With `--proxy` the proxy resolves the host name, so the script can only refuse a private address it can resolve itself. Nothing is fetched in the background.
  - `wiki_mcp.py` is a read-only Model Context Protocol server. It talks over standard input and output with the local program that started it, opens no network port and writes no file.
- The installer, starter and update scripts do use the network. `bootstrap.sh`, `bootstrap.ps1`, `install-*`, `llm-wiki`, `new-llm-wiki.sh`, `new-llm-wiki.ps1` and `update-llm-wiki.sh` clone or fetch the template from GitHub with `git`. `check_template_update.py` does the same to compare your notebook's base with the template's releases: it downloads the template's history and changelog, sends nothing about the notebook, writes only a cache file inside `.git/`, and asks at most once a day unless you pass `--no-cache`. The weekly `template-update-check` workflow runs it on GitHub and may open an issue in your own repository. When `git` is missing, the bootstrap scripts and the installers can install it: with the system package manager on Linux (`install-linux.sh` also installs `python3`), with `winget` on Windows, and on macOS by opening Apple's developer tools installer (`xcode-select --install`). `new-llm-wiki.sh --github` creates a repository with the `gh` CLI.
- The starter and update scripts run the template's own tests and lint after they download it. That runs code from the downloaded copy.

Reports about path traversal, unsafe file writes, or a script that writes outside the folders it says it uses are in scope.

## Review a script before you run it

The install guide offers one-line commands that pipe a script into a shell. You can download the script and read it first instead:

```bash
curl -fsSL https://raw.githubusercontent.com/jonyfs/llm-wiki-template/main/scripts/bootstrap.sh -o bootstrap.sh
less bootstrap.sh
bash bootstrap.sh
```

On Windows PowerShell:

```powershell
Invoke-WebRequest https://raw.githubusercontent.com/jonyfs/llm-wiki-template/main/scripts/bootstrap.ps1 -OutFile bootstrap.ps1
notepad bootstrap.ps1
powershell -ExecutionPolicy Bypass -File .\bootstrap.ps1
```

You can also clone the repository, read the scripts at a commit you choose, and run them from that clone.

## Response

You can expect an acknowledgement within 7 days and a fix or mitigation plan within 30 days for confirmed issues.
