"""DB repro: a re-key interrupted after phase 1 (labels moved) but before phase 2 (daily prices rebuilt)
is never completed: the next start finds no old keys, stamps 'nothing', and the canonical key keeps no
daily prices for those days."""
import sys, os, contextlib
sys.path.insert(0, "/home/claude/bughunt/src/core")
from goldintel.db.repository import SQLiteRepository
from goldintel.markets import Market
from goldintel.models import ObservationIn
from goldintel.ingest import variants as V
repo = SQLiteRepository(":memory:")
M = "forever.us.house-110"
repo.upsert_market(Market(M, "us", "pvp", "alliance", "faction", False))
DAY = 86_400_000; t0 = 20780 * DAY + 3_600_000
for h in range(3):
    obs = [ObservationIn(item_id=2589, quantity=5, unit_buyout=100 + i, auction_ref=f"bz:{h}{i}",
                         variant=f"bz:;28={1000 + i}") for i in range(40)]          # old per-auction keys
    repo.write_batch(source="blizzard_api", content_sha256=f"h{h}", market_id=M, observed_at=t0 + h * 3_600_000,
                     complete=True, observations=obs, rejections=[])
print("old-style keys before:", repo.one("SELECT COUNT(DISTINCT item_key) n FROM auction_observation")["n"])
class Crash(Exception): pass
@contextlib.contextmanager
def turn(what):
    if what.endswith("daily prices"): raise Crash("app stopped (update restart / signal 15)")
    yield
try:
    V.rekey_history(repo, turn=turn)
except Crash as e:
    print("interrupted:", e)
print("keys after phase 1:", [r["item_key"] for r in repo.query("SELECT DISTINCT item_key FROM auction_observation")])
res = V.auto_rekey(":memory:", repo, backup=lambda p, r: {"state": "ok", "name": "x"})
print("next start auto_rekey ->", res)
print("price_daily rows for canonical key '2589':", repo.one("SELECT COUNT(*) n FROM price_daily WHERE item_key='2589'")["n"])
print("stamp:", repo.get_setting(V.REKEY_SETTING))
