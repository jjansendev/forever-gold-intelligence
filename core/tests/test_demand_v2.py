"""Demand v2 (market/lifecycle.py + market/demand.py) against a simulated market whose true sales are
known: auctions last 2/8/24 h, buyers take the cheapest units first, some sellers cancel and repost."""
import json
import math
import random

import pytest

from goldintel.db.repository import SQLiteRepository
from goldintel.ingest.service import IngestService
from goldintel.market.analysis import estimate_demand
from goldintel.market.demand import backfill, level
from goldintel.market.lifecycle import classify_pair
from goldintel.markets import canonical_market

H = 3_600_000
NOW = 1_795_000_000_000
M = "forever.us.pvp.horde"
ITEM = 2589


def bucket(left_h):
    return "SHORT" if left_h < 0.5 else "MEDIUM" if left_h < 2 else "LONG" if left_h < 12 else "VERY_LONG"


def simulate(hours=48, buys_per_h=6.0, posts_per_h=5.0, cancel_p=0.03, gap_h=1, seed=1):
    """Returns (snapshots [(t, auctions json)], true units sold)."""
    r = random.Random(seed)
    live, nid, sold, snaps = {}, 1, 0, []
    steps = 12                                    # 5-minute steps
    t0 = NOW - hours * H
    for step in range(hours * steps):
        t = t0 + step * H // steps
        for k in [k for k, a in live.items() if a["exp"] <= t]:
            del live[k]                           # expired
        for _ in range(_pois(r, posts_per_h / steps)):
            dur = r.choice([2, 8, 8, 8, 8, 24, 24])
            live[nid] = {"qty": r.choice([1, 5, 10, 20]), "unit": r.randint(90, 130), "exp": t + dur * H}
            nid += 1
        for _ in range(_pois(r, buys_per_h / steps)):
            if not live:
                break
            k = min(live, key=lambda k: (live[k]["unit"], k))       # buyers take the cheapest
            want = r.choice([1, 1, 2, 5, 20])
            take = min(want, live[k]["qty"])
            live[k]["qty"] -= take
            sold += take
            if live[k]["qty"] == 0:
                del live[k]
        for k in [k for k, a in live.items() if a["unit"] > 115 and r.random() < cancel_p / steps]:
            del live[k]                           # pricey ones get cancelled now and then
        if step % (gap_h * steps) == 0:
            snaps.append((t, {"auctions": [{"id": k, "item": {"id": ITEM}, "quantity": a["qty"], "unit_price": a["unit"],
                                            "time_left": bucket((a["exp"] - t) / H)} for k, a in live.items()]}))
    return snaps, sold, hours


def _pois(r, lam):
    n, p, L = 0, 1.0, math.exp(-lam)
    while True:
        p *= r.random()
        if p <= L:
            return n
        n += 1


def load(snaps):
    repo = SQLiteRepository()
    repo.upsert_market(canonical_market("us", "pvp", "horde"))
    ing = IngestService(repo, clock=lambda: NOW)
    for t, doc in snaps:
        ing.import_bytes("blizzard_api", json.dumps(doc).encode(), market_id=M, observed_at=t, scope="commodities")
    return repo


@pytest.mark.parametrize("seed", [1, 2, 3, 4, 5])
def test_hourly_snapshots_track_true_sales(seed):
    snaps, sold, hours = simulate(seed=seed)
    d = estimate_demand(load(snaps), M, str(ITEM), NOW)
    true_rate = sold / (hours / 24)
    assert d["method"] == "lifecycle_v2"
    # conservative: below the truth (sales between snapshots are never seen), never wildly off,
    # and the range contains the truth
    assert 0.45 * true_rate <= d["units_per_day"] <= 1.2 * true_rate, (d, true_rate)
    assert d["lo80"] <= true_rate <= d["hi80"], (d, true_rate)
    assert d["label"] == "good"
    assert d["coverage"]["avg_gap_h"] == pytest.approx(1, abs=0.1)


def test_no_buyers_means_almost_no_demand():
    """The old rule counted 8 h auctions expiring as sales: with nobody buying it read thousands."""
    snaps, sold, _ = simulate(buys_per_h=0, cancel_p=0, gap_h=4, seed=4)
    assert sold == 0
    d = estimate_demand(load(snaps), M, str(ITEM), NOW)
    listed = sum(a["quantity"] for a in snaps[-1][1]["auctions"])
    assert d["units_per_day"] <= max(2, 0.05 * listed), d
    assert d["label"] != "good"               # 4 h gaps are never "good"


def test_long_gaps_are_rough_and_skipped_over_12h():
    snaps, _, _ = simulate(gap_h=6, seed=5)
    d = estimate_demand(load(snaps), M, str(ITEM), NOW)
    assert d["label"] in ("rough", "poor") and d["coverage"]["rough_pairs"] == d["coverage"]["pairs"]
    before = {"bz:1": (str(ITEM), 5, 100, "VERY_LONG")}
    assert classify_pair(before, {}, 13 * H, True) == {}


def test_classifier_rules():
    k = str(ITEM)
    before = {"bz:1": (k, 10, 100, "LONG"),      # partly bought (10 -> 4): 6 certain sales
              "bz:2": (k, 5, 100, "VERY_LONG"),  # gone 1 h later with 12 h+ left: bought or cancelled
              "bz:3": (k, 5, 150, "LONG"),       # gone while a cheaper unit stayed: cancelled
              "bz:4": (k, 3, 100, "SHORT")}      # gone: could have expired
    after = {"bz:1": (k, 4, 100, "LONG")}
    row = dict(zip(["sales_est", "sales_lo", "sales_hi", "partial", "early", "cancels", "ambiguous"],
                   classify_pair(before, after, H, True)[k]))
    assert row["partial"] == 6 and row["sales_lo"] == 6
    assert row["early"] == 5 and row["cancels"] == 5 and row["ambiguous"] == 3
    assert 6 < row["sales_est"] < row["sales_hi"] == 6 + 5 + 3


def test_out_of_order_and_duplicate_snapshots_are_not_double_counted():
    snaps, _, _ = simulate(hours=12, seed=6)
    repo = load(snaps[:5] + snaps[6:] + [snaps[5]])
    a = estimate_demand(repo, M, str(ITEM), NOW)
    repo.conn.execute("UPDATE ingest_batch SET demand2_prev=NULL")
    repo.conn.execute("DELETE FROM demand2_daily")
    backfill(repo)
    b = estimate_demand(repo, M, str(ITEM), NOW)
    assert b["coverage"]["hours"] <= 12
    assert a["coverage"]["hours"] <= 12


def test_one_level_scale():
    assert [level({"units_per_day": u}) for u in (None, 0, 1, 10, 80)] == ["unknown", "none seen", "low", "medium", "high"]


def test_matching_a_house_keeps_its_history_and_demand():
    from goldintel.markets import provisional_blizzard_house
    from goldintel.sources.house_match import merge_house
    repo = SQLiteRepository()
    target = canonical_market("us", "pvp", "horde")
    repo.upsert_market(target)
    h = provisional_blizzard_house("us", 113, "House 113")
    repo.upsert_market(h)
    for d in range(5):
        repo.conn.execute("INSERT INTO price_daily (market_id, item_key, day, market_value, units_listed, listings, "
                          "snapshots, outliers_removed, sources, confidence, computed_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                          (h.market_id, "2589", 20000 + d, 100, 10, 2, 1, 0, "blizzard_api", 0.5, 1))
    repo.conn.execute("INSERT INTO price_daily (market_id, item_key, day, market_value, units_listed, listings, "
                      "snapshots, outliers_removed, sources, confidence, computed_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                      (target.market_id, "2589", 20004, 999, 10, 2, 5, 0, "addon", 0.9, 1))
    from goldintel.market.demand import add_rows
    add_rows(repo, h.market_id, 20003, "repo", {"2589": [5, 1, 9, 1, 4, 0, 4, 2, 3_600_000, 1, 0, 3_600_000, 500]})
    merge_house(repo, h.market_id, target.market_id)
    rows = repo.query("SELECT day, market_value FROM price_daily WHERE market_id=? ORDER BY day", (target.market_id,))
    assert [r["day"] for r in rows] == [20000, 20001, 20002, 20003, 20004] and rows[-1]["market_value"] == 999
    assert repo.one("SELECT COUNT(*) n FROM demand2_daily WHERE market_id=?", (target.market_id,))["n"] == 1
