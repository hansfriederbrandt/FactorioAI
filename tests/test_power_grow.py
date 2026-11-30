"""Steam power grows where it stands (run 20261130-150303): every power shortage built another 1-2 engine station,
each with its own offshore pump, boiler, coal feed and pole connection, while one pump waters 20 boilers (40
engines). A station now gets an engine on its boiler's spare steam, then boiler units beside it on its own water
line, coal feed and poles; a steam_power build grows the nearest station first, and a refused step is taken back."""

import json
import math
from types import SimpleNamespace

import pytest

from arena import catalog

pytestmark = pytest.mark.skipif(catalog.get().empty, reason="needs config/catalog.json (arena catalog)")


class DummyRun:
    budgets: dict = {}

    def act(self, action):
        raise AssertionError("stubbed world: no game actions")


def world(water, box=(-40, -40, 60, 60)):
    from brain.knowledge import Knowledge
    from brain.world import BuildError, FreeWorld
    w = FreeWorld(DummyRun(), Knowledge(json.loads(json.dumps(catalog.get().data))), log=lambda *a: None)
    x0, y0, x1, y1 = box
    w.seen = {(x, y) for x in range(x0, x1) for y in range(y0, y1)}
    w.water = set(water)
    w.inventory = {"coal": 200}
    w.placed, w.refuse = [], set()

    def place(name, x, y, d="north", tiles=()):
        if name in w.refuse:
            raise BuildError(f"place {name} at ({x}, {y}) {d}: cannot_place")
        tiles = set(tiles) or w.footprint(name, x, y, d)
        assert not tiles & w.used, (name, x, y)
        w.used |= tiles
        w.placed.append((name, x, y, d))
        if w.recorder is not None:
            w.recorder.append((name, x, y, d))
        return {"x": x, "y": y}

    def pickup(name, x, y, d="north"):
        w.used -= w.footprint(name, x, y, d)
        w.placed.remove((name, x, y, d))
        return True

    w.place, w.pickup = place, pickup
    w.fuel = lambda *a, **k: True
    w.insert = lambda *a, **k: 0
    w.doing = lambda *a: None
    return w


def lay(w, entity, path):
    for t in path:
        w.place(entity, t[0] + 0.5, t[1] + 0.5, "north", {t})


@pytest.fixture(autouse=True)
def _lay(monkeypatch):
    from brain import modules
    monkeypatch.setattr(modules.ab, "lay", lay)


SHORE = {(x, y) for x in range(-40, 60) for y in range(-40, 60) if y < 0}       # a straight shore along y = 0


def station(w, base, engines=1, water=None, near=(10, 10), sid=None):
    """A station as SteamPower.build leaves it: pump, pipe, parts, its poles, the boiler's coal chest."""
    from brain.modules import Site, SteamPower
    sp = SteamPower()
    lay_ = sp.find_layout(w, water or (10, -2), near, engines=engines)
    ents = [("offshore-pump", lay_["land"][0] + 0.5, lay_["land"][1] + 0.5, lay_["dir"])]
    ents += [("pipe", t[0] + 0.5, t[1] + 0.5, "north") for t in lay_["path"]]
    bx, by = lay_["centre"]
    ents += [(name, bx + dx, by + dy, f) for dx, dy, f, name in lay_["parts"]]
    for name, x, y, d in ents:
        w.used |= w.footprint(name, x, y, d)
    poles = [(math.floor(x), math.floor(y)) for name, x, y, d in ents if name == "small-electric-pole"]
    chest = next((x, y) for name, x, y, d in ents if name == "iron-chest")
    boiler = next((x, y) for name, x, y, d in ents if name == "boiler")
    s = Site("steam_power", {"engines": engines, "boilers": 1, "fuel": "hand"}, (bx, by), poles=poles,
             entities=ents, powered=True, burners=[boiler], chests=[(chest[0], chest[1], "coal-in")])
    base.add(s)
    if base.power_pole is None:
        base.power_pole = poles[0]
    return s


def crew_for(w, base, budget=None):
    from brain.crew import Crew
    c = Crew.__new__(Crew)
    c.w, c.base, c.kn = w, base, w.kn
    c.logs, c.made, c.notes = [], [], []
    c.log = c.logs.append
    c.make = lambda kit, **_: c.made.append(dict(kit))
    c.unlock_items = lambda items: None
    c.fuel_item = lambda: "coal"
    c._minute = lambda: 50.0
    c.coal_budget = lambda: budget or {"mined_per_min": 60, "burned_per_min": 30, "minutes_left": None}
    c.foreman = SimpleNamespace(note=c.notes.append)
    c._check_forbidden = lambda goal: None
    c.connect = lambda site: "already powered"
    c.linked = []
    c.link = lambda: c.linked.append(1) or "linked"
    return c


def test_the_limits_come_from_the_catalog_and_count_every_station_on_the_pump():
    from brain.modules import Base, SteamPower
    w = world(SHORE)
    sp = SteamPower()
    assert sp.pump_water_s(w.kn) == 1200 and sp.boiler_water_s(w.kn) == 60 and sp.boiler_coal_min(w.kn) == 27
    base = Base()
    s = station(w, base, engines=1)
    room = sp.room(w.kn, base, s)
    assert room["engines_on_steam_left"] == 1 and room["pump_boilers_left"] == 19
    assert room["coal_feed"] == "hand" and room["feed_boilers_left"] == sp.HAND_FED_BOILERS - 1
    tapped = station(w, base, engines=2, near=(30, 10))
    tapped.params["water_from"] = s.id                          # on the first one's water line: its pump
    tapped.note = ""
    s.params["boilers"] = 18
    s.entities = [e for e in s.entities if e[0] != "boiler"]     # 18 boilers by the books, none counted twice
    assert sp.room(w.kn, base, s)["pump_boilers_left"] == 20 - 18 - 1
    tapped.params.pop("water_from")
    tapped.note = f"water from the line of site {s.id} (no new pump)"     # an older save: the note says so
    assert sp.water_root(base, tapped) is s


def test_a_one_engine_station_gets_its_second_engine_in_line_on_the_same_boiler():
    from brain.modules import Base, SteamPower
    w = world(SHORE)
    base = Base()
    s = station(w, base, engines=1)
    ups = SteamPower().engine_top_ups(w, base, s)
    assert len(ups) == 1
    name, ex, ey, d = ups[0]["engine"]
    old = next(e for e in s.entities if e[0] == "steam-engine")
    assert d == old[3] and math.dist((ex, ey), (old[1], old[2])) == 5      # in line, end port to end port
    ports = w.kn.ports(name, ex, ey, d)
    olds = w.kn.ports(*old)
    assert any(p["inside"] == q["target"] and p["target"] == q["inside"] for p in ports for q in olds)
    if ups[0]["pole"] is not None:                               # its pole wires to the station's own
        assert any(math.dist(ups[0]["pole"], p) <= 7.5 for p in s.poles)


def test_a_boiler_unit_grows_on_the_stations_own_water_line_within_reach_of_its_poles():
    from brain.modules import Base, SteamPower
    w = world(SHORE)
    base = Base()
    s = station(w, base, engines=2)
    sp = SteamPower()
    assert sp.engine_top_ups(w, base, s) == []                  # its boiler's steam is all used
    lay_ = sp.find_grow_layout(w, base, s, 2)
    assert lay_ is not None and lay_["kind"] == "unit" and lay_["engines"] == 2
    own = {(math.floor(x), math.floor(y)) for name, x, y, d in s.entities if name == "pipe"}
    start = lay_["path"][0]
    assert any(abs(start[0] - p[0]) + abs(start[1] - p[1]) == 1 for p in own)       # joins its own line
    bx, by = lay_["centre"]
    new_poles = [(bx + dx, by + dy) for dx, dy, f, name in lay_["parts"] if name == "small-electric-pole"]
    assert any(math.dist(a, (p[0] + 0.5, p[1] + 0.5)) <= 7.5 for a in new_poles for p in s.poles)
    assert not lay_["tiles"] & w.used and not lay_["tiles"] & w.water
    machines = set()
    for name, x, y, d in s.entities:
        if name in ("boiler", "steam-engine", "offshore-pump"):
            machines |= w.footprint(name, x, y, d)
    near = {(x + dx, y + dy) for x, y in machines for dx, dy in ((0, 0), (1, 0), (-1, 0), (0, 1), (0, -1))}
    assert not set(lay_["path"]) & near                         # never beside the old boiler or engines
    belt = sp.find_grow_layout(w, base, s, 2, belt=True)        # a belt-fed station: a port for the new chest
    assert belt is not None and belt.get("port")
    pt = belt["port"]
    assert not {pt["inserter"], pt["end"], pt["approach"]} & (belt["tiles"] | set(belt["path"]))


def test_grow_goal_adds_an_engine_then_a_boiler_unit_and_books_them_on_the_station():
    from brain.modules import Base
    w = world(SHORE)
    base = Base()
    s = station(w, base, engines=1)
    c = crew_for(w, base)
    out = c.grow({"do": "grow", "site": s.id, "count": 3})
    assert "grew steam_power site" in out
    assert s.params["engines"] == 4 and s.params["boilers"] == 2    # 1 + its top-up + a 2-engine unit
    assert sum(1 for e in s.entities if e[0] == "steam-engine") == 4
    assert sum(1 for e in s.entities if e[0] == "boiler") == 2
    assert len([c_ for c_ in s.chests if c_[2] == "coal-in"]) == 2 and len(s.burners) == 2
    assert not any(e[0] == "offshore-pump" for e in w.placed)  # no new pump
    assert c.made and "boiler" in c.made[-1]


def test_a_belt_fed_station_gives_the_new_chest_a_coal_port_and_links_it():
    from brain.modules import Base
    w = world(SHORE)
    base = Base()
    s = station(w, base, engines=2)
    chest = s.chests[0]
    s.params.update(fuel="belt", ports=[{"item": "coal", "end": [0, 0], "approach": [0, 1], "fuel": True,
                                         "chest": [math.floor(chest[0]), math.floor(chest[1])], "fed": [5, 5]}])
    c = crew_for(w, base)
    out = c.grow({"do": "grow", "site": s.id, "count": 2})
    assert s.params["engines"] == 4 and len(s.params["ports"]) == 2
    new = s.params["ports"][1]
    assert new["fuel"] and new["fed"] is None and tuple(new["chest"]) != tuple(s.params["ports"][0]["chest"])
    assert c.linked and "linked" in out
    from brain.crew import Foreman
    assert Foreman.needs_hands(s)                               # the new chest is filled by hand until its belt


def test_a_refused_part_takes_the_whole_step_back_and_the_station_is_as_it_was():
    from brain.modules import Base
    from brain.world import BuildError
    w = world(SHORE)
    base = Base()
    s = station(w, base, engines=2)
    before = (list(s.entities), list(s.chests), list(s.burners), list(s.poles), dict(s.params), set(w.used))
    w.refuse = {"steam-engine"}                                 # the game refuses the unit's engine
    c = crew_for(w, base)
    with pytest.raises(BuildError, match="refused"):
        c.grow({"do": "grow", "site": s.id, "count": 2})
    assert (s.entities, s.chests, s.burners, s.poles, s.params, w.used) == before
    assert w.placed == []                                       # pipes and boiler picked up again


def test_limits_refuse_with_a_reason():
    from brain.modules import Base
    from brain.world import BuildError
    w = world(SHORE)
    base = Base()
    s = station(w, base, engines=2)
    ents = list(s.entities)
    s.params["boilers"] = 4                                     # four boilers by the books: hand-fed, full
    s.entities = [e for e in ents if e[0] != "boiler"]
    c = crew_for(w, base)
    with pytest.raises(BuildError, match="hand-fed"):
        c.grow({"do": "grow", "site": s.id, "count": 2})
    s.params["boilers"], s.entities = 1, ents
    c = crew_for(w, base, budget={"mined_per_min": 10, "burned_per_min": 40, "minutes_left": 5.0})
    with pytest.raises(BuildError, match="coal runs out"):
        c.grow({"do": "grow", "site": s.id, "count": 2})
    w.used |= {t for t in w.seen if t not in w.water}           # the ground around it is all taken
    c = crew_for(w, base)
    with pytest.raises(BuildError, match="no room beside it"):
        c.grow({"do": "grow", "site": s.id, "count": 2})
    assert w.placed == []


def test_a_steam_power_build_grows_the_nearest_station_and_builds_anew_only_when_none_can():
    from brain.modules import Base
    w = world(SHORE)
    base = Base()
    s = station(w, base, engines=1)
    c = crew_for(w, base)
    c._build = lambda goal: (_ for _ in ()).throw(AssertionError("no new station"))
    out = c.build({"do": "build", "module": "steam_power", "engines": 2})
    assert "grew steam_power site" in out and s.params["engines"] == 3
    s.params["boilers"] = 20                                    # its pump waters no more boilers
    s.entities = [e for e in s.entities if e[0] != "boiler"]
    s.params["engines"] = 40
    built = []
    c._build = lambda goal: built.append(goal) or "built steam_power as site 9"
    c._slot_not_workshop = lambda goal: goal
    assert c.build({"do": "build", "module": "steam_power", "engines": 2}) == "built steam_power as site 9"
    assert built and any("a new one as asked" in m for m in c.logs)


def test_the_deciders_see_each_stations_room_to_grow():
    from brain.modules import Base
    from brain.overseer import _growth
    from brain.steam_grow import power_room
    w = world(SHORE)
    base = Base()
    s = station(w, base, engines=1)
    c = crew_for(w, base)
    room = power_room(c, s)
    assert room["engines"] == 1 and room["boilers"] == 1 and room["pump_boilers_left"] == 19
    assert room["coal_feed"] == "hand" and room["can_grow_engines"] >= 3
    assert _growth(c, s) == {"power_room": room}
    from brain.brain import GOAL_HELP
    assert "steam_power station" in GOAL_HELP
