"""Cutting trees never takes up our own buildings (run 20261130-150303: a stale tree record at (-87.6, 6.7) made
the tree pickup take the bus belt turning the iron line up to the gear factory; the game's pickup takes a building
at the point before any tree, and red and green science stopped for 100+ minutes)."""

from types import SimpleNamespace

from brain.world import FreeWorld


class _Obstacles(dict):
    def remove(self, pos):
        pass


def _world(acts):
    w = FreeWorld.__new__(FreeWorld)
    w.inventory, w.pos, w.log_lines = {}, (0.0, 0.0), []
    w.trees = {}
    w.obstacles = _Obstacles()
    w.entities = {}
    w.kn = SimpleNamespace(size=lambda name: (1, 1))
    w.doing, w.wait_hands, w.now_tick = (lambda *a: None), (lambda: None), (lambda: 0)
    w.near = lambda *a, **k: None
    w.log = w.log_lines.append
    w.placed = []
    w.place = lambda name, x, y, d="north", tiles=(): w.placed.append((name, x, y, d)) or {"x": x, "y": y}
    w.act = lambda a: acts.append(a) or acts.reply(a)
    return w


class _Acts(list):
    def __init__(self, replies):
        super().__init__()
        self.replies = replies

    def reply(self, a):
        return self.replies((a["x"], a["y"]))


def test_a_tree_remembered_under_one_of_our_buildings_is_skipped():
    acts = _Acts(lambda p: {"ok": True, "data": {"picked_up": {"wood": 4}, "cleared": "tree"}})
    w = _world(acts)
    w.entities[(-87.5, 6.5)] = {"name": "transport-belt", "x": -87.5, "y": 6.5, "direction": "north"}
    w.trees = {(-88, 6): (-87.5625, 6.6875), (-91, 14): (-90.75, 14.6875)}
    assert w.chop(4) == 4
    assert [(a["x"], a["y"]) for a in acts] == [(-90.75, 14.6875)]       # the belt's tile never picked at


def test_a_building_taken_by_a_tree_pickup_goes_straight_back():
    def reply(p):
        if p == (-87.5625, 6.6875):
            return {"ok": True, "data": {"picked_up": {"transport-belt": 1}}}     # no "cleared": a building
        return {"ok": True, "data": {"picked_up": {"wood": 4}, "cleared": "tree"}}
    acts = _Acts(reply)
    w = _world(acts)
    w.trees = {(-88, 6): (-87.5625, 6.6875), (-91, 14): (-90.75, 14.6875)}
    w._ours_at = lambda pos: None                                        # the record of it was missed
    w.entities[(-87.5, 6.5)] = {"name": "transport-belt", "x": -87.5, "y": 6.5, "direction": "north"}
    assert w.chop(4) == 4
    assert w.placed == [("transport-belt", -87.5, 6.5, "north")]
    assert any("put back" in line for line in w.log_lines)
