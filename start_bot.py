"""Launch the hosted Factorio brain bot and its persistent watchdog."""
from __future__ import annotations

import argparse
import math
import subprocess
import sys

from launcher_common import (
    check_launch_requirements,
    make_run_process,
    reexec_with_system_python,
    start_watchdog,
    wait_for_monitor,
)

MONITOR_PORT = 8730
TASK = "freeplay-open"
CLOCK_SPEED = 2
SPECTATOR_WAIT_SECONDS = 120
DEFAULT_MODEL = "mai-code-2-flash"


def _bounded_float(label: str, minimum: float, maximum: float):
    def parse(value: str) -> float:
        try:
            result = float(value)
        except ValueError as exc:
            raise argparse.ArgumentTypeError(f"{label} must be a number") from exc
        if not math.isfinite(result) or not minimum <= result <= maximum:
            raise argparse.ArgumentTypeError(f"{label} must be between {minimum:g} and {maximum:g}")
        return result

    return parse


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--game-minutes",
        "--game-length-minutes",
        dest="game_minutes",
        type=_bounded_float("Game minutes", 1, 10080),
        default=60,
    )
    parser.add_argument(
        "--watchdog-check-minutes",
        "--watchdog-interval-minutes",
        dest="watchdog_check_minutes",
        type=_bounded_float("Watchdog interval", 1, 1440),
        default=20,
    )
    parser.add_argument(
        "--model",
        default=DEFAULT_MODEL,
        help=f"Copilot model for the brain (default: {DEFAULT_MODEL})",
    )
    return parser


def run_arguments(game_minutes: float, model: str = DEFAULT_MODEL) -> list[str]:
    return [
        "-m", "arena.cli", "local-run",
        "--backend", "factorio",
        "--task", TASK,
        "--clock-speed", str(CLOCK_SPEED),
        "--bot", "brain",
        "--strategist", "openai",
        "--provider", "copilot",
        "--model", model,
        "--overseer-effort", "none",
        "--watch", str(SPECTATOR_WAIT_SECONDS),
        "--game-minutes", format(game_minutes, "g"),
        "--monitor", str(MONITOR_PORT),
    ]


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    reexec_with_system_python()
    executable, _ = check_launch_requirements()
    print(f"Starting the Factorio server and bot; waiting up to {SPECTATOR_WAIT_SECONDS} seconds for a spectator.")
    print(f"Game speed: {CLOCK_SPEED}x")
    print(f"Game length: {args.game_minutes:g} game minutes")
    print(f"Brain model: {args.model}")
    print(f"Watchdog review interval: {args.watchdog_check_minutes} minutes")
    print("Connect in Factorio 2.1.24: Multiplayer > Connect > 127.0.0.1:34300")
    print("In game, enter /cam on in chat to spectate.")

    try:
        start_watchdog(executable, args.watchdog_check_minutes)
    except (OSError, RuntimeError) as exc:
        print(f"Could not start the watchdog: {exc}", file=sys.stderr)
        return 1

    monitor_url = f"http://127.0.0.1:{MONITOR_PORT}"
    process = make_run_process(executable, run_arguments(args.game_minutes, args.model))
    try:
        wait_for_monitor(process, monitor_url)
        exit_code = process.wait()
    except KeyboardInterrupt:
        print("\nBot interrupted. The detached watchdog will keep running.")
        try:
            exit_code = process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.terminate()
            exit_code = process.wait()
        return 130
    if exit_code:
        print(f"The bot process exited with code {exit_code}.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
