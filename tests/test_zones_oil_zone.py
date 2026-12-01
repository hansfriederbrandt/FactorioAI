"""The oil block in the floorplan (bots/brain/oil_zone.py): the zones' oil slots sized for the final era, real well
yields in the map scan, a clean oil zone (refinery, chemical plants, pumpjack field, pipes, water, belts to the
spine's oil terminals), the oil_zone module placing it with recipes set, plastic and sulfur routed to it (or to the
workshop when it does not fit), and the bus taking plastic and sulfur from the oil corridor, not the head.

Offline on a generated map with crude (runs/atlas/maps of the main checkout; skipped when none is there)."""

import pickle
from types import SimpleNamespace

import pytest

from test_zones import FakeWorld, _maps_dir, brain_world, bus_crew

CANDIDATES = ("factorio-1565777318", "factorio-2161291312", "factorio-2637488131", "factorio-2723137312")
_CACHE: dict = {}


@pytest.fixture(autouse=True)
def zones_on():
    from brain import zones
    old = zones.ENABLED
    zones.ENABLED = True
    yield
    zones.ENABLED = old


def _planned():
    """(scan, world, base, zones with segment 1 open and the oil corridor reserved, zones before the oil corridor)
    for the first candidate map whose oil zone designs clean; once per session."""
    if "v" in _CACHE:
        return _CACHE["v"]
    from atlas.world.scan import MapScan
    from brain import oil_zone, zones
    d = _maps_dir()
    got = None
    for name in CANDIDATES if d is not None else ():
        p = d / f"{name}.json"
        if not p.exists():
            continue
        scan = MapScan.load(p)
        w, base = brain_world(scan)
        z = zones.Zones()
        zones.attach(SimpleNamespace(w=w), z)
        z.reserve(w, base)
        if not z.reserved:
            continue
        z.open_segment(1, w)
        before = pickle.loads(pickle.dumps(z))
        before._world, before._seg = w, dict(z._seg)
        if not z.reserve_oil(w, None) or oil_zone.design_oil(z, None, w, base) is None:
            continue
        got = (scan, w, base, z, before)
        break
    _CACHE["v"] = got
    return got


def _fresh():
    got = _planned()
    if got is None:
        pytest.skip("no generated map with crude whose oil zone fits (runs/atlas/maps)")
    scan, w, base, z, before = got
    z2 = pickle.loads(pickle.dumps(z))
    z2._world = w
    z2._fp = z.floorplan(w)                 # shared, read only (design_oil works on a copy of its ledger)
    z2._oil = dict(z.__dict__.get("_oil") or {})
    return scan, w, base, z2, before


def _field_wells(z, w):
    from brain import oil_zone
    zone = oil_zone.design_oil(z, None, w, None)
    return zone, sorted(zone.field.wells)


# ------------------------------------------------------------------ the oil slots and the design
def test_oil_slots_are_sized_for_the_final_era_and_the_zone_designs_clean():
    from brain import oil_zone, zones
    scan, w, base, z, _ = _fresh()
    kit = zones.kit_for(w)
    specs = oil_zone.oil_specs(kit)
    assert [s.product for s in specs] == ["petroleum-gas", "plastic-bar", "sulfur"]
    assert zones.oil_slot_count(kit) == len(specs) == 3
    assert len([s for s in z.slots if s.zone == "oil"]) == 3              # one slot per fluid block, not one
    zone = oil_zone.design_oil(z, kit, w, base)
    assert zone is not None, z.oil_why
    assert zone.problems == [] and zone.check() == []
    assert {spec.product for spec, _, _ in zone.blocks} == {"petroleum-gas", "plastic-bar", "sulfur"}
    assert sorted((t.item, t.io) for t in zone.terms) == [("coal", "sink"), ("plastic-bar", "src"), ("sulfur", "src")]
    assert zone.pump is not None and zone.field.wells
    # nothing of it on our buildings, the start yard's ore or another corridor's ground
    ents = zone.all_entities()
    tiles = [t for e in ents for t in e.tiles]
    assert len(tiles) == len(set(tiles))                                 # no two pieces on one tile
    assert not set(tiles) & set(w.used)
    sp = z.corridors["spine"].tiles
    assert not set(tiles) & sp                                           # the bus's own land stays the bus's


def test_well_amounts_go_into_the_scan_and_size_the_pumpjacks():
    from brain import oil_zone, zones
    scan, w, base, z, _ = _fresh()
    _, wells = _field_wells(z, w)
    all_wells = sorted(t for t, n in scan.ore.items() if n == "crude-oil")
    old = dict(getattr(w, "well_amount", {}) or {})
    try:
        # rich wells: 3,000,000 = 100 crude/s each, so one pumpjack covers 1.2 x the refinery's crude
        w.well_amount = {t: 3_000_000 for t in all_wells}
        sc = zones.scan_from_world(w)
        own = [p for p in sc.patches if p.name == "crude-oil" and p.tiles == 1]
        assert {(p.box[0], p.box[1]) for p in own} == set(all_wells) and all(p.amount == 3_000_000 for p in own)
        from atlas.design.oilfield import well_amounts
        fp = SimpleNamespace(scan=sc)
        assert set(well_amounts(fp, all_wells).values()) == {3_000_000}
        z._fp, z._oil = None, {}
        rich = oil_zone.design_oil(z, None, w, base)
        assert rich is not None, z.oil_why
        assert len(rich.field.wells) == 1
        assert rich.field.crude_per_s >= oil_zone.SUPPLY * rich.need
        assert sum(1 for e in rich.all_entities() if e.name == "pumpjack") == 1
        # poor wells (the 20% floor: 2 crude/s each): every well of the field gets its pumpjack
        w.well_amount = {t: 1000 for t in all_wells}
        z._fp, z._oil = None, {}
        poor = oil_zone.design_oil(z, None, w, base)
        assert poor is not None, z.oil_why
        assert len(poor.field.wells) >= len(wells) >= 1
        assert set(poor.field.wells.values()) == {zones.WELL_FLOOR}
    finally:
        w.well_amount = old


# ------------------------------------------------------------------ the module
class OilFakeWorld(FakeWorld):
    def __init__(self, zones=None):
        super().__init__(zones)
        self.picked = []

    def pickup(self, name, x, y, direction="north"):
        self.picked.append((name, x, y))
        return True


def test_the_module_builds_the_zone_with_recipes_set_and_takes_up_a_trigger_pumpjack():
    from brain import oil_zone
    from brain.crew import Crew
    from brain.modules import MODULES, Base, Site
    scan, w, base, z, _ = _fresh()
    all_wells = sorted(t for t, n in scan.ore.items() if n == "crude-oil")
    old = dict(getattr(w, "well_amount", {}) or {})
    try:
        w.well_amount = {t: 1000 for t in all_wells}         # every well needed: the trigger pumpjack's too
        z._fp, z._oil = None, {}
        z.floorplan(w)
        zone0 = oil_zone.design_oil(z, None, w, None)
        assert zone0 is not None, z.oil_why
        well = sorted(zone0.field.wells)[0]
        fw = OilFakeWorld(z)
        fw.used = set(w.used)
        b = Base()
        jack = b.add(Site("pumpjack", {"count": 1}, (well[0] + 0.5, well[1] + 0.5)))
        jack.entities = [("pumpjack", well[0] + 0.5, well[1] + 0.5, "north")]
        fw.used |= {(well[0] + i, well[1] + j) for i in (-1, 0, 1) for j in (-1, 0, 1)}
        mod = MODULES["oil_zone"]
        assert mod is not None and mod.name == "oil_zone"
        kit = mod.kit(fw, b, {})
        assert kit.get("oil-refinery", 0) >= 1 and kit.get("chemical-plant", 0) >= 2 and kit["offshore-pump"] == 1
        assert {"basic-oil-processing", "plastic-bar", "sulfur"} <= mod.recipes(fw, b, {})
        site = mod.build(fw, b, {})
        placed = fw.run.placed
        assert placed[0][0] == "offshore-pump"                         # the pump first
        assert sum(1 for p in placed if p[0] == "pumpjack") == len(zone0.field.wells)
        assert {"basic-oil-processing", "plastic-bar", "sulfur"} <= set(fw.run.recipes)
        assert len(fw.run.recipes) == sum(1 for p in placed if p[0] in ("oil-refinery", "chemical-plant"))
        assert fw.picked == [("pumpjack", well[0] + 0.5, well[1] + 0.5)]    # taken up, put back facing the pipes
        assert jack not in b.sites
        assert site.kind == "oil_zone" and site.params["items"] == ["plastic-bar", "sulfur"]
        assert site.params["bus_out"] == ["plastic-bar", "sulfur"] and site.poles and site.electric is False
        b.add(site)
        site.entities = [(p[0], p[1], p[2], p[3]) for p in placed]
        assert site.electric                                          # the crew connects it to the grid
        assert Crew.makes(SimpleNamespace(base=b), "plastic-bar") and Crew.makes(SimpleNamespace(base=b), "sulfur")
        assert z.oil_terms and sorted(i for i, _, _ in z.oil_terms) == ["coal", "plastic-bar", "sulfur"]
        with pytest.raises(Exception):
            mod.build(fw, b, {})                                      # one oil block
    finally:
        w.well_amount = old


def test_a_pumpjack_a_workshop_draws_on_keeps_its_well():
    from brain import oil_zone
    scan, w, base, z, _ = _fresh()
    zone0, wells = _field_wells(z, w)
    well = wells[0]
    from brain.modules import Base, Site
    b = Base()
    ws = b.add(Site("workshop", {"item": "sulfur"}, (well[0] + 0.5, well[1] + 0.5)))
    ws.entities = [("pumpjack", well[0] + 0.5, well[1] + 0.5, "north")]
    z._oil = {}
    zone = oil_zone.design_oil(z, None, w, b)
    if zone is None:                                          # the field's only well taken: no zone, said why
        assert z.oil_why
        return
    assert well not in zone.field.wells and not zone.lift
    assert not any(e.name == "pumpjack" and (e.x + 1, e.y + 1) == well for e in zone.all_entities())


# ------------------------------------------------------------------ goals and the bus
def _crew(z, w, base, unlocked=()):
    return SimpleNamespace(zones=z, w=w, base=base, kn=SimpleNamespace(unlocked=set(unlocked), researched=set()),
                           log=lambda *a: None, _minute=lambda: 100.0, urgent=[], plan_queue=[],
                           closeout_queue=[], current=None)


def test_plastic_and_sulfur_go_to_the_oil_zone_when_it_fits_else_to_the_workshop(monkeypatch):
    from brain import oil_zone, zones
    scan, w, base, z, before = _fresh()
    crew = _crew(z, w, base)
    for item in ("plastic-bar", "sulfur"):
        g = zones.input_goal(item, 30.0, "test", crew)
        assert g["do"] == "build" and g["module"] == "oil_zone"
        assert zones.input_goal(item, 30.0, "test")["module"] == "workshop"     # no crew: as before
    assert zones.input_goal("battery", 30.0, "test", crew)["module"] == "workshop"  # the workshop keeps the rest
    assert zones.input_goal("coal", 30.0, "test", crew)["module"] == "electric_mine"
    # no oil corridor: the workshop as today
    crew0 = _crew(before, w, base)
    assert zones.input_goal("plastic-bar", 30.0, "test", crew0)["module"] == "workshop"
    # an oil zone that does not fit: the workshop
    z.__dict__["_oil"] = {}
    monkeypatch.setattr(oil_zone, "_build", lambda *a, **k: SimpleNamespace(problems=["no room"], check=lambda: []))
    assert zones.input_goal("sulfur", 30.0, "test", crew)["module"] == "workshop"
    assert "no room" in z.oil_why
    monkeypatch.undo()
    z.__dict__["_oil"] = {}
    # era 1 takes neither: the next plan decides (it would take them from the oil corridor)
    z.opened[1].pop("oil_terms", None)
    assert oil_zone.uses_bus(z, 1)
    assert zones.input_goal("plastic-bar", 30.0, "test", crew)["module"] == "oil_zone"


def test_the_oil_zone_is_proposed_once_oil_processing_is_in():
    from brain import oil_zone
    scan, w, base, z, _ = _fresh()
    z.__dict__.pop("order_v", None)      # an older world: no build order (tests/test_build_order.py has the new rules)
    crew = _crew(z, w, base)
    assert oil_zone.oil_check(crew, z, 100.0) == ""                       # not researched yet
    crew.kn.unlocked = set(oil_zone.UNLOCK)
    assert "oil block queued" in oil_zone.oil_check(crew, z, 100.0)
    assert {k: v for k, v in crew.urgent[-1].items() if k != "reflex"} == {"do": "build", "module": "oil_zone"}
    assert oil_zone.oil_check(crew, z, 110.0) == ""                       # not again before ASK_GAP_MIN


def test_the_blue_plan_takes_plastic_and_sulfur_from_the_oil_corridor_not_the_head():
    from brain import zones
    scan, w, base, z, _ = _fresh()
    seg2 = z.segment(2, w)
    assert not seg2.problems, seg2.problems[:3]
    oil = seg2.__dict__.get("oil_terms") or []
    assert sorted((t.item, t.io) for t in oil) == [("coal", "sink"), ("plastic-bar", "src"), ("sulfur", "src")]
    head = [t.item for t in seg2.head]
    assert "plastic-bar" not in head and "sulfur" not in head and "coal" in head
    srcs = {(t.item, t.owner) for ln in seg2.bus.lines.values() for t in ln.terms if t.io == "src"}
    assert ("plastic-bar", "corridor:oil") in srcs and ("sulfur", "corridor:oil") in srcs
    # an opened plan keeps what it opened with; one opened before the oil block keeps its head lines
    z._seg = {}
    z.opened[2] = {"built": {}, "minute": 0.0, "kit": seg2.kit, "keep_all": True, "final_labs": True,
                   "growth": False, "keep_cover": True}
    old = z.segment(2, w)
    assert not old.__dict__.get("oil_terms") and "plastic-bar" in [t.item for t in old.head]
    from brain import oil_zone
    assert not oil_zone.uses_bus(z, 2)
    assert zones.input_goal("plastic-bar", 30.0, "test", _crew(z, w, base))["module"] == "workshop"


def test_the_oil_zones_coal_line_is_laid_and_fed_at_the_head_once_it_stands():
    from brain import zones
    from brain.modules import Base, Site
    scan, w, base, z, _ = _fresh()
    seg2 = z.segment(2, w)
    b = Base()
    crew = bus_crew(z, b)
    assert zones.oil_lines(crew, seg2) == set()
    b.add(Site("oil_zone", {"items": ["plastic-bar", "sulfur"], "bus_out": ["plastic-bar", "sulfur"]}, (0, 0)))
    assert zones.oil_lines(crew, seg2) == {"coal"}


def test_reserving_oil_after_the_era_one_bus_is_laid_moves_no_laid_piece():
    from brain import zones
    scan, w, base, z, before = _fresh()
    from brain.modules import Base
    z1 = pickle.loads(pickle.dumps(before))
    z1._world = w
    seg = z1.segment(1, w)
    crew = bus_crew(z1, Base())
    for blk in seg.blocks:                                     # every block of era 1 built: every line laid
        z1.mark_built(blk, (0, 0))
    zones.lay_bus(crew, 1, seg.inputs_of(z1.active_blocks(1)))
    laid = {(p[0], round(p[1] * 2) / 2, round(p[2] * 2) / 2, p[3]) for p in crew.w.run.placed}
    assert laid
    assert z1.reserve_oil(w, None)
    z1._seg = {}
    seg_b = z1.segment(1, w)
    jobs = {(s.name, round(s.x * 2) / 2, round(s.y * 2) / 2, s.direction) for job in seg_b.jobs().values()
            for s in job}
    assert laid <= jobs                                        # every laid piece is still planned where it stands
    assert not seg_b.__dict__.get("oil_terms")                 # era 1 takes no plastic: no oil terminals
    oil_tiles = set().union(*(c.tiles for c in z1.corridors.values() if c.kind == "oil"))
    assert not {(int(p[1]), int(p[2])) for p in laid} & oil_tiles
