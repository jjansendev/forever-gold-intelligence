"""Services: markets, watchlist, price and deal alerts, own sync, change counters (split out of services.py, GI-057). Part of the Services facade."""
from __future__ import annotations

from typing import cast


from ._common import ServicesPart


class SettingsMixin(ServicesPart):
    def own_sync_status(self) -> dict:
        from ..sources.own_sync import decide
        return {**decide(self.repo, self.clock()), "last": self.repo.get_setting("own_sync.last")}

    # ── user data and change counters (SQL moved from the api/server.py handlers, GI-057) ──────────────
    # Reads and writes only: the handler keeps the write lock / retry (App.write_lock, App._user_write) and
    # the commit, exactly as before.
    def markets(self) -> list[dict]:
        return self.repo.query("SELECT * FROM market ORDER BY market_id")

    def price_alerts(self) -> list[dict]:
        # the item's name and quality too: the Intel list showed the raw key (TAB-APPA-012)
        rows = self.repo.query("SELECT a.*, i.name, i.quality FROM price_alert a "
                               "LEFT JOIN item i ON i.item_id = CAST(a.item_key AS INTEGER) "
                               "ORDER BY a.created_at DESC")
        # freshness: an alert only fires on a live price (flipping/engine.check_alerts); say whether it has one now
        now = self.clock()
        for r in rows:
            try:
                pv = self.h.live_price(r["market_id"], r["item_key"], now)
                r["data_live"], r["data_observed_at"] = bool(pv.is_live), pv.observed_at
            except Exception:  # noqa: BLE001 - a missing price is "not live", never an error on the list
                r["data_live"], r["data_observed_at"] = False, None
        return rows

    def newest_snapshot_at(self, market_id: str) -> int | None:
        """The newest complete non-auctionhouse.fyi snapshot of a house (hour-of-day trust)."""
        last = self.repo.one("SELECT MAX(observed_at) t FROM ingest_batch WHERE market_id=? AND complete=1 "
                             "AND source!='ahfyi'", (market_id,))
        return last["t"] if last else None

    def page_fingerprint(self) -> dict | None:
        """What the API's page cache keys on: new batches, rollups, gold, farming, recipes, trainers, and the stamp
        of the last third-party sales import (sources/external_read.STAMP), also when another process imported."""
        return self.repo.one("""SELECT (SELECT IFNULL(MAX(batch_id),0) FROM ingest_batch WHERE source!='ahfyi') b,
                                 (SELECT value FROM user_setting WHERE key='rollup_version') p,
                                 (SELECT IFNULL(MAX(tx_id),0) FROM gold_transaction) t,
                                 (SELECT IFNULL(MAX(session_id),0) FROM farming_session) f,
                                 (SELECT COUNT(*) FROM recipe) r,
                                 (SELECT IFNULL(MAX(observed_at),0) FROM gold_snapshot) g,
                                 (SELECT value FROM user_setting WHERE key='hub.recipes_sha') k,
                                 (SELECT IFNULL(MAX(observed_at),0) FROM trainer_service) tr,
                                 (SELECT value FROM user_setting WHERE key='external_sales.stamp') xs""")

    def version_counters(self) -> dict | None:
        """The cheap counters /api/version derives the dashboard's `game` and `market` fingerprints from."""
        return self.repo.one(
            """SELECT (SELECT IFNULL(MAX(tx_id),0) FROM gold_transaction) t,
                      (SELECT IFNULL(MAX(session_id),0) FROM farming_session) f,
                      (SELECT COUNT(*) FROM character) c,
                      (SELECT COUNT(*) FROM recipe) r,
                      (SELECT IFNULL(MAX(observed_at),0) FROM gold_snapshot) g,
                      (SELECT IFNULL(MAX(batch_id),0) FROM ingest_batch WHERE source='addon') a,
                      (SELECT IFNULL(MAX(batch_id),0) FROM ingest_batch WHERE source!='ahfyi') b,
                      (SELECT value FROM user_setting WHERE key='rollup_version') p""")

    def watchlist_rows(self) -> list[dict]:
        return self.repo.query("SELECT * FROM watchlist ORDER BY created_at DESC")

    def add_watch(self, market_id: str, item_key: str, created_at: int) -> None:
        self.repo.conn.execute("INSERT OR REPLACE INTO watchlist (market_id, item_key, created_at) VALUES (?,?,?)",
                               (market_id, item_key, created_at))

    def delete_watch(self, market_id: str, item_key: str) -> int:
        return self.repo.conn.execute("DELETE FROM watchlist WHERE market_id=? AND item_key=?",
                                      (market_id, item_key)).rowcount

    def add_price_alert(self, market_id: str, item_key: str, direction: str, threshold: int, created_at: int) -> None:
        self.repo.conn.execute("INSERT INTO price_alert (market_id, item_key, direction, threshold, created_at) "
                               "VALUES (?,?,?,?,?)", (market_id, item_key, direction, threshold, created_at))

    def delete_price_alert(self, alert_id: int) -> None:
        self.repo.conn.execute("DELETE FROM price_alert WHERE alert_id=?", (alert_id,))

    def deal_alerts(self, limit: int) -> dict:
        """The newest `limit` deals and how many are unseen in all (not just in the window, GB-116)."""
        rows = self.repo.query(f"SELECT * FROM deal_alert ORDER BY created_at DESC LIMIT {int(limit)}")
        n = cast(dict, self.repo.one("SELECT COUNT(*) n FROM deal_alert WHERE seen_at IS NULL"))["n"]   # COUNT: always a row
        return {"deals": rows, "unseen": n}

    def mark_deals_seen(self, keys: list[str] | None, clock, shown: int) -> None:
        """Mark seen (at clock()) the deals with these keys (at most 1000), or without keys the newest `shown`."""
        if keys is None:
            self.repo.conn.execute(
                "UPDATE deal_alert SET seen_at=? WHERE seen_at IS NULL AND alert_key IN "
                f"(SELECT alert_key FROM deal_alert ORDER BY created_at DESC LIMIT {int(shown)})", (clock(),))
            return
        for i in range(0, min(len(keys), 1000), 400):
            part = keys[i:i + 400]
            self.repo.conn.execute(f"UPDATE deal_alert SET seen_at=? WHERE seen_at IS NULL AND alert_key IN "
                                   f"({','.join('?' * len(part))})", (clock(), *part))

    def add_test_deal(self, now: int):
        return self.repo.conn.execute(
            "INSERT OR REPLACE INTO deal_alert (alert_key, kind, title, detail, created_at) "
            "VALUES ('test','test','Test alert','Notifications from Gold Intel are working.',?)", (now,))
