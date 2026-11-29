"""How many full Services.crafting(catalog=True) builds one in-game crafting section costs when it is over budget."""
import sys, time, shutil
sys.path.insert(0, "/home/claude/bughunt/src/core")
from goldintel.db.repository import SQLiteRepository
from goldintel.services import Services
from goldintel.companion import ingame
from goldintel.companion.ingame import crafting
shutil.copy("sample.db", "sample_g06.db")
repo = SQLiteRepository("sample_g06.db")
svc = Services(repo)
calls = []
orig = Services.crafting
def counting(self, *a, **k):
    t = time.perf_counter(); r = orig(self, *a, **k); calls.append((a, k, round((time.perf_counter()-t)*1000, 1))); return r
Services.crafting = counting
houses = {"horde": "forever.us.pvp.horde", "neutral": "forever.us.pvp.neutral"}
ctx = ingame.Context(svc=svc, now=svc.clock(), houses=houses, data={}, name="crafting")
crafting.build(ctx)
print("within budget: crafting() calls =", len(calls))
calls.clear(); crafting.BUDGET = 10      # force the over-budget path (a real account's 3 houses x many recipes)
crafting.build(ctx)
print("over budget:  crafting() calls =", len(calls), [c[2] for c in calls], "ms each")
repo.close()
