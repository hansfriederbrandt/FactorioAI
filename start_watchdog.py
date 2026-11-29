"""Start the Factorio watchdog separately from the bot."""
from __future__ import annotations

import argparse
import math

from launcher_common import reexec_with_system_python, require_python_dependencies, start_watchdog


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
        "--watchdog-check-minutes",
        "--interval",
        dest="watchdog_check_minutes",
        type=_bounded_float("Watchdog interval", 1, 1440),
        default=20,
        help="minutes between watchdog reviews (20)",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    executable = reexec_with_system_python()
    require_python_dependencies(executable)
    start_watchdog(executable, args.watchdog_check_minutes)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
