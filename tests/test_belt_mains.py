"""One main belt per material, consumers branching off it (run 20261130-103306, minute ~430: 37 link belts; coal
on 16 separate links, 541 belt pieces, only 2 taps; iron plate on 10 links, 320 belts - "a million belts at the
veins"). A fresh belt from a chest now pays for the tiles it adds over a tap, the first escalation step offers
taps, a belt with nothing to spare may still be tapped when a spare source beside it is fed in from the side, and
the deciders see per item how many belts there are and which could merge."""

from brain import belts
from brain.crew import Crew
from brain.modules import Site
from test_fuel_and_links import GridWorld, _coal_crew, _link_crew


def _iron_scene(chest_at=(0.5, 30.5), port_y=12):
    """An iron belt running east along y=0 into site a; site b's port sits port_y tiles south of it (its belt
    arrives from the north); a spare iron chest elsewhere."""
    w = GridWorld()
    crew = _link_crew(w)
    a, b = Site("factory", {"item": "x"}, (40, 0)), Site("factory", {"item": "y"}, (20, 20))
    src = Site("factory", {"item": "z"}, chest_at, chests=[(chest_at[0], chest_at[1], "iron-plate")])
    for s in (a, b, src):
        crew.base.add(s)
    steps = [("belt", (x, 0), "east") for x in range(0, 40)]
    w.used |= {s[1] for s in steps} | {(-1, 0), (int(chest_at[0]), int(chest_at[1]))}
    crew.links.append({"source": (-1.5, 0.5), "to_site": a.id, "item": "iron-plate", "kind": "item", "steps": steps,
                       "entities": [], "port": {"item": "iron-plate", "end": [40, 0], "approach": [39, 0],
                                                "per_minute": 10}})
    crew._source_rate = lambda root, item: 120.0
    port = {"item": "iron-plate", "end": [20, port_y], "approach": [20, port_y - 1], "fed": None, "per_minute": 10}
    return crew, b, port


def test_a_belt_passing_near_is_tapped_rather_than_a_new_belt_laid_from_a_chest():
    crew, b, port = _iron_scene(chest_at=(14.5, 20.5))
    srcs = crew._free_outputs("iron-plate", b, 10)
    taps = crew._belt_taps("iron-plate", b, 10)
    assert srcs and taps
    crew.LINK_SOURCE_COST = 0.0                       # how it was: a chest's belt cost nothing extra
    before = crew._plan_link(port, srcs, taps, 30, False)
    del crew.LINK_SOURCE_COST
    after = crew._plan_link(port, srcs, taps, 30, False)
    assert before["tap"] is None and after["tap"] is crew.links[0]
    # before: a new 15-belt run from the chest beat an 11-belt branch (a tap cost 6 tiles' worth); now the
    # branch wins, and would up to 14 tiles longer than the chest's own belt
    assert (belts.route_len(before["steps"]), belts.route_len(after["steps"])) == (15, 11)


def test_a_chest_right_beside_the_port_still_gets_its_own_short_belt():
    crew, b, port = _iron_scene(chest_at=(20.5, 25.5), port_y=30)   # 4 belts from the chest, 29 from the belt
    plan = crew._plan_link(port, crew._free_outputs("iron-plate", b, 10), crew._belt_taps("iron-plate", b, 10),
                           40, False)
    assert plan["tap"] is None and belts.route_len(plan["steps"]) == 4


def test_the_first_escalation_step_offers_taps():
    crew, b, port = _iron_scene(chest_at=(14.5, 20.5))
    seen = []
    real = crew._plan_link
    crew._plan_link = lambda pt, ss, tt, margin, rip, **k: seen.append(len(tt)) or real(pt, ss, tt, margin, rip, **k)
    crew._lay_plan = lambda plan, pt, site, kind, pack: {"plan": plan}
    rec, how = crew._link_port(port, b, crew._free_outputs("iron-plate", b, 10), crew._belt_taps("iron-plate", b, 10))
    assert seen[0] > 0 and "tapping a belt" in how and rec["plan"]["tap"] is crew.links[0]


def test_a_splitter_is_preferred_over_an_inserter_tap_once_unlocked():
    crew, b, port = _iron_scene(chest_at=(14.5, 20.5))
    crew.kn.unlocked = {"splitter"}
    plan = crew._plan_link(port, crew._free_outputs("iron-plate", b, 10), crew._belt_taps("iron-plate", b, 10),
                           30, False)
    assert plan["split"] is not None and plan["ins"] is None and plan["tap"] is crew.links[0]


def test_a_boost_still_prefers_new_supply_from_a_spare_chest():
    crew, b, port = _iron_scene(chest_at=(14.5, 20.5))
    plan = crew._plan_link(port, crew._free_outputs("iron-plate", b, 10), crew._belt_taps("iron-plate", b, 10),
                           30, False, fresh=0.0)
    assert plan["tap"] is None


# ------------------------------------------------------------------ coal: one main, sources fed in from the side
def _coal_field(boilers=2):
    """A coal mine at x=0 (one chest per drill, 30 a minute each, 6 tiles apart going south) and boilers 50-60
    tiles east. Chest A's 58-belt main runs east along y=0 into boiler 1 (30/min, all chest A gets); every other
    boiler wants 30 too, its port a few tiles south of the main's far end; the other chests are spare."""
    w = GridWorld()
    crew = _link_crew(w)
    crew._patch_full = {}
    chests = [(0.5, 6 * k + 0.5, "coal") for k in range(boilers)]
    mine = crew.base.add(Site("electric_mine", {"resource": "coal", "count": boilers, "into": "chest"}, (0, 5),
                              chests=chests))
    w.used |= {(0, 6 * k) for k in range(boilers)}
    b1 = crew.base.add(Site("steam_power", {"engines": 2}, (62, 0)))
    steps = [("belt", (x, 0), "east") for x in range(2, 60)] + [("belt", (60, 0), "east")]
    w.used |= {s[1] for s in steps}
    first = {"source": (0.5, 0.5), "to_site": b1.id, "item": "coal", "kind": "item", "steps": steps,
             "entities": [], "belts": len(steps), "ins": ((1, 0), "west", "inserter"),
             "port": {"item": "coal", "end": [60, 0], "approach": [59, 0], "fuel": True, "per_minute": 30}}
    crew.links.append(first)
    ports = []
    for k in range(1, boilers):
        x = 56 - 6 * (k - 1)
        b = crew.base.add(Site("steam_power", {"engines": 2}, (x, 8)))
        pt = {"item": "coal", "end": [x, 5], "approach": [x, 4], "fed": None, "fuel": True, "per_minute": 30}
        b.params["ports"] = [pt]
        ports.append((b, pt))
    return w, crew, mine, first, ports


def test_a_second_boiler_branches_off_the_coal_main_and_the_spare_chest_feeds_it_from_the_side():
    """Before: boiler 2 got a belt of its own from chest B, all the way from the mine. Now it branches off the
    main near its port, and chest B joins the main from the side right at the mine."""
    w, crew, mine, first, [(b2, port)] = _coal_field()
    crew._promised, crew._reserves, crew._feed_len = set(), {}, {}
    srcs = crew._free_outputs("coal", b2, 30)
    taps = crew._belt_taps("coal", b2, 30)
    assert [(x, y) for x, y, _ in srcs] == [(0.5, 6.5)] and taps
    assert crew._reserves[("coal", (0.5, 0.5))] == [(0.5, 6.5)]
    old = crew._plan_link(port, srcs, [], 30, False, fresh=0.0)    # before: the full main lent nothing
    assert old["tap"] is None and old["source"] == (0.5, 6.5)        # before: a new belt from chest B
    old_belts = belts.route_len(old["steps"])

    msg = crew.link()
    tapper = next(q for q in crew.links if q.get("port") is port)
    boost = next(q for q in crew.links if q.get("boost_into") is not None)
    assert tapper["tap_of"] is first and "fed into that belt from the side" in msg
    assert tuple(boost["source"]) == (0.5, 6.5) and boost["boost_into"] is first
    assert crew._overloaded("coal") == []                            # 60 a minute in, 60 taken
    new_belts = tapper["belts"] + boost["belts"]
    print(f"\ncoal, 2 boilers: before {old_belts} new belts (a 2nd separate belt from the mine); after "
          f"{new_belts} (branch {tapper['belts']} + side feed {boost['belts']}) onto the one main")
    assert new_belts * 3 < old_belts
    [row] = crew.belt_mains()
    assert row["separate_belts"] == 1 and row["taps"] == 1 and row["boosts"] == 1


def test_four_boilers_share_one_coal_main():
    w, crew, mine, first, ports = _coal_field(boilers=4)
    crew.LINK_SOURCE_COST = 0.0                       # before: a chest's belt cost nothing extra, and a full main
    crew._feed_reserve = lambda item, root, short: []  # lent nothing
    crew.link()
    [old] = crew.belt_mains()
    print(f"\ncoal, 4 boilers, before: {old}")
    # three belts side by side from the mine (179 pieces); the fourth boiler found no room for one more
    assert old["separate_belts"] == 3 and old["taps"] == 0 and old["belt_pieces"] > 170

    w, crew, mine, first, ports = _coal_field(boilers=4)
    crew.link()
    into = [next(q for q in crew.links if q.get("port") is pt) for _, pt in ports]
    assert all(q.get("tap_of") is not None for q in into)
    [row] = crew.belt_mains()
    print(f"\ncoal, 4 boilers: {row}")
    assert row["separate_belts"] == 1 and row["taps"] == 3 and row["boosts"] == 3
    assert crew._overloaded("coal") == []
    # each chest's belt from the mine used to reach its own boiler: 3 x ~55 belts; now 3 short branches and
    # 3 short side feeds
    assert row["belt_pieces"] - first["belts"] < 60


def test_a_belt_with_nothing_to_spare_and_no_spare_source_near_lends_nothing():
    crew, mine, b1, b2, first = _coal_crew(GridWorld())
    mine.chests = [(0.5, 0.5, "coal"), (0.5, 90.5, "coal")]          # chest B far from the main
    crew._promised, crew._reserves = set(), {}
    assert crew._belt_taps("coal", b2, need=30) == []


def test_a_tap_never_plans_more_onto_a_belt_than_a_yellow_belt_carries():
    crew, b, port = _iron_scene()
    crew._source_rate = lambda root, item: 2000.0
    crew.links[0]["port"]["per_minute"] = 805
    assert crew._belt_taps("iron-plate", b, 10) == []                 # 810 is all one yellow belt carries (90%)
    crew.links[0]["port"]["per_minute"] = 700
    assert crew._belt_taps("iron-plate", b, 10)


def test_side_feeds_do_not_use_up_a_belts_taps():
    crew, b, port = _iron_scene()
    main = crew.links[0]
    for k in range(3):
        crew._register({"source": (k, 5), "to_site": 99, "item": "iron-plate", "kind": "item", "steps": [],
                        "entities": [], "boost_into": main, "port": {"end": [k, 1]}})
    assert main["taps"] == 3 and crew._belt_taps("iron-plate", b, 10)   # it was "taps >= 2": no more branches
    for k in range(crew.LINK_TAPS):
        crew.links.append({"source": (k, 0), "to_site": 98, "item": "iron-plate", "kind": "item", "steps": [],
                           "entities": [], "tap_of": main, "port": {"end": [k, -3]}})
    assert not any(owner is main for _, owner in crew._belt_taps("iron-plate", b, 10))


# ------------------------------------------------------------------ the report and the merge order
def _two_coal_belts():
    """Two coal belts of their own: chest A's along y=0 into boiler 1, and chest B's 40-belt run into boiler 2,
    whose port stands 3 tiles south of A's belt."""
    w = GridWorld()
    crew, mine, b1, b2, first = _coal_crew(w)
    first["port"]["per_minute"] = 10
    port = {"item": "coal", "end": [12, 3], "approach": [12, 2], "fed": [0.5, 10.5], "fuel": True, "per_minute": 10}
    b2.params["ports"] = [port]
    steps = [("belt", (2, y), "north") for y in range(10, 1, -1)] + [("belt", (2, 1), "east")] \
        + [("belt", (x, 1), "east") for x in range(3, 4)]
    steps = [("belt", (x, 10), "east") for x in range(2, 30)] + [("belt", (30, y), "north") for y in range(10, 4, -1)] \
        + [("belt", (x, 4), "west") for x in range(30, 12, -1)] + [("belt", (12, 3), "north")]
    w.used |= {s[1] for s in steps}
    ents = [("transport-belt", s[1][0] + 0.5, s[1][1] + 0.5, s[2]) for s in steps]
    own = {"source": (0.5, 10.5), "to_site": b2.id, "item": "coal", "kind": "item", "steps": steps,
           "entities": ents, "port": port, "belts": len(steps), "from": f"site {mine.id}", "minute": 0.0,
           "ins": ((1, 10), "west", "inserter")}
    first["belts"] = len(first["steps"])
    crew.links.append(own)
    return w, crew, b2, first, own, port


def test_the_deciders_see_separate_belts_and_which_could_merge():
    w, crew, b2, first, own, port = _two_coal_belts()
    [row] = crew.belt_mains()
    assert row["item"] == "coal" and row["separate_belts"] == 2 and row["taps"] == 0
    assert row["belt_pieces"] == len(first["steps"]) + len(own["steps"])
    [m] = row["could_merge"]
    assert m["site"] == b2.id and m["saves_belts"] >= Crew.MERGE_MIN_SAVES
    assert m["fix"] == {"do": "relink", "site": b2.id, "item": "coal", "merge": True}
    from brain.overseer import belt_mains
    assert belt_mains(crew) == crew.belt_mains()


def test_a_merge_relink_replaces_the_own_belt_by_a_branch_off_the_main():
    w, crew, b2, first, own, port = _two_coal_belts()
    crew._restore = lambda rec: (_ for _ in ()).throw(AssertionError("nothing to put back"))
    crew._recheck_power_near = lambda pts: None
    crew.base.power_pole = None
    msg = crew.triaged_relink({"do": "relink", "site": b2.id, "item": "coal", "merge": True})
    new = next(q for q in crew.links if q.get("port") is port)
    assert new is not own and new["tap_of"] is first and new["belts"] < own["belts"] - Crew.MERGE_MIN_SAVES
    assert "now a" in msg and crew.belt_mains()[0]["separate_belts"] == 1


def test_a_merge_is_not_counted_as_a_relink_of_unknown_cause():
    from brain.agenda import Agenda
    assert Agenda.relink_capped(Agenda.__new__(Agenda), {"do": "relink", "site": 3, "merge": True}) is None
