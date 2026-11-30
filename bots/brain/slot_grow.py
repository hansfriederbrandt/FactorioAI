"""A zone slot's block grown in place: more machines of the same recipes inside its own slot, continuing the
strips of its Atlas design (bots/atlas/design/block.py), so they take from the same internal belts and the same
bus taps and put their output on the same out belt.

    plan = extend(block.wd.design, block.spec, kit, slot_tiles=..., to_world=...)   # GrowPlan or None
    plan.design, plan.spec, plan.added, plan.per_s

Why: run 20261130-103306. A built slot block that ran flat out could only grow by a planned copy in a spare slot
(never for science: the slot's labs take each pack from ONE bus line, design_bus keeps one line per spine half)
or by faster machines, which need research the bot often did not have. Green science stood at 3 assemblers in a
26 x 34 slot whose strips filled 15 of its 34 rows; nothing ever added a machine to it.

The strip designer lays every stage out as a column of machines running away from the corridor:

    far belt | near belt | inserters | machines (3 or 2 wide) | inserters | out belt

Its belts enter at the top (the corridor side): the input belts run south, the out belt runs north back to the
port. So the bottom end of every strip is open: one more machine there, its inserters copied from the strip's
first machine, the strip's belts made a machine longer, takes from and gives to exactly the belts the strip
already has. No port moves, no bus tap is added, no built entity is touched. Machines are only added where the
stage needs them for the new rate (green: the pack strip; the one inserter and one belt assembler inline have
room to spare).

Rated honestly: the new rate is what the final stage's machines make (the designer's own per-machine rate: game
speed, capped by what the inserters carry), the upstream stages get the machines that rate needs, every port's
rate is scaled with it, and the extended design must pass Atlas's DRC (which re-checks every claim from the
machines, inserters and lanes: atlas/design/drc.py throughput). What does not pass is not built.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

GROW_STEP = 1.5           # one growth aims at this much more than the block makes now (at least one machine more)
TOP = 6                   # atlas design.block.TOP: the strips' first machine row
WALK = 2                  # atlas design.block.WALK: walkway rows kept free at the slot's far side
BOTTOM_ROWS = 2           # the designer keeps two rows below the strips for its bottom header (block._rows)


@dataclass
class GrowPlan:
    design: object                     # atlas Design: the old one plus the added entities
    spec: object                       # atlas BlockSpec at the new rate
    per_s: float                       # what the grown block makes a second
    added: list = field(default_factory=list)       # atlas E: the entities to build
    machines: dict = field(default_factory=dict)    # recipe -> machines added


@dataclass
class _Strip:
    stage: int
    x: int                             # the machines' left column
    m: int                             # machine size
    ys: list                           # machine top rows, in order
    machine: object                    # atlas E of its first machine (name, recipe)
    inserters: list                    # atlas E beside its first machine (copied for each new machine)

    @property
    def y_last(self) -> int:
        return self.ys[-1] + self.m - 1

    def belt_cols(self) -> tuple[int, int, int]:
        return (self.x - 3, self.x - 2, self.x + self.m + 1)    # far, near, out (design.block.Strip.cols)


def strips_of(design) -> list[_Strip]:
    """The design's strips: its machines grouped by stage and column, each with the inserters of its first
    machine (near on the inserter column, a long-handed one below it, the out inserter on the other side)."""
    groups: dict[tuple[int, int], list] = {}
    for e in design.entities:
        if e.kind == "machine":
            groups.setdefault((e.stage, e.x), []).append(e)
    out = []
    for (stage, x), ms in sorted(groups.items(), key=lambda kv: kv[0][1]):
        ms.sort(key=lambda e: e.y)
        first, m = ms[0], ms[0].w
        ins = [e for e in design.entities if e.kind == "inserter" and e.x in (x - 1, x + m)
               and first.y <= e.y < first.y + m]
        out.append(_Strip(stage, x, m, [e.y for e in ms], first, ins))
    return out


def _per_machine(design, strip: _Strip, stage, kit, lanes) -> float:
    """Products a second one machine of this strip makes (atlas design.block._per_machine with the items its
    near and far inserters really pick up)."""
    from atlas.design.belts import items_at
    from atlas.design.block import _per_machine as per
    from atlas.plan.data import game
    r = game().recipe(stage.recipe)
    near, far = [], []
    for e in strip.inserters:
        if e.x != strip.x - 1:
            continue
        got = sorted(items_at(lanes, e.pickup()) & set(r.items_in))
        (near if e.reach == 1 else far).extend(got)
    return per(stage, near, far, kit)


def _scaled_spec(spec, f: float):
    return spec.at(1.0 / f)            # BlockSpec.at(k) is 1/k of the rate: 1/f of it is f times


def extend(design, spec, kit, slot_tiles=None, to_world=None, step: float = GROW_STEP,
           fits=None) -> GrowPlan | None:
    """The design grown in place to at most `step` times its rate: the largest rate whose added machines fit
    below the strips and whose design passes the DRC. None: no room, a labs or fluid block, nothing better.
    `slot_tiles`/`to_world`: every added entity must stand on the slot's own tiles (the ledger check of
    atlas sim.blocks.place). `fits(new_spec, factor)`: the caller's veto (the bus lines' capacity)."""
    if design is None or spec is None or getattr(spec, "kind", "") != "make" or not spec.stages:
        return None
    from atlas.design.belts import simulate
    from atlas.plan.data import game
    gd = game()
    strips = strips_of(design)
    if not strips:
        return None
    lanes = simulate(design, gd.ug_reach(kit.underground))
    final_i = len(spec.stages) - 1
    final = [s for s in strips if s.stage == final_i]
    if not final:
        return None
    per = {id(s): _per_machine(design, s, spec.stages[s.stage], kit, lanes) for s in strips}
    if any(v <= 0 for v in per.values()):
        return None
    r0 = float(spec.per_s)
    room = min(_room(design, s) for s in final)
    p_f = sum(per[id(s)] for s in final) / len(final)
    n_f = min(len(s.ys) for s in final)
    tried = set()
    for a in range(room, 0, -1):
        rate = min(r0 * step, p_f * len(final) * (n_f + a))
        if rate <= r0 * 1.02 or round(rate, 6) in tried:
            continue
        tried.add(round(rate, 6))
        plan = _grown(design, spec, kit, strips, per, rate / r0, slot_tiles, to_world, fits)
        if plan is not None:
            return plan
    return None


def _room(design, s: _Strip) -> int:
    """Machines that fit below the strip's last one before the bottom header rows (block._rows)."""
    limit = design.d - WALK - BOTTOM_ROWS - 1               # the last row a machine may use
    return max(0, (limit - s.y_last) // s.m)


def _grown(design, spec, kit, strips, per, f, slot_tiles, to_world, fits) -> GrowPlan | None:
    from atlas.design.drc import drc
    from atlas.design.model import Design, E, Port
    new_spec = _scaled_spec(spec, f)
    if fits is not None and not fits(new_spec, f):
        return None
    occupied = {t for e in design.entities for t in e.tiles}
    added: list = []
    machines: dict[str, int] = {}

    def put(e) -> bool:
        if e.tiles & occupied or any(not (0 <= x < design.w - WALK and 0 <= y < design.d - WALK)
                                     for x, y in e.tiles):
            return False
        occupied.update(e.tiles)
        added.append(e)
        return True

    by_stage: dict[int, list] = {}
    for s in strips:
        by_stage.setdefault(s.stage, []).append(s)
    for si, group in by_stage.items():
        st = new_spec.stages[si]
        need = math.ceil(st.per_s / (sum(per[id(s)] for s in group) / len(group)) / len(group) - 1e-9)
        for s in group:
            add = need - len(s.ys)
            if add <= 0:
                continue
            if add > _room(design, s):
                return None
            new_last = s.y_last + add * s.m
            # the strip's belts a machine row longer each, the same way and type as their last tile
            by_tile = {e.tile: e for e in design.entities if e.kind == "belt"}
            for col in s.belt_cols():
                end = by_tile.get((col, s.y_last))
                if end is None:
                    continue
                for y in range(s.y_last + 1, new_last + 1):
                    have = by_tile.get((col, y))
                    if have is not None and have.dir == end.dir:
                        continue                      # a belt from the bottom header already runs here
                    if not put(E(end.name, col, y, 1, 1, end.dir, "belt", stage=end.stage)):
                        return None
            for k in range(1, add + 1):
                dy = s.ys[-1] + k * s.m - s.machine.y
                mc = s.machine
                if not put(E(mc.name, mc.x, mc.y + dy, mc.w, mc.h, mc.dir, "machine", mc.recipe, stage=mc.stage)):
                    return None
                for i in s.inserters:
                    if not put(E(i.name, i.x, i.y + dy, i.w, i.h, i.dir, "inserter", i.recipe, i.reach, i.stage)):
                        return None
                machines[mc.recipe] = machines.get(mc.recipe, 0) + 1
    if not machines:
        return None
    poles = _poles(design, added, occupied, kit, strips)
    if poles is None:
        return None
    added += poles
    d2 = Design(design.block, design.w, design.d, list(design.entities) + added,
                [Port(p.x, p.io, dict(p.lanes), {i: v * f for i, v in p.rate.items()}) for p in design.ports],
                {k: v * f for k, v in design.makes.items()}, {k: v * f for k, v in design.needs.items()},
                {k: v + machines.get(k, 0) for k, v in design.machines.items()},
                list(design.notes) + [f"grown in place: {', '.join(f'+{n} {r}' for r, n in machines.items())}"])
    if drc(d2, kit):
        return None
    if slot_tiles is not None and to_world is not None:
        if any(to_world(t) not in slot_tiles for e in added for t in e.tiles):
            return None
    return GrowPlan(d2, new_spec, float(new_spec.per_s), added, machines)


def _poles(design, added, occupied, kit, strips) -> list | None:
    """Poles for the added machines and inserters the old poles do not reach: a greedy cover on free tiles (the
    inserter columns first, as the designer does), each joined to the block's pole network. None: no way."""
    from atlas.design.model import E
    from atlas.design.power import _bridge, _components
    from atlas.plan.data import game
    supply, wire = game().pole(kit.pole)
    r = int(math.floor(supply))
    old = [e.tile for e in design.entities if e.kind == "pole"]
    if not old:
        return None
    electric = [e for e in added if e.kind in ("machine", "inserter") and e.name not in ("stone-furnace",
                                                                                          "steel-furnace")]

    def powered(e, poles) -> bool:
        return any(abs(px - x) <= r and abs(py - y) <= r for px, py in poles for x, y in e.tiles)

    left = [e for e in electric if not powered(e, old)]
    usable = {(x, y) for x in range(design.w - WALK) for y in range(design.d - WALK)}
    free = usable - occupied
    prefer = {(s.x - 1, y) for s in strips for y in range(design.d)} | \
             {(s.x + s.m, y) for s in strips for y in range(design.d)}
    new: list = []
    while left:
        covers = {}
        for i, e in enumerate(left):
            for (x, y) in e.tiles:
                for dx in range(-r, r + 1):
                    for dy in range(-r, r + 1):
                        p = (x + dx, y + dy)
                        if p in free:
                            covers.setdefault(p, set()).add(i)
        if not covers:
            return None
        best = max(covers, key=lambda p: (len(covers[p]), p in prefer, -p[1], -p[0]))
        new.append(best)
        free.discard(best)
        left = [e for i, e in enumerate(left) if i not in covers[best]]
    while True:
        comps = _components(old + new, wire)
        if len(comps) <= 1:
            break
        main = next(c for c in comps if set(c) & set(old))
        rest = [p for c in comps if c is not main for p in c]
        hop = _bridge(main, rest, free, wire)
        if not hop:
            return None
        new += hop
        free -= set(hop)
    return [E(kit.pole, p[0], p[1], kind="pole") for p in new]


def to_json(plan: GrowPlan) -> dict:
    """What the zones keep of a growth (pickled with the crew): the grown design and its rate."""
    from atlas.design.memory import to_json as design_json
    return {"per_s": plan.per_s, "design": design_json(plan.design)}


def design_of(rec: dict):
    from atlas.design.memory import from_json
    return from_json(rec["design"])


def extends(old, new) -> bool:
    """Is `new` the `old` design with entities added (and its ports where they were)? Only then may a grown
    design stand in for the old one: a block that was designed again (another era's plan) is not the one grown."""
    def key(e):
        return (e.name, e.x, e.y, e.w, e.h, e.dir, e.kind, e.recipe)
    have = {key(e) for e in new.entities}
    if any(key(e) not in have for e in old.entities):
        return False
    return sorted((p.x, p.io) for p in old.ports) == sorted((p.x, p.io) for p in new.ports)
