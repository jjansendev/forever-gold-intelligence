import sys, os, time, collections
sys.path.insert(0, "/home/claude/bughunt/src/core"); sys.path.insert(0, os.path.dirname(__file__))
import guard, logging
logging.basicConfig(level=logging.INFO)
from goldintel.db.repository import SQLiteRepository
from goldintel.services import Services
from goldintel.writer import WRITER
repo = SQLiteRepository(sys.argv[1])
clk = int(open("clock.txt").read())
ids = [r["batch_id"] for r in repo.query("SELECT batch_id FROM ingest_batch ORDER BY observed_at DESC LIMIT ?", (int(sys.argv[2]),))]
n = collections.Counter()
repo.conn.set_trace_callback(lambda s: n.update([s.lstrip()[:6].upper()]))
t = time.perf_counter()
cells = Services(repo, lambda: clk).refresh_rollups(batch_ids=ids)
dt = time.perf_counter() - t
print(f"refresh_rollups over {len(ids)} batches: {cells} cells in {dt:.1f}s ({dt/cells*1000:.2f} ms/cell); statements {dict(n)}")
print("writer stats", dict(WRITER.stats))
