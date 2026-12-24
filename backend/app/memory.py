"""Persistent knowledge store shared by all agents.

This is the "gets better after each use" part: every price an agent sees, every tip it extracts,
every rating it computes and every edit the user makes is recorded here. Agents read priors from
it before estimating anything, so estimates converge towards reality over time.
"""
from __future__ import annotations

import json
import math
import sqlite3
import time
import uuid
from typing import Any

from .config import settings

SCHEMA = """
CREATE TABLE IF NOT EXISTS observations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL,          -- fare | price | duration | rating | days
    key TEXT NOT NULL,           -- e.g. bus:bengaluru>wayanad:sleeper
    value REAL NOT NULL,
    unit TEXT DEFAULT 'INR',
    source TEXT,                 -- url or 'user' or agent name
    confidence REAL DEFAULT 0.5, -- 0..1
    ts REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_obs ON observations(kind, key);
CREATE TABLE IF NOT EXISTS tips (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    destination TEXT NOT NULL,
    category TEXT,               -- warning | safety | timing | money | food | local | general
    text TEXT NOT NULL,
    source TEXT,
    score REAL DEFAULT 1,
    ts REAL NOT NULL,
    UNIQUE(destination, text)
);
CREATE TABLE IF NOT EXISTS place_ratings (
    destination TEXT NOT NULL,
    place TEXT NOT NULL,
    rating REAL,
    votes INTEGER,
    source TEXT,
    ts REAL NOT NULL,
    PRIMARY KEY (destination, place, source)
);
CREATE TABLE IF NOT EXISTS trips (
    id TEXT PRIMARY KEY,
    data TEXT NOT NULL,
    created REAL NOT NULL,
    updated REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS agent_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    agent TEXT NOT NULL,
    trip_id TEXT,
    ok INTEGER,
    ms INTEGER,
    note TEXT,
    ts REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS feedback (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    trip_id TEXT,
    agent TEXT,
    rating INTEGER,
    comment TEXT,
    ts REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS kv (
    k TEXT PRIMARY KEY,
    v TEXT,
    ts REAL
);
"""


def _conn() -> sqlite3.Connection:
    c = sqlite3.connect(settings.db_path, timeout=30)
    c.row_factory = sqlite3.Row
    c.executescript(SCHEMA)
    return c


def norm(s: str) -> str:
    return " ".join((s or "").lower().replace("_", " ").split())


# ---------- observations / priors ----------

def record(kind: str, key: str, value: float, *, unit: str = "INR", source: str = "", confidence: float = 0.5) -> None:
    if value is None or not math.isfinite(float(value)):
        return
    with _conn() as c:
        c.execute(
            "INSERT INTO observations(kind,key,value,unit,source,confidence,ts) VALUES (?,?,?,?,?,?,?)",
            (kind, norm(key), float(value), unit, source, confidence, time.time()),
        )


def record_many(rows: list[tuple[str, str, float, str, str, float]]) -> None:
    """Batch insert of (kind, key, value, unit, source, confidence) in one transaction."""
    rows = [r for r in rows if r[2] is not None and math.isfinite(float(r[2]))]
    if not rows:
        return
    now = time.time()
    with _conn() as c:
        c.executemany(
            "INSERT INTO observations(kind,key,value,unit,source,confidence,ts) VALUES (?,?,?,?,?,?,?)",
            [(k, norm(key), float(v), u, s, cf, now) for k, key, v, u, s, cf in rows],
        )


def prior(kind: str, key: str, *, half_life_days: float = 120.0) -> dict | None:
    """Time-decayed, confidence-weighted mean of what we've seen before for this key."""
    with _conn() as c:
        rows = c.execute(
            "SELECT value, confidence, ts, source FROM observations WHERE kind=? AND key=? ORDER BY ts DESC LIMIT 200",
            (kind, norm(key)),
        ).fetchall()
    if not rows:
        return None
    now = time.time()
    num = den = 0.0
    for r in rows:
        age_days = (now - r["ts"]) / 86400
        w = max(0.05, r["confidence"]) * (0.5 ** (age_days / half_life_days))
        num += w * r["value"]
        den += w
    if den == 0:
        return None
    return {"value": num / den, "n": len(rows), "last_source": rows[0]["source"], "last_ts": rows[0]["ts"]}


def blend(kind: str, key: str, model_value: float, *, model_weight: float = 1.0) -> tuple[float, str]:
    """Blend a fresh model/heuristic estimate with the learned prior. Returns (value, basis)."""
    p = prior(kind, key)
    if not p:
        return model_value, "model"
    w_prior = min(3.0, 0.5 + 0.5 * p["n"])
    v = (model_value * model_weight + p["value"] * w_prior) / (model_weight + w_prior)
    return v, f"learned from {p['n']} past observation(s)"


# ---------- tips ----------

def add_tip(destination: str, text: str, *, category: str = "general", source: str = "", score: float = 1.0) -> None:
    text = " ".join(text.split())
    if len(text) < 12:
        return
    with _conn() as c:
        c.execute(
            "INSERT INTO tips(destination,category,text,source,score,ts) VALUES (?,?,?,?,?,?) "
            "ON CONFLICT(destination,text) DO UPDATE SET score=score+excluded.score, ts=excluded.ts",
            (norm(destination), category, text[:400], source, score, time.time()),
        )


def tips_for(destination: str, limit: int = 40) -> list[dict]:
    with _conn() as c:
        rows = c.execute(
            "SELECT category, text, source, score FROM tips WHERE destination=? ORDER BY score DESC, ts DESC LIMIT ?",
            (norm(destination), limit),
        ).fetchall()
    return [dict(r) for r in rows]


# ---------- place ratings ----------

def save_rating(destination: str, place: str, rating: float | None, votes: int | None, source: str) -> None:
    with _conn() as c:
        c.execute(
            "INSERT OR REPLACE INTO place_ratings VALUES (?,?,?,?,?,?)",
            (norm(destination), norm(place), rating, votes, source, time.time()),
        )


def ratings_for(destination: str) -> dict[str, list[dict]]:
    with _conn() as c:
        rows = c.execute("SELECT place, rating, votes, source FROM place_ratings WHERE destination=?", (norm(destination),)).fetchall()
    out: dict[str, list[dict]] = {}
    for r in rows:
        out.setdefault(r["place"], []).append(dict(r))
    return out


# ---------- trips ----------

def new_trip(data: dict) -> str:
    tid = uuid.uuid4().hex[:12]
    now = time.time()
    data = {**data, "id": tid, "created": now}
    with _conn() as c:
        c.execute("INSERT INTO trips VALUES (?,?,?,?)", (tid, json.dumps(data, default=str), now, now))
    return tid


def restore_trip(tid: str, data: dict) -> bool:
    """Put back a trip a device kept a copy of (the free cloud disk is wiped on restart). Never overwrites."""
    now = time.time()
    with _conn() as c:
        n = c.execute("INSERT OR IGNORE INTO trips VALUES (?,?,?,?)",
                      (tid, json.dumps(data, default=str), float(data.get("created") or now), now)).rowcount
    return n > 0


def load_trip(tid: str) -> dict | None:
    with _conn() as c:
        row = c.execute("SELECT data FROM trips WHERE id=?", (tid,)).fetchone()
    return json.loads(row["data"]) if row else None


def save_trip(tid: str, data: dict) -> None:
    with _conn() as c:
        c.execute("UPDATE trips SET data=?, updated=? WHERE id=?", (json.dumps(data, default=str), time.time(), tid))


def delete_trip(tid: str) -> bool:
    with _conn() as c:
        n = c.execute("DELETE FROM trips WHERE id=?", (tid,)).rowcount
    return n > 0


def list_trips(limit: int = 30) -> list[dict]:
    with _conn() as c:
        rows = c.execute("SELECT id, data, updated FROM trips ORDER BY updated DESC LIMIT ?", (limit,)).fetchall()
    out = []
    for r in rows:
        d = json.loads(r["data"])
        out.append(
            {
                "id": r["id"],
                "updated": r["updated"],
                "origin": d.get("origin", {}).get("name"),
                "destination": d.get("destination", {}).get("name"),
                "days": d.get("days"),
                "budget": d.get("budget"),
                "stage": d.get("stage"),
            }
        )
    return out


# ---------- agent telemetry / feedback ----------

def log_run(agent: str, trip_id: str | None, ok: bool, ms: int, note: str = "") -> None:
    with _conn() as c:
        c.execute(
            "INSERT INTO agent_runs(agent,trip_id,ok,ms,note,ts) VALUES (?,?,?,?,?,?)",
            (agent, trip_id, int(ok), ms, note[:300], time.time()),
        )


def add_feedback(trip_id: str, agent: str, rating: int, comment: str) -> None:
    with _conn() as c:
        c.execute(
            "INSERT INTO feedback(trip_id,agent,rating,comment,ts) VALUES (?,?,?,?,?)",
            (trip_id, agent, rating, comment[:1000], time.time()),
        )


def agent_stats() -> list[dict]:
    with _conn() as c:
        runs = c.execute(
            "SELECT agent, COUNT(*) n, AVG(ok) ok_rate, AVG(ms) avg_ms, MAX(ts) last FROM agent_runs GROUP BY agent"
        ).fetchall()
        fb = c.execute("SELECT agent, AVG(rating) r, COUNT(*) n FROM feedback GROUP BY agent").fetchall()
        obs = c.execute("SELECT COUNT(*) n FROM observations").fetchone()["n"]
        tips = c.execute("SELECT COUNT(*) n FROM tips").fetchone()["n"]
    fbm = {r["agent"]: dict(r) for r in fb}
    out = []
    for r in runs:
        d = dict(r)
        d["feedback"] = fbm.get(r["agent"])
        out.append(d)
    return [{"agent": "_totals", "observations": obs, "tips": tips}] + out


def kv_get(k: str, default: Any = None) -> Any:
    with _conn() as c:
        row = c.execute("SELECT v FROM kv WHERE k=?", (k,)).fetchone()
    return json.loads(row["v"]) if row else default


def kv_set(k: str, v: Any) -> None:
    with _conn() as c:
        c.execute("INSERT OR REPLACE INTO kv VALUES (?,?,?)", (k, json.dumps(v, default=str), time.time()))
