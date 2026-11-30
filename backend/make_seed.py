"""Build backend/seed/travelbuddy.seed.sqlite3 from the local knowledge store.

The cloud host starts with an empty disk, so the app copies this seed on first start: demo trips,
learned prices, mined tips and place ratings come along; caches and usage counters do not.
Run:  backend\\.venv\\Scripts\\python.exe backend\\make_seed.py
"""
import shutil
import sqlite3
from pathlib import Path

HERE = Path(__file__).resolve().parent
SRC = HERE / "runtime" / "travelbuddy.sqlite3"
OUT = HERE / "seed" / "travelbuddy.seed.sqlite3"

OUT.parent.mkdir(exist_ok=True)
tmp = OUT.with_suffix(".tmp")
src = sqlite3.connect(SRC)
dst = sqlite3.connect(tmp)
src.backup(dst)
src.close()
c = dst.cursor()
for t in ("http_cache", "llm_cache", "llm_dead", "feedback"):
    c.execute(f"DELETE FROM {t}")
c.execute("DELETE FROM agent_runs WHERE rowid NOT IN (SELECT rowid FROM agent_runs ORDER BY rowid DESC LIMIT 300)")
c.execute("DELETE FROM kv WHERE k LIKE 'usage:%' OR k LIKE 'stop:%' OR k LIKE 'blocked:%' OR k LIKE 'cool%' OR k LIKE 'ddg_%'")
dst.commit()
c.execute("VACUUM")
dst.close()
shutil.move(tmp, OUT)
con = sqlite3.connect(OUT)
print("seed:", OUT, f"{OUT.stat().st_size / 1e6:.1f} MB",
      {t: con.execute(f"select count(*) from {t}").fetchone()[0] for t in ("trips", "observations", "tips", "place_ratings", "kv")})
