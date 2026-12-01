"""Web search + readable-page extraction so agents can learn from people who actually went.

Search order: Serper (Google results, key) -> Tavily (key, also returns page text) -> DuckDuckGo HTML
(skipped while it shows a CAPTCHA) -> Bing -> Mojeek. Results are relevance-checked and cached for a
week; monthly counters keep the keyed services inside their free allowances.
"""
from __future__ import annotations

import asyncio
import re
import time
from html import unescape
from urllib.parse import parse_qs, unquote, urlparse

from ..http import http

import os

MONTHLY_CAP = {"serper": 600, "tavily": 250}  # well under the free allowances (2,500 total / 1,000 per month)


def _budget_ok(service: str) -> bool:
    from .. import memory

    k = f"usage:{service}:{time.strftime('%Y-%m')}"
    return (memory.kv_get(k, 0) or 0) < MONTHLY_CAP[service]


def _spend(service: str) -> None:
    from .. import memory

    k = f"usage:{service}:{time.strftime('%Y-%m')}"
    memory.kv_set(k, (memory.kv_get(k, 0) or 0) + 1)


async def _serper(query: str, n: int) -> list[dict]:
    key = os.getenv("SERPER_API_KEY", "").strip()
    if not key or not _budget_ok("serper"):
        return []
    r = await http.request("POST", "https://google.serper.dev/search", json_body={"q": query, "gl": "in", "num": n},
                           headers={"X-API-KEY": key, "Content-Type": "application/json"}, ttl=7 * 86400, timeout=15, retries=1)
    if r is None or r.status_code != 200:
        return []
    if not r.extensions.get("from_cache"):
        _spend("serper")
    out = []
    for x in r.json().get("organic", []):
        url = x.get("link") or ""
        if not url or any(b in url for b in BLOCKED_HOSTS):
            continue
        out.append({"url": url, "title": x.get("title", ""), "snippet": x.get("snippet", ""), "engine": "serper"})
    return out[:n]


async def _tavily(query: str, n: int, *, raw: bool = False) -> list[dict]:
    key = os.getenv("TAVILY_API_KEY", "").strip()
    if not key or not _budget_ok("tavily"):
        return []
    r = await http.request("POST", "https://api.tavily.com/search",
                           json_body={"query": query, "max_results": n, "search_depth": "basic", "include_raw_content": "text" if raw else False},
                           headers={"Authorization": f"Bearer {key}"}, ttl=7 * 86400, timeout=30, retries=1)
    if r is None or r.status_code != 200:
        return []
    if not r.extensions.get("from_cache"):
        _spend("tavily")
    out = []
    for x in r.json().get("results", []):
        url = x.get("url") or ""
        if not url or any(b in url for b in BLOCKED_HOSTS):
            continue
        out.append({"url": url, "title": x.get("title", ""), "snippet": (x.get("content") or "")[:400], "engine": "tavily",
                    "text": (x.get("raw_content") or x.get("content") or "")[:8000] if raw else ""})
    return out[:n]


BLOCKED_HOSTS = ("youtube.com", "facebook.com", "instagram.com", "pinterest.", "twitter.com", "x.com", "tiktok.com",
                 "rocketreach", "mapquest", "custommapposter", "slideshare", "scribd", "zoominfo", "justdial.com/jdmart", "amazon.", "flipkart.",
                 "linkedin.com", "glassdoor", "indeed.", "ambitionbox", "dnb.com", "crunchbase")


def _clean_ddg_url(u: str) -> str:
    if "duckduckgo.com/l/?" in u:
        q = parse_qs(urlparse(u).query)
        return unquote(q.get("uddg", [u])[0])
    if u.startswith("//"):
        return "https:" + u
    return u


async def _ddg(query: str, n: int) -> list[dict]:
    from .. import memory

    if memory.kv_get("ddg_blocked_until", 0) > time.time():
        return []
    r = await http.request("GET", "https://html.duckduckgo.com/html/", params={"q": query}, ttl=2 * 86400, timeout=10, retries=0)
    html = r.text if r is not None else ""
    if r is None or r.status_code != 200 or "result__a" not in html:
        # DuckDuckGo shows a CAPTCHA to automated clients at times; never try to solve it, just back off
        if r is not None and ("anomaly" in html.lower() or r.status_code == 202):
            memory.kv_set("ddg_blocked_until", time.time() + 6 * 3600)
        return []
    out = []
    for m in re.finditer(
        r'<a[^>]+class="result__a"[^>]+href="([^"]+)"[^>]*>(.*?)</a>.*?(?:<a[^>]+class="result__snippet"[^>]*>(.*?)</a>|$)',
        html,
        re.S,
    ):
        url = _clean_ddg_url(unescape(m.group(1)))
        if any(b in url for b in BLOCKED_HOSTS):
            continue
        out.append(
            {
                "url": url,
                "title": " ".join(unescape(re.sub(r"<[^>]+>", "", m.group(2))).split()),
                "snippet": " ".join(unescape(re.sub(r"<[^>]+>", "", m.group(3) or "")).split()),
                "engine": "ddg",
            }
        )
        if len(out) >= n:
            break
    return out


async def _mojeek(query: str, n: int) -> list[dict]:
    html = await http.get_text("https://www.mojeek.com/search", params={"q": query}, ttl=2 * 86400, timeout=10, retries=0)
    if not html:
        return []
    out = []
    for m in re.finditer(r'<a[^>]+class="title"[^>]+href="([^"]+)"[^>]*>(.*?)</a>.*?(?:<p class="s">(.*?)</p>|$)', html, re.S):
        url = unescape(m.group(1))
        if any(b in url for b in BLOCKED_HOSTS):
            continue
        out.append({"url": url, "title": " ".join(unescape(re.sub(r"<[^>]+>", "", m.group(2))).split()),
                    "snippet": " ".join(unescape(re.sub(r"<[^>]+>", "", m.group(3) or "")).split()), "engine": "mojeek"})
        if len(out) >= n:
            break
    return out


def _relevant(results: list[dict], query: str) -> list[dict]:
    """Engines sometimes answer bots with unrelated pages; keep only results that mention the query's main words."""
    words = [w for w in re.findall(r"[a-z]{4,}", query.lower()) if w not in {"trip", "travel", "tips", "with", "from", "best", "cost", "what", "know", "things", "avoid", "blog"}]
    if not words:
        return results
    key = words[0]
    return [r for r in results if key in (r["title"] + " " + r["snippet"] + " " + r["url"]).lower()]


async def _bing(query: str, n: int) -> list[dict]:
    html = await http.get_text("https://www.bing.com/search", params={"q": query, "setlang": "en", "cc": "IN"}, ttl=2 * 86400)
    if not html:
        return []
    out = []
    for m in re.finditer(r'<li class="b_algo".*?<h2><a href="([^"]+)"[^>]*>(.*?)</a></h2>.*?(?:<p[^>]*>(.*?)</p>)?', html, re.S):
        url = unescape(m.group(1))
        if any(b in url for b in BLOCKED_HOSTS):
            continue
        out.append(
            {
                "url": url,
                "title": " ".join(unescape(re.sub(r"<[^>]+>", "", m.group(2))).split()),
                "snippet": " ".join(unescape(re.sub(r"<[^>]+>", "", m.group(3) or "")).split()),
                "engine": "bing",
            }
        )
        if len(out) >= n:
            break
    return out


async def search(query: str, n: int = 8) -> list[dict]:
    res = _relevant(await _serper(query, n), query)
    for engine in (_tavily, _ddg, _bing, _mojeek):
        if len(res) >= max(2, n // 2):
            break
        try:
            more = _relevant(await engine(query, n), query)
        except Exception:  # noqa: BLE001
            more = []
        seen = {r["url"] for r in res}
        res += [m for m in more if m["url"] not in seen]
    return res[:n]


def readable(html: str, limit: int = 7000) -> str:
    t = re.sub(r"<(script|style|nav|footer|header|aside|form|noscript)[^>]*>.*?</\1>", " ", html, flags=re.S | re.I)
    paras = re.findall(r"<(?:p|li|h[1-4])[^>]*>(.*?)</(?:p|li|h[1-4])>", t, flags=re.S | re.I)
    chunks = []
    for p in paras:
        s = " ".join(unescape(re.sub(r"<[^>]+>", " ", p)).split())
        if len(s) >= 50 and not re.search(r"cookie|subscribe|newsletter|all rights reserved|sign in", s, re.I):
            chunks.append(s)
    text = "\n".join(chunks)
    if len(text) < 400:  # fallback: whole-page text
        text = " ".join(unescape(re.sub(r"<[^>]+>", " ", t)).split())
    return text[:limit]


async def fetch_readable(url: str, limit: int = 7000) -> str:
    html = await http.get_text(url, ttl=7 * 86400)
    return readable(html, limit) if html else ""


async def gather(queries: list[str], *, pages: int = 5, per_query: int = 6) -> list[dict]:
    """Run several searches, dedupe, read the top pages. Returns [{url,title,snippet,text}]."""
    if os.getenv("TAVILY_API_KEY", "").strip() and _budget_ok("tavily"):
        # Tavily returns the page text with the results, so no separate scraping is needed
        results = list(await asyncio.gather(*(_tavily(q, per_query, raw=True) for q in queries)))
        results = [_relevant(r, q) or r for r, q in zip(results, queries)]
        if sum(len(r) for r in results) < 3:
            results = await asyncio.gather(*(search(q, per_query) for q in queries))
    else:
        results = await asyncio.gather(*(search(q, per_query) for q in queries))
    seen: set[str] = set()
    merged: list[dict] = []
    for res in results:
        for r in res:
            host = urlparse(r["url"]).netloc
            key = r["url"].split("#")[0]
            if key in seen:
                continue
            seen.add(key)
            r["host"] = host
            merged.append(r)
    # prefer first-hand sources
    pref = ("tripoto", "holidify", "thrillophilia", "reddit", "quora", "wikivoyage", "blog", "travel", "lbb", "tripadvisor", "medium", "wordpress")
    merged.sort(key=lambda r: (0 if any(p in r["url"] for p in pref) else 1))
    to_read = [r for r in merged[: pages + 4] if len(r.get("text") or "") < 600][:pages]
    texts = await asyncio.gather(*(fetch_readable(r["url"]) for r in to_read))
    for r, t in zip(to_read, texts):
        r["text"] = t
    for r in merged:
        r.setdefault("text", "")
    return merged


TIP_PATTERNS = [
    ("warning", r"\b(closed|shut|not allowed|prohibited|banned?|ban\b|restricted|no entry|checkpost|check post|permit|forest gate|gates? (?:close|open))"),
    ("safety", r"\b(dangerous|unsafe|accident|wild (?:animal|elephant)s?|elephant|leech|landslide|slippery|fog|avoid (?:driving|riding)|night (?:travel|driving|riding))"),
    ("timing", r"\b(\d{1,2}(?::\d{2})?\s*(?:am|pm))\b.*\b(open|close|timing|sunrise|sunset|before|after)\b"),
    ("money", r"\b(₹|rs\.?|inr)\s?\d{2,5}|\bcost(?:s|ed)?\b|\bcharges?\b|\bentry fee\b|\bbudget\b"),
    ("local", r"\b(network|signal|atm|cash|petrol (?:pump|bunk)|fuel|parking|crowd|weekend|monsoon|rain|best time|carry)\b"),
    ("food", r"\b(must[- ]try|famous for|delicious|local (?:food|cuisine|dish)|restaurant|breakfast|dinner|lunch)\b"),
]


JUNK = re.compile(r"also read|read more|click|subscribe|our (?:guide|team|blog)|we'?ve|we have|complete guide|ultimate guide|\?$|^(?:what|how|why|which)\b|cons:|pros:|package|book now|where munnar|kept it honest", re.I)


def is_junk(text: str) -> bool:
    return bool(JUNK.search(text or "")) or len(text or "") < 30


def mine_tips(texts: list[str], destination: str, *, max_tips: int = 40) -> list[dict]:
    """Keyword-based tip mining that works without an LLM; the LLM refines these later."""
    tips: list[dict] = []
    seen: set[str] = set()
    for text in texts:
        for sent in re.split(r"(?<=[.!?])\s+|\n+", text):
            s = sent.strip()
            # drop a Title Case blog heading glued onto the sentence ("Timing It Right The Bandipur...")
            m = re.match(r"^((?:[A-Z][a-z']*\s+){2,5})(?=(?:The|A|An|If|When|Most|Many|You|Your|Plan|Carry|Avoid|Do|Don't)\s)", s)
            if m:
                s = s[m.end(1):]
            if not (40 <= len(s) <= 320):
                continue
            low = s.lower()
            if re.search(r"also read|read more|click|subscribe|our (?:guide|team|blog)|we'?ve|we have|\?$|^(?:what|how|why|which)\b|cons:|pros:|package|book now", low):
                continue
            concrete = re.search(r"\d{1,2}(?::\d{2})?\s*(?:am|pm)|₹|\brs\.?\s?\d|\binr\b|\b(?:closed|not allowed|prohibited|banned?|permit|checkpost|check post|no entry|leech|landslide|fog|night)\b", low)
            if not concrete:
                continue
            if destination.lower().split()[0] not in low and not re.search(r"\b(road|route|forest|night|gate|rent|bus|train|hotel|stay)\b", low):
                continue
            for cat, pat in TIP_PATTERNS:
                if re.search(pat, low):
                    k = re.sub(r"[^a-z]", "", low)[:60]
                    if k in seen:
                        break
                    seen.add(k)
                    tips.append({"category": cat, "text": s})
                    break
            if len(tips) >= max_tips:
                return tips
    return tips
