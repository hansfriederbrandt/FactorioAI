from contextlib import contextmanager
from types import SimpleNamespace

from brain import outposts
from brain.crew import Crew
from brain.modules import Base, Site, line_record


class DenseWorld:
    def __init__(self):
        self.resources = {"iron-ore": {(x, y) for x in range(-20, 100) for y in range(-10, 50)}}
        self.used = set()
        self.ore_fields = {}
        self.lanes = set()
        self.placed = []
        self.recorder = None

    def free(self, tiles):
        return not set(tiles) & self.used

    def free_belt(self, tile):
        return tile not in self.used

    def footprint(self, name, x, y, direction="north"):
        return {(int(x), int(y))}

    def place(self, name, x, y, direction="north", tiles=()):
        tiles = set(tiles) or {(int(x), int(y))}
        assert not tiles & self.used, (name, x, y, direction, tiles & self.used)
        self.used |= tiles
        entity = (name, x, y, direction)
        self.placed.append(entity)
        if self.recorder is not None:
            self.recorder.append(entity)

    def fuel(self, *_):
        pass

    def doing(self, *_):
        pass

    @contextmanager
    def step(self, _):
        yield


def _dense_site(world):
    module = outposts.Outpost()
    home = (200, 0)
    flow = -1
    layout = module._dense(world, "iron-ore", 4, flow, home=home)
    assert layout is not None
    head = layout["belt"][-1]
    belt_x = [tile[0] for tile in layout["belt"]]
    box = [min(belt_x) - 2, layout["y"] - 2, max(belt_x) + 2, layout["y"] + 6]
    site = Site("outpost", {
        "resource": "iron-ore", "count": len(layout["drills"]), "dense": True,
        "head": list(head), "head_dir": "west", "box": box,
        "band": {"y": layout["y"], "sx": layout["sx"], "k0": 0, "k1": layout["k1"]},
    }, (sum(belt_x) / len(belt_x) + 0.5, layout["y"] + 2.5))
    site.poles = list(layout["poles"])
    for tile in layout["belt"]:
        world.used.add(tile)
    for cx, cy, _ in layout["drills"]:
        world.used |= module.drill_tiles(cx, cy)
    world.used |= set(layout["poles"])
    key = module.field_key(site)
    world.ore_fields[key] = box
    site.entities = list(world.placed)
    return module, site, key


def test_dense_field_grows_upstream_and_updates_its_recorded_ground():
    world = DenseWorld()
    module, site, key = _dense_site(world)
    old_count = site.params["count"]

    plan = module.grow_plan(world, site, 2)

    assert plan is not None
    assert 0 < len(plan["drills"]) <= 2
    assert plan["belt"]
    assert plan["band"]["k1"] > site.params["band"]["k1"]

    world.recorder = site.entities
    added = module.grow_place(world, site, plan)
    world.recorder = None

    assert added == len(plan["drills"])
    assert site.params["count"] == old_count + added
    assert site.params["per_minute"] == outposts.DRILL_PER_MIN * site.params["count"]
    assert site.params["band"] == plan["band"]
    assert world.ore_fields[key] == site.params["box"]


def test_smelting_column_grows_its_trunk_and_plate_line_at_the_foot():
    world = DenseWorld()
    world.resources = {}
    module = outposts.SmelterColumn()
    bx, by, count = 0, 0, 2
    _, _, rows = module.furnace_rows(count, "line")
    world.used |= module.tiles(bx, by, count, "line") - {(bx - 5, by + rows), (bx - 5, by + rows + 1)}
    site = Site("smelter_column", {
        "resource": "iron-ore", "count": count, "into": "line", "furnace": "stone-furnace",
        "ports": [{"item": "iron-ore", "end": [bx, by - 1]},
                  {"item": "coal", "end": [bx - 6, by - 1], "fuel": True, "per_minute": 2.8}],
        "line": line_record("iron-plate", [(bx - 5, by + y) for y in range(rows)], "south",
                            (bx - 5, by + rows), 18.75 * count),
    }, (-2.5, 2.5), entities=[("stone-furnace", -2.0, 1.0, "north")] * count, poles=[(-3, 2)])

    assert module.grow_why(world, site, 1) is None
    world.recorder = site.entities
    assert module.grow_place(world, site, 1) == 1
    world.recorder = None

    assert site.params["count"] == 3
    assert site.params["line"]["rate"] == 18.75 * 3
    assert site.params["ports"][1]["per_minute"] == 4.2
    assert (-3, 7) in site.poles


def test_crew_grows_a_dense_field_only_as_far_as_its_column_can_smelt():
    world = DenseWorld()
    field_mod, field, key = _dense_site(world)
    column_mod = outposts.SmelterColumn()
    bx, by, count = 200, 200, 8
    _, _, rows = column_mod.furnace_rows(count, "line")
    world.used |= column_mod.tiles(bx, by, count, "line") - {
        (bx - 5, by + rows), (bx - 5, by + rows + 1)}
    column = Site("smelter_column", {
        "resource": "iron-ore", "count": count, "into": "line", "furnace": "stone-furnace",
        "ports": [{"item": "iron-ore", "end": [bx, by - 1], "trunk": True},
                  {"item": "coal", "end": [bx - 6, by - 1], "fuel": True, "per_minute": 1.4 * count}],
        "line": line_record("iron-plate", [(bx - 5, by + y) for y in range(rows)], "south",
                            (bx - 5, by + rows), 18.75 * count),
    }, (bx - 2.5, by + rows / 2),
        entities=[("stone-furnace", bx - 2.0, by + y + 1.0, "north")
                  for y in column_mod.furnace_rows(count, "line")[0]],
        poles=[(bx - 3, by + y) for y in (2, 7, 12, 17)])
    base = Base()
    base.add(field)
    base.add(column)
    field.params["trunk_to"] = column.id
    crew = Crew.__new__(Crew)
    crew.w, crew.base, crew.kn = world, base, SimpleNamespace(unlocked=set())
    crew.links, crew.site_lanes = [], {}
    crew.make = lambda kit: None
    crew.unlock_items = lambda items: None
    crew.fuel_item = lambda: "coal"
    crew.foreman = SimpleNamespace(note=lambda *_: None)
    crew.log = lambda *_: None
    crew._minute = lambda: 30.0
    crew.unfed_ports = lambda: []

    added, note = crew._grow_field(field, 2)

    assert 0 < added <= 2
    assert field.params["count"] == 4 + added
    assert column.params["count"] > count
    assert field.params["per_minute"] == 30 * field.params["count"]
    assert key in world.ore_fields
    assert "furnaces" in note


def test_outlook_dispatches_to_a_nearby_site_when_the_worked_patch_is_full():
    site = Site("electric_mine", {"resource": "iron-ore"}, (2, 3))
    world = SimpleNamespace(patches=[], pos=(0, 0), rate=lambda resource: 0.0)
    base = SimpleNamespace(centre=None, sites=[site])
    crew = SimpleNamespace(
        w=world, base=base, patch_full=lambda resource: True,
        grow_candidates=lambda resource, raw=False: [site] if not raw else [],
        grow_room=lambda candidate: 3,
    )

    report = outposts.outlook(crew)["iron-ore"]

    assert report["can_grow"] == [{"site": site.id, "kind": "row", "drills": 3}]
    assert report["fix"] == {"do": "grow", "site": site.id, "count": 3}
