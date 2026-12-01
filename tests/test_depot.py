"""The crew's construction plates come from a depot a belt fills, not hand-mined ore (run 20261130-103306: 173
hand-smelts and 70 hand-mines of 40 ore, 80 game seconds each, while eight columns made the plates)."""

from types import SimpleNamespace

from brain.crew import Crew
from brain.modules import MODULES, Base, Site


def test_a_depot_stands_by_a_powered_pole_with_its_belt_way_in_kept_free():
    used, placed = set(), []
    w = SimpleNamespace(pos=(0, 0), keepout=set(), free=lambda tiles: not (set(tiles) & used),
                        free_belt=lambda t: t not in used,
                        place=lambda name, x, y, d, tiles: placed.append((name, x, y, d)) or used.update(tiles))
    base = Base()
    base.powered_poles = lambda: [(10, 10)]
    site = MODULES["depot"].build(w, base, {"item": "iron-plate"})
    pt = site.params["ports"][0]
    assert pt["item"] == "iron-plate" and pt["per_minute"] == MODULES["depot"].RATE and pt["fed"] is None
    ins = tuple(pt["inserter"])
    assert abs(ins[0] - 10) <= 2 and abs(ins[1] - 10) <= 2                 # inside the pole's supply area
    assert {n for n, *_ in placed} == {"iron-chest", "inserter"}
    assert tuple(pt["end"]) in w.keepout and tuple(pt["approach"]) in w.keepout
    assert site.chests == [(pt["chest"][0] + 0.5, pt["chest"][1] + 0.5, "iron-plate")]


def _crew():
    c = Crew.__new__(Crew)
    c.base, c.links, c.logs = Base(), [], []
    c.log = c.logs.append
    c._minute = lambda: 100.0
    c.kn = SimpleNamespace(unlocked={"underground-belt", "long-handed-inserter"})
    return c


def test_the_crew_builds_one_depot_when_plates_leave_on_belts():
    c = _crew()
    col = c.base.add(Site("smelter_column", {"line": {"source": (0, 0)}}, (0, 0)))
    col.plate_furnaces = [(1, 1, "iron-plate")]
    goals = []
    c.build = lambda g: goals.append(g) or c.base.add(Site("depot", {"item": "iron-plate"}, (5, 5))) and "built"
    assert c._ensure_depot("iron-plate") is True and goals[0]["module"] == "depot"
    assert c._ensure_depot("iron-plate") is False and len(goals) == 1     # one stands: not again
    assert c._ensure_depot("copper-plate") is False                        # no copper leaves on a belt


def test_a_fed_depot_counts_as_a_plate_source():
    c = _crew()
    d = c.base.add(Site("depot", {"item": "iron-plate", "ports": [{"item": "iron-plate", "fed": ["link"]}]}, (5, 5)))
    d.chests = [(5.5, 6.5, "iron-plate")]
    assert c._plate_sources("iron-plate") == [(5.5, 6.5, MODULES["depot"].RATE, None)]
