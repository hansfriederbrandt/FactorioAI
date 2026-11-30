from types import SimpleNamespace

import pytest

from brain.crew import Crew
from brain.world import BuildError, FreeWorld


def test_full_inventory_stashes_surplus_raw_materials():
    crew = Crew.__new__(Crew)
    crew.kn = SimpleNamespace(items={"iron-plate": {"stack_size": 100}, "copper-plate": {"stack_size": 100},
                                    "coal": {"stack_size": 50}})
    crew.w = SimpleNamespace(inventory={"iron-plate": 4400, "copper-plate": 817, "coal": 300})
    crew.log = lambda *_: None

    plan, freed = crew._overflow_plan(12)

    assert plan == {"iron-plate": 4000}
    assert freed == 40


def test_hand_mining_makes_room_once_and_retries():
    world = FreeWorld.__new__(FreeWorld)
    calls = {"act": 0, "room": 0}

    def act(_action):
        calls["act"] += 1
        if calls["act"] == 1:
            return {"ok": False, "code": "inventory_full"}
        return {"ok": True, "data": {"mined": {"stone": 5}, "hands_free_tick": 0}}

    world.resources = {"stone": {(1, 1)}}
    world.used = set()
    world.inventory = {}
    world.pos = (1.5, 1.5)
    world.act = act
    world.doing = lambda *_: None
    world.wait_hands = lambda: None
    world.now_tick = lambda: 0
    world.make_room = lambda: calls.__setitem__("room", calls["room"] + 1) or True

    assert world.mine("stone", 5) == 5
    assert calls == {"act": 2, "room": 1}


def test_hand_mining_does_not_repeat_when_storage_cannot_free_space():
    world = FreeWorld.__new__(FreeWorld)
    calls = {"act": 0, "room": 0}

    def act(_action):
        calls["act"] += 1
        return {"ok": False, "code": "inventory_full"}

    world.resources = {"stone": {(1, 1)}}
    world.used = set()
    world.inventory = {}
    world.pos = (1.5, 1.5)
    world.act = act
    world.doing = lambda *_: None
    world.wait_hands = lambda: None
    world.now_tick = lambda: 0
    world.make_room = lambda: calls.__setitem__("room", calls["room"] + 1) or False

    with pytest.raises(BuildError, match="inventory full"):
        world.mine("stone", 5)
    assert calls == {"act": 1, "room": 1}
