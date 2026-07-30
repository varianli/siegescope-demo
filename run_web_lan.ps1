$ErrorActionPreference = "Stop"
Set-Location -LiteralPath $PSScriptRoot

if (-not (Test-Path -LiteralPath ".venv\Scripts\python.exe")) {
    & "$PSScriptRoot\setup.ps1"
}
if (-not $env:DEEPSEEK_API_KEY) {
    $env:DEEPSEEK_API_KEY = [Environment]::GetEnvironmentVariable("DEEPSEEK_API_KEY", "User")
}
if (-not $env:SIEGESCOPE_ACCESS_TOKEN) {
    $env:SIEGESCOPE_ACCESS_TOKEN = [Guid]::NewGuid().ToString("N").Substring(0, 12)
}

$addresses = Get-NetIPAddress -AddressFamily IPv4 -ErrorAction SilentlyContinue |
    Where-Object {
        $_.IPAddress -ne "127.0.0.1" -and
        $_.AddressState -eq "Preferred"
    } |
    Select-Object -ExpandProperty IPAddress -Unique

Write-Host "SiegeScope team access code: $env:SIEGESCOPE_ACCESS_TOKEN" -ForegroundColor Cyan
Write-Host "Share one of these URLs with colleagues on the same network:"
foreach ($address in $addresses) {
    Write-Host "  http://${address}:8765"
}
Write-Host "Keep this window open. Press Ctrl+C to stop."
& ".venv\Scripts\python.exe" -m siegescope.webapp --host 0.0.0.0 --port 8765
exit $LASTEXITCODE

