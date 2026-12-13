"""0.26.0: on the user's 8.4 GB database the Desk build sat in prefetch.churn_removed for over 30 minutes. Its
per-scan read (one full addon scan's rows) could be planned through ix_obs_item_time (market_id, item_key,
observed_at), which reads the house's whole time range for every scan. With market_id / observed_at kept out of
index choice it can only use the batch index, whatever statistics the database has."""

from goldintel.db.repository import SQLiteRepository

SQL = ("SELECT item_key, quantity, unit_buyout, listing_count FROM auction_observation "
       "WHERE batch_id=? AND +market_id=? AND +observed_at BETWEEN ? AND ?")


def _plan(conn) -> str:
    return " ".join(r[-1] for r in conn.execute("EXPLAIN QUERY PLAN " + SQL, (1, "m", 0, 1)))


def test_the_per_scan_read_uses_the_batch_index_even_with_misleading_statistics(tmp_path):
    repo = SQLiteRepository(str(tmp_path / "p.db"))
    conn = repo.conn
    assert "ux_obs_batch_ref" in _plan(conn)
    # statistics that make the batch index look terrible and the item/time index look perfect
    conn.execute("ANALYZE")
    conn.execute("DELETE FROM sqlite_stat1 WHERE tbl='auction_observation'")
    conn.executemany("INSERT INTO sqlite_stat1 (tbl, idx, stat) VALUES ('auction_observation', ?, ?)",
                     [("ux_obs_batch_ref", "50000000 5000000 1"), ("ix_obs_item_time", "50000000 2 2 1")])
    conn.commit()
    conn.execute("ANALYZE sqlite_master")              # reload the statistics
    plan = _plan(conn)
    assert "ux_obs_batch_ref" in plan and "ix_obs_item_time" not in plan, plan


def test_prefetch_uses_that_exact_read():
    import inspect
    from goldintel.market import prefetch
    src = inspect.getsource(prefetch.HousePrefetch.churn_removed)
    assert "WHERE batch_id=? AND +market_id=? AND +observed_at BETWEEN ? AND ?" in src
