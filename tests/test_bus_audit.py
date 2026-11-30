"""Holes in the floorplan's bus are found from the plan (run 20261130-150303: a gap in the bus's iron line to the gear
factory, its port counted as fed, red science starved for gears)."""

from types import SimpleNamespace

from brain import gaps, zones
from brain.modules import Base, Site


def _step(name, x, y):
    return SimpleNamespace(name=name, x=x, y=y, direction="east", belt_type=None, recipe=None)


def test_a_starving_slot_factory_gets_its_missing_bus_pieces_queued(monkeypatch):
    base = Base()
    gear = base.add(Site("factory", {"item": "iron-gear-wheel", "segment_block": "make-iron-gear-wheel#0",
                                     "ports": [{"item": "iron-plate", "fed": ["link"], "end": [10, 10]}]}, (10, 12)))
    gear.health = {"waiting_for_source_items": 9, "item_ingredient_shortage": 5}
    bus = base.add(Site("bus", {"segment": 1, "laid": ["iron-plate"], "placed": []}, (0, 0)))
    steps = [_step("transport-belt", 8.5 + k, 9.5) for k in range(4)]
    blk = SimpleNamespace(ports=[{"io": "in", "item": "iron-plate", "tile": [10, 10]}])
    z = SimpleNamespace(opened={1: {}}, live=lambda: [1], block_by_key=lambda k: blk,
                        segment=lambda n: SimpleNamespace(jobs=lambda: {"bus:iron-plate": steps, "bus:poles": []}))
    crew = SimpleNamespace(zones=z, base=base, _minute=lambda: 100.0)
    monkeypatch.setattr(zones, "ENABLED", True)
    monkeypatch.setattr(zones, "bus_site", lambda c, n, create=False: bus)
    on_ground = [{"name": "transport-belt", "x": s.x, "y": s.y} for s in steps if s.x != 10.5]   # one is missing
    monkeypatch.setattr(gaps, "_look", lambda c, tiles: on_ground)
    notes = zones.bus_audit(crew)
    assert notes and "1 planned piece" in notes[0] and "starving" in notes[0]
    assert [(g["name"], g["x"], g["y"]) for g in bus.params["gaps"]] == [("transport-belt", 10.5, 9.5)]
    assert gaps.alerts(crew)[0]["fix"] == {"do": "repair", "site": bus.id}
    assert zones.bus_audit(crew) == []                                     # looked at once per BUS_AUDIT_MIN


def test_an_unfed_port_is_left_to_the_link_step(monkeypatch):
    base = Base()
    s = base.add(Site("factory", {"item": "x", "segment_block": "k", "ports": [{"item": "iron-plate", "fed": None}]},
                      (0, 0)))
    s.health = {"waiting_for_source_items": 10}
    crew = SimpleNamespace(zones=SimpleNamespace(opened={1: {}}), base=base, _minute=lambda: 1.0)
    monkeypatch.setattr(zones, "ENABLED", True)
    assert zones.bus_audit(crew) == []
