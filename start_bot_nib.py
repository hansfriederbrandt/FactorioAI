"""Launch the hosted Factorio brain through a local Nib OpenAI-compatible server."""
# Options:
#   --specwaittime SECONDS (default 120; 0 skips spectator wait)
#   --gamespeed SPEED (default 2; valid range 0.25-8)
#   --game-minutes MINUTES / --game-length-minutes (default 60; range 1-10080)
#   --watchdog-check-minutes MINUTES / --watchdog-interval-minutes (default 0; 0 disables watchdog)
#   --model MODEL (default inkling-2-mini)
#   --overseer-model MODEL (default inkling-2-mini)
#   --nib-url URL (default http://127.0.0.1:4444/v1)
#   --store-llm-answers (write raw/parsed model answers to llm_answers.jsonl)
from __future__ import annotations

import argparse
import json
import math
import os
import subprocess
import sys
from urllib.error import HTTPError, URLError
from urllib.request import urlopen

from launcher_common import (
    check_launch_requirements,
    make_run_process,
    reexec_with_system_python,
    start_watchdog,
    wait_for_monitor,
)
from stop_watchdog import stop_watchdog

MONITOR_PORT = 8730
TASK = "freeplay-open"
CLOCK_SPEED = 2
SPECTATOR_WAIT_SECONDS = 120
DEFAULT_NIB_URL = "http://127.0.0.1:4444/v1"
DEFAULT_MODEL = "inkling-2-mini"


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


def _non_negative_int(label: str):
    def parse(value: str) -> int:
        try:
            result = int(value)
        except ValueError as exc:
            raise argparse.ArgumentTypeError(f"{label} must be an integer") from exc
        if result < 0:
            raise argparse.ArgumentTypeError(f"{label} must be non-negative")
        return result

    return parse


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--specwaittime",
        type=_non_negative_int("Spectator wait time"),
        default=SPECTATOR_WAIT_SECONDS,
        metavar="SECONDS",
        help=f"seconds to wait for a spectator before the bot plays (default: {SPECTATOR_WAIT_SECONDS}; 0 disables waiting)",
    )
    parser.add_argument(
        "--gamespeed",
        type=_bounded_float("Game speed", 0.25, 8),
        default=CLOCK_SPEED,
        metavar="SPEED",
        help=f"Factorio game speed from 0.25 to 8 (default: {CLOCK_SPEED})",
    )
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
        type=_bounded_float("Watchdog interval", 0, 1440),
        default=0,
        help="minutes between Copilot watchdog reviews (0 disables and stops the watchdog)",
    )
    parser.add_argument(
        "--model",
        default=os.environ.get("NIB_MODEL", DEFAULT_MODEL),
        help="Nib model name (default: NIB_MODEL or inkling-2-mini)",
    )
    parser.add_argument(
        "--overseer-model",
        default=None,
        help="Nib model for the overseer (default: the value of --model)",
    )
    parser.add_argument(
        "--nib-url",
        "--base-url",
        dest="nib_url",
        default=os.environ.get("NIB_BASE_URL", DEFAULT_NIB_URL),
        help="Nib OpenAI-compatible base URL (default: NIB_BASE_URL or http://127.0.0.1:4444/v1)",
    )
    parser.add_argument(
        "--ai",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="enable the AI strategist and overseer (use --no-ai for the scripted strategist)",
    )
    parser.add_argument(
        "--store-llm-answers",
        action=argparse.BooleanOptionalAction,
        default=False,
        help="store raw and parsed brain/watchdog LLM answers in llm_answers.jsonl inside the run folder",
    )
    return parser


def check_nib_server(nib_url: str) -> dict | None:
    base = nib_url.rstrip("/")
    if base.endswith("/v1"):
        base = base[:-3]
    try:
        with urlopen(base + "/health", timeout=3) as response:
            payload = json.loads(response.read().decode("utf-8"))
            return payload if isinstance(payload, dict) else None
    except (HTTPError, URLError, TimeoutError, json.JSONDecodeError, OSError):
        return None


def run_arguments(
    game_minutes: float,
    model: str = DEFAULT_MODEL,
    specwaittime: int = SPECTATOR_WAIT_SECONDS,
    gamespeed: float = CLOCK_SPEED,
    ai: bool = True,
    overseer_model: str | None = None,
    nib_url: str = DEFAULT_NIB_URL,
    store_llm_answers: bool = False,
) -> list[str]:
    command = [
        "-m", "arena.cli", "local-run",
        "--backend", "factorio",
        "--task", TASK,
        "--clock-speed", format(gamespeed, "g"),
        "--bot", "brain",
        "--watch", str(specwaittime),
        "--game-minutes", format(game_minutes, "g"),
        "--monitor", str(MONITOR_PORT),
        "--base-url", nib_url,
    ]
    if ai:
        command.extend([
            "--strategist", "openai",
            "--provider", "nib",
            "--model", model,
            "--overseer-effort", "medium",
            "--overseer-model", overseer_model or model,
        ])
    else:
        command.extend([
            "--strategist", "scripted",
            "--no-overseer",
        ])
    if store_llm_answers:
        command.append("--store-llm-answers")
    return command


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    os.environ["FACTORIOAI_STORE_LLM_ANSWERS"] = "1" if args.store_llm_answers else "0"
    reexec_with_system_python()
    executable, _ = check_launch_requirements(
        require_copilot=args.watchdog_check_minutes > 0,
        require_openai=True,
    )

    health = check_nib_server(args.nib_url)
    if health is None:
        print(
            f"Could not reach the Nib server at {args.nib_url}. "
            "Start it with python .\\start_nib.py and retry.",
            file=sys.stderr,
        )
        return 1

    print(f"Nib server: {args.nib_url}")
    print(f"Starting the Factorio server and Nib bot; waiting up to {args.specwaittime} seconds for a spectator.")
    print(f"Game speed: {args.gamespeed:g}x")
    print(f"Game length: {args.game_minutes:g} game minutes")
    if args.ai:
        overseer_model = args.overseer_model or args.model
        print(f"Brain AI: Nib model {args.model}, overseer medium")
        print(f"Overseer model: {overseer_model}")
    else:
        print("Brain AI: strategist and overseer disabled")
    if args.watchdog_check_minutes > 0:
        print(f"Copilot watchdog review interval: {args.watchdog_check_minutes:g} minutes")
    else:
        print("Watchdog disabled")
    print("Connect in Factorio 2.1.24: Multiplayer > Connect > 127.0.0.1:34300")
    print("In game, enter /cam on in chat to spectate.")

    try:
        if args.watchdog_check_minutes > 0:
            start_watchdog(executable, args.watchdog_check_minutes)
        else:
            stop_watchdog()
    except (OSError, RuntimeError) as exc:
        action = "start" if args.watchdog_check_minutes > 0 else "stop"
        print(f"Could not {action} the watchdog: {exc}", file=sys.stderr)
        return 1

    monitor_url = f"http://127.0.0.1:{MONITOR_PORT}"
    process = make_run_process(
        executable,
        run_arguments(
            args.game_minutes,
            args.model,
            args.specwaittime,
            args.gamespeed,
            args.ai,
            args.overseer_model,
            args.nib_url,
            args.store_llm_answers,
        ),
    )
    try:
        wait_for_monitor(process, monitor_url)
        exit_code = process.wait()
    except KeyboardInterrupt:
        print("\nBot interrupted.")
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
