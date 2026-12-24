# Starts the local Version 2 website and opens it in your browser.
# Close the two minimised "StockTracker" windows to stop it.
$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot -Parent
$page = 'https://localhost:5173/'
function Test-Site {
    try { (Invoke-RestMethod 'https://localhost:5173/health' -TimeoutSec 3).app -eq 'StockTracker V2' } catch { $false }
}
function Test-Port($port) { [bool](Get-NetTCPConnection -State Listen -LocalPort $port -ErrorAction SilentlyContinue) }

$info = Join-Path $root '.local-operations\day21\tls-info.json'
$expires = if (Test-Path $info) { ([datetime](Get-Content -Raw $info | ConvertFrom-Json).expires_utc).ToUniversalTime() } else { [datetime]::MinValue }
if ($expires -lt [datetime]::UtcNow.AddDays(3)) {
    Write-Host 'The local security certificate has expired or is about to. A new one is needed to open the website.'
    if ((Read-Host 'Create a new certificate and trust it on this PC? (y/n)') -ne 'y') { exit 1 }
    if ((Test-Port 8000) -or (Test-Port 5173)) { Write-Host 'Close the two minimised StockTracker windows first, then start again.'; exit 1 }
    & (Join-Path $PSScriptRoot 'setup_local_https.ps1') -Renew -TrustCurrentUser
}
if (-not (Test-Site)) {
    if (-not (Test-Port 8000)) {
        Start-Process pwsh -WindowStyle Minimized -WorkingDirectory $root -ArgumentList '-NoLogo', '-NoProfile', '-Command',
            "`$Host.UI.RawUI.WindowTitle='StockTracker server'; .\.venv\Scripts\python.exe -B .\tools\day21_server.py --target dev --port 8000 --origin https://localhost:5173; Read-Host 'The server stopped. Press Enter to close'"
    }
    if (-not (Test-Port 5173)) {
        Start-Process pwsh -WindowStyle Minimized -WorkingDirectory (Join-Path $root 'frontend') -ArgumentList '-NoLogo', '-NoProfile', '-Command',
            "`$Host.UI.RawUI.WindowTitle='StockTracker website'; `$env:STOCKTRACKER_HTTPS='1'; `$env:STOCKTRACKER_HTTPS_ORIGIN='https://localhost:5173'; `$env:STOCKTRACKER_BACKEND_PORT='8000'; `$env:VITE_LIVE_ONLY='1'; npm.cmd run dev; Read-Host 'The website stopped. Press Enter to close'"
    }
    Write-Host 'Starting StockTracker...'
    $deadline = [datetime]::UtcNow.AddSeconds(60)
    while (-not (Test-Site)) {
        if ([datetime]::UtcNow -gt $deadline) { Write-Host 'The website did not start. Look in the two minimised StockTracker windows for the reason.'; exit 1 }
        Start-Sleep 1
    }
}
Start-Process $page
