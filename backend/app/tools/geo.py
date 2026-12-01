"""Geocoding and geometry helpers.

Forward lookups go through a chain so one blocked provider never stops planning:
Open-Meteo geocoding (GeoNames, fast, no key) -> Nominatim (OSM) -> Photon -> Wikipedia coordinates.
Reverse lookups: BigDataCloud (free client endpoint) -> Nominatim.
Providers that error out are skipped for an hour; results and genuine misses are cached.
"""
from __future__ import annotations

import math
import re
import time
from typing import Any

from ..http import http
from .. import memory

INDIA_BBOX = (68.0, 6.0, 97.5, 37.5)
# Nominatim's usage policy asks for an honest application user agent (no personal details here).
NOMINATIM_HEADERS = {"User-Agent": "TravelBuddy/0.2 (personal non-commercial trip planner; +https://meta.wikimedia.org/wiki/User-Agent_policy)"}


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def bearing_deg(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dl = math.radians(lon2 - lon1)
    x = math.sin(dl) * math.cos(p2)
    y = math.cos(p1) * math.sin(p2) - math.sin(p1) * math.cos(p2) * math.cos(dl)
    return (math.degrees(math.atan2(x, y)) + 360) % 360


def _blocked(provider: str) -> bool:
    return (memory.kv_get(f"geo_blocked:{provider}", 0) or 0) > time.time()


def _block(provider: str, seconds: int = 3600) -> None:
    memory.kv_set(f"geo_blocked:{provider}", time.time() + seconds)


# ---------------- providers ----------------

OM_TYPES = {"PPLC": "city", "PPLA": "city", "PPLA2": "city", "PPLA3": "town", "PPLA4": "town", "PPL": "town", "PPLX": "suburb",
            "ADM1": "administrative", "ADM2": "administrative", "ADM3": "administrative"}


async def _open_meteo(name: str, count: int = 8) -> list[dict] | None:
    if _blocked("open_meteo"):
        return None
    r = await http.request("GET", "https://geocoding-api.open-meteo.com/v1/search",
                           params={"name": name, "count": count, "countryCode": "IN", "language": "en"},
                           ttl=30 * 86400, timeout=8, retries=1)
    if r is None or r.status_code != 200:
        _block("open_meteo", 900)
        return None
    try:
        res = r.json().get("results") or []
    except Exception:  # noqa: BLE001
        return None
    out = []
    for x in res:
        out.append({
            "name": x.get("name"),
            "display_name": ", ".join(v for v in [x.get("name"), x.get("admin3") if x.get("admin3") != x.get("name") else None, x.get("admin2"), x.get("admin1"), "India"] if v),
            "lat": float(x["latitude"]), "lon": float(x["longitude"]),
            "type": OM_TYPES.get(x.get("feature_code", ""), (x.get("feature_code") or "").lower()),
            "category": "place",
            "city": x.get("admin3") or x.get("name"),
            "district": x.get("admin2"),
            "state": x.get("admin1"),
            "country": "India",
            "importance": math.log10((x.get("population") or 0) + 10) / 8,
            "source": "open-meteo",
        })
    return out


def _clean_nominatim(p: dict) -> dict:
    addr = p.get("address", {}) or {}
    city = addr.get("city") or addr.get("town") or addr.get("village") or addr.get("county") or addr.get("state_district")
    return {
        "name": p.get("name") or (p.get("display_name", "").split(",")[0]),
        "display_name": p.get("display_name", ""),
        "lat": float(p["lat"]), "lon": float(p["lon"]),
        "type": p.get("type"), "category": p.get("class"),
        "city": city, "district": addr.get("state_district") or addr.get("county"),
        "state": addr.get("state"), "country": addr.get("country"),
        "importance": p.get("importance", 0), "source": "nominatim",
    }


async def _nominatim(q: str, limit: int) -> list[dict] | None:
    if _blocked("nominatim"):
        return None
    r = await http.request("GET", "https://nominatim.openstreetmap.org/search",
                           params={"q": q, "format": "jsonv2", "limit": limit, "addressdetails": 1, "countrycodes": "in"},
                           headers=NOMINATIM_HEADERS, ttl=30 * 86400, timeout=8, retries=0)
    if r is None or r.status_code != 200:
        _block("nominatim")  # throttled or down: leave it alone for an hour
        return None
    try:
        data = r.json()
    except Exception:  # noqa: BLE001
        _block("nominatim")
        return None
    return [_clean_nominatim(p) for p in data] if isinstance(data, list) else None


async def _photon(q: str, limit: int) -> list[dict] | None:
    if _blocked("photon"):
        return None
    r = await http.request("GET", "https://photon.komoot.io/api/", params={"q": q, "limit": limit, "lat": 20.6, "lon": 78.9},
                           ttl=30 * 86400, timeout=5, retries=0)
    if r is None or r.status_code != 200:
        _block("photon")
        return None
    out = []
    try:
        feats = r.json().get("features", [])
    except Exception:  # noqa: BLE001
        return None
    for f in feats:
        pr = f.get("properties", {})
        if pr.get("countrycode", "IN") != "IN":
            continue
        lon, lat = f["geometry"]["coordinates"]
        out.append({"name": pr.get("name") or q, "display_name": ", ".join(x for x in [pr.get("name"), pr.get("city"), pr.get("state"), "India"] if x),
                    "lat": lat, "lon": lon, "type": pr.get("osm_value"), "category": pr.get("osm_key"), "city": pr.get("city"),
                    "district": pr.get("county"), "state": pr.get("state"), "country": "India", "importance": 0, "source": "photon"})
    return out


# ---------------- public API ----------------

STRIP_TOKENS = re.compile(r"\b(sector|phase|stage|block|main|cross|road|rd|street|st|layout|nagar|colony|\d+(st|nd|rd|th)?)\b", re.I)


def _matches_context(c: dict, ctx: str) -> bool:
    ctx = ctx.lower()
    for v in (c.get("state"), c.get("district"), c.get("city")):
        v = (v or "").lower()
        if v and (v in ctx or ctx in v):
            return True
    return False


async def geocode(query: str, *, limit: int = 1, india_only: bool = True, _depth: int = 0) -> list[dict]:
    """Return geocoded candidates (best first). Cached so repeated lookups cost nothing."""
    q = " ".join(query.split())
    if not q:
        return []
    ck = f"geo2:{q.lower()}:{limit}"
    cached = memory.kv_get(ck)
    if cached:
        return cached
    miss = memory.kv_get("miss:" + ck)
    if miss and time.time() - float(miss) < 6 * 3600:
        return []
    parts = [p.strip() for p in q.split(",") if p.strip()]
    head, context = parts[0], ", ".join(p for p in parts[1:] if p.lower() != "india")
    answered = False  # did any provider answer (even with nothing)?

    async def by_open_meteo(name: str) -> list[dict]:
        nonlocal answered
        cands = await _open_meteo(name)
        if cands is None:
            return []
        answered = True
        if cands and context:
            near = [c for c in cands if _matches_context(c, context)]
            if not near and _depth < 2:
                ref = await geocode(context, limit=1, _depth=_depth + 1)
                if ref:
                    near = sorted((c for c in cands if haversine_km(c["lat"], c["lon"], ref[0]["lat"], ref[0]["lon"]) < 80),
                                  key=lambda c: haversine_km(c["lat"], c["lon"], ref[0]["lat"], ref[0]["lon"]))
            cands = near
        return cands

    out = await by_open_meteo(head)
    if not out:
        n = await _nominatim(q, max(limit, 3))
        if n is not None:
            answered = True
            out = n
    if not out:
        p = await _photon(q, max(limit, 3))
        if p is not None:
            answered = True
            out = p
    if not out and len(head.split()) > 1:
        # "HSR Layout Sector 2" -> "HSR": street-level words rarely exist in gazetteers
        short = " ".join(STRIP_TOKENS.sub(" ", head).split())
        if short and short.lower() != head.lower():
            out = await by_open_meteo(short)
    out = out[:limit] if limit else out
    if out:
        memory.kv_set(ck, out)
    elif answered:
        memory.kv_set("miss:" + ck, time.time())
    return out


# popular names -> names the gazetteers know
ALIASES = {
    "coorg": "Kodagu", "ooty": "Udhagamandalam", "pondicherry": "Puducherry", "pondy": "Puducherry", "alleppey": "Alappuzha",
    "cochin": "Kochi", "bombay": "Mumbai", "calcutta": "Kolkata", "madras": "Chennai", "trivandrum": "Thiruvananthapuram",
    "mysore": "Mysuru", "mangalore": "Mangaluru", "kodai": "Kodaikanal", "vizag": "Visakhapatnam", "benares": "Varanasi",
    "banaras": "Varanasi", "gurgaon": "Gurugram", "chikmagalur": "Chikkamagaluru", "baroda": "Vadodara",
    "poona": "Pune", "simla": "Shimla", "kasol": "Kasol, Himachal Pradesh", "spiti": "Kaza, Himachal Pradesh", "ladakh": "Leh",
}

AREA_TYPES = {"suburb", "neighbourhood", "quarter", "residential", "city", "town", "village", "hamlet", "locality", "administrative", "city_district", "county", "state_district"}


async def travel_coords(name: str) -> dict:
    """Coordinates of the destination a traveller means: Wikivoyage first (travel-focused), then Wikipedia."""
    j = await http.get_json("https://en.wikivoyage.org/w/api.php",
                            params={"action": "query", "prop": "coordinates", "titles": name.strip().title(), "redirects": 1, "format": "json"},
                            headers={"User-Agent": "TravelBuddy/0.2 (personal non-commercial trip planner; +https://meta.wikimedia.org/wiki/User-Agent_policy)"},
                            ttl=30 * 86400, timeout=8, retries=1)
    for p in ((j or {}).get("query") or {}).get("pages", {}).values():
        c = (p.get("coordinates") or [None])[0]
        if c:
            return {"title": p.get("title"), "lat": float(c["lat"]), "lon": float(c["lon"])}
    from .places import wikipedia_summary

    w = await wikipedia_summary(name.strip().title())
    return {"title": w.get("title"), "lat": w.get("lat"), "lon": w.get("lon")} if w.get("lat") else {}


async def geocode_one(query: str, *, hint: str | None = None) -> dict | None:
    original_head = query.split(",")[0].strip()
    head = original_head.lower()
    aliased = head in ALIASES
    if aliased:
        query = ALIASES[head] + query[len(query.split(",")[0]):]

    def finish(c: dict | None) -> dict | None:
        if c and aliased:
            c = dict(c, name=original_head.title(), official_name=c.get("name"))
        return c

    cands = await geocode(query, limit=5)
    if "," not in query:
        # A bare name ("Manali", "Coorg") is ambiguous across India; Wikipedia's main article is the place travellers mean.
        w = await travel_coords(original_head)
        if w.get("lat") and 6 <= w["lat"] <= 37.5 and 68 <= w["lon"] <= 97.5:
            near = sorted((c for c in cands if haversine_km(c["lat"], c["lon"], w["lat"], w["lon"]) < 60),
                          key=lambda c: haversine_km(c["lat"], c["lon"], w["lat"], w["lon"]))
            if near:
                return finish(near[0])
            r = await reverse(w["lat"], w["lon"]) or {}
            return finish({**r, "name": w.get("title") or original_head, "lat": w["lat"], "lon": w["lon"],
                           "display_name": ", ".join(v for v in [w.get("title"), r.get("state"), "India"] if v),
                           "type": "wikipedia", "category": "place", "source": "wikipedia"})
    if cands:
        first_word = (query.split(",")[0].strip().lower().split() or [""])[0]
        areas = [c for c in cands if (c.get("type") in AREA_TYPES or c.get("category") in ("place", "boundary"))]
        named = [c for c in areas if first_word and first_word in (c.get("name") or "").lower()]
        if named:
            return finish(named[0])
        named_any = [c for c in cands if first_word and first_word in (c.get("name") or "").lower()]
        if named_any:
            return finish(named_any[0])
        return finish(areas[0] if areas else cands[0])
    if hint:
        cands = await geocode(f"{query}, {hint}", limit=3)
        if cands:
            return finish(cands[0])
    # Wikipedia knows almost every Indian destination and carries coordinates
    from .places import wikipedia_summary

    w = await wikipedia_summary(query.split(",")[0].strip().title())
    if w.get("lat") and 6 <= w["lat"] <= 37.5 and 68 <= w["lon"] <= 97.5:
        r = await reverse(w["lat"], w["lon"]) or {}
        return finish({**r, "name": w.get("title") or query, "lat": w["lat"], "lon": w["lon"],
                       "display_name": r.get("display_name") or w.get("title") or query, "type": "wikipedia", "category": "place"})
    return None


async def reverse(lat: float, lon: float) -> dict | None:
    j = await http.get_json("https://api.bigdatacloud.net/data/reverse-geocode-client",
                            params={"latitude": round(lat, 5), "longitude": round(lon, 5), "localityLanguage": "en"},
                            ttl=30 * 86400, timeout=8, retries=1)
    if j and j.get("countryCode"):
        admin = {a.get("adminLevel"): a.get("name") for a in (j.get("localityInfo") or {}).get("administrative", []) if a.get("adminLevel")}
        city = j.get("city") or j.get("locality")
        return {"name": city or j.get("locality") or "", "display_name": ", ".join(v for v in [j.get("locality"), j.get("city"), j.get("principalSubdivision"), j.get("countryName")] if v),
                "lat": lat, "lon": lon, "type": "locality", "category": "place", "city": city, "district": admin.get(5),
                "state": j.get("principalSubdivision"), "country": j.get("countryName"), "importance": 0, "source": "bigdatacloud"}
    if _blocked("nominatim"):
        return None
    r = await http.request("GET", "https://nominatim.openstreetmap.org/reverse",
                           params={"lat": lat, "lon": lon, "format": "jsonv2", "zoom": 10, "addressdetails": 1},
                           headers=NOMINATIM_HEADERS, ttl=30 * 86400, timeout=8, retries=0)
    if r is None or r.status_code != 200:
        _block("nominatim")
        return None
    try:
        j = r.json()
    except Exception:  # noqa: BLE001
        return None
    return _clean_nominatim(j) if j and "lat" in j else None
