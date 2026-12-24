# Parse the template of the release's install.ps1 with the PowerShell that runs this file, and stop at the first
# parse error with an annotation per error. CI runs it with Windows PowerShell 5.1, which runs irm | iex on Windows 11.
#
# The workflow calls this file instead of holding its body: a run: body in PowerShell makes Semgrep's GitHub Actions
# rules, which read every run: body as bash, fail on the whole workflow file and check nothing in it.
#
# Usage: ./tools/ci/parse_install_ps1.ps1 [-Path packaging/installers/install.ps1.in]
param([string] $Path = 'packaging/installers/install.ps1.in')

$ErrorActionPreference = 'Stop'
$tokens = $null
$errors = $null
$full = (Resolve-Path -LiteralPath $Path).Path
[System.Management.Automation.Language.Parser]::ParseFile($full, [ref] $tokens, [ref] $errors) | Out-Null
foreach ($problem in $errors) {
    Write-Output "::error file=$Path,line=$($problem.Extent.StartLineNumber)::$($problem.Message)"
}
if ($errors.Count -ne 0) { exit 1 }
Write-Output "$Path parses in PowerShell $($PSVersionTable.PSVersion)"
