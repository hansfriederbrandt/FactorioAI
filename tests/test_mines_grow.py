"""Mines grow where they stand (run 20261130-103306): no mine ever got another drill once built, and every time more
ore was wanted another mine went up on fresh patch ground (at last an outpost 340 tiles out). A dense field grows
at its upstream end (its column at its foot), a row along its line away from the tail; the deciders order it with
{"do": "grow", "site": id, "count": k}, and a new mine's build tries it first."""

import math
from contextlib import contextmanager
from types import SimpleNamespace

from brain.crew import Crew
from brain.modules import MODULES, Base, BuildError, ElectricMine, Site
from brain.outposts import Outpost, SmelterColumn


class World:
    """Ground with ore on it: a tile is free unless something of ours (or the keepout) is on it."""

    def __init__(self, ore: dict):
        self.resources = {k: set(v) for k, v in ore.items()}
        self.taken: set = set()
        self.keepout: set = set()
        self.ore_fields: dict = {}
        self.placed: list = []
        self.recorder = None
        self.lanes = None

    def free(self, tiles, need_seen=True):
        return not any(t in self.taken or t in self.keepout for t in tiles)

    def free_belt(self, t):
        return t not in self.taken

    def place(self, name, x, y, d="north", tiles=()):
        tiles = set(tiles) or {(math.floor(x), math.floor(y))}
        assert not tiles & self.taken, (name, x, y)
        self.taken |= tiles
        self.placed.append((name, x, y, d))
        if self.recorder is not None:
            self.recorder.append((name, x, y, d))
        return {"x": x, "y": y}

    def fuel(self, *a):
        pass

    def pickup(self, name, x, y, d):
        pass

    def footprint(self, name, x, y, d):
        return set()

    def doing(self, *_):
        pass

    @contextmanager
    def step(self, _):
        yield


def _rect(x0, x1, y0, y1):
    return {(x, y) for x in range(x0, x1 + 1) for y in range(y0, y1 + 1)}


def _field(w, resource="iron-ore", pairs=2):
    """A dense field built by _dense with sx = 20, y = 2: drill columns k = 0 .. pairs*2 - 1, flowing east."""
    om = Outpost()
    k1 = 2 * pairs - 1
    ents = []
    for k in range(k1 + 1):
        cx = om.drill_x(20, k)
        for cy, f in ((2, "south"), (6, "north")):
            w.place("electric-mining-drill", cx + 0.5, cy + 0.5, f, om.drill_tiles(cx, cy))
            ents.append(("electric-mining-drill", cx + 0.5, cy + 0.5, f))
    x1 = om.drill_x(20, k1) + 2
    for x in range(19, x1 + 1):
        w.place("transport-belt", x + 0.5, 4.5, "east", {(x, 4)})
    w.place("small-electric-pole", 25.5, 3.5, "north", {(25, 3)})
    n = 2 * (k1 + 1)
    site = Site("outpost", {"resource": resource, "count": n, "outpost": True, "dense": True, "near_base": True,
                            "field": True, "head": [x1, 4], "head_dir": "east", "trunk_to": None,
                            "box": [17, 0, x1 + 2, 8], "per_minute": 30.0 * n}, (25.0, 4.5),
                poles=[(25, 3)], entities=ents)
    return om, site


def test_a_dense_field_grows_at_its_upstream_end_on_one_belt_with_its_poles_joined():
    w = World({"iron-ore": _rect(0, 40, 0, 8)})
    om, site = _field(w)
    assert om.band(site) == {"y": 2, "sx": 20, "k0": 0, "k1": 3}      # read back from the box (an older field)
    plan = om.grow_plan(w, site, 4)
    assert sorted(plan["drills"]) == [(13, 2, "south"), (13, 6, "north"), (16, 2, "south"), (16, 6, "north")]
    assert [t[0] for t in plan["belt"]] == list(range(12, 19))         # joins the collector's first tile (19)
    assert all(t[1] == 4 for t in plan["belt"])
    for k, q in enumerate(plan["poles"]):                               # one net with the field's own pole
        assert any(math.dist(q, e) <= 7.5 for e in plan["poles"][:k] + [(25, 3)])
    n = om.grow_place(w, site, plan)
    assert n == 4 and site.params["count"] == 12 and site.params["per_minute"] == 360.0
    assert site.params["box"][0] == 10 and site.params["band"]["k0"] == -2
    assert site.params["head"] == [32, 4]                               # the head and its trunk stay put
    assert w.ore_fields[om.field_key(site)] == site.params["box"]
    again = om.grow_plan(w, site, 2)                                    # the next growth goes on from there
    assert {d[0] for d in again["drills"]} == {9}


def test_a_field_does_not_grow_onto_foreign_ore_or_taken_ground():
    w = World({"iron-ore": _rect(0, 40, 0, 8), "copper-ore": _rect(0, 14, 0, 8)})
    om, site = _field(w)
    assert om.grow_plan(w, site, 4) is None                             # copper within every new drill's reach
    w = World({"iron-ore": _rect(0, 40, 0, 8)})
    om, site = _field(w)
    w.taken.add((18, 4))                                                # the belt's way upstream is taken
    assert om.grow_plan(w, site, 4) is None


def _column(w, into="chest", n=4, resource="coal", fur="stone-furnace"):
    cm = SmelterColumn()
    p = {"resource": resource, "count": n, "into": into}
    ports = [{"item": resource, "end": [50, -1], "approach": [50, -2], "fed": [1, 1], "trunk": True}]
    if into != "chest":
        ports.append({"item": "coal", "end": [44, -1], "approach": [44, -2], "fuel": True, "fed": None})
    col = Site("smelter_column", {**p, "ports": ports}, (47.5, 2.0), id=2)
    fys, gaps, rows = cm.furnace_rows(n, into)
    for t in range(rows):
        w.place("transport-belt", 50.5, t + 0.5, "south", {(50, t)})
    product = {"iron-ore": "iron-plate"}.get(resource, resource)
    for k in range(n):
        cm._burner_unit(w, col, 50, 0, k, fys, into, fur, product)
    for g in gaps:
        cm._pole_row(w, col, 50, g)
    col.entities = list(w.placed)
    if into == "line":
        from brain.modules import line_record
        col.params["line"] = line_record(product, [(45, t) for t in range(rows)], "south", (45, rows), 18.75 * n)
    return cm, col


def test_a_depot_column_grows_at_its_foot():
    w = World({"coal": _rect(0, 40, 0, 8)})
    cm, col = _column(w)
    assert cm.ore_in(col) == 180.0
    assert cm.grow_why(w, col, 2) is None
    cm.grow_place(w, col, 2)
    assert col.params["count"] == 6
    assert ("transport-belt", 50.5, 5.5, "south") in w.placed           # the trunk runs on down the column
    assert len(col.chests) == 6 and cm.ore_in(col) == 270.0
    assert "24 at most" in cm.grow_why(w, col, 19)
    w.taken.add((49, 7))
    assert "taken" in cm.grow_why(w, col, 2)


def test_a_line_column_grows_only_while_no_belt_takes_its_line_on():
    w = World({"iron-ore": _rect(0, 40, 0, 8)})
    w.resources["iron-ore"] -= _rect(40, 40, 0, 8)
    cm, col = _column(w, into="line", n=2, resource="iron-ore")
    assert "belted on from its foot" in cm.grow_why(w, col, 1, linked=True)
    assert cm.grow_why(w, col, 1) is None
    cm.grow_place(w, col, 1)
    ln = col.params["line"]
    assert col.params["count"] == 3 and ln["tiles"][-1] == (45, 7) and ln["start"] == (45, 8)
    assert ln["rate"] == 56.25
    assert next(pt for pt in col.params["ports"] if pt.get("fuel"))["per_minute"] == 4.2


def _row(w, xs, cy, lay="line", fuel=False, facing="east"):
    em = ElectricMine()
    site = Site("electric_mine", {"resource": "iron-ore", "count": len(xs), "into": lay,
                                  **({"fuel": "belt"} if fuel else {})}, (0.0, 0.0), id=5)
    for k, cx in enumerate(xs):
        em._place_unit(w, site, cx, cy, lay, fuel, False, "iron-plate")
        if k % 2 == 0:
            w.place("small-electric-pole", cx + 2.5, cy - 2.5, "north", {(cx + 2, cy - 3)})
            site.poles.append((cx + 2, cy - 3))
    if lay == "line":
        from brain.modules import line_record
        y = cy - 5
        tiles = [(x, y) for x in (range(xs[0], xs[-1] + 1) if facing == "east" else range(xs[-1], xs[0] - 1, -1))]
        for t in tiles:
            w.place("transport-belt", t[0] + 0.5, t[1] + 0.5, facing, {t})
        start = (tiles[-1][0] + (1 if facing == "east" else -1), y)
        site.params["line"] = line_record("iron-plate", tiles, facing, start, 18.75 * len(xs))
    if fuel:
        from brain import belts
        strip = [t for cx in xs for t in em.unit(cx, cy, lay, True)["belt"]]
        w.keepout |= set(belts.strip_ends(strip))
        site.params["ports"] = [{"item": "coal", "end": [xs[0] - 2, cy - 6], "approach": [xs[0] - 3, cy - 6],
                                 "fuel": True, "per_minute": 2.8, "fed": [0, 0]}]
    site.entities = list(w.placed)
    return em, site


def test_a_row_grows_away_from_its_line_tail_and_the_tail_stays():
    w = World({"iron-ore": _rect(0, 30, 18, 22)})
    em, site = _row(w, [10, 13, 16], 20)
    tail = site.params["line"]["tail"]
    plan = em.grow_plan(w, site, 2)
    assert plan["units"] == [7, 4] and plan["side"] == -1
    assert plan["line"] == [(x, 15) for x in range(4, 10)]
    assert plan["poles"] == [(6, 17)]                                   # every other unit, wired to (12, 17)
    assert em.grow_kit(site, plan) == {"electric-mining-drill": 2, "small-electric-pole": 1, "stone-furnace": 2,
                                       "inserter": 2, "transport-belt": 6}
    em.grow_place(w, site, plan)
    ln = site.params["line"]
    assert ln["tail"] == tail and ln["tiles"][0] == (4, 15) and ln["rate"] == 93.75
    assert site.params["count"] == 5


def test_a_row_with_a_coal_strip_grows_east_and_its_strip_runs_on():
    w = World({"iron-ore": _rect(0, 30, 18, 22)})
    em, site = _row(w, [10, 13], 20, lay="furnace", fuel=True)
    plan = em.grow_plan(w, site, 2)
    assert plan["side"] == 1 and plan["units"] == [16, 19]
    em.grow_place(w, site, plan)
    assert (15, 14) not in w.keepout and (21, 14) in w.keepout          # the dead end moved with the strip
    assert ("transport-belt", 15.5, 14.5, "east") in w.placed
    assert site.params["ports"][0]["per_minute"] == 5.6
    assert len(site.chests) == 4


def _crew(w, sites):
    c = Crew.__new__(Crew)
    c.w = w
    c.base = Base()
    for s in sites:
        sid = s.id
        c.base.add(s)
        if sid:
            s.id = sid
    c.base.next_id = 100
    c.kn = SimpleNamespace(unlocked={"underground-belt", "long-handed-inserter"}, researched=set())
    c.links = []
    c._patch_full = {}
    c._minute = lambda: 100.0
    c.logs = []
    c.log = c.logs.append
    c.made = []
    c.make = lambda kit, **_: c.made.append(dict(kit))
    c.unlock_items = lambda items: None
    c.fuel_item = lambda: "coal"
    c.unfed_ports = lambda: []
    c.foreman = SimpleNamespace(note=lambda *_: None)
    return c


def test_a_new_mine_goal_grows_the_row_that_stands_instead():
    w = World({"iron-ore": _rect(0, 30, 18, 22)})
    em, site = _row(w, [10, 13, 16], 20)
    c = _crew(w, [site])
    c._build = lambda goal: (_ for _ in ()).throw(AssertionError("no new mine"))
    out = c.build({"do": "build", "module": "electric_mine", "resource": "iron-ore", "count": 2, "into": "furnace"})
    assert out.startswith("grew electric_mine site 5 by 2 units")
    assert c.made and c.made[0]["electric-mining-drill"] == 2 and c.made[0]["coal"] == 20
    assert len([e for e in site.entities if e[0] == "electric-mining-drill"]) == 5


def test_where_nothing_grows_the_new_mine_is_built_as_asked():
    w = World({"iron-ore": _rect(0, 30, 18, 22)})
    em, site = _row(w, [10, 13, 16], 20)
    w.resources["iron-ore"] = _rect(9, 30, 18, 22) - _rect(0, 8, 0, 40)    # no ore west of the row
    c = _crew(w, [site])
    c._build = lambda goal: f"built {goal['module']}"
    assert c.build({"do": "build", "module": "electric_mine", "resource": "iron-ore", "count": 2}) == \
        "built electric_mine"
    # a rebuild or a field on cleared ground is the new site itself: never grown instead
    assert c._grow_mine_instead({"do": "build", "module": "electric_mine", "resource": "iron-ore",
                                 "count": 2, "no_grow": True}) is None


def test_the_grow_goal_grows_a_field_and_its_column_and_reports_say_how_far():
    w = World({"coal": _rect(0, 40, 0, 8)})
    om, field = _field(w, "coal", pairs=1)                             # 4 drills: 120 coal a minute
    field.id = 1
    cm, col = _column(w, into="chest", n=3)                            # 3 depot inserters: 135 a minute
    field.params["trunk_to"] = col.id
    col.params["outpost"] = field.id
    c = _crew(w, [field, col])
    assert c.grow_room(field) > 0
    from brain.overseer import _growth
    assert _growth(c, field)["can_grow"] == c.grow_room(field) and _growth(c, col) == {}
    out = c.grow({"do": "grow", "site": 1, "count": 4})
    assert "grew field site 1 by 4 drills to 8" in out and "column site 2 by 3 furnaces to 6" in out
    assert col.params["count"] == 6 and cm.ore_in(col) >= 30.0 * field.params["count"]
    try:
        c.grow({"do": "grow", "site": 2})
    except BuildError as exc:
        assert "cannot grow in place" in str(exc)
    else:
        raise AssertionError("a column is no mine")


def test_a_field_whose_column_cannot_grow_gets_no_drills_nobody_smelts():
    w = World({"iron-ore": _rect(0, 40, 0, 8)})
    w.resources["iron-ore"] -= _rect(40, 40, 0, 8)
    om, field = _field(w, pairs=1)
    field.id = 1
    cm, col = _column(w, into="line", n=7, resource="iron-ore")      # 131 ore a minute for 120 mined
    field.params["trunk_to"] = col.id
    c = _crew(w, [field, col])
    c.links = [{"source": col.params["line"]["source"], "item": "iron-plate"}]   # its line is belted on
    try:
        c.grow_site(field, 4)
    except BuildError as exc:
        assert "column cannot smelt more" in str(exc)
    else:
        raise AssertionError("expected a BuildError")
    assert field.params["count"] == 4 and col.params["count"] == 7


def test_the_deciders_read_the_grow_goal_and_a_full_patch_with_a_growable_mine_is_grown():
    from brain import outposts
    from brain.assess import GOAL_DOS
    from brain.brain import GOAL_HELP, PROMPT
    from brain.overseer import OVERSEE_PROMPT
    assert "grow" in GOAL_DOS and '{"do": "grow", "site": <id>, "count": n}' in GOAL_HELP
    assert '"can_grow"' in OVERSEE_PROMPT.format(goals=GOAL_HELP, starve=5)
    assert '{"do": "grow"' in PROMPT.format(title="", summary="", milestones="", goals=GOAL_HELP)
    patch = {"name": "iron-ore", "tiles": 300, "amount": 10 ** 7, "box": [0, 0, 40, 30],
             "centre": {"x": 20, "y": 15}, "nearest": {"x": 20, "y": 15}}
    site = Site("electric_mine", {"resource": "iron-ore", "count": 6}, (20.0, 15.0), id=7)
    crew = SimpleNamespace(w=SimpleNamespace(patches=[patch], pos=(0, 0), rate=lambda r: 100.0),
                           base=SimpleNamespace(sites=[site], centre=(0.0, 0.0)), patch_full=lambda r: True,
                           grow_candidates=lambda r, raw=False: [] if raw else [site], grow_room=lambda s: 5)
    look = outposts.outlook(crew)["iron-ore"]
    assert look["can_grow"] == [{"site": 7, "kind": "row", "drills": 5}]
    assert look["fix"] == {"do": "grow", "site": 7, "count": 5}


def test_a_one_sided_field_fills_the_other_side_of_its_belt_before_it_grows_upstream():
    """Run 20261130-103306: every field said "no free ore at its upstream end"; a one-sided band had ore across
    its own belt, where a drill needs no belt."""
    from types import SimpleNamespace
    from brain.outposts import Outpost
    from brain.modules import Site
    o = Outpost()
    ore = {(x, y) for x in range(0, 30) for y in range(-3, 10)}          # ore on both sides of the belt (y = 2)
    used = set()
    w = SimpleNamespace(resources={"iron-ore": ore}, used=used, ore_fields={}, ore_amount={},
                        free=lambda tiles: not (set(tiles) & used))
    sx, y = 10, 0
    drills = [(o.drill_x(sx, k), y + 4) for k in range(2)]                # only the south row was built
    for cx, cy in drills:
        used |= o.drill_tiles(cx, cy)
    used |= {(x, y + 2) for x in range(sx - 1, o.drill_x(sx, 1) + 2)}     # its belt
    used |= {(x, y) for x in range(0, sx - 2) for y in range(-3, 10)}     # upstream is taken
    site = Site("outpost", {"resource": "iron-ore", "dense": True, "head_dir": "east", "count": 2,
                            "band": {"y": y, "sx": sx, "k0": 0, "k1": 1}, "head": [o.drill_x(sx, 1) + 2, y + 2]},
                (12, 2))
    site.poles = []
    plan = o.grow_plan(w, site, 2)
    assert plan is not None and not plan["belt"]
    assert sorted((cx, cy) for cx, cy, _ in plan["drills"]) == [(o.drill_x(sx, 0), y), (o.drill_x(sx, 1), y)]
    assert all(f == "south" for *_, f in plan["drills"])
