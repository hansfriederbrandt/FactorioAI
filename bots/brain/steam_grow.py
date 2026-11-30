"""Steam power grows where it stands: more engines and boilers on a station's own pump before a new station.

Run 20261130-150303 (seen on the stream, checked in its log): every time power ran short the rules asked for
"another steam station" and the crew built one more 1-2 engine station, each with an offshore pump, a boiler, a
coal feed and a pole connection of its own, while one offshore pump gives 1200 water/s: enough for 20 boilers
and 40 engines. Here a station grows instead, one step at a time (modules.SteamPower does the geometry):

1. an engine on a boiler that has steam for one more (a boiler runs two; the first station is built with one),
   at the free end of its engine chain, with a pole beside it when none of the station's reaches it;
2. a boiler unit beside the station: the station's own chiplet, its water pipe starting next to the station's own
   water line (the same pump), a pole within wire reach of the station's (the same network), and the station's
   kind of coal feed (a hand-fed station's chests are all filled on the foreman's one round; a belt-fed one gives
   the new chest a belt port of its own, which the link step feeds off the coal belts).

Only while the pump still waters another boiler (60 water/s each, every station on that pump counted), the coal
feed carries another boiler (a hand-fed station keeps at most SteamPower.HAND_FED_BOILERS) and the coal budget
is not running out (a boiler burns up to 27 coal/min at full load). A step the game refuses is taken back whole
(Crew._grow_parts), so the station is left as it was; what stands is never touched.

    grow_power(crew, site, engines)     # {"do": "grow", "site": <steam_power id>, "count": k}
    grow_power_instead(crew, goal)      # a build of steam_power tries the nearest stations first
    power_room(crew, site)              # what the deciders see per station
"""

from __future__ import annotations

import math

from .modules import MODULES, BuildError

GROW_TRIES = 3                 # stations a steam_power build tries to grow before it builds a new one
COAL_MIN_LEFT = 20.0           # coal stock (game minutes at today's net burn) under which no boiler is added
ROOM_CACHE_MIN = 5.0           # the deciders' "room beside it" look is redone at most this often (game minutes)


def _sp():
    return MODULES["steam_power"]


def coal_short(crew) -> str | None:
    """Why the coal budget cannot take another boiler (None: it can). A boiler adds no burn until the network
    draws its power, but it is added because the draw is near capacity, so it burns soon."""
    try:
        b = crew.coal_budget() or {}
    except Exception:  # noqa: BLE001 - stub crews: no budget known, no veto
        return None
    left = b.get("minutes_left")
    if left is None or left >= COAL_MIN_LEFT:
        return None
    per = _sp().boiler_coal_min(crew.kn)
    return (f"coal runs out in ~{left} min (mined {b.get('mined_per_min')}/min, burned {b.get('burned_per_min')}/min) "
            f"and a boiler burns up to {per:.0f}/min more at full load: more coal mining first")


def _limit_why(room: dict) -> str:
    if room["pump_boilers_left"] <= 0:
        return (f"its pump (site {room['pump_site']}) already waters {room['pump_boilers']} boilers, all its 1200 "
                "water/s: a new station with a pump of its own")
    if room["feed_boilers_left"] <= 0:
        return (f"it is hand-fed and has {room['boilers']} boilers, as many as the foreman's rounds keep in coal: a "
                "coal belt first (logistics: the link step fits one), or a new station")
    return ""


def grow_power(crew, site, engines: int = 2) -> str:
    """Up to `engines` more steam engines on this station where it stands (engine top-ups first, then boiler
    units). Raises BuildError with the reason when not even one fits; a step the game refuses is taken back."""
    sp = _sp()
    if site.kind != "steam_power":
        raise BuildError(f"site {site.id} is a {site.kind}, not a steam station")
    w = crew.w
    belt = sp.belt_fed(site)
    added, boilers, ports, why = 0, 0, [], ""
    while added < engines:
        room = sp.room(crew.kn, crew.base, site)
        plan = None
        if room["engines_on_steam_left"] > 0:
            ups = sp.engine_top_ups(w, crew.base, site)
            plan = ups[0] if ups else None
        if plan is None:
            why = _limit_why(room) or coal_short(crew) or ""
            if why:
                break
            want = min(sp.ENGINES_PER_BOILER, engines - added)
            for e in ([want, 1] if want > 1 else [1]):
                plan = sp.find_grow_layout(w, crew.base, site, e, belt=belt)
                if plan:
                    break
            if plan is None:
                why = ("no room beside it for another boiler and engine: none fits next to its water line with a "
                       "pole in wire reach of its own" + (" and a free side for a coal belt port" if belt else ""))
                break
        kit = sp.grow_kit(plan)
        if plan["kind"] == "unit":
            item = crew.fuel_item()
            kit[item] = kit.get(item, 0) + 30 * (2 if item == "wood" else 1)    # the boiler's and inserter's fuel
        try:
            crew._grow_make(kit)
        except BuildError as exc:
            if not added:
                raise
            why = f"its parts could not be made ({str(exc)[:100]})"   # what grew so far stands and is booked
            break
        w.doing(f"growing steam station site {site.id}")
        coal = max(0, min(50, w.inventory.get("coal", 0) - 30))
        try:
            got = crew._grow_parts(site, lambda: sp.grow_place(w, site, plan, coal))
        except BuildError as exc:
            why = f"the game refused a part ({str(exc)[:120]}); what went down was taken back"
            break
        site.params["engines"] = room["engines"] + got["engines"]
        site.params["boilers"] = room["boilers"] + got["boilers"]
        if got["ports"]:
            site.params.setdefault("ports", []).extend(got["ports"])
            site.params["fuel"] = "belt"
            keep = getattr(w, "keepout", None)
            if keep is not None:
                for pt in got["ports"]:
                    keep |= {tuple(pt["end"]), tuple(pt["approach"])}
            ports += got["ports"]
        added += got["engines"]
        boilers += got["boilers"]
    if not added:
        raise BuildError(f"steam_power site {site.id} cannot grow where it stands: {why or 'nothing to add'}")
    crew.__dict__.get("_power_room", {}).pop(site.id, None)
    room = sp.room(crew.kn, crew.base, site)
    msg = (f"grew steam_power site {site.id} by {added} engine(s)" + (f" and {boilers} boiler(s)" if boilers else "")
           + f" to {room['engines']} engines on {room['boilers']} boiler(s) ({900 * room['engines']} kW), its pump "
           f"waters {room['pump_boilers_left']} more boiler(s)")
    if added < engines and why:
        msg += f"; {engines - added} fewer than asked: {why}"
    crew.log(f"[crew] {msg}")
    if site.powered is not False and hasattr(crew, "connect"):
        try:                                  # a pole for any engine no pole reaches (Crew._plug_generators)
            crew.connect(site)
        except BuildError as exc:
            crew.foreman.note(f"site {site.id} grew; wiring check failed for now: {str(exc)[:100]}")
    if ports and hasattr(crew, "link"):
        try:                                  # the new coal chests' belt ports: fed off the coal belts now
            msg += "; " + crew.link()
        except BuildError as exc:
            msg += f"; its new coal port waits for a belt (fed by hand meanwhile): {str(exc)[:100]}"
    return msg


def grow_power_instead(crew, goal: dict) -> str | None:
    """A new steam station was asked for: the stations that stand grow first, nearest the base first (at most
    GROW_TRIES of them). None: build a new one as asked (none stands, a rebuild, "no_grow", or none could grow)."""
    if goal.get("module") != "steam_power" or goal.get("no_grow") or goal.get("near"):
        return None
    if getattr(crew, "_replacing", None) is not None:
        return None
    stations = list(crew.base.of("steam_power"))
    if not stations:
        return None
    home = crew.base.centre or crew.w.pos
    asked = max(1, int(goal.get("engines") or 2))
    why = []
    for s in sorted(stations, key=lambda q: math.dist(q.centre, home))[:GROW_TRIES]:
        try:
            crew._check_forbidden({"do": "grow", "site": s.id})
        except BuildError as exc:
            why.append(f"site {s.id}: {str(exc)[:80]}")
            continue
        except AttributeError:
            pass
        try:
            return grow_power(crew, s, asked)
        except BuildError as exc:
            why.append(f"site {s.id}: {str(exc)[:140]}")
    crew.log(f"[crew] no steam station grows ({'; '.join(why)[:300]}): a new one as asked")
    return None


def power_room(crew, site) -> dict:
    """What the deciders see for a station: its engines and boilers, the boilers its pump still waters, its coal
    feed, and how many engines it can still get where it stands ("can_grow_engines": the limits, and a dry look
    for room beside it, cached ROOM_CACHE_MIN game minutes) with why not when that is 0."""
    sp = _sp()
    room = sp.room(crew.kn, crew.base, site)
    out = {k: room[k] for k in ("engines", "boilers", "pump_boilers_left", "coal_feed")}
    try:
        minute = float(crew._minute())
    except Exception:  # noqa: BLE001
        minute = 0.0
    cache = crew.__dict__.setdefault("_power_room", {})
    hit = cache.get(site.id)
    if hit is not None and minute - hit[0] < ROOM_CACHE_MIN and hit[1] == len(site.entities):
        out.update(hit[2])
        return out
    tops, units, why = 0, 0, ""
    try:
        if room["engines_on_steam_left"] > 0:
            tops = min(room["engines_on_steam_left"], len(sp.engine_top_ups(crew.w, crew.base, site)))
        why = _limit_why(room)
        if not why:
            lay = sp.find_grow_layout(crew.w, crew.base, site, 1, belt=sp.belt_fed(site))
            if lay is not None:
                units = min(room["pump_boilers_left"], room["feed_boilers_left"])
            else:
                why = "no room beside it for another boiler and engine"
    except Exception as exc:  # noqa: BLE001 - a report line is never worth a crash
        why = f"not looked at ({type(exc).__name__})"
    got = {"can_grow_engines": tops + sp.ENGINES_PER_BOILER * units}
    if not got["can_grow_engines"] and why:
        got["why_not"] = why
    cache[site.id] = (minute, len(site.entities), got)
    out.update(got)
    return out
