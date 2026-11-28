$ErrorActionPreference = "Stop"

$repoRoot = $PSScriptRoot
$pythonLauncher = Get-Command py -ErrorAction SilentlyContinue
if (-not $pythonLauncher) {
    Write-Host "Python-Launcher nicht gefunden. Installiere Python 3.11 und aktiviere den Python-Launcher." -ForegroundColor Red
    exit 1
}

$pythonExe = & $pythonLauncher.Source -3.11 -c "import sys; print(sys.executable)"
if ($LASTEXITCODE -ne 0 -or -not $pythonExe) {
    Write-Host "Python 3.11 konnte nicht ueber den Python-Launcher gefunden werden." -ForegroundColor Red
    exit 1
}
$pythonExe = "$pythonExe".Trim()
if (-not (Test-Path $pythonExe)) {
    Write-Host "System-Python nicht gefunden: $pythonExe" -ForegroundColor Red
    exit 1
}
& $pythonExe -c "import fastapi, yaml, httpx, copilot" 2>$null
if ($LASTEXITCODE -ne 0) {
    Write-Host 'Python-Abhaengigkeiten fehlen. Installiere sie mit: py -3.11 -m pip install --user -e ".[copilot]"' -ForegroundColor Red
    exit 1
}

Push-Location $repoRoot
try {
    Write-Host "Starte jetzt die Gesamtauswertung des neuesten Games..."
    & $pythonExe stream/watchdog.py --check-now --full-run --no-stream
    if ($LASTEXITCODE -ne 0) {
        Write-Host "Die Analyse wurde mit Exit-Code $LASTEXITCODE beendet." -ForegroundColor Red
        exit $LASTEXITCODE
    }
}
finally {
    Pop-Location
}
