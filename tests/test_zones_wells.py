"""Crude wells found after the floorplan was drawn keep their ground (Zones.keep_wells_clear). Run 20261130-150303:
all three wells lay inside the spine 205 tiles out, where its bus and the later eras' slots would have met the
pumpjacks. The spine is cut short before them when nothing open uses the part past them; otherwise only the wells'
ground is carved out of the reserved land. Growth goes round them, and the oil corridor can reach them again.

Fixture spine (factorio-123): cells 0-5 run south from (30, 35), 6-8 west along y 275, 9-10 north at x -90;
segment 1 uses make-0..3, reserve-0..1 and science-0, all beside cells 0-5."""

from types import SimpleNamespace

from brain import zones
from brain.modules import Base
from test_zones import FIXTURE, brain_world, bus_crew, planned

_OLD: dict = {}


def fresh_zones(path=FIXTURE):
    """The fixture's zones as an era-2 floorplan (the geometry these tests name: the first floorplan reserves up to
    FINAL_ERA now, a longer spine), copied per test."""
    import pickle
    from types import SimpleNamespace
    if path not in _OLD:
        from atlas.world.scan import MapScan
        saved = zones.PLAN_LADDER, zones.OIL_STUB
        zones.PLAN_LADDER, zones.OIL_STUB = (2, 1), False     # the geometry these tests name: no oil stub
        try:
            scan = MapScan.load(path)
            w, base = brain_world(scan)
            z = zones.Zones()
            zones.attach(SimpleNamespace(w=w), z)
            z.reserve(w, base)
            z.open_segment(1, w)
        finally:
            zones.PLAN_LADDER, zones.OIL_STUB = saved
        _OLD[path] = (scan, w, z)
    scan, w, z = _OLD[path]
    z2 = pickle.loads(pickle.dumps(z))
    z2._world = w
    z2._seg = dict(z._seg)
    for st in z2.opened.values():
        st["built"] = {}
    return scan, w, z2, z2.segment(1)

PAST = {(10, 295)}            # in cell 7 (-10, 275), past every slot segment 1 uses
ON_SCIENCE = {(50, 205)}      # in cell 4 (30, 195): cutting there would drop science-0, which segment 1 uses


def _cell_hits(sp, tiles) -> list[int]:
    W = sp.width
    return [k for k, c in enumerate(sp.cells) if any(c[0] <= x < c[0] + W and c[1] <= y < c[1] + W for x, y in tiles)]


def test_wells_past_the_used_part_cut_the_spine_short():
    scan, w, z, seg = fresh_zones()
    before = {b.key: b.slot.id for b in seg.blocks if b.ok}
    lines = {(e.name, tuple(map(tuple, e.tiles))) for e in seg.bus.entities if e.kind != "pole"}
    sp = z.corridors["spine"]
    assert _cell_hits(sp, PAST) == [7]
    logs = []
    rec = z.keep_wells_clear(PAST, log=logs.append)
    assert rec["how"] == "cut" and rec["spine_cells"] == f"{len(sp.cells)} -> 7"
    new = z.corridors["spine"]
    assert new.cells == sp.cells[:7] and len(new.path) == 6 * new.width + 1
    assert new.cell_dirs[-1] == (0, 1)                      # its end faces the way it came in, not the old corner
    keep = zones.well_ground(PAST)
    assert not keep & new.tiles and not keep & z.block      # the wells' ground is open land again
    gone = sp.tiles - new.tiles
    assert len(gone) == 4 * sp.width ** 2 and not gone & z.block and not gone & z.bus_tiles
    assert not _cell_hits(new, keep)
    # no slot segment 1 uses went, and segment 1 worked out again on the shorter spine is the same segment
    assert not set(rec["dropped_slots"]) & set(before.values())
    seg2 = z.segment(1)
    assert {b.key: b.slot.id for b in seg2.blocks if b.ok} == before
    assert {(e.name, tuple(map(tuple, e.tiles))) for e in seg2.bus.entities if e.kind != "pole"} == lines
    assert any("cut short" in m for m in logs)
    # the deciders see it
    note = z.summary()["wells_kept_clear"]
    assert note["how"] == "cut" and note["wells"] == [[10, 295]]
    # the same wells again: nothing more to do, the record of the cut stays
    assert z.keep_wells_clear(PAST)["how"] == "cut" and z.corridors["spine"] is new


def test_wells_beside_an_open_segments_slot_are_carved_out_not_cut():
    scan, w, z, seg = fresh_zones()
    sp = z.corridors["spine"]
    cells, tiles, nslots = list(sp.cells), set(sp.tiles), len(z.slots)
    assert _cell_hits(sp, ON_SCIENCE) == [4]
    logs = []
    rec = z.keep_wells_clear(ON_SCIENCE, log=logs.append)
    assert rec["how"] == "carved" and "science-0" in rec["why"]
    assert z.corridors["spine"].cells == cells and z.corridors["spine"].tiles == tiles and len(z.slots) == nslots
    keep = zones.well_ground(ON_SCIENCE)
    assert not keep & z.block and rec["carved_tiles"] == len(keep)      # pumpjacks may go up there
    assert not z.blocks(keep)
    assert any("carved out" in m for m in z.warnings) and any("carved out" in m for m in logs)


def test_an_unused_slot_on_a_well_is_dropped_a_used_one_carved():
    scan, w, z, seg = fresh_zones()
    used, _ = z._used_slots()
    spare = next(s for s in z.slots if s.zone == "reserve" and s.id not in used and s.corridor == "spine")
    x0, y0, sw, sh = spare.rect
    well = (x0 + sw // 2, y0 + sh // 2)
    rec = z.keep_wells_clear({well})
    assert spare.id in rec["dropped_slots"] and spare.id not in {s.id for s in z.slots}
    assert not spare.tiles & z.block and rec["how"] == "clear"
    # a slot segment 1 uses keeps its slot, only the well's ground is carved out of it
    scan, w, z, seg = fresh_zones()
    mine = next(b.slot for b in seg.blocks if b.ok and b.slot.id == "make-1")
    x0, y0, sw, sh = mine.rect
    well = (x0 + 3, y0 + sh // 2)
    if _cell_hits(z.corridors["spine"], zones.well_ground({well})):
        well = (x0 + sw - 4, y0 + sh // 2)
    rec = z.keep_wells_clear({well})
    assert rec["how"] == "carved" and "make-1" in rec["why"] and mine.id in {s.id for s in z.slots}
    assert not zones.well_ground({well}) & z.block


def test_the_build_hook_keeps_wells_clear_once_per_change_and_retries_the_oil_corridor():
    scan, w, z, seg = fresh_zones()
    crew = bus_crew(z, Base())
    crew.w.resources = {"crude-oil": set(PAST)}
    z.oil_tried = 25.0
    note = zones.wells_check(crew, z, 30.0)
    assert "cut short" in note and z.oil_tried is None and z.wells_seen == sorted(PAST)
    z.oil_tried = 30.0
    assert zones.wells_check(crew, z, 31.0) == "" and z.oil_tried == 30.0     # the same wells: nothing again
    # a new well, nowhere near the floorplan: looked at once, nothing to do, the cut stays on record
    crew.w.resources = {"crude-oil": set(PAST) | {(10, 300)}}
    assert zones.wells_check(crew, z, 32.0) == "" and z.wells_clear["how"] == "cut"
    st = zones.bus_state(crew, z)["1"]
    assert st["wells_kept_clear"]["how"] == "cut"


def test_the_spine_grows_round_known_wells_and_the_oil_corridor_reaches_them():
    import pickle
    _, w, base, _, _ = planned(FIXTURE)
    scan, w, z, seg = fresh_zones()
    z.keep_wells_clear(PAST)
    keep = zones.well_ground(PAST)
    snap = z.snapshot(w, base)                  # the fixture world knows no crude: the wells come from the zones
    snap["yard"] = z.yard
    # a floorplan that forgot the wells grows straight back over them (atlas grows with allow_ore=True)
    blind = pickle.loads(pickle.dumps(z))
    blind._world, blind.wells_kept = w, set()
    regrown, _ = blind.plan_more(snap, 4)
    assert regrown is not None and _cell_hits(regrown, keep)
    # this one keeps off them, its new slots too
    grown, slots = z.plan_more(snap, 4)
    assert grown is None or (not _cell_hits(grown, keep) and not any(s.tiles & keep for s in slots))
    # the oil corridor: the cut spine's end is no longer on the field, so place_oil reaches it
    from atlas.world.scan import CRUDE
    osnap = z.snapshot(w, base)
    osnap["yard"] = z.yard
    osnap["scan"].ore.update({t: CRUDE for t in PAST})
    corr, oslots = z.plan_oil(osnap)
    assert "oil" in corr and not corr["oil"].tiles & z.block


def test_a_floorplan_drawn_with_wells_known_keeps_off_them():
    _, w, base, _, _ = planned(FIXTURE)
    snap = zones.Zones().snapshot(w, base)
    snap["wells"] = PAST | ON_SCIENCE
    _, _, fp = zones.Zones().plan(snap=snap)
    keep = zones.well_ground(PAST | ON_SCIENCE)
    assert fp is not None and "spine" in fp.corridors
    assert not fp.corridors["spine"].tiles & keep and not any(s.tiles & keep for s in fp.slots)


def test_no_wells_or_no_floorplan_changes_nothing():
    z = zones.Zones()
    assert z.keep_wells_clear({(0, 0)})["how"] == "clear"
    crew = SimpleNamespace(w=SimpleNamespace(resources={}), log=lambda *a: None)
    assert zones.wells_check(crew, z, 1.0) == ""
