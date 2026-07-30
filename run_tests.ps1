$ErrorActionPreference = "Stop"
Set-Location -LiteralPath $PSScriptRoot

if (-not (Test-Path -LiteralPath ".venv\Scripts\python.exe")) {
    & "$PSScriptRoot\setup.ps1"
}
& ".venv\Scripts\python.exe" -m ruff check .
if ($LASTEXITCODE -ne 0) {
    exit $LASTEXITCODE
}
& ".venv\Scripts\python.exe" -m bandit -q -r src
if ($LASTEXITCODE -ne 0) {
    exit $LASTEXITCODE
}
& ".venv\Scripts\python.exe" -m pytest --cov=siegescope --cov-report=term-missing
exit $LASTEXITCODE
