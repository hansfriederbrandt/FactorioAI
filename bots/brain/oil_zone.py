"""The oil block in the floorplan: the refinery and chemical plants in the zones' oil slots, the pumpjack field on the
crude wells the oil corridor serves, crude, petroleum and water pipes, the offshore pump, and belts that put plastic
and sulfur onto the bus at the oil corridor's spine terminals (coal comes off the bus there for the plastic).

    zone = design_oil(z, kit)                 # an atlas OilZone, None when the floorplan has none or it is not clean
    route_ok(crew)                            # plastic and sulfur go to {"do": "build", "module": "oil_zone"}
    MODULES["oil_zone"].build(w, base, {})    # what the crew places (a Site of kind "oil_zone")

Why: the brain's oil workshops (workshop.py) stand on separate floors near the pumpjacks; in every stalled run
their crude found no pipe route ("floor is too crowded"), and their products reached the bus head only by long
trunks, so blue science was never automated. The floorplan already reserves the oil corridor and its slots
(Zones.plan_oil); this builds there, as Atlas's own oil zone (atlas layout.oilzone.build_oil) does in its sim, but
sized to the brain's own rates: the oil blocks of zones.era_blocks(FINAL_ERA), and as many pumpjacks as the wells'
real yields need (SUPPLY x the crude the refinery takes). Atlas is used as a library: nothing in it is changed.

Pumpjacks the pumpjack module put on the field's wells stay where they stand when a workshop draws crude from them
(their wells are left out of the zone's field); one that only stands for the oil-processing trigger is taken up and
put back facing the zone's field pipes, if the zone needs its well.
"""

from __future__ import annotations

import math
from dataclasses import replace

from .modules import Module, Site
from .world import BuildError

Tile = tuple[int, int]
OIL_ITEMS = ("plastic-bar", "sulfur")      # what the zone puts on the bus
SUPPLY = 1.2               # pumpjacks pump at least this share of what the refinery takes
ASK_GAP_MIN = 30.0         # after_build proposes the oil zone again at most this often
UNLOCK = ("oil-refinery", "basic-oil-processing")    # oil processing researched: the zone may be proposed
NAME = "oil_zone"


# ==================================================================== what the zone is sized to
def oil_specs(kit) -> list:
    """FINAL_ERA's oil blocks (atlas BlockSpecs, kind "oil"): the refinery first, then the chemical plants."""
    from . import zones
    _, specs = zones.era_blocks(zones.FINAL_ERA, kit)
    return sorted((s for s in specs if s.kind == "oil"), key=lambda s: (s.product != "petroleum-gas", s.id))


def crude_need(specs) -> float:
    """Crude a second the refinery block takes."""
    return sum(float((s.bus_in or {}).get("crude-oil", 0.0)) for s in specs)


def coal_need(specs) -> float:
    return sum(float((s.bus_in or {}).get("coal", 0.0)) for s in specs)


def corridor_ids(fp) -> list[str]:
    """The oil corridors that meet the spine (spurs join the oil corridor, not the spine)."""
    return sorted(cid for cid, c in fp.corridors.items() if c.kind == "oil" and c.joins == "spine")


def has_room(z) -> bool:
    """Is there an oil corridor with oil slots in the floorplan?"""
    from . import zones
    return bool(zones.ENABLED and z is not None and getattr(z, "reserved", False) and "oil" in z.corridors
                and any(s.zone == "oil" for s in z.slots))


def terminals(z, fp, ports=()) -> list:
    """The oil corridor's spine terminals (plastic and sulfur in, coal out): the ones stored once a plan or the
    zone used them (they never move), else atlas corridor_terminals four tiles from these block ports."""
    from atlas.layout.bus import Terminal
    stored = z.__dict__.get("oil_terms")
    if stored:
        return [Terminal(i, io, (int(t[0]), int(t[1])), owner="corridor:oil") for i, io, t in stored]
    from atlas.sim.base import corridor_terminals
    only = corridor_ids(fp)
    if not only:
        return []
    return corridor_terminals(fp, [tuple(p) for p in ports], only=only)


def keep_terminals(z, terms) -> None:
    """Fix the terminals for good (a plan opened with them, or the zone built on them)."""
    if terms and not z.__dict__.get("oil_terms"):
        z.oil_terms = [(t.item, t.io, (int(t.tile[0]), int(t.tile[1]))) for t in terms]
        # plans not opened yet are worked out again on these (one may have picked others from its own ports)
        z._seg = {k: v for k, v in (z._seg or {}).items() if k[0] in (z.opened or {})}


def plan_ports(z) -> list:
    """The spine port tiles of the live plan's blocks (terminals keep four tiles from them)."""
    n = z.current if hasattr(z, "current") else None
    if not n:
        return []
    try:
        seg = z.segment(n)
    except Exception:  # noqa: BLE001 - no plan at hand: no ports to keep from
        return []
    return [tuple(p["tile"]) for b in seg.blocks if b.ok for p in b.ports]


# ==================================================================== pumpjacks already standing
def standing_jacks(w, base) -> dict[Tile, tuple]:
    """Well tile -> (site or None, name, x, y, direction) of every pumpjack of ours."""
    out: dict[Tile, tuple] = {}
    for s in (getattr(base, "sites", None) or []):
        for e in s.entities or []:
            if e and e[0] == "pumpjack":
                out[(math.floor(e[1]), math.floor(e[2]))] = (s, *e[:4])
    for (x, y), e in (getattr(w, "entities", None) or {}).items():
        if e.get("name") == "pumpjack":
            out.setdefault((math.floor(x), math.floor(y)), (None, "pumpjack", x, y, e.get("direction") or "north"))
    return out


def _joined() -> set:
    """Pumpjack positions a workshop floor draws crude from."""
    try:
        from .modules import MODULES
        floors = getattr(MODULES.get("workshop"), "floors", None) or []
        return {(math.floor(x), math.floor(y)) for d in floors for x, y in getattr(d, "pumpjacks_joined", ())}
    except Exception:  # noqa: BLE001
        return set()


def freeable(jack: tuple, joined: set) -> bool:
    """May the zone take this pumpjack up and put it back on its field pipes? Only one the pumpjack module built
    (the oil-processing trigger) that no workshop floor draws crude from."""
    site = jack[0]
    return site is not None and site.kind == "pumpjack" and (math.floor(jack[2]), math.floor(jack[3])) not in joined


# ==================================================================== the design
def _own(led, tiles, cid: str, kind: str = "corridor", role: str = "ours") -> None:
    """Claim the free tiles among these (owned ones keep their owner)."""
    from atlas.layout.ledger import Claim
    claim = led._claims.get(cid) or Claim(kind, cid, role)
    led._claims[cid] = claim
    mine = led._tiles.setdefault(cid, set())
    for t in tiles:
        if t not in led._owner:
            led._owner[t] = claim
            mine.add(t)


def _floor(z, fp0, world, base, jacks: dict, joined: set):
    """A floorplan for the oil zone's design: the zones' corridors and slots on a copy of the ledger, ore (with its
    margin), our buildings, the head's trunk ends and the builders' rooms claimed, the crude field the oil corridor
    serves rebuilt (wells taken by a pumpjack that must stay are left out). (fp, field id, freeable wells)."""
    from atlas.layout.floorplan import FIELD_MARGIN, Field, Floorplan, crude_fields
    from atlas.layout.ledger import rect
    from atlas.world.scan import CRUDE
    from . import zones
    led = zones._copy_ledger(fp0.ledger)
    scan = fp0.scan
    ours = set(zones.site_tiles(world, base)) if world is not None else set()
    free_jacks = {wt: j for wt, j in jacks.items() if freeable(j, joined)}
    lift: set = set()                                 # a freeable pumpjack's own 3x3: the zone may stand there
    for wt in free_jacks:
        lift |= rect(wt[0] - 1, wt[1] - 1, 3, 3)
    ours -= lift
    corridors = dict(fp0.corridors)
    for cid, c in list(corridors.items()):           # an organic belt across the oil corridor stays where it is
        if c.kind == "oil" and c.tiles & ours:
            corridors[cid] = replace(c, tiles=set(c.tiles) - ours)
    ore: dict[str, set] = {}
    for t, name in scan.ore.items():
        if name != CRUDE:
            ore.setdefault(name, set()).add(t)
    for name, tiles in sorted(ore.items()):
        _own(led, zones._dilate(tiles, FIELD_MARGIN), f"ore-{name}", "field", name)
    _own(led, ours, "ours")
    _own(led, z._head_keep() | z._rooms(), "kept")
    cor = corridors["oil"]
    p0 = cor.path[0][0] if cor.path else next(iter(cor.tiles))
    line = corridors.get("oil-line")
    if line is not None and line.path:
        # the oil stub reserved with the floorplan (zones.OIL_STUB) and its crude line from the field: one oil
        # corridor for the design (the field's handoff on the line's field end, poles along the line too)
        cor = replace(cor, tiles=set(cor.tiles) | set(line.tiles), path=list(cor.path) + list(line.path))
        corridors["oil"] = cor
        p0 = line.path[0][0]
    c0 = (p0[0] + cor.width / 2, p0[1] + cor.width / 2)
    groups = crude_fields(scan)
    if not groups:
        return None, None, {}
    g = min(groups, key=lambda g: min(math.dist(w, c0) for w in g))
    stay = {wt for wt in jacks if wt not in free_jacks}
    wells = [wt for wt in g if wt not in stay]
    tiles: set = set()
    for wx, wy in wells:
        tiles |= {t for t in rect(wx - 2, wy - 2, 5, 5) if (led.free(t) or t in lift) and t not in ours}
    fid = cor.serves or "field-crude-0"
    for t in tiles:
        led._owner.pop(t, None)
    _own(led, tiles, fid, "field", CRUDE)
    fp = Floorplan(scan, led, fp0.anchor, fp0.heading, corridors, list(fp0.slots), dict(fp0.fields))
    fp.fields[fid] = Field(fid, CRUDE, None, tiles, wells=list(wells))
    return fp, fid, {wt: j for wt, j in free_jacks.items() if wt in set(wells)}


def _trim_field(fd, need: float, freeable_wells: set) -> list[Tile]:
    """Keep the pumpjacks that pump SUPPLY x need (free wells first, then nearest the handoff); the others come out
    of the design (their pipes stay: crude-only stubs, harmless). Returns the kept wells."""
    from atlas.design.oilfield import CRUDE_PER_AMOUNT
    h = fd.handoff[0]
    order = sorted(fd.wells, key=lambda w: (w in freeable_wells, math.dist(w, h)))
    keep, got = [], 0.0
    for wt in order:
        if got >= SUPPLY * need:
            break
        keep.append(wt)
        got += fd.wells[wt] * CRUDE_PER_AMOUNT
    drop = set(fd.wells) - set(keep)
    if drop:
        fd.entities = [e for e in fd.entities
                       if not (e.name == "pumpjack" and (e.x + 1, e.y + 1) in drop)]
        fd.wells = {wt: a for wt, a in fd.wells.items() if wt in keep}
    fd.crude_per_s = sum(a * CRUDE_PER_AMOUNT for a in fd.wells.values())
    return keep


def _build(fp, fid, specs, terms, kit, freeable_wells: set, order: list | None = None):
    """atlas build_oil with these specs (not blue_plan's) and a field trimmed to the crude they take. order: the oil
    slot ids the specs take, in spec order (the refinery first); None: nearest the crude first."""
    from atlas.design.fluid import design_fluid
    from atlas.design.model import Design, WorldDesign
    from atlas.design.oilfield import design_field
    from atlas.layout.ledger import Claim
    from atlas.layout.oilzone import OilZone, _connect, _nbrs
    from atlas.sim.blocks import ports_ok
    zone = OilZone()
    slots = sorted(fp.zone("oil"), key=lambda s: s.order)
    line = fp.corridors.get("oil-line")
    if line is not None and line.path:
        # the oil stub (zones.OIL_STUB): crude comes in where the crude line joins it, so the refinery takes the
        # slot nearest that join and its petroleum runs on to the chemical plants without crossing the crude pipe
        # (map 1746408445: the line joined the stub's far end, the crude pipe ran past the sulfur slot to a refinery
        # at the spine end, and no petroleum pipe reached the sulfur plants)
        j = line.path[-1][0]
        slots.sort(key=lambda s: (math.dist((s.rect[0] + s.rect[2] / 2, s.rect[1] + s.rect[3] / 2), j), s.order))
    if order:
        by_id = {s.id: s for s in slots}
        slots = [by_id[i] for i in order if i in by_id] + [s for s in slots if s.id not in order]
    if len(slots) < len(specs):
        zone.problems.append(f"the oil zone has {len(slots)} slots for {len(specs)} fluid blocks")
    zone.field = design_field(fp, fid, kit)
    if zone.field is None or zone.field.handoff is None:
        zone.problems.append("no pumpjack field joined to the oil corridor"
                             + (f" ({zone.field.problems[0]})" if zone.field is not None and zone.field.problems else ""))
        return zone
    need = crude_need(specs)
    zone.__dict__["kept_wells"] = _trim_field(zone.field, need, freeable_wells)
    if not zone.field.wells:
        zone.problems.append("no pumpjack on the field")
        return zone
    keep = {zone.field.handoff[1]}
    for e in zone.field.entities:
        if e.kind in ("pipe", "ptg"):
            keep |= e.tiles
    keep |= {n for t in keep for n in _nbrs(t)}
    for spec, slot in zip(specs, slots):
        x0, y0, rw, rh = slot.rect
        w, d = (rw, rh) if slot.side[1] != 0 else (rh, rw)
        probe = WorldDesign(Design("probe", w, d), slot.rect, slot.side)
        ok = {x for x in ports_ok(fp, slot, w, d) if probe.tile((x, -1)) not in keep}
        des = design_fluid(spec, kit, w, d, ok)
        if des is None:
            zone.problems.append(f"{spec.id}: no fluid design for {slot.id} at {spec.per_s * 60:.0f}/min")
            continue
        zone.blocks.append((spec, slot, des.to_world(slot.rect, slot.side)))
    if zone.problems:
        return zone
    for t in zone.field.extra_tiles:
        if fp.ledger.free(t):
            fp.ledger.claim({t}, Claim("corridor", "oil-field-extra", "oil"))
    _connect(fp, zone, list(terms), kit)
    return zone


ORDER_TRIES = 6            # ways of putting the oil blocks into the oil slots tried before the design is given up


def _slot_orders(fp0, k: int) -> list:
    """The first try (None: the refinery nearest the crude), then the other ways of giving the oil slots to the
    k oil blocks. Map 2723137312: the first way laid a water pipe beside a petroleum pipe (one network, two
    fluids); another way was clean."""
    import itertools
    ids = [s.id for s in sorted(fp0.zone("oil"), key=lambda s: s.order)]
    out: list = [None]
    if len(ids) >= k:
        for p in itertools.permutations(ids, k):
            out.append(list(p))
            if len(out) >= ORDER_TRIES:
                break
    return out


def design_oil(z, kit=None, world=None, base=None, terms=None, fresh: bool = False):
    """The oil zone for the zones' oil corridor and slots (an atlas OilZone), sized to FINAL_ERA's oil blocks, or
    None when there is none or it is not clean (zone.problems or zone.check(); why in z.oil_why). Cached on the
    zones (transient) for this floorplan, these terminals and the pumpjacks standing; `fresh` designs again on
    the world as it is now (the build)."""
    from . import zones
    if not has_room(z):
        return None
    world = world if world is not None else z.__dict__.get("_world")
    if kit is None:
        kit = zones.kit_for(world)
    fp0 = z.floorplan(world)
    if "oil" not in fp0.corridors or "spine" not in fp0.corridors:
        return None
    if terms is None:
        terms = terminals(z, fp0, plan_ports(z))
    jacks = standing_jacks(world, base)
    joined = _joined()
    key = (id(fp0), kit, tuple((t.item, t.io, tuple(t.tile)) for t in terms),
           tuple(sorted((wt, freeable(j, joined)) for wt, j in jacks.items())))
    cache = z.__dict__.setdefault("_oil", {})
    hit = cache.get(key)
    if not fresh and hit is not None and hit[0] is fp0:
        return hit[1]
    zone, why = None, ""
    try:
        specs = oil_specs(kit)
        if not specs:
            why = "the final era plans no oil blocks with this kit"
        else:
            for order in _slot_orders(fp0, len(specs)):
                fp, fid, free_w = _floor(z, fp0, world, base, jacks, joined)
                if fp is None:
                    why = "no crude field known for the oil corridor"
                    break
                got = _build(fp, fid, specs, terms, kit, set(free_w), order=order)
                errs = list(got.problems) or got.check()
                if errs:
                    why = why or errs[0]
                    continue
                zone = got
                zone.__dict__.update(terms=list(terms), specs=specs, need=crude_need(specs),
                                     lift={wt: free_w[wt] for wt in zone.__dict__.get("kept_wells", ())
                                           if wt in free_w})
                why = ""
                break
    except Exception as exc:  # noqa: BLE001 - a design that breaks is no design: the workshop stays
        why = f"{type(exc).__name__}: {str(exc)[:160]}"
    z.oil_why = why
    if len(cache) > 4:
        cache.clear()
    cache[key] = (fp0, zone)
    return zone


# ==================================================================== goal routing
def uses_bus(z, n=None) -> bool:
    """Does plan n (the live one when None) take plastic and sulfur from the oil corridor's terminals? An opened plan
    keeps what it opened with: its oil terminals, or its head's plastic and sulfur lines (an older plan); one that
    takes neither (era 1) leaves it to the next plan; one not opened yet would, if the zone is clean."""
    if n is None:
        n = getattr(z, "current", None)
    opened = z.opened or {}
    while n and n in opened:
        if opened[n].get("oil_terms"):
            return True
        try:
            head = {t.item for t in z.segment(n).head}
        except Exception:  # noqa: BLE001 - no plan at hand: as the stored record says
            head = set()
        if head & set(OIL_ITEMS):
            return False
        n += 1
    return True


def route_ok(crew, n=None) -> bool:
    """Plastic and sulfur go to the oil zone: there is an oil corridor with slots, the plan takes them from its
    terminals, and the zone's design is clean."""
    z = getattr(crew, "zones", None)
    if not has_room(z) or not uses_bus(z, n):
        return False
    try:
        return design_oil(z, None, crew.w, getattr(crew, "base", None)) is not None
    except Exception:  # noqa: BLE001
        return False


def goal(why: str) -> dict:
    return {"do": "build", "module": NAME, "reflex": why}


def oil_check(crew, z, now: float) -> str:
    """After a build: once oil processing is researched and the oil corridor stands, the oil zone is proposed
    (once ASK_GAP_MIN), unless one stands."""
    if not has_room(z) or any(s.kind == NAME for s in crew.base.sites):
        return ""
    unlocked = set(getattr(getattr(crew, "kn", None), "unlocked", None) or ())
    if not set(UNLOCK) <= unlocked:
        return ""
    if now - z.__dict__.get("oil_asked", -1e9) < ASK_GAP_MIN:
        return ""
    from .build_order import allows
    if not allows(z, crew, item="plastic-bar"):
        return ""                                   # the build order puts the oil block up in its turn
    if not route_ok(crew):
        return ""
    from .zones import _propose
    if _propose(crew, goal("zones: oil processing is in and the floorplan's oil corridor stands: the oil block "
                           "goes into its slots")):
        z.oil_asked = now
        return "zones: the oil block queued for the oil slots"
    return ""


# ==================================================================== the module
def _steps(zone):
    """(pump steps, the rest in walking order: the blocks, the field, then the pipes, belts and poles)."""
    from atlas.build.compile import from_entities, from_world, walking_order
    pump = [s for s in from_entities([e for e in zone.entities if e.kind == "pump"], "oil")]
    rest = []
    for _, _, wd in zone.blocks:
        rest += walking_order(from_world(wd, "oil"))
    rest += walking_order(from_entities(zone.field.entities, "oil"))
    rest += walking_order(from_entities([e for e in zone.entities if e.kind != "pump"], "oil"))
    return pump, rest


class OilZoneModule(Module):
    name = NAME
    describe = ("the oil block in the floorplan's oil slots: a refinery and chemical plants (plastic, sulfur) "
                "sized for the last era planned, pumpjacks on the oil corridor's crude field, the crude, "
                "petroleum and water pipes and an offshore pump; plastic and sulfur go onto the bus at the oil "
                "corridor's terminals, coal comes off it there. Needs oil processing researched and the zones' "
                "oil corridor. args: {}")

    def _design(self, w, base, fresh: bool = False):
        z = getattr(w, "zones", None)
        if not has_room(z):
            raise BuildError("no oil corridor with oil slots in the floorplan (crude not known yet, or none fits): "
                             "plastic and sulfur come from the oil workshop")
        zone = design_oil(z, None, w, base, fresh=fresh)
        if zone is None:
            raise BuildError(f"the oil block does not fit the floorplan's oil slots: {z.__dict__.get('oil_why') or 'no design'}")
        return z, zone

    def kit(self, w, base, p):
        _, zone = self._design(w, base)
        pump, rest = _steps(zone)
        out: dict[str, int] = {}
        for s in pump + rest:
            out[s.name] = out.get(s.name, 0) + 1
        return out

    def recipes(self, w, base, p):
        try:
            _, zone = self._design(w, base)
        except BuildError:
            return set()
        return {e["recipe"] for _, _, wd in zone.blocks for e in wd.entities() if e.get("recipe")}

    def build(self, w, base, p):
        from . import zones
        if any(s.kind == NAME for s in base.sites):
            raise BuildError("the oil block stands already")
        z, zone = self._design(w, base, fresh=True)
        keep_terminals(z, zone.__dict__.get("terms") or [])
        lifted = []
        for wt, jack in sorted((zone.__dict__.get("lift") or {}).items()):
            site, name, x, y, d = jack
            w.doing(f"taking up the pumpjack on the well at {wt}: the oil block's field pipes join it")
            if w.pickup(name, x, y, d) is not False:
                lifted.append(wt)
            if site is not None:
                site.entities = [e for e in site.entities if not (e[0] == "pumpjack" and
                                                                  (math.floor(e[1]), math.floor(e[2])) == wt)]
                if not any(e[0] == "pumpjack" for e in site.entities):
                    try:
                        base.remove(site)
                    except Exception:  # noqa: BLE001
                        pass
                else:
                    site.params["count"] = sum(1 for e in site.entities if e[0] == "pumpjack")
        pump, rest = _steps(zone)
        steps = pump + rest
        xs = [s.x for s in steps]
        ys = [s.y for s in steps]
        centre = ((min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2) if steps else (0.0, 0.0)
        products = sorted({spec.product for spec, _, _ in zone.blocks if spec.product in OIL_ITEMS})
        site = Site(NAME, {"items": products, "bus_out": products,
                           "crude_per_minute": round(zone.field.crude_per_s * 60, 1),
                           # under the refinery's need when the field's wells give less: plastic and sulfur short
                           "crude_need_per_minute": round(float(zone.__dict__.get("need") or 0) * 60, 1),
                           "pumpjacks": len(zone.field.wells),
                           "rates": {spec.product: round(spec.per_s * 60, 1) for spec, _, _ in zone.blocks},
                           "terminals": [(t.item, t.io, list(t.tile)) for t in zone.__dict__.get("terms") or []]},
                    centre)
        w.doing(f"building the oil block: {len(steps)} pieces, {len(zone.field.wells)} pumpjacks")
        placed, failed, gaps = zones.place_steps(w, steps)
        site.poles = [tuple(s.tiles[0]) for s in steps if s.kind == "pole"]
        if gaps:
            from .gaps import record
            record(site, gaps)
        site.note = (f"oil block: {placed} of {len(steps)} pieces placed"
                     + (f", {len(failed)} refused (gaps for repair; first: {failed[0][:100]})" if failed else "")
                     + (f"; pumpjacks taken up and put back on wells {lifted}" if lifted else ""))
        if not placed:
            raise BuildError(f"the oil block placed nothing ({failed[0][:120] if failed else 'no steps'})")
        z._oil = {}                                 # the field stands now: designed again from the world
        return site


def _register() -> None:
    from .modules import MODULES
    MODULES.setdefault(NAME, OilZoneModule())


_register()
