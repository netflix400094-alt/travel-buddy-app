"""Central configuration. Loads .env from the project root (one level above backend/)."""
from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv

BACKEND_DIR = Path(__file__).resolve().parent.parent
PROJECT_DIR = BACKEND_DIR.parent
DATA_DIR = BACKEND_DIR / "data"
RUNTIME_DIR = BACKEND_DIR / "runtime"
RUNTIME_DIR.mkdir(exist_ok=True)
SEED_DB = BACKEND_DIR / "seed" / "travelbuddy.seed.sqlite3"
if not (RUNTIME_DIR / "travelbuddy.sqlite3").exists() and SEED_DB.exists():
    # fresh cloud disk: start from the shipped knowledge (demo trips, learned prices, tips)
    import shutil

    shutil.copyfile(SEED_DB, RUNTIME_DIR / "travelbuddy.sqlite3")

load_dotenv(PROJECT_DIR / ".env")
load_dotenv(BACKEND_DIR / ".env")


class Settings:
    groq_api_key: str = os.getenv("GROQ_API_KEY", "").strip()
    anthropic_api_key: str = os.getenv("ANTHROPIC_API_KEY", "").strip()
    gemini_api_key: str = os.getenv("GEMINI_API_KEY", "").strip()
    # "auto" picks anthropic > groq > gemini > none
    llm_provider: str = os.getenv("LLM_PROVIDER", "auto").strip().lower()
    groq_smart_model: str = os.getenv("GROQ_SMART_MODEL", "openai/gpt-oss-120b")
    groq_fast_model: str = os.getenv("GROQ_FAST_MODEL", "openai/gpt-oss-20b")
    anthropic_model: str = os.getenv("ANTHROPIC_MODEL", "claude-sonnet-5-5")
    gemini_model: str = os.getenv("GEMINI_MODEL", "gemini-2.5-flash")
    db_path: Path = RUNTIME_DIR / "travelbuddy.sqlite3"
    http_cache_ttl_s: int = int(os.getenv("HTTP_CACHE_TTL_S", str(6 * 3600)))
    user_agent: str = os.getenv(
        "HTTP_USER_AGENT",
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/130.0 Safari/537.36",
    )
    port: int = int(os.getenv("PORT", "8000"))

    @property
    def llm_enabled(self) -> bool:
        return bool(self.anthropic_api_key or self.groq_api_key or self.gemini_api_key)


settings = Settings()
