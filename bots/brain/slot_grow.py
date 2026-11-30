"""Extend an Atlas block's machine strips within their existing floorplan slot."""

from __future__ import annotations

import math
from dataclasses import dataclass, field

GROW_STEP = 1.5
WALK = 2
BOTTOM_ROWS = 2


@dataclass
class GrowPlan:
    design: object
    spec: object
    per_s: float
    added: list = field(default_factory=list)
    machines: dict = field(default_factory=dict)


@dataclass
class _Strip:
    stage: int
    x: int
    m: int
    ys: list
    machine: object
    inserters: list

    @property
    def y_last(self) -> int:
        return self.ys[-1] + self.m - 1

    def belt_cols(self) -> tuple[int, int, int]:
        return self.x - 3, self.x - 2, self.x + self.m + 1


def strips_of(design) -> list[_Strip]:
    groups: dict[tuple[int, int], list] = {}
    for entity in design.entities:
        if entity.kind == "machine":
            groups.setdefault((entity.stage, entity.x), []).append(entity)
    out = []
    for (stage, x), machines in sorted(groups.items(), key=lambda kv: kv[0][1]):
        machines.sort(key=lambda e: e.y)
        first, size = machines[0], machines[0].w
        inserters = [e for e in design.entities if e.kind == "inserter" and e.x in (x - 1, x + size)
                     and first.y <= e.y < first.y + size]
        out.append(_Strip(stage, x, size, [e.y for e in machines], first, inserters))
    return out


def _per_machine(design, strip: _Strip, stage, kit, lanes) -> float:
    from atlas.design.belts import items_at
    from atlas.design.block import _per_machine as per
    from atlas.plan.data import game
    recipe = game().recipe(stage.recipe)
    near, far = [], []
    for entity in strip.inserters:
        if entity.x != strip.x - 1:
            continue
        got = sorted(items_at(lanes, entity.pickup()) & set(recipe.items_in))
        (near if entity.reach == 1 else far).extend(got)
    return per(stage, near, far, kit)


def _scaled_spec(spec, factor: float):
    return spec.at(1.0 / factor)


def extend(design, spec, kit, slot_tiles=None, to_world=None, step: float = GROW_STEP, fits=None) -> GrowPlan | None:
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
    if any(value <= 0 for value in per.values()):
        return None
    rate = float(spec.per_s)
    room = min(_room(design, s) for s in final)
    per_final = sum(per[id(s)] for s in final) / len(final)
    count_final = min(len(s.ys) for s in final)
    tried = set()
    for add in range(room, 0, -1):
        target = min(rate * step, per_final * len(final) * (count_final + add))
        if target <= rate * 1.02 or round(target, 6) in tried:
            continue
        tried.add(round(target, 6))
        plan = _grown(design, spec, kit, strips, per, target / rate, slot_tiles, to_world, fits)
        if plan is not None:
            return plan
    return None


def _room(design, strip: _Strip) -> int:
    limit = design.d - WALK - BOTTOM_ROWS - 1
    return max(0, (limit - strip.y_last) // strip.m)


def _grown(design, spec, kit, strips, per, factor, slot_tiles, to_world, fits) -> GrowPlan | None:
    from atlas.design.drc import drc
    from atlas.design.model import Design, E, Port
    new_spec = _scaled_spec(spec, factor)
    if fits is not None and not fits(new_spec, factor):
        return None
    occupied = {tile for entity in design.entities for tile in entity.tiles}
    added: list = []
    machines: dict[str, int] = {}

    def put(entity) -> bool:
        if entity.tiles & occupied or any(not (0 <= x < design.w - WALK and 0 <= y < design.d - WALK)
                                          for x, y in entity.tiles):
            return False
        occupied.update(entity.tiles)
        added.append(entity)
        return True

    by_stage: dict[int, list] = {}
    for strip in strips:
        by_stage.setdefault(strip.stage, []).append(strip)
    for stage_i, group in by_stage.items():
        stage = new_spec.stages[stage_i]
        need = math.ceil(stage.per_s / (sum(per[id(s)] for s in group) / len(group)) / len(group) - 1e-9)
        for strip in group:
            add = need - len(strip.ys)
            if add <= 0:
                continue
            if add > _room(design, strip):
                return None
            new_last = strip.y_last + add * strip.m
            belts = {entity.tile: entity for entity in design.entities if entity.kind == "belt"}
            for col in strip.belt_cols():
                end = belts.get((col, strip.y_last))
                if end is None:
                    continue
                for y in range(strip.y_last + 1, new_last + 1):
                    have = belts.get((col, y))
                    if have is not None and have.dir == end.dir:
                        continue
                    if not put(E(end.name, col, y, 1, 1, end.dir, "belt", stage=end.stage)):
                        return None
            for k in range(1, add + 1):
                dy = strip.ys[-1] + k * strip.m - strip.machine.y
                machine = strip.machine
                if not put(E(machine.name, machine.x, machine.y + dy, machine.w, machine.h, machine.dir,
                             "machine", machine.recipe, stage=machine.stage)):
                    return None
                for inserter in strip.inserters:
                    if not put(E(inserter.name, inserter.x, inserter.y + dy, inserter.w, inserter.h, inserter.dir,
                                 "inserter", inserter.recipe, inserter.reach, inserter.stage)):
                        return None
                machines[machine.recipe] = machines.get(machine.recipe, 0) + 1
    if not machines:
        return None
    poles = _poles(design, added, occupied, kit, strips)
    if poles is None:
        return None
    added += poles
    grown = Design(design.block, design.w, design.d, list(design.entities) + added,
                   [Port(p.x, p.io, dict(p.lanes), {i: v * factor for i, v in p.rate.items()})
                    for p in design.ports],
                   {k: v * factor for k, v in design.makes.items()},
                   {k: v * factor for k, v in design.needs.items()},
                   {k: v + machines.get(k, 0) for k, v in design.machines.items()},
                   list(design.notes) + [f"grown in place: {', '.join(f'+{n} {r}' for r, n in machines.items())}"])
    if drc(grown, kit):
        return None
    if slot_tiles is not None and to_world is not None:
        if any(to_world(tile) not in slot_tiles for entity in added for tile in entity.tiles):
            return None
    return GrowPlan(grown, new_spec, float(new_spec.per_s), added, machines)


def _poles(design, added, occupied, kit, strips) -> list | None:
    from atlas.design.model import E
    from atlas.design.power import _bridge, _components
    from atlas.plan.data import game
    supply, wire = game().pole(kit.pole)
    reach = int(math.floor(supply))
    old = [entity.tile for entity in design.entities if entity.kind == "pole"]
    if not old:
        return None
    electric = [entity for entity in added if entity.kind in ("machine", "inserter")
                and entity.name not in ("stone-furnace", "steel-furnace")]

    def powered(entity, poles) -> bool:
        return any(abs(px - x) <= reach and abs(py - y) <= reach
                   for px, py in poles for x, y in entity.tiles)

    left = [entity for entity in electric if not powered(entity, old)]
    usable = {(x, y) for x in range(design.w - WALK) for y in range(design.d - WALK)}
    free = usable - occupied
    prefer = {(strip.x - 1, y) for strip in strips for y in range(design.d)} | \
             {(strip.x + strip.m, y) for strip in strips for y in range(design.d)}
    new: list = []
    while left:
        covers = {}
        for i, entity in enumerate(left):
            for x, y in entity.tiles:
                for dx in range(-reach, reach + 1):
                    for dy in range(-reach, reach + 1):
                        tile = (x + dx, y + dy)
                        if tile in free:
                            covers.setdefault(tile, set()).add(i)
        if not covers:
            return None
        best = max(covers, key=lambda tile: (len(covers[tile]), tile in prefer, -tile[1], -tile[0]))
        new.append(best)
        free.discard(best)
        left = [entity for i, entity in enumerate(left) if i not in covers[best]]
    while True:
        components = _components(old + new, wire)
        if len(components) <= 1:
            break
        main = next(component for component in components if set(component) & set(old))
        rest = [pole for component in components if component is not main for pole in component]
        hop = _bridge(main, rest, free, wire)
        if not hop:
            return None
        new += hop
        free -= set(hop)
    return [E(kit.pole, x, y, kind="pole") for x, y in new]


def to_json(plan: GrowPlan) -> dict:
    from atlas.design.memory import to_json as design_json
    return {"per_s": plan.per_s, "design": design_json(plan.design)}


def design_of(record: dict):
    from atlas.design.memory import from_json
    return from_json(record["design"])


def extends(old, new) -> bool:
    def key(entity):
        return (entity.name, entity.x, entity.y, entity.w, entity.h, entity.dir, entity.kind, entity.recipe)

    have = {key(entity) for entity in new.entities}
    if any(key(entity) not in have for entity in old.entities):
        return False
    return sorted((port.x, port.io) for port in old.ports) == sorted((port.x, port.io) for port in new.ports)
