"""An extra block is an expansion beside what stands, never a re-plan that tears it up (run 20261130-150303,
minute ~222: a belt factory re-planned the segment, ~120 bus poles came up and a built gear factory was listed
for rework)."""

from types import SimpleNamespace

from brain import zones
from brain.modules import Base
from test_zones import bus_crew, fresh_zones


def test_a_replan_that_drops_or_changes_a_built_block_is_refused():
    scan, w, z, seg = fresh_zones()
    crew = bus_crew(z, Base())
    gear = next(b for b in seg.blocks if b.product == "iron-gear-wheel" and not b.growth)
    z.mark_built(gear, (0, 0))
    assert zones.replan_breaks(crew, z, 1, seg) == []                        # the same plan: nothing torn up
    without = SimpleNamespace(blocks=[b for b in seg.blocks if b.key != gear.key])
    br = zones.replan_breaks(crew, z, 1, without)
    assert br and gear.key in br[0] and "rebuilt" in br[0]


def test_add_extra_refuses_when_the_replan_would_tear_up_what_stands(monkeypatch):
    scan, w, z, seg = fresh_zones()
    crew = bus_crew(z, Base())
    logs = []
    crew.log = logs.append
    monkeypatch.setattr(zones, "replan_breaks", lambda c, zz, old, s: ["built block x in reserve-1 would be rebuilt"])
    opened_before = dict(z.opened)
    assert zones.add_extra(crew, z, "transport-belt", 6.0) is None
    assert z.opened.keys() == opened_before.keys()                            # nothing taken over
    assert any("without moving what stands" in m for m in logs)
