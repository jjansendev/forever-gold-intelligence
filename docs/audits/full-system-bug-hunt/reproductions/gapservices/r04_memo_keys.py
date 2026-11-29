"""SVC: @_shared memo keys. (a) the Crafting page's call (user_costs dict, exclude/prefer sets) is
unhashable -> never memoised; (b) the same flips result is stored under several keys depending on
how callers spell the arguments (positional vs default vs keyword)."""
import time
from common import *
import goldintel.services as S
p = sample()
repo = SQLiteRepository(p); svc = Services(repo)
S.MEMO_ENABLED[0] = True
def timed(label, f):
    t = time.time(); f(); print(f"{label:55s} {time.time()-t:6.2f}s  memo entries={len(S._MEMO)}")
# (a) crafting as api/server.py:711 calls it
kw = dict(character_id=None, method="current", capital=None, user_costs={}, budget=None, sell_days=3, max_share=0.5,
          use_held=True, plan_profession=None, include_unverified=False, include_unlisted=False, catalog=True,
          exclude=set(), prefer=set(), max_crafts=None)
timed("crafting (page call) #1", lambda: svc.crafting(MKT, **kw))
timed("crafting (page call) #2 (same args)", lambda: svc.crafting(MKT, **kw))
kw2 = {k: v for k, v in kw.items() if k not in ("user_costs", "exclude", "prefer")}
timed("crafting (hashable args) #1", lambda: svc.crafting(MKT, **kw2))
timed("crafting (hashable args) #2", lambda: svc.crafting(MKT, **kw2))
# (b) flips spelled as the callers spell it
S._MEMO.clear()
timed("flips(m)                 datafile.py:378", lambda: svc.flips(MKT))
timed("flips(m,'balanced')      overview/alerts/deals", lambda: svc.flips(MKT, "balanced"))
timed("flips(m,'balanced',short_history=None) server.py:656", lambda: svc.flips(MKT, "balanced", short_history=None))
print("flips keys:", [k[2:4] for k in S._MEMO if k[0] == "flips"])
