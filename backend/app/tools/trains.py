"""Indian Railways data: stations, trains between stations, fares, availability, connecting routes.

Source: erail.in public endpoints (list + fares) and its availability cache. No keys needed.
"""
from __future__ import annotations

import asyncio
import collections
import json
import re
from datetime import date, datetime, timedelta
from functools import lru_cache

from ..config import DATA_DIR
from ..http import http
from .. import memory
from .geo import haversine_km

# erail's class-mask and fare-group order, verified against official IRCTC fares (Dec 2026):
# 0 1A, 1 2A, 2 3A, 3 CC, 4 FC, 5 SL, 6 2S, 7 3E, 8 GN (unreserved), 9 EA, 10 EC, 11 EV, 12 VC, 13 VS, 14 PC
CLASS_ORDER = ["1A", "2A", "3A", "CC", "FC", "SL", "2S", "3E", "GN", "EA", "EC", "EV", "VC", "VS", "PC"]
RESERVED = {"1A", "2A", "3A", "3E", "SL", "CC", "EC", "2S", "FC", "EA", "EV", "VC", "VS", "PC"}
CATERED = re.compile(r"shatabdi|rajdhani|duronto|vande|tejas|gatimaan|humsafar", re.I)
# fallback fare per class when erail's fare data is missing or belongs to another train (fit on official fares)
FARE_FIT = {"SL": (0.37, 142, 155), "3A": (0.99, 337, 420), "3E": (0.92, 310, 400), "2A": (1.44, 438, 560),
            "1A": (2.44, 707, 960), "CC": (1.20, 140, 300), "2S": (0.30, 60, 70), "EC": (2.30, 700, 900)}


def estimate_fare(cls: str, km: float | None) -> int | None:
    fit = FARE_FIT.get(cls)
    if not fit or not km:
        return None
    slope, base, floor = fit
    return int(round(max(floor, base + slope * km) / 5) * 5)
CLASS_LABEL = {
    "1A": "First AC", "2A": "AC 2 Tier", "3A": "AC 3 Tier", "3E": "AC 3 Economy", "SL": "Sleeper",
    "CC": "AC Chair Car", "2S": "Second Sitting", "EC": "Executive Chair", "FC": "First Class", "GN": "General",
    "EA": "Anubhuti", "VC": "Vistadome", "VS": "Vistadome NAC", "EV": "Exec Vistadome", "PC": "Premium",
}
DAY_NAMES = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"]

# Main stations per city (first = default). Used to turn "Bangalore" into codes and to search alternates.
CITY_STATIONS: dict[str, list[str]] = {
    "bengaluru": ["SBC", "YPR", "SMVB", "KJM", "BNC"], "bangalore": ["SBC", "YPR", "SMVB", "KJM", "BNC"],
    "mumbai": ["CSMT", "LTT", "BDTS", "DR", "TNA", "PNVL", "BSR", "MMCT"], "navi mumbai": ["PNVL", "TNA"],
    "delhi": ["NDLS", "NZM", "DLI", "ANVT", "DEE"], "new delhi": ["NDLS", "NZM", "DLI", "ANVT"],
    "chennai": ["MAS", "MS", "TBM", "PER"], "kolkata": ["HWH", "SDAH", "KOAA", "SRC"],
    "hyderabad": ["SC", "HYB", "KCG", "LPI"], "secunderabad": ["SC"], "pune": ["PUNE", "SVJR"],
    "mysuru": ["MYS"], "mysore": ["MYS"], "kozhikode": ["CLT"], "calicut": ["CLT"], "kochi": ["ERS", "ERN", "AWY"],
    "ernakulam": ["ERS", "ERN"], "thiruvananthapuram": ["TVC", "KCVL"], "trivandrum": ["TVC"], "goa": ["MAO", "THVM", "KRMI", "VSG"],
    "madgaon": ["MAO"], "panaji": ["KRMI", "THVM"], "ahmedabad": ["ADI", "SBIB"], "jaipur": ["JP", "DPA", "GADJ"],
    "lucknow": ["LKO", "LJN"], "varanasi": ["BSB", "BSBS", "DDU"], "agra": ["AGC", "AF"], "amritsar": ["ASR"],
    "chandigarh": ["CDG"], "indore": ["INDB"], "bhopal": ["BPL", "RKMP"], "nagpur": ["NGP"], "surat": ["ST"],
    "vadodara": ["BRC"], "visakhapatnam": ["VSKP"], "vijayawada": ["BZA"], "tirupati": ["TPTY", "RU"],
    "coimbatore": ["CBE"], "madurai": ["MDU"], "mangaluru": ["MAQ", "MAJN"], "mangalore": ["MAQ", "MAJN"],
    "hubballi": ["UBL"], "hubli": ["UBL"], "belagavi": ["BGM"], "udupi": ["UD"], "gokarna": ["GOK", "KT"],
    "hampi": ["HPT"], "hospet": ["HPT"], "ooty": ["MTP", "CBE"], "coorg": ["MYS", "MAQ"], "madikeri": ["MYS", "MAQ"],
    "wayanad": ["CLT", "MYS", "NLE"], "kalpetta": ["CLT", "NLE"], "munnar": ["AWY", "ERS"], "alleppey": ["ALLP"],
    "alappuzha": ["ALLP"], "kanyakumari": ["CAPE"], "rameswaram": ["RMM"], "pondicherry": ["PDY", "VM"],
    "puducherry": ["PDY", "VM"], "shimla": ["SML", "KLK"], "manali": ["CDG", "JRC"], "dharamshala": ["PTK", "PTKC"],
    "rishikesh": ["YNRK", "HW"], "haridwar": ["HW"], "dehradun": ["DDN"], "jodhpur": ["JU"], "udaipur": ["UDZ"],
    "jaisalmer": ["JSM"], "bikaner": ["BKN"], "ajmer": ["AII"], "pushkar": ["AII"], "mount abu": ["ABR"],
    "kanpur": ["CNB"], "prayagraj": ["PRYJ"], "patna": ["PNBE", "PPTA", "RJPB"], "ranchi": ["RNC"],
    "bhubaneswar": ["BBS"], "puri": ["PURI"], "guwahati": ["GHY", "KYQ"], "siliguri": ["NJP"], "darjeeling": ["NJP"],
    "gangtok": ["NJP"], "jammu": ["JAT"], "katra": ["SVDK"], "srinagar": ["SINA", "JAT"], "leh": ["JAT"],
    "gwalior": ["GWL"], "jhansi": ["VGLJ"], "aurangabad": ["AWB"], "nashik": ["NK"], "shirdi": ["SNSI", "KPG"],
    "lonavala": ["LNL"], "mahabaleshwar": ["STR", "PUNE"], "kolhapur": ["KOP"], "solapur": ["SUR"], "raipur": ["R"],
    "jabalpur": ["JBP"], "ujjain": ["UJN"], "rajkot": ["RJT"], "bhuj": ["BHUJ"], "dwarka": ["DWK"], "somnath": ["SMNH", "VRL"],
    "tiruchirappalli": ["TPJ"], "trichy": ["TPJ"], "thanjavur": ["TJ"], "salem": ["SA"], "vellore": ["KPD"], "nellore": ["NLR"],
    "guntur": ["GNT"], "warangal": ["WL"], "kurnool": ["KRNT"], "anantapur": ["ATP"], "davangere": ["DVG"], "shivamogga": ["SMET"],
    "chikmagalur": ["KDR", "CMGR"], "sakleshpur": ["SKLR"], "hassan": ["HAS"], "tumkur": ["TK"], "kollam": ["QLN"], "thrissur": ["TCR"],
    "kannur": ["CAN"], "kasaragod": ["KGQ"], "palakkad": ["PGT"], "nilambur": ["NIL"], "mettupalayam": ["MTP"], "erode": ["ED"],
}

# Junctions commonly used to break a journey when there is no direct confirmed train.
HUBS = [
    "SBC", "YPR", "MYS", "MAS", "SC", "HYB", "PUNE", "CSMT", "LTT", "BSR", "NDLS", "NZM", "HWH", "SDAH", "BZA", "VSKP", "NGP",
    "BPL", "ITJ", "JHS", "VGLJ", "ADI", "BRC", "ST", "JP", "AII", "JU", "UDZ", "LKO", "CNB", "PRYJ", "DDU", "BSB", "PNBE",
    "GHY", "NJP", "BBS", "R", "JBP", "INDB", "UJN", "KOTA", "RTM", "GWL", "AGC", "MTJ", "ASR", "CDG", "JAT", "UMB", "HW",
    "DDN", "GKP", "MFP", "DBG", "RNC", "TATA", "KGP", "GNT", "GTL", "GY", "RC", "UBL", "BGM", "MRJ", "SUR", "DD", "KWV",
    "WADI", "KJM", "SA", "ED", "CBE", "TPJ", "MDU", "KPD", "RU", "TPTY", "NLR", "WL", "KZJ", "BPQ", "AK", "BSL", "MMR",
    "KYN", "PNVL", "MAO", "KAWR", "MAQ", "MAJN", "CAN", "CLT", "SRR", "TCR", "ERS", "ERN", "KTYM", "ALLP", "QLN", "TVC",
    "CAPE", "NK", "DR", "TNA", "KOP", "SNSI", "AWB", "SKZR", "KCG", "BAY", "HPT", "DVG", "ASK", "TK", "HAS", "SMET",
]

AIRPORTS = [  # code, name, city, lat, lon
    ("BLR", "Kempegowda Intl", "Bengaluru", 13.1989, 77.7068), ("BOM", "Chhatrapati Shivaji Intl", "Mumbai", 19.0896, 72.8656),
    ("DEL", "Indira Gandhi Intl", "Delhi", 28.5562, 77.1000), ("MAA", "Chennai Intl", "Chennai", 12.9941, 80.1709),
    ("HYD", "Rajiv Gandhi Intl", "Hyderabad", 17.2403, 78.4294), ("CCU", "Netaji Subhas Chandra Bose Intl", "Kolkata", 22.6547, 88.4467),
    ("PNQ", "Pune", "Pune", 18.5822, 73.9197), ("GOI", "Dabolim", "Goa", 15.3808, 73.8314), ("GOX", "Manohar Intl (Mopa)", "Goa", 15.7440, 73.8600),
    ("COK", "Cochin Intl", "Kochi", 10.1520, 76.4019), ("CCJ", "Calicut Intl", "Kozhikode", 11.1368, 75.9553), ("TRV", "Trivandrum Intl", "Thiruvananthapuram", 8.4821, 76.9201),
    ("CNN", "Kannur Intl", "Kannur", 11.9185, 75.5472), ("IXE", "Mangaluru Intl", "Mangaluru", 12.9613, 74.8901), ("CJB", "Coimbatore Intl", "Coimbatore", 11.0300, 77.0434),
    ("IXM", "Madurai", "Madurai", 9.8345, 78.0934), ("TRZ", "Tiruchirappalli Intl", "Trichy", 10.7654, 78.7097), ("AMD", "Sardar Vallabhbhai Patel Intl", "Ahmedabad", 23.0772, 72.6347),
    ("JAI", "Jaipur Intl", "Jaipur", 26.8242, 75.8122), ("LKO", "Chaudhary Charan Singh Intl", "Lucknow", 26.7606, 80.8893), ("VNS", "Lal Bahadur Shastri Intl", "Varanasi", 25.4524, 82.8593),
    ("PAT", "Jay Prakash Narayan Intl", "Patna", 25.5913, 85.0880), ("GAU", "Lokpriya Gopinath Bordoloi Intl", "Guwahati", 26.1061, 91.5859), ("BBI", "Biju Patnaik Intl", "Bhubaneswar", 20.2444, 85.8178),
    ("VTZ", "Visakhapatnam", "Visakhapatnam", 17.7212, 83.2245), ("NAG", "Dr. Babasaheb Ambedkar Intl", "Nagpur", 21.0922, 79.0472), ("BHO", "Raja Bhoj", "Bhopal", 23.2875, 77.3374),
    ("IDR", "Devi Ahilya Bai Holkar", "Indore", 22.7218, 75.8011), ("UDR", "Maharana Pratap", "Udaipur", 24.6177, 73.8961), ("JDH", "Jodhpur", "Jodhpur", 26.2511, 73.0489),
    ("ATQ", "Sri Guru Ram Dass Jee Intl", "Amritsar", 31.7096, 74.7973), ("IXC", "Chandigarh Intl", "Chandigarh", 30.6735, 76.7885), ("DED", "Jolly Grant", "Dehradun", 30.1897, 78.1803),
    ("SXR", "Srinagar Intl", "Srinagar", 33.9871, 74.7742), ("IXL", "Kushok Bakula Rimpochee", "Leh", 34.1359, 77.5465), ("IXJ", "Jammu", "Jammu", 32.6891, 74.8374),
    ("KUU", "Kullu–Manali (Bhuntar)", "Kullu", 31.8767, 77.1544), ("DHM", "Gaggal (Kangra)", "Dharamshala", 32.1651, 76.2634), ("IXB", "Bagdogra", "Siliguri", 26.6812, 88.3286),
    ("IXZ", "Veer Savarkar Intl", "Port Blair", 11.6411, 92.7297), ("IXR", "Birsa Munda", "Ranchi", 23.3143, 85.3217), ("RPR", "Swami Vivekananda", "Raipur", 21.1804, 81.7388),
    ("STV", "Surat", "Surat", 21.1141, 72.7418), ("BDQ", "Vadodara", "Vadodara", 22.3362, 73.2263), ("HBX", "Hubballi", "Hubballi", 15.3617, 75.0849),
    ("IXG", "Belagavi", "Belagavi", 15.8593, 74.6183), ("VGA", "Vijayawada Intl", "Vijayawada", 16.5304, 80.7968), ("TIR", "Tirupati", "Tirupati", 13.6325, 79.5433),
    ("MYQ", "Mysuru", "Mysuru", 12.2300, 76.6558), ("IXU", "Aurangabad", "Aurangabad", 19.8627, 75.3981), ("SAG", "Shirdi", "Shirdi", 19.6886, 74.3789),
    ("JLR", "Jabalpur", "Jabalpur", 23.1778, 80.0520), ("GWL", "Gwalior", "Gwalior", 26.2933, 78.2278), ("IXA", "Agartala", "Agartala", 23.8870, 91.2404),
    ("IMF", "Imphal", "Imphal", 24.7600, 93.8967), ("DIB", "Dibrugarh", "Dibrugarh", 27.4839, 95.0169), ("TCR", "Thrissur (none)", "Thrissur", 10.5276, 76.2144),
]


@lru_cache(maxsize=1)
def stations() -> list[dict]:
    return json.loads((DATA_DIR / "stations.json").read_text(encoding="utf-8"))


@lru_cache(maxsize=1)
def _index() -> tuple[dict, dict, dict]:
    by_code, by_name, by_alias = {}, {}, {}
    for s in stations():
        by_code[s["code"]] = s
        by_name[s["name"].lower()] = s
        for a in s.get("aliases", []):
            by_alias[a.lower()] = s
    return by_code, by_name, by_alias


def days_human(days_str: str) -> str:
    """'SMTWTFS' -> 'daily', '·M·····' -> 'Mondays only', 'SMT·TFS' -> 'daily except Wed'."""
    on = [DAY_NAMES[i] for i, c in enumerate(days_str or "") if c != "·"]
    off = [DAY_NAMES[i] for i, c in enumerate(days_str or "") if c == "·"]
    if len(on) == 7 or not days_str:
        return "daily"
    if len(on) == 1:
        return {"Sun": "Sundays", "Mon": "Mondays", "Tue": "Tuesdays", "Wed": "Wednesdays", "Thu": "Thursdays", "Fri": "Fridays", "Sat": "Saturdays"}[on[0]] + " only"
    if len(off) <= 2:
        return "daily except " + " & ".join(off)
    return ", ".join(on)


def station(code: str) -> dict | None:
    return _index()[0].get(code.upper())


def station_name(code: str) -> str:
    s = station(code)
    return s["name"] if s else code


def city_codes(name: str) -> list[str]:
    n = re.sub(r"[^a-z ]", "", (name or "").lower()).strip()
    if n in CITY_STATIONS:
        return CITY_STATIONS[n]
    for k, v in CITY_STATIONS.items():
        if k in n or n in k and len(n) > 3:
            return v
    return []


def search_stations(q: str, limit: int = 8) -> list[dict]:
    q = q.strip().lower()
    if not q:
        return []
    by_code, by_name, by_alias = _index()
    out: list[dict] = []
    if q.upper() in by_code:
        out.append(by_code[q.upper()])
    for c in city_codes(q):
        if c in by_code and by_code[c] not in out:
            out.append(by_code[c])
    for name, s in by_name.items():
        if name.startswith(q) and s not in out:
            out.append(s)
    for name, s in by_name.items():
        if q in name and s not in out:
            out.append(s)
    for a, s in by_alias.items():
        if q in a and s not in out:
            out.append(s)
    return out[:limit]


def nearest_stations(lat: float, lon: float, *, n: int = 3, max_km: float = 90.0, major_only: bool = True) -> list[dict]:
    hubset = set(HUBS) | {c for v in CITY_STATIONS.values() for c in v}
    cands = []
    for s in stations():
        if s.get("lat") is None:
            continue
        d = haversine_km(lat, lon, s["lat"], s["lon"])
        if d > max_km:
            continue
        major = s["code"] in hubset or re.search(r"\bJn\b|Junction|Central|Terminus", s["name"]) is not None
        if major_only and not major:
            continue
        cands.append((d, s, major))
    cands.sort(key=lambda x: (x[0] - (15 if x[2] else 0)))
    return [dict(s, km=round(d, 1)) for d, s, _ in cands[:n]]


def nearest_airports(lat: float, lon: float, *, n: int = 2, max_km: float = 220.0) -> list[dict]:
    out = []
    for code, name, city, alat, alon in AIRPORTS:
        d = haversine_km(lat, lon, alat, alon)
        if d <= max_km:
            out.append({"code": code, "name": name, "city": city, "lat": alat, "lon": alon, "km": round(d, 1)})
    out.sort(key=lambda a: a["km"])
    return out[:n]


async def resolve_station(query: str, *, lat: float | None = None, lon: float | None = None) -> dict | None:
    """Turn user text (code, city, station name) into a station record."""
    q = (query or "").strip()
    if not q and lat is not None:
        near = nearest_stations(lat, lon)
        return near[0] if near else None
    res = search_stations(q, limit=1)
    if res:
        return res[0]
    if lat is None:
        from .geo import geocode_one

        g = await geocode_one(q)
        if g:
            lat, lon = g["lat"], g["lon"]
    if lat is not None:
        near = nearest_stations(lat, lon)
        return near[0] if near else None
    return None


# ---------- erail parsing ----------

def _hm(s: str) -> float | None:
    m = re.match(r"(\d{1,2})\.(\d{2})", s or "")
    return int(m.group(1)) + int(m.group(2)) / 60 if m else None


def parse_erail(text: str) -> list[dict]:
    if not text or "^" not in text:
        return []
    out = []
    for rec in text.split("^")[1:]:
        f = rec.split("~")
        if len(f) < 42 or not re.match(r"^\d{5}$", f[0]):
            continue
        mask = f[21] if len(f) > 21 else ""
        classes = [CLASS_ORDER[i] for i, ch in enumerate(mask) if ch == "1" and i < len(CLASS_ORDER)]
        bookable = [c for c in classes if c in RESERVED]
        if not bookable and len(f) > 62 and f[62]:
            listed = [x.split(":")[0] for x in f[62].split("|") if x]
            bookable = [c for c in CLASS_ORDER if c in listed and c in RESERVED]
        nm = (f[1] + " " + (f[32] if len(f) > 32 else "")).lower()
        local_train = "GN" in classes or bool(re.search(r"memu|demu|\bemu\b|passenger|\bpass\b|local|suburban", nm)) or f[0][:1] in ("5", "6")
        if not bookable and not local_train:  # brand-new long-distance trains with no class data: infer from the type
            bookable = (["3A", "2A", "1A"] if "vande" in nm and ("sl" in nm.split() or "sleeper" in nm) else
                        ["CC", "EC"] if re.search(r"vande|shatabdi|tejas|gatimaan", nm) and "jan" not in nm else
                        ["CC", "2S"] if "jan shatabdi" in nm or "janshatabdi" in nm else
                        ["3A", "2A", "1A"] if "rajdhani" in nm else
                        ["3A"] if re.search(r"humsafar|garib", nm) else ["SL", "3A", "2A"])
        km = int(f[39]) if len(f) > 39 and f[39].isdigit() else None
        catered = bool(CATERED.search(f[1] + " " + (f[32] if len(f) > 32 else "")))
        fares: dict[str, int] = {}
        try:
            groups = f[41].split(":")[2:]
            for i, g in enumerate(groups):
                if i >= len(CLASS_ORDER):
                    break
                vals = [int(x) for x in g.split(",") if x.isdigit()]
                if vals and vals[0] > 0:
                    # premium trains: 2nd value includes the mandatory catering when it is higher
                    v = max(vals[0], vals[1]) if catered and len(vals) > 1 else vals[0]
                    if CLASS_ORDER[i] == "CC" and re.search(r"shatabdi", f[1], re.I) and not re.search(r"\bjan", f[1], re.I):
                        v = int(round(v * 1.28 / 5) * 5)  # official Shatabdi CC fares run 28% above erail's (3 of 3 trains checked)
                    fares[CLASS_ORDER[i]] = v
        except Exception:  # noqa: BLE001
            pass
        fare_src = "erail"
        # erail sometimes carries another train's fares: keep only classes this train has; else estimate
        if bookable and not (set(fares) & set(bookable)):
            fares = {c: v for c in bookable if (v := estimate_fare(c, km))}
            fare_src = "estimated"
        elif bookable:
            fares = {c: v for c, v in fares.items() if c in bookable}
            for c in bookable:
                if c not in fares and (v := estimate_fare(c, km)):
                    fares[c] = v
        dur = _hm(f[12]) or 0
        # erail's running-day string is Monday-first; store Sunday-first (index = (weekday+1) % 7)
        mon_first = [ch == "1" for ch in f[13].ljust(7, "0")[:7]]
        days = [mon_first[6]] + mon_first[:6]
        valid_from = f[37] if len(f) > 37 and re.match(r"\d{4}-\d{2}-\d{2}$", f[37]) else None
        valid_to = f[38] if len(f) > 38 and re.match(r"\d{4}-\d{2}-\d{2}$", f[38]) else None
        notes = " ".join(f[48].split()) if len(f) > 48 else ""
        out.append(
            {
                "number": f[0],
                "name": f[1].title(),
                "origin": f[2], "origin_code": f[3], "terminus": f[4], "terminus_code": f[5],
                "from": f[6], "from_code": f[7], "to": f[8], "to_code": f[9],
                "dep": f[10].replace(".", ":"), "arr": f[11].replace(".", ":"),
                "duration_h": round(dur, 2), "duration": "{}h {:02d}m".format(*divmod(int(round(dur * 60)), 60)),
                "days": days,  # Sun..Sat
                "days_str": "".join(DAY_NAMES[i][0] if d else "·" for i, d in enumerate(days)),
                "classes": bookable or [c for c in fares if c in RESERVED],
                "fares": fares,
                "fare_source": fare_src,
                "catered": catered,
                "unreserved": "GN" in classes,
                "valid_from": valid_from, "valid_to": valid_to,
                "special": (len(f) > 50 and "special" in f[50].lower()) or f[0].startswith("0"),
                "type": f[32].replace("_", " ").title() if len(f) > 32 else "",
                "distance_km": km,
                "halts": int(f[28]) if len(f) > 28 and f[28].isdigit() else None,
                "notes": notes,
            }
        )
    return out


async def trains_between(frm: str, to: str) -> list[dict]:
    txt = await http.get_text(
        "https://erail.in/rail/getTrains.aspx",
        params={"Station_From": frm.upper(), "Station_To": to.upper(), "DataSource": "0", "Language": "0", "Cache": "true"},
        ttl=12 * 3600,
    )
    trains = parse_erail(txt or "")
    flag = f"fares_recorded:{frm.upper()}>{to.upper()}:{date.today().isoformat()}"
    if trains and not memory.kv_get(flag):
        memory.record_many([("fare", f"train:{t['from_code']}>{t['to_code']}:{cls}", fare, "INR", "erail", 0.95) for t in trains for cls, fare in t["fares"].items()])
        memory.kv_set(flag, 1)
    return trains


def runs_on(train: dict, d: date) -> bool:
    """Does the train leave the boarding station on date d? (days are stored Sun..Sat, at the boarding
    station; specials only run inside their validity window)."""
    iso = d.isoformat()
    if train.get("valid_from") and iso < train["valid_from"]:
        return False
    if train.get("valid_to") and iso > train["valid_to"]:
        return False
    idx = (d.weekday() + 1) % 7
    return bool(train["days"][idx])


def arrival_date(train: dict, dep: date) -> date:
    dep_h = _hm(train["dep"].replace(":", ".")) or 0
    arr_h = _hm(train["arr"].replace(":", ".")) or 0
    total = dep_h + train["duration_h"]
    days_later = int(total // 24)
    # guard: if arr time is earlier than dep and duration < 24 it's next day
    if days_later == 0 and arr_h < dep_h and train["duration_h"] > 0:
        days_later = 1
    return dep + timedelta(days=days_later)


# ---------- availability (erail cache) ----------

def _key(train_no: str, frm: str, to: str, cls: str, d: date, quota: str = "GN") -> str:
    return f"{train_no}_{frm}_{to}_{cls}_{quota}_{d.day}-{d.month}"


def parse_status(raw: str) -> dict:
    """'GNWL184/WL106' -> booking/current status with a kind and confirmation chance."""
    s = (raw or "").strip().upper()
    out = {"raw": raw, "kind": "UNKNOWN", "booking": "", "current": "", "wl": None}
    if not s:
        return out
    parts = s.split("/")
    out["booking"] = parts[0]
    out["current"] = parts[1] if len(parts) > 1 else parts[0]
    cur = out["current"]
    if "DEPART" in s:
        out["kind"] = "DEPARTED"
    elif "NOT EXIST" in s:
        out["kind"] = "NO_CLASS"
    elif "NOT AVAILABLE" in s or "NOT AVL" in s or "CHARTING" in s:
        out["kind"] = "NA"
    elif "REGRET" in s:
        out["kind"] = "REGRET"
    elif cur.startswith("AVAILABLE") or cur.startswith("AVL") or re.match(r"^(AVAILABLE|AVL)", s):
        out["kind"] = "AVL"
        m = re.search(r"(\d+)", cur)
        out["seats"] = int(m.group(1)) if m else None
    elif cur.startswith("RAC"):
        out["kind"] = "RAC"
        m = re.search(r"(\d+)", cur)
        out["wl"] = int(m.group(1)) if m else None
    elif "WL" in cur:
        out["kind"] = "WL"
        m = re.search(r"(\d+)", cur)
        out["wl"] = int(m.group(1)) if m else None
        out["wl_type"] = re.sub(r"[\d\s]+", "", out["booking"]) or "GNWL"
    return out


def confirmation_chance(st: dict, cls: str, days_ahead: int) -> float:
    k = st.get("kind")
    if k == "AVL":
        return 0.98
    if k == "RAC":
        return 0.85
    if k != "WL" or st.get("wl") is None:
        return 0.0 if k in ("REGRET", "DEPARTED", "NA", "NOT_RUNNING") else 0.3
    wl = st["wl"]
    bands = {
        "SL": [(30, 0.75), (60, 0.5), (100, 0.3), (10**6, 0.1)],
        "3A": [(15, 0.7), (30, 0.45), (60, 0.25), (10**6, 0.1)],
        "3E": [(15, 0.7), (30, 0.45), (60, 0.25), (10**6, 0.1)],
        "2A": [(8, 0.65), (20, 0.4), (40, 0.2), (10**6, 0.08)],
        "1A": [(3, 0.6), (8, 0.3), (10**6, 0.05)],
        "CC": [(20, 0.7), (50, 0.45), (10**6, 0.15)],
        "2S": [(40, 0.75), (100, 0.5), (10**6, 0.2)],
    }.get(cls, [(20, 0.6), (50, 0.35), (10**6, 0.1)])
    p = 0.1
    for lim, val in bands:
        if wl <= lim:
            p = val
            break
    if st.get("wl_type") in ("RLWL", "PQWL", "RSWL"):
        p *= 0.6
    if st.get("wl_type") == "TQWL":
        p *= 0.4
    if days_ahead > 20:
        p = min(0.95, p + 0.15)
    elif days_ahead <= 1:
        p *= 0.6
    return round(p, 2)


async def availability(keys: list[str]) -> dict[str, dict]:
    """Query erail's availability cache for many keys at once. Missing keys = not cached."""
    if not keys:
        return {}
    out: dict[str, dict] = {}
    keys = list(dict.fromkeys(keys))
    chunks = [keys[i : i + 60] for i in range(0, len(keys), 60)]

    async def one(chunk: list[str]) -> None:
        j = await http.post_json(
            "https://s.erail.in/getvalue",
            {"Action": "AVL_Data", "Data": "~".join(chunk) + "~"},
            headers={"Accept": "application/json", "Content-Type": "application/json", "Origin": "https://erail.in", "Referer": "https://erail.in/"},
            ttl=1800,
        )
        data = (j or {}).get("data") or ""
        want = set(chunk)
        for part in data.split("~")[1:]:
            bits = part.split("^")
            if len(bits) >= 2 and bits[0] in want:
                st = parse_status(bits[1])
                st["updated"] = bits[2].replace("-", ":") if len(bits) > 2 else ""
                out[bits[0]] = st

    await asyncio.gather(*(one(c) for c in chunks))
    return out


RAPID_DAILY_CAP = 25  # keep well inside the RapidAPI free plan
_rapid_lock = asyncio.Lock()
_rapid_last = 0.0
_rapid_pause_until = 0.0


async def rapid_status(train_no: str, frm: str, to: str, cls: str, d: date) -> dict | None:
    """Live seat status from the IRCTC1 API on RapidAPI (only when RAPIDAPI_KEY is set). None = unavailable."""
    import os

    import time

    key = os.getenv("RAPIDAPI_KEY", "").strip()
    if not key:
        return None
    k = _key(train_no, frm, to, cls, d)
    hit = _live_seen.get(k)
    if hit and time.time() - hit[0] < 1800:
        return dict(hit[1])
    global _rapid_last, _rapid_pause_until
    day_k = f"usage:rapidapi:{date.today().isoformat()}"
    if (memory.kv_get(day_k, 0) or 0) >= RAPID_DAILY_CAP or time.time() < _rapid_pause_until or memory.kv_get(f"stop:rapidapi:{date.today():%Y-%m}"):
        return None
    async with _rapid_lock:  # the free plan rejects bursts: one request at a time, ~1.2 s apart
        wait = _rapid_last + 1.2 - time.time()
        if wait > 0:
            await asyncio.sleep(wait)
        if hit := _live_seen.get(k):  # an earlier call in the queue may have answered this date
            if time.time() - hit[0] < 1800:
                return dict(hit[1])
        r = await http.request(
            "GET", "https://irctc1.p.rapidapi.com/api/v1/checkSeatAvailability",
            params={"classType": cls, "fromStationCode": frm, "quota": "GN", "toStationCode": to, "trainNo": train_no, "date": d.isoformat()},
            headers={"X-RapidAPI-Key": key, "X-RapidAPI-Host": "irctc1.p.rapidapi.com"}, ttl=1800, timeout=20, retries=0,
        )
        if r is not None and not r.extensions.get("from_cache"):
            _rapid_last = time.time()
    if r is None or r.status_code != 200:
        if r is not None and r.status_code in (401, 403):
            memory.kv_set(day_k, RAPID_DAILY_CAP)  # bad key / not subscribed: stop for today
        elif r is not None and r.status_code == 429:
            body = (r.text or "").lower()
            if "monthly" in body:
                memory.kv_set(f"stop:rapidapi:{date.today():%Y-%m}", True)  # plan quota used up for the month
            if "monthly" in body or "daily" in body or "quota" in body:
                memory.kv_set(day_k, RAPID_DAILY_CAP)
            else:
                _rapid_pause_until = time.time() + 60  # per-second limit: pause briefly
        return None
    if not r.extensions.get("from_cache"):
        memory.kv_set(day_k, (memory.kv_get(day_k, 0) or 0) + 1)
    try:
        rows = r.json().get("data") or []
    except Exception:  # noqa: BLE001
        return None
    if not isinstance(rows, list):
        return None
    # one answer covers several days: remember them all so nearby dates cost no extra call
    now = time.time()
    found = None
    for x in rows:
        raw = re.sub(r"\s+", " ", str(x.get("current_status") or "")).strip()
        m = re.match(r"(\d{1,2})-(\d{1,2})-(\d{4})", str(x.get("date") or ""))
        if not raw or not m:
            continue
        try:
            rd = date(int(m.group(3)), int(m.group(2)), int(m.group(1)))
        except ValueError:
            continue
        st = parse_status(raw.replace("-", " ") if raw.upper().startswith("AVAILABLE") else raw)
        st["source"] = "irctc live"
        if x.get("confirm_probability"):
            st["irctc_prob"] = x["confirm_probability"]
        _live_seen[_key(train_no, frm, to, cls, rd)] = (now, st)
        if rd == d:
            found = st
    return dict(found) if found else None


IRCTCDEV_DAILY_CAP = 150  # 10,000 free credits ≈ 2 months at this pace
IRCTCDEV_PER_MIN = 9  # free tier allows 10 availability calls per minute
_not_running: dict[str, dict] = {}  # trains IRCTC says do not stop/run for a station pair + date (any class)
_irc_window: "collections.deque[float]" = collections.deque()
_irc_pause_until = 0.0
_live_seen: dict[str, tuple[float, dict]] = {}  # every day of a 14-day calendar answer, reused for 30 min


def _irctcdev_key() -> str:
    import os

    return (os.getenv("IRCTC_API_KEY") or os.getenv("IRCTC_DEV_API_KEY") or "").strip()


async def irctcdev_status(train_no: str, frm: str, to: str, cls: str, d: date) -> dict | None:
    """Live seat status from irctc.dev (free 10k credits with a Google sign-in). One call returns a
    14-day calendar for the class, so neighbouring dates are answered from memory."""
    import time

    key = _irctcdev_key()
    if not key:
        return None
    if (nr := _not_running.get(_key(train_no, frm, to, "*", d))):
        return dict(nr)
    k = _key(train_no, frm, to, cls, d)
    hit = _live_seen.get(k)
    if hit and time.time() - hit[0] < 1800:
        return dict(hit[1])
    global _irc_pause_until
    day_k = f"usage:irctcdev:{date.today().isoformat()}"
    if (memory.kv_get(day_k, 0) or 0) >= IRCTCDEV_DAILY_CAP or time.time() < _irc_pause_until:
        return None
    # free tier: 10 availability calls per minute; keep one spare
    while _irc_window and time.time() - _irc_window[0] > 60:
        _irc_window.popleft()
    if len(_irc_window) >= IRCTCDEV_PER_MIN:
        return None
    _irc_window.append(time.time())
    r = await http.request(
        "GET", f"https://api.irctc.dev/api/v1/trains/{train_no}/availability",
        params={"from": frm, "to": to, "date": d.strftime("%d-%m-%Y"), "class": cls, "quota": "GN"},
        headers={"X-API-Key": key, "Accept": "application/json"}, ttl=1800, timeout=25, retries=0,
    )
    if r is None:
        return None
    if r.extensions.get("from_cache") and _irc_window:
        _irc_window.pop()  # answered from our cache: it did not use the minute's allowance
    if r.status_code != 200:
        body = (r.text or "").lower()
        if r.status_code == 400 and ("does not halt" in body or "no valid profile" in body or "valid train number" in body):
            # IRCTC says this train does not stop here / does not run this day: remember it so it is hidden
            nr = {"kind": "NOT_RUNNING", "raw": "not running", "source": "irctc live", "chance": 0.0,
                  "reason": "does not stop at this station" if "halt" in body else "is not in IRCTC's system (special ended or not yet open)" if "train number" in body else "does not run on this date"}
            _not_running[_key(train_no, frm, to, "*", d)] = nr
            if "halt" in body:  # a wrong stop in the timetable data stays wrong for every date
                memory.kv_set(f"nohalt:{train_no}:{frm}:{to}", {"reason": nr["reason"], "until": (date.today() + timedelta(days=7)).isoformat()})
            return dict(nr)
        if r.status_code == 429 and "minute" in body:
            _irc_pause_until = time.time() + 60  # per-minute limit hit: wait a minute, keep the day
        elif r.status_code in (401, 402, 403, 429):
            memory.kv_set(day_k, IRCTCDEV_DAILY_CAP)  # bad key / credits used up: stop for today
        return None
    if not r.extensions.get("from_cache"):
        memory.kv_set(day_k, (memory.kv_get(day_k, 0) or 0) + 1)
    try:
        j = r.json()
    except Exception:  # noqa: BLE001
        return None
    if not j.get("success", True):
        return None
    now = time.time()
    found = None
    for row in j.get("availability") or []:
        raw = str(row.get("status") or "").strip()
        if not raw:
            continue
        try:
            rd = date.fromisoformat(str(row.get("date"))[:10])
        except ValueError:
            continue
        st = parse_status(raw.replace("-", " ") if raw.upper().startswith("AVAILABLE") else raw)
        st["source"] = "irctc live"
        _live_seen[_key(train_no, frm, to, cls, rd)] = (now, st)
        if rd == d:
            found = st
    return dict(found) if found else None


async def live_status(train_no: str, frm: str, to: str, cls: str, d: date) -> dict | None:
    """First live source that answers: irctc.dev, then RapidAPI IRCTC1."""
    st = await irctcdev_status(train_no, frm, to, cls, d)
    if st:
        return st
    return await rapid_status(train_no, frm, to, cls, d)


IRCTCDEV_AUTO_PER_MIN = 4  # automatic checks leave the rest of the minute's allowance for the user's taps


def _auto_budget_used() -> bool:
    import time

    if not _irctcdev_key():
        return False
    while _irc_window and time.time() - _irc_window[0] > 60:
        _irc_window.popleft()
    return len(_irc_window) >= IRCTCDEV_AUTO_PER_MIN


def live_busy_reason() -> str | None:
    """Why a live check can't run right now (for the UI), or None."""
    import time

    if _irctcdev_key():
        if time.time() < _irc_pause_until:
            return "Live checks are limited to 10 a minute on the free plan. Try again in a minute."
        while _irc_window and time.time() - _irc_window[0] > 60:
            _irc_window.popleft()
        if len(_irc_window) >= IRCTCDEV_PER_MIN:
            return "Live checks are limited to 10 a minute on the free plan. Try again in a minute."
        if (memory.kv_get(f"usage:irctcdev:{date.today().isoformat()}", 0) or 0) >= IRCTCDEV_DAILY_CAP:
            return "Today's live-check allowance is used up; it resets tomorrow."
    return None


async def check_one(train_no: str, frm: str, to: str, cls: str, d: date) -> dict:
    """On-demand live check for one class (the ⚡ button)."""
    st = await live_status(train_no, frm, to, cls, d)
    if not st:
        why = live_busy_reason() if live_enabled() else "No live-seat key set (IRCTC_API_KEY in .env)."
        return {"kind": "UNKNOWN", "raw": "", "chance": None, "error": why or "No live answer for this train/date (it may not run that day)."}
    st["chance"] = confirmation_chance(st, cls, (d - date.today()).days)
    return st


def live_enabled() -> bool:
    import os

    return bool(_irctcdev_key() or os.getenv("RAPIDAPI_KEY", "").strip())


async def enrich_availability(trains: list[dict], d: date, classes: list[str] | None = None, *, live_auto: int = 4) -> None:
    keys = []
    for t in trains:
        for cls in (classes or t["classes"]):
            if cls not in RESERVED:
                continue
            keys.append(_key(t["number"], t["from_code"], t["to_code"], cls, d))
    res = await availability(keys)
    days_ahead = (d - date.today()).days
    for t in trains:
        t["availability"] = {}
        for cls in (classes or t["classes"]):
            if classes and t.get("classes") and cls not in t["classes"]:
                continue  # this train has no such class
            k = _key(t["number"], t["from_code"], t["to_code"], cls, d)
            st = res.get(k)
            if st and st.get("kind") == "NO_CLASS":
                continue  # IRCTC says this train has no such class
            if st:
                st["chance"] = confirmation_chance(st, cls, days_ahead)
                t["availability"][cls] = st
            else:
                t["availability"][cls] = {"kind": "UNKNOWN", "raw": "", "chance": None}
    # fill gaps with live lookups (irctc.dev / RapidAPI): the main class of the first few trains only —
    # free plans allow ~10 calls a minute; every other class has a "check live" button in the UI
    if live_enabled() and 0 <= days_ahead <= 120 and live_auto:
        order = ["SL", "3A", "CC", "3E", "2A", "2S", "1A", "EC"]
        cands = []
        for t in trains:
            missing = [c for c in order if c in (classes or t["classes"]) and c in t["fares"] and (t["availability"].get(c) or {}).get("kind") == "UNKNOWN"]
            if missing:
                cands.append((t, missing[0]))
        got = tries = 0
        for t, cls in cands:  # one at a time; a train the API rejects (no halt / no run that day) is skipped
            if got >= live_auto or tries >= live_auto * 2 or live_busy_reason() or _auto_budget_used():
                break
            tries += 1
            try:
                st = await live_status(t["number"], t["from_code"], t["to_code"], cls, d)
            except Exception:  # noqa: BLE001
                st = None
            if st:
                st["chance"] = confirmation_chance(st, cls, days_ahead)
                t["availability"][cls] = st
                got += st.get("kind") != "NOT_RUNNING"


def booking_links(frm: str, to: str, d: date) -> dict[str, str]:
    return {
        "irctc": "https://www.irctc.co.in/nget/train-search",
        "erail": f"https://erail.in/trains-between-stations/{frm}/{to}",
        "ixigo": f"https://www.ixigo.com/search/result/train/{frm}/{to}/{d.strftime('%d%m%Y')}//1/0/0/0/ALL",
        "confirmtkt": f"https://www.confirmtkt.com/rbooking/trains/from/{frm}/to/{to}/{d.strftime('%d-%m-%Y')}",
    }


# ---------- search: direct + connecting ----------

async def search_direct(frm: str, to: str, d: date, *, classes: list[str] | None = None, with_avail: bool = True, live_auto: int = 1) -> list[dict]:
    def known_bad(t: dict) -> bool:
        if _not_running.get(_key(t["number"], t["from_code"], t["to_code"], "*", d)):
            return True
        nh = memory.kv_get(f"nohalt:{t['number']}:{t['from_code']}:{t['to_code']}")
        return bool(nh and nh.get("until", "") >= date.today().isoformat())

    trains = [t for t in await trains_between(frm, to) if runs_on(t, d) and not known_bad(t)]
    if with_avail:
        await enrich_availability(trains, d, classes, live_auto=live_auto)
        # a live check may have just found that a train does not stop/run here: drop it
        trains = [t for t in trains if not any((st or {}).get("kind") == "NOT_RUNNING" for st in (t.get("availability") or {}).values())]
    for t in trains:
        t["dep_date"] = d.isoformat()
        t["arr_date"] = arrival_date(t, d).isoformat()
        t["links"] = booking_links(t["from_code"], t["to_code"], d)
    trains.sort(key=lambda t: t["dep"])
    return trains


def best_status(train: dict, prefer: list[str]) -> tuple[str | None, dict | None]:
    """Best class on a train by confirmation chance (ties -> cheaper)."""
    best = (None, None, -1.0)
    everyday = ["SL", "3A", "3E", "CC", "2S", "2A", "1A", "EC", "EA", "EV", "VC", "VS", "PC", "FC"]
    order = prefer or [c for c in everyday if c in train["classes"]]
    for cls in order:
        if cls not in train["classes"] and train["classes"]:
            continue
        st = (train.get("availability") or {}).get(cls)
        if not st:
            continue
        ch = st.get("chance") or 0
        if ch > best[2]:
            best = (cls, st, ch)
    return best[0], best[1]


def with_coords(s: dict | None) -> dict | None:
    """Stations missing coordinates borrow them from a sibling station in the same city group."""
    if not s:
        return s
    if s.get("lat") is not None:
        return s
    for codes in CITY_STATIONS.values():
        if s["code"] in codes:
            for c in codes:
                sib = station(c)
                if sib and sib.get("lat") is not None:
                    return dict(s, lat=sib["lat"], lon=sib["lon"], state=s.get("state") or sib.get("state"))
    return s


def _candidate_hubs(a: dict, b: dict, *, max_ratio: float) -> list[dict]:
    a, b = with_coords(a), with_coords(b)
    if a.get("lat") is None or b.get("lat") is None:
        return []
    d_ab = haversine_km(a["lat"], a["lon"], b["lat"], b["lon"])
    out = []
    for code in HUBS:
        h = station(code)
        if not h or h.get("lat") is None or code in (a["code"], b["code"]):
            continue
        d1 = haversine_km(a["lat"], a["lon"], h["lat"], h["lon"])
        d2 = haversine_km(h["lat"], h["lon"], b["lat"], b["lon"])
        if d1 < 60 or d2 < 60:
            continue
        ratio = (d1 + d2) / max(d_ab, 1)
        if ratio <= max_ratio:
            out.append(dict(h, ratio=round(ratio, 2), d1=d1, d2=d2))
    out.sort(key=lambda h: h["ratio"])
    return out


async def search_connecting(frm: str, to: str, d: date, *, classes: list[str] | None = None, max_hubs: int = 6, min_layover_h: float = 1.0, max_layover_h: float = 9.0, max_total_h: float | None = None) -> list[dict]:
    a, b = station(frm), station(to)
    if not a or not b:
        return []
    hubs = _candidate_hubs(a, b, max_ratio=1.45)[:max_hubs]
    if not hubs:
        return []

    async def legs_for(h: dict) -> list[dict]:
        l1 = [t for t in await trains_between(frm, h["code"]) if runs_on(t, d)]
        if not l1:
            return []
        # second legs can depart same day or next day
        l2_all = await trains_between(h["code"], to)
        combos = []
        for t1 in l1:
            arr_d = arrival_date(t1, d)
            arr_h = _hm(t1["arr"].replace(":", ".")) or 0
            if not t1["classes"]:
                continue  # unreserved-only (MEMU/passenger): no seat to book for a planned connection
            for t2 in l2_all:
                if t2["from_code"] != t1["to_code"] or not t2["classes"]:
                    continue  # the change must happen at the same station, on a train with reserved classes
                for dd in (arr_d, arr_d + timedelta(days=1)):
                    if not runs_on(t2, dd):
                        continue
                    dep_h = _hm(t2["dep"].replace(":", ".")) or 0
                    layover = (dep_h + 24 * (dd - arr_d).days) - arr_h
                    if min_layover_h <= layover <= max_layover_h:
                        combos.append((t1, t2, dd, layover))
        return [{"hub": h, "t1": c[0], "t2": c[1], "d2": c[2], "layover": c[3]} for c in combos]

    results = await asyncio.gather(*(legs_for(h) for h in hubs))
    combos = []
    for r in results:
        r.sort(key=lambda c: c["t1"]["duration_h"] + c["layover"] + c["t2"]["duration_h"])
        combos += r[:8]
    if not combos:
        return []
    # availability for all legs in one batch
    def leg_cls(t: dict) -> list[str]:
        return [c for c in (classes or []) if c in t["classes"]] or [c for c in ("SL", "3A", "CC", "2S", "3E", "2A") if c in t["classes"]][:2]

    keys = []
    for c in combos:
        for cls in leg_cls(c["t1"]):
            keys.append(_key(c["t1"]["number"], c["t1"]["from_code"], c["t1"]["to_code"], cls, d))
        for cls in leg_cls(c["t2"]):
            keys.append(_key(c["t2"]["number"], c["t2"]["from_code"], c["t2"]["to_code"], cls, c["d2"]))
    res = await availability(list(dict.fromkeys(keys)))
    days_ahead = (d - date.today()).days
    out = []
    for c in combos:
        for t, dd in ((c["t1"], d), (c["t2"], c["d2"])):
            t2 = dict(t)
            t2["availability"] = {}
            leg_classes = [c for c in (classes or []) if c in t["classes"]] or [c for c in ("SL", "3A", "CC", "2S", "3E", "2A") if c in t["classes"]][:2]
            for cls in leg_classes:
                st = res.get(_key(t["number"], t["from_code"], t["to_code"], cls, dd))
                if st:
                    st = dict(st)
                    st["chance"] = confirmation_chance(st, cls, days_ahead)
                    t2["availability"][cls] = st
                else:
                    t2["availability"][cls] = {"kind": "UNKNOWN", "raw": "", "chance": None}
            t2["dep_date"] = dd.isoformat()
            t2["arr_date"] = arrival_date(t, dd).isoformat()
            t2["links"] = booking_links(t["from_code"], t["to_code"], dd)
            if t is c["t1"]:
                c["t1"] = t2
            else:
                c["t2"] = t2
        c1, s1 = best_status(c["t1"], leg_cls(c["t1"]))
        c2, s2 = best_status(c["t2"], leg_cls(c["t2"]))
        ch1 = (s1 or {}).get("chance")
        ch2 = (s2 or {}).get("chance")
        chance = None if ch1 is None or ch2 is None else round(ch1 * ch2, 2)
        fare = (c["t1"]["fares"].get(c1 or "SL") or 0) + (c["t2"]["fares"].get(c2 or "SL") or 0)
        total_h = c["t1"]["duration_h"] + c["layover"] + c["t2"]["duration_h"]
        out.append(
            {
                "via": c["hub"]["name"], "via_code": c["hub"]["code"],
                "legs": [c["t1"], c["t2"]],
                "layover_h": round(c["layover"], 1),
                "total_h": round(total_h, 1),
                "total_duration": "{}h {:02d}m".format(*divmod(int(round(total_h * 60)), 60)),
                "best_classes": [c1, c2],
                "chance": chance,
                "fare": fare,
            }
        )
    # unknown chance sorts after known; then higher chance, shorter time
    def leg_state(leg: dict, cls: str | None) -> str:
        st = (leg.get("availability") or {}).get(cls or "") or {}
        k = st.get("kind")
        if k in ("AVL", "RAC") or (st.get("chance") or 0) >= 0.45:
            return "good"
        if k in (None, "UNKNOWN"):
            return "unknown"
        return "bad"

    out = [o for o in out if max_total_h is None or o["total_h"] <= max_total_h]
    out = [o for o in out if "bad" not in (leg_state(l, c) for l, c in zip(o["legs"], o["best_classes"]))]
    out.sort(key=lambda o: (sum(leg_state(l, c) != "good" for l, c in zip(o["legs"], o["best_classes"])), -(o["chance"] or 0), o["total_h"]))

    # live-check the unknown legs of the best few routes (free plan: a handful a minute)
    if live_enabled():
        checked = 0
        for o in out[:4]:
            for li, (leg, cls) in enumerate(zip(o["legs"], o["best_classes"])):
                if checked >= 4 or _auto_budget_used() or live_busy_reason():
                    break
                if leg_state(leg, cls) != "unknown" or not cls:
                    continue
                legd = date.fromisoformat(leg["dep_date"])
                st = await live_status(leg["number"], leg["from_code"], leg["to_code"], cls, legd)
                checked += 1
                if st:
                    st["chance"] = confirmation_chance(st, cls, (legd - date.today()).days)
                    leg["availability"][cls] = st
        out = [o for o in out if "bad" not in (leg_state(l, c) for l, c in zip(o["legs"], o["best_classes"]))
               and not any(((l.get("availability") or {}).get(c or "") or {}).get("kind") == "NOT_RUNNING" for l, c in zip(o["legs"], o["best_classes"]))]
    for o in out:
        states = [leg_state(l, c) for l, c in zip(o["legs"], o["best_classes"])]
        o["status"] = "confirmable" if all(x == "good" for x in states) else "check"
        chs = [((l.get("availability") or {}).get(c or "") or {}).get("chance") for l, c in zip(o["legs"], o["best_classes"])]
        o["chance"] = round(chs[0] * chs[1], 2) if None not in chs else None
    out.sort(key=lambda o: (o["status"] != "confirmable", -(o["chance"] or 0), o["total_h"]))
    # dedupe by train pair
    seen = set()
    uniq = []
    for o in out:
        k = (o["legs"][0]["number"], o["legs"][1]["number"])
        if k in seen:
            continue
        seen.add(k)
        uniq.append(o)
    return uniq[:10]


async def plan(frm_text: str, to_text: str, d: date, *, classes: list[str] | None = None, lat_from=None, lon_from=None, lat_to=None, lon_to=None, with_connecting: bool = True) -> dict:
    """Full Trains-tab search: resolve stations (incl. alternates in the same city), direct trains with
    availability, and connecting options when nothing direct is confirmable."""
    a = with_coords(await resolve_station(frm_text, lat=lat_from, lon=lon_from))
    b = with_coords(await resolve_station(to_text, lat=lat_to, lon=lon_to))
    if not a or not b:
        return {"error": "Could not resolve one of the stations", "from": a, "to": b}
    from_codes = list(dict.fromkeys([a["code"]] + city_codes(frm_text)))[:3]
    to_codes = list(dict.fromkeys([b["code"]] + city_codes(to_text)))[:3]
    direct: list[dict] = []
    res = await asyncio.gather(*(search_direct(fc, tc, d, classes=classes, live_auto=3) for fc in from_codes for tc in to_codes))
    for r in res:
        direct += r
    # one row per train: prefer the station the user picked, then the main city stations in order
    def rank(t: dict) -> tuple:
        fi = from_codes.index(t["from_code"]) if t["from_code"] in from_codes else 9
        ti = to_codes.index(t["to_code"]) if t["to_code"] in to_codes else 9
        known = sum(1 for st in (t.get("availability") or {}).values() if st.get("kind") not in (None, "UNKNOWN"))
        return (fi + ti, -known)

    best_row: dict[str, dict] = {}
    for t in direct:
        cur = best_row.get(t["number"])
        if cur is None or rank(t) < rank(cur):
            if cur is not None:
                t.setdefault("also", []).append(f"{cur['from_code']}→{cur['to_code']}")
            best_row[t["number"]] = t
        else:
            cur.setdefault("also", []).append(f"{t['from_code']}→{t['to_code']}")
    direct = sorted(best_row.values(), key=lambda t: t["dep"])
    confirmable = []
    for t in direct:
        cls, st = best_status(t, classes or [])
        t["best_class"] = cls
        t["best_chance"] = (st or {}).get("chance")
        if (st or {}).get("chance", 0) and st["chance"] >= 0.6:
            confirmable.append(t)
    connecting: list[dict] = []
    fastest = min((t["duration_h"] for t in direct), default=None)
    max_total = fastest * 1.6 + 4 if fastest else None
    needs_connecting = len(confirmable) < 2
    if needs_connecting and with_connecting:
        connecting = await search_connecting(a["code"], b["code"], d, classes=classes, max_total_h=max_total)
    return {
        "from": a, "to": b, "date": d.isoformat(),
        "from_codes": from_codes, "to_codes": to_codes,
        "direct": direct,
        "confirmable_direct": [t["number"] for t in confirmable],
        "connecting": connecting,
        "needs_connecting": needs_connecting,
        "max_total_h": max_total,
        "links": booking_links(a["code"], b["code"], d),
        "note": "",
    }
