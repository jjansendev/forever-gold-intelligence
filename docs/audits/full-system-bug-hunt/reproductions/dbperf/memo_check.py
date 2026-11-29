import sys, os, time, json
sys.path.insert(0, "/home/claude/bughunt/src/core"); sys.path.insert(0, os.path.dirname(__file__))
import guard
from goldintel import services as S
from goldintel.memsize import approx_size
from goldintel.db.repository import SQLiteRepository
S.MEMO_ENABLED[0] = True
clk = int(open("clock.txt").read())
svc = S.Services(SQLiteRepository(sys.argv[1]), lambda: clk)
m = svc.default_market()
for name, call in (("crafting(catalog=True)", lambda: svc.crafting(m, catalog=True)), ("flips", lambda: svc.flips(m)), ("cross_ah", lambda: svc.cross_ah(m))):
    t = time.perf_counter(); out = call(); t1 = time.perf_counter() - t
    t = time.perf_counter(); call(); t2 = time.perf_counter() - t
    print(f"{name}: first {t1:.2f}s, second {t2:.2f}s, approx_size {approx_size(out)/1e6:.1f} MB (memo item cap {S._MEMO_ITEM_MAX_BYTES/1e6:.0f} MB), json {len(json.dumps(out, default=str))/1e6:.1f} MB, memo entries {len(S._MEMO)}")
