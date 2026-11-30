"""LLM access for agents, with a fallback chain so one rate limit never stalls planning.

Chain (first that works wins): Anthropic (if a key is set) -> Groq models in turn (each model has
its own per-minute token budget) -> Gemini (if the key works; a key without billing is detected and
skipped). Every agent still works when no provider answers (heuristic mode).
Responses are cached by prompt hash so re-planning the same trip costs no tokens.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import sqlite3
import time
from typing import Any

import httpx

from .config import settings

GROQ_MODELS = {
    "smart": ["openai/gpt-oss-120b", "qwen/qwen3.8-27b", "openai/gpt-oss-20b"],
    "fast": ["openai/gpt-oss-20b", "qwen/qwen3.8-27b", "openai/gpt-oss-120b"],
}


def _cache_conn() -> sqlite3.Connection:
    c = sqlite3.connect(settings.db_path, timeout=30)
    c.execute("CREATE TABLE IF NOT EXISTS llm_cache (k TEXT PRIMARY KEY, body TEXT, ts REAL)")
    return c


def extract_json(text: str) -> Any:
    """Pull the first JSON object/array out of a model reply, tolerating think-blocks, fences and chatter."""
    if text is None:
        return None
    t = re.sub(r"<think>.*?</think>", "", text, flags=re.S).strip()
    t = re.sub(r"^```(?:json)?\s*|\s*```$", "", t, flags=re.I | re.M)
    try:
        return json.loads(t)
    except Exception:  # noqa: BLE001
        pass
    for opener, closer in (("{", "}"), ("[", "]")):
        s = t.find(opener)
        e = t.rfind(closer)
        if s != -1 and e > s:
            chunk = t[s : e + 1]
            for cand in (chunk, re.sub(r",\s*([}\]])", r"\1", chunk)):
                try:
                    return json.loads(cand)
                except Exception:  # noqa: BLE001
                    continue
    return None


class RateLimited(Exception):
    def __init__(self, wait_s: float, msg: str = "") -> None:
        super().__init__(msg or f"rate limited, retry in {wait_s:.0f}s")
        self.wait_s = wait_s


class Unavailable(Exception):
    """Provider can't serve us at all (bad key, no billing, model gone)."""


class LLM:
    def __init__(self) -> None:
        self.provider = "none"
        self._lock = asyncio.Semaphore(2)  # free tiers are rate limited; keep concurrency low
        self._cool: dict[str, float] = {}  # target -> time it's usable again
        self._dead: set[str] = set()
        self.calls = 0
        self.failures = 0
        self.last_error = ""
        self.last_model = ""
        self._client: httpx.AsyncClient | None = None
        self._init()

    # ---------- setup ----------
    def _init(self) -> None:
        # providers that refused us recently (bad key / no billing) stay off for a day across restarts
        try:
            with _cache_conn() as c:
                c.execute("CREATE TABLE IF NOT EXISTS llm_dead (target TEXT PRIMARY KEY, until REAL)")
                for target, until in c.execute("SELECT target, until FROM llm_dead").fetchall():
                    if until > time.time():
                        self._dead.add(target)
        except Exception:  # noqa: BLE001
            pass
        names = []
        if settings.anthropic_api_key:
            names.append("anthropic")
        if settings.groq_api_key:
            names.append("groq")
        if settings.gemini_api_key:
            names.append("gemini")
        self.provider = "+".join(names) if names else "none"

    @property
    def available(self) -> bool:
        return self.provider != "none" and any(not self._is_dead(t) for t in self._targets("smart"))

    def reload(self) -> None:
        """Pick up keys added to .env while running."""
        from dotenv import load_dotenv

        from .config import BACKEND_DIR, PROJECT_DIR

        load_dotenv(PROJECT_DIR / ".env", override=True)
        load_dotenv(BACKEND_DIR / ".env", override=True)
        settings.groq_api_key = os.getenv("GROQ_API_KEY", "").strip()
        settings.anthropic_api_key = os.getenv("ANTHROPIC_API_KEY", "").strip()
        settings.gemini_api_key = os.getenv("GEMINI_API_KEY", "").strip()
        self._dead.clear()
        self._cool.clear()
        try:
            with _cache_conn() as c:
                c.execute("DELETE FROM llm_dead")  # new keys deserve a fresh try
        except Exception:  # noqa: BLE001
            pass
        self._init()

    @property
    def client(self) -> httpx.AsyncClient:
        if self._client is None or self._client.is_closed:
            self._client = httpx.AsyncClient(timeout=httpx.Timeout(75.0, connect=10.0))
        return self._client

    def _targets(self, tier: str) -> list[str]:
        out = []
        if settings.anthropic_api_key:
            out.append(f"anthropic:{settings.anthropic_model}")
        if settings.groq_api_key:
            out += [f"groq:{m}" for m in GROQ_MODELS.get(tier, GROQ_MODELS["smart"])]
        if settings.gemini_api_key:
            out.append(f"gemini:{settings.gemini_model}")
        return out

    def _is_dead(self, target: str) -> bool:
        return target in self._dead or target.split(":")[0] in self._dead

    # ---------- public ----------
    async def complete(
        self,
        system: str,
        user: str,
        *,
        json_mode: bool = True,
        tier: str = "smart",
        max_tokens: int = 1800,
        temperature: float = 0.3,
        cache: bool = True,
    ) -> Any:
        """Return parsed JSON (json_mode) or text. Returns None on failure or when no provider works."""
        if self.provider == "none":
            return None
        key = hashlib.sha1(json.dumps([tier, system, user, json_mode], default=str).encode()).hexdigest()
        if cache:
            with _cache_conn() as c:
                row = c.execute("SELECT body FROM llm_cache WHERE k=?", (key,)).fetchone()
            if row:
                return json.loads(row[0]) if json_mode else row[0]
        sys_prompt = system + ("\nRespond with valid JSON only. No prose, no markdown fences." if json_mode else "")
        out: Any = None
        for _round in range(3):
            waits = []
            for target in self._targets(tier):
                if self._is_dead(target):
                    continue
                ready = self._cool.get(target, 0)
                if ready > time.time():
                    waits.append(ready - time.time())
                    continue
                try:
                    async with self._lock:
                        text = await self._call(target, sys_prompt, user, json_mode, max_tokens, temperature)
                    self.calls += 1
                    self.last_model = target
                    out = extract_json(text) if json_mode else re.sub(r"<think>.*?</think>", "", text or "", flags=re.S).strip()
                    if json_mode and out is None:
                        self.last_error = f"{target}: reply was not JSON"
                        continue  # try the next model
                    break
                except RateLimited as rl:
                    self._cool[target] = time.time() + min(max(rl.wait_s, 2.0), 90.0)
                    waits.append(rl.wait_s)
                    self.last_error = f"{target}: {rl}"
                except Unavailable as ua:
                    dead = target if "model" in str(ua) else target.split(":")[0]
                    self._dead.add(dead)
                    self.last_error = f"{target}: {ua}"
                    try:
                        with _cache_conn() as c:
                            c.execute("CREATE TABLE IF NOT EXISTS llm_dead (target TEXT PRIMARY KEY, until REAL)")
                            c.execute("INSERT OR REPLACE INTO llm_dead VALUES (?,?)", (dead, time.time() + 86400))
                    except Exception:  # noqa: BLE001
                        pass
                except Exception as exc:  # noqa: BLE001
                    self._cool[target] = time.time() + 20
                    self.last_error = f"{target}: {type(exc).__name__}: {str(exc)[:160]}"
            if out is not None:
                break
            if not waits:
                break
            await asyncio.sleep(min(max(min(waits), 1.0), 25.0))
        if out is None:
            self.failures += 1
            return None
        if cache:
            with _cache_conn() as c:
                c.execute("INSERT OR REPLACE INTO llm_cache VALUES (?,?,?)", (key, json.dumps(out) if json_mode else out, time.time()))
        return out

    async def probe(self) -> None:
        """At startup: one tiny call per provider so unusable keys are switched off before a user waits on them."""
        seen = set()
        for target in self._targets("fast"):
            prov = target.split(":")[0]
            if prov in seen or self._is_dead(target):
                continue
            seen.add(prov)
            try:
                await self._call(target, "Reply with JSON.", '{"ok":true}', True, 20, 0.0)
            except Unavailable as ua:
                self._dead.add(prov)
                self.last_error = f"{target}: {ua}"
                try:
                    with _cache_conn() as c:
                        c.execute("CREATE TABLE IF NOT EXISTS llm_dead (target TEXT PRIMARY KEY, until REAL)")
                        c.execute("INSERT OR REPLACE INTO llm_dead VALUES (?,?)", (prov, time.time() + 86400))
                except Exception:  # noqa: BLE001
                    pass
            except Exception:  # noqa: BLE001
                pass  # rate limits / network blips are not a reason to switch a provider off

    # ---------- providers ----------
    @staticmethod
    def _retry_after(r: httpx.Response) -> float:
        ra = r.headers.get("retry-after")
        if ra:
            try:
                return float(ra)
            except ValueError:
                pass
        m = re.search(r"try again in ([\d.]+)(ms|s|m)", r.text)
        if m:
            v = float(m.group(1))
            return v / 1000 if m.group(2) == "ms" else v * 60 if m.group(2) == "m" else v
        return 15.0

    async def _call(self, target: str, system: str, user: str, json_mode: bool, max_tokens: int, temperature: float) -> str:
        provider, model = target.split(":", 1)
        if provider == "groq":
            body: dict[str, Any] = {
                "model": model,
                "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
                "max_tokens": max_tokens + (600 if "gpt-oss" in model else 0),  # room for hidden reasoning
                "temperature": temperature,
            }
            if "gpt-oss" in model:
                body["reasoning_effort"] = "low"
            if json_mode:
                body["response_format"] = {"type": "json_object"}
            r = await self.client.post("https://api.groq.com/openai/v1/chat/completions",
                                       headers={"Authorization": f"Bearer {settings.groq_api_key}"}, json=body)
            if r.status_code == 429:
                raise RateLimited(self._retry_after(r))
            if r.status_code in (401, 403):
                raise Unavailable(f"groq auth {r.status_code}")
            if r.status_code == 404:
                raise Unavailable(f"model {model} not found")
            if r.status_code == 413:
                raise RateLimited(30.0, "request too large for this model's per-minute budget")
            r.raise_for_status()
            return r.json()["choices"][0]["message"].get("content") or ""
        if provider == "anthropic":
            r = await self.client.post(
                "https://api.anthropic.com/v1/messages",
                headers={"x-api-key": settings.anthropic_api_key, "anthropic-version": "2023-06-01"},
                json={"model": model, "max_tokens": max_tokens, "temperature": temperature, "system": system,
                      "messages": [{"role": "user", "content": user}]},
            )
            if r.status_code in (429, 529):
                raise RateLimited(self._retry_after(r))
            if r.status_code in (401, 403, 404):
                raise Unavailable(f"anthropic {r.status_code}")
            r.raise_for_status()
            return "".join(b.get("text", "") for b in r.json().get("content", []))
        if provider == "gemini":
            r = await self.client.post(
                f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
                headers={"x-goog-api-key": settings.gemini_api_key},
                json={
                    "system_instruction": {"parts": [{"text": system}]},
                    "contents": [{"role": "user", "parts": [{"text": user}]}],
                    "generationConfig": {"temperature": temperature, "maxOutputTokens": max_tokens,
                                         **({"responseMimeType": "application/json"} if json_mode else {})},
                },
            )
            if r.status_code == 429:
                raise RateLimited(self._retry_after(r))
            if r.status_code in (400, 401, 403, 404):
                raise Unavailable(f"gemini {r.status_code}: {r.text[:120]}")
            r.raise_for_status()
            return r.json()["candidates"][0]["content"]["parts"][0]["text"]
        raise Unavailable(f"unknown provider {provider}")

    def status(self) -> dict:
        live = [p for p in self.provider.split("+") if p != "none" and p not in self._dead]
        return {
            "provider": "+".join(live) or "none",
            "available": self.available,
            "calls": self.calls,
            "failures": self.failures,
            "last_model": self.last_model,
            "last_error": self.last_error,
            "disabled": sorted(self._dead),
        }


llm = LLM()
