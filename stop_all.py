"""Stop the bot and the watchdog."""
from __future__ import annotations

import sys
import time

import stop_bot
import stop_watchdog
from launcher_common import reexec_with_system_python

BOT_STOP_TIMEOUT_SECONDS = 15 * 60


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

    if bot_result == 0:
        deadline = time.monotonic() + BOT_STOP_TIMEOUT_SECONDS
        try:
            while stop_bot._get_bot_processes():
                if time.monotonic() >= deadline:
                    print("Bot is still running after 15 minutes; check its status.", file=sys.stderr)
                    return 1
                print("Waiting for the bot to stop...")
                time.sleep(5)
        except (OSError, RuntimeError) as exc:
            print(f"Could not verify that the bot stopped: {exc}", file=sys.stderr)
            return 1
    return 1 if bot_result or watchdog_result else 0


if __name__ == "__main__":
    raise SystemExit(main())
