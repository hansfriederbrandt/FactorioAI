# Starts the watchdog and local monitor in the background, with no OBS dependency.
#   powershell -ExecutionPolicy Bypass -File stream\start.ps1
# What it does is written to runs\watch\watchdog.log.
$root = Split-Path -Parent $PSScriptRoot
$watch = Join-Path $root "runs\watch"
New-Item -ItemType Directory -Force $watch | Out-Null
if (Get-NetTCPConnection -LocalPort 8740 -State Listen -ErrorAction SilentlyContinue) {
  Write-Host "the watchdog is already running (port 8740). Log: $watch\watchdog.log"
  exit 0
}
Start-Process -FilePath "uv" -ArgumentList "run --no-sync python stream/watchdog.py" `
  -WorkingDirectory $root -WindowStyle Hidden `
  -RedirectStandardOutput (Join-Path $watch "watchdog.out") -RedirectStandardError (Join-Path $watch "watchdog.err")
Start-Sleep -Seconds 8
if (Get-NetTCPConnection -LocalPort 8740 -State Listen -ErrorAction SilentlyContinue) {
  Write-Host "watchdog running in the background (local API on port 8740). Open the monitor's Upgrades tab for approvals. Log: $watch\watchdog.log"
} else {
  Write-Host "the watchdog did not start; see $watch\watchdog.err"
}
