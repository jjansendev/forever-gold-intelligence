"""LAST: farming_fixture.load imports two Blizzard snapshots built with different seeds but the same
auction ids (1000001...): the same auction changes unit price and grows in quantity between them,
which the real AH never does; demand pairing turns that noise into sales."""
import json, sys
sys.path.insert(0, "/home/claude/bughunt/src/core"); sys.path.insert(0, "/home/claude/bughunt/src/core/tests")
import farming_fixture as F
a = {x["id"]: x for x in json.loads(F.blizzard_snapshot(seed=(2 * 3_600_000) % 97))["auctions"]}
b = {x["id"]: x for x in json.loads(F.blizzard_snapshot(seed=600_000 % 97))["auctions"]}
same = set(a) & set(b)
price_changed = sum(1 for i in same if a[i]["unit_price"] != b[i]["unit_price"])
grew = sum(1 for i in same if b[i]["quantity"] > a[i]["quantity"])
shrank = sum(1 for i in same if b[i]["quantity"] < a[i]["quantity"])
print(f"seeds {(2*3_600_000)%97} and {600_000%97}; auctions {len(a)}/{len(b)}, same ids {len(same)}; "
      f"same id with a new unit price: {price_changed}; quantity grew: {grew}; shrank (read as partial sales): {shrank}")
from goldintel.db.repository import SQLiteRepository
repo = SQLiteRepository()
NOW = 1_795_000_000_000
F.load(repo, NOW)
rows = repo.query("SELECT item_key, SUM(sales_est) s FROM demand2_daily GROUP BY item_key ORDER BY item_key")
print("demand2_daily sales_est from the fixture's 2 snapshots:", {r["item_key"]: round(r["s"], 1) for r in rows})
