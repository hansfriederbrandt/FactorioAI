param(
    [switch]$Force
)

$ErrorActionPreference = "Stop"
$task = "freeplay-green"
$monitorUrl = "http://127.0.0.1:8730"
$processPattern = 'arena\.cli local-run --backend factorio --task freeplay-green --bot brain'

if (-not $Force) {
    try {
        $runs = Invoke-RestMethod -Uri "$monitorUrl/api/runs" -TimeoutSec 3
        $activeRuns = @($runs | Where-Object {
            $_.task -eq $task -and $_.status -eq "active" -and $_.brain
        })

        if ($activeRuns.Count -eq 1) {
            $runId = $activeRuns[0].id
            $body = @{ cmd = "stop" } | ConvertTo-Json -Compress
            $response = Invoke-RestMethod -Uri "$monitorUrl/api/runs/$runId/control" `
                -Method Post -ContentType "application/json" `
                -Headers @{ "X-Arena-Monitor" = "1" } -Body $body -TimeoutSec 5

            if ($response.ok) {
                Write-Host "Stop angefordert fuer Run $runId. Der Bot speichert am naechsten sicheren Punkt."
                exit 0
            }

            Write-Warning "Monitor konnte den Run nicht regulär stoppen: $($response.error)"
        }
        elseif ($activeRuns.Count -gt 1) {
            Write-Warning "Mehrere aktive Brain-Runs gefunden; verwende den gezielten Prozess-Stopp."
        }
    }
    catch {
        Write-Warning "Monitor nicht erreichbar; verwende den gezielten Prozess-Stopp. $($_.Exception.Message)"
    }
}

$botProcesses = @(Get-CimInstance Win32_Process | Where-Object {
    $_.Name -in @("python.exe", "uv.exe") -and $_.CommandLine -match $processPattern
})

if ($botProcesses.Count -eq 0) {
    Write-Host "Kein laufender freeplay-green Brain-Bot gefunden."
    exit 0
}

Write-Warning "Beende den Bot sofort per Prozess-ID. Ein aktueller Spielstand wird dabei nicht garantiert gespeichert."
foreach ($botProcess in $botProcesses) {
    Stop-Process -Id ([int]$botProcess.ProcessId) -Force -ErrorAction Stop
    Write-Host "Beendet: $($botProcess.Name), PID $($botProcess.ProcessId)"
}
