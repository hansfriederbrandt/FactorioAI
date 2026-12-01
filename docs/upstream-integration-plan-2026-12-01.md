# Integration plan: upstream `main` into `dev` (second upgrade)

Based on [upstream-main-gameplay-review-2026-12-01.md](./upstream-main-gameplay-review-2026-12-01.md).

- Upstream baseline already in `dev`: `783378bad1394a571ee3c8c290afaf707ede9d36` (upgrade #1).
- Upstream tip to integrate: `53a5f7cf8957104d88f9b9164f01bccbfe17280e`. `origin/main` and local `main` now match it.
- `dev` tip when written: `2053102`. It adds fork-only work on top of upgrade #1 (repeated-attempt limiter in
  `agenda.py`/`bot.py`, launchers, test runners, growth tests), which must survive.
- Rule: integrate **behavior**, never replace whole files. Every phase ends green before the next starts.
- Snippets marked *(upstream)* are excerpts of `53a5f7c`; marked *(new)* are written for this plan and untested.
  The upstream code has not run in a real game (its own analysis says so), so each phase has a live check.

## Phase 0 - branch and baseline

```powershell
git switch dev
git switch -c integrate/upstream-2
.\.venv\Scripts\python -m pytest -q -m "not slow" 2>&1 | Select-Object -Last 15   # record the pass/fail baseline
git diff 783378bad1394a571ee3c8c290afaf707ede9d36 53a5f7c --stat -- bots tests     # the scope
```

Record the baseline failures; only *new* failures count against a phase. Commit trailer for each phase commit:
`Upstream-Main: 53a5f7cf8957104d88f9b9164f01bccbfe17280e` plus the Copilot co-author trailer, as in upgrade #1.

How to bring code over (choose per phase):

```powershell
# new files, no conflict possible
git checkout upstream/main -- bots/brain/build_order.py bots/brain/oil_zone.py bots/brain/mall.py bots/brain/steam_grow.py

# one upstream commit, applied without committing so it can be resolved and tested
git cherry-pick -n <sha>            # on conflict: resolve, then run the phase tests

# one file's change since the baseline, 3-way merged into dev's version
git diff 783378bad1394a571ee3c8c290afaf707ede9d36 53a5f7c -- bots/brain/agenda.py | git apply --3way
```

`crew.py` (+1519/-105) and `zones.py` (+1741/-112) conflict with dev's growth code in every phase. Resolve by keeping
both sides' behavior; never take a side wholesale.

## Phase 1 - bus and tree safety, with the false-repair fix

Highest value per effort. Commits: `8ae669e` (tree cutting never takes up our buildings; also touches
`automation_bot.py`), `faf1166` (holes in the bus found from the plan), `fb8c8e3` (audit looks along the port item's
whole line). Apply with `git cherry-pick -n`, in that order. `faf1166` may depend on earlier zone commits; if the
cherry-pick pulls in missing helpers, bring those over first (check with `git log 783378b..upstream/main -- bots/brain/zones.py`).

**Do not port `zones.bus_audit` without the following fix.** Why: see the review, "Defect found in upstream main".

### 1a. A look that covers every tile, or no verdict (`bots/brain/gaps.py`) *(new)*

```python
FAMILIES = ("transport-belt", "underground-belt", "splitter")


def family(name: str) -> str:
    """A belt, underground or splitter of any tier is the same piece for 'is it standing'."""
    return next((f for f in FAMILIES if name.endswith(f)), name)


def look_all(crew, tiles) -> list[dict]:
    """Entities on these tiles, looked at in pieces the game's own observe radius covers. The game clips the
    radius to the task's observe_radius (20 by default) without error and stops at 2000 entities; either would
    read as 'not there'. Raises BuildError when any piece cannot be covered: no verdict is better than a false one."""
    tiles = sorted({(math.floor(t[0]), math.floor(t[1])) for t in tiles})
    if not tiles:
        return []
    probe = crew.w.observe(64, x=tiles[0][0] + 0.5, y=tiles[0][1] + 0.5, include=["entities"], belts=True)
    reach = int(probe.get("radius") or 20)
    side = max(4, int((reach - 2) * 1.4))          # a cell's half-diagonal stays inside reach - 2
    cells: dict[tuple[int, int], list[Tile]] = {}
    for t in tiles:
        cells.setdefault((t[0] // side, t[1] // side), []).append(t)
    found: dict[tuple, dict] = {}

    def look(chunk: list[Tile]) -> None:
        xs, ys = [t[0] for t in chunk], [t[1] for t in chunk]
        cx, cy = (min(xs) + max(xs) + 1) / 2, (min(ys) + max(ys) + 1) / 2
        d = crew.w.observe(reach, x=cx, y=cy, include=["entities"], belts=True)
        if d.get("entities_truncated"):
            if len(chunk) <= 1:
                raise BuildError("a look at one tile was truncated")
            axis = 0 if max(xs) - min(xs) >= max(ys) - min(ys) else 1
            chunk = sorted(chunk, key=lambda t: t[axis])
            look(chunk[:len(chunk) // 2])
            look(chunk[len(chunk) // 2:])
            return
        for e in d.get("entities") or []:
            if "x" in e and "y" in e:
                found[(e["name"], round(float(e["x"]) * 2) / 2, round(float(e["y"]) * 2) / 2)] = e

    for chunk in cells.values():
        look(chunk)
    return list(found.values())
```

Keep `_look` for the callers that rely on its current behavior; switch only `bus_audit` and `repair` (below). The
belt-hole `audit` in the same file has the same radius assumption and should move to `look_all` once phase 1 is green.

### 1b. `bus_audit`: use it, and compare by family (`bots/brain/zones.py`) *(new, replaces the matching lines)*

```python
from .gaps import WAITING, family, look_all, record      # instead of _look
...
                try:
                    ents = look_all(crew, [(math.floor(st.x), math.floor(st.y)) for st in near])
                except Exception as exc:  # noqa: BLE001 - not fully in view: no verdict, the next pass looks again
                    seen.pop(s.id, None)
                    crew.log(f"[gaps] bus audit of site {s.id} skipped: {type(exc).__name__}: {str(exc)[:80]}")
                    continue
                have = {(family(e["name"]), round(float(e["x"]) * 2) / 2, round(float(e["y"]) * 2) / 2)
                        for e in ents if "x" in e and "y" in e}
                missing = [st for st in near
                           if (family(st.name), round(st.x * 2) / 2, round(st.y * 2) / 2) not in have]
```

One caveat in the existing audit remains: `seen.pop(s.id, None)` makes an out-of-reach line retry on the next
5-minute pass forever. The log line above makes that visible; if it appears repeatedly, add a back-off instead of a pop.

### 1c. `repair` checks the ground first (`bots/brain/gaps.py`) *(new)*

```python
def _standing(crew, g: dict) -> bool:
    """The planned piece is already on its tile (an audit or an old look was wrong): nothing to place."""
    try:
        ents = look_all(crew, [_tile((g["x"], g["y"]))])
    except Exception:  # noqa: BLE001 - cannot tell: place it as before
        return False
    fam = family(g["name"])
    return any(family(e["name"]) == fam and abs(float(e["x"]) - g["x"]) <= 0.5 and abs(float(e["y"]) - g["y"]) <= 0.5
               for e in ents)
```

In `repair`, at the top of the `for g in sorted(...)` body, before the `try`:

```python
        if not g.get("placed") and _standing(crew, g):
            site.params["gaps"].remove(g)          # no try spent: it was never missing
            done += 1
            continue
```

### 1d. Tests (`tests/test_bus_audit.py`, `tests/test_gaps.py`) *(new)*

Build a stub `crew.w.observe` that returns `{"radius": R, "entities": [...]}` for the cells asked and truncates on demand.

```python
def test_a_look_clipped_by_the_games_radius_is_covered_in_pieces():
    asked = []
    crew = _crew(radius=20, entities=_line_of_belts(x0=0, x1=90), record=asked)
    got = gaps.look_all(crew, [(x, 0) for x in range(0, 90)])
    assert len(got) == 90 and len(asked) > 1 and all(r <= 20 for r in asked)

def test_a_truncated_look_is_halved_and_never_a_false_gap():
    crew = _crew(radius=20, entities=_line_of_belts(0, 30), limit=10)
    assert len(gaps.look_all(crew, [(x, 0) for x in range(30)])) == 30

def test_an_incomplete_look_gives_no_verdict(monkeypatch):
    # observe always truncated: bus_audit records no gap, drops its throttle entry, and logs the skip
    ...

def test_a_fast_belt_matches_a_planned_transport_belt():
    assert gaps.family("fast-transport-belt") == gaps.family("transport-belt")

def test_repair_removes_a_gap_whose_piece_stands_without_spending_a_try():
    ...

def test_a_healthy_bus_audited_twice_records_nothing():
    ...
```

Fill the `...` cases from the existing stubs in `tests/test_bus_audit.py` (upstream's `test_a_starving_slot_factory_gets_its_missing_bus_pieces_queued`).

### 1e. Gate

```powershell
.\.venv\Scripts\python -m pytest -q tests/test_bus_audit.py tests/test_gaps.py tests/test_chop_stale_trees.py tests/test_belt_integrity.py tests/test_fuel_and_links.py
```

Live check: run a task with `observe_radius: 20` and a bus line longer than 20 tiles; the log must show no repeated
`planned piece(s) missing` for a standing line, and no `bus audit ... skipped` on a short line.

## Phase 2 - bounded goals, safe saves, decider diagnostics

Files: `crew.py`, `bot.py`, `persist.py`, `agenda.py`, `brain.py`, `overseer.py`, `upkeep.py`, `triage.py`.
Commits (apply `-n`, one at a time): `045c345`, `2b3ced8`, `d70bc0e`, `b9dfa07`, `e50d43b`, `588cace`, `0cdc718`, `9fbb009`.
Also `f0ca50e` (filler research yields to the roadmap).

Order inside the phase: hard cap, then safe-point saves, then refusal book, then frontier/bottleneck reports.

**Hard cap** *(upstream, `Crew._hard_capped`, constant `GOAL_HARD_CAP_MIN = 60.0`)*:

```python
goal = cur.get("goal") or {}
if not goal or goal.get("override") or (goal.get("with") or {}).get("override"):
    return None
mins = (self.w.now_tick() - cur.get("tick", self.w.now_tick())) / 3600
own = self.goal_budget({k: v for k, v in goal.items() if k != "reflex"}) or 0.0
cap = max(GOAL_HARD_CAP_MIN, own)
if mins <= cap:
    return None
```

Hook it where `dev` evaluates the existing over-budget check (find with `git grep -n "over budget" -- bots/brain/crew.py`).
`dev`'s budget constants (`GOAL_BUDGET_MIN`, `MODULE_BUDGET_MIN`) are unchanged upstream, so no conflict there.

**Safe-point saves** *(upstream, `bot.py`)*:

```python
def autosave_due(saver, autosave_minutes, now_tick, last_save_tick) -> bool:
    return bool(saver is not None and autosave_minutes and now_tick - last_save_tick >= autosave_minutes * 3600)
...
def inside_save(why: str = "") -> str | None:
    if not autosave_due(saver, autosave_minutes, world.now_tick(), last_save_tick):
        return None
    log(f"[bot] autosave inside {_short((crew.current or {}).get('goal') or {})}: {why}"[:240])
    return save_point("auto")
crew.safe_point_hook = inside_save
```

`dev` has its own copy of the autosave expression at `bot.py` (`due = saver is not None and autosave_minutes and ...`);
replace it with `autosave_due(...)`. Also port `persist.with_goal_in_hand` / `persist.put_back` so a save made inside a goal
puts that goal back first on resume. **Old saves must still load**: `tests/test_save_resume.py` plus a manual resume of a `dev` save.

**Refusal book, plan drops, carry-over** *(upstream, `agenda.py`)*. `dev`'s `repeat_attempt` (commit `2053102`) stays.
Route its refusals into the same book so the deciders see them:

```python
# bot.py, where dev checks repeat_attempt (about line 421) - verify the variable names there
repeated = agenda_of(crew).repeat_attempt(crew, goal)
if repeated:
    agenda_of(crew).note_refused(crew._minute(), "bot", goal, repeated)      # (new) shows up under summary()["refused"]
```

and take upstream's `Agenda.note_refused`, `refused`, `note_plan_drop` and the `carry_over(..., keep_plan=True, drop=...)`
call. Tests: `tests/test_decider_traps.py`, `tests/test_goal_caps_and_saves.py`, `tests/test_frontier_aging.py`,
`tests/test_era_research.py`, `tests/test_overseer_override.py`, `tests/test_agenda.py` (contains dev's limiter test).

Gate:

```powershell
.\.venv\Scripts\python -m pytest -q tests/test_goal_caps_and_saves.py tests/test_decider_traps.py tests/test_agenda.py tests/test_frontier_aging.py tests/test_era_research.py tests/test_overseer_override.py tests/test_bottleneck.py tests/test_brain.py tests/test_overseer.py
```

Live check: a goal that is forced to run past 60 game minutes ends without an override and continues with one; kill the
bot inside a long goal and resume - the goal runs first.

## Phase 3 - construction throughput and feeds

Commits: `4aa0697` (health by output, courier mid-build, kit gathering in parts, removed parts to storage - large and
mixed: apply with `-n` and split by file), `5cc10a4` (less hand-crafting), `746f233` (belt-fed depot), `8b3df93` and
`6b0059c` (mall), `cca7729` (steam power grows in place), `8c9a0a9` (links branch off one main belt),
`70c8b08` (ore fields smelt beside the bus head), `cfab4c9` (mine upgrade hints).

Bring `mall.py` and `steam_grow.py` over as new files, then wire them in.

**Conflict hotspot: growth.** `dev` grows mines, fields, columns and slot factories in place (upgrade #1). Upstream now
also grows power stations and head-fed columns. The hook for upstream's power growth belongs beside dev's mine growth in
the `build` dispatch:

```python
# next to the existing `self._grow_mine_instead(goal)` call (find it: git grep -n "_grow_mine_instead" -- bots/brain/crew.py)
note = steam_grow.grow_power_instead(self, goal)        # (upstream function, steam_grow.py:146)
if note:
    return note
```

Keep dev's `no_grow` escape hatch (`goal.get("no_grow")`) honoured by the new hook too (new):

```python
if goal.get("no_grow"):
    return None
```

Health by output: a site that produced in the last 10 minutes cannot be removed or replaced without an override
(`upkeep._producing`, `crew.producing_blocker`). Port together with `tests/test_health_by_output.py`.

Gate:

```powershell
.\.venv\Scripts\python -m pytest -q tests/test_health_by_output.py tests/test_courier_mid_build.py tests/test_kit_gather.py tests/test_remove_stash.py tests/test_less_handcrafting.py tests/test_depot.py tests/test_mall.py tests/test_power_grow.py tests/test_belt_mains.py tests/test_head_columns.py tests/test_mine_upgrades.py tests/test_mine_row_growth.py tests/test_outpost_growth.py tests/test_inventory_room.py tests/test_fuel_and_links.py
```

The last four are dev's own growth/inventory regressions and must keep passing unchanged.

Live check: a run reaching steam power and belt-fed plates; watch hand-crafting time and "inventory full" failures
against the baseline run.

## Phase 4 - linear zones, build order, oil (coordinated)

This is one architectural step. Do not split it across releases, and do not start it until phases 1-3 are green.

1. New files: `git checkout upstream/main -- bots/brain/build_order.py bots/brain/oil_zone.py`.
2. `zones.py`: take upstream's changes since the baseline as a unit (`git diff 783378b 53a5f7c -- bots/brain/zones.py | git apply --3way`).
   Key constants and functions to confirm after merging: `FINAL_ERA = 3`, `assign_slots`, `place_oil_stub`,
   `order_check`, `bus_reach`, `Zones._plan_checked`, `Zones.mark_built`, `saved_design`, the `expand_slots` goal.
3. Block memory: persist designs next to the run, as upstream does in `bot.py` *(upstream)*:

```python
from . import zones as _zones                       # the floorplan's block memory, kept across runs
_zones.MEMORY_PATH = Path(telemetry_dir).parent / "designs" / "slot_blocks.json" if telemetry_dir else None
```

4. Roadmap/oil sizing: `world.crude_per_min`, `world.pumpjacks_for`, `roadmap.pumpjack_goal`, `roadmap.more_pumpjacks`,
   `roadmap.steel_demand`, `modules.py` oil-zone registration, `pipes.py`, `workshop.py` fallback when the oil zone
   cannot be designed. `dev` still uses a fixed 4 pumpjacks (`roadmap.py`), so this is a pure addition there.
5. Slot recovery commits: `32bfe70`, `c66a17d`, `230a56b`, `a2633f1`, `931979d`, `c74f9f8`, `cf852be`, `fe1914d`,
   `94f1b7e`, `2839b43`, `59108e9`, `e9dd00f`, `53a5f7c`. They are interdependent; apply in this order and run
   the zone tests after each.
6. Reconcile with dev's in-place slot growth (`bots/brain/slot_grow.py`, changed in both histories; upstream's version
   differs from dev's by 274 lines): keep dev's port-rate persistence and "partial placements as repairable gaps" while
   adopting upstream's slot/era handling. Verify with `tests/test_zones_growth.py` (and upstream's `tests/test_zones_grow_in_place.py`, which `dev` does not have yet: bring it over).

Optional safety valve *(new, not upstream)*: a switch so the new planner can be disabled without reverting code while it
is unproven in a real game. `zones.ENABLED` already exists for the module as a whole; if finer control is wanted:

```python
LINEAR_ZONES = os.environ.get("FACTORIOAI_LINEAR_ZONES", "1") != "0"     # 0: dev's previous floorplan rules
```

and branch where the first floorplan chooses its era count. Only add it if the merge leaves a clean seam to branch on;
otherwise skip it.

Save compatibility: a `dev` save has no `designs` or build-order state. Confirm `Zones` tolerates missing keys
(`st.get("designs")` is already guarded in upstream) and that resuming a `dev` save does not trigger a re-plan that
tears down built blocks (`replan_breaks`, `tests/test_zones_extra_in_place.py`).

Gate:

```powershell
.\.venv\Scripts\python -m pytest -q tests/test_build_order.py tests/test_zones.py tests/test_zones_walk.py tests/test_zones_oil_zone.py tests/test_zones_wells.py tests/test_zones_mall.py tests/test_zones_growth.py tests/test_zones_extra_in_place.py tests/test_zones_later_eras.py tests/test_zones_labs.py tests/test_zones_feeders.py tests/test_slot_blocked_fallback.py tests/test_oil_supply.py tests/test_labs_in_zone.py
.\.venv\Scripts\python -m pytest -q -m slow tests/test_zones_walk.py          # every era on every map; run before merging
```

Several of these skip without the Atlas submodule, `config/catalog.json` or `runs/atlas/maps`; confirm they ran, not
skipped (`-rs`). Then real runs on several seeds comparing: red/green/blue timing, sustained blue packs per minute,
build failures, handcraft share of time, resume outcomes. `tools/blue_metrics.py` and `docs/blue-baseline.tsv` are
upstream's yardstick; bring them over with this phase.

## Phase 5 - model, cadence, shutdown (opt-in, last)

These change cost and process behavior, not gameplay mechanics. Decide each separately.

- Claude provider: `git checkout upstream/main -- bots/claude_adapter.py`, plus the small `openai_bot.py`, `dotenv_lite.py`,
  `fab/llm_place.py` and `arena/cli.py` provider changes. Review `dotenv_lite` first: it now also reads the workspace
  parent `.env` and aliases `CLAUDE_API_KEY` to `ANTHROPIC_API_KEY`. Test: `tests/test_claude_adapter.py`.
- Overseer cadence: upstream defaults to medium effort and 10 *real* minutes converted by clock speed. `dev`'s CLI
  default is 15 game minutes. Keep `dev`'s default and add only the new flag:

```python
p.add_argument("--overseer-real-minutes", type=float, default=None,
               help="real minutes between the overseer's looks; used when --overseer-minutes is not given")   # (new)
```

- Strategist gap `PLAN_GAP_MIN = 10.0` in `bot.py`: adopt only with phase 2's diagnostics in place, since it delays replans.
- `os._exit(0)` after a finished local run (upstream `arena/cli.py`): do **not** port as is. `dev` ships
  `stop_all.py`/`stop_bot.py`, which wait for the bot process; an unconditional hard exit could skip cleanup `dev` relies
  on. If lingering workers are a real problem on `dev`, port it behind the existing opt-out (new):

```python
if args.cmd == "local-run" and not os.environ.get("ARENA_SOFT_EXIT"):
    sys.stdout.flush(); sys.stderr.flush()
    os._exit(0)
```

  and verify `tests/test_launchers.py` and a stop/resume cycle first.
- `config/competition-vet.yaml`, `pyproject.toml` `slow` marker: copy as they are.

## Final validation and release

```powershell
.\.venv\Scripts\python -m pytest -q -m "not slow"
.\.venv\Scripts\python -m pytest -q -m slow
git diff --stat dev..integrate/upstream-2 -- bots tests
```

1. Compare the test result with the Phase 0 baseline; no new failures, no unexplained skips.
2. Real-game runs: a short freeplay run per phase 1-3, and several seeds for phase 4.
3. Update `docs/bot-main-dev-integration-plan.md` or add a short upgrade note, as upgrade #1 did, and commit with
   `Upstream-Main: 53a5f7cf8957104d88f9b9164f01bccbfe17280e` so the next comparison starts from this commit.
4. Merge `integrate/upstream-2` into `dev` only when the above holds.

## Risks to watch

- The upstream analysis states the build-order and oil changes had **not run in a real game**; phase 4 is the least proven.
- Era 4 and 5 blocks are not checked in advance, and "no 5-pack lab layout fits a slot" on the fixture map.
- Shared slot-design memory (`runs/local/designs/slot_blocks.json`) across concurrent runs.
- Test skips hiding untested behavior when Atlas, the catalog or map fixtures are missing.
- Each phase's commit list was taken from `git log`; hidden dependencies between commits are likely in `zones.py` and
  `crew.py`. If a cherry-pick needs a symbol that is missing, take the commit that introduces it first rather than
  stubbing it.
