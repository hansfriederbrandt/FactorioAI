"""Decider traps: the floorplan guard refusing the very trunk the prompts prescribe (S1), refusals and plan drops
nobody could see (S8), and strategist plans that dropped every old goal they did not repeat (M4)."""
from types import SimpleNamespace

from brain import upkeep
from brain.agenda import REFUSE_WINDOW_MIN, agenda_of
from brain.modules import Site
from brain.overseer import apply_orders, carry_over, floorplan_guard
from test_agenda import _crew


def _bus_crew():
    crew, w, minute = _crew()
    bus = crew.base.add(Site("bus", {}, (0, 0)))
    slot = crew.base.add(Site("factory", {"slot": "make-1", "item": "iron-gear-wheel"}, (12, 0)))
    return crew, w, minute, bus, slot


# ------------------------------------------------------------------ S1. a trunk into the bus head is the fix
def test_a_trunk_into_the_bus_is_ordered_but_forbidding_the_bus_trunks_is_refused():
    crew, w, minute, bus, slot = _bus_crew()
    trunk = {"do": "trunk", "site": bus.id, "item": "iron-plate"}
    assert floorplan_guard(crew, trunk) is None
    changed = apply_orders(crew, {"orders": [trunk]}, log=lambda *a: None)
    assert any(g.get("do") == "trunk" and g.get("site") == bus.id for g in crew.urgent), changed
    # forbidding the bus's own trunks, or all trunks, is what the guard protects
    for match in ({"do": "trunk", "site": bus.id}, {"do": "trunk", "site": bus.id, "item": "iron-plate"},
                  {"site": bus.id}, {"do": "trunk"}):
        changed = apply_orders(crew, {"forbid": [{"match": match, "why": "existing plate lines will do"}]},
                               log=lambda *a: None)
        assert any("forbid refused" in c for c in changed), (match, changed)
    assert crew.overseer_forbid == []
    # forbidding a slot factory's removal agrees with the guard: it goes through
    apply_orders(crew, {"forbid": [{"match": {"do": "remove", "site": slot.id}, "why": "keep it"}]},
                 log=lambda *a: None)
    assert crew.overseer_forbid and crew.overseer_forbid[0]["match"] == {"do": "remove", "site": slot.id}


def test_an_overseer_plan_and_the_assessor_may_trunk_into_the_bus_but_not_replace_a_slot_factory():
    from brain.assess import Supervisor
    crew, w, minute, bus, slot = _bus_crew()
    apply_orders(crew, {"plan": [{"do": "trunk", "site": bus.id, "item": "copper-plate"},
                                 {"do": "remove", "site": slot.id}], "plan_why": "the bus head starves"},
                 log=lambda *a: None)
    assert [g["do"] for g in crew.plan_queue] == ["trunk"]
    sup = Supervisor(log=lambda *a: None)
    sup.apply(crew, {"note": "bus short", "urgent_goals": [{"do": "trunk", "site": bus.id, "item": "iron-plate"}]},
              who="assessor")
    assert any(g.get("do") == "trunk" for g in crew.urgent)


# ------------------------------------------------------------------ S8. refusals and drops are remembered
def test_refusals_from_every_path_are_counted_and_shown_once_they_repeat():
    import inspect
    from brain.assess import Supervisor, _own_refusals, situation
    crew, w, minute, bus, slot = _bus_crew()
    sup = Supervisor(log=lambda *a: None)
    remove = {"do": "remove", "site": slot.id}
    for _ in range(2):                                         # the floorplan guard, twice
        sup.apply(crew, {"note": "move it", "urgent_goals": [remove]}, who="assessor")
    crew.overseer_forbid = [{"match": {"do": "build", "module": "labs"}, "until": 1e12, "why": "enough labs"}]
    labs = {"do": "build", "module": "labs", "count": 4}
    for _ in range(2):                                         # a forbid: it used to be dropped silently
        sup.apply(crew, {"note": "more labs", "urgent_goals": [labs]}, who="assessor")
    ag = agenda_of(crew)
    once = {"do": "trunk", "site": 99, "item": "iron-plate", "reflex": "triage: x"}
    ag.note_refused(minute["now"], "triage", once, "no route")  # refused once: not shown yet
    s = ag.summary(crew)
    assert len(s["refused"]) == 2, s["refused"]
    assert any("remove" in r and "assessor" in r and "2x" in r for r in s["refused"])
    assert any("labs" in r and "vetoed" in r for r in s["refused"])
    # the assessor sees its own refusals in its situation (and the triage one, refused once, nowhere)
    own = _own_refusals(crew)
    assert len(own) == 2 and all("assessor" in r for r in own)
    assert '"assessor_refused": _own_refusals(crew)' in inspect.getsource(situation)
    # old refusals age out of the window
    minute["now"] += REFUSE_WINDOW_MIN + 1
    assert ag.summary(crew)["refused"] == []


def test_the_overseer_plan_filter_and_agenda_holds_are_recorded_as_refusals():
    crew, w, minute, bus, slot = _bus_crew()
    for _ in range(2):
        changed = apply_orders(crew, {"plan": [{"do": "remove", "site": slot.id}], "plan_why": "x"},
                               log=lambda *a: None)
        assert any("left out of the plan" in c for c in changed), changed
    ag = agenda_of(crew)
    out = {"do": "build", "module": "outpost", "resource": "iron-ore", "count": 4}
    ag.note_dropped(minute["now"], out, "overseer", "routing")
    for _ in range(2):
        assert not ag.propose(crew, {**out, "reflex": "triage: short"}, "triage")[0]
    refused = ag.summary(crew)["refused"]
    assert any("remove" in r and "overseer" in r for r in refused)
    assert any("outpost" in r and "triage" in r for r in refused)


def test_a_new_plan_drop_is_listed_for_the_deciders():
    crew, w, minute, bus, slot = _bus_crew()
    old = {"do": "build", "module": "factory", "item": "iron-gear-wheel", "per_minute": 10}
    carry_over(crew, [old], [], "overseer plan")
    dropped = agenda_of(crew).summary(crew)["dropped_by_new_plan"]
    assert dropped and "iron-gear-wheel" in dropped[0] and "not in the new plan" in dropped[0]


# ------------------------------------------------------------------ M4. strategist plans keep what is still valid
def test_a_strategist_plan_keeps_valid_old_goals_unless_it_drops_them():
    crew, w, minute, bus, slot = _bus_crew()
    blue = {"do": "build", "module": "factory", "item": "chemical-science-pack", "per_minute": 10}
    gears = {"do": "build", "module": "factory", "item": "iron-gear-wheel", "per_minute": 20}
    lab = {"do": "build", "module": "labs", "count": 4}
    new = [{"do": "research", "tech": "advanced-oil-processing"}]
    events = []
    kept = carry_over(crew, [blue, gears, lab], new, "strategist plan", lambda k, **d: events.append(d),
                      keep_plan=True, drop=[{"do": "build", "module": "labs"}])
    assert blue in new and gears in new and lab not in new and len(kept) == 2
    assert any("dropped by the new plan" in d["why"] for d in events)
    assert any("labs" in r for r in agenda_of(crew).summary(crew)["dropped_by_new_plan"])


def test_carried_plan_goals_are_capped_and_failing_or_forbidden_ones_go():
    from brain.overseer import CARRY_PLAN_MAX
    crew, w, minute, bus, slot = _bus_crew()
    olds = [{"do": "build", "module": "factory", "item": f"item-{i}", "per_minute": 5} for i in range(7)]
    new = []
    events = []
    carry_over(crew, olds, new, "strategist plan", lambda k, **d: events.append(d), keep_plan=True)
    assert new == olds[:CARRY_PLAN_MAX]
    assert sum("full" in d["why"] for d in events) == len(olds) - CARRY_PLAN_MAX
    ag = agenda_of(crew)
    failing = olds[0]
    for _ in range(2):
        ag.note_failed(crew, failing, "no room for the factory")
    crew.overseer_forbid = [{"match": {"item": "item-1"}, "until": 1e12, "why": "no"}]
    new = []
    carry_over(crew, olds[:3], new, "strategist plan", keep_plan=True)
    assert new == [olds[2]]


def test_the_strategist_plan_schema_documents_drop_and_passes_it_through():
    import json
    from brain import brain
    assert '"drop"' in brain.PROMPT and '"drop"' in brain.__doc__
    answer = {"note": "n", "goals": [{"do": "research", "tech": "plastics"}],
              "drop": [{"do": "build", "module": "labs"}, "build factory {'item': 'x'}", 7]}
    resp = SimpleNamespace(usage=SimpleNamespace(prompt_tokens=1, completion_tokens=1, prompt_tokens_details=None),
                           choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps(answer)))])
    client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=lambda **kw: resp)))
    s = brain.LLMStrategist(client, "fake-model", {"title": "t"}, log=lambda *a: None)
    plan = s.plan({"game_minute": 10.0})
    assert plan["drop"] == answer["drop"][:2]


# ------------------------------------------------------------------ M4. close-out outposts wait for short science
def test_closeout_outposts_wait_while_science_is_short_unless_ore_runs_low(monkeypatch):
    crew = SimpleNamespace()
    outpost = {"do": "build", "module": "outpost", "resource": "iron-ore", "count": 16}
    field = {"do": "build", "module": "outpost", "resource": "copper-ore", "count": 24, "field": True}
    power = {"do": "build", "module": "steam_power", "engines": 2}
    monkeypatch.setattr(upkeep, "science_short", lambda c: ("electronic-circuit",
                                                            "electronic-circuit: made 20/min, used 60/min"))
    look = {"iron-ore": {"minutes_left": 500}, "copper-ore": {"minutes_left": 500}}
    import brain.outposts as outposts
    monkeypatch.setattr(outposts, "outlook", lambda c: look)
    keep, wait = upkeep.hold_outposts(crew, [outpost, field, power])
    assert keep == [power] and len(wait) == 2 and "electronic-circuit" in wait[0][1]
    look["iron-ore"]["minutes_left"] = upkeep.ORE_LOW_MIN - 1        # ore runs low: the outpost goes ahead
    keep, wait = upkeep.hold_outposts(crew, [outpost, field, power])
    assert outpost in keep and field not in keep
    monkeypatch.setattr(upkeep, "science_short", lambda c: ("iron-ore", "iron-ore: made 10/min, used 90/min"))
    keep, wait = upkeep.hold_outposts(crew, [field, outpost])        # the ore itself is the short stage
    assert outpost in keep
    look["iron-ore"]["minutes_left"] = 500
    monkeypatch.setattr(upkeep, "science_short", lambda c: ("copper-plate", "copper-plate: made 9/min"))
    keep, wait = upkeep.hold_outposts(crew, [field, outpost])        # its plate is: the field smelts it
    assert keep == [field]
    monkeypatch.setattr(upkeep, "science_short", lambda c: None)     # science fed: nothing waits
    keep, wait = upkeep.hold_outposts(crew, [outpost, field, power])
    assert keep == [outpost, field, power] and wait == []


def test_the_closeout_holds_its_field_and_next_patch_but_never_a_measured_supply_gap(monkeypatch):
    crew, w, minute = _crew()
    field = {"do": "build", "module": "outpost", "resource": "copper-ore", "count": 24, "field": True}
    ahead = {"do": "build", "module": "outpost", "resource": "iron-ore", "count": 16}
    supply = {"do": "build", "module": "outpost", "resource": "stone", "count": 8}
    monkeypatch.setattr(upkeep, "prerequisite_goals", lambda c: [field])
    monkeypatch.setattr(upkeep, "headroom_goals", lambda c: [supply])
    monkeypatch.setattr(upkeep, "ahead_goals", lambda c: [ahead])
    monkeypatch.setattr(upkeep, "science_short", lambda c: ("electronic-circuit", "electronic-circuit: short"))
    goals = upkeep.closeout(crew, "tier 3")
    assert [g["resource"] for g in goals] == ["stone"]
    assert sum("waits" in d for d in agenda_of(crew).summary(crew)["decisions"]) == 2
