"""Shared Windows launch helpers for the repository's top-level scripts."""
from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parent
FACTORIO_IMAGE = "factoriotools/factorio:2.1.24"
WATCHDOG_URL = "http://127.0.0.1:8740"
MONITOR_URL = "http://127.0.0.1:8730"
MONITOR_PORT = 8730
WATCHDOG_TOKEN = ROOT / "secrets" / "phone_token"
WATCH_DIR = ROOT / "runs" / "watch"
WATCHDOG_LAUNCH_LOCK_TIMEOUT_SECONDS = 10


def fail(message: str) -> None:
    print(message, file=sys.stderr)
    raise SystemExit(1)


def find_system_python(required_modules: tuple[str, ...] = ()) -> str:
    candidates: list[list[str]] = []

    for name in ("python", "python3", "python.exe", "python3.exe"):
        found = shutil.which(name)
        if found:
            candidates.append([str(Path(found).resolve())])

    if sys.platform == "win32":
        py_launcher = shutil.which("py")
        if py_launcher:
            candidates.append([str(Path(py_launcher).resolve()), "-3"])

    unique: list[list[str]] = []
    seen: set[tuple[str, ...]] = set()
    for candidate in candidates:
        key = tuple(candidate)
        if key not in seen:
            seen.add(key)
            unique.append(candidate)

    probe = "; ".join(f"import {module}" for module in required_modules)
    for candidate in unique:
        executable = candidate[0]
        if ".venv" in Path(executable).parts or "venv" in Path(executable).parts:
            continue
        try:
            result = subprocess.run(
                [*candidate, "-c", probe] if probe else [*candidate, "-c", "import sys"],
                cwd=ROOT,
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired):
            continue
        if result.returncode == 0:
            return str(Path(executable).resolve())

    requirements = f" ({', '.join(required_modules)})" if required_modules else ""
    raise RuntimeError(f"Could not find a usable system Python{requirements}.")


def require_python_dependencies(executable: str, require_copilot: bool = True, require_openai: bool = False) -> None:
    imports = "import fastapi, yaml, httpx" \
        + (", copilot" if require_copilot else "") \
        + (", openai" if require_openai else "")
    result = subprocess.run(
        [executable, "-c", imports],
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode:
        if require_copilot:
            extra = '.[copilot]'
        elif require_openai:
            extra = '.[openai]'
        else:
            extra = '.'
        fail(f'Python dependencies are missing. Install them with: python -m pip install --user -e "{extra}"')


def _copilot_auth_check(executable: str) -> None:
    code = """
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
            print("FACTORIOAI_COPILOT_AUTH_FAILED:" + (status.status_message or "Not signed in"))
            return 1
        print("FACTORIOAI_COPILOT_AUTH_OK:" + (status.login or "signed in"))
        return 0
    finally:
        await client.stop()

raise SystemExit(asyncio.run(main()))
"""
    result = subprocess.run(
        [executable, "-c", code],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    success = next(
        (line.removeprefix("FACTORIOAI_COPILOT_AUTH_OK:") for line in result.stdout.splitlines()
         if line.startswith("FACTORIOAI_COPILOT_AUTH_OK:")),
        None,
    )
    if result.returncode or not success:
        details = "\n".join(part for part in (result.stdout, result.stderr) if part).strip()
        fail("Could not confirm Copilot authentication. Run 'copilot login' and retry.\n" + details)
    print(f"Copilot authentication confirmed: {success}")


def _run_docker(docker: str, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run([docker, *args], cwd=ROOT, capture_output=True, text=True, check=False)


def check_launch_requirements(
    atlas: bool = False,
    require_copilot: bool = True,
    require_openai: bool = False,
) -> tuple[str, str]:
    issues: list[str] = []
    docker = shutil.which("docker")
    if not docker:
        issues.append("Docker CLI not found. Start Docker Desktop and open a new terminal.")
    if require_copilot and not shutil.which("copilot"):
        issues.append("GitHub Copilot CLI not found. Install it, sign in with 'copilot', and retry.")

    whitelist_path = ROOT / "docker" / "config" / "server-whitelist.json"
    if not whitelist_path.is_file():
        fail(f"Whitelist file is missing: {whitelist_path}")
    try:
        whitelist = json.loads(whitelist_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        fail(f"Whitelist is not valid JSON: {whitelist_path} ({exc})")
    if not isinstance(whitelist, (list, dict)) or not whitelist:
        fail("The server whitelist is empty. Add your Factorio player name to docker/config/server-whitelist.json.")
    entries = list(whitelist) if isinstance(whitelist, list) else list(whitelist.values())
    print("Whitelist: " + ", ".join(str(entry) for entry in entries))

    if docker:
        print("Checking that the Docker Engine is running...")
        result = _run_docker(docker, "info", "--format", "{{.ServerVersion}}")
        if result.returncode:
            details = (result.stdout + result.stderr).strip()
            issues.append("Docker Engine is unavailable. Start Docker Desktop and wait for it to be ready.\n" + details)
        else:
            print(f"Docker Engine: {result.stdout.strip()}")

    if atlas and not (ROOT / "bots" / "atlas" / "bot.py").is_file():
        issues.append("The Atlas submodule is not initialized. Run 'git submodule update --init --recursive'.")

    if issues:
        fail("Please resolve these prerequisites first:\n - " + "\n - ".join(issues))

    executable = str(Path(sys.executable).resolve())
    print(f"Python: {executable}")
    print("Checking Python dependencies...")
    require_python_dependencies(
        executable,
        require_copilot=require_copilot,
        require_openai=require_openai,
    )

    print("Checking the Factorio image...")
    inspected = _run_docker(docker, "image", "inspect", FACTORIO_IMAGE, "--format", "{{.Id}}")
    if inspected.returncode:
        print(f"Image is missing; downloading {FACTORIO_IMAGE}...")
        pulled = _run_docker(docker, "pull", FACTORIO_IMAGE)
        if pulled.returncode:
            fail("Could not download the Factorio Docker image.\n" + (pulled.stdout + pulled.stderr).strip())

    if require_copilot:
        print("Checking GitHub Copilot authentication...")
        _copilot_auth_check(executable)
    return executable, docker


def watchdog_status(timeout: float = 1.0, port: int = 8740) -> dict | None:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=timeout):
            pass
    except OSError:
        return None

    try:
        token = WATCHDOG_TOKEN.read_text(encoding="utf-8").strip()
    except OSError as exc:
        raise RuntimeError(f"Port {port} is occupied but the watchdog token is unavailable: {exc}") from exc
    if not token:
        raise RuntimeError(f"Port {port} is occupied but the watchdog token is empty.")

    request = Request(f"http://127.0.0.1:{port}/api/status", headers={"Authorization": f"Bearer {token}"})
    try:
        with urlopen(request, timeout=timeout) as response:
            status = json.loads(response.read())
    except (HTTPError, URLError, TimeoutError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"Port {port} is occupied but the watchdog API did not respond: {exc}") from exc
    if not isinstance(status, dict) or not {"busy", "playing", "model"}.issubset(status):
        raise RuntimeError(f"Port {port} is occupied by a service that is not the watchdog API.")
    return status


def ensure_monitor(executable: str) -> None:
    try:
        with socket.create_connection(("127.0.0.1", MONITOR_PORT), timeout=1):
            pass
    except OSError:
        pass
    else:
        try:
            with urlopen(f"{MONITOR_URL}/api/runs", timeout=2) as response:
                if response.status == 200:
                    return
                raise RuntimeError(f"Port {MONITOR_PORT} returned HTTP {response.status} instead of monitor data.")
        except HTTPError as exc:
            raise RuntimeError(f"Port {MONITOR_PORT} is occupied but the monitor API did not respond: HTTP {exc.code}") from exc
        except (URLError, TimeoutError, json.JSONDecodeError) as exc:
            raise RuntimeError(f"Port {MONITOR_PORT} is occupied but the monitor API did not respond.") from exc

    try:
        executable = find_system_python(("fastapi", "yaml", "httpx"))
    except RuntimeError as exc:
        raise RuntimeError(str(exc)) from exc
    WATCH_DIR.mkdir(parents=True, exist_ok=True)
    args = [executable, "-c", "import sys; from arena.cli import main; main(['monitor'])"]
    creationflags = getattr(subprocess, "DETACHED_PROCESS", 0)
    with (WATCH_DIR / "monitor.out").open("a", encoding="utf-8") as stdout, \
            (WATCH_DIR / "monitor.err").open("a", encoding="utf-8") as stderr:
        process = subprocess.Popen(
            args,
            cwd=ROOT,
            stdin=subprocess.DEVNULL,
            stdout=stdout,
            stderr=stderr,
            creationflags=creationflags,
        )

    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError(f"Monitor exited with code {process.returncode}. See {WATCH_DIR / 'monitor.err'}.")
        try:
            with socket.create_connection(("127.0.0.1", MONITOR_PORT), timeout=0.5):
                pass
            with urlopen(f"{MONITOR_URL}/api/runs", timeout=1) as response:
                if response.status == 200:
                    print(f"Monitor started: {MONITOR_URL}")
                    return
        except (OSError, URLError, TimeoutError, HTTPError):
            pass
        time.sleep(0.25)

    if process.poll() is None:
        process.terminate()
        process.wait(timeout=5)
    raise RuntimeError(f"Monitor did not start listening on port {MONITOR_PORT}. See {WATCH_DIR / 'monitor.err'}.")


def _reuse_watchdog(interval_minutes: float) -> None:
    try:
        token = WATCHDOG_TOKEN.read_text(encoding="utf-8").strip()
        request = Request(
            WATCHDOG_URL + "/api/schedule",
            data=json.dumps({"interval_minutes": interval_minutes}).encode("utf-8"),
            headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
            method="POST",
        )
        with urlopen(request, timeout=5) as response:
            result = json.loads(response.read())
    except HTTPError as exc:
        if exc.code == 404:
            raise RuntimeError("The running watchdog cannot update its schedule. Stop and restart it once "
                               "to use the updated watchdog.") from exc
        raise RuntimeError(f"Could not reset the watchdog schedule: HTTP {exc.code}") from exc
    except (OSError, URLError, TimeoutError, ValueError) as exc:
        raise RuntimeError(f"Could not reset the watchdog schedule: {exc}") from exc
    if not isinstance(result, dict) or result.get("ok") is not True \
            or result.get("interval_minutes") != interval_minutes:
        raise RuntimeError("Watchdog returned an invalid schedule response.")
    print(f"Watchdog reused; review interval reset to {interval_minutes:g} minutes: {WATCHDOG_URL}")


def start_watchdog(executable: str, interval_minutes: float) -> None:
    try:
        existing = watchdog_status()
    except RuntimeError as exc:
        fail(str(exc))
    if existing is not None:
        _reuse_watchdog(interval_minutes)
        ensure_monitor(executable)
        return

    WATCH_DIR.mkdir(parents=True, exist_ok=True)
    lock = WATCH_DIR / "watchdog.launch.lock"
    lock_created = False
    deadline = time.monotonic() + WATCHDOG_LAUNCH_LOCK_TIMEOUT_SECONDS
    while True:
        try:
            lock_fd = os.open(str(lock), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            lock_created = True
            os.write(lock_fd, str(os.getpid()).encode("ascii"))
            os.close(lock_fd)
            break
        except FileExistsError:
            try:
                if time.time() - lock.stat().st_mtime > 30:
                    lock.unlink(missing_ok=True)
                    continue
            except FileNotFoundError:
                continue
            if time.monotonic() >= deadline:
                try:
                    existing = watchdog_status(timeout=0.5)
                except RuntimeError:
                    existing = None
                if existing is not None:
                    _reuse_watchdog(interval_minutes)
                    return
                fail("Another watchdog launch is already in progress.")
            time.sleep(0.1)

    try:
        try:
            existing = watchdog_status(timeout=0.5)
        except RuntimeError:
            existing = None
        if existing is not None:
            _reuse_watchdog(interval_minutes)
            return

        try:
            executable = find_system_python(("fastapi", "yaml", "httpx", "copilot", "pytest"))
        except RuntimeError as exc:
            fail(str(exc))
        args = [executable, str(ROOT / "stream" / "watchdog.py"), "--interval", str(interval_minutes)]
        creationflags = getattr(subprocess, "DETACHED_PROCESS", 0)
        with (WATCH_DIR / "watchdog.out").open("a", encoding="utf-8") as stdout, \
                (WATCH_DIR / "watchdog.err").open("a", encoding="utf-8") as stderr:
            process = subprocess.Popen(
                args,
                cwd=ROOT,
                stdin=subprocess.DEVNULL,
                stdout=stdout,
                stderr=stderr,
                creationflags=creationflags,
            )

        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            if process.poll() is not None:
                fail(f"Watchdog exited with code {process.returncode}. See {WATCH_DIR / 'watchdog.err'}.")
            try:
                if watchdog_status(timeout=0.5) is not None:
                    ensure_monitor(executable)
                    print(f"Watchdog started (reviews every {interval_minutes} minutes): {WATCHDOG_URL}")
                    return
            except RuntimeError:
                pass
            time.sleep(0.25)

        if process.poll() is None:
            process.terminate()
            process.wait(timeout=5)
        fail(f"Watchdog did not start listening on port 8740. See {WATCH_DIR / 'watchdog.err'}.")
    finally:
        if lock_created:
            try:
                lock.unlink(missing_ok=True)
            except OSError:
                pass


def make_run_process(executable: str, arguments: list[str]) -> subprocess.Popen:
    return subprocess.Popen([executable, *arguments], cwd=ROOT)


def wait_for_monitor(process: subprocess.Popen, url: str) -> bool:
    import webbrowser

    deadline = time.monotonic() + 5 * 60
    while process.poll() is None and time.monotonic() < deadline:
        try:
            with urlopen(f"{url.rstrip('/')}/api/overlay/latest", timeout=2) as response:
                if response.status == 200:
                    run = json.loads(response.read())
                    live = run.get("live") or {}
                    run_id = run.get("id")
                    if (run_id and live.get("status") == "playing"
                            and not run.get("stale") and not run.get("finished")):
                        monitor_url = f"{url.rstrip('/')}#{run_id}"
                        webbrowser.open(monitor_url)
                        print(f"Monitor opened in browser: {monitor_url}")
                        return True
        except (HTTPError, URLError, TimeoutError, OSError):
            pass
        time.sleep(2)
    if process.poll() is None:
        print(f"No active game was detected yet. Open the monitor when the run starts: {url}")
    return False
