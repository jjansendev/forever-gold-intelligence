"""worth.item_value: the live snapshot value is used as is (no lone-high guard), while the row's trust
fields come from the sell quote (which would use the median). Fake services object."""
import sys
sys.path.insert(0, "/home/claude/bughunt/src/core")
from goldintel import worth
from goldintel.market.history import PriceView
class H:
    def live_price(self, m, k, now):   # one listing at 50g; the item's 30-day median is 50s
        return PriceView(m, k, 500_000, False, now - 60_000, "addon", 500_000, None, None, [], 1)
    def summary(self, *a): return {"median_30d": 5_000, "days_of_history": 20, "last_day": 1}
class Svc: h = H()
v = worth.item_value(Svc(), "m", 123, 25, 10**12)
print("stack of 20 valued at", v["unit"] * 20, "copper (unit", v["unit"], v["basis"], ") vs 20 x 30-day median =", 20 * 5000)
