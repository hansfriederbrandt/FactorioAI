"""Growth in place (bots/brain/slot_grow.py, zones.grow_in_place): a flat-out slot block gets more machines inside its
own slot, its strips made longer, the same ports (bus taps, out line) and the old buildings untouched; the grown
design is rated honestly (DRC re-checks it) and stands in the plan, so the bus head sees the larger demand.

Run 20261130-103306: green science stood at 3 assemblers in a slot whose strips used 15 of its 34 rows and could
only grow by faster machines (science blocks get no copies)."""

import pickle

from brain import zones
from brain.modules import Base, Site
from test_zones import bus_crew, fresh_zones

GREEN = "logistic-science-pack"


def _block(seg, item):
    return next(b for b in seg.blocks if b.product == item and b.ok and not b.growth)


def _site(z, blk, base=None):
    base = base or Base()
    site = base.add(Site("factory", {"item": blk.product, "slot": blk.slot.id, "segment_block": blk.key,
                                     "per_minute": round(blk.spec.per_s * 60, 2),
                                     "ports": [{"item": p["item"], "per_minute": round(p["rate"] * 60, 2)}
                                               for p in blk.ports if p["io"] == "in"]}, (0, 0),
                         entities=[("assembling-machine-1", 1.5, 1.5, "north")]))
    z.mark_built(blk, (0, 0))
    return base, site


def test_green_science_grows_in_place_on_the_same_ports_and_passes_the_drc():
    from atlas.design.drc import drc
    from brain import slot_grow
    scan, w, z, seg = fresh_zones()
    green = _block(seg, GREEN)
    plan = zones.in_place_plan(z, green)
    assert plan is not None
    assert plan.per_s > green.spec.per_s * 1.2                                # more packs
    assert plan.machines.get(GREEN, 0) >= 1                                  # pack assemblers added
    assert slot_grow.extends(green.wd.design, plan.design)                   # nothing built is touched
    assert not drc(plan.design, seg.kit)                                     # rated and checked like a design
    f = plan.per_s / green.spec.per_s
    old = {(p.io, p.x): p.rate for p in green.wd.design.ports}
    for p in plan.design.ports:                                              # the same ports, their rates scaled
        assert (p.io, p.x) in old
        for item, v in p.rate.items():
            assert abs(v - old[(p.io, p.x)][item] * f) < 1e-9
    assert len(plan.design.ports) == len(old)
    wd = plan.design.to_world(green.slot.rect, green.slot.side)
    assert {wd.tile(t) for e in plan.added for t in e.tiles} <= set(green.slot.tiles)     # inside its own slot
    # it keeps growing while the slot has room, and stops when it is full (then faster machines)
    d, spec, steps = plan.design, plan.spec, 1
    while steps < 10:
        nxt = slot_grow.extend(d, spec, seg.kit, slot_tiles=set(green.slot.tiles), to_world=green.wd.tile)
        if nxt is None:
            break
        assert nxt.per_s > spec.per_s and not drc(nxt.design, seg.kit)
        d, spec, steps = nxt.design, nxt.spec, steps + 1
    assert steps < 10


def test_no_growth_past_what_the_bus_lines_carry_and_none_for_the_labs():
    from brain import slot_grow
    scan, w, z, seg = fresh_zones()
    green = _block(seg, GREEN)
    assert slot_grow.extend(green.wd.design, green.spec, seg.kit, fits=lambda spec, f: False) is None
    labs = next(b for b in seg.blocks if b.spec.kind == "labs" and b.ok)
    assert zones.in_place_plan(z, labs) is None


def test_growing_in_place_places_only_the_added_buildings_and_the_plan_takes_the_grown_rate():
    scan, w, z, seg = fresh_zones()
    green = _block(seg, GREEN)
    base, site = _site(z, green)
    crew = bus_crew(z, base)
    want_before = seg.demand([green])
    plan = zones.in_place_plan(z, green)
    old_tiles = green.wd.tiles()
    note = zones.grow_in_place(crew, site.id)
    assert "grew in place" in note and green.slot.id in note
    placed = crew.w.run.placed
    assert len(placed) == len(plan.added)                                    # only the added buildings
    assert crew.made and sum(crew.made[0].values()) == len(plan.added)       # their kit made first
    new_ents = [e for e in plan.design.to_world(green.slot.rect, green.slot.side).entities()
                if any(tuple(t) not in old_tiles for t in e["tiles"])]
    assert len(new_ents) == len(plan.added)                                  # none of them on an old building
    grown = z.block_by_key(green.key)
    assert abs(grown.spec.per_s - plan.per_s) < 1e-9                         # the plan at the grown rate
    assert all(abs(p["rate"] - q["rate"] * plan.per_s / green.spec.per_s) < 1e-9
               for p, q in zip(grown.ports, green.ports))
    want = z.segment(1).demand([grown])
    assert want["iron-plate"] > want_before["iron-plate"]                    # the head sees the larger demand
    assert site.params["per_minute"] == round(green.spec.per_s * 60 * plan.per_s / green.spec.per_s, 2)
    assert site.params["grown"][-1]["per_minute"] == round(plan.per_s * 60, 1)
    assert green.spec.per_s < plan.per_s and seg.blocks[seg.blocks.index(green)] is green   # copy on write
    # kept with the crew's save: a re-planned segment puts the grown design back in
    z3 = pickle.loads(pickle.dumps(z))
    again = _block(z3._apply_grown(1, seg), GREEN)
    assert abs(again.spec.per_s - plan.per_s) < 1e-9 and len(again.wd.design.entities) == \
        len(plan.design.entities)
    # the next growth starts from the grown block
    nxt = zones.in_place_plan(z, grown)
    assert nxt is None or nxt.per_s > plan.per_s


def test_a_flat_out_science_block_grows_in_place_before_faster_machines(monkeypatch):
    scan, w, z, seg = fresh_zones()
    green = _block(seg, GREEN)
    base, site = _site(z, green)
    crew = bus_crew(z, base)
    crew.kn = type("K", (), {"unlocked": {"assembling-machine-2"}})()       # faster machines would be possible too
    site.census = {"assembling-machine-1": {"working": 3}}
    assert zones.grow_check(crew, z, 100.0) == ""                            # the clock starts
    note = zones.grow_check(crew, z, 111.0)
    assert f"more {GREEN}" in note and "more machines in its slot" in note
    goal = next(g for g in crew.urgent if g.get("site") == site.id)
    assert goal["do"] == "grow"                                              # the same goal a decider may give
    assert zones.grow_check(crew, z, 112.0) == ""                            # asked once
    monkeypatch.setattr(zones, "in_place_plan", lambda zz, blk: None)        # its slot full: faster machines
    note = zones.grow_check(crew, z, 113.0)
    assert f"faster machines in site {site.id}" in note


def test_an_upgraded_slot_factory_grows_with_its_faster_machines():
    scan, w, z, seg = fresh_zones()
    green = _block(seg, GREEN)
    plan = zones.in_place_plan(z, green)
    site = Site("factory", {}, (0, 0), entities=[("assembling-machine-2", 1.5, 1.5, "north")])
    steps = zones.growth_steps(site, green, plan)
    names = {s.name for s in steps}
    assert "assembling-machine-2" in names and "assembling-machine-1" not in names
    assert all(s.recipe for s in steps if s.name.startswith("assembling-machine"))


def test_grow_is_a_goal_the_deciders_may_give_and_the_report_says_how_much_room_is_left():
    from types import SimpleNamespace
    from contextlib import nullcontext
    from brain.assess import GOAL_DOS
    from brain.brain import GOAL_HELP
    from brain.crew import Crew
    from brain.world import BuildError
    import pytest
    assert "grow" in GOAL_DOS and '{"do": "grow", "site": <id>' in GOAL_HELP and "slot factory" in GOAL_HELP
    scan, w, z, seg = fresh_zones()
    green = _block(seg, GREEN)
    base, site = _site(z, green)
    other = base.add(Site("labs", {"count": 2}, (5, 5)))              # mines grow too (test_mines_grow)
    crew = bus_crew(z, base)
    room = zones.report_of(SimpleNamespace(zones=z, base=base))["slot_growth"]
    assert room[site.id].startswith(f"{GREEN}: 15.0 -> ")                   # how much one grow adds
    crew.w.step = lambda name: nullcontext()
    note = Crew.grow(crew, {"do": "grow", "site": site.id})                 # dispatched by the site's kind
    assert "grew in place" in note and crew.w.run.placed
    with pytest.raises(BuildError, match="cannot grow in place"):
        Crew.grow(crew, {"do": "grow", "site": other.id})
