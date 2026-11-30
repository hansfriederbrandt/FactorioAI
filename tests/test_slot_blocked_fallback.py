"""A slot that stays blocked never deadlocks production (run 20261130-150303: one leftover tile on make-1 failed the
gear block every time, and with it the red and green science rebuilds that needed its gears)."""

from types import SimpleNamespace

import pytest

from brain.crew import Crew
from brain.modules import SlotBlocked
from brain.world import BuildError


def _crew(cleared=()):
    c = Crew.__new__(Crew)
    c.logs = []
    c.log = c.logs.append
    c._clear_slot = lambda exc: list(cleared)
    calls = []

    def build_one(goal):
        calls.append(goal)
        if goal.get("free_form"):
            return f"built {goal['item']} free-form"
        raise SlotBlocked("make-1", {(1, 1)}, goal["item"])
    c._build_one = build_one
    return c, calls


def test_a_blocked_slot_for_gears_builds_free_form_rather_than_nothing():
    c, calls = _crew()
    assert c.build({"do": "build", "module": "factory", "item": "iron-gear-wheel"}) == \
        "built iron-gear-wheel free-form"
    assert calls[-1]["free_form"] and any("free-form for now" in m for m in c.logs)


def test_science_and_labs_still_need_their_slot():
    c, _ = _crew()
    with pytest.raises(SlotBlocked):
        c.build({"do": "build", "module": "factory", "item": "automation-science-pack"})


def test_a_pickup_of_something_already_gone_frees_its_ground():
    from brain.world import FreeWorld
    w = FreeWorld.__new__(FreeWorld)
    w.used, w.entities = {(-109, -10)}, {(-108.5, -9.5): {"name": "small-electric-pole"}}
    w.near, w.wait_hands = (lambda *a, **k: None), (lambda: None)
    w.act = lambda a: {"ok": False, "code": "no_entity"}
    w.footprint = lambda name, x, y, d="north": {(-109, -10)}
    assert w.pickup("small-electric-pole", -108.5, -9.5) is False
    assert not w.used and not w.entities


def test_a_factory_cleared_first_goes_back_up_as_it_was_when_its_replacement_fails():
    from brain.modules import Site
    c = Crew.__new__(Crew)
    c.log = lambda *a: None
    c._patch_full, c._minute = {}, (lambda: 100.0)
    old = Site("factory", {"item": "automation-science-pack", "per_minute": 30.0, "segment_block": "make-2#0"},
               (0, 0))
    old.id = 24
    built = []
    c.remove = lambda sid, force=False: f"removed site {sid}"

    def build(goal):
        built.append(goal)
        if len(built) == 1:
            raise BuildError("its gear feeder failed")
        return "built it again"
    c.build = build
    with pytest.raises(BuildError, match="built it again"):
        c._clear_and_build(old, {"do": "build", "module": "factory", "item": "automation-science-pack"})
    assert built[1] == {"do": "build", "module": "factory", "item": "automation-science-pack", "per_minute": 30.0}


def test_a_saved_design_is_not_moved_onto_the_floorplans_reserved_ground():
    from brain.modules import Factory
    d = SimpleNamespace(tiles=lambda: {(5, 5), (6, 5)}, ports=lambda: [], cells=[])
    w = SimpleNamespace(blocked=lambda t: False, movable=set(), lanes=set(), keepout=set(), resources={},
                        seen={(5, 5), (6, 5)}, zones=SimpleNamespace(refused=lambda: {(6, 5)}))
    assert Factory._ground(w, d, off_ore=False) == "taken"
    w.zones = SimpleNamespace(refused=lambda: set())
    assert Factory._ground(w, d, off_ore=False) is None


def test_an_empty_make_block_is_queued_again_in_its_slot():
    c = Crew.__new__(Crew)
    c.logs, c.urgent = [], []
    c.log = c.logs.append
    blk = SimpleNamespace(product="iron-gear-wheel", spec=SimpleNamespace(kind="make", per_s=101.25 / 60),
                          slot=SimpleNamespace(id="make-1"))
    labs = SimpleNamespace(product="research", spec=SimpleNamespace(kind="labs", per_s=0), slot=SimpleNamespace(id="s"))
    z = SimpleNamespace(block_by_key=lambda k: {"make-iron-gear-wheel#0": blk, "labs#0": labs}.get(k))
    import brain.agenda as ag
    real = ag.agenda_of
    ag.agenda_of = lambda crew: SimpleNamespace(propose=lambda cr, g, who=None: (cr.urgent.append(g) or True, "queued"))
    try:
        c._rebuild_slot_blocks(z, ["make-iron-gear-wheel#0", "labs#0"])
    finally:
        ag.agenda_of = real
    assert [g["item"] for g in c.urgent] == ["iron-gear-wheel"] and c.urgent[0]["per_minute"] == 101.2
