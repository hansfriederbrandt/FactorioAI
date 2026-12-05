"""Stop the running freeplay brain bot without stopping the watchdog."""
from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import time
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

TASKS = ("freeplay-green", "freeplay-open")
MONITOR_URL = "http://127.0.0.1:8730"
STOP_REQUEST_TIMEOUT_SECONDS = 30
ROOT = Path(__file__).resolve().parent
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


def _select_live_run(runs: list) -> dict | None:
    try:
        overlay = _request_json(f"{MONITOR_URL}/api/overlay/latest", timeout=3)
        if isinstance(overlay, dict):
            live = overlay.get("live") or {}
            if (overlay.get("id")
                    and live.get("status") in ("playing", "starting")
                    and not overlay.get("stale")
                    and not overlay.get("finished")):
                run_id = overlay["id"]
                return next(
                    (run for run in runs
                     if run.get("id") == run_id
                     and run.get("task") in TASKS
                     and run.get("status") == "active"
                     and run.get("brain")),
                    None,
                )
    except (HTTPError, URLError, TimeoutError, json.JSONDecodeError, ValueError):
        pass

    active_runs = [
        run for run in runs
        if run.get("task") in TASKS and run.get("status") == "active" and run.get("brain")
    ]
    if len(active_runs) == 1:
        return active_runs[0]

    live_runs = []
    for run in active_runs:
        run_id = run.get("id")
        if not run_id:
            continue
        try:
            detail = _request_json(f"{MONITOR_URL}/api/runs/{run_id}", timeout=3)
        except (HTTPError, URLError, TimeoutError, json.JSONDecodeError, ValueError):
            continue
        if not isinstance(detail, dict) or detail.get("result"):
            continue
        live = detail.get("live") or {}
        if live.get("status") in ("playing", "starting") and not live.get("stale"):
            live_runs.append(run)
    if len(live_runs) == 1:
        return live_runs[0]
    return None


def _wait_for_bot_processes(timeout: float = STOP_REQUEST_TIMEOUT_SECONDS) -> bool:
    deadline = time.monotonic() + timeout
    while True:
        try:
            if not _get_bot_processes():
                return True
        except RuntimeError as exc:
            print(f"Could not verify that the bot stopped: {exc}", file=sys.stderr)
            return False
        if time.monotonic() >= deadline:
            return False
        time.sleep(1)


def _arena_freeplay_container_names() -> list[str]:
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
    return sorted({
        name.strip() for name in result.stdout.splitlines()
        if name.strip().startswith("freeplay-slot")
    })


def _run_container_name(run_id: str) -> str | None:
    if not run_id:
        return None
    try:
        meta_paths = ROOT.glob(f"runs/**/{run_id}/meta.json")
        for meta_path in meta_paths:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            container = (meta.get("backend") or {}).get("container")
            if isinstance(container, str) and container:
                return container
    except (OSError, json.JSONDecodeError, AttributeError):
        pass
    return None


def _remove_freeplay_containers(run_id: str | None = None) -> int:
    names = _arena_freeplay_container_names()
    docker = shutil.which("docker")
    if not names:
        return 0
    if not docker:
        print("Docker CLI not found; stale freeplay container cleanup could not run.", file=sys.stderr)
        return 1
    if run_id:
        target = _run_container_name(run_id)
        names = [target] if target in names else []
        if not names:
            return 0
    failed = 0
    for name in names:
        result = subprocess.run(
            [docker, "rm", "-f", name],
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        if result.returncode:
            print(f"Could not remove stale freeplay container {name}: "
                  f"{(result.stderr or result.stdout).strip()[:300]}",
                  file=sys.stderr)
            failed += 1
            continue
        print(f"Removed freeplay container: {name}")
    return failed


def _stop_bot_processes(run_id: str | None = None) -> bool:
    try:
        processes = _get_bot_processes()
    except RuntimeError as exc:
        print(f"Could not locate the bot processes: {exc}", file=sys.stderr)
        return False
    if not processes:
        print("No running freeplay brain bot found.")
        return _remove_freeplay_containers(run_id) == 0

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
    return _remove_freeplay_containers(run_id) == 0


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if not args.force:
        try:
            runs = _request_json(f"{MONITOR_URL}/api/runs", timeout=3)
            if not isinstance(runs, list):
                raise ValueError("Monitor returned an invalid run list.")
            live_run = _select_live_run(runs)
            if live_run:
                run_id = live_run["id"]
                response = _request_json(
                    f"{MONITOR_URL}/api/runs/{run_id}/control",
                    data={"cmd": "stop"},
                    headers={"Content-Type": "application/json", "X-Arena-Monitor": "1"},
                    timeout=5,
                )
                if isinstance(response, dict) and response.get("ok"):
                    print(f"Stop requested for run {run_id}. The bot will save at its next safe point.")
                    if _wait_for_bot_processes():
                        cleanup_result = _remove_freeplay_containers(run_id)
                        return 0 if cleanup_result == 0 else 1
                    print("The bot did not stop within the grace period; terminating it and cleaning containers.",
                          file=sys.stderr)
                    stopped = _stop_bot_processes(run_id)
                    return 0 if stopped else 1
                error = response.get("error", "unknown error") if isinstance(response, dict) else "invalid response"
                print(f"Monitor could not stop the run gracefully: {error}", file=sys.stderr)
            else:
                print("No unique live brain run found; using targeted process termination.", file=sys.stderr)
        except (HTTPError, URLError, TimeoutError, json.JSONDecodeError, ValueError) as exc:
            print(f"Monitor unavailable; using targeted process termination. {exc}", file=sys.stderr)

    stopped = _stop_bot_processes()
    return 0 if stopped else 1


if __name__ == "__main__":
    raise SystemExit(main())
