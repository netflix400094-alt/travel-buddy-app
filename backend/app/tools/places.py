"""Attractions, ratings and destination knowledge.

Primary: Holidify (server-rendered list + per-place JSON-LD ratings, timings, fees).
Backups: Wikivoyage "See/Do" sections, Wikipedia summaries/images, DuckDuckGo site search.
"""
from __future__ import annotations

import asyncio
import json
import re
from html import unescape

from ..http import http

# Wikimedia asks API clients for a descriptive user agent (no personal details here).
WIKI_HEADERS = {"User-Agent": "TravelBuddy/0.2 (personal non-commercial trip planner; +https://meta.wikimedia.org/wiki/User-Agent_policy)"}
from .. import memory
from .geo import geocode, haversine_km
from .reviews import search as web_search

SLUG_FIX = {
    "bengaluru": "bangalore", "bangalore urban": "bangalore", "mysuru": "mysore", "kodagu": "coorg",
    "puducherry": "pondicherry", "thiruvananthapuram": "trivandrum", "kochi": "kochi", "panaji": "goa",
    "north goa": "goa", "south goa": "goa", "idukki": "munnar", "alappuzha": "alleppey", "kozhikode": "kozhikode",
    "ooty": "ooty", "udhagamandalam": "ooty", "shimla": "shimla", "leh": "leh", "ladakh": "ladakh",
    "kasol": "kasol", "varanasi": "varanasi", "benares": "varanasi", "prayagraj": "allahabad", "gokarna": "gokarna",
}


def slugify(name: str) -> str:
    s = name.lower().strip()
    s = SLUG_FIX.get(s, s)
    s = re.sub(r"[^a-z0-9]+", "-", s).strip("-")
    return s


def _jsonld_blocks(html: str) -> list[dict]:
    out = []
    for m in re.finditer(r'<script[^>]+application/ld\+json[^>]*>(.*?)</script>', html, re.S | re.I):
        try:
            j = json.loads(m.group(1).strip())
            out.extend(j if isinstance(j, list) else [j])
        except Exception:  # noqa: BLE001
            continue
    return out


def _strip(html: str) -> str:
    t = re.sub(r"<script.*?</script>|<style.*?</style>", " ", html, flags=re.S | re.I)
    t = re.sub(r"<[^>]+>", " ", t)
    return " ".join(unescape(t).split())


_HOLI_BLOCKED_UNTIL = 0.0


async def holidify_html(url: str, *, ttl: int, marker: str | None = None) -> str | None:
    """Direct fetch only. Holidify blocks many cloud IPs; once it refuses us, stop asking for 30 min
    (the Wikivoyage/LLM fallback takes over) instead of waiting on every page."""
    import time as _t
    global _HOLI_BLOCKED_UNTIL
    if _t.time() < _HOLI_BLOCKED_UNTIL:
        return None
    r = await http.request("GET", url, ttl=ttl, retries=0, timeout=15)
    if r is not None and r.status_code == 200 and len(r.text) > 20000 and (marker is None or marker in r.text):
        return r.text
    if r is None or r.status_code in (403, 429, 503) or (r.status_code == 200 and len(r.text) < 20000):
        _HOLI_BLOCKED_UNTIL = _t.time() + 1800
    return None


async def holidify_list(destination: str, state: str | None = None) -> list[dict]:
    """Ordered list of attractions for a destination from Holidify. Empty list if nothing found."""
    raw = re.sub(r"[^a-z0-9]+", "-", destination.lower().strip()).strip("-")
    candidates = list(dict.fromkeys([raw, slugify(destination)]))
    if state:
        candidates.append(slugify(f"{destination}-{state}"))
    html = None
    used = None
    for slug in candidates:
        url = f"https://www.holidify.com/places/{slug}/sightseeing-and-things-to-do.html"
        txt = await holidify_html(url, ttl=3 * 86400, marker="itemListElement")
        if txt:
            html, used = txt, url
            break
    if html is None:
        # find the right slug through web search
        hits = await web_search(f"site:holidify.com {destination} sightseeing-and-things-to-do", n=5)
        for h in hits:
            m = re.search(r"holidify\.com/places/([a-z0-9-]+)/sightseeing-and-things-to-do", h["url"])
            if m:
                url = f"https://www.holidify.com/places/{m.group(1)}/sightseeing-and-things-to-do.html"
                txt = await holidify_html(url, ttl=3 * 86400, marker="itemListElement")
                if txt:
                    html, used = txt, url
                    break
    if html is None:
        return []
    items: list[dict] = []
    for block in _jsonld_blocks(html):
        if block.get("@type") == "ItemList":
            for it in block.get("itemListElement", []):
                items.append({"name": it.get("name"), "url": it.get("url"), "position": it.get("position")})
    # keep real places; experiences (hotel collections / packages) become "experiences"
    places = [i for i in items if i["url"] and "/places/" in i["url"] and "-sightseeing-" in i["url"]]
    for p in places:
        p["source"] = used
    return places


async def holidify_must_know(base_url: str) -> list[dict]:
    """'Must Know Before You Travel to X' bullets from a Holidify destination page."""
    html = await holidify_html(base_url, ttl=7 * 86400)
    if not html:
        return []
    i = html.find("Know Before You Travel")
    if i < 0:
        return []
    j = html.find("</ul>", i)
    block = html[i : j if j > 0 else i + 6000]
    out = []
    for li in re.findall(r"<li>(.*?)</li>", block, re.S):
        m = re.match(r"\s*<strong>(.*?)</strong>\s*:?\s*(.*)", li, re.S)
        title = _strip(m.group(1)).rstrip(":") if m else ""
        body = _strip(m.group(2) if m else li).lstrip(":–—- ").strip()
        title = title.rstrip(":–—- ").strip()
        if len(body) > 20:
            out.append({"title": title, "text": body})
    return out


def holidify_base(places: list[dict], destination: str) -> str:
    for p in places:
        m = re.search(r"(https://www\.holidify\.com/places/[a-z0-9-]+/)", p.get("source") or "")
        if m:
            return m.group(1)
    return f"https://www.holidify.com/places/{slugify(destination)}/"


async def holidify_detail(url: str) -> dict:
    html = await holidify_html(url, ttl=7 * 86400)
    if not html:
        return {}
    d: dict = {"url": url}
    for block in _jsonld_blocks(html):
        ar = block.get("aggregateRating")
        if ar:
            try:
                d["rating"] = float(ar.get("ratingValue"))
                d["votes"] = int(ar.get("ratingCount") or ar.get("reviewCount") or 0)
            except Exception:  # noqa: BLE001
                pass
        if block.get("description") and "description" not in d:
            d["description"] = unescape(block["description"])[:700]
        if block.get("image") and "image" not in d:
            img = block["image"]
            d["image"] = img if isinstance(img, str) else (img[0] if isinstance(img, list) else img.get("url"))
        geo = block.get("geo")
        if geo and geo.get("latitude"):
            d["lat"], d["lon"] = float(geo["latitude"]), float(geo["longitude"])
    # Holidify renders "Label : | value | value" blocks; split on tags to read them reliably
    t = re.sub(r"<script.*?</script>|<style.*?</style>", " ", html, flags=re.S | re.I)
    t = re.sub(r"<[^>]+>", " | ", t)
    t = " ".join(unescape(t).split())
    toks = [x.strip() for x in t.split("|")]
    labels = {"timings": "timings", "time required": "time_required", "entry fee": "entry_fee", "best time": "best_time", "best time to visit": "best_time"}
    stop = set(labels) | {"tags", "label", "read more", "overview", "planning a trip", "how to reach", "nearby places", "share"}
    for i, tok in enumerate(toks):
        key = labels.get(tok.rstrip(":").strip().lower())
        if not key or key in d:
            continue
        vals = []
        for nxt in toks[i + 1 : i + 12]:
            if not nxt:
                continue
            if nxt.rstrip(":").strip().lower() in stop:
                break
            vals.append(nxt.rstrip(","))
            if len(" ".join(vals)) > 140:
                break
        if vals:
            d[key] = " ".join(vals)[:160]
    fee = d.get("entry_fee", "")
    m = re.search(r"(?:Indians?|INR|Rs\.?|₹)\s*:?\s*(?:INR|Rs\.?|₹)?\s*(\d{1,5})", fee)
    d["entry_fee_inr"] = int(m.group(1)) if m else (0 if re.search(r"free|no entry fee|nil", fee, re.I) else None)
    m = re.search(r"(\d+(?:\.\d+)?)\s*-?\s*(\d+(?:\.\d+)?)?\s*(hour|hr|minute|min)", d.get("time_required", ""), re.I)
    if m:
        a = float(m.group(1))
        b = float(m.group(2)) if m.group(2) else a
        hrs = (a + b) / 2
        if m.group(3).lower().startswith("min"):
            hrs /= 60
        d["hours"] = round(hrs, 1)
    return d


async def wikivoyage_sections(title: str) -> dict[str, str]:
    """Plain-text 'Get in', 'Get around', 'See', 'Do', 'Eat', 'Stay safe', 'Understand' sections."""
    j = await http.get_json(
        "https://en.wikivoyage.org/w/api.php", headers=WIKI_HEADERS,
        params={"action": "parse", "page": title, "prop": "sections", "format": "json", "redirects": 1},
        ttl=14 * 86400,
    )
    secs = (j or {}).get("parse", {}).get("sections", [])
    wanted = {"understand", "get in", "get around", "see", "do", "eat", "drink", "stay safe", "respect", "sleep", "buy", "go next"}
    out: dict[str, str] = {}
    tasks = []
    for s in secs:
        line = s.get("line", "").lower()
        if line in wanted and s.get("toclevel") == 1:
            tasks.append((line, s["index"]))
    async def fetch(line: str, idx: str) -> None:
        jj = await http.get_json(
            "https://en.wikivoyage.org/w/api.php", headers=WIKI_HEADERS,
            params={"action": "parse", "page": title, "section": idx, "prop": "text", "format": "json", "redirects": 1},
            ttl=14 * 86400,
        )
        html = (jj or {}).get("parse", {}).get("text", {}).get("*", "")
        html = re.sub(r"<span class=\"mw-editsection\">.*?</span>", "", html, flags=re.S)
        txt = _strip(html)
        txt = re.sub(r"\[edit(?: \| edit source)?\]", "", txt)
        out[line] = txt[:5000]
    await asyncio.gather(*(fetch(l, i) for l, i in tasks[:10]))
    return out


async def wikipedia_summary(title: str) -> dict:
    j = await http.get_json(
        f"https://en.wikipedia.org/api/rest_v1/page/summary/{title.replace(' ', '_')}",
        ttl=30 * 86400,
        headers=WIKI_HEADERS,
    )
    if not j or j.get("type") in ("https://mediawiki.org/wiki/HyperSwitch/errors/not_found", "disambiguation") or (j.get("extract") or "").rstrip().endswith("may refer to:"):
        return {}
    return {
        "title": j.get("title"),
        "extract": j.get("extract", "")[:900],
        "image": (j.get("originalimage") or j.get("thumbnail") or {}).get("source"),
        "thumb": (j.get("thumbnail") or {}).get("source"),
        "lat": (j.get("coordinates") or {}).get("lat"),
        "lon": (j.get("coordinates") or {}).get("lon"),
        "description": j.get("description"),
    }


async def wiki_search_summary(query: str) -> dict:
    """Best-matching article intro + image via Wikipedia search (for names that are disambiguation pages)."""
    j = await http.get_json(
        "https://en.wikipedia.org/w/api.php",
        params={"action": "query", "generator": "search", "gsrsearch": query, "gsrlimit": 3, "prop": "extracts|pageimages|coordinates",
                "exintro": 1, "explaintext": 1, "pithumbsize": 1200, "format": "json"},
        headers=WIKI_HEADERS, ttl=30 * 86400, timeout=10, retries=1,
    )
    pages = sorted(((j or {}).get("query") or {}).get("pages", {}).values(), key=lambda x: x.get("index", 99))
    for pg in pages:
        ext = (pg.get("extract") or "").strip()
        if ext and not ext.endswith("may refer to:"):
            c = (pg.get("coordinates") or [{}])[0]
            return {"title": pg.get("title"), "extract": ext[:900], "image": (pg.get("thumbnail") or {}).get("source"), "lat": c.get("lat"), "lon": c.get("lon")}
    return {}


async def wiki_geosearch(name: str, destination: str, dlat: float, dlon: float, max_km: float = 60) -> dict:
    """Find coordinates (and an image) via Wikipedia search when the exact title is unknown."""
    j = await http.get_json(
        "https://en.wikipedia.org/w/api.php",
        params={"action": "query", "generator": "search", "gsrsearch": f"{name} {destination}", "gsrlimit": 4,
                "prop": "coordinates|pageimages", "pithumbsize": 800, "format": "json"},
        headers=WIKI_HEADERS, ttl=30 * 86400, timeout=10, retries=1,
    )
    pages = sorted(((j or {}).get("query") or {}).get("pages", {}).values(), key=lambda x: x.get("index", 99))
    stop = {"the", "and", "of", "in", "at", "temple", "beach", "fort", "lake", "falls", "park", "museum", "palace", "valley", destination.lower()}
    want = {w for w in re.findall(r"[a-z]{3,}", name.lower()) if w not in stop}
    for pg in pages:
        c = (pg.get("coordinates") or [None])[0]
        got = set(re.findall(r"[a-z]{3,}", (pg.get("title") or "").lower()))
        if want and not (want & got):
            continue  # a search hit about something else (often the town itself) must not lend its coordinates
        if c and haversine_km(c["lat"], c["lon"], dlat, dlon) <= max_km:
            return {"lat": float(c["lat"]), "lon": float(c["lon"]), "image": (pg.get("thumbnail") or {}).get("source"), "title": pg.get("title")}
    return {}


async def enrich_places(destination: str, dest_lat: float, dest_lon: float, places: list[dict], *, limit: int = 18) -> list[dict]:
    """Fetch rating/timings/fees per place and resolve coordinates. Records ratings into memory."""
    places = places[:limit]

    async def one(p: dict) -> dict:
        det = await holidify_detail(p["url"]) if p.get("url") else {}
        q = dict(p, **det)
        if not q.get("lat"):
            # Wikipedia coordinates are fast and precise for notable places
            w = await wikipedia_summary(p["name"])
            if w.get("lat") and haversine_km(w["lat"], w["lon"], dest_lat, dest_lon) < 120:
                q["lat"], q["lon"] = w["lat"], w["lon"]
                if w.get("image") and not q.get("image"):
                    q["image"] = w["image"]
        if not q.get("lat"):
            w2 = await wiki_geosearch(p["name"], destination, dest_lat, dest_lon)
            if w2.get("lat"):
                q["lat"], q["lon"] = w2["lat"], w2["lon"]
                if w2.get("image") and not q.get("image"):
                    q["image"] = w2["image"]
        if not q.get("lat"):
            cands = await geocode(f"{p['name']}, {destination}", limit=1)
            if not cands:
                cands = await geocode(p["name"], limit=1)
            for c in cands:
                if haversine_km(c["lat"], c["lon"], dest_lat, dest_lon) < 120:
                    q["lat"], q["lon"] = c["lat"], c["lon"]
                    break
        if q.get("lat"):
            q["km_from_center"] = round(haversine_km(q["lat"], q["lon"], dest_lat, dest_lon), 1)
        if q.get("rating"):
            memory.save_rating(destination, p["name"], q["rating"], q.get("votes"), "holidify")
        if not q.get("image"):
            w = await wikipedia_summary(p["name"])
            if w.get("image"):
                q["image"] = w["image"]
            if w.get("extract") and not q.get("description"):
                q["description"] = w["extract"]
        return q

    return list(await asyncio.gather(*(one(p) for p in places)))
