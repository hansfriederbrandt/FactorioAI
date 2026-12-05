"""Stop the watchdog without stopping the bot."""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time

from pathlib import Path

from launcher_common import ROOT, reexec_with_system_python, watchdog_status

WATCHDOG_PORT = 8740
WATCHDOG_PROCESS_PATTERN = re.compile(r"(?i)(?:^|[\\/\s\"])stream[\\/]copilot_watchdog\.py(?:\s|\"|$)")
LEGACY_WATCHDOG_PROCESS_PATTERN = re.compile(r"(?i)(?:^|[\\/\s\"])stream[\\/]watchdog\.py(?:\s|\"|$)")
WATCHDOG_SCRIPT_PATTERN = re.compile(
    r'(?i)(?:^|\s)(?:"([^"]*stream[\\/]copilot_watchdog\.py)"|([^\s"]*stream[\\/]copilot_watchdog\.py))(?=\s|$)'
)
LEGACY_WATCHDOG_SCRIPT_PATTERN = re.compile(
    r'(?i)(?:^|\s)(?:"([^"]*stream[\\/]watchdog\.py)"|([^\s"]*stream[\\/]watchdog\.py))(?=\s|$)'
)


def _listeners() -> list[dict]:
    powershell = shutil.which("powershell.exe") or shutil.which("powershell")
    if not powershell:
        raise RuntimeError("PowerShell is required to locate watchdog listeners.")
    query = """
$ErrorActionPreference = 'Stop'
$listeners = @(Get-NetTCPConnection -State Listen)
$watchdogs = @(Get-CimInstance Win32_Process | Where-Object {
    $_.Name -match '(?i)^python(?:w|[0-9.]*)?\\.exe$' -and
    $_.CommandLine -match '(?i)stream[\\\\/](?:copilot_)?watchdog\\.py' -and
    $_.CommandLine -notmatch '(?i)(?:^|\\s)--(?:token|packet|check-now|postmortem|reset-counters|vet-seeds)(?:\\s|=|$)'
})
$processes = @{}
foreach ($process in $watchdogs) { $processes[$process.ProcessId] = $process }
$items = @(foreach ($listener in $listeners) {
    $pidValue = $listener.OwningProcess
    if ($listener.LocalPort -eq 8740 -and -not $processes.ContainsKey($pidValue)) {
        $processes[$pidValue] = Get-CimInstance Win32_Process -Filter "ProcessId = $pidValue"
    }
    $process = $processes[$pidValue]
    if ($listener.LocalPort -eq 8740 -or $process) {
        [PSCustomObject]@{pid = $pidValue; port = $listener.LocalPort;
                          command = $process.CommandLine}
    }
})
foreach ($process in $watchdogs) {
    if (-not ($listeners | Where-Object { $_.OwningProcess -eq $process.ProcessId })) {
        $items += [PSCustomObject]@{pid = $process.ProcessId; port = 0; command = $process.CommandLine}
    }
}
ConvertTo-Json -InputObject @($items) -Compress
"""
    result = subprocess.run(
        [powershell, "-NoProfile", "-NonInteractive", "-Command", query],
        capture_output=True, text=True, check=False,
    )
    if result.returncode:
        raise RuntimeError((result.stderr or result.stdout).strip() or "Could not inspect listening ports.")
    try:
        listeners = json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        raise RuntimeError("PowerShell returned invalid listener data.") from exc
    if not isinstance(listeners, list):
        raise RuntimeError("PowerShell returned invalid listener data.")
    return listeners


def _is_repository_watchdog(command: str, status: dict | None = None, pid: int | None = None) -> bool:
    match = WATCHDOG_SCRIPT_PATTERN.search(command)
    if not match:
        match = LEGACY_WATCHDOG_SCRIPT_PATTERN.search(command)
    if not match:
        return False
    script = Path(match.group(1) or match.group(2))
    if not script.is_absolute():
        if not status or status.get("pid") != pid or not isinstance(status.get("root"), str):
            raise RuntimeError("Cannot verify a watchdog started with a relative script path; leaving it running.")
        return os.path.normcase(os.path.realpath(status["root"])) == os.path.normcase(os.path.realpath(ROOT))
    if "copilot_watchdog.py" in script.name.lower():
        return os.path.normcase(os.path.realpath(script)) == os.path.normcase(
            os.path.realpath(ROOT / "stream" / "copilot_watchdog.py")
        )
    return os.path.normcase(os.path.realpath(script)) == os.path.normcase(
        os.path.realpath(ROOT / "stream" / "watchdog.py")
    )


def _process_command_line(pid: int) -> str:
    powershell = shutil.which("powershell.exe") or shutil.which("powershell")
    if not powershell:
        raise RuntimeError("PowerShell is required to verify the watchdog process.")
    query = f"(Get-CimInstance Win32_Process -Filter 'ProcessId = {pid}').CommandLine"
    result = subprocess.run(
        [powershell, "-NoProfile", "-NonInteractive", "-Command", query],
        capture_output=True, text=True, check=False,
    )
    if result.returncode:
        raise RuntimeError((result.stderr or result.stdout).strip() or "Could not inspect the listener process.")
    return result.stdout.strip()


def stop_watchdog(force: bool = False) -> None:
    listeners = _listeners()
    targets = {}
    for listener in listeners:
        pid, port, command = listener["pid"], listener["port"], listener["command"] or ""
        is_copilot = bool(WATCHDOG_PROCESS_PATTERN.search(command))
        is_legacy = bool(LEGACY_WATCHDOG_PROCESS_PATTERN.search(command))
        if not is_copilot and not is_legacy:
            if port == WATCHDOG_PORT:
                raise RuntimeError("Port 8740 belongs to another process; leaving it running.")
            continue
        script_match = WATCHDOG_SCRIPT_PATTERN.search(command) or LEGACY_WATCHDOG_SCRIPT_PATTERN.search(command)
        if script_match and not Path(script_match.group(1) or script_match.group(2)).is_absolute():
            if not port:
                raise RuntimeError(f"Cannot verify watchdog PID {pid} without a listening API; leaving it running.")
            status = watchdog_status(timeout=5, port=port)
            if status is None:
                raise RuntimeError(f"Watchdog status on port {port} is unavailable; leaving it running.")
        else:
            status = None
        if _is_repository_watchdog(command, status, pid):
            if not port and not force:
                raise RuntimeError(f"Watchdog PID {pid} has no listening API; leaving it running.")
            targets[pid] = (port, status)
    if not targets:
        print("No running watchdog found.")
        return
    taskkill = shutil.which("taskkill.exe") or shutil.which("taskkill")
    if not taskkill:
        raise RuntimeError("taskkill is unavailable; the watchdog was not stopped.")
    for pid, (port, identity) in targets.items():
        if force:
            if not _is_repository_watchdog(_process_command_line(pid), identity, pid):
                raise RuntimeError("The watchdog process changed while stopping; leaving it running.")
            result = subprocess.run([taskkill, "/PID", str(pid), "/F"], capture_output=True, text=True, check=False)
            if result.returncode:
                raise RuntimeError(f"Could not stop watchdog PID {pid}: {(result.stderr or result.stdout).strip()}")
            print(f"Watchdog forcibly stopped (PID {pid}); active work may be incomplete.")
            continue
        while True:
            status = watchdog_status(timeout=5, port=port)
            if status is None:
                if not any(row["pid"] == pid and row["port"] == port for row in _listeners()):
                    print(f"Watchdog already stopped (PID {pid}).")
                    break
                raise RuntimeError(f"Watchdog status on port {port} is unavailable; leaving it running.")
            if not isinstance(status["busy"], bool):
                raise RuntimeError("Watchdog returned an invalid busy status; leaving it running.")
            if not status["busy"]:
                current = _listeners()
                if not any(row["pid"] == pid and row["port"] == port for row in current):
                    raise RuntimeError("The watchdog listener changed while stopping; leaving it running.")
                if not _is_repository_watchdog(_process_command_line(pid), status, pid):
                    raise RuntimeError("The watchdog process changed while stopping; leaving it running.")
                result = subprocess.run([taskkill, "/PID", str(pid), "/F"], capture_output=True, text=True,
                                        check=False)
                if result.returncode:
                    raise RuntimeError(f"Could not stop watchdog PID {pid}: {(result.stderr or result.stdout).strip()}")
                print(f"Watchdog stopped (PID {pid}).")
                break
            print(f"Waiting for active watchdog work on port {port} to finish before stopping it...")
            time.sleep(5)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--force", action="store_true",
                        help="stop immediately even if the watchdog is busy")
    args = parser.parse_args(argv)
    reexec_with_system_python()
    try:
        stop_watchdog(force=args.force)
    except (OSError, RuntimeError) as exc:
        print(f"Could not stop the watchdog: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
