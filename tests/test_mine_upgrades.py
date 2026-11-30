"""The opening's 1:1 drill-and-furnace mines are offered to the deciders as dense-field upgrades (run 20261130-103306:
they stood all game)."""

from types import SimpleNamespace

from brain import supply
from brain.modules import Base, Site


def _crew(ore_tiles):
    c = SimpleNamespace(base=Base(), w=SimpleNamespace(resources={"iron-ore": ore_tiles}),
                        kn=SimpleNamespace(unlocked={"underground-belt", "long-handed-inserter"}),
                        _minute=lambda: 100.0)
    return c


def test_a_small_row_on_plenty_of_ore_gets_an_upgrade_with_its_order():
    ore = {(x, y) for x in range(0, 30) for y in range(0, 20)}
    c = _crew(ore)
    row = c.base.add(Site("electric_mine", {"resource": "iron-ore", "count": 3, "into": "line"}, (10, 10),
                          entities=[("electric-mining-drill", 5.5 + 3 * k, 10.5, "north") for k in range(3)]
                          + [("stone-furnace", 6 + 3 * k, 8, "north") for k in range(3)]))
    ups = supply.mine_upgrades(c)
    assert ups and ups[0]["site"] == row.id and ups[0]["drills"] == 3
    assert ups[0]["field_drills_about"] >= supply.UPGRADE_GAIN * 3
    order = ups[0]["order"]
    assert order["do"] == "replace" and order["clear_first"] and order["with"]["module"] == "outpost"
    assert order["with"]["near_base"] and order["with"]["count"] == ups[0]["field_drills_about"]


def test_no_upgrade_on_thin_ground_or_before_fields_are_possible():
    c = _crew({(x, 10) for x in range(0, 12)})                           # a thin strip: a field holds no more
    c.base.add(Site("electric_mine", {"resource": "iron-ore", "count": 3}, (5, 10),
                    entities=[("electric-mining-drill", 5.5, 10.5, "north")]))
    assert supply.mine_upgrades(c) == []
    c = _crew({(x, y) for x in range(0, 30) for y in range(0, 20)})
    c.kn.unlocked = set()                                                 # no logistics yet: rows meanwhile
    c.base.add(Site("burner_mine", {"resource": "iron-ore", "count": 2}, (5, 5),
                    entities=[("burner-mining-drill", 5, 5, "north")]))
    assert supply.mine_upgrades(c) == []


def test_burner_pairs_come_first_among_the_mines_a_field_replaces():
    c = _crew(set())
    row = c.base.add(Site("electric_mine", {"resource": "iron-ore", "count": 2}, (0, 0)))
    burner = c.base.add(Site("burner_mine", {"resource": "iron-ore", "count": 4}, (5, 5)))
    big = c.base.add(Site("electric_mine", {"resource": "iron-ore", "count": 6}, (9, 9)))
    c.base.add(Site("electric_mine", {"resource": "iron-ore", "count": 8}, (12, 12)))   # bigger: the deciders' call
    assert [s.id for s in supply.small_mines(c, "iron-ore")] == [burner.id, row.id, big.id]
