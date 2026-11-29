"""LAST: Shrinker.house_sizes averages demand2_daily over day today-7..today, today's partial day
included, per house over the days it has: a house whose today is already in (own sync) looks smaller
than one whose data lags (data repo), and every borrowed demand is scaled by that ratio."""
import sys
sys.path.insert(0, "/home/claude/bughunt/src/core")
from goldintel.db.repository import SQLiteRepository
from goldintel.market.demand import add_rows
from goldintel.market.history import epoch_day
from goldintel.market.lifecycle import FIELDS
from goldintel.markets import canonical_market as cm
from goldintel.market.shrinkage import Shrinker, _FITS

H = 3_600_000
NOW = (1_795_000_000_000 // 86_400_000) * 86_400_000 + 3 * H      # 03:00 UTC: today is 1/8 done
TODAY = epoch_day(NOW)
A, B = cm("us", "pvp", "horde"), cm("us", "pvp", "alliance")
def dem(repo, m, day, sold):
    row = dict.fromkeys(FIELDS, 0)
    row.update(sales_est=float(sold), sales_lo=0, sales_hi=sold, partial=0, early=sold, events=max(1, sold),
               span_ms=24 * H, pairs=24, rough_pairs=0, max_gap_ms=H, sold_value=sold * 100)
    add_rows(repo, m.market_id, day, "own", {"1": [row[f] for f in FIELDS]}, replace=True)
repo = SQLiteRepository(); repo.upsert_market(A); repo.upsert_market(B)
for d in range(1, 8):                    # both houses sell exactly 1000 units a day
    dem(repo, A, TODAY - d, 1000); dem(repo, B, TODAY - d, 1000)
dem(repo, A, TODAY, 125)                 # A's own sync already has today's first 3 hours; B's data lags
repo.commit()
_FITS.clear()
s = Shrinker(repo, A.market_id, NOW).house_sizes()
print("house sizes (units/day):", {k.split('.')[-1]: round(v, 1) for k, v in s.items()},
      "| ratio A/B", round(s[A.market_id] / s[B.market_id], 3), "(same size really: 1.0)")
