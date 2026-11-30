import os
import subprocess
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parent
TESTS = ROOT / "tests"
LOG = TESTS / "test_all.log"


def main() -> int:
    env = os.environ.copy()
    env.pop("ARENA_FACTORIO", None)
    command = [
        sys.executable,
        "-m",
        "pytest",
        "-v",
        "-s",
        "-m",
        "not factorio",
        str(TESTS),
        *sys.argv[1:],
    ]

    with LOG.open("wb") as log:
        header = f"Running non-Factorio tests: {' '.join(command)}\n\n".encode()
        log.write(header)
        sys.stdout.buffer.write(header)
        sys.stdout.buffer.flush()

        process = subprocess.Popen(
            command,
            cwd=ROOT,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            bufsize=0,
        )
        if process.stdout is None:
            raise RuntimeError("pytest output pipe was not created")
        for chunk in iter(lambda: process.stdout.read(4096), b""):
            log.write(chunk)
            log.flush()
            sys.stdout.buffer.write(chunk)
            sys.stdout.buffer.flush()
        exit_code = process.wait()

        footer = f"\nPytest exited with code {exit_code}.\n".encode()
        log.write(footer)
        sys.stdout.buffer.write(footer)
        sys.stdout.buffer.flush()

    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
