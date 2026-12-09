"""House mapping, step 3: the merge (sources/house_merge.py). One transaction, provenance kept, days both have
reconciled by the importer's rule, demand and price continuous across the switch, idempotent, undone exactly,
every step in the audit trail; old databases get the two tables by the additive migration 19."""
import json
import sqlite3
import struct

import pytest

from goldintel import cli
from goldintel.db import repository as R
from goldintel.db.repository import SQLiteRepository
from goldintel.markets import canonical_market
from goldintel.sources import house_match as hm
from goldintel.sources import house_merge as mg
from goldintel.sources.hub import REPO_SOURCE

from house_fixture import DAY, H, HORDE, MINE, SKIP, T0, audit, book, churn, dump, new_repo, scan, snapshot

HOUSE, HM = "us:house:110", "forever.us.house-110"
D = T0 // DAY                                    # today; the house has D-5..D, your scans D-1..D
ITEMS = ("2589", "2592", "4306")
DEMAND = ("sales_est, sales_lo, sales_hi, partial, early, cancels, ambiguous, events, span_ms, pairs, rough_pairs, "
          "max_gap_ms, sold_value")


def pd(repo, market, item, day, mv, sources, snaps):
    repo.conn.execute(
        "INSERT INTO price_daily (market_id, item_key, day, min_unit, p10_unit, median_unit, mean_unit, max_unit, market_value, "
        "units_listed, listings, snapshots, outliers_removed, sources, confidence, computed_at) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,0,?,0.8,?)", (market, item, day, mv - 5, mv - 2, mv, mv, mv + 9, mv, 100, 10, snaps, sources, 1))


def demand(repo, market, item, day, source, sales):
    repo.conn.execute(f"INSERT INTO demand2_daily (market_id, item_key, day, source, {DEMAND}) "
                      f"VALUES (?,?,?,?,?,?,?,0,0,0,0,3,?,20,0,3600000,?)",
                      (market, item, day, source, sales, int(sales), int(sales) + 2, 20 * H, int(sales * 100)))


def world(now=T0 + 12 * H):
    """Your market with two days of your own scans; house 110 with six days of repo history, today's own
    rollup, demand, hour-of-day and supply-flow rows, and your watchlist/alert on the provisional house."""
    repo = new_repo()
    mine = book(1)
    scan(repo, T0 - DAY + 10 * H, book(2))
    scan(repo, T0 + 10 * H, mine)
    snapshot(repo, 110, HORDE, T0 + 9 * H, churn(mine, 1))
    snapshot(repo, 110, HORDE, T0 + 10 * H, churn(mine, 2))
    snapshot(repo, 111, HORDE, T0 + 10 * H, book(3))
    for it in ITEMS:
        for day in range(D - 5, D + 1):
            pd(repo, HM, it, day, 1000 + day % 7, REPO_SOURCE if day < D else "blizzard_api", 24 if day < D else 10)
            demand(repo, HM, it, day, "repo" if day < D else "own", 10.5 + day % 3)
            repo.conn.execute("INSERT INTO supply_flow_daily VALUES (?,?,?,5,2,1,4,1,90,91,90,91,20,72000000)", (HM, it, day))
            repo.conn.execute("INSERT INTO price_hourly (market_id, day, item_key, mv, units, snaps, sales, cover) VALUES (?,?,?,?,?,?,?,?)",
                              (HM, day, it, struct.pack("<24I", *range(24)), struct.pack("<24H", *range(24)), bytes(24), None, None))
        for day in (D - 1, D):                   # your own rows for the days you scanned
            pd(repo, MINE, it, day, 990 + day % 7, "addon", 1)
    pd(repo, MINE, "777", D, 50, "addon", 1)     # an item only you saw
    pd(repo, HM, "888", D - 9, 70, REPO_SOURCE, 24)
    for m, key in ((HM, "2589"), (MINE, "2589"), (HM, "4306")):
        repo.conn.execute("INSERT INTO watchlist (market_id, item_key, created_at) VALUES (?,?,1)", (m, key))
    repo.conn.execute("INSERT INTO price_alert (market_id, item_key, direction, threshold, created_at) VALUES (?, '2589', 'below', 9, 1)", (HM,))
    cid = repo.upsert_character("Grukk", "us", home_market_id=HM)
    repo.conn.commit()
    return repo, now, cid


def rows(repo, table, market, cols="*", where=""):
    got = repo.query(f"SELECT {cols} FROM {table} WHERE market_id=? {where}", (market,))
    return sorted(got, key=lambda r: [str(v) for v in r.values()])


def total(repo, market, table="demand2_daily", col="sales_est"):
    return repo.one(f"SELECT COALESCE(SUM({col}), 0) AS s, COUNT(*) AS n FROM {table} WHERE market_id=?", (market,))


def merge(repo, now, actor="auto"):
    r = mg.apply(repo, HOUSE, MINE, actor=actor, now=now, rule_version=hm.RULE_VERSION, numbers={"test": 1})
    mg.rebuild(repo)
    return r


def test_plan_changes_nothing_and_says_what_will_move():
    repo, now, _ = world()
    before = dump(repo, skip=set())
    p = mg.plan(repo, HOUSE, MINE)
    assert p["ok"] and p["state"] == "provisional" and p["move"]["ingest_batch"] == 2
    assert p["move"]["price_daily"] == 19 and p["both_have"]["price_daily"] == 6 and p["both_have"]["watchlist"] == 1
    assert p["house_days"] == [D - 9, D] and "Nothing is deleted without a backup row" in p["text"]
    assert dump(repo, skip=set()) == before


def test_price_and_demand_are_continuous_and_nothing_is_counted_twice():
    repo, now, cid = world()
    house_demand = total(repo, HM)
    house_flow, house_hourly = total(repo, HM, "supply_flow_daily", "gone_units"), total(repo, HM, "price_hourly", "1")
    house_prices = {(r["item_key"], r["day"]): r for r in rows(repo, "price_daily", HM)}
    own_prices = {(r["item_key"], r["day"]): r for r in rows(repo, "price_daily", MINE)}
    house_batches = [r["batch_id"] for r in rows(repo, "ingest_batch", HM, "batch_id")]
    obs_before = repo.one("SELECT COUNT(*) n FROM auction_observation")["n"]
    r = merge(repo, now)
    assert r["state"] == "merged" and r["both_had"]["price_daily"] == 6 and r["moved"]["ingest_batch"] == 2

    # nothing left under the provisional house; no raw row lost
    for t in ("ingest_batch", "auction_observation", "price_daily", "demand2_daily", "price_hourly", "supply_flow_daily",
              "watchlist", "price_alert"):
        assert total(repo, HM, t, "1")["n"] == 0, t
    assert repo.get_market(HM) is None and repo.one("SELECT COUNT(*) n FROM auction_observation")["n"] == obs_before
    assert [x["batch_id"] for x in rows(repo, "ingest_batch", MINE, "batch_id", "AND source='blizzard_api'")] == house_batches

    # one price row per item and day: no gap from D-5 to D, no double
    got = {(x["item_key"], x["day"]): x for x in rows(repo, "price_daily", MINE)}
    for it in ITEMS:
        assert sorted(d for k, d in got if k == it) == list(range(D - 5, D + 1))
        for day in range(D - 5, D - 1):                               # days only the house had: its row, unchanged
            assert got[(it, day)] == {**house_prices[(it, day)], "market_id": MINE}
            assert got[(it, day)]["sources"] == REPO_SOURCE           # provenance kept
        assert got[(it, D - 1)] == own_prices[(it, D - 1)]            # a day both have, no raw of both: yours stays as it was
        assert got[(it, D - 1)]["sources"] == "addon"
    assert got[("777", D)] == own_prices[("777", D)] and got[("888", D - 9)]["sources"] == REPO_SOURCE
    assert len(got) == len(house_prices) + len(own_prices) - 6

    # demand: every house row arrives once; totals equal; one row per (item, day, source)
    assert total(repo, MINE) == house_demand
    assert repo.one("SELECT COUNT(*) n FROM (SELECT 1 FROM demand2_daily WHERE market_id=? GROUP BY item_key, day HAVING COUNT(*)>1)",
                    (MINE,))["n"] == 0
    assert {x["source"] for x in rows(repo, "demand2_daily", MINE, "source")} == {"repo", "own"}
    from goldintel.market.demand import _best_per_day
    best = _best_per_day(repo.query(f"SELECT day, source, {DEMAND} FROM demand2_daily WHERE market_id=? AND item_key='2589'", (MINE,)))
    assert [b["day"] for b in best] == list(range(D - 5, D + 1))
    assert total(repo, MINE, "supply_flow_daily", "gone_units") == house_flow and house_flow["n"] >= 18
    assert total(repo, MINE, "price_hourly", "1") == house_hourly and house_hourly["n"] >= 18

    # your own things followed; the one both had keeps yours
    assert [x["item_key"] for x in rows(repo, "watchlist", MINE, "item_key")] == ["2589", "4306"]
    assert total(repo, MINE, "price_alert", "1")["n"] == 1
    assert repo.one("SELECT home_market_id h FROM character WHERE character_id=?", (cid,))["h"] == MINE
    assert repo.one("SELECT market_id, verified FROM market_alias WHERE external_id=?", (HOUSE,)) == {"market_id": MINE, "verified": 1}

    # the next snapshot goes to your market and finds the house's previous snapshot there (the demand chain continues)
    assert snapshot(repo, 110, HORDE, T0 + 11 * H, book(9)) == MINE
    prev = repo.one("SELECT batch_id FROM ingest_batch WHERE market_id=? AND source='blizzard_api' AND scope='commodities' "
                    "AND complete=1 AND observed_at<? ORDER BY observed_at DESC LIMIT 1", (MINE, T0 + 11 * H))
    assert prev["batch_id"] == house_batches[-1]


def test_a_day_both_cover_with_raw_rows_is_rebuilt_from_both_and_other_days_are_untouched():
    repo, now, _ = world()
    from goldintel.market.history import HistoryService
    key = repo.one("SELECT o.item_key k FROM auction_observation o JOIN auction_observation p ON p.item_key=o.item_key "
                   "AND p.market_id=? WHERE o.market_id=? LIMIT 1", (HM, MINE))["k"]
    HistoryService(repo).rollup_day(MINE, key, D)
    HistoryService(repo).rollup_day(HM, key, D)
    repo.commit()
    assert rows(repo, "price_daily", MINE, "sources", f"AND item_key='{key}'")[0]["sources"] == "addon"
    r = merge(repo, now)
    assert r["reroll"] >= 1 and repo.one("SELECT COUNT(*) n FROM rekey_pending")["n"] == 0
    after = rows(repo, "price_daily", MINE, "sources, snapshots", f"AND item_key='{key}' AND day={D}")[0]
    assert after == {"sources": "addon,blizzard_api", "snapshots": 3}           # your scan + the house's two snapshots


def test_between_two_blizzard_rows_the_one_with_more_snapshots_wins():
    assert mg.house_row_wins({"snapshots": 24}, {"sources": "addon", "snapshots": 1}) is False
    assert mg.house_row_wins({"snapshots": 24}, {"sources": "addon,blizzard_api", "snapshots": 3}) is False
    assert mg.house_row_wins({"snapshots": 24}, {"sources": "blizzard_api", "snapshots": 10}) is True
    assert mg.house_row_wins({"snapshots": 10}, {"sources": REPO_SOURCE, "snapshots": 10}) is False
    repo, now, _ = world()
    pd(repo, MINE, "2589", D - 3, 5, "blizzard_api", 2)
    repo.conn.commit()
    merge(repo, now)
    assert rows(repo, "price_daily", MINE, "sources, snapshots", f"AND item_key='2589' AND day={D - 3}")[0] == \
        {"sources": REPO_SOURCE, "snapshots": 24}
    ops = {(b["side"], b["op"]) for b in repo.query("SELECT side, op FROM house_merge_backup WHERE tbl='price_daily'")}
    assert ops == {("house", "dropped"), ("target", "kept"), ("house", "moved"), ("target", "replaced")}


def test_every_replaced_or_left_out_row_is_backed_up_before_it_goes():
    repo, now, _ = world()
    r = merge(repo, now)
    b = repo.query("SELECT tbl, side, op, COUNT(*) n FROM house_merge_backup WHERE audit_id=? GROUP BY 1,2,3 ORDER BY 1,2,3",
                   (r["audit_id"],))
    assert [(x["tbl"], x["side"], x["op"], x["n"]) for x in b] == [
        ("price_alert", "house", "moved", 1), ("price_daily", "house", "dropped", 6), ("price_daily", "target", "kept", 6),
        ("watchlist", "house", "dropped", 1), ("watchlist", "house", "moved", 1)]
    assert r["backed_up"] == 15
    one = json.loads(repo.one("SELECT row_json j FROM house_merge_backup WHERE tbl='price_daily' AND side='house' LIMIT 1")["j"])
    assert one["market_id"] == HM and one["sources"] in (REPO_SOURCE, "blizzard_api")


def test_a_failure_inside_the_merge_changes_nothing(monkeypatch):
    repo, now, _ = world()
    before = dump(repo, skip=set())
    monkeypatch.setattr(mg, "USER_ID", {"price_alert": "alert_id", "no_such_table_here": "id"})
    monkeypatch.setattr(mg, "_has", lambda c, t: True)
    with pytest.raises(sqlite3.OperationalError):
        mg.apply(repo, HOUSE, MINE, actor="auto", now=now, rule_version=1)
    assert dump(repo, skip=set()) == before and repo.get_market(HM).provisional


def test_applying_twice_is_a_no_op():
    repo, now, _ = world()
    merge(repo, now)
    state = dump(repo, skip=set())
    assert merge(repo, now + H)["state"] == "already"
    assert hm.confirm(repo, HOUSE, MINE, yes=True, now=now + H)["applied"] is False
    assert dump(repo, skip={"user_setting"}) == {k: v for k, v in state.items() if k != "user_setting"}
    assert audit(repo) == [("promote", "auto", HOUSE, MINE)]


@pytest.mark.parametrize("actor", ["auto", "user"])
def test_undo_restores_the_previous_state_exactly(actor):
    repo, now, _ = world()
    from goldintel.market.history import HistoryService
    for k in repo.query("SELECT DISTINCT item_key k FROM auction_observation LIMIT 40"):
        for m in (MINE, HM):
            HistoryService(repo).rollup_day(m, k["k"], D)
    repo.commit()
    # data_quality_issue is a log: what the rebuild of shared days noticed while merged stays in it
    log = SKIP | {"data_quality_issue"}
    before = dump(repo, log)
    merge(repo, now, actor)
    assert dump(repo, log) != before
    r = mg.undo(repo, HOUSE, actor=actor, now=now + H, rule_version=hm.RULE_VERSION)
    mg.rebuild(repo)
    assert r["state"] == "undone" and r["restored"] >= 15
    assert dump(repo, log) == before
    assert {x["kind"] for x in repo.query("SELECT kind FROM data_quality_issue")} <= {"source_disagreement"}
    assert repo.one("SELECT COUNT(*) n FROM house_merge_backup")["n"] == 0
    assert repo.get_market(HM).provisional and repo.get_market(HM).faction == "horde"
    assert mg.undo(repo, HOUSE, actor=actor, now=now + 2 * H, rule_version=1)["state"] == "not_applied"     # idempotent
    assert [a[0] for a in audit(repo)] == (["promote", "demote"] if actor == "auto" else ["confirm", "undo"])
    # and it can be applied again, with the same result as the first time
    merge(repo, now + 3 * H, actor)
    assert total(repo, HM, "price_daily", "1")["n"] == 0 and repo.get_market(HM) is None


def test_undo_gives_back_what_was_imported_since():
    repo, now, _ = world()
    before_batches = total(repo, HM, "ingest_batch", "1")["n"]
    merge(repo, now)
    snapshot(repo, 110, HORDE, T0 + 11 * H, book(9))                  # imported under your market after the merge
    pd(repo, MINE, "999", D, 5, "blizzard_api", 1)                    # ... and rolled up there
    pd(repo, MINE, "998", D, 5, "addon", 1)                           # your own new row stays yours
    repo.conn.commit()
    mg.undo(repo, HOUSE, actor="user", now=now + H, rule_version=1)
    assert total(repo, HM, "ingest_batch", "1")["n"] == before_batches + 1
    assert total(repo, MINE, "ingest_batch", "1")["n"] == 2 and not rows(repo, "ingest_batch", MINE, "source", "AND source='blizzard_api'")
    assert rows(repo, "price_daily", HM, "item_key", "AND item_key='999'") and rows(repo, "price_daily", MINE, "item_key", "AND item_key='998'")
    assert snapshot(repo, 110, HORDE, T0 + 12 * H, book(8)) == HM     # new snapshots are provisional again


def test_a_mapping_from_before_the_audit_trail_can_be_undone():
    repo, now, _ = world()
    merge(repo, now)
    repo.conn.execute("DELETE FROM house_audit")
    repo.conn.execute("DELETE FROM house_merge_backup")
    repo.conn.commit()
    assert [h["status"] for h in hm.houses(repo, now) if h["house"] == HOUSE] == ["matched_before_audit"]
    p = hm.undo(repo, HOUSE, now=now)
    assert "before the audit trail existed" in p["plan"]["text"] and not p["applied"]
    assert hm.undo(repo, HOUSE, yes=True, now=now)["applied"]
    m = repo.get_market(HM)
    assert m.provisional and m.faction == "horde" and m.ruleset is None
    assert total(repo, HM, "ingest_batch", "1")["n"] == 2 and audit(repo) == [("undo", "user", HOUSE, MINE)]


def test_the_audit_trail_records_every_step_with_numbers_rule_version_and_actor():
    repo = new_repo()
    for n, at in enumerate((T0 + 8 * H, T0 + 16 * H, T0 + DAY + 8 * H)):
        mine = book(100 + n)
        scan(repo, at, mine)
        snapshot(repo, 110, HORDE, at + H // 2, churn(mine, n))
        snapshot(repo, 111, HORDE, at + H // 2, book(200 + n))
        hm.match_houses(repo, at + 2 * H)
    t = T0 + DAY + 11 * H
    hm.undo(repo, HOUSE, yes=True, now=t)
    hm.confirm(repo, HOUSE, MINE, yes=True, now=t + H)
    trail = list(reversed(hm.audit_trail(repo)))
    assert [(r["kind"], r["actor"]) for r in trail] == [("evidence", "auto")] * 6 + [("promote", "auto"), ("undo", "user"),
                                                                                     ("confirm", "user")]
    assert all(r["rule_version"] == hm.RULE_VERSION and r["at"] > 0 for r in trail)
    e = trail[0]
    assert all(e[k] is not None for k in ("scan_at", "snapshot_at", "mine", "theirs", "shared", "overlap", "rank", "candidates",
                                           "runner_up", "runner_up_overlap", "margin", "own_checked", "own_found", "verdict"))
    promote, undo, confirm = trail[6:]
    n = promote["detail"]["numbers"]
    assert (n["rule"], n["supports"], n["support_days"], n["contradictions"]) == ("A", 3, 2, 0)
    assert n["rules"] == hm.RULES and n["last_runner_up"] == "us:house:111" and n["last_margin"] >= hm.MIN_MARGIN
    assert promote["detail"]["counts"]["moved"]["ingest_batch"] == 3 and promote["detail"]["house_market"]["market_id"] == HM
    assert promote["at"] == T0 + DAY + 10 * H and undo["at"] == t and confirm["at"] == t + H
    assert undo["detail"]["reverses"] == promote["audit_id"] and undo["detail"]["blocks_automatic"] is True
    assert confirm["detail"]["numbers"]["rule"] is None and confirm["detail"]["numbers"]["supports"] == 0   # reset by the undo
    with pytest.raises(sqlite3.IntegrityError):                       # STRICT + CHECK: no free-form kinds or actors
        repo.conn.execute("INSERT INTO house_audit (at, kind, actor, rule_version, house, market_id) VALUES (1,'merge','x',1,'a','b')")


def test_refused_mappings_change_nothing():
    repo, now, _ = world()
    before = dump(repo, skip=set())
    repo2 = repo
    for house, target, msg in ((HOUSE, "forever.us.pvp.alliance", "unknown market"), (HOUSE, "forever.us.house-111", "provisional"),
                               ("us:house:999", MINE, "has not been imported")):
        with pytest.raises(mg.MergeRefused, match=msg):
            mg.apply(repo2, house, target, actor="user", now=now, rule_version=1)
    repo.upsert_market(canonical_market("us", "pvp", "alliance"))
    with pytest.raises(mg.MergeRefused, match="faction type differs"):
        mg.apply(repo, HOUSE, "forever.us.pvp.alliance", actor="user", now=now, rule_version=1)
    repo.conn.execute("DELETE FROM market WHERE market_id='forever.us.pvp.alliance'")
    repo.conn.commit()
    assert dump(repo, skip=set()) == before


def _as_version_18(path):
    R._MIGRATED.clear()
    SQLiteRepository(str(path)).close()
    c = sqlite3.connect(path)
    c.executescript("DROP TABLE IF EXISTS house_audit; DROP TABLE IF EXISTS house_merge_backup; "
                    "DELETE FROM schema_migrations WHERE version >= 19; PRAGMA user_version = 0;")
    c.close()
    R._MIGRATED.clear()


def test_migration_19_is_additive_and_old_databases_get_the_tables(tmp_path, monkeypatch):
    from goldintel import backup
    assert 19 in R.ADDITIVE_STEPS and R.LATEST_VERSION >= 19
    db = tmp_path / "gi.db"
    _as_version_18(db)
    c = sqlite3.connect(db)
    assert not c.execute("SELECT 1 FROM sqlite_master WHERE name='house_audit'").fetchone()
    c.execute("INSERT INTO market (market_id, region, house_type, provisional) VALUES ('forever.us.house-110','us','unknown',1)")
    c.commit()
    c.close()
    # additive: goes ahead even when no backup could be taken
    monkeypatch.setattr(backup, "before_migrate", lambda repo: {"state": "skipped", "reason": "low_disk"})
    monkeypatch.setattr(backup, "unprotected_migrate_allowed", lambda path: False)
    repo = SQLiteRepository(str(db))
    names = {r["name"]: r["strict"] for r in repo.query("SELECT name, strict FROM pragma_table_list WHERE name LIKE 'house_%'")}
    assert names == {"house_audit": 1, "house_merge_backup": 1}
    idx = {r["name"] for r in repo.query("SELECT name FROM sqlite_master WHERE type='index'")}
    assert {"ix_house_audit_pair", "ux_house_audit_evidence", "ix_house_merge_backup_audit"} <= idx
    assert repo.one("SELECT COUNT(*) n FROM schema_migrations WHERE version=19")["n"] == 1
    assert repo.get_market("forever.us.house-110").provisional and hm.houses(repo) == []
    assert hm.match_houses(repo, T0) == []
    repo.close()


def test_cli_lists_and_confirms_only_with_yes(tmp_path, capsys):
    db = str(tmp_path / "gi.db")
    R._MIGRATED.clear()
    repo = SQLiteRepository(db)
    repo.upsert_market(canonical_market("us", "pvp", "horde"))
    mine = book(1)
    scan(repo, T0, mine)
    snapshot(repo, 110, HORDE, T0 + H // 2, churn(mine, 1))
    snapshot(repo, 111, HORDE, T0 + H // 2, book(2))
    hm.match_houses(repo, T0 + 2 * H)
    repo.close()
    assert cli.main(["--db", db, "houses"]) == 0
    out = capsys.readouterr().out
    assert "us:house:110" in out and "collecting" in out and "runner-up us:house:111" in out and "rules v1" in out
    assert cli.main(["--db", db, "houses-confirm", "110", MINE]) == 2
    out = capsys.readouterr().out
    assert "Nothing was changed" in out and "filed under forever.us.pvp.horde" in out and "warning: the evidence does not meet" in out
    assert cli.main(["--db", db, "houses-undo", "us:house:110"]) == 0 and "nothing to do" in capsys.readouterr().out
    r2 = SQLiteRepository(db)
    assert r2.get_market(HM).provisional and audit(r2) == []
    r2.close()
    assert cli.main(["--db", db, "houses-confirm", "110", "forever.us.pvp.alliance", "--yes"]) == 1
    assert "unknown market" in capsys.readouterr().out
    assert cli.main(["--db", db, "houses-confirm", "110", MINE, "--yes"]) == 0
    assert "audit trail" in capsys.readouterr().out
    assert cli.main(["--db", db, "houses"]) == 0 and "confirmed by you" in capsys.readouterr().out
    assert cli.main(["--db", db, "houses-undo", "110"]) == 2 and "Nothing was changed" in capsys.readouterr().out
    assert cli.main(["--db", db, "houses-undo", "110", "--yes"]) == 0
    capsys.readouterr()
    r3 = SQLiteRepository(db)
    assert audit(r3) == [("confirm", "user", HOUSE, MINE), ("undo", "user", HOUSE, MINE)] and r3.get_market(HM).provisional
    r3.close()
