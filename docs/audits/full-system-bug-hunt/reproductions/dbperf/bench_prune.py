import sys, os, time, contextlib, collections
sys.path.insert(0, "/home/claude/bughunt/src/core"); sys.path.insert(0, os.path.dirname(__file__))
import guard
from goldintel import maintenance as MT
from goldintel.db.repository import SQLiteRepository
orig = MT.background
stats = collections.defaultdict(lambda: [0, 0.0, 0.0])
@contextlib.contextmanager
def timed(what, *a, **k):
    with orig(what, *a, **k):
        t = time.perf_counter(); yield; d = time.perf_counter() - t
        s = stats[what]; s[0] += 1; s[1] += d; s[2] = max(s[2], d)
MT.background = timed
repo = SQLiteRepository(sys.argv[1])
clk = int(open("clock.txt").read()) + int(float(sys.argv[2]) * 86_400_000)
before = repo.one("SELECT COUNT(*) n FROM auction_observation")["n"]
t = time.perf_counter()
out = MT.prune(repo, clk, force=True)
print(f"prune at clock+{sys.argv[2]}d: {time.perf_counter()-t:.1f}s; rows {before} -> {repo.one('SELECT COUNT(*) n FROM auction_observation')['n']}")
print({k: v for k, v in out.items() if k != 'compact'})
for k, (n, tot, mx) in stats.items(): print(f"  turn '{k}': {n}x, {tot:.1f}s total, longest {mx:.2f}s")
print("freelist pages after:", repo.one("PRAGMA freelist_count")["freelist_count"], "file MB", os.path.getsize(sys.argv[1]) // 1_000_000)
