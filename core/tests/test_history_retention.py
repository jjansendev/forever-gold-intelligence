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
