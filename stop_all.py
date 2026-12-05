"""Stop the bot, watchdog, Nib server, and any running arena Docker containers."""
from __future__ import annotations

import sys
import shutil
import subprocess
import time
import json

import stop_bot
import stop_watchdog
import stop_nib

BOT_STOP_TIMEOUT_SECONDS = 15 * 60


def _arena_container_names() -> list[str]:
    docker = shutil.which("docker")
    if not docker:
        return []
    result = subprocess.run(
        [docker, "ps", "-a", "--filter", "label=arena",
         "--format", "{{.Names}}"],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    if result.returncode:
        print((result.stderr or result.stdout).strip() or "Docker container listing failed.",
              file=sys.stderr)
        return []
    return sorted({line.strip() for line in result.stdout.splitlines() if line.strip()})


def _remove_arena_containers(force: bool = False) -> int:
    names = _arena_container_names()
    if not names:
        return 0
    docker = shutil.which("docker")
    if not docker:
        print("Docker CLI not found; container cleanup could not run.", file=sys.stderr)
        return 1
    failed = 0
    for name in names:
        args = [docker, "rm", "-f", name] if force else [docker, "stop", "--time", "30", name]
        result = subprocess.run(
            args,
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        if result.returncode:
            print(f"Could not {'remove' if force else 'stop'} Docker container {name}: "
                  f"{(result.stderr or result.stdout).strip()[:300]}",
                  file=sys.stderr)
            failed += 1
            continue
        print(f"Docker container {'removed' if force else 'stopped gracefully'}: {name}")

    if not force:
        for name in _arena_container_names():
            result = subprocess.run(
                [docker, "rm", "-f", name],
                capture_output=True,
                text=True,
                timeout=60,
                check=False,
            )
            if result.returncode:
                print(f"Could not remove remaining Docker container {name}: "
                      f"{(result.stderr or result.stdout).strip()[:300]}",
                      file=sys.stderr)
                failed += 1
    return failed


def _monitor_processes() -> list[dict]:
    powershell = shutil.which("powershell.exe") or shutil.which("powershell")
    if not powershell:
        raise RuntimeError("PowerShell is required to locate the monitor process on Windows.")
    query = r"""
$items = @(Get-CimInstance Win32_Process | Where-Object {
    $_.Name -match '(?i)^python(?:w|[0-9.]*)?\.exe$' -and (
        $_.CommandLine -match '(?i)arena\.cli.*monitor' -or
        $_.CommandLine -match '(?i)from arena\.cli import main.*monitor'
    )
} | Select-Object ProcessId, Name)
ConvertTo-Json -InputObject $items -Compress
"""
    result = subprocess.run(
        [powershell, "-NoProfile", "-NonInteractive", "-Command", query],
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode:
        raise RuntimeError((result.stderr or result.stdout).strip() or "Could not enumerate monitor processes.")
    if not result.stdout.strip():
        return []
    try:
        processes = json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        raise RuntimeError("PowerShell returned invalid monitor process data.") from exc
    if processes is None:
        return []
    return processes if isinstance(processes, list) else [processes]


def _stop_monitor() -> int:
    try:
        processes = _monitor_processes()
    except RuntimeError as exc:
        print(f"Could not locate the monitor process: {exc}", file=sys.stderr)
        return 1
    if not processes:
        print("No running Arena monitor found.")
        return 0
    taskkill = shutil.which("taskkill.exe") or shutil.which("taskkill")
    if not taskkill:
        print("taskkill is unavailable; the monitor was not stopped.", file=sys.stderr)
        return 1
    failed = 0
    for process in processes:
        pid = int(process["ProcessId"])
        result = subprocess.run([taskkill, "/PID", str(pid), "/F"], capture_output=True, text=True, check=False)
        if result.returncode:
            print(f"Could not stop monitor PID {pid}: {(result.stderr or result.stdout).strip()}", file=sys.stderr)
            failed += 1
            continue
        print(f"Arena monitor stopped (PID {pid}).")
    return failed


def main(argv: list[str] | None = None) -> int:
    parser = stop_bot.build_parser()
    parser.description = __doc__
    args = parser.parse_args(argv)

    try:
        bot_result = stop_bot.main(["--force"] if args.force else [])
    except (OSError, RuntimeError) as exc:
        print(f"Could not stop the bot: {exc}", file=sys.stderr)
        bot_result = 1
    watchdog_result = stop_watchdog.main(["--force"] if args.force else [])
    try:
        nib_result = stop_nib.main(["--force"] if args.force else [])
    except (OSError, RuntimeError) as exc:
        print(f"Could not stop the Nib server: {exc}", file=sys.stderr)
        nib_result = 1
    monitor_result = _stop_monitor()

    if bot_result == 0:
        deadline = time.monotonic() + BOT_STOP_TIMEOUT_SECONDS
        try:
            while stop_bot._get_bot_processes():
                if time.monotonic() >= deadline:
                    print("Bot is still running after 15 minutes; check its status.", file=sys.stderr)
                    bot_result = 1
                    break
                print("Waiting for the bot to stop...")
                time.sleep(5)
        except (OSError, RuntimeError) as exc:
            print(f"Could not verify that the bot stopped: {exc}", file=sys.stderr)
            bot_result = 1

    container_result = _remove_arena_containers(force=args.force)
    return 1 if bot_result or watchdog_result or nib_result or monitor_result or container_result else 0


if __name__ == "__main__":
    raise SystemExit(main())
