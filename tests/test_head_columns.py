"""Ore into the floorplan (run 20261130-103306: 8 smelter columns, 6 outposts, 5 iron-ore trunks into 5 columns by
their patches, and the plates into the bus head through 3 separate links). Once the bus takes a plate at its head
and the head still wants more, a field of that ore smelts in a column beside the head port, whose line is a few
belts into the port; a second field runs its trunk into the first one's side and the column grows at its foot; the
deciders see the chain ore patch -> trunk -> column -> head."""

import math

from brain import outposts, zones
from brain.modules import Base, BuildError, Site
from brain.outposts import SmelterColumn
from test_bus_head import _fed_by, _head
from test_mines_grow import World, _column, _crew, _rect
from test_zones import bus_crew, fresh_zones


class SeenWorld(World):
    """test_mines_grow's ground, plus the looks a probe and find_spot take."""

    def survey_area(self, *a, **k):
        pass

    def look(self, *a, **k):
        pass


# ------------------------------------------------------------------ which fields go to the head
def test_a_field_of_a_short_heads_ore_gets_its_column_beside_the_head():
    scan, w, z, seg = fresh_zones()
    crew = bus_crew(z, Base())
    site, pt = _head(crew, z, seg)
    p = {"resource": "iron-ore", "count": 8}
    note = zones.head_route(crew, p)
    assert p["column_near"] == pt["approach"] and p["for_head"] == "iron-plate" and p["head_auto"]
    assert "beside the bus head" in note
    # coal, ore wanted raw, and a plate the bus does not take at its head stay as they were
    for q in ({"resource": "coal", "count": 8}, {"resource": "iron-ore", "into": "chest"},
              {"resource": "copper-ore", "count": 8}):
        assert zones.head_route(crew, q) == "" and "column_near" not in q


def test_a_head_that_gets_what_it_takes_or_has_a_column_on_the_way_routes_nothing():
    scan, w, z, seg = fresh_zones()
    crew = bus_crew(z, Base())
    site, pt = _head(crew, z, seg)
    pt["planned_per_minute"] = pt["per_minute"]
    _fed_by(crew, pt, pt["per_minute"])
    p = {"resource": "iron-ore", "count": 8}
    assert zones.head_route(crew, p) == "" and "column_near" not in p
    # unfed, but a head column whose line is not belted in yet already brings what it lacks
    pt["fed"] = None
    crew.links = []
    col = crew.base.add(Site("smelter_column", {"resource": "iron-ore", "count": 8, "for_head": "iron-plate",
                                                "line": {"item": "iron-plate", "source": (5, 5),
                                                         "rate": 10 * pt["per_minute"]}}, (0, 0)))
    assert zones.head_short(crew, pt) < 0 and zones.head_route(crew, p) == ""
    col.params["line"]["rate"] = 0.0                    # nothing comes of it: the next field goes there
    assert zones.head_route(crew, p)


def test_the_bus_report_shows_which_outposts_and_columns_feed_each_head():
    scan, w, z, seg = fresh_zones()
    crew = bus_crew(z, Base())
    site, pt = _head(crew, z, seg)
    col = crew.base.add(Site("smelter_column", {"resource": "iron-ore", "count": 6, "for_head": "iron-plate",
                                                "line": {"item": "iron-plate", "source": (5, 5)}}, (0, 0)))
    first = crew.base.add(Site("outpost", {"resource": "iron-ore", "count": 4, "per_minute": 120.0,
                                           "trunk_to": col.id}, (90, 0)))
    second = crew.base.add(Site("outpost", {"resource": "iron-ore", "count": 2, "per_minute": 60.0,
                                            "trunk_to": col.id, "join_column": col.id}, (120, 0)))
    late = crew.base.add(Site("smelter_column", {"resource": "iron-ore", "count": 3, "for_head": "iron-plate",
                                                 "line": {"item": "iron-plate", "source": (9, 9)}}, (0, 30)))
    waiting = crew.base.add(Site("outpost", {"resource": "iron-ore", "count": 5, "for_head": "iron-plate",
                                             "trunk_to": None}, (200, 0)))
    pt["fed"] = [5, 5]
    crew.links = [{"port": pt, "item": "iron-plate", "source": (5, 5), "from": f"site {col.id}", "belts": 4}]
    crew._coal_root = lambda ln: tuple(ln["source"])
    crew._source_site = lambda root, item: col if tuple(root) == (5, 5) else None
    head = zones.bus_state(crew, z)["1"]["bus_lines"]["iron-plate"]["head"]
    chain = head["fed_by"]
    own = chain[0]
    assert own["site"] == col.id and own["how"] == "its own belt" and own["belts"] == 4
    assert [o["outpost"] for o in own["ore_from"]] == [first.id, second.id]
    assert own["ore_from"][1].get("joined_trunk") and not own["ore_from"][0].get("joined_trunk")
    assert any(e.get("site") == late.id and "not belted" in e["how"] for e in chain)
    assert any(e.get("outpost") == waiting.id for e in chain)


# ------------------------------------------------------------------ where the head column goes
def test_spots_near_put_the_columns_foot_a_few_belts_from_the_port():
    w = SeenWorld({"iron-ore": _rect(200, 220, 200, 220)})
    cm = SmelterColumn()
    p = {"resource": "iron-ore", "count": 4}
    target = (50, 60)
    spots = cm.spots_near(w, Base(), p, target, 6, limit=3, avoid={(50, 60), (50, 61)})
    assert spots
    for bx, by, n in spots:
        fx, fy = cm.foot(w, p, bx, by, n)
        assert 0 < abs(fx - target[0]) + abs(fy - target[1]) <= 6
        assert (fx, fy) == (bx - 5, by + cm.furnace_rows(n, "line")[2])
        assert not cm.tiles(bx, by, n, "line") & {(50, 60), (50, 61)}
    w.taken |= _rect(20, 80, 30, 90)                    # all ground around the head is taken
    assert cm.spots_near(w, Base(), p, target, 6) == []


def _probe_crew(w):
    w.pos = (0.0, 0.0)
    c = _crew(w, [])
    c.kn.unlocked = set()
    return c


def test_a_head_routed_field_with_no_room_by_the_head_is_placed_as_before(monkeypatch):
    w = SeenWorld({"iron-ore": _rect(300, 320, 0, 10)})
    w.taken |= _rect(20, 80, 30, 90)                    # around the head: nothing fits
    c = _probe_crew(w)
    monkeypatch.setattr(outposts, "plan_trunk", lambda crew, start, port, block=frozenset(), ug_reach=None:
                        [("belt", tuple(port["end"]), "south")])
    p = {"resource": "iron-ore", "count": 4, "column_near": [50, 60], "for_head": "iron-plate", "head_auto": True}
    why, at = c.outpost_probe(p, (300, 5), (299, 5), set(), 4)
    assert why is None and at is not None
    assert "column_near" not in p and "for_head" not in p and "head_auto" not in p
    assert math.dist(at, (50, 60)) > 20                 # beside the field, as before
    # the head's own field (head_plates_goal) keeps its head: the nearest spot find_spot gives there
    p = {"resource": "iron-ore", "count": 4, "column_near": [50, 60], "for_head": "iron-plate"}
    why, at = c.outpost_probe(p, (300, 5), (299, 5), set(), 4)
    assert why is None and p["column_near"] == [50, 60] and math.dist(at, (50, 60)) < 120


def test_a_head_routed_field_gets_a_column_whose_foot_is_by_the_head(monkeypatch):
    w = SeenWorld({"iron-ore": _rect(300, 320, 0, 10)})
    c = _probe_crew(w)
    monkeypatch.setattr(outposts, "plan_trunk", lambda crew, start, port, block=frozenset(), ug_reach=None:
                        [("belt", tuple(port["end"]), "south")])
    p = {"resource": "iron-ore", "count": 4, "column_near": [50, 60], "for_head": "iron-plate", "head_auto": True}
    why, at = c.outpost_probe(p, (300, 5), (299, 5), set(), 4)
    assert why is None and p["for_head"] == "iron-plate"
    cm = SmelterColumn()
    n = math.ceil(4 * 30 / 18.75)
    fx, fy = cm.foot(w, {"resource": "iron-ore", "count": n}, at[0], at[1], n)
    assert abs(fx - 50) + abs(fy - 60) <= zones.HEAD_COLUMN_REACH


# ------------------------------------------------------------------ a second field joins the head column
def _head_column(w, n=3):
    """A line column (iron) whose line runs into a bus head port over a 3-belt link, its first field's trunk."""
    cm, col = _column(w, into="line", n=n, resource="iron-ore")
    col.params["for_head"] = "iron-plate"
    start = col.params["line"]["start"]
    src = col.params["line"]["source"]
    steps = [("belt", (start[0], start[1] + k), "south") for k in range(3)]
    for _, t, d in steps:
        w.place("transport-belt", t[0] + 0.5, t[1] + 0.5, d, {t})
    pt = {"item": "iron-plate", "end": [start[0], start[1] + 4], "approach": [start[0], start[1] + 3],
          "bus_head": True, "fed": list(src), "per_minute": 200.0}
    bus = Site("bus", {"segment": 1, "ports": [pt]}, (0, 0), id=9)
    first = Site("outpost", {"resource": "iron-ore", "count": 2, "per_minute": 60.0, "dense": True,
                             "trunk_to": col.id, "head": [80, -2], "head_dir": "west"}, (90, 0), id=4)
    link = {"source": src, "to_site": bus.id, "item": "iron-plate", "port": pt, "steps": steps, "kind": "item",
            "entities": [("transport-belt", t[0] + 0.5, t[1] + 0.5, d) for _, t, d in steps], "ins": None}
    trunk = {"source": (80, -2), "to_site": col.id, "item": "iron-ore", "kind": "trunk", "outpost": first.id,
             "belt_tier": "transport-belt", "steps": [("belt", (x, -2), "west") for x in range(79, 50, -1)],
             "port": col.params["ports"][0], "entities": []}
    return cm, col, bus, pt, first, link, trunk


def _join_crew(w, col, bus, first, links):
    c = _crew(w, [col, bus, first])
    c.links = list(links)
    c._link_fails = {}
    c._grow_make = lambda kit: c.made.append(dict(kit))
    c.base.power_pole = None
    return c


def test_a_second_field_joins_the_head_columns_trunk_when_its_lane_and_column_take_it():
    w = World({"iron-ore": _rect(0, 40, 0, 8)})
    w.resources["iron-ore"] -= _rect(40, 40, 0, 8)
    cm, col, bus, pt, first, link, trunk = _head_column(w)
    c = _join_crew(w, col, bus, first, [link, trunk])
    assert c._head_trunk(col) is trunk
    assert c._head_link_of(col) == (link, None)
    assert c._join_furnaces(col, 30.0) == 2            # 3 stone furnaces smelt 56; 60 come in, 90 then
    assert c._join_why(col, trunk, 120.0) is None      # its foot link is movable: the column may grow
    assert "one lane" in c._join_why(col, trunk, 400.0)
    p = {"resource": "iron-ore", "count": 4, "near_base": True, "for_head": "iron-plate", "column_near": [1, 1]}
    assert c._head_join(p) and p["join_column"] == col.id
    # a line tapped by others is held: no join
    col.params["line"]["taps"] = 1
    assert "tapped" in c._join_why(col, trunk, 120.0)


def test_the_head_column_grows_at_its_foot_and_its_belt_into_the_head_is_laid_again():
    w = World({"iron-ore": _rect(0, 40, 0, 8)})
    w.resources["iron-ore"] -= _rect(40, 40, 0, 8)
    cm, col, bus, pt, first, link, trunk = _head_column(w)
    c = _join_crew(w, col, bus, first, [link, trunk])
    taken_up = []
    w.pickup = lambda name, x, y, d: (taken_up.append((name, x, y)), w.taken.discard((math.floor(x), math.floor(y))))
    relinked = []

    def link_port(port, site, srcs, taps, kind="item"):
        relinked.append((port, site.id, [tuple(q[:2]) for q in srcs]))
        rec = {"source": srcs[0][:2], "to_site": site.id, "item": "iron-plate", "port": port, "belts": 4,
               "steps": [], "entities": [], "kind": "item", "ins": None}
        c.links.append(rec)
        port["fed"] = list(srcs[0][:2])
        return rec, ""
    c._link_port = link_port
    c.outputs = lambda item: [(*col.params["line"]["source"], col)]
    msg = c._grow_head_column(col, 2)
    assert col.params["count"] == 5 and "grew by 2" in msg and "again" in msg
    assert len(taken_up) == 3 and link not in c.links    # the old 3-belt link came up first
    assert relinked == [(pt, bus.id, [tuple(col.params["line"]["source"])])]
    assert tuple(col.params["line"]["start"]) == (45, 13)


def test_finishing_a_joined_field_lays_its_trunk_into_the_first_trunks_side(monkeypatch):
    w = World({"iron-ore": _rect(0, 40, 0, 8)})
    w.resources["iron-ore"] -= _rect(40, 40, 0, 8)
    cm, col, bus, pt, first, link, trunk = _head_column(w, n=6)    # 112/min: room for 60 more
    c = _join_crew(w, col, bus, first, [link, trunk])
    spot = {"item": "iron-ore", "end": [70, -1], "approach": [70, 0], "per_minute": 0, "boost": True}
    second = c.base.add(Site("outpost", {"resource": "iron-ore", "count": 1, "per_minute": 30.0, "head": [70, 30],
                                         "head_dir": "north", "trunk_to": None, "join_column": col.id,
                                         "join_at": spot, "for_head": "iron-plate"}, (70, 40)))
    laid = []

    def lay(crew, out, column, target=None, joins=None):
        laid.append((out.id, column.id, target, joins))
        out.params["trunk_to"] = column.id
        return {"belts": 30}
    monkeypatch.setattr(outposts, "lay_trunk", lay)
    c._sideload_ports = lambda chain, item="coal": []
    msg = c._finish_outpost_once(second)
    assert laid == [(second.id, col.id, spot, trunk)] and "into the side" in msg
    assert col.params["count"] == 6 and col.params.get("outpost") != second.id
    assert len(c.base.of("smelter_column")) == 1         # no column of its own


def test_lay_trunk_into_a_trunks_side_keeps_the_columns_first_outpost(monkeypatch):
    w = World({})
    col = Site("smelter_column", {"resource": "iron-ore", "count": 4, "outpost": 4,
                                  "ports": [{"item": "iron-ore", "end": [0, -1], "approach": [0, -2], "trunk": True}]},
               (0, 0), id=2)
    out = Site("outpost", {"resource": "iron-ore", "count": 2, "per_minute": 60.0, "head": [10, 5],
                           "head_dir": "west"}, (20, 5), id=7)
    c = _crew(w, [col, out])
    c.w.look = lambda *a, **k: None
    c.make_for = lambda kit: None
    spot = {"item": "iron-ore", "end": [5, 4], "approach": [5, 5], "per_minute": 0, "boost": True}
    monkeypatch.setattr(outposts, "plan_trunk", lambda crew, start, port, block=frozenset(), ug_reach=None:
                        [("belt", (9, 5), "west"), ("belt", (8, 5), "west"), ("belt", (7, 5), "west"),
                         ("belt", (6, 5), "west"), ("belt", (5, 5), "north"), ("belt", (5, 4), "north")])
    first = {"source": [30, 0], "kind": "trunk"}
    rec = outposts.lay_trunk(c, out, col, target=spot, joins=first)
    assert rec["joins"] == [30, 0] and rec["port"] is spot and rec in c.links
    assert out.params["trunk_to"] == col.id and col.params["outpost"] == 4
