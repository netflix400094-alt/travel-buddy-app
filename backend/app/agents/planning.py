"""Planning agents: itinerary architect and budget allocator."""
from __future__ import annotations

import asyncio
import math
import re
from datetime import date, datetime, timedelta

from .. import memory
from ..tools import fares as fares_tool
from ..tools import routing
from ..tools import pricing as pricing_tool
from ..tools import weather as weather_tool
from ..tools.geo import bearing_deg, haversine_km
from .base import Agent, TripContext, inr, travel_style


def _fmt(h: float) -> str:
    h = h % 24
    hh = int(h)
    mm = int(round((h - hh) * 60))
    if mm == 60:
        hh, mm = hh + 1, 0
    ampm = "AM" if hh < 12 else "PM"
    h12 = hh % 12 or 12
    return f"{h12}:{mm:02d} {ampm}"


def _to_h(hh: str, mm: str | None, ap: str | None) -> float:
    h = int(hh) % 24
    if ap:
        h = h % 12 + (12 if ap == "pm" else 0)
    return h + (int(mm) if mm else 0) / 60


def _windows(timings: str | None) -> list[tuple[float, float]]:
    """'7:00 AM - 10:00 AM, 3:00 PM - 5:00 PM' -> [(7, 10), (15, 17)]. 'Day time' -> [(7, 17.5)]. [] = unknown."""
    if not timings:
        return []
    t = timings.lower().replace("noon", "12:00 pm").replace("midnight", "11:59 pm")
    out = []
    for m in re.finditer(r"(\d{1,2})(?:[:.](\d{2}))?\s*(am|pm)?\s*(?:-|–|to|and|till|until)\s*(\d{1,2})(?:[:.](\d{2}))?\s*(am|pm)?", t):
        ap1, ap2 = m.group(3), m.group(6)
        if not ap1 and not ap2 and not (m.group(2) or m.group(5)):
            continue  # "2-3 hours" etc.
        o = _to_h(m.group(1), m.group(2), ap1 or (ap2 if ap2 == "am" else None))
        c = _to_h(m.group(4), m.group(5), ap2)
        if not ap2 and c < o:
            c += 12
        if 0 <= o < c <= 24:
            out.append((o, c))
    if not out and re.search(r"day ?time|sunrise|all day|open all", t):
        out = [(7.0, 17.5)]
    if re.search(r"24 ?hours|open 24", t):
        out = [(0.0, 24.0)]
    return out


_MON = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"]
_MRANGE = re.compile(r"\b(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s*(?:to|-|–|till)\s*(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s*:?", re.I)


def _windows_for(timings: str | None, month: int | None) -> list[tuple[float, float]]:
    """Like _windows, but 'April to October: 10 AM - 7 PM November to March: 10 AM - 5:30 PM' keeps only this month's hours."""
    if not timings or month is None:
        return _windows(timings)
    marks = list(_MRANGE.finditer(timings))
    if len(marks) < 2:
        return _windows(timings)
    for i, m in enumerate(marks):
        a, b = _MON.index(m.group(1).lower()[:3]), _MON.index(m.group(2).lower()[:3])
        inside = a <= month <= b if a <= b else (month >= a or month <= b)
        if inside:
            seg = timings[m.end(): marks[i + 1].start() if i + 1 < len(marks) else len(timings)]
            w = _windows(seg)
            if w:
                return w
    return _windows(timings)


_DOW = {"mon": 0, "tue": 1, "wed": 2, "thu": 3, "fri": 4, "sat": 5, "sun": 6}


def _closed_days(p: dict) -> set[int]:
    """Weekly closures written in timings/notes: 'closed on Monday', 'Mondays closed', 'Closed: Tuesday'."""
    txt = " ".join(str(p.get(k) or "") for k in ("timings", "why", "description"))[:900].lower()
    out = set()
    for m in re.finditer(r"closed\s*(?:on|:)?\s*(?:all\s+)?(mon|tue|wed|thu|fri|sat|sun)[a-z]*", txt):
        out.add(_DOW[m.group(1)])
    for m in re.finditer(r"(mon|tue|wed|thu|fri|sat|sun)[a-z]*s?\s*(?:\(|-|:)?\s*closed", txt):
        out.add(_DOW[m.group(1)])
    name = (p.get("name") or "").lower()
    only = None
    if re.search(r"anjuna flea", name):
        only = 2  # Anjuna flea market: Wednesdays (season)
    elif re.search(r"arpora|ingo'?s|mackie'?s|saturday night", name):
        only = 5  # Goa's night bazaars: Saturday evenings
    else:
        m = re.search(r"\b(mon|tue|wed|thu|fri|sat|sun)[a-z]*day\b[^.]{0,20}\b(market|bazaar|haat)", name)
        if not m and re.search(r"market|bazaar|haat", name):
            m = re.search(r"(?:held|runs|open|only)\s+(?:only\s+)?(?:on\s+|every\s+)(mon|tue|wed|thu|fri|sat|sun)[a-z]*days?\b", txt)
        if m:
            only = _DOW[m.group(1)]
    if only is not None:
        return {d for d in range(7) if d != only}
    return out if len(out) < 7 else set()


def _late(p: dict) -> bool:
    """Sunset points, evening lakes and cruises belong at the end of the day."""
    bt = (p.get("best_time") or "").lower()
    tags = set(p.get("tags") or [])
    if re.search(r"sunrise|morning", bt) and not re.search(r"sunset|evening", bt):
        return False
    return bool(re.search(r"sunset|evening|dusk", bt) or "sunset" in tags or re.search(r"cruise|aarti|aarthi|arati", p.get("name", ""), re.I))


def _default_window(p: dict, sunrise: float, sunset: float) -> list[tuple[float, float]]:
    """Typical opening hours when a listing gives none, so a coffee-estate tour isn't booked for 6 PM."""
    n = (p.get("name") or "").lower()
    tags = set(p.get("tags") or [])
    if (re.search(r"estate|plantation|factory|tour|museum|gallery|palace|fort|tomb|caves?\b|zoo|aquarium|park\b|garden", n)
            or tags & {"museum", "estate", "tour", "coffee", "tea", "garden"} or p.get("kind_wd") in ("museum", "palace", "zoo", "cave")):
        return [(9.0, 17.5)]
    if re.search(r"national park|sanctuary|safari|reserve", n) or "wildlife" in tags:
        return [(6.5, 17.5)]
    if (re.search(r"stupa|ruins?\b|excavat|archaeolog|deer park|\bfort\b", n)
            or p.get("kind_wd") in ("archaeological site", "historic site", "tomb") or tags & {"archaeology", "ruins"}):
        return [(max(6.0, sunrise), sunset)]  # ASI sites shut at sunset (Dhamek Stupa is not a 7:52 PM stop)
    if re.search(r"falls|waterfall|peak|trek|view ?point|dam\b", n) or tags & {"waterfall", "trek"}:
        return [(max(6.0, sunrise), sunset)]
    return []


_OUT_NAME = re.compile(r"falls|waterfall|peak|trek|valley|\bski|snow|glacier|\bpass\b|meadow|forest|view ?point|\bdam\b|rafting|paraglid|zip ?line|tunnel|safari|national park|sanctuary|camp\b", re.I)
_CITY_NAME = re.compile(r"beach|promenade|market|mall|street|bazaar|road\b|square|ghat\b|church|basilica|cathedral|mosque|masjid", re.I)


def _daylight_cap(p: dict, win: list[tuple[float, float]], sunrise: float, sunset: float) -> list[tuple[float, float]]:
    """Snow slopes, valleys, falls and forest temples are day-only whatever the listing says ('Open 24 hours')."""
    n = p.get("name") or ""
    tags = set(p.get("tags") or [])
    if tags & {"beach", "market", "nightlife", "shopping", "promenade"} or _CITY_NAME.search(n):
        return win
    outdoor = bool(_OUT_NAME.search(n) or tags & {"waterfall", "trek", "adventure", "snow", "wildlife", "forest"})
    allday = win == [(0.0, 24.0)]
    if not outdoor and not allday:
        return win
    cap = sunset + (0.25 if outdoor else 0.75)
    base = [(6.0, 24.0)] if allday else (win or [(max(6.0, sunrise), cap)])
    return [(o, min(c, cap)) for o, c in base if min(c, cap) - o >= 0.75]


def _open_close(timings: str | None) -> tuple[float | None, float | None]:
    w = _windows(timings)
    return (w[0][0], w[-1][1]) if w else (None, None)


def _fit_window(arrive: float, hours: float, windows: list[tuple[float, float]]) -> float | None:
    """Earliest start >= arrive inside an opening window that still leaves useful time. None = cannot visit."""
    if not windows:
        return arrive
    for o, c in windows:
        start = max(arrive, o)
        if start <= c - min(1.0, hours * 0.5):
            return start
    return None


def _evening_ok(p: dict) -> bool:
    tags = set(p.get("tags") or [])
    if (p.get("_r") or 0) > 8:
        return False  # after dark, stay close to base (unlit ghat/forest roads)
    if tags & {"trek", "waterfall", "wildlife", "viewpoint"} and not tags & {"water", "market"}:
        return False
    if (re.search(r"\b(lake|dam|reservoir|sagar|tal|falls)\b", p.get("name") or "", re.I) and (p.get("_r") or 0) > 2.5
            and not re.search(r"beach|promenade|boat|cruise|light|musical|fountain", p.get("name") or "", re.I)):
        return False  # an out-of-town reservoir after dark is just a dark road (Kamraj Sagar at 8 PM)
    if not tags & {"water", "market", "culture", "sightseeing"}:
        return False
    w = p.get("_win") or []
    return not w or any(c >= 19.5 for _, c in w)


def _day_title(items: list[dict]) -> str:
    tags = [t for it in items for t in it.get("tags", [])]
    names = {"waterfall": "Waterfalls", "viewpoint": "Viewpoints", "trek": "Treks", "wildlife": "Wild side", "water": "Lakes & water",
             "culture": "Heritage", "nature": "Green escapes", "market": "Local life", "experience": "Experiences", "sightseeing": "Highlights"}
    top = []
    for t in tags:
        if names.get(t) and names[t] not in top:
            top.append(names[t])
        if len(top) == 2:
            break
    return " & ".join(top) if top else "Exploring"


# day-grouping strategy (tuned on saved trips with a scoring harness: places kept vs km, empty and zig-zag days)
# 2026-12-25 on 6 saved trips: units + jump = 480 vs 450 for the old sweep; town and capacity made it worse
PLAN_OPTS = {"units": True, "town": False, "capacity": False, "jump": True, "coherent": True}


class ItineraryArchitect(Agent):
    name = "itinerary"
    title = "Itinerary Architect"
    emoji = "🗺️"
    description = "Clusters places by geography, sequences each day, times it with daylight and meals."

    async def run(self, ctx: TripContext, **kw) -> dict:
        trip = ctx.trip
        days = int(trip["days"])
        start = date.fromisoformat(trip["start_date"])
        d = trip["destination"]
        base = (d["lat"], d["lon"])
        hill = any(k in (d.get("display_name", "") + d.get("summary", "")).lower() for k in ("hill", "ghat", "wayanad", "coorg", "ooty", "munnar", "himachal", "uttarakhand", "sikkim", "darjeeling", "kodai"))
        speed = 32 if hill else 42

        # weather for the window (also used by style/packing)
        wx = await weather_tool.forecast(d["lat"], d["lon"], start, days)
        trip["weather"] = wx
        sunrise = 6.3
        sunset = 18.2
        if wx.get("sunrise"):
            hh, mm = wx["sunrise"].split(":")
            sunrise = int(hh) + int(mm) / 60
        if wx.get("sunset"):
            hh, mm = wx["sunset"].split(":")
            sunset = int(hh) + int(mm) / 60

        win = trip.get("itinerary_window") or {}
        arr_win = win.get("arrive_h")
        leave_win = win.get("leave_h")

        pool = [p for p in trip["places"] if not p.get("closed_season") and not p.get("multi_day") and (p.get("score") or 0) >= 5.0 and not p.get("kind")]
        dining = [p for p in trip["places"] if p.get("kind") == "dining" and not p.get("closed_season")]
        nightlife = [p for p in trip["places"] if p.get("kind") == "night" and not p.get("closed_season")]
        month_i = start.month - 1
        multi_day = [p for p in trip["places"] if p.get("multi_day")]
        big = re.compile(r"valley|lake|\btso\b|pass\b|\bla$|national park|sanctuary|trek|island|reserve|glacier|range|peak", re.I)
        compact = []
        for p in pool:
            if not p.get("lat"):
                # location lookup failed: a temple/palace/museum/market in town is a short ride; a lake or valley could be 200 km away
                if big.search(p["name"]) or not set(p.get("tags") or []) & {"culture", "market", "sightseeing", "experience"}:
                    continue
                p["lat"], p["lon"], p["approx_location"] = base[0], base[1], True
            compact.append(p)
        pool = compact
        elevation = (wx or {}).get("elevation") or 0
        acclimatise = elevation >= 2800 and days >= 3
        pool.sort(key=lambda p: -(p.get("score") or 0))
        for p in pool:
            p["_bearing"] = bearing_deg(base[0], base[1], p["lat"], p["lon"])
            p["_hours"] = float(p.get("hours") or 2.0)
            p["_r"] = haversine_km(base[0], base[1], p["lat"], p["lon"])
            p["_win"] = _windows_for(p.get("timings"), month_i)
            if p["_win"] and sum(c - o for o, c in p["_win"]) < min(1.0, p["_hours"] * 0.5):
                p["_win"] = []  # "inner chamber meditation 9:35-10:05" is one event's slot, not the opening hours
            if not p["_win"] and re.search(r"cruise", p["name"], re.I):
                p["_win"] = [(17.0, 20.5)]  # river cruises sail around sunset
            if re.search(r"\b(aarti|aarthi|arati)\b", p["name"], re.I):
                p["_win"] = [(sunset + 0.25, sunset + 2.0)]  # the river aarti starts soon after sunset and is over in under an hour
            if not p["_win"]:
                p["_win"] = _default_window(p, sunrise, sunset)
            p["_closed"] = _closed_days(p)
            p["_late"] = _late(p)
            if not p["_late"]:
                p["_win"] = _daylight_cap(p, p["_win"], sunrise, sunset)
            p["_rf"] = 1.3
        far = [p for p in pool if p["_r"] > 12]

        async def _road(p: dict) -> None:
            try:
                rd = await routing.drive(base[0], base[1], p["lat"], p["lon"], hilly=hill)
                if rd and rd.get("km") and rd.get("source") == "osrm":
                    p["_rf"] = round(min(3.0, max(1.3, rd["km"] / max(p["_r"], 1.0))), 2)
            except Exception:  # noqa: BLE001 - routing is a refinement only
                pass

        if far:
            await asyncio.gather(*[_road(p) for p in far[:20]])
        n_target = min(len(pool), int(round(days * 3.6)) + 1)
        chosen = pool[:n_target]
        leftover = pool[n_target:]
        if PLAN_OPTS.get("companions", True):
            # a short stop right next to a chosen one comes along (Dhamek Stupa beside the Sarnath museum)
            for q in list(leftover):
                if q["_hours"] <= 1.0 and (q.get("score") or 0) >= 5.5 and any(
                        haversine_km(q["lat"], q["lon"], c["lat"], c["lon"]) <= 0.4 for c in chosen):
                    chosen.append(q)
                    leftover.remove(q)

        # places a short walk/ride apart (Old Goa's churches, Leh's palace and stupa) travel as one unit, so a
        # day never visits half a cluster and comes back for the rest tomorrow
        # in-town places (within ~4 km) fit on any day: they don't steer the sweep, they top up the lightest days
        town = [p for p in chosen if p["_r"] <= 4.0] if PLAN_OPTS["town"] and len(chosen) > days * 2 else []
        units: list[list[dict]] = []
        for p in sorted([q for q in chosen if not any(q is t_ for t_ in town)], key=lambda p: p["_r"]):
            near = [u for u in units if PLAN_OPTS["units"] and any(haversine_km(p["lat"], p["lon"], q["lat"], q["lon"]) <= 1.5 for q in u)]
            if near:
                merged = [q for u in near for q in u] + [p]
                units = [u for u in units if not any(u is n for n in near)] + [merged]
            else:
                units.append([p])

        def unit_load(u: list[dict]) -> float:
            r = min(q["_r"] for q in u)
            rf = max(q["_rf"] for q in u)
            return sum(q["_hours"] for q in u) + 0.25 * (len(u) - 1) + r * rf / 1.3 * 2 / speed

        total_load = sum(unit_load(u) for u in units) or 1
        per = total_load / days
        # a unit too big for one day is split back into single places
        flat: list[list[dict]] = []
        for u in units:
            flat.extend([[q] for q in u] if len(u) > 1 and unit_load(u) > per * 1.3 else [u])
        units = flat

        def ubear(u: list[dict]) -> float:
            lat = sum(q["lat"] for q in u) / len(u)
            lon = sum(q["lon"] for q in u) / len(u)
            return bearing_deg(base[0], base[1], lat, lon)

        # angular sweep of the units around the base, cut at the widest empty sector, then split into
        # `days` contiguous groups balanced by load
        units.sort(key=ubear)
        if len(units) > 1:
            gaps = [((ubear(units[(i + 1) % len(units)]) - ubear(units[i])) % 360, i) for i in range(len(units))]
            _, cut = max(gaps)
            units = units[cut + 1 :] + units[: cut + 1]
        # hours each day really has: the arrival day starts late, the last day ends at the journey home
        ns_ = max(sunrise + 2.0, 8.5)

        def cap_of(di: int) -> float:
            if di == 0 and acclimatise:
                return 0.0
            t0 = ns_ + (1.0 if di == 0 and arr_win is None else 0.0)
            if di == 0 and arr_win is not None:
                t0 = max(ns_ - 0.5, arr_win + 1.5)
            end = sunset + 0.75
            if di == days - 1 and days > 1:
                end = min(end, leave_win - 0.75) if leave_win is not None else 14.0
            return max(0.5, end - t0 - 1.25)  # minus meals and breaks

        caps = [cap_of(i) for i in range(days)] if PLAN_OPTS["capacity"] else [0.0 if (i == 0 and acclimatise) else 8.0 for i in range(days)]
        active = [i for i in range(days) if caps[i] > 0.25] or [days - 1]
        n_groups = len(active)
        per = total_load / n_groups
        gs: list[list[dict]] = [[] for _ in range(n_groups)]
        gi = 0
        acc = 0.0
        prev_b = None
        for u in units:
            load = unit_load(u)
            b = ubear(u)
            jump = PLAN_OPTS["jump"] and prev_b is not None and min((b - prev_b) % 360, (prev_b - b) % 360) > 75
            if gi < n_groups - 1 and gs[gi] and (acc + load > per * 1.15 or (jump and acc >= per * 0.4)):
                gi += 1  # full, or the next unit is off in another direction (south Goa after the Aguada coast)
                acc = 0.0
            gs[gi].extend(u)
            acc += load
            prev_b = b
        # the lightest group goes to the shortest day
        gload = [sum(q["_hours"] for q in g) + 2 * max([q["_r"] for q in g] or [0]) / speed for g in gs]
        groups: list[list[dict]] = [[] for _ in range(days)]
        if PLAN_OPTS["capacity"]:
            for k, di_ in zip(sorted(range(n_groups), key=lambda k: gload[k]), sorted(active, key=lambda i: caps[i])):
                groups[di_] = gs[k]
        else:
            for k, di_ in enumerate(active):
                groups[di_] = gs[k]
        loads = [sum(unit_load([q]) for q in g) for g in groups]
        for p in sorted(town, key=lambda p: -p["_hours"]):
            di_ = max(active, key=lambda i: (caps[i] - loads[i], -i))  # the day with the most room left
            groups[di_].append(p)
            loads[di_] += p["_hours"] + 0.3

        def nn_order(items: list[dict]) -> list[dict]:
            if not items:
                return []
            rem = items[:]
            cur = base
            out = []
            # morning-only places, early-closing places and long treks go first
            def early_key(p):
                w = p["_win"]
                closes = w[0][1] if w else 24
                return closes if (closes <= 14.5 or ("trek" in p.get("tags", []) and p["_hours"] >= 3)) and len(w) <= 1 else None
            late = [p for p in rem if p.get("_late") and early_key(p) is None]
            if len(late) < len(rem):
                for p in late:
                    rem.remove(p)
            else:
                late = []
            early = [p for p in rem if early_key(p) is not None]
            if early:
                first = min(early, key=lambda p: (early_key(p), -p["_hours"]))
                rem.remove(first)
                out.append(first)
                cur = (first["lat"], first["lon"])
            while rem:
                nxt = min(rem, key=lambda p: haversine_km(cur[0], cur[1], p["lat"], p["lon"]))
                rem.remove(nxt)
                out.append(nxt)
                cur = (nxt["lat"], nxt["lon"])
            while late:
                nxt = min(late, key=lambda p: haversine_km(cur[0], cur[1], p["lat"], p["lon"]))
                late.remove(nxt)
                out.append(nxt)
                cur = (nxt["lat"], nxt["lon"])
            return out

        normal_start = max(sunrise + 2.0, 8.5)

        def day_bounds(di: int) -> tuple[float, float]:
            is_first, is_last = di == 0, di == days - 1
            t0 = normal_start + (1.0 if is_first and arr_win is None else 0.0)
            if is_first and arr_win is not None:
                t0 = max(normal_start - 0.5, arr_win + 1.5)
            if is_first and acclimatise:
                t0 = 23.0  # high altitude: day 1 is for rest; nothing gets scheduled
            end = sunset + 0.75
            if is_last:
                if leave_win is not None:
                    end = min(end, leave_win - 0.75)
                elif days > 1:
                    end = 14.0
            return t0, end

        def simulate(items: list[dict], di: int) -> dict:
            t, end_limit = day_bounds(di)
            cur = base
            cur_rf = 1.3
            plan: list[dict] = []
            km = 0.0
            lunch_done = False
            idle = 0.0
            dropped: list[dict] = []
            done: list[dict] = []
            queue = list(items)
            deferred: list[dict] = []
            while queue or deferred:
                late_pass = not queue
                if late_pass:
                    # second chance for places that needed a long wait (afternoon-only windows etc.)
                    deferred.sort(key=lambda p: min([o for o, c in p["_win"] if o >= t - 0.01] or [99]))
                    queue, deferred = deferred, []
                p = queue.pop(0)
                if (start + timedelta(days=di)).weekday() in (p.get("_closed") or ()):
                    dropped.append(p)  # weekly holiday: the repair pass moves it to another day
                    continue
                dist = haversine_km(cur[0], cur[1], p["lat"], p["lon"]) * max(p["_rf"], cur_rf)
                if p.get("approx_location"):
                    dist = max(dist, 8.0)
                tmin = dist / speed * 60 + 8
                arrive = t + tmin / 60
                start_at = _fit_window(arrive, p["_hours"], p["_win"])
                if start_at is None:
                    dropped.append(p)
                    continue
                if start_at - arrive > 1.0 and not late_pass:
                    deferred.append(p)  # don't idle for hours; try it after the others
                    continue
                def late_target(sa: float) -> float:
                    """Sunset spot as the day's last stop: time it to end around sunset (free time before)."""
                    if not (p.get("_late") and not queue and not deferred and p["_r"] <= 15):
                        return sa
                    w_close = max([c for o, c in p["_win"]] or [24.0])
                    target_end = min(sunset + 0.15, w_close)
                    target_start = target_end - min(p["_hours"], 1.5)
                    if target_start - sa >= 0.5 and target_start <= end_limit + (2.5 if _evening_ok(p) else 0):
                        return target_start
                    return sa
                start_at = late_target(start_at)  # provisional, so lunch lands before a late stop
                # lunch when the day crosses ~1 PM: between the previous stop and this one
                lunch_item = None
                t_before = t
                if not lunch_done and t <= 14.5 and (start_at >= 13.0 or start_at + p["_hours"] >= 14.5):
                    lunch_at = max(t, 12.5) if t <= 14.0 else t
                    lunch_item = {"kind": "meal", "time": _fmt(lunch_at), "title": "Lunch", "detail": "Keep it light if a trek follows; local meals ₹120–250 pp", "hours": 0.75, "_h": lunch_at}
                    t = max(t, lunch_at + 0.75)
                    arrive = t + tmin / 60
                    start_at = _fit_window(arrive, p["_hours"], p["_win"])
                    if start_at is None:
                        t = t_before
                        dropped.append(p)
                        continue
                real_start = _fit_window(t + tmin / 60, p["_hours"], p["_win"]) or start_at
                start_at = late_target(real_start)
                free_gap = max(0.0, start_at - (t + tmin / 60))  # waiting for a sunset slot or an opening time
                stay_h = p["_hours"]
                if p["_win"]:
                    close = next((c for o, c in p["_win"] if o <= start_at <= c), None)
                    if close is not None:
                        stay_h = min(stay_h, max(0.75, close - start_at))
                limit_p = end_limit
                if di != days - 1 and _evening_ok(p):
                    limit_p = max(end_limit, 20.5)  # beaches, promenades, markets, temples are lovely after dark
                leave = start_at + stay_h
                if leave > limit_p + 0.25:
                    shortest = max(0.75, p["_hours"] * 0.6)  # a shorter visit beats skipping the place
                    if start_at + shortest <= limit_p + 0.25:
                        stay_h = limit_p + 0.25 - start_at
                        leave = start_at + stay_h
                back_h = haversine_km(p["lat"], p["lon"], base[0], base[1]) * p["_rf"] / speed
                if p["_r"] > 10 and leave + back_h > sunset + 0.5:
                    # far from base: be back by ~30 min after sunset (unlit ghat/forest roads on a rented scooty)
                    latest = sunset + 0.5 - back_h
                    if latest - start_at >= max(0.75, p["_hours"] * 0.6):
                        stay_h = latest - start_at
                        leave = latest
                    else:
                        t = t_before
                        dropped.append(p)
                        continue
                # last day: be back at the stay (bags, checkout) before it is time to leave for the journey home
                last_cap = (leave_win - 0.25) if (di == days - 1 and leave_win is not None) else 99.0
                if leave > limit_p + 0.25 or leave + back_h > min(max(limit_p, sunset) + 1.25, last_cap):
                    t = t_before
                    dropped.append(p)
                    continue
                if lunch_item:
                    plan.append(lunch_item)
                    lunch_done = True
                idle += free_gap
                if free_gap >= 1.25:
                    gap_at = start_at - free_gap
                    plan.append({"kind": "note", "time": _fmt(gap_at), "_h": gap_at + 0.001, "title": "Free time",
                                 "detail": (f"Rest, café or a stroll; head to {p['name']} for the sunset light." if p.get("_late") else f"Rest at your stay or a café; {p['name']} opens at {_fmt(start_at)}."), "hours": round(free_gap, 2)})
                plan.append(
                    {
                        "kind": "place",
                        "time": _fmt(start_at),
                        "end": _fmt(leave),
                        "_h": start_at,
                        "title": p["name"],
                        "hours": round(stay_h, 2),
                        "travel_min": int(tmin),
                        "km": round(dist, 1),
                        "tags": p.get("tags", []),
                        "score": p.get("score"),
                        "why": p.get("why") or p.get("description", "")[:150],
                        "timings": p.get("timings"),
                        "entry_fee": p.get("entry_fee"),
                        "entry_fee_inr": p.get("entry_fee_inr"),
                        "extra": fares_tool.place_extra(p["name"], int(trip.get("travellers") or 1), int(trip.get("days") or 1)),
                        "best_time": p.get("best_time"),
                        "season_note": p.get("season_note"),
                        "image": p.get("image"),
                        "lat": p["lat"],
                        "lon": p["lon"],
                        "url": p.get("url"),
                        "golden_hour": leave >= sunset - 1.5 and any(tg in p.get("tags", []) for tg in ("viewpoint", "water")),
                    }
                )
                done.append(p)
                km += dist
                t = leave
                cur = (p["lat"], p["lon"])
                cur_rf = p["_rf"]
            back = haversine_km(cur[0], cur[1], base[0], base[1]) * cur_rf
            km += back
            t += back / speed
            late_pen = sum(1 for x, it_ in zip(done, [i for i in plan if i["kind"] == "place"]) if x.get("_late") and it_["_h"] + it_["hours"] < sunset - 2.5)
            idle += max(0.0, (sunset - 1.0 if di != days - 1 else 15.0) - t)
            return {"plan": plan, "km": km, "t": t, "dropped": dropped, "done": done, "lunch": lunch_done, "late_pen": late_pen, "idle": idle}

        results = [simulate(nn_order(groups[di]), di) for di in range(days)]

        # repair: move dropped / unchosen good places into any day that can still take them
        def centroid_dist(di: int, p: dict) -> float:
            g = results[di]["done"]
            if not g:
                return p["_r"]
            la = sum(x["lat"] for x in g) / len(g)
            lo = sum(x["lon"] for x in g) / len(g)
            return haversine_km(la, lo, p["lat"], p["lon"])

        pending = [p for r in results for p in r["dropped"]] + [p for p in leftover if (p.get("score") or 0) >= 6.5]
        pending.sort(key=lambda p: -(p.get("score") or 0))
        optional: list[dict] = []
        def best_insert(di: int, cur_items: list[dict], p: dict) -> dict | None:
            """Try the nearest-neighbour order and every insertion position; keep the shortest plan that drops nothing."""
            orders = [nn_order(cur_items + [p])]
            for pos in range(len(cur_items) + 1):
                orders.append(cur_items[:pos] + [p] + cur_items[pos:])
            best = None
            for order in orders:
                r = simulate(order, di)
                if not r["dropped"] and (best is None or r["km"] + 25 * r["late_pen"] + 4 * r["idle"] < best["km"] + 25 * best["late_pen"] + 4 * best["idle"]):
                    best = r
            return best

        rescued = {id(p) for r in results for p in r["dropped"]}

        def off_course(di: int, p: dict) -> bool:
            """An extra south-Goa beach doesn't belong on the north-Goa forts day: it stays optional instead.
            (Places the first pass had to drop are still rescued into any day that fits.)"""
            return PLAN_OPTS["coherent"] and id(p) not in rescued and bool(results[di]["done"]) and centroid_dist(di, p) > 18 and p["_r"] > 8

        def mate_days(p: dict) -> list[int]:
            """Days that already visit a place a short walk from an out-of-town p: p belongs there or nowhere
            (in town everything is near something, so town places may go on any day)."""
            if p["_r"] <= 4.0:
                return []
            return [di for di in range(days) if any(haversine_km(p["lat"], p["lon"], x["lat"], x["lon"]) <= 1.5 for x in results[di]["done"])]

        for p in pending:
            placed = False
            md = mate_days(p)
            for di in sorted(range(days), key=lambda d_: centroid_dist(d_, p)):
                if off_course(di, p) or (md and di not in md):
                    continue
                r = best_insert(di, results[di]["done"], p)
                if r is not None:
                    results[di] = r
                    placed = True
                    break
            if not placed and (p.get("score") or 0) >= 7.5:
                # swap out a clearly weaker place if that makes room
                for di in sorted(range(days), key=lambda d_: centroid_dist(d_, p)):
                    if md and di not in md:
                        continue
                    weak = [x for x in results[di]["done"] if (x.get("score") or 0) <= (p.get("score") or 0) - 0.3]
                    for w in sorted(weak, key=lambda x: x.get("score") or 0)[:4]:  # weakest first; the weakest may not free enough time
                        r = best_insert(di, [x for x in results[di]["done"] if x is not w], p)
                        if r is not None:
                            results[di] = r
                            optional.append(w)
                            placed = True
                            break
                    if placed:
                        break
            if not placed:
                optional.append(p)
        # idle afternoons (day ends before ~3:30 PM): add decent leftovers that fit without dropping anything
        spare_pool = [p for p in pool if id(p) not in {id(x) for r in results for x in r["done"]} and (p.get("score") or 0) >= 5.0]
        for di in range(days):
            if di == days - 1 or (di == 0 and acclimatise):
                continue
            for p in sorted(spare_pool, key=lambda p: (centroid_dist(di, p), -(p.get("score") or 0))):
                if results[di]["idle"] < 1.25:
                    break
                if id(p) in {id(x) for r in results for x in r["done"]} or off_course(di, p):
                    continue
                r = best_insert(di, results[di]["done"], p)
                if r is not None:
                    results[di] = r
        # rebalance: near-town places (Mall Road, a temple 2 km away) fit any day. Move them from the last day
        # (which also has checkout) or from packed days into days that would otherwise end with a free afternoon.
        for di in range(days):
            if di == days - 1 or (di == 0 and acclimatise):
                continue
            for _ in range(4):
                if results[di]["idle"] < 2.0:
                    break
                moved = False
                donors = sorted((d_ for d_ in range(days) if d_ != di and len(results[d_]["done"]) >= 2),
                                key=lambda d_: (0 if d_ == days - 1 else 1, results[d_]["idle"]))
                for dj in donors:
                    if dj != days - 1 and results[dj]["idle"] >= results[di]["idle"] - 1.5:
                        continue
                    for p in sorted(results[dj]["done"], key=lambda x: x["_r"]):
                        if p["_r"] > 6:
                            continue
                        r_new = best_insert(di, results[di]["done"], p)
                        if r_new is None:
                            continue
                        r_old = simulate(nn_order([x for x in results[dj]["done"] if x is not p]), dj)
                        if r_old["dropped"] or (dj != days - 1 and r_old["idle"] > results[di]["idle"] - 0.5):
                            continue  # only moves that even the days out, not ones that just shift the gap
                        results[di], results[dj] = r_new, r_old
                        moved = True
                        break
                    if moved:
                        break
                if not moved:
                    break
        scheduled = {id(x) for r in results for x in r["done"]}
        seen_ids: set[int] = set()
        opt2 = []
        for p in optional:
            if id(p) not in scheduled and id(p) not in seen_ids:
                seen_ids.add(id(p))
                opt2.append(p)
        optional = opt2
        leftover = [p for p in leftover if id(p) not in scheduled and id(p) not in seen_ids]

        itinerary_days = []
        total_km = 0.0
        for di in range(days):
            r = results[di]
            day_date = start + timedelta(days=di)
            is_first, is_last = di == 0, di == days - 1
            t0, end_limit = day_bounds(di)
            plan = r["plan"]
            wxd = next((w for w in wx.get("days", []) if w["date"] == day_date.isoformat()), None)
            if t0 - 1.0 <= 10.5:
                plan.insert(0, {"kind": "meal", "time": _fmt(t0 - 1.0), "_h": t0 - 1.0, "title": "Breakfast", "detail": "Local breakfast near your stay (₹80–150 pp)", "hours": 0.75})
            t = r["t"]
            if not r["lunch"] and t >= 12.5 and t0 <= 13.5:
                lt = min(max(t, 13.0), 15.0)
                plan.append({"kind": "meal", "time": _fmt(lt), "_h": lt, "title": "Lunch", "detail": "Near your last stop or back at base", "hours": 0.75})
                t = max(t, lt + 0.75)
            if not is_last and t < 16.0 and any(x["kind"] == "place" for x in plan):
                plan.append({"kind": "note", "time": _fmt(t + 0.25), "_h": t + 0.25, "title": "Free afternoon",
                             "detail": "Nothing booked: rest, café-hop or stroll the market — or add a nearby spot from the Places list.", "hours": 0})
            if not is_last:
                plan.append({"kind": "meal", "time": _fmt(max(t + 0.5, 19.5)), "_h": max(t + 0.5, 19.5), "title": "Dinner", "detail": "Try the local speciality tonight (see Food)", "hours": 1.0})
            else:
                out_h = leave_win if leave_win is not None else max(t, 14.0)
                if out_h >= 15.5:
                    first_out = min([x["_h"] for x in plan if x["kind"] == "place"] + [11.0])
                    co = max(t0 - 0.75, min(11.0, first_out - 0.15))
                    plan.append({"kind": "note", "time": _fmt(co), "_h": co, "title": "Check out, leave bags at the desk", "detail": "Most stays hold luggage until evening; ask at check-in.", "hours": 0})
                    if out_h >= 20.0 and t <= out_h - 1.5:
                        dn = max(t + 0.5, min(19.5, out_h - 1.25))
                        plan.append({"kind": "meal", "time": _fmt(dn), "_h": dn, "title": "Dinner", "detail": "Early dinner before you head out (see Food)", "hours": 1.0})
                    plan.append({"kind": "note", "time": _fmt(out_h), "_h": out_h, "title": "Leave for the return journey", "detail": "Pick up your bags and head out; see Transport for the exact connection."})
                else:
                    plan.append({"kind": "note", "time": _fmt(out_h), "_h": out_h, "title": "Check out & head back", "detail": "Leave buffer for the return journey; see Transport for timings."})
            if is_first:
                a_h = arr_win if arr_win is not None else max(sunrise, min(t0, normal_start + 1.0) - 2.5)
                early_arr = a_h < 11.5
                plan.insert(0, {"kind": "note", "time": _fmt(a_h), "_h": a_h - 0.01, "title": "Arrive" + (", drop bags & freshen up" if early_arr else " & check in"),
                                "detail": ("Check-in is usually 12 PM; ask for early check-in or use the stay's washroom, leave bags, pick up the rental and head out." if early_arr else "Check in, pick up the rental, then head out.")})
                if acclimatise:
                    plan.append({"kind": "note", "time": _fmt(a_h + 1.0), "_h": a_h + 1.0, "title": "Acclimatise: rest today",
                                 "detail": f"You are at about {int(elevation)} m. Rest, drink plenty of water, no alcohol, and only a short gentle walk. Altitude sickness is the biggest risk here."})
            plan.sort(key=lambda x: x.get("_h", 0))
            for x in plan:
                x.pop("_h", None)
            total_km += r["km"]
            itinerary_days.append(
                {
                    "day": di + 1,
                    "date": day_date.isoformat(),
                    "weekday": day_date.strftime("%A"),
                    "title": _day_title(r["done"]),
                    "items": plan,
                    "km": round(r["km"]),
                    "places": len(r["done"]),
                    "sunrise": wxd["sunrise"] if wxd else _fmt(sunrise),
                    "sunset": wxd["sunset"] if wxd else _fmt(sunset),
                    "weather": wxd,
                }
            )
        # restaurants become dinner ideas, clubs/pubs an after-dinner option (never daytime stops)
        def _near_day(p: dict, allowed: list[int]) -> int | None:
            if not allowed:
                return None
            if not p.get("lat"):
                return allowed[0]
            return min(allowed, key=lambda di: centroid_dist(di, dict(p, _r=haversine_km(base[0], base[1], p["lat"], p["lon"]))))
        nights_ok = [di for di in range(days) if di != days - 1 or (leave_win or 0) >= 23.5]
        used_dinner: set[int] = set()
        for p in sorted(dining, key=lambda p: -(p.get("score") or 0))[:days]:
            di = _near_day(p, [x for x in range(days) if x not in used_dinner and (x != days - 1)])
            if di is None:
                break
            used_dinner.add(di)
            for it_ in itinerary_days[di]["items"]:
                if it_["kind"] == "meal" and it_["title"] == "Dinner":
                    cost = re.search(r"cost for two[^\d]*([\d,]+)", (p.get("entry_fee") or ""), re.I)
                    it_["title"] = f"Dinner at {p['name']}"
                    it_["detail"] = (p.get("why") or "Well reviewed")[:120] + (f" · about ₹{cost.group(1)} for two" if cost else "")
                    it_["place"] = {"name": p["name"], "lat": p.get("lat"), "lon": p.get("lon"), "url": p.get("url")}
        used_night: set[int] = set()
        for p in sorted(nightlife, key=lambda p: -(p.get("score") or 0)):
            di = _near_day(p, [x for x in nights_ok if x not in used_night])
            if di is None:
                break
            used_night.add(di)
            items = itinerary_days[di]["items"]
            din = next((i for i in items if i["kind"] == "meal" and i["title"].startswith("Dinner")), None)
            w = _windows(p.get("timings"))
            go = max(21.0, (w[0][0] if w else 21.0))
            items.append({"kind": "night", "time": _fmt(go), "title": f"Night out (optional): {p['name']}",
                          "detail": ((p.get("why") or "")[:110] + (f" · open {p['timings']}" if p.get("timings") else "")).strip(" ·")
                          + " · Book a cab back; don't ride after drinks.", "hours": 2.0, "tags": p.get("tags", []), "image": p.get("image"),
                          "lat": p.get("lat"), "lon": p.get("lon"), "url": p.get("url"), "optional": True})
        # rainy-day plan B: swap exposed stops for covered ones when rain is likely
        used = {i["title"] for dd in itinerary_days for i in dd["items"] if i["kind"] == "place"}
        OUT = {"viewpoint", "water", "trek", "nature", "beach", "adventure", "wildlife"}
        IN = {"culture", "market", "museum", "temple", "food", "experience", "heritage", "shopping"}
        spare = [p for p in pool if p["name"] not in used and set(p.get("tags") or []) & IN and not set(p.get("tags") or []) & OUT]
        for dd in itinerary_days:
            w = dd.get("weather") or {}
            prob, mm = w.get("rain_prob"), w.get("rain_mm") or 0
            if not ((prob is not None and prob >= 60) or mm >= 8):
                continue
            exposed = [i["title"] for i in dd["items"] if i["kind"] == "place" and set(i.get("tags") or []) & OUT and not set(i.get("tags") or []) & IN]
            covered_today = [i["title"] for i in dd["items"] if i["kind"] == "place" and set(i.get("tags") or []) & IN]
            alts = [p["name"] for p in sorted(spare, key=lambda p: -(p.get("score") or 0))[:3]]
            snow = (w.get("tmax") is not None and w["tmax"] <= 4)
            dd["rain_plan"] = {
                "chance": prob, "mm": round(mm, 1), "swap_out": exposed[:3], "indoor": alts, "keep": covered_today[:3],
                "tip": ("Snow or sleet likely: roads to high points may shut; carry chains/4x4 taxi numbers, start late morning when roads are cleared, and keep a warm indoor option."
                        if snow else "Heavy rain likely: do the covered stops first, keep viewpoints for a dry window, and skip trails/rocky beaches."
                        if mm >= 15 else "Showers likely: carry a poncho, start early, and hold the viewpoints until it clears."),
                "snow": snow,
            }
        for p in pool:
            for k in ("_bearing", "_hours", "_r", "_win", "_closed", "_late", "_rf"):
                p.pop(k, None)

        it = {
            "days": itinerary_days,
            "total_km": round(total_km),
            "optional": [{"name": p["name"], "why": p.get("why"), "score": p.get("score"), "image": p.get("image")} for p in (optional + leftover)[:10]],
            "window": {"arrive_h": arr_win, "leave_h": leave_win},
            "multi_day": [{"name": p["name"], "why": p.get("why") or p.get("description", "")[:140], "time_required": p.get("time_required"), "image": p.get("image")} for p in multi_day],
            "speed_assumed_kmh": speed,
        }
        # LLM polish: titles, one-line story, photo moment per day
        brief = "\n".join(
            f"Day {dd['day']} ({dd['weekday']}): " + ", ".join(i["title"] for i in dd["items"] if i["kind"] == "place") for dd in itinerary_days
        )
        j = await self.ask(
            "You write short, vivid, practical itinerary copy for Indian trips. No fluff.",
            f"Destination {d['name']}. Weather {wx.get('summary','?')}.\n{brief}\n"
            "Return JSON {\"days\":[{\"day\":1,\"title\":str<=28 (a theme, not a list of places),\"story\":str<=160,\"photo_moment\":str<=90,\"pro_tip\":str<=120}]}",
            tier="fast",
            max_tokens=900,
        )
        if j and isinstance(j.get("days"), list):
            for row in j["days"]:
                try:
                    dd = itinerary_days[int(row["day"]) - 1]
                except Exception:  # noqa: BLE001
                    continue
                if row.get("title"):
                    title = str(row["title"]).strip()
                    dd["title"] = title if len(title) <= 44 else title[:42].rsplit(" ", 1)[0] + "…"
                dd["story"] = row.get("story")
                dd["photo_moment"] = row.get("photo_moment")
                dd["pro_tip"] = row.get("pro_tip")
        trip["itinerary"] = it
        trip["end_date"] = (start + timedelta(days=days - 1)).isoformat()
        trip["nights"] = max(0, days - 1)
        ctx.log(self.name, f"{days} days, {sum(dd['places'] for dd in itinerary_days)} places, ~{it['total_km']} km local")
        ctx.save()
        return it


class BudgetAllocator(Agent):
    name = "budget"
    title = "Budget Allocator"
    emoji = "💰"
    description = "Splits the budget across travel, stay, food, local and shopping, and checks it is realistic."

    async def run(self, ctx: TripContext, **kw) -> dict:
        trip = ctx.trip
        budget = float(trip["budget"])
        n = int(trip.get("travellers") or 1)
        days = int(trip.get("days") or 3)
        nights = int(trip.get("nights") if trip.get("nights") is not None else max(0, days - 1))
        km = float(trip.get("crow_km") or 300)
        dest = trip["destination"]["name"]
        style = travel_style(trip)

        # 1) what each category realistically costs at minimum for this trip
        petrol = (await fares_tool.fuel_price(trip["destination"].get("state"))).get("petrol", 102)
        road_km = km * 1.25
        # season / weekend / holiday multipliers for these dates + live web prices
        try:
            await pricing_tool.ensure(trip)
            mk = await pricing_tool.market(trip)
        except Exception as exc:  # noqa: BLE001
            ctx.log(self.name, f"Live prices unavailable ({type(exc).__name__}); using season models", level="warn")
            mk = {}
        M, LM = (lambda k: pricing_tool.mult(trip, k)), (lambda k: pricing_tool.live_mult(trip, k))
        okey = f"{trip['origin'].get('city','o')}>{dest}"
        if km < 900:
            bmk = mk.get("bus")
            bm = (LM("bus_out") + LM("bus_ret")) / 2 if bmk else (M("bus_out") + M("bus_ret")) / 2
            cheapest_bus = min(b["fare"] for b in fares_tool.bus_fares(road_km, okey, mult=bm, market=bmk))
        else:
            cheapest_bus = None
        days_ahead = (date.fromisoformat(trip["start_date"]) - date.today()).days if trip.get("start_date") else 20
        fl_mk = ((mk.get("flight") or {}).get("out")) if mk.get("flight") else None
        fl = fares_tool.flight_fare(km, days_ahead, "o", dest, mult=(LM("flight_out") if fl_mk else M("flight_out")), market=fl_mk)
        min_travel = (cheapest_bus or fl["fare"]) * 2 * n + 300 * n
        tiers_live = pricing_tool.hotel_tiers(trip)
        if nights:
            if n <= 2 or not tiers_live.get("budget"):
                min_stay = fares_tool.stay_cost("hostel" if n <= 2 else "budget", nights, n, dest, mult=M("stay"))["total"]
            else:
                min_stay = fares_tool.stay_cost("budget", nights, n, dest, mult=LM("stay"), live_per_night=tiers_live["budget"]["median"])["total"]
        else:
            min_stay = 0
        min_food = fares_tool.food_cost("budget", days, n, dest, mult=M("food"))["total"]
        lp, _lb = pricing_tool.rental_live(trip, "scooty")
        min_local = fares_tool.rental_cost("scooty", days, 60 * days, petrol, dest, mult=1.0 if lp else M("rental"), live_per_day=lp)["total"] * max(1, math.ceil(n / 2)) + 100 * days * n
        min_total = int(min_travel + min_stay + min_food + min_local)
        mins = {"travel": min_travel, "stay": min_stay, "food": min_food, "local": min_local}

        # 2) spread whatever is above the minimum by travel style
        weights = {
            "budget": {"travel": 0.10, "stay": 0.22, "food": 0.18, "local": 0.10, "shopping": 0.15, "buffer": 0.25},
            "balanced": {"travel": 0.18, "stay": 0.32, "food": 0.18, "local": 0.08, "shopping": 0.12, "buffer": 0.12},
            "comfort": {"travel": 0.25, "stay": 0.38, "food": 0.17, "local": 0.06, "shopping": 0.08, "buffer": 0.06},
        }.get(style, {})
        if not weights:
            weights = {"travel": 0.18, "stay": 0.32, "food": 0.18, "local": 0.08, "shopping": 0.12, "buffer": 0.12}
        if not nights:
            weights["stay"] = 0.0
        ws = sum(weights.values())
        weights = {k: v / ws for k, v in weights.items()}
        if budget >= min_total * 1.05:
            surplus = budget - min_total
            raw = {k: mins.get(k, 0) + surplus * weights[k] for k in weights}
        else:
            # below the minimum: keep the same proportions as the minimums, with a thin buffer
            core = budget * 0.95
            raw = {k: (mins[k] / max(min_total, 1)) * core for k in mins}
            raw["shopping"] = budget * 0.02
            raw["buffer"] = budget * 0.03
        shares = {k: v / max(budget, 1) for k, v in raw.items()}
        # learned preference: if the user edited allocations before, lean a little towards it
        for k in shares:
            p = memory.prior("share", f"alloc:{k}")
            if p and p["n"] >= 2:
                shares[k] = 0.8 * shares[k] + 0.2 * p["value"]
        s_ = sum(shares.values())
        shares = {k: v / s_ for k, v in shares.items()}
        order = ["travel", "stay", "food", "local", "shopping", "buffer"]
        alloc = {k: inr(budget * shares.get(k, 0)) for k in order}
        alloc["buffer"] += int(budget) - sum(alloc.values())

        comfy_total = int(min_total * 1.9)
        if budget < min_total * 0.95:
            level = "tight"
        elif budget < comfy_total:
            level = "ok"
        else:
            level = "comfortable"
        notes = []
        if level == "tight":
            notes.append(f"Minimum realistic cost is about ₹{min_total:,} for {n} traveller(s). Expect compromises: non-AC bus, dorm/homestay, shared rental.")
            notes.append("Travel on weekdays and book the bus 5–7 days ahead to stay in range.")
        elif level == "ok":
            notes.append(f"Workable. Bare-minimum is ~₹{min_total:,}; your budget leaves ₹{int(budget - min_total):,} for comfort upgrades.")
        else:
            notes.append(f"Comfortable: you can upgrade to AC sleeper/3A and a mid-range resort (~₹{comfy_total:,} covers all that).")
        pr = trip.get("pricing") or {}
        if pr.get("level") == "peak" or pr.get("holidays") or pr.get("events"):
            notes.append("Your dates are in a pricey window (" + ", ".join(([pr.get("label")] if pr.get("level") == "peak" else []) + pr.get("holidays", []) + pr.get("events", [])) + "). Check the cheapest-dates strip to save.")
        elif pr.get("level") == "off":
            notes.append(f"Off-season dates: stays and rentals are cheaper than usual{' (but check what is shut)' if pr.get('mode') else ''}.")
        hints = {
            "travel": "To-and-fro intercity + last-mile cabs/Rapido + airport/stand transfers.",
            "stay": f"{nights} night(s). Rooms are per 2 people; dorms per person.",
            "food": f"{days} day(s) × {n} person(s). Street food days balance one nice dinner.",
            "local": "Scooty/bike rent, fuel, entry tickets, parking, guides/boat rides.",
            "shopping": "Spices, coffee, handicrafts, souvenirs—keep cash for small shops.",
            "buffer": "Unplanned: a tow, a missed bus, rain-day indoor activity.",
        }
        advice = {
            "level": level,
            "min_realistic": min_total,
            "comfortable_at": comfy_total,
            "per_person": int(budget / n),
            "per_person_day": int(budget / n / max(1, days)),
            "notes": notes,
            "hints": hints,
            "breakdown_min": {"travel": int(min_travel), "stay": int(min_stay), "food": int(min_food), "local": int(min_local)},
        }
        trip["allocation"] = alloc
        trip["allocation_auto"] = dict(alloc)
        trip["budget_advice"] = advice
        trip["price_outlook"] = pricing_tool.summary(trip)
        ctx.log(self.name, f"₹{int(budget):,} → travel {alloc['travel']:,} · stay {alloc['stay']:,} · food {alloc['food']:,} · local {alloc['local']:,} · shopping {alloc['shopping']:,} ({level})")
        ctx.save()
        return {"allocation": alloc, "advice": advice}
