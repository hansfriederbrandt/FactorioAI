"""Load KEY=value lines from the project's .env into the environment (existing variables win)."""

from __future__ import annotations

import os
from pathlib import Path

ENV_FILE = Path(__file__).resolve().parent.parent / ".env"


PARENT_ENV_FILE = ENV_FILE.parent.parent / ".env"   # the workspace's .env one level up (the Claude key lives there)
ALIASES = {"CLAUDE_API_KEY": "ANTHROPIC_API_KEY"}   # the name the Anthropic SDK reads


def load_env(path: Path = ENV_FILE) -> None:
    """The project's .env, then the workspace's one level up (existing variables win, so the project's own come
    first); CLAUDE_API_KEY also serves as ANTHROPIC_API_KEY."""
    _load(path)
    if path == ENV_FILE:
        _load(PARENT_ENV_FILE)
    for src, dst in ALIASES.items():
        if os.environ.get(src) and not os.environ.get(dst):
            os.environ[dst] = os.environ[src]


def _load(path: Path) -> None:
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key, value = key.strip().removeprefix("export ").strip(), value.strip().strip("\"'")
        if key and value and key not in os.environ:
            os.environ[key] = value
