"""auctionhouse.fyi history backfill: pacing, merge rules, rate limits, and its effect on tools."""
import json

from goldintel.db.repository import SQLiteRepository
from goldintel.flipping.engine import STRATEGIES, evaluate_flip
from goldintel.fees import FeeModel
from goldintel.ingest.service import IngestService
from goldintel.market.analysis import analyse_item
from goldintel.market.history import HistoryService, epoch_day
from goldintel.markets import canonical_market, provisional_blizzard_house
from goldintel.sources.backfill import ahfyi_market, candidates, run_backfill
from goldintel.sources.http import HttpClient, Response

NOW = 1_795_000_000_000
TODAY = epoch_day(NOW)
MKT = "forever.us.pvp.horde"


def J(o, status=200, headers=None):
    return Response(status, json.dumps(o).encode(), headers or {})


def seed(db, items=(2589, 2592)):
    repo = SQLiteRepository(db)
    repo.upsert_market(canonical_market("us", "pvp", "horde"))
    auctions = [{"id": i * 100 + j, "item": {"id": it}, "quantity": 20, "unit_price": 1000 + j, "time_left": "LONG"}
                for i, it in enumerate(items) for j in range(5)]
    IngestService(repo, clock=lambda: NOW).import_bytes("blizzard_api", json.dumps({"auctions": auctions}).encode(),
                                                        market_id=MKT, observed_at=NOW - 3_600_000)
    for it in items:
        HistoryService(repo).rollup_day(MKT, str(it), TODAY)
    repo.close()


def history_doc(item):
    # six prior days at ~1000c (their 'last'), plus today which we already have ourselves
    return {"market": "forever.pvp.horde.us", "item": item, "row": [990, 400, NOW - 600_000],
            "days": [[TODAY - d, 900, 1000 + d, 300] for d in range(0, 7)]}


def test_market_mapping():
    assert ahfyi_market(canonical_market("us", "pvp", "horde")) == "forever.pvp.horde.us"
    assert ahfyi_market(canonical_market("us", "pvp", "neutral")) is None
    assert ahfyi_market(provisional_blizzard_house("us", 110, "Horde Auction House")) is None


def test_backfill_paces_merges_and_respects_own_data(tmp_path):
    db = str(tmp_path / "b.db")
    seed(db)
    calls, sleeps = [], []

    def transport(method, url, headers, body, timeout):
        calls.append(url)
        item = int(url.rstrip("/").split("/")[-1])
        return J(history_doc(item))

    st = run_backfill(db, http=HttpClient(transport, sleep=lambda s: None), sleep=sleeps.append, clock=lambda: NOW)
    assert st["state"] == "idle" and st["done"] == 2 and st["days"] == 14
    assert all(abs(s - 1.25) < 1e-9 for s in sleeps)            # paced under 60/minute
    repo = SQLiteRepository(db)
    s = HistoryService(repo).summary(MKT, "2589", TODAY)
    assert s["history_sources"] == {"own": 1, "auctionhouse.fyi": 6}   # our own today wins
    assert s["days_of_history"] == 7
    # second run within 6h fetches nothing
    calls.clear()
    assert run_backfill(db, http=HttpClient(transport, sleep=lambda s: None), sleep=lambda s: None,
                        clock=lambda: NOW + 60_000)["total"] == 0 and not calls
    assert candidates(repo, MKT, NOW + 7 * 3_600_000, 10)               # due again after 6h


def test_backfill_honours_rate_limit_and_keeps_going(tmp_path):
    db = str(tmp_path / "r.db")
    seed(db)
    seq = iter([J({}, 429, {"retry-after": "30"}), J(history_doc(2592)), J(history_doc(2589))])
    sleeps = []
    st = run_backfill(db, http=HttpClient(lambda *a: next(seq), sleep=lambda s: None, retries=0),
                      sleep=sleeps.append, clock=lambda: NOW)
    assert 30 in sleeps and st["done"] == 2


def test_history_unlocks_aggressive_flips_and_flags_source(tmp_path):
    db = str(tmp_path / "f.db")
    seed(db, items=(2589,))
    repo = SQLiteRepository(db)
    for d in range(1, 8):                                     # stable market around 1000c
        repo.conn.execute("INSERT INTO external_daily VALUES ('ahfyi',?,?,?,?,?,?,?)",
                          (MKT, "2589", TODAY - d, 950, 1000, 300, NOW))
    repo.commit()
    cheap = [{"id": 900 + j, "item": {"id": 2589}, "quantity": 20, "unit_price": 600, "time_left": "LONG"} for j in range(3)]
    norm = [{"id": 950 + j, "item": {"id": 2589}, "quantity": 20, "unit_price": 1000, "time_left": "LONG"} for j in range(5)]
    IngestService(repo, clock=lambda: NOW).import_bytes("blizzard_api", json.dumps({"auctions": cheap + norm}).encode(),
                                                        market_id=MKT, observed_at=NOW - 1_800_000)
    a = analyse_item(repo, HistoryService(repo), MKT, "2589", NOW)
    assert a.days_of_history == 8 and any(f.code == "third_party_history" for f in a.flags)
    opp, why = evaluate_flip(repo, a, STRATEGIES["aggressive"], house_type="faction", fee_model=FeeModel())
    assert opp is not None, why
    assert "auctionhouse.fyi" in opp.explanation[1] and opp.units_available == 60


def test_flips_explain_rejections(tmp_path):
    from goldintel.services import Services
    db = str(tmp_path / "x.db")
    seed(db)
    f = Services(SQLiteRepository(db), clock=lambda: NOW).flips(MKT, "aggressive")
    assert f["evaluated"] == 2 and f["rejection_reasons"]
    assert f["rejection_reasons"][0]["reason"].startswith("needs 7+ days of history")


def test_failing_downloads_never_hold_the_database(tmp_path):
    """auctionhouse.fyi errors used to leave a write transaction open through the pause and the next
    download: your addon import then failed with 'database is locked'."""
    import sqlite3
    db = str(tmp_path / "b.db")
    seed(db)
    probes = []

    def pause(_s):
        other = sqlite3.connect(db, timeout=0.2)            # another job writing during the pause
        other.execute("INSERT OR REPLACE INTO user_setting (key, value) VALUES ('probe', '1')")
        other.commit()
        other.close()
        probes.append(1)

    def transport(method, url, headers, body, timeout):
        return Response(500, b"down")

    st = run_backfill(db, http=HttpClient(transport, sleep=lambda s: None, retries=0), sleep=pause, clock=lambda: NOW)
    assert st["errors"] == 2 and len(probes) == 2


def test_candidates_come_from_the_daily_rollups_busiest_first(tmp_path):
    """GB-154: one pass over price_daily (no raw listing is read), the same items busiest first, variants,
    auctionhouse.fyi-only days and recently fetched items left out."""
    db = str(tmp_path / "c.db")
    seed(db, items=(2589, 2592, 2594))
    repo = SQLiteRepository(db)
    repo.conn.execute("UPDATE price_daily SET units_listed=units_listed*3 WHERE item_key='2592'")
    repo.conn.execute("INSERT INTO price_daily (market_id, item_key, day, market_value, units_listed, listings, snapshots, "
                      "outliers_removed, sources, confidence, computed_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                      (MKT, "2600|bonus", TODAY, 100, 999, 1, 1, 0, "blizzard_api", 1, NOW))
    repo.conn.execute("INSERT INTO price_daily (market_id, item_key, day, market_value, units_listed, listings, snapshots, "
                      "outliers_removed, sources, confidence, computed_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                      (MKT, "2601", TODAY, 100, 999, 1, 1, 0, "ahfyi", 1, NOW))
    repo.conn.execute("INSERT INTO external_fetch VALUES ('ahfyi', ?, '2594', ?, 'ok')", (MKT, NOW - 60_000))
    repo.commit()
    seen = []
    repo.conn.set_trace_callback(seen.append)
    assert candidates(repo, MKT, NOW, 10) == [2592, 2589]
    assert not any("auction_observation" in q for q in seen)
    assert candidates(repo, MKT, NOW + 7 * 3_600_000, 10) == [2592, 2589, 2594]       # fetched > 6 h ago: due
    assert candidates(repo, MKT, NOW, 1) == [2592]
