"""Kit gathering. Run 20261130-103306: a circuit slot block's build asked for 15,919 iron plates (its design preview:
694) and failed after 11 game minutes, three times. The real cause was the bus lay folded into the build
(zones.bus_first -> lay_bus -> crew.make: segment 2's whole bus, ~15,500 iron, 155 slots of an 80-slot inventory),
gathered all at once before any crafting. Here: what make() gathers equals the kit's raw plan, an extra=True make
no longer asks twice for its own raw items, no single gather goes past 1.5x the plan, and a kit whose raw
materials cannot fit the inventory at once is made in parts."""

import json
import math
from types import SimpleNamespace

import pytest

from arena import catalog
from brain.crew import INVENTORY_SLOTS, Crew
from brain.modules import Base
from brain.world import BuildError


def _kn():
    from brain.knowledge import Knowledge
    if catalog.get().empty:
        pytest.skip("needs config/catalog.json (arena catalog)")
    kn = Knowledge(json.loads(json.dumps(catalog.get().data)))
    kn.learn_research(["logistics", "automation", "electronics", "steel-processing", "automation-2", "fast-inserter",
                       "electric-energy-distribution-1"])
    return kn


class _World:
    """A world whose gathers fill the inventory up to 80 slots (and fail past that, as the game does)."""

    def __init__(self, kn):
        self.kn, self.inventory, self.pos, self.speed = kn, {}, (0, 0), 1.0

    def refresh(self):
        pass

    def craft(self, recipe, times):
        for k, v in self.kn.products(recipe).items():
            self.inventory[k] = self.inventory.get(k, 0) + int(v * times)
        for ing in self.kn.recipes[recipe]["ingredients"]:
            self.inventory[ing["name"]] = self.inventory.get(ing["name"], 0) - ing["amount"] * times


def _crew(kn):
    c = Crew.__new__(Crew)
    c.kn, c.base, c.log = kn, Base(), (lambda *a: None)
    c.w = _World(kn)
    c._minute = lambda: 10.0
    c.storage_held, c.reserved, c.links, c.kit_hold = {}, {}, [], {}
    c.ensure_space = lambda *a, **k: 0
    c.cell_items = lambda: set()
    c._steel_first = lambda: ""
    c.foreman = SimpleNamespace(note=lambda *a: None)
    c.asked = []                                       # (item, how many more) of every gather

    def gather(item, total):
        more = total - c.w.inventory.get(item, 0)
        c.asked.append((item, more))
        if more <= 0:
            return
        c.w.inventory[item] = total
        if c.slots_used() > INVENTORY_SLOTS:
            raise BuildError(f"could not get {total} {item} in time (inventory full)")
    c.gather = gather
    return c


def _gathered(c):
    out = {}
    for item, n in c.asked:
        out[item] = out.get(item, 0) + max(0, n)
    return out


def test_a_big_factory_kit_gathers_exactly_its_raw_plan():
    kn = _kn()
    c = _crew(kn)
    kit = {"assembling-machine-2": 40, "transport-belt": 400, "underground-belt": 40, "inserter": 120,
           "medium-electric-pole": 30, "iron-chest": 10}
    plan = kn.kit_plan(kit, {}).raw
    c.make(kit)
    assert _gathered(c) == plan                        # no multiplier anywhere in make itself
    assert all(c.w.inventory.get(k, 0) >= v for k, v in kit.items())


def test_an_extra_make_asks_once_for_its_own_raw_items():
    kn = _kn()
    c = _crew(kn)
    c.w.inventory = {"coal": 20, "iron-plate": 30}
    c.make({"coal": 50, "iron-plate": 100}, extra=True)
    assert _gathered(c) == {"coal": 50, "iron-plate": 100}       # was 100 coal and 200 iron: n, then n again
    assert c.w.inventory["coal"] == 70 and c.w.inventory["iron-plate"] == 130


def test_no_single_gather_goes_past_one_and_a_half_times_the_kits_raw_plan():
    kn = _kn()
    c = _crew(kn)
    real = kn.kit_plan
    calls = []

    def inflated(kit, have=None, extra=False, supplied=frozenset()):   # a bug elsewhere: the plan blows up
        p = real(kit, have, extra=extra, supplied=supplied)
        calls.append(1)
        if have:                                       # the gathering plans (with the inventory), not the base
            p.raw = {k: v * 23 for k, v in p.raw.items()}
        return p
    c.kn = SimpleNamespace(**{k: getattr(kn, k) for k in ("items", "recipes", "products", "recipe_for")},
                           kit_plan=inflated)
    logs = []
    c.log = logs.append
    c.w.inventory = {"wood": 1}
    c._make({"transport-belt": 100})                  # 150 iron: never 23x that in one gather
    assert c.w.inventory["transport-belt"] >= 100
    assert max(n for item, n in c.asked if item == "iron-plate") <= math.ceil(1.5 * 150)
    assert any("KIT GATHER GUARD" in m for m in logs)


def test_a_kit_whose_raw_does_not_fit_the_inventory_is_made_in_parts():
    kn = _kn()
    c = _crew(kn)
    kit = {"transport-belt": 3000, "underground-belt": 600}      # a bus lay: ~9,750 iron, 98 slots of plates
    raw = kn.kit_plan(kit, {}).raw
    assert raw["iron-plate"] / 100 > INVENTORY_SLOTS
    c.make(kit)
    assert c.w.inventory["transport-belt"] >= 3000 and c.w.inventory["underground-belt"] >= 600
    assert max(n for item, n in c.asked if item == "iron-plate") <= (INVENTORY_SLOTS - 4) * 100
    assert abs(_gathered(c)["iron-plate"] - raw["iron-plate"]) <= raw["iron-plate"] * 0.05


def test_a_kit_that_cannot_fit_even_crafted_fails_at_once_with_the_reason():
    kn = _kn()
    c = _crew(kn)
    with pytest.raises(BuildError, match="the kit itself takes"):
        c.make({"transport-belt": 9000})
    assert c.asked == []                                # no 11 minutes of gathering first
