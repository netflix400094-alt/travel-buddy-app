"""Weather + daylight from Open-Meteo (free, no key). Used for packing, clothing, and ride-safety timing."""
from __future__ import annotations

from datetime import date, datetime, timedelta

from ..http import http


async def forecast(lat: float, lon: float, start: date, days: int) -> dict:
    """Daily forecast for the trip window. Falls back to climate normals when the dates are too far out."""
    today = date.today()
    horizon = today + timedelta(days=15)
    out: dict = {"days": [], "source": "forecast", "summary": ""}
    if start <= horizon:
        end = min(start + timedelta(days=max(days, 1) - 1), horizon)
        j = await http.get_json(
            "https://api.open-meteo.com/v1/forecast",
            params={
                "latitude": lat,
                "longitude": lon,
                "daily": "temperature_2m_max,temperature_2m_min,precipitation_sum,precipitation_probability_max,"
                "sunrise,sunset,weathercode,windspeed_10m_max",
                "timezone": "Asia/Kolkata",
                "start_date": start.isoformat(),
                "end_date": end.isoformat(),
            },
            ttl=3 * 3600,
        )
        d = (j or {}).get("daily")
        if j and j.get("elevation") is not None:
            out["elevation"] = j["elevation"]
        if d:
            for i, dt in enumerate(d["time"]):
                out["days"].append(
                    {
                        "date": dt,
                        "tmax": d["temperature_2m_max"][i],
                        "tmin": d["temperature_2m_min"][i],
                        "rain_mm": d["precipitation_sum"][i],
                        "rain_prob": (d.get("precipitation_probability_max") or [None] * 99)[i],
                        "sunrise": d["sunrise"][i][-5:],
                        "sunset": d["sunset"][i][-5:],
                        "code": d["weathercode"][i],
                        "wind": d["windspeed_10m_max"][i],
                    }
                )
    if not out["days"]:
        # climate normals from the archive API for the same dates last year
        s = start.replace(year=start.year - 1)
        e = s + timedelta(days=max(days, 1) - 1)
        j = await http.get_json(
            "https://archive-api.open-meteo.com/v1/archive",
            params={
                "latitude": lat,
                "longitude": lon,
                "daily": "temperature_2m_max,temperature_2m_min,precipitation_sum,sunrise,sunset",
                "timezone": "Asia/Kolkata",
                "start_date": s.isoformat(),
                "end_date": e.isoformat(),
            },
            ttl=30 * 86400,
        )
        d = (j or {}).get("daily")
        if j and j.get("elevation") is not None and "elevation" not in out:
            out["elevation"] = j["elevation"]
        out["source"] = "climate (same dates last year)"
        if d:
            for i, dt in enumerate(d["time"]):
                out["days"].append(
                    {
                        "date": (datetime.fromisoformat(dt).date().replace(year=start.year)).isoformat(),
                        "tmax": d["temperature_2m_max"][i],
                        "tmin": d["temperature_2m_min"][i],
                        "rain_mm": d["precipitation_sum"][i],
                        "rain_prob": None,
                        "sunrise": (d["sunrise"][i] or "")[-5:],
                        "sunset": (d["sunset"][i] or "")[-5:],
                        "code": None,
                        "wind": None,
                    }
                )
    if out["days"]:
        tmax = max(x["tmax"] for x in out["days"] if x["tmax"] is not None)
        tmin = min(x["tmin"] for x in out["days"] if x["tmin"] is not None)
        rain = sum((x["rain_mm"] or 0) for x in out["days"])
        wet = "rainy" if rain > 10 * len(out["days"]) else "some showers" if rain > 2 * len(out["days"]) else "mostly dry"
        out["summary"] = f"{tmin:.0f}–{tmax:.0f}°C, {wet}"
        out["tmax"], out["tmin"], out["rain_total_mm"] = tmax, tmin, round(rain, 1)
        out["sunrise"] = out["days"][0]["sunrise"]
        out["sunset"] = out["days"][0]["sunset"]
    return out


WMO = {
    0: "clear", 1: "mostly clear", 2: "partly cloudy", 3: "overcast", 45: "fog", 48: "fog",
    51: "light drizzle", 53: "drizzle", 55: "heavy drizzle", 61: "light rain", 63: "rain", 65: "heavy rain",
    80: "showers", 81: "showers", 82: "violent showers", 95: "thunderstorm", 96: "thunderstorm", 99: "thunderstorm",
}
