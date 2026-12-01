# Why the bot stalls at blue science (analysis, 2026-11-30)

Sources: 8 runs (20261124 to 20261130), with event logs, text logs and action logs, plus a code audit of the blue chain.
Minutes are game minutes.

## The pattern

| Run | Green auto | Oil | Plastic | Blue researched | Blue automated | End |
|---|---|---|---|---|---|---|
| 1124-0150 | 122 | 212 | 247 | 324 | — | 532 |
| 1124-1208 | 158 | 188 | 229 | 274 | 413 (burst only) | 525 |
| 1124-1652 | 137 | 156 | 185 | 281 | — | 439 |
| 1125-2146 | 176 | 273 | 307 | 436 | — | 635 |
| 1127-1012 | 190 | 238 | 401 | 449 | — | 549 |
| 1127-1610 | 259 | 409 | 443 | 562 | — | 690 |
| 1130-1033 (zones) | 239 | 269 | 295 | 330 | — | 530 |
| 1130-1503 (zones) | 147 | 193 | 222 | — | — | 355 |

Blue science research is almost always done. What never comes together is the blue chain after it: oil, sulfur, plastic,
steel, advanced circuits and engines, all feeding a working chemical-science machine. Runs then spend 100 to 200 minutes
without one blue pack coming from a factory.

The one "success" (run 1124-1208) was a burst, not automation:
- One hand-supplied workshop held the whole chain. The courier filled it about 3 times in 40 minutes.
- On the 3rd fill it ran flat out and made the milestone: 15/min over 6 minutes.
- Then the overseer had it removed, because it looked broken (its input ports had no belts).
- Blue science made: 190 packs in total, then 0/min for the rest of the run. Research sat still from minute 302 to 528.

## Why blue is where it breaks

Blue is the first stage where three hard things have to work at once:
1. **Fluids:** crude oil, pipes, refinery, chemical plants.
2. **A long chain of intermediates across distance:** steel, plastic, sulfur, circuits, advanced circuits, engines.
3. **A base reorganization:** in the zone runs, era 2 of the floorplan.

Each one is weak on its own, and blue needs all three. Meanwhile the red/green base underneath keeps breaking: belt
holes, labs that can't be reached, coal crises. Research also stalls for 40 to 160 minutes before blue, in most runs.

## Bottlenecks, ranked

### 1. Oil and fluids: no sulfur in any of the stalled runs
- **The crude pipe can't reach the workshop floor.** "No pipe route for crude-oil ... the floor is too crowded" or
  "blocked by water, cliffs or buildings". Sulfur and plastic fail on this in all 3 stalled pre-zone runs and in both
  zone runs (1127-1610 at minutes 579 and 649; 1125-2146 at 594 and 616; 1127-1012 at 480 and 490; 1130-1033 at 336).
- **Pumpjacks are never sized to demand.** A fixed 4 are placed once (roadmap.py:391). CRUDE_PER_PUMPJACK is unused, the
  workshop assumes 600/min per jack, and the real well yield is never read. For 10 blue/min the chain needs about 830
  crude/min.
- **Oil products travel by long trunks** from a far oil floor, each starting from a single inserter (45/min).
  - The plastic plant's coal is hand-carried when the floor is past the 220-tile link reach.
  - Pumpjacks repeatedly sit unpowered ("connect site 49: has no poles to connect" about 15 times in run 1130-1503).

### 2. Logistics: products are made but don't reach consumers
- **Items get stranded past the 220-tile link limit**, and the fix that would reach them gets refused. In run 1127-1610
  the assessor proposed the bus iron trunk 17 times and the floorplan rule refused it every time. Research died for 50
  minutes.
- **Plastic, sulfur and steel have no supply loop into the bus head.** `head_short` only asks whether anything makes the
  item at all; it never compares rates (zones.py:1221, 3296).
- **Courier-fed chains run in bursts.** The courier only runs between builds, every 20 to 40 minutes, so machines sit idle.
- **Packs don't reach labs.** "Reaches no research station" appears 4 times or more per run. Packs pile up in output
  chests: 172 delivered, 88 used.

### 3. The era-2 changeover is destructive and all-or-nothing (zone runs)
- **Taking over tears down working blocks before their replacements can be built.** Run 1130-1033 at minute 325
  reworked the circuit block and the 8 labs. Neither came back:
  - The circuit rebuild failed 7 times in 70 minutes, on "inventory full" and on a kit gather of about 16,000 plates
    against the design preview's 694.
  - The labs slot was taken by stray poles. The labs went up outside it, where the bus couldn't feed them.
  - Circuit output was 0 from minute 330 to 530.
- **Era 1 is sized at 15 science/min**, while the milestones want 30 or more. The gear and circuit blocks fall below the
  95% keep rule at era 2 (zones.py:83, 1707), so they get reworked.
- **Era 2 opens only when everything is ready.** All era-1 blocks must be built and the bus design must be clean.
  Otherwise blue parts wait 45 minutes and then go up outside the zones, which duplicates chains later (zones.py:1201).
- **The segment-2 bus was never laid** in 1130-1033. It failed on "inventory full", later retries were refused, and the
  deciders' orders to build it used a module name that doesn't exist.

### 4. Huge builds that can't be capped or interrupted
- **The advanced-circuit belt factory never fits as one block.** All 10 attempts in 1124-1208 failed. In 1125-2146 one
  advanced-circuit goal ran for about 185 minutes ("protected ... must finish", 6 overseer notes in a row).
- **Kit gathering, inventory and walking.** Gathering a build's kit asks for up to 23 times its cost. Removed buildings
  clog the inventory. Walking was 63% of the time in the success run.
- **Saves only happen between goals.** Two session crashes in 1125-2146 rolled the game back, and about 163 minutes were
  played twice.

### 5. Health is judged by wiring, not by output
- The overseer and the gate treated courier-fed chests as "no belt" and missing furnaces as "broken". They blocked the
  alternatives and removed the only working blue producer at its peak (1124-1208).

### 6. The deciders churn
- The strategist dropped 102 goals in one run. Blue blocks were queued and dropped 3 times in 15 minutes (1130-1033).
- Refused goals get proposed again and again: 17 times for one trunk, 9 times for one replace.
- Protected goals freeze recovery. One research goal held the crew for 39 minutes while science was dead (1130-1503).
- The strategist and the tier close-out send the bot to outposts and premature research during the blue phase
  (1127-1012: about 55 minutes on outposts).
- The assessor answered "no change" 97 times out of 152 in 1130-1503.

## What today's fixes already cover
- Tree cutting can no longer take up our buildings, which was the bus hole in 1130-1503. The bus check now looks along an
  item's whole line.
- The overseer's orders are no longer aged out by a goal it paused, so a paused goal can't come straight back in front of
  them.
- Later-era items wait for their zone slot instead of going up outside the zones.
- An empty slot block is rebuilt in its slot. A slot blocked by leftovers is cleared, and production falls back to
  outside the zones instead of deadlocking.
- clear_first puts a factory back as it was when its replacement fails.
- Saved designs keep off reserved ground.
- The strategist asks less often.

## Changes, by size

### Small: hours each, low risk
1. **Supply loop for head inputs.** `head_supply` compares rates, then queues a workshop or steel column for the gap
   (zones.py:3296).
2. **Size pumpjacks to crude demand**, using the real well yield. Add wells when the refinery is starved (roadmap.py:391).
3. **Count steel demand from the slot blocks' bus inputs** in the roadmap's steel rule (roadmap.py:352).
4. **Never build factories for locked recipes** inside research goals (`automation_goal`, crew.py:7650). Skip the engine
   prerequisite factory while era 2 is planned (upkeep.py:416).
5. **Save on a timer at safe points inside long goals**, not only between goals.
6. **Hard time caps for protected goals**, with a split-or-abandon rule for factory designs that keep failing to fit.
7. **Refused-goal memory:** a goal refused twice for the same reason is shown to the deciders as refused, not proposed again.
8. **Health by output:** a site that produced in the last 10 minutes can't be removed or replaced without an override.

### Medium: a day each
1. **Era change builds before it breaks.**
   - Never take a working block down until its replacement has been built, or at least has its kit and room in place.
   - Grow era-1 blocks in place, or add copies, instead of reworking them.
   - Never rework the labs; add blue lanes or labs beside them.
2. **Size era 1 at the milestone rates** (30/min or more), so era 2 keeps the blocks that stand.
3. **Open era 2 with missing era-1 blocks carried along**, not all-or-nothing. A fallback to outside the zones raises an
   alert.
4. **Split the advanced-circuit factory by default** into separate cable, circuit and advanced-circuit blocks on the bus.
5. **Frontier courier loop.** While the blue chain runs on courier-fed cells, the courier gets a guaranteed short loop
   every 45 seconds. Labs get packs automatically.
6. **Oil floor:** reserve pipe corridors and route crude before placing cells. Check the crude route at site choice, not
   at build time.

### Structural: the real fix
1. **An oil block in the floorplan.**
   - Reserve a corridor from the pumpjacks to the spine head when the floorplan is drawn.
   - Pipe petroleum (and water) to chemical plants placed at the spine head, with pumps along the way.
   - Make plastic and sulfur next to the bus that uses them, not on a far floor connected by trunks.
2. **Plan the base for era 2 from the start.** Reserve the era-2 slots and size the bus for blue from day one, so the era
   change only adds blocks and never tears any down.
3. **A blue-chain project the deciders share.** One dependency graph: oil, refinery, plastic and sulfur, steel, advanced
   circuits and engines, blue factory, labs. Each stage has a rate target and a measured rate.
   - The overseer's job is to unblock the first stage on the critical path.
   - The strategist's job is to queue that stage's builds, not loose goals.
   - The assessor reports stage rates.
   - This replaces three deciders each guessing from a large report.
4. **Production-based health everywhere.** The deciders see "stage X makes 0/min, its input Y arrives at 0/min, Y's
   source has Z in its chest", which is the bottleneck chain extended through the oil chain. They no longer see "port not
   belted".

## What was changed (2026-11-30, the fix plan)

Measured against the baseline in docs/blue-baseline.tsv (tools/blue_metrics.py). Every fix has tests that failed
before it. None of it has run in a real game yet.

**Linear progress (zones.py).**
- The first floorplan reserves every era up to purple (FINAL_ERA = 3), falling back era by era when the map has no
  room. A short plan is no longer accepted silently.
- An era change keeps every built block as it stands and gives it a target rate. Growth starts at once: in place,
  then its copy, then faster machines.
- The labs have every pack lane up to purple from segment 1.
- An era opens on its first own recipe. A block whose recipe is still locked waits in its slot.
- Past purple, a second labs block goes in beside the first.
- tests/test_zones_walk.py walks eras 1 to 3, and checks that nothing built is ever reworked or removed.
- **Known limit:** era 4 can't open on the fixture map. No 5-pack lab layout fits a slot, an older Atlas limit.

**Slots on request.**
- `{"do": "expand_slots", "count": n}` grows the spine for more reserve slots. Any decider may order it.
- The zones ask for it themselves when fewer than 2 spares are free.

**Bottleneck 1 (oil).**
- Pumpjacks are sized from the wells' real yield (`world.crude_per_min`, `pumpjacks_for`), and more are added when
  refineries starve.
- Crude pipes may use the zones' oil corridor. In run 1130-1503 a pumpjack's output sat on the spine.
- A blocked pumpjack is turned to a free side.
- The crude route is checked before any cell is placed, and the refinery takes the floor edge nearest the oil.
- **Oil block in the floorplan** (bots/brain/oil_zone.py, module `oil_zone`):
  - Atlas's oil-zone builder puts the refinery, plastic and sulfur plants in the 3 reserved oil slots, with the
    pumpjack field sized to 1.2x the crude need.
  - Plastic and sulfur go down the oil corridor onto the bus, and coal goes back up to the oil block.
  - On 9 of 19 maps with crude it designs clean. The rest, and worlds whose era 2 opened earlier, fall back to
    the workshop.
  - Not run in game yet.

**Bottleneck 2 (logistics).**
- Head inputs with no field (steel, plastic, sulfur) get a producer sized to the gap whenever the head runs short.
- Steel demand counts slot blocks and the bus head.
- The courier runs during builds when a cell within 100 tiles is starved, and labs are fed when research stalls.
- A trunk into the bus is no longer refused. That guard bug caused 17 and 44 refusals per run.

**Bottleneck 3 (era change).** Covered by linear progress: nothing is torn down.

**Bottleneck 4 (huge builds).**
- The 16,000-plate gather was the whole era-2 bus folded into one factory's kit. Kits now come in parts sized to
  free slots, a single gather is capped at 1.5x its plan, and a double count of raw items is fixed.
- Removed buildings are stashed.
- Any goal ends after 60 game minutes unless the overseer overrides.
- A factory that fails to fit 3 times is built per stage.
- Saves happen at safe points inside long goals, and the goal goes back to the front of the queue on resume.
- No factories are built for locked recipes.

**Bottleneck 5 (health).**
- Patrol history gives a measured makes/min per site.
- A site that produced in the last 10 minutes can't be removed or replaced without an override.
- Courier-fed ports are not called broken.

**Bottleneck 6 (deciders).**
- Refusals are remembered and shown, the assessor's own included.
- Strategist goals that are still valid carry over unless its plan drops them by name.
- Close-out outposts wait while science is short, unless ore runs low.
- All three deciders share `science_frontier`: the next pack, stage by stage from crude oil up, with the first short
  stage named.

## Run 20261130-224114 and the build order (2026-12-01)

The first run with linear zones (stopped at game minute ~430).

**What it got right:**
- No teardowns.
- Red and green science were steady.
- The floorplan held every era-3 block.

**What it got wrong:**
- Blue was researched at minute 325 and no blue pack was ever made.
- Red science was automated only at minute 128.

### Why red came late

- **The first gear factory spent its budget on an iron supply.** The assessor ordered a gear factory at minute ~37. Its
  "plates first" step built an iron outpost and a smelter column inside the same goal (490 belts, 113 poles, 8 drills).
  The goal then crafted 316 belts for the factory itself and was dropped at its 30-minute budget.
- **The red block waited for the whole bus.** It went into slot make-2, behind circuits (make-0) and gears (make-1).
  Its "bus first" step laid the segment's entire pole network and iron line: 972 pieces, up a spine whose blocks were
  mostly not built yet. That took 50 minutes.

### Why blue never came

- **The oil block never fit.** The oil corridor was planned only once crude was known, 10 tiles wide, all the way from
  the field 220 tiles out across a base that had grown for 260 minutes. "No oil corridor fits yet" came up five times.
  Plastic fell back to a workshop. Sulfur needed water 230 tiles away, which was refused.
- **Blocks went up out of order.** Every ten minutes the floorplan queued every unbuilt block whose recipe was
  unlocked: circuits before red, a second circuit block, rail, productivity modules, and engines with no steel made.
  It also queued copper-cable, underground-belt and fast-belt extras. The overseer forbade them one by one.
- **A research goal built the blue chain by itself.** Research of advanced-material-processing-2 needs blue packs,
  so the goal's "automation first" step built advanced circuits with fast belts. It ran for 30+ minutes and stalled.
- **Hand-crafting ate the time.** 198 of the first 415 minutes went to hand-crafting. That was fixed in 5cc10a4:
  yellow belts in the floorplan kit, and stored parts pulled back into kits.

### What changed

- **One build order** (`bots/brain/build_order.py`): every slot block, the labs, the oil block, steel and bricks
  through purple, in the order they go up.
  - Era 1: gears, red, labs, circuits, green.
  - Era 2: oil, advanced circuits, steel, engines, blue.
  - Era 3: bricks, the circuit copies, electric furnace, productivity module, rail, purple.

  The floorplan's own rules put up only the front step (`zones.order_check`). If that step waits on research, they ask
  for the research. `unbuilt_long`, `feeder_check`, `science_check`, `propose_inputs` and `oil_check` no longer
  queue anything out of turn.

  The deciders see the order in `zones.build_order` ("now", "then"). A factory they order themselves still goes up
  when they ask.

  A research goal no longer builds a pack's block out of turn: it ends at once and names the step that makes the
  pack. A kit's side job hand-crafts an item held by the order instead of automating it.
- **Every block fits, checked before land is taken** (`zones.assign_slots`, `Zones._plan_checked`).
  - Each block of every era through FINAL_ERA gets its own slot in build order, nearest the spine head first, so
    gears and red sit by the head.
  - Each block's peak design is checked in that slot with both kits (assembling machine 1 and 2).
  - The oil blocks are checked in the oil slots.
  - A floorplan is accepted only when all of this fits; only the reserve slots may come short. The best 6 layouts
    of each rung are tried.
  - Measured: all 22 generated maps fit every block through purple plus the oil stub; so does the real run's
    minute-20 world (138k tiles seen). On all 19 maps with crude the crude line routes and the oil design checks
    clean.
- **The oil slots are reserved with the floorplan** (`zones.place_oil_stub`). An OIL_W stub runs straight out from the
  spine, with the refinery and chemical plant slots along it, before any crude is seen.
  - Once crude is known, only a 3-wide crude line has to join it (`Zones.plan_line`).
  - The refinery takes the oil slot nearest where the line joins.
  - The oil design tries other ways of assigning blocks to slots until one checks clean.
  - On the real run's minute-277 world, the crude line routes and the oil design checks clean.
- **Block memory.**
  - Every slot design is kept in `runs/local/designs/slot_blocks.json`, the atlas design memory, shared by all runs.
  - Each built block's own design is kept with its plan (`Zones.mark_built`, `saved_design`). A plan worked out
    again after a restart, or in a later era, holds exactly what stands.
- **The bus goes only as far as the standing blocks** (`zones.bus_reach`). A partly laid line is finished as blocks
  further out go up.

Not covered: eras 4 and 5 still come from growing the spine, so those blocks are not checked in advance. None of
this has run in a real game yet.
