# Upstream main gameplay review - 2026-12-01

## Comparison and branch status

- Last `dev` upgrade: `2461138200d1e63d4e561369693b7b5fd24cf480`, **upstream upgrade #1**.
  Its `Upstream-Main` trailer records **`783378bad1394a571ee3c8c290afaf707ede9d36`**.
- Compared main: **`53a5f7cf8957104d88f9b9164f01bccbfe17280e`**. After fetching,
  local `main` and `upstream/main` already matched. With approval, `origin/main` was
  fast-forwarded from `3d7a70d4a57d065f77395c6e77a52c0e0890a80c` to this same commit.
- [Complete diff](https://github.com/walrider1/FactorioAI/compare/783378bad1394a571ee3c8c290afaf707ede9d36...53a5f7cf8957104d88f9b9164f01bccbfe17280e).
  The base is an ancestor of the tip; reproduce the exact tree diff with:

  ```powershell
  git diff 783378bad1394a571ee3c8c290afaf707ede9d36 53a5f7cf8957104d88f9b9164f01bccbfe17280e
  ```

- The range contains 56 commits, including merges: 70 changed files, 11,486 additions
  and 396 deletions. `bots` and `tests` account for 64 files; 37 test files changed
  (4,096 additions, 34 deletions).
- This is **upstream baseline to upstream tip**, not a patch to apply to `dev`. The
  reviewed `dev` tip is `2053102`; it has its own growth, ore-routing, inventory,
  launcher and repeated-goal work. A direct replacement would discard fork behavior.

## Ranking

Ordered by estimated gameplay value, not by merge order. Value is the likely effect
on progression or reliability, not a measured improvement. Complexity estimates
the work to integrate safely into the current `dev`, including its state and
tests: **Low** = local change; **Medium** = several interacting components;
**High** = architectural or cross-cutting changes. Related changes are grouped
because their tests and implementation are coupled.

| Rank | Change and expected gameplay effect | Value | Complexity | Principal upstream evidence |
|---:|---|---|---|---|
| 1 | **Linear floorplan and build order:** reserve and check blocks through purple, keep built blocks, order dependencies and nearby slots, and extend the bus only as needed. Avoids destructive era changes and spending early game on out-of-order work. Explicit decider factory orders can still act outside the automatic order. | Very high | High | [zones](https://github.com/walrider1/FactorioAI/blob/53a5f7cf8957104d88f9b9164f01bccbfe17280e/bots/brain/zones.py), [build_order](https://github.com/walrider1/FactorioAI/blob/53a5f7cf8957104d88f9b9164f01bccbfe17280e/bots/brain/build_order.py), [build-order tests](https://github.com/walrider1/FactorioAI/blob/53a5f7cf8957104d88f9b9164f01bccbfe17280e/tests/test_build_order.py), [era walks](https://github.com/walrider1/FactorioAI/blob/53a5f7cf8957104d88f9b9164f01bccbfe17280e/tests/test_zones_walk.py) |
| 2 | **Oil and blue-science supply:** reserve oil slots and a corridor, route crude, build refinery/plastic/sulfur near the bus, size pumpjacks from well yields with headroom, and account for steel demand. Workshop fallback remains when the oil zone cannot be designed. Targets the largest documented blue bottleneck. | Very high | High | [oil_zone](https://github.com/walrider1/FactorioAI/blob/53a5f7cf8957104d88f9b9164f01bccbfe17280e/bots/brain/oil_zone.py), [roadmap](https://github.com/walrider1/FactorioAI/blob/53a5f7cf8957104d88f9b9164f01bccbfe17280e/bots/brain/roadmap.py), [oil tests](https://github.com/walrider1/FactorioAI/blob/53a5f7cf8957104d88f9b9164f01bccbfe17280e/tests/test_zones_oil_zone.py), [supply tests](https://github.com/walrider1/FactorioAI/blob/53a5f7cf8957104d88f9b9164f01bccbfe17280e/tests/test_oil_supply.py) |
| 3 | **Bound long goals and save safely inside them:** cap execution, split factories that repeatedly fail to fit, avoid locked feeders, and resume the in-hand goal after an internal safe-point save. Reduces freezes and lost progress; hard-cap logic respects explicit overseer overrides and a goal's own budget. | Very high | High | [crew](https://github.com/walrider1/FactorioAI/blob/53a5f7cf8957104d88f9b9164f01bccbfe17280e/bots/brain/crew.py), [persistence](https://github.com/walrider1/FactorioAI/blob/53a5f7cf8957104d88f9b9164f01bccbfe17280e/bots/brain/persist.py), [goal/save tests](https://github.com/walrider1/FactorioAI/blob/53a5f7cf8957104d88f9b9164f01bccbfe17280e/tests/test_goal_caps_and_saves.py) |
| 4 | **Repair bus and protect production:** audit the full line, refill missing bus pieces, allow bus trunks, restore buildings picked up during stale tree clearing, and protect recently productive sites from removal/replacement unless overridden. Helps keep existing research running. | Very high | Medium | [automation bot](https://github.com/walrider1/FactorioAI/blob/53a5f7cf8957104d88f9b9164f01bccbfe17280e/bots/automation_bot.py), [bus audit tests](https://github.com/walrider1/FactorioAI/blob/53a5f7cf8957104d88f9b9164f01bccbfe17280e/tests/test_bus_audit.py), [output-health tests](https://github.com/walrider1/FactorioAI/blob/53a5f7cf8957104d88f9b9164f01bccbfe17280e/tests/test_health_by_output.py), [stale-tree tests](https://github.com/walrider1/FactorioAI/blob/53a5f7cf8957104d88f9b9164f01bccbfe17280e/tests/test_chop_stale_trees.py) |
| 5 | **Reduce construction bottlenecks:** gather kits in inventory-sized parts, avoid double counting, reuse stored parts, stash removals, prefer yellow belts where adequate, and add a belt-fed plate depot and a construction mall. Less handcrafting, fewer inventory failures and more time building. | High | High | [mall](https://github.com/walrider1/FactorioAI/blob/53a5f7cf8957104d88f9b9164f01bccbfe17280e/bots/brain/mall.py), [kit tests](https://github.com/walrider1/FactorioAI/blob/53a5f7cf8957104d88f9b9164f01bccbfe17280e/tests/test_kit_gather.py), [mall tests](https://github.com/walrider1/FactorioAI/blob/53a5f7cf8957104d88f9b9164f01bccbfe17280e/tests/test_mall.py), [handcraft tests](https://github.com/walrider1/FactorioAI/blob/53a5f7cf8957104d88f9b9164f01bccbfe17280e/tests/test_less_handcrafting.py), [depot tests](https://github.com/walrider1/FactorioAI/blob/53a5f7cf8957104d88f9b9164f01bccbfe17280e/tests/test_depot.py) |
| 6 | **Decision quality and churn:** share bottleneck chains and science-frontier stages, show repeated refusals and plan drops, retain valid queued plans unless explicitly dropped, and delay nonessential outposts when science is short. Should focus work on the blocked stage instead of repeatedly discarding or refusing it. | High | High | [overseer](https://github.com/walrider1/FactorioAI/blob/53a5f7cf8957104d88f9b9164f01bccbfe17280e/bots/brain/overseer.py), [agenda](https://github.com/walrider1/FactorioAI/blob/53a5f7cf8957104d88f9b9164f01bccbfe17280e/bots/brain/agenda.py), [bottleneck tests](https://github.com/walrider1/FactorioAI/blob/53a5f7cf8957104d88f9b9164f01bccbfe17280e/tests/test_bottleneck.py), [decider tests](https://github.com/walrider1/FactorioAI/blob/53a5f7cf8957104d88f9b9164f01bccbfe17280e/tests/test_decider_traps.py) |
| 7 | **Keep feeds moving during construction:** a short, nearby courier round serves starved cells mid-build and delivers packs to stalled labs; head inputs receive gap-sized producers and fields can feed head-adjacent smelters. Improves throughput without waiting for a long goal to end. | High | High | [courier tests](https://github.com/walrider1/FactorioAI/blob/53a5f7cf8957104d88f9b9164f01bccbfe17280e/tests/test_courier_mid_build.py), [head-column tests](https://github.com/walrider1/FactorioAI/blob/53a5f7cf8957104d88f9b9164f01bccbfe17280e/tests/test_head_columns.py), [bus-head tests](https://github.com/walrider1/FactorioAI/blob/53a5f7cf8957104d88f9b9164f01bccbfe17280e/tests/test_bus_head.py) |
| 8 | **Slot recovery and expansion:** grow the spine for spare slots, rebuild empty slots, clear only relevant leftovers, restore a failed `clear_first` replacement, and permit a free-form fallback for some blocked factories while science/labs retain their slot requirement. Prevents deadlocks without indiscriminate teardown. | High | High | [blocked-slot tests](https://github.com/walrider1/FactorioAI/blob/53a5f7cf8957104d88f9b9164f01bccbfe17280e/tests/test_slot_blocked_fallback.py), [growth tests](https://github.com/walrider1/FactorioAI/blob/53a5f7cf8957104d88f9b9164f01bccbfe17280e/tests/test_zones_growth.py), [extra-slot tests](https://github.com/walrider1/FactorioAI/blob/53a5f7cf8957104d88f9b9164f01bccbfe17280e/tests/test_zones_extra_in_place.py) |
| 9 | **Shared belt mains and head columns:** tap existing belts within capacity, merge parallel links, and join compatible fields to a head-column trunk. Saves construction and walking but introduces shared-capacity and routing dependencies. | High | High | [belt-main tests](https://github.com/walrider1/FactorioAI/blob/53a5f7cf8957104d88f9b9164f01bccbfe17280e/tests/test_belt_mains.py), [head-column tests](https://github.com/walrider1/FactorioAI/blob/53a5f7cf8957104d88f9b9164f01bccbfe17280e/tests/test_head_columns.py) |
| 10 | **Grow steam power in place:** add engines and boiler units to an existing station within pump, power and coal limits before building a new station; roll back refused steps. Supports expansion with less new infrastructure. | Medium-high | Medium | [steam growth](https://github.com/walrider1/FactorioAI/blob/53a5f7cf8957104d88f9b9164f01bccbfe17280e/bots/brain/steam_grow.py), [power tests](https://github.com/walrider1/FactorioAI/blob/53a5f7cf8957104d88f9b9164f01bccbfe17280e/tests/test_power_grow.py) |
| 11 | **Research and override behavior:** filler research yields to roadmap research; overseer orders persist long enough to act and overrides reach blocked labs/science builds. Improves recovery but changes priority and override semantics. | Medium-high | Medium | [research tests](https://github.com/walrider1/FactorioAI/blob/53a5f7cf8957104d88f9b9164f01bccbfe17280e/tests/test_era_research.py), [frontier-aging tests](https://github.com/walrider1/FactorioAI/blob/53a5f7cf8957104d88f9b9164f01bccbfe17280e/tests/test_frontier_aging.py), [override tests](https://github.com/walrider1/FactorioAI/blob/53a5f7cf8957104d88f9b9164f01bccbfe17280e/tests/test_overseer_override.py) |
| 12 | **Mine replacement suggestions and well protection:** show small mines suitable for dense-field replacement; prevent floorplan reservations from covering known wells and orient blocked pumpjacks. Helps future supply and oil access. | Medium | Medium | [mine tests](https://github.com/walrider1/FactorioAI/blob/53a5f7cf8957104d88f9b9164f01bccbfe17280e/tests/test_mine_upgrades.py), [well tests](https://github.com/walrider1/FactorioAI/blob/53a5f7cf8957104d88f9b9164f01bccbfe17280e/tests/test_zones_wells.py) |
| 13 | **Claude provider and model/report changes:** provider selection, Claude adapter, different decider models, prompt caching, extra production/run context and adjusted cadence can alter decisions, latency and cost. Useful when choosing that provider, but not a proven gameplay improvement. | Conditional | Medium-high | [adapter](https://github.com/walrider1/FactorioAI/blob/53a5f7cf8957104d88f9b9164f01bccbfe17280e/bots/claude_adapter.py), [adapter tests](https://github.com/walrider1/FactorioAI/blob/53a5f7cf8957104d88f9b9164f01bccbfe17280e/tests/test_claude_adapter.py), [CLI](https://github.com/walrider1/FactorioAI/blob/53a5f7cf8957104d88f9b9164f01bccbfe17280e/arena/cli.py) |

## What the tests establish - and do not

Most changed tests exercise individual policies using fixtures, mocks or simulated
layouts. The new cases cover the ranked behavior above, including failed placement,
capacity limits, fallback, save/resume and overrides. The existing
`test_fuel_and_links`, `test_workshop`, `test_zones_feeders` and `test_zones_labs`
were also adjusted; their diff should be reviewed along with the new files, not
replaced wholesale. Tests do not themselves change normal gameplay.

Several checks depend on Atlas, a catalog, or local map fixtures and can skip when
those are missing. The all-map era walk is marked `slow`; the new pytest marker
only labels selection, not gameplay. The changed range contains no new or changed
`*_factorio.py` tests. Passing mock/layout tests is not proof of a working live
factory. No tests or Factorio runs were executed for this report.

Upstream's [stall analysis and baseline](https://github.com/walrider1/FactorioAI/blob/53a5f7cf8957104d88f9b9164f01bccbfe17280e/docs/blue-science-stall-analysis.md)
reports eight earlier runs, one brief blue-production burst, and a later linear-zone
run that reached blue research but produced no blue packs. It reports design
checks on 22 generated maps, including oil routing on 19 with crude, but states
that the final build-order/oil changes had not yet run in a real game. Those are
upstream observations, not independent validation here. The documented later-era
fixture limit and fallback when a full plan or oil design does not fit remain
important risks.

## Other behavior-changing differences

- [arena/cli.py](https://github.com/walrider1/FactorioAI/blob/53a5f7cf8957104d88f9b9164f01bccbfe17280e/arena/cli.py)
  changes overseer defaults to medium effort and 10 **real** minutes converted by
  clock speed when `--overseer-minutes` is not supplied. Upstream also throttles
  some strategist replans to a 10-game-minute gap, with exceptions. These affect
  intervention timing and cost; they are not merely logging changes.
- The same CLI may choose Anthropic through `FACTORIOAI_PROVIDER`, substitutes
  Claude models for defaults, and normally calls `os._exit(0)` after a completed
  local run unless `ARENA_SOFT_EXIT` is set. This affects process shutdown and
  cleanup expectations. The existing optional `anthropic` dependency predates
  this range; it was not newly added by the diff.
- `bots/dotenv_lite.py` also reads the workspace-parent `.env` and aliases a
  Claude API key name. That can select different provider credentials/configuration
  without a command-line change; review precedence and security before adopting.
- Persisted slot design memory is shared between runs, and individual built designs
  are stored with their plan. This can change later placement and resume behavior;
  test compatibility with existing `dev` saves and concurrent runs.
- The new `config/competition-vet.yaml` opts into a separate Factorio server
  configuration and ports when selected; it does not change the default config.
  `tools/blue_metrics.py`, the baseline TSV and documentation are analysis aids.
  `pyproject.toml` only adds the `slow` test marker in this range.
- No files under `lua`, `sdk`, or `config/tasks` changed in this comparison.
  The tagged `stop_all.py` is also unchanged by upstream in this range, although
  the CLI shutdown change above could affect how stopping a run behaves.

## Recommended integration sequence for `dev`

1. Start with stale-tree protection, bus audit/trunk guard and output-health tests;
   preserve `dev`'s existing belt safety and inventory handling.
2. Port bounded goal/save behavior and decision diagnostics incrementally, adapting
   them to `dev`'s `2053102` repeated-attempt limiter rather than replacing it.
   Verify override, interrupted-goal and old-save behavior.
3. Integrate kit/storage and courier changes, then power growth and shared belts;
   retain `dev`'s mine-row, dense-field, smelter and slot-growth safeguards.
4. Treat linear zones, build order and oil as a coordinated architectural upgrade.
   Migrate existing plans/saves, preserve fallbacks, and test cramped maps, known
   wells, copies, bus reach, older eras and existing slots before enabling it.
5. Run the corresponding focused upstream tests adapted to `dev`, the fork's
   existing growth and launcher regressions, then real Factorio runs on multiple
   seeds. Compare red/green/blue timing, sustained pack rates, build failures,
   handcraft time and resume outcomes against a recorded baseline. Evaluate model,
   cadence and shutdown defaults separately instead of changing them implicitly.
6. Fix the bus-audit false-repair loop (below) **in the same step as the bus audit
   itself (step 1)**. Do not port `zones.bus_audit` without it.

## Defect found in upstream `main`: the bus audit repairs a bus that is fine

Observed in a `main` run: the bot repeatedly tried to repair the bus although every
piece stood. This section is from reading the code (`53a5f7c`); it has not been
reproduced in a game.

### Mechanism

`assess.py` calls `zones.bus_audit` about every 5 game minutes. For a slot factory
that is starving or backed up (its ports counted as fed), it looks at the ground
along the port item's whole bus line plus the poles near the port. Each planned
piece not found in that look is recorded as a gap on the bus site, and the rule
floor orders a `repair`. The audit is repeated for the same factory every
`BUS_AUDIT_MIN` = 10 game minutes. A factory that starves for another reason (for
example a plate shortage) therefore re-triggers it indefinitely.

### Likely causes of false "missing" pieces

1. **The look is silently clipped.** `gaps._look` asks `observe` for a radius up to
   64, but the game applies the task's `observe_radius` (default 20; 32 in
   `freeplay-green`, 48 in `freeplay-open` and `sandbox-workshop`). The returned
   `radius` is ignored. Commit `fb8c8e3` extended the look to the port item's whole
   line, making lines longer than the cap likely.
2. **Circle versus box.** The radius is half the bounding-box extent plus 4,
   centred on the box. The corners of a long diagonal or L-shaped line lie outside.
3. **Silent entity limit.** `observe` stops at 2000 entities and sets
   `entities_truncated`; the audit never reads it.
4. **Exact name match.** A planned `transport-belt` does not match another tier,
   if the bus belts were ever upgraded (unverified).
5. **Repair does not check the ground.** `gaps.repair` places the piece; if it
   already stands, the placement fails, `tries` rises and the gap becomes "stuck"
   after `MAX_TRIES` (2). A stuck gap raises a warning that can lead the deciders to
   replace a healthy factory.

### Proposed fix

1. **Cover every checked tile, or give no verdict.** Add `gaps.look_all`: it asks
   the game for its real radius, splits the tiles into chunks whose half-diagonal
   fits inside that radius, halves a chunk when `entities_truncated` is set, and
   raises `BuildError` if any chunk still cannot be covered. `bus_audit` already
   handles this exception by dropping its 10-minute throttle entry (`seen.pop`), so
   the next pass looks again.
2. **Compare by family.** A planned belt, underground or splitter is present if any
   tier of that family stands on the same half-tile position.
3. **Verify in repair.** Before placing a gap, look at its tile; if the right piece
   already stands, remove the gap without a try.
4. **Report coverage.** Log when an audit is skipped because the look was
   incomplete, so a permanently out-of-range line is visible.

Code for these changes is in
[upstream-integration-plan-2026-12-01.md](./upstream-integration-plan-2026-12-01.md),
phase 1.

### Tests to add

- Entities beyond the returned `radius`, or with `entities_truncated`, produce no
  gap and drop the throttle entry (retry next pass).
- A line longer than the radius is checked in chunks and all present pieces match.
- A `fast-transport-belt` matches a planned `transport-belt`.
- `repair` removes a gap whose piece stands without raising its `tries`.
- Regression: the same factory audited twice with a complete, healthy look records
  no gaps.
