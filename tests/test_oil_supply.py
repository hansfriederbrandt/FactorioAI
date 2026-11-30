"""Oil and steel supply offline: pumpjacks sized from each well's real yield, steel wanted by belt factories and
the floorplan's bus counted, and a workshop floor's crude line checked before any cell is placed. Seconds, no game."""

import json
import math
from types import SimpleNamespace

import pytest

from arena import catalog

needs_catalog = pytest.mark.skipif(catalog.get().empty, reason="needs config/catalog.json (arena catalog)")


def _kn(all_tech=True):
    from brain.knowledge import Knowledge
    kn = Knowledge(json.loads(json.dumps(catalog.get().data)))
    if all_tech:
        for t in kn.tech_path("rocket-silo"):
            kn.learn_research([t])
    return kn


class Base:
    centre = (0.0, 0.0)

    def __init__(self, sites=()):
        self.sites = list(sites)

    def of(self, kind):
        return [s for s in self.sites if s.kind == kind]

    def powered_poles(self):
        return [(0, 0)]


def _jack(x, y, d="north"):
    from brain.modules import Site
    return Site("pumpjack", {"count": 1}, (x, y), entities=[("pumpjack", x, y, d)])


# ------------------------------------------------------------------ S3: yields
def test_crude_per_min_goes_by_each_wells_amount():
    from brain.world import CRUDE_UNKNOWN_PER_MIN, crude_per_min, pumpjacks_for
    w = SimpleNamespace(well_amount={(0, 0): 300000, (5, 0): 90000, (10, 0): 30000},
                        resources={"crude-oil": {(0, 0), (5, 0), (10, 0), (15, 0)}}, pos=(0.0, 0.0))
    assert crude_per_min(w, [(0.5, 0.5)]) == 600.0              # a "100%" well: 10/s
    assert crude_per_min(w, [(5, 0)]) == 180.0                  # 30%
    assert crude_per_min(w, [(10.5, 0.5)]) == 120.0             # below the 20% floor
    assert crude_per_min(w, [(15, 0)]) == CRUDE_UNKNOWN_PER_MIN  # nobody looked yet: the careful guess
    base = Base()
    # the free wells nearest the base first: 600 + 180 + 120 = 900, then unknown 300 each
    assert pumpjacks_for(w, base, 500) == 1
    assert pumpjacks_for(w, base, 700) == 2
    assert pumpjacks_for(w, base, 1200) == 4
    assert pumpjacks_for(w, base, 1300) == 5
    base.sites.append(_jack(0.5, 0.5))                            # the rich well is taken
    assert pumpjacks_for(w, base, 500) == 3


class OilRun:
    """A scan that finds one well (amount 450000) and a look that says it holds 480000."""
    budgets: dict = {}

    def act(self, action):
        return {"ok": True, "data": {}}

    def scan(self, radius, resources=None, min_tiles=4):
        return {"ok": True, "data": {"patches": [{"name": "crude-oil", "tiles": 1, "amount": 450000,
                                                  "box": [10, 10, 11, 11], "nearest": {"x": 10.5, "y": 10.5},
                                                  "centre": {"x": 10.5, "y": 10.5}, "distance": 14}]}}

    def observe(self, radius, **opts):
        self.looked = True
        return {"ok": True, "data": {"position": {"x": 0, "y": 0}, "centre": {"x": opts.get("x", 0),
                                                                              "y": opts.get("y", 0)},
                                     "radius": radius, "resources": {"crude-oil": [[10.5, 10.5, 480000]]},
                                     "obstacles": [], "water": [], "entities": []}}


def test_the_world_keeps_each_wells_amount_from_scan_and_look_and_saves_it():
    from brain.persist import _state
    from brain.world import FreeWorld, crude_per_min
    run = OilRun()
    w = FreeWorld(run, None, log=lambda *a: None)
    assert w.well_amount == {}
    wells = w.oil_wells(near=(0.0, 0.0))
    assert wells == [(10.5, 10.5)]
    assert w.well_amount[(10, 10)] == 480000                     # the look's exact figure over the scan's
    assert crude_per_min(w, wells) == 960.0
    assert _state(w, "world", [])["well_amount"] == {(10, 10): 480000}     # pickled with the world


# ------------------------------------------------------------------ S3: the goals
def _crew(kn, w, base, cells=()):
    return SimpleNamespace(kn=kn, w=w, base=base, cells=lambda: [(None, c) for c in cells], milestone_ladder=[],
                           failed_suppliers={}, _minute=lambda: 100.0)


@needs_catalog
def test_the_first_pumpjacks_are_sized_for_blue_science_on_the_wells_yields():
    from brain.roadmap import CRUDE_HEADROOM, crude_demand, pumpjack_goal
    kn = _kn()
    crude = crude_demand(SimpleNamespace(kn=kn), {"chemical-science-pack": 10})
    assert crude > 300                                         # blue at 10/min draws hundreds of crude a minute
    unknown = SimpleNamespace(resources={}, pos=(0.0, 0.0), milestones={})
    g = pumpjack_goal(_crew(kn, unknown, Base()))
    assert g["module"] == "pumpjack" and g["count"] == math.ceil(crude * CRUDE_HEADROOM / 300 - 1e-9)
    rich = SimpleNamespace(resources={"crude-oil": {(20, 20), (26, 20)}}, pos=(0.0, 0.0), milestones={},
                           well_amount={(20, 20): 3000000, (26, 20): 3000000})          # 6000/min each
    assert pumpjack_goal(_crew(kn, rich, Base()))["count"] == 1
    poor = SimpleNamespace(resources={"crude-oil": {(20 + 6 * k, 20) for k in range(12)}}, pos=(0.0, 0.0),
                           milestones={}, well_amount={(20 + 6 * k, 20): 60000 for k in range(12)})   # 120/min
    assert pumpjack_goal(_crew(kn, poor, Base()))["count"] > g["count"]


def test_a_crude_starved_floor_gets_pumpjacks_on_free_wells():
    from brain.roadmap import more_pumpjacks
    w = SimpleNamespace(resources={"crude-oil": {(0, 0), (10, 0), (20, 0)}}, pos=(0.0, 0.0),
                        well_amount={(0, 0): 300000, (10, 0): 150000, (20, 0): 150000})
    base = Base([_jack(0.5, 0.5)])                                # 600 a minute
    refinery = {"machine": "oil-refinery", "fluid_in": {"crude-oil": 900.0}}
    g = more_pumpjacks(_crew(None, w, base, [refinery]))
    assert g == {"do": "build", "module": "pumpjack", "count": 2}           # 900 x 1.2 - 600 = 480: two 300s
    assert more_pumpjacks(_crew(None, w, base, [{"fluid_in": {"crude-oil": 500.0}}])) is None   # covered
    w.resources["crude-oil"] = {(0, 0)}                           # no free well: the scout's job, not this
    assert more_pumpjacks(_crew(None, w, base, [refinery])) is None


@needs_catalog
def test_the_workshops_crude_short_goes_by_the_wells_yield():
    from brain.workshop import Workshop
    from test_workshop import FakeWorld
    kn = _kn()
    kn.unlocked.discard("advanced-oil-processing")
    for amount, short in ((3000000, False), (60000, True)):
        w = FakeWorld(kn)
        w.well_amount = {(40, -41): amount}
        d = Workshop()._design(w, Base([_jack(40.5, -40.5)]), {"item": "plastic-bar", "per_minute": 30})
        assert bool(d.get("crude_short")) is short, amount
    assert '"count": ' in d["crude_short"]


# ------------------------------------------------------------------ S4: steel
def _site(kind, params, cells=()):
    from brain.modules import Site
    s = Site(kind, params, (0, 0))
    s.cells = list(cells)
    return s


def test_steel_demand_counts_factories_and_the_bus_head_once():
    from brain.roadmap import steel_demand
    cell = {"item_in": {"steel-plate": 5.0}}
    ws = _site("workshop", {"ports": [{"item": "steel-plate", "per_minute": 5.0}]}, [cell])   # its cell counts
    fac = _site("factory", {"item": "engine-unit", "ports": [{"item": "steel-plate", "per_minute": 20.0},
                                                             {"item": "iron-gear-wheel", "per_minute": 40.0}]})
    slot = _site("factory", {"segment_block": "b1", "ports": [{"item": "steel-plate", "per_minute": 12.0,
                                                               "bus_tap": True, "fed": ["bus", "steel-plate"]}]})
    bus = _site("bus", {"ports": [{"item": "steel-plate", "per_minute": 12.0, "planned_per_minute": 30.0,
                                   "bus_head": True}]})
    trunk = _site("outpost", {"ports": [{"item": "steel-plate", "per_minute": 99.0, "trunk": True}]})
    base = Base([ws, fac, slot, bus, trunk])
    crew = SimpleNamespace(base=base, cells=lambda: [(s, c) for s in base.sites for c in s.cells])
    assert steel_demand(crew) == 5.0 + 20.0 + 30.0


@needs_catalog
def test_the_book_builds_steel_for_a_factorys_steel_port():
    from brain.crew import Crew
    from brain.modules import Site
    from brain.roadmap import roadmap

    class W:
        speed, research, stats, inventory, pos = 1.0, {}, {}, {}, (0.0, 0.0)

        def __init__(self, kn):
            self.kn = kn

        def now_tick(self):
            return 0

    kn = _kn(all_tech=False)
    kn.learn_research(["automation", "automation-science-pack", "steel-processing"])
    crew = Crew(W(kn), log=lambda *a: None)
    for _ in range(3):
        crew.base.add(Site("steam_power", {"engines": 2}, (0, 0), poles=[(0, 0)], powered=True))
    crew.base.add(Site("labs", {"count": 12}, (10, 0)))
    # its port is belted already (the link step has nothing to do), yet nothing makes the 30 steel it takes
    port = {"inserter": (0, 0), "end": (1, 0), "approach": (2, 0), "item": "steel-plate", "per_minute": 30,
            "fed": ["belt", 1]}
    crew.base.add(Site("factory", {"item": "engine-unit", "per_minute": 10, "ports": [port]}, (50, 0)))
    from brain.supply import supply_goal
    want = supply_goal(crew, "steel-plate", 30, headroom=1.1)
    assert want is not None
    assert roadmap(crew)["next_step"] == want


# ------------------------------------------------------------------ M5: the crude line, checked up front
class ZoneWorld:
    """test_workshop's open ground with reserved land (zones) and a wall of cliffs; free() refuses both."""

    def __init__(self, kn, reserved=(), wall=()):
        from test_workshop import FakeWorld
        self._w = FakeWorld(kn)
        self._w.seen = {(x, y) for x in range(-60, 200) for y in range(-60, 200)}
        self._w.cliffs |= set(wall)
        self.reserved = set(reserved)

    def __getattr__(self, k):
        return getattr(self._w, k)

    def free(self, tiles, need_seen=True):
        return all(t not in self.reserved for t in tiles) and self._w.free(tiles, need_seen)


@needs_catalog
def test_a_pumpjack_whose_output_lies_on_reserved_land_is_turned():
    """Run 20261130-150303: a pumpjack's output tile lay on the floorplan's spine; every plastic build failed on
    "no pipe route for crude-oil ... 0 tiles away" (floors saved in runs/local/20261130-150303-d45781/chiplets)."""
    from brain.workshop import Workshop
    kn = _kn()
    out = kn.ports("pumpjack", 40.5, -40.5, "north")[0]["target"]
    w = ZoneWorld(kn, reserved={(out[0] + dx, out[1] + dy) for dx in (-1, 0, 1) for dy in (-2, -1, 0)})
    ws = Workshop()
    d = ws._design(w, Base([_jack(40.5, -40.5)]), {"item": "plastic-bar", "per_minute": 10})
    turned = d["rotate"].get((40.5, -40.5))
    assert turned and turned != "north"
    new = kn.ports("pumpjack", 40.5, -40.5, turned)[0]["target"]
    assert d["nets"].pipe.get(new) == "crude-oil" and out not in d["nets"].pipe


@needs_catalog
def test_a_floor_the_crude_cannot_reach_is_swapped_before_any_cell_is_placed():
    """A wall of cliffs between the base and the oil: the floor by the base gets no crude line, so the cells go
    on a floor beside the pumpjacks, and the refinery takes the slot nearest them."""
    from brain.workshop import Workshop
    kn = _kn()
    kn.unlocked.discard("advanced-oil-processing")
    wall = {(x, y) for x in range(60, 76) for y in range(-60, 200)}    # wider than an underground pipe's reach
    w = ZoneWorld(kn, wall=wall)
    ws = Workshop()
    base = Base([_jack(90.5, 50.5)])
    d = ws._design(w, base, {"item": "plastic-bar", "per_minute": 10})
    floor = d["district"]
    assert floor.box()[0] > 75                                   # east of the wall, with the oil
    assert d["routes"].get("crude-oil")
    assert any("goes on floor" in m for m in w.logs)
    ref = next(c for c in d["cells"] if c["machine"] == "oil-refinery")
    port = kn.ports("pumpjack", 90.5, 50.5, "north")[0]["target"]
    dist = lambda c: math.dist((c["x"], c["y"]), port)
    assert all(dist(ref) <= dist(c) + 1e-6 for c in d["cells"])      # on the floor's edge facing the oil
