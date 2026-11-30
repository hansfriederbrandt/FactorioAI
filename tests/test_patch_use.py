"""Patches near the base are used up before a far trip (run 20261130-103306, minute 129): a row puts its furnaces,
inserters and chests on ore no drill reaches, and once the strips it left were too thin for another row the patch
was marked full and copper went to a patch 340 tiles out."""

from types import SimpleNamespace

from brain.crew import Crew
from brain.modules import BuildError, ElectricMine


def test_a_row_stands_on_the_patch_edge_with_its_furnaces_off_the_ore():
    em = ElectricMine()
    ore = {(x, y) for x in range(0, 30) for y in range(10, 30)}       # the base is above the patch (y < 10)
    w = SimpleNamespace(resources={"iron-ore": ore}, free=lambda tiles: True)
    units = em._rows(w, "iron-ore", 4, "furnace", (15, 20))           # nearest the base would be mid-patch
    assert len(units) == 4
    for cx, cy in units:
        assert not em.unit(cx, cy, "furnace")["rest"] & ore             # furnace, inserter, chest: off the ore
        assert sum(t in ore for t in em.unit(cx, cy, "furnace")["drill"]) >= 7


def _crew(build):
    c = Crew.__new__(Crew)
    c._patch_full = {}
    c.kn = SimpleNamespace(unlocked={"underground-belt", "long-handed-inserter"}, researched=set())
    c._minute = lambda: 100.0
    c.logs = []
    c.log = c.logs.append
    c._patch_sig = lambda r: ()
    c._build = build
    return c


def test_no_room_for_a_row_builds_a_dense_field_on_what_the_rows_left():
    asked = []

    def build(goal):
        asked.append(goal)
        if goal["module"] == "electric_mine":
            c._patch_full["copper-ore"] = (100.0, ())                  # what Crew._build marks on "no room"
            raise BuildError("no room for a row of electric drills on the copper-ore patches near the base")
        return "built outpost as site 30"

    c = _crew(build)
    out = c.build({"do": "build", "module": "electric_mine", "resource": "copper-ore", "count": 6,
                   "into": "furnace", "reflex": "rules: copper-plate short"})
    assert out == "built outpost as site 30"
    field = asked[-1]
    assert field["module"] == "outpost" and field["near_base"] and field["resource"] == "copper-ore"
    assert field["reflex"] == "rules: copper-plate short"
    assert "copper-ore" not in c._patch_full                           # a field fitted: the patch is not full


def test_when_the_field_fails_for_another_reason_the_patch_stays_full_as_the_row_said():
    def build(goal):
        if goal["module"] == "electric_mine":
            c._patch_full["copper-ore"] = (100.0, ())
            raise BuildError("no room for a row of electric drills on the copper-ore patches near the base")
        raise BuildError("no copper-ore outpost whose trunk can reach a smelting column")

    c = _crew(build)
    try:
        c.build({"do": "build", "module": "electric_mine", "resource": "copper-ore", "count": 6})
    except BuildError as exc:
        assert "dense field did not fit either" in str(exc)
    else:
        raise AssertionError("expected a BuildError")
    assert c._patch_full["copper-ore"] == (100.0, ())


def test_raw_ore_into_chests_and_other_errors_get_no_field():
    def build(goal):
        raise BuildError("no room for a row of electric drills on the iron-ore patches near the base")

    c = _crew(build)
    try:                                                               # raw ore: a chest row is compact already
        c.build({"do": "build", "module": "electric_mine", "resource": "iron-ore", "count": 4, "into": "chest"})
    except BuildError as exc:
        assert "dense field" not in str(exc)

    def power(goal):
        raise BuildError("electric drills need power: build steam_power first")

    c = _crew(power)
    try:
        c.build({"do": "build", "module": "electric_mine", "resource": "iron-ore", "count": 4})
    except BuildError as exc:
        assert "dense field" not in str(exc)
