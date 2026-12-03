"""Stop the bot, watchdog, Nib server, and any running arena Docker containers."""
from __future__ import annotations

import sys
import shutil
import subprocess
import time

import stop_bot
import stop_watchdog
import stop_nib
from launcher_common import reexec_with_system_python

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


def main(argv: list[str] | None = None) -> int:
    parser = stop_bot.build_parser()
    parser.description = __doc__
    args = parser.parse_args(argv)
    reexec_with_system_python()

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
    return 1 if bot_result or watchdog_result or nib_result or container_result else 0


if __name__ == "__main__":
    raise SystemExit(main())
