$ErrorActionPreference = "Stop"
Set-Location -LiteralPath $PSScriptRoot

if (-not $env:DEEPSEEK_API_KEY) {
    $env:DEEPSEEK_API_KEY = [Environment]::GetEnvironmentVariable("DEEPSEEK_API_KEY", "User")
}
if (-not $env:DEEPSEEK_API_KEY) {
    throw "DEEPSEEK_API_KEY was not found. Run the key setup script first."
}
if (-not (Test-Path -LiteralPath ".venv\Scripts\python.exe")) {
    & "$PSScriptRoot\setup.ps1"
}

& ".venv\Scripts\python.exe" -m siegescope.cli analyze --source-set rainbow-six-y11s22 --profile cf-reference --max-calls 12
if ($LASTEXITCODE -ne 0) {
    Write-Host "Demo failed. See the message above." -ForegroundColor Red
    exit 1
}
