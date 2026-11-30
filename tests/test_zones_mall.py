"""Mall blocks in the floorplan (run 20261130-150303: 315 belts hand-crafted in one go): a factory goal for a
construction item joins the zones as an extra block in a general slot, its output into a chest the crew takes
from; with every general slot taken, the spine grows for one more slot first, and nothing built moves."""

import pytest

from brain import zones
from test_zones import FIXTURE
from test_zones_era2 import _crew_for, _segment1_built


def test_a_mall_block_gets_an_output_chest_in_a_general_slot():
    w, z, base = _segment1_built(FIXTURE)
    crew = _crew_for(z, base)
    blk = zones.add_extra(crew, z, "inserter", 4)
    if blk is None:
        pytest.skip("no inserter block fits this fixture's general slots")
    assert blk.slot.zone == "reserve"
    d = zones.slot_build(blk, z.onto_bus(blk.n, blk))
    assert d.chests and "inserter" not in d.bus_out                      # nothing takes it off the bus: a chest


def _with_built_copy(z, base):
    """Segment 1 built, and one of its planned copies (a spare slot's) built too."""
    from brain.modules import Site
    copy = next((b for b in z.segment(1).blocks if b.ok and b.growth), None)
    if copy is None:
        pytest.skip("no planned copy on this fixture")
    z.mark_built(copy, (0, 0))
    base.add(Site("factory", {"item": copy.product, "slot": copy.slot.id, "segment_block": copy.key}, (0, 0)))
    return copy


def test_an_extra_never_takes_a_built_copys_slot_nor_reworks_it():
    """Run 20261130-150303, minute ~222: "build factory transport-belt 6/min" joined the zones as
    extra-transport-belt#0 in reserve-1, where the gear copy make-iron-gear-wheel#1 stood built (site 52); segment 2
    reworked it and the circuit copy, and the bus goal took up ~120 poles of the old layout."""
    w, z, base = _segment1_built(FIXTURE)
    crew = _crew_for(z, base)
    copy = _with_built_copy(z, base)
    copy_slots = {b.slot.id for b in z.segment(1).blocks if b.ok and b.growth}
    blk = zones.add_extra(crew, z, "transport-belt", 6)
    if blk is None:
        assert z.current == 1                                            # refused: nothing changed
        return
    assert blk.slot.id != copy.slot.id and blk.slot.id not in copy_slots
    st = z.opened[2]
    assert not st["rework"]                                              # nothing built is reworked
    assert copy.key in st["built"] and z.segment(2).blocks               # the built copy stays built, in its slot
    kept = next(b for b in z.segment(2).blocks if b.key == copy.key)
    assert kept.slot.id == copy.slot.id


def test_an_extra_that_would_take_up_laid_bus_poles_is_refused():
    w, z, base = _segment1_built(FIXTURE)
    crew = _crew_for(z, base)
    site = zones.bus_site(crew, 1, create=True)
    site.params["placed"] = [list(zones.step_key(s)) for job in z.segment(1).jobs().values() for s in job]
    site.params["placed"].append(["small-electric-pole", 99999.5, 99999.5])   # a pole no plan keeps
    crew._minute = lambda: 50.0
    assert zones.add_extra(crew, z, "transport-belt", 6) is None
    assert z.current == 1 and 2 not in z.opened                          # the live plan as it was
    assert any("laid bus piece" in wn for wn in z.warnings)


def test_a_laid_bus_is_never_taken_up_when_an_extra_joins():
    """Expansion in place only: an extra whose taps would swap laid belts for undergrounds is refused (after
    the spine tried to grow for a fresh slot), never joined by re-routing what stands."""
    w, z, base = _segment1_built(FIXTURE)
    crew = _crew_for(z, base)
    site = zones.bus_site(crew, 1, create=True)
    placed = [list(zones.step_key(s)) for job in z.segment(1).jobs().values() for s in job]
    site.params["placed"] = placed
    blk = zones.add_extra(crew, z, "transport-belt", 6)
    if blk is None:
        return                                                           # refused rather than re-laid: fine
    keys = {zones.step_key(s) for job in z.segment(2).jobs().values() for s in job}
    assert all(tuple(k) in keys for k in placed)                         # every laid piece stays as it is
    assert not z.opened[2]["rework"]


def test_a_clashing_plan_grows_the_spine_and_puts_the_extra_in_the_new_slot(monkeypatch):
    w, z, base = _segment1_built(FIXTURE)
    crew = _crew_for(z, base)
    crew.w = w
    w.tend = lambda: None
    real = zones.extra_conflicts
    calls = []

    def first_clashes(c, zz, cur, seg, blk):
        calls.append(blk.slot.id)
        return ["built block x in reserve-9 would be rebuilt"] if len(calls) == 1 else real(c, zz, cur, seg, blk)
    monkeypatch.setattr(zones, "extra_conflicts", first_clashes)
    old = {s.id for s in z.slots}
    blk = zones.add_extra(crew, z, "transport-belt", 5)
    if not z.__dict__.get("extended"):
        pytest.skip("no land past this fixture's spine end")
    assert blk is not None and blk.slot.id not in old and len(calls) == 2


def test_with_no_general_slot_free_the_spine_grows_one_for_the_mall_block():
    w, z, base = _segment1_built(FIXTURE)
    crew = _crew_for(z, base)
    crew.w = w                                                           # planning reads the seen land
    w.tend = lambda: None
    for s in z.general_slots():
        z.claim(s, "taken-by-a-test")
    assert not z.general_slots()
    old = {s.id for s in z.slots}
    cells = len(z.corridors["spine"].cells)
    built = {k: dict(v.get("built", {})) for k, v in z.opened.items()}
    blk = zones.add_extra(crew, z, "transport-belt", 5)
    if not z.__dict__.get("extended"):
        pytest.skip("no land past this fixture's spine end")
    assert len(z.corridors["spine"].cells) > cells
    new = {s.id for s in z.slots} - old
    assert new and all(z.slot_of(i).zone == "reserve" for i in new)
    assert blk is not None and blk.slot.id in new                       # the mall block takes the new slot
    for n, b in built.items():
        assert set(b) <= set(z.opened[n].get("built", {}))              # nothing built forgotten or moved
    # tried once per RETRY_MIN: a second item finding no slot does not grow again at once
    for s in z.general_slots():
        z.claim(s, "taken-by-a-test")
    n_ext = len(z.extended)
    assert zones.add_extra(crew, z, "pipe", 5) is None and len(z.extended) == n_ext
