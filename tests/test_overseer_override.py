"""The overseer may overrule the guards with a stated reason (the user: it fixes the run in the game, the code
is not rewritten for it)."""

from types import SimpleNamespace

from brain import overseer
from brain.modules import Base, Site


class _Crew:
    def __init__(self):
        self.base = Base()
        self.urgent, self.plan_queue, self.closeout_queue = [], [], []
        self.current = None
        self.overseer_forbid = []
        self.w = SimpleNamespace(now_tick=lambda: 3600 * 100)
        self.foreman = SimpleNamespace(priority=[])

    def item_ports(self):
        return []


def test_a_slot_factory_replace_is_refused_unless_overridden():
    crew = _Crew()
    slot = crew.base.add(Site("factory", {"item": "logistic-science-pack", "slot": "make-3"}, (0, 0)))
    order = {"do": "replace", "site": slot.id, "with": {"do": "build", "module": "factory",
                                                         "item": "logistic-science-pack"}}
    out = overseer.apply_orders(crew, {"assessment": "x", "orders": [order]}, log=lambda *_: None)
    assert not crew.urgent and any("override with a reason" in c for c in out)
    out = overseer.apply_orders(crew, {"assessment": "x", "orders": [{**order, "override": "its slot is walled in"}]},
                                log=lambda *_: None)
    assert crew.urgent and crew.urgent[0]["do"] == "replace" and crew.urgent[0].get("force")
    assert crew.urgent[0]["override"] == "its slot is walled in" and crew.urgent[0]["with"]["override"]
    assert any(c.startswith("override:") for c in out)
