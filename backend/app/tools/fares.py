"""Approximate Indian travel cost models (INR). Every number is a prior that the knowledge store
can override once real observations are recorded (see memory.blend)."""
from __future__ import annotations

import re

from .. import memory
from ..http import http

# ---- fuel ----
FUEL_FALLBACK = {  # ₹/litre petrol, late-2025 ballpark by state
    "karnataka": 102.9, "kerala": 107.6, "tamil nadu": 101.0, "maharashtra": 104.8, "goa": 96.6, "delhi": 94.8,
    "uttar pradesh": 94.7, "rajasthan": 104.9, "madhya pradesh": 106.5, "gujarat": 94.5, "andhra pradesh": 109.0,
    "telangana": 107.5, "west bengal": 105.0, "himachal pradesh": 95.0, "uttarakhand": 93.5, "punjab": 94.3,
    "haryana": 94.3, "jammu and kashmir": 99.0, "odisha": 101.0, "bihar": 105.2, "jharkhand": 98.0,
    "chhattisgarh": 100.4, "assam": 98.2, "sikkim": 101.5, "meghalaya": 95.7, "puducherry": 94.3, "ladakh": 98.0,
}
DIESEL_RATIO = 0.88


async def fuel_price(state: str | None) -> dict:
    st = (state or "").lower().strip()
    base = FUEL_FALLBACK.get(st, 102.0)
    live = None
    if st:
        slug = re.sub(r"[^a-z]+", "-", st)
        html = await http.get_text(f"https://www.goodreturns.in/petrol-price-in-{slug}.html", ttl=86400)
        if html:
            # look for the price near the state's own heading, not the first ₹ on the page
            i = html.lower().find(f"petrol price in {st}")
            window = html[i : i + 4000] if i >= 0 else ""
            m = re.search(r"₹\s?(\d{2,3}\.\d{1,2})", window)
            if m:
                v = float(m.group(1))
                if 80 < v < 130:
                    live = v
                    memory.record("price", f"petrol:{st}", v, unit="INR/l", source="goodreturns", confidence=0.9)
    val, basis = (live, "goodreturns (live)") if live else memory.blend("price", f"petrol:{st}", base)
    return {"petrol": round(val, 2), "diesel": round(val * DIESEL_RATIO, 2), "basis": basis, "state": state}


# ---- city tiers / cost index ----
COST_INDEX = {
    "mumbai": 1.45, "delhi": 1.25, "new delhi": 1.25, "bengaluru": 1.25, "bangalore": 1.25, "goa": 1.35,
    "hyderabad": 1.1, "chennai": 1.1, "pune": 1.1, "kolkata": 1.0, "jaipur": 1.05, "udaipur": 1.15,
    "manali": 1.1, "shimla": 1.1, "leh": 1.3, "ladakh": 1.3, "ooty": 1.1, "munnar": 1.1, "coorg": 1.1,
    "wayanad": 1.0, "gokarna": 0.95, "hampi": 0.9, "varanasi": 0.95, "rishikesh": 1.0, "andaman": 1.4,
}


def cost_index(name: str | None) -> float:
    n = (name or "").lower()
    for k, v in COST_INDEX.items():
        if k in n:
            return v
    return 1.0


# ---- last mile / ride hailing ----
def ride_hail(km: float, city: str | None, *, night: bool = False) -> dict[str, int]:
    ci = cost_index(city)
    surge = 1.25 if night else 1.0
    bike = max(30, 15 + 8.0 * km) * ci * surge
    auto = max(40, 30 + 15.0 * km) * ci * surge
    mini = max(110, 60 + 14.0 * km) * ci * surge
    sedan = max(150, 80 + 17.0 * km) * ci * surge
    out = {"rapido_bike": bike, "auto": auto, "cab_mini": mini, "cab_sedan": sedan}
    res: dict[str, int] = {}
    for k, v in out.items():
        bl, _ = memory.blend("fare", f"ridehail:{(city or 'x').lower()}:{k}:per_trip_{round(km)}km", v)
        res[k] = int(round(bl / 5.0) * 5)
    return res


# ---- intercity bus ----
BUS_TYPES = {
    "govt_ordinary": {"label": "State bus (ordinary)", "per_km": 1.35, "min": 120, "comfort": 1},
    "govt_semi_deluxe": {"label": "State semi-deluxe", "per_km": 1.7, "min": 180, "comfort": 2},
    "ac_seater": {"label": "AC seater (Volvo)", "per_km": 2.4, "min": 300, "comfort": 3},
    "nonac_sleeper": {"label": "Non-AC sleeper (private)", "per_km": 2.5, "min": 400, "comfort": 3},
    "ac_sleeper": {"label": "AC sleeper (private Volvo/Scania)", "per_km": 3.4, "min": 600, "comfort": 4},
}


def bus_fares(km: float, route_key: str, *, weekend: bool = False, mult: float | None = None, market: dict | None = None) -> list[dict]:
    """Fare per seat by bus class. `market` (live web fares) recalibrates the model to what booking
    sites show today; `mult` applies season / weekday / holiday pricing for the travel date."""
    m = mult if mult is not None else (1.2 if weekend else 1.0)
    model = {code: max(t["min"], t["per_km"] * km) for code, t in BUS_TYPES.items()}
    scale = {code: 1.0 for code in model}
    if market and market.get("cheapest"):
        clamp = lambda x: max(0.55, min(1.9, x))  # noqa: E731
        f_cheap = clamp(market["cheapest"] / model["govt_ordinary"])
        f_typ = clamp(market["typical"] / ((model["nonac_sleeper"] + model["ac_seater"]) / 2))
        scale = {"govt_ordinary": f_cheap, "govt_semi_deluxe": (f_cheap + f_typ) / 2, "ac_seater": f_typ, "nonac_sleeper": f_typ, "ac_sleeper": f_typ}
    out = []
    for code, t in BUS_TYPES.items():
        v = model[code] * scale[code]
        if market:
            if code == "ac_sleeper" and market.get("premium"):
                v = min(max(v, market["typical"] * 1.35), market["premium"])
            bl, basis = v, market.get("basis", "web fares")
            memory.record("fare", f"bus:{route_key}:{code}", v, source="web-calibrated", confidence=0.6)
        else:
            bl, basis = memory.blend("fare", f"bus:{route_key}:{code}", v)
        out.append({"type": code, "label": t["label"], "fare": int(round(bl * m / 10) * 10), "comfort": t["comfort"], "basis": basis})
    out.sort(key=lambda b: b["fare"])
    return out


# ---- flights ----
def flight_fare(km: float, days_ahead: int, origin: str, dest: str, *, mult: float = 1.0, market: dict | None = None) -> dict:
    if market and market.get("typical"):
        # fares seen today are for the next few days; booking further ahead is usually a bit cheaper
        base = market["typical"] * (0.88 if days_ahead > 30 else 0.95 if days_ahead > 14 else 1.0 if days_ahead > 3 else 1.25)
        v = base * mult
        return {"fare": int(round(v / 50) * 50), "basis": market.get("basis", "web fares"), "live": True,
                "range": [int(min(market.get("lowest") or v, v) * 0.95 / 50) * 50, int(v * 1.35 / 50) * 50]}
    base = 1900 + 4.1 * km if km < 1200 else 2600 + 3.4 * km
    base *= mult
    if days_ahead <= 2:
        base *= 1.6
    elif days_ahead <= 6:
        base *= 1.3
    elif days_ahead <= 14:
        base *= 1.1
    bl, basis = memory.blend("fare", f"flight:{origin.lower()}>{dest.lower()}", base)
    return {"fare": int(round(bl / 50) * 50), "basis": basis, "range": [int(bl * 0.8 / 50) * 50, int(bl * 1.35 / 50) * 50]}


# ---- rentals ----
RENTALS = {
    "scooty": {"label": "Scooty 110–125cc (Activa/Jupiter)", "per_day": 450, "mileage": 45, "deposit": 1000, "km_limit": 150, "extra_km": 3, "two_wheeler": True},
    "bike_150": {"label": "Bike 150–160cc (Pulsar/FZ)", "per_day": 750, "mileage": 40, "deposit": 1500, "km_limit": 200, "extra_km": 4, "two_wheeler": True},
    "bike_350": {"label": "Bike 350cc (Classic/Himalayan)", "per_day": 1300, "mileage": 32, "deposit": 2500, "km_limit": 250, "extra_km": 5, "two_wheeler": True},
    "hatchback": {"label": "Self-drive hatchback (Swift/i20)", "per_day": 1700, "mileage": 16, "deposit": 3000, "km_limit": 250, "extra_km": 8, "two_wheeler": False},
    "suv": {"label": "Self-drive SUV (Creta/Brezza)", "per_day": 3000, "mileage": 12, "deposit": 5000, "km_limit": 250, "extra_km": 12, "two_wheeler": False},
}


def rental_cost(kind: str, days: int, total_km: float, petrol: float, city: str | None, *, mult: float = 1.0,
                live_per_day: int | None = None, live_basis: str = "") -> dict:
    r = RENTALS[kind]
    ci = cost_index(city)
    if live_per_day:
        # advertised "from" rates skew low; never go below 75% of the calibrated model
        per_day, basis = min(max(float(live_per_day), r["per_day"] * ci * 0.75), r["per_day"] * ci * 1.8), live_basis or "rental shops online"
    else:
        per_day, basis = memory.blend("fare", f"rental:{(city or 'x').lower()}:{kind}:per_day", r["per_day"] * ci)
    per_day *= mult
    rent = per_day * days
    extra = max(0.0, total_km - r["km_limit"] * days) * r["extra_km"]
    fuel = total_km / r["mileage"] * petrol
    return {
        "kind": kind,
        "label": r["label"],
        "days": days,
        "per_day": int(per_day),
        "rent": int(rent),
        "extra_km_charge": int(extra),
        "fuel": int(fuel),
        "litres": round(total_km / r["mileage"], 1),
        "deposit_refundable": r["deposit"],
        "total": int(rent + extra + fuel),
        "basis": basis,
    }


# ---- stay & food ----
STAY_TIERS = {
    "hostel": {"label": "Hostel dorm bed", "per_night": 650, "per": "person"},
    "budget": {"label": "Budget room / homestay", "per_night": 1300, "per": "room"},
    "mid": {"label": "Mid-range resort / 3★", "per_night": 2800, "per": "room"},
    "premium": {"label": "Premium resort / treehouse", "per_night": 6500, "per": "room"},
}


def stay_cost(tier: str, nights: int, travellers: int, dest: str, *, weekend_nights: int = 0, mult: float | None = None,
              live_per_night: int | None = None, live_basis: str = "") -> dict:
    """Stay cost. `live_per_night` = today's web price for this tier (already season-adjusted to the
    trip month); `mult` = average season/weekend/holiday multiplier over the trip's nights."""
    t = STAY_TIERS[tier]
    ci = cost_index(dest)
    if live_per_night:
        pn, basis = float(live_per_night), live_basis or "web prices"
        memory.record("price", f"stay:{dest.lower()}:{tier}", live_per_night, source="web", confidence=0.6)
    else:
        pn, basis = memory.blend("price", f"stay:{dest.lower()}:{tier}", t["per_night"] * ci)
    m = mult if mult is not None else (1 + 0.2 * weekend_nights / max(nights, 1))
    pn_trip = pn * m
    rooms = travellers if t["per"] == "person" else max(1, -(-travellers // 2))
    total = pn_trip * rooms * nights
    return {"tier": tier, "label": t["label"], "per_night": int(pn_trip), "base_per_night": int(pn), "units": rooms, "nights": nights,
            "total": int(total), "basis": basis}


FOOD_PER_DAY = {"budget": 450, "mid": 750, "premium": 1400}


def food_cost(tier: str, days: int, travellers: int, dest: str, *, mult: float = 1.0) -> dict:
    ci = cost_index(dest)
    pd, basis = memory.blend("price", f"food:{dest.lower()}:{tier}", FOOD_PER_DAY[tier] * ci)
    pd *= mult
    return {"tier": tier, "per_person_day": int(pd), "total": int(pd * days * travellers), "basis": basis}



# Paid add-ons the listings leave out (approximate; checked against several 2025 sources).
# per_vehicle + seats: split across the group; group: charged once per trip even if several places need it.
PLACE_EXTRAS = [
    (re.compile(r"\bmandal ?patt?i\b", re.I), {"per_vehicle": 2000, "seats": 6,
     "label": "Hired jeep from the Abbey Falls road junction: about ₹2,000 per jeep (up to 6), the last rough stretch is jeep-only."}),
    (re.compile(r"\bdudh ?sagar\b", re.I), {"pp": 650,
     "label": "Forest jeep from Kulem: about ₹650 per person with forest entry and the compulsory life jacket."}),
    (re.compile(r"\b(?:nubra|pangong|khardung|tso ?moriri|tso ?kar|turtuk|hanle|chang ?la|diskit|hunder)\b", re.I), {"pp": 400, "per_day_pp": 20, "group": "ladakh",
     "label": "Ladakh environment fee: about ₹400 per person once, plus ₹20 per person per day (pay online at lahdclehpermit.in, carry printouts)."}),
    (re.compile(r"\bgulmarg gondola|\bgondola\b.*\bgulmarg\b", re.I), {"pp": 810,
     "label": "Gondola phase 1: about ₹810 per person (phase 2 is about ₹1,010 more); book online early in season."}),
]


def place_extra(name: str, travellers: int, days: int = 1) -> dict | None:
    """Per-person extra cost for a place, with the reason, or None."""
    for rx, x in PLACE_EXTRAS:
        if rx.search(name or ""):
            n = max(1, int(travellers or 1))
            if x.get("per_vehicle"):
                pp = x["per_vehicle"] * -(-n // x["seats"]) / n
            else:
                pp = x.get("pp", 0) + x.get("per_day_pp", 0) * max(1, days)
            return {"inr_pp": int(round(pp / 10.0) * 10), "label": x["label"], "group": x.get("group")}
    return None
