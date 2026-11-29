"""EDGE: the computer clock jumps forward (wrong date) for one maintenance run, then is corrected."""
import time, json
from common import *
from goldintel.db.repository import SQLiteRepository, now_ms
from goldintel.ingest.service import IngestService
from goldintel.markets import canonical_market
from goldintel import maintenance, backup
p = fresh_db("clock")
repo = SQLiteRepository(p)
m = canonical_market("us", "pvp", "horde"); repo.upsert_market(m); repo.commit()
NOW = now_ms() - 600_000
ing = IngestService(repo)
for d in range(0, 6):                       # a scan a day for the last 6 days
    t = NOW - d * 86_400_000
    ing.import_bytes("addon", json.dumps({"observed_at": t, "complete": True, "observations": [
        {"item_id": 2589, "quantity": 20, "unit_buyout": 100 + d, "auction_ref": f"a{d}"}]}).encode(),
        parser="json", market_id=m.market_id)
cnt = lambda: repo.one("SELECT COUNT(*) n FROM auction_observation")["n"]
print("raw listings before:", cnt())
print("1) normal run:", {k: v for k, v in maintenance.prune(repo, NOW).items() if k in ("removed_old", "pruned_until")}, "left:", cnt())
JUMP = NOW + 365 * 86_400_000              # the clock is a year ahead for one hourly run
r = maintenance.prune(repo, JUMP)
print("2) clock +1 year:", {k: v for k, v in r.items() if k in ("removed_old",)}, "left:", cnt())
for d in range(0, 3):                      # clock corrected; new scans keep arriving
    t = NOW + 60_000 + d * 1000
    ing.import_bytes("addon", json.dumps({"observed_at": t, "complete": True, "observations": [
        {"item_id": 2589, "quantity": 20, "unit_buyout": 99, "auction_ref": f"b{d}"}]}).encode(), parser="json", market_id=m.market_id)
r3 = maintenance.prune(repo, NOW + 2 * 3600_000)
print("3) clock corrected, 2 h later: maintenance state 'at' =", r3.get("at"), "(future) ->",
      "ran" if r3.get("at") == NOW + 2 * 3600_000 else "SKIPPED (thinks it ran less than an hour ago)")
r4 = maintenance.prune(repo, NOW + 40 * 86_400_000)
print("4) 40 days later (raw rows older than 21 days should go):", "ran" if r4.get("at") == NOW + 40 * 86_400_000 else "SKIPPED", "left:", cnt())
# daily backups: a backup made while the clock was ahead
bdir = backup.backup_dir(p); bdir.mkdir(parents=True, exist_ok=True)
fut = time.strftime("%Y%m%d-%H%M%S", time.localtime(JUMP / 1000))
import shutil; repo.commit(); shutil.copyfile(p, bdir / f"clock-{fut}-daily.db")
print("5) maybe_daily after correction:", backup.maybe_daily(p, repo, now=time.time() + 2 * 86400), "(None = no backup made)")
print("   before_migrate would treat it as fresh (< 600 s):", (time.time() * 1000 - backup.list_backups(p)[0]["created_at"]) < 600_000)
for i in range(6):
    r = backup.create_backup(p, "manual", keep=3)
print("6) after 6 manual backups with keep=3, kept:", [b["name"].split("-", 1)[1] for b in backup.list_backups(p)])
repo.close()
