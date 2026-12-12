# Start a new notebook from the LLM Wiki Template on Windows.
# PowerShell port of new-llm-wiki.sh with the same steps and the same result.
#
#   powershell -ExecutionPolicy Bypass -File scripts\new-llm-wiki.ps1 -Name my-wiki
#   ... -KeepPages      keep the GitHub Pages site and its workflows
#   ... -NoCheck        skip the template's checks
#
# Needs git. Python is optional: without it the template's checks are skipped.
param(
  [Parameter(Mandatory = $true)][string]$Name,
  [switch]$KeepPages,
  [switch]$NoCheck
)

# Stop on every failure, so a file that cannot be removed or written stops the run instead of leaving
# the template's history in the notebook. Only native commands (git, python) run under Continue, because
# Windows PowerShell 5.1 turns their stderr into errors; their exit codes are checked explicitly.
$ErrorActionPreference = 'Stop'
$TemplateUrl = if ($env:TEMPLATE_URL) { $env:TEMPLATE_URL } else { 'https://github.com/jonyfs/llm-wiki-template.git' }
$TemplateBranch = if ($env:TEMPLATE_BRANCH) { $env:TEMPLATE_BRANCH } else { 'main' }
$Utf8 = New-Object System.Text.UTF8Encoding($false)

function Fail([string]$Message) { throw "Stopped: $Message" }

# Run a native command without PowerShell 5.1 turning its stderr into a terminating error.
function Invoke-Native([scriptblock]$Block) {
  $previous = $ErrorActionPreference
  $ErrorActionPreference = 'Continue'
  try { & $Block } finally { $ErrorActionPreference = $previous }
}

# Remove a path only if it exists. Anything else that fails still stops the run.
function Remove-IfExists([string[]]$Paths) {
  foreach ($p in $Paths) {
    if (Test-Path -LiteralPath $p) { Remove-Item -LiteralPath $p -Recurse -Force }
  }
}

if ($Name -notmatch '^[A-Za-z0-9._-]+$' -or $Name -match '^[.-]' -or $Name -match '^\.+$' -or
    $Name -match '^(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(\..*)?$') {
  Fail 'use letters, numbers, dot, dash or underscore, not starting with - or ., and not a Windows device name such as CON.'
}
if (Test-Path -LiteralPath $Name) {
  if ((Get-ChildItem -LiteralPath $Name -Force | Measure-Object).Count -gt 0) { Fail "'$Name' already exists and is not empty." }
}
if (-not (Get-Command git -ErrorAction SilentlyContinue)) { Fail 'git is required. The Windows installer installs it for you.' }

# The Microsoft Store alias for python is on PATH on many machines but does not run. Check that it works.
# The template's checks need Python 3.9 or newer. An older Python skips them, like a missing one.
$HasPython = $false
if (Get-Command python -ErrorAction SilentlyContinue) {
  $pyVersion = Invoke-Native { python --version 2>&1 }
  if ($LASTEXITCODE -eq 0 -and "$pyVersion" -match 'Python (\d+)\.(\d+)') {
    $pyMajor = [int]$Matches[1]
    $pyMinor = [int]$Matches[2]
    if ($pyMajor -eq 3 -and $pyMinor -ge 9) {
      $HasPython = $true
    } else {
      Write-Host "note: the template's checks need Python 3.9 or newer, and this computer has $pyVersion. They will be skipped."
    }
  }
}

Write-Host "Cloning $TemplateUrl ($TemplateBranch) into $Name ..."
Invoke-Native { git clone --quiet --depth 1 --branch $TemplateBranch $TemplateUrl $Name }
if ($LASTEXITCODE -ne 0) { Fail 'the template could not be downloaded. Check your internet connection and run this again.' }

Set-Location -LiteralPath $Name

# The exact template commit the copy starts from, so scripts/update-llm-wiki.sh knows its base later.
# Read it from the clone itself, before its history is removed, so it is the commit the files came from.
$TemplateRef = ''
$head = Invoke-Native { git rev-parse HEAD 2>$null }
if ($LASTEXITCODE -eq 0 -and $head) { $TemplateRef = "$(@($head)[0])".Trim() }

Remove-Item -LiteralPath '.git' -Recurse -Force

# Everything below deletes files, so make sure this really is a template copy before touching anything.
if (-not ((Test-Path 'AGENTS.md') -and (Test-Path '.agents/skills') -and (Test-Path 'wiki'))) {
  Fail 'this does not look like the LLM Wiki Template; stopping before any cleanup.'
}

# Template-only files: the author's citation file, the internal improvement catalog, the template's changelog,
# the issue link to the template's security advisories, and the generator of the site's llms-full.txt with its test.
# .agents/template-manifest marks them never, so updates do not bring them back.
Remove-IfExists 'CITATION.cff', 'IMPROVEMENTS.md', 'CHANGELOG.md', 'docs/images', 'tests/test_readme.py',
  '.github/ISSUE_TEMPLATE/config.yml', '.github/FUNDING.yml', '.github/CODEOWNERS', 'scripts/build_llms_full.py', 'tests/test_build_llms_full.py'

if ($TemplateRef) {
  $lock = "template=$TemplateUrl`nref=$TemplateRef`nupdated=$(Get-Date -Format yyyy-MM-dd)`n"
  [System.IO.File]::WriteAllText((Join-Path (Get-Location) '.agents/template.lock'), $lock, $Utf8)
}

if (-not $KeepPages) {
  Write-Host "Removing the template's GitHub Pages site and its workflows ..."
  Remove-IfExists 'github-pages', '.github/workflows/pages.yml', '.github/workflows/lighthouse.yml',
    'PAGES_IMPROVEMENTS.md', 'PAGES_GROWTH_200.md', 'DISCOVERABILITY.md', 'DESIGN_SYSTEM.md',
    'tests/test_github_pages.py', 'tests/test_site_i18n.py'
}

$Today = Get-Date -Format yyyy-MM-dd

# AGENTS.md: drop the pointer to the template's site sync rule (in CONTRIBUTING.md), which no longer applies.
if (-not $KeepPages) {
  $agentsPath = Join-Path (Get-Location) 'AGENTS.md'
  $agents = [System.IO.File]::ReadAllText($agentsPath)
  $agents = [regex]::Replace($agents, '(?s)\r?\n## GitHub Pages synchronization\r?\n.*?(?=\r?\n## )', '')
  [System.IO.File]::WriteAllText($agentsPath, $agents, $Utf8)
  # The agent copies must match AGENTS.md byte for byte (the template's mirror check), so refresh them now.
  foreach ($copy in 'CLAUDE.md', '.cursorrules', '.github/copilot-instructions.md') {
    [System.IO.File]::WriteAllText((Join-Path (Get-Location) $copy), $agents, $Utf8)
  }
}

# wiki/log.md: keep the header, start a fresh history.
$logPath = Join-Path (Get-Location) 'wiki/log.md'
$logText = [System.IO.File]::ReadAllText($logPath)
$head = ($logText -split "`n## \[", 2)[0].TrimEnd() + "`n"
$logBody = "`n## [$Today] bootstrap | Start $Name from llm-wiki-template`n`nCreated from the LLM Wiki Template. Open the folder with your assistant and run ``/wiki-ingest`` on a first source.`n"
[System.IO.File]::WriteAllText($logPath, $head + $logBody, $Utf8)

# README.md: a short one for the new notebook.
$readme = @"
# $Name

A notebook that an AI assistant writes and keeps up to date, built from the
[LLM Wiki Template](https://github.com/jonyfs/llm-wiki-template).

- ``raw/`` holds your sources. The assistant reads them and never edits them.
- ``wiki/`` holds the linked markdown pages the assistant writes. Start at ``wiki/index.md``.
- ``AGENTS.md`` and ``.agents/skills/`` tell the assistant how to ingest, answer, check and clean up.

## First steps

Open this folder with your assistant, then run the skills from its prompt:

1. Add a source: ``/wiki-ingest <path or link>``. It asks before saving a copy in ``raw/``.
2. Ask a question: ``/wiki-query What does the wiki say about ...?``
3. Now and then: ``/wiki-lint``.
4. To get the template's newer skills and scripts later: ``/wiki-update``.

If your assistant has no slash commands, name the skill in a sentence, such as "Use wiki-ingest on <file>."
"@
[System.IO.File]::WriteAllText((Join-Path (Get-Location) 'README.md'), ($readme -replace "`r`n", "`n") + "`n", $Utf8)

git init -q -b main
git add -A
Invoke-Native { git commit -q -m 'Start notebook from llm-wiki-template' }
if ($LASTEXITCODE -ne 0) { Write-Host 'note: could not commit. Set git user.name and user.email, then commit yourself.' }

if (-not $NoCheck -and $HasPython) {
  Write-Host 'Running the template''s checks. They run code from the template you just downloaded ...'
  $checks = @(
    @{ Label = 'python -m unittest discover -s tests -t .'; Args = @('-m', 'unittest', 'discover', '-s', 'tests', '-t', '.') },
    @{ Label = 'python scripts/lint.py'; Args = @('scripts/lint.py') }
  )
  $allOk = $true
  foreach ($check in $checks) {
    $checkArgs = $check.Args
    $output = Invoke-Native { python @checkArgs 2>&1 | ForEach-Object { "$_" } }
    if ($LASTEXITCODE -ne 0) {
      $allOk = $false
      Write-Host "warning: this check failed: $($check.Label)"
      Write-Host 'Last lines of its output:'
      @($output) | Select-Object -Last 40 | ForEach-Object { Write-Host "  $_" }
      Write-Host "Run '$($check.Label)' inside $Name to see the full output."
    }
  }
  if ($allOk) { Write-Host 'Checks passed.' }
} elseif (-not $HasPython) {
  Write-Host 'note: Python 3.9 or newer was not found, so the template''s checks were skipped. The wiki still works.'
}

Write-Host ''
Write-Host "Done. Your notebook is in .\$Name"
Write-Host '  1. Open the folder with your assistant.'
Write-Host '  2. Add a source: /wiki-ingest <path or link>   (it asks before saving a copy in raw/)'
Write-Host '  3. Ask about it: /wiki-query <your question>'
