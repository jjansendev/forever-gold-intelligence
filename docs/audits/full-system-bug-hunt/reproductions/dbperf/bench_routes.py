import sys, time, json, os, resource, tracemalloc, collections
sys.path.insert(0, "/home/claude/bughunt/src/core"); sys.path.insert(0, os.path.dirname(__file__))
import guard  # noqa
os.environ.setdefault("GOLDINTEL_NO_CLOUD_LLM", "1")
from goldintel.api.server import App
from goldintel import services as S
S.MEMO_ENABLED[0] = True
db = sys.argv[1]; routes = sys.argv[2].split(",") ; clock_ms = int(sys.argv[3]) if len(sys.argv) > 3 else None
app = App(db, clock=(lambda: clock_ms) if clock_ms else None) if clock_ms else App(db)
s = app.services()
counts = collections.Counter(); per = collections.Counter()
WR = collections.Counter()
def trace(sql):
    counts["n"] += 1
    if sql.lstrip()[:7].upper().startswith(("INSERT","UPDATE","DELETE","REPLACE")): WR[" ".join(sql.split())[:100]] += 1
    per[" ".join(sql.split())[:90]] += 1
s.repo.conn.set_trace_callback(trace)
def rss(): return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss // 1024
print("market", s.default_market())
for r in routes:
    path, _, qs = r.partition("?")
    q = dict(x.split("=",1) for x in qs.split("&") if x)
    for rnd in ("cold", "warm"):
        counts.clear(); per.clear()
        t = time.perf_counter()
        try:
            out = app.compute_get(path, q); err = ""
        except Exception as e:
            out = None; err = f"{type(e).__name__}: {e}"[:150]
        dt = time.perf_counter() - t
        size = len(json.dumps(out, default=str)) // 1024 if out is not None else 0
        print(f"{path:28s} {rnd}: {dt:7.2f}s  queries={counts['n']:6d}  {size} KB  maxrss={rss()}MB {err}")
        if WR: print("      WRITES:", dict(WR)); WR.clear()
        if rnd == "cold":
            for k, v in per.most_common(3): print("      ", v, "x", k)
        app.release_open_write()
