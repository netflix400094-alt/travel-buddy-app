"""Transport planner: builds complete door-to-door options (home → destination → home) by combining
sub-agents for last mile, bus, train, self-drive, hybrid (train + rent) and flight, each with costs,
timings, safety logic and booking links."""
from __future__ import annotations

import asyncio
import math
import re
from datetime import date, timedelta

from .. import memory
from ..tools import fares as F
from ..tools import pricing as P
from ..tools import routing
from ..tools import trains as T
from ..tools.geo import geocode_one, haversine_km, reverse
from .base import Agent, TripContext, inr, per_person, travel_style

BUS_TERMINALS = {
    "bengaluru": [("Kempegowda Bus Station (Majestic)", 12.9774, 77.5720), ("Mysuru Road Satellite Bus Stand", 12.9552, 77.5303), ("Shantinagar Bus Station", 12.9568, 77.5957), ("Madiwala (private buses)", 12.9220, 77.6180)],
    "bangalore": [("Kempegowda Bus Station (Majestic)", 12.9774, 77.5720), ("Mysuru Road Satellite Bus Stand", 12.9552, 77.5303), ("Shantinagar Bus Station", 12.9568, 77.5957), ("Madiwala (private buses)", 12.9220, 77.6180)],
    "mumbai": [("Mumbai Central Bus Depot", 18.9690, 72.8205), ("Borivali (private buses)", 19.2288, 72.8570), ("Sion / Dadar (private)", 19.0430, 72.8620)],
    "delhi": [("Kashmere Gate ISBT", 28.6677, 77.2280), ("Anand Vihar ISBT", 28.6469, 77.3152), ("Sarai Kale Khan ISBT", 28.5880, 77.2570)],
    "chennai": [("Koyambedu CMBT", 13.0694, 80.1948), ("Kilambakkam KCBT", 12.8470, 80.0730)],
    "hyderabad": [("MGBS Imlibun", 17.3785, 78.4820), ("JBS Secunderabad", 17.4478, 78.4986)],
    "pune": [("Swargate Bus Stand", 18.5018, 73.8636), ("Shivajinagar Bus Stand", 18.5308, 73.8474)],
    "kolkata": [("Esplanade Bus Terminus", 22.5645, 88.3510), ("Babughat", 22.5620, 88.3400)],
    "mysuru": [("Mysuru Central Bus Stand", 12.3098, 76.6547)], "mysore": [("Mysuru Central Bus Stand", 12.3098, 76.6547)],
    "kozhikode": [("KSRTC Bus Stand Kozhikode", 11.2537, 75.7850)], "kochi": [("Vyttila Mobility Hub", 9.9680, 76.3180), ("Ernakulam KSRTC", 9.9790, 76.2880)],
    "coimbatore": [("Gandhipuram Bus Stand", 11.0176, 76.9674)], "goa": [("Panaji KTC Bus Stand", 15.4969, 73.8355), ("Madgaon KTC", 15.2770, 73.9630)],
}

MODE_ICON = {"ride": "🛵", "cab": "🚕", "bus": "🚌", "train": "🚆", "bike": "🏍️", "car": "🚗", "flight": "✈️", "walk": "🚶", "local": "🛵", "stay": "🏨"}


def _hours(h: float) -> str:
    hh, mm = divmod(int(round(h * 60)), 60)
    return f"{hh}h {mm:02d}m"


def _weekend(d: date) -> bool:
    return d.weekday() >= 4


def _nearest_terminal(city: str | None, lat: float, lon: float, *, govt_only: bool = False) -> tuple[str, float, float] | None:
    for key, lst in BUS_TERMINALS.items():
        if key in (city or "").lower():
            cands = [t for t in lst if not (govt_only and "private" in t[0].lower())]
            if cands:
                return min(cands, key=lambda t: haversine_km(lat, lon, t[1], t[2]))
    return None


class TransportPlanner(Agent):
    name = "transport"
    title = "Transport Planner"
    emoji = "🚦"
    description = "Builds door-to-door options with real distances, fares, train availability and safety timing."

    async def run(self, ctx: TripContext, **kw) -> dict:
        trip = ctx.trip
        o, d = trip["origin"], trip["destination"]
        n = int(trip.get("travellers") or 1)
        days = int(trip.get("days") or 3)
        start = date.fromisoformat(trip["start_date"]) if trip.get("start_date") else date.today() + timedelta(days=10)
        ret = start + timedelta(days=days - 1)
        prefs = trip.get("prefs") or {}
        alloc_travel = float((trip.get("allocation") or {}).get("travel") or 0)
        alloc_local = float((trip.get("allocation") or {}).get("local") or 0)
        budget_travel_pp = (alloc_travel + alloc_local) / n if alloc_travel else None

        # home
        home = trip.get("home")
        if not home or not home.get("lat"):
            home = await geocode_one(trip.get("home_text") or "", hint=o.get("city") or o["name"]) if trip.get("home_text") else None
            far = home and o.get("lat") and haversine_km(home["lat"], home["lon"], o["lat"], o["lon"]) > 120
            if far:  # "Indiranagar" typed for a trip from Delhi: try it inside the trip's own start city first
                retry = await geocode_one(f"{trip['home_text'].split(',')[0]}, {o.get('city') or o['name']}", hint=o.get("city") or o["name"])
                if retry and haversine_km(retry["lat"], retry["lon"], o["lat"], o["lon"]) <= 120:
                    home, far = retry, False
            if far:
                km_ = int(haversine_km(home["lat"], home["lon"], o["lat"], o["lon"]))
                where = (home.get("city") or home.get("name") or "another city")
                home = dict(o, note=f"Your home address points to {where}, {km_:,} km from {o['name']} where this trip starts, "
                                     f"so routes start from {o['name']} city centre. Fix the address if that's wrong.")
                ctx.log(self.name, home["note"], level="warn")
            if not home:
                home = dict(o, note="Exact home not found; using city centre")
            trip["home"] = home
        hl, hn = (home["lat"], home["lon"]), (trip.get("home_text") or home.get("name") or "Home").split(",")[0].strip() or "Home"
        if home.get("note"):
            hn = f"{o['name']} centre"  # the typed address wasn't usable; don't label legs with it
        # the geocoder's "city" for New Delhi is "Chanakya Puri" (whose bus stand lookup lands in Puri, Odisha): use the typed city
        ocity = o["name"] if o.get("type") in ("city", "town", "administrative") or not o.get("city") else o["city"]
        dname = d["name"]
        ctx.log(self.name, f"Home → {home.get('display_name', hn)[:70]}")

        # hubs
        o_rail = T.nearest_stations(hl[0], hl[1], n=2, max_km=80) or []
        d_rail = T.nearest_stations(d["lat"], d["lon"], n=3, max_km=160) or []
        o_air = T.nearest_airports(hl[0], hl[1], n=1, max_km=200)
        d_air = T.nearest_airports(d["lat"], d["lon"], n=2, max_km=260)
        term = term_private = None
        for key_ in (ocity, o.get("name"), o.get("district"), o.get("display_name"), (home or {}).get("display_name")):
            term = _nearest_terminal(key_, hl[0], hl[1], govt_only=True) or _nearest_terminal(key_, hl[0], hl[1])
            if term:
                term_private = _nearest_terminal(key_, hl[0], hl[1])
                break
        if not term:
            g = await geocode_one(f"{ocity} bus stand", hint=ocity)
            if g and haversine_km(hl[0], hl[1], g["lat"], g["lon"]) > 60:
                g = None  # a namesake bus stand in another state
            term = (g["name"] if g else f"{ocity} bus stand", g["lat"] if g else o["lat"], g["lon"] if g else o["lon"])
        d_term = (f"{dname} bus stand", d["lat"], d["lon"])

        hilly_dest = ((trip.get("weather") or {}).get("elevation") or 0) > 900
        # railheads: the city's usual gateway stations (Coorg -> Mysuru, Ooty -> Mettupalayam/Coimbatore) first, then the nearest big ones
        gw = []
        for c in T.city_codes(dname):
            s_ = T.station(c)
            if s_ and s_.get("lat") is not None and haversine_km(d["lat"], d["lon"], s_["lat"], s_["lon"]) <= 220:
                gw.append(dict(s_, km=round(haversine_km(d["lat"], d["lon"], s_["lat"], s_["lon"]), 1), gateway=True))
        d_rail = (gw + [s_ for s_ in d_rail if s_["code"] not in {g["code"] for g in gw}])[:4]
        # distances (parallel)
        tasks = {
            "home_term": routing.drive(hl[0], hl[1], term[1], term[2]),
            "home_rail": routing.drive(hl[0], hl[1], o_rail[0]["lat"], o_rail[0]["lon"]) if o_rail else None,
            "home_air": routing.drive(hl[0], hl[1], o_air[0]["lat"], o_air[0]["lon"]) if o_air else None,
            "home_dest": routing.drive(hl[0], hl[1], d["lat"], d["lon"], hilly=hilly_dest),
            "term_dest": routing.drive(term[1], term[2], d["lat"], d["lon"], hilly=hilly_dest),
            "drail_dest": routing.drive(d_rail[0]["lat"], d_rail[0]["lon"], d["lat"], d["lon"]) if d_rail else None,
            "dair_dest": routing.drive(d_air[0]["lat"], d_air[0]["lon"], d["lat"], d["lon"]) if d_air else None,
        }
        keys = [k for k, v in tasks.items() if v is not None]
        vals = await asyncio.gather(*(tasks[k] for k in keys))
        dist = dict(zip(keys, vals))
        fuel_d = await F.fuel_price(d.get("state"))
        fuel_o = await F.fuel_price(o.get("state"))
        petrol = round((fuel_d["petrol"] + fuel_o["petrol"]) / 2, 2)
        local_km = float((trip.get("itinerary") or {}).get("total_km") or 60 * days)
        weekend = _weekend(start) or _weekend(ret)
        night_leave = True  # overnight departures are the norm for 5–12h legs
        wx = trip.get("weather") or {}
        sunset_h = 18.2
        sunrise_h = 6.3
        if wx.get("sunset"):
            hh, mm = wx["sunset"].split(":")
            sunset_h = int(hh) + int(mm) / 60
        if wx.get("sunrise"):
            hh, mm = wx["sunrise"].split(":")
            sunrise_h = int(hh) + int(mm) / 60
        night_tips = [t["text"] for t in trip.get("tips", []) if t["category"] in ("warning", "safety") and "night" in t["text"].lower()]
        forest_tips = [t["text"] for t in trip.get("tips", []) if any(k in t["text"].lower() for k in ("forest", "sanctuary", "checkpost", "check post", "gate"))]

        options: list[dict] = []
        try:
            await P.ensure(trip)
            mk = await P.market(trip)
        except Exception as exc:  # noqa: BLE001
            ctx.log(self.name, f"Live prices unavailable ({type(exc).__name__}); using season models", level="warn")
            mk = {}
        pr = trip.get("pricing") or {}
        if pr:
            extra = pr.get("holidays", []) + pr.get("events", [])
            ctx.log(self.name, f"Pricing for your dates: {pr.get('label')}" + (f", {', '.join(extra)}" if extra else "") + f" ({'live prices' if pr.get('mode') == 'live' else 'season-adjusted web prices'})")

        # ---- local mobility at destination (shared by most options) ----
        rent_units = max(1, math.ceil(n / 2))
        lp, lb = P.rental_live(trip, "scooty")
        scooty = F.rental_cost("scooty", days, local_km, fuel_d["petrol"], dname, mult=1.0 if lp else P.mult(trip, "rental"), live_per_day=lp, live_basis=lb)
        local_leg = {
            "mode": "local", "icon": MODE_ICON["local"], "from": dname, "to": "around " + dname,
            "title": f"Rent {rent_units} scooty for {days} day(s)",
            "cost": scooty["total"] * rent_units,
            "detail": f"₹{scooty['per_day']}/day + ~{scooty['litres']} L petrol (₹{scooty['fuel']}) for ~{int(local_km)} km. Deposit ₹{scooty['deposit_refundable']} refundable. Carry original DL.",
            "duration_h": 0,
        }
        local_auto_cost = int(local_km * 18 * 1.0) if n >= 3 else None

        # ---- Option A: bus ----
        tk = dist["term_dest"]
        bus_h = max(tk["hours"] * 1.12, tk["km"] / (45 if tk["km"] <= 300 or hilly_dest else 50))  # buses stop often and climb ghats slowly
        bmk = mk.get("bus")
        _bm = P.live_mult if bmk else P.mult
        buses = F.bus_fares(tk["km"], f"{ocity}>{dname}", mult=_bm(trip, "bus_out"), market=bmk)
        buses_ret = F.bus_fares(tk["km"], f"{ocity}>{dname}", mult=_bm(trip, "bus_ret"), market=bmk)
        roomy = (budget_travel_pp or 1e9) > (buses[-1]["fare"] * 2 + 1500)
        if bus_h < 5.5:  # a short daytime hop: seats, not sleeper berths
            pick = next((b for b in buses if b["type"] == ("ac_seater" if roomy else "govt_semi_deluxe")), buses[1])
        else:
            pick = next((b for b in buses if b["type"] == "ac_sleeper"), buses[-1]) if roomy else next((b for b in buses if b["type"] in ("govt_semi_deluxe", "nonac_sleeper")), buses[1])
        if pick["type"] in ("ac_sleeper", "nonac_sleeper") and term_private and term_private != term:
            term = term_private
            dist["home_term"] = await routing.drive(hl[0], hl[1], term[1], term[2])
        overnight = 5.5 <= bus_h <= 20
        # overnight: leave so you roll in around 6–9 AM (not 3 AM at a dark bus stand)
        dep_h = min(23.75, max(15.0, 30.5 - bus_h)) if overnight else 6.5
        arr_h = dep_h + bus_h
        ret_dep_h = dep_h if overnight else 15.0
        ret_arr_h = ret_dep_h + bus_h
        forest_note, forest_ret_note = "", ""
        gate = await forest_gate(term[1], term[2], d["lat"], d["lon"], hilly_dest)
        if gate:
            g, frac = gate
            cross = (dep_h + frac * bus_h) % 24
            if _in_closure(cross, g):
                arr_h = 24 + g["open"] + (1 - frac) * bus_h + 0.25
                forest_note = f" {g['name']} is closed to traffic {_clock(g['close'])}–{_clock(g['open'])}: the bus waits at the checkpost and reaches ~{_clock(arr_h)}."
            rcross = (ret_dep_h + (1 - frac) * bus_h) % 24
            if _in_closure(rcross, g):
                ret_dep_h = max(13.0, g["close"] - 0.5 - (1 - frac) * bus_h)
                forest_ret_note = f" Leave by {_clock(ret_dep_h)} to clear {g['name']} before it shuts at {_clock(g['close'])}."
            ret_arr_h = ret_dep_h + bus_h
        ride_o = F.ride_hail(dist["home_term"]["km"], ocity, night=overnight)
        ride_mode = "rapido_bike" if n == 1 and dist["home_term"]["km"] < 25 else "cab_mini" if n <= 3 else "cab_sedan"
        legs_a = [
            {"mode": "ride", "icon": MODE_ICON["ride"] if ride_mode == "rapido_bike" else MODE_ICON["cab"], "from": hn, "to": term[0],
             "title": ("Rapido bike" if ride_mode == "rapido_bike" else "Cab") + " to bus stand",
             "depart": _clock(dep_h - dist["home_term"]["hours"] - 0.6), "arrive": _clock(dep_h - 0.5),
             "cost": ride_o[ride_mode] * (1 if ride_mode != "rapido_bike" else n), "km": dist["home_term"]["km"], "duration_h": dist["home_term"]["hours"],
             "detail": f"{dist['home_term']['km']} km. Book 10 min before; night fares ~25% higher." + (f" Auto ≈ ₹{ride_o['auto']}." if ride_mode == "rapido_bike" else "")},
            {"mode": "bus", "icon": MODE_ICON["bus"], "from": term[0], "to": dname, "title": pick["label"],
             "depart": _clock(dep_h), "arrive": _clock(arr_h) + (" (+1 day)" if arr_h >= 24 else ""), "cost": pick["fare"] * n, "km": tk["km"], "duration_h": bus_h,
             "detail": (f"Booking sites today: ₹{bmk['cheapest']:,} (cheapest) · ~₹{bmk['typical']:,} (typical) · up to ₹{bmk['premium']:,} (premium sleeper). " if bmk else "") + f"~{_hours(bus_h)} / {tk['km']} km." + forest_note + " Other classes: " + ", ".join(f"{b['label'].split(' (')[0]} ₹{b['fare']}" for b in buses if b is not pick) + ". Book on redBus/AbhiBus/KSRTC 5–7 days ahead; window seats go first.",
             "links": {"redBus": f"https://www.redbus.in/bus-tickets/{_slug(ocity)}-to-{_slug(dname)}", "AbhiBus": f"https://www.abhibus.com/{_slug(ocity)}-to-{_slug(dname)}-bus-tickets"}},
            local_leg,
            {"mode": "bus", "icon": MODE_ICON["bus"], "from": dname, "to": term[0], "title": pick["label"] + " (return)",
             "depart": _clock(ret_dep_h), "arrive": _clock(ret_arr_h) + (" (+1 day)" if ret_arr_h >= 24 else ""), "cost": next((x["fare"] for x in buses_ret if x["type"] == pick["type"]), pick["fare"]) * n, "km": tk["km"], "duration_h": bus_h,
             "detail": ("Return on the last evening to save a night's stay." if overnight else "Afternoon departure; reach home by night.") + forest_ret_note},
            {"mode": "ride", "icon": MODE_ICON["cab"], "from": term[0], "to": hn, "title": "Cab/Rapido home", "cost": ride_o[ride_mode] * (1 if ride_mode != "rapido_bike" else n), "km": dist["home_term"]["km"], "duration_h": dist["home_term"]["hours"],
             "detail": _arrival_hint(ret_arr_h)},
        ]
        if bus_h <= 20:  # nobody takes a single 30-80 h bus; long routes get train/flight options instead
          options.append(_option("bus", "Bus + scooty there", "Cheapest hands-off option. Sleep on the way, ride free at the destination.", legs_a, n,
                               time_h=dist["home_term"]["hours"] + bus_h + 0.8, comfort=3 if pick["comfort"] >= 3 else 2, safety=4,
                               pros=["No driving fatigue", "Overnight = saves a hotel night" if overnight else "Daytime views", "Frequent departures"],
                               cons=["Fixed timings", "Bus stand transfers at odd hours", "Motion sickness on ghats"],
                               safety_notes=[f"Pick a reputed operator with 4+ rating; avoid the cheapest unknown ones on ghat roads."] + night_tips[:1],
                               arrive_h=(arr_h % 24) + 0.5, leave_h=ret_dep_h - 0.5))
          options[-1]["safety_notes"] += ([forest_note.strip()] if forest_note else [])

        # ---- Option B: train ----
        train_opt = None
        if o_rail and d_rail:
            best = None
            hops = dict(zip([s_["code"] for s_ in d_rail[:3]], await asyncio.gather(*(routing.drive(s_["lat"], s_["lon"], d["lat"], d["lon"], hilly=hilly_dest) for s_ in d_rail[:3]))))
            for os_ in o_rail[:2]:
                for ds_ in d_rail[:3]:
                    for dd_ in (start - timedelta(days=1), start):
                        res = await T.search_direct(os_["code"], ds_["code"], dd_, classes=["SL", "3A", "2A", "CC", "2S"])
                        for t in res:
                            if t["arr_date"] != start.isoformat():
                                continue  # must arrive on day 1
                            arr = _h(t["arr"])
                            if arr > 13.5:
                                continue  # arriving mid-afternoon wastes day 1
                            cls, st = _pick_class(t, ["SL", "3A", "2A", "CC", "2S"], comfort=(travel_style(trip) == "comfort"))
                            fare = t["fares"].get(cls or "SL") or min(t["fares"].values(), default=0)
                            night = arr < 4.5 or arr >= 23
                            tc_ = t.get("to_code") or ds_["code"]
                            if tc_ not in hops:
                                st_ = T.station(tc_)
                                hops[tc_] = await routing.drive(st_["lat"], st_["lon"], d["lat"], d["lon"], hilly=hilly_dest) if st_ and st_.get("lat") is not None else None
                            hop_h = (hops.get(tc_) or {}).get("hours") or 0
                            score = ((st or {}).get("chance") or 0.3) * 3 - (t["duration_h"] + hop_h * 1.3) / 12 - (fare / max(budget_travel_pp or 3000, 1)) - (1.5 if night else 0 if 4.5 <= arr <= 10 else 0.7) + (0.4 if ds_.get("gateway") else 0)
                            if best is None or score > best[0]:
                                best = (score, t, cls, st, os_, ds_)
            if best:
                _, t, cls, st, os_, ds_ = best
                os_ = _real_station(t.get("from_code"), os_)
                ds_ = _real_station(t.get("to_code"), ds_)
                home_rail = dist["home_rail"] if o_rail and os_["code"] == o_rail[0]["code"] else await routing.drive(hl[0], hl[1], os_["lat"], os_["lon"])
                drd = hops.get(ds_["code"]) or (dist.get("drail_dest") if d_rail and ds_["code"] == d_rail[0]["code"] else None)
                if not drd:
                    drd = await routing.drive(ds_["lat"], ds_["lon"], d["lat"], d["lon"])
                elev = (trip.get("weather") or {}).get("elevation") or 0
                hill = elev > 1200
                if hill:  # mountain roads (NJP→Darjeeling, Kalka→Shimla) run ~25 km/h, far slower than routing engines assume
                    # long hops (Una→Manali) are mostly on highways: the slow ghat part is the last ~80 km
                    slow = 24 if (d.get("lat") or 0) > 25 else 28
                    hop_h = drd["km"] / slow if drd["km"] <= 80 else 80 / slow + (drd["km"] - 80) / 34
                    drd = dict(drd, hours=round(max(drd["hours"], hop_h), 2))
                arr_st = _h(t["arr"])
                night_arrival = arr_st < 4.5 or arr_st >= 23
                onward_start = 5.5 if arr_st < 4.5 else arr_st + 0.4
                onward = "bus" if drd["km"] > 35 else "cab"
                # state buses ~₹1.1/km; hill shared jeeps/taxis (NJP→Darjeeling ₹250–300 for 70 km) ~₹3.8/km
                jeep = hill and (d.get("lat") or 0) > 25 and drd["km"] <= 90  # short Himalaya/NE hops: shared jeeps; long ones and the south: state buses
                onward_cost = (int(drd["km"] * (3.8 if jeep else 2.0 if hill and (d.get("lat") or 0) > 25 else 1.1) * n + 10 * n) // 10 * 10) if onward == "bus" else F.ride_hail(drd["km"], dname)["cab_mini"]
                fare = t["fares"].get(cls or "SL") or 0
                ride_r = F.ride_hail(home_rail["km"], ocity, night=_is_night(t["dep"]))
                rmode = "rapido_bike" if n == 1 and home_rail["km"] < 25 else "cab_mini"
                # return: after a last-day checkout (~2 PM) plus the road hop back to the station
                ready_h = 14.0 + drd["hours"] + 0.75
                ret_classes = ["SL", "3A", "2A", "3E", "CC", "2S"]
                ret_trains = [x for x in await T.search_direct(ds_["code"], os_["code"], ret, classes=ret_classes)
                              if _h(x["dep"]) >= ready_h and x.get("to_code") in set(T.city_codes(ocity)) | {os_["code"]} | {r_["code"] for r_ in o_rail}]
                ret_pick = []
                for x in ret_trains:  # each return train gets its own class (a Tejas has no sleeper berths)
                    rc, rs = _pick_class(x, ret_classes, comfort=(travel_style(trip) == "comfort"))
                    if not rc or rc not in x["fares"]:
                        continue
                    ch = (rs or {}).get("chance")
                    ah = _h(x["arr"])
                    ret_pick.append(((ch if ch is not None else 0.3) * 3 - x["duration_h"] / 16 - x["fares"][rc] / max(budget_travel_pp or 3000, 1)
                                     - (0.8 if 0.5 <= ah < 5.0 else 0), x, rc, rs or {}))  # 1–5 AM arrivals home are a pain
                ret_pick.sort(key=lambda z: -z[0])
                ret_t, ret_cls, rst = (ret_pick[0][1], ret_pick[0][2], ret_pick[0][3]) if ret_pick else (None, None, {})
                r_from, r_to, hop_back, home_back = ds_, os_, drd, home_rail
                if ret_t:
                    r_from = _real_station(ret_t.get("from_code"), ds_)
                    r_to = _real_station(ret_t.get("to_code"), os_)
                    if r_from["code"] != ds_["code"]:
                        hop_back = await routing.drive(d["lat"], d["lon"], r_from["lat"], r_from["lon"], hilly=hilly_dest)
                        if hill:
                            hop_back = dict(hop_back, hours=round(max(hop_back["hours"], hop_back["km"] / (24 if (d.get("lat") or 0) > 25 else 28)), 2))
                    if r_to["code"] != os_["code"]:
                        home_back = await routing.drive(r_to["lat"], r_to["lon"], hl[0], hl[1])
                back_cost = (int(hop_back["km"] * (3.8 if jeep else 1.1) * n + 10 * n) // 10 * 10) if onward == "bus" else F.ride_hail(hop_back["km"], dname)["cab_mini"]
                ride_back = F.ride_hail(home_back["km"], ocity, night=bool(ret_t) and _is_night(ret_t["arr"]))
                avail_txt = (st or {}).get("raw") or "not cached — check link"
                legs_b = [
                    {"mode": "ride", "icon": MODE_ICON["cab"], "from": hn, "to": os_["name"], "title": f"Cab/Rapido to {os_['name']}", "depart": _clock(_h(t["dep"]) - home_rail["hours"] - 0.75), "arrive": _clock(_h(t["dep"]) - 0.6),
                     "cost": ride_r[rmode] * (n if rmode == "rapido_bike" else 1), "km": home_rail["km"], "duration_h": home_rail["hours"], "detail": f"{home_rail['km']} km to {os_['name']} ({os_['code']}); be at the platform 30 min early."},
                    {"mode": "train", "icon": MODE_ICON["train"], "from": os_["name"], "to": ds_["name"], "title": f"{t['number']} {t['name']} · {cls or 'SL'}", "depart": t["dep"], "arrive": t["arr"] + (" (+1 day)" if t["arr_date"] != t["dep_date"] else ""),
                     "cost": fare * n, "km": t.get("distance_km"), "duration_h": t["duration_h"],
                     "detail": f"{_hours(t['duration_h'])} · availability {cls or 'SL'}: {avail_txt}" + (f" (confirm chance {int(st['chance']*100)}%)" if st and st.get("chance") is not None else "") + f". Runs {T.days_human(t['days_str'])}. Fares: " + ", ".join(f"{k} ₹{v}" for k, v in t["fares"].items()),
                     "links": t.get("links"), "availability": t.get("availability")},
                    {"mode": onward, "icon": MODE_ICON["bus" if onward == "bus" else "cab"], "from": ds_["name"], "to": dname, "title": ("Local bus" if onward == "bus" else "Cab") + f" to {dname}", "cost": onward_cost, "km": drd["km"], "duration_h": drd["hours"],
                     "depart": _clock(onward_start), "arrive": _clock(onward_start + drd["hours"]),
                     "detail": (f"You reach {ds_['name']} at {t['arr']}; wait in the station waiting hall until the first bus (~5:30 AM). " if night_arrival else "")
                     + f"{drd['km']} km, ~{_hours(drd['hours'])}. " + (("Shared jeeps/taxis and state buses leave from outside the station; hill roads are slow." if hill else "State and private buses run often from the stand near the station.") if onward == "bus" else "Pre-paid taxi counter outside the station.")},
                    local_leg,
                ]
                if ret_t:
                    legs_b += [
                        {"mode": onward, "icon": MODE_ICON["bus" if onward == "bus" else "cab"], "from": dname, "to": r_from["name"], "title": f"Back to {r_from['name']}", "depart": _clock(_h(ret_t["dep"]) - hop_back["hours"] - 1.0), "arrive": _clock(_h(ret_t["dep"]) - 0.75), "cost": back_cost, "km": hop_back["km"], "duration_h": hop_back["hours"], "detail": f"{hop_back['km']} km; keep 45 min slack for " + ("ghat roads and traffic." if (trip.get("weather") or {}).get("elevation", 0) and (trip.get("weather") or {}).get("elevation", 0) > 600 else "city traffic.")},
                        {"mode": "train", "icon": MODE_ICON["train"], "from": r_from["name"], "to": r_to["name"], "title": f"{ret_t['number']} {ret_t['name']} · {ret_cls} (return)", "depart": ret_t["dep"], "arrive": ret_t["arr"] + (" (+1 day)" if ret_t["arr_date"] != ret_t["dep_date"] else ""),
                         "cost": ret_t["fares"][ret_cls] * n, "duration_h": ret_t["duration_h"],
                         "detail": f"{_hours(ret_t['duration_h'])} · availability {ret_cls}: {rst.get('raw') or 'not checked — tap ⚡ in the Trains tab'}" + (f" (confirm chance {int(rst['chance']*100)}%)" if rst.get("chance") is not None else "") + f". Runs {T.days_human(ret_t['days_str'])}.",
                         "links": ret_t.get("links"), "availability": ret_t.get("availability")},
                        {"mode": "ride", "icon": MODE_ICON["cab"], "from": r_to["name"], "to": hn, "title": "Cab/Rapido home", "cost": ride_back[rmode] * (n if rmode == "rapido_bike" else 1), "km": home_back["km"], "duration_h": home_back["hours"],
                         "detail": f"{home_back['km']} km from {r_to['name']}." + (" Late arrival: book the cab before you get down." if _is_night(ret_t["arr"]) else "")},
                    ]
                else:
                    legs_b.append({"mode": "bus", "icon": MODE_ICON["bus"], "from": dname, "to": ocity, "title": "Return by bus (no suitable return train found)", "depart": _clock(ret_dep_h), "cost": pick["fare"] * n, "duration_h": bus_h, "detail": "No return train fits after a 2 PM checkout that day; the bus is the safe fallback."})
                leave_b = (_h(ret_t["dep"]) - hop_back["hours"] - 1.0) if ret_t else ret_dep_h - 0.5
                train_opt = _option("train", "Train + local transfer", "Cheapest per km and relaxed; needs a confirmed berth and a connecting hop at the railhead.", legs_b, n,
                                    time_h=home_rail["hours"] + t["duration_h"] + drd["hours"] + 1.0 + (max(0.0, 5.5 - arr_st) if arr_st < 4.5 else 0.0), comfort=(4 if (cls or "SL") in ("3A", "2A") else 3) - (1 if night_arrival else 0), safety=4 if night_arrival else 5,
                                    pros=["Most comfortable overnight", "Fixed cost, no surge", "Toilets, food on board"],
                                    cons=["Waitlist risk — book early", f"{drd['km']} km road hop from {ds_['name']}", "Station transfers at night"],
                                    safety_notes=(["Night arrival at " + ds_["name"] + f" ({t['arr']}): stay inside the station until first light; don't take unknown shared jeeps."] if night_arrival else [])
                                    + ["Keep luggage chained on overnight trains; carry a small lock.", "Check PNR status 4 h before charting (TQ/premium tatkal as backup)."],
                                    arrive_h=onward_start + drd["hours"] + 0.25, leave_h=leave_b)
                train_opt["train_meta"] = {"from": os_["code"], "to": ds_["code"], "date": t["dep_date"], "best_class": cls}
                if ret_t and r_from["code"] != ds_["code"]:
                    train_opt["safety_notes"].append(f"The return train leaves from {r_from['name']} ({r_from['code']}), not {ds_['name']}.")
                options.append(train_opt)
            else:
                ctx.log(self.name, "No direct train lands on day 1 morning between nearby stations; see the Trains tab for connecting options.", "warn")

        # ---- Option C: ride from home (own or rented bike) ----
        hd = dist["home_dest"]
        ride_h = hd["hours"] * 1.1  # bikes slower than cars on highways
        breaks_h = math.floor(ride_h / 2) * 0.33
        total_ride = ride_h + breaks_h
        kind = "bike_350" if (budget_travel_pp or 0) > 6000 or prefs.get("bike") == "350" else "bike_150"
        own = bool(prefs.get("own_vehicle"))
        bike = F.rental_cost(kind, days, 2 * hd["km"] + local_km, petrol, ocity)
        earliest = max(5.5, sunrise_h - 0.3)
        arrive = earliest + total_ride
        daylight_ok = arrive <= sunset_h - 1.0
        latest_start = sunset_h - 1.0 - total_ride
        safety_c = [
            f"Ride only in daylight: {int(hd['km'])} km ≈ {_hours(total_ride)} with breaks. Leave by {_clock(min(latest_start, earliest + 1))} and you reach ~{_clock(min(latest_start, earliest + 1) + total_ride)}, well before dark (sunset {_clock(sunset_h)}).",
            "Break every 90–120 min; hydrate; no riding after dark on ghat/forest sections.",
            "Full-face helmet for both, riding gloves, rain liner; carry DL, RC, insurance, PUC (rental gives copies).",
        ] + ([f"Forest stretch rules reported: {forest_tips[0][:160]}"] if forest_tips else []) + night_tips[:1]
        if not daylight_ok:
            safety_c.insert(0, f"⚠ {_hours(total_ride)} of riding doesn't fit into one daylight window comfortably — split with a night stop or choose bus/train.")
        fuel_cost = bike["fuel"]
        back_dep = max(earliest, min(14.0, sunset_h - 1.0 - total_ride))
        day_window = sunset_h - 1.0 - earliest
        halt = None
        if total_ride > day_window and hd["km"] <= 1200:
            # the user's rule: ride only in daylight. Split each way with a night halt roughly 60% of the way.
            geo_r = await routing.drive(hl[0], hl[1], d["lat"], d["lon"], steps=True, hilly=hilly_dest)
            pts = geo_r.get("geometry") or []
            town = None
            if pts:
                cum, acc_km = [0.0], 0.0
                for a_, b_ in zip(pts, pts[1:]):
                    acc_km += haversine_km(a_[1], a_[0], b_[1], b_[0])
                    cum.append(acc_km)
                target = min(0.6 * acc_km, day_window / total_ride * acc_km * 0.95)
                k = min(range(len(cum)), key=lambda i: abs(cum[i] - target))
                rv = await reverse(pts[k][1], pts[k][0])
                town = (rv or {}).get("city") or (rv or {}).get("name") or (rv or {}).get("district")
                frac_h = cum[k] / max(acc_km, 1)
            else:
                frac_h = 0.55
            halt = {"town": town or "a town midway", "frac": frac_h, "cost": 1200}  # highway-town budget lodge, 2 per room
            first_h = total_ride * frac_h
            second_h = total_ride - first_h
            arrive = earliest + second_h + 0.25  # day 1: start at first light from the halt
            back_dep = max(earliest + 3.0, min(12.0, sunset_h - 1.0 - first_h))
            daylight_ok = True
            safety_c[0] = (f"Daylight only: {int(hd['km'])} km is ~{_hours(total_ride)} with breaks — too long for one day, so stop overnight in {halt['town']} "
                           f"(~{_hours(first_h)} from home). Leave home the day before at {_clock(earliest)}; ride the last ~{_hours(second_h)} at first light.")
            safety_c = [x for x in safety_c if not x.startswith(("⚠", "Ride only in daylight"))]
        legs_c = [
            {"mode": "bike", "icon": MODE_ICON["bike"], "from": hn, "to": dname, "title": ("Own bike" if own else bike["label"]) + f" · {int(hd['km'])} km",
             "depart": _clock(earliest), "arrive": _clock(arrive), "cost": 0 if own else bike["rent"] + bike["extra_km_charge"], "km": hd["km"], "duration_h": total_ride,
             "detail": (f"Rent ₹{bike['per_day']}/day × {days} + extra-km ₹{bike['extra_km_charge']}; deposit ₹{bike['deposit_refundable']} refundable. " if not own else "Service the bike, check tyres/chain before leaving. ")
             + f"Petrol for the whole trip (~{bike['litres']} L at ₹{petrol}/L) is on the next line.",
             "links": {"Royal Brothers": f"https://www.royalbrothers.com/{_slug(ocity)}/bike-rentals", "Zoomcar": "https://www.zoomcar.com/", "Rentrip": "https://www.rentrip.in/"}},
            {"mode": "local", "icon": MODE_ICON["local"], "from": dname, "to": "around " + dname, "title": "Same bike for local sightseeing", "cost": fuel_cost, "detail": f"Fuel for all {int(2*hd['km']+local_km)} km is included in this line.", "duration_h": 0},
            {"mode": "bike", "icon": MODE_ICON["bike"], "from": dname, "to": hn, "title": "Ride back (daylight)", "depart": _clock(back_dep), "arrive": _clock(back_dep + total_ride), "cost": 0, "km": hd["km"], "duration_h": total_ride, "detail": f"Latest safe start is {_clock(back_dep)} so you are home before dark; the last day is mostly a riding day."},
        ]
        if halt:
            first_h = total_ride * halt["frac"]
            legs_c[0].update({"title": legs_c[0]["title"] + f" · 2 riding days via {halt['town']}", "depart": _clock(earliest) + " (day before)",
                              "arrive": _clock(earliest + total_ride - first_h + 0.25) + " (day 1)", "duration_h": total_ride})
            room = halt["cost"]
            legs_c.insert(1, {"mode": "stay", "icon": "🛏️", "from": halt["town"], "to": halt["town"], "title": f"Night halt in {halt['town']} (both ways)",
                              "cost": room * 2 * max(1, math.ceil(n / 2)), "duration_h": 0,
                              "detail": f"Budget lodge ~₹{room}/room per night, once going and once coming back. Reach by {_clock(earliest + first_h)}, before dark."})
            legs_c[-1].update({"title": "Ride back (daylight, night halt)", "depart": _clock(back_dep),
                               "arrive": _clock(earliest + total_ride - first_h) + " (+1 day)",
                               "detail": f"Leave by {_clock(back_dep)}, sleep in {halt['town']}, home by ~{_clock(earliest + total_ride - first_h)} the next day."})
        units = max(1, math.ceil(n / 2))
        for leg in legs_c:
            if leg["mode"] != "stay":
                leg["cost"] = leg["cost"] * units
        if hd["km"] <= 1200:  # beyond this a "ride from home" is a multi-day expedition, not a transfer
          options.append(_option("ride", "Ride a bike from home", "Freedom and the best views, if you respect daylight and ghat roads.", legs_c, n,
                               time_h=total_ride, comfort=2, safety=2 if not daylight_ok else 3,
                               pros=["Stop anywhere, no transfers", "Same bike for local sightseeing", "Scenic, flexible stops"],
                               cons=["Fatigue: ~" + _hours(total_ride) + " each way", "Weather exposure",
                                     ("Adds a riding day + night halt each way" if halt else "Eats most of day 1 and the last day")], safety_notes=safety_c, feasible=daylight_ok or ride_h < 9,
                               arrive_h=arrive, leave_h=back_dep))

        # ---- Option D: self-drive car (groups) ----
        if n >= 3 or prefs.get("car"):
            car = F.rental_cost("hatchback" if n <= 4 else "suv", days, 2 * hd["km"] + local_km, petrol, ocity)
            car_h = hd["hours"] + math.floor(hd["hours"] / 2.5) * 0.3
            legs_d = [
                {"mode": "car", "icon": MODE_ICON["car"], "from": hn, "to": dname, "title": car["label"] + f" · {int(hd['km'])} km", "depart": _clock(5.5), "arrive": _clock(5.5 + car_h), "cost": car["rent"] + car["extra_km_charge"], "km": hd["km"], "duration_h": car_h,
                 "detail": f"₹{car['per_day']}/day × {days}; deposit ₹{car['deposit_refundable']}. Tolls ~₹{int(hd['km']*0.9)} each way. Fuel for the whole trip ≈ ₹{car['fuel']}.", "links": {"Zoomcar": "https://www.zoomcar.com/", "Revv": "https://www.revv.co.in/"}},
                {"mode": "local", "icon": MODE_ICON["car"], "from": dname, "to": "around " + dname, "title": "Same car locally", "cost": car["fuel"] + int(hd["km"] * 1.8), "detail": "Fuel + tolls included here.", "duration_h": 0},
                {"mode": "car", "icon": MODE_ICON["car"], "from": dname, "to": hn, "title": "Drive back", "depart": _clock(max(6.0, min(14.0, sunset_h - 0.5 - car_h))), "arrive": _clock(max(6.0, min(14.0, sunset_h - 0.5 - car_h)) + car_h), "cost": 0, "km": hd["km"], "duration_h": car_h, "detail": "Clear forest/ghat stretches before dusk."},
            ]
            options.append(_option("car", "Self-drive car (share the cost)", "Best for 3–5 people with luggage; door to door.", legs_d, n, time_h=car_h, comfort=4, safety=4,
                                   pros=["Door to door", "Split 3–5 ways it's cheap", "Carry anything"], cons=["Driver fatigue", "Parking at viewpoints", "Deposit blocked on card"],
                                   safety_notes=["Two drivers if possible; swap every 2 h.", "Ghat roads: low gear downhill, no overtaking on blind curves."] + forest_tips[:1],
                                   arrive_h=5.5 + car_h, leave_h=max(6.0, min(14.0, sunset_h - 0.5 - car_h))))

        # ---- Option E: hybrid train/bus to a nearby city, rent there ----
        hyb = await self._hybrid(ctx, hl, hn, o, d, o_rail, start, ret, n, days, local_km, petrol, budget_travel_pp, dist)
        if hyb:
            options.append(hyb)

        # ---- Option F: flight ----
        if o_air and d_air and trip.get("crow_km", 0) >= 450:
            da = d_air[0]
            fmk = mk.get("flight") or {}
            days_ahead = (start - date.today()).days
            fkm = haversine_km(o_air[0]["lat"], o_air[0]["lon"], da["lat"], da["lon"])
            f_out = F.flight_fare(fkm, days_ahead, o_air[0]["code"], da["code"], mult=(P.live_mult if fmk.get("out") else P.mult)(trip, "flight_out"), market=fmk.get("out"))
            f_ret = F.flight_fare(fkm, days_ahead + days - 1, da["code"], o_air[0]["code"], mult=(P.live_mult if (fmk.get("back") or fmk.get("out")) else P.mult)(trip, "flight_ret"), market=fmk.get("back") or fmk.get("out"))
            ha = dist["home_air"]
            dd = dist.get("dair_dest") or {"km": da["km"], "hours": da["km"] / 45}
            cab_o = F.ride_hail(ha["km"], ocity)["cab_mini"] + 150
            cab_d = F.ride_hail(dd["km"], dname)["cab_mini"] if dd["km"] < 60 else int(dd["km"] * 2.0 * n + 50 * n)

            def pick_flight(rows, lo, hi, by_arr=False):
                cand = [r for r in (rows or []) if lo <= _h(r["arr"] if by_arr else r["dep"]) <= hi and r["duration_h"] <= (4.5 if r["stops"] == "Non-stop" else 9)]
                return min(cand, key=lambda r: (r["fare"], r["duration_h"])) if cand else None

            out_f = pick_flight((fmk.get("out") or {}).get("flights"), 5.0, 12.5, by_arr=True)
            ret_f = pick_flight((fmk.get("back") or {}).get("flights"), 14.5, 22.0)

            def scaled(row, fare_trip, mkt):
                typ = (mkt or {}).get("typical") or row["fare"]
                return int(round(row["fare"] * fare_trip / max(typ, 1) / 50) * 50)

            fare_o = scaled(out_f, f_out["fare"], fmk.get("out")) if out_f else f_out["fare"]
            fare_r = scaled(ret_f, f_ret["fare"], fmk.get("back")) if ret_f else f_ret["fare"]
            dur_o = out_f["duration_h"] if out_f else 1.2 + fare_o / 9000
            dur_r = ret_f["duration_h"] if ret_f else 1.2 + fare_r / 9000
            arr_air = _h(out_f["arr"]) if out_f else 11.0
            dep_air = _h(ret_f["dep"]) if ret_f else 18.0
            others = ", ".join(f"{r['airline']} {r['dep']} ₹{r['fare']:,}" for r in ((fmk.get("out") or {}).get("flights") or [])[:4] if r is not out_f)
            links = {"Google Flights": f"https://www.google.com/travel/flights?q=flights%20{o_air[0]['code']}%20to%20{da['code']}%20{start.isoformat()}",
                     "Skyscanner": f"https://www.skyscanner.co.in/transport/flights/{o_air[0]['code'].lower()}/{da['code'].lower()}/{start.strftime('%y%m%d')}/"}
            if (fmk.get("out") or {}).get("url"):
                links["Cleartrip"] = fmk["out"]["url"]
            out_detail = (f"Real flight; fare seen today ₹{out_f['fare']:,} → ≈₹{fare_o:,} for your date." + (f" Other flights: {others}." if others else "") + " "
                          if out_f else f"≈₹{f_out['range'][0]:,}–{f_out['range'][1]:,} per person depending on how early you book. ")
            legs_f = [
                {"mode": "cab", "icon": MODE_ICON["cab"], "from": hn, "to": o_air[0]["name"], "title": "Cab to airport", "cost": cab_o, "km": ha["km"], "duration_h": ha["hours"],
                 "depart": _clock(_h(out_f["dep"]) - 1.6 - ha["hours"]) if out_f else None, "detail": "Reach 90 min before departure; airport pick-up/toll included."},
                {"mode": "flight", "icon": MODE_ICON["flight"], "from": o_air[0]["code"], "to": da["code"],
                 "title": (f"{out_f['airline']} {out_f['flight']}" + (f" · to {out_f['airport']}" if out_f.get("airport") else "") if out_f else f"Flight {o_air[0]['code']}→{da['code']}"), "cost": fare_o * n, "duration_h": dur_o,
                 "depart": out_f["dep"] if out_f else None, "arrive": out_f["arr"] if out_f else None,
                 "detail": out_detail + "15 kg check-in on most fares.", "links": links},
                {"mode": "cab" if dd["km"] < 60 else "bus", "icon": MODE_ICON["cab" if dd["km"] < 60 else "bus"], "from": da["name"], "to": dname, "title": ("Cab" if dd["km"] < 60 else "Bus/taxi") + f" to {dname}", "cost": cab_d, "km": dd["km"], "duration_h": dd["hours"], "detail": f"{dd['km']} km, ~{_hours(dd['hours'])}."},
                local_leg,
                {"mode": "flight", "icon": MODE_ICON["flight"], "from": da["code"], "to": o_air[0]["code"],
                 "title": (f"{ret_f['airline']} {ret_f['flight']} (back" + (f", from {ret_f['airport']})" if ret_f.get("airport") else ")") if ret_f else "Flight back"), "cost": fare_r * n, "duration_h": dur_r,
                 "depart": ret_f["dep"] if ret_f else None, "arrive": ret_f["arr"] if ret_f else None,
                 "detail": (f"Fare seen today ₹{ret_f['fare']:,} → ≈₹{fare_r:,} for your date." if ret_f else "Evening flight on the last day.")},
                {"mode": "cab", "icon": MODE_ICON["cab"], "from": "airport", "to": hn, "title": "Cab home", "cost": cab_o, "duration_h": ha["hours"]},
            ]
            options.append(_option("flight", "Fly + local", "Fastest. Worth it when time matters more than money.", legs_f, n, time_h=ha["hours"] + 2.5 + dur_o + dd["hours"], comfort=5, safety=5,
                                   pros=["Saves a full day each way", "Predictable"], cons=["Most expensive", "Airport transfers both ends", "Baggage limits"], safety_notes=["Web check-in 24 h before; keep ID handy."],
                                   arrive_h=arr_air + 0.5 + dd["hours"], leave_h=dep_air - 2.0 - dd["hours"]))

        # budget fit + ranking
        cheapest = min((op["cost_total"] for op in options), default=1) or 1
        for op in options:
            op["fits_budget"] = (op["cost_total"] <= alloc_travel + alloc_local) if alloc_travel else None
            op["cost_penalty"] = round(1.5 * (op["cost_total"] / cheapest - 1), 2)
            lost = 0.0
            if op.get("arrive_dest_h") is not None:
                lost += max(0.0, op["arrive_dest_h"] - 9.5)
            if op.get("leave_dest_h") is not None:
                lost += max(0.0, 16.0 - op["leave_dest_h"])
            op["daytime_lost_h"] = round(lost, 1)
            op["budget_gap"] = int(op["cost_total"] - (alloc_travel + alloc_local)) if alloc_travel else None
            pot = alloc_travel + alloc_local
            fit_score = 0.0 if op["fits_budget"] is None else 2.0 if op["fits_budget"] else max(-1.0, 2.0 - 3.0 * (op["budget_gap"] / max(pot, 1)))
            op["score"] = fit_score + 0.35 * op["comfort"] + 0.45 * op["safety"] - op["time_h"] / 10 - op["cost_penalty"] - op["daytime_lost_h"] / 6 * max(1.0, 3.0 / max(days, 1)) - (0 if op.get("feasible", True) else 2)
            memory.record("fare", f"option_total:{ocity}>{dname}:{op['id']}:pp", op["cost_per_person"], source="transport_planner", confidence=0.4)
        options.sort(key=lambda o_: -o_["score"])
        for i, op in enumerate(options):
            op["rank"] = i + 1
            op["recommended"] = i == 0

        # LLM polish: sharper taglines/pros/cons grounded in the data
        summ = "\n".join(f"{op['id']}: {op['title']} ₹{op['cost_total']} total, {_hours(op['time_h'])} door-to-door, comfort {op['comfort']}/5, safety {op['safety']}/5; legs: " + " → ".join(l['title'] for l in op['legs']) for op in options)
        j = await self.ask(
            "You are a seasoned Indian road-tripper and travel planner. Be specific and honest.",
            f"Trip {ocity} → {dname}, {n} traveller(s), {days} days starting {start.isoformat()} (weekend={weekend}). Budget for travel+local ₹{int(alloc_travel+alloc_local) if alloc_travel else 'unknown'}.\nOPTIONS:\n{summ}\nKnown warnings: {'; '.join((trip.get('warnings') or [])[:4])}\n"
            "Return JSON {\"options\":[{\"id\":str,\"tagline\":str<=110,\"best_for\":str<=60,\"safety_notes\":[str],\"pro_tip\":str<=140}]} — safety_notes max 3, concrete (times, roads, checkposts).",
            tier="smart", max_tokens=1400,
        )
        if isinstance(j, dict) and isinstance(j.get("options"), list):
            byid = {op["id"]: op for op in options}
            for row in j["options"]:
                op = byid.get(row.get("id"))
                if not op:
                    continue
                if row.get("tagline"):
                    op["tagline"] = str(row["tagline"])[:120]
                if row.get("best_for"):
                    op["best_for"] = str(row["best_for"])[:70]
                if row.get("pro_tip"):
                    op["pro_tip"] = str(row["pro_tip"])[:150]
                facts = " ".join(f"{l.get('title','')} {l.get('depart','')} {l.get('arrive','')} {l.get('detail','')} {l.get('from','')} {l.get('to','')}" for l in op["legs"])
                facts = re.sub(r"\s+", "", (facts + " " + " ".join(op["safety_notes"]) + " " + " ".join(trip.get("warnings") or [])).lower())
                for s_ in row.get("safety_notes", [])[:3]:
                    s_ = str(s_ or "")
                    # the model must not invent times or road numbers: keep a note only if each one is in our data
                    figs = re.findall(r"\d{1,2}[:.]\d{2}\s*(?:am|pm)?|\b\d{1,2}\s*(?:am|pm)\b|\b(?:nh|sh)[- ]?\d+[a-z]?\b|\b\d{1,2}\s*h\s*\d{1,2}\s*m\b", s_.lower())
                    if any(re.sub(r"[\s-]", "", f_) not in facts.replace("-", "") for f_ in figs):
                        continue
                    if s_ and s_ not in op["safety_notes"]:
                        op["safety_notes"].append(s_)

        trip["transport"] = {
            "options": options,
            "hubs": {"bus_terminal": term[0], "origin_station": o_rail[0]["name"] if o_rail else None, "dest_station": d_rail[0]["name"] if d_rail else None,
                     "origin_airport": o_air[0]["code"] if o_air else None, "dest_airport": d_air[0]["code"] if d_air else None},
            "distances": {k: v for k, v in dist.items()},
            "petrol": petrol,
            "forest_gate": gate[0]["name"] if gate else None,
            "chosen_id": (trip.get("transport") or {}).get("chosen_id"),
            "home_note": home.get("note"),
        }
        ctx.log(self.name, f"{len(options)} options · best: {options[0]['title']} ₹{options[0]['cost_total']:,}")
        ctx.save()
        return trip["transport"]

    async def _hybrid(self, ctx, hl, hn, o, d, o_rail, start, ret, n, days, local_km, petrol, budget_pp, dist):
        """Train to a city 80–320 km short of the destination, rent a bike there, ride the rest."""
        if not o_rail:
            return None
        best = None
        d_ab = haversine_km(o["lat"], o["lon"], d["lat"], d["lon"])
        for city, codes in T.CITY_STATIONS.items():
            s = T.station(codes[0])
            if not s or s.get("lat") is None or s["code"] in [r["code"] for r in o_rail]:
                continue
            d1 = haversine_km(o["lat"], o["lon"], s["lat"], s["lon"])
            d2 = haversine_km(s["lat"], s["lon"], d["lat"], d["lon"])
            if d1 < 90 or not (70 <= d2 <= 320) or (d1 + d2) / max(d_ab, 1) > 1.25:
                continue
            if best is None or d2 < best[1]:
                best = (s, d2, city)
        if not best:
            return None
        s, d2, city = best
        trains = await T.search_direct(o_rail[0]["code"], s["code"], start, classes=["SL", "3A", "CC", "2S", "2A"])
        if not trains:
            return None
        # morning arrival preferred so the ride happens in daylight
        def score(t):
            cls, st = T.best_status(t, ["SL", "3A", "CC", "2S", "2A"])
            arr = _h(t["arr"])
            return ((st or {}).get("chance") or 0.3) * 2 - (0 if 5 <= arr <= 11 else 1.5) - t["duration_h"] / 24
        t = max(trains, key=score)
        cls, st = T.best_status(t, ["SL", "3A", "CC", "2S", "2A"])
        o_st = _real_station(t.get("from_code"), o_rail[0])
        s = _real_station(t.get("to_code"), s)
        h_rail = dist["home_rail"] if o_st["code"] == o_rail[0]["code"] else await routing.drive(hl[0], hl[1], o_st["lat"], o_st["lon"])
        fare = t["fares"].get(cls or "SL") or 0
        road = await routing.drive(s["lat"], s["lon"], d["lat"], d["lon"])
        ride_h = road["hours"] * 1.1 + math.floor(road["hours"] / 2) * 0.33
        bike = F.rental_cost("bike_150", days, 2 * road["km"] + local_km, petrol, city, mult=P.mult(ctx.trip, "rental"))
        ride_o = F.ride_hail(h_rail["km"], o.get("city") or o["name"], night=_is_night(t["dep"]))
        arr_h = _h(t["arr"])
        earliest_h = 6.5
        back_dep = max(earliest_h, min(14.0, 17.5 - ride_h))
        back_arr = back_dep + ride_h
        rets = [x for x in await T.search_direct(s["code"], o_st["code"], ret, classes=[cls or "SL", "2S", "CC"]) if _h(x["dep"]) >= back_arr + 1.0 and x.get("from_code", s["code"]) == s["code"]]
        rt = min(rets, key=lambda x: _h(x["dep"])) if rets else None
        if rt:
            rcls = cls if (cls or "SL") in rt["fares"] else next(iter(rt["fares"]), cls)
            rt_to = _real_station(rt.get("to_code"), o_st)
            ret_leg = {"mode": "train", "icon": MODE_ICON["train"], "from": s["name"], "to": rt_to["name"], "title": f"{rt['number']} {rt['name']} · {rcls or 'SL'} (return)", "depart": rt["dep"], "arrive": rt["arr"],
                       "cost": (rt["fares"].get(rcls or "SL") or fare) * n, "duration_h": rt["duration_h"], "detail": f"availability: {((rt.get('availability') or {}).get(rcls or 'SL') or {}).get('raw') or 'not cached'}", "links": rt.get("links"), "availability": rt.get("availability")}
        else:
            rt_to = o_st
            ret_leg = {"mode": "train", "icon": MODE_ICON["train"], "from": s["name"], "to": o_st["name"], "title": "Train home", "cost": fare * n, "duration_h": t["duration_h"], "detail": "No train fits after the ride back that evening; check the Trains tab or take a KSRTC bus.", "links": T.booking_links(s["code"], o_rail[0]["code"], ret)}
        legs = [
            {"mode": "ride", "icon": MODE_ICON["cab"], "from": hn, "to": o_st["name"], "title": f"Cab/Rapido to {o_st['name']}", "depart": _clock(_h(t["dep"]) - h_rail["hours"] - 0.75), "arrive": _clock(_h(t["dep"]) - 0.6), "cost": ride_o["cab_mini"] if n > 1 else ride_o["rapido_bike"], "km": h_rail["km"], "duration_h": h_rail["hours"],
             "detail": f"{h_rail['km']} km to {o_st['name']} ({o_st['code']})."},
            {"mode": "train", "icon": MODE_ICON["train"], "from": o_st["name"], "to": s["name"], "title": f"{t['number']} {t['name']} · {cls or 'SL'}", "depart": t["dep"], "arrive": t["arr"], "cost": fare * n, "duration_h": t["duration_h"],
             "detail": f"{_hours(t['duration_h'])} · availability: {(st or {}).get('raw') or 'not cached'}. Fares: " + ", ".join(f"{k} ₹{v}" for k, v in t["fares"].items()), "links": t.get("links"), "availability": t.get("availability")},
            {"mode": "bike", "icon": MODE_ICON["bike"], "from": s["name"], "to": d["name"], "title": f"Rent a bike in {city.title()} · ride {int(road['km'])} km", "depart": _clock(arr_h + 1.0), "arrive": _clock(arr_h + 1.0 + ride_h), "cost": (bike["rent"] + bike["extra_km_charge"] + bike["fuel"]) * max(1, math.ceil(n / 2)), "km": road["km"], "duration_h": ride_h,
             "detail": f"₹{bike['per_day']}/day × {days}, fuel ≈ ₹{bike['fuel']} for all {int(2*road['km']+local_km)} km. Rental shops cluster near the station/bus stand; book a day ahead.", "links": {"Royal Brothers": f"https://www.royalbrothers.com/{_slug(city)}/bike-rentals"}},
            {"mode": "local", "icon": MODE_ICON["local"], "from": d["name"], "to": "around " + d["name"], "title": "Same bike locally", "cost": 0, "detail": "Already covered above.", "duration_h": 0},
            {"mode": "bike", "icon": MODE_ICON["bike"], "from": d["name"], "to": s["name"], "title": "Ride back, return the bike", "depart": _clock(back_dep), "arrive": _clock(back_arr), "cost": 0, "km": road["km"], "duration_h": ride_h, "detail": "Ride back in daylight and hand the bike in near the station."},
            ret_leg,
            {"mode": "ride", "icon": MODE_ICON["cab"], "from": rt_to["name"], "to": hn, "title": "Cab/Rapido home", "cost": ride_o["cab_mini"] if n > 1 else ride_o["rapido_bike"], "duration_h": h_rail["hours"]},
        ]
        safety = [f"Arrive {s['name']} ~{t['arr']}, start riding by {_clock(arr_h + 1)}; {int(road['km'])} km ≈ {_hours(ride_h)} — comfortably within daylight." if arr_h + 1 + ride_h < 17.5 else f"⚠ Train reaches {t['arr']}; the {int(road['km'])} km ride would end after dark — pick an earlier train or stay the night in {city.title()}.",
                  "Fill the tank before leaving the city; pumps thin out on ghat roads."]
        return _option("hybrid", f"Train to {city.title()} + bike from there", "The rider's compromise: skip the boring highway, ride only the scenic part.", legs, n,
                       time_h=h_rail["hours"] + t["duration_h"] + 1 + ride_h, comfort=3, safety=3 if arr_h + 1 + ride_h < 17.5 else 2,
                       pros=["Scenic riding without the fatigue", "Cheap train leg", "Bike for local sightseeing"], cons=["Two hand-overs", "Rental availability at the hub", "Needs a morning-arrival train"], safety_notes=safety,
                       arrive_h=arr_h + 1.0 + ride_h, leave_h=back_dep)


def _real_station(code: str | None, fallback: dict) -> dict:
    """erail returns trains for the whole station group (Bengaluru = SBC/YPR/KJM/...); use the one the train really stops at."""
    if code and code != fallback.get("code"):
        st = T.station(code)
        if st and st.get("lat") is not None:
            return st
    return fallback


# Forest roads shut to traffic at night (court orders). Buses wait at the checkpost; riders must clear them before closing.
FOREST_GATES = [
    {"name": "Bandipur–Mudumalai forest road", "lat": 11.655, "lon": 76.625, "r_km": 16, "close": 21.0, "open": 6.0},   # NH766 & Gundlupet–Ooty (NH181)
    {"name": "Mudumalai (Theppakadu) forest road", "lat": 11.571, "lon": 76.582, "r_km": 9, "close": 21.0, "open": 6.0},
    {"name": "Wayanad (Muthanga) forest stretch", "lat": 11.672, "lon": 76.372, "r_km": 9, "close": 21.0, "open": 6.0},
]


def _in_closure(h: float, g: dict) -> bool:
    h = h % 24
    return h >= g["close"] or h < g["open"]


async def forest_gate(lat1: float, lon1: float, lat2: float, lon2: float, hilly: bool = False):
    """(gate, fraction of the route travelled when you reach it) if the road route passes a night-closed forest road."""
    near = [g for g in FOREST_GATES if min(haversine_km(lat1, lon1, g["lat"], g["lon"]), haversine_km(lat2, lon2, g["lat"], g["lon"])) <= 260]
    if not near:
        return None
    r = await routing.drive(lat1, lon1, lat2, lon2, steps=True, hilly=hilly)
    pts = r.get("geometry") or []
    if len(pts) < 2:
        return None
    cum, acc = [0.0], 0.0
    for a, b in zip(pts, pts[1:]):
        acc += haversine_km(a[1], a[0], b[1], b[0])
        cum.append(acc)
    for g in near:
        best = min(range(len(pts)), key=lambda i: haversine_km(pts[i][1], pts[i][0], g["lat"], g["lon"]))
        if haversine_km(pts[best][1], pts[best][0], g["lat"], g["lon"]) <= g["r_km"]:
            return g, cum[best] / max(acc, 1)
    return None


def _pick_class(t: dict, prefer: list[str], *, comfort: bool = False) -> tuple[str | None, dict | None]:
    """Cheapest class whose confirmation chance is within 0.15 of the best (comfort travellers: best chance wins)."""
    cands = []
    dep = _h(t.get("dep", "00:00"))
    overnight = t.get("duration_h", 0) >= 6 or dep >= 19 or dep < 4
    if overnight:  # nobody should sit upright all night: berths only
        berths = [c for c in prefer if c not in ("2S", "CC", "EC", "GN")]
        if any(c in t.get("fares", {}) for c in berths):
            prefer = berths
    for cls in prefer:
        st = (t.get("availability") or {}).get(cls)
        if not st or cls not in t.get("fares", {}):
            continue
        cands.append((cls, st, st.get("chance") if st.get("chance") is not None else 0.3, t["fares"][cls]))
    if not cands:
        return T.best_status(t, prefer)
    best_ch = max(c[2] for c in cands)
    if comfort:
        c = max(cands, key=lambda c: (c[2], -c[3]))
    else:
        ok = [c for c in cands if c[2] >= best_ch - 0.15]
        c = min(ok, key=lambda c: c[3])
    return c[0], c[1]


def _slug(s: str) -> str:
    import re

    return re.sub(r"[^a-z0-9]+", "-", (s or "").lower()).strip("-")


def _h(hhmm: str) -> float:
    try:
        hh, mm = hhmm.split(":")
        return int(hh) + int(mm) / 60
    except Exception:  # noqa: BLE001
        return 0.0


def _is_night(hhmm: str) -> bool:
    h = _h(hhmm)
    return h >= 22.5 or h < 5.5


def _clock(h: float) -> str:
    h = h % 24
    hh = int(h)
    mm = int(round((h - hh) * 60))
    if mm == 60:
        hh, mm = (hh + 1) % 24, 0
    return f"{hh % 12 or 12}:{mm:02d} {'AM' if hh < 12 else 'PM'}"


def _arrival_hint(h: float) -> str:
    h %= 24
    if h < 5.0:
        return f"Arrives ~{_clock(h)}: book the cab before you get down; Rapido is thin at this hour."
    if h < 8.5:
        return "Early-morning arrival: Rapido/autos are plentiful outside bus stands."
    return "Rapido/autos wait outside the bus stand."


def _option(id_: str, title: str, tagline: str, legs: list[dict], n: int, *, time_h: float, comfort: int, safety: int, pros: list[str], cons: list[str], safety_notes: list[str] | None = None, feasible: bool = True, arrive_h: float | None = None, leave_h: float | None = None) -> dict:
    """arrive_h: clock hour you reach the destination on day 1. leave_h: clock hour you must leave it on the last day."""
    total = int(sum(l.get("cost") or 0 for l in legs))
    return {
        "id": id_, "title": title, "tagline": tagline, "legs": legs,
        "cost_total": inr(total), "cost_per_person": per_person(total, n),
        "time_h": round(time_h, 1), "time_label": _hours(time_h), "comfort": comfort, "safety": safety, "pros": pros, "cons": cons,
        "safety_notes": safety_notes or [], "feasible": feasible,
        "arrive_dest_h": round(arrive_h, 2) if arrive_h is not None else None,
        "leave_dest_h": round(leave_h, 2) if leave_h is not None else None,
        "arrive_dest": _clock(arrive_h) if arrive_h is not None else None,
        "leave_dest": _clock(leave_h) if leave_h is not None else None,
    }
