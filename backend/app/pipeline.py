"""Stage orchestration. Each stage runs as a background task and updates the trip record the UI polls."""
from __future__ import annotations

import asyncio
import traceback
from datetime import date

from . import memory
from .agents.advisory import FoodAgent, Learner, PackingAgent, SafetyAdvisor, StayAgent, StyleAgent, TravelNotes
from .agents.base import TripContext
from .agents.planning import BudgetAllocator, ItineraryArchitect
from .agents.research import DaysAdvisor, DestinationScout, ReviewAnalyst
from .agents.transport import TransportPlanner
from .tools import pricing as pricing_tool

AGENTS = {
    a.name: a
    for a in (
        DestinationScout(), ReviewAnalyst(), DaysAdvisor(), ItineraryArchitect(), BudgetAllocator(), TransportPlanner(),
        StayAgent(), FoodAgent(), SafetyAdvisor(), StyleAgent(), PackingAgent(), TravelNotes(), Learner(),
    )
}
AGENT_META = [
    {"name": a.name, "title": a.title, "emoji": a.emoji, "description": a.description}
    for a in AGENTS.values()
]

_tasks: dict[str, asyncio.Future] = {}
LOOP: asyncio.AbstractEventLoop | None = None  # set at app startup so sync endpoints can launch work


def bind_loop() -> None:
    global LOOP
    LOOP = asyncio.get_running_loop()


def _ctx(trip_id: str) -> TripContext:
    trip = memory.load_trip(trip_id)
    if not trip:
        raise KeyError(trip_id)
    return TripContext(trip)


async def _guard(trip_id: str, stage: str, coro) -> None:
    ctx = _ctx(trip_id)
    ctx.trip["status"] = "running"
    ctx.trip["stage"] = stage
    ctx.trip["error"] = None
    ctx.save()
    try:
        await coro(ctx)
        ctx.trip["status"] = "ready"
    except Exception as exc:  # noqa: BLE001
        traceback.print_exc()
        ctx.trip["status"] = "error"
        ctx.trip["error"] = f"{type(exc).__name__}: {exc}"[:300]
        ctx.log("pipeline", f"Stage {stage} failed: {ctx.trip['error']}", "error")
    ctx.save()


def launch(trip_id: str, stage: str, coro) -> None:
    old = _tasks.get(trip_id)
    if old and not old.done():
        old.cancel()
    try:
        asyncio.get_running_loop()
        _tasks[trip_id] = asyncio.create_task(_guard(trip_id, stage, coro))
    except RuntimeError:
        # called from a worker thread (sync endpoint): hand the coroutine to the main loop
        if LOOP is None:
            raise RuntimeError("event loop not bound; call bind_loop() at startup")
        _tasks[trip_id] = asyncio.run_coroutine_threadsafe(_guard(trip_id, stage, coro), LOOP)


# ---- stages ----

async def research(ctx: TripContext) -> None:
    if await AGENTS["scout"](ctx) is None:
        raise RuntimeError(ctx.trip.get("events", [{}])[-1].get("msg", "scout failed"))
    await AGENTS["reviews"](ctx)
    await AGENTS["days"](ctx)
    ctx.trip["stage"] = "days"


async def itinerary(ctx: TripContext) -> None:
    from .agents.research import apply_activity_seasons, apply_closures
    from .tools.season import region_key

    for p in ctx.trip.get("places", []):
        p.pop("closed_season", None)
        p.pop("closed_rule", None)
    apply_closures(ctx.trip.get("places", []), [m["text"] for m in ctx.trip.get("must_know", [])], ctx.trip.get("travel_month"))
    shut = apply_activity_seasons(ctx.trip.get("places", []), ctx.trip["destination"], ctx.trip.get("travel_month"),
                                  region_key(ctx.trip["destination"], (ctx.trip.get("weather") or {}).get("elevation")))
    if shut:
        ctx.log("pipeline", "Not running this month: " + ", ".join(p["name"] for p in shut), "warn")
    await AGENTS["itinerary"](ctx)
    if ctx.trip.get("budget"):
        await AGENTS["budget"](ctx)
    ctx.trip["stage"] = "budget"


async def budget(ctx: TripContext) -> None:
    await AGENTS["budget"](ctx)
    ctx.trip["stage"] = "budget"  # stay here: the home address + "Find my routes" form lives on this step


async def transport(ctx: TripContext) -> None:
    await AGENTS["transport"](ctx)
    ctx.trip["price_outlook"] = pricing_tool.summary(ctx.trip)
    ctx.trip["stage"] = "choose"


def chosen_option(trip: dict) -> dict | None:
    t = trip.get("transport") or {}
    return next((o for o in t.get("options", []) if o["id"] == t.get("chosen_id")), None)


def reconcile(trip: dict) -> dict:
    """Planned cost per budget category vs what the user allocated."""
    n = int(trip.get("travellers") or 1)
    op = chosen_option(trip) or {}
    travel = sum((l.get("cost") or 0) for l in op.get("legs", []) if l.get("mode") != "local")
    local = sum((l.get("cost") or 0) for l in op.get("legs", []) if l.get("mode") == "local")
    fees = 0
    extras = 0
    groups: set[str] = set()
    for d in (trip.get("itinerary") or {}).get("days", []):
        for it in d["items"]:
            if it.get("kind") == "place" and it.get("entry_fee_inr"):
                fees += int(it["entry_fee_inr"]) * n
            x = it.get("extra") if it.get("kind") == "place" else None
            if x and x.get("inr_pp") and not (x.get("group") and x["group"] in groups):
                extras += int(x["inr_pp"]) * n
                if x.get("group"):
                    groups.add(x["group"])
    fees += extras
    stay = ((trip.get("stay") or {}).get("recommended") or {}).get("total", 0)
    food = ((trip.get("food") or {}).get("recommended") or {}).get("total", 0)
    alloc = trip.get("allocation") or {}
    planned = {"travel": int(travel), "stay": int(stay), "food": int(food), "local": int(local + fees),
               "shopping": int(alloc.get("shopping", 0)), "buffer": int(alloc.get("buffer", 0))}
    rows = [{"key": k, "planned": v, "allocated": int(alloc.get(k, 0)), "diff": int(v - alloc.get(k, 0))} for k, v in planned.items()]
    core = planned["travel"] + planned["stay"] + planned["food"] + planned["local"]
    out = {"rows": rows, "core_total": core, "with_extras": core + planned["shopping"] + planned["buffer"],
           "budget": int(trip.get("budget") or 0), "entry_fees": fees, "extras": extras, "per_person": int(core / n)}
    out["over_by"] = max(0, out["with_extras"] - out["budget"]) if out["budget"] else 0
    trip["cost_check"] = out
    trip["estimate_total"] = core
    return out


async def finalize(ctx: TripContext) -> None:
    op = chosen_option(ctx.trip)
    if op and (op.get("arrive_dest_h") is not None or op.get("leave_dest_h") is not None):
        ctx.trip["itinerary_window"] = {"arrive_h": op.get("arrive_dest_h"), "leave_h": op.get("leave_dest_h")}
        ctx.log("pipeline", f"Re-timing itinerary: you reach at {op.get('arrive_dest')} on day 1 and leave at {op.get('leave_dest')} on the last day")
        ctx.save()
        await AGENTS["itinerary"](ctx)
    await AGENTS["stay"](ctx)
    await AGENTS["food"](ctx)
    await AGENTS["safety"](ctx)
    await AGENTS["style"](ctx)
    await AGENTS["packing"](ctx)
    await AGENTS["notes"](ctx)
    await AGENTS["learner"](ctx)
    reconcile(ctx.trip)
    try:
        await pricing_tool.ensure(ctx.trip)
        ctx.trip["price_outlook"] = pricing_tool.summary(ctx.trip)
        ctx.trip["price_calendar"] = pricing_tool.calendar(ctx.trip)
    except Exception as exc:  # noqa: BLE001
        ctx.log("pipeline", f"Price calendar skipped: {exc}", level="warn")
    ctx.trip["stage"] = "final"


async def redate(ctx: TripContext) -> None:
    """New start date: re-check closures/weather/itinerary, prices and transport, then rebuild the plan
    with the same kind of transport the user had chosen."""
    prev = (ctx.trip.get("transport") or {}).get("chosen_id")
    ctx.trip.pop("itinerary_window", None)
    ctx.trip.pop("market", None)
    ctx.log("pipeline", f"New dates: starting {ctx.trip['start_date']}. Re-checking prices, trains and weather.")
    await itinerary(ctx)
    if ctx.trip.get("home_text") or ctx.trip.get("home"):
        await transport(ctx)
        opts = (ctx.trip.get("transport") or {}).get("options", [])
        if opts:
            ids = [o["id"] for o in opts]
            ctx.trip["transport"]["chosen_id"] = prev if prev in ids else ids[0]
            ctx.save()
            await finalize(ctx)
            return
    ctx.trip["stage"] = "budget"


def month_name(d: str | None) -> str:
    try:
        return date.fromisoformat(d).strftime("%B") if d else date.today().strftime("%B")
    except Exception:  # noqa: BLE001
        return date.today().strftime("%B")
