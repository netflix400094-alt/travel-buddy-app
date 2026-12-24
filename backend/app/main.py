"""Travel Buddy API."""
from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path
from typing import Any

import hashlib
import hmac
import os
import re
import time

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import memory, pipeline
from .config import BACKEND_DIR, settings
from .llm import llm
from .tools import trains as T

app = FastAPI(title="Travel Buddy", version="0.1.0")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])


def _passcode() -> str:
    return os.getenv("APP_PASSCODE", "").strip()


def _token(code: str) -> str:
    return hmac.new(code.encode(), b"travel-buddy-session", hashlib.sha256).hexdigest()


OPEN_PATHS = {"/api/health", "/api/login", "/api/session"}


@app.middleware("http")
async def _gate(request: Request, call_next):
    """When APP_PASSCODE is set (online hosting), every API call needs the session cookie."""
    code = _passcode()
    path = request.url.path
    if code and path.startswith("/api/") and path not in OPEN_PATHS and not _is_local(request):
        tok = request.cookies.get("tb_session") or request.headers.get("x-session") or ""
        if not hmac.compare_digest(tok, _token(code)):
            return JSONResponse({"detail": "passcode required"}, status_code=401)
    return await call_next(request)


def _is_local(request: Request) -> bool:
    """Direct use on this PC needs no passcode; anything arriving through a tunnel/proxy does."""
    host = request.client.host if request.client else ""
    proxied = any(h in request.headers for h in ("cf-connecting-ip", "x-forwarded-for", "x-real-ip", "forwarded"))
    return host in ("127.0.0.1", "::1", "localhost") and not proxied


class LoginIn(BaseModel):
    passcode: str


_fails: dict[str, list[float]] = {}


@app.get("/api/session")
def session(request: Request) -> dict:
    code = _passcode()
    ok = not code or _is_local(request) or hmac.compare_digest(request.cookies.get("tb_session") or "", _token(code))
    return {"required": bool(code), "ok": ok}


@app.post("/api/login")
def login(body: LoginIn, request: Request) -> Response:
    code = _passcode()
    ip = request.client.host if request.client else "?"
    recent = [t for t in _fails.get(ip, []) if time.time() - t < 600]
    if len(recent) >= 8:
        raise HTTPException(429, "too many attempts; wait 10 minutes")
    if code and not hmac.compare_digest(body.passcode.strip(), code):
        _fails[ip] = recent + [time.time()]
        raise HTTPException(401, "wrong passcode")
    r = JSONResponse({"ok": True})
    if code:
        r.set_cookie("tb_session", _token(code), max_age=90 * 86400, httponly=True, samesite="lax",
                     secure=request.url.scheme == "https" or request.headers.get("x-forwarded-proto") == "https")
    return r


@app.on_event("startup")
async def _startup() -> None:
    import asyncio

    pipeline.bind_loop()
    asyncio.create_task(llm.probe())


class NewTrip(BaseModel):
    origin: str = Field(..., min_length=2)
    destination: str = Field(..., min_length=2)
    travellers: int = 1
    gender: str = "any"  # female | male | mixed | any
    style: str = "balanced"  # budget | balanced | comfort
    start_date: str | None = None
    home: str | None = None


class DaysIn(BaseModel):
    days: int = Field(..., ge=1, le=14)
    start_date: str


class BudgetIn(BaseModel):
    budget: float = Field(..., gt=0)


class AllocIn(BaseModel):
    allocation: dict[str, float]


class TransportIn(BaseModel):
    home: str | None = None
    prefs: dict[str, Any] = {}


class ChooseIn(BaseModel):
    option_id: str


class RedateIn(BaseModel):
    start_date: str


class ExpenseIn(BaseModel):
    category: str = Field(..., pattern="^(travel|stay|food|local|shopping|other)$")
    amount: float = Field(..., gt=0, lt=1_000_000)
    note: str = Field("", max_length=120)
    day: int | None = None


class FeedbackIn(BaseModel):
    agent: str
    rating: int = Field(..., ge=1, le=5)
    comment: str = ""


def _trip(tid: str) -> dict:
    t = memory.load_trip(tid)
    if not t:
        raise HTTPException(404, "trip not found")
    return t


def _public(t: dict) -> dict:
    out = dict(t)
    out.pop("wikivoyage", None)
    return out


@app.get("/api/health")
def health() -> dict:
    import os

    sources = {
        "AI (Groq)": bool(os.getenv("GROQ_API_KEY", "").strip()),
        "Web search (Serper)": bool(os.getenv("SERPER_API_KEY", "").strip()),
        "Traveller pages (Tavily)": bool(os.getenv("TAVILY_API_KEY", "").strip()),
        "Live train seats (irctc.dev)": bool((os.getenv("IRCTC_API_KEY") or os.getenv("IRCTC_DEV_API_KEY") or "").strip()),
        "Live train seats (RapidAPI)": bool(os.getenv("RAPIDAPI_KEY", "").strip()),
    }
    return {"ok": True, "llm": llm.status(), "agents": pipeline.AGENT_META, "knowledge": memory.agent_stats()[0], "sources": sources}


@app.post("/api/llm/reload")
def llm_reload() -> dict:
    llm.reload()
    return llm.status()


@app.get("/api/agents")
def agents() -> dict:
    return {"agents": pipeline.AGENT_META, "stats": memory.agent_stats()}


@app.get("/api/trips")
def trips() -> list[dict]:
    return memory.list_trips()


@app.post("/api/trip")
async def create_trip(body: NewTrip) -> dict:
    start = body.start_date or (date.today() + timedelta(days=14)).isoformat()
    tid = memory.new_trip(
        {
            "origin_text": body.origin.strip(),
            "destination_text": body.destination.strip(),
            "home_text": (body.home or "").strip() or None,
            "travellers": max(1, body.travellers),
            "gender": body.gender,
            "style": body.style,
            "travel_style": body.style,
            "start_date": start,
            "travel_month": pipeline.month_name(start),
            "stage": "research",
            "status": "running",
        }
    )
    pipeline.launch(tid, "research", pipeline.research)
    return {"id": tid}


@app.delete("/api/trip/{tid}")
def delete_trip(tid: str) -> dict:
    if not memory.delete_trip(tid):
        raise HTTPException(404, "trip not found")
    return {"ok": True}


@app.post("/api/trip/{tid}/restore")
async def restore_trip(tid: str, request: Request) -> dict:
    """The phone/PC hands back its saved copy of a trip the restarted server no longer has."""
    import json as _json

    if not re.fullmatch(r"[0-9a-f]{12}", tid):
        raise HTTPException(400, "bad trip id")
    raw = await request.body()
    if len(raw) > 3_000_000:
        raise HTTPException(413, "trip copy too large")
    try:
        data = _json.loads(raw)
    except ValueError:
        raise HTTPException(400, "not JSON") from None
    if not isinstance(data, dict) or data.get("id") != tid or not data.get("destination_text"):
        raise HTTPException(400, "not a trip copy")
    if memory.load_trip(tid):
        return {"ok": True, "existed": True}
    if data.get("status") == "running":
        data["status"] = "ready"  # a copy taken mid-run would otherwise spin forever
    data.pop("wikivoyage", None)
    memory.restore_trip(tid, data)
    return {"ok": True, "restored": True}


@app.get("/api/trip/{tid}")
def get_trip(tid: str) -> dict:
    return _public(_trip(tid))


@app.post("/api/trip/{tid}/research")
async def rerun_research(tid: str) -> dict:
    _trip(tid)
    pipeline.launch(tid, "research", pipeline.research)
    return {"ok": True}


@app.post("/api/trip/{tid}/days")
async def set_days(tid: str, body: DaysIn) -> dict:
    t = _trip(tid)
    t["days"] = body.days
    t["start_date"] = body.start_date
    t["travel_month"] = pipeline.month_name(body.start_date)
    t["nights"] = max(0, body.days - 1)
    memory.save_trip(tid, t)
    pipeline.launch(tid, "itinerary", pipeline.itinerary)
    return {"ok": True}


@app.post("/api/trip/{tid}/budget")
async def set_budget(tid: str, body: BudgetIn) -> dict:
    t = _trip(tid)
    t["budget"] = body.budget
    memory.save_trip(tid, t)
    await pipeline._guard(tid, "budget", pipeline.budget)  # fast: run inline
    return _public(_trip(tid))


@app.put("/api/trip/{tid}/allocation")
def set_allocation(tid: str, body: AllocIn) -> dict:
    t = _trip(tid)
    alloc = {k: int(round(v)) for k, v in body.allocation.items()}
    t["allocation"] = alloc
    t["budget"] = sum(alloc.values())
    memory.save_trip(tid, t)
    return {"ok": True, "allocation": alloc, "budget": t["budget"]}


@app.post("/api/trip/{tid}/transport")
async def plan_transport(tid: str, body: TransportIn) -> dict:
    t = _trip(tid)
    if body.home:
        t["home_text"] = body.home.strip()
        t.pop("home", None)
    t["prefs"] = body.prefs or {}
    memory.save_trip(tid, t)
    pipeline.launch(tid, "transport", pipeline.transport)
    return {"ok": True}


@app.post("/api/trip/{tid}/choose")
async def choose(tid: str, body: ChooseIn) -> dict:
    t = _trip(tid)
    opts = (t.get("transport") or {}).get("options", [])
    if not any(o["id"] == body.option_id for o in opts):
        raise HTTPException(400, "unknown option")
    t["transport"]["chosen_id"] = body.option_id
    memory.save_trip(tid, t)
    pipeline.launch(tid, "finalize", pipeline.finalize)
    return {"ok": True}


@app.post("/api/trip/{tid}/redate")
async def redate(tid: str, body: RedateIn) -> dict:
    t = _trip(tid)
    d = _date_or_400(body.start_date)
    if d < date.today():
        raise HTTPException(400, "date is in the past")
    t["start_date"] = d.isoformat()
    t["travel_month"] = pipeline.month_name(t["start_date"])
    t["status"] = "running"
    memory.save_trip(tid, t)
    pipeline.launch(tid, "redate", pipeline.redate)
    return {"ok": True}


def _expense_summary(t: dict) -> dict:
    ex = t.get("expenses") or []
    by: dict[str, int] = {}
    for e in ex:
        by[e["category"]] = by.get(e["category"], 0) + int(e["amount"])
    spent = sum(by.values())
    return {"items": ex, "by_category": by, "spent": spent, "budget": int(t.get("budget") or 0),
            "left": int(t.get("budget") or 0) - spent}


@app.get("/api/trip/{tid}/expenses")
def list_expenses(tid: str) -> dict:
    return _expense_summary(_trip(tid))


@app.post("/api/trip/{tid}/expenses")
def add_expense(tid: str, body: ExpenseIn) -> dict:
    """Log real spending on the trip. Real prices teach the cost models (the learner)."""
    t = _trip(tid)
    e = {"id": hashlib.md5(f"{time.time()}{body.note}".encode()).hexdigest()[:8], "category": body.category,
         "amount": int(round(body.amount)), "note": body.note.strip(), "day": body.day, "ts": time.time()}
    t.setdefault("expenses", []).append(e)
    memory.save_trip(tid, t)
    dest = (t.get("destination") or {}).get("name", "").lower()
    n = int(t.get("travellers") or 1)
    if dest and body.category == "food":
        memory.record("price", f"food:{dest}:actual_per_person_meal", body.amount / n, source="user expense", confidence=0.9)
    if dest and body.category == "stay" and re.search(r"night|room|hotel|stay|homestay", body.note, re.I):
        memory.record("price", f"stay:{dest}:actual_per_night", body.amount, source="user expense", confidence=0.9)
    if dest and body.category == "local" and re.search(r"scoot|bike|rent", body.note, re.I):
        memory.record("fare", f"rental:{dest}:actual_per_day", body.amount, source="user expense", confidence=0.9)
    return _expense_summary(t)


@app.delete("/api/trip/{tid}/expenses/{eid}")
def delete_expense(tid: str, eid: str) -> dict:
    t = _trip(tid)
    t["expenses"] = [e for e in t.get("expenses") or [] if e.get("id") != eid]
    memory.save_trip(tid, t)
    return _expense_summary(t)


def _share_text(t: dict) -> str:
    d = (t.get("destination") or {}).get("name", "trip")
    o = (t.get("origin") or {}).get("name", "")
    lines = [f"🧳 {o} → {d} · {t.get('days')} days from {t.get('start_date')} · {t.get('travellers')} traveller(s)"]
    op = pipeline.chosen_option(t)
    if op:
        lines.append(f"\n🚦 Getting there: {op['title']} (≈₹{op['cost_total']:,})")
        for l in op.get("legs", []):
            when = f" {l['depart']}" if l.get("depart") else ""
            lines.append(f"  • {l['title']}{when} ₹{l.get('cost', 0):,}")
    for day in (t.get("itinerary") or {}).get("days", []):
        lines.append(f"\n📅 Day {day['day']}: {day['title']}")
        for it in day["items"]:
            if it.get("kind") in ("place", "meal"):
                lines.append(f"  {it.get('time', '')} {it['title']}")
    stay = (t.get("stay") or {}).get("recommended")
    if stay:
        lines.append(f"\n🏨 Stay: {stay['label']} ~₹{stay['per_night']:,}/night")
    if t.get("estimate_total"):
        lines.append(f"💰 Estimated total: ₹{int(t['estimate_total']):,}")
    notes = [n["text"] for n in (t.get("notes") or {}).get("notes", [])[:4]]
    if notes:
        lines.append("\n⚠️ Know before you go:")
        lines += [f"  • {n}" for n in notes]
    lines.append("\nPlanned with Travel Buddy")
    return "\n".join(lines)


@app.get("/api/trip/{tid}/share")
def share(tid: str) -> PlainTextResponse:
    return PlainTextResponse(_share_text(_trip(tid)))


def _ics_escape(s: str) -> str:
    return re.sub(r"([,;\\])", r"\\\1", s).replace("\n", "\\n")


@app.get("/api/trip/{tid}/calendar.ics")
def ics(tid: str) -> Response:
    """Every itinerary stop as a calendar event (import into Google/Apple Calendar)."""
    t = _trip(tid)
    start = date.fromisoformat(t["start_date"])
    ev = []
    for day in (t.get("itinerary") or {}).get("days", []):
        dd = start + timedelta(days=day["day"] - 1)
        for i, it in enumerate(day["items"]):
            m = re.match(r"(\d{1,2}):(\d{2})\s*(AM|PM)?", it.get("time") or "", re.I)
            if not m or it.get("kind") not in ("place", "meal", "note"):
                continue
            hh, mm = int(m.group(1)), int(m.group(2))
            if m.group(3):
                hh = hh % 12 + (12 if m.group(3).upper() == "PM" else 0)
            dur = float(it.get("hours") or it.get("duration_h") or (1.0 if it.get("kind") == "meal" else 0.5))
            st = f"{dd.strftime('%Y%m%d')}T{hh:02d}{mm:02d}00"
            end_min = hh * 60 + mm + int(dur * 60)
            end_min = min(end_min, 23 * 60 + 59)
            en = f"{dd.strftime('%Y%m%d')}T{end_min // 60:02d}{end_min % 60:02d}00"
            loc = f"{it['lat']},{it['lon']}" if it.get("lat") else (t.get("destination") or {}).get("name", "")
            ev.append("\r\n".join([
                "BEGIN:VEVENT", f"UID:{tid}-{day['day']}-{i}@travelbuddy", f"DTSTAMP:{date.today().strftime('%Y%m%d')}T000000",
                f"DTSTART;TZID=Asia/Kolkata:{st}", f"DTEND;TZID=Asia/Kolkata:{en}", f"SUMMARY:{_ics_escape(it['title'])}",
                f"DESCRIPTION:{_ics_escape((it.get('detail') or '')[:300])}", f"LOCATION:{_ics_escape(loc)}", "END:VEVENT"]))
    body = "\r\n".join(["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Travel Buddy//EN", "CALSCALE:GREGORIAN", *ev, "END:VCALENDAR"]) + "\r\n"
    name = re.sub(r"[^A-Za-z0-9]+", "-", (t.get("destination") or {}).get("name", "trip"))
    return Response(body, media_type="text/calendar", headers={"Content-Disposition": f'attachment; filename="{name}-itinerary.ics"'})


@app.post("/api/trip/{tid}/feedback")
def feedback(tid: str, body: FeedbackIn) -> dict:
    _trip(tid)
    memory.add_feedback(tid, body.agent, body.rating, body.comment)
    return {"ok": True}


# ---- trains tab ----

@app.get("/api/stations")
def stations(q: str) -> list[dict]:
    return [{k: s.get(k) for k in ("code", "name", "state")} for s in T.search_stations(q, limit=10)]


def _date_or_400(date_: str | None) -> date:
    try:
        return date.fromisoformat(date_) if date_ else date.today() + timedelta(days=7)
    except ValueError as exc:
        raise HTTPException(400, "bad date") from exc


@app.get("/api/trains/search")
async def trains_search(frm: str, to: str, date_: str | None = None, classes: str | None = None, connecting: bool = True) -> dict:
    cls = [c.strip().upper() for c in classes.split(",")] if classes else None
    return await T.plan(frm, to, _date_or_400(date_), classes=cls, with_connecting=connecting)


@app.get("/api/trains/live")
async def trains_live(train: str, frm: str, to: str, cls: str, date_: str | None = None) -> dict:
    """On-demand live seat check for one train + class (the ⚡ button)."""
    if not re.fullmatch(r"\d{5}", train) or not re.fullmatch(r"[A-Z0-9]{1,5}", frm.upper()) or not re.fullmatch(r"[A-Z0-9]{1,5}", to.upper()) or not re.fullmatch(r"[A-Z0-9]{2}", cls.upper()):
        raise HTTPException(400, "bad train, station or class")
    return await T.check_one(train, frm.upper(), to.upper(), cls.upper(), _date_or_400(date_))


@app.get("/api/trains/connecting")
async def trains_connecting(frm: str, to: str, date_: str | None = None, classes: str | None = None, max_total_h: float | None = None) -> dict:
    """Two-leg routes via junctions; fetched separately so direct results show immediately."""
    cls = [c.strip().upper() for c in classes.split(",")] if classes else None
    d = _date_or_400(date_)
    a = T.with_coords(await T.resolve_station(frm))
    b = T.with_coords(await T.resolve_station(to))
    if not a or not b:
        return {"connecting": [], "error": "Could not resolve stations"}
    return {"connecting": await T.search_connecting(a["code"], b["code"], d, classes=cls, max_total_h=max_total_h)}


# ---- static frontend (after `npm run build`) ----
STATIC = BACKEND_DIR / "static"
if STATIC.exists():
    app.mount("/assets", StaticFiles(directory=STATIC / "assets"), name="assets")

    @app.get("/{path:path}")
    def spa(path: str) -> FileResponse:
        # the app shell must always be revalidated so phones pick up new builds; hashed assets can cache
        fresh = {"Cache-Control": "no-cache"}
        f = STATIC / path
        if path and f.is_file():
            return FileResponse(f, headers=fresh if path in ("sw.js", "manifest.webmanifest", "index.html") else None)
        return FileResponse(STATIC / "index.html", headers=fresh)
