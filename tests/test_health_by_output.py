"""Health by output: a site is judged by what it makes, not by how it is wired. Run 20261124-1208: the only blue
producer, a courier-fed workshop making 15 packs a minute, was removed at its peak because its input ports had no
belts. The foreman's looks are kept per site (triage.note_output), a measured rate comes from them, and a site
that produced in the last 10 minutes is neither removed nor replaced without an overseer override."""

import pickle
from contextlib import contextmanager

import pytest

from brain import triage, upkeep
from brain.crew import Crew
from brain.modules import Site
from brain.world import BuildError


class StubKn:
    unlocked, researched, techs, items, entities = set(), set(), {}, {}, {}


class StubWorld:
    def __init__(self):
        self.kn = StubKn()
        self.pos, self.inventory, self.research = (0.0, 0.0), {}, {}
        self.entities, self.picked, self.stats, self.speed = {}, [], {}, 1.0
        self.tick = 100 * 3600
        self.observe_range = 60
        self.seen_status = "working"

    def pickup(self, name, x, y, direction="north"):
        self.picked.append((name, x, y))
        self.inventory[name] = self.inventory.get(name, 0) + 1
        return True

    def doing(self, text):
        pass

    def foreman(self, what):
        pass

    def fuel_units(self):
        return 100

    @contextmanager
    def step(self, name):
        yield

    def now_tick(self):
        return self.tick

    def observe(self, radius, x=None, y=None, include=None, names=None):
        return {"entities": [{"name": "assembling-machine-2", "x": 10.5, "y": 0.5, "status": self.seen_status},
                             {"name": "assembling-machine-2", "x": 14.5, "y": 0.5, "status": self.seen_status},
                             {"name": "inserter", "x": 12.5, "y": 0.5, "status": "waiting_for_source_items"}]}


def _crew():
    return Crew(StubWorld(), log=lambda *a: None)


def _blue_workshop(crew):
    """A courier-fed workshop: its cells' ports have no belt (fed None), the courier fills their chests."""
    cells = [{"machine": "assembling-machine-2", "recipe": "chemical-science-pack", "x": 10.5, "y": 0.5,
              "in": [(9.5, 0.5)], "out": [(11.5, 0.5)], "item_in": {"engine-unit": 5.0}, "item_out": {"chemical-science-pack": 7.5},
              "port": {"item": "engine-unit", "end": (9, 3), "chest": (9, 0), "fed": None}},
             {"machine": "assembling-machine-2", "recipe": "chemical-science-pack", "x": 14.5, "y": 0.5,
              "in": [(13.5, 0.5)], "out": [(15.5, 0.5)], "item_in": {"advanced-circuit": 7.5}, "item_out": {"chemical-science-pack": 7.5},
              "port": {"item": "advanced-circuit", "end": (13, 3), "chest": (13, 0), "fed": None}}]
    s = Site("workshop", {"item": "chemical-science-pack", "ports": [c["port"] for c in cells]}, (12, 0),
             entities=[("assembling-machine-2", 10.5, 0.5, "north"), ("assembling-machine-2", 14.5, 0.5, "north"),
                       ("inserter", 12.5, 0.5, "north")], cells=cells, powered=True)
    return crew.base.add(s)


def _look(site, minute, working, total=2):
    site.census = {"assembling-machine-2": {"working": working, "item_ingredient_shortage": total - working},
                   "inserter": {"working": 3}}
    triage.note_output(site, minute)


def test_measured_rate_comes_from_the_looks_and_the_log_is_bounded_and_pickles():
    s = Site("factory", {"item": "electronic-circuit", "per_minute": 30}, (0, 0))
    assert triage.makes_per_min(s, 100) is None and not triage.produced_recently(s, 100)
    _look(s, 100, 2)                                   # both assemblers at work (inserters do not count)
    _look(s, 103, 1)
    _look(s, 106, 0)
    assert triage.makes_per_min(s, 106) == {"electronic-circuit": 15.0}      # 30 x (1 + 0.5 + 0) / 3
    assert triage.makes_brief(s, 106) == 15.0
    assert triage.produced_recently(s, 106)            # it worked at minute 103
    assert not triage.produced_recently(s, 114)        # only the idle look at 106 is within 10 minutes of 114
    for m in range(107, 160):
        _look(s, m, 1)
    assert len(s.output_log) <= triage.OUTPUT_LOG_MAX and s.output_log[0][0] >= 159 - triage.SPARSE_LOOK_MIN
    back = pickle.loads(pickle.dumps(s))
    assert triage.makes_per_min(back, 159) == {"electronic-circuit": 15.0}
    old = pickle.loads(pickle.dumps(Site("factory", {"item": "x", "per_minute": 5}, (0, 0))))
    old.__dict__.pop("output_log", None)               # an old save: no log yet
    _look(old, 1, 1)
    assert triage.makes_per_min(old, 1) == {"x": 2.5}


def test_the_patrol_keeps_each_sites_looks_with_per_cell_shares():
    crew = _crew()
    s = _blue_workshop(crew)
    crew.foreman._sites()
    assert s.output_log and s.output_log[-1][1:3] == (2, 2)
    assert triage.makes_per_min(s, 100) == {"chemical-science-pack": 15.0}
    crew.w.tick += 4 * 3600
    crew.w.seen_status = "item_ingredient_shortage"
    crew.foreman._visited.clear()
    crew.foreman._sites()
    assert triage.makes_per_min(s, 104) == {"chemical-science-pack": 7.5}   # one look at 15, one at 0


def test_a_producing_courier_fed_site_is_not_broken_removed_or_replaced_without_an_override():
    crew = _crew()
    s = _blue_workshop(crew)
    _look(s, 99, 2)
    kinds = [n["kind"] for n in upkeep.needs(crew, s)]
    assert "broken" not in kinds                        # its unbelted ports are how it is fed, not a fault
    assert any("not broken" in n["why"] for n in upkeep.needs(crew, s))
    why = crew.removal_blocker(s)
    assert why and why.startswith(crew.PRODUCING) and "15 chemical-science-pack/min" in why
    with pytest.raises(BuildError, match="it is producing"):
        crew.remove(s.id)
    with pytest.raises(BuildError, match="it is producing"):
        crew.run_goal({"do": "replace", "site": s.id,
                       "with": {"do": "build", "module": "factory", "item": "chemical-science-pack"}})
    # the overseer's order without an override: its force is taken away (overseer._guard_force)
    from brain.overseer import _guard_force
    g, refused = _guard_force(crew, {"do": "remove", "site": s.id, "force": True})
    assert "force" not in g and "it is producing" in refused
    # with an override the replace passes this guard (the stub build stops it right after)
    crew.build = lambda goal: (_ for _ in ()).throw(BuildError("stub build"))
    with pytest.raises(BuildError, match="stub build"):
        crew.run_goal({"do": "replace", "site": s.id, "override": "the new one is fed", "force": True,
                       "with": {"do": "build", "module": "factory", "item": "chemical-science-pack"}})
    # idle for longer than the window: broken again, and it may go
    crew.w.tick = 120 * 3600
    _look(s, 117, 0)
    assert crew.producing_blocker(s) is None
    assert "broken" in [n["kind"] for n in upkeep.needs(crew, s)]


def test_the_replacement_standing_lets_the_old_producer_go():
    crew = _crew()
    s = _blue_workshop(crew)
    _look(s, 99, 2)
    crew._replaced = s.id                              # replace: the new one was built first
    assert crew.removal_blocker(s) is None
    assert "removed site" in crew.remove(s.id)


def test_the_deciders_reports_show_the_measured_rate():
    from brain.brain import _brief_site
    from brain.overseer import _sites
    crew = _crew()
    s = _blue_workshop(crew)
    _look(s, 99, 1)
    row = next(r for r in _sites(crew) if r["id"] == s.id)
    assert row["makes_per_min"] == 7.5
    assert _brief_site(crew, s)["makes_per_min"] == 7.5
    mine = crew.base.add(Site("burner_mine", {"resource": "coal"}, (50, 50)))
    assert "makes_per_min" not in next(r for r in _sites(crew) if r["id"] == mine.id)
