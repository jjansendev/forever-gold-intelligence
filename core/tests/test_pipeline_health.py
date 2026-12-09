"""sources/pipeline_health.health: the report never calls incomplete data healthy, never shows an
unknown value as zero, and reads only what the last sync recorded (no network, no writes)."""
from __future__ import annotations

import json

import pytest

from goldintel.db.repository import SQLiteRepository
from goldintel.market import lifecycle
from goldintel.sources import hub
from goldintel.sources.http import HttpClient, Response
from goldintel.sources.pipeline_health import DAY_SNAPSHOTS, FULL_GAP_MS, health, lifecycle_sha256

from test_hub_faults import DAY, DAYMS, H, NOW, Feed, failures, sync

LAST_FULL_DAY = DAY          # NOW is noon of DAY + 1, so DAY is the newest day the repo has finished


@pytest.fixture
def repo(tmp_path):
    r = SQLiteRepository(str(tmp_path / "gi.db"))
    r.set_setting("hub.all_houses", True)
    yield r
    r.close()


def cycle(repo, feed: Feed, now: int = NOW) -> dict:
    """One sync as HubWorker does it, recording hub.last (without the rollups a real cycle adds)."""
    try:
        r = sync(repo, feed, now)
        repo.set_setting("hub.last", {**{k: v for k, v in r.items() if k != "batch_ids"}, "at": now, "state": "ok"})
    except Exception as e:  # noqa: BLE001 - what hub_sync_once records
        repo.set_setting("hub.last", {"state": "error", "error": str(e), "at": now})
    return health(repo, now)


def full_feed(**kw) -> Feed:
    return Feed(**kw).hourly().days(DAY - 6, LAST_FULL_DAY)


# ── the healthy case, and what it takes ─────────────────────────────────────
def test_everything_published_and_imported_is_healthy(repo):
    rep = cycle(repo, full_feed())
    assert rep["status"] == "healthy" and rep["reasons"] == [] and rep["unknown"] == []
    assert rep["manifest"] == {"validation": "valid", "reason": None, "checked_at": NOW, "format": 1, "format_minor": 1,
                               "supported_formats": [1], "generated_at": NOW - 20 * 60_000, "read_at": NOW,
                               "attribution_present": True, "keep_hours": 24.0, "history_days": 30}
    assert rep["freshness"] == {"manifest_age_ms": 20 * 60_000, "newest_snapshot_at": NOW - 30 * 60_000,
                                "newest_snapshot_age_ms": 30 * 60_000, "state": "fresh"}
    assert rep["coverage_24h"] == {"houses_imported": 2, "houses_listed": 2, "scopes_hourly": 4, "scopes_with_gaps": 0,
                                   "scopes_broken": 0, "scopes_without": 0, "largest_gap_ms": H}
    sc = rep["houses"][0]["scopes"]["items"]
    assert (sc["published"], sc["imported"], sc["not_imported"], sc["hours_with_snapshot"], sc["coverage"]) == (24, 24, 0, 24, "hourly")
    assert sc["last_fetch_ok_at"] == NOW - 20 * 60_000 and sc["last_fetch_ok_basis"] == "data repo health"
    assert (sc["fetch_status"], sc["consecutive_failures"], sc["last_error"]) == ("ok", 0, None)
    assert sc["batches_24h"] == 24 and sc["newest_batch_observed_at"] == NOW - 30 * 60_000
    assert rep["import"]["state"] == "imported" and rep["import"]["snapshots"]["new"] == 96
    assert rep["history"]["state"] == "complete" and rep["history"]["days_published"] == 7
    assert (rep["history"]["gaps"], rep["history"]["not_imported"], rep["history"]["partial"]) == ([], [], [])
    assert rep["integrity"]["open"] == [] and rep["recovery"]["state"] == "none_needed"
    assert rep["parity"]["demand_classifier"] == "match"
    assert rep["missing"] == {"houses": [], "scopes": []}
    json.dumps(rep)                                             # plain JSON for the API


def test_off_and_never_synced(repo):
    rep = health(repo, NOW)
    assert rep["status"] == "unknown" and "sync" in rep["unknown"] and "manifest.contents" in rep["unknown"]
    assert rep["freshness"]["manifest_age_ms"] is None and rep["manifest"]["validation"] == "unknown"
    repo.set_setting("hub.repo", "off")
    rep = health(repo, NOW)
    assert rep["status"] == "off" and rep["enabled"] is False


def test_format_1_0_manifest_is_not_called_healthy(repo):
    """Today's data branch has no health section: what it can't say is reported unknown, not fine."""
    rep = cycle(repo, full_feed(minor=0))
    assert rep["status"] == "unknown"
    assert {"fetch.consecutive_failures", "fetch.last_error", "parity.demand_classifier", "history.partial_day",
            "items.missing"} <= set(rep["unknown"])
    assert any("not everything could be checked" in r for r in rep["reasons"])
    sc = rep["houses"][0]["scopes"]["items"]
    # the last fetch that brought a new snapshot is known from the snapshot list; failures since are not
    assert sc["last_fetch_ok_at"] == NOW - 30 * 60_000 + 5 * 60_000
    assert sc["last_fetch_ok_basis"] == "newest snapshot's fetch time"
    assert (sc["fetch_status"], sc["consecutive_failures"], sc["last_error"]) == (None, None, None)
    assert rep["fetch"]["source"] == "derived from the snapshot list"
    assert rep["parity"] == {"demand_classifier": "unknown", "app_sha256": lifecycle_sha256(), "repo_sha256": None,
                             "demand_version": {"app": lifecycle.VERSION, "repo": None}, "fetcher": None}
    assert rep["history"]["partial"] is None and rep["items"]["missing"] is None
    assert rep["coverage_24h"]["scopes_hourly"] == 4            # what the manifest does show is still measured


# ── coverage and freshness ──────────────────────────────────────────────────
def test_gaps_in_the_last_24_hours(repo):
    f = Feed().hourly(houses=[101]).days(DAY - 6, LAST_FULL_DAY)
    for scope in ("items", "commodities"):
        for k in range(24):
            if not 6 <= k <= 11:                                # house 102: a 7 h hole (as the real pipeline had)
                f.snapshot(102, scope, NOW - 30 * 60_000 - k * H)
    rep = cycle(repo, f)
    sc = rep["houses"][1]["scopes"]["items"]
    assert rep["status"] == "degraded"
    assert (sc["coverage"], sc["largest_gap_ms"], sc["hours_with_snapshot"], sc["published"]) == ("gaps", 7 * H, 18, 18)
    assert any("house 102 items: snapshots are not hourly (largest gap 7 h" in r for r in rep["reasons"])
    assert rep["coverage_24h"]["scopes_with_gaps"] == 2 and rep["coverage_24h"]["largest_gap_ms"] == 7 * H
    assert rep["houses"][0]["scopes"]["items"]["coverage"] == "hourly"


def test_gap_longer_than_the_demand_classifier_pairs_across(repo):
    f = Feed().days(DAY - 6, LAST_FULL_DAY)
    for h in (101, 102):
        for scope in ("items", "commodities"):
            for k in list(range(0, 5)) + list(range(19, 24)):   # 14 h without a snapshot
                f.snapshot(h, scope, NOW - 30 * 60_000 - k * H)
    rep = cycle(repo, f)
    sc = rep["houses"][0]["scopes"]["items"]
    assert sc["coverage"] == "broken" and sc["largest_gap_ms"] == 15 * H > lifecycle.MAX_GAP_MS
    assert rep["status"] == "degraded" and rep["coverage_24h"]["scopes_broken"] == 4
    assert any("demand can't be measured across more than 12 h" in r for r in rep["reasons"])


def test_stale_and_dead_data_repo(repo):
    f = full_feed()
    assert cycle(repo, f)["status"] == "healthy"
    later = NOW + 4 * H
    rep = cycle(repo, f, later)                                 # same manifest 4 h later: nothing new published
    assert rep["freshness"]["state"] == "stale" and rep["status"] == "degraded"
    assert rep["freshness"]["manifest_age_ms"] == 4 * H + 20 * 60_000
    assert any("last published 4 h ago" in r for r in rep["reasons"])
    rep = cycle(repo, f, NOW + 30 * H)
    assert rep["freshness"]["state"] == "dead" and rep["status"] == "failing"
    assert rep["houses"][0]["scopes"]["items"]["coverage"] == "none"       # nothing inside the last 24 h


def test_app_not_syncing_is_reported(repo):
    f = full_feed()
    cycle(repo, f)
    rep = health(repo, NOW + 150 * 60_000)                      # the app's own sync hasn't run for 2.5 h
    assert rep["sync"]["age_ms"] == 150 * 60_000 and rep["status"] == "degraded"
    assert any("last checked more than 2 hours ago" in r for r in rep["reasons"])


def test_sync_error_is_failing_and_keeps_the_last_good_picture(repo):
    f = full_feed()
    cycle(repo, f)
    http = HttpClient(lambda *a: Response(404, b"404: Not Found"), retries=0, sleep=lambda s: None)
    try:
        hub.sync_hub(repo, "a/b", http, now=lambda: NOW + 15 * 60_000)
    except Exception as e:  # noqa: BLE001
        repo.set_setting("hub.last", {"state": "error", "error": str(e), "at": NOW + 15 * 60_000})
    rep = health(repo, NOW + 15 * 60_000)
    assert rep["status"] == "failing" and rep["sync"]["state"] == "error"
    assert rep["manifest"]["validation"] == "not_downloaded" and rep["recovery"]["state"] == "retrying"
    assert rep["coverage_24h"]["houses_listed"] == 2            # still described from the last valid manifest


# ── the data repo's own failures (manifest health) ──────────────────────────
def test_repo_side_partial_failure_is_visible_per_house_and_scope(repo):
    f = full_feed()
    e = next(x for x in f.manifest["health"]["scopes"] if (x["house_id"], x["scope"]) == (102, "commodities"))
    e.update(status="failing", consecutive_failures=3, last_error="HTTP503", last_error_at=NOW - 25 * 60_000,
             last_ok=NOW - 3 * H)
    f.manifest["health"].update(status="partial", failed=1, ok=3)
    f.manifest["snapshots"] = [s for s in f.manifest["snapshots"]
                               if not ((s["house_id"], s["scope"]) == (102, "commodities") and s["last_modified"] > NOW - 3 * H)]
    rep = cycle(repo, f)
    sc = rep["houses"][1]["scopes"]["commodities"]
    assert rep["status"] == "degraded" and rep["fetch"]["status"] == "partial"
    assert (sc["fetch_status"], sc["consecutive_failures"], sc["last_error"], sc["last_fetch_ok_at"]) == \
        ("failing", 3, "HTTP503", NOW - 3 * H)
    assert sc["coverage"] == "gaps"
    assert any("house 102 commodities: the data repo's last 3 fetch(es) failed (HTTP503)" in r for r in rep["reasons"])
    assert rep["houses"][0]["scopes"]["items"]["fetch_status"] == "ok"


def test_repo_side_total_failure(repo):
    f = full_feed()
    f.manifest["health"].update(status="failed", consecutive_failed_runs=4, ok=0, failed=4, checked_at=NOW - 5 * 60_000)
    rep = cycle(repo, f)
    assert rep["status"] == "failing" and rep["fetch"]["consecutive_failed_runs"] == 4
    assert any("last 4 fetch run(s) got nothing from Blizzard" in r for r in rep["reasons"])


def test_only_houses_this_app_imports_count_towards_the_status(repo):
    from goldintel.markets import canonical_market
    f = full_feed()
    repo.set_setting("hub.all_houses", False)
    cycle(repo, f)                                              # nothing of yours known yet: both houses imported
    # now one house is yours (matched to your market); the other stays a provisional house
    mine = canonical_market("us", "pvp", "horde")
    repo.upsert_market(mine)
    repo.add_market_alias("blizzard", "us:house:101", mine.market_id, verified=True)
    repo.commit()
    f.manifest["snapshots"] = [s for s in f.manifest["snapshots"] if s["house_id"] != 102]     # 102 stops publishing
    f.manifest["health"]["scopes"] = [x for x in f.manifest["health"]["scopes"] if x["house_id"] != 102]
    rep = cycle(repo, f, NOW + 60_000)
    by = {h["house_id"]: h for h in rep["houses"]}
    assert by[101]["imported_by_this_app"] is True and by[101]["market_id"] == mine.market_id
    assert by[102]["imported_by_this_app"] is False and by[102]["scopes"]["items"]["imported"] is None
    assert rep["missing"]["houses"] == [102]                    # listed...
    assert not any("house 102" in r for r in rep["reasons"])    # ...but an unused house doesn't change the status
    assert rep["coverage_24h"]["houses_imported"] == 1


# ── imports, integrity, recovery ────────────────────────────────────────────
def test_integrity_failure_then_recovery(repo):
    f = full_feed()
    bad = next(s for s in f.manifest["snapshots"] if s["house_id"] == 101 and s["scope"] == "items")
    good_bytes = f.files[bad["path"]]
    f.files[bad["path"]] = good_bytes[:50]
    rep = cycle(repo, f)
    assert rep["status"] == "degraded" and rep["import"]["state"] == "partial"
    assert [(x["path"], x["cls"], x["state"]) for x in rep["integrity"]["open"]] == [(bad["path"], "truncated", "open")]
    assert rep["houses"][0]["scopes"]["items"]["not_imported"] == 1
    assert rep["recovery"] == {**rep["recovery"], "state": "recovering", "open_failures": 1, "recovered": 0, "lost": 0}
    f.files[bad["path"]] = good_bytes
    rep = cycle(repo, f, NOW + 60_000)
    assert rep["status"] == "healthy" and rep["integrity"]["open"] == []
    assert rep["recovery"]["state"] == "recovered" and rep["recovery"]["last_recovered_at"] == NOW + 60_000
    assert rep["integrity"]["recent"][0]["path"] == bad["path"]
    assert rep["houses"][0]["scopes"]["items"]["not_imported"] == 0


def test_history_gaps_thin_days_and_pending_imports(repo):
    f = Feed().hourly()
    for d in range(DAY - 6, LAST_FULL_DAY + 1):
        f.history(101, d)
        if d != DAY - 3:
            f.history(102, d, snaps=12 if d == DAY - 5 else DAY_SNAPSHOTS)      # a day built from 6 hourly rounds
    bad = next(h for h in f.manifest["history"] if (h["house_id"], h["day"]) == (101, DAY - 1))
    f.files[bad["path"]] = f.files[bad["path"]][:30]
    f.manifest["history_partial"] = [{"house_id": 101, "day": DAY + 1, "snapshots": 24}]
    rep = cycle(repo, f)
    hist = rep["history"]
    assert rep["status"] == "degraded" and hist["state"] == "gaps"
    assert hist["gaps"] == [{"house_id": 102, "days": [DAY - 3], "count": 1}]
    assert hist["thin_days"] == [{"house_id": 102, "days": [[DAY - 5, 12]], "count": 1}]
    assert hist["not_imported"] == [{"house_id": 101, "days": [DAY - 1], "count": 1}]
    assert hist["partial"] == [{"house_id": 101, "day": DAY + 1, "snapshots": 24}]
    assert hist["expected_last_day"] == LAST_FULL_DAY and hist["full_day_snapshots"] == 48
    assert any("house 102: 1 day(s) missing from the published history" in r for r in rep["reasons"])
    assert any("house 101: 1 published history day(s) not imported yet" in r for r in rep["reasons"])


def test_newest_finished_day_missing_is_a_gap(repo):
    f = Feed().hourly().days(DAY - 6, LAST_FULL_DAY - 1)        # yesterday was never finalised
    rep = cycle(repo, f)
    assert rep["history"]["state"] == "gaps" and rep["history"]["gaps"][0]["days"] == [LAST_FULL_DAY]
    # early in the day the repo has not finalised yesterday yet: not a gap
    early = (DAY + 1) * DAYMS + 2 * H
    f2 = Feed(now=early).hourly().days(DAY - 6, DAY - 1)
    assert cycle(repo, f2, early)["history"]["gaps"] == []


def test_no_history_published_is_not_healthy(repo):
    rep = cycle(repo, Feed().hourly())
    assert rep["status"] == "degraded" and rep["history"]["state"] == "none"
    assert rep["history"]["first_day"] is None and rep["history"]["days_published"] == 0


def test_parity_mismatch_is_reported(repo):
    f = full_feed()
    f.manifest["pipeline"]["lifecycle_sha256"] = "0" * 64
    rep = cycle(repo, f)
    assert rep["parity"]["demand_classifier"] == "differs" and rep["status"] == "degraded"
    assert any("different versions of the demand classifier" in r for r in rep["reasons"])


def test_missing_attribution_is_flagged(repo):
    f = full_feed()
    f.manifest["attribution"] = None
    rep = cycle(repo, f)
    assert rep["manifest"]["attribution_present"] is False and rep["status"] == "degraded"


# ── properties ──────────────────────────────────────────────────────────────
def test_report_is_read_only_and_makes_no_request(repo):
    f = full_feed()
    cycle(repo, f)
    f.manifest["houses"].append({"id": 150, "name": "New House"})      # a house no market exists for yet
    sync(repo, f, NOW + 60_000)
    calls, before = len(f.calls), repo.conn.total_changes
    markets = repo.one("SELECT COUNT(*) n FROM market")["n"]
    rep = health(repo, NOW + 60_000)
    assert repo.conn.total_changes == before and not repo.conn.in_transaction
    assert repo.one("SELECT COUNT(*) n FROM market")["n"] == markets and len(f.calls) == calls
    new = next(h for h in rep["houses"] if h["house_id"] == 150)
    assert new["market_id"] is None and new["scopes"]["items"]["batches_24h"] is None     # unknown, not 0


def test_lists_are_bounded(repo):
    f = Feed(houses=tuple(range(101, 181)))                     # 80 houses, none publishing
    rep = cycle(repo, f)
    assert len(rep["reasons"]) <= 30 and len(rep["missing"]["houses"]) <= 30 and len(rep["missing"]["scopes"]) <= 60
    assert rep["status"] == "degraded"


def test_thresholds_are_stated(repo):
    t = health(repo, NOW)["thresholds"]
    assert t["demand_pair_gap_max_ms"] == lifecycle.MAX_GAP_MS and t["hourly_gap_max_ms"] == FULL_GAP_MS
    assert "assumed" in t["basis"] and "verified" in t["basis"]


def test_end_to_end_with_the_fetcher(tmp_path, repo):
    """The fetcher's real output through the importer and the report. Works with either fetcher:
    the format 1.0 one (no health section: unknown) and the 1.1 one (health section read)."""
    from test_hub import FakeBlizzard, fetch, raw_server
    out = tmp_path / "data"
    t0 = (DAY + 1) * DAYMS
    for k in range(13):
        t = t0 + k * H
        api = fetch.Api("us", "id", "secret", opener=FakeBlizzard({101: t - 60_000, 102: t - 60_000}))
        fetch.run(api, out, 1, 24, 400, now=lambda: t)
    http, _ = raw_server(out)
    now = t0 + 12 * H + 10 * 60_000
    r = hub.sync_hub(repo, "a/b", http, now=lambda: now)
    assert r["errors"] == [] and r["failed_files"] == 0
    repo.set_setting("hub.last", {"state": "ok", "at": now})
    rep = health(repo, now)
    m = json.loads((out / "manifest.json").read_text())
    assert rep["manifest"]["validation"] == "valid" and rep["import"]["state"] == "imported"
    assert rep["integrity"]["open"] == [] and failures(repo) == {}
    assert rep["houses"][0]["scopes"]["items"]["published"] == 13
    assert rep["status"] != "healthy"                           # 13 h of snapshots, no finished history day yet
    if "health" in m:                                           # the format 1.1 fetcher
        assert rep["fetch"]["source"] == "manifest health section" and rep["fetch"]["status"] == "ok"
        assert rep["houses"][0]["scopes"]["items"]["last_fetch_ok_at"] == t0 + 12 * H
        assert rep["history"]["partial"] and rep["parity"]["demand_classifier"] == "match"
    else:
        assert rep["fetch"]["source"] == "derived from the snapshot list"
        assert "fetch.last_error" in rep["unknown"]
