"""Pre-computed demand (market/demand.py) must match the full per-item computation."""
import json
import random

import pytest

from goldintel.db.repository import SQLiteRepository
from goldintel.ingest.service import IngestService
from goldintel.market.analysis import estimate_demand
from goldintel.market.demand import backfill
from goldintel.markets import canonical_market

H = 3_600_000
NOW = 1_795_000_000_000
M = "forever.us.pvp.horde"


def snapshots(n=30, seed=1):
    r = random.Random(seed)
    live, nid, out = {}, 1, []
    for h in range(n, 0, -1):
        for k in [k for k in live if r.random() < 0.15]:
            del live[k]
        while len(live) < 60:
            live[nid] = (r.choice([1, 2, 3, 4]), r.choice([1, 5, 20]), r.choice(["SHORT", "MEDIUM", "LONG", "VERY_LONG"]))
            nid += 1
        out.append((NOW - h * H, {"auctions": [{"id": k, "item": {"id": i}, "quantity": q, "unit_price": 100 * i,
                                                "time_left": t} for k, (i, q, t) in live.items()]}))
    return out


def load(snaps, order=None):
    repo = SQLiteRepository()
    repo.upsert_market(canonical_market("us", "pvp", "horde"))
    ing = IngestService(repo, clock=lambda: NOW)
    for i in (order or range(len(snaps))):
        ts, doc = snaps[i]
        ing.import_bytes("blizzard_api", json.dumps(doc).encode(), market_id=M, observed_at=ts, scope="commodities")
    return repo


def slow(repo, key):
    repo.conn.execute("UPDATE ingest_batch SET demand_prev=NULL")      # forces the full computation
    d = estimate_demand(repo, M, key, NOW)
    backfill(repo)
    return d


@pytest.mark.parametrize("key", ["1", "2", "3", "4"])
def test_precomputed_matches_full_computation(key):
    repo = load(snapshots())
    fast = estimate_demand(repo, M, key, NOW)
    assert fast["method"] == "removed_early_upper_bound"
    full = slow(repo, key)
    assert fast["units_per_day"] == pytest.approx(full["units_per_day"], rel=0.02)
    assert fast["span_days"] == pytest.approx(full["span_days"], abs=0.05)


def test_out_of_order_snapshot_is_not_double_counted():
    snaps = snapshots(10, seed=2)
    order = [i for i in range(10) if i != 5] + [5]          # snapshot 5 arrives last
    repo = load(snaps, order)
    rows = repo.query("SELECT demand_prev FROM ingest_batch ORDER BY observed_at")
    assert rows[5]["demand_prev"] == -1
    span = repo.one("SELECT MAX(span_ms) s FROM demand_daily")["s"]
    assert span <= 9 * H


def test_backfill_pairs_old_batches():
    repo = load(snapshots(8, seed=3))
    repo.conn.execute("UPDATE ingest_batch SET demand_prev=NULL")
    repo.conn.execute("DELETE FROM demand_daily")
    assert backfill(repo) == 8
    assert estimate_demand(repo, M, "1", NOW)["method"] == "removed_early_upper_bound"
