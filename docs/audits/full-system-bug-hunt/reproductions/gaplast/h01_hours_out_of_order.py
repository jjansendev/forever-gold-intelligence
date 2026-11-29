"""LAST: a snapshot that arrives out of order is skipped by demand.record_pair (no add_pair_sales, so
price_hourly_batch.sales stays 0); hours.backfill at the next start pairs it with its predecessor and
adds that interval's sales a second time (the later snapshot's pair already covered it)."""
import json, sys, struct
sys.path.insert(0, "/home/claude/bughunt/src/core")
from goldintel.db.repository import SQLiteRepository
from goldintel.ingest.service import IngestService
from goldintel.markets import canonical_market as cm
from goldintel.market import hours

H = 3_600_000
T0 = 1_795_000_000_000 - (1_795_000_000_000 % H)      # on the hour
HERE = cm("us", "pvp", "horde"); ITEM = 9_400_001

def snap(ing, t, auctions):
    return ing.import_bytes("blizzard_api", json.dumps({"auctions": [
        {"id": i, "item": {"id": ITEM}, "quantity": q, "unit_price": 100, "time_left": "VERY_LONG"}
        for i, q in auctions]}).encode(), market_id=HERE.market_id, observed_at=t, scope="commodities")

def sales(repo):
    out = {}
    for r in repo.query("SELECT day, sales, cover FROM price_hourly WHERE item_key=?", (str(ITEM),)):
        s = struct.unpack("<24f", r["sales"]) if r["sales"] else [0] * 24
        c = struct.unpack("<24H", r["cover"]) if r["cover"] else [0] * 24
        for i in range(24):
            if s[i] or c[i]:
                out[(r["day"], i)] = (round(s[i], 2), c[i])
    return out

repo = SQLiteRepository(); repo.upsert_market(HERE)
ing = IngestService(repo, clock=lambda: T0 + 3 * H)
A = [(1, 10), (2, 10), (3, 10), (4, 10), (5, 10), (6, 10)]
B = [(3, 10), (4, 10), (5, 10), (6, 10)]                         # 20 units gone between a and b
C = [(2, 10), (3, 10), (4, 10), (5, 10), (6, 10)]                 # half of them gone by the middle
snap(ing, T0, A); snap(ing, T0 + 2 * H, B)
repo.commit()
print("after a, b      :", sales(repo))
r = snap(ing, T0 + H, C)                                          # arrives late (e.g. data repo file)
repo.commit()
print("after late c    :", sales(repo),
      "| demand2_prev of c:", dict(dict(repo.one("SELECT demand2_prev, note FROM ingest_batch WHERE batch_id=?", (r.batch_id,)) or {})),
      "| price_hourly_batch.sales of c:", dict(repo.one("SELECT sales FROM price_hourly_batch WHERE batch_id=?", (r.batch_id,)) or {}))
print("backfill        :", hours.backfill(repo))
print("after backfill  :", sales(repo), "(hour 0 of the pair: cover capped at 60, sales added twice)")
