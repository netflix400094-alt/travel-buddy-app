"""Agent base class + trip context. Every agent: has a name, logs what it does, times itself,
records telemetry, and never raises out of run() (falls back to a safe partial result)."""
from __future__ import annotations

import asyncio
import time
import traceback
from typing import Any

from .. import memory
from ..llm import llm


class TripContext:
    """Mutable planning state for one trip + live event log the UI streams."""

    def __init__(self, trip: dict) -> None:
        self.trip = trip
        self.trip.setdefault("events", [])
        self.trip.setdefault("agents", {})

    @property
    def id(self) -> str:
        return self.trip["id"]

    def log(self, agent: str, msg: str, level: str = "info", **extra: Any) -> None:
        ev = {"ts": time.time(), "agent": agent, "msg": msg[:300], "level": level}
        if extra:
            ev.update(extra)
        self.trip["events"].append(ev)
        self.trip["events"] = self.trip["events"][-300:]
        self.save()

    def status(self, agent: str, state: str) -> None:
        self.trip["agents"][agent] = {"state": state, "ts": time.time()}
        self.save()

    def save(self) -> None:
        memory.save_trip(self.id, self.trip)


class Agent:
    name = "agent"
    title = "Agent"
    emoji = "🤖"
    description = ""

    def __init__(self) -> None:
        self.llm = llm

    async def run(self, ctx: TripContext, **kw: Any) -> Any:  # pragma: no cover - overridden
        raise NotImplementedError

    async def __call__(self, ctx: TripContext, **kw: Any) -> Any:
        t0 = time.time()
        ctx.status(self.name, "running")
        ctx.log(self.name, f"{self.emoji} {self.title} started")
        try:
            out = await self.run(ctx, **kw)
            ms = int((time.time() - t0) * 1000)
            memory.log_run(self.name, ctx.id, True, ms)
            ctx.status(self.name, "done")
            ctx.log(self.name, f"✓ {self.title} finished in {ms/1000:.1f}s", "done")
            return out
        except Exception as exc:  # noqa: BLE001
            ms = int((time.time() - t0) * 1000)
            memory.log_run(self.name, ctx.id, False, ms, f"{type(exc).__name__}: {exc}")
            ctx.status(self.name, "failed")
            ctx.log(self.name, f"✗ {self.title} failed: {type(exc).__name__}: {str(exc)[:160]}", "error")
            traceback.print_exc()
            return None

    async def ask(self, system: str, user: str, **kw: Any) -> Any:
        """LLM helper; returns None in heuristic mode."""
        if not self.llm.available:
            return None
        try:
            out = await asyncio.wait_for(self.llm.complete(system, user, **kw), timeout=90)
        except Exception:  # noqa: BLE001
            return None
        if kw.get("json_mode", True) and not isinstance(out, dict):
            # models sometimes answer a JSON object request with a bare list or text: callers expect a dict
            return {"_list": out} if isinstance(out, list) else None
        return out


def inr(v: float | int | None) -> int:
    return int(round((v or 0) / 10.0) * 10)


def per_person(v: float, n: int) -> int:
    return int(round(v / max(1, n)))


def travel_style(trip: dict) -> str:
    """budget | balanced | comfort. (trip["style"] later holds the clothing/pose plan.)"""
    s = trip.get("travel_style") or trip.get("style")
    return s if isinstance(s, str) and s else "balanced"
