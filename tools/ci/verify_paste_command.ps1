# Install a published release with the Windows paste command in a new home folder, and check that baton runs at the
# release's version: irm <release>/install.ps1 | iex, as a person types it in Windows PowerShell on Windows 11.
#
# The release workflow's verify-release job calls this file instead of holding its body: a run: body in PowerShell
# makes Semgrep's GitHub Actions rules, which read every run: body as bash, fail on the whole workflow file.
#
# Usage: ./tools/ci/verify_paste_command.ps1 -Repository owner/name -Tag v26.12.0 -Version 26.12.0
param(
    [Parameter(Mandatory = $true)] [string] $Repository,
    [Parameter(Mandatory = $true)] [string] $Tag,
    [Parameter(Mandatory = $true)] [string] $Version
)

$ErrorActionPreference = 'Stop'
$home_ = Join-Path $env:RUNNER_TEMP 'home'
$env:USERPROFILE = $home_
$env:LOCALAPPDATA = Join-Path $home_ 'AppData\Local'
New-Item -ItemType Directory -Force -Path $env:LOCALAPPDATA | Out-Null

irm "https://github.com/$Repository/releases/download/$Tag/install.ps1" | iex

& (Join-Path $home_ '.local\bin\baton.exe') --help | Out-Null
if ($LASTEXITCODE -ne 0) {
    Write-Output "::error::baton --help exited $LASTEXITCODE after the paste command of $Tag"
    exit 1
}
$python = Join-Path $env:LOCALAPPDATA 'firefly-baton\cli\current\Scripts\python.exe'
$installed = & $python -I -c "import importlib.metadata as m; print(m.version('firefly-baton-cli'))"
if ("$installed".Trim() -ne $Version) {
    Write-Output "::error::the paste command of $Tag installed firefly-baton-cli $installed, not $Version"
    exit 1
}
Write-Output "The paste command of $Tag installed baton $Version, and it runs"
