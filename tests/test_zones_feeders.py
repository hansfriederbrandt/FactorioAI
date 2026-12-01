"""Segment blocks that feed other built blocks by bus are built (run 20261130-103306: green science stood in its
slot from minute 122 while the gear and circuit blocks that fill its bus lines were never built)."""

from brain import zones
from brain.modules import Base
from test_zones import bus_crew, fresh_zones


def test_a_built_block_gets_the_blocks_that_fill_its_bus_lines():
    scan, w, z, seg = fresh_zones()
    z.__dict__.pop("order_v", None)      # an older world: no build order (tests/test_build_order.py has the new rules)
    crew = bus_crew(z, Base())
    crew.kn.unlocked |= {"iron-gear-wheel", "electronic-circuit"}     # enabled at start in the game
    green = next(b for b in seg.blocks if b.product == "logistic-science-pack" and not b.growth)
    z.mark_built(green, (0, 0))
    crew.urgent.clear()
    assert zones.feeder_check(crew, z, 100.0) == "" and not crew.urgent      # the deciders' turn first
    note = zones.feeder_check(crew, z, 100.0 + zones.FEEDER_GRACE_MIN)
    takes = {p["item"] for p in green.ports if p["io"] == "in"}
    asked = {g["item"] for g in crew.urgent if g.get("do") == "build"}
    makers = {b.product for b in seg.blocks if b.spec.kind == "make" and not b.growth and b.ok}
    assert asked and asked == takes & makers and "feeder" in note
    assert "logistic-science-pack" not in asked
    crew.urgent.clear()
    assert zones.feeder_check(crew, z, 105.0 + zones.FEEDER_GRACE_MIN) == "" and not crew.urgent   # not again soon


def test_nothing_is_asked_while_no_block_stands():
    scan, w, z, seg = fresh_zones()
    crew = bus_crew(z, Base())
    crew.urgent.clear()
    assert zones.feeder_check(crew, z, 100.0) == "" and not crew.urgent


def test_the_deciders_see_the_empty_bus_line_and_its_unbuilt_maker():
    scan, w, z, seg = fresh_zones()
    crew = bus_crew(z, Base())
    green = next(b for b in seg.blocks if b.product == "logistic-science-pack" and not b.growth)
    z.mark_built(green, (0, 0))
    st = zones.bus_state(crew, z)["1"]
    gear = st["bus_lines"]["iron-gear-wheel"]
    assert gear["empty"] and green.key in gear["taken_by"] and not gear["filled_by"]
    assert "iron-gear-wheel" in st["empty_lines"] and "factory" in st["fix"]
    states = {b["block"]: b["state"] for b in st["blocks"]}
    assert states[green.key] == "built" and states["make-iron-gear-wheel#0"] == "planned"