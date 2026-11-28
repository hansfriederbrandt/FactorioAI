$ErrorActionPreference = "Stop"

$repoRoot = $PSScriptRoot
$uv = Get-Command uv -ErrorAction SilentlyContinue
if (-not $uv) {
    Write-Host "uv wurde nicht gefunden. Installiere uv und oeffne danach ein neues Terminal." -ForegroundColor Red
    exit 1
}

Push-Location $repoRoot
try {
    Write-Host "Starte jetzt die Gesamtauswertung des neuesten Games..."
    & $uv.Source run --no-sync python stream/watchdog.py --check-now --full-run --no-stream
    if ($LASTEXITCODE -ne 0) {
        Write-Host "Die Analyse wurde mit Exit-Code $LASTEXITCODE beendet." -ForegroundColor Red
        exit $LASTEXITCODE
    }
}
finally {
    Pop-Location
}
