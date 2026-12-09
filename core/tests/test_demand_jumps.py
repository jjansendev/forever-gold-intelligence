"""Two market/watch.py detectors. SYNTHETIC ids, prices and sales.

Sales-rate jumps (GET /api/signals/demand-jumps): estimated sales a day over the last 3 days at 2x or more
of the 10 days before, on a base of 3+ a day, with whether the price has moved 10%+ yet. Covered: flat vs
moved price, a base rate too low, zero-volume items, too few hours of data (stale / missing), one
bought-out stack (an outlier, not a jump), and the rows' trust fields.

Structural breaks (dips list and Item page): a price 50%+ below the earlier median with 3x the usual units
listed is a supply shock or a repricing: listed apart from the dips and never offered as a dip to buy.
The 'structural decline' filter keeps working."""
import math

from goldintel.db.repository import SQLiteRepository
from goldintel.market import watch
from goldintel.market.demand import add_rows
from goldintel.market.history import HistoryService, epoch_day
from goldintel.market.lifecycle import FIELDS
from goldintel.markets import canonical_market as cm
from goldintel.services import Services

NOW = 1_795_000_000_000
H = 3_600_000
TODAY = epoch_day(NOW)
HERE = cm("us", "pvp", "horde")
M = HERE.market_id


def _repo():
    repo = SQLiteRepository()
    repo.upsert_market(HERE)
    return repo


def _day(repo, key, day, value, units=20):
    repo.save_price_daily({"market_id": M, "item_key": str(key), "day": day, "min_unit": value, "p10_unit": value,
                           "median_unit": value, "mean_unit": value, "max_unit": value, "market_value": value,
                           "units_listed": units, "listings": 6, "snapshots": 4, "outliers_removed": 0,
                           "sources": "blizzard_api", "confidence": 0.8, "computed_at": NOW})


def _demand(repo, key, day, sold, hours=24, events=None):
    row = dict.fromkeys(FIELDS, 0)
    row.update(sales_est=float(sold), sales_lo=0, sales_hi=sold, partial=0, early=sold,
               events=max(1, sold) if events is None else events,
               span_ms=hours * H, pairs=hours, rough_pairs=0, max_gap_ms=H, sold_value=sold * 100)
    add_rows(repo, M, day, "own", {str(key): [row[f] for f in FIELDS]}, replace=True)


def _sales(repo, key, before, recent, *, price_before=1000, price_recent=1000, hours=24, events=None):
    """10 earlier days at `before` a day, the last 3 days at `recent` a day, with daily prices."""
    for d in range(12, 2, -1):
        _demand(repo, key, TODAY - d, before, hours)
        _day(repo, key, TODAY - d, price_before)
    for d in range(2, -1, -1):
        _demand(repo, key, TODAY - d, recent, hours, events)
        _day(repo, key, TODAY - d, price_recent)


JUMP, MOVED, DOWN, SMALL, STEADY, ZERO, GAPPY, STACK, NEWITEM = range(9_600_001, 9_600_010)


def _jump_market():
    repo = _repo()
    _sales(repo, JUMP, 10, 25)                               # 2.5x, price flat
    _sales(repo, MOVED, 10, 30, price_recent=1200)           # 3x, price already +20%
    _sales(repo, DOWN, 10, 30, price_recent=800)             # 3x while the price fell 20% (a dump being bought)
    _sales(repo, SMALL, 2, 10)                               # 5x, but only 2 a day before: no base
    _sales(repo, STEADY, 10, 15)                             # 1.5x: not a jump
    _sales(repo, ZERO, 0, 0)                                 # never sells
    _sales(repo, GAPPY, 10, 30, hours=2)                     # 2 h of snapshot pairs a day: 6 h recent, too few
    _sales(repo, STACK, 10, 0)                               # one bought-out stack of 200 on one day:
    _demand(repo, STACK, TODAY - 1, 200, events=1)           # a single buy (or a cancel), not a jump
    for d in range(2, -1, -1):                               # listed for 3 days only: nothing to compare with
        _demand(repo, NEWITEM, TODAY - d, 50)
        _day(repo, NEWITEM, TODAY - d, 1000)
    repo.commit()
    return repo


# ── sales-rate jumps ─────────────────────────────────────────────────────────
def test_jumps_base_rate_ratio_and_price_state():
    repo = _jump_market()
    out = watch.demand_jumps(repo, HistoryService(repo), M, NOW)
    rows = {int(x["item_key"]): x for x in out["items"]}
    assert set(rows) == {JUMP, MOVED, DOWN}
    j = rows[JUMP]
    assert (j["sold_per_day_before"], j["sold_per_day_recent"], j["ratio"]) == (10.0, 25.0, 2.5)
    assert j["price_state"] == "flat" and j["price_moved"] is False and j["price_change"] == 0.0
    assert rows[MOVED]["price_state"] == "up" and rows[MOVED]["price_moved"] is True and rows[MOVED]["price_change"] == 0.2
    assert rows[DOWN]["price_state"] == "down" and rows[DOWN]["price_moved"] is True
    assert out["items"][0]["item_key"] == str(JUMP)          # the price that hasn't reacted comes first
    assert (out["candidates"], out["flat_price"], out["price_moved"]) == (3, 1, 2)
    # the demand estimate with its range and trust label, and the caveat about cancellations
    assert j["sold_lo80"] < j["sold_per_day"] < j["sold_hi80"] and j["demand_trust"] in ("good", "rough", "poor")
    assert j["estimate"] and out["estimate"] and "cancel" in out["caveat"] and "2x" in out["basis"]
    assert out["too_few_hours"] >= 1                         # GAPPY: counted, not extrapolated from 6 hours


def test_zero_volume_small_base_outlier_stack_and_new_items_are_not_jumps():
    repo = _jump_market()
    keys = {int(x["item_key"]) for x in watch.demand_jumps(repo, HistoryService(repo), M, NOW)["items"]}
    assert not keys & {ZERO, SMALL, STEADY, GAPPY, STACK, NEWITEM}


def test_jump_just_at_the_thresholds():
    repo = _repo()
    _sales(repo, JUMP, 3, 6)                                 # exactly 3 a day before and exactly 2x
    _sales(repo, SMALL, 3, 5)                                # 1.67x
    _sales(repo, MOVED, 10, 20, price_recent=1100)           # exactly +10%: moved
    _sales(repo, DOWN, 10, 20, price_recent=1099)            # +9.9%: flat
    repo.commit()
    rows = {int(x["item_key"]): x for x in watch.demand_jumps(repo, HistoryService(repo), M, NOW)["items"]}
    assert set(rows) == {JUMP, MOVED, DOWN}
    assert rows[MOVED]["price_state"] == "up" and rows[DOWN]["price_state"] == "flat"


def test_jump_without_prices_says_unknown_not_flat():
    repo = _repo()
    for d in range(12, -1, -1):
        _demand(repo, JUMP, TODAY - d, 30 if d <= 2 else 10)   # sales rows only: no daily prices
    repo.commit()
    x = watch.demand_jumps(repo, HistoryService(repo), M, NOW)["items"][0]
    assert x["price_state"] == "unknown" and x["price_moved"] is None and x["price_change"] is None
    assert x["price_recent"] is None and x["extra_per_day_value"] is None      # missing stays None, never 0


def test_no_data_and_service_trust_fields():
    assert watch.demand_jumps(_repo(), None, M, NOW)["basis"].startswith("no data")
    repo = _jump_market()
    out = Services(repo, clock=lambda: NOW).signals_demand_jumps(M)
    assert len(out["items"]) == 3
    for x in out["items"]:                                   # no live listings here: priced from the median, stale
        assert {"conf", "age", "basis", "flags", "quote"} <= set(x) and "estimate" in x["flags"]
        assert 0 <= x["conf"] <= 1 and x["demand_trust"]


# ── structural breaks ────────────────────────────────────────────────────────
def test_structural_break_rule():
    b = watch.structural_break(560, 2600, 1259, 300, days=13)            # the shape of the real example
    assert b["kind"] == "structural break" and b["fall"] == round(1 - 560 / 2600, 3) and b["supply_vs_usual"] == 4.2
    assert "not a dip" in b["why"] and b["estimate"]
    assert watch.structural_break(1300, 2600, 900, 300) is not None      # exactly 50% and exactly 3x
    assert watch.structural_break(1301, 2600, 900, 300) is None          # 49.96% down
    assert watch.structural_break(560, 2600, 899, 300) is None           # supply 2.997x: a price fall alone is a dip
    assert watch.structural_break(560, 2600, 1259, 300, days=2) is None  # too few earlier days for a verdict
    for missing in ((None, 2600, 1259, 300), (560, None, 1259, 300), (560, 2600, None, 300), (560, 2600, 1259, None),
                    (560, 2600, 0, 300), (560, 2600, 1259, 0)):
        assert watch.structural_break(*missing) is None                   # a missing number is never read as 0


def _dip_market():
    repo = _repo()
    DIP, BROKE, FALLING, LONE = 9_600_020, 9_600_021, 9_600_022, 9_600_023
    for d in range(20, 0, -1):
        _day(repo, DIP, TODAY - d, 1000 + (d % 3) * 10, units=20)
        _day(repo, BROKE, TODAY - d, 2600 + (d % 3) * 10, units=300)
        _day(repo, FALLING, TODAY - d, round(1000 * math.exp(-0.03 * (20 - d))) + (d % 2) * 5, units=20)
        _day(repo, LONE, TODAY - d, 1000 + (d % 3) * 10, units=20)
    _day(repo, DIP, TODAY, 700, units=60)                    # -31% with 3x supply: a dip (dumped), as before
    _day(repo, BROKE, TODAY, 560, units=1259)                # -78% with 4.2x supply: a structural break
    _day(repo, FALLING, TODAY, 350, units=20)                # long decline: the existing filter
    _day(repo, LONE, TODAY, 400, units=20)                   # -60% on the usual supply: no supply shock, a dip
    repo.commit()
    return repo, DIP, BROKE, FALLING, LONE


def test_break_is_listed_apart_and_never_a_dip():
    repo, DIP, BROKE, FALLING, LONE = _dip_market()
    out = watch.dips(repo, HistoryService(repo), M, NOW, cut=0.05)
    assert {x["item_key"] for x in out["items"]} == {str(DIP), str(LONE)}
    assert [x["item_key"] for x in out["breaks"]] == [str(BROKE)] and out["excluded_breaks"] == 1
    b = out["breaks"][0]
    assert b["price_now"] == 560 and b["units_now"] == 1259 and b["usual_units"] == 300 and b["supply_vs_usual"] == 4.2
    assert 2600 <= b["prior_median"] <= 2620 and b["fall"] > 0.75 and "not a dip" in b["why"] and b["estimate"]
    assert "rebound_margin_after_cut" not in b and "score" not in b      # no buy case is made for it
    # the structural-decline filter still works, and showing the declining ones never brings the break back
    assert out["excluded_declining"] == 1 and out["declining"][0]["item_key"] == str(FALLING)
    both = watch.dips(repo, HistoryService(repo), M, NOW, cut=0.05, include_declining=True)
    assert {x["item_key"] for x in both["items"]} == {str(DIP), str(LONE), str(FALLING)}
    assert [x["item_key"] for x in both["breaks"]] == [str(BROKE)] and "structural break" in out["breaks_basis"]


def test_break_found_even_when_the_item_is_outside_the_dips_pool():
    """A broken price ranks low by value: with a pool of 1 the break is still found (house-wide scan)."""
    repo, DIP, BROKE, _f, _l = _dip_market()
    out = watch.dips(repo, HistoryService(repo), M, NOW, cut=0.05, pool=1)
    assert [x["item_key"] for x in out["breaks"]] == [str(BROKE)]


def test_item_break_and_item_signals_and_service_trust():
    repo, DIP, BROKE, _f, _l = _dip_market()
    assert watch.item_break(repo, M, str(BROKE), NOW)["supply_vs_usual"] == 4.2
    assert watch.item_break(repo, M, str(DIP), NOW) is None
    assert watch.item_break(repo, M, "9699999", NOW) is None             # no history: no verdict
    svc = Services(repo, clock=lambda: NOW)
    sig = svc.item_signals(M, str(BROKE))
    assert set(sig) == {"flow", "price", "demand", "impact"}             # the keys other pages rely on
    assert sig["price"]["structural_break"]["kind"] == "structural break"
    assert svc.item_signals(M, str(DIP))["price"]["structural_break"] is None
    out = svc.signals_dips(M)
    b = out["breaks"][0]
    assert b["item_key"] == str(BROKE) and {"conf", "age", "basis", "flags"} <= set(b) and "estimate" in b["flags"]
    assert all(x["item_key"] != str(BROKE) for x in out["items"] + out["declining"])


def test_empty_house_has_an_empty_breaks_list():
    out = watch.dips(_repo(), None, M, NOW)
    assert out["breaks"] == [] and out["items"] == []
