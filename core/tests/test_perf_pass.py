"""Performance pass (2026-12): each fast path returns exactly what the plain path did."""
from __future__ import annotations

import random
import sqlite3

from goldintel import backup
from goldintel.db.repository import SQLiteRepository, bulk_executemany
from goldintel.market import demand as dm
from goldintel.market.analysis import current_listings, listings_at_many
from goldintel.market.stats import Listing, price_round, round_half_up, snapshot_stats, weighted_median, weighted_quantile

DAY = 86_400_000
M = "forever.us.pvp.horde"


def test_rates_market_skips_quiet_items_without_changing_any_rate(tmp_path, monkeypatch):
    r = SQLiteRepository(str(tmp_path / "p.db"))
    rnd = random.Random(5)
    today = 20_400
    rows = []
    for i in range(400):
        key = str(1000 + i)
        kind = i % 5                  # 0-1: quiet (no sales), 2: quiet with a pair-less day, 3: short span, 4: selling
        for d in range(today - 6, today + 1):
            pairs = 0 if (kind == 2 and d == today - 3) else rnd.randint(1, 24)
            span = rnd.randint(60_000, 1_700_000) if kind == 3 else rnd.randint(1_800_000, 20 * 3_600_000)
            sales = rnd.uniform(0.5, 40) if kind == 4 and rnd.random() < 0.8 else 0.0
            for src in ("blizzard_api", "own"):
                rows.append((M, key, d, src, sales, int(sales), int(sales * 2), 0, 0, 0, 0, int(sales > 0), span,
                             pairs, rnd.randint(0, pairs), span // max(1, pairs), int(sales * 100)))
    r.conn.executemany(f"INSERT INTO demand2_daily (market_id, item_key, day, source, {', '.join(dm.FIELDS)}) "
                       f"VALUES ({','.join('?' * (4 + len(dm.FIELDS)))})", rows)
    r.commit()
    now = today * DAY + 12 * 3_600_000
    fast = dm.rates_market(r, M, now, days=7, min_rate=0.95)
    monkeypatch.setattr(dm, "NO_SALE_CEILING", 99.0)            # the plain path: every item read and computed
    plain = dm.rates_market(r, M, now, days=7, min_rate=0.95)
    assert fast == plain and fast, "same items, same rates"


def test_listings_at_many_matches_current_listings(tmp_path):
    from goldintel.ingest.service import IngestService
    from goldintel.ingest.parsers import ParsedBatch
    from goldintel.markets import canonical_market
    from goldintel.models import ObservationIn
    r = SQLiteRepository(str(tmp_path / "p.db"))
    mk = canonical_market("us", "pvp", "horde")
    r.upsert_market(mk) if hasattr(r, "upsert_market") else r.register_market(mk)
    t = 1_795_000_000_000
    obs = [ObservationIn(item_id=100 + i % 7, quantity=1 + i % 9, unit_buyout=None if i % 11 == 0 else 50 + i,
                         auction_ref=f"a{i}", buyout_total=(37 if i % 13 == 0 else None)) for i in range(200)]
    IngestService(r, clock=lambda: t + 1)._persist("blizzard_api", "x", ParsedBatch(observations=obs), mk.market_id, t, True, None, "all")
    keys = [str(100 + i) for i in range(8)]
    many = listings_at_many(r, mk.market_id, keys, t)
    for k in keys:
        assert [vars(x) for x in many[k]] == [vars(x) for x in current_listings(r, mk.market_id, k, t)]


def test_snapshot_stats_median_and_p10_unchanged():
    rnd = random.Random(9)
    for _ in range(5000):
        ls = [Listing(rnd.choice([rnd.randint(1, 9000), 0.185, 100]), rnd.randint(1, 30), rnd.randint(1, 3))
              for _ in range(rnd.randint(1, 10))]
        v = [x.unit for x in ls]
        w = [x.quantity for x in ls]
        st = snapshot_stats(ls)
        assert st.p10_unit == price_round(weighted_quantile(v, w, 0.10))
        assert st.median_unit == round_half_up(weighted_median(v, w))


def test_bulk_executemany_writes_every_row_and_restores_the_watch(tmp_path):
    r = SQLiteRepository(str(tmp_path / "p.db"))
    cb = getattr(r, "_trace_cb", None)
    bulk_executemany(r, "INSERT INTO user_setting (key, value) VALUES (?, ?)", [(f"k{i}", "1") for i in range(500)])
    r.commit()
    assert r.one("SELECT COUNT(*) n FROM user_setting WHERE key LIKE 'k%'")["n"] == 500
    assert getattr(r, "_trace_cb", None) is cb
    bulk_executemany(r, "INSERT INTO user_setting (key, value) VALUES (?, ?)", iter([("g1", "1")]))   # a generator too
    r.commit()
    assert r.get_setting("g1") == 1


def test_a_big_database_waits_one_second_at_start_not_ten(tmp_path, monkeypatch):
    p = tmp_path / "big.db"
    c = sqlite3.connect(str(p))
    c.execute("CREATE TABLE t (x)")
    c.executemany("INSERT INTO t VALUES (?)", [("y" * 200,)] * 3000)
    c.commit()
    c.close()
    seen = {}
    real_timer = backup.threading.Timer

    def timer(s, fn):
        seen["budget"] = s
        return real_timer(s, fn)
    monkeypatch.setattr(backup.threading, "Timer", timer)
    monkeypatch.setattr(backup, "QUICK_CHECK_FULL_BYTES", 10_000)
    assert backup.startup_check(str(p)) is None
    assert seen["budget"] == backup.BIG_CHECK_BUDGET_S
    monkeypatch.setattr(backup, "QUICK_CHECK_FULL_BYTES", 10 ** 12)
    assert backup.startup_check(str(p)) is None
    assert seen["budget"] == backup.QUICK_CHECK_BUDGET_S, "a small database still gets the full check"
