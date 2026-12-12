# Update a notebook on Windows. Runs scripts/update-llm-wiki.sh with the bash that comes with Git for Windows.
# Every argument is passed through, and the exit code is the update script's.
#
#   powershell -ExecutionPolicy Bypass -File scripts\update-llm-wiki.ps1              dry run
#   powershell -ExecutionPolicy Bypass -File scripts\update-llm-wiki.ps1 --apply      apply it
#   ... --help   the update script's own options
#
# The bash in System32, and the one in WindowsApps, start WSL. WSL sees a different filesystem, so they are skipped.
# Environment: LLM_WIKI_BASH is the full path of the bash to use. When it is set, no other place is tried.

$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent $PSScriptRoot

# True for the WSL launchers, which must not run the update.
function Test-WslLauncher([string]$Path) {
  $launchers = @()
  if ($env:SystemRoot) { $launchers += Join-Path $env:SystemRoot 'System32\bash.exe' }
  if ($env:LOCALAPPDATA) { $launchers += Join-Path $env:LOCALAPPDATA 'Microsoft\WindowsApps\bash.exe' }
  foreach ($l in $launchers) { if ($Path -ieq $l) { return $true } }
  return $false
}

function Find-GitBash {
  if ($env:LLM_WIKI_BASH) {
    if (Test-Path -LiteralPath $env:LLM_WIKI_BASH -PathType Leaf) { return $env:LLM_WIKI_BASH }
    return $null
  }
  $candidates = @()
  foreach ($cmd in @(Get-Command bash -All -CommandType Application -ErrorAction SilentlyContinue)) { $candidates += $cmd.Source }
  # Git for Windows keeps git.exe in Git\cmd and bash.exe in Git\bin.
  $git = Get-Command git -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
  if ($git) { $candidates += Join-Path (Split-Path -Parent (Split-Path -Parent $git.Source)) 'bin\bash.exe' }
  foreach ($base in @($env:ProgramFiles, ${env:ProgramFiles(x86)}, $env:ProgramW6432)) {
    if ($base) { $candidates += Join-Path $base 'Git\bin\bash.exe' }
  }
  if ($env:LOCALAPPDATA) { $candidates += Join-Path $env:LOCALAPPDATA 'Programs\Git\bin\bash.exe' }
  foreach ($c in $candidates) {
    if ($c -and -not (Test-WslLauncher $c) -and (Test-Path -LiteralPath $c -PathType Leaf)) { return $c }
  }
  return $null
}

$bash = Find-GitBash
if (-not $bash) {
  Write-Host 'Stopped: the update needs the bash that comes with Git for Windows, and it was not found.'
  Write-Host 'Install Git for Windows from https://git-scm.com/download/win, or run: winget install --id Git.Git -e'
  Write-Host 'Then open a new PowerShell window and run this again.'
  exit 1
}

Push-Location -LiteralPath $Root
try {
  # bash writes its messages to stderr. Continue keeps Windows PowerShell 5.1 from turning them into errors.
  $ErrorActionPreference = 'Continue'
  & $bash 'scripts/update-llm-wiki.sh' @args
  $code = $LASTEXITCODE
} finally {
  Pop-Location
}
exit $code
