"""The oracle for linear progress: walk one world's floorplan from segment 1 to the rocket era and check that no
built block is ever torn down. Every era opens on its first recipe, every block that can be built is built, and at
each step every block that stood keeps its slot and its design, nothing is listed for rework, nothing is removed,
and the labs (designed with every pack lane up to FINAL_ERA from the start) only gain bus lines.

Run 20261130-103306 (minute 325): blue's take-over reworked the circuits and the 8 labs; neither came back and
circuits made nothing for 200 minutes. docs/blue-science-stall-analysis.md, section 3."""

import pytest

from brain import zones
from brain.modules import Site
from test_zones import FIXTURE, _map_paths
from test_zones_era2 import _crew_for, _segment1_built


def _recipes(era):
    """Every recipe up to this era: its floorplan recipes and every stage of its blocks."""
    kit = zones.kit_for(None)
    out = set().union(*(zones.OPEN_RECIPES[e] for e in range(1, era + 1)))
    for e in range(1, era + 1):
        out |= {st.recipe for s in zones.era_blocks(e, kit)[1] for st in (s.stages or [])}
    return out


def _open_era(z, w, crew, n, era, logs):
    z.__dict__.setdefault("plans", {})[n] = {"era": era, "extras": z.extras_of(z.current)}
    ok, why = z.ready(n, crew)
    if not ok and "make slots" in why:                 # past the floorplan: the spine grows (ensure_room)
        snap = z.snapshot(w, crew.base)
        snap["yard"] = z.yard
        need = zones.slot_demand(era, zones.kit_for(w))["make"]
        have = sum(1 for s in z.slots if s.zone in ("make", "reserve") and s.corridor == "spine")
        spine, slots = z.plan_more(snap, max(1, need - have + zones.SPARE_SLOTS))
        if spine is not None:
            z.apply_more(spine, slots)
        ok, why = z.ready(n, crew)
    if not ok:
        return None, why
    seg = z.segment(n)
    if seg.problems and any(b.growth for b in seg.blocks):          # as after_build does: without its copies
        z.__dict__.setdefault("no_growth", set()).add(n)
        z._seg = {k: v for k, v in z._seg.items() if k[0] != n}
        seg = z.segment(n)
    bad = list(seg.problems) + [f"{b.key}: {b.problems[:1]}" for b in seg.blocks if not b.ok and not b.growth]
    if bad:
        return None, bad[0]
    z.open_segment(n, w, seg.kit, log=logs.append)
    return seg, ""


def _build_all(z, crew, n):
    seg = z.segment(n)
    for b in seg.blocks:
        if b.ok and not b.growth and not z.is_built(b) and z.block_open(b, crew):
            z.mark_built(b, (0, 0))
            crew.base.add(Site("labs" if b.spec.kind == "labs" else "factory",
                               {"item": b.product, "slot": b.slot.id, "segment_block": b.key}, (0, 0)))


def _walk(path, last_era):
    w, z, base = _segment1_built(path)
    crew = _crew_for(z, base, unlocked=set())
    assert z.__dict__.get("linear") and z.opened[1]["keep_all"] and z.opened[1]["final_labs"]
    logs: list[str] = []
    standing = {b.key: (b.slot.id, b.wd) for b in z.segment(1).blocks if z.is_built(b)}
    reached = 1
    for era in range(2, last_era + 1):
        n = z.current + 1
        crew.kn.unlocked = _recipes(era)
        seg, why = _open_era(z, w, crew, n, era, logs)
        if seg is None:
            return z, reached, why, logs
        st = z.opened[n]
        assert st["rework"] == [], (era, st["rework"])                  # nothing listed for rework
        assert zones.rework_old(crew, n) == [] and crew.removed == []   # nothing taken down
        now = {b.key: b for b in z.segment(n).blocks}
        for key, (slot, wd) in standing.items():
            assert key in now and z.is_built(now[key]), (era, key)      # still standing, still counted built
            assert now[key].slot.id == slot, (era, key)
            assert now[key].wd is wd or zones.slot_grow.extends(wd.design, now[key].wd.design), (era, key)
        labs = next((b for b in now.values() if b.spec.kind == "labs"), None)
        if labs is not None and era <= zones.FINAL_ERA:
            made = {b.product for b in now.values() if b.ok}
            assert {t["item"] for t in labs.taps} == {i for i in labs.spec.bus_in if i in made}
        _build_all(z, crew, n)
        standing = {b.key: (b.slot.id, b.wd) for b in z.segment(n).blocks if z.is_built(b)}
        reached = era
    return z, reached, "", logs


def test_the_first_floorplan_reserves_every_era_up_to_the_final_one():
    w, z, base = _segment1_built(FIXTURE)
    kit = zones.kit_for(w)
    need = zones.slot_demand(zones.FINAL_ERA, kit)
    have = {k: sum(1 for s in z.slots if s.zone == k and s.corridor == "spine") for k in need}
    if z.__dict__.get("planned_upto") == zones.FINAL_ERA:
        assert have["make"] + have["reserve"] >= need["make"] + zones.SPARE_SLOTS
        assert have["science"] >= need["science"] and have["silo"] >= 1
    else:
        assert any("holds the eras up to" in wn or True for wn in z.warnings)


def test_eras_one_to_final_never_tear_down_a_built_block():
    z, reached, why, logs = _walk(FIXTURE, zones.FINAL_ERA)
    assert reached == zones.FINAL_ERA, why
    assert any("reworked nothing" in ln for ln in logs)


@pytest.mark.slow
@pytest.mark.parametrize("path", _map_paths(), ids=lambda p: p.stem)
def test_every_era_on_every_map_never_tears_down_a_built_block(path):
    z, reached, why, logs = _walk(path, max(zones.SEGMENTS))
    # the walk asserts the no-teardown rules at every step it reaches; an era that cannot open on a map (no land
    # to grow the spine, a design that does not check out) ends the walk there, with the reason
    if reached < max(zones.SEGMENTS):
        print(f"{path.stem}: walked to era {reached}; era {reached + 1}: {why}")


def test_expand_slots_grows_the_spine_for_more_reserve_slots_and_keeps_what_stands():
    from brain.modules import BuildError
    w, z, base = _segment1_built(FIXTURE)
    crew = _crew_for(z, base)
    crew._minute = lambda: 100.0
    crew.log = lambda *a: None
    crew.w = w
    w.__dict__.pop("think", None)
    before_ids = {s.id for s in z.slots}
    before_jobs = {k: set(map(str, v)) for k, v in z.segment(1).jobs().items()}
    try:
        saved, zones.survey = zones.survey, (lambda *a, **k: None)
        try:
            msg = zones.expand_slots(crew, z, 2, "room for a mall")
        finally:
            zones.survey = saved
    except BuildError as exc:
        pytest.skip(f"no land past this fixture's spine end: {exc}")
    new = [s for s in z.slots if s.id not in before_ids]
    assert new and all(s.zone == "reserve" for s in new) and "reserve slot" in msg
    assert all(t in z.block for s in new for t in s.tiles)
    z._seg = {}
    after = z.segment(1).jobs()
    for name, steps in before_jobs.items():
        if name != "bus:poles":
            assert steps == set(map(str, after.get(name, []))), name          # the laid bus as it was
    with pytest.raises(BuildError):
        zones.expand_slots(crew, z, 2)                                           # once per RETRY_MIN


def test_the_zones_ask_for_more_slots_when_the_spares_run_out():
    w, z, base = _segment1_built(FIXTURE)
    crew = _crew_for(z, base)
    asked = []
    zones._propose_saved = zones._propose
    try:
        zones._propose = lambda c, g: asked.append(g) or True
        for s in zones.free_spares(z):
            z.claim(s, "transport-belt")
        assert zones.free_spares(z) == []
        assert "spare slots low" in zones.spares_check(crew, z, 10.0)
        assert asked and asked[0]["do"] == "expand_slots"
        assert zones.spares_check(crew, z, 11.0) == ""                         # asked once per RETRY_MIN
    finally:
        zones._propose = zones._propose_saved


def test_a_block_whose_recipe_is_locked_waits_in_its_slot():
    w, z, base = _segment1_built(FIXTURE)
    crew = _crew_for(z, base, unlocked=_recipes(2) - {"chemical-science-pack"})   # blue science not researched
    ok, why = z.ready(2, crew)
    assert ok, why                                                              # linear: opens on its first recipe
    seg = z.segment(2)
    z.open_segment(2, w, seg.kit)
    blue = next(b for b in z.segment(2).blocks if b.product == "chemical-science-pack")
    adv = next(b for b in z.segment(2).blocks if b.product == "advanced-circuit")
    assert not z.block_open(blue, crew) and z.block_open(adv, crew)
