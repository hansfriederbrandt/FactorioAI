"""The brain bot's pure parts: game knowledge from the catalog, and the opening book's order."""

import json

import pytest

from arena import catalog

pytestmark = pytest.mark.skipif(catalog.get().empty, reason="needs config/catalog.json (arena catalog)")


@pytest.fixture
def kn():
    from brain.knowledge import Knowledge
    return Knowledge(json.loads(json.dumps(catalog.get().data)))


def test_hand_plan_from_nothing(kn):
    p = kn.hand_plan("burner-mining-drill", 2)
    assert p.steps[-1] == ("burner-mining-drill", 2) and not p.blocked
    assert p.raw == {"iron-plate": 18, "stone": 10}             # 3 gears + 3 plates + a furnace, twice
    p = kn.hand_plan("burner-mining-drill", 1, {"iron-gear-wheel": 3, "stone-furnace": 1, "iron-plate": 3})
    assert p.raw == {} and p.steps == [("burner-mining-drill", 1)]


def test_locked_recipes_and_trigger_techs(kn):
    assert kn.recipe_for("lab", hand=True) is None               # locked until electronics
    assert kn.unlocking_tech("lab") == "electronics" and kn.is_trigger("electronics")
    assert kn.kit_plan({"lab": 1}).blocked == ["lab"]
    kn.learn_research(["electronics", "steam-power"])
    p = kn.kit_plan({"lab": 1, "steam-engine": 1})
    assert not p.blocked and set(p.raw) == {"iron-plate", "copper-plate"}
    assert kn.tech_path("logistic-science-pack") == ["automation-science-pack", "logistic-science-pack"]


def test_kit_plan_counts_holdings_once(kn):
    p = kn.kit_plan({"stone-furnace": 3}, {"stone-furnace": 1, "stone": 5})
    assert p.steps == [("stone-furnace", 2)] and p.raw == {"stone": 5}
    p = kn.kit_plan({"stone-furnace": 1}, {"stone-furnace": 1}, extra=True)   # one more on top
    assert p.steps == [("stone-furnace", 1)] and p.raw == {"stone": 5}


def test_opening_book_order():
    from brain.brain import ScriptedStrategist
    rep = {"base": [], "researched": [], "recent_results": [], "research": {}}
    s = ScriptedStrategist()
    first = s.plan(rep)["goals"][0]
    assert first == {"do": "build", "module": "burner_mine", "resource": "coal", "count": 4}   # fuel first
    rep["recent_results"] = [{"goal": first, "ok": False}]          # a failed step is skipped, not looped
    assert s.plan(rep)["goals"][0]["resource"] == "iron-ore"
    rep = {"base": [{"kind": "burner_mine", "resource": r, "count": n} for r, n in
                    (("iron-ore", 9), ("coal", 4), ("stone", 1), ("copper-ore", 4))]
           + [{"kind": "steam_power"}, {"kind": "labs", "count": 2}],
           "researched": ["automation", "electric-mining-drill", "logistics"], "recent_results": [], "research": {}}
    assert s.plan(rep)["goals"][0] == {"do": "build", "module": "factory", "item": "automation-science-pack",
                                       "per_minute": 6}
    rep["base"].append({"kind": "factory", "item": "automation-science-pack", "per_minute": 4.0})
    assert s.plan(rep)["goals"][0]["per_minute"] == 2.0                # a smaller factory: build the rest


def test_opening_book_measures_iron_and_caps_failed_burner_mines():
    from brain.brain import ScriptedStrategist, _smaller

    goal = _smaller({"do": "build", "module": "burner_mine", "resource": "iron-ore", "count": 16})
    assert goal["count"] == 8

    s = ScriptedStrategist()
    rep = {
        "base": [{"kind": "burner_mine", "resource": "iron-ore", "count": 2}],
        "researched": [],
        "recent_results": [],
        "research": {},
        "production_per_min": {"iron-plate": {"made": 20, "used": 60}},
    }
    assert s.plan(rep)["goals"][0]["resource"] == "coal"

    rep["base"].extend([
        {"kind": "steam_power", "count": 1},
        {"kind": "labs", "count": 2},
        {"kind": "burner_mine", "resource": "coal", "count": 4},
        {"kind": "burner_mine", "resource": "stone", "count": 1},
    ])
    rep["researched"] = ["steam-power", "automation-science-pack", "automation"]
    assert s.plan(rep)["goals"][0] == {
        "do": "build", "module": "burner_mine", "resource": "iron-ore", "count": 3,
        "reflex": "plate-supply:iron-plate",
    }


def test_opening_book_sizes_iron_and_copper_plate_mines_from_the_live_gap():
    from brain.brain import ScriptedStrategist

    s = ScriptedStrategist()
    rep = {
        "base": [
            {"kind": "burner_mine", "resource": "coal", "count": 4},
            {"kind": "burner_mine", "resource": "stone", "count": 1},
            {"kind": "steam_power", "count": 1},
            {"kind": "labs", "count": 2},
        ],
        "researched": ["steam-power", "automation-science-pack", "automation"],
        "recent_results": [],
        "research": {},
        "production_per_min": {
            "iron-plate": {"made": 3.2, "used": 14.1},
            "copper-plate": {"made": 1.2, "used": 9.0},
        },
    }

    assert s._measured_burner_plate_goal(rep, "iron-plate") == {
        "do": "build", "module": "burner_mine", "resource": "iron-ore", "count": 2,
        "reflex": "plate-supply:iron-plate",
    }
    assert s._measured_burner_plate_goal(rep, "copper-plate") == {
        "do": "build", "module": "burner_mine", "resource": "copper-ore", "count": 2,
        "reflex": "plate-supply:copper-plate",
    }


def test_plate_supply_subtracts_standing_and_pending_mines():
    from brain.brain import ScriptedStrategist

    s = ScriptedStrategist()
    rep = {
        "base": [{"kind": "burner_mine", "resource": "iron-ore", "count": 2}],
        "researched": [],
        "recent_results": [],
        "research": {},
        "production_per_min": {"iron-plate": {"made": 7.5, "used": 10.3}},
    }
    assert s._measured_burner_plate_goal(rep, "iron-plate") is None

    rep["base"] = []
    rep["pending_goals"] = [
        {"do": "build", "module": "burner_mine", "resource": "iron-ore", "count": 2},
        {"do": "build", "module": "burner_mine", "resource": "iron-ore", "count": 3},
        {"do": "build", "module": "burner_mine", "resource": "copper-ore", "count": 2},
    ]
    assert s._measured_burner_plate_goal(rep, "iron-plate") is None
    assert s._bootstrap_resource_goal(rep) is None

    rep["pending_goals"] = []
    assert s._measured_burner_plate_goal(rep, "iron-plate") == {
        "do": "build",
        "module": "burner_mine",
        "resource": "iron-ore",
        "count": 2,
        "reflex": "plate-supply:iron-plate",
    }


def test_opening_lab_goal_subtracts_standing_and_pending_capacity():
    from brain.brain import ScriptedStrategist

    s = ScriptedStrategist()
    rep = {
        "base": [{"kind": "steam_power", "count": 1}, {"kind": "labs", "count": 1}],
        "researched": ["steam-power"],
        "recent_results": [],
        "research": {},
        "bootstrap_resources_done": True,
    }
    assert s._opening_lab_goal(rep) == {
        "do": "build",
        "module": "labs",
        "count": 1,
        "reflex": "roadmap-prerequisite:labs",
    }

    rep["base"] = [{"kind": "steam_power", "count": 1}]
    rep["pending_goals"] = [{"do": "build", "module": "labs", "count": 2}]
    assert s._opening_lab_goal(rep) is None


def test_bootstrap_stone_does_not_duplicate_pending_mine_goals():
    from brain.brain import ScriptedStrategist

    s = ScriptedStrategist()
    rep = {
        "base": [],
        "researched": [],
        "recent_results": [],
        "research": {},
        "production_per_min": {"stone": {"made": 0.0, "used": 5.0}},
        "pending_goals": [
            {"do": "build", "module": "burner_mine", "resource": "stone", "count": 1},
        ],
    }

    assert s._bootstrap_resource_goal(rep) is None


def test_copper_gap_precedes_unrelated_opening_builds_until_labs_exist():
    from brain.brain import ScriptedStrategist

    s = ScriptedStrategist()
    rep = {
        "base": [],
        "researched": [],
        "recent_results": [],
        "research": {},
        "production_per_min": {
            "iron-plate": {"made": 51.0, "used": 51.0},
            "copper-plate": {"made": 5.5, "used": 7.3},
        },
    }

    assert s.plan(rep)["goals"][0] == {
        "do": "build", "module": "burner_mine", "resource": "copper-ore", "count": 2,
        "reflex": "bootstrap-supply:copper-plate",
    }


def test_missing_lab_alert_defers_to_copper_bootstrap():
    from brain.brain import ScriptedStrategist

    s = ScriptedStrategist()
    rep = {
        "base": [{"kind": "steam_power", "count": 1}],
        "researched": ["steam-power"],
        "recent_results": [],
        "research": {},
        "production_per_min": {
            "coal": {"made": 10.0, "used": 3.0},
            "stone": {"made": 10.0, "used": 2.0},
            "iron-plate": {"made": 10.0, "used": 8.0},
            "copper-plate": {"made": 0.0, "used": 5.0},
        },
        "alerts": [{
            "level": "urgent",
            "key": "labs-missing",
            "what": "research cannot start because the base has no labs",
            "fix": {"do": "build", "module": "labs", "count": 2,
                    "reflex": "rules:labs-missing"},
        }],
    }

    assert s.plan(rep)["goals"][0] == {
        "do": "build", "module": "burner_mine", "resource": "copper-ore", "count": 2,
        "reflex": "bootstrap-supply:copper-plate",
    }


def test_bootstrap_and_plate_supply_do_not_duplicate_plate_mine_goals():
    from brain.brain import ScriptedStrategist

    s = ScriptedStrategist()
    rep = {
        "base": [],
        "researched": [],
        "recent_results": [],
        "research": {},
        "production_per_min": {
            "iron-plate": {"made": 3.2, "used": 14.1},
            "copper-plate": {"made": 1.2, "used": 9.0},
        },
    }
    assert s._bootstrap_resource_goal(rep) == {
        "do": "build",
        "module": "burner_mine",
        "resource": "iron-ore",
        "count": 2,
        "reflex": "bootstrap-supply:iron-plate",
    }
    assert s._measured_burner_plate_goal(rep, "copper-plate")["reflex"].startswith("plate-supply:")

    rep["pending_goals"] = [
        {"do": "build", "module": "burner_mine", "resource": "iron-ore", "count": 2},
        {"do": "build", "module": "burner_mine", "resource": "copper-ore", "count": 2},
    ]
    assert s._bootstrap_resource_goal(rep) is None


def test_bootstrap_iron_is_not_expanded_once_it_reaches_the_target():
    from brain.brain import ScriptedStrategist

    s = ScriptedStrategist()
    rep = {
        "base": [{"kind": "burner_mine", "resource": "iron-ore", "count": 9}],
        "researched": ["steam-power", "automation-science-pack", "automation"],
        "recent_results": [],
        "research": {},
        "production_per_min": {"iron-plate": {"made": 51.0, "used": 51.0}},
    }
    assert s._bootstrap_resource_goal(rep) is None
    assert s._measured_burner_plate_goal(rep, "iron-plate") is None


def test_bootstrap_reflexes_expand_to_iron_and_copper_plates():
    from brain.brain import ScriptedStrategist

    s = ScriptedStrategist()
    rep = {
        "base": [{"kind": "burner_mine", "resource": "coal", "count": 2},
                 {"kind": "burner_mine", "resource": "stone", "count": 1}],
        "researched": [],
        "recent_results": [],
        "research": {},
        "production_per_min": {
            "coal": {"made": 10.0, "used": 3.0},
            "stone": {"made": 10.0, "used": 2.0},
            "iron-plate": {"made": 4.0, "used": 12.0},
            "copper-plate": {"made": 3.0, "used": 8.0},
        },
    }
    assert s._bootstrap_resource_goal(rep) == {
        "do": "build",
        "module": "burner_mine",
        "resource": "iron-ore",
        "count": 2,
        "reflex": "bootstrap-supply:iron-plate",
    }


def test_plate_supply_alert_is_blocked_until_power_and_labs_exist():
    from brain.brain import ScriptedStrategist

    s = ScriptedStrategist()
    common = {
        "base": [
            {"kind": "burner_mine", "resource": "coal", "count": 2},
            {"kind": "burner_mine", "resource": "iron-ore", "count": 2},
            {"kind": "burner_mine", "resource": "stone", "count": 1},
            {"kind": "burner_mine", "resource": "copper-ore", "count": 2},
        ],
        "researched": ["steam-power"],
        "recent_results": [],
        "research": {},
        "production_per_min": {
            "iron-plate": {"made": 12.0, "used": 20.0},
            "copper-plate": {"made": 10.0, "used": 10.0},
        },
        "alerts": [{
            "level": "urgent",
            "what": "iron-plate: used 20/min, made 12/min",
            "fix": {
                "do": "build",
                "module": "burner_mine",
                "resource": "iron-ore",
                "count": 2,
                "reflex": "plate-supply:iron-plate",
            },
        }],
    }

    assert s.plan(common)["goals"][0]["module"] == "steam_power"

    with_power_labs = {**common, "base": common["base"] + [
        {"kind": "steam_power", "count": 1},
        {"kind": "labs", "count": 2},
    ]}
    assert s.plan(with_power_labs)["goals"][0]["reflex"] == "plate-supply:iron-plate"


def test_bootstrap_coal_reserve_wins_over_copper_but_stays_bounded():
    from brain.brain import ScriptedStrategist

    s = ScriptedStrategist()
    rep = {
        "base": [
            {"kind": "burner_mine", "resource": "coal", "count": 1},
            {"kind": "steam_power", "count": 1},
            {"kind": "labs", "count": 2},
        ],
        "researched": ["steam-power", "automation-science-pack", "automation"],
        "recent_results": [],
        "research": {},
        "production_per_min": {
            "copper-plate": {"made": 5.5, "used": 7.3},
            "coal": {"made": 3.0, "used": 6.0},
            "iron-plate": {"made": 3.0, "used": 10.0},
        },
    }
    coal = s.plan(rep)["goals"][0]
    assert coal == {
        "do": "build", "module": "burner_mine", "resource": "coal", "count": 1,
        "into": "chest", "reflex": "coal-reserve",
    }


def test_roadmap_prerequisites_wait_for_bootstrap_resources():
    from brain.brain import ScriptedStrategist

    s = ScriptedStrategist()
    rep = {
        "base": [{"kind": "burner_mine", "resource": "coal", "count": 4}],
        "bootstrap_resources_done": False,
        "researched": ["steam-power"],
        "recent_results": [],
        "research": {},
        "production_per_min": {"copper-plate": {"made": 5.5, "used": 7.3}},
    }

    goal = s.plan(rep)["goals"][0]
    assert goal["reflex"] == "bootstrap-supply:copper-plate"


def test_roadmap_resumes_power_labs_and_first_research_after_bootstrap():
    from brain.brain import ScriptedStrategist

    s = ScriptedStrategist()
    rep = {
        "base": [{"kind": "burner_mine", "resource": "coal", "count": 2},
                 {"kind": "burner_mine", "resource": "copper-ore", "count": 2}],
        "bootstrap_resources_done": True,
        "researched": ["steam-power"],
        "recent_results": [],
        "research": {},
        "production_per_min": {"copper-plate": {"made": 10.0, "used": 7.3}},
    }
    assert s.plan(rep)["goals"][0] == {
        "do": "build", "module": "steam_power", "engines": 1,
        "reflex": "roadmap-prerequisite:steam-power",
    }

    rep["base"].append({"kind": "steam_power", "count": 1})
    assert s.plan(rep)["goals"][0] == {
        "do": "build", "module": "labs", "count": 2,
        "reflex": "roadmap-prerequisite:labs",
    }

    rep["base"].append({"kind": "labs", "count": 2})
    assert s.plan(rep)["goals"][0] == {
        "do": "research", "tech": "automation-science-pack",
        "reflex": "roadmap-prerequisite:research",
    }


def test_coal_reserve_wins_before_unrelated_expansion_but_stays_bounded():
    from brain.brain import ScriptedStrategist

    s = ScriptedStrategist()
    rep = {
        "base": [{"kind": "burner_mine", "resource": "coal", "count": 2},
                 {"kind": "burner_mine", "resource": "copper-ore", "count": 2}],
        "researched": [],
        "recent_results": [],
        "research": {},
        "coal": {"mined_per_min": 30.0, "burned_per_min": 32.7, "net_per_min": -2.7,
                 "stock": 17, "minutes_left": 6.3},
        "production_per_min": {"copper-plate": {"made": 5.5, "used": 7.3}},
    }
    goal = s.plan(rep)["goals"][0]
    assert goal["module"] == "burner_mine" and goal["resource"] == "coal"
    assert 1 <= goal["count"] <= 8
    assert goal["reflex"] == "coal-reserve"


def test_coal_reserve_subtracts_standing_and_pending_mines():
    from brain.brain import ScriptedStrategist

    s = ScriptedStrategist()
    rep = {
        "base": [{"kind": "burner_mine", "resource": "coal", "count": 4}],
        "pending_goals": [],
        "researched": [],
        "recent_results": [],
        "research": {},
        "coal": {"mined_per_min": 30.0, "burned_per_min": 30.0, "net_per_min": 0.0,
                 "stock": 300, "minutes_left": 100.0},
        "production_per_min": {},
    }
    assert s._coal_reserve_goal(rep) is None

    rep["base"] = []
    rep["coal"] = {"mined_per_min": 30.0, "burned_per_min": 32.7, "net_per_min": -2.7,
                   "stock": 17, "minutes_left": 6.3}
    rep["pending_goals"] = [
        {"do": "build", "module": "burner_mine", "resource": "coal", "count": 2,
         "into": "chest"},
    ]
    goal = s._coal_reserve_goal(rep)
    assert goal is not None and goal["count"] == 1

    rep["pending_goals"] = []
    assert s._coal_reserve_goal(rep)["resource"] == "coal"


def test_packet_iron_plate_gap_keeps_a_targeted_mine_goal_until_closed():
    from brain.brain import ScriptedStrategist
    from brain.overseer import trigger_cleared

    s = ScriptedStrategist()
    rep = {
        "base": [],
        "researched": ["steam-power"],
        "recent_results": [],
        "research": {},
        "production_per_min": {"iron-plate": {"made": 9.6, "used": 12.7}},
    }
    goal = s._measured_burner_plate_goal(rep, "iron-plate")
    assert goal["count"] == 2
    assert goal["reflex"] == "plate-supply:iron-plate"

    class StubWorld:
        stats = {"items": {"iron-plate": {"made_per_min": 12.0, "used_per_min": 12.7}}}
    class StubCrew:
        w = StubWorld()
    # 12.0 made / 12.7 used still lacks the 12/min startup reserve, so the goal stays.
    assert trigger_cleared(StubCrew(), goal) is None
    StubCrew.w.stats["items"]["iron-plate"] = {"made_per_min": 24.7, "used_per_min": 12.7}
    assert "startup reserve" in trigger_cleared(StubCrew(), goal)


def test_nib_requests_are_serialized_across_managers():
    import threading
    import time
    from concurrent.futures import ThreadPoolExecutor
    import openai_bot

    class NibClient:
        _factorioai_nib = True

    client = NibClient()
    first_entered = threading.Event()
    release_first = threading.Event()
    second_entered = threading.Event()

    def first():
        def work():
            first_entered.set()
            release_first.wait(timeout=2)
            return "first"
        return openai_bot.serial_nib_call(client, work)

    def second():
        def work():
            second_entered.set()
            return "second"
        return openai_bot.serial_nib_call(client, work)

    with ThreadPoolExecutor(max_workers=2) as pool:
        first_future = pool.submit(first)
        assert first_entered.wait(timeout=1)
        second_future = pool.submit(second)
        time.sleep(0.05)
        assert not second_entered.is_set()
        release_first.set()
        assert first_future.result(timeout=1) == "first"
        assert second_future.result(timeout=1) == "second"
        assert second_entered.is_set()


def test_nib_client_is_marked_for_serial_requests():
    import openai_bot
    previous = openai_bot._NIB_SERIAL_ENABLED
    try:
        client = openai_bot.make_client("nib", "http://127.0.0.1:4444/v1", None)
        assert getattr(client, "_factorioai_nib", False) is True
        assert getattr(client, "_factorioai_output_tokens", None) == 6000
    finally:
        openai_bot._NIB_SERIAL_ENABLED = previous


def test_llm_strategist_does_not_plan_past_a_resource_blocker():
    from brain.brain import LLMStrategist

    class Fake:
        def __init__(self):
            self.sent = None
            self.chat = type("C", (), {"completions": self})()

        def create(self, **kw):
            self.sent = kw
            raise AssertionError("the model must not be called while bootstrap resources are missing")

    client = Fake()
    rep = {
        "base": [{"kind": "burner_mine", "resource": "coal", "count": 4}],
        "researched": [],
        "recent_results": [],
        "research": {},
        "resource_blocker": {
            "do": "build",
            "module": "burner_mine",
            "resource": "iron-ore",
            "count": 2,
            "into": "furnace",
        },
        "game_minute": 1.0,
    }
    out = LLMStrategist(client, "inkling-2-mini", {}, log=lambda *a: None).plan(rep)
    assert out["goals"][0]["resource"] == "iron-ore"
    assert "resource blocker" in out["note"]
    assert client.sent is None


def test_llm_strategist_stores_raw_answer_in_run_folder(tmp_path):
    from brain.brain import LLMStrategist

    class Usage:
        prompt_tokens, completion_tokens, prompt_tokens_details = 100, 20, None

    class Fake:
        def __init__(self):
            self.chat = type("C", (), {"completions": self})()

        def with_options(self, **kw):
            return self

        def create(self, **kw):
            msg = type("M", (), {
                "content": '{"note":"test answer","doctrine":"test doctrine","goals":[{"do":"wait","seconds":30}]}'
            })()
            return type("R", (), {
                "usage": Usage(),
                "choices": [type("Ch", (), {"message": msg})()],
            })()

    rep = {"base": [], "researched": [], "recent_results": [], "research": {}, "game_minute": 1.0}
    strategist = LLMStrategist(Fake(), "test-model", {}, log=lambda *a: None,
                               answer_log=tmp_path)
    strategist.plan(rep)

    path = tmp_path / "llm_answers.jsonl"
    rows = [__import__("json").loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    assert rows[-1]["role"] == "strategist"
    assert rows[-1]["model"] == "test-model"
    assert '"test answer"' in rows[-1]["answer"]
    assert rows[-1]["parsed"]["doctrine"] == "test doctrine"


def test_llm_strategist_times_its_call_and_falls_back():
    from brain.brain import LLMStrategist

    class Usage:
        prompt_tokens, completion_tokens, prompt_tokens_details = 1000, 50, None

    class Fake:
        def __init__(self, fail=False, usage=True):
            self.fail, self.opts, self.sent, self.usage = fail, None, None, usage
            self.chat = type("C", (), {"completions": self})()

        def with_options(self, **kw):
            self.opts = kw
            return self

        def create(self, **kw):
            self.sent = kw
            if self.fail:
                raise TimeoutError("took too long")
            msg = type("M", (), {"content": '{"note": "go", "doctrine": "d", "goals": [{"do": "wait"}]}'})()
            usage = Usage() if self.usage else None
            return type("R", (), {"usage": usage, "choices": [type("Ch", (), {"message": msg})()]})()

    rep = {"base": [], "researched": [], "recent_results": [], "research": {}, "game_minute": 1.0}
    ok = Fake()
    s = LLMStrategist(ok, "gpt-6.1-terra", {}, log=lambda *a: None)
    plan = s.plan(rep)
    assert plan["goals"] == [{"do": "wait"}] and plan["latency_s"] >= 0
    assert ok.opts == {"timeout": 120.0, "max_retries": 1}      # never the client's 10-minute default
    assert ok.sent["max_tokens"] == 2048
    nib = Fake()
    nib._factorioai_output_tokens = 6000
    LLMStrategist(nib, "inkling-2-mini", {}, log=lambda *a: None).plan(rep)
    assert nib.sent["max_tokens"] == 6000
    s2 = LLMStrategist(Fake(fail=True), "gpt-6.1-terra", {}, log=lambda *a: None)
    out = s2.plan(rep)
    assert "model call failed" in out["note"] and out["goals"]    # the opening book steps in
    no_usage = LLMStrategist(Fake(usage=False), "auto", {}, log=lambda *a: None)
    assert no_usage.plan(rep)["goals"] == [{"do": "wait"}]
    assert no_usage.calls == 1 and no_usage.cost_usd == 0
