"""Research agents: destination scout, review analyst (ratings + tips), days advisor."""
from __future__ import annotations

import math
import re
from datetime import date

from .. import memory
from ..tools import places as places_tool
from ..tools import reviews as reviews_tool
from ..tools.geo import geocode_one, haversine_km, reverse
from .base import Agent, TripContext

TAG_WORDS = {
    "waterfall": ["falls", "waterfall"], "viewpoint": ["view", "peak", "hill", "top", "point", "mount", "sunset", "sunrise"],
    "trek": ["trek", "peak", "hill", "caves", "cave"], "wildlife": ["sanctuary", "wildlife", "national park", "safari", "tiger", "elephant", "bird"],
    "water": ["lake", "dam", "backwater", "beach", "island", "dweep", "river", "boating"], "culture": ["temple", "church", "mosque", "fort", "palace", "museum", "jain", "monastery", "heritage"],
    "nature": ["garden", "plantation", "estate", "forest", "valley", "meadow", "tea", "coffee", "spice"], "market": ["market", "bazaar", "street", "shopping"],
    "experience": ["treehouse", "stay", "tour", "camp", "zipline", "adventure", "ride"],
}


MONTHS = ["january", "february", "march", "april", "may", "june", "july", "august", "september", "october", "november", "december"]


def _month_idx(word: str) -> int | None:
    w = word.lower()[:3]
    for i, m in enumerate(MONTHS):
        if m.startswith(w):
            return i
    return None


def closed_months(text: str) -> set[int]:
    """'closed from November to April' -> {10, 11, 0, 1, 2, 3} (0 = January)."""
    out: set[int] = set()
    for m in re.finditer(r"(?:closed|shut|inaccessible|not open)[^.]{0,40}?(?:from|between)?\s*([A-Za-z]{3,9})\s*(?:to|till|until|-|–|and)\s*([A-Za-z]{3,9})", text, re.I):
        a, b = _month_idx(m.group(1)), _month_idx(m.group(2))
        if a is None or b is None:
            continue
        i = a
        while True:
            out.add(i)
            if i == b:
                break
            i = (i + 1) % 12
    return out


def apply_closures(places: list[dict], notes: list[str], month: str | None) -> list[dict]:
    """Mark places that a trusted note says are closed in the travel month. Returns the closed ones."""
    mi = _month_idx(month or "")
    if mi is None:
        return []
    closed = []
    for p in places:
        key = [w for w in re.findall(r"[a-z]{4,}", p["name"].lower()) if w not in {"lake", "falls", "temple", "valley", "peak", "point", "pass", "manali", "fort"}]
        key = key[0] if key else p["name"].lower()
        own = [p.get("timings") or "", p.get("description") or ""]
        for n in notes + own:
            own_text = any(n is o for o in own)
            for sent in re.split(r"(?<=[.!?;])\s+", n):
                low = sent.lower()
                if not own_text:
                    k = low.find(key)
                    c = re.search(r"\b(closed|shut|inaccessible|not open)\b", low)
                    if k < 0 or not c or not (0 <= c.start() - k <= 80):
                        continue  # the place must be what is closed, mentioned shortly before "closed"
                if mi in closed_months(sent):
                    p["closed_season"] = sent[:200]
                    closed.append(p)
                    break
            if p.get("closed_season"):
                break
    return closed


MONSOON = {6, 7, 8, 9}
SEA = re.compile(r"water ?sport|parasail|jet ?ski|banana ride|scuba|snorkel|dolphin|sea walk|island trip|boat (ride|trip)|speed ?boat|kayak|surf", re.I)
RAFT = re.compile(r"rafting", re.I)
SAFARI = re.compile(r"national park|tiger reserve|wildlife sanctuary|safari|jungle lodge", re.I)
SNOW = re.compile(r"\bsnow|\bski|solang|gulmarg|auli|kufri|rohtang|sissu|sela", re.I)
FALLS = re.compile(r"\bfalls?\b|waterfall|jog\b|abbey|irupu|chelavara|meenmutty|soochipara", re.I)


_MONTH_NAMES = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"]
HIGH_SEASON = [
    (re.compile(r"rohtang", re.I), range(5, 11)),
    (re.compile(r"b(?:h?ri|hir)g?h?u lake|hampta|dass?h?aur lake|chandra ?ta?al|suraj ?tal|baralacha|kunzum|sach pass|beas kund|gaumukh|valley of flowers", re.I), range(6, 11)),
    (re.compile(r"zoji ?la", re.I), range(5, 12)),
    (re.compile(r"hemkund|kedarnath|badrinath|gangotri|yamunotri", re.I), range(5, 11)),
]


def apply_activity_seasons(places: list[dict], dest: dict, month: str | None, region: str) -> list[dict]:
    """Rules everyone local knows but listings forget. Hard closures skip the place; soft ones add a note.

    - Sea activities on India's coasts stop in the monsoon (west coast: govt ban ~1 Jun–30 Sep).
    - Core zones of most national parks close for the monsoon (Kaziranga: May–Oct).
    - Rishikesh-style rafting shuts Jul–Aug; Coorg's Barapole grade III–IV runs only in the monsoon.
    - Snow points only have snow roughly Dec–Mar; waterfalls are thin Mar–May.
    """
    mi0 = _month_idx(month or "")
    if mi0 is None:
        return []
    mi = mi0 + 1  # rules below use 1 = January
    closed = []
    name = (dest.get("name") or "").lower()
    coast = region in ("beach_west", "beach_east", "island", "backwaters")
    for p in places:
        if p.get("closed_season"):
            continue
        txt = f"{p['name']} {' '.join(p.get('tags') or [])}"
        desc = (p.get("description") or "")[:400].lower()
        p.pop("season_note", None)
        hs = next((ms for rx, ms in HIGH_SEASON if rx.search(p["name"])), None)
        if hs is None and region == "hill_north" and (((p.get("elev") or 0) > 3800 and p.get("kind_wd") in ("lake", "pass", "valley", "mountain", "hill"))
                                                     or p.get("trek_hint")):
            hs = range(6, 11)  # snowbound high lakes/passes above a hill-station base: roughly June to October only
        if hs is not None and mi not in hs:
            p["closed_season"] = (f"{p['name']} is snowbound and closed to visitors in {_MONTH_NAMES[mi - 1]} "
                                  f"(open roughly {_MONTH_NAMES[hs[0] - 1]} to {_MONTH_NAMES[hs[-1] - 1]}).")
        elif re.search(r"dudh ?sagar", p["name"], re.I) and mi in MONSOON:
            p["closed_season"] = "The Dudhsagar forest jeep safari is shut in the monsoon (about June to early October)."
        elif coast and SEA.search(p["name"]) and mi in MONSOON:
            p["closed_season"] = "Sea activities (water sports, boat and island trips) are suspended in the monsoon, roughly June to September."
        elif coast and re.search(r"beach", p["name"], re.I) and mi in MONSOON:
            p["season_note"] = "Monsoon: rough sea, red flags and no water sports; enjoy the beach from the sand."
        elif SAFARI.search(txt):
            if "kaziranga" in (txt + name).lower() and mi in {5, 6, 7, 8, 9, 10}:
                p["closed_season"] = "Kaziranga's safari zones close from May to October."
            elif mi in {7, 8, 9} and (dest.get("lat") or 0) >= 20:
                p["closed_season"] = "Core safari zones of most north/central Indian parks close for the monsoon (about July to September)."
            elif mi in {6, 7, 8, 9}:
                p["season_note"] = "Monsoon: some safari routes may be shut or muddy; confirm with the forest department."
        elif RAFT.search(txt):
            if ("rishikesh" in name or region == "spiritual_river") and mi in {7, 8}:
                p["closed_season"] = "River rafting is suspended in July and August when the river is in spate."
            elif "barapole" in (txt.lower() + " " + desc) and mi not in MONSOON:
                p["closed_season"] = "Barapole white-water rafting runs only in the monsoon (about June to September)."
            elif mi in MONSOON:
                p["season_note"] = "Monsoon flow: rafting may be stopped on heavy-rain days."
        elif SNOW.search(txt) and region in ("hill_north", "himalaya_high") and mi not in {12, 1, 2, 3}:
            p["season_note"] = "Don't expect snow this month (usually December to March)."
        elif FALLS.search(txt) and mi in {3, 4, 5}:
            p["season_note"] = "Summer: water flow is thin; the falls are best July to November."
        elif FALLS.search(txt) and mi in MONSOON:
            p["season_note"] = "Monsoon: at full flow. Stay behind barriers; bathing is often banned."
        if p.get("closed_season"):
            p["closed_rule"] = True
            closed.append(p)
    return closed


_TIMEWORD = re.compile(r"\b(\d{1,2}(:\d{2})?\s*(am|pm)|morning|evening|afternoon|night|noon|sunrise|sunset|dawn|dusk|weekday|weekend|"
                       r"january|february|march|april|may|june|july|august|september|october|november|december|"
                       r"jan|feb|mar|apr|jun|jul|aug|sep|sept|oct|nov|dec|monsoon|winter|summer|season|anytime|any time|day|daylight|full moon|low tide|high tide)\b", re.I)


def clean_best_time(v) -> str | None:
    """Keep only real timing advice ("Sunset (5:30 PM)"); drop scraped junk ("More Travel Agents") and trim essays."""
    if not v:
        return None
    t = re.sub(r"\s+", " ", str(v)).strip()
    if not _TIMEWORD.search(t):
        return None
    if len(t) > 90:
        first = re.split(r"(?<=[.;])\s", t)[0]
        t = first if len(first) <= 90 else t[:88].rsplit(" ", 1)[0] + "…"
    return t


_DINING = re.compile(r"\b(restaurant|cafe|café|dhaba|eatery|bistro|brewery|diner|kitchen|food court)\b", re.I)
_NIGHT = re.compile(r"\b(night ?club|club|pub|bar|lounge|disco|casino)\b", re.I)
_RITUAL = re.compile(r"\b(aarti|aarthi|arati|puja|pooja|prayer|ceremony|darshan|ghat|temple|mandir|gurudwara|church|mosque)\b", re.I)


def place_kind(p: dict) -> str | None:
    """'dining' for restaurants (they belong in Food, not in sightseeing time), 'night' for clubs/pubs/casinos (after dinner only)."""
    tags = {str(t).lower() for t in (p.get("tags") or [])}
    name = p.get("name") or ""
    fee = (p.get("entry_fee") or "").lower()
    if "cost for two" in fee or tags & {"dining", "restaurant", "cafe", "food"} and not tags & {"culture", "market", "heritage"} or _DINING.search(name):
        return "dining"
    if _RITUAL.search(name) or tags & {"ritual", "spiritual", "religious", "temple"}:
        return None  # the Ganga Aarti is an evening ceremony at the ghat, not a night out after dinner
    streety = re.search(r"\b(road|street|market|bazaar|mall|square|promenade)\b", name, re.I)
    if tags & {"nightlife", "clubbing", "party", "casino", "pub"} and not tags & {"beach", "water", "market", "culture", "shopping"} and not streety or _NIGHT.search(name):
        return "night"
    return None


def finish_place(p: dict) -> dict:
    """Post-scoring clean-up: real multi-day treks only, clean best-time text, dining/night kinds."""
    p.pop("multi_day", None)
    tr = (p.get("time_required") or "").lower()
    blob = tr + " " + (p.get("description") or "")[:300].lower()
    nums = [int(x) for x in re.findall(r"(\d+)\s*(?:-|to)?\s*(?:\d+\s*)?days?", blob)]
    nums += [int(b) for _a, b in re.findall(r"(\d+)\s*(?:-|to)\s*(\d+)\s*days?", blob)]
    long_trek = (nums and max(nums) >= 2) or re.search(r"multi[- ]day|overnight trek|night camp", blob)
    if ("trek" in p["name"].lower() or "trek" in (p.get("tags") or [])) and long_trek and (p.get("km_from_center") or 99) > 8:
        p["multi_day"] = True
    p["best_time"] = clean_best_time(p.get("best_time"))
    kind = place_kind(p)
    if kind:
        p["kind"] = kind
    else:
        p.pop("kind", None)
    return p


_NAME_FILLER = re.compile(r"\b(the|shri|sri|shree|devi|mata|maa|temple|mandir|falls?|waterfalls?|lake|beach|fort|palace|museum|park|garden|"
                          r"point|view ?point|peak|pass|valley|hill|hills|church|basilica|mosque|masjid|dargah|monastery|gompa|road|market|tso|tal)\b", re.I)


_KIND_WORDS = {"falls": "falls", "fall": "falls", "waterfall": "falls", "waterfalls": "falls", "lake": "lake", "tso": "lake", "tal": "lake",
               "beach": "beach", "fort": "fort", "palace": "palace", "temple": "temple", "mandir": "temple", "pass": "pass", "dam": "dam",
               "museum": "museum", "park": "park", "garden": "park", "church": "church", "basilica": "church", "cathedral": "church",
               "peak": "peak", "hill": "peak", "hills": "peak", "valley": "valley", "market": "market", "bazaar": "market",
               "monastery": "monastery", "gompa": "monastery", "cave": "cave", "caves": "cave", "island": "island", "mosque": "mosque",
               "masjid": "mosque", "dargah": "mosque", "sanctuary": "park", "camp": "camp", "springs": "springs", "spring": "springs",
               "temples": "temple", "churches": "church", "forts": "fort", "lakes": "lake", "beaches": "beach", "museums": "museum",
               "palaces": "palace", "markets": "market", "gardens": "park", "monasteries": "monastery", "mosques": "mosque"}


def _kinds_in(name: str) -> set[str]:
    return {_KIND_WORDS[w] for w in re.findall(r"[a-z]+", re.sub(r"\s*[,(].*$", "", name.lower())) if w in _KIND_WORDS}


_COMMON = {"the", "and", "falls", "waterfall", "temple", "mandir", "wildlife", "sanctuary", "national", "hills", "point", "viewpoint",
           "beach", "palace", "museum", "garden", "gardens", "valley", "river", "church", "market", "island", "forest", "estate",
           "basilica", "cathedral", "monastery", "botanical", "conception", "immaculate", "sacred", "heart", "jesus", "saint", "francis",
           "government", "little", "great", "golden", "summer", "winter", "water", "nature", "heritage", "village", "lighthouse",
           "biological", "zoological", "memorial", "statue", "darwaza", "gateway", "mandapa", "mandapam", "gurudwara", "gurdwara",
           "square", "circle", "street", "colony", "mahadev", "mahadeva", "krishna", "ganesh", "ganesha", "hanuman", "vishnu",
           "venkateswara", "narasimha", "lakshmi", "murugan", "ayyappa", "jagannath", "subramanya", "shankar", "mahakal", "bhairav",
           "parvati", "swamy", "ashram", "mission", "shrine", "tower", "tombs", "observatory"}
_FACILITY = {"factory", "nunnery", "boat", "boathouse", "house", "sports", "show", "centre", "center", "cruise", "club", "cafe", "shop",
             "shopping", "station", "railway", "ropeway", "cable", "gondola", "farm", "plantation", "zoo", "aquarium", "museum", "gallery",
             "school", "college", "hotel", "resort", "camp", "market", "park", "trek", "dam", "tunnel", "bridge", "seminary", "convent",
             "university", "hospital", "nunnery", "fort", "palace", "temple", "church", "mosque", "masjid", "monastery", "falls", "lake"}


def near_duplicate(a: dict, b: dict, dest: str) -> bool:
    """'Seaside Promenade' / 'Promenade Beach' 600 m apart are the same walk: they share a distinctive word, nothing in
    their names says they are different kinds of place (beach vs market, peak vs tea factory), and they're on one spot."""
    if not (a.get("lat") and b.get("lat")) or haversine_km(a["lat"], a["lon"], b["lat"], b["lon"]) > 0.8:
        return False
    wa = set(re.findall(r"[a-z]+", re.sub(r"\s*[,(].*$", "", a["name"].lower())))
    wb = set(re.findall(r"[a-z]+", re.sub(r"\s*[,(].*$", "", b["name"].lower())))
    if (wa & _FACILITY) != (wb & _FACILITY):
        return False
    ka, kb = _kinds_in(a["name"]), _kinds_in(b["name"])
    if ka and kb and not ka & kb:
        return False
    dw = set(re.findall(r"[a-z]+", dest.lower()))
    return bool({w for w in wa & wb if len(w) >= 6 and w not in _COMMON and w not in _KIND_WORDS and w not in dw})


def town_pin_twin(p: dict, others: list[dict], dest: str, dlat: float | None, dlon: float | None) -> bool:
    """'Pondicherry Beach' pinned on the town centre, with Promenade Beach 700 m away, is Promenade Beach:
    a name that is only the town plus a kind word, whose pin is just the town's own centre, adds nothing
    when a real place of that kind is close by."""
    if dlat is None or not p.get("lat") or haversine_km(p["lat"], p["lon"], dlat, dlon) > 0.3:
        return False
    dw = set(re.findall(r"[a-z]+", dest.lower()))
    for grp in places_tool._ALIASES:
        if dw & grp:
            dw |= grp
    words = re.findall(r"[a-z]+", re.sub(r"\s*[,(].*$", "", p["name"].lower()))
    kinds = _kinds_in(p["name"])
    if not kinds or any(w not in dw and w not in _KIND_WORDS and w != "the" for w in words):
        return False
    return any(q is not p and q.get("lat") and _kinds_in(q["name"]) & kinds and haversine_km(p["lat"], p["lon"], q["lat"], q["lon"]) <= 2.5
               for q in others)


def same_place(a: str, b: str) -> bool:
    """'Hadimba Temple' / 'Hidimba Temple' / 'Hadimba Devi Temple' are one place."""
    from difflib import SequenceMatcher

    def core(x: str) -> str:
        x = re.sub(r"\s*[,(].*$", "", x.lower())
        return re.sub(r"[^a-z]", "", _NAME_FILLER.sub(" ", x))

    ka, kb = _kinds_in(a), _kinds_in(b)
    if ka and kb and not (ka & kb):
        return False  # Pykara Falls and Pykara Lake, Sela Pass and Sela Lake are different stops
    ca, cb = core(a), core(b)
    if len(ca) < 4 or len(cb) < 4:
        return a.strip().lower() == b.strip().lower()
    if ca == cb or SequenceMatcher(None, ca, cb).ratio() >= 0.84:
        return True
    wa = set(re.findall(r"[a-z]+", _NAME_FILLER.sub(" ", re.sub(r"\s*[,(].*$", "", a.lower()))))
    wb = set(re.findall(r"[a-z]+", _NAME_FILLER.sub(" ", re.sub(r"\s*[,(].*$", "", b.lower()))))
    short, long_ = (wa, wb) if len("".join(wa)) <= len("".join(wb)) else (wb, wa)
    if short and short < long_ and len("".join(short)) >= 8:
        return True
    # Indian spellings drift: Bhrigu/Brighu, Talacauvery/Talakaveri
    def ph(x: str) -> str:
        x = x.replace("h", "").replace("c", "k").replace("v", "w").replace("y", "i").replace("au", "a").replace("ee", "i").replace("oo", "u")
        return re.sub(r"(.)\1+", r"\1", x)
    return SequenceMatcher(None, ph(ca), ph(cb)).ratio() >= 0.88


def _similar(a: str, b: str) -> bool:
    wa = set(re.findall(r"[a-z]{4,}", a.lower()))
    wb = set(re.findall(r"[a-z]{4,}", b.lower()))
    return bool(wa and wb) and len(wa & wb) >= 0.5 * min(len(wa), len(wb))


WD_TAG = {"waterfall": "waterfall", "temple": "culture", "monastery": "culture", "fort": "culture", "palace": "culture", "museum": "culture",
          "church": "culture", "mosque": "culture", "tomb": "culture", "monument": "culture", "archaeological site": "culture",
          "historic site": "culture", "religious building": "culture", "lake": "water", "beach": "water", "dam": "water", "island": "water",
          "national park": "wildlife", "nature reserve": "wildlife", "protected area": "wildlife", "zoo": "wildlife",
          "viewpoint": "viewpoint", "mountain": "viewpoint", "hill": "viewpoint", "pass": "viewpoint", "cape": "viewpoint",
          "garden": "nature", "forest": "nature", "valley": "nature", "cave": "trek", "hot spring": "nature"}


# AI lists sometimes name rivers, railways or whole regions; those aren't places to visit for an hour
_NOT_A_SIGHT = re.compile(r"\b(river|railway|district|range|ranges|mountains|ghats|state|region)\s*$", re.I)


_KIND_HOURS = {"falls": 1.5, "lake": 1.5, "beach": 2.0, "fort": 1.5, "palace": 1.5, "temple": 1.0, "pass": 3.0, "dam": 1.0, "museum": 1.5,
               "park": 1.5, "church": 0.75, "peak": 2.0, "valley": 2.5, "market": 1.5, "monastery": 1.5, "cave": 1.5, "island": 2.0,
               "mosque": 0.75, "camp": 2.5, "springs": 1.5}


def typical_hours(p: dict) -> float | None:
    """How long people usually spend at this kind of place (Wikidata kind first, else the name's kind word)."""
    from ..tools.places import TYPE_HOURS

    jeep = 1.0 if re.search(r"dudh ?sagar|mandal ?patt?i", p.get("name") or "", re.I) else 0.0  # the forest jeep ride is part of the visit
    if p.get("kind_wd") in TYPE_HOURS and p["kind_wd"] != "attraction":
        return TYPE_HOURS[p["kind_wd"]] + jeep
    ks = [_KIND_HOURS[k] for k in _kinds_in(p.get("name") or "") if k in _KIND_HOURS]
    return max(ks) + jeep if ks else None


def tags_for(name: str, desc: str = "") -> list[str]:
    low = f"{name} {desc[:200]}".lower()
    tags = [t for t, words in TAG_WORDS.items() if any(w in low for w in words)]
    return tags or ["sightseeing"]


class DestinationScout(Agent):
    name = "scout"
    title = "Destination Scout"
    emoji = "🧭"
    description = "Locates origin & destination, pulls attractions, descriptions, images and local knowledge."

    async def run(self, ctx: TripContext, **kw) -> dict:
        trip = ctx.trip
        # origin & destination geocoding
        if not trip.get("origin", {}).get("lat"):
            o = await geocode_one(trip["origin_text"])
            if not o:
                raise ValueError(f"Could not locate origin '{trip['origin_text']}'")
            trip["origin"] = o
            ctx.log(self.name, f"Origin → {o['display_name'][:70]}")
        if not trip.get("destination", {}).get("lat"):
            d = await geocode_one(trip["destination_text"])
            if not d:
                raise ValueError(f"Could not locate destination '{trip['destination_text']}'")
            trip["destination"] = d
            ctx.log(self.name, f"Destination → {d['display_name'][:70]}")
        o, d = trip["origin"], trip["destination"]
        if not d.get("state"):
            r = await reverse(d["lat"], d["lon"])
            if r:
                d["state"] = r.get("state")
        if not o.get("state"):
            r = await reverse(o["lat"], o["lon"])
            if r:
                o["state"] = r.get("state")
                o["city"] = o.get("city") or r.get("city")
        if o.get("type") in ("city", "town", "administrative") and o.get("name"):
            o["city"] = o["name"]  # New Delhi's reverse-geocoded "city" is "Chanakya Puri"; keep the city the user typed
        trip["crow_km"] = round(haversine_km(o["lat"], o["lon"], d["lat"], d["lon"]), 1)
        dest_name = d["name"]

        # attractions
        lst = await places_tool.holidify_list(dest_name, d.get("state"))
        from_list = bool(lst)
        from ..tools.season import region_key

        reach = 200 if region_key(d) == "himalaya_high" else 70  # Leh -> Pangong is a day trip; Coorg -> Mysuru Palace is not
        ctx.log(self.name, f"Holidify: {len(lst)} attractions listed" if lst else "Holidify had no list; using Wikivoyage/LLM")
        wv = await places_tool.wikivoyage_sections(dest_name)
        trip["wikivoyage"] = wv
        trip.pop("thin_places", None)
        if not lst:
            names: list[str] = []
            see = wv.get("see", "") + " " + wv.get("do", "")
            for m in re.finditer(r"\b([A-Z][a-zA-Z']+(?:\s+[A-Z][a-zA-Z']+){0,3}\s+(?:Falls|Lake|Dam|Peak|Fort|Temple|Palace|Beach|Caves?|Sanctuary|Hills?|Point|Park|Museum|Island|Garden|Viewpoint))\b", see):
                generic = re.sub(r"\b(the|a|an|this|that|wildlife|national|state|government|botanical|old|new|main|big|small|famous|"
                                 r"falls|lake|dam|peak|fort|temple|palace|beach|caves?|sanctuary|hills?|point|park|museum|island|garden|viewpoint)\b",
                                 "", m.group(1).lower())
                if not generic.strip():
                    continue  # "The Wildlife Sanctuary", "National Park": no actual name
                if m.group(1) not in names:
                    names.append(m.group(1))
            # Wikivoyage's regex picks obscure names (and misses "Old Manali", "Solang Valley"): the model's
            # most-visited list leads, but every AI name has to check out on the map (it sometimes adds places 100 km away)
            j = await self.ask(
                "You are an Indian travel expert. Use the commonly used English names of places.",
                f"List the 16 most-visited tourist attractions that visitors staying in {dest_name}, {d.get('state','India')} see "
                f"(in town or on day trips within about {min(reach, 80)} km; not other towns or whole districts), most popular first, "
                f"as JSON {{\"places\":[{{\"name\":...,\"why\":...,\"hours\":2}}]}}. One entry per place: no spelling variants of the same place.",
                tier="fast",
            )
            llm_names = [str(p["name"]) for p in (j or {}).get("places", []) if isinstance(p, dict) and p.get("name")]
            # Wikidata: every sight with a Wikipedia article nearby, with exact coordinates and photo, ranked by
            # how many people read about it (a fair popularity signal when no review site is reachable)
            wd = places_tool.rank_wikidata(await places_tool.wikidata_nearby(d["lat"], d["lon"], radius_km=40), d["lat"], d["lon"], dest_name)
            ctx.log(self.name, f"Wikidata: {len(wd)} sights nearby, ranked by Wikipedia readership"
                    + ("" if llm_names else " (AI list unavailable right now)"))
            # one candidate per place; Wikidata's coordinates, photo and readership attach to the AI's common name
            cands: list[dict] = []
            for src, items in (("ai", [{"name": n_} for n_ in llm_names]), ("wikidata", wd), ("wikivoyage", [{"name": n_} for n_ in names])):
                for c in items:
                    if _NOT_A_SIGHT.search(c["name"]):
                        continue
                    hit = next((u for u in cands if same_place(c["name"], u["name"])), None)
                    if hit is None:
                        cands.append(dict(c, src=src))
                    elif c.get("wikidata") and not hit.get("wikidata"):
                        for k_ in ("lat", "lon", "wiki_title", "image", "pageviews", "kind_wd", "wikidata", "elev", "km_from_center"):
                            if c.get(k_) is not None:
                                hit.setdefault(k_, c[k_])
                        hit["src"] += "+wikidata"
            lst = [dict(u, url=None, position=i + 1) for i, u in enumerate(cands[:36])]
        enriched = await places_tool.enrich_places(dest_name, d["lat"], d["lon"], lst, limit=20 if from_list else 36)
        if not from_list:
            enriched = await self._verify_fallback(enriched, dest_name, reach)
        for p in enriched:
            p["tags"] = tags_for(p["name"], p.get("description", ""))
            if p.get("trek_hint") and "trek" not in p["tags"]:
                p["tags"].append("trek")
            kw = WD_TAG.get(p.get("kind_wd") or "")
            if kw and kw not in p["tags"]:
                p["tags"] = [t for t in p["tags"] if t != "sightseeing"] + [kw]
            if p.get("hours"):
                p["hours_src"] = "holidify"
            elif p.get("kind_wd") in places_tool.TYPE_HOURS:
                p["hours"], p["hours_src"] = places_tool.TYPE_HOURS[p["kind_wd"]], "type"
            else:
                p["hours_src"] = "default"
            p.setdefault("hours", 2.0)
        seen_desc: set[str] = set()
        kept: list[dict] = []
        for p in enriched:
            dk = re.sub(r"\W+", " ", (p.get("description") or "")[:120].lower()).strip()
            if len(dk) > 40 and dk in seen_desc:
                continue  # "Bhrigu Lake" (Wikivoyage) and "Brighu Lake" (Wikidata) resolve to the same article
            if dk:
                seen_desc.add(dk)
            if p.get("kind_wd") in ("mountain", "hill"):
                hts = [float(x.replace(",", "")) for x in re.findall(r"\b(\d{1,2},?\d{3})\s*(?:m\b|metres|meters)", p.get("description") or "")]
                if hts and max(hts) > 3800:
                    continue  # a climbing peak (Mount Friendship, 5,289 m), not a day out
            kept.append(p)
        enriched = [p for p in kept if p.get("lat")] + [p for p in kept if not p.get("lat")]
        trip["places"] = enriched
        if sum(1 for p in enriched if p.get("lat")) < 8:
            trip["thin_places"] = True
            ctx.log(self.name, "Attraction list is short: the main listing site is unreachable from this server and the AI is busy "
                               "(free-tier limit). Re-run research in ~15 minutes for a fuller list.", "warn")
        ctx.log(self.name, f"{sum(1 for p in enriched if p.get('rating'))} places have ratings, {sum(1 for p in enriched if p.get('lat'))} geolocated")

        # hero image + summary
        wiki = await places_tool.wikipedia_summary(dest_name)
        if not wiki.get("extract") and d.get("state"):
            wiki = await places_tool.wiki_search_summary(f"{dest_name} {d['state']} town")
        if not wiki.get("extract") and d.get("district"):
            wiki = await places_tool.wikipedia_summary(d["district"])
        trip["destination"]["summary"] = wiki.get("extract") or (wv.get("understand", "")[:600])
        hero = wiki.get("image") or next((p.get("image") for p in enriched if p.get("image")), None)
        trip["destination"]["image"] = hero
        trip["destination"]["images"] = [p["image"] for p in enriched if p.get("image")][:8]
        ctx.save()
        return {"places": len(enriched)}


    async def _verify_fallback(self, enriched: list[dict], dest_name: str, reach: float) -> list[dict]:
        """Without a listing site: keep places that are on the map within reach, give each a readership figure,
        then take the AI's confirmed picks first (in its order), Wikidata's best-read sights next, Wikivoyage last."""
        from difflib import SequenceMatcher

        def alpha(x: str) -> str:
            return re.sub(r"[^a-z]", "", x.lower())

        dest_core = alpha(dest_name)
        ok = []
        for p in enriched:
            if not p.get("lat") or (p.get("km_from_center") or 0) > reach:
                continue
            desc = (p.get("description") or "")[:300]
            first = re.split(r"(?<=\.)\s", desc, maxsplit=1)[0].lower()
            if p.get("kind_wd") == "valley" and re.search(r"\b(broad|wide|large)\b|\bregion\b|\bdistrict\b", first):
                continue  # "Kullu Valley is a broad open valley": a region, not a stop
            if p.get("kind_wd") in ("lake", "pass", "valley", "mountain", "hill") and not p.get("elev"):
                hts = [float(x.replace(",", "")) for x in re.findall(r"\b(\d{1,2},?\d{3})\s*(?:m\b|metres|meters)", desc)]
                if hts:
                    p["elev"] = max(hts)  # lets the season rules see a 4,000 m trek lake
            full = p.get("description") or ""
            if (p.get("kind_wd") in ("lake", "pass") and re.search(r"\btrek", full, re.I)
                    and ((p.get("elev") or 0) > 3500 or re.search(r"high[- ]altitude|high mountain pass|alpine", full, re.I))):
                p["trek_hint"] = True  # Dehnasar Lake, Thamsar Pass: multi-day treks, not day stops
                p["time_required"] = "2-3 days (trek)"
            ok.append(p)
        # one stop per spot: a second name pinned within ~120 m of a same-kind place is the same place
        # ("Old Goa Cathedral" = Se Cathedral); an old-town site whose sights are already listed is dropped
        kept: list[dict] = []
        for p in ok:
            kp = _kinds_in(p["name"]) | ({p["kind_wd"]} if p.get("kind_wd") else set())
            twin = next((i for i, q in enumerate(kept) if haversine_km(p["lat"], p["lon"], q["lat"], q["lon"]) <= 0.12
                         and kp & (_kinds_in(q["name"]) | ({q["kind_wd"]} if q.get("kind_wd") else set()))), None)
            if twin is None:
                kept.append(p)
            elif p.get("wikidata") and not kept[twin].get("wikidata"):
                kept[twin] = dict(p, src=kept[twin].get("src", "") + "+wikidata")  # keep the spot's rank, take the richer entry
        ok = [p for p in kept if not (p.get("kind_wd") in ("archaeological site", "historic site")
                                      and sum(1 for q in kept if q is not p and haversine_km(p["lat"], p["lon"], q["lat"], q["lon"]) <= 0.8) >= 2)]
        need = []
        for p in ok:
            t = p.get("wiki_title")
            if p.get("pageviews") is not None or not t:
                continue
            head = alpha(re.sub(r",.*$", "", t))
            if head == dest_core:
                continue  # "Old Manali" resolves to the Manali town article: its readership is the town's
            if same_place(p["name"], t) or SequenceMatcher(None, alpha(p["name"]), head).ratio() >= 0.6:
                need.append(p)
        pv = await places_tool.wiki_pageviews([p["wiki_title"] for p in need])
        for p in need:
            p["pageviews"] = pv.get(p["wiki_title"])
        ai = [p for p in ok if str(p.get("src", "")).startswith("ai")][:14]
        rest = [p for p in ok if not str(p.get("src", "")).startswith("ai")]
        out = (ai + rest)[:20]
        for i, p in enumerate(out):
            p["position"] = i + 1
        return out


class ReviewAnalyst(Agent):
    name = "reviews"
    title = "Review Analyst"
    emoji = "⭐"
    description = "Reads what travellers wrote, scores every place, extracts tips and warnings."

    async def run(self, ctx: TripContext, **kw) -> dict:
        trip = ctx.trip
        d = trip["destination"]
        o = trip["origin"]
        dest = d["name"]
        ocity = o.get("city") or o["name"]
        queries = [
            f"{dest} trip review tips things to know",
            f"{dest} mistakes to avoid travel blog",
            f"{ocity} to {dest} road trip night travel forest road timing",
            f"{dest} {trip.get('travel_month','')} weather crowd best time",
            f"{dest} scooter bike rent per day cost local transport",
            f"{dest} budget trip cost per person stay food",
        ]
        corpus = await reviews_tool.gather(queries, pages=6, per_query=6)
        trip["sources"] = [{"url": c["url"], "title": c["title"], "host": c.get("host")} for c in corpus][:30]
        texts = [c.get("text") or c.get("snippet") or "" for c in corpus]
        ctx.log(self.name, f"Read {sum(1 for t in texts if len(t) > 400)} pages + {len(corpus)} snippets")

        # reliable first-party sources first: Holidify "Must Know Before You Travel", Wikivoyage safety/transport sections
        must = await places_tool.holidify_must_know(places_tool.holidify_base(trip.get("places", []), dest))
        for m in must:
            low = (m["title"] + " " + m["text"]).lower()
            cat = ("warning" if re.search(r"not allowed|\bban\b|closed|permit|restricted|prohibited|no entry", low)
                   else "safety" if re.search(r"leech|health|safety|landslide|altitude|fog|wild", low)
                   else "money" if re.search(r"cash|atm|price|cost|fee|bargain", low)
                   else "timing" if re.search(r"season|best time|monsoon|winter|summer|book|pre-book", low)
                   else "local")
            memory.add_tip(dest, (m["title"] + ": " if m["title"] else "") + m["text"], category=cat, source="holidify", score=3.0)
        trip["must_know"] = must
        closed = apply_closures(trip.get("places", []), [m["text"] for m in must], trip.get("travel_month"))
        from ..tools.season import region_key

        closed += apply_activity_seasons(trip.get("places", []), trip["destination"], trip.get("travel_month"),
                                         region_key(trip["destination"], (trip.get("weather") or {}).get("elevation")))
        # month-specific: kept on this trip only (stored in the shared destination memory they leaked into other months' trips)
        closure_tips = [{"category": "warning", "text": f"{p['name']} is closed in {trip.get('travel_month')}: {p['closed_season']}", "source": "holidify", "score": 4.0}
                        for p in closed]
        mon = (trip.get("travel_month") or "").lower()
        stale = re.compile(r"^.{2,80}? is closed in (january|february|march|april|may|june|july|august|september|october|november|december)\b", re.I)

        def fresh(t: dict) -> bool:
            m_ = stale.match(t["text"])
            return not (m_ and m_.group(1).lower() != mon)
        if closed:
            ctx.log(self.name, "Closed this season: " + ", ".join(p["name"] for p in closed), "warn")
        wv = trip.get("wikivoyage") or {}
        texts += [wv.get(k, "") for k in ("stay safe", "get in", "get around", "respect")]
        mined = reviews_tool.mine_tips(texts, dest)
        for t in mined:
            memory.add_tip(dest, t["text"], category=t["category"], source="web", score=0.5)
        ctx.log(self.name, f"{len(must)} must-know notes from Holidify, {len(mined)} tips mined from pages")
        learned = [t for t in memory.tips_for(dest, limit=60) if not reviews_tool.is_junk(t["text"])]

        # per-place heuristic score first (always available)
        places = trip["places"]
        maxv = max([p.get("votes") or 0 for p in places] + [1])
        maxpv = max([p.get("pageviews") or 0 for p in places] + [1])
        for p in places:
            r = p.get("rating")
            if r:
                pop = math.log1p(p.get("votes") or 0) / math.log1p(maxv)
                score = (r / 5) * 7.5 + pop * 2.5
            elif p.get("pageviews") and maxpv > 100:
                # most-read sight ~8, obscure ones ~5; the AI's list position nudges it
                pop = math.log1p(p["pageviews"]) / math.log1p(maxpv)
                score = 5.0 + 3.0 * pop - 0.03 * min(p.get("position") or 10, 20)
            else:
                score = max(4.0, 8.0 - 0.25 * (p.get("position") or 10))
            p["score"] = round(score, 1)
            p["why"] = p.get("description", "")[:160]

        # LLM pass: refine scores, tags, tips, warnings using the corpus
        snippets = "\n".join(f"- {t[:350]}" for t in texts if t)[:9000]
        plist = "\n".join(
            f"{i+1}. {p['name']} ("
            + (f"holidify {p['rating']}/5 from {p.get('votes','?')} votes" if p.get("rating")
               else f"{p['pageviews']} Wikipedia reads in 60 days" if p.get("pageviews") else "no rating")
            + f"; {p.get('km_from_center','?')} km from centre; timings {p.get('timings','?')}; fee {p.get('entry_fee','?')})"
            for i, p in enumerate(places)
        )
        j = await self.ask(
            "You are a meticulous Indian travel analyst. You rate places using traveller feedback and give practical, specific advice. Be concrete (times, prices, road names).",
            f"Destination: {dest}, {d.get('state','')}. Traveller from {ocity}. Month: {trip.get('travel_month','unknown')}.\n"
            f"PLACES:\n{plist}\n\nTRAVELLER NOTES (web excerpts):\n{snippets}\n\n"
            "Return JSON: {\"places\":[{\"name\":str,\"score\":1-10,\"why\":str<=140 chars,\"best_time\":str,\"hours\":number,\"tags\":[...],\"skip_if\":str}],"
            "\"suggested_days\":int,\"days_reason\":str,\"tips\":[{\"category\":\"warning|safety|timing|money|food|local|general\",\"text\":str}],"
            "\"warnings\":[str], \"vibe\":str<=120 chars}. Include at most 12 tips and 6 warnings, only ones supported by the notes or well-known facts.",
            max_tokens=2200,
        )
        if j and isinstance(j.get("places"), list):
            byname = {re.sub(r"[^a-z]", "", p["name"].lower()): p for p in places}
            for lp in j["places"]:
                if not isinstance(lp, dict):
                    continue
                k = re.sub(r"[^a-z]", "", str(lp.get("name", "")).lower())
                p = byname.get(k) or next((v for kk, v in byname.items() if k and (k in kk or kk in k)), None)
                if not p:
                    continue
                try:
                    s = float(lp.get("score"))
                    p["score"] = round(0.6 * s + 0.4 * p["score"], 1)
                except Exception:  # noqa: BLE001
                    pass
                for key in ("why", "best_time", "skip_if"):
                    if lp.get(key):
                        p[key] = str(lp[key])[:160]
                if lp.get("hours") and p.get("hours_src") != "holidify":
                    try:
                        p["hours"] = float(lp["hours"])
                        p["hours_src"] = "ai"
                    except Exception:  # noqa: BLE001
                        pass
                if lp.get("tags"):
                    p["tags"] = list(dict.fromkeys([*p.get("tags", []), *[str(t).lower() for t in lp["tags"]]]))[:5]
            for t in j.get("tips", []) if isinstance(j.get("tips"), list) else []:
                if isinstance(t, str):
                    t = {"text": t, "category": "general"}
                if isinstance(t, dict) and t.get("text"):
                    memory.add_tip(dest, t["text"], category=t.get("category", "general"), source="llm", score=1.0)
            pinned = ([c["text"] for c in closure_tips] + [t["text"] for t in memory.tips_for(dest, limit=60)
                                                           if t.get("source") == "holidify" and t["category"] in ("warning", "safety") and fresh(t)])[:3]
            ai_w = [str(w) for w in j.get("warnings", []) if not any(_similar(str(w), p_) for p_ in pinned)]
            trip["warnings"] = (pinned + ai_w)[:8]
            trip["vibe"] = j.get("vibe")
            trip["llm_days"] = {"days": j.get("suggested_days"), "reason": j.get("days_reason")}
            ctx.log(self.name, f"LLM refined {len(j['places'])} places, {len(j.get('tips', []))} tips")
        else:
            ranked = sorted(memory.tips_for(dest, limit=60), key=lambda t: -t["score"])
            trip["warnings"] = ([c["text"] for c in closure_tips] + [t["text"] for t in ranked if t["category"] in ("warning", "safety") and not reviews_tool.is_junk(t["text"]) and fresh(t)])[:6]
            ctx.log(self.name, "Heuristic scoring (no LLM): ratings × popularity")
        kept: list[dict] = []
        for p in places:  # the model sometimes flags its own duplicates; names can differ only in spelling
            if "duplicate" in (p.get("tags") or []) or any(same_place(p["name"], k["name"]) or near_duplicate(p, k, dest) for k in kept):
                continue
            if town_pin_twin(p, places, dest, d.get("lat"), d.get("lon")):
                continue
            kept.append(p)
        places[:] = kept
        for p in places:
            finish_place(p)
        for p in places:  # a visit is 30 min to 4.5 h; only long treks get up to 6 h
            cap = 6.0 if "trek" in (p.get("tags") or []) else (3.0 if p.get("hours_src") == "ai" else 4.5)  # AI guesses run long
            if p.get("hours_src") == "ai" and "trek" not in (p.get("tags") or []):
                typ = typical_hours(p)
                if typ:
                    cap = min(cap, max(typ * 1.6, typ + 0.5))  # the AI gives a church or a fort 3 h
            try:
                p["hours"] = round(min(max(float(p.get("hours") or 2.0), 0.5), cap), 2)
            except Exception:  # noqa: BLE001
                p["hours"] = 2.0
        places.sort(key=lambda p: -(p.get("score") or 0))
        trip["places"] = places
        mem_tips = [t for t in memory.tips_for(dest, limit=60) if not reviews_tool.is_junk(t["text"]) and fresh(t)]
        own = {c["text"] for c in closure_tips}
        trip["tips"] = (closure_tips + [t for t in mem_tips if t["text"] not in own])[:40]
        # the research screen shows these directly: no monsoon leech alerts on a January trip, no duplicates
        from .advisory import clean_advice

        trip["tips"] = closure_tips + [t for t in clean_advice(trip["tips"], trip) if t["text"] not in own]
        trip["warnings"] = [w["text"] for w in clean_advice([{"text": w} for w in trip.get("warnings") or []], trip)]
        ctx.save()
        return {"tips": len(trip["tips"])}


class DaysAdvisor(Agent):
    name = "days"
    title = "Days Advisor"
    emoji = "📅"
    description = "Works out how many days the place deserves, with options."

    async def run(self, ctx: TripContext, **kw) -> dict:
        trip = ctx.trip
        places = sorted([p for p in trip["places"] if (p.get("score") or 0) >= 5.5 and not p.get("closed_season")], key=lambda p: -(p.get("score") or 0))
        # the better half of what's worth seeing defines a "complete" trip; the rest is optional
        top = places[: max(3, math.ceil(len(places) / 2))]
        total = sum(float(p.get("hours") or 2) + 0.6 for p in top)  # +0.6 h road time per stop
        core = max(2, min(6, round(total / 8.5)))
        km = trip.get("crow_km", 0)
        if km > 700:
            core += 1  # a long journey deserves an extra day there
        llm_days = (trip.get("llm_days") or {}).get("days")
        wv_hint = None
        m = re.search(r"(\d)\s*[-–to]+\s*(\d)\s*day", (trip.get("wikivoyage") or {}).get("see", "") + (trip.get("wikivoyage") or {}).get("understand", ""), re.I)
        if m:
            wv_hint = (int(m.group(1)) + int(m.group(2))) / 2
        votes = [core] + ([int(llm_days)] if llm_days else []) + ([round(wv_hint)] if wv_hint else [])
        # learn from what travellers actually chose for this destination, not from our own past suggestions
        prior = memory.prior("days", f"chosen:{trip['destination']['name']}")
        if prior and prior["n"] >= 2:
            votes.append(round(prior["value"]))
        suggested = int(round(sum(votes) / len(votes)))
        suggested = max(2, min(7, suggested))
        total_hours = total
        far = trip.get("crow_km", 0) > 350
        options = []
        for n in range(max(1, suggested - 1), suggested + 3):
            cover = min(len(places), max(1, int(n * 3.3 - (0.8 if n > 1 else 0))))
            options.append(
                {
                    "days": n,
                    "label": "Quick taste" if n < suggested else "Recommended" if n == suggested else "Relaxed" if n == suggested + 1 else "Deep dive",
                    "covers": cover,
                    "pace": "fast" if n < suggested else "balanced" if n == suggested else "relaxed",
                }
            )
        trip["days_advice"] = {
            "suggested": suggested,
            "min": max(1, suggested - 1),
            "max": suggested + 2,
            "reason": ((trip.get("llm_days") or {}).get("reason") if str((trip.get("llm_days") or {}).get("days")) == str(suggested) else None)
            or f"The {len(top)} best of {len(places)} worthwhile places need about {total_hours:.0f} hours including road time; {'the long journey favours an extra night' if far else 'it is close enough for a short trip'}.",
            "options": options,
            "signals": {"heuristic": core, "llm": llm_days, "wikivoyage": wv_hint, "learned": prior["value"] if prior else None},
        }
        ctx.save()
        return trip["days_advice"]
