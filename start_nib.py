"""Start the Nib server in WSL using its existing launcher."""

import subprocess
import sys


def main() -> int:
    try:
        return subprocess.run(
            ["wsl.exe", "-d", "Ubuntu-24.04", "--", "/home/bregor/nib/start-server.sh"],
            check=False,
        ).returncode
    except FileNotFoundError:
        print("Could not find wsl.exe. Run this script on Windows with WSL installed.", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    sys.exit(main())
