"""Advisory agents that run once the transport option is chosen: stay, food, safety, style (clothing +
poses), packing, travel notes, and the learner that records outcomes."""
from __future__ import annotations

import re
from datetime import date, timedelta

from .. import memory
from ..tools import fares as F
from ..tools import pricing as P
from .base import Agent, TripContext, inr

GENERIC_WARNINGS = [
    ("warning", "Forest stretches on many ghat routes (e.g., Bandipur–Muthanga NH766) are closed to traffic roughly 9 PM–6 AM; plan to clear them in daylight."),
    ("local", "Mobile network is patchy in hills; download offline maps and keep ₹2,000–3,000 cash for small shops and fuel pumps."),
    ("safety", "Monsoon and post-monsoon trails have leeches: wear socks, carry salt, avoid tall grass."),
]


_MONTHS = ["january", "february", "march", "april", "may", "june", "july", "august", "september", "october", "november", "december"]
_SEASONS = {"monsoon": {6, 7, 8, 9}, "rainy season": {6, 7, 8, 9}, "rains": {6, 7, 8, 9}, "winter": {11, 12, 1, 2},
            "summer": {3, 4, 5}, "post-monsoon": {10, 11}, "pre-monsoon": {4, 5}}
_MON_RE = r"(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*"


def _months_in(text: str) -> set[int]:
    """Months a tip is about: ranges ('June to September', 'Nov–Feb'), single months and season words."""
    t = text.lower()
    out: set[int] = set()
    for m in re.finditer(_MON_RE + r"\.?\s*(?:to|-|–|till|until|and)\s*" + _MON_RE, t):
        a = [x[:3] for x in _MONTHS].index(m.group(1)) + 1
        b = [x[:3] for x in _MONTHS].index(m.group(2)) + 1
        k = a
        while True:
            out.add(k)
            if k == b:
                break
            k = k % 12 + 1
        t = t.replace(m.group(0), " ")
    for m in re.finditer(r"\b" + _MON_RE + r"\b", t):
        w = m.group(0)
        if w in ("may", "mar") and not re.search(r"\b(in|during|of|from|by|until|till|early|late|mid)\s+" + w + r"\b", t):
            continue  # "may be closed", "mar" — not a month
        out.add([x[:3] for x in _MONTHS].index(m.group(1)) + 1)
    for word, ms in _SEASONS.items():
        if re.search(r"\b" + re.escape(word) + r"\b", t) and not re.search(r"(avoid|unlike|except|outside)\s+(the\s+)?" + re.escape(word), t):
            out |= ms
    return out


_ANECDOTE = re.compile(r"\b(we|our|us|i|my|me)\b", re.I)
_CUR = r"(?:₹|inr|rs\.?)\s?[\d,]+"
_PRICEY = re.compile(_CUR + r"\s*(?:-|–|to)?\s*[\d,]*\s*(?:/|per\s*)(?:night|day|room)|(?:homestay|hotel|room|dorm|stay|scooter|scooty|bike|rental)[^.]{0,40}" + _CUR
                     + "|" + _CUR + r"[^.]{0,25}(?:per night|a night|/night|per day|a day|/day)", re.I)
_STAY_TALK = re.compile(r"look for options|homestay at|stay at|\bbook\w*\s+(?:a |the |your )?(?:homestays?|hotels?|stays?|accommodations?|guesthouses?)|reserve accommodation|check into", re.I)
_JUNK = re.compile(r"trip (?:cost|under|budget)|genuinely doable|(?:the )?same route|as above|click here|sim cards?", re.I)
_GENERIC_PLACE = {"falls", "beach", "temple", "point", "garden", "gardens", "valley", "church", "palace", "museum", "viewpoint",
                  "waterfall", "island", "national", "sanctuary", "river", "rafting", "trek", "trekking", "camp", "market", "estate",
                  "coorg", "manali", "ooty", "goa", "lake", "beaches", "forest", "views", "sunset", "sunrise", "basilica", "cruise"}
_FRAGMENT = re.compile(r"^\s*(?:\||(?:yes|no)\b[ ,]|(?:this|that|these|it)\s+(?:corridor|road|route|stretch|place|one|spot)\b|also\b|and\b)", re.I)
_DATE_RANGE = re.compile(r"\b(\d{1,2})\s*(?:-|–|to)\s*(\d{1,2})\s+(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*|"
                         r"\b(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\s+(\d{1,2})\s*(?:-|–|to)\s*(\d{1,2})\b", re.I)


def _dates_miss(text: str, trip: dict) -> bool:
    """'Carnival 6-9 February' on a 1-4 February trip: an event the traveller won't see."""
    try:
        a = date.fromisoformat(trip["start_date"])
        b = date.fromisoformat(trip.get("end_date") or trip["start_date"])
    except Exception:  # noqa: BLE001
        return False
    for m in _DATE_RANGE.finditer(text):
        if m.group(1):
            d1, d2, mon = int(m.group(1)), int(m.group(2)), m.group(3)
        else:
            mon, d1, d2 = m.group(4), int(m.group(5)), int(m.group(6))
        mi = [x[:3] for x in _MONTHS].index(mon.lower()[:3]) + 1
        for yr in {a.year, b.year}:
            try:
                e1, e2 = date(yr, mi, d1), date(yr, mi, d2)
            except ValueError:
                continue
            if e2 >= a and e1 <= b:
                return False
        return True
    return False


_NOT_SAFETY = ("accommodation", "budget", "destination", "food", "sightseeing", "stay", "shopping")
_CLOCK = re.compile(r"\b(\d{1,2})(?::(\d{2}))?\s*(am|pm)\b", re.I)


def _itinerary_clash(text: str, trip: dict) -> bool:
    """A tip that says 'Doddabetta at 5:30 AM' while the plan visits it at 4:50 PM only confuses."""
    times = [(int(h) % 12 + (12 if ap.lower() == "pm" else 0) + int(m or 0) / 60) for h, m, ap in _CLOCK.findall(text)]
    if not times or re.search(r"\b(close[sd]?|closing|opens?|until|till|shut)\b", text, re.I):
        return False  # opening/closing hours are not a suggested visit time
    low = text.lower()
    for day in (trip.get("itinerary") or {}).get("days", []):
        for it in day.get("items", []):
            if it.get("kind") != "place" or not it.get("title"):
                continue
            head = re.sub(r"\s*[,(].*$", "", it["title"]).lower()
            words = [w for w in re.findall(r"[a-z']{5,}", head) if w not in _GENERIC_PLACE]
            if not (head in low or any(re.search(r"\b" + re.escape(w) + r"\b", low) for w in words)):
                continue
            mm = _CLOCK.match(str(it.get("time") or "").strip())
            if not mm:
                continue
            at = int(mm.group(1)) % 12 + (12 if mm.group(3).lower() == "pm" else 0) + int(mm.group(2) or 0) / 60
            if all(abs(x - at) > 3 for x in times):
                return True
    return False


def _evening(clock: str | None) -> bool:
    m = _CLOCK.search(str(clock or ""))
    if not m:
        return False
    h = int(m.group(1)) % 12 + (12 if m.group(3).lower() == "pm" else 0)
    return h >= 18 or h < 4


def _key(text: str) -> set[str]:
    body = text.split(":", 1)[1] if ":" in text[:60] else text
    return set(re.findall(r"[a-z]{4,}", body.lower()))


def clean_advice(items: list[dict], trip: dict, *, text_key: str = "text", for_safety: bool = False) -> list[dict]:
    """Drop duplicates, advice for other seasons (monsoon leeches in January), first-person anecdotes, prices that
    contradict the app's own numbers, and stay tips filed under safety."""
    try:
        month = date.fromisoformat(trip["start_date"]).month
        months_trip = {month, date.fromisoformat(trip.get("end_date") or trip["start_date"]).month}
    except Exception:  # noqa: BLE001
        months_trip = set()
    out: list[dict] = []
    keys: list[set[str]] = []
    for it in items:
        txt = str(it.get(text_key) or "").strip()
        if len(txt) < 12:
            continue
        ms = _months_in(txt)
        if ms and months_trip and not (ms & months_trip):
            continue
        if _ANECDOTE.search(re.sub(r"[\"“”‘’'].*?[\"“”‘’']", "", txt)):
            continue
        if _PRICEY.search(txt) or _JUNK.search(txt) or _FRAGMENT.search(txt) or _itinerary_clash(txt, trip) or _dates_miss(txt, trip):
            continue
        mode = (trip.get("transport") or {}).get("chosen_id")
        ocity = ((trip.get("origin") or {}).get("name") or "").lower()
        if mode not in ("ride", "car", "hybrid") and (re.search(r"\b(?:nh|sh)[\s-]?\d+", txt, re.I) or (ocity and re.search(r"\bleave\s+" + re.escape(ocity), txt.lower()))):
            continue  # driving-route advice on a bus/train/flight trip (and web routes from other cities)
        if for_safety and (_STAY_TALK.search(txt) or str(it.get("category") or "").lower().startswith(_NOT_SAFETY)):
            continue
        if re.search(r"beat (the )?traffic", txt, re.I) and ((trip.get("transport") or {}).get("chosen_id") not in ("ride", "car")):
            continue
        k = _key(txt)
        if any(len(k & k2) >= (0.5 if min(len(k), len(k2)) >= 4 else 0.75) * max(1, min(len(k), len(k2))) for k2 in keys):
            continue
        keys.append(k)
        out.append(it)
    return out


def sane_area(area: str | None, trip: dict) -> str:
    """Booking feeds label Coorg hotels '900 m from Humanabad Station' (a town 500 km away). Keep a landmark only
    if it is a known place of this trip, the town centre/a beach/a lake, or a railway station near the destination."""
    a = (area or "").strip()
    m = re.match(r"([\d.]+\s*k?ms?)\s+from\s+(.+)$", a, re.I)
    if not m:
        return a
    mark = m.group(2).strip()
    low = mark.lower()
    if re.search(r"city cent(re|er)|beach|lake|bus stand|airport|market|temple|falls|fort|church|garden|peak|point", low):
        return a
    if any(_key(mark) & _key(p["name"]) for p in trip.get("places") or []):
        return a
    if "station" in low:
        # a "station" landmark only makes sense if the destination has a railway station nearby (Madikeri has none)
        from ..tools import trains as T
        d = trip.get("destination") or {}
        if T.nearest_stations(d.get("lat", 0), d.get("lon", 0), n=1, max_km=25, major_only=False):
            return a
        return ""
    return a


class StayAgent(Agent):
    name = "stay"
    title = "Stay Scout"
    emoji = "🏨"
    description = "Picks the right stay tier for the budget and the best area to base yourself."

    async def run(self, ctx: TripContext, **kw) -> dict:
        trip = ctx.trip
        n = int(trip.get("travellers") or 1)
        nights = int(trip.get("nights") or 0)
        dest = trip["destination"]["name"]
        start = date.fromisoformat(trip["start_date"])
        weekend_nights = sum(1 for i in range(nights) if (start + timedelta(days=i)).weekday() >= 4)
        alloc = float((trip.get("allocation") or {}).get("stay") or 0)
        try:
            await P.ensure(trip)
            await P.market(trip, want=("hotels",))
        except Exception:  # noqa: BLE001
            pass
        live_t = P.hotel_tiers(trip)
        lm = P.live_mult(trip, "stay")
        live_basis = "web prices today" if (trip.get("pricing") or {}).get("mode") == "live" else "web prices, season-adjusted"
        tiers = []
        for t in ("hostel", "budget", "mid", "premium"):
            lt = live_t.get(t)
            if lt and lt["n"] >= 2:
                c = F.stay_cost(t, nights, n, dest, mult=lm, live_per_night=lt["median"], live_basis=live_basis)
                c["hotels"] = [dict(h, area=sane_area(h.get("area"), trip), price_trip=int(round(h["price"] * lm / 50) * 50)) for h in lt["examples"]]
                c["live"] = True
            else:
                c = F.stay_cost(t, nights, n, dest, mult=P.mult(trip, "stay"))
            tiers.append(c)
        fit = [t for t in tiers if t["total"] <= alloc] if alloc else tiers[:2]
        rec = fit[-1] if fit else min(tiers, key=lambda t: t["total"])
        # same money, more privacy: prefer a room over dorm beds when they cost about the same
        if rec["tier"] == "hostel":
            room = next(t for t in tiers if t["tier"] == "budget")
            if room["total"] <= rec["total"] * 1.05:
                rec = room
        # base area: centroid of the top itinerary places vs the town centre
        places = [p for p in trip.get("places", []) if p.get("lat")][:8]
        area = dest
        wv = (trip.get("wikivoyage") or {}).get("sleep", "")
        if places:
            lat = sum(p["lat"] for p in places) / len(places)
            lon = sum(p["lon"] for p in places) / len(places)
            near = min(places, key=lambda p: (p["lat"] - lat) ** 2 + (p["lon"] - lon) ** 2)
            area = f"around {near['name']} / {dest} town"
        j = await self.ask(
            "You are an Indian travel concierge. Answer concisely.",
            f"Destination {dest}. {n} traveller(s), {nights} night(s), stay budget ₹{int(alloc)}. Wikivoyage sleep notes: {wv[:1500]}\n"
            "Return JSON {\"areas\":[{\"name\":str,\"why\":str<=110,\"good_for\":str<=50}], \"stay_types\":[str], \"booking_tips\":[str]} (3 areas, 3 tips, mention price ranges in ₹).",
            tier="fast", max_tokens=700,
        )
        checkin, checkout = trip["start_date"], (start + timedelta(days=max(1, nights))).isoformat()
        q = dest.replace(" ", "+")
        out = {
            "recommended": rec, "tiers": tiers, "nights": nights, "weekend_nights": weekend_nights, "base_area": area,
            "price_note": "; ".join((trip.get("pricing") or {}).get("reasons", [])[:2]),
            "hotels_source": ((trip.get("market") or {}).get("hotels") or {}).get("url"),
            "areas": (j or {}).get("areas") or [{"name": dest + " town", "why": "Central to most sights, easy food and rentals.", "good_for": "first-timers"}],
            "stay_types": (j or {}).get("stay_types") or ["Homestay", "Budget resort", "Hostel dorm"],
            "booking_tips": (j or {}).get("booking_tips") or ["Book 7–10 days ahead for weekends.", "Homestays include breakfast—ask.", "Check if the stay is on a 4×4-only road."],
            "links": {
                "Booking.com": f"https://www.booking.com/searchresults.html?ss={q}&checkin={checkin}&checkout={checkout}&group_adults={n}",
                "Airbnb": f"https://www.airbnb.co.in/s/{q}/homes?checkin={checkin}&checkout={checkout}&adults={n}",
                "MakeMyTrip": f"https://www.makemytrip.com/hotels/hotel-listing/?city={q}&checkin={checkin}&checkout={checkout}",
                "Hostelworld": f"https://www.hostelworld.com/search?search_keywords={q}&date_from={checkin}&date_to={checkout}",
            },
        }
        trip["stay"] = out
        ctx.log(self.name, f"{rec['label']} · ₹{rec['total']:,} for {nights} night(s) · base {area}")
        ctx.save()
        return out


STATE_DISHES = {
    "kerala": [("Puttu & kadala curry", "Steamed rice-coconut logs with black chickpea curry", "Any tea shop, mornings", "₹60–100"), ("Kerala parotta & beef/chicken fry", "Flaky layered parotta with spicy fry", "Thattukadas after 6 PM", "₹120–200"), ("Appam with stew", "Lacy rice hoppers with coconut-milk stew", "Homestays, breakfast", "₹80–150"), ("Malabar biryani", "Short-grain kaima rice, fragrant and mild", "Kozhikode/Wayanad restaurants", "₹180–280"), ("Kappa & meen curry", "Tapioca with red fish curry", "Toddy shops, local messes", "₹150–250"), ("Pazhampori & chai", "Banana fritters with strong tea", "Any bakery", "₹30–50")],
    "karnataka": [("Masala dosa & filter coffee", "Crisp dosa, red chutney", "Darshinis", "₹60–120"), ("Bisi bele bath", "Spiced lentil-rice", "Lunch messes", "₹80–120"), ("Mysore pak", "Ghee-heavy sweet", "Sweet shops", "₹40/piece"), ("Ragi mudde & nati chicken", "Finger-millet balls with village chicken curry", "Highway dhabas", "₹200–300"), ("Mangalorean fish curry", "Coconut-tamarind curry", "Coastal restaurants", "₹200–350"), ("Coorg pandi curry", "Kodava pork with kachampuli vinegar", "Coorg homestays", "₹250–400")],
    "tamil nadu": [("Idli-vada-sambar", "Soft idlis, crisp vada", "Messes, mornings", "₹50–90"), ("Chettinad chicken", "Pepper-heavy, fiery", "Chettinad restaurants", "₹200–300"), ("Pongal", "Rice-lentil comfort food", "Breakfast", "₹60–100"), ("Filter coffee", "Decoction + frothy milk", "Everywhere", "₹20–40"), ("Kothu parotta", "Chopped parotta stir-fry", "Street stalls at night", "₹100–160"), ("Jigarthanda", "Almond-gum milk dessert drink", "Madurai", "₹60–100")],
    "goa": [("Fish thali", "Rice, curry, fried fish", "Local joints, lunch", "₹150–300"), ("Pork vindaloo", "Tangy-spicy Goan classic", "Goan restaurants", "₹250–400"), ("Prawn balchao", "Pickled prawn relish", "Beach shacks", "₹300–450"), ("Poee & ros omelette", "Goan bread with gravy", "Street carts", "₹60–120"), ("Bebinca", "Layered coconut dessert", "Bakeries", "₹100–200"), ("Feni", "Cashew spirit", "Tavernas", "₹80–200")],
    "maharashtra": [("Vada pav", "Potato fritter in bread", "Street stalls", "₹15–30"), ("Misal pav", "Spicy sprout curry", "Breakfast joints", "₹70–120"), ("Thalipeeth", "Multigrain flatbread", "Homely restaurants", "₹80–120"), ("Malvani fish curry", "Coastal coconut curry", "Konkan coast", "₹200–350"), ("Puran poli", "Sweet lentil flatbread", "Festivals/sweet shops", "₹30–60"), ("Pav bhaji", "Buttery mash with bread", "Evening stalls", "₹80–150")],
    "rajasthan": [("Dal baati churma", "Baked wheat balls, lentils, sweet crumble", "Thali places", "₹200–350"), ("Laal maas", "Fiery mutton curry", "Jodhpur/Jaipur", "₹350–500"), ("Pyaaz kachori", "Onion-stuffed kachori", "Jaipur mornings", "₹30–50"), ("Ghevar", "Honeycomb sweet", "Sweet shops", "₹60–120"), ("Ker sangri", "Desert beans & berries", "Thalis", "₹150–250"), ("Lassi", "Thick yogurt drink", "Everywhere", "₹40–80")],
    "himachal pradesh": [("Siddu", "Steamed stuffed bread", "Local dhabas", "₹60–120"), ("Madra", "Chickpeas in yogurt gravy", "Dham feasts", "₹120–200"), ("Thukpa & momos", "Tibetan noodle soup/dumplings", "Hill cafes", "₹100–200"), ("Trout", "Pan-fried river trout", "Riverside restaurants", "₹350–500"), ("Babru", "Himachali kachori", "Breakfast", "₹40–80"), ("Chha gosht", "Lamb in gram-flour yogurt gravy", "Chamba", "₹300–450")],
    "uttarakhand": [("Kafuli", "Spinach-fenugreek stew", "Garhwali kitchens", "₹100–180"), ("Aloo ke gutke", "Spiced potatoes with bhang chutney", "Dhabas", "₹60–120"), ("Bal mithai", "Chocolate-like khoya sweet", "Almora", "₹40/piece"), ("Chainsoo", "Roasted black-gram curry", "Homestays", "₹100–180"), ("Mandua roti", "Finger-millet roti", "Villages", "₹20–40"), ("Bhatt ki churkani", "Black soybean curry", "Kumaon", "₹100–160")],
    "west bengal": [("Kathi roll", "Egg-paratha wrap", "Street stalls", "₹60–120"), ("Mishti doi", "Sweet set yogurt", "Sweet shops", "₹30–60"), ("Macher jhol", "Light fish curry", "Home-style restaurants", "₹150–250"), ("Kosha mangsho", "Slow-cooked mutton", "Kolkata", "₹300–450"), ("Puchka", "Bengali pani puri", "Street", "₹20–40"), ("Rosogolla", "Spongy syrup sweet", "Everywhere", "₹15–30")],
    "delhi": [("Chole bhature", "Chickpeas with fried bread", "Old Delhi", "₹100–180"), ("Butter chicken", "The original", "Moti Mahal etc.", "₹350–500"), ("Parathas", "Stuffed, ghee-fried", "Paranthe Wali Gali", "₹80–150"), ("Kebabs", "Jama Masjid lanes", "Old Delhi evenings", "₹150–300"), ("Daulat ki chaat", "Winter milk-foam sweet", "Chandni Chowk", "₹50–100"), ("Kulfi falooda", "Frozen dessert", "Everywhere", "₹60–120")],
    "uttar pradesh": [("Tunday kababi", "Melt-in-mouth galouti kebabs", "Lucknow", "₹150–250"), ("Banarasi chaat", "Tamatar chaat, tikki", "Varanasi lanes", "₹40–80"), ("Malaiyo", "Winter saffron milk foam", "Varanasi mornings", "₹40–60"), ("Awadhi biryani", "Dum-cooked, subtle", "Lucknow", "₹200–300"), ("Petha", "Ash-gourd sweet", "Agra", "₹40–80"), ("Bedmi puri & aloo", "Spiced lentil puri", "Breakfast stalls", "₹40–70")],
    "gujarat": [("Gujarati thali", "Sweet-savoury unlimited thali", "Thali houses", "₹250–450"), ("Dhokla & khandvi", "Steamed gram-flour snacks", "Farsan shops", "₹40–80"), ("Fafda-jalebi", "Sunday breakfast ritual", "Street", "₹60–100"), ("Undhiyu", "Winter mixed-veg casserole", "Surat", "₹150–250"), ("Dabeli", "Spiced potato bun", "Kutch/street", "₹20–40"), ("Sev tameta", "Tomato curry with sev", "Dhabas", "₹80–140")],
    "andhra pradesh": [("Andhra meals", "Fiery unlimited thali", "Messes", "₹120–200"), ("Gongura mutton", "Sorrel-leaf mutton", "Restaurants", "₹300–450"), ("Pesarattu", "Green-gram dosa with upma", "Breakfast", "₹60–100"), ("Bamboo chicken", "Cooked in bamboo", "Araku/Lambasingi", "₹300–400"), ("Pulihora", "Tamarind rice", "Temples/street", "₹40–80"), ("Putharekulu", "Paper-thin rice sweet", "Atreyapuram", "₹30/piece")],
    "telangana": [("Hyderabadi biryani", "Dum kacchi biryani", "Old City", "₹250–400"), ("Haleem", "Slow-cooked meat-wheat porridge", "Ramzan season", "₹200–300"), ("Irani chai & Osmania biscuits", "Cafe ritual", "Irani cafes", "₹40–80"), ("Pathar ka gosht", "Stone-grilled mutton", "Hyderabad", "₹350–500"), ("Qubani ka meetha", "Apricot dessert", "Restaurants", "₹100–150"), ("Sarva pindi", "Savoury rice pancake", "Homes/dhabas", "₹60–100")],
}


class FoodAgent(Agent):
    name = "food"
    title = "Food Guide"
    emoji = "🍛"
    description = "Must-try dishes, where to eat, and what meals will cost."

    async def run(self, ctx: TripContext, **kw) -> dict:
        trip = ctx.trip
        n = int(trip.get("travellers") or 1)
        days = int(trip.get("days") or 3)
        dest = trip["destination"]["name"]
        alloc = float((trip.get("allocation") or {}).get("food") or 0)
        tiers = [F.food_cost(t, days, n, dest, mult=P.mult(trip, "food")) for t in ("budget", "mid", "premium")]
        fit = [t for t in tiers if t["total"] <= alloc] if alloc else tiers[:1]
        rec = fit[-1] if fit else tiers[0]
        eat = (trip.get("wikivoyage") or {}).get("eat", "")
        j = await self.ask(
            "You are a food writer who knows regional Indian cuisine deeply.",
            f"Destination {dest}, {trip['destination'].get('state','')}. Notes: {eat[:1500]}\n"
            "Return JSON {\"dishes\":[{\"name\":str,\"what\":str<=90,\"where\":str<=70,\"price\":str}], \"eateries\":[{\"name\":str,\"why\":str<=80}], \"tips\":[str]} — 6 dishes, 4 eateries, 3 tips.",
            tier="fast", max_tokens=900,
        )
        dishes = (j or {}).get("dishes")
        if not dishes:
            st = (trip["destination"].get("state") or "").lower()
            dishes = [{"name": a, "what": b, "where": c, "price": dd} for a, b, c, dd in STATE_DISHES.get(st, [])]
        if not dishes:
            dishes = []
            for m in re.finditer(r"\b([A-Z][a-z]+(?: [A-Z][a-z]+){0,2})\b(?= is a| are a| \(| –| -)", eat):
                dishes.append({"name": m.group(1), "what": "Local speciality", "where": "Local messes", "price": "₹80–200"})
                if len(dishes) >= 6:
                    break
        out = {"recommended": rec, "tiers": tiers, "dishes": dishes, "eateries": (j or {}).get("eateries") or [], "tips": (j or {}).get("tips") or ["Eat where the drivers eat.", "Carry a water bottle; refill at stays."]}
        trip["food"] = out
        ctx.log(self.name, f"{len(dishes)} dishes · ₹{rec['per_person_day']}/person/day")
        ctx.save()
        return out


class SafetyAdvisor(Agent):
    name = "safety"
    title = "Safety Advisor"
    emoji = "🛡️"
    description = "Daylight rules, forest closures, weather, women-safety and emergency info."

    async def run(self, ctx: TripContext, **kw) -> dict:
        trip = ctx.trip
        dest = trip["destination"]["name"]
        tips = trip.get("tips") or []
        chosen = next((o for o in (trip.get("transport") or {}).get("options", []) if o["id"] == (trip.get("transport") or {}).get("chosen_id")), None)
        wx = trip.get("weather") or {}
        items: list[dict] = []
        for w in trip.get("warnings") or []:
            items.append({"category": "warning", "text": w, "source": "reviews"})
        for t in tips:
            if t["category"] in ("warning", "safety", "timing") and len(items) < 14:
                items.append({"category": t["category"], "text": t["text"], "source": t.get("source", "web")})
        if chosen:
            for s in chosen.get("safety_notes", []):
                items.append({"category": "transport", "text": s, "source": chosen["title"]})
        if wx.get("rain_total_mm", 0) > 20:
            items.append({"category": "weather", "text": f"Rain expected ({wx['rain_total_mm']} mm over the trip): waterfalls will be strong but slippery; ghat roads get foggy after 4 PM.", "source": "open-meteo"})
        if wx.get("tmax", 0) >= 35:
            items.append({"category": "weather", "text": f"Heat up to {wx['tmax']:.0f}°C: do treks before 10 AM, carry ORS.", "source": "open-meteo"})
        if trip.get("gender") in ("female",):
            items.append({"category": "women", "text": "Prefer trains/buses that arrive after 6 AM; share live location; women-only seats exist on state buses and ladies' coaches on most trains.", "source": "general"})
        items = clean_advice(items, trip, for_safety=True)
        seen = {re.sub(r"[^a-z]", "", i["text"].lower())[:50] for i in items}
        elev = wx.get("elevation") or 0
        gate = (trip.get("transport") or {}).get("forest_gate")
        mon = date.fromisoformat(trip["start_date"]).month
        generic = [(c, t_) for c, t_ in GENERIC_WARNINGS
                   if ("Forest stretches" in t_ and gate) or ("network" in t_ and elev > 600) or ("leeches" in t_ and elev > 400 and mon in (6, 7, 8, 9, 10, 11))]
        if gate:
            generic = [(c, t_.replace("Forest stretches on many ghat routes (e.g., Bandipur–Muthanga NH766) are", f"{gate} is")) for c, t_ in generic]
        for cat, text in generic:
            k = re.sub(r"[^a-z]", "", text.lower())[:50]
            if k not in seen and len(items) < 16:
                items.append({"category": cat, "text": text, "source": "general"})
        j = await self.ask(
            "You are a safety-minded Indian travel expert. Keep every item actionable.",
            f"Destination {dest}. Mode: {chosen['title'] if chosen else 'unknown'}. Month {trip.get('travel_month')}. Traveller profile: {trip.get('travellers')} person(s), {trip.get('gender','any')}.\n"
            f"Current notes:\n" + "\n".join(f"- {i['text']}" for i in items) +
            "\nReturn JSON {\"items\":[{\"category\":str,\"text\":str<=170}], \"emergency\":[{\"name\":str,\"number\":str}]} — dedupe, max 12 items, keep the specific ones (times, roads). "
            "You may add up to 2 well-known destination-specific SAFETY items (hazards, closures, scams). No sightseeing, food or hotel suggestions. Never invent times, prices, road numbers or routes.",
            tier="fast", max_tokens=1100,
        )
        if j and isinstance(j.get("items"), list) and len(j["items"]) >= 4:
            ai = [{"category": str(i.get("category", "general")), "text": str(i.get("text", ""))[:180], "source": "advisor"} for i in j["items"] if isinstance(i, dict) and i.get("text")]
            src = " ".join([i["text"] for i in items] + [t["text"] for t in tips] + [m.get("text", "") for m in (trip.get("must_know") or [])])
            if chosen:
                src += " " + " ".join(f"{l.get('title','')} {l.get('depart','')} {l.get('arrive','')} {l.get('detail','')} {l.get('from','')} {l.get('to','')}" for l in chosen.get("legs", []))
            src_n = re.sub(r"[\s-]+", "", src.lower())

            def grounded(text: str) -> bool:
                for fig in re.findall(r"\d{1,2}[:.]\d{2}\s*(?:am|pm)?|\b\d{1,2}\s*(?:am|pm)\b|(?:₹|inr|rs\.?)\s?[\d,]+|\b(?:nh|sh)[\s-]?\d+[a-z]?\b|\d[\d,]*\s*km\b|\b\d{1,2}\s*h\s*\d{1,2}\s*m\b", text.lower()):
                    if re.sub(r"[\s-]+", "", fig) not in src_n:
                        return False
                return True

            ai = clean_advice([a for a in ai if grounded(a["text"])], trip, for_safety=True)
            if len(ai) >= 4:
                items = ai
        items = items[:12]
        emergency = (j or {}).get("emergency") or [{"name": "All emergencies", "number": "112"}, {"name": "Tourist helpline", "number": "1363"}, {"name": "Ambulance", "number": "108"}, {"name": "Women helpline", "number": "1091"}]
        out = {"items": items, "emergency": emergency}
        trip["safety"] = out
        ctx.log(self.name, f"{len(items)} safety items")
        ctx.save()
        return out


OUTFITS = {
    "waterfall": {"any": "Quick-dry shorts/track pants, rubber-sole sandals or trail shoes, a spare tee in a dry bag", "female": "Quick-dry co-ord or athleisure, hair tied, waterproof pouch for phone", "male": "Quick-dry shorts, light tee, floaters with grip"},
    "viewpoint": {"any": "Layer a light jacket over a solid-colour tee—wind at the top; earthy/sunset tones pop against green", "female": "Flowy maxi or earthy-toned dress with a denim/jute jacket; sneakers for the climb, change for the shot", "male": "Solid tee + overshirt, chinos or cargo, sneakers; a cap for sun"},
    "trek": {"any": "Trekking shoes with grip, full-length leggings/track pants (leeches, thorns), breathable top, cap", "female": "Leggings + sports top + light windcheater, hair bun, no jewellery", "male": "Trek pants, dry-fit tee, ankle-support shoes"},
    "wildlife": {"any": "Muted olive/khaki/brown clothes, full sleeves, closed shoes—no bright colours or perfume", "female": "Khaki shirt, olive pants, bandana", "male": "Olive tee, cargo pants, cap"},
    "water": {"any": "Light cotton, sunglasses, hat; bamboo-raft rides splash—carry a change", "female": "Pastel cotton dress or shirt-dress with a straw hat; waterproof footwear", "male": "Linen shirt (half-buttoned looks great by the lake), shorts, boat shoes"},
    "culture": {"any": "Modest: shoulders and knees covered; slip-on footwear (you'll remove shoes)", "female": "Kurta set / saree in jewel tones; dupatta doubles as a head cover", "male": "Kurta or collared shirt with trousers; no shorts"},
    "nature": {"any": "Earthy or white outfits against greens; light layers; closed shoes for plantations", "female": "White or mustard dress / shirt-dress; a wide hat", "male": "White or beige shirt with rolled sleeves, chinos"},
    "market": {"any": "Comfortable, pockets, crossbody bag worn in front", "female": "Kurti/palazzo or jeans + top, crossbody bag", "male": "Tee + jeans, small backpack worn front in crowds"},
    "experience": {"any": "Whatever you can move in; check the activity's rules (closed shoes for ziplines)", "female": "Athleisure, hair tied", "male": "Athleisure, closed shoes"},
    "sightseeing": {"any": "Comfortable layers and walking shoes", "female": "Casual dress or jeans + top, flats", "male": "Tee + jeans, sneakers"},
}
POSES = {
    "waterfall": ["Stand at the viewing deck or bridge, back to camera, arms wide; slow shutter for silky water", "Sit on a dry rock well away from the current, looking at the falls", "Close-up with spray: laugh, hair blowing, 0.5× lens from low angle"],
    "viewpoint": ["Walk away from the camera along the ridge; shoot from behind at waist level", "Sit on a bench or rock well back from the drop, side profile, horizon at one-third", "Silhouette at golden hour: arms up or hat held out"],
    "trek": ["Mid-stride on the trail, looking ahead, shot from below", "Hands on knees, catching breath, candid smile", "Summit jump or peace sign with the valley behind"],
    "wildlife": ["Binoculars up, looking off-frame; shoot from the jeep behind", "Quiet candid with the forest as backdrop—no flash", "Frame through the jeep's window bars"],
    "water": ["Bamboo raft: sit sideways, hand trailing in water", "Reflection shot—stand at the shore at sunrise", "Lean on the rail, look at the horizon"],
    "culture": ["Framed in a doorway, soft light, hands folded", "Walk through pillars, look back over the shoulder", "Detail shot: hands on carved stone/bell"],
    "nature": ["Walk between rows of tea/coffee, fingers brushing the leaves", "Sit on the plantation steps with a cup of local coffee", "Twirl shot with a flowy outfit; wide lens"],
    "market": ["Holding spices/produce, chatting with the vendor (ask first)", "Candid walking shot with motion blur", "Close-up of hands with purchases"],
    "experience": ["Action shot mid-activity", "Gear-up candid", "Group jump"],
    "sightseeing": ["Candid walking shot", "Over-the-shoulder look back", "Sitting on steps, relaxed"],
}


UNSAFE_POSE = re.compile(r"stand(?:ing)?\s+(?:up\s+)?(?:in|on)\s+(?:the\s+)?(?:raft|boat|kayak|canoe)|foot on the edge|lean(?:ing)?\s+(?:out|over)|hang(?:ing)?\s+(?:off|over)|"
                         r"(?:on|at) the (?:very )?edge of (?:the )?(?:cliff|drop|falls|ridge)|cliff[- ]edge|(?:sit|stand|perch)\w*\s+on\s+(?:the\s+)?(?:deck\s+|boat\s+)?rail(?:ing)?s?\b|climb\w*\s+(?:over\s+)?(?:the\s+)?(?:railing|barrier|fence)|"
                         r"rock in (?:the )?(?:flowing|rushing) water|dangl|(?<!water's )(?<!lake's )\bedge\b(?! of the (?:water|lake|pond|shore))", re.I)


class StyleAgent(Agent):
    name = "style"
    title = "Style & Poses"
    emoji = "📸"
    description = "Outfit ideas and 3 poses per viewpoint, tuned to weather and who's travelling."

    async def run(self, ctx: TripContext, **kw) -> dict:
        trip = ctx.trip
        g = (trip.get("gender") or "any").lower()
        g = g if g in ("female", "male") else "any"
        wx = trip.get("weather") or {}
        cool = (wx.get("tmin") or 20) < 16
        rainy = (wx.get("rain_total_mm") or 0) > 15
        spots: list[dict] = []
        seen = set()
        for day in (trip.get("itinerary") or {}).get("days", []):
            for it in day["items"]:
                if it["kind"] != "place" or it["title"] in seen:
                    continue
                seen.add(it["title"])
                tag = next((t for t in it.get("tags", []) if t in OUTFITS), "sightseeing")
                outfit = OUTFITS[tag].get(g) or OUTFITS[tag]["any"]
                if cool:
                    outfit += "; add a fleece/shawl for early mornings"
                if rainy:
                    outfit += "; pack a poncho, avoid white"
                spots.append({"day": day["day"], "place": it["title"], "tag": tag, "outfit": outfit, "poses": POSES[tag], "golden_hour": it.get("golden_hour"), "image": it.get("image"), "time": it.get("time")})
        j = await self.ask(
            "You are a travel stylist and photographer for Indian destinations. Practical, specific, inclusive.",
            f"Destination {trip['destination']['name']}, weather {wx.get('summary','?')}, traveller: {g}. Spots: " + "; ".join(f"{s['place']} ({s['tag']}, visiting {s.get('time') or '?'})" for s in spots[:8]) +
            "\nReturn JSON {\"spots\":[{\"place\":str,\"outfit\":str<=140,\"colours\":str<=50,\"poses\":[str,str,str],\"camera\":str<=90}], \"general\":[str]} — poses are concrete and SAFE (never on edges, railings, cliff tops, rocks in flowing water, or standing in boats/rafts); 'camera' = lens/time/angle tip; 3 general tips.",
            tier="fast", max_tokens=2600,
        )
        if j and isinstance(j.get("spots"), list):
            bym = {re.sub(r"[^a-z]", "", s["place"].lower()): s for s in spots}
            for row in j["spots"]:
                s = bym.get(re.sub(r"[^a-z]", "", str(row.get("place", "")).lower()))
                if not s:
                    continue
                if row.get("outfit"):
                    s["outfit"] = str(row["outfit"])[:150]
                if row.get("colours"):
                    s["colours"] = str(row["colours"])[:60]
                if isinstance(row.get("poses"), list) and len(row["poses"]) >= 2:
                    safe = [str(p)[:120] for p in row["poses"][:3] if not UNSAFE_POSE.search(str(p))]
                    fill = [p for p in POSES[s["tag"]] if p not in safe and not UNSAFE_POSE.search(p)]
                    s["poses"] = (safe + fill)[:3]
                if row.get("camera"):
                    cam = str(row["camera"])[:100]
                    pm = "PM" in str(s.get("time") or "")
                    if not s.get("golden_hour"):
                        cam = re.sub(r"golden[- ]hour( light)?", "soft light", cam, flags=re.I)
                    cam = re.sub(r"\bsunrise\b", "sunset", cam, flags=re.I) if pm else re.sub(r"\bsunset\b", "sunrise", cam, flags=re.I) if s.get("time") else cam
                    s["camera"] = cam
        out = {"profile": g, "spots": spots, "general": (j or {}).get("general") or ["Shoot viewpoints at golden hour (first/last hour of sun).", "Solid colours photograph better than prints in green landscapes.", "Clean the lens; mist and fingerprints ruin hill shots."]}
        if isinstance(trip.get("style"), str):
            trip["travel_style"] = trip["style"]
        trip["style"] = out
        ctx.log(self.name, f"{len(spots)} spots styled for '{g}'")
        ctx.save()
        return out


class PackingAgent(Agent):
    name = "packing"
    title = "Packing List"
    emoji = "🎒"
    description = "Checklist from weather, activities and the chosen transport."

    async def run(self, ctx: TripContext, **kw) -> dict:
        trip = ctx.trip
        wx = trip.get("weather") or {}
        chosen = (trip.get("transport") or {}).get("chosen_id")
        tags = {t for p in trip.get("places", [])[:12] for t in p.get("tags", [])}
        groups = {
            "Documents & money": ["Original driving licence (rentals insist)", "Aadhaar/any photo ID", "₹2,000–3,000 cash in small notes", "Bus/train tickets saved offline"],
            "Clothes": ["2 quick-dry tees per 2 days", "1 warm layer (hill mornings)", "Full-length pants for treks/forest", "Comfortable walking shoes + floaters"],
            "Health": ["ORS, paracetamol, motion-sickness tabs (ghat roads)", "Sunscreen, lip balm", "Band-aids, antiseptic", "Any personal medicines"],
            "Tech": ["Power bank 10,000 mAh", "Offline maps downloaded", "Phone lanyard/waterproof pouch"],
        }
        if (wx.get("rain_total_mm") or 0) > 10:
            groups["Rain"] = ["Poncho/rain jacket", "Dry bag for electronics", "Extra socks", "Salt for leeches"]
        if "trek" in tags or "waterfall" in tags:
            groups["Trek & waterfalls"] = ["Grip shoes", "Spare clothes in a plastic bag", "Small towel", "Water bottle 1 L"]
        if "wildlife" in tags:
            groups["Wildlife"] = ["Muted-colour clothes", "Binoculars if you have", "No perfume"]
        if chosen in ("ride", "hybrid"):
            groups["Riding"] = ["Full-face helmet (both)", "Riding gloves", "Knee guards if long rides", "Bungee cords/saddle bag", "RC/insurance copies from rental", "Puncture kit or know pumps en route"]
        if chosen == "flight":
            groups["Flight"] = ["Web check-in done", "Liquids under 100 ml in cabin", "15 kg check-in limit"]
        if (wx.get("tmin") or 20) < 14:
            groups["Cold"] = ["Fleece/jacket", "Beanie", "Thermal if below 10°C"]
        trip["packing"] = {"groups": groups}
        ctx.log(self.name, f"{sum(len(v) for v in groups.values())} items in {len(groups)} groups")
        ctx.save()
        return trip["packing"]


class TravelNotes(Agent):
    name = "notes"
    title = "Travel Notes"
    emoji = "📝"
    description = "The final 'read this before you leave' sheet: warnings, bookings timeline, documents."

    async def run(self, ctx: TripContext, **kw) -> dict:
        trip = ctx.trip
        dest = trip["destination"]["name"]
        start = date.fromisoformat(trip["start_date"])
        chosen = next((o for o in (trip.get("transport") or {}).get("options", []) if o["id"] == (trip.get("transport") or {}).get("chosen_id")), None)
        notes: list[dict] = []
        for w in (trip.get("warnings") or [])[:4]:
            notes.append({"kind": "warning", "text": w})
        for s in (trip.get("safety") or {}).get("items", [])[:4]:
            if s["category"] in ("warning", "timing", "transport") and all(s["text"] != n["text"] for n in notes):
                notes.append({"kind": s["category"], "text": s["text"]})
        for t in trip.get("tips") or []:
            if t["category"] in ("money", "local", "timing") and len(notes) < 10:
                if all(t["text"] != n["text"] for n in notes):
                    notes.append({"kind": t["category"], "text": t["text"]})
        notes = clean_advice(notes, trip)
        # leave date: overnight buses/trains and two-day rides start the day before day 1
        leave_day = start
        if chosen and chosen.get("legs"):
            dep0 = str(chosen["legs"][0].get("depart") or "")
            m = re.match(r"(\d{1,2}):(\d{2})\s*(AM|PM)", dep0)
            if "day before" in dep0:
                leave_day = start - timedelta(days=1)
            elif m and chosen.get("arrive_dest_h") is not None:
                dh = int(m.group(1)) % 12 + (12 if m.group(3) == "PM" else 0) + int(m.group(2)) / 60
                if dh > float(chosen["arrive_dest_h"]):
                    leave_day = start - timedelta(days=1)
        today = date.today()
        timeline = [
            {"when": max(today, start - timedelta(days=10)).isoformat(), "what": "Book intercity transport (train/bus/flight) — waitlists and sleeper seats fill first."},
            {"when": (start - timedelta(days=7)).isoformat(), "what": "Book stay for all nights; confirm check-in time with homestays."},
            {"when": (start - timedelta(days=2)).isoformat(), "what": "Reserve the rental scooty/bike by phone; confirm helmet count and deposit."},
            {"when": (start - timedelta(days=1)).isoformat(), "what": "Download offline maps, save tickets, withdraw cash, charge power bank."},
            {"when": leave_day.isoformat(), "what": (f"Leave home by {str(chosen['legs'][0].get('depart') or 'early').replace(' (day before)', '')}"
                                                     + ((" (the night before day 1)." if _evening(chosen['legs'][0].get('depart')) else " (the day before day 1).") if leave_day < start else ".")) if chosen else "Leave early."},
        ]
        timeline = [x for x in timeline if x["when"] >= today.isoformat()]
        timeline.sort(key=lambda x: x["when"])
        documents = ["Original driving licence", "Photo ID (Aadhaar/passport)", "Tickets (offline copies)", "Rental agreement + RC/insurance copies", "Emergency contacts written down"]
        j = await self.ask(
            "You are an experienced Indian trip leader writing the final briefing. Precise, warm, no filler.",
            f"Trip to {dest} from {trip['origin'].get('city') or trip['origin']['name']}, {trip.get('days')} days from {trip['start_date']}, mode {chosen['title'] if chosen else 'n/a'}. Notes so far:\n" + "\n".join(f"- {n['text']}" for n in notes) +
            "\nReturn JSON {\"notes\":[{\"kind\":\"warning|timing|money|local|permit|health\",\"text\":str<=170}], \"one_liner\":str<=120} — max 9 notes, most important first, keep specific facts (gate timings, bans, permits). Never invent departure times, train numbers, station names or prices: use only facts present in the notes above.",
            tier="smart", max_tokens=1000,
        )
        if j and isinstance(j.get("notes"), list) and len(j["notes"]) >= 3:
            # grounding: the rewrite may rephrase, but every time and rupee figure must come from our sources
            source = " ".join([n["text"] for n in notes] + [t["text"] for t in (trip.get("tips") or [])] + [m["text"] for m in (trip.get("must_know") or [])])
            if chosen:
                source += " " + " ".join(f"{l.get('title','')} {l.get('depart','')} {l.get('arrive','')} {l.get('detail','')}" for l in chosen.get("legs", []))
            src_norm = re.sub(r"\s+", "", source.lower())

            def grounded(text: str) -> bool:
                for fig in re.findall(r"\d{1,2}[:.]\d{2}\s*(?:am|pm)?|\d{1,2}\s*(?:am|pm)|₹\s?[\d,]+|\d[\d,]*\s*(?:inr|rs)", text.lower()):
                    if re.sub(r"\s+", "", fig) not in src_norm:
                        return False
                return True

            ai_notes = [{"kind": str(n.get("kind", "local")), "text": str(n.get("text", ""))[:180]} for n in j["notes"] if isinstance(n, dict) and n.get("text")]
            kept = [n for n in ai_notes if grounded(n["text"])]
            if len(kept) >= 3:
                notes = kept
        # trusted first-party warnings (e.g. forest night bans) are never dropped by the rewrite
        pinned = [t for t in (trip.get("tips") or []) if t.get("source") == "holidify" and t["category"] in ("warning", "safety")][:3]
        for t in reversed(pinned):
            words = set(re.findall(r"[a-z]{4,}", t["text"].lower()))
            if not any(len(words & set(re.findall(r"[a-z]{4,}", n["text"].lower()))) >= 0.5 * max(1, min(len(words), 8)) for n in notes):
                notes.insert(0, {"kind": "warning", "text": t["text"][:220]})
        def _norm(t: str) -> str:
            return re.sub(r"[^a-z0-9 ]", "", t.lower())
        dedup: list[dict] = []
        for n_ in notes:
            k = _norm(n_["text"])
            words = set(k.split())
            if any(len(words & set(_norm(d["text"]).split())) >= 0.7 * max(1, min(len(words), len(_norm(d["text"]).split()))) for d in dedup):
                continue
            dedup.append(n_)
        notes = clean_advice(dedup, trip)
        # the app's own numbers for stay and local transport (tips quoting other prices were dropped above)
        rec = (trip.get("stay") or {}).get("recommended") or {}
        if rec.get("per_night"):
            notes.append({"kind": "money", "text": f"Stay: about ₹{rec['per_night']:,}/night for a {str(rec.get('label') or rec.get('tier') or 'room').lower()} ({rec.get('basis') or 'web prices'})."})
        loc = next((l for l in (chosen or {}).get("legs", []) if l.get("mode") == "local" and "₹" in str(l.get("detail", ""))), None)
        if loc:
            mm = re.match(r"₹(\d[\d,]*)/day", str(loc.get("detail")))
            if mm:
                notes.append({"kind": "money", "text": f"{loc['title']}: ₹{mm.group(1)}/day plus petrol; keep the deposit receipt and photos of the vehicle."})
        out = {"notes": notes[:10], "timeline": timeline, "documents": documents, "one_liner": (j or {}).get("one_liner") or f"Daylight on the ghats, cash in the pocket, and {dest} will take care of the rest."}
        trip["notes"] = out
        ctx.log(self.name, f"{len(out['notes'])} notes, {len(timeline)} timeline steps")
        ctx.save()
        return out


class Learner(Agent):
    name = "learner"
    title = "Learning Agent"
    emoji = "🧠"
    description = "Stores what this trip taught: chosen costs, edits, tips—so the next plan starts smarter."

    async def run(self, ctx: TripContext, **kw) -> dict:
        trip = ctx.trip
        dest = trip["destination"]["name"]
        ocity = trip["origin"].get("city") or trip["origin"]["name"]
        n = int(trip.get("travellers") or 1)
        recorded = 0
        chosen = next((o for o in (trip.get("transport") or {}).get("options", []) if o["id"] == (trip.get("transport") or {}).get("chosen_id")), None)
        if chosen:
            memory.record("fare", f"chosen_option:{ocity}>{dest}:{chosen['id']}:pp", chosen["cost_per_person"], source="learner", confidence=0.6)
            recorded += 1
        alloc, auto = trip.get("allocation") or {}, trip.get("allocation_auto") or {}
        total = sum(alloc.values()) or 1
        for k, v in alloc.items():
            if auto.get(k) != v:
                memory.record("share", f"alloc:{k}", v / total, unit="share", source="user_edit", confidence=0.8)
                recorded += 1
        if trip.get("days"):
            memory.record("days", f"chosen:{dest}", trip["days"], unit="days", source="user", confidence=0.7)
            recorded += 1
        total_est = (chosen["cost_total"] if chosen else 0) + (trip.get("stay") or {}).get("recommended", {}).get("total", 0) + (trip.get("food") or {}).get("recommended", {}).get("total", 0)
        if total_est:
            memory.record("price", f"trip_total:{ocity}>{dest}:{trip.get('days')}d:pp", total_est / n, source="learner", confidence=0.5)
        trip["estimate_total"] = inr(total_est)
        trip["learned"] = {"recorded": recorded, "stats": memory.agent_stats()}
        ctx.log(self.name, f"recorded {recorded} observation(s); knowledge base now {memory.agent_stats()[0]}")
        ctx.save()
        return trip["learned"]
