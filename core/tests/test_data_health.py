"""Data health (services/data_health.py): per-house freshness, cadence, disagreements, odd prices, import failures,
addon age, and what each does to recommendations. The pipeline report stays whole under "pipeline".
Data: SYNTHETIC (houses, scans and prices are invented)."""
from __future__ import annotations

from goldintel.db.repository import SQLiteRepository
from goldintel.services import data_health as dh

H = 3_600_000
DAY = 86_400_000
NOW = 20_800 * DAY + 12 * H
FRESH, OLD = "forever.us.house-1", "forever.us.house-2"


def _repo():
    repo = SQLiteRepository()
    for m in (FRESH, OLD):
        repo.conn.execute("INSERT OR IGNORE INTO market (market_id, region, house_type, provisional) "
                          "VALUES (?, 'us', 'faction', 0)", (m,))
    return repo


def _scan(repo, m, at, n=[0]):
    n[0] += 1
    repo.conn.execute("INSERT INTO ingest_batch (source, content_sha256, market_id, observed_at, ingested_at, complete, "
                      "scope, status) VALUES ('blizzard_api', ?, ?, ?, ?, 1, 'all', 'ok')", (f"sha{n[0]}", m, at, at))


def _day(repo, m, key, day, mv):
    repo.conn.execute("INSERT INTO price_daily (market_id, item_key, day, market_value, units_listed, listings, "
                      "snapshots, outliers_removed, sources, confidence, computed_at) VALUES (?,?,?,?,10,5,24,0,"
                      "'blizzard_api',0.9,0)", (m, key, day, mv))


def _build():
    repo = _repo()
    for h in range(0, 7 * 24, 1):                    # hourly for a week, except a 15 h hole
        if not 50 <= h < 65:
            _scan(repo, FRESH, NOW - 7 * DAY + h * H + 60_000)
    _scan(repo, OLD, NOW - 14 * H)                    # one scan, 14 h old
    today = NOW // DAY
    for d in range(today - 10, today):
        _day(repo, FRESH, "100", d, 1000 + (d % 2))     # steady
        _day(repo, FRESH, "200", d, 500)
    _day(repo, FRESH, "100", today, 1001)
    _day(repo, FRESH, "200", today, 2000)               # a 4x jump on the newest day
    repo.add_quality_issue("source_disagreement", "blizzard_api=500; addon=800", FRESH, "300", today - 1)
    repo.set_setting("autowatch", {"path": "/x/GoldIntel.lua", "state": "imported", "checked_at": NOW - 2 * H,
                                   "imported_at": NOW - 30 * H})
    return repo


def test_per_house_freshness_cadence_and_effects():
    d = dh.data_health(_build(), NOW)
    by = {h["market_id"]: h for h in d["houses"]}
    old = by[OLD]
    assert old["freshness"]["state"] == "stale" and d["stale_houses"] == [OLD]
    stale = next(e for e in old["effects"] if e["code"] == "stale")
    assert stale["affects_recommendations"] and f"house {OLD} stale 14 h: its rows read Stale" in stale["how"]
    f = by[FRESH]
    assert f["freshness"]["state"] == "live" and f["newest_scan"]["source"] == "blizzard_api"
    c = f["cadence_7d"]
    assert c["hours_missing"] == 15 and c["missing_ranges"][0]["hours"] == 15 and c["hours_in_window"] == 168
    assert c["gaps_over_demand_limit"] == 1 and c["largest_gap_ms"] > 12 * H
    assert any(e["code"] == "demand_gaps" and e["affects_recommendations"] for e in f["effects"])
    assert d["status"] == "failing"                       # a stale house


def test_disagreement_and_price_jumps_are_reported_with_their_effect():
    d = dh.data_health(_build(), NOW)
    f = next(h for h in d["houses"] if h["market_id"] == FRESH)
    assert f["source_disagreement"]["count"] == 1 and f["source_disagreement"]["recent"][0]["item_key"] == "300"
    dis = next(e for e in f["effects"] if e["code"] == "source_disagreement")
    assert dis["affects_recommendations"] is False and "recorded only" in dis["how"]
    assert f["price_jumps"]["count"] == 1 and f["price_jumps"]["items"][0]["item_key"] == "200"
    assert f["price_jumps"]["items"][0]["kind"] == "price_spike"


def test_addon_age_without_the_path_and_the_pipeline_report_kept_whole():
    from goldintel.sources.pipeline_health import health
    repo = _build()
    d = dh.data_health(repo, NOW)
    a = d["addon"]
    assert a["last_import_age_ms"] == 30 * H and a["path_known"] is True and "path" not in a
    assert a["affects_recommendations"] is True and "30 h ago" in a["how"]
    assert d["pipeline"] == health(repo, NOW)


def test_import_failures_are_classified():
    repo = _build()
    repo.set_setting("hub.failures", [
        {"path": "snap/1.json.gz", "kind": "snapshot", "cls": "checksum", "state": "open", "count": 2},
        {"path": "snap/2.json.gz", "kind": "snapshot", "cls": "http", "state": "open", "count": 1}])
    repo.set_setting("hub.enabled", True)
    pipe = dh._import_failures({"status": "degraded", "integrity": {"open": [{"cls": "checksum"}],
                                                                    "open_transport": [{"cls": "http"}],
                                                                    "recovered": 0, "expired": 0},
                                "import": {"state": "partial", "failed": [{"cls": "checksum"}]}})
    assert pipe["by_class"] == {"checksum": 2, "http": 1} and pipe["affects_recommendations"] is True
    assert "hours missing" in pipe["how"]
    off = dh._import_failures({"status": "off"})
    assert off["state"] == "off" and off["affects_recommendations"] is False


def test_unknown_is_never_healthy():
    repo = _repo()
    d = dh.data_health(repo, NOW)
    assert d["houses"] == [] and d["status"] == "unknown" and "houses" in d["unknown"]


def test_checks_without_daily_prices_are_unknown_not_none():
    """0.25.0 review M2: fresh scans but no daily rollup yet: jumps and breaks can't be checked, so their counts are
    unknown (None) and the house is not healthy; a rollup days old makes them unknown too."""
    repo = _repo()
    for h in range(0, 24, 2):
        _scan(repo, FRESH, NOW - h * H)
    d = dh.data_health(repo, NOW)
    house = next(x for x in d["houses"] if x["market_id"] == FRESH)
    assert house["price_jumps"]["count"] is None and house["structural_breaks"]["count"] is None
    assert house["status"] != "healthy" and "can't be checked" in house["checks_note"]
    _day(repo, FRESH, "2589", NOW // DAY - 4, 100)
    house = next(x for x in dh.data_health(repo, NOW)["houses"] if x["market_id"] == FRESH)
    assert house["checks_day_lag"] == 4 and house["status"] != "healthy"
