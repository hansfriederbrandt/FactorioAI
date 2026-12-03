"""Stop the local Nib server running in WSL."""
from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
import time
from urllib.error import HTTPError, URLError
from urllib.request import urlopen

from launcher_common import reexec_with_system_python

NIB_DISTRIBUTION = "Ubuntu-24.04"
NIB_HEALTH_URL = "http://127.0.0.1:4444/health"


def nib_running(timeout: float = 1.0) -> bool:
    try:
        with urlopen(NIB_HEALTH_URL, timeout=timeout) as response:
            return response.status == 200
    except (HTTPError, URLError, TimeoutError, OSError):
        return False


def stop_nib(force: bool = False) -> None:
    wsl = shutil.which("wsl.exe") or shutil.which("wsl")
    if not wsl:
        if nib_running():
            raise RuntimeError("WSL is unavailable but the Nib health endpoint is still responding.")
        print("No running Nib server found.")
        return
    if not nib_running():
        print("No running Nib server found.")
        return

    signal = "-KILL" if force else "-TERM"
    command = "pkill " + signal + " -f '[b]uild/nib serve' 2>/dev/null || true"
    result = subprocess.run(
        [wsl, "-d", NIB_DISTRIBUTION, "--", "bash", "-lc", command],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    if result.returncode:
        raise RuntimeError((result.stderr or result.stdout).strip() or "Could not stop the Nib server.")

    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        if not nib_running(timeout=0.5):
            print("Nib server stopped.")
            return
        time.sleep(0.25)
    raise RuntimeError("Nib server is still responding after the stop request.")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--force",
        "-Force",
        action="store_true",
        help="terminate the Nib server immediately",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    reexec_with_system_python()
    try:
        stop_nib(force=args.force)
    except (OSError, RuntimeError, subprocess.TimeoutExpired) as exc:
        print(f"Could not stop the Nib server: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
