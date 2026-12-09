"""Cancels versus sales (market/demand.py, docs/DEMAND_MODEL.md). SYNTHETIC ids, prices and sales.

relist_evidence: what raw snapshots say (an upper bound on relists, diagnostic only).
churn_check / apply_churn: the plausibility rule that marks an estimate churn-suspect, lowers its trust label and
its sizing rate, and never raises anything."""
from goldintel.db.repository import SQLiteRepository
from goldintel.market import demand as dm
from goldintel.market import flow
from goldintel.market.demand import add_rows
from goldintel.market.history import epoch_day
from goldintel.market.lifecycle import FIELDS
from goldintel.markets import canonical_market as cm

NOW = 1_795_000_000_000
H = 3_600_000
TODAY = epoch_day(NOW)
HERE = cm("us", "pvp", "horde")
M = HERE.market_id
GEAR, ORE = "9700001", "9700002"


def _snaps(*books):
    """books: one {id: (qty, unit)} per hourly snapshot of item GEAR."""
    return [(NOW + i * H, {f"bz:{k}": (GEAR, q, u, "LONG") for k, (q, u) in b.items()}) for i, b in enumerate(books)]


# ── relist_evidence on synthetic snapshots ───────────────────────────────────────────────────────────────
def test_pure_sales_match_nothing():
    ev = dm.relist_evidence(_snaps({1: (1, 100), 2: (1, 105), 3: (1, 110)}, {3: (1, 110)}, {3: (1, 110)}))
    assert ev["gone_auctions"] == 2 and ev["matched_auctions"] == 0 and ev["matched_share"] == 0.0
    assert ev["upper_bound"] and ev["estimate"]


def test_pure_cancel_relist_matches_everything():
    # both listings vanish and two new ones appear a little cheaper in the same snapshot
    ev = dm.relist_evidence(_snaps({1: (1, 100), 2: (1, 105)}, {3: (1, 99), 4: (1, 104)}, {3: (1, 99), 4: (1, 104)}))
    assert ev["gone_auctions"] == 2 and ev["matched_auctions"] == 2 and ev["matched_share"] == 1.0


def test_mixed_matches_one_to_one():
    # three gone, one new cheaper listing: at most one of them was a relist
    ev = dm.relist_evidence(_snaps({1: (1, 100), 2: (1, 100), 3: (1, 100)}, {4: (1, 98)}, {4: (1, 98)}))
    assert ev["gone_auctions"] == 3 and ev["matched_auctions"] == 1 and ev["matched_share"] == round(1 / 3, 3)


def test_undercut_ladder_counts_each_step_and_the_next_snapshot():
    # 100 -> 99 -> 98 -> 97: one seller walking the price down, one relist per hour; the last step's
    # relist shows up one snapshot late (id 5 appears at the snapshot after the removal)
    ev = dm.relist_evidence(_snaps({1: (1, 100)}, {2: (1, 99)}, {3: (1, 98)}, {}, {5: (1, 97)}))
    assert ev["gone_auctions"] == 3 and ev["matched_auctions"] == 3


def test_relist_needs_same_quantity_a_new_id_and_a_price_in_the_band():
    # a dearer listing, a different stack size, a listing far cheaper (-50%), and one that was already there
    ev = dm.relist_evidence(_snaps({1: (1, 100), 9: (1, 95)}, {2: (1, 120), 3: (5, 99), 4: (1, 50), 9: (1, 95)}))
    assert ev["gone_auctions"] == 1 and ev["matched_auctions"] == 0
    assert dm.relist_evidence([])["matched_share"] is None
    far = [(NOW, {"bz:1": (GEAR, 1, 100, "LONG")}), (NOW + 13 * H, {"bz:2": (GEAR, 1, 99, "LONG")})]
    assert dm.relist_evidence(far)["pairs"] == 0                      # more than 12 h apart: not paired


# ── the churn rule ───────────────────────────────────────────────────────────────────────────────────────
def _est(rate=12.0, lo=8.0, per_buy=1.0, partial=0, label="good", **kw):
    d = {"units_per_day": rate, "lo80": lo, "hi80": rate * 1.6, "sizing_per_day": lo, "label": label,
         "method": "lifecycle_v2", "prior_only": False, "units_per_buy": per_buy,
         "removed": {"partial": partial, "early": 40, "ambiguous": 10, "cancels": 0}, "caveat": "basis",
         "trust_why": ["about hourly snapshots over 100 h this week"]}
    d.update(kw)
    return d


def test_churn_rule_thresholds():
    assert dm.churn_check(_est(), 4.0)["suspect"]                       # 12/day against 4 listed: 3x a day
    assert not dm.churn_check(_est(), 6.1)["suspect"]                   # under CHURN_TURNOVER (2x)
    assert not dm.churn_check(_est(rate=1.9, lo=1.0), 0.5)["suspect"]   # under CHURN_MIN_RATE
    assert dm.churn_check(_est(), 4.0, replaced_share=0.9)["suspect"]
    assert not dm.churn_check(_est(), 4.0, replaced_share=0.3)["suspect"]   # the book drained: removals weren't relists
    # not judged: unknown listed units (never read as 0), stackables, no sale seen, other methods
    assert dm.churn_check(_est(), None) is None and dm.churn_check(_est(), 0) is None
    assert dm.churn_check(_est(per_buy=7.5), 4.0) is None
    assert dm.churn_check(_est(partial=3), 4.0) is None
    assert dm.churn_check(_est(prior_only=True), 4.0) is None
    assert dm.churn_check({"units_per_day": 50.0, "method": "scan_churn_upper_bound"}, 4.0) is None


def test_apply_churn_only_lowers():
    d = dm.apply_churn(_est(), dm.churn_check(_est(), 4.0))
    assert d["churn_suspect"] and d["units_per_day"] == 12.0 and d["lo80"] == 8.0      # the estimate itself is kept
    assert d["sales_adj"] == 8.0                       # capped at CHURN_TURNOVER x 4 listed
    assert d["sales_adj_lo"] == round(8.0 * 8.0 / 12.0, 1) and d["sizing_per_day"] == d["sales_adj_lo"]
    assert d["label"] == "rough" and d["label_before_caveats"] == "good"
    assert d["relist_share"] is None                   # not measurable: never a made-up share
    assert "relisting suspected" in d["caveat"]
    again = dm.apply_churn(d, dm.churn_check(d, 4.0))  # idempotent: the label drops one step, once
    assert again["label"] == "rough" and again["sizing_per_day"] == d["sales_adj_lo"]
    # not suspect: nothing moves
    ok = dm.apply_churn(_est(), dm.churn_check(_est(), 50.0))
    assert not ok["churn_suspect"] and ok["label"] == "good" and ok["sizing_per_day"] == 8.0
    assert (ok["sales_adj"], ok["sales_adj_lo"]) == (12.0, 8.0)
    # for any listed count the adjusted numbers never exceed the estimate's own
    for listed in (0.1, 1, 3, 5.9, 6, 7, 100):
        x = dm.apply_churn(_est(), dm.churn_check(_est(), listed))
        assert x["sales_adj"] <= 12.0 and x["sales_adj_lo"] <= 8.0 and x["sizing_per_day"] <= 8.0


def test_shared_sales_floor_is_respected():
    # players who share their sales sold 10 a day: real sales, so the churn cap can't go below them
    d = _est(shared_floor={"per_day": 10.0, "days": 5})
    d = dm.apply_churn(d, dm.churn_check(d, 2.0))
    assert d["churn_suspect"] and d["sales_adj"] == 10.0 and d["sales_adj_lo"] == 8.0   # min(lo, max(floor, scaled))


# ── through the database ─────────────────────────────────────────────────────────────────────────────────
def _repo():
    repo = SQLiteRepository()
    repo.upsert_market(HERE)
    return repo


def _price_day(repo, key, day, units):
    repo.save_price_daily({"market_id": M, "item_key": key, "day": day, "min_unit": 1000, "p10_unit": 1000,
                           "median_unit": 1000, "mean_unit": 1000, "max_unit": 1000, "market_value": 1000,
                           "units_listed": units, "listings": units, "snapshots": 4, "outliers_removed": 0,
                           "sources": "blizzard_api", "confidence": 0.8, "computed_at": NOW})


def _demand_day(repo, key, day, sold, *, partial=0, stack=1):
    row = dict.fromkeys(FIELDS, 0)
    early = sold - partial
    row.update(sales_est=float(sold), sales_lo=partial, sales_hi=sold, partial=partial, early=early,
               events=max(1, early // stack) + (1 if partial else 0), span_ms=24 * H, pairs=24, max_gap_ms=H,
               sold_value=sold * 1000)
    add_rows(repo, M, day, "own", {key: [row[f] for f in FIELDS]}, replace=True)


def _flow_day(repo, key, day, new, gone):
    cols = dict.fromkeys(flow.COLS, 0)
    cols.update(new_units=new, new_auctions=new, gone_units=gone, listed_before=96, listed_after=96, pairs=24,
                span_ms=24 * H)
    repo.conn.execute(f"INSERT INTO supply_flow_daily (market_id, item_key, day, {', '.join(flow.COLS)}, first_listed, "
                      f"last_listed) VALUES (?,?,?,{','.join('?' * len(flow.COLS))},4,4)",
                      (M, key, day, *[cols[c] for c in flow.COLS]))


def test_estimate_marks_gear_churn_and_leaves_commodities_alone():
    repo = _repo()
    for d in range(6, -1, -1):
        _demand_day(repo, GEAR, TODAY - d, 12)             # 12 "sales" a day ...
        _price_day(repo, GEAR, TODAY - d, 4)               # ... of an item with 4 listed
        _demand_day(repo, ORE, TODAY - d, 400, partial=150, stack=20)
        _price_day(repo, ORE, TODAY - d, 100)              # a commodity turning over 4x a day: its own rules
    repo.commit()
    g = dm.estimate(repo, M, GEAR, NOW)
    assert g["churn_suspect"] and g["label"] == "rough" and g["label_before_caveats"] == "good"
    assert g["churn"]["listed_units"] == 4.0 and g["churn"]["replaced_share"] is None
    assert g["sales_adj"] == 8.0 < g["units_per_day"] and g["sizing_per_day"] == g["sales_adj_lo"] < g["lo80"]
    assert "churn_suspect" in [c["code"] for c in g["caveats"]] and g["trust"] == "rough"
    assert dm.sizing(g) == g["sales_adj_lo"]
    o = dm.estimate(repo, M, ORE, NOW)
    assert not o["churn_suspect"] and o["churn"] is None and o["label"] == "good"
    assert o["sizing_per_day"] == o["lo80"] and o["sales_adj"] == o["units_per_day"]
    # the house-wide read gives the same verdicts and numbers
    em = dm.estimate_market(repo, M, NOW)
    for k, one in ((GEAR, g), (ORE, o)):
        for f in ("units_per_day", "lo80", "sizing_per_day", "label", "churn_suspect", "sales_adj", "sales_adj_lo"):
            assert em[k][f] == one[f], (k, f)


def test_drained_book_is_not_churn_and_unknown_book_is_not_judged():
    repo = _repo()
    DRAIN, NOBOOK = "9700003", "9700004"
    for d in range(6, -1, -1):
        _demand_day(repo, DRAIN, TODAY - d, 12)
        _price_day(repo, DRAIN, TODAY - d, 4)
        _flow_day(repo, DRAIN, TODAY - d, new=2, gone=12)   # 12 gone, only 2 posted: they can't be relists
        _demand_day(repo, NOBOOK, TODAY - d, 12)            # no daily price row: the listed units are unknown
    repo.commit()
    d = dm.estimate(repo, M, DRAIN, NOW)
    assert not d["churn_suspect"] and d["relist_share_max"] == round(2 / 12, 3) and d["label"] == "good"
    n = dm.estimate(repo, M, NOBOOK, NOW)
    assert n["churn"] is None and not n["churn_suspect"] and n["sizing_per_day"] == n["lo80"]
    rows = [dict(r) for r in repo.query("SELECT * FROM supply_flow_daily WHERE item_key=?", (DRAIN,))]
    assert flow.replaced_share(rows) == round(2 / 12, 3)
    assert flow.replaced_share(rows[:0]) is None


def test_prefetch_scope_gives_the_same_churn_verdict():
    from goldintel.market.prefetch import scope
    repo = _repo()
    for d in range(6, -1, -1):
        _demand_day(repo, GEAR, TODAY - d, 12)
        _price_day(repo, GEAR, TODAY - d, 4)
    repo.commit()
    plain = dm.estimate(repo, M, GEAR, NOW)
    with scope(repo, M, [GEAR, ORE], NOW):
        inside = dm.estimate(repo, M, GEAR, NOW)
        week = dm.estimate(repo, M, GEAR, NOW, days=7)
    assert inside["churn_suspect"] and inside["sales_adj"] == plain["sales_adj"] and week["churn_suspect"]
