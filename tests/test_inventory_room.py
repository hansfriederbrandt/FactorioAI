"""A full inventory of the build's own materials makes room (run 20261130-103306: three builds failed "inventory
full" in a row with 4400 iron plates on hand)."""

from types import SimpleNamespace

from brain.crew import Crew


def test_the_builds_own_raw_materials_over_four_stacks_go_to_storage_when_nothing_else_can():
    c = Crew.__new__(Crew)
    c.kn = SimpleNamespace(items={"iron-plate": {"stack_size": 100}, "copper-plate": {"stack_size": 100},
                                  "coal": {"stack_size": 50}, "assembling-machine-1": {"stack_size": 50}})
    c.w = SimpleNamespace(inventory={"iron-plate": 4400, "copper-plate": 817, "coal": 300,
                                     "assembling-machine-1": 20})
    c.log = lambda *a: None
    plan, freed = c._overflow_plan(12)
    assert plan == {"iron-plate": 4000}                                  # the biggest first, 4 stacks stay
    assert freed == 40
    plan, freed = c._overflow_plan(45)
    assert plan["iron-plate"] == 4000 and plan["copper-plate"] == 417 and "assembling-machine-1" not in plan


def test_hand_mining_makes_room_once_and_tries_again():
    from brain.world import FreeWorld
    w = FreeWorld.__new__(FreeWorld)
    calls = {"act": 0, "room": 0}

    def act(a):
        calls["act"] += 1
        if calls["act"] == 1:
            return {"ok": False, "code": "inventory_full"}
        return {"ok": True, "data": {"mined": {"stone": 5}, "hands_free_tick": 0}}

    w.resources, w.used, w.inventory, w.pos = {"stone": {(1, 1)}}, set(), {}, (1.5, 1.5)
    w.act, w.doing, w.wait_hands, w.now_tick = act, (lambda *a: None), (lambda: None), (lambda: 0)
    w.make_room = lambda: calls.__setitem__("room", calls["room"] + 1) or True
    assert w.mine("stone", 5) == 5 and calls["room"] == 1
