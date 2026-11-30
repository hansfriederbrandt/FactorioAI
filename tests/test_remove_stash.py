"""Removed buildings go to storage. _remove picked a site's buildings up and left them in the inventory, where they
clogged the next build (the blue stall analysis: "removed buildings clog the inventory"). Now they are left in
storage after the removal, all but what the goal in hand needs (its kit, what it reserves) and the usual keeps;
a clear-first rebuild, which comes right after and may use them, keeps them on hand."""

from contextlib import contextmanager

from brain.crew import Crew
from brain.modules import Site


class StubKn:
    unlocked, researched, techs, entities = set(), set(), {}, {}
    items = {"assembling-machine-2": {"stack_size": 50}, "inserter": {"stack_size": 50},
             "transport-belt": {"stack_size": 100}, "small-electric-pole": {"stack_size": 50}}


class StubWorld:
    def __init__(self):
        self.kn, self.pos, self.inventory, self.research = StubKn(), (0.0, 0.0), {}, {}
        self.entities, self.stats, self.speed = {}, {}, 1.0

    def pickup(self, name, x, y, direction="north"):
        self.inventory[name] = self.inventory.get(name, 0) + 1
        return True

    def doing(self, text):
        pass

    @contextmanager
    def step(self, name):
        yield

    def now_tick(self):
        return 100 * 3600


def _crew():
    c = Crew(StubWorld(), log=lambda *a: None)
    c.stashed = []

    def stash(item, n, exclude=frozenset()):
        n = min(n, c.w.inventory.get(item, 0))
        c.w.inventory[item] -= n
        c.stashed.append((item, n))
        return n
    c._stash = stash
    return c


def _old_factory(c, machines=30):
    ents = [("assembling-machine-2", 3.5 * i, 0.5, "north") for i in range(machines)]
    ents += [("inserter", 3.5 * i, 2.5, "north") for i in range(machines)]
    ents += [("transport-belt", float(i), 4.5, "east") for i in range(120)]
    ents += [("small-electric-pole", 0.5, 6.5, "north")]
    return c.base.add(Site("factory", {"item": "iron-gear-wheel", "per_minute": 10}, (50, 0), entities=ents))


def test_a_removal_leaves_its_buildings_in_storage_but_what_the_goal_in_hand_needs():
    c = _crew()
    s = _old_factory(c)
    c.kit_hold = {"inserter": 12}                      # the goal in hand's kit takes 12 inserters
    msg = c.remove(s.id, force=True)
    stashed = dict(c.stashed)
    assert stashed["assembling-machine-2"] == 30 and stashed["transport-belt"] == 120
    assert stashed["inserter"] == 18 and c.w.inventory["inserter"] == 12      # its kit's share stays on hand
    assert "small-electric-pole" not in stashed        # poles stay standing by default
    assert "left in storage" in msg


def test_a_clear_first_rebuild_keeps_the_parts_and_a_handful_stays_when_there_is_room():
    c = _crew()
    s = _old_factory(c)
    c._keep_parts = True                               # _clear_and_build: the rebuild comes right after
    c.remove(s.id, force=True)
    c._keep_parts = False
    assert c.stashed == [] and c.w.inventory["assembling-machine-2"] == 30
    small = c.base.add(Site("factory", {"item": "x"}, (90, 0), entities=[("inserter", 90.5, 0.5, "north")]))
    c.w.inventory = {}
    c.remove(small.id, force=True)
    assert c.stashed == []                             # one inserter, the inventory nearly empty: no walk
