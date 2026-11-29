import sys, os, time, json, resource, collections, tracemalloc
sys.path.insert(0, "/home/claude/bughunt/src/core"); sys.path.insert(0, os.path.dirname(__file__))
import guard
from goldintel.db.repository import SQLiteRepository
from goldintel.services import Services
from goldintel.companion import datafile as D
clk = int(open("clock.txt").read())
repo = SQLiteRepository(sys.argv[1])
writes = collections.Counter(); n = [0]; per = collections.Counter()
def tr(sql):
    n[0] += 1
    h = sql.lstrip()[:7].upper()
    per[" ".join(sql.split())[:80]] += 1
    if h.startswith(("INSERT", "UPDATE", "DELETE", "REPLACE", "CREATE")): writes[" ".join(sql.split())[:110]] += 1
repo.conn.set_trace_callback(tr)
if "--mem" in sys.argv: tracemalloc.start()
t = time.perf_counter()
data = D.build(Services(repo, lambda: clk), now=clk)
dt = time.perf_counter() - t
txt = D.render(data)
t2 = time.perf_counter() - t - dt
print(f"build {dt:.1f}s  render {t2:.1f}s  lua {len(txt)//1024} KB  queries {n[0]}  maxrss {resource.getrusage(resource.RUSAGE_SELF).ru_maxrss//1024} MB")
if "--mem" in sys.argv:
    cur, peak = tracemalloc.get_traced_memory(); print(f"tracemalloc current {cur/1e6:.0f} MB peak {peak/1e6:.0f} MB")
print("markets", {k: len(v.get("items") or {}) for k, v in data["markets"].items()})
print("WRITES during build:", sum(writes.values()))
for k, v in writes.most_common(10): print("  ", v, k)
print("top queries:")
for k, v in per.most_common(8): print("  ", v, k)
