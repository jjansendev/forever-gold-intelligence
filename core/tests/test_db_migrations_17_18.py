"""Migrations 17 (db_slow_query + ix_mail_market_time, additive) and 18 (one loot_table_entry row per key, not
additive: it deletes repeated rows, so it waits for the pre-migration backup)."""
from __future__ import annotations

import logging
import sqlite3

import pytest

from goldintel import backup
from goldintel.db import repository as R
from goldintel.db.repository import MigrationBlocked, SQLiteRepository


def _as_version_16(path) -> None:
    """A database as version 16 of the code left it: no steps 17/18, repeats allowed in loot_table_entry."""
    R._MIGRATED.clear()
    SQLiteRepository(str(path)).close()
    c = sqlite3.connect(path)
    c.executescript("""
        DROP INDEX IF EXISTS ux_loot_entry; DROP INDEX IF EXISTS ix_mail_market_time; DROP TABLE IF EXISTS db_slow_query;
        DELETE FROM schema_migrations WHERE version >= 17; PRAGMA user_version = 0;""")
    c.close()
    R._MIGRATED.clear()


def _loot(c, rows):
    c.executemany("INSERT INTO loot_table_entry (npc_id, object_id, item_id, drop_rate, sample_size, source) "
                  "VALUES (?,?,?,?,?,?)", rows)
    c.commit()


def test_17_is_additive_and_18_is_not():
    assert 17 in R.ADDITIVE_STEPS and 18 not in R.ADDITIVE_STEPS
    assert R.LATEST_VERSION >= 18


def test_old_database_gets_both_steps_and_repeats_are_removed(tmp_path, caplog):
    db = tmp_path / "gi.db"
    _as_version_16(db)
    c = sqlite3.connect(db)
    _loot(c, [(10, None, 2589, 0.1, 5, "everloot:rate=drops/loot_windows"),     # rowid 1: older repeat
              (10, None, 2589, 0.2, 9, "everloot:rate=drops/loot_windows"),     # rowid 2: the newest, kept
              (10, None, 2589, 0.5, 4, "addon:your-loot"),                      # another source: its own row
              (None, 77, 2589, 0.3, 3, "addon:your-loot"),                      # an object, not the npc
              (None, 77, 2589, 0.4, 6, "addon:your-loot")])                     # repeat of the object row
    c.close()
    before = SQLiteRepository.__new__(SQLiteRepository)
    before.conn = sqlite3.connect(db)
    assert [s for s in R.SQLiteRepository.destructive_pending(before) if s.startswith("18:")]
    assert not [s for s in R.SQLiteRepository.destructive_pending(before) if s.startswith("17:")]
    before.conn.close()
    with caplog.at_level(logging.INFO, logger="goldintel.db"):
        repo = SQLiteRepository(str(db))
    rows = repo.query("SELECT rowid, npc_id, object_id, drop_rate, source FROM loot_table_entry ORDER BY rowid")
    assert [(r["npc_id"], r["object_id"], r["drop_rate"]) for r in rows] == [(10, None, 0.2), (10, None, 0.5), (None, 77, 0.4)]
    assert caplog.text.count("removing repeated loot_table_entry row") == 2      # each removed row is logged
    assert "2 repeated loot_table_entry row(s) removed" in caplog.text
    idx = {r["name"] for r in repo.query("SELECT name FROM sqlite_master WHERE type='index'")}
    assert {"ux_loot_entry", "ix_mail_market_time"} <= idx
    assert repo.one("SELECT 1 x FROM sqlite_master WHERE name='db_slow_query'")
    assert [r["version"] for r in repo.query("SELECT version FROM schema_migrations WHERE version IN (17, 18)")] == [17, 18]
    with pytest.raises(sqlite3.IntegrityError):                                    # a repeat is impossible now
        _loot(repo.conn, [(10, None, 2589, 0.9, 1, "addon:your-loot")])
    repo.conn.rollback()
    repo.close()
    backups = backup.list_backups(str(db))
    assert any(b["reason"] == "pre-migrate" for b in backups)                      # the copy taken before


def test_18_waits_for_a_backup(tmp_path, monkeypatch):
    db = tmp_path / "gi.db"
    _as_version_16(db)
    monkeypatch.setattr(backup, "before_migrate", lambda repo: {"state": "skipped", "reason": "low_disk"})
    monkeypatch.setattr(backup, "unprotected_migrate_allowed", lambda path: False)
    with pytest.raises(MigrationBlocked, match="18: loot_table_entry"):
        SQLiteRepository(str(db))
    c = sqlite3.connect(db)                                                       # nothing was changed
    assert not c.execute("SELECT 1 FROM sqlite_master WHERE name='ux_loot_entry'").fetchone()
    assert not c.execute("SELECT 1 FROM schema_migrations WHERE version >= 17").fetchone()
    c.close()


def test_the_two_writers_keep_working(tmp_path):
    """sources/community.save_drop_rates and the addon import (companion/importer.py) delete before they insert."""
    from goldintel.sources.community import save_drop_rates
    repo = SQLiteRepository(str(tmp_path / "gi.db"))
    rates = [{"itemId": 2589, "kills": 10, "rate": 0.25, "sourceNpcId": 10},
             {"itemId": 2589, "kills": 12, "rate": 0.3, "sourceNpcId": 10},            # the same key twice in one list
             {"itemId": 2592, "kills": 8, "rate": 0.1, "sourceObjectId": 77}]
    assert save_drop_rates(repo, rates) == 3
    assert save_drop_rates(repo, rates) == 3                                         # again: replaced, not added
    repo.commit()
    rows = repo.query("SELECT npc_id, object_id, item_id, drop_rate FROM loot_table_entry ORDER BY item_id")
    assert [(r["npc_id"], r["object_id"], r["item_id"], r["drop_rate"]) for r in rows] == [(10, None, 2589, 0.3),
                                                                                            (None, 77, 2592, 0.1)]
    for _ in range(2):                                                               # importer.py's statements
        repo.conn.execute("DELETE FROM loot_table_entry WHERE npc_id=? AND source='addon:your-loot'", (10,))
        for iid, rate in ((2589, 0.5), (2590, 0.2)):
            repo.conn.execute("""INSERT INTO loot_table_entry (npc_id, item_id, drop_rate, sample_size, source, verification,
                                 avg_quantity) VALUES (?,?,?,?,?,?,?)""", (10, iid, rate, 4, "addon:your-loot", "observed", 1.0))
        repo.commit()
    assert repo.one("SELECT COUNT(*) n FROM loot_table_entry WHERE source='addon:your-loot'")["n"] == 2
    repo.close()


def test_mail_index_serves_one_house_over_time(tmp_path):
    repo = SQLiteRepository(str(tmp_path / "gi.db"))
    plan = " ".join(r[3] for r in repo.conn.execute(
        "EXPLAIN QUERY PLAN SELECT item_id, occurred_at, quantity, gross FROM auction_mail WHERE kind='sale' "
        "AND market_id=? AND occurred_at>=? AND quantity>0 AND gross>0", ("m", 0)))
    assert "ix_mail_market_time" in plan
    repo.close()
