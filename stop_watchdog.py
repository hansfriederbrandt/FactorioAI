"""Stop the watchdog without stopping the bot."""
from __future__ import annotations

import argparse
import re
import shutil
import subprocess
import sys
import time

from launcher_common import reexec_with_system_python, watchdog_status

WATCHDOG_PORT = 8740
WATCHDOG_PROCESS_PATTERN = re.compile(r"(?i)(?:^|[\\/\s\"])stream[\\/]watchdog\.py(?:\s|\"|$)")


def _listener_pid() -> int | None:
    netstat = shutil.which("netstat.exe") or shutil.which("netstat")
    if not netstat:
        raise RuntimeError("netstat is required to locate the watchdog listener.")
    result = subprocess.run(
        [netstat, "-ano", "-p", "tcp"], capture_output=True, text=True, check=False,
    )
    if result.returncode:
        raise RuntimeError((result.stderr or result.stdout).strip() or "Could not inspect listening ports.")
    for line in result.stdout.splitlines():
        fields = line.split()
        if (len(fields) >= 5 and fields[0].upper() == "TCP"
                and fields[3].upper() == "LISTENING"
                and fields[1].rsplit(":", 1)[-1] == str(WATCHDOG_PORT)):
            try:
                return int(fields[-1])
            except ValueError as exc:
                raise RuntimeError("Could not parse the watchdog listener PID.") from exc
    return None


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


def stop_watchdog() -> None:
    pid = _listener_pid()
    if pid is None:
        print("No running watchdog found.")
        return
    if not WATCHDOG_PROCESS_PATTERN.search(_process_command_line(pid)):
        raise RuntimeError("Port 8740 belongs to another process; leaving it running.")

    while True:
        status = watchdog_status(timeout=5)
        if status is None:
            if _listener_pid() is None:
                print("Watchdog has already stopped.")
                return
            raise RuntimeError("Watchdog status is unavailable; leaving the listener running.")
        if not isinstance(status["busy"], bool):
            raise RuntimeError("Watchdog returned an invalid busy status; leaving it running.")
        if not status["busy"]:
            break
        print("Waiting for active watchdog work to finish before stopping it...")
        time.sleep(5)

    current_pid = _listener_pid()
    if current_pid is None:
        print("Watchdog has already stopped.")
        return
    if current_pid != pid or not WATCHDOG_PROCESS_PATTERN.search(_process_command_line(pid)):
        raise RuntimeError("The watchdog listener changed while stopping; leaving it running.")

    taskkill = shutil.which("taskkill.exe") or shutil.which("taskkill")
    if not taskkill:
        raise RuntimeError("taskkill is unavailable; the watchdog was not stopped.")
    result = subprocess.run([taskkill, "/PID", str(pid), "/F"], capture_output=True, text=True, check=False)
    if result.returncode:
        raise RuntimeError(f"Could not stop watchdog PID {pid}: {(result.stderr or result.stdout).strip()}")
    print(f"Watchdog stopped (PID {pid}).")


def main(argv: list[str] | None = None) -> int:
    argparse.ArgumentParser(description=__doc__).parse_args(argv)
    reexec_with_system_python()
    try:
        stop_watchdog()
    except (OSError, RuntimeError) as exc:
        print(f"Could not stop the watchdog: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
