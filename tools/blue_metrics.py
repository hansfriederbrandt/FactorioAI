"""How far a run got with blue science, measured from its own logs.

    python tools/blue_metrics.py runs/local/<run> [<run> ...]      (no args: every run in runs/local)

For each run it reads actions.jsonl (the game's own `stats` answers: per-item made / hand_made totals and milestone
ticks) and bot_events.jsonl (teardowns, refusals, drops, resumes), and prints:

- blue_tech_min     minute chemical science was researched
- first_blue_min    minute of the first chemical science pack a machine made (made - hand_made rises)
- blue_30/60/120    machine-made blue packs per minute over the 30/60/120 minutes after first_blue_min
- rg_dead_min       minutes red or green science made nothing by machine (gaps over 10 minutes, after green-auto)
- teardowns         rework/force removals of working blocks seen in events
- refusals, drops   goals refused by guards / dropped from a plan
- replayed_min      game minutes played twice because of a resume from an older save
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BLUE, RED, GREEN = "chemical-science-pack", "automation-science-pack", "logistic-science-pack"
TICKS_PER_MIN = 3600.0
DEAD_GAP_MIN = 10.0


def samples(run: Path) -> tuple[list[tuple[float, dict]], dict]:
    """(minute, {item: machine-made total}) per stats answer, plus milestone minutes."""
    out: list[tuple[float, dict]] = []
    miles: dict[str, float] = {}
    path = run / "actions.jsonl"
    if not path.exists():
        return out, miles
    with path.open(encoding="utf-8", errors="replace") as fh:
        for line in fh:
            if '"type":"stats"' not in line[:300]:
                continue
            try:
                d = json.loads(line).get("data") or {}
            except ValueError:
                continue
            tick = d.get("tick")
            if tick is None:
                continue
            made = {k: (v.get("made") or 0) - (v.get("hand_made") or 0)
                    for k, v in (d.get("items") or {}).items() if isinstance(v, dict)}
            out.append((tick / TICKS_PER_MIN, made))
            for mid, t in (d.get("milestones") or {}).items():
                if isinstance(t, (int, float)):
                    miles.setdefault(mid, t / TICKS_PER_MIN)
    out.sort(key=lambda s: s[0])
    return out, miles


def _at(series: list[tuple[float, dict]], item: str, minute: float) -> float:
    best = 0.0
    for m, made in series:
        if m > minute:
            break
        best = made.get(item, best)
    return best


def first_rise(series, item: str) -> float | None:
    base = None
    for m, made in series:
        n = made.get(item, 0)
        if base is None:
            base = n
        elif n > base:
            return m
    return None


def dead_minutes(series, item: str, since: float | None) -> float:
    """Minutes in gaps over DEAD_GAP_MIN where the machine-made count did not rise."""
    if since is None:
        return 0.0
    dead, last_rise, last_n = 0.0, None, None
    for m, made in series:
        if m < since:
            continue
        n = made.get(item, 0)
        if last_n is None or n > last_n:
            if last_rise is not None and m - last_rise > DEAD_GAP_MIN:
                dead += m - last_rise
            last_rise, last_n = m, n
    if last_rise is not None and series and series[-1][0] - last_rise > DEAD_GAP_MIN:
        dead += series[-1][0] - last_rise
    return dead


def events(run: Path) -> dict:
    out = {"teardowns": 0, "refusals": 0, "drops": 0, "replayed_min": 0.0, "end_min": 0.0}
    path = run / "bot_events.jsonl"
    if not path.exists():
        return out
    top = 0.0
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            e = json.loads(line)
        except ValueError:
            continue
        kind, minute = e.get("kind"), float(e.get("minute") or 0.0)
        text = json.dumps(e)
        if kind == "resume" and minute < top:
            out["replayed_min"] += top - minute
        top = max(top, minute)
        if kind == "dropped":
            out["drops"] += 1
        if "refused" in text or "not ordered" in text:
            out["refusals"] += text.count("refused") + text.count("not ordered")
    out["end_min"] = top
    torn: set[str] = set()                       # "[zones] segment 2 takes over ...; reworked a, b" in the text logs
    for log in run.glob("*.log"):
        for line in log.read_text(encoding="utf-8", errors="replace").splitlines():
            if "takes over from segment" in line and "reworked " in line:
                keys = line.split("reworked ", 1)[1].split(", ")
                torn.update(f"{line.split('segment ', 1)[1][:2]}{k.strip()}" for k in keys if k.strip() != "nothing")
    out["teardowns"] = len(torn)
    return out


def measure(run: Path) -> dict:
    series, miles = samples(run)
    first = first_rise(series, BLUE)
    row = {"run": run.name, "blue_tech_min": miles.get("blue-tech"), "first_blue_min": first}
    for span in (30, 60, 120):
        if first is None or not series or series[-1][0] < first + span:
            row[f"blue_{span}"] = None
        else:
            row[f"blue_{span}"] = round((_at(series, BLUE, first + span) - _at(series, BLUE, first)) / span, 2)
    green_auto = miles.get("green-auto")
    row["rg_dead_min"] = round(max(dead_minutes(series, RED, green_auto), dead_minutes(series, GREEN, green_auto)), 1)
    row.update(events(run))
    return row


def main(argv: list[str]) -> int:
    runs = [Path(a) for a in argv] or sorted(p for p in (ROOT / "runs" / "local").iterdir()
                                             if (p / "bot_events.jsonl").exists())
    cols = ["run", "blue_tech_min", "first_blue_min", "blue_30", "blue_60", "blue_120", "rg_dead_min",
            "teardowns", "refusals", "drops", "replayed_min", "end_min"]
    print("\t".join(cols))
    for run in runs:
        row = measure(run)
        print("\t".join("-" if row.get(c) is None else
                        (f"{row[c]:.0f}" if isinstance(row[c], float) and c.endswith("min") else str(row[c]))
                        for c in cols))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
