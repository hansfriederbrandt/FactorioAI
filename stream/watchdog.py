"""Watchdog: Copilot reviews the run and the local monitor handles approvals.

    uv run python stream/watchdog.py              # keep watching the game run
    uv run python stream/watchdog.py --token      # print the optional phone API token
    uv run python stream/watchdog.py --packet     # print what the next review would see, no Copilot call
    uv run python stream/watchdog.py --check-now  # one review right now, print the verdict, no alert

Loop
  1. Every --interval minutes (20 by default), while a run is active, it builds a review packet
     (runs/watch/reviews/). The review schedule pauses when no run is active.
  2. Copilot reads it with read-only code tools and answers ok / unsure / problems / stuck.
     ok: nothing happens. unsure: it looks again after --unsure-interval minutes (20). problems and certain stuck
     reviews appear in the monitor's Upgrades tab, one finding per field.
  3. "Fix it" on a finding selects only that finding; the others are marked not selected. An active run is saved and
     stopped, then Copilot may edit only bots/, tests/ and docs/ with scoped tools. An already stopped run can be fixed
     without a save. Copilot runs relevant tests and the watchdog commits on the current branch. The report appears in
     the monitor; continue from a complete save or restart on a new map.

Optional phone API (enabled with --phone-api; bearer token from secrets/phone_token), on 0.0.0.0:--port (8740):
  GET /api/status · GET /api/alerts?status=open|all · GET /api/alerts/<id> · POST /api/alerts/<id>/reply
  {"decision": "fix"|"run", "text": "..."}

The watchdog is independent of OBS and streaming. It reviews the current run continuously, pauses it safely for an
approved self-upgrade, edits only bots/tests/docs, runs targeted tests, and commits a passing fix.
"""
from __future__ import annotations

import argparse
import hmac
import json
import math
import os
import random
import re
import secrets as pysecrets
import subprocess
import sys
import threading
import time
from collections import Counter
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "stream"))
from arena.monitor import Runs, _json, _running, _tail_lines, request_control, request_resume, saves  # noqa: E402
from launcher_common import find_system_python  # noqa: E402

RUNS = ROOT / "runs"
WATCH = RUNS / "watch"                      # runs/ is git-ignored
ALERTS = WATCH / "alerts"
REVIEWS = WATCH / "reviews"
STATUS = WATCH / "status.json"
TOKEN_FILE = ROOT / "secrets" / "phone_token"
LOCK = threading.Lock()

def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def log(*a) -> None:
    """To the console and to runs/watch/watchdog.log, so what happened can be read back later."""
    line = " ".join([time.strftime("%Y-%m-%d %H:%M:%S"), *map(str, a)])
    print(line[11:], flush=True)
    try:
        WATCH.mkdir(parents=True, exist_ok=True)
        with open(WATCH / "watchdog.log", "a", encoding="utf-8") as fh:
            fh.write(line + "\n")
    except OSError:
        pass


def clip(v, n: int = 300):
    if isinstance(v, str):
        return v if len(v) <= n else v[:n] + "..."
    if isinstance(v, list):
        return [clip(x, n) for x in v]
    if isinstance(v, dict):
        return {k: clip(x, n) for k, x in v.items()}
    return v


STREAM_CFG = WATCH / "stream.json"


def stream_cfg(**changes) -> dict:
    with LOCK:
        c = _json(STREAM_CFG) or {}
        c.update(changes)
        WATCH.mkdir(parents=True, exist_ok=True)
        STREAM_CFG.write_text(json.dumps(c, indent=2), encoding="utf-8")
        return c


# ------------------------------------------------------------------ child processes, all without windows

# no console window for anything the watchdog starts (DETACHED_PROCESS made every console child, like docker,
# open its own window); a new process group so a child survives the watchdog's own Ctrl+C
HIDDEN = ({"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP | 0x08000000} if sys.platform == "win32"
          else {"start_new_session": True})


def kill_tree(pid: int) -> None:
    """The process and everything it started."""
    if sys.platform == "win32":
        _run(["taskkill", "/PID", str(pid), "/T", "/F"])
    else:
        try:
            os.killpg(pid, 15)
        except OSError:
            pass


def stray_pids(pattern: str) -> list[int]:
    """Processes whose command line matches the regex (left over from an earlier watchdog)."""
    if sys.platform != "win32":
        return []
    ps = ("Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -match '%s' -and $_.ProcessId -ne %d } "
          "| ForEach-Object { $_.ProcessId }" % (pattern, os.getpid()))
    return [int(x) for x in _run(["powershell", "-NoProfile", "-Command", ps]).split() if x.isdigit()]


def port_open(port: int) -> bool:
    import socket
    with socket.socket() as sk:
        sk.settimeout(0.5)
        return sk.connect_ex(("127.0.0.1", port)) == 0


# ------------------------------------------------------------------ map seeds for fresh runs

def pick_seed() -> tuple[int, bool]:
    """A new map for every fresh run: an unused seed from the checked pool (stream.json "seed_pool", filled by
    --vet-seeds), else a random one. Returns (seed, checked)."""
    c = stream_cfg()
    used = set(c.get("seeds_used") or [])
    pool = [x for x in (c.get("seed_pool") or []) if x not in used]
    seed, vetted = (random.choice(pool), True) if pool else (random.randrange(1, 2**31 - 1), False)
    stream_cfg(seeds_used=sorted(used | {seed}))
    return seed, vetted


# Hard-map limits for new pool seeds (docs/run-4f7178-review.md 5.6 and 6). Run 4f7178's map had one 89-tile coal
# patch near home, crude oil 369 tiles out and its near iron patches full by minute ~390, and nothing rejected it.
# Seeds already in seed_pool are not re-checked: pick_seed only draws from the pool.
VET_MAX_WATER = 60               # nearest water at most this far
VET_NEAR = 64                    # the coal patch must be within this many tiles (the report's largest_patch_within_64)
VET_MIN_COAL_TILES = 200         # the biggest coal patch within VET_NEAR tiles has at least this many tiles ...
VET_MIN_COAL_ORE = 100_000       # ... and at least this much coal (checked when the survey reports amounts)
VET_MAX_CRUDE = 250              # nearest crude oil at most this far (none in the survey radius: reject)
VET_MIN_IRON_ORE = 1_000_000     # iron ore within the survey's ore radius (150 tiles)
VET_ORE_PER_TILE = 600           # typical ore per tile near spawn, for a report with tile counts but no amounts


def vet_seed(seed: int, task: str = "freeplay-open") -> tuple[bool, str]:
    """Boot the map once (about a minute) and keep it only if iron, copper, coal and stone are near spawn
    (within 64 tiles), water within VET_MAX_WATER, and the map is not too hard (_hard_map: near coal patch big
    enough, crude oil within VET_MAX_CRUDE, enough iron within 150 tiles; the report's "survey" block)."""
    python = _system_python_command("fastapi", "yaml", "httpx", "copilot")
    if python is None:
        return False, "system Python with watchdog dependencies is unavailable"
    out = _run([*python, "-c", "import sys; from arena.cli import main; main(sys.argv[1:])",
                "vet-seed", "--task", task, "--seed", str(seed)], timeout=300)
    try:
        rep = json.loads(out[out.index("{"): out.rindex("}") + 1])
    except ValueError:
        return False, "vet-seed failed: " + " ".join(out[-200:].split())
    near = rep.get("resources_within_64") or {}
    missing = [r for r in ("iron-ore", "copper-ore", "coal", "stone") if r not in near]
    water = rep.get("nearest_water") or {}
    wd = water.get("distance") if isinstance(water, dict) else None
    if missing:
        return False, "no " + ", ".join(missing) + " near spawn"
    if wd is None or wd > VET_MAX_WATER:
        return False, f"water too far ({wd})"
    hard, facts = _hard_map(rep.get("survey"))
    if hard:
        return False, hard
    return True, ", ".join(f"{k} {v.get('distance')}" for k, v in near.items()) + f", water {wd}, {facts}"


def _ore(block: dict | None) -> int:
    """Ore in a patch or total block: its amount, else tiles x a typical amount."""
    block = block or {}
    return int(block.get("amount") or 0) or int(block.get("tiles") or 0) * VET_ORE_PER_TILE


def _hard_map(survey: dict | None) -> tuple[str, str]:
    """(why the map is too hard, or "" when it is fine; the facts for the log line)."""
    if not isinstance(survey, dict):
        return "no map survey in the vet report (patch sizes and crude distance unknown)", ""
    coal = (survey.get(f"largest_patch_within_{VET_NEAR}") or {}).get("coal") or {}
    coal_tiles = int(coal.get("tiles") or 0)
    if coal_tiles < VET_MIN_COAL_TILES:
        return f"coal patch near spawn too small ({coal_tiles} tiles)", ""
    if coal.get("amount") and _ore(coal) < VET_MIN_COAL_ORE:
        return f"coal patch near spawn too poor ({_ore(coal)} ore)", ""
    crude = (survey.get("crude") or {}).get("distance")
    if crude is None:
        return f"no crude oil within {survey.get('crude_radius')} tiles", ""
    if crude > VET_MAX_CRUDE:
        return f"crude oil too far ({crude})", ""
    iron = _ore((survey.get("totals") or {}).get("iron-ore"))
    if iron < VET_MIN_IRON_ORE:
        return f"too little iron within {survey.get('ore_radius')} tiles ({iron} ore)", ""
    return "", f"coal patch {coal_tiles} tiles, crude {crude}, iron {iron / 1e6:.1f}M"


def vet_seeds(want: int, max_tries: int = 60) -> None:
    """Try random seeds until `want` good maps are in the pool. Never while a run plays."""
    good = 0
    for i in range(max_tries):
        seed = random.randrange(1, 2**31 - 1)
        ok, why = vet_seed(seed)
        log(f"seed {seed}: {'GOOD' if ok else 'skip'} ({why})")
        if ok:
            c = stream_cfg()
            stream_cfg(seed_pool=sorted(set(c.get("seed_pool") or []) | {seed}))
            good += 1
            if good >= want:
                break
    log(f"vetted {i + 1} seeds, {good} added; pool now {len(stream_cfg().get('seed_pool') or [])}")


def _run(cmd: list[str], timeout: int = 20) -> str:
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)
        return (r.stdout or "") + (r.stderr or "")
    except (OSError, subprocess.TimeoutExpired):
        return ""


def factorio_running() -> bool:
    return "factorio.exe" in _run(["tasklist", "/FI", "IMAGENAME eq factorio.exe", "/NH"]).lower()


# ------------------------------------------------------------------ alerts

def alert_path(aid: str) -> Path:
    return ALERTS / f"{aid}.json"


def load_alerts() -> list[dict]:
    out = []
    for p in sorted(ALERTS.glob("*.json")):
        a = _json(p)
        if a:
            out.append(a)
    return out


def save_alert(a: dict) -> dict:
    ALERTS.mkdir(parents=True, exist_ok=True)
    tmp = alert_path(a["id"]).with_suffix(".tmp")
    tmp.write_text(json.dumps(a, indent=2), encoding="utf-8")
    tmp.replace(alert_path(a["id"]))
    return a


def new_alert(run_id: str, kind: str, title: str, summary: str, analysis: str, **details) -> dict:
    aid = time.strftime("%Y%m%d-%H%M%S-") + pysecrets.token_hex(2)
    a = {"id": aid, "created": now_iso(), "run_id": run_id, "kind": kind, "title": title[:80],
         "summary": summary[:300], "analysis": analysis, "status": "open", "reply": None, "result": None}
    a.update(details)
    with LOCK:
        save_alert(a)
    log(f"ALERT {aid} [{kind}] {title} -- {summary}")
    return a


def update_alert(aid: str, **changes) -> dict | None:
    with LOCK:
        a = _json(alert_path(aid))
        if not a:
            return None
        a.update(changes)
        return save_alert(a)


def update_finding_status(aid: str, finding_id: str, status: str) -> dict | None:
    with LOCK:
        a = _json(alert_path(aid))
        if not a:
            return None
        finding = next((f for f in a.get("findings") or [] if f.get("id") == finding_id), None)
        if finding is None:
            return None
        finding["status"] = status
        return save_alert(a)


def _review_findings(out: dict) -> list[dict]:
    findings = []
    for index, item in enumerate(out.get("findings") or [], 1):
        if not isinstance(item, dict):
            continue
        title = str(item.get("title") or f"Finding {index}").strip()[:120]
        description = str(item.get("description") or item.get("analysis") or "").strip()
        if title and description:
            findings.append({"id": f"finding-{len(findings) + 1}", "title": title,
                             "description": description, "status": "open"})
    if not findings:
        description = str(out.get("analysis") or out.get("summary") or "").strip()
        if description:
            findings.append({"id": "finding-1", "title": str(out.get("title") or "Watchdog finding")[:120],
                             "description": description, "status": "open"})
    return findings


STATS = WATCH / "stats.json"        # the show's counters, read by arena/monitor.py for the overlay and screens


def stats(**changes) -> dict:
    """runs/watch/stats.json: {"since": run-id-style UTC stamp, "upgrades": n, "upgrading": bool, "first_run": n}."""
    with LOCK:
        s = _json(STATS) or {}
        s.setdefault("since", datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S"))
        s.setdefault("upgrades", 0)
        s.update(changes)
        WATCH.mkdir(parents=True, exist_ok=True)
        STATS.write_text(json.dumps(s, indent=2), encoding="utf-8")
        return s


def write_status(**changes) -> None:
    with LOCK:
        s = _json(STATUS) or {}
        s.update(changes)
        WATCH.mkdir(parents=True, exist_ok=True)
        STATUS.write_text(json.dumps(s, indent=2), encoding="utf-8")


# ------------------------------------------------------------------ review packet

def goal_kind(goal: str) -> str:
    return re.split(r"[\s{(]", goal or "?", maxsplit=1)[0]


def _review_events(d: Path, full_run: bool) -> list[dict]:
    path = d / "bot_events.jsonl"
    if not full_run:
        return _tail_lines(path, 800_000)
    try:
        return _tail_lines(path, path.stat().st_size)
    except OSError:
        return []


def packet(d: Path, window_s: float, prev: dict | None, full_run: bool = False) -> dict:
    """Everything a reviewer needs to judge the selected window or the entire game."""
    now = time.time()
    live = _json(d / "bot_live.json") or {}
    meta = _json(d / "meta.json") or {}
    result = _json(d / "result.json")
    task = meta.get("task_config") or {}
    all_ms = [m["id"] for m in (task.get("score") or {}).get("milestones", [])]
    history = _review_events(d, full_run)
    ev = history if full_run else [e for e in history if e.get("t", 0) >= now - window_s]
    first_event = min((e.get("t", now) for e in ev), default=now)
    goals = [e for e in ev if e.get("kind") == "goal_end"]
    failed = [e for e in goals if not e.get("ok")]
    repeats = Counter(clip(e.get("goal", ""), 90) for e in goals)
    sup, ov = live.get("supervisor") or {}, live.get("overseer") or {}
    p = {
        "run_id": d.name, "task": meta.get("task"), "map": meta.get("map"),
        "review_scope": "entire_game" if full_run else "recent_window",
        "playing": _running(d), "status": live.get("status"), "finished": bool(result),
        "end_reason": (result or {}).get("end_reason") or live.get("end_reason"),
        "seconds_since_bot_update": round(now - live.get("updated", 0)),
        "game_minute": live.get("game_minute"), "activity": live.get("activity"),
        "current_goal": live.get("current_goal"), "queue": (live.get("queue") or [])[:8],
        "stage": live.get("stage"), "score": live.get("score"),
        "roadmap": [{k: s.get(k) for k in ("name", "status", "detail")}
                    for s in ((live.get("roadmap") or {}).get("stages") or [])],
        "milestones_reached": sorted((live.get("milestones") or {}).keys()),
        "milestones_total": len(all_ms), "research": live.get("research"), "rates": live.get("rates"),
        "bot_watchdog": live.get("watchdog"),
        "alerts": [a.get("what") for a in (live.get("alerts") or [])][:10],
        "foreman_problems": ((live.get("foreman") or {}).get("problems") or [])[:10],
        "hints": (live.get("hints") or [])[:10],
        "upkeep_needs": ((live.get("upkeep") or {}).get("needs") or [])[:10],
        "doctrine": live.get("doctrine"),
        "overseer_notes": (ov.get("notes") or [])[-3:], "supervisor_notes": (sup.get("notes") or [])[-3:],
        "llm_cost_usd": {k: (live.get(k) or {}).get("cost_usd") for k in ("assessor", "fixer")},
        "window": {
            "real_minutes": round((now - first_event) / 60) if full_run else round(window_s / 60),
            "events": dict(Counter(e.get("kind") for e in ev)),
            "goals_ok": len(goals) - len(failed), "goals_failed": len(failed),
            "failed_by_kind": dict(Counter(goal_kind(e.get("goal", "")) for e in failed)),
            "failure_patterns": [
                {"kind": kind, "result": result, "count": count}
                for (kind, result), count in Counter(
                    (goal_kind(e.get("goal", "")), clip(e.get("result", ""), 100)) for e in failed
                ).most_common(12)
            ],
            "goals_repeated_3x_or_more": {g: n for g, n in repeats.items() if n >= 3},
            "milestones_gained": [e.get("name") or e.get("id") for e in ev if e.get("kind") == "milestone"],
            "recent_failures": [{"minute": e.get("minute"), "goal": e.get("goal"), "result": e.get("result")}
                                for e in failed[-8:]],
            "bot_watchdog_events": [e for e in ev if e.get("kind") in ("watchdog", "jam", "gate", "aged")][-8:],
        },
    }
    if prev:
        p["since_last_review"] = {
            "game_minutes": round((p["game_minute"] or 0) - (prev.get("game_minute") or 0), 1),
            "new_milestones": sorted(set(p["milestones_reached"]) - set(prev.get("milestones_reached") or [])),
            "score_change": (p["score"] or 0) - (prev.get("score") or 0),
            "research_then": prev.get("research"),
        }
    logs = sorted(d.glob("*.log"), key=lambda f: f.stat().st_mtime)
    if logs:                                   # what the bot itself said: detours and waits no event records
        tail = logs[-1].read_text(encoding="utf-8", errors="replace").splitlines()[-60:]
        p["process_log_tail"] = [clip(x, 240) for x in tail]
    p["window"]["time_by_kind"], p["window"]["longest_goals"] = time_spent(ev)
    p["window"]["rebuilt_spots"] = churn(d, None if full_run else now - window_s)
    p["findings"] = findings(d, p, ev, live, prev, full_run=full_run)
    p["flags"] = flags(p)
    return clip(p, 400)


# The checks a person makes when asked "go through the run and find what went wrong" (run 20261121-140755: the
# review said ok five times while the bot looped on one belt for two hours, failed to gather plates, built a dead
# plastics station, re-polluted one belt six times, left the labs idle, and 22 of 62 sites stood mostly still).
# Each finding is a fact from the run, not a judgement; the reviewer must explain every one before saying ok.
DEAD_SHARE = 0.35          # a site with fewer of its machines working than this is "mostly still"
NOT_SITES = {"labs", "poles", "pole", "storage", "pumpjack", "steam_power"}
DROUGHT_MIN = 90.0         # game minutes without a milestone


def findings(d: Path, p: dict, ev: list, live: dict, prev: dict | None, full_run: bool = False) -> list[dict]:
    out = []

    def add(key, what, **evidence):
        out.append({"key": key, "what": what, **({"evidence": evidence} if evidence else {})})
    goals = [e for e in ev if e.get("kind") == "goal_end"]
    soft = [e for e in goals if str(e.get("result", "")).startswith(("paused", "dropped", "held back"))]
    if len(soft) >= 3:
        add("soft-failures", f"{len(soft)} goals were paused, dropped or held back this window (counted as ok)",
            examples=[clip(e.get("goal", ""), 80) for e in soft[:4]])
    starved = [e for e in goals if "in time" in str(e.get("result", ""))]
    if starved:
        add("gathering", f"{len(starved)} goal(s) failed waiting for materials",
            examples=[clip(e.get("result", ""), 100) for e in starved[:3]])
    # goal_end events carry no duration: time_spent pairs them with their goal_start (the old check never fired live)
    long_ = [(e.get("goal", ""), e.get("game_minutes")) for e in goals if (e.get("game_minutes") or 0) >= 15]
    long_ += [(g["goal"], g["game_minutes"]) for g in (p.get("window") or {}).get("longest_goals") or []
              if g["game_minutes"] >= 15 and not any(g["goal"] == clip(x, 120) for x, _ in long_)]
    if long_:
        add("slow-goals", f"{len(long_)} goal(s) took 15+ game minutes",
            examples=[f"{clip(g, 60)}: {m} min" for g, m in long_[:4]])
    repairs = Counter(clip(e.get("goal", ""), 90) for e in goals
                      if str(e.get("goal", "")).startswith(("relink", "purge", "replace", "upgrade")))
    again = {g: n for g, n in repairs.items() if n >= 2}
    if again:
        add("repeated-repairs", "the same repair ran more than once: what it fixed came back", repairs=again)
    aged = [e for e in ev if e.get("kind") == "aged"]
    if aged:
        add("plan-starved", f"{len(aged)} planned step(s) waited 20+ min behind fixes and the close-out",
            examples=[f"{clip(e.get('goal', ''), 60)}: {e.get('waited_min')} min" for e in aged[:4]])
    research = live.get("research") or {}
    idle = [q for q in ((live.get("foreman") or {}).get("problems") or []) if "labs were idle" in q or "labs idle" in q]
    if (not research.get("current") and not research.get("queue")) or idle:
        add("research-idle", "the labs ran out of research" + (f" ({len(idle)} times noted)" if idle else ""),
            research=research)
    sites = live.get("base") or []
    dead = []
    for s in sites:
        h = s.get("health") or {}
        total = sum(h.values())
        if s.get("kind") in NOT_SITES or not total:
            continue
        if h.get("working", 0) / total < DEAD_SHARE:
            dead.append(f"{s.get('id')} {s.get('kind')} {s.get('item') or s.get('resource') or ''}: "
                        + ", ".join(f"{k} {v}" for k, v in sorted(h.items(), key=lambda kv: -kv[1])[:3]))
    if dead and len(dead) >= max(3, len(sites) // 6):
        add("idle-sites", f"{len(dead)} of {len(sites)} sites stand mostly still", sites=dead[:12])
    fluid = [s for s in sites if (s.get("health") or {}).get("no_input_fluid")]
    pumps = [e for e in ev if e.get("kind") == "pumps"]
    if fluid or pumps:
        add("fluid", "sites without their fluid", sites=[f"{s.get('id')} {s.get('kind')}" for s in fluid[:6]],
            notes=[e.get("note") for e in pumps][:3])
    purges = Counter(str(e.get("goal", ""))[:60] for e in goals if str(e.get("goal", "")).startswith("purge"))
    if any(n >= 2 for n in purges.values()):
        add("pollution", "a belt was cleaned more than once: something keeps feeding it the wrong items",
            purges=dict(purges))
    churn_ = (p.get("window") or {}).get("rebuilt_spots") or {}
    if churn_.get("spots", 0) >= 5:
        add("build-loop", f"{churn_['spots']} spots placed and taken up 4+ times (a loop, or the same belts "
            "cleaned or relaid over and over)", worst=churn_.get("worst"))
    ms = [e for e in _review_events(d, full_run) if e.get("kind") == "milestone"]
    last = max([e.get("minute") or 0 for e in ms], default=0)
    gm = p.get("game_minute") or 0
    if gm - last >= DROUGHT_MIN:
        add("no-milestone", f"no milestone for {gm - last:.0f} game minutes (last at minute {last:.0f})")
    if prev:                                   # findings that were there last time too: not resolving on their own
        before = {f["key"] for f in prev.get("findings") or []}
        for f in out:
            if f["key"] in before:
                f["again"] = True
    return out


def time_spent(ev: list) -> tuple[dict, list]:
    """Where the window's game time went: minutes per goal kind (start to end), and the longest goals with what they
    ended in. Run 20261121-140755: replacements took 203 of 570 game minutes and relinks 100, which no goal count
    showed; a blue-science build spent 15 minutes on a steam station before failing on its water."""
    open_: dict[str, list[float]] = {}
    by_kind: Counter = Counter()
    longest = []
    for e in ev:
        g, m = e.get("goal", ""), e.get("minute")
        if m is None or not g:
            continue
        if e.get("kind") == "goal_start":
            open_.setdefault(g, []).append(m)
        elif e.get("kind") == "goal_end" and open_.get(g):
            took = max(0.0, m - open_[g].pop())
            by_kind[goal_kind(g)] += took
            longest.append((took, g, e.get("ok"), e.get("result", "")))
    longest.sort(key=lambda x: -x[0])
    return ({k: round(v, 1) for k, v in by_kind.most_common()},
            [{"game_minutes": round(t, 1), "goal": clip(g, 120), "ok": ok, "result": clip(r, 200)}
             for t, g, ok, r in longest[:6]])


def churn(d: Path, since: float | None) -> dict:
    """Spots where the bot placed something and took it up again over and over: a build loop that goal results
    never show. Run 20261121-140755: one link's 45 belts were laid and taken up 56 times in two hours while
    every goal read "collecting plates" and the review said ok."""
    placed: Counter = Counter()
    picked: Counter = Counter()
    path = d / "actions.jsonl"
    try:
        nbytes = path.stat().st_size if since is None else 12_000_000
    except OSError:
        nbytes = 0
    for a in _tail_lines(path, nbytes):
        if (since is not None and a.get("t", 0) < since) or not a.get("ok"):
            continue
        act = a.get("action") or {}
        if act.get("type") == "place" and act.get("entity"):
            placed[(act["entity"], act.get("x"), act.get("y"))] += 1
        elif act.get("type") == "pickup" and not (a.get("data") or {}).get("cleared"):   # not trees or rocks
            picked[(act.get("x"), act.get("y"))] += 1
    again = {k: n for k, n in placed.items() if n >= 4 and picked.get(k[1:], 0) >= 3}
    top = sorted(again.items(), key=lambda kv: -kv[1])[:5]
    return {"spots": len(again), "placements": sum(again.values()),
            "worst": [f"{e} at ({x}, {y}) placed {n}x" for (e, x, y), n in top]}


def flags(p: dict) -> list[str]:
    """Cheap signals, handed to the reviewer as leads (it decides; these never alert on their own)."""
    f, w = [], p["window"]
    if not p["playing"] and not p["finished"]:
        f.append(f"bot process looks dead: no update for {p['seconds_since_bot_update']} s and no result")
    if w["goals_failed"] and w["goals_failed"] >= max(3, w["goals_ok"]):
        f.append(f"more goals failed than succeeded this window ({w['goals_failed']} vs {w['goals_ok']})")
    if w["goals_repeated_3x_or_more"]:
        f.append(f"{len(w['goals_repeated_3x_or_more'])} goal(s) repeated 3+ times: possible loop")
    c = w.get("rebuilt_spots") or {}
    if c.get("spots", 0) >= 5:
        f.append(f"build loop: {c['spots']} spots placed and taken up again 4+ times ({c['placements']} placements, "
                 f"e.g. {'; '.join(c['worst'][:2])}): look for a build that keeps rolling back")
    s = p.get("since_last_review") or {}
    if s and not s.get("new_milestones") and s.get("research_then") == p.get("research"):
        f.append("no new milestone and research unchanged since the last review")
    for x in p.get("findings") or []:
        f.append(f"finding {x['key']}{' (again)' if x.get('again') else ''}: {x['what']}")
    if (p.get("bot_watchdog") or {}).get("minutes_without_progress", 0) > 20:
        f.append(f"bot's own watchdog: {p['bot_watchdog']['minutes_without_progress']} game min without progress")
    return f


# ------------------------------------------------------------------ Copilot review and fix tools

AGENT_READ_ROOTS = {"bots", "tests", "docs"}
AGENT_WRITE_ROOTS = {"bots", "tests", "docs"}
COPILOT_REVIEW_TURNS = 24
COPILOT_REVIEW_TOOL_CALLS = 12
COPILOT_FIX_TURNS = 64
COPILOT_FIX_TOOL_CALLS = 32
COPILOT_TOOL_RESULT_MAX_CHARS = 20000
COPILOT_HISTORY_KEEP_TOOL_RESULTS = 4
COPILOT_REQUEST_TIMEOUT_SECONDS = 600
COPILOT_REQUEST_RETRIES = 1
COPILOT_WATCHDOG_MODEL = "mai-code-2-flash"
COPILOT_READ_MAX_CHARS = 50000
COPILOT_READ_MAX_LINES = 500


def _system_python_command(*required_modules: str) -> list[str] | None:
    try:
        return [find_system_python(required_modules)]
    except RuntimeError:
        return None


def _agent_path(root: Path, raw: str, write: bool = False) -> Path:
    root = root.resolve()
    rel = Path(str(raw))
    if rel.is_absolute() or not rel.parts or any(part in ("..", ".") for part in rel.parts):
        raise ValueError("use a repository-relative path without dot segments")
    target = (root / rel).resolve()
    try:
        relative = target.relative_to(root)
    except ValueError as exc:
        raise ValueError("path must stay inside the repository") from exc
    allowed = AGENT_WRITE_ROOTS if write else AGENT_READ_ROOTS
    if relative.parts[0] not in allowed and not (not write and relative == Path("README.md")):
        raise ValueError("Copilot may only access bots/, tests/, docs/ and the root README for reading")
    if write and (relative.suffix not in (".py", ".md") or relative.parts[0] not in AGENT_WRITE_ROOTS):
        raise ValueError("Copilot may only edit Python or Markdown files in bots/, tests/ or docs/")
    return target


def _copilot_tool_specs(edits: bool) -> list[dict]:
    def spec(name, description, properties, required):
        return {"type": "function", "function": {
            "name": name, "description": description,
            "parameters": {"type": "object", "properties": properties, "required": required,
                           "additionalProperties": False},
        }}

    tools = [
        spec("read_file", "Read a repository file in bots/, tests/, docs/ or README.md. For long files, "
             "request 1-based inclusive line ranges; use next_start_line to continue a truncated range.",
             {"path": {"type": "string"},
              "start_line": {"type": "integer", "description": "First line (1-based, inclusive; default 1)."},
              "end_line": {"type": "integer", "description": "Last line (inclusive; at most 500 lines per range)."}},
             ["path"]),
        spec("search_code", "Search literal text in Python and Markdown files within bots/, tests/ or docs/.",
             {"query": {"type": "string"}, "path": {"type": "string"}}, ["query"]),
    ]
    if edits:
        tools.extend([
            spec("replace_text", "Replace one exact text occurrence in an allowed bot, test or docs file.",
                 {"path": {"type": "string"}, "old_text": {"type": "string"}, "new_text": {"type": "string"}},
                 ["path", "old_text", "new_text"]),
            spec("create_test", "Create a new tests/test_*.py file.",
                 {"path": {"type": "string"}, "content": {"type": "string"}}, ["path", "content"]),
            spec("run_tests", "Run selected unit-test files under tests/ (never starts Factorio).",
                 {"paths": {"type": "array", "items": {"type": "string"}}}, ["paths"]),
        ])
    return tools


def _copilot_tool_handlers(root: Path, edits: bool, state: dict) -> dict:
    root = root.resolve()

    def read_file(args):
        ranged = "start_line" in args or "end_line" in args
        start = args.get("start_line", 1)
        end = args.get("end_line", start + COPILOT_READ_MAX_LINES - 1 if type(start) is int else None)
        if ranged and (type(start) is not int or type(end) is not int or start < 1 or end < start
                       or end - start + 1 > COPILOT_READ_MAX_LINES):
            return {"error": f"Line range must use positive integers, start <= end, and at most "
                             f"{COPILOT_READ_MAX_LINES} lines."}
        try:
            path = _agent_path(root, args.get("path", ""))
            text = path.read_text(encoding="utf-8")
        except (OSError, ValueError) as exc:
            return {"error": str(exc)[:240]}
        relative = path.relative_to(root).as_posix()
        if not ranged:
            return {"path": relative, "content": text[:COPILOT_READ_MAX_CHARS],
                    "truncated": len(text) > COPILOT_READ_MAX_CHARS}
        lines = text.splitlines(keepends=True)
        if start > len(lines):
            return {"error": f"Start line {start} is past the end of the file ({len(lines)} lines)."}
        selected = []
        size = 0
        for line in lines[start - 1:end]:
            if size + len(line) > COPILOT_READ_MAX_CHARS:
                if not selected:
                    return {"error": f"Line {start} exceeds the {COPILOT_READ_MAX_CHARS}-character read limit."}
                break
            selected.append(line)
            size += len(line)
        last = start + len(selected) - 1
        truncated = last < min(end, len(lines)) or ("end_line" not in args and last < len(lines))
        return {"path": relative, "content": "".join(selected), "start_line": start, "end_line": last,
                "truncated": truncated, **({"next_start_line": last + 1} if truncated else {})}

    def search_code(args):
        query = str(args.get("query") or "").strip()
        if not query or len(query) > 200:
            return {"error": "query must contain 1 to 200 characters"}
        try:
            base = _agent_path(root, args.get("path") or "bots")
        except ValueError as exc:
            return {"error": str(exc)}
        if not base.is_dir():
            return {"error": "search path must be a directory"}
        found, total = [], 0
        for path in base.rglob("*"):
            if not path.is_file() or path.suffix not in (".py", ".md"):
                continue
            try:
                relative = path.resolve().relative_to(root)
                _agent_path(root, str(relative))
                lines = path.read_text(encoding="utf-8").splitlines()
            except (OSError, UnicodeError, ValueError):
                continue
            for number, line in enumerate(lines, 1):
                if query.casefold() in line.casefold():
                    total += 1
                    if len(found) < 80:
                        found.append(f"{relative.as_posix()}:{number}: {line[:300]}")
        return {"matches": found, "total_matches": total, "truncated": total > len(found)}

    handlers = {"read_file": read_file, "search_code": search_code}
    if not edits:
        return handlers

    def remember(path):
        key = path.relative_to(root).as_posix()
        if key not in state["originals"]:
            state["originals"][key] = path.read_text(encoding="utf-8") if path.exists() else None
        state["changed"].add(key)

    def replace_text(args):
        try:
            path = _agent_path(root, args.get("path", ""), write=True)
            old, new = args.get("old_text", ""), args.get("new_text", "")
            if not old:
                return {"error": "old_text cannot be empty"}
            content = path.read_text(encoding="utf-8")
            count = content.count(old)
            if count != 1:
                return {"error": f"expected one exact match, found {count}; reread and narrow the edit"}
            remember(path)
            path.write_text(content.replace(old, new, 1), encoding="utf-8")
            return {"ok": True, "path": path.relative_to(root).as_posix()}
        except (OSError, UnicodeError, ValueError) as exc:
            return {"error": str(exc)[:240]}

    def create_test(args):
        try:
            path = _agent_path(root, args.get("path", ""), write=True)
            relative = path.relative_to(root)
            if relative.parts[0] != "tests" or not path.name.startswith("test_") or path.suffix != ".py":
                return {"error": "new files are limited to tests/test_*.py"}
            if path.exists():
                return {"error": "file already exists; use replace_text to edit it"}
            path.parent.mkdir(parents=True, exist_ok=True)
            remember(path)
            path.write_text(str(args.get("content") or ""), encoding="utf-8")
            return {"ok": True, "path": relative.as_posix()}
        except (OSError, UnicodeError, ValueError) as exc:
            return {"error": str(exc)[:240]}

    def run_tests(args):
        paths = args.get("paths")
        if not isinstance(paths, list) or not paths:
            return {"error": "provide one or more tests/test_*.py paths"}
        checked = []
        try:
            for raw in paths:
                path = _agent_path(root, raw)
                relative = path.relative_to(root)
                if relative.parts[0] != "tests" or not path.name.startswith("test_") or path.suffix != ".py":
                    raise ValueError("tests may only run from tests/test_*.py")
                if not path.is_file():
                    raise ValueError(f"test file does not exist: {relative}")
                checked.append(str(relative))
            python = _system_python_command("pytest")
            if python is None:
                raise RuntimeError("pytest is unavailable in the current or system Python interpreter")
            result = subprocess.run([*python, "-m", "pytest", "-q", "-x", *checked],
                                    cwd=str(root), capture_output=True, text=True, encoding="utf-8", timeout=300)
        except (OSError, subprocess.TimeoutExpired, ValueError) as exc:
            state["tests_run"], state["tests_passed"] = True, False
            return {"ok": False, "error": str(exc)[:500]}
        state["tests_run"], state["tests_passed"] = True, result.returncode == 0
        return {"ok": result.returncode == 0, "exit_code": result.returncode,
                "output": ((result.stdout or "") + (result.stderr or ""))[-10000:]}

    handlers.update({"replace_text": replace_text, "create_test": create_test, "run_tests": run_tests})
    return handlers


def _restore_copilot_changes(root: Path, state: dict) -> None:
    for relative, original in state["originals"].items():
        path = _agent_path(root, relative, write=True)
        if original is None:
            if path.exists():
                path.unlink()
        else:
            path.write_text(original, encoding="utf-8")


def _create_copilot_response(client, model: str, messages: list[dict], tools: list[dict],
                             timeout_seconds: float, session_prompt: str | None = None) -> Any:
    """Retry one idle timeout, reusing a persistent session when one was provided."""
    for attempt in range(COPILOT_REQUEST_RETRIES + 1):
        try:
            if session_prompt is not None:
                return client.send_session(session_prompt, timeout_seconds)
            return client.chat.completions.create(
                model=model,
                messages=messages,
                tools=tools,
                tool_choice="auto",
                parallel_tool_calls=False,
                timeout_seconds=timeout_seconds,
            )
        except TimeoutError:
            if attempt >= COPILOT_REQUEST_RETRIES:
                raise
    raise AssertionError("unreachable")


def _clip_copilot_tool_result(result: object) -> str:
    text = json.dumps(result, default=str)
    if len(text) <= COPILOT_TOOL_RESULT_MAX_CHARS:
        return text
    return json.dumps({
        "truncated": True,
        "preview": text[:COPILOT_TOOL_RESULT_MAX_CHARS],
    })


def _compact_copilot_history(messages: list[dict]) -> None:
    tool_indexes = [index for index, message in enumerate(messages) if message.get("role") == "tool"]
    keep = COPILOT_HISTORY_KEEP_TOOL_RESULTS
    for index in tool_indexes[:-keep] if keep else tool_indexes:
        messages[index]["content"] = json.dumps({
            "omitted": "Earlier tool result omitted to reduce watchdog context size.",
        })


def _copilot_usage_delta(before: dict | None, after: dict | None) -> dict | None:
    if not isinstance(before, dict) or not isinstance(after, dict):
        return None
    numeric_fields = (
        "api_calls", "prompt_tokens", "cached_input_tokens", "cache_write_tokens",
        "completion_tokens", "reasoning_tokens", "accepted_prediction_tokens",
        "rejected_prediction_tokens", "duration_ms",
    )
    delta: dict = {}
    for field in numeric_fields:
        old = before.get(field)
        new = after.get(field)
        if isinstance(old, (int, float)) and isinstance(new, (int, float)):
            value = new - old
            if value >= 0:
                delta[field] = value
    old_credits = before.get("credits")
    new_credits = after.get("credits")
    if isinstance(old_credits, (int, float)) and isinstance(new_credits, (int, float)):
        delta["credits"] = round(max(0.0, new_credits - old_credits), 9)
    old_cost = before.get("cost")
    new_cost = after.get("cost")
    if isinstance(old_cost, (int, float)) and isinstance(new_cost, (int, float)):
        delta["cost"] = round(max(0.0, new_cost - old_cost), 9)
    old_models = before.get("models") or {}
    new_models = after.get("models") or {}
    models = {}
    for name, count in new_models.items():
        before_count = old_models.get(name, 0) if isinstance(old_models, dict) else 0
        difference = count - before_count
        if difference > 0:
            models[name] = difference
    if models:
        delta["models"] = models
    if after.get("requested_model"):
        delta["requested_model"] = after["requested_model"]
    old_details = before.get("token_details") or {}
    new_details = after.get("token_details") or {}
    details = {}
    for name, count in new_details.items():
        before_count = old_details.get(name, 0) if isinstance(old_details, dict) else 0
        difference = count - before_count
        if difference > 0:
            details[name] = difference
    if details:
        delta["token_details"] = details
    return delta


def run_copilot(prompt: str, model: str | None, edits: bool, root: Path = ROOT,
                state: dict | None = None, max_turns: int = COPILOT_REVIEW_TURNS,
                timeout_seconds: float = COPILOT_REQUEST_TIMEOUT_SECONDS,
                answer_log: Path | None = None, role: str = "watchdog") -> dict:
    """Run Copilot through the project's authenticated adapter and narrowly scoped custom tools."""
    from bots.openai_bot import make_client, parse_args
    model = model or COPILOT_WATCHDOG_MODEL

    state = state if state is not None else {"originals": {}, "changed": set(),
                                             "tests_run": False, "tests_passed": False}
    state.setdefault("usage_turns", [])
    client = None
    persistent_session = False
    try:
        client = make_client("copilot", None, None)
        tools = _copilot_tool_specs(edits)
        handlers = _copilot_tool_handlers(root, edits, state)
        system_prompt = (
            "You are the FactorioAI code reviewer/fixer running through the Copilot SDK. "
            "Use only the supplied tools. You cannot invoke shell commands or access paths outside their limits. "
            "Return the exact JSON object requested by the user prompt when finished."
        )
        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": prompt},
        ]
        persistent_session = all(hasattr(client, name) for name in (
            "open_session", "send_session", "close_session", "usage_summary",
        ))
        if persistent_session:
            client.open_session(model, system_prompt, tools, parallel_tool_calls=False)
        session_prompt = prompt
        tool_call_count = 0
        tool_budget = COPILOT_FIX_TOOL_CALLS if edits else COPILOT_REVIEW_TOOL_CALLS
        forced_finish = False
        for turn in range(max_turns):
            request_tools = [] if forced_finish else tools
            usage_before = (
                client.usage_summary()
                if hasattr(client, "usage_summary") and callable(client.usage_summary)
                else None
            )
            response = _create_copilot_response(
                client,
                model,
                messages,
                request_tools,
                timeout_seconds,
                session_prompt if persistent_session else None,
            )
            usage_after = (
                client.usage_summary()
                if hasattr(client, "usage_summary") and callable(client.usage_summary)
                else None
            )
            turn_usage = _copilot_usage_delta(usage_before, usage_after)
            if turn_usage:
                turn_usage["turn"] = turn
                state["usage_turns"].append(turn_usage)
            message = response.choices[0].message
            calls = list(message.tool_calls or [])
            content = message.content or ""
            if answer_log is not None:
                from bots.brain.llm_log import log_answer
                usage = getattr(response, "usage", None)
                usage_row = turn_usage
                if usage is not None:
                    usage_row = {
                        "prompt_tokens": getattr(usage, "prompt_tokens", None),
                        "completion_tokens": getattr(usage, "completion_tokens", None),
                        "cached_tokens": getattr(
                            getattr(usage, "prompt_tokens_details", None), "cached_tokens", 0
                        ) or 0,
                    }
                if calls:
                    tool_calls = []
                    for call in calls:
                        function = getattr(call, "function", None)
                        tool_calls.append({
                            "id": getattr(call, "id", None),
                            "name": getattr(function, "name", None),
                            "arguments": getattr(function, "arguments", None),
                        })
                    log_answer(answer_log, role, model or "", content, usage=usage_row,
                               extra={"turn": turn, "tool_calls": tool_calls})
            if not calls:
                candidates = [content]
                decoder = json.JSONDecoder()
                index = 0
                while True:
                    start = content.find("{", index)
                    if start < 0:
                        break
                    try:
                        result, end = decoder.raw_decode(content, start)
                    except (ValueError, TypeError):
                        index = start + 1
                        continue
                    if isinstance(result, dict):
                        candidates.append(json.dumps(result))
                    index = start + 1
                for candidate in candidates:
                    try:
                        result = json.loads(candidate)
                    except (ValueError, TypeError):
                        continue
                    if not isinstance(result, dict):
                        continue
                    if not edits:
                        required = {"verdict", "certain", "title", "summary", "analysis", "improvements"}
                        if not required.issubset(result):
                            continue
                        if result.get("verdict") not in {"ok", "problems", "stuck", "unsure"}:
                            continue
                        if not isinstance(result.get("certain"), bool):
                            continue
                    else:
                        required = {"fixed", "restart", "restart_reason", "needs_approval", "summary", "report"}
                        if not required.issubset(result):
                            continue
                        if not isinstance(result.get("fixed"), bool) or not isinstance(result.get("restart"), bool):
                            continue
                    if answer_log is not None:
                        from bots.brain.llm_log import log_answer
                        usage = getattr(response, "usage", None)
                        usage_row = turn_usage
                        if usage is not None:
                            usage_row = {
                                "prompt_tokens": getattr(usage, "prompt_tokens", None),
                                "completion_tokens": getattr(usage, "completion_tokens", None),
                            }
                        log_answer(answer_log, role, model or "", content, parsed=result,
                                   usage=usage_row, extra={"turn": turn})
                    return result
                if turn + 1 < max_turns:
                    messages.append({"role": "assistant", "content": content})
                    messages.append({"role": "user", "content":
                        "Your previous reply was not the required JSON object. "
                        "Return ONLY the complete valid JSON object now, without markdown or surrounding text."})
                    session_prompt = (
                        "Your previous reply was not the required JSON object. "
                        "Return ONLY the complete valid JSON object now, without markdown or surrounding text."
                    )
                    continue
                error = {"error": "Copilot did not return a JSON object", "raw": content[-1500:]}
                if answer_log is not None:
                    from bots.brain.llm_log import log_answer
                    log_answer(answer_log, role, model or "", content, parsed=error, extra={"turn": turn})
                return error
            tool_result_messages = []
            messages.append({"role": "assistant", "content": content, "tool_calls": [
                {"id": call.id, "type": "function", "function": {
                    "name": call.function.name,
                    "arguments": call.function.arguments if isinstance(call.function.arguments, str)
                    else json.dumps(call.function.arguments),
                }} for call in calls
            ]})
            budget_reached = False
            for call in calls:
                name = call.function.name
                try:
                    args = parse_args(call.function.arguments)
                    result = handlers[name](args) if name in handlers else {"error": f"unknown tool {name!r}"}
                except (ValueError, TypeError) as exc:
                    result = {"error": str(exc)[:300]}
                tool_message = {
                    "role": "tool",
                    "tool_call_id": call.id,
                    "content": _clip_copilot_tool_result(result),
                }
                messages.append(tool_message)
                tool_result_messages.append(
                    f"Tool result for {name} ({call.id}):\n"
                    f"{_clip_copilot_tool_result(result)}"
                )
                _compact_copilot_history(messages)
                tool_call_count += 1
                if tool_call_count >= tool_budget:
                    forced_finish = True
                    budget_reached = True
                    finish_label = "fix" if edits else "review"
                    messages.append({"role": "user", "content":
                        f"Tool budget reached. Stop inspecting and return ONLY the required JSON {finish_label} "
                        "result now. Do not call any tools."})
                    session_prompt = (
                        f"Tool budget reached. Stop inspecting and return ONLY the required JSON {finish_label} "
                        "result now. Do not call any tools."
                    )
                    break
            if not budget_reached and tool_result_messages:
                session_prompt = "\n\n".join(tool_result_messages)
        return {"error": f"Copilot exceeded the {max_turns}-turn tool limit"}
    except Exception as exc:
        return {"error": f"Copilot request failed: {str(exc)[:500]}"}
    finally:
        if client is not None:
            if persistent_session:
                try:
                    client.close_session()
                except Exception as exc:
                    import logging
                    logging.getLogger(__name__).exception(
                        "Could not close persistent Copilot watchdog session: %s", exc
                    )
            usage_summary = getattr(client, "usage_summary", None)
            if callable(usage_summary):
                state["usage"] = usage_summary()
            client.close()


def _upgrade_worktree_error(root: Path) -> str | None:
    try:
        result = subprocess.run(["git", "status", "--porcelain=v1", "-z", "--no-renames",
                                 "--ignore-submodules=none", "--untracked-files=all",
                                 "--", "bots", "tests", "docs"],
                                cwd=str(root), capture_output=True, text=True, encoding="utf-8", timeout=15)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return f"Could not check the Git worktree: {exc}"
    if result.returncode:
        return f"Git status failed: {(result.stderr or result.stdout)[-300:]}"
    dirty = []
    for entry in result.stdout.split("\0"):
        if len(entry) < 3:
            continue
        code, path = entry[:2], entry[3:]
        labels = []
        if code[0] != " ":
            labels.append({"M": "modified", "A": "added", "D": "deleted", "R": "renamed", "C": "copied",
                           "U": "unmerged", "?": "untracked"}.get(code[0], code[0]))
        if code[1] != " ":
            labels.append({"M": "modified", "A": "added", "D": "deleted", "R": "renamed", "C": "copied",
                           "U": "unmerged", "?": "untracked"}.get(code[1], code[1]))
        dirty.append(f"{path} ({', '.join(dict.fromkeys(labels))})" if labels else path)
    if dirty:
        shown = "; ".join(dirty[:20])
        if len(dirty) > 20:
            shown += f"; and {len(dirty) - 20} more"
        return "Bot, test, or docs files already have uncommitted changes: " + shown + \
               ". Commit or stash them before approving a self-upgrade."
    return None


def _commit_copilot_fix(root: Path, state: dict, number: int, summary: str, report: str) -> tuple[str | None, str | None]:
    if not state.get("tests_run") or not state.get("tests_passed"):
        return None, "Copilot did not finish a successful targeted test run; its edits were not committed."
    paths = sorted(state.get("changed") or [])
    if not paths:
        return None, "Copilot reported a fix but made no file changes."
    staged: list[tuple[Path, list[str]]] = []

    def git(directory: Path, *args: str, timeout: int = 15) -> str:
        result = subprocess.run(["git", *args], cwd=str(directory), capture_output=True, text=True,
                                encoding="utf-8", timeout=timeout)
        if result.returncode:
            raise RuntimeError(f"Git {args[0]} failed: {(result.stderr or result.stdout)[-500:]}")
        return result.stdout

    def dirty(directory: Path, *scope: str) -> set[str]:
        output = git(directory, "status", "--porcelain", "-z", "--no-renames", "--ignore-submodules=none",
                     "--untracked-files=all", "--", *scope)
        return {entry[3:] for entry in output.split("\0") if entry}

    try:
        entries = git(root, "ls-files", "--stage", "-z", "--", "bots", "tests", "docs").split("\0")
        submodules = {entry.split("\t", 1)[1] for entry in entries if entry.startswith("160000 ")}
        groups: dict[str, list[str]] = {}
        parent_paths: list[str] = []
        for path in paths:
            matching = [name for name in submodules if path.startswith(name + "/")]
            if matching:
                name = max(matching, key=len)
                groups.setdefault(name, []).append(path[len(name) + 1:])
            else:
                parent_paths.append(path)
        expected = set(parent_paths) | set(groups)
        if dirty(root, "bots", "tests", "docs") != expected:
            return None, "The changed-file list no longer matches Copilot's edits; no commit was made."
        for name, child_paths in groups.items():
            child = root / name
            if dirty(child, ".") != set(child_paths):
                return None, f"The changed-file list no longer matches Copilot's edits in {name}; no commit was made."
            if git(root, "rev-parse", f"HEAD:{name}").strip() != git(child, "rev-parse", "HEAD").strip():
                return None, f"The {name} submodule HEAD changed during the fix; no commit was made."
            try:
                git(child, "symbolic-ref", "--quiet", "HEAD")
            except RuntimeError as exc:
                raise RuntimeError(f"Check out a branch in {name} before a self-upgrade.") from exc

        subject_summary = re.sub(r"\s+", " ", summary).strip()[:100] or "approved bot fix"
        subject = f"Self-upgrade #{number}: {subject_summary}"
        body = re.sub(r"\s+", " ", report).strip()[:1000] or f"Organizer-approved fix for run {number}."
        message = ["-m", subject, "-m", body,
                   "-m", "Co-authored-by: Copilot <223556219+Copilot@users.noreply.github.com>"]
        repositories = [(root / name, child_paths) for name, child_paths in sorted(groups.items())]
        if parent_paths:
            repositories.append((root, parent_paths))
        for directory, repo_paths in repositories:
            staged.append((directory, repo_paths))
            git(directory, "add", "--", *repo_paths)
            git(directory, "diff", "--cached", "--check", "--", *repo_paths)
        for name, child_paths in sorted(groups.items()):
            child = root / name
            state["commit_attempted"] = True
            git(child, "commit", "--only", *message, "--", *child_paths, timeout=120)
            state.setdefault("submodule_commits", []).append(name)
        all_parent_paths = parent_paths + sorted(groups)
        if groups:
            staged.append((root, sorted(groups)))
            git(root, "add", "--", *sorted(groups))
        state["commit_attempted"] = True
        git(root, "commit", "--only", *message, "--", *all_parent_paths, timeout=120)
        state["parent_committed"] = True
        return git(root, "rev-parse", "--short", "HEAD").strip(), None
    except (OSError, subprocess.TimeoutExpired, RuntimeError) as exc:
        cleanup_errors = []
        for directory, repo_paths in staged:
            try:
                git(directory, "reset", "-q", "HEAD", "--", *repo_paths)
            except (OSError, subprocess.TimeoutExpired, RuntimeError) as cleanup_exc:
                cleanup_errors.append(str(cleanup_exc))
        detail = f"Git commit failed: {exc}"
        if cleanup_errors:
            detail += " Index cleanup failed: " + "; ".join(cleanup_errors)
        return None, detail


REVIEW_PROMPT = """You are the periodic Copilot reviewer for an AI bot playing stock Factorio entirely on its \
own (task freeplay: from nothing to launching a rocket). Review the run the way the organizer's engineer does when \
asked "go through the run and find everything that went wrong, don't overlook anything": judge how the whole bot \
performs, not whether it is moving at all.

Review packet (all evidence is included here): {packet}
Its "findings" are facts the watchdog measured (repeated repairs, build loops, goals failing for materials, planned \
steps starved behind fixes, idle labs, sites standing still, missing fluids, re-polluted belts, milestone droughts). \
Use read_file and search_code to verify suspected root causes in bots/ and tests/. For long files, read targeted \
line ranges using read_file's start_line and end_line. You have read-only tools only; \
do not propose or make code changes in this review.
Use tools only for targeted verification; after at most 12 tool calls, stop inspecting and return the required \
JSON verdict. Do not spend turns repeating searches or rereading the same file.

Your stance: something can almost always be better. A run that "keeps moving" is not a good run; the question is \
where the game time in {scope} went and how much of it a better bot would have saved. Do not stop at the first \
explanation that sounds fine: open the data behind it.

Work through ALL of these every time, with numbers:
1. Time: window.time_by_kind and window.longest_goals across {scope}. For each of the longest goals, use process_log_tail and the \
events in the packet to say what the minutes went into (gathering, \
walking, a detour like building power or coal first, retries) and whether that order of work made sense.
2. Failures: failure_patterns and recent_failures, including the total counts. Was the cause found before time was \
spent? Was the bot's next move \
the shortest path to the fix, or did the planners order something unneeded (a factory for an item the crew can \
hand-craft, a repair of a sealed site, the same fix again)?
3. Progress: research (current tech, queue, idle labs), milestones across {scope}, the roadmap's next stage \
and exactly what blocks it. How long until the next stage at this pace?
4. Base health: sites standing still (base[].health in bot_live.json) and why; mines and patches running out \
(ore_outlook, upkeep); power headroom; fluids; repeated repairs; build loops.
5. Planner quality: overseer, assessor and strategist notes. Did their orders help, and were they cheap?
6. Run state: the "game" field. Is the bot playing and the game client open?
For EVERY finding, also confirm it in the data, find its cause, and decide whether it is noise or a real problem. \
Look for what the findings do not cover: rework instead of growth, the same problem in another form, decisions \
that will block a later stage (oil, blue science, the silo), resources running out, waste.

Verdicts:
- "ok": only when, after all six checks, nothing you found is worth a self-upgrade (say why for each finding in \
"analysis"). Expect this to be rare.
- "problems": anything real, even while it progresses: a systemic issue, a loop, wasted game time, an unneeded \
detour, a stage that will block, a clear improvement worth a code change. The analysis and plan appear in the \
monitor's Upgrades tab for organizer approval.
- "stuck": it cannot recover by itself (no progress, its own recovery failing, the process died). "certain": true \
only if you would bet on it.
- "unsure": you could not tell from the data; you are asked again in {unsure} minutes.

For "problems" and "stuck", "findings" is an ordered array with one object per problem. Each object has a short \
"title" and a markdown "description" containing: 1. Symptom. 2. Evidence (packet fields, events, log lines, numbers). \
3. Root cause in the code (file, function; verify it with read_file/search_code). 4. Why it is systemic: where else \
this class of failure bites, and why a narrow patch would not be a real fix. 5. Plan: the exact bot-side changes \
(files, functions, what changes). 6. Risk. "analysis" remains a concise overall review; "improvements" remains the \
ranked summary. Fixes belong in the bot (bots/): the point is to beat the stock game, so never propose changing the \
game, the server's rules or the scenario (arena/, lua/, config/) to make it easier. Do not change any files.

Answer with ONLY one JSON object, nothing around it:
{{"verdict": "ok"|"problems"|"stuck"|"unsure", "certain": true|false, "title": "<= 60 chars", \
"summary": "<= 200 chars, shown in the monitor", "analysis": "brief overall markdown", \
"findings": [{{"title": "short problem name", "description": "markdown: symptom, evidence, root cause, systemic impact, exact fix plan, risk"}}], \
"improvements": ["the 1-3 changes that would save the most game time, best first, one line each: even with ok"]}}"""

POSTMORTEM_PROMPT = """Produce a postmortem of the complete run below. This is a stopped or completed run:
do not propose game, server, scenario or balance changes. Verify every finding against the packet and code.

## Run packet
{packet}

Return ONLY the same JSON shape used for watchdog reviews:
{{"verdict":"problems"|"stuck"|"unsure"|"ok","certain":true|false,"title":"<= 60 chars",
"summary":"<= 200 chars","analysis":"markdown","improvements":["1-3 ordered bot-side changes"]}}

In "analysis", use these headings:
1. Executive summary
2. Timeline and major phases
3. Findings ordered by game-time cost
4. Root causes in code
5. Ranked improvements
6. Reproduction and validation plan
7. Residual risks

For each finding include symptom, evidence with packet fields and run-event numbers, the exact code root cause,
why the issue is systemic, the exact bot-side fix, and the smallest test that proves it. Distinguish confirmed
facts from hypotheses. Include failed approaches and misleading symptoms where relevant. Use "ok" only if no
code-worthy systemic problem was found."""

FIX_PROMPT = """The watchdog paused the bot's run {run_id} for a self-upgrade. The run is saved and stopped. \
The organizer selected and approved exactly one watchdog finding. Do not fix, edit, or broaden the work to any \
other finding from the same review.

## Current run packet
{packet}

## The one selected problem
### {finding_title}

{finding_description}

## Organizer's instructions
{text}

## What to do
Use read_file/search_code to confirm root cause; use read_file's start_line and end_line to read targeted ranges in \
long files. Use replace_text/create_test to make the approved changes, and run_tests \
for relevant tests. These tools enforce that edits are limited to bots/, tests/ and docs/, and tests are restricted \
to tests/test_*.py. You have no shell, git, stream, arena, lua or secrets access. Never start a real Factorio game.
After at most 32 tool calls, stop inspecting and return ONLY the required JSON fix result.
Only make changes covered by the approved plan and organizer's instructions. If the real fix needs another subsystem, \
a larger redesign, a deletion or anything not approved, stop with "needs_approval" set and describe exactly what you \
need and why. The changes will be discarded until that scope is approved.
Fix the systemic cause, not only this instance, and add or update focused tests. Do not commit: after a successful \
test run the watchdog verifies and commits your allowed changes locally, including any affected submodule. \
It does not push commits.
Decide whether the run should restart from scratch or continue from its save. The goal is steady, recoverable progress, not the fastest finish. Do not leave the bot untangling the same mess for hours. \
Restart when the base is badly tangled (lots of broken, walled-in or churned sites, routing failures piling up), when \
untangling would take longer than rebuilding to the same point, or when the fix only helps early-game decisions the \
run is already past. Continue when the base is basically \
sound and the fix lets it move forward right away. Use the packet's base, upkeep, hints, milestones and their times \
to judge this, and weigh how long it took to reach this point.

Answer with ONLY one JSON object, nothing around it:
{{"fixed": true|false, "restart": true|false, "restart_reason": "one or two sentences: why restart or continue", \
"needs_approval": null or "what you want to change beyond the plan, and why", \
"summary": "<= 250 chars for the monitor", "report": "markdown: root cause, what changed (files and functions), why it \
generalizes, tests run and their results, what to watch after resuming"}}"""


# ------------------------------------------------------------------ the loop

def _result_marker(run: Path) -> tuple[int, int, int] | None:
    try:
        stat = (run / "result.json").stat()
    except FileNotFoundError:
        return None
    return stat.st_mtime_ns, stat.st_ctime_ns, stat.st_size


class Watchdog:
    def __init__(self, a):
        self.a = a
        self.runs = Runs(RUNS)
        self.prev: dict[str, dict] = {}          # run id -> the packet of its previous review
        self.active_tasks = 0
        self.pending_review = False
        self.reviewing = False
        self.review_paused = False
        self.paused_review_seconds: float | None = None
        self.wake = threading.Event()
        self.first_review_pending = a.now
        self.next_check = time.time() + (0 if a.now else a.interval * 60)
        self.schedule_revision = 0

    def reset_review_interval(self, minutes: float) -> None:
        d = self.playing_run()
        active = getattr(self.a, "always", False) or bool(d and _running(d))
        with LOCK:
            self.a.interval = minutes
            self.schedule_revision += 1
            self.first_review_pending = False
            if self.review_paused:
                self.paused_review_seconds = minutes * 60
                self.next_check = None
            elif self.reviewing or not active:
                self.next_check = None
            else:
                self.next_check = time.time() + minutes * 60
            next_check = self.next_check
        write_status(next_check=(
            datetime.fromtimestamp(next_check, timezone.utc).isoformat(timespec="seconds")
            if next_check is not None else None
        ))
        self.wake.set()
        log(f"watchdog: review interval reset to {minutes:g} min")

    def sync_review_schedule(self) -> bool:
        """Schedule reviews only while the newest run is active."""
        if self.review_paused:
            return False
        d = self.playing_run()
        if not getattr(self.a, "always", False) and not (d and _running(d)):
            with LOCK:
                self.next_check = None
            write_status(next_check=None)
            return False
        with LOCK:
            if self.next_check is None:
                delay = 0 if self.first_review_pending else self.a.interval * 60
                self.next_check = time.time() + delay
        return True

    def pause_review_schedule(self) -> None:
        with LOCK:
            if self.review_paused:
                return
            self.paused_review_seconds = (
                max(0, self.next_check - time.time()) if self.next_check is not None else None
            )
            self.next_check = None
            self.review_paused = True
        write_status(next_check=None)

    def resume_review_schedule(self) -> None:
        with LOCK:
            if not self.review_paused:
                return
            remaining = self.paused_review_seconds
            self.next_check = time.time() + remaining if remaining is not None else None
            self.paused_review_seconds = None
            self.review_paused = False
            next_check = self.next_check
        write_status(next_check=(
            datetime.fromtimestamp(next_check, timezone.utc).isoformat(timespec="seconds")
            if next_check is not None else None
        ))

    def request_review(self) -> str | None:
        d = self.playing_run()
        if d is None or not _running(d):
            return "No active run is available to review."
        alerts = [a for a in load_alerts() if a.get("run_id") == d.name
                  and a.get("status") in ("open", "answered", "fixing")]
        if any(a["status"] != "open" or a.get("kind") not in ("problems", "stuck") for a in alerts):
            return "An upgrade or approval is pending; resolve it before reviewing."
        if stats().get("upgrading"):
            return "An upgrade is in progress."
        with LOCK:
            if self.pending_review or self.reviewing or self.active_tasks:
                return "The watchdog is busy."
            self.pending_review = True
        self.wake.set()
        return None

    def review_due(self) -> None:
        with LOCK:
            if self.review_paused:
                return
            manual = self.pending_review
            due = manual or (self.next_check is not None and time.time() >= self.next_check)
            if not due:
                return
            self.pending_review = False
            self.reviewing = True
            self.first_review_pending = False
            schedule_revision = self.schedule_revision
        minutes = self.a.unsure_interval
        try:
            verdict = self.review(force=manual)
            minutes = self.a.unsure_interval if verdict == "unsure" else self.a.interval
        finally:
            with LOCK:
                self.reviewing = False
                if self.schedule_revision != schedule_revision:
                    minutes = self.a.interval
                self.next_check = time.time() + minutes * 60
                next_check = self.next_check
            write_status(next_check=datetime.fromtimestamp(next_check, timezone.utc).isoformat(timespec="seconds"))

    def begin_task(self) -> None:
        with LOCK:
            self.active_tasks = getattr(self, "active_tasks", 0) + 1

    def end_task(self) -> None:
        with LOCK:
            self.active_tasks = max(0, getattr(self, "active_tasks", 0) - 1)

    def is_busy(self) -> bool:
        with LOCK:
            if getattr(self, "active_tasks", 0):
                return True
        return bool(stats().get("upgrading"))

    def playing_run(self) -> Path | None:
        """The newest run, even if its bot is stopped or has written a result.

        `latest()` can prefer an older run that is still marked as playing. Reviews must follow the
        most recently created game, because that is the game the user expects to have evaluated.
        """
        dirs = getattr(self.runs, "dirs", None)
        if callable(dirs):
            rows = dirs()
            return rows[0] if rows else None
        return self.runs.latest()

    def review(self, alert: bool = True, force: bool = False) -> str:
        self.begin_task()
        try:
            return self._review(alert, force)
        finally:
            self.end_task()

    def _review(self, alert: bool = True, force: bool = False) -> str:
        d = self.playing_run()
        if d is None:
            write_status(last_check=now_iso(), last_verdict="ok", note="no run is playing")
            log("review: no run is playing")
            return "idle"
        open_ = [x for x in load_alerts()
                 if x["status"] in ("open", "answered", "fixing") and x.get("run_id") == d.name]
        if open_ and alert and (not force or any(
                x["status"] != "open" or x.get("kind") not in ("problems", "stuck") for x in open_)):
            log(f"review skipped: alert {open_[-1]['id']} is still waiting for you")
            return "waiting"
        full_run = getattr(self.a, "full_run", False)
        p = packet(d, self.a.interval * 60, self.prev.get(d.name), full_run=full_run)
        p["game"] = {"playing": bool(d and _running(d)), "game_client_running": factorio_running()}
        REVIEWS.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y%m%d-%H%M%S")
        pp = REVIEWS / f"{stamp}-{d.name}-packet.json"
        pp.write_text(json.dumps(p, indent=2, default=str), encoding="utf-8")
        log(f"review: {d.name} at game minute {p['game_minute']}, flags: {p['flags'] or 'none'}")
        scope = "the entire game" if full_run else f"the last {round(self.a.interval)} minutes"
        state = {"originals": {}, "changed": set(), "tests_run": False, "tests_passed": False}
        out = run_copilot(REVIEW_PROMPT.format(packet=json.dumps(p, indent=2, default=str), scope=scope,
                                               unsure=self.a.unsure_interval),
                          self.a.model, edits=False, state=state, max_turns=COPILOT_REVIEW_TURNS,
                          timeout_seconds=COPILOT_REQUEST_TIMEOUT_SECONDS,
                          answer_log=d if os.environ.get("FACTORIOAI_STORE_LLM_ANSWERS") == "1" else None,
                          role="watchdog-review")
        write_status(last_review_usage=state.get("usage"), last_review_model=self.a.model or COPILOT_WATCHDOG_MODEL)
        out["usage"] = state.get("usage")
        out["usage_turns"] = state.get("usage_turns")
        out["usage_role"] = "watchdog-review"
        out["usage_model"] = self.a.model or COPILOT_WATCHDOG_MODEL
        if "error" not in out and out.get("verdict") in ("problems", "stuck"):
            out["findings"] = _review_findings(out)
        (REVIEWS / f"{stamp}-{d.name}-verdict.json").write_text(json.dumps(out, indent=2), encoding="utf-8")
        self.prev[d.name] = p
        if "error" in out:
            log("review failed:", out["error"])
            write_status(last_check=now_iso(), last_verdict="unsure", note="review failed: " + out["error"][:150])
            return "unsure"
        verdict = out.get("verdict", "unsure")
        log(f"verdict: {verdict} (certain={out.get('certain')}) {out.get('title', '')} -- {out.get('summary', '')}")
        for k, imp in enumerate(out.get("improvements") or [], 1):
            log(f"  improvement {k}: {clip(str(imp), 240)}")
        write_status(last_check=now_iso(), last_verdict=verdict, note=out.get("summary", "")[:200])
        if alert and (verdict == "problems" or (verdict == "stuck" and out.get("certain"))):
            kind = "stuck" if verdict == "stuck" else "problems"
            title = out.get("title") or ("Bot is stuck" if kind == "stuck" else "Problems in the run")
            open_ = [a for a in load_alerts() if a.get("run_id") == d.name and a.get("kind") in ("problems", "stuck")
                     and a.get("status") == "open"]
            if open_:
                update_alert(open_[-1]["id"], kind=kind, title=title[:80], summary=(out.get("summary") or "")[:300],
                             analysis=out.get("analysis") or "", findings=out.get("findings") or [],
                             updated=now_iso(), usage=out.get("usage"), usage_turns=out.get("usage_turns"),
                             usage_role=out.get("usage_role"), usage_model=out.get("usage_model"))
            else:
                new_alert(d.name, kind, title, out.get("summary") or "", out.get("analysis") or "",
                          findings=out.get("findings") or [], usage=out.get("usage"),
                          usage_turns=out.get("usage_turns"), usage_role=out.get("usage_role"),
                          usage_model=out.get("usage_model"))
        if verdict == "problems":
            return "ok"                               # the organizer decides; the next review comes on schedule
        return verdict if verdict != "stuck" or out.get("certain") else "unsure"

    def handle_replies(self) -> None:
        for al in load_alerts():
            if al["status"] != "answered":
                continue
            decision, text = al["reply"]["decision"], al["reply"].get("text") or ""
            d = self.runs.find(al["run_id"])
            if decision == "run":
                if al.get("kind") in ("resume", "failed", "approval") and d is not None \
                        and not al.get("run_active"):
                    restart = bool(al.get("restart"))
                    if re.search(r"\brestart\b", text, re.I):
                        restart = True
                    elif re.search(r"\bcontinue\b", text, re.I):
                        restart = False
                    self._answering = al["id"]
                    try:
                        update_alert(al["id"], status="closed",
                                     result=self.start_fresh(d) if restart else self.resume(d))
                    finally:
                        self._answering = None
                else:
                    update_alert(al["id"], status="closed", result="Left running. Next review in an hour.")
                    log(f"{al['id']}: left running")
            elif decision == "fix" and d is not None:
                self.fix(al, d, text)
            else:
                update_alert(al["id"], status="closed", result="run folder not found; nothing done")

    def fix(self, al: dict, d: Path, text: str) -> None:
        self.begin_task()
        finding_id = (al.get("reply") or {}).get("finding_id")
        try:
            update_alert(al["id"], status="fixing")
            if finding_id:
                update_finding_status(al["id"], finding_id, "fixing")
            self.pause_review_schedule()
            st = stats()
            stats(upgrades=st["upgrades"] + 1, upgrading=True)   # the screen shows "Self-upgrade #n" while it works
            try:
                self._fix(al, d, text)
            except Exception:
                if finding_id:
                    update_finding_status(al["id"], finding_id, "failed")
                raise
            else:
                if finding_id:
                    current = _json(alert_path(al["id"])) or {}
                    selected = next((f for f in current.get("findings") or []
                                     if f.get("id") == finding_id), None)
                    if current.get("status") == "closed" and selected and selected.get("status") == "fixing":
                        update_finding_status(al["id"], finding_id, "failed")
            finally:
                stats(upgrading=False)
        finally:
            self.end_task()
            self.resume_review_schedule()

    def _fix(self, al: dict, d: Path, text: str) -> None:
        finding_id = (al.get("reply") or {}).get("finding_id")
        finding = next((f for f in al.get("findings") or []
                        if isinstance(f, dict) and f.get("id") == finding_id), None) if finding_id else None
        if finding_id and finding is None:
            message = "The selected watchdog finding is missing; no code changes were made."
            update_alert(al["id"], status="closed", result=message)
            new_alert(d.name, "failed", "Self-upgrade cancelled: finding missing", message, message,
                      run_active=_running(d), can_resume=bool([s for s in saves(d) if s["complete"]]))
            return
        finding_title = finding.get("title", "") if finding else al["title"]
        finding_description = finding.get("description", "") if finding else al["analysis"]
        dirty = _upgrade_worktree_error(ROOT)
        if dirty:
            update_alert(al["id"], status="closed", result=dirty)
            new_alert(d.name, "failed", "Self-upgrade paused: worktree not clean", dirty,
                      "No files were changed. Commit or stash existing bot, test and docs changes, then approve another fix.",
                      run_active=_running(d), can_resume=bool([s for s in saves(d) if s["complete"]]))
            return
        was_running = _running(d)
        if was_running:
            log(f"{al['id']}: stopping the run (it saves at its next safe point)")
            request = request_control(d, "stop")
            if not request.get("ok"):
                update_alert(al["id"], status="closed", result=request.get("error", "Could not stop the run"))
                new_alert(d.name, "failed", "Could not stop the run", request.get("error", "stop request failed"),
                          "No code changes were made. Let the run continue or try fixing again.",
                          run_active=_running(d), can_resume=bool([s for s in saves(d) if s["complete"]]))
                return
            t0 = time.time()
            while _running(d) and time.time() - t0 < 15 * 60:
                time.sleep(5)
        if _running(d):
            message = "The run did not stop within 15 minutes; Copilot was not allowed to edit the code."
            update_alert(al["id"], status="closed", result=message)
            new_alert(d.name, "failed", "Self-upgrade cancelled: run still active", message, message,
                      run_active=True, can_resume=bool([save for save in saves(d) if save["complete"]]))
            return
        complete = [save for save in saves(d) if save["complete"]]
        if was_running and not complete:
            message = "No complete save is available; Copilot was not allowed to edit the code."
            update_alert(al["id"], status="closed", result=message)
            new_alert(d.name, "failed", "Self-upgrade cancelled: no save", message, message,
                      run_active=False, can_resume=False)
            return
        can_resume = bool(complete)
        log(f"{al['id']}: Copilot is fixing (run stopped"
            + (" and saved)" if can_resume else "; no complete save)"))
        run_option = "resume the run unchanged" if can_resume else "start a fresh run"
        state = {"originals": {}, "changed": set(), "tests_run": False, "tests_passed": False}
        current_packet = packet(d, self.a.interval * 60, self.prev.get(d.name))
        out = run_copilot(FIX_PROMPT.format(run_id=d.name, packet=json.dumps(current_packet, indent=2, default=str),
                                            finding_title=finding_title, finding_description=finding_description,
                                            text=text or "(no extra instructions)"),
                          self.a.model, edits=True, state=state, max_turns=COPILOT_FIX_TURNS,
                          timeout_seconds=COPILOT_REQUEST_TIMEOUT_SECONDS,
                          answer_log=d if os.environ.get("FACTORIOAI_STORE_LLM_ANSWERS") == "1" else None,
                          role="watchdog-fix")
        fix_usage = state.get("usage")
        fix_usage_turns = state.get("usage_turns")
        fix_usage_model = self.a.model or COPILOT_WATCHDOG_MODEL
        out["usage"] = fix_usage
        out["usage_turns"] = fix_usage_turns
        out["usage_role"] = "watchdog-fix"
        out["usage_model"] = fix_usage_model
        usage_details = {
            "usage": fix_usage,
            "usage_turns": fix_usage_turns,
            "usage_role": "watchdog-fix",
            "usage_model": fix_usage_model,
        }
        (REVIEWS / f"{time.strftime('%Y%m%d-%H%M%S')}-{d.name}-fix.json").write_text(json.dumps(out, indent=2),
                                                                                     encoding="utf-8")
        update_alert(al["id"], usage=fix_usage, usage_turns=fix_usage_turns,
                     usage_role="watchdog-fix", usage_model=fix_usage_model)
        if "error" in out:
            _restore_copilot_changes(ROOT, state)
            update_alert(al["id"], status="closed", result="Fix session failed: " + out["error"][:300])
            new_alert(d.name, "failed", "Fix session failed", out["error"][:200],
                      f"The fix session did not finish.\n\n```\n{out.get('raw') or out['error']}\n```\n\n"
                      f"Copilot's uncommitted edits were discarded. Fix it = retry with your text. "
                      f"Let it run = {run_option}.", can_resume=can_resume, restart=not can_resume,
                      **usage_details)
            return
        update_alert(al["id"], status="closed", result=out.get("summary", ""))
        if out.get("needs_approval"):
            _restore_copilot_changes(ROOT, state)
            new_alert(d.name, "approval", "Needs your OK: " + (out.get("summary") or "a bigger change")[:60],
                      str(out["needs_approval"])[:280],
                      f"## Asks to change, beyond what you approved\n{out['needs_approval']}\n\n"
                      f"## What it found so far\n{out.get('report') or ''}\n\n---\n"
                      "Copilot's uncommitted edits were discarded. Fix it = approve this (add limits in the text). "
                      f"Let it run = no; {run_option}.", can_resume=can_resume, restart=not can_resume,
                      **usage_details)
            return
        if not out.get("fixed"):
            _restore_copilot_changes(ROOT, state)
            new_alert(d.name, "failed", "Could not fix it: needs you", out.get("summary", ""),
                      (out.get("report") or "Copilot did not complete the approved fix.")
                      + f"\n\nUncommitted edits were discarded. Fix it = another round with your text; "
                      f"Let it run = {run_option}.", can_resume=can_resume, restart=not can_resume,
                      **usage_details)
            return
        number = stats()["upgrades"]
        commit, commit_error = _commit_copilot_fix(ROOT, state, number, out.get("summary", ""), out.get("report", ""))
        if commit_error:
            if state.get("commit_attempted"):
                new_alert(d.name, "failed", "Self-upgrade needs Git recovery", commit_error,
                          f"{commit_error}\n\nA commit may have been created. Changes were preserved; inspect "
                          "the parent and submodule Git status and complete recovery before retrying or resuming.",
                          can_resume=False, **usage_details)
            else:
                _restore_copilot_changes(ROOT, state)
                new_alert(d.name, "failed", "Self-upgrade not committed", commit_error,
                          f"{commit_error}\n\nCopilot's uncommitted edits were discarded. Fix it = retry after resolving "
                          f"the cause; Let it run = {run_option}.", can_resume=can_resume, restart=not can_resume,
                          **usage_details)
            return
        out["report"] = (out.get("report") or "") + f"\n\nCommitted on the current branch as `{commit}`."
        if state.get("submodule_commits"):
            out["report"] += "\n\nSubmodule commits are local and must be published before the parent commit."
        if finding_id:
            update_finding_status(al["id"], finding_id, "fixed")
        restart = not can_resume or bool(out.get("restart"))
        how = "start a fresh run (new run number)" if restart else "continue this run from its save"
        title = f"Fix ready: {'restart' if restart else 'continue'} the run?"
        reason = "No complete save is available." if not can_resume else out.get("restart_reason") or ""
        choices = ('Write "restart" or "continue" in the text to override. ' if can_resume else
                   "The run cannot be continued without a complete save. ")
        new_alert(d.name, "resume", title, out.get("summary", ""),
                  (out.get("report") or "")
                  + f"\n\n## Restart or continue\n**Recommendation: {how}.** {reason}\n\n---\n"
                  f"Let it run = {how}, then back to Live. {choices}Fix it = another round with your text.",
                  can_resume=can_resume, restart=restart, **usage_details)
        update_alert(al["id"], restart=restart)

    def start_fresh(self, d: Path, quiet: bool = False) -> str:
        """A new run with the same settings (task, bot, map seed) as run d: a new run number on the overlay."""
        argv = [a for a in ((_json(d / "launch.json") or {}).get("argv") or []) if isinstance(a, str)]
        if "--seed" in argv:                       # every fresh run gets a new map
            i = argv.index("--seed")
            del argv[i:i + 2]
        seed, vetted = pick_seed()
        argv += ["--seed", str(seed)]
        if "local-run" not in argv:
            return "No launch.json for this run: start the new run by hand."
        if _running(d):
            request_control(d, "stop")
        WATCH.mkdir(parents=True, exist_ok=True)
        log_path = WATCH / f"fresh-{time.strftime('%Y%m%d-%H%M%S')}.log"
        flags = HIDDEN
        with open(log_path, "ab") as fh:
            python = _system_python_command("fastapi", "yaml", "httpx", "copilot")
            if python is None:
                log("could not start fresh run: system Python with watchdog dependencies is unavailable")
                return "Could not start a fresh run: system Python is unavailable."
            subprocess.Popen([*python, "-c", "import sys; from arena.cli import main; main(sys.argv[1:])",
                              *argv, "--monitor", "0"], cwd=str(ROOT), stdout=fh, stderr=subprocess.STDOUT,
                             stdin=subprocess.DEVNULL, **flags)
        self.check_comeback("starting a fresh run", d.name, fresh=True, alert_id=self._answering)
        log(f"started a fresh run like {d.name} on seed {seed} ({'checked' if vetted else 'unchecked'} map, "
            f"log {log_path.name})")
        return f"Started a fresh run on a new map (seed {seed})."

    def resume(self, d: Path, quiet: bool = False) -> str:
        done = [s for s in saves(d) if s["complete"]]
        if not done:
            return "No complete save to resume from: start it by hand."
        last = max(done, key=lambda s: s["minute"] or 0)
        previous_result = _result_marker(d)
        r = request_resume(d, last["name"])
        if not r.get("ok"):
            return "Resume failed: " + r.get("error", "?")
        log(f"resumed {d.name} from {last['name']}")
        self.check_comeback(f"resuming {d.name}", d.name, fresh=False, alert_id=self._answering,
                            previous_result=previous_result)
        return f"Resumed from {last['name']} (game minute {last['minute']})."

    # ---- monitor and run restart

    _answering: str | None = None             # the alert a restart answers, for its check result

    # ---- after a restart: check that everything really came back

    def check_comeback(self, label: str, old: str, fresh: bool, alert_id: str | None = None,
                       deadline_s: float = 6 * 60, previous_result: tuple[int, int, int] | None = None) -> None:
        """Runs in the background after a resume or a fresh run. Within the deadline, every part must be back:
        the bot playing and the game server up. All fine: a quiet line in the log (and on the alert it answers).
        Anything missing: an alert to the phone that says what didn't come back."""
        threading.Thread(target=self._check_comeback, args=(label, old, fresh, alert_id, deadline_s, previous_result),
                         daemon=True).start()

    def comeback_state(self, old: str, fresh: bool) -> dict:
        d = self.runs.latest()
        ok = {"run": bool(d) and (d.name != old if fresh else d.name == old)}
        ok["bot playing"] = bool(ok["run"] and _running(d))
        meta = (_json(d / "meta.json") or {}) if d else {}
        port = int((meta.get("backend") or {}).get("spectator_port_udp") or 34300)
        cid = _run(["docker", "ps", "--filter", f"publish={port}/udp",
                    "--format", "{{.ID}}"]).strip().split("\n")[0]
        ok["game server up"] = bool(cid and " " not in cid)
        ok["_run_id"] = d.name if d else None
        return ok

    def _check_comeback(self, label: str, old: str, fresh: bool, alert_id: str | None, deadline_s: float,
                        previous_result: tuple[int, int, int] | None = None) -> None:
        t0, state = time.time(), {}
        while time.time() - t0 < deadline_s:
            time.sleep(15)
            d = self.runs.latest()
            if d and (d.name != old if fresh else d.name == old):
                marker = _result_marker(d)
                if marker is not None and (fresh or marker != previous_result):
                    result = _json(d / "result.json") or {}
                    if result.get("status") in ("finished", "void"):
                        reason = result.get("end_reason") or "unknown reason"
                        message = f"The game stopped after {label}: {reason}. Comeback checks stopped."
                        log(f"check: {message}")
                        new_alert(d.name, "check", f"After {label}: game stopped", message,
                                  message + "\n\nCheck the run's result and newest log for details.",
                                  run_active=False)
                        return
            state = self.comeback_state(old, fresh)
            if all(v for k, v in state.items() if not k.startswith("_")):
                parts = ", ".join(k for k in state if not k.startswith("_"))
                log(f"check: {label} came back fine after {int(time.time() - t0)} s ({parts})")
                write_status(note=f"{label}: everything came back fine")
                if alert_id:
                    a = _json(alert_path(alert_id)) or {}
                    update_alert(alert_id, result=(a.get("result") or "") + f" Checked: {parts}, all fine.")
                return
        missing = [k for k, v in state.items() if not k.startswith("_") and not v]
        fine = [k for k, v in state.items() if not k.startswith("_") and v]
        log(f"check: {label} did NOT fully come back: missing {missing}")
        run_id = state.get("_run_id") or old
        new_alert(run_id, "check", f"After {label}: {', '.join(missing)[:50]} missing",
                  f"{int(deadline_s // 60)} min after {label}, not back: {', '.join(missing)}.",
                  f"## What didn't come back\n" + "\n".join(f"- {m}" for m in missing)
                  + ("\n\n## What did\n" + "\n".join(f"- {f}" for f in fine) if fine else "")
                  + "\n\nLogs: `runs/watch/watchdog.log`, the run's newest `*.log`, `runs/watch/fresh-*.log`."
                  "\n\n---\nFix it = Claude looks into it (with your text). Let it run = leave it as it is.")

    def _wait_run_end(self, d: Path) -> None:
        t0 = time.time()
        while _running(d) and time.time() - t0 < 15 * 60:
            time.sleep(10)
        log(f"bot run {d.name} " + ("saved and stopped" if not _running(d) else "still runs after 15 min: check it"))

    def start_game(self, fresh: bool = False) -> str:
        """Resume the newest stopped run or start a fresh run from the saved launch settings."""
        d = self.runs.latest()
        if d is None:
            return "no earlier run to copy the settings from: start the first run by hand"
        if _running(d):
            ctl = _json(d / "control.json") or {}
            if ctl.get("cmd") == "stop" and time.time() - ctl.get("at", 0) < 15 * 60:
                # still saving after a stop: carry on as soon as that save is done
                threading.Thread(target=self._start_after_stop, args=(d,), daemon=True).start()
                return "the bot is still saving; it carries on as soon as that is done"
            return "the bot is already playing"
        if fresh:                                   # a new game was asked for: new map, from scratch
            return self.start_fresh(d, quiet=True)
        result = _json(d / "result.json") or {}
        done = [sv for sv in saves(d) if sv["complete"]]
        newest = max(done, key=lambda sv: sv["minute"] or 0) if done else None
        # a stopped run ends with a "stop" save; a finished run (rocket, give-up) has none to carry on
        if newest and newest.get("kind") == "stop" and result.get("end_reason") in (None, "ended_by_team"):
            return self.resume(d, quiet=True)
        return self.start_fresh(d, quiet=True)

    def _fresh_after_stop(self, d: Path) -> None:
        t0 = time.time()
        while _running(d) and time.time() - t0 < 10 * 60:
            time.sleep(5)
        log("game: " + self.start_fresh(d, quiet=True))

    def _start_after_stop(self, d: Path) -> None:
        t0 = time.time()
        while _running(d) and time.time() - t0 < 10 * 60:
            time.sleep(5)
        log("game: " + self.start_game())

    def stop_game(self) -> str:
        d = self.runs.latest()
        if d is None or not _running(d):
            return "the bot was not playing"
        r = request_control(d, "stop")
        log(f"the bot saves and stops ({r.get('note') or r.get('error')})")
        return "the bot saves and stops at its next safe point"

    def loop(self) -> None:
        log(f"watchdog: reviews every {self.a.interval} min")
        stats()
        while True:
            try:
                self.begin_task()
                try:
                    self.handle_replies()                       # your answers are handled
                finally:
                    self.end_task()
                if self.sync_review_schedule():
                    self.review_due()
            except Exception as exc:  # noqa: BLE001 - one bad pass must not end the watch
                log("watchdog error:", repr(exc)[:300])
            self.wake.wait(5)
            self.wake.clear()


# ------------------------------------------------------------------ phone API

def token() -> str:
    if not TOKEN_FILE.exists():
        TOKEN_FILE.parent.mkdir(parents=True, exist_ok=True)
        TOKEN_FILE.write_text(pysecrets.token_urlsafe(32), encoding="utf-8")
    return TOKEN_FILE.read_text(encoding="utf-8").strip()


def status_body(runs: Runs, wd: "Watchdog | None" = None) -> dict:
    s = _json(STATUS) or {}
    d = wd.playing_run() if wd and hasattr(wd, "runs") else runs.latest()
    live = (_json(d / "bot_live.json") or {}) if d else {}
    meta = (_json(d / "meta.json") or {}) if d else {}
    result = (_json(d / "result.json") or {}) if d else {}
    total = len(((meta.get("task_config") or {}).get("score") or {}).get("milestones", [])) or 1
    gm = live.get("game_minute") or 0
    live_age = time.time() - float(live.get("updated") or 0)
    playing = bool(
        d
        and not result
        and live.get("status") in ("playing", "starting")
        and live_age < 30
    )
    with LOCK:
        reviewing = bool(wd and (getattr(wd, "reviewing", False) or getattr(wd, "pending_review", False)))
        review_paused = bool(wd and getattr(wd, "review_paused", False))
        next_check = getattr(wd, "next_check", None) if wd else None
    return {"run_id": d.name if d else None, "pid": os.getpid(), "root": str(ROOT),
            "busy": bool(wd and wd.is_busy()),
            "reviewing": reviewing,
            "review_paused": review_paused,
            "interval_minutes": wd.a.interval if wd and hasattr(wd, "a") else None,
            "model": (wd.a.model or COPILOT_WATCHDOG_MODEL) if wd and hasattr(wd, "a") else None,
            "last_review_usage": s.get("last_review_usage"), "last_review_model": s.get("last_review_model"),
            "game_time": f"{int(gm // 60)}:{int(gm % 60):02d}:{int(gm * 60 % 60):02d}",
            "rocket_pct": round(100 * len(live.get("milestones") or {}) / total, 1),
            "playing": playing, "last_check": s.get("last_check"),
            "last_verdict": s.get("last_verdict", "ok"),
            "next_check": datetime.fromtimestamp(next_check, timezone.utc).isoformat(timespec="seconds")
            if d and next_check and not reviewing else None, "note": s.get("note", "")}


def make_handler(runs: Runs, tok: str, wd: "Watchdog | None" = None):
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _send(self, code: int, obj) -> None:
            body = json.dumps(obj, default=str).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _authed(self) -> bool:
            got = (self.headers.get("Authorization") or "").removeprefix("Bearer ").strip()
            if hmac.compare_digest(got.encode(), tok.encode()):
                return True
            self._send(401, {"error": "bad or missing token"})
            return False

        def do_GET(self):  # noqa: N802
            if not self._authed():
                return
            path, _, q = self.path.partition("?")
            if path == "/api/status":
                try:
                    return self._send(200, status_body(runs, wd))
                except Exception as exc:  # noqa: BLE001
                    return self._send(500, {"error": str(exc)[:200]})
            if path == "/api/alerts":
                which = "all" if "status=all" in q else "open"
                al = load_alerts()
                return self._send(200, {"alerts": al if which == "all" else [a for a in al if a["status"] == "open"]})
            m = re.fullmatch(r"/api/alerts/([0-9a-f-]{10,40})", path)
            if m and (a := _json(alert_path(m.group(1)))):
                return self._send(200, a)
            self._send(404, {"error": "not found"})

        def do_POST(self):  # noqa: N802
            if not self._authed():
                return
            path = self.path.partition("?")[0]
            if path == "/api/review":
                if wd is None:
                    return self._send(503, {"error": "Watchdog scheduler is unavailable."})
                error = wd.request_review()
                return self._send(409 if error else 202, {"error": error} if error else {"ok": True})
            try:
                n = min(int(self.headers.get("Content-Length") or 0), 8192)
                body = json.loads(self.rfile.read(n) or b"{}")
            except ValueError:
                return self._send(400, {"error": "body must be JSON"})
            if path == "/api/schedule":
                if wd is None:
                    return self._send(503, {"error": "Watchdog scheduler is unavailable."})
                minutes = body.get("interval_minutes") if isinstance(body, dict) else None
                if (isinstance(minutes, bool) or not isinstance(minutes, (int, float))
                        or not 1 <= minutes <= 1440 or not math.isfinite(minutes)):
                    return self._send(400, {"error": "interval_minutes must be between 1 and 1440."})
                wd.reset_review_interval(float(minutes))
                return self._send(200, {"ok": True, "interval_minutes": minutes})
            m = re.fullmatch(r"/api/alerts/([0-9a-f-]{10,40})/reply", path)
            if not m:
                return self._send(404, {"error": "not found"})
            decision, text = body.get("decision"), str(body.get("text") or "")[:4000]
            if decision not in ("fix", "run"):
                return self._send(400, {"error": "decision is fix or run"})
            with LOCK:
                a = _json(alert_path(m.group(1)))
                if not a:
                    return self._send(404, {"error": "no such alert"})
                if a["status"] != "open":
                    return self._send(409, {"error": f"already {a['status']}"})
                a.update(status="answered", reply={"decision": decision, "text": text, "at": now_iso()})
                save_alert(a)
            log(f"reply to {a['id']}: {decision} {text[:80]!r}")
            self._send(200, a)
    return H


def serve_api(port: int, wd: "Watchdog | None" = None, host: str = "127.0.0.1") -> None:
    srv = ThreadingHTTPServer((host, port), make_handler(Runs(RUNS), token(), wd))
    write_status(api_port=srv.server_port)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    log(f"watchdog API on {host}:{port} (token in {TOKEN_FILE})")


def postmortem_markdown(d: Path, packet_data: dict, out: dict) -> str:
    meta = _json(d / "meta.json") or {}
    result = _json(d / "result.json") or {}
    title = out.get("title") or f"Postmortem: run {d.name}"
    lines = [
        f"# {title}",
        "",
        f"- Run: `{d.name}`",
        f"- Task: `{meta.get('task') or 'unknown'}`",
        f"- Map: `{meta.get('map') or 'unknown'}`",
        f"- End reason: `{result.get('end_reason') or packet_data.get('end_reason') or 'unknown'}`",
        f"- Verdict: `{out.get('verdict', 'unsure')}`",
        f"- Certain: `{str(bool(out.get('certain'))).lower()}`",
        "",
        "## Summary",
        "",
        str(out.get("summary") or ""),
        "",
        str(out.get("analysis") or ""),
        "",
        "## Ranked improvements",
        "",
    ]
    improvements = out.get("improvements") or []
    if improvements:
        lines.extend(f"{i}. {str(improvement)}" for i, improvement in enumerate(improvements, 1))
    else:
        lines.append("No bot-side improvements were proposed.")
    lines.extend(["", "## Machine evidence", "",
                  f"Generated from the complete packet for `{d.name}`.",
                  "The packet and raw verdict are stored beside the watchdog review artifacts.",
                  ""])
    return "\n".join(lines)


def run_postmortem(d: Path, model: str | None = None) -> dict:
    p = packet(d, 20 * 60, None, full_run=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    REVIEWS.mkdir(parents=True, exist_ok=True)
    pp = REVIEWS / f"{stamp}-{d.name}-postmortem-packet.json"
    pp.write_text(json.dumps(p, indent=2, default=str), encoding="utf-8")
    out = run_copilot(POSTMORTEM_PROMPT.format(packet=json.dumps(p, indent=2, default=str)),
                      model, edits=False, max_turns=COPILOT_REVIEW_TURNS,
                      timeout_seconds=COPILOT_REQUEST_TIMEOUT_SECONDS,
                      answer_log=d if os.environ.get("FACTORIOAI_STORE_LLM_ANSWERS") == "1" else None,
                      role="watchdog-postmortem")
    vp = REVIEWS / f"{stamp}-{d.name}-postmortem-verdict.json"
    vp.write_text(json.dumps(out, indent=2), encoding="utf-8")
    if "error" in out:
        return {"ok": False, "packet": str(pp), "verdict": str(vp), "error": out["error"]}

    rp = d / "postmortem.md"
    rp.write_text(postmortem_markdown(d, p, out), encoding="utf-8")
    return {"ok": True, "packet": str(pp), "verdict": str(vp), "report": str(rp),
            "verdict_value": out.get("verdict"), "title": out.get("title"), "summary": out.get("summary")}


def main() -> None:
    p = argparse.ArgumentParser(description="Periodic Copilot review of the run, including stopped runs, with monitor approvals.")
    p.add_argument("--interval", type=float, default=20, help="minutes between reviews (20)")
    p.add_argument("--unsure-interval", type=float, default=20, help="minutes to the next review after 'unsure'")
    p.add_argument("--model", help=f"Copilot model (default: {COPILOT_WATCHDOG_MODEL})")
    p.add_argument("--port", type=int, default=8740)
    p.add_argument("--phone-api", action="store_true",
                   help="expose the optional token-authenticated phone API on all network interfaces")
    p.add_argument("--now", action="store_true", help="first review right away instead of after one interval")
    p.add_argument("--token", action="store_true", help="print the phone token and exit")
    p.add_argument("--packet", action="store_true", help="print the next review packet and exit")
    p.add_argument("--check-now", action="store_true", help="one review now, print the verdict, never alert")
    p.add_argument("--postmortem", nargs="?", const="latest", metavar="RUN_ID",
                   help="generate a complete Markdown postmortem for a stopped/completed run (default: latest)")
    p.add_argument("--full-run", action="store_true",
                   help="include all available events and actions instead of only the recent review window")
    p.add_argument("--always", action="store_true", help="run reviews even when no game run exists")
    p.add_argument("--reset-counters", action="store_true", help="reset run counters: run #1, 0 upgrades")
    p.add_argument("--vet-seeds", type=int, metavar="N",
                   help="boot random maps until N good ones are in the seed pool (about a minute each)")
    a = p.parse_args()
    if a.vet_seeds:
        if Runs(RUNS).latest() is not None and _running(Runs(RUNS).latest()):
            sys.exit("a run is playing: vet seeds only while no run is playing")
        vet_seeds(a.vet_seeds)
        return
    if a.postmortem:
        runs = Runs(RUNS)
        d = runs.latest() if a.postmortem == "latest" else runs.find(a.postmortem)
        if d is None:
            sys.exit("run not found")
        result = run_postmortem(d, a.model)
        print(json.dumps(result, indent=2))
        return
    if a.reset_counters:
        print(stats(since=datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S"), upgrades=0, upgrading=False, first_run=1))
        return
    if a.token:
        print(token())
        return
    w = Watchdog(a)
    if a.packet or a.check_now:
        d = w.runs.latest()
        if d is None:
            sys.exit("no runs yet")
        if a.packet:
            print(json.dumps(packet(d, a.interval * 60, None, full_run=a.full_run), indent=2, default=str))
            return
        w.playing_run = lambda: d          # review the newest run even if it has finished
        w.a.full_run = a.full_run
        print("verdict:", w.review(alert=False))
        return
    serve_api(a.port, w, "0.0.0.0" if a.phone_api else "127.0.0.1")
    w.loop()


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
