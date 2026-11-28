# Stops the watchdog and monitor. It does not stop or change a bot run.
#   powershell -ExecutionPolicy Bypass -File stream\stop.ps1
$patterns = @('stream.watchdog\.py', 'arena(\.exe)?"? monitor', 'main\(\[.monitor.\]\)')
$procs = Get-CimInstance Win32_Process | Where-Object {
  $cmd = $_.CommandLine; $cmd -and ($patterns | Where-Object { $cmd -match $_ })
}
foreach ($p in $procs) {
  & taskkill /PID $p.ProcessId /T /F 2>$null | Out-Null
  Write-Host "stopped $($p.Name) $($p.ProcessId)"
}
if (-not $procs) { Write-Host "nothing was running" }
