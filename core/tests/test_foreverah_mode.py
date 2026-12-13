"""Forever AH as THE price source (market.source = foreverah): each house's hourly market list becomes its snapshot;
Blizzard and the data repo stand down with no fallback; stale is reported, never replaced; TSM sales via Umbral stay;
62-day hourly history for the items that matter; the market page, status and game file carry its credit."""
from __future__ import annotations

from goldintel.sources import external_read as xr
from goldintel.sources import forever_ah as fa
from goldintel.sources import umbral_market as um
from goldintel.workers import foreverah_import
from test_external_sales import M, NOW
from test_forever_ah import SNAP, client, row


def _mode(monkeypatch, n=3):
    from test_forever_ah import _setup
    repo, net = _setup(monkeypatch, n=n)
    repo.set_setting(fa.SETTING, False)                         # the mode alone turns requests on
    repo.set_setting(fa.MODE_SETTING, fa.MODE)
    repo.commit()
    foreverah_import.install()
    return repo, net


def test_the_market_list_is_the_price_snapshot(monkeypatch):
    repo, net = _mode(monkeypatch)
    assert fa.active(repo) and fa.mode_on(repo)
    out = fa.sync(repo, now=NOW, client=client(net)[0])
    assert out["houses"][0]["items"] == 3
    b = repo.one("SELECT * FROM ingest_batch WHERE source='foreverah'")
    assert b and b["observed_at"] == SNAP and b["scope"] == "all" and b["status"] == "ok"
    d = repo.one("SELECT * FROM price_daily WHERE market_id=? AND item_key='2589'", (M,))
    assert d and d["min_unit"] == 100 and "foreverah" in d["sources"]
    assert fa.status(repo, NOW)["houses"][M]["import"]["accepted"] > 0
    # the modelled book: lowest first unit, the cheapest 15% around the 10th percentile, the rest at the median
    obs = repo.query("SELECT unit_buyout, quantity FROM auction_observation WHERE batch_id=? AND item_id=2589 "
                     "ORDER BY unit_buyout", (b["batch_id"],))
    allobs = repo.query("SELECT COUNT(*) n FROM auction_observation")
    assert obs, (allobs[0]["n"], b["rows_accepted"], b["rows_rejected"])
    assert obs[0]["unit_buyout"] == 100 and obs[0]["quantity"] == 1 and sum(o["quantity"] for o in obs) == 20


def test_rows_without_a_buyout_are_left_out_never_zero():
    raw, rep = fa.summary_doc([{"item_id": 1, "min_unit": None, "quantity": 5, "listings": 1},
                               {"item_id": 2, "min_unit": 10, "p10_unit": 12, "median_unit": 15, "quantity": 0, "listings": 0},
                               {"item_id": 3, "min_unit": 10, "p10_unit": 12, "median_unit": 15, "quantity": 4, "listings": 9}])
    assert rep == {"rows": 3, "kept": 1, "no_buyout": 2}
    parsed = fa.parse_summary(raw)
    assert {o.item_id for o in parsed.observations} == {3} and sum(o.listing_count for o in parsed.observations) <= 4


def test_blizzard_and_the_data_repo_stand_down_with_no_fallback(tmp_path, monkeypatch):
    from goldintel.db.repository import SQLiteRepository
    from goldintel.sources import hub, pipeline_health
    from goldintel.workers import sync
    db = str(tmp_path / "g.db")
    repo = SQLiteRepository(db)
    repo.set_setting(fa.MODE_SETTING, fa.MODE)
    repo.set_setting(fa.MODE_SINCE, NOW - 10 * 3_600_000)      # on for 10 h, nothing delivered
    repo.commit()

    class Boom:
        region = "us"

        def __getattr__(self, name):
            raise AssertionError(f"Blizzard client used: {name}")
    assert "Forever AH" in sync.sync_once(db, client=Boom(), now=lambda: NOW)["skipped"]       # still no fallback
    assert "Forever AH" in hub.sync_hub(repo, "owner/repo", now=lambda: NOW)["skipped"]
    dv = fa.delivery(repo, NOW)
    assert dv["on"] and not dv["delivering"] and "no other source stands in" in dv["why"]
    h = pipeline_health.health(repo, NOW)
    assert h["status"] == "failing" and any("Forever AH has not delivered" in r for r in h["reasons"])


def test_tsm_sales_via_umbral_stay_on_in_the_mode(monkeypatch):
    repo, _ = _mode(monkeypatch)
    cfg = xr.config(repo)
    assert cfg["umbral"] and cfg["demand"]


def test_the_market_page_runs_on_forever_ahs_rows(monkeypatch):
    repo, net = _mode(monkeypatch)
    fa.sync(repo, now=NOW, client=client(net)[0])
    repo.conn.execute("INSERT INTO umbral_item (market_id, item_id, bkey, sfx, sold_per_day, sale_rate, avg_sale, "
                      "scanned_at, fetched_at) VALUES (?,?,?,?,?,?,?,?,?)", (M, 2589, '', '', 42.0, 0.5, 120, NOW, NOW))
    repo.commit()
    out = um.list_items(repo, M, {"sort": "name", "dir": "asc", "history": "1"}, 0.05, NOW)
    by = {r["item_id"]: r for r in out["rows"]}
    linen = by[2589]
    assert (linen["minp"], linen["mkt"], linen["med"], linen["qty"]) == (100, 105, 120, 20)
    assert linen["sold_per_day"] == 42.0 and linen["demand_external"] == "house"    # TSM via Umbral
    assert linen["gone_per_day"] == 3.0 and linen["url"] is None
    assert linen.get("fah_low_gap_pct") is None                # no cross-check against itself
    assert out["source"] == fa.MODE and "10th percentile" in out["labels"]["mkt"]
    assert by[4306]["sold_per_day"] is None and by[4306]["demand_external"] is None
    assert linen["hist"] and linen["hist"][-1][1] == 100        # today's rollup from the snapshot


def test_hourly_history_backfill_for_the_items_that_matter(monkeypatch):
    repo, net = _mode(monkeypatch)
    repo.conn.execute("INSERT INTO watchlist (market_id, item_key, created_at) VALUES (?,?,?)", (M, "4306", NOW))
    repo.commit()
    out = fa.sync(repo, now=NOW, client=client(net)[0])
    assert out["hourly"]["fetched"] >= 1
    cands = fa.backfill_candidates(repo, [M])
    assert (M, 4306, "watchlist") in cands
    pts = fa.hourly(repo, M, 4306, NOW)
    assert pts and all(p[0] % 3_600_000 == 0 for p in pts)
    assert repo.one("SELECT COUNT(*) n FROM external_daily WHERE source='foreverah' AND item_key='4306'")["n"] >= 1
    # not again within the day
    again = fa.sync(repo, now=NOW + fa.HOUSE_EVERY_MS, client=client(net)[0])
    assert again["hourly"]["queue"] == 0 or (M, 4306) not in [(c[0], c[1]) for c in fa.backfill_candidates(repo, [M])
                                                              if NOW + fa.HOUSE_EVERY_MS - fa._state(repo)["hourly"].get(f"{c[0]}|{c[1]}", 0) >= fa.BACKFILL_EVERY_MS]
    hist = um.daily_history_fah(repo, M, ["4306"], NOW // 86_400_000 - 30)
    assert hist["4306"]


def test_status_and_game_file_carry_forever_ahs_credit(monkeypatch):
    from goldintel.companion import datafile
    from goldintel.services import Services
    repo, net = _mode(monkeypatch)
    fa.sync(repo, now=NOW, client=client(net)[0])
    data = datafile.build(Services(repo, lambda: NOW), NOW)
    assert data["src"]["id"] == "foreverah" and "Forever AH" in data["src"]["t"] and data["src"]["u"] == "forever-ah.com"
    assert datafile.check_shape(dict(data)) == []


def test_old_rows_are_trimmed_to_the_newest_snapshots(monkeypatch):
    repo, net = _mode(monkeypatch)
    for k in range(5):
        net.rows[0] = row(2589, 100 + k, 105 + k, 120 + k)
        fa.sync(repo, now=NOW + k * fa.HOUSE_EVERY_MS, client=client(net)[0], force=True)
    kept = repo.one("SELECT COUNT(DISTINCT batch_id) n FROM auction_observation o JOIN ingest_batch b USING (batch_id) "
                    "WHERE b.source='foreverah'")["n"]
    assert kept <= fa.KEEP_BATCHES
