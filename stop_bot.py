"""Stop the running freeplay brain bot without stopping the watchdog."""
from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from launcher_common import reexec_with_system_python

TASKS = ("freeplay-green", "freeplay-open")
MONITOR_URL = "http://127.0.0.1:8730"
BOT_PROCESS_PATTERN = (r"arena\.cli\s+local-run\b(?=.*--backend\s+factorio(?:\s|$))"
                       r"(?=.*--task\s+freeplay-(?:green|open)(?:\s|$))"
                       r"(?=.*--bot\s+brain(?:\s|$))")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--force", "-Force", action="store_true",
                        help="terminate the bot immediately without waiting for a saved stop")
    return parser


def _request_json(url: str, *, data: dict | None = None, headers: dict | None = None,
                  timeout: float = 5) -> dict | list:
    body = json.dumps(data).encode("utf-8") if data is not None else None
    request = Request(url, data=body, headers=headers or {}, method="POST" if body is not None else "GET")
    with urlopen(request, timeout=timeout) as response:
        return json.loads(response.read())


def _get_bot_processes() -> list[dict]:
    powershell = shutil.which("powershell.exe") or shutil.which("powershell")
    if not powershell:
        raise RuntimeError("PowerShell is required to locate the bot process on Windows.")
    query = rf"""
$pattern = '{BOT_PROCESS_PATTERN}'
$items = @(Get-CimInstance Win32_Process | Where-Object {{
    $_.Name -in @("python.exe", "uv.exe") -and $_.CommandLine -match $pattern
}} | Select-Object ProcessId, Name)
ConvertTo-Json -InputObject $items -Compress
"""
    result = subprocess.run(
        [powershell, "-NoProfile", "-NonInteractive", "-Command", query],
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode:
        raise RuntimeError((result.stderr or result.stdout).strip() or "Could not enumerate bot processes.")
    if not result.stdout.strip():
        return []
    try:
        processes = json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        raise RuntimeError("PowerShell returned invalid process data.") from exc
    if processes is None:
        return []
    return processes if isinstance(processes, list) else [processes]


def _stop_bot_processes() -> bool:
    try:
        processes = _get_bot_processes()
    except RuntimeError as exc:
        print(f"Could not locate the bot processes: {exc}", file=sys.stderr)
        return False
    if not processes:
        print("No running freeplay brain bot found.")
        return True

    taskkill = shutil.which("taskkill.exe") or shutil.which("taskkill")
    if not taskkill:
        print("taskkill is unavailable; could not stop the bot.", file=sys.stderr)
        return False
    print("Stopping the bot immediately; a current game save is not guaranteed.")
    for process in processes:
        pid = int(process["ProcessId"])
        result = subprocess.run([taskkill, "/PID", str(pid), "/F"], capture_output=True, text=True, check=False)
        if result.returncode:
            print(f"Could not stop PID {pid}: {(result.stderr or result.stdout).strip()}", file=sys.stderr)
            return False
        print(f"Stopped: {process.get('Name', 'process')}, PID {pid}")
    return True


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    reexec_with_system_python()
    if not args.force:
        try:
            runs = _request_json(f"{MONITOR_URL}/api/runs", timeout=3)
            if not isinstance(runs, list):
                raise ValueError("Monitor returned an invalid run list.")
            active_runs = [
                run for run in runs
                if run.get("task") in TASKS and run.get("status") == "active" and run.get("brain")
            ]
            if len(active_runs) == 1:
                run_id = active_runs[0]["id"]
                response = _request_json(
                    f"{MONITOR_URL}/api/runs/{run_id}/control",
                    data={"cmd": "stop"},
                    headers={"Content-Type": "application/json", "X-Arena-Monitor": "1"},
                    timeout=5,
                )
                if isinstance(response, dict) and response.get("ok"):
                    print(f"Stop requested for run {run_id}. The bot will save at its next safe point.")
                    return 0
                error = response.get("error", "unknown error") if isinstance(response, dict) else "invalid response"
                print(f"Monitor could not stop the run gracefully: {error}", file=sys.stderr)
            elif len(active_runs) > 1:
                print("Multiple active brain runs found; using targeted process termination.", file=sys.stderr)
        except (HTTPError, URLError, TimeoutError, json.JSONDecodeError, ValueError) as exc:
            print(f"Monitor unavailable; using targeted process termination. {exc}", file=sys.stderr)

    stopped = _stop_bot_processes()
    return 0 if stopped else 1


if __name__ == "__main__":
    raise SystemExit(main())
