"""D3: the busiest read shapes (db/plans.py HOT_QUERIES) never read a whole big table."""
from __future__ import annotations

import pytest

from goldintel.db import plans
from goldintel.db.repository import SQLiteRepository


@pytest.fixture(scope="module")
def conn():
    repo = SQLiteRepository(":memory:")                 # every migration applied, no statistics: SQLite's own guesses
    yield repo.conn
    repo.close()


@pytest.mark.parametrize("name", list(plans.HOT_QUERIES))
def test_hot_query_uses_an_index(conn, name):
    sql, params, src = plans.HOT_QUERIES[name]
    res = plans.plan_check(conn, ignore_small=False, queries={name: (sql, params, src)})[0]
    assert not res.get("error"), res
    assert res["full_scans"] == [], f"{name} ({src}) reads a whole big table: {res['plan']}"


def test_registry_covers_every_big_table_that_pages_read():
    text = " ".join(sql for sql, _, _ in plans.HOT_QUERIES.values())
    for t in ("auction_observation", "price_daily", "demand2_daily", "ingest_batch", "auction_mail", "community_sales",
              "gold_transaction", "inventory_snapshot"):
        assert t in text, t
    assert len(plans.HOT_QUERIES) >= 30


def test_the_check_catches_a_full_scan(conn):
    """Without the mail indexes (ix_mail_market_time: migration 17), a house's sale mail is read whole: the check
    must say so."""
    conn.execute("DROP INDEX ix_mail_market_time")
    conn.execute("DROP INDEX ix_mail_item")
    try:
        res = plans.plan_check(conn, ignore_small=False)
        bad = {r["name"]: r["full_scans"] for r in res if r["full_scans"]}
        assert bad == {"your sale deposits at a house": ["auction_mail"], "your recent sales at a house": ["auction_mail"],
                       "your purchases of items": ["auction_mail"]}
    finally:
        conn.execute("CREATE INDEX ix_mail_market_time ON auction_mail (market_id, kind, occurred_at)")
        conn.execute("CREATE INDEX ix_mail_item ON auction_mail (item_id, kind, occurred_at)")


def test_aliases_resolve_to_tables():
    assert plans.aliases("SELECT * FROM auction_observation o JOIN ingest_batch b USING (batch_id)") == {
        "auction_observation": "auction_observation", "o": "auction_observation", "ingest_batch": "ingest_batch",
        "b": "ingest_batch"}
    assert plans.full_scans(["SCAN o", "SCAN t USING COVERING INDEX ix", "SEARCH x USING INDEX i (a=?)"]) == ["o"]


def test_small_tables_are_not_reported_on_a_real_database(conn):
    """With statistics saying a big table is still small, reading it whole is SQLite's right choice."""
    conn.execute("DROP INDEX ix_mail_market_time")
    conn.execute("DROP INDEX ix_mail_item")
    try:
        conn.execute("ANALYZE")
        conn.execute("INSERT OR REPLACE INTO sqlite_stat1 VALUES ('auction_mail', NULL, '120')")
        conn.execute("ANALYZE sqlite_schema")
        assert [r for r in plans.plan_check(conn, ignore_small=False) if r["full_scans"]]     # scans, but...
        assert not [r for r in plans.plan_check(conn) if r["full_scans"]]                     # ...of 120 rows: fine
    finally:
        conn.execute("CREATE INDEX ix_mail_market_time ON auction_mail (market_id, kind, occurred_at)")
        conn.execute("CREATE INDEX ix_mail_item ON auction_mail (item_id, kind, occurred_at)")
        conn.execute("DELETE FROM sqlite_stat1")
        conn.execute("ANALYZE sqlite_schema")
