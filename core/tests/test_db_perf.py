"""D4 (float volatility), C1 (reference data cache) and C2 (analysis cache split): faster, same answers."""
from __future__ import annotations

import dataclasses
import math
import random
import statistics
import subprocess
import sys
from pathlib import Path

import pytest

from goldintel.db import refcache
from goldintel.db.repository import SQLiteRepository, now_ms
from goldintel.market import analysis
from goldintel.market.history import HistoryService
from goldintel.market.stats import log_returns, pstdev, volatility
from goldintel.markets import Market
from goldintel.models import ObservationIn

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))
from make_sample_db import build  # noqa: E402

HORDE = "forever.us.pvp.horde"
DAY, HOUR = 86_400_000, 3_600_000


# ── D4 ──────────────────────────────────────────────────────────────────────────
def _series(rnd: random.Random) -> list[float]:
    """Daily market values shaped like the real ones: a level from 1c to 50,000g, a random walk of a few percent a
    day, the odd spike or crash, flat stretches (whole-copper prices that don't move), 3 to 60 days."""
    level = 10 ** rnd.uniform(0, 8.7)
    n = rnd.randint(3, 60)
    vals = []
    for _ in range(n):
        r = rnd.gauss(0, rnd.choice((0.0, 0.01, 0.05, 0.2)))
        if rnd.random() < 0.03:
            r += rnd.choice((-1.5, 1.5))
        level = max(1.0, level * math.exp(r))
        vals.append(float(round(level)))
    return vals


def test_pstdev_matches_statistics_on_real_shaped_series():
    rnd = random.Random(7)
    worst, n = 0.0, 0
    for _ in range(20_000):
        r = log_returns(_series(rnd))
        if len(r) < 2:
            continue
        a, b = statistics.pstdev(r), pstdev(r)
        worst = max(worst, abs(a - b) / a if a else abs(b))
        n += 1
    assert n > 15_000 and worst <= 1e-9, worst


def test_pstdev_edges():
    assert pstdev([5.0]) == 0.0 and pstdev([2.0, 2.0, 2.0]) == 0.0
    assert pstdev([1e9, 1e9 + 1, 1e9 + 2]) == pytest.approx(statistics.pstdev([1e9, 1e9 + 1, 1e9 + 2]), rel=1e-12)
    with pytest.raises(ValueError):
        pstdev([])
    assert volatility([100, 110]) is None and volatility([100, 110, 99]) == pytest.approx(
        statistics.pstdev(log_returns([100, 110, 99])), rel=1e-12)


# ── C1 ──────────────────────────────────────────────────────────────────────────
@pytest.fixture
def db(tmp_path):
    refcache.invalidate()
    p = str(tmp_path / "gi.db")
    r = SQLiteRepository(p)
    r.upsert_market(Market(HORDE, "us", "pvp", "horde", "faction", False))
    r.upsert_item(2589, source="addon", updated_at=1, name="Linen Cloth", quality=1)
    r.commit()
    r.close()
    yield p
    refcache.invalidate()


def _count(repo, needle: str):
    seen = []
    prev = getattr(repo, "_trace_cb", None)

    def cb(s):
        seen.append(s)
        if prev:
            prev(s)
    repo.conn.set_trace_callback(cb)
    return lambda: sum(1 for s in seen if needle in s)


def test_market_rows_are_read_once(db):
    repo = SQLiteRepository(db)
    n = _count(repo, "FROM market WHERE")
    for _ in range(50):
        assert repo.get_market(HORDE).faction == "horde"
    assert repo.get_market("nope") is None and repo.get_market("nope") is None
    assert n() == 2                                          # one read per market (a missing one too)
    repo.close()


def test_a_write_by_another_connection_is_seen_at_once(db):
    a, b = SQLiteRepository(db), SQLiteRepository(db)
    assert a.get_market(HORDE).note is None and b.get_market(HORDE).note is None
    b.upsert_market(Market(HORDE, "us", "pvp", "horde", "faction", False, "changed"))     # commits
    assert a.get_market(HORDE).note == "changed"
    assert b.get_market(HORDE).note == "changed"
    a.close()
    b.close()


def test_a_write_by_another_process_is_seen_at_once(db):
    a = SQLiteRepository(db)
    assert a.get_market(HORDE).note is None and a.items([2589])[2589]["name"] == "Linen Cloth"
    subprocess.run([sys.executable, "-c", (
        "import sqlite3,sys; c=sqlite3.connect(sys.argv[1]); "
        "c.execute(\"UPDATE market SET note='other process' WHERE market_id=?\", (sys.argv[2],)); "
        "c.execute(\"UPDATE item SET name='Wool Cloth' WHERE item_id=2589\"); c.commit()"), db, HORDE], check=True)
    assert a.get_market(HORDE).note == "other process"
    assert a.items([2589])[2589]["name"] == "Wool Cloth"
    a.close()


def test_uncommitted_writes_are_never_shared(db):
    a, b = SQLiteRepository(db), SQLiteRepository(db)
    a.conn.execute("UPDATE market SET note='draft' WHERE market_id=?", (HORDE,))     # open, not committed
    assert a.get_market(HORDE).note == "draft"               # its own connection sees its write...
    assert b.get_market(HORDE).note is None                  # ...nobody else is served it
    a.conn.rollback()
    assert a.get_market(HORDE).note is None
    a.close()
    b.close()


def test_a_value_read_before_a_change_is_never_served_after_it(db):
    a, b = SQLiteRepository(db), SQLiteRepository(db)
    gen = refcache.generation(b)
    old = b.get_market(HORDE)
    refcache.invalidate()                                    # (the cache was emptied: nothing hides the race)
    gen = refcache.generation(b)
    a.upsert_market(Market(HORDE, "us", "pvp", "horde", "faction", False, "new"))   # commits after b's check
    refcache.put(gen, "market", HORDE, old)                  # b stores what it read before the commit
    for r in (a, b, SQLiteRepository(db)):
        assert r.get_market(HORDE).note == "new"             # every reader checks first: the old value is gone
    a.close()
    b.close()


def test_items_recipes_and_vendor_prices_are_cached_and_copied(db):
    repo = SQLiteRepository(db)
    n = _count(repo, "FROM item WHERE item_id IN")
    first = repo.items([2589, 4306])
    first[2589]["name"] = "mutated"                          # a caller's change stays its own
    again = repo.items([4306, 2589])
    assert again[2589]["name"] == "Linen Cloth" and 4306 not in again
    assert n() == 1
    recipes = repo.recipes()
    recipes.append("x")
    assert "x" not in repo.recipes()
    prices = repo.vendor_buy_prices()
    prices[1] = (1, "x", 1)
    assert 1 not in repo.vendor_buy_prices()
    repo.upsert_item(4306, source="addon", updated_at=2, name="Silk Cloth")
    repo.commit()
    assert repo.items([4306])[4306]["name"] == "Silk Cloth"   # its own write: the cache was emptied
    repo.close()


def test_the_item_memo_of_a_prefetch_still_works(db):
    repo = SQLiteRepository(db)
    repo.__dict__["_items_memo"] = {}
    assert repo.items([2589])[2589]["name"] == "Linen Cloth"
    assert repo.__dict__["_items_memo"][2589]["name"] == "Linen Cloth"
    repo.close()


# ── C2 ──────────────────────────────────────────────────────────────────────────
@pytest.fixture(scope="module")
def sample(tmp_path_factory):
    return build(str(tmp_path_factory.mktemp("c2") / "sample.db"))


def _same(repo, h, keys, now):
    for k in keys:
        a = dataclasses.asdict(analysis.analyse_item(repo, h, HORDE, k, now))
        b = dataclasses.asdict(analysis._analyse_item(repo, h, HORDE, k, now))
        assert a == b, (k, now, {x: (a[x], b[x]) for x in a if a[x] != b[x]})


def test_cached_analyses_equal_fresh_ones_as_the_clock_moves(sample, tmp_path):
    import shutil
    db = str(tmp_path / "s.db")
    shutil.copy(sample, db)
    analysis.invalidate()
    repo = SQLiteRepository(db)
    h = HistoryService(repo)
    keys = [r["item_key"] for r in repo.query("SELECT DISTINCT item_key FROM auction_observation WHERE market_id=?",
                                              (HORDE,))] + ["424242"]          # one never seen
    newest = repo.one("SELECT MAX(observed_at) t FROM auction_observation")["t"]
    for now in (newest + 60_000, newest + 3 * HOUR, newest + 13 * HOUR, newest + 3 * DAY, newest - 2 * DAY,
                newest - 5 * HOUR, newest + 60_000):                # each in a minute of its own (see below)
        _same(repo, h, keys, now)
    # a newer complete scan without the first item: it is "possibly sold out" at once, cache or not
    gone = keys[0]
    later = newest + 2 * HOUR
    repo.write_batch(source="addon", content_sha256="later", market_id=HORDE, observed_at=later, complete=True,
                     rejections=[], observations=[ObservationIn(item_id=int(k), quantity=1, unit_buyout=999,
                                                                auction_ref=f"l{k}") for k in keys[1:4] if k.isdigit()])
    analysis._TOKENS.clear()             # (the token and the house's batches are re-read at most once a second)
    analysis._HOUSES.clear()
    for now in (later + 1, later + 10 * HOUR):
        _same(repo, h, keys, now)
    a = analysis.analyse_item(repo, h, HORDE, gone, later + 1)
    assert any("absent from a newer complete scan" in n for f in a.flags for n in [f.detail]) or a.live is False
    repo.close()


def test_within_a_minute_the_first_answer_is_shared(sample):
    """As the old cache's minute key did: a page asking for an item many times in one minute gets one analysis."""
    analysis.invalidate()
    repo = SQLiteRepository(sample)
    h = HistoryService(repo)
    k = repo.one("SELECT item_key FROM auction_observation LIMIT 1")["item_key"]
    t = (now_ms() // 60_000) * 60_000
    a = analysis.analyse_item(repo, h, HORDE, k, t + 1_000)
    assert analysis.analyse_item(repo, h, HORDE, k, t + 59_000) is a
    assert analysis.analyse_item(repo, h, HORDE, k, t + 60_000) is not a      # a new minute: worked out again
    repo.close()


def test_an_auctionhouse_fyi_top_up_is_seen_although_the_token_ignores_it(sample, tmp_path):
    """data_token leaves auctionhouse.fyi batches out (GB-111); the clock-dependent part still sees them."""
    import shutil
    db = str(tmp_path / "s.db")
    shutil.copy(sample, db)
    analysis.invalidate()
    repo = SQLiteRepository(db)
    h = HistoryService(repo)
    k = repo.one("SELECT item_key FROM auction_observation WHERE market_id=? LIMIT 1", (HORDE,))["item_key"]
    newest = repo.one("SELECT MAX(observed_at) t FROM auction_observation")["t"]
    before = analysis.analyse_item(repo, h, HORDE, k, newest + HOUR)
    tok = analysis.data_token(repo)
    repo.write_batch(source="ahfyi", content_sha256="fyi", market_id=HORDE, observed_at=newest + 30 * 60_000,
                     complete=False, scope="item-list", rejections=[],
                     observations=[ObservationIn(item_id=int(k.split("|")[0]), quantity=3, unit_buyout=12345,
                                                 auction_ref="fyi1")])
    analysis._TOKENS.clear()
    analysis._HOUSES.clear()
    assert analysis.data_token(repo) == tok
    after = analysis.analyse_item(repo, h, HORDE, k, newest + HOUR)
    assert after.observed_at == newest + 30 * 60_000 != before.observed_at
    assert dataclasses.asdict(after) == dataclasses.asdict(analysis._analyse_item(repo, h, HORDE, k, newest + HOUR))
    repo.close()


def test_eviction_is_least_recently_used(sample, monkeypatch):
    analysis.invalidate()
    monkeypatch.setattr(analysis, "_CACHE_MAX", 3)
    repo = SQLiteRepository(sample)
    h = HistoryService(repo)
    keys = [r["item_key"] for r in repo.query("SELECT DISTINCT item_key FROM auction_observation LIMIT 4")]
    now = now_ms()
    for k in keys[:3]:
        analysis.analyse_item(repo, h, HORDE, k, now)
    analysis.analyse_item(repo, h, HORDE, keys[0], now + 1)      # used again: the newest
    analysis.analyse_item(repo, h, HORDE, keys[3], now)          # one too many: the least recently used goes
    cached = [key[2] for key in analysis._CACHE]
    assert cached == [keys[2], keys[0], keys[3]]
    repo.close()
    analysis.invalidate()


def test_a_prune_is_seen_although_no_batch_arrives(tmp_path):
    """Retention deletes raw rows without a new batch: the cached "newest observation" must not outlive them."""
    from goldintel import maintenance
    analysis.invalidate()
    now = now_ms()
    repo = SQLiteRepository(str(tmp_path / "gi.db"))
    repo.upsert_market(Market(HORDE, "us", "pvp", "horde", "faction", False))
    for i, age in enumerate((20, 15)):                       # only old scans: all past the 10-day window
        repo.write_batch(source="blizzard_api", content_sha256=f"b{i}", market_id=HORDE, observed_at=now - age * DAY,
                         complete=True, scope="all", rejections=[],
                         observations=[ObservationIn(item_id=2589, quantity=5, unit_buyout=100 + i, auction_ref=f"r{i}")])
    repo.write_batch(source="blizzard_api", content_sha256="today", market_id=HORDE, observed_at=now - HOUR,
                     complete=True, scope="items", rejections=[],     # another item today: retention counts from now
                     observations=[ObservationIn(item_id=4306, quantity=1, unit_buyout=7, auction_ref="t")])
    h = HistoryService(repo)
    before = analysis.analyse_item(repo, h, HORDE, "2589", now)
    assert before.observed_at == now - 15 * DAY
    maintenance.prune(repo, now, force=True)
    assert repo.one("SELECT COUNT(*) n FROM auction_observation WHERE item_id=2589")["n"] == 0
    analysis._HOUSES.clear()                                 # (re-read at most once a second)
    after = analysis.analyse_item(repo, h, HORDE, "2589", now + 1)
    assert after.observed_at is None
    assert dataclasses.asdict(after) == dataclasses.asdict(analysis._analyse_item(repo, h, HORDE, "2589", now + 1))
    repo.close()
