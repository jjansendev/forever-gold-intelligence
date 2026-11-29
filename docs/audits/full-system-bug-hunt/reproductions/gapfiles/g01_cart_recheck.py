"""GAP-001 repro: a cart line priced by fill_prices() from the trust-model quote (non-live: max(median, last))
is re-checked by recheck() against the raw last price -> 'moved_down' with no new data."""
import sys, types
sys.path.insert(0, "/home/claude/bughunt/src/core")
from goldintel import cartcheck
from goldintel.market import quote as quote_mod

NOW = 1_800_000_000_000
OBS = NOW - 20 * 3_600_000          # last seen 20 h ago, not live

class PV:   # history.PriceView shape (stale: value None)
    value=None; is_live=False; last_value=8_000; observed_at=OBS; source="blizzard"

class Q:    # TrustModel.buy_price for a non-live item: max(median 10_000, last 8_000)
    value=10_000; basis="median"; confidence=0.4; observed_at=OBS; age_s=72000; flags=("stale",)
    def to_dict(self): return {"value": self.value}

class FakeTM:
    def __init__(self,*a,**k): pass
    def buy_price(self, item): return Q()

quote_mod.TrustModel = FakeTM
class Mk: faction="horde"
svc = types.SimpleNamespace(h=types.SimpleNamespace(live_price=lambda m,i,n: PV()),
                            repo=types.SimpleNamespace(get_market=lambda m: Mk()), house_pairs=lambda m: [])
items=[{"k":"a1","id":2772,"from":"horde","to":"neutral","group":"cross","q":5,"max":20_000,"sell":15_000}]
cartcheck.fill_prices(svc, items, {}, "m1", NOW)
print("saved price:", items[0]["price"], "basis:", items[0]["basis"])
r = cartcheck.recheck(svc, items, market_hint="m1", now=NOW)["a1"]
print("recheck (same data, same instant): now=%s last=%s change=%s flags=%s buy_now=%s profit_now=%s" %
      (r["now"], r["last"], r.get("change"), r["flags"], r.get("buy_now"), r.get("profit_now")))
