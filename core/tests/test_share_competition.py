"""Competition-aware default share of sales (market/demand.assumed_share): unmeasured, it is
min(25%, 1 / (competing listings + 1)), never under the floor; a measured share always wins; unknown listings
keep 25%. It can only make days to sell, sizing and stock cover more cautious. SYNTHETIC data."""
import pytest

from goldintel import inventory_health
from goldintel.db.repository import SQLiteRepository
from goldintel.market import calibration as cal
from goldintel.market import demand, prefetch, selling
from goldintel.market.expiry import DepositRisk, days_to_sell
from goldintel.markets import canonical_market

DAY = 86_400_000
NOW = 20_800 * DAY + 12 * 3_600_000
TODAY = NOW // DAY
M = "forever.us.pvp.horde"
H = 3_600_000


def _repo():
    repo = SQLiteRepository()
    repo.upsert_market(canonical_market("us", "pvp", "horde"))
    return repo


def _sales(repo, key, per_day, days=7):
    """`per_day` units sold a day, seen by hourly snapshots, for the last `days` days (0: watched, nothing sold)."""
    for d in range(days):
        demand.add_rows(repo, M, TODAY - d, "own",
                        {key: [per_day, per_day, per_day, per_day, 0, 0, 0, max(1, per_day) if per_day else 0,
                               24 * H, 24, 0, H, per_day * 100]})


def _listings(repo, key, n, day=TODAY, units=None):
    repo.save_price_daily({"market_id": M, "item_key": key, "day": day, "min_unit": 100, "p10_unit": 100,
                           "median_unit": 100, "mean_unit": 100, "max_unit": 100, "market_value": 100,
                           "units_listed": units if units is not None else n, "listings": n, "snapshots": 24,
                           "outliers_removed": 0, "sources": "blizzard_api", "confidence": 0.9, "computed_at": NOW})


def _measured(repo, key, share, used=1):
    repo.conn.execute("INSERT INTO demand_share VALUES (?,?,?,?,?,?,?,?,?,?)", (M, key, share, used, 12, 40, 52.0, 30.0, 0, NOW))


# ── the rule ──────────────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("listings, share", [(0, 0.25), (3, 0.25), (4, 0.2), (9, 0.1), (50, 0.02), (5000, 0.02),
                                             (None, 0.25), (-1, 0.25)])
def test_assumed_share(listings, share):
    assert demand.assumed_share(listings) == share


def test_never_above_the_default_never_under_the_floor_and_never_rising():
    prev = demand.DEFAULT_SHARE
    for n in range(0, 6000):
        s = demand.assumed_share(n)
        assert demand.SHARE_FLOOR <= s <= demand.DEFAULT_SHARE and s <= prev
        prev = s
    assert demand.SHARE_FLOOR == cal.SHARE_CLAMP[0]                # the lowest share a measurement can report
    assert selling.SHARE == inventory_health.SHARE == demand.DEFAULT_SHARE == 0.25


def test_share_basis_says_what_the_share_rests_on():
    row = {"share": 0.4, "used": 1, "auctions": 12, "sold_units": 40, "listed_h": 52.0, "over": 0}
    sh, b = cal.share_basis(row, 0.25, (5000, TODAY))              # measured: the listing count changes nothing
    assert sh == 0.4 and b["source"] == "yours" and b["label"] == "measured" and "listings" not in b
    assert cal.share_basis(row, 0.25) == (sh, b)
    sh, b = cal.share_basis(None, 0.25)                            # the call every existing caller makes
    assert sh == 0.25 and b == {"source": "default", "measured": None, "auctions": 0, "sold_units": 0,
                                "listed_h": 0.0, "over": False, "label": "default 25%"}
    sh, b = cal.share_basis(None, 0.25, (50, TODAY))
    assert sh == 0.02 and b["source"] == "listings" and b["label"] == "assumed from 50 competing listings"
    assert b["listings"] == 50 and b["listings_day"] == TODAY and b["floored"] and b["default"] == 0.25
    sh, b = cal.share_basis(None, 0.25, (3, TODAY))                # an equal split is not below 25%: the default
    assert sh == 0.25 and b["source"] == "default" and b["label"] == "default 25%" and b["listings"] == 3
    sh, b = cal.share_basis({**row, "used": 0}, 0.25, (9, TODAY))  # measured but too few auctions: still assumed
    assert sh == 0.1 and b["source"] == "listings" and b["measured"] == 0.4 and b["auctions"] == 12


# ── through demand.estimate: callers need no change ───────────────────────────────────────────────
@pytest.mark.parametrize("listings, share, source, label", [
    (0, 0.25, "default", "default 25%"), (3, 0.25, "default", "default 25%"),
    (50, 0.02, "listings", "assumed from 50 competing listings"),
    (5000, 0.02, "listings", "assumed from 5000 competing listings")])
def test_estimate_carries_the_share(listings, share, source, label):
    repo = _repo()
    _sales(repo, "2589", 40)
    _listings(repo, "2589", listings)
    d = demand.estimate(repo, M, "2589", NOW)
    assert d["share"] == share == demand.share(d) and d["share_basis"]["source"] == source
    assert d["share_basis"]["label"] == label == demand.share_label(d)
    assert demand.estimate_market(repo, M, NOW)["2589"]["share"] == share


def test_unknown_or_stale_listings_keep_the_default():
    repo = _repo()
    _sales(repo, "2589", 40)
    d = demand.estimate(repo, M, "2589", NOW)                      # no daily price row at all
    assert d["share"] == 0.25 and d["share_basis"]["source"] == "default" and "listings" not in d["share_basis"]
    _listings(repo, "2589", 900, day=TODAY - demand.LISTINGS_MAX_AGE_DAYS - 1)      # too old to be "now"
    assert demand.estimate(repo, M, "2589", NOW)["share"] == 0.25
    _listings(repo, "2589", 9, day=TODAY - demand.LISTINGS_MAX_AGE_DAYS)
    _listings(repo, "2589", 19, day=TODAY - 1)                     # the newest day within the window counts
    d = demand.estimate(repo, M, "2589", NOW)
    assert d["share"] == 0.05 and d["share_basis"]["listings_day"] == TODAY - 1
    assert demand.share(None) == 0.25 and demand.share({}) == 0.25 and demand.share_label(None) == "default 25%"
    assert demand.competing_listings(repo, M, [], TODAY) == {} and demand.competing_listings(repo, M, ["1"], TODAY) == {}


def test_a_measured_share_overrides_the_listing_count():
    repo = _repo()
    _sales(repo, "2589", 40)
    _listings(repo, "2589", 5000)
    _measured(repo, "2589", 0.4)
    d = demand.estimate(repo, M, "2589", NOW)
    assert d["share"] == 0.4 and d["share_basis"]["source"] == "yours" and d["share_basis"]["label"] == "measured"
    assert demand.estimate_market(repo, M, NOW)["2589"]["share"] == 0.4
    s = cal.item_sales(repo, M, "2589", NOW)
    assert s["share"] == 0.4 and s["share_basis"]["source"] == "yours"
    repo.conn.execute("UPDATE demand_share SET used=0")            # not enough auctions behind it: assumed again
    d = demand.estimate(repo, M, "2589", NOW)
    assert d["share"] == 0.02 and d["share_basis"]["source"] == "listings" and d["share_basis"]["measured"] == 0.4
    s = cal.item_sales(repo, M, "2589", NOW)
    assert s["share"] == 0.02 and s["share_basis"]["label"] == "assumed from 5000 competing listings"
    assert "not identifiable" in s["share_note"]


def test_a_loop_inside_a_prefetch_scope_reads_the_listings_once():
    repo = _repo()
    keys = [str(2000 + i) for i in range(40)]
    for i, k in enumerate(keys):
        _sales(repo, k, 10 + i, days=2)
        _listings(repo, k, i)
    plain = {k: demand.estimate(repo, M, k, NOW) for k in keys}
    seen = []
    repo.conn.set_trace_callback(lambda sql: seen.append(sql) if "listings FROM price_daily" in sql else None)
    try:
        with prefetch.scope(repo, M, keys, NOW):
            scoped = {k: demand.estimate(repo, M, k, NOW) for k in keys}
    finally:
        repo.conn.set_trace_callback(None)
    assert scoped == plain and len(seen) == 1                      # one statement for the 40 items
    assert [plain[k]["share"] for k in keys[:6]] == [0.25, 0.25, 0.25, 0.25, 0.2, 0.1667]


# ── what it does to the numbers ───────────────────────────────────────────────────────────────────
def test_liquid_versus_thin_market():
    repo = _repo()
    _sales(repo, "765", 500)                                       # a crowded commodity: 500 sold a day, 480 listings
    _listings(repo, "765", 480, units=9000)
    _sales(repo, "9999", 1)                                        # a thin item: 1 sold a day, one listing
    _listings(repo, "9999", 1)
    liquid, thin = demand.estimate(repo, M, "765", NOW), demand.estimate(repo, M, "9999", NOW)
    assert liquid["share"] == 0.02 and thin["share"] == 0.25      # the thin market is unchanged
    v = demand.sizing(liquid)
    before, after = days_to_sell(200, 0, v, demand.DEFAULT_SHARE), days_to_sell(200, 0, v, demand.share(liquid))
    assert after == pytest.approx(before * 12.5) and after > before
    vt = demand.sizing(thin)
    assert days_to_sell(2, 0, vt, demand.share(thin)) == days_to_sell(2, 0, vt, demand.DEFAULT_SHARE)
    # stock cover and the chance to sell follow, with the basis in words
    r = DepositRisk(repo, NOW)
    p_new = r.p_sell(M, 765, 200, liquid)
    p_old = r.p_sell(M, 765, 200, {**liquid, "share": 0.25, "share_basis": {"source": "default"}})
    assert p_new["p"] < p_old["p"] and "your share 2.0% (assumed from 480 competing listings)" in p_new["basis"]
    assert "your share 25% ->" in p_old["basis"]                  # the wording of an unchanged share is unchanged
    st_new = r.sell_through(M, 765, 200, liquid)
    st_old = r.sell_through(M, 765, 200, {**liquid, "share": 0.25, "share_basis": {"source": "default"}})
    assert st_new["fraction"] <= st_old["fraction"] and "assumed from 480 competing listings" in st_new["basis"]


def test_it_is_never_more_optimistic_than_before():
    for n in (0, 1, 3, 4, 10, 50, 500, 5000):
        s = demand.assumed_share(n)
        for units, cheaper, v in ((1, 0, 0.5), (20, 5, 12.0), (500, 300, 900.0)):
            assert days_to_sell(units, cheaper, v, s) >= days_to_sell(units, cheaper, v, demand.DEFAULT_SHARE)


def test_no_sale_seen_is_still_unknown_demand_not_a_share_question():
    repo = _repo()
    _sales(repo, "4306", 0)                                        # watched for a week, nothing sold
    _listings(repo, "4306", 60)
    d = demand.estimate(repo, M, "4306", NOW)
    assert d["prior_only"] and demand.level(d) == "none seen"
    assert d["share"] == 0.02 and d["share_basis"]["source"] == "listings"
    assert not demand.sizing(d)                                    # no sales rate to size on
    assert days_to_sell(5, 0, demand.sizing(d), demand.share(d)) is None        # unknown stays unknown, not 0
    assert demand.estimate(repo, M, "424242", NOW) is None        # never watched: no estimate, no share
    best = selling.best_post_price([], 5, demand.sizing(d), 0.05, share=demand.share(d))
    assert best is None


def test_best_post_price_passes_the_basis_through():
    class L:
        def __init__(self, unit, quantity):
            self.unit, self.quantity = unit, quantity
    ls = [L(100, 10), L(120, 10)]
    old = selling.best_post_price(ls, 5, 40, 0.05)
    assert "share_basis" not in old and old["share"] == 0.25      # callers that pass nothing: unchanged
    new = selling.best_post_price(ls, 5, 40, 0.05, share=0.02, share_basis={"label": "assumed from 50 competing listings"})
    assert new["share_basis"]["label"] == "assumed from 50 competing listings"
    days = {c["price"]: c["days"] for c in new["candidates"]}
    days_old = {c["price"]: c["days"] for c in old["candidates"]}
    assert all(days[p] >= days_old[p] for p in days if p in days_old)
