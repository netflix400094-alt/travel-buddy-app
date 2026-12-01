"""Glue between the season model, live web prices and the agents.

trip["pricing"]  → season/weekend/holiday multipliers for the chosen dates (season.pricing)
trip["market"]   → live web prices: bus fares, flights, hotels (live.*), refreshed at most daily
"""
from __future__ import annotations

import asyncio
import re
from datetime import date

from . import live, season


def _slug(trip: dict) -> str:
    from .places import holidify_base

    base = holidify_base(trip.get("places", []), trip["destination"]["name"])
    return base.rstrip("/").split("/")[-1]


def _days(trip: dict) -> int:
    return int(trip.get("days") or (trip.get("days_advice") or {}).get("suggested") or 3)


async def ensure(trip: dict) -> dict | None:
    """(Re)compute the season pricing for the trip's current dates."""
    if not trip.get("destination") or not trip.get("start_date"):
        return None
    if not trip.get("season"):
        try:
            trip["season"] = await season.profile(trip["destination"], _slug(trip), (trip.get("weather") or {}).get("elevation"))
        except Exception:  # noqa: BLE001
            trip["season"] = {"peak": [], "off": [], "closed": [], "region": "", "source": "unknown", "note": ""}
    trip["pricing"] = season.pricing(trip["season"], trip["destination"]["name"], date.fromisoformat(trip["start_date"]),
                                     _days(trip), crow_km=trip.get("crow_km"))
    return trip["pricing"]


def mult(trip: dict, key: str) -> float:
    """Multiplier vs a shoulder-season weekday (apply to model prices)."""
    return float(((trip.get("pricing") or {}).get("mult") or {}).get(key) or 1.0)


def live_mult(trip: dict, key: str) -> float:
    """Multiplier to apply to prices seen on the web today (they already carry today's season)."""
    cat = {"bus_out": "bus", "bus_ret": "bus", "flight_out": "flight", "flight_ret": "flight"}.get(key, key)
    prof = trip.get("season") or {}
    today_level = season.level(prof, date.today().month) if prof else "shoulder"
    return mult(trip, key) / season.LEVEL_MULT[cat][today_level]


async def market(trip: dict, *, want: tuple[str, ...] = ("bus", "flight", "hotels", "rentals")) -> dict:
    """Fetch live web prices once per day per trip (HTTP layer caches too)."""
    m = trip.get("market") or {}
    today = date.today().isoformat()
    if m.get("date") != today:
        m = {"date": today}
    o = trip.get("origin") or {}
    d = trip.get("destination") or {}
    ocity = (o.get("city") or o.get("name") or "").split(",")[0]
    dname = d.get("name", "")
    jobs = {}
    if "bus" in want and "bus" not in m and (trip.get("crow_km") or 0) < 1100:
        jobs["bus"] = live.bus_quotes(ocity, dname)
    if "hotels" in want and "hotels" not in m:
        jobs["hotels"] = live.hotel_quotes(_slug(trip))
    if "flight" in want and "flight" not in m and (trip.get("crow_km") or 0) >= 450:
        from .trains import nearest_airports

        oa = nearest_airports(o.get("lat", 0), o.get("lon", 0), n=1, max_km=200)
        da = nearest_airports(d.get("lat", 0), d.get("lon", 0), n=1, max_km=260)
        if oa and da and oa[0]["code"] != da[0]["code"]:
            async def both():
                out, back = await asyncio.gather(live.flight_quotes(oa[0]["city"], da[0]["city"]), live.flight_quotes(da[0]["city"], oa[0]["city"]))
                return {"out": out, "back": back, "from": oa[0]["code"], "to": da[0]["code"]} if (out or back) else None
            jobs["flight"] = both()
    if "rentals" in want and "rentals" not in m and dname:
        async def rentals():
            kinds = ["scooty", "bike_350"]
            got = await asyncio.gather(*(live.rental_quotes(dname, k) for k in kinds), return_exceptions=True)
            out = {k: v for k, v in zip(kinds, got) if isinstance(v, dict)}
            return out or None
        jobs["rentals"] = rentals()
    if jobs:
        res = await asyncio.gather(*jobs.values(), return_exceptions=True)
        for k, v in zip(jobs, res):
            m[k] = None if isinstance(v, Exception) else v
    trip["market"] = m
    return m


def rental_live(trip: dict, kind: str) -> tuple[int | None, str]:
    """Live per-day price for a rental kind at the destination, scaled to the trip's season/dates."""
    r = (((trip.get("market") or {}).get("rentals")) or {}).get(kind)
    if not r:
        return None, ""
    return int(round(r["typical"] * live_mult(trip, "rental") / 10) * 10), r["basis"]


def hotel_tiers(trip: dict) -> dict:
    return live.tier_prices((trip.get("market") or {}).get("hotels"))


def summary(trip: dict) -> dict:
    """Short 'price outlook' for the UI."""
    p = trip.get("pricing") or {}
    m = trip.get("market") or {}
    live_bits = []
    if m.get("bus"):
        live_bits.append(f"buses from ₹{m['bus']['cheapest']:,} ({m['bus']['basis']})")
    fl = (m.get("flight") or {}).get("out") if m.get("flight") else None
    if fl:
        live_bits.append(f"flights from ₹{fl['lowest']:,} ({fl['basis']})")
    for k, lbl in (("scooty", "scooty"), ("bike_350", "350cc bike")):
        r = ((m.get("rentals") or {}).get(k))
        if r:
            live_bits.append(f"{lbl} rent ~₹{r['typical']:,}/day")
    if m.get("hotels"):
        tiers = hotel_tiers(trip)
        if tiers:
            live_bits.append("hotels " + ", ".join(f"{t} ~₹{v['median']:,}/night" for t, v in tiers.items()))
    mode = p.get("mode", "seasonal")
    return {
        "mode": mode,
        "headline": ("Live prices for your dates" if mode == "live" else f"Season estimate for {p.get('label', '')}") if p else "",
        "explain": ("Your trip is within two weeks, so today's web prices are used directly (plus weekend/holiday effects)."
                    if mode == "live" else
                    "Your trip is more than two weeks away: today's web prices are scaled to the season, weekdays and holidays of your dates."),
        "live": live_bits,
        "reasons": p.get("reasons", []),
        "level": p.get("level"),
        "holidays": p.get("holidays", []),
        "events": p.get("events", []),
    }


def calendar(trip: dict) -> list[dict]:
    """Cost per start date for the 'cheapest dates' strip, using the current plan's cost split."""
    if not trip.get("season") or not trip.get("start_date"):
        return []
    n = int(trip.get("travellers") or 1)
    alloc = trip.get("allocation") or {}
    cc = trip.get("cost_check") or {}
    rows = {r["key"]: r["planned"] for r in cc.get("rows", [])} if cc else {}
    op = None
    t = trip.get("transport") or {}
    op = next((o for o in t.get("options", []) if o["id"] == t.get("chosen_id")), None)
    is_flight = bool(op and op.get("id") == "flight")
    # undo the multipliers already in the plan to get a shoulder-weekday base
    stay = (rows.get("stay") or alloc.get("stay") or 0) / max(mult(trip, "stay"), 0.3)
    travel_now = rows.get("travel") or alloc.get("travel") or 0
    tkey = "flight" if is_flight else "bus"
    travel = travel_now / max((mult(trip, f"{tkey}_out") + mult(trip, f"{tkey}_ret")) / 2, 0.3)
    local = (rows.get("local") or alloc.get("local") or 0) / max(mult(trip, "rental"), 0.3)
    food = (rows.get("food") or alloc.get("food") or 0) / max(mult(trip, "food"), 0.3)
    base = {"stay": stay, "rental": local, "food": food, ("travel_flight" if is_flight else "travel_bus"): travel}
    return season.calendar(trip["season"], trip["destination"]["name"], _days(trip), base,
                           around=date.fromisoformat(trip["start_date"]), crow_km=trip.get("crow_km"))
