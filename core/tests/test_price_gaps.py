"""Price-gap layers on commodities (market/gaps.py, GET /api/signals/gaps). SYNTHETIC ids and prices.

A layer under a gap = the cheapest units, at most a day of estimated sales (low end), whose average cost is
15%+ below the next distinct price after the AH cut, where that next price is at most the median + 10%.
It must also be there in the previous complete snapshot; otherwise it is listed as "new, unconfirmed".
Covered: the rule itself, an extreme lone listing (high or low) creating nothing, missing median, missing
or zero sales, a stale snapshot, a non-persistent gap, non-commodities, and the trust fields of the rows."""
import json

from goldintel.db.repository import SQLiteRepository
from goldintel.ingest.service import IngestService
from goldintel.market import gaps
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
CUT = 0.05
GAP, FRESH, FLAT, LONE, NOMED, SLOW, NOSALE, GEAR = (9_500_001, 9_500_002, 9_500_003, 9_500_004, 9_500_005,
                                                     9_500_006, 9_500_007, 9_500_008)


def _repo():
    repo = SQLiteRepository()
    repo.upsert_market(HERE)
    return repo


def _day(repo, key, day, value, units=200):
    repo.save_price_daily({"market_id": M, "item_key": str(key), "day": day, "min_unit": value, "p10_unit": value,
                           "median_unit": value, "mean_unit": value, "max_unit": value, "market_value": value,
                           "units_listed": units, "listings": 8, "snapshots": 4, "outliers_removed": 0,
                           "sources": "blizzard_api", "confidence": 0.8, "computed_at": NOW})


def _demand(repo, key, day, sold, hours=24):
    row = dict.fromkeys(FIELDS, 0)
    row.update(sales_est=float(sold), sales_lo=0, sales_hi=sold, partial=0, early=sold, events=max(1, sold),
               span_ms=hours * H, pairs=hours, rough_pairs=0, max_gap_ms=H, sold_value=sold * 100)
    add_rows(repo, M, day, "own", {str(key): [row[f] for f in FIELDS]}, replace=True)


def _bz(ing, t, ladders, scope="commodities"):
    """ladders: {item: [(unit price, quantity), ...]}"""
    auctions, n = [], 0
    for item, lad in ladders.items():
        for u, q in lad:
            n += 1
            a = {"id": item * 100 + n, "item": {"id": item}, "quantity": q, "time_left": "VERY_LONG"}
            a.update({"unit_price": u} if scope == "commodities" else {"buyout": u * q})
            auctions.append(a)
    ing.import_bytes("blizzard_api", json.dumps({"auctions": auctions}).encode(), market_id=M, observed_at=t, scope=scope)


def _history(repo, items, price=1000, sold=100, days=10):
    for it in items:
        for d in range(1, days + 1):
            _day(repo, it, TODAY - d, price)
            _demand(repo, it, TODAY - d, sold)


# usual price 1000; a layer of 30 units at 600-700 sits under it
CHEAP = [(600, 20), (700, 10)]
USUAL = [(1000, 100), (1010, 100)]


def _market(prev_has_gap=True, at=NOW - H):
    repo = _repo()
    ing = IngestService(repo, clock=lambda: NOW)
    _history(repo, [GAP, FRESH, FLAT, LONE, SLOW])
    for d in range(1, 11):                                   # NOMED: sales but no daily prices; NOSALE: prices only
        _demand(repo, NOMED, TODAY - d, 100)
        _day(repo, NOSALE, TODAY - d, 1000)
        _demand(repo, SLOW, TODAY - d, 0)                    # SLOW: watched all day, nothing sold
    both = {FLAT: USUAL,                                     # no gap at all
            LONE: [(1000, 100), (50_000, 1)],                # an extreme lone HIGH listing: next price far over the median
            NOMED: CHEAP + USUAL, SLOW: CHEAP + USUAL, NOSALE: CHEAP + USUAL}
    _bz(ing, at - H, {**both, GAP: (CHEAP if prev_has_gap else []) + USUAL, FRESH: USUAL})
    _bz(ing, at, {**both, GAP: CHEAP + USUAL, FRESH: CHEAP + USUAL})
    repo.commit()
    return repo


# ── the rule ────────────────────────────────────────────────────────────────
def test_find_layer_rule_size_gap_and_ceiling():
    lay = gaps.find_layer(CHEAP + USUAL, per_day=50, cut=CUT, ceiling=1100)
    # 30 units for 19,000c (avg 633.3); next price 1000 nets 950 after the 5% cut
    assert (lay["units"], lay["total_cost"], lay["next_price"], lay["next_net"]) == (30, 19_000, 1000, 950)
    assert lay["avg_cost"] == 633.3 and lay["gap"] == round(1 - 633.3333 / 950, 3)
    assert lay["profit_if_resold_at_next"] == 950 * 30 - 19_000 and lay["top_price"] == 700
    # a day of sales smaller than the cheapest level: no layer; exactly the first level: that one alone
    assert gaps.find_layer(CHEAP + USUAL, per_day=19, cut=CUT, ceiling=1100) is None
    assert gaps.find_layer(CHEAP + USUAL, per_day=20, cut=CUT, ceiling=1100) is None      # 600 vs next 700: under 15%
    assert gaps.find_layer([(500, 20)] + USUAL, per_day=20, cut=CUT, ceiling=1100)["units"] == 20
    # the gap must be 15% AFTER the cut: 810 vs 1000 is 19% below the price but only 14.7% below 950
    assert gaps.find_layer([(810, 10)] + USUAL, per_day=50, cut=CUT) is None
    assert gaps.find_layer([(800, 10)] + USUAL, per_day=50, cut=CUT) is not None
    # the next price above the median + 10% is not a price to resell at
    assert gaps.find_layer(CHEAP + USUAL, per_day=50, cut=CUT, ceiling=999) is None
    # under one sale a day, an empty ladder, a single price level: nothing
    assert gaps.find_layer(CHEAP + USUAL, per_day=0.9, cut=CUT) is None
    assert gaps.find_layer([], 50, CUT) is None and gaps.find_layer([(600, 5)], 50, CUT) is None


def test_extreme_lone_listings_create_no_layer():
    # one unit at 50x the usual price above the market: the "next price" is over the median + 10%
    assert gaps.find_layer([(1000, 100), (50_000, 1)], per_day=500, cut=CUT, ceiling=1100) is None
    # and with a sane ladder under it, the lone listing is never used as the resale price
    lay = gaps.find_layer(CHEAP + [(1000, 5), (50_000, 1)], per_day=500, cut=CUT, ceiling=1100)
    assert lay["next_price"] == 1000


# ── the scan ────────────────────────────────────────────────────────────────
def test_persistent_and_unconfirmed_are_listed_apart():
    repo = _market()
    out = gaps.layers(repo, HistoryService(repo), M, NOW, cut=CUT)
    assert [x["item_key"] for x in out["items"]] == [str(GAP)]
    assert [x["item_key"] for x in out["unconfirmed"]] == [str(FRESH)]
    g, f = out["items"][0], out["unconfirmed"][0]
    assert g["persistent"] and g["status"] == "persistent" and g["previous"]["units"] == 30
    assert not f["persistent"] and f["status"] == "new, unconfirmed" and f["previous"] is None
    assert (g["units"], g["total_cost"], g["next_price"], g["median"]) == (30, 19_000, 1000, 1000)
    assert g["sold_per_day"] and g["sold_lo80"] and g["sold_hi80"] and g["demand_trust"] in ("good", "rough", "poor")
    assert g["estimate"] and g["speculative"] and out["speculative"] and "SPECULATIVE" in out["label"]
    assert "refill" in out["label"] and out["persistent"] == 1 and out["new_unconfirmed"] == 1
    # everything else is counted with its reason, never listed
    sk = out["skipped"]
    assert sk["no_median"] == 1 and sk["no_sales_estimate"] + sk.get("sells_under_one_a_day", 0) == 2
    assert sk["no_gap"] == 2                                 # FLAT; LONE (all 100 units = more than a day of sales)
    assert out["scanned"] == 7 and out["previous_at"] == NOW - 2 * H


def test_gap_absent_from_the_previous_snapshot_is_unconfirmed():
    repo = _market(prev_has_gap=False)
    out = gaps.layers(repo, HistoryService(repo), M, NOW, cut=CUT)
    assert out["items"] == [] and {x["item_key"] for x in out["unconfirmed"]} == {str(GAP), str(FRESH)}


def test_without_a_previous_snapshot_nothing_is_confirmed():
    repo = _repo()
    _history(repo, [GAP])
    _bz(IngestService(repo, clock=lambda: NOW), NOW - H, {GAP: CHEAP + USUAL})
    repo.commit()
    out = gaps.layers(repo, HistoryService(repo), M, NOW, cut=CUT)
    assert out["items"] == [] and len(out["unconfirmed"]) == 1 and "nothing can be confirmed" in out["previous_note"]


def test_stale_snapshot_and_no_data_give_no_rows_with_the_reason():
    repo = _market(at=NOW - 13 * H)                          # newest snapshot 13 h old
    out = gaps.layers(repo, HistoryService(repo), M, NOW, cut=CUT)
    assert out["items"] == [] and out["unconfirmed"] == [] and out["stale"] and "13 h old" in out["basis"]
    empty = gaps.layers(_repo(), None, M, NOW, cut=CUT)
    assert empty["items"] == [] and empty["basis"].startswith("no data")


def test_only_commodities_are_walked():
    repo = _repo()
    ing = IngestService(repo, clock=lambda: NOW)
    _history(repo, [GEAR])
    for t in (NOW - 2 * H, NOW - H):                         # the same ladder on a gear item ('items' scope)
        _bz(ing, t, {GEAR: [(600, 1), (1000, 1)]}, scope="items")
    repo.commit()
    out = gaps.layers(repo, HistoryService(repo), M, NOW, cut=CUT)
    assert out["items"] == [] and out["unconfirmed"] == [] and out["basis"].startswith("no data")


def test_min_profit_filters_small_layers():
    repo = _market()
    out = gaps.layers(repo, HistoryService(repo), M, NOW, cut=CUT, min_profit=9_501)     # the layer earns 9,500c
    assert out["items"] == [] and out["skipped"]["under_min_profit"] == 2


def test_service_rows_carry_trust():
    repo = _market()
    out = Services(repo, clock=lambda: NOW).signals_gaps(M)
    g, f = out["items"][0], out["unconfirmed"][0]
    for x in (g, f):
        assert 0 <= x["conf"] <= 1 and x["age"] == 3600 and x["basis"] == "live" and x["quote"]["side"] == "buy"
        assert "estimate" in x["flags"] and "speculative" in x["flags"]
    assert "provisional" in f["flags"]                       # seen once: unconfirmed
    assert out["estimate"] is True and g["name"] is None     # no item row here: the name stays unknown, not invented
