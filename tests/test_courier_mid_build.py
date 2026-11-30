"""The courier during builds. Crew.courier ran only in the foreman's full patrol, between builds, so courier-fed
chains were filled in bursts every 20-40 game minutes (run 20261124-1208: the blue workshop three times in 40
minutes). Now a lean patrol (a build in hand) runs a short round to the cells near the character when one of them
has run dry by the courier's own book, and the labs get packs from output chests when research stands still."""

from contextlib import contextmanager

from brain import crew as crew_mod
from brain.crew import Crew
from brain.modules import Site


class StubKn:
    unlocked, researched, entities = set(), set(), {}
    items = {"iron-plate": {"stack_size": 100}, "chemical-science-pack": {"stack_size": 200}}
    techs = {"t": {"unit_ingredients": [{"name": "chemical-science-pack", "amount": 1}]}}


class StubWorld:
    def __init__(self):
        self.kn, self.pos, self.speed, self.stats = StubKn(), (0.0, 0.0), 1.0, {}
        self.inventory = {"iron-plate": 400}
        self.research, self.entities = {}, {}
        self.tick = 100 * 3600
        self.chests: dict = {}
        self.inserted, self.observed, self.activity = [], 0, ""

    def now_tick(self):
        return self.tick

    @contextmanager
    def step(self, name):
        yield

    def doing(self, text):
        pass

    def foreman(self, what):
        pass

    def observe(self, radius, x=None, y=None, include=None, names=None):
        self.observed += 1
        return {"entities": [{"name": "iron-chest", "x": k[0], "y": k[1], "inventories": {"contents": dict(v)}}
                             for k, v in self.chests.items()]}

    def extract(self, x, y, item, n):
        have = self.chests.get((x, y), {}).get(item, 0)
        got = min(have, n)
        if got:
            self.chests[(x, y)][item] = have - got
            self.inventory[item] = self.inventory.get(item, 0) + got
        return got

    def insert(self, x, y, item, n):
        n = min(n, self.inventory.get(item, 0))
        self.inventory[item] -= n
        self.chests.setdefault((x, y), {})
        self.chests[(x, y)][item] = self.chests[(x, y)].get(item, 0) + n
        self.inserted.append(((x, y), item, n))
        return n


def _crew(cell_at=(10.5, 0.5)):
    c = Crew(StubWorld(), log=lambda *a: None)
    x, y = cell_at
    cell = {"machine": "assembling-machine-2", "x": x, "y": y, "in": [(x - 1, y)], "out": [(x + 1, y)],
            "item_in": {"iron-plate": 10.0}, "item_out": {"iron-gear-wheel": 5.0}}
    c.base.add(Site("workshop", {"item": "iron-gear-wheel"}, (x, y), cells=[cell]))
    c.ensure_space = lambda *a, **k: 0
    return c


def test_the_courier_books_what_it_left_and_a_cell_runs_dry_by_that_book():
    c = _crew()
    assert c.courier_starved() != []                       # never filled: starved
    assert c.courier(force=True).startswith("courier: took 0, delivered 80")    # 8 minutes of 10/min
    assert c.courier_starved() == []
    c.w.tick += 5 * 3600                                   # 5 minutes at 10/min: 30 of 80 left, above a quarter
    assert c.courier_starved() == []
    c.w.tick += 2 * 3600                                   # 7 minutes: 10 left, below 20
    assert len(c.courier_starved()) == 1
    assert c.courier_starved(reach=5) == []                # out of reach of the character


def _lean(c):
    f = c.foreman
    f.busy = "factory"
    f.last = -1e9
    for name in ("_coal", "_sites", "_keep_labs_busy"):
        setattr(f, name, lambda *a, **k: None)
    f._labs_starving = lambda: False
    c.checkpoint = lambda: None
    return f


def test_a_lean_patrol_runs_a_short_courier_round_when_a_near_cell_is_dry():
    c = _crew()
    f = _lean(c)
    f.patrol()
    assert c.w.inserted and "mid-build" in f.last_courier       # the dry cell got its plates mid-build
    n = len(c.w.inserted)
    c.w.tick += 30 * 60                                         # 30 s later: the courier's own gap holds
    c.w.chests[(9.5, 0.5)] = {}
    c.__dict__["cell_fill"] = {}
    f.last = -1e9
    f.patrol()
    assert len(c.w.inserted) == n
    c.w.tick += crew_mod.COURIER_GAP_S * 60                     # past the gap: the next round
    f.last = -1e9
    f.patrol()
    assert len(c.w.inserted) > n


def test_a_lean_patrol_leaves_far_cells_and_full_cells_alone():
    far = _crew(cell_at=(500.5, 0.5))
    f = _lean(far)
    f.patrol()
    assert not far.w.inserted and far.w.observed == 0            # no walk across the map mid-build
    full = _crew()
    full.courier(force=True)
    full.w.tick += crew_mod.COURIER_GAP_S * 60 * 2
    n, looks = len(full.w.inserted), full.w.observed
    f = _lean(full)
    f.patrol()
    assert len(full.w.inserted) == n and full.w.observed == looks   # its chest is still well stocked


def test_stalled_research_takes_packs_from_output_chests_mid_build_even_with_an_old_lab_look():
    c = _crew()
    labs = c.base.add(Site("labs", {"count": 2}, (0, 20), labs=[(0, 20), (3, 20)]))
    labs.health = {"working": 2}                                  # an old look: the labs seemed busy
    c.w.research = {"current": "t", "progress": 0.4}
    c.cell_stock = {"chemical-science-pack": 30}                  # the courier saw packs in the cells' chests
    f = c.foreman
    assert not f._labs_starving()                                 # research just seen: not stalled yet
    c.w.tick += 3 * 3600
    assert f._labs_starving()                                     # 3 minutes at 40%: stalled, packs are there
    c.cell_stock = {}
    assert not f._labs_starving()                                 # stalled, but no packs known: no trip
    c.w.research = {"current": "t", "progress": 0.5}
    c.cell_stock = {"chemical-science-pack": 30}
    assert not f._labs_starving()                                 # it moved again
