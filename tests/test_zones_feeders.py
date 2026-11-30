"""Segment blocks that feed other built blocks by bus are built (run 20261130-103306: green science stood in its
slot from minute 122 while the gear and circuit blocks that fill its bus lines were never built)."""

from brain import zones
from brain.modules import Base
from test_zones import bus_crew, fresh_zones


def test_a_built_block_gets_the_blocks_that_fill_its_bus_lines():
    scan, w, z, seg = fresh_zones()
    crew = bus_crew(z, Base())
    crew.kn.unlocked |= {"iron-gear-wheel", "electronic-circuit"}     # enabled at start in the game
    green = next(b for b in seg.blocks if b.product == "logistic-science-pack" and not b.growth)
    z.mark_built(green, (0, 0))
    crew.urgent.clear()
    note = zones.feeder_check(crew, z, 100.0)
    takes = {p["item"] for p in green.ports if p["io"] == "in"}
    asked = {g["item"] for g in crew.urgent if g.get("do") == "build"}
    makers = {b.product for b in seg.blocks if b.spec.kind == "make" and not b.growth and b.ok}
    assert asked and asked == takes & makers and "feeder" in note
    assert "logistic-science-pack" not in asked
    crew.urgent.clear()
    assert zones.feeder_check(crew, z, 105.0) == "" and not crew.urgent       # asked again only after a while


def test_nothing_is_asked_while_no_block_stands():
    scan, w, z, seg = fresh_zones()
    crew = bus_crew(z, Base())
    crew.urgent.clear()
    assert zones.feeder_check(crew, z, 100.0) == "" and not crew.urgent
