"""GF-04: undercut pressure in days-to-sell and the post price (market/selling.py, market/expiry.py,
flipping/engine.py). The pressure is read from supply_flow_daily (market/flow.py): units newly posted below the
previous snapshot's cheapest price. Data: SYNTHETIC (rows written straight into supply_flow_daily).

Model under test:  V' = V - min(u, 0.9 V);  post price days = (ahead + yours) / (share x V');
days_to_sell = cheaper / V' + yours / (share x V').  Never shorter than the fixed queue; unknown -> unchanged
numbers plus the caveat `undercut_unmodelled`.
"""
from __future__ import annotations

import pytest

from goldintel.db.repository import SQLiteRepository
from goldintel.market import selling as sl
from goldintel.market.expiry import days_to_sell, days_to_sell_detail
from goldintel.market.stats import Listing
from goldintel.markets import canonical_market

MKT = "forever.us.pvp.horde"
DAY = 86_400_000
TODAY = 20_800
NOW = TODAY * DAY + 12 * 3_600_000
HOUR = 3_600_000


def _repo(rows=()):
    """rows: (item_key, day, new_units, new_low_units, pairs, span_hours)."""
    repo = SQLiteRepository()
    repo.upsert_market(canonical_market("us", "pvp", "horde"))
    for key, day, new, low, pairs, hours in rows:
        repo.conn.execute(
            "INSERT INTO supply_flow_daily (market_id, item_key, day, new_units, new_auctions, new_low_units, gone_units, "
            "partial_units, listed_before, listed_after, first_listed, last_listed, pairs, span_ms) "
            "VALUES (?,?,?,?,?,?,0,0,0,0,0,0,?,?)", (MKT, key, day, new, new, low, pairs, hours * HOUR))
    repo.conn.commit()
    return repo


def codes(x):
    return [c["code"] for c in x["caveats"]]


# ── the pressure: derived from stored data or not at all ─────────────────────
def test_pressure_is_units_below_the_floor_per_day_with_its_sample():
    repo = _repo([("1", TODAY - 1, 2400, 600, 24, 24), ("1", TODAY, 1200, 300, 12, 12)])
    u = sl.undercut_pressure(repo, MKT, "1", NOW)
    assert u["known"] and u["per_day"] == 600.0 and u["new_per_day"] == 2400.0     # 900 units in 36 h
    assert u["undercut_share_of_new"] == 0.25 and u["pairs"] == 36 and u["hours"] == 36.0
    assert "estimate" in u["basis"] and u["source"].startswith("supply flow")
    assert sl.undercut_pressure_many(repo, MKT, ["1", "2"], NOW)["2"]["known"] is False


@pytest.mark.parametrize("rows,why", [
    ([], "no supply-flow data"),
    ([("1", TODAY, 100, 50, 3, 3)], "too little"),                       # 3 pairs over 3 h
    ([("1", TODAY - 3, 5000, 2000, 24, 24)], "stale"),                   # newest row 3 days old
])
def test_pressure_is_unknown_not_guessed(rows, why):
    u = sl.undercut_pressure(_repo(rows), MKT, "1", NOW)
    assert u["known"] is False and u["per_day"] is None and why in u["reason"]
    assert "new_low_units" in u["needs"], "says exactly which data would be needed"


# ── scenario: no flow data -> every number unchanged ─────────────────────────
BOOK = [Listing(420, 2, 1), Listing(500, 30, 3), Listing(900, 5, 1)]


def test_no_flow_data_leaves_the_numbers_unchanged_and_says_so():
    base = sl.best_post_price(BOOK, 1, 6.3, 0.05, cost=100, market_value=433)
    unknown = sl.best_post_price(BOOK, 1, 6.3, 0.05, cost=100, market_value=433,
                                 undercut=sl.undercut_pressure(_repo(), MKT, "1", NOW))
    strip = lambda o: [{k: c[k] for k in ("price", "units_ahead", "days", "profit", "per_day", "ok")}  # noqa: E731
                       for c in o["candidates"]]
    assert strip(base) == strip(unknown) and base["best"] == unknown["best"]
    # the pre-change figures (0.20.0): 419c, nothing ahead, 1 / (6.3 x 0.25) = 0.63 days
    assert base["best"]["price"] == 419 and base["best"]["days"] == 0.63
    for o in (base, unknown):
        assert o["days_basis"] == "fixed_queue" and codes(o) == ["undercut_unmodelled"]
        assert o["caveats"][0]["needs"] == sl.UNDERCUT_NEEDS
    assert days_to_sell(10, 40, 20.0, 0.25) == days_to_sell(10, 40, 20.0, 0.25, None) == 40 / 20 + 10 / 5
    d = days_to_sell_detail(10, 40, 20.0, 0.25, None)
    assert d["days"] == d["days_fixed_queue"] == 4.0 and d["days_basis"] == "fixed_queue"
    assert codes(d) == ["undercut_unmodelled"]


# ── scenario: highly liquid market with heavy relisting ──────────────────────
def test_liquid_market_with_heavy_undercutting_takes_longer_never_shorter():
    # 10,000 sold a day (low end), 6,000 a day newly posted below the cheapest price, your share 2%
    repo = _repo([("1", TODAY - 1, 40_000, 6_000, 24, 24), ("1", TODAY, 20_000, 3_000, 12, 12)])
    u = sl.undercut_pressure(repo, MKT, "1", NOW)
    assert u["per_day"] == 6000.0
    d = days_to_sell_detail(2000, 5000, 10_000.0, 0.02, u)
    assert d["days_fixed_queue"] == 5000 / 10_000 + 2000 / 200 == 10.5
    assert d["days"] == pytest.approx(5000 / 4000 + 2000 / 80) and d["days"] > d["days_fixed_queue"]   # 26.25
    assert d["days_basis"] == "undercut_adjusted" and d["undercut_per_day"] == 6000.0 and codes(d) == []
    book = [Listing(1000, 500, 5), Listing(1010, 4000, 40)]
    fixed = sl.best_post_price(book, 100, 10_000.0, 0.05, cost=500, share=0.02)
    adj = sl.best_post_price(book, 100, 10_000.0, 0.05, cost=500, share=0.02, undercut=u)
    assert adj["days_basis"] == "undercut_adjusted" and adj["undercut"]["per_day"] == 6000.0
    by = {c["price"]: c for c in fixed["candidates"]}
    for c in adj["candidates"]:
        assert c["days"] >= by[c["price"]]["days"] and c["days_fixed_queue"] == by[c["price"]]["days"]
        assert c["per_day"] <= by[c["price"]]["per_day"]
    # 999c: nothing ahead, 100 / (0.02 x 4,000) = 1.25 days instead of 100 / 200 = 0.5
    assert by[999]["days"] == 0.5 and next(c for c in adj["candidates"] if c["price"] == 999)["days"] == 1.25


def test_no_undercutting_seen_is_a_measurement_of_zero_not_unknown():
    repo = _repo([("1", TODAY - 1, 400, 0, 24, 24)])
    u = sl.undercut_pressure(repo, MKT, "1", NOW)
    assert u["known"] and u["per_day"] == 0.0
    d = days_to_sell_detail(10, 40, 20.0, 0.25, u)
    assert d["days"] == d["days_fixed_queue"] and d["days_basis"] == "undercut_adjusted" and codes(d) == []


# ── scenario: thin market ────────────────────────────────────────────────────
def test_thin_market_where_cheaper_stock_arrives_as_fast_as_it_sells_is_capped_and_flagged():
    # 2 sold a day, 3 a day posted below the floor: a passive listing may never sell
    repo = _repo([("1", TODAY - 1, 4, 3, 20, 24)])
    u = sl.undercut_pressure(repo, MKT, "1", NOW)
    d = days_to_sell_detail(1, 0, 2.0, 0.25, u)
    assert d["days_fixed_queue"] == 2.0
    assert d["days"] == pytest.approx(1 / (0.25 * 0.2)) == pytest.approx(20.0)      # V' capped at 10% of V
    assert codes(d) == ["undercut_saturated"] and "lower bound" in d["caveats"][0]["text"]
    out = sl.best_post_price([Listing(5000, 1, 1)], 1, 2.0, 0.05, cost=1000, undercut=u)
    assert out["best"] is None and "within" in out["why"] and "undercut_saturated" in codes(out)
    # the thin market with too little flow data: untouched
    few = sl.undercut_pressure(_repo([("1", TODAY, 1, 1, 2, 2)]), MKT, "1", NOW)
    assert days_to_sell_detail(1, 0, 2.0, 0.25, few)["days"] == 2.0


# ── scenario: no sales ───────────────────────────────────────────────────────
def test_no_sale_market_has_no_days_at_all():
    u = sl.undercut_pressure(_repo([("1", TODAY - 1, 50, 20, 24, 24)]), MKT, "1", NOW)
    for v in (None, 0, 0.0):
        d = days_to_sell_detail(5, 10, v, 0.25, u)
        assert d["days"] is None and d["days_basis"] is None and codes(d) == ["no_sales"]
        assert days_to_sell(5, 10, v, 0.25, 20.0) is None
        assert sl.best_post_price(BOOK, 5, v, 0.05, undercut=u) is None
    assert sl.undercut_rate(None, u)["rate"] is None


# ── scenario: stale data ─────────────────────────────────────────────────────
def test_stale_flow_is_not_used():
    u = sl.undercut_pressure(_repo([("1", TODAY - 3, 40_000, 20_000, 24, 24)]), MKT, "1", NOW)
    assert not u["known"] and "stale" in u["reason"]
    d = days_to_sell_detail(100, 0, 1000.0, 0.25, u)
    assert d["days"] == d["days_fixed_queue"] == 0.4 and codes(d) == ["undercut_unmodelled"]
    assert "stale" in d["caveats"][0]["reason"]


# ── properties ───────────────────────────────────────────────────────────────
@pytest.mark.parametrize("u", [0.0, 0.5, 5.0, 19.0, 20.0, 500.0])
@pytest.mark.parametrize("units,cheaper", [(1, 0), (10, 40), (500, 3)])
def test_adjusted_days_are_bounded_and_never_shorter(u, units, cheaper):
    fixed = days_to_sell(units, cheaper, 20.0, 0.25)
    adj = days_to_sell(units, cheaper, 20.0, 0.25, u)
    assert fixed <= adj <= fixed / (1 - sl.MAX_UNDERCUT_SHARE) + 1e-9


def test_a_flip_is_not_penalised_for_the_cheap_units_it_buys_itself():
    """evaluate_flip takes the units it buys out of the measured inflow; opt-in, default unchanged."""
    import json

    from goldintel.fees import FeeModel
    from goldintel.flipping.engine import STRATEGIES, evaluate_flip
    from goldintel.ingest.service import IngestService
    from goldintel.market.analysis import analyse_item
    from goldintel.market.history import HistoryService, epoch_day
    t0, item = 1_795_000_000_000, 9_000_001
    repo = SQLiteRepository()
    repo.upsert_market(canonical_market("us", "pvp", "horde"))
    svc, h = IngestService(repo, clock=lambda: t0 + 400 * DAY), HistoryService(repo)

    def snap(ts, rows):
        svc.import_bytes("blizzard_api", json.dumps({"auctions": [
            {"id": i, "item": {"id": item}, "quantity": 20, "unit_price": p, "time_left": "VERY_LONG"} for i, p in rows]}).encode(),
            market_id=MKT, observed_at=ts, scope="commodities")
    for d in range(20):                                   # new ids each day (identical payloads are deduplicated)
        ids = list(range(d * 10 + 1, d * 10 + 11))
        snap(t0 + d * DAY, [(i, 1000 + n) for n, i in enumerate(ids)])
        h.rollup_day(MKT, str(item), epoch_day(t0) + d)
    now = t0 + 20 * DAY
    snap(now - 6 * HOUR, [(i, 1000) for i in ids])
    snap(now, [(90_000 + i, 600) for i in range(3)] + [(i, 1000) for i in ids[3:]])
    a = analyse_item(repo, h, MKT, str(item), now + HOUR)
    a.demand = {"units_per_day": 12.0, "sizing_per_day": 10.0, "method": "test", "trust": "good"}
    kw = dict(house_type="faction", fee_model=FeeModel())
    base, why = evaluate_flip(repo, a, STRATEGIES["aggressive"], **kw)
    assert base is not None, why
    assert base.units_available == 26 and base.est_days_to_sell == 13.8          # the 0.20.0 figures
    assert base.days_basis == "fixed_queue" and base.days_fixed_queue == 13.8
    assert "undercut_unmodelled" in [c["code"] for c in base.caveats]
    # the 60 cheap units ARE the measured inflow (60 units in 24 h): bought by the flip, nothing is left
    own = {"known": True, "per_day": 60.0, "hours": 24.0, "pairs": 24, "basis": "test"}
    same, _ = evaluate_flip(repo, a, STRATEGIES["aggressive"], undercut=own, **kw)
    assert (same.units_available, same.est_days_to_sell, same.expected_net_profit) == \
           (base.units_available, base.est_days_to_sell, base.expected_net_profit)
    assert same.days_basis == "undercut_adjusted" and same.undercut_per_day == 0.0
    # 64 a day over 24 h: 4 a day remain after the flip's own 60 -> V' = 6: fewer units fit in 14 days
    more = {"known": True, "per_day": 64.0, "hours": 24.0, "pairs": 24, "basis": "test"}
    adj, _ = evaluate_flip(repo, a, STRATEGIES["aggressive"], undercut=more, **kw)
    assert adj.undercut_per_day == 4.0 and adj.units_available == 8 < base.units_available   # (84-60)x.25/.75
    assert adj.est_days_to_sell <= 14 and adj.days_fixed_queue < adj.est_days_to_sell
    assert adj.expected_net_profit < base.expected_net_profit
