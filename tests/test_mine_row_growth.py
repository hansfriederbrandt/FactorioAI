import math
from contextlib import contextmanager
from types import SimpleNamespace

from brain.crew import Crew
from brain.modules import Base, BuildError, ElectricMine, Site, line_record


class World:
    def __init__(self):
        self.resources = {"iron-ore": {(x, y) for x in range(0, 31) for y in range(18, 23)}}
        self.taken = set()
        self.keepout = set()
        self.ore_fields = {}
        self.placed = []
        self.recorder = None
        self.fail_name = None

    def free(self, tiles):
        return not set(tiles) & (self.taken | self.keepout)

    def free_belt(self, tile):
        return tile not in self.taken

    def place(self, name, x, y, direction="north", tiles=()):
        if name == self.fail_name:
            raise BuildError(f"refused {name}")
        tiles = set(tiles) or {(math.floor(x), math.floor(y))}
        assert not tiles & self.taken, (name, x, y)
        self.taken |= tiles
        item = (name, x, y, direction)
        self.placed.append(item)
        if self.recorder is not None:
            self.recorder.append(item)

    def fuel(self, *_):
        pass

    def doing(self, *_):
        pass

    @contextmanager
    def step(self, _):
        yield


def _row(world, lay="line", fuel=False):
    module = ElectricMine()
    params = {"resource": "iron-ore", "count": 3, "into": lay}
    if fuel:
        params.update(fuel="belt")
    site = Site("electric_mine", params,
                (14.0, 18.5))
    for i, cx in enumerate((10, 13, 16)):
        module._place_unit(world, site, cx, 20, lay, fuel, False, "iron-plate")
        if i % 2 == 0:
            pole = (cx + 2, 17)
            world.place("small-electric-pole", pole[0] + 0.5, pole[1] + 0.5, "north", {pole})
            site.poles.append(pole)
    if lay == "line":
        tiles = [(x, 15) for x in range(10, 17)]
        for tile in tiles:
            world.place("transport-belt", tile[0] + 0.5, tile[1] + 0.5, "east", {tile})
        site.params["line"] = line_record("iron-plate", tiles, "east", (17, 15), 56.25)
    if fuel:
        from brain.belts import strip_ends
        strip = [t for cx in (10, 13, 16) for t in module.unit(cx, 20, lay, True)["belt"]]
        world.keepout |= set(strip_ends(strip))
        site.params["ports"] = [{"item": "coal", "end": [8, 14], "approach": [7, 14], "fuel": True,
                                 "per_minute": 4.2, "fed": [0, 0]}]
    site.entities = list(world.placed)
    return module, site


def _crew(world, site):
    base = Base()
    base.add(site)
    crew = Crew.__new__(Crew)
    crew.w = world
    crew.base = base
    crew.make = lambda kit: None
    crew.unlock_items = lambda items: None
    crew.fuel_item = lambda: "coal"
    crew.unfed_ports = lambda: []
    crew.foreman = SimpleNamespace(note=lambda *_: None)
    crew.log = lambda *_: None
    return crew


def test_grow_goal_extends_a_mine_row_and_keeps_its_existing_line_tail():
    world = World()
    module, site = _row(world)
    crew = _crew(world, site)

    old_tail = site.params["line"]["tail"]
    result = crew.grow({"do": "grow", "site": site.id, "count": 2})

    assert result == f"grew electric_mine site {site.id} by 2 units to 5"
    assert site.params["count"] == 5
    assert site.params["line"]["tail"] == old_tail
    assert site.params["line"]["tiles"][0] == (4, 15)
    assert len([entity for entity in site.entities if entity[0] == "electric-mining-drill"]) == 5


def test_fuel_strip_grows_east_and_moves_its_guarded_dead_end():
    world = World()
    module, site = _row(world, lay="furnace", fuel=True)

    plan = module.grow_plan(world, site, 2)

    assert plan["side"] == 1 and plan["units"] == [19, 22]
    module.grow_place(world, site, plan)

    assert (18, 14) not in world.keepout
    assert (24, 14) in world.keepout
    assert site.params["ports"][0]["per_minute"] == 7.0
    assert len(site.chests) == 5


def test_a_refused_growth_leaves_the_existing_site_unchanged():
    world = World()
    _, site = _row(world)
    crew = _crew(world, site)
    before_entities = list(site.entities)
    world.fail_name = "stone-furnace"

    try:
        crew.grow({"do": "grow", "site": site.id, "count": 1})
    except BuildError as exc:
        assert "refused stone-furnace" in str(exc)
    else:
        raise AssertionError("expected a refused placement")

    assert site.params["count"] == 3
    assert site.entities == before_entities
    assert len(site.plate_furnaces) == 3


def test_growth_plan_refuses_a_mine_that_is_not_a_straight_row():
    world = World()
    module, site = _row(world)
    site.entities = [entity for entity in site.entities
                     if entity[0] != "electric-mining-drill" or math.floor(entity[1]) != 13]

    assert module.grow_plan(world, site, 2) is None


def test_grow_room_is_a_dry_look_and_new_mine_builds_try_growth_first():
    world = World()
    _, site = _row(world)
    crew = _crew(world, site)
    crew._minute = lambda: 5.0
    before = list(world.placed)

    assert crew.grow_room(site) > 0
    assert world.placed == before

    crew._slot_not_workshop = lambda goal: goal
    crew._grow_mine_instead = lambda goal: "grew the existing mine"
    assert crew.build({"do": "build", "module": "electric_mine", "resource": "iron-ore"}) == \
        "grew the existing mine"


def test_automatic_growth_builds_only_the_unfulfilled_remainder():
    crew = Crew.__new__(Crew)
    crew.log = lambda *_: None
    crew._grow_ore = lambda resource, raw, asked: (1, ["grew one drill"], [])
    built = []
    crew.build = lambda goal: built.append(goal) or f"built {goal['count']} more"

    result = crew._grow_mine_instead(
        {"module": "electric_mine", "resource": "iron-ore", "count": 6})

    assert result == "grew one drill; built 5 more"
    assert built == [{"module": "electric_mine", "resource": "iron-ore", "count": 5, "no_grow": True}]
