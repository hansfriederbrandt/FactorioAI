param(
    [Alias("GameLengthMinutes")]
    [ValidateRange(1, 10080)]
    [double]$GameMinutes = 60,

    [Alias("WatchdogIntervalMinutes")]
    [ValidateRange(1, 1440)]
    [double]$WatchdogCheckMinutes = 20
)

$ErrorActionPreference = "Stop"

$repoRoot = $PSScriptRoot
$image = "factoriotools/factorio:2.1.24"
$monitorPort = 8730
$task = "freeplay-green"
$clockSpeed = 2
$provider = "copilot"
$spectatorWaitSeconds = 120

function Stop-WithMessage([string]$message) {
    Write-Host ""
    Write-Host $message -ForegroundColor Red
    exit 1
}

$watchdogProcess = $null
Push-Location $repoRoot
try {
    $issues = @()
    $docker = Get-Command docker -ErrorAction SilentlyContinue
    if (-not $docker) {
        $issues += "Docker CLI nicht gefunden. Starte Docker Desktop und oeffne danach ein neues Terminal."
    }

    $pythonLauncher = Get-Command py -ErrorAction SilentlyContinue
    if (-not $pythonLauncher) {
        $issues += "Python-Launcher nicht gefunden. Installiere Python 3.11 und aktiviere den Python-Launcher."
    }

    $copilot = Get-Command copilot -ErrorAction SilentlyContinue
    if ($provider -eq "copilot" -and -not $copilot) {
        $issues += "GitHub Copilot CLI nicht gefunden. Installiere es, melde dich einmal mit 'copilot' an und starte dieses Skript erneut."
    }

    $whitelistPath = Join-Path $repoRoot "docker\config\server-whitelist.json"
    if (-not (Test-Path $whitelistPath)) {
        Stop-WithMessage "Whitelist-Datei fehlt: $whitelistPath"
    }
    try {
        $whitelist = Get-Content $whitelistPath -Raw | ConvertFrom-Json
    }
    catch {
        Stop-WithMessage "Whitelist ist kein gueltiges JSON: $whitelistPath"
    }
    if (-not $whitelist -or $whitelist.Count -eq 0) {
        Stop-WithMessage "Die Server-Whitelist ist leer. Trage deinen Factorio-Spielnamen in docker\config\server-whitelist.json ein."
    }
    Write-Host ("Whitelist: " + (@($whitelist) -join ", "))

    if ($docker) {
        Write-Host "Pruefe, ob Docker Engine laeuft..."
        $dockerVersion = & $docker.Source info --format "{{.ServerVersion}}" 2>&1
        if ($LASTEXITCODE -ne 0) {
            $issues += "Docker Engine ist nicht erreichbar. Starte Docker Desktop, warte bis es bereit ist und versuche es erneut.`n$dockerVersion"
        }
        else {
            Write-Host "Docker Engine: $dockerVersion"
        }
    }

    if ($issues.Count -gt 0) {
        Stop-WithMessage ("Bitte erst diese Voraussetzungen erfuellen:`n - " + ($issues -join "`n - "))
    }

    $pythonExe = & $pythonLauncher.Source -3.11 -c "import sys; print(sys.executable)"
    if ($LASTEXITCODE -ne 0 -or -not $pythonExe) {
        Stop-WithMessage "Python 3.11 konnte nicht ueber den Python-Launcher gefunden werden."
    }
    $pythonExe = "$pythonExe".Trim()
    if (-not (Test-Path $pythonExe)) {
        Stop-WithMessage "System-Python nicht gefunden: $pythonExe"
    }
    Write-Host "System-Python: $pythonExe"

    Write-Host "Pruefe die globalen Python-Abhaengigkeiten..."
    & $pythonExe -c "import fastapi, yaml, httpx, copilot" 2>$null
    if ($LASTEXITCODE -ne 0) {
        Stop-WithMessage 'Python-Abhaengigkeiten fehlen. Installiere sie mit: py -3.11 -m pip install --user -e ".[copilot]"'
    }

    Write-Host "Pruefe die Factorio-Version..."
    $null = & $docker.Source image inspect $image --format "{{.Id}}" 2>$null
    if ($LASTEXITCODE -ne 0) {
        Write-Host "Image fehlt; lade $image herunter..."
        & $docker.Source pull $image
        if ($LASTEXITCODE -ne 0) {
            Stop-WithMessage "Das Factorio-Docker-Image konnte nicht geladen werden."
        }
    }

    Write-Host "Pruefe die GitHub-Copilot-Authentifizierung..."
    $authCheck = @'
import asyncio
from pathlib import Path
from copilot import CopilotClient, RuntimeConnection

async def main():
    client = CopilotClient(
        mode="coding-agent",
        runtime=RuntimeConnection.for_default(base_directory=str(Path.home() / ".copilot")),
        github={"use_logged_in_user": True},
    )
    try:
        status = await client.get_auth_status()
        if not status.is_authenticated:
            print("FACTORIOAI_COPILOT_AUTH_FAILED:" + (status.status_message or "Nicht angemeldet"))
            return 1
        print("FACTORIOAI_COPILOT_AUTH_OK:" + (status.login or "angemeldet"))
        return 0
    finally:
        await client.stop()

raise SystemExit(asyncio.run(main()))
'@
    $authCheckHex = [BitConverter]::ToString([Text.Encoding]::UTF8.GetBytes($authCheck)).Replace("-", "")
    $authCommand = "exec(bytes.fromhex('$authCheckHex'))"
    $authProcess = New-Object System.Diagnostics.Process
    $authProcess.StartInfo = New-Object System.Diagnostics.ProcessStartInfo
    $authProcess.StartInfo.FileName = $pythonExe
    $authProcess.StartInfo.Arguments = "-c $authCommand"
    $authProcess.StartInfo.WorkingDirectory = $repoRoot
    $authProcess.StartInfo.UseShellExecute = $false
    $authProcess.StartInfo.CreateNoWindow = $true
    $authProcess.StartInfo.RedirectStandardOutput = $true
    $authProcess.StartInfo.RedirectStandardError = $true
    $null = $authProcess.Start()
    $authStdoutTask = $authProcess.StandardOutput.ReadToEndAsync()
    $authStderrTask = $authProcess.StandardError.ReadToEndAsync()
    $authProcess.WaitForExit()
    $authOutput = $authStdoutTask.Result
    $authError = $authStderrTask.Result
    $authExitCode = $authProcess.ExitCode
    $authLine = $authOutput -split "\r?\n" | Where-Object { "$_" -match "^FACTORIOAI_COPILOT_AUTH_OK:" } | Select-Object -Last 1
    if ($authExitCode -ne 0 -or -not $authLine) {
        $authDetails = (($authOutput, $authError) -join "`n").Trim()
        Stop-WithMessage ("Copilot-Authentifizierung konnte nicht bestaetigt werden. Fuehre 'copilot login' aus und starte das Skript erneut.`n$authDetails")
    }
    Write-Host ("Copilot-Anmeldung bestaetigt: " + ($authLine -replace "^FACTORIOAI_COPILOT_AUTH_OK:", ""))

    $monitorUrl = "http://127.0.0.1:$monitorPort"
    Write-Host ""
    Write-Host "Starte Factorio-Server und Bot. Das Spiel wartet bis zu $spectatorWaitSeconds Sekunden auf einen Zuschauer."
    Write-Host "Spielgeschwindigkeit: ${clockSpeed}x"
    Write-Host "Spiellaenge: $GameMinutes Spielminuten"
    Write-Host "Watchdog-Pruefintervall: $WatchdogCheckMinutes Minuten"
    Write-Host "Zum Zuschauen in Factorio 2.1.24: Multiplayer > Connect > 127.0.0.1:34300"
    Write-Host "Im Spiel kannst du im Chat /cam on eingeben."
    Write-Host ""

    $runArgs = @(
        "-m", "arena.cli", "local-run",
        "--backend", "factorio",
        "--task", $task,
        "--clock-speed", "$clockSpeed",
        "--bot", "brain",
        "--strategist", "openai",
        "--provider", $provider,
        "--model", "mai-code-2-flash",
        "--overseer-effort", "none",
        "--watch", "$spectatorWaitSeconds",
        "--game-minutes", "$GameMinutes",
        "--monitor", "$monitorPort"
    )
    $process = Start-Process -FilePath $pythonExe -ArgumentList $runArgs -WorkingDirectory $repoRoot -NoNewWindow -PassThru
    $watchdogRunning = Get-NetTCPConnection -LocalPort 8740 -State Listen -ErrorAction SilentlyContinue
    if ($watchdogRunning) {
        $listenerProcess = Get-CimInstance Win32_Process -Filter "ProcessId = $($watchdogRunning.OwningProcess)" `
            -ErrorAction SilentlyContinue
        if ($listenerProcess -and $listenerProcess.CommandLine -match '(?i)stream[\\/]+watchdog\.py') {
            Stop-Process -Id $listenerProcess.ProcessId -Force -ErrorAction SilentlyContinue
            Start-Sleep -Seconds 2
        }
    }

    $watchdogArgs = @(
        "stream/watchdog.py",
        "--interval", "$WatchdogCheckMinutes",
        "--model", "mai-code-2-flash"
    )
    $watchdogProcess = Start-Process -FilePath $pythonExe -ArgumentList $watchdogArgs `
        -WorkingDirectory $repoRoot -NoNewWindow -PassThru
    Write-Host "Watchdog gestartet (Prüfungen alle $WatchdogCheckMinutes Minuten): http://127.0.0.1:8740"

    $monitorOpened = $false
    $monitorDeadline = (Get-Date).AddMinutes(5)
    while (-not $process.HasExited -and (Get-Date) -lt $monitorDeadline) {
        try {
            $response = Invoke-WebRequest -Uri $monitorUrl -UseBasicParsing -TimeoutSec 2
            if ($response.StatusCode -eq 200) {
                Start-Process $monitorUrl
                Write-Host "Overlay im Browser geoeffnet: $monitorUrl"
                $monitorOpened = $true
                break
            }
        }
        catch {
            Start-Sleep -Seconds 2
        }
    }

    if (-not $monitorOpened -and -not $process.HasExited) {
        Write-Host "Monitor noch nicht erreichbar. Sobald der Run gestartet ist, im Browser oeffnen: $monitorUrl" -ForegroundColor Yellow
    }

    $process.WaitForExit()
    if ($process.ExitCode -ne 0) {
        Stop-WithMessage "Der Bot-Prozess wurde mit Exit-Code $($process.ExitCode) beendet."
    }
}
finally {
    if ($watchdogProcess) {
        $tokenPath = Join-Path $repoRoot "secrets\phone_token"
        if (Test-Path $tokenPath) {
            $watchdogToken = (Get-Content $tokenPath -Raw).Trim()
            while (-not $watchdogProcess.HasExited) {
                try {
                    $watchdogStatus = Invoke-RestMethod -Uri "http://127.0.0.1:8740/api/status" -Headers @{
                        Authorization = "Bearer $watchdogToken"
                    } -TimeoutSec 5
                    if (-not $watchdogStatus.busy) {
                        break
                    }
                    Write-Host "Warte auf laufende Watchdog-Aufgaben (z. B. Selbstverbesserung, Test oder Commit)..." -ForegroundColor Yellow
                    Start-Sleep -Seconds 5
                }
                catch {
                    Start-Sleep -Seconds 5
                }
            }
        }

        $watchdogPids = @()
        if (-not $watchdogProcess.HasExited) {
            $watchdogPids += $watchdogProcess.Id
        }
        $watchdogListener = Get-NetTCPConnection -LocalPort 8740 -State Listen -ErrorAction SilentlyContinue |
            Select-Object -First 1
        if ($watchdogListener) {
            $listenerProcess = Get-CimInstance Win32_Process -Filter "ProcessId = $($watchdogListener.OwningProcess)" `
                -ErrorAction SilentlyContinue
            if ($listenerProcess -and $listenerProcess.CommandLine -match '(?i)stream[\\/]+watchdog\.py') {
                $watchdogPids += [int]$listenerProcess.ProcessId
            }
        }
        foreach ($watchdogPid in $watchdogPids | Select-Object -Unique) {
            Stop-Process -Id $watchdogPid -Force -ErrorAction SilentlyContinue
        }
        if ($watchdogPids.Count -gt 0) {
            Write-Host "Der von diesem Skript gestartete Watchdog wurde beendet."
        }
    }
    Pop-Location
}
