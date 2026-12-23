"""Live web prices: real bus operators/fares, real flights with times/fares, real hotels with nightly
prices. Each source is cached (prices move daily, not by the minute) and every figure found is
recorded in the knowledge store so the cost models learn from it.

Sources:
  buses   → Google results (Serper) for redBus / AbhiBus / MakeMyTrip / Goibibo / FlixBus route pages
  flights → Cleartrip flight-schedule pages (server-rendered list of flights, times and lowest fares);
            backup: Google snippet "flights start from ₹X"
  hotels  → Holidify "hotels-where-to-stay" pages (hotel, stars, guest rating, area, price/night)
"""
from __future__ import annotations

import html as H
import re
import statistics

from .. import memory
from ..http import http

UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36",
      "Accept-Language": "en-IN,en;q=0.9"}

CITY_SLUGS = {
    "bengaluru": ["bangalore"], "bangalore": ["bangalore"], "new delhi": ["new-delhi", "delhi"], "delhi": ["new-delhi", "delhi"],
    "kozhikode": ["calicut", "kozhikode"], "calicut": ["calicut"], "thiruvananthapuram": ["trivandrum", "thiruvananthapuram"],
    "mangaluru": ["mangalore"], "mangalore": ["mangalore"], "mysuru": ["mysore"], "kochi": ["kochi", "cochin"], "cochin": ["cochin"],
    "mumbai": ["mumbai"], "chennai": ["chennai"], "kolkata": ["kolkata"], "hyderabad": ["hyderabad"], "pune": ["pune"],
    "goa": ["goa"], "leh": ["leh"], "bagdogra": ["bagdogra"], "varanasi": ["varanasi"], "port blair": ["port-blair"],
    "vadodara": ["vadodara", "baroda"], "puducherry": ["pondicherry"], "prayagraj": ["allahabad", "prayagraj"],
    "hubballi": ["hubli"], "hubli": ["hubli"], "belagavi": ["belgaum"], "visakhapatnam": ["visakhapatnam", "vizag"],
    "bhubaneswar": ["bhubaneswar"], "guwahati": ["guwahati"], "srinagar": ["srinagar"], "kullu": ["kullu"], "dehradun": ["dehradun"],
}


def _text(html: str) -> str:
    s = re.sub(r"<(script|style)\b.*?</\1>", " ", html, flags=re.S | re.I)
    s = re.sub(r"<[^>]+>", " ", s)
    return re.sub(r"\s+", " ", H.unescape(s))


def _num(s: str) -> int:
    return int(re.sub(r"[^\d]", "", s) or 0)


def _slugs(city: str) -> list[str]:
    c = (city or "").lower().strip()
    if c in CITY_SLUGS:
        return CITY_SLUGS[c]
    return [re.sub(r"[^a-z0-9]+", "-", c).strip("-")]


# ---------------------------------------------------------------- buses
PRICE_RE = re.compile(r"(?:₹|INR|Rs\.?)\s?(\d{1,2},?\d{3}|\d{3})(?:\.\d+)?", re.I)


async def bus_quotes(origin: str, dest: str) -> dict | None:
    """Market bus fares between two cities from booking-site snippets."""
    from .reviews import _serper, _tavily

    key = f"{origin.lower()}>{dest.lower()}"
    q = f"{origin} to {dest} bus ticket price"
    hits = await _serper(q, 10) or await _tavily(q, 8)
    if not hits:
        return None
    starts, ranges_hi, operators, sources = [], [], [], []
    for h in hits:
        url, snip = h.get("url", ""), h.get("snippet", "")
        low = snip.lower()
        if not any(s in url for s in ("redbus", "abhibus", "makemytrip", "goibibo", "flixbus", "intrcity", "cleartrip", "paytm", "ixigo", "ksrtc", "zingbus", "easemytrip")):
            continue
        if any(w in low for w in ("flight", "train ticket", "cab fare")) and "bus" not in low:
            continue
        prices = []
        for m in PRICE_RE.finditer(snip):
            before, after = snip[max(0, m.start() - 22): m.start()].lower(), snip[m.end(): m.end() + 14].lower()
            if re.search(r"\b(off|cashback|discount|instant|save|extra)\b", after) or re.search(r"(up to|upto|get|save|flat|min(imum)? (bus )?ticket fare of|offer)\s*$", before.strip()) or "off on" in after:
                continue  # coupon / offer text, not a fare
            prices.append(_num(m.group(1)))
        prices = [p for p in prices if 150 <= p <= 12000 and p not in (450,)]  # 450 = redBus "min fare for offer" boilerplate
        if not prices:
            continue
        dkey = re.sub(r"[^a-z]", "", dest.lower().split()[0])[:6]
        if dkey and dkey not in re.sub(r"[^a-z]", "", (url + snip).lower()):
            continue  # a generic "buses to Bangalore from ₹200" page, not this route
        host = re.sub(r"^https?://(www\.)?", "", url).split("/")[0]
        op = re.search(r"price for (.+?) (?:Bengaluru|Bangalore|from|to)\b", snip)
        if op and "operator" in url:
            operators.append({"name": op.group(1).strip()[:40], "from": prices[0], "url": url})
        else:
            starts.append(min(prices))
            if len(prices) > 1:
                ranges_hi.append(max(prices))
        sources.append({"host": host, "url": url})
    allp = starts + [o["from"] for o in operators]
    if not allp:
        return None
    srt = sorted(allp)
    cheapest = srt[1] if len(srt) >= 4 else srt[0]  # one site's teaser fare is not a real seat
    typical = int(statistics.median(allp))
    premium = int(statistics.median(ranges_hi)) if ranges_hi else max(allp)
    premium = min(premium, max(typical * 3, 2500))
    memory.record("fare", f"bus:{key}:market_min", cheapest, source="web", confidence=0.7)
    memory.record("fare", f"bus:{key}:market_typical", typical, source="web", confidence=0.7)
    return {"cheapest": cheapest, "typical": typical, "premium": premium, "operators": operators[:6],
            "sources": sources[:5], "n": len(allp), "basis": f"web fares from {len({s['host'] for s in sources})} booking sites"}


# ---------------------------------------------------------------- flights
ROW_RE = re.compile(
    r"([A-Z][A-Za-z]+(?: [A-Z][A-Za-z]+){0,3})\s+([0-9A-Z]{2}-\d{2,4})(?:\s*,\s*[0-9A-Z]{2}-\d{2,4})*\s+(\d{2}:\d{2})\s+(\d{1,2}h \d{1,2}m)\s+"
    r"(Non-stop|\d+ stops?)\s+(\d{2}:\d{2})\s+₹\s*₹?\s?([\d,]+)")


async def flight_quotes(o_city: str, d_city: str) -> dict | None:
    """Real flights (airline, number, times, stops) with Cleartrip's current lowest fare."""
    for a in _slugs(o_city):
        for b in _slugs(d_city):
            url = f"https://www.cleartrip.com/flight-schedule/{a}-{b}-flights.html"
            html = await http.get_text(url, ttl=12 * 3600, headers=UA)
            if not html or "Departure" not in html:
                continue
            t = _text(html)
            rows, seen = [], set()
            for m in ROW_RE.finditer(t):
                airline, no, dep, dur, stops, arr, fare = m.groups()
                airline = re.sub(r"^(?:Details|Book Flight|Flight|Seats|Refundable|Partial Refundable|Flat \d+% off on Seats)\s+", "", airline).strip()
                airline = re.sub(r"^.*\b(?:Seats|Refundable|Details)\s+", "", airline).strip()
                airport = None
                am = re.match(r"(.*?\b(?:Airport|International|Intl))\s+(.+)$", airline)
                if am:
                    airport, airline = am.group(1).strip(), am.group(2).strip()
                if (no, dep) in seen:
                    continue
                seen.add((no, dep))
                hh, mm = re.match(r"(\d+)h (\d+)m", dur).groups()
                rows.append({"airline": airline, "airport": airport, "flight": no, "dep": dep, "arr": arr, "duration": dur,
                             "duration_h": round(int(hh) + int(mm) / 60, 2), "stops": stops, "fare": _num(fare)})
            m = re.search(r"start from @₹\s?([\d,]+)", t)
            lowest = _num(m.group(1)) if m else (min((r["fare"] for r in rows), default=0))
            if not rows and not lowest:
                continue
            nonstop = [r for r in rows if r["stops"] == "Non-stop" and r["duration_h"] <= 4.5]
            sane = nonstop or [r for r in rows if r["duration_h"] <= 9] or rows
            fs = sorted(r["fare"] for r in sane)
            typical = fs[len(fs) // 4] if fs else lowest  # people book the cheaper sensible flights: 25th percentile
            memory.record("fare", f"flight:{o_city.lower()}>{d_city.lower()}:web_lowest", lowest, source="cleartrip", confidence=0.8)
            return {"lowest": lowest, "typical": typical, "flights": sorted(sane, key=lambda r: r["fare"])[:8],
                    "nonstop": bool(nonstop), "url": url, "basis": "Cleartrip schedule (fares seen today)"}
    # backup: a Google snippet
    from .reviews import _serper

    hits = await _serper(f"{o_city} to {d_city} flight ticket price cheapest", 6)
    vals = []
    for h in hits:
        if "flight" in (h.get("snippet", "") + h.get("title", "")).lower():
            vals += [p for p in (_num(x.group(1)) for x in PRICE_RE.finditer(h["snippet"])) if 1500 <= p <= 40000]
    if vals:
        lo = min(vals)
        return {"lowest": lo, "typical": int(statistics.median(vals)), "flights": [], "nonstop": None, "url": hits[0]["url"],
                "basis": "Google results for fares (no schedule found)"}
    return None


# ---------------------------------------------------------------- hotels


async def usd_inr() -> float:
    """Today's USD→INR rate (free, no key), cached for a day; 88 if the service is down."""
    j = await http.get_json("https://open.er-api.com/v6/latest/USD", ttl=24 * 3600)
    try:
        v = float(((j or {}).get("rates") or {}).get("INR") or 0)
    except (TypeError, ValueError):
        v = 0
    return v if 60 < v < 150 else 88.0


async def _hotels_via_tavily(url: str, slug: str) -> dict | None:
    """Fallback when Holidify blocks the server's IP (cloud hosts): Tavily fetches the page for us."""
    import os

    from .reviews import _budget_ok, _spend

    key = os.getenv("TAVILY_API_KEY", "").strip()
    if not key or not _budget_ok("tavily"):
        return None
    r = await http.request("POST", "https://api.tavily.com/extract", json_body={"urls": [url], "format": "markdown", "extract_depth": "basic"},
                           headers={"Authorization": f"Bearer {key}"}, ttl=24 * 3600, timeout=60, retries=1)
    if r is None or r.status_code != 200:
        return None
    if not r.extensions.get("from_cache"):
        _spend("tavily")
    try:
        md = ((r.json().get("results") or [{}])[0].get("raw_content")) or ""
    except Exception:  # noqa: BLE001
        return None
    rate = await usd_inr()
    out = []
    for block in re.split(r"(?m)^###\s+\d+\.\s+", md)[1:]:
        lines = [x.strip() for x in block.splitlines() if x.strip() and not x.strip().startswith("![")]
        if not lines:
            continue
        name = lines[0][:70]
        m = re.search(r"(₹|\$)\s?([\d,]+(?:\.\d+)?)\s*\n?\s*onwards", block)
        if not m:
            continue
        v = float(m.group(2).replace(",", ""))
        price = int(round(v * rate if m.group(1) == "$" else v))
        area = next((x for x in lines[1:4] if re.search(r"\bfrom\b|\bnear\b|\bkm", x, re.I)), "")
        rev = re.search(r"\(([\d,]+)\s*reviews?\)", block)
        if 300 <= price <= 150000:
            out.append({"name": name, "area": area[:60], "stars": 0, "rating": None, "reviews": _num(rev.group(1)) if rev else 0, "price": price})
    if not out:
        return None
    for h in out:
        memory.record("price", f"hotel:{slug}:{h['name'][:40].lower()}", h["price"], source="holidify via tavily", confidence=0.6)
    return {"hotels": out, "url": url, "basis": "Holidify hotel list (prices seen today)"}


async def hotel_quotes(slug: str) -> dict | None:
    """Hotels with price/night, stars, guest rating and area from Holidify (Agoda-fed)."""
    url = f"https://www.holidify.com/places/{slug}/hotels-where-to-stay.html"
    html = await http.get_text(url, ttl=24 * 3600, headers=UA)
    if not html or "content-card-footer" not in html:
        return await _hotels_via_tavily(url, slug)
    parts = re.split(r'<div class="content-card-footer"', html)
    out = []
    for i in range(len(parts) - 1):
        tail = parts[i][-9000:]
        pm = re.search(r'class="price[^"]*">\s*(?:&#8377;|₹)\s*([\d,]+)', parts[i + 1][:1500])
        names = re.findall(r'<h3[^>]*>(.*?)</h3>', tail, re.S)
        if not pm or not names:
            continue
        name = re.sub(r"^\s*\d+\.\s*", "", _text(names[-1])).strip()
        area = [a.strip() for a in re.findall(r'</span>([^<]{3,80})</p>', tail) if a.strip()]
        rating = re.findall(r'rating-badge[^>]*>\s*<b>([\d.]+)</b>', tail)
        reviews = re.findall(r'\(\s*([\d,]+)\s*reviews?\s*\)', tail)
        price = _num(pm.group(1))
        if name and 300 <= price <= 150000:
            out.append({"name": name[:70], "area": (area[0] if area else "")[:60], "stars": tail[tail.rfind("<h3"):].count("icon-filled-star"),
                        "rating": float(rating[-1]) if rating else None, "reviews": _num(reviews[-1]) if reviews else 0, "price": price})
    if not out:
        return await _hotels_via_tavily(url, slug)
    for h in out:
        memory.record("price", f"hotel:{slug}:{h['name'][:40].lower()}", h["price"], source="holidify", confidence=0.7)
    return {"hotels": out, "url": url, "basis": "Holidify hotel list (prices seen today)"}


def tier_of(price: int) -> str:
    return "budget" if price < 2200 else "mid" if price < 5500 else "premium"


def tier_prices(hq: dict | None) -> dict[str, dict]:
    """Median nightly price + example hotels per tier."""
    if not hq:
        return {}
    by: dict[str, list[dict]] = {}
    for h in hq["hotels"]:
        by.setdefault(tier_of(h["price"]), []).append(h)
    out = {}
    for t, hs in by.items():
        hs.sort(key=lambda h: (-(h.get("rating") or 0) * min(1, (h.get("reviews") or 0) / 30), h["price"]))
        out[t] = {"median": int(statistics.median(h["price"] for h in hs)), "n": len(hs), "examples": hs[:4]}
    return out


# ---------------------------------------------------------------- rentals
RENT_QUERY = {
    "scooty": ("scooty rent in {city} per day price", 180, 1500),
    "bike_350": ("Royal Enfield bike rent in {city} per day price", 450, 4000),
    "hatchback": ("self drive car rental {city} per day price", 700, 7000),
}
PER_DAY_RE = re.compile(r"(?:₹|INR|Rs\.?)\s?(\d{1,2},?\d{3}|\d{3})(?:\.\d+)?\s*(?:/-)?\s*(?:/\s*day|per day|a day|/day|daily)?", re.I)


async def rental_quotes(city: str, kind: str) -> dict | None:
    """What rental shops in a town advertise per day (scooty / 350cc bike / self-drive car)."""
    from .reviews import _serper

    if kind not in RENT_QUERY or not city:
        return None
    q, lo, hi = RENT_QUERY[kind]
    hits = await _serper(q.format(city=city), 10)
    ckey = re.sub(r"[^a-z]", "", city.lower().split()[0])[:5]
    vals, sources = [], []
    for h in hits:
        url, snip = h.get("url", ""), h.get("snippet", "")
        if ckey and ckey not in re.sub(r"[^a-z]", "", (url + h.get("title", "") + snip).lower()):
            continue
        if any(w in snip.lower() for w in ("deposit of", "security deposit", "fine", "damage", "per month", "monthly", "weekly")) and "day" not in snip.lower():
            continue
        found = []
        for m in PER_DAY_RE.finditer(snip):
            ctx = snip[max(0, m.start() - 40): m.end() + 25].lower()
            if re.search(r"deposit|fine|late|damage|month|week|km\b|per km|off\b|cashback|starting from ₹1[05],000", ctx):
                continue
            v = _num(m.group(1))
            if lo <= v <= hi:
                found.append(v)
        if kind == "scooty":  # "Activa 600/day" style without a rupee sign
            found += [int(x) for x in re.findall(r"(?:activa|jupiter|dio|access|scooty|scooter)[^.\d]{0,20}?(\d{3})\s*/\s*day", snip, re.I) if lo <= int(x) <= hi]
        if found:
            vals.append(min(found))
            sources.append(re.sub(r"^https?://(www\.)?", "", url).split("/")[0])
    if len(vals) < 2:
        return None
    vals.sort()
    # shops advertise their cheapest model/season; a decent vehicle on your dates sits above the median
    typical = int(statistics.median(vals))  # the calibrated model sets a floor for "from" prices (fares.rental_cost)
    memory.record("fare", f"rental:{city.lower()}:{kind}:web_per_day", typical, source="web", confidence=0.65)
    return {"kind": kind, "from": vals[0], "typical": typical, "n": len(vals), "sources": sources[:5],
            "basis": f"rental shops online ({len(set(sources))} sites)"}
