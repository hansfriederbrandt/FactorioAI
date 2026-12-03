"""Optional storage for raw and parsed LLM answers, kept inside one run folder."""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from typing import Any


_LOCK = threading.Lock()


def answer_log_path(run_dir: str | Path | None) -> Path | None:
    if run_dir is None:
        return None
    return Path(run_dir) / "llm_answers.jsonl"


def log_answer(
    run_dir: str | Path | None,
    role: str,
    model: str,
    answer: str | dict | list | None,
    *,
    parsed: Any = None,
    usage: Any = None,
    latency_s: float | None = None,
    extra: dict | None = None,
) -> None:
    """Append one model answer atomically to the run's JSONL log."""
    path = answer_log_path(run_dir)
    if path is None:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    row: dict[str, Any] = {
        "t": round(time.time(), 3),
        "role": role,
        "model": model,
        "answer": answer,
    }
    if parsed is not None:
        row["parsed"] = parsed
    if usage is not None:
        row["usage"] = usage
    if latency_s is not None:
        row["latency_s"] = round(float(latency_s), 3)
    if extra:
        row.update(extra)
    with _LOCK:
        with path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(row, default=str) + "\n")
