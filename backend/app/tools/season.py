"""Season, festival and weekend pricing.

Prices in India swing hard with the calendar: Goa in late December costs 2–3× what it does in July,
Friday-night buses out of a metro cost more than Tuesday ones, and long weekends empty every hotel
within 400 km of Bengaluru. This module turns a destination + dates into per-category price
multipliers with plain-English reasons.

Season profile sources, in order: learned/cached profile → LLM reading Holidify's "best time to visit"
page → built-in table of popular destinations → region heuristic from latitude/coast.
"""
from __future__ import annotations

import re
from datetime import date, timedelta

from .. import memory
from ..http import http

MONTH = ["", "Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]

# peak / off months for region archetypes (anything else is shoulder)
REGIONS = {
    "beach_west": {"peak": [11, 12, 1, 2], "off": [6, 7, 8, 9], "label": "west-coast beach"},
    "beach_east": {"peak": [12, 1, 2], "off": [4, 5, 6, 7, 8, 9], "label": "east-coast town"},
    "island": {"peak": [11, 12, 1, 2, 3, 4], "off": [6, 7, 8, 9], "label": "island"},
    "hill_south": {"peak": [10, 11, 12, 1, 4, 5], "off": [6, 7, 8], "label": "south-Indian hill station"},
    "hill_north": {"peak": [4, 5, 6, 12, 1], "off": [7, 8], "label": "Himalayan hill station"},
    "himalaya_high": {"peak": [6, 7, 8, 9], "off": [11, 12, 1, 2, 3], "label": "high-altitude region"},
    "northeast": {"peak": [3, 4, 5, 10, 11, 12], "off": [6, 7, 8], "label": "eastern hills"},
    "desert_heritage": {"peak": [10, 11, 12, 1, 2, 3], "off": [5, 6, 7, 8], "label": "Rajasthan / north plains"},
    "heritage_south": {"peak": [11, 12, 1, 2], "off": [4, 5, 6, 7, 8], "label": "Deccan heritage town"},
    "spiritual_river": {"peak": [2, 3, 4, 10, 11], "off": [7, 8], "label": "river / pilgrimage town"},
    "backwaters": {"peak": [11, 12, 1, 2], "off": [6, 7], "label": "Kerala backwaters"},
    "metro": {"peak": [12, 1], "off": [5, 6], "label": "big city"},
}

DESTINATIONS = {
    "goa": "beach_west", "gokarna": "beach_west", "varkala": "beach_west", "kovalam": "beach_west", "murudeshwar": "beach_west",
    "udupi": "beach_west", "alibaug": "beach_west", "tarkarli": "beach_west", "dandeli": "hill_south", "karwar": "beach_west",
    "pondicherry": "beach_east", "puducherry": "beach_east", "mahabalipuram": "beach_east", "puri": "beach_east", "vizag": "beach_east",
    "visakhapatnam": "beach_east", "rameswaram": "beach_east", "kanyakumari": "beach_east",
    "andaman": "island", "port blair": "island", "havelock": "island", "lakshadweep": "island",
    "coorg": "hill_south", "kodagu": "hill_south", "madikeri": "hill_south", "wayanad": "hill_south", "ooty": "hill_south",
    "munnar": "hill_south", "kodaikanal": "hill_south", "chikmagalur": "hill_south", "chikkamagaluru": "hill_south",
    "sakleshpur": "hill_south", "yercaud": "hill_south", "coonoor": "hill_south", "vagamon": "hill_south", "thekkady": "hill_south",
    "agumbe": "hill_south", "kudremukh": "hill_south", "lonavala": "hill_south", "mahabaleshwar": "hill_south", "matheran": "hill_south",
    "manali": "hill_north", "shimla": "hill_north", "kasol": "hill_north", "dharamshala": "hill_north", "mcleodganj": "hill_north",
    "dalhousie": "hill_north", "mussoorie": "hill_north", "nainital": "hill_north", "auli": "hill_north", "kasauli": "hill_north",
    "gulmarg": "hill_north", "pahalgam": "hill_north", "srinagar": "hill_north", "bir": "hill_north", "kufri": "hill_north",
    "leh": "himalaya_high", "ladakh": "himalaya_high", "spiti": "himalaya_high", "kaza": "himalaya_high", "nubra": "himalaya_high",
    "darjeeling": "northeast", "gangtok": "northeast", "shillong": "northeast", "cherrapunji": "northeast", "tawang": "northeast",
    "kalimpong": "northeast", "pelling": "northeast", "kaziranga": "northeast", "ziro": "northeast",
    "jaipur": "desert_heritage", "udaipur": "desert_heritage", "jaisalmer": "desert_heritage", "jodhpur": "desert_heritage",
    "pushkar": "desert_heritage", "mount abu": "desert_heritage", "agra": "desert_heritage", "ranthambore": "desert_heritage",
    "khajuraho": "desert_heritage", "bikaner": "desert_heritage", "chittorgarh": "desert_heritage",
    "hampi": "heritage_south", "badami": "heritage_south", "mysore": "heritage_south", "mysuru": "heritage_south",
    "madurai": "heritage_south", "thanjavur": "heritage_south", "aurangabad": "heritage_south", "bijapur": "heritage_south",
    "rishikesh": "spiritual_river", "haridwar": "spiritual_river", "varanasi": "spiritual_river", "amritsar": "spiritual_river",
    "bodh gaya": "spiritual_river", "tirupati": "spiritual_river", "ujjain": "spiritual_river",
    "alleppey": "backwaters", "alappuzha": "backwaters", "kumarakom": "backwaters", "kochi": "backwaters",
    "mumbai": "metro", "delhi": "metro", "bengaluru": "metro", "kolkata": "metro", "chennai": "metro", "hyderabad": "metro",
}

# how each category reacts to the season (shoulder = 1.0)
LEVEL_MULT = {
    "stay": {"peak": 1.35, "shoulder": 1.0, "off": 0.72},
    "rental": {"peak": 1.15, "shoulder": 1.0, "off": 0.85},
    "bus": {"peak": 1.10, "shoulder": 1.0, "off": 0.92},
    "flight": {"peak": 1.22, "shoulder": 1.0, "off": 0.85},
    "food": {"peak": 1.06, "shoulder": 1.0, "off": 0.95},
    "activity": {"peak": 1.10, "shoulder": 1.0, "off": 0.90},
}

# destination events that spike prices beyond the normal peak (month, day_from, day_to, label, stay_mult)
EVENTS = {
    "goa": [(12, 20, 31, "Christmas–New Year rush (Sunburn, parties)", 2.2), (1, 1, 2, "New Year rush", 2.0), (2, 10, 20, "Goa Carnival (approx.)", 1.3)],
    "gokarna": [(12, 24, 31, "New Year crowd from Goa", 1.6)],
    "manali": [(12, 22, 31, "Christmas–New Year snow rush", 1.9), (5, 15, 31, "Summer-holiday rush", 1.3), (6, 1, 15, "Summer-holiday rush", 1.3)],
    "shimla": [(12, 22, 31, "Christmas–New Year snow rush", 1.8), (5, 15, 31, "Summer-holiday rush", 1.3)],
    "mysore": [(10, 1, 25, "Mysuru Dasara (approx.; dates follow the lunar calendar)", 1.6)],
    "mysuru": [(10, 1, 25, "Mysuru Dasara (approx.; dates follow the lunar calendar)", 1.6)],
    "pushkar": [(11, 1, 30, "Pushkar Camel Fair (approx.)", 1.8)],
    "hampi": [(1, 10, 20, "Hampi Utsav (approx.)", 1.3)],
    "darjeeling": [(10, 1, 25, "Durga Puja holidays", 1.5)],
    "kolkata": [(10, 1, 25, "Durga Puja", 1.5)],
    "leh": [(9, 1, 10, "Ladakh Festival (approx.)", 1.2)],
    "jaisalmer": [(2, 1, 15, "Desert Festival (approx.)", 1.5)],
    "puri": [(6, 15, 30, "Rath Yatra (approx.)", 2.0), (7, 1, 10, "Rath Yatra (approx.)", 2.0)],
}

GLOBAL_PEAKS = [(12, 24, 31, "Christmas–New Year week", 1.5), (1, 1, 1, "New Year's Day", 1.4)]


def _lookup(name: str) -> str | None:
    n = (name or "").lower()
    for k, v in DESTINATIONS.items():
        if re.search(rf"\b{re.escape(k)}\b", n):
            return v
    return None


def _heuristic(lat: float | None, lon: float | None, elevation: float | None) -> str:
    lat, lon, el = lat or 20.0, lon or 78.0, elevation or 0
    if el >= 2800:
        return "himalaya_high"
    if lat >= 26 and lon >= 87:
        return "northeast"
    if el >= 900:
        return "hill_north" if lat >= 28 else "hill_south"
    if lat >= 24 and lon <= 80:
        return "desert_heritage"
    if lon <= 76.5 and lat <= 20:
        return "beach_west"
    if lon >= 79.5 and lat <= 20:
        return "beach_east"
    return "heritage_south" if lat < 20 else "desert_heritage"


async def _from_holidify(slug: str, dest: str) -> dict | None:
    """Ask the LLM to read Holidify's best-time page into peak/off months."""
    from ..llm import llm  # local import: llm pulls config at import time

    if not llm.available:
        return None
    html = await http.get_text(f"https://www.holidify.com/places/{slug}/best-time-to-visit.html", ttl=30 * 86400)
    if not html:
        return None
    s = re.sub(r"<(script|style).*?</\1>", " ", html, flags=re.S)
    t = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", s))
    i = t.lower().find("best time")
    text = t[max(0, i): i + 5000] if i >= 0 else t[:5000]
    if len(text) < 400:
        return None
    try:
        j = await llm.complete(
            "You extract tourist seasons for Indian destinations from travel-guide text. Use only what the text says.",
            f"Destination: {dest}\nText:\n{text}\n\nReturn JSON {{\"peak\":[month numbers when tourist crowds and prices are highest],"
            " \"off\":[month numbers that are cheapest/quietest], \"closed\":[months when the destination is largely shut or roads closed],"
            " \"note\":str<=140}. Months are 1-12. Leave a list empty if the text does not say.",
            tier="fast", max_tokens=300,
        )
    except Exception:  # noqa: BLE001
        return None
    if not isinstance(j, dict):
        return None
    clean = lambda xs: sorted({int(x) for x in (xs or []) if str(x).isdigit() and 1 <= int(x) <= 12})  # noqa: E731
    peak, off = clean(j.get("peak")), clean(j.get("off"))
    if not peak:
        return None
    return {"peak": peak, "off": [m for m in off if m not in peak], "closed": clean(j.get("closed")), "note": str(j.get("note") or "")[:160]}


async def profile(dest: dict, slug: str | None = None, elevation: float | None = None) -> dict:
    """Season profile for a destination: peak/off months + where that came from."""
    name = (dest.get("name") or "").strip()
    key = f"season:{name.lower()}"
    cached = memory.kv_get(key)
    if cached:
        return cached
    region = _lookup(name) or _lookup(dest.get("display_name") or "")
    base = REGIONS[region or _heuristic(dest.get("lat"), dest.get("lon"), elevation)]
    prof = {"peak": list(base["peak"]), "off": list(base["off"]), "closed": [], "region": base["label"],
            "source": "built-in season table" if region else "climate/region heuristic", "note": ""}
    try:
        h = await _from_holidify(slug or re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-"), name)
    except Exception:  # noqa: BLE001
        h = None
    if h:
        if region:  # the curated table wins; the guide only adds a month or two it is explicit about
            extra = [m for m in h["peak"] if m not in prof["off"] and m not in prof["peak"]]
            if len(extra) <= 2 and len(prof["peak"]) + len(extra) <= 6:
                prof["peak"] = sorted(set(prof["peak"]) | set(extra))
        else:
            prof["peak"], prof["off"] = h["peak"], h["off"]
        prof["closed"], prof["note"] = h["closed"], h["note"]
        prof["source"] += " + Holidify best-time guide"
    memory.kv_set(key, prof)
    return prof


def region_key(dest: dict, elevation: float | None = None) -> str:
    return _lookup(dest.get("name") or "") or _lookup(dest.get("display_name") or "") or _heuristic(dest.get("lat"), dest.get("lon"), elevation)


def level(prof: dict, month: int) -> str:
    if month in (prof.get("peak") or []):
        return "peak"
    if month in (prof.get("off") or []):
        return "off"
    return "shoulder"


def _holidays(years: list[int]) -> dict[date, str]:
    try:
        import holidays as H  # type: ignore

        return {d: n for d, n in H.India(years=years).items()}
    except Exception:  # noqa: BLE001
        fixed = {(1, 26): "Republic Day", (8, 15): "Independence Day", (10, 2): "Gandhi Jayanti", (12, 25): "Christmas"}
        return {date(y, m, d): n for y in years for (m, d), n in fixed.items()}


def long_weekends(start: date, end: date) -> list[dict]:
    """Public holidays that join a weekend (3+ days off) between start and end."""
    hol = _holidays(sorted({start.year, end.year}))
    out = []
    for d, n in sorted(hol.items()):
        if not (start - timedelta(days=3) <= d <= end + timedelta(days=3)):
            continue
        wd = d.weekday()
        if wd in (0, 4):  # Mon or Fri holiday → 3-day weekend
            out.append({"date": d.isoformat(), "name": n, "span": 3})
        elif wd in (1, 3):  # Tue/Thu → people bridge one leave day → 4-day weekend
            out.append({"date": d.isoformat(), "name": n, "span": 4, "bridge": True})
        elif wd in (5, 6):
            out.append({"date": d.isoformat(), "name": n, "span": 2, "on_weekend": True})
        else:
            out.append({"date": d.isoformat(), "name": n, "span": 1})
    return out


def _event(dest: str, d: date) -> tuple[str, float] | None:
    best = None
    for k, evs in EVENTS.items():
        if re.search(rf"\b{re.escape(k)}\b", dest.lower()):
            for m, a, b, label, mult in evs:
                if d.month == m and a <= d.day <= b and (best is None or mult > best[1]):
                    best = (label, mult)
    for m, a, b, label, mult in GLOBAL_PEAKS:
        if d.month == m and a <= d.day <= b and (best is None or mult > best[1]):
            best = (label, mult)
    return best


def _hol_window(d: date, hol: dict[date, str]) -> str | None:
    """Name of a holiday whose long weekend covers day d."""
    for h, n in hol.items():
        wd = h.weekday()
        if wd == 4 and h <= d <= h + timedelta(days=2):
            return n
        if wd == 0 and h - timedelta(days=2) <= d <= h:
            return n
        if wd == 3 and h <= d <= h + timedelta(days=3):
            return n
        if wd == 1 and h - timedelta(days=3) <= d <= h:
            return n
        if wd in (2,) and d == h:
            return n
    return None


def getaway(crow_km: float | None) -> bool:
    """Weekend-getaway distance from a metro: these places fill up on Fri/Sat nights."""
    return (crow_km or 9999) <= 450


def pricing(prof: dict, dest: str, start: date, days: int, *, crow_km: float | None = None, today: date | None = None) -> dict:
    """Per-category multipliers for this trip vs a plain shoulder-season weekday, with reasons."""
    today = today or date.today()
    days = max(1, days)
    nights = max(0, days - 1)
    end = start + timedelta(days=days - 1)
    hol = _holidays(sorted({start.year, end.year}))
    lvl = level(prof, start.month)
    gw = getaway(crow_km)
    reasons: list[str] = []
    night_mult = []
    events = set()
    holidays_hit = set()
    for i in range(max(nights, 0)):
        d = start + timedelta(days=i)
        m = LEVEL_MULT["stay"][level(prof, d.month)]
        if d.weekday() in (4, 5):  # Fri, Sat nights
            m *= 1.30 if gw else 1.12
        h = _hol_window(d, hol)
        if h:
            m *= 1.30 if gw else 1.15
            holidays_hit.add(h)
        ev = _event(dest, d)
        if ev:
            m = max(m, LEVEL_MULT["stay"]["peak"] * ev[1])
            events.add(ev[0])
        night_mult.append(round(m, 3))
    night_mult = [min(m, 3.0) for m in night_mult]
    stay = sum(night_mult) / len(night_mult) if night_mult else 1.0

    def travel_mult(kind: str, d: date, outbound: bool) -> float:
        m = LEVEL_MULT[kind][level(prof, d.month)]
        wd = d.weekday()
        if outbound and wd in (4, 5):
            m *= 1.20 if kind == "bus" else 1.10
        if not outbound and wd == 6:
            m *= 1.20 if kind == "bus" else 1.12
        h = _hol_window(d, hol)
        if h:
            m *= 1.30 if kind == "bus" else 1.25
            holidays_hit.add(h)
        ev = _event(dest, d)
        if ev:
            m *= 1 + (ev[1] - 1) * (0.5 if kind == "bus" else 0.7)
            events.add(ev[0])
        return round(min(m, 2.3 if kind == "bus" else 2.5), 3)

    bus_out, bus_ret = travel_mult("bus", start, True), travel_mult("bus", end, False)
    fl_out, fl_ret = travel_mult("flight", start, True), travel_mult("flight", end, False)
    rental = LEVEL_MULT["rental"][lvl] * (1.25 if events else 1.0) * (1.1 if holidays_hit else 1.0)
    food = LEVEL_MULT["food"][lvl] * (1.08 if events else 1.0)

    weekend_nights = sum(1 for i in range(nights) if (start + timedelta(days=i)).weekday() in (4, 5))
    span = f"{MONTH[start.month]}" + (f"–{MONTH[end.month]}" if end.month != start.month else "")
    lbl = {"peak": "peak season", "shoulder": "shoulder season", "off": "off-season"}[lvl]
    peak_txt = ", ".join(MONTH[m] for m in prof.get("peak", []))
    off_txt = ", ".join(MONTH[m] for m in prof.get("off", []))
    if lvl == "peak":
        reasons.append(f"{span} is {dest}'s peak season ({peak_txt}): stays ~35% and rentals ~15% above normal; book early.")
    elif lvl == "off":
        reasons.append(f"{span} is {dest}'s off-season (cheapest months: {off_txt}): stays ~28% cheaper, some shacks/activities may be shut.")
    else:
        reasons.append(f"{span} is shoulder season for {dest}: normal prices (peak is {peak_txt or 'n/a'}).")
    if weekend_nights:
        reasons.append(f"{weekend_nights} Fri/Sat night(s): stays ~{30 if gw else 12}% dearer" + (" (weekend-getaway distance from a metro)" if gw else "") + ".")
    if start.weekday() in (4, 5):
        reasons.append("Leaving on a Friday/Saturday: buses ~20% dearer and fill fast.")
    if end.weekday() == 6:
        reasons.append("Returning on a Sunday: return buses ~20% dearer.")
    for h in sorted(holidays_hit):
        reasons.append(f"Long weekend around {h}: everyone travels, so expect +25–30% and sold-out buses.")
    for e in sorted(events):
        reasons.append(f"{e}: prices spike well above normal peak.")
    closed = [MONTH[m] for m in prof.get("closed", []) if m in {start.month, end.month}]
    if closed:
        reasons.append(f"Heads-up: guides say much of {dest} is shut in {', '.join(closed)}.")

    days_ahead = (start - today).days
    mode = "live" if days_ahead <= 14 else "seasonal"
    return {
        "level": lvl, "label": lbl, "mode": mode, "days_ahead": days_ahead,
        "mult": {"stay": round(stay, 3), "stay_nights": night_mult, "bus_out": bus_out, "bus_ret": bus_ret,
                 "flight_out": fl_out, "flight_ret": fl_ret, "rental": round(rental, 3), "food": round(food, 3),
                 "activity": LEVEL_MULT["activity"][lvl]},
        "weekend_nights": weekend_nights, "holidays": sorted(holidays_hit), "events": sorted(events),
        "reasons": reasons, "profile": {k: prof.get(k) for k in ("peak", "off", "closed", "region", "source", "note")},
        "getaway": gw,
    }


def ratio_vs_today(prof: dict, cat: str, trip_month: int, today: date | None = None) -> float:
    """Live web prices reflect today's season; scale them to the trip month's season."""
    today = today or date.today()
    a = LEVEL_MULT[cat][level(prof, trip_month)]
    b = LEVEL_MULT[cat][level(prof, today.month)]
    return a / b


def calendar(prof: dict, dest: str, days: int, base: dict, *, around: date, crow_km: float | None = None, span: int = 45) -> list[dict]:
    """Estimated trip cost for each possible start date.

    base: shoulder-weekday costs {"stay":…, "travel_bus":…, "travel_flight":…, "rental":…, "food":…, "fixed":…}.
    """
    today = date.today()
    first = max(today + timedelta(days=1), around - timedelta(days=span // 3))
    out = []
    for i in range(span):
        d = first + timedelta(days=i)
        p = pricing(prof, dest, d, days, crow_km=crow_km, today=today)
        m = p["mult"]
        bus = base.get("travel_bus", 0) / 2 * (m["bus_out"] + m["bus_ret"])
        fl = base.get("travel_flight", 0) / 2 * (m["flight_out"] + m["flight_ret"])
        total = base.get("stay", 0) * m["stay"] + bus + fl + base.get("rental", 0) * m["rental"] + base.get("food", 0) * m["food"] + base.get("fixed", 0)
        out.append({"date": d.isoformat(), "dow": d.strftime("%a"), "total": int(round(total / 50) * 50), "level": p["level"],
                    "weekend": p["weekend_nights"] > 0, "holiday": (p["holidays"] or p["events"] or [None])[0]})
    return out
