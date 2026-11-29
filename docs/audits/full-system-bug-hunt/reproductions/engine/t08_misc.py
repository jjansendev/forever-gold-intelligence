"""Synthetic reproductions (no DB):
 A farming/realized.py: AH sales counted from the sale mail's money (includes the refunded deposit)
 B calibration._post_time: hard-coded 2/8/24 h durations
 C posting.cost_floor with the sale-mail (refunded) deposit
 D lifecycle.classify_pair: sales_est above the 'upper bound' sales_hi
 E crafting/leveling.plan tie at zero net cost
 F farming/route_value ItemValuer / HistoricalProvider: median used for a falling, non-live item
 G demand.from_rows: mean outside its own 80% range"""
import sys

sys.path.insert(0, "/home/claude/bughunt/src/core")

print("== A realized_by_session")
from goldintel.farming import realized as R  # noqa: E402


class FakeRepo:
    def query(self, sql, args=()):
        if "FROM farming_session WHERE" in sql:
            return [{"session_id": 1, "started_at": 0, "ended_at": 3_600_000, "consumables_cost": 0, "notes": "{}"}]
        if "FROM farming_session_item" in sql:
            return [{"session_id": 1, "item_id": 7, "quantity": 20}]
        if "kind='purchase'" in sql:
            return []
        if "kind='sale'" in sql:
            # one sale: 20 units, buyout 10000c, 5% cut 500c, deposit 600c refunded with the money
            return [{"item_id": 7, "occurred_at": 10_000_000, "quantity": 20, "gross": 10000, "cut": 500, "net": 10100}]
        return []


out = R.realized_by_session(FakeRepo())[1]
print("app ah_sales", out["ah_sales"], "realized_gph", out["realized_gph"],
      "| expected gross-cut = 9500 (the 600c deposit was paid from your gold at posting and only came back)")
from goldintel.flipping.tracker import _proceeds  # noqa: E402
print("flip/craft trackers' _proceeds on the same mail:",
      _proceeds({"gross": 10000, "cut": 500, "net": 10100, "deposit": 600}))

print("\n== B calibration._post_time with a 48 h (or 12 h) listing")
from goldintel.market import calibration as CAL  # noqa: E402
H = 3600
for tl_h, true_dur in ((40, 48), (23.5, 24), (11, 12), (7.5, 8)):
    a = {"first_time_left_s": int(tl_h * H), "first_seen": 1_000_000_000}
    t = CAL._post_time(a)
    true = a["first_seen"] - int((true_dur - tl_h) * H) * 1000
    print(f"seen with {tl_h} h left (listing really {true_dur} h): app posted_at offset {(t - a['first_seen']) / 3.6e6:+.1f} h,"
          f" true {(true - a['first_seen']) / 3.6e6:+.1f} h")

print("\n== C posting.cost_floor")
from goldintel import posting as PO  # noqa: E402
cost, dep, cut = 1000, 60, 0.05
print("app floor", PO.cost_floor(cost, cut, dep), "| break-even on a SALE (deposit refunded):",
      -(-cost * 100 // 95), "| if the deposit were a real cost: ceil(cost/(1-cut)) + dep =", -(-cost * 100 // 95) + dep)

print("\n== D lifecycle.classify_pair: sales_est vs sales_hi")
from goldintel.market.lifecycle import classify_pair, FIELDS  # noqa: E402
before = {"bz:100": ("1", 10, 100, "LONG"), "bz:101": ("1", 10, 100, "VERY_LONG")}
after = {"bz:101": ("1", 10, 100, "VERY_LONG"), "bz:200": ("1", 10, 100, "VERY_LONG")}
row = dict(zip(FIELDS, classify_pair(before, after, 3_600_000, commodity=False)["1"]))
print({k: row[k] for k in ("sales_est", "sales_lo", "sales_hi", "early", "partial")},
      "-> sales_est > sales_hi" if row["sales_est"] > row["sales_hi"] else "")

print("\n== E leveling.plan zero-cost tie")
from goldintel.crafting.leveling import plan, SkillBands  # noqa: E402
from goldintel.crafting.profit import Recipe, Reagent, Output  # noqa: E402
r_grey = Recipe(1, "near grey", "p", (Reagent(5, 4),), (Output(9, 1, 1),))
r_orange = Recipe(2, "orange", "p", (Reagent(5, 4),), (Output(9, 1, 1),))
bands = {1: SkillBands(1, 50, 60, 101), 2: SkillBands(80, 120, 130, 140)}
p = plan([r_grey, r_orange], bands, {1: 100, 2: 100}, current=100, target=101, credit={1: 150, 2: 150})
print([(s.recipe_name, s.expected_crafts) for s in p.steps], "shopping", p.shopping_list)

print("\n== F HistoricalProvider (Farming Routes fallback) on a falling, non-live item")
from goldintel.market.quote import TrustModel  # noqa: E402
from goldintel.crafting.valuation import HistoricalProvider, SellQuoteProvider  # noqa: E402


class A:
    live = False; observed_at = 1_000_000; source = "addon"; market_value = None; raw_live_value = None
    last_value = 400; hist_median_30d = 1000; days_of_history = 20; flags = []; demand = {"label": "rough"}
    volatility_30d = 0.1; listings = 3; units = 30; snapshots_24h = 1; median_observed_at = 1_000_000; lone_high = False


now = 1_000_000 + 3 * 86_400_000
tm = TrustModel(None, None, "m", now)
tm._a["5"] = A()
hp = HistoricalProvider(None, "m", now, model=tm).price(5)
sp = SellQuoteProvider(None, "m", now, model=tm).price(5)
print("HistoricalProvider value", hp.value, hp.method, "| SellQuoteProvider value", sp.value, sp.method)

print("\n== G demand.from_rows: an item watched 1 hour with no sales, the row 13 days old")
from goldintel.market import demand as DM  # noqa: E402
rows = [{"day": 100, "pairs": 1, "rough_pairs": 0, "partial": 0, "early": 0, "events": 0, "sales_est": 0.0,
         "span_ms": 3_600_000, "sales_hi": 0, "sales_lo": 0, "max_gap_ms": 3_600_000, "cancels": 0, "sold_value": 0}]
for age in (0, 7, 13):
    d = DM.from_rows(rows, 100 + age)
    print(f"{age:>2} days: units_per_day {d['units_per_day']} lo80 {d['lo80']} hi80 {d['hi80']} level {DM.level(d)}")
