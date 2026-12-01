"""The mall (bots/brain/mall.py): construction items come out of mall chests before the character crafts them,
every hand-craft is booked per item over the last game hour, the deciders see both, and the rule floor proposes a
mall block once an item is crafted by hand a lot. Run 20261130-150303: viewers watched the crew hand-craft 315
transport belts in one go."""

import json
import pickle
from types import SimpleNamespace

import pytest

from arena import catalog
from brain import mall
from brain.crew import Crew
from brain.modules import Base, Site


def _kn():
    from brain.knowledge import Knowledge
    if catalog.get().empty:
        pytest.skip("needs config/catalog.json (arena catalog)")
    kn = Knowledge(json.loads(json.dumps(catalog.get().data)))
    kn.learn_research(["logistics", "automation", "electronics"])
    return kn


class _World:
    """Just enough of a world for making a kit: chests to take from, crafts the game always does."""

    def __init__(self, kn, chests: dict):
        self.kn, self.inventory, self.pos, self.crafts = kn, {"iron-plate": 500, "iron-gear-wheel": 50}, (0, 0), []
        self.chests = chests                               # (x, y) -> {item: n}

    def refresh(self):
        pass

    def extract(self, x, y, item, count):
        have = self.chests.get((x, y), {}).get(item, 0)
        n = min(have, int(count))
        if n:
            self.chests[(x, y)][item] = have - n
            self.inventory[item] = self.inventory.get(item, 0) + n
        return n

    def craft(self, recipe, times):
        self.crafts.append((recipe, times))
        for k, v in self.kn.products(recipe).items():
            self.inventory[k] = self.inventory.get(k, 0) + int(v * times)
        for ing in self.kn.recipes[recipe]["ingredients"]:
            self.inventory[ing["name"]] = self.inventory.get(ing["name"], 0) - ing["amount"] * times
        on = self.__dict__.get("on_craft")
        if on is not None:
            on(recipe, times, {})


def _crew(kn, chests, minute=100.0):
    c = Crew.__new__(Crew)
    c.kn, c.base, c.log = kn, Base(), (lambda *a: None)
    c.w = _World(kn, chests)
    c.w.on_craft = c._crafted
    c._minute = lambda: minute
    c.storage_held, c.reserved, c.links = {}, {}, []
    c.ensure_space = lambda *a, **k: 0
    c.cell_items = lambda: set()
    return c


def test_construction_items_come_out_of_mall_chests_before_any_crafting():
    kn = _kn()
    c = _crew(kn, {(10.5, 3.5): {"transport-belt": 300}})
    belts = c.base.add(Site("factory", {"item": "transport-belt", "slot": "reserve-3", "per_minute": 5}, (10, 0)))
    belts.chests = [(10.5, 3.5, "transport-belt")]
    c._make({"transport-belt": 120})
    assert c.w.inventory["transport-belt"] == 120 and not c.w.crafts          # all from the chest, nothing crafted
    assert mall.taken(c) == {"transport-belt": 120} and not mall.hand_crafted(c)
    # an underground belt is crafted from belts: those come out of the chest too, only the undergrounds by hand
    c.w.inventory["transport-belt"] = 0
    c._make({"underground-belt": 10})
    assert [r for r, _ in c.w.crafts] == ["underground-belt"]
    assert mall.taken(c)["transport-belt"] in (120 + 25, 120 + 26)       # 25 needed (13 belt crafts' worth)
    assert "transport-belt" not in mall.hand_crafted(c)


def test_what_the_mall_lacks_is_crafted_by_hand_and_booked_and_an_empty_chest_is_not_walked_to_again():
    kn = _kn()
    c = _crew(kn, {(10.5, 3.5): {"transport-belt": 20}})
    belts = c.base.add(Site("factory", {"item": "transport-belt", "slot": "reserve-3"}, (10, 0)))
    belts.chests = [(10.5, 3.5, "transport-belt")]
    c._make({"transport-belt": 100})
    assert c.w.inventory["transport-belt"] >= 100
    hc = mall.hand_crafted(c)
    assert hc["transport-belt"]["count"] == 80 and hc["transport-belt"]["seconds"] == 20.0   # 40 crafts of 0.5 s
    assert mall.seen_stock(c, 10.5, 3.5)["n"] == 0                       # it gave all it had
    walks = []
    c.w.extract = lambda *a: walks.append(a) or 0
    assert c.from_mall("transport-belt", 10) == 0 and not walks          # found empty just now: passed over
    c._minute = lambda: 100.0 + mall.EMPTY_RECHECK_MIN
    c.from_mall("transport-belt", 10)
    assert walks                                                         # a while later: looked in again


def test_the_hand_craft_book_keeps_one_game_hour_and_is_saved_with_the_crew():
    c = SimpleNamespace(kn=SimpleNamespace(recipes={"transport-belt": {"energy": 0.5}},
                                           products=lambda r: {"transport-belt": 2}), _minute=lambda: 10.0)
    mall.record_craft(c, "transport-belt", 100)                  # 200 belts, 50 s
    c._minute = lambda: 50.0
    mall.record_craft(c, "transport-belt", 10, {"transport-belt": 20})
    assert mall.hand_crafted(c) == {"transport-belt": {"count": 220, "seconds": 55.0}}
    assert mall.hand_crafted(c, now=75.0) == {"transport-belt": {"count": 20, "seconds": 5.0}}
    c2 = pickle.loads(pickle.dumps({"hand_log": c.hand_log}))
    assert c2["hand_log"] == c.hand_log


def test_freeworld_craft_reports_every_hand_craft():
    from brain.world import FreeWorld
    w = FreeWorld.__new__(FreeWorld)
    w.kn = SimpleNamespace(recipes={"inserter": {"ingredients": [{"name": "iron-plate", "amount": 1}]}})
    w.inventory = {"iron-plate": 10}
    w.act = lambda a: {"ok": True, "data": {"crafted": {"inserter": a["count"]}, "hands_free_tick": 0}}
    w.wait_hands, w.doing, w.now_tick = (lambda: None), (lambda *a: None), (lambda: 0)
    got = []
    w.on_craft = lambda rec, n, crafted: got.append((rec, n, crafted))
    w.craft("inserter", 3)
    assert got == [("inserter", 3, {"inserter": 3})] and w.inventory["inserter"] == 3


def _hand_crew(minute, crafted=200, item="transport-belt"):
    c = SimpleNamespace(base=Base(), urgent=[], plan_queue=[], current=None, log=lambda *a: None,
                        kn=SimpleNamespace(recipe_for=lambda i, **k: i), _minute=lambda: minute)
    c.hand_log = [[minute - 5, item, crafted, crafted / 4]]
    return c


def test_the_rule_floor_proposes_a_mall_block_once_after_the_deciders_had_their_turn():
    c = _hand_crew(100.0)
    assert mall.check(c, 100.0) == "" and not c.urgent                   # over the threshold: the deciders first
    c.hand_log = [[110.0, "transport-belt", 200, 50.0]]
    assert mall.check(c, 100.0 + mall.GRACE_MIN + 1)
    g = c.urgent[0]
    assert (g["do"], g["module"], g["item"]) == ("build", "factory", "transport-belt")
    assert mall.RATE_MIN <= g["per_minute"] <= mall.RATE_MAX and g["reflex"].startswith("mall:")
    c.urgent.clear()
    assert mall.check(c, 100.0 + mall.GRACE_MIN + 5) == "" and not c.urgent    # once: rate-limited


def test_no_backstop_below_the_threshold_for_non_construction_items_or_with_a_mall_standing():
    c = _hand_crew(100.0, crafted=40)                                    # 40 belts, 10 s: fine by hand
    c.mall_watch = {"seen": {"transport-belt": 0.0}, "asked": {}}
    assert mall.check(c, 100.0) == "" and not c.urgent
    c = _hand_crew(100.0, item="iron-gear-wheel")                        # an intermediate: the bus's, not the mall's
    c.mall_watch = {"seen": {"iron-gear-wheel": 0.0}, "asked": {}}
    assert mall.check(c, 100.0) == "" and not c.urgent
    c = _hand_crew(100.0)
    c.mall_watch = {"seen": {"transport-belt": 0.0}, "asked": {}}
    s = c.base.add(Site("factory", {"item": "transport-belt", "slot": "reserve-1"}, (0, 0)))
    s.chests = [(0.5, 0.5, "transport-belt")]
    assert mall.check(c, 100.0) == "" and not c.urgent                   # a mall block makes it already
    c.base.sites.clear()
    c.plan_queue = [{"do": "build", "module": "factory", "item": "transport-belt", "per_minute": 5}]
    assert mall.check(c, 100.0) == "" and not c.urgent                   # its goal is queued already


def test_the_deciders_see_hand_crafting_and_the_mall():
    c = _hand_crew(100.0)
    s = c.base.add(Site("factory", {"item": "inserter", "slot": "reserve-2", "per_minute": 4}, (0, 0)))
    s.chests = [(3.5, 4.5, "inserter")]
    mall.patrol_look(c, s, [{"name": "iron-chest", "x": 3.5, "y": 4.5,
                             "inventories": {"contents": {"inserter": 37}}}])
    rep = mall.report(c)
    assert rep["hand_crafted"]["transport-belt"] == {"count": 200, "seconds": 50.0}
    assert rep["mall"] == [{"item": "inserter", "site": s.id, "slot": "reserve-2", "per_minute": 4,
                            "chest_stock": 37, "stock_minute": 100.0}]
    assert "transport-belt" in rep["mall_wanted"][0] and '"module": "factory"' in rep["mall_wanted"][0]
    from brain.brain import GOAL_HELP, mall_view
    from brain.overseer import OVERSEE_PROMPT
    assert mall_view(c)["mall"] == rep["mall"]
    assert "mall block" in GOAL_HELP and "hand_crafted" in GOAL_HELP
    assert "hand_crafted" in OVERSEE_PROMPT.format(goals="", starve=0)
