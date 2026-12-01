# Bot integration plan: `main` into `dev`

Baseline: compare the local `main` (`783378b`) and `dev` (`1cfd72e`) refs. This plan covers only the two requested
areas: expansion of existing sites, and ore-field/inventory safety. Integrate behavior into the `dev` architecture;
do not replace whole files or undo unrelated `dev` changes.

## 1. Expand existing sites in place

- `{"do": "grow", "site": id, "count": n}` supports straight `electric_mine` rows, dense `outpost` fields, and
  built floorplan slot factories. Mine rows grow at an open end; fields fill unused drill positions and then extend
  upstream, with the existing collector belt and pole network retained.
- A dense field grows only within its belt capacity and the linked smelting column's remaining throughput. When
  needed and possible, the column grows at its foot first; a linked plate line, occupied/ore-reserved ground, or
  the column's size limit prevents unsafe growth.
- Slot blocks add machines within their existing Atlas slot, extend their internal belts, and preserve the planned
  ports and bus taps. Slot copies and machine upgrades remain fallbacks when no in-place growth fits.
- New electric-mine and outpost build goals first try compatible nearby mines. If growth cannot satisfy enough of
  the request, the remaining count is built as a new site; planned fields, replacements, and explicit `no_grow`
  builds bypass this redirect.
- A refused mine placement rolls back the added buildings and restores its recorded site lists. Slot growth records
  partial placements as repairable gaps and persists the expanded design and port rates.

## 2. Preserve ore patches when routing belts

- Add an optional ore-ground cost to `belts.route_belt` and a helper that gathers known ore tiles. Keep the
  parameter optional so existing callers and tests remain compatible.
- Prefer routes around ore patches, allow underground crossings, and retain the reference behavior of retrying
  without the soft ore cost if the preferred route cannot be found.
- Pass the known ore ground from ordinary belt-link and outpost-trunk routing. Do not prohibit a route outright:
  the cost is a preference, not a hard obstacle.

## 3. Recover from a full inventory while hand-mining

- Restore the crew's bounded storage-space callback using its existing inventory/storage policy.
- In `FreeWorld.mine`, if the game reports `inventory_full`, request space at most once per mining call and retry
  the same mining loop when space was made. If it cannot make space, raise the existing `BuildError`; do not
  silently report success or retry indefinitely.

## Validation

- Add focused tests for mine-row, dense-field, smelting-column, and slot growth; belt route preference and no-route
  fallback; and the one-time inventory-space retry. Verify automatic mine-growth dispatch, report capacity, and
  preserved copy/upgrade fallbacks.
- Run the focused growth, belt-integrity, fuel/link, and inventory tests first; then run the repository's full
  Python test suite if the focused tests pass.
- Check syntax and relevant Pylance diagnostics for changed Python files. Do not change unrelated branch behavior.

## Upgrade 2026-12-01

Integrated upstream `main` at `53a5f7cf8957104d88f9b9164f01bccbfe17280e` into
`integrate/upstream-2` on top of `dev` at `2053102e00fc14830841f7e6e22f2fc0809195d0`.
The upgrade preserves `dev` repeated-attempt limiting, mine/slot in-place growth, save
compatibility, and soft local-run shutdown behavior. It adds upstream bus and tree safety,
bounded goals and saves, linear zones/build order, oil sizing and the oil zone, mall/depot
throughput, blue-metrics tooling, and opt-in Claude provider support.
