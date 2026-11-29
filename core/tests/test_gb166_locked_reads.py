"""GB-166 (APP-I2): the historical "database is locked" unhandled errors on GET /api/version, /api/status
and /api/overview came from services() -> SQLiteRepository() opening a connection (schema check /
migration on open) while another connection held the write lock. Reproduction of that scenario on the
current code: a writer holds the lock (BEGIN IMMEDIATE, uncommitted) and a "fresh process" (the
migrated-files cache cleared) opens a request connection and answers those three GETs, quickly and
without waiting for the writer."""
import sqlite3
import threading
import time

from goldintel.api.server import App
from goldintel.db import repository
from goldintel.db.repository import SQLiteRepository


def test_reads_answer_while_another_connection_holds_the_write_lock(tmp_path):
    db = str(tmp_path / "locked.db")
    SQLiteRepository(db).close()                       # a migrated database on disk
    holder = sqlite3.connect(db, timeout=1, isolation_level=None)
    holder.execute("BEGIN IMMEDIATE")
    holder.execute("INSERT OR REPLACE INTO user_setting (key, value) VALUES ('gb166', '1')")
    repository._MIGRATED.clear()                       # as a new process: the schema check runs on open
    out, errs = {}, []

    def reads():
        try:
            app = App(db)
            for path in ("/api/version", "/api/status", "/api/overview"):
                t0 = time.monotonic()
                app.dispatch("GET", path, {}, b"")
                out[path] = time.monotonic() - t0
            app.release_thread()
        except Exception as e:  # noqa: BLE001
            errs.append(repr(e))

    th = threading.Thread(target=reads, daemon=True)
    th.start()
    th.join(20)
    try:
        assert not th.is_alive(), "a read waited for the writer (would end in 'database is locked')"
        assert not errs, errs
        assert set(out) == {"/api/version", "/api/status", "/api/overview"}
    finally:
        holder.execute("ROLLBACK")
        holder.close()
