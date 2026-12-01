"""Labs and science go into their floorplan slots, never elsewhere (run 20261130-103306: the labs slot's rebuild
stopped half-way, "labs slot science-0 lost 6 tiles: free-form instead" eight times, labs outside the zone)."""

from types import SimpleNamespace

import pytest

from brain import zones
from brain.crew import Crew
from brain.modules import MODULES, Base, ResearchStation, Site, SlotBlocked
from test_zones import fresh_zones


@pytest.fixture(autouse=True)
def _zones_on(monkeypatch):
    monkeypatch.setattr(zones, "ENABLED", True)
    old = MODULES["factory"].zones
    yield
    MODULES["factory"].zones = old


def test_no_labs_outside_the_floorplan_while_its_labs_slot_is_planned_but_not_built():
    scan, w, z, seg = fresh_zones()
    MODULES["factory"].zones = z
    base = Base()
    why = ResearchStation.slot_labs_refusal(base)
    lb = next(b for b in seg.blocks if b.spec.kind == "labs")
    assert why and lb.slot.id in why and "no labs elsewhere" in why
    MODULES["factory"].zones = None
    assert ResearchStation.slot_labs_refusal(Base()) is None               # no floorplan: labs anywhere


def test_a_blocked_slot_is_cleared_of_leftovers_and_built_again():
    c = Crew.__new__(Crew)
    c.base = Base()
    left = c.base.add(Site("unfinished research_station", {}, (5, 5), entities=[("lab", 5.5, 5.5, "north")]))
    other = c.base.add(Site("factory", {"item": "gear"}, (9, 9), entities=[("assembling-machine-1", 9.5, 9.5, "north")]))
    c.w = SimpleNamespace(footprint=lambda name, x, y, d: {(int(x) + dx, int(y) + dy) for dx in (-1, 0, 1)
                                                            for dy in (-1, 0, 1)})
    removed, logs, calls = [], [], []
    c.remove = lambda sid, force=False, keep_poles=True: removed.append((sid, force, keep_poles)) or "ok"
    c.log = logs.append

    def one(goal):
        calls.append(goal)
        if len(calls) == 1:
            raise SlotBlocked("science-0", {(5, 5), (9, 9)}, "the labs")
        return "built research_station in science-0"

    c._build_one = one
    assert c.build({"do": "build", "module": "research_station"}) == "built research_station in science-0"
    assert removed == [(left.id, True, False)]                             # the leftover, poles too
    assert any(f"site {other.id} (factory)" in m for m in logs)            # the rest: the deciders' call


def test_nothing_clearable_the_error_goes_to_the_deciders():
    c = Crew.__new__(Crew)
    c.base = Base()
    c.base.add(Site("factory", {"item": "gear"}, (9, 9), entities=[("assembling-machine-1", 9.5, 9.5, "north")]))
    c.w = SimpleNamespace(footprint=lambda name, x, y, d: {(int(x), int(y))})
    c.remove, c.log = (lambda *a, **k: "ok"), (lambda *a: None)

    def one(goal):
        raise SlotBlocked("make-6", {(9, 9)}, "chemical-science-pack")

    c._build_one = one
    with pytest.raises(SlotBlocked, match="must go into floorplan slot make-6"):
        c.build({"do": "build", "module": "factory", "item": "chemical-science-pack"})


def test_an_overridden_labs_build_goes_free_form_past_a_blocked_slot():
    from brain.modules import ResearchStation
    w = SimpleNamespace(labs_blocked=("science-0", {(1, 1)}), log=lambda *a: None, zones=None)
    base = SimpleNamespace(powered_poles=lambda: [(0, 0)])
    import brain.zones as zmod
    real = zmod.labs_slot_design
    zmod.labs_slot_design = lambda w: None
    try:
        try:
            ResearchStation().build(w, base, {"count": 8})
        except Exception as exc:                                       # blocked: never free-form by itself
            assert "science-0" in str(exc)
        else:
            raise AssertionError("expected SlotBlocked")
        try:
            ResearchStation().build(w, base, {"count": 8, "override": "slot walled in by poles"})
        except Exception as exc:                                       # past the slot: it looks for free ground
            assert "science-0" not in str(exc)
    finally:
        zmod.labs_slot_design = real
