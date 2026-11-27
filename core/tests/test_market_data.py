"""M1 tests: ingestion, dedup, validation, outliers, freshness, rollups, reconciliation.
All prices here are SYNTHETIC test values, not game data."""
import json

import pytest

from goldintel.db.repository import SQLiteRepository
from goldintel.ingest.parsers import ParseError, decode_ahfyi_item_key, parse_blizzard_house
from goldintel.ingest.service import IngestService
from goldintel.markets import canonical_market, parse_ahfyi_market, provisional_blizzard_house
from goldintel.market.history import DAY_MS, HistoryService, epoch_day
from goldintel.market.stats import Listing, snapshot_stats, split_outliers, trend, volatility, weighted_median
from goldintel.models import ObservationIn
from goldintel.money import format_copper, parse_money

HOUR = 3_600_000
T0 = 1_795_000_000_000            # fixed synthetic epoch ms (2026-11)
MKT = "forever.us.normal.alliance"


@pytest.fixture
def repo():
    r = SQLiteRepository(":memory:")
    r.upsert_market(canonical_market("us", "normal", "alliance"))
    yield r
    r.close()


@pytest.fixture
def svc(repo):
    return IngestService(repo, clock=lambda: T0 + 30 * DAY_MS)


def bz(auctions):
    return json.dumps({"auctions": auctions}).encode()


# ── money / markets ────────────────────────────────────────────────────────
def test_money_roundtrip():
    assert parse_money("1g 2s 3c") == 10203
    assert parse_money("25s") == 2500
    assert format_copper(10203) == "1g 2s 3c"
    assert format_copper(None) == "n/a"
    with pytest.raises(ValueError):
        parse_money("lots")


def test_market_ids():
    assert parse_ahfyi_market("forever.pvp.horde.us").market_id == "forever.us.pvp.horde"
    m = provisional_blizzard_house("eu", 123, "Blackwater Auction House")
    assert m.provisional and m.house_type == "neutral" and m.ruleset is None
    assert provisional_blizzard_house("us", 110, None).house_type == "unknown"


# ── parsing ────────────────────────────────────────────────────────────────
def test_blizzard_parser_items_and_commodities():
    p = parse_blizzard_house(bz([
        {"id": 1, "item": {"id": 2589}, "quantity": 20, "unit_price": 150, "time_left": "LONG"},
        {"id": 2, "item": {"id": 2589}, "quantity": 5, "buyout": 1000, "time_left": "SHORT"},
        {"id": 3, "item": {"id": 15000, "bonus_lists": [2, 1]}, "quantity": 1, "bid": 500, "time_left": "VERY_LONG"},
        {"id": 4, "quantity": 1},                       # malformed: no item
    ]))
    assert [o.unit_buyout for o in p.observations] == [150, 200, None]
    assert p.observations[2].variant == "bz:1.2;" and p.observations[2].item_key.startswith("15000|")
    assert len(p.rejections) == 1


def test_blizzard_empty_house_is_valid():
    assert parse_blizzard_house(b"{}").observations == []


def test_parser_rejects_garbage():
    with pytest.raises(ParseError):
        parse_blizzard_house(b"not json")


def test_ahfyi_item_key_never_flattens_variants():
    assert decode_ahfyi_item_key(2589) == (2589, None)
    assert decode_ahfyi_item_key(2589 + 2**31 * 7) == (2589, "fyi:7")


# ── ingestion service ──────────────────────────────────────────────────────
def test_import_is_idempotent(svc):
    raw = bz([{"id": 1, "item": {"id": 2589}, "quantity": 20, "unit_price": 150, "time_left": "LONG"}])
    r1 = svc.import_bytes("blizzard_api", raw, market_id=MKT, observed_at=T0)
    r2 = svc.import_bytes("blizzard_api", raw, market_id=MKT, observed_at=T0)
    assert r1.accepted == 1 and not r1.duplicate_batch
    assert r2.duplicate_batch and r2.batch_id == r1.batch_id


def test_row_level_dedup_across_batches(svc, repo):
    a = {"id": 9, "item": {"id": 2589}, "quantity": 20, "unit_price": 150, "time_left": "LONG"}
    svc.import_bytes("blizzard_api", bz([a]), market_id=MKT, observed_at=T0, note="first")
    r = svc.import_bytes("blizzard_api", bz([a, a]), market_id=MKT, observed_at=T0, note="dup rows")
    assert r.accepted == 0 and r.duplicate_rows == 2


def test_validation_rejects_bad_rows_but_keeps_good(svc):
    raw = json.dumps({"observations": [
        {"item_id": 2589, "quantity": 10, "unit_buyout": 120},
        {"item_id": 2589, "quantity": 0, "unit_buyout": 120},
        {"item_id": 2589, "quantity": 1, "unit_buyout": -5},
        {"item_id": 2589, "quantity": 1, "unit_buyout": 10**13},
    ]}).encode()
    r = svc.import_bytes("json", raw, market_id=MKT, observed_at=T0)
    assert r.accepted == 1 and r.rejected == 3
    assert {x.reason.split()[0] for x in r.rejections} >= {"quantity", "unit_buyout"}


def test_requires_timestamp_and_known_market(svc):
    raw = json.dumps({"observations": [{"item_id": 1, "quantity": 1, "unit_buyout": 1}]}).encode()
    with pytest.raises(ValueError, match="observed_at"):
        svc.import_bytes("json", raw, market_id=MKT)
    with pytest.raises(ValueError, match="unknown market"):
        svc.import_bytes("json", raw, market_id="forever.us.rp.horde", observed_at=T0)
    with pytest.raises(ValueError, match="future"):
        svc.import_bytes("json", raw, market_id=MKT, observed_at=T0 + 365 * DAY_MS)


def test_csv_import_with_money_strings(svc):
    raw = b"item_id,quantity,unit_buyout,time_left\n2589,20,1s 50c,long\n2592,5,2s,SHORT\nabc,1,1,SHORT\n"
    r = svc.import_bytes("csv", raw, market_id=MKT, observed_at=T0)
    assert r.accepted == 2 and r.rejected == 1


def test_ahfyi_book_import(svc):
    book = {"market": "forever.normal.alliance.us", "at": T0, "complete": True, "auctions": 3,
            "entries": [[2589, 150, 20, 3, 2], [2589, 150, 20, 3, 1], [2589 + 2**31, 999, 1, 4, 1]]}
    r = svc.import_bytes("ahfyi", json.dumps(book).encode(), market_id=MKT)
    assert r.accepted == 2   # identical tuples merged


def test_manual_import(svc, repo):
    r = svc.import_manual([ObservationIn(2589, 10, 140, "manual-1")], market_id=MKT, observed_at=T0)
    assert r.accepted == 1
    assert repo.observations(MKT, "2589", T0, T0 + 1)[0]["confidence"] == pytest.approx(0.4)


# ── statistics ─────────────────────────────────────────────────────────────
def test_weighted_median():
    assert weighted_median([1, 2, 100], [1, 1, 10]) == 100
    assert weighted_median([1, 2, 3], [1, 1, 1]) == 2


def test_single_low_listing_cannot_set_market_value():
    listings = [Listing(1, 1)] + [Listing(1000 + i, 20) for i in range(10)]
    st = snapshot_stats(listings)
    assert st.outliers_low == 1
    assert st.market_value >= 1000
    assert st.min_unit == 1               # still reported as observed minimum


def test_zero_mad_market_flags_extremes():
    rep = split_outliers([Listing(100, 50)] * 5 + [Listing(5, 1), Listing(5000, 1)])
    assert len(rep.low) == 1 and len(rep.high) == 1


def test_thin_market_flagged():
    st = snapshot_stats([Listing(500, 1)])
    assert st.thin and st.market_value == 500


def test_floor_weighted_market_value():
    # 100 units: 15 cheapest are 10@100 + 5@200 -> (1000+1000)/15 = 133
    st = snapshot_stats([Listing(100, 10), Listing(200, 40), Listing(300, 50)])
    assert st.market_value == 133


def test_trend_and_volatility():
    pts = [(d, 100 * (1.01 ** d)) for d in range(10)]
    t = trend(pts, 7)
    assert t.slope_per_day == pytest.approx(0.00995, rel=1e-3)
    assert volatility([100, 100, 100, 100]) == 0
    assert volatility([100, 120]) is None
    assert trend([(0, 1), (1, 2)], 7) is None


# ── history: freshness, rollups, reconciliation ────────────────────────────
def _house(price, qty=20, n=5, start_id=1):
    return bz([{"id": start_id + i, "item": {"id": 2589}, "quantity": qty, "unit_price": price + i, "time_left": "LONG"}
               for i in range(n)])


def test_live_price_freshness(svc, repo):
    svc.import_bytes("blizzard_api", _house(150), market_id=MKT, observed_at=T0, scope="commodities")
    h = HistoryService(repo)
    fresh = h.live_price(MKT, "2589", now=T0 + HOUR)
    assert fresh.is_live and fresh.value == 150
    # 5 h old but still the newest scan of the house: current, with a note and lower confidence
    newest = h.live_price(MKT, "2589", now=T0 + 5 * HOUR)
    assert newest.is_live and any("newest scan" in n for n in newest.notes)
    assert newest.confidence.score < fresh.confidence.score
    old = h.live_price(MKT, "2589", now=T0 + 13 * HOUR)
    assert old.stale and old.value is None and old.last_value == 150
    assert any("not shown as current" in n for n in old.notes)
    # a newer scan of the house exists (another scope): this one is just old
    svc.import_bytes("blizzard_api", bz([{"id": 7, "item": {"id": 15000}, "quantity": 1, "buyout": 10, "time_left": "LONG"}]),
                     market_id=MKT, observed_at=T0 + 4 * HOUR, scope="items")
    assert HistoryService(repo).live_price(MKT, "2589", now=T0 + 5 * HOUR).stale


def test_sold_out_detection_respects_scope(svc, repo):
    svc.import_bytes("blizzard_api", _house(150), market_id=MKT, observed_at=T0, scope="commodities")
    # newer ITEMS scan without linen cloth must not mark the commodity as sold out
    svc.import_bytes("blizzard_api", bz([{"id": 99, "item": {"id": 15000}, "quantity": 1, "buyout": 10, "time_left": "LONG"}]),
                     market_id=MKT, observed_at=T0 + HOUR // 2, scope="items")
    h = HistoryService(repo)
    assert h.live_price(MKT, "2589", now=T0 + HOUR).is_live
    # newer COMMODITIES scan without it does
    svc.import_bytes("blizzard_api", bz([{"id": 100, "item": {"id": 2592}, "quantity": 1, "unit_price": 10, "time_left": "LONG"}]),
                     market_id=MKT, observed_at=T0 + HOUR // 2, scope="commodities")
    pv = h.live_price(MKT, "2589", now=T0 + HOUR)
    assert pv.stale and "sold out" in " ".join(pv.notes)


def test_unknown_item_has_no_price(repo):
    pv = HistoryService(repo).live_price(MKT, "424242", now=T0)
    assert pv.value is None and pv.stale


def test_rollup_reproducible_and_flags_disagreement(svc, repo):
    day = epoch_day(T0)
    svc.import_bytes("blizzard_api", _house(150), market_id=MKT, observed_at=T0)
    svc.import_bytes("blizzard_api", _house(160, start_id=50), market_id=MKT, observed_at=T0 + HOUR)
    svc.import_bytes("ahfyi", json.dumps({"at": T0 + 2 * HOUR, "complete": True,
                                          "entries": [[2589, 300, 20, 3, 5]]}).encode(), market_id=MKT)
    h = HistoryService(repo)
    a = h.rollup_day(MKT, "2589", day)
    b = h.rollup_day(MKT, "2589", day)
    assert {k: v for k, v in a.items() if k != "computed_at"} == {k: v for k, v in b.items() if k != "computed_at"}
    assert a["snapshots"] == 3 and a["sources"] == "ahfyi,blizzard_api"
    assert repo.quality_issues("source_disagreement")


def test_summary_over_history(svc, repo):
    h = HistoryService(repo)
    for d in range(20):
        svc.import_bytes("blizzard_api", _house(100 + 5 * d, start_id=1000 * d), market_id=MKT, observed_at=T0 + d * DAY_MS)
        h.rollup_day(MKT, "2589", epoch_day(T0) + d)
    s = h.summary(MKT, "2589", epoch_day(T0) + 19)
    assert s["days_of_history"] == 20
    assert s["trend_7d"].pct_change > 0
    assert s["trend_60d"] is None          # not enough history: never extrapolated
    assert s["volatility_30d"] is not None
