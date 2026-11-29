import sys, os, time
sys.path.insert(0, "/home/claude/bughunt/src/core"); sys.path.insert(0, os.path.dirname(__file__))
import guard
from goldintel.db.repository import SQLiteRepository
from goldintel.ingest.service import IngestService
from goldintel.models import ObservationIn
from goldintel.writer import JOBS
repo = SQLiteRepository(sys.argv[1])
b = repo.one("SELECT batch_id, market_id, observed_at FROM ingest_batch ORDER BY rows_accepted DESC LIMIT 1")
rows = repo.query("SELECT item_id, item_key, quantity, unit_buyout, auction_ref, time_left FROM auction_observation WHERE batch_id=?", (b["batch_id"],))
obs = [ObservationIn(item_id=r["item_id"], quantity=r["quantity"], unit_buyout=r["unit_buyout"], auction_ref=r["auction_ref"] + "x",
                     variant=(r["item_key"].partition("|")[2] or None), time_left=r["time_left"] or "UNKNOWN") for r in rows]
print("indexes:", [r["name"] for r in repo.query("SELECT name FROM sqlite_master WHERE type='index' AND tbl_name='auction_observation'")])
t = time.perf_counter()
res = repo.write_batch(source="blizzard_api", content_sha256="bench-" + str(time.time()), market_id=b["market_id"],
                       observed_at=b["observed_at"] + 3_600_000, complete=True, observations=obs, rejections=[], scope="all")
print(f"write_batch of {len(obs)} listings: {time.perf_counter()-t:.1f}s (one transaction = one write turn), accepted {res.accepted}")
t = time.perf_counter()
from goldintel.market.hours import record_batch; from goldintel.market.demand import record_pair; from goldintel.market.flow import record_flow
record_batch(repo, res.batch_id, commit=False); t1 = time.perf_counter()
record_pair(repo, res.batch_id); t2 = time.perf_counter()
record_flow(repo, res.batch_id); t3 = time.perf_counter()
repo.commit()
print(f"pairing: hours {t1-t:.1f}s, demand {t2-t1:.1f}s, flow {t3-t2:.1f}s")
