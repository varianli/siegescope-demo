$ErrorActionPreference = "Stop"
Set-Location -LiteralPath $PSScriptRoot

if (-not (Test-Path -LiteralPath ".venv\Scripts\python.exe")) {
    & "$PSScriptRoot\setup.ps1"
}
if (-not $env:DEEPSEEK_API_KEY) {
    $env:DEEPSEEK_API_KEY = [Environment]::GetEnvironmentVariable("DEEPSEEK_API_KEY", "User")
}

$dashboardUrl = "http://127.0.0.1:8765"
Write-Host "SiegeScope dashboard: $dashboardUrl"
Write-Host "Keep this window open. Press Ctrl+C to stop."
Start-Process $dashboardUrl
& ".venv\Scripts\python.exe" -m siegescope.webapp --host 127.0.0.1 --port 8765
exit $LASTEXITCODE

