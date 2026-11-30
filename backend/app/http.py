"""Shared HTTP client with a small on-disk cache so repeated planning runs don't hammer sources."""
from __future__ import annotations

import asyncio
import hashlib
import json
import sqlite3
import time
from typing import Any

import httpx

from .config import settings

_DB = settings.db_path


def _conn() -> sqlite3.Connection:
    c = sqlite3.connect(_DB, timeout=30)
    c.execute(
        "CREATE TABLE IF NOT EXISTS http_cache (k TEXT PRIMARY KEY, body BLOB, status INTEGER, ts REAL)"
    )
    return c


def _key(method: str, url: str, params: Any, data: Any) -> str:
    raw = json.dumps([method, url, params, data], sort_keys=True, default=str)
    return hashlib.sha1(raw.encode()).hexdigest()


class Http:
    """Thin wrapper over httpx.AsyncClient: browser-like headers, retries, cache, politeness."""

    def __init__(self) -> None:
        self._client: httpx.AsyncClient | None = None
        self._sem = asyncio.Semaphore(8)
        self._last_hit: dict[str, float] = {}

    @property
    def client(self) -> httpx.AsyncClient:
        if self._client is None or self._client.is_closed:
            self._client = httpx.AsyncClient(
                headers={
                    "User-Agent": settings.user_agent,
                    "Accept-Language": "en-IN,en;q=0.9",
                    "Accept": "text/html,application/json;q=0.9,*/*;q=0.8",
                },
                timeout=httpx.Timeout(20.0, connect=10.0),
                follow_redirects=True,
            )
        return self._client

    async def _polite(self, url: str) -> None:
        host = httpx.URL(url).host or ""
        # Nominatim asks for max 1 req/s; be polite to everyone else too.
        min_gap = 1.1 if "nominatim" in host else 0.25
        now = time.time()
        wait = self._last_hit.get(host, 0) + min_gap - now
        if wait > 0:
            await asyncio.sleep(wait)
        self._last_hit[host] = time.time()

    async def request(
        self,
        method: str,
        url: str,
        *,
        params: dict | None = None,
        data: Any = None,
        json_body: Any = None,
        headers: dict | None = None,
        ttl: int | None = None,
        retries: int = 2,
        timeout: float | None = None,
    ) -> httpx.Response | None:
        ttl = settings.http_cache_ttl_s if ttl is None else ttl
        k = _key(method, url, params, data or json_body)
        if ttl > 0:
            with _conn() as c:
                row = c.execute("SELECT body, status, ts FROM http_cache WHERE k=?", (k,)).fetchone()
            if row and time.time() - row[2] < ttl:
                return httpx.Response(status_code=row[1], content=row[0], request=httpx.Request(method, url), extensions={"from_cache": True})
        last_exc: Exception | None = None
        for attempt in range(retries + 1):
            try:
                async with self._sem:
                    await self._polite(url)
                    r = await self.client.request(
                        method, url, params=params, data=data, json=json_body, headers=headers,
                        **({"timeout": timeout} if timeout else {}),
                    )
                if r.status_code < 500:
                    if ttl > 0 and r.status_code == 200:
                        with _conn() as c:
                            c.execute(
                                "INSERT OR REPLACE INTO http_cache VALUES (?,?,?,?)",
                                (k, r.content, r.status_code, time.time()),
                            )
                    return r
            except Exception as exc:  # noqa: BLE001 - network sources are flaky by nature
                last_exc = exc
            await asyncio.sleep(0.8 * (attempt + 1))
        if last_exc:
            return None
        return None

    async def get_text(self, url: str, **kw: Any) -> str | None:
        r = await self.request("GET", url, **kw)
        return r.text if r is not None and r.status_code == 200 else None

    async def get_json(self, url: str, **kw: Any) -> Any | None:
        r = await self.request("GET", url, **kw)
        if r is None or r.status_code != 200:
            return None
        try:
            return r.json()
        except Exception:  # noqa: BLE001
            return None

    async def post_json(self, url: str, body: Any, **kw: Any) -> Any | None:
        r = await self.request("POST", url, json_body=body, **kw)
        if r is None or r.status_code != 200:
            return None
        try:
            return r.json()
        except Exception:  # noqa: BLE001
            return None


http = Http()
