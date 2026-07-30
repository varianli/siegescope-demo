$ErrorActionPreference = "Stop"
Set-Location -LiteralPath $PSScriptRoot

$bundledPython = Join-Path $env:USERPROFILE ".cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe"
$python = $null

if (Test-Path -LiteralPath $bundledPython) {
    $python = $bundledPython
} elseif (Get-Command py -ErrorAction SilentlyContinue) {
    $python = "py"
} elseif (Get-Command python -ErrorAction SilentlyContinue) {
    $python = "python"
} else {
    throw "Python 3.12 was not found. Install Python or run this project from Codex."
}

if (-not (Test-Path -LiteralPath ".venv\Scripts\python.exe")) {
    if ($python -eq "py") {
        & py -3.12 -m venv .venv
    } else {
        & $python -m venv .venv
    }
}

& ".venv\Scripts\python.exe" -m pip install -e ".[dev]"
Write-Host "Setup completed."
