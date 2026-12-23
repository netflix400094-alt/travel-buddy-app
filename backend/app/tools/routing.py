"""Road routing via public OSRM, with a straight-line fallback so planning never stalls."""
from __future__ import annotations

from ..http import http
from .geo import haversine_km

OSRM = "https://router.project-osrm.org"


async def drive(lat1: float, lon1: float, lat2: float, lon2: float, *, steps: bool = False, hilly: bool = False) -> dict:
    """Return {'km', 'hours', 'source', 'geometry'?} for a car route between two points."""
    url = f"{OSRM}/route/v1/driving/{lon1},{lat1};{lon2},{lat2}"
    params = {"overview": "simplified" if steps else "false", "geometries": "geojson", "steps": "false"}
    j = await http.get_json(url, params=params, ttl=7 * 86400)
    if j and j.get("routes"):
        r = j["routes"][0]
        km = r["distance"] / 1000
        # OSRM demo server is optimistic for Indian roads: ~+25% on short/mixed or hill routes; long 4-lane highways
        # (NH48 Bengaluru–Goa/Pune) lose less. Door-to-door averages: ~48 km/h up to 300 km, ~56 km/h by 600 km.
        f = 1.25 if (hilly or km <= 150) else max(1.08, 1.25 - (km - 150) / 350 * 0.17)
        hours = r["duration"] / 3600 * f
        if km > 100:
            floor_kmh = 48 if (hilly or km <= 300) else min(56, 48 + (km - 300) / 300 * 8)
            hours = max(hours, km / floor_kmh)
        out = {"km": round(km, 1), "hours": round(hours, 2), "source": "osrm"}
        if steps and r.get("geometry"):
            out["geometry"] = r["geometry"]["coordinates"]
        return out
    km = haversine_km(lat1, lon1, lat2, lon2) * 1.3
    return {"km": round(km, 1), "hours": round(km / 45, 2), "source": "estimate"}


async def table(points: list[tuple[float, float]]) -> list[list[float]] | None:
    """Pairwise driving distances (km) for clustering/sequencing places. None if OSRM fails."""
    if len(points) < 2:
        return [[0.0]]
    if len(points) > 60:
        points = points[:60]
    coords = ";".join(f"{lon},{lat}" for lat, lon in points)
    j = await http.get_json(
        f"{OSRM}/table/v1/driving/{coords}", params={"annotations": "distance,duration"}, ttl=7 * 86400
    )
    if j and j.get("distances"):
        return [[(d or 0) / 1000 for d in row] for row in j["distances"]]
    return None


def fallback_table(points: list[tuple[float, float]]) -> list[list[float]]:
    return [[haversine_km(a[0], a[1], b[0], b[1]) * 1.3 for b in points] for a in points]
