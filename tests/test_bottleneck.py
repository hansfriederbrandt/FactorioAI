"""The deciders see what really holds the next science back (the stream's chat: "no research, so build labs"
while plates were short; run 20261130-103306: relinks ordered round a coal shortage)."""

from types import SimpleNamespace

from brain import overseer
from brain.knowledge import Knowledge

GREEN = "logistic-science-pack"


def _crew(stats):
    rec = lambda out, ins: {"products": [{"name": out, "type": "item", "amount": 1}],
                            "ingredients": [{"name": i, "type": "item", "amount": 1} for i in ins]}
    kn = Knowledge({"recipes": {GREEN: rec(GREEN, ["inserter", "transport-belt"]),
                                "inserter": rec("inserter", ["electronic-circuit", "iron-gear-wheel", "iron-plate"]),
                                "transport-belt": rec("transport-belt", ["iron-gear-wheel", "iron-plate"]),
                                "iron-gear-wheel": rec("iron-gear-wheel", ["iron-plate"]),
                                "electronic-circuit": rec("electronic-circuit", ["iron-plate", "copper-cable"]),
                                "iron-plate": rec("iron-plate", ["iron-ore"])},
                    "technologies": {"engine": {"unit_ingredients": [{"name": "automation-science-pack"},
                                                                     {"name": GREEN}]}}})
    c = SimpleNamespace(kn=kn, w=SimpleNamespace(stats={"items": stats}, research={"current": "engine"}),
                        target_techs=[], item_ports=lambda: [])
    return c


def test_the_chain_goes_down_to_the_deepest_short_input():
    c = _crew({GREEN: {"made_per_min": 2, "used_per_min": 15}, "inserter": {"made_per_min": 2, "used_per_min": 15},
               "iron-plate": {"made_per_min": 60, "used_per_min": 200}, "iron-ore": {"made_per_min": 60,
                                                                                    "used_per_min": 60},
               "coal": {"made_per_min": 20, "used_per_min": 90},
               "automation-science-pack": {"made_per_min": 15, "used_per_min": 15}})
    out = overseer.bottleneck_chain(c)
    green = next(p for p in out["packs"] if p["pack"] == GREEN)
    assert [x["item"] for x in green["chain"]] == [GREEN, "inserter", "iron-plate", "coal"]
    assert "coal" in out["root_cause"] and "fix the root cause first" in out["fix"]
    red = next(p for p in out["packs"] if p["pack"] == "automation-science-pack")
    assert "root" not in red                                              # red is fine


def test_nothing_short_no_root_cause():
    c = _crew({GREEN: {"made_per_min": 15, "used_per_min": 15}})
    assert "root_cause" not in overseer.bottleneck_chain(c)


def test_rate_history_keeps_one_row_per_look():
    w = SimpleNamespace(stats={"items": {"coal": {"made_per_min": 240, "used_per_min": 200}}}, now_tick=lambda: 3600 * 100)
    c = SimpleNamespace(w=w)
    h = overseer._rate_history(c)
    assert h[-1] == {"minute": 100.0, "coal": [240, 200]}
    assert len(overseer._rate_history(c)) == 2                           # the same minute: no second row
    w.stats["items"]["coal"] = {"made_per_min": 22, "used_per_min": 90}
    w.now_tick = lambda: 3600 * 110
    h = overseer._rate_history(c)
    assert [r.get("coal") for r in h[1:]] == [[240, 200], [22, 90]]


def test_the_prompt_formats():
    from brain.brain import GOAL_HELP
    text = overseer.OVERSEE_PROMPT.format(goals=GOAL_HELP, starve=5)
    assert "log_tail" in text and "rate_history" in text


BLUE = "chemical-science-pack"


def _blue_crew(stats, sites=()):
    rec = lambda out, ins, fl=(): {"products": [{"name": out, "type": "item", "amount": 1}],
                                   "ingredients": [{"name": i, "type": "item", "amount": 1} for i in ins]
                                   + [{"name": f, "type": "fluid", "amount": 1} for f in fl]}
    recipes = {BLUE: rec(BLUE, ["advanced-circuit", "engine-unit", "sulfur"]),
               "advanced-circuit": rec("advanced-circuit", ["electronic-circuit", "plastic-bar", "copper-cable"]),
               "engine-unit": rec("engine-unit", ["steel-plate", "iron-gear-wheel", "pipe"]),
               "sulfur": rec("sulfur", [], ["petroleum-gas", "water"]),
               "plastic-bar": rec("plastic-bar", ["coal"], ["petroleum-gas"]),
               "basic-oil-processing": {"products": [{"name": "petroleum-gas", "type": "fluid", "amount": 45}],
                                        "ingredients": [{"name": "crude-oil", "type": "fluid", "amount": 100}]},
               "automation-science-pack": rec("automation-science-pack", ["copper-plate", "iron-gear-wheel"]),
               "logistic-science-pack": rec("logistic-science-pack", ["inserter", "transport-belt"])}
    kn = Knowledge({"recipes": recipes, "technologies": {}})
    kn.unlocked = set(recipes)
    from brain.modules import Base, Site
    base = Base()
    for kind, params in sites:
        base.add(Site(kind, params, (0, 0)))
    return SimpleNamespace(kn=kn, w=SimpleNamespace(stats={"items": stats, "fluids": {}}, research={},
                                                    kn=SimpleNamespace(researched=set())),
                           target_techs=[], item_ports=lambda: [], base=base)


def test_the_science_frontier_lists_the_next_packs_stages_raw_first_and_names_the_first_short_one():
    """Every stalled run had blue researched and no sulfur: the deciders now share one picture of the blue chain,
    from crude oil up, with the first short stage named."""
    c = _blue_crew({"automation-science-pack": {"made_per_min": 15}, "logistic-science-pack": {"made_per_min": 15},
                    "plastic-bar": {"made_per_min": 20}, "electronic-circuit": {"made_per_min": 200}},
                   sites=[("workshop", {"items": ["plastic-bar"]})])
    out = overseer.science_frontier(c)
    assert out["pack"] == BLUE and out["pack_per_min"] == 0.0 and out["target_per_min"] == 10
    items = [s["item"] for s in out["stages"]]
    assert items[-1] == BLUE and items.index("crude-oil") < items.index("petroleum-gas") < items.index("sulfur")
    sulfur = next(s for s in out["stages"] if s["item"] == "sulfur")
    assert "short" in sulfur
    plastic = next(s for s in out["stages"] if s["item"] == "plastic-bar")
    assert plastic["made_by_sites"] and plastic["made_per_min"] == 20
    assert out["first_short_stage"] in items


def test_no_frontier_once_every_unlocked_pack_is_made_at_its_rate():
    c = _blue_crew({"automation-science-pack": {"made_per_min": 15}, "logistic-science-pack": {"made_per_min": 15},
                    BLUE: {"made_per_min": 10}})
    c.kn.unlocked -= {"production-science-pack"}
    assert overseer.science_frontier(c) is None
