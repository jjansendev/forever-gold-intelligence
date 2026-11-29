"""History tables that only grew (bug hunt 5.1, SYNTHETIC rows):

- GB-019: inventory snapshots are kept per decision 11 (per character and place: the newest 10 plus the newest
  of each day for 30 days), and the two "held now" queries (in-game intel, item detail) read the newest
  snapshot of each place in one pass, not with a correlated MAX per row (quadratic: 12.9 s at 30 snapshots in
  bench_inventory.py);
- GB-099 (DB-016 growth part): the import log keeps rejected-row details for 30 days and batches whose raw rows
  are gone for ingest_log_days(); the newest batch of each house/source/scope, batches with raw rows and batches
  a ledger entry points at stay; the Status observation total is unchanged.
"""
from __future__ import annotations

import time

import pytest

from goldintel import maintenance
from goldintel.companion.ingame.intel import _held
from goldintel.db.repository import SQLiteRepository
from goldintel.markets import canonical_market
from goldintel.services import Services

DAY, HOUR = 86_400_000, 3_600_000
NOW = 1_795_000_000_000
HORDE = "forever.us.pvp.horde"


def _repo(tmp_path):
    repo = SQLiteRepository(str(tmp_path / "h.db"))
    repo.upsert_market(canonical_market("us", "pvp", "horde"))
    return repo


def _snapshots(repo, times, chars=(1, 2), locs=("bags", "bank"), items=range(1000, 1150)):
    for c in chars:
        repo.conn.execute("INSERT OR IGNORE INTO character (character_id, name, region) VALUES (?,?,?)",
                          (c, f"C{c}", "us"))
    repo.conn.executemany("INSERT INTO inventory_snapshot VALUES (?,?,?,?,?)",
                          [(c, loc, i, 1 + (t // HOUR) % 7, t) for t in times for c in chars for loc in locs for i in items])
    repo.commit()


def _old_held(repo):
    out: dict = {}
    for r in repo.query("SELECT item_id, quantity FROM inventory_snapshot WHERE observed_at=(SELECT MAX(observed_at) "
                        "FROM inventory_snapshot s2 WHERE s2.character_id=inventory_snapshot.character_id "
                        "AND s2.location=inventory_snapshot.location)"):
        out[r["item_id"]] = out.get(r["item_id"], 0) + r["quantity"]
    return out


# ── GB-019 ────────────────────────────────────────────────────────────────────────────────────────
@pytest.mark.perf
def test_held_now_is_linear_and_the_same(tmp_path):
    repo = _repo(tmp_path)
    # 30 snapshots per character and place (bench_inventory.py's 30 row: 12.9 s for intel's query)
    _snapshots(repo, [NOW - k * HOUR for k in range(30)], chars=(1, 2, 3), locs=("bags", "bank", "auctions", "mail"))
    repo.conn.execute("DELETE FROM inventory_snapshot WHERE character_id=3 AND location='mail' AND observed_at=? "
                      "AND item_id < 1100", (NOW,))           # the newest snapshots differ per place
    repo.commit()
    t = time.perf_counter()
    held = _held(repo)
    took = time.perf_counter() - t
    assert took < 0.05, took                                   # roadmap 5.1 acceptance: < 50 ms
    assert held == _old_held_small(repo)


def _old_held_small(repo):
    """The old query's answer, on a copy cut to 3 snapshots per place (the old query takes seconds at 30)."""
    rows = repo.query("SELECT * FROM inventory_snapshot")
    small = SQLiteRepository(":memory:")
    for c in {r["character_id"] for r in rows}:
        small.conn.execute("INSERT INTO character (character_id, name, region) VALUES (?,?,?)", (c, f"C{c}", "us"))
    newest: dict = {}
    for r in rows:
        k = (r["character_id"], r["location"])
        newest.setdefault(k, set()).add(r["observed_at"])
    keep = {k: sorted(v)[-3:] for k, v in newest.items()}
    small.conn.executemany("INSERT INTO inventory_snapshot VALUES (?,?,?,?,?)",
                           [(r["character_id"], r["location"], r["item_id"], r["quantity"], r["observed_at"])
                            for r in rows if r["observed_at"] in keep[(r["character_id"], r["location"])]])
    return _old_held(small)


def test_item_detail_held_uses_the_newest_snapshot_of_each_place(tmp_path):
    repo = _repo(tmp_path)
    _snapshots(repo, [NOW - 2 * HOUR, NOW - HOUR], items=[1005])
    repo.conn.execute("UPDATE inventory_snapshot SET quantity=40 WHERE character_id=1 AND location='bank' AND observed_at=?",
                      (NOW - HOUR,))
    repo.commit()
    seen = []
    repo.conn.set_trace_callback(lambda q: seen.append(q))
    svc = Services(repo, clock=lambda: NOW)
    try:
        svc.item_detail(HORDE, "1005")
    except Exception:  # noqa: BLE001 - no market data here; only the held query matters
        pass
    held_sql = [q for q in seen if "inventory_snapshot" in q and "quantity" in q]
    assert held_sql and all("s2.character_id" not in q for q in held_sql)
    q = [q for q in held_sql if "s.item_id" in q][0]
    assert "GROUP BY character_id, location" in q
    # the answer: the newest snapshot of each of the 4 places
    rows = repo.query("""SELECT SUM(s.quantity) q FROM inventory_snapshot s
                         JOIN (SELECT character_id, location, MAX(observed_at) t FROM inventory_snapshot
                               GROUP BY character_id, location) m
                           ON m.character_id=s.character_id AND m.location=s.location AND m.t=s.observed_at
                         WHERE s.item_id=1005""")
    assert rows[0]["q"] == _old_held(repo)[1005]


def test_inventory_retention_keeps_the_newest_ten_and_one_per_day_for_30_days(tmp_path):
    repo = _repo(tmp_path)
    # every 6 hours for 60 days, two characters x bags/bank, 3 items
    times = [NOW - k * 6 * HOUR for k in range(240)]
    _snapshots(repo, times, items=range(1000, 1003))
    before = _held(repo)
    n = maintenance.prune_inventory(repo, NOW)
    kept = sorted({r["observed_at"] for r in repo.query(
        "SELECT observed_at FROM inventory_snapshot WHERE character_id=1 AND location='bags'")}, reverse=True)
    want = set(times[:10])
    days = set()
    for t in times:
        if t >= NOW - 30 * DAY and t // DAY not in days:
            days.add(t // DAY)
            want.add(t)
    assert kept == sorted(want, reverse=True)
    assert len(kept) < 50 and n == (240 - len(kept)) * 2 * 2 * 3
    assert _held(repo) == before                                  # what you hold now is untouched
    assert maintenance.prune_inventory(repo, NOW) == 0            # idempotent
    # a place with few snapshots keeps them all, however old
    _snapshots(repo, [NOW - 400 * DAY], chars=(3,), locs=("mail",), items=[1000])
    maintenance.prune_inventory(repo, NOW)
    assert repo.one("SELECT COUNT(*) n FROM inventory_snapshot WHERE character_id=3")["n"] == 1


def test_prune_runs_the_inventory_retention(tmp_path):
    repo = _repo(tmp_path)
    _snapshots(repo, [NOW - k * 6 * HOUR for k in range(100)], items=[1000])
    out = maintenance.prune(repo, NOW, force=True)
    assert out["removed_history"]["inventory_snapshots"] > 0
    assert repo.one("SELECT COUNT(DISTINCT observed_at) n FROM inventory_snapshot WHERE character_id=1 "
                    "AND location='bags'")["n"] < 50


# ── GB-099 ────────────────────────────────────────────────────────────────────────────────────────
def _batch(repo, source, at, scope="all", rows=10, sha=None):
    cur = repo.conn.execute(
        "INSERT INTO ingest_batch (source, content_sha256, market_id, observed_at, ingested_at, complete, scope, "
        "rows_accepted, status) VALUES (?,?,?,?,?,1,?,?,'ok')",
        (source, sha or f"{source}-{scope}-{at}", HORDE, at, at, scope, rows))
    return cur.lastrowid


def test_import_log_retention(tmp_path):
    repo = _repo(tmp_path)
    old = [_batch(repo, "ahfyi", NOW - (200 - k) * DAY, scope="item-list", rows=1) for k in range(50)]
    newest_old_scope = _batch(repo, "addon", NOW - 300 * DAY, scope="commodities")      # newest of its scope
    with_rows = _batch(repo, "addon", NOW - 150 * DAY)
    repo.conn.execute("INSERT INTO auction_observation (batch_id, source, market_id, item_key, item_id, auction_ref, "
                      "quantity, unit_buyout, listing_count, observed_at, confidence) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                      (with_rows, "addon", HORDE, "1", 1, "a1", 1, 100, 1, NOW - 150 * DAY, 0.9))
    ledgered = _batch(repo, "addon", NOW - 140 * DAY, scope="items")
    repo.conn.execute("INSERT INTO character (character_id, name, region) VALUES (1,'C1','us')")
    repo.conn.execute("INSERT INTO gold_transaction (character_id, occurred_at, amount, category, source, source_ref, "
                      "confidence, fingerprint, batch_id) VALUES (1, ?, 5, 'loot', 'addon', 'r1', 1, 'fp', ?)",
                      (NOW - 140 * DAY, ledgered))
    recent = _batch(repo, "addon", NOW - 10 * DAY)
    recent_items = _batch(repo, "addon", NOW - 5 * DAY, scope="items")
    newest = _batch(repo, "ahfyi", NOW - HOUR, scope="item-list", rows=1)
    repo.conn.executemany("INSERT INTO ingest_rejection (batch_id, row_ref, reason) VALUES (?,?,?)",
                          [(b, "r", "bad") for b in (old[0], with_rows, recent, newest)])
    repo.commit()
    svc = Services(repo, clock=lambda: NOW)
    total = svc.status(full=False)["counts"]["observations"]
    n = maintenance.prune_ingest_log(repo, NOW)
    left = {r["batch_id"] for r in repo.query("SELECT batch_id FROM ingest_batch")}
    assert n == 50 and not left & set(old)
    assert {newest_old_scope, with_rows, ledgered, recent, recent_items, newest} <= left
    rej = {r["batch_id"] for r in repo.query("SELECT batch_id FROM ingest_rejection")}
    assert rej == {recent, newest}                                # details older than 30 days are gone
    assert svc.status(full=False)["counts"]["observations"] == total
    assert svc.status(full=True)["counts"]["observations"] == total
    assert maintenance.prune_ingest_log(repo, NOW) == 0
    # the hourly prune deletes the 150-day-old raw row first; then its batch record goes too
    out = maintenance.prune(repo, NOW, force=True)
    assert out["removed_old"] == 1 and out["removed_history"]["ingest_log"] == 1
    assert repo.one("SELECT 1 FROM ingest_batch WHERE batch_id=?", (with_rows,)) is None
    assert svc.status(full=False)["counts"]["observations"] == total


# ── GB-099 remainder + GB-101 side note: the small append-only tables ────────────────────────────
def _obs(repo, bid, at):
    repo.conn.execute("INSERT INTO auction_observation (batch_id, source, market_id, item_key, item_id, auction_ref, "
                      "quantity, unit_buyout, listing_count, observed_at, confidence) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                      (bid, "blizzard_api", HORDE, "1", 1, f"a{bid}", 1, 100, 1, at, 0.9))


def test_gb099_supply_flow_marks_go_once_their_batch_cannot_be_paired_again(tmp_path):
    repo = _repo(tmp_path)
    old_gone = _batch(repo, "blizzard_api", NOW - 60 * DAY)                 # raw rows gone, old: mark goes
    old_rows = _batch(repo, "blizzard_api", NOW - 60 * DAY + HOUR)          # raw rows still kept: mark stays
    _obs(repo, old_rows, NOW - 60 * DAY + HOUR)
    recent = _batch(repo, "blizzard_api", NOW - 10 * DAY)                   # inside the 35 days: stays
    repo.conn.executemany("INSERT INTO supply_flow_batch VALUES (?,?)",
                          [(old_gone, -1), (old_rows, old_gone), (recent, -1), (999_999, -1)])   # 999999: batch gone
    repo.commit()
    assert maintenance.prune_flow_marks(repo, NOW) == 2
    assert {r["batch_id"] for r in repo.query("SELECT batch_id FROM supply_flow_batch")} == {old_rows, recent}
    assert maintenance.prune_flow_marks(repo, NOW) == 0


def _alert(repo, key, at, *, tag=True, kind="buy_signal"):
    repo.conn.execute("INSERT OR REPLACE INTO deal_alert (alert_key, kind, market_id, item_key, title, value, "
                      "created_at) VALUES (?,?,?,?,?,?,?)", (key, kind, HORDE, "1", key, 100, at))
    if tag:
        repo.conn.execute("INSERT INTO signal_tag VALUES (?,?,?,?,?,?,?,?)", (key, at, "r", "s", "low", "high", 0, 0.5))


def test_gb099_deal_alerts_tags_and_active_marks_are_bounded(tmp_path, monkeypatch):
    monkeypatch.delenv("GOLDINTEL_ALERT_HISTORY_DAYS", raising=False)
    repo = _repo(tmp_path)
    _alert(repo, "old", NOW - 400 * DAY)                          # past 365 days: alert and tag go
    _alert(repo, "old-still-active", NOW - 400 * DAY)             # still the same deal (fresh mark): kept
    _alert(repo, "recent", NOW - 30 * DAY)
    # an earlier announcement of "recent" (re-announced since): its tag no longer matches, but it's recent
    repo.conn.execute("INSERT INTO signal_tag VALUES ('recent', ?, 'r', 's', 'low', 'high', 0, 0.5)", (NOW - 90 * DAY,))
    repo.conn.execute("INSERT INTO signal_tag VALUES ('recent', ?, 'r', 's', 'low', 'high', 0, 0.5)", (NOW - 500 * DAY,))
    repo.commit()
    repo.set_setting("alerts.active.old", NOW - 399 * DAY)
    repo.set_setting("alerts.active.old-still-active", NOW - HOUR)
    for k in range(10):                                           # e09: one mark per daily evaluation
        repo.set_setting(f"alerts.active.gone{k}", NOW - (k + 2) * DAY)
    repo.set_setting("alerts.active.recent", NOW - 2 * HOUR)
    repo.set_setting("alerts", {"enabled": True})                 # not an active mark: never touched
    n = maintenance.prune_alert_history(repo, NOW)
    keys = {r["alert_key"] for r in repo.query("SELECT alert_key FROM deal_alert")}
    assert keys == {"old-still-active", "recent"}
    tags = {(r["alert_key"], r["created_at"]) for r in repo.query("SELECT alert_key, created_at FROM signal_tag")}
    assert tags == {("old-still-active", NOW - 400 * DAY), ("recent", NOW - 30 * DAY), ("recent", NOW - 90 * DAY)}
    marks = {r["key"] for r in repo.query("SELECT key FROM user_setting WHERE key LIKE 'alerts.active.%'")}
    assert marks == {"alerts.active.old-still-active", "alerts.active.recent"}
    assert repo.get_setting("alerts") == {"enabled": True}
    assert n == 1 + 2 + 11                                        # 1 alert, 2 tags, 11 marks
    assert maintenance.prune_alert_history(repo, NOW) == 0
    monkeypatch.setenv("GOLDINTEL_ALERT_HISTORY_DAYS", "10")      # configurable (at least 30)
    assert maintenance.alert_history_days() == 30


def test_gb101_a_pruned_mark_does_not_change_what_is_announced(tmp_path):
    """alerts._add treats a mark older than a day as absent: deleting it announces exactly what keeping it would."""
    from goldintel import alerts
    repo = _repo(tmp_path)
    _alert(repo, "k", NOW - 3 * DAY, tag=False)
    repo.set_setting("alerts.active.k", NOW - 2 * DAY)
    kept: list = []
    alerts._add(repo, NOW, kept, "k", "buy_signal", HORDE, "1", "t", "d", 1)
    repo.set_setting("alerts.active.k", NOW - 2 * DAY)
    maintenance.prune_alert_history(repo, NOW)
    assert repo.get_setting("alerts.active.k") is None
    pruned: list = []
    alerts._add(repo, NOW, pruned, "k", "buy_signal", HORDE, "1", "t", "d", 1)
    assert len(kept) == len(pruned) == 1


def test_gb099_advisor_keeps_the_newest_conversations_and_recent_ones(tmp_path, monkeypatch):
    monkeypatch.setenv("GOLDINTEL_ADVISOR_KEEP_CONVERSATIONS", "3")
    monkeypatch.setenv("GOLDINTEL_ADVISOR_KEEP_DAYS", "30")
    repo = _repo(tmp_path)
    rows = []
    for c in range(8):                                            # c0 newest ... c7 oldest; 2 messages each
        at = NOW - (c * 20) * DAY
        rows += [(f"c{c}", "user", "q", None, at - 60_000), (f"c{c}", "assistant", "a", None, at)]
    # c6 is old but its last message is recent: kept whole
    rows.append(("c6", "user", "again", None, NOW - DAY))
    repo.conn.executemany("INSERT INTO advisor_message (conversation_id, role, content, tool_json, created_at) "
                          "VALUES (?,?,?,?,?)", rows)
    repo.commit()
    n = maintenance.prune_advisor_history(repo, NOW)
    left = {r["conversation_id"]: r["n"] for r in repo.query(
        "SELECT conversation_id, COUNT(*) n FROM advisor_message GROUP BY conversation_id")}
    # newest 3 by last message: c0, c6 (yesterday), c1; c2 (40 days) is past 30 days and not in the newest 3
    assert left == {"c0": 2, "c1": 2, "c6": 3}
    assert n == 5 * 2
    assert maintenance.prune_advisor_history(repo, NOW) == 0


def test_gb099_prune_runs_the_small_table_retention(tmp_path):
    repo = _repo(tmp_path)
    _alert(repo, "old", NOW - 400 * DAY)
    repo.set_setting("alerts.active.stale", NOW - 5 * DAY)
    repo.conn.execute("INSERT INTO advisor_message (conversation_id, role, content, created_at) "
                      "VALUES ('x','user','q',?)", (NOW - 400 * DAY,))
    repo.conn.execute("INSERT INTO supply_flow_batch VALUES (424242, -1)")
    _batch(repo, "addon", NOW - HOUR)                             # data now: retention measured from NOW
    repo.commit()
    out = maintenance.prune(repo, NOW, force=True)
    h = out["removed_history"]
    assert h["deal_alerts"] == 3 and h["supply_flow_marks"] == 1
    assert "advisor_messages" not in h                            # the only conversation is among the newest 50
