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
