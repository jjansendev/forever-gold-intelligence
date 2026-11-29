import sys, os, time, contextlib, collections
sys.path.insert(0, "/home/claude/bughunt/src/core"); sys.path.insert(0, os.path.dirname(__file__))
import guard
from goldintel.db.repository import SQLiteRepository
from goldintel.ingest import variants as V
repo = SQLiteRepository(sys.argv[1])
t0 = time.perf_counter()
pairs = V._old_pairs(repo); print(f"old pairs: {len(pairs)} found in {time.perf_counter()-t0:.1f}s", flush=True)
stats = collections.defaultdict(lambda: [0, 0.0, 0.0])
@contextlib.contextmanager
def turn(what):
    t = time.perf_counter(); yield; d = time.perf_counter() - t
    s = stats[what]; s[0] += 1; s[1] += d; s[2] = max(s[2], d)
    if s[0] % 100 == 0: print(what, s[0], "turns", round(s[1], 1), "s so far", flush=True)
t1 = time.perf_counter()
out = V.rekey_history(repo, turn=turn)
print("result", out, f"total {time.perf_counter()-t1:.1f}s")
for k, (n, tot, mx) in stats.items(): print(f"  {k}: {n} turns, {tot:.1f}s total, longest {mx:.2f}s")
