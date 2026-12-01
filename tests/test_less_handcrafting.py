"""Hand-crafting. Run 20261130-224114 spent 198 of its first 415 game minutes hand-crafting, 123 of them on 14,773
gears: (1) once logistics-2 was in, the floorplan's kit designed every slot block and bus line in fast belts (five
gears plus one yellow belt each, 1709 in one circuit block's kit) for lines that carry at most 328 a minute; (2) the
gears a build crafted and could not use before its budget ran out went to storage at the next goal and never came
back: every later kit crafted them again (10,000+ gears into storage, none out)."""

from tests.test_kit_gather import _crew, _kn

from brain import zones
from brain.belts import TIER_ROOM, TIERS


def test_the_floorplan_kit_keeps_yellow_belts_after_logistics_2():
    kn = _kn()
    kn.learn_research(["logistics-2"])
    kit = zones.kit_for(type("W", (), {"kn": kn})())
    assert kit.belt == "transport-belt" and kit.underground == "underground-belt"
    assert kit.assembler == "assembling-machine-2"                 # only the belts are held back
    assert zones.peak_belt_flow() <= TIER_ROOM * TIERS[0]["per_minute"]


def test_a_plan_whose_busiest_belt_needs_more_keeps_the_faster_tier(monkeypatch):
    from atlas.plan.graph import Kit
    fast = Kit("assembling-machine-2", "steel-furnace", "inserter", "long-handed-inserter", "fast-transport-belt",
               "fast-underground-belt")
    monkeypatch.setattr(zones, "_PEAK", {"v": 1000.0})
    assert zones.cheap_belts(fast).belt == "fast-transport-belt"
    monkeypatch.setattr(zones, "_PEAK", {"v": 300.0})
    assert zones.cheap_belts(fast).belt == "transport-belt"


def _with_storage(c, held):
    c.storage_held = {(5.5, 5.5): dict(held)}
    c.took = []

    def from_storage(item, want, reach=None):
        book = c.storage_held[(5.5, 5.5)]
        n = min(want, book.get(item, 0))
        book[item] = book.get(item, 0) - n
        c.w.inventory[item] = c.w.inventory.get(item, 0) + n
        c.took.append((item, n))
        return n
    c.from_storage = from_storage
    c.crafted = []
    craft = c.w.craft

    def counted(recipe, times):
        c.crafted.append((recipe, times))
        craft(recipe, times)
    c.w.craft = counted


def test_gears_left_in_storage_are_taken_back_before_any_are_crafted():
    kn = _kn()
    kn.learn_research(["logistics-2"])
    c = _crew(kn)
    _with_storage(c, {"iron-gear-wheel": 2740})
    c.make({"fast-transport-belt": 200})
    assert c.w.inventory["fast-transport-belt"] >= 200
    assert ("iron-gear-wheel", 1100) in c.took                     # 5 a fast belt, 1 for each 2 yellow belts
    assert not [t for r, t in c.crafted if r == "iron-gear-wheel"]
    assert c.storage_held[(5.5, 5.5)]["iron-gear-wheel"] == 1640


def test_only_what_the_kit_needs_comes_out_and_the_rest_is_crafted():
    kn = _kn()
    c = _crew(kn)
    _with_storage(c, {"iron-gear-wheel": 30, "copper-cable": 500})
    c.make({"transport-belt": 100})                                # 50 gears: 30 from storage, 20 crafted
    assert c.took == [("iron-gear-wheel", 30)]                    # no cable: the belts need none
    assert sum(t for r, t in c.crafted if r == "iron-gear-wheel") == 20
    assert c.w.inventory["transport-belt"] >= 100


def test_nothing_stored_means_no_storage_walk():
    kn = _kn()
    c = _crew(kn)
    _with_storage(c, {"stone-brick": 100})
    c.make({"transport-belt": 10})
    assert c.took == []
