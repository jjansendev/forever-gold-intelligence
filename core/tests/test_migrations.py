"""Numbered migrations, backup hook, atomic rebuilds with *_old recovery (GI-022, GI-089, GI-055, GI-030;
P2-09, P2-10). Includes the replay of every historical schema.sql in git history."""
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

from goldintel.db import repository as R
from goldintel.db.repository import LATEST_VERSION, SQLiteRepository

ROOT = Path(__file__).resolve().parents[2]
SCHEMA = "core/goldintel/db/schema.sql"


def shape(path):
    c = sqlite3.connect(path)
    out = {}
    for (name,) in c.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"):
        out[name] = [r[1] for r in c.execute(f"PRAGMA table_info({name})")]
    out["_indexes"] = sorted(r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='index' AND name NOT LIKE 'sqlite_autoindex%'"))
    c.close()
    return out


def versions(path):
    c = sqlite3.connect(path)
    v = [r[0] for r in c.execute("SELECT version FROM schema_migrations ORDER BY version")]
    c.close()
    return v


def _reset(path):
    R._MIGRATED.clear()
    return SQLiteRepository(path)


def test_fresh_database_records_every_step(tmp_path):
    repo = _reset(tmp_path / "f.db")
    assert versions(tmp_path / "f.db")[-1] == LATEST_VERSION
    assert {6, 7, 8, 9} <= set(versions(tmp_path / "f.db"))
    repo.migrate()                                                 # idempotent
    assert versions(tmp_path / "f.db").count(LATEST_VERSION) == 1


def _git_schema_versions():
    try:
        out = subprocess.run(["git", "-C", str(ROOT), "log", "--format=%H", "--", SCHEMA], capture_output=True,
                             text=True, timeout=60, check=True).stdout.split()
    except Exception:  # noqa: BLE001 - no git / not a clone
        return []
    return out


def _is_shallow_clone() -> bool:
    """A shallow checkout (actions/checkout's default fetch-depth 1) holds one schema.sql, not the history
    this replay needs (GB-172): skip with a reason instead of failing on `assert 1 >= 30`."""
    try:
        out = subprocess.run(["git", "-C", str(ROOT), "rev-parse", "--is-shallow-repository"], capture_output=True,
                             text=True, timeout=60, check=True).stdout.strip()
    except Exception:  # noqa: BLE001 - no git / not a clone (the other skip covers it)
        return False
    return out == "true"


@pytest.mark.skipif(not _git_schema_versions(), reason="needs the git history")
@pytest.mark.skipif(_is_shallow_clone(), reason="shallow git clone: the historical schema.sql versions are not "
                                                 "fetched (use a full clone, e.g. actions/checkout fetch-depth: 0)")
def test_every_historical_schema_migrates_to_the_current_shape(tmp_path):
    """The audit's replay (32 historical schema.sql versions): each one, created empty with a little data
    in the tables these migrations rebuild, opens with the current code and ends in the exact shape
    of a fresh database (tables, column order, indexes), with the data kept."""
    want = shape(_reset(tmp_path / "fresh.db").path)
    commits = _git_schema_versions()
    assert len(commits) >= 30
    for i, h in enumerate(commits):
        sql = subprocess.run(["git", "-C", str(ROOT), "show", f"{h}:{SCHEMA}"], capture_output=True, text=True,
                             encoding="utf-8", timeout=60).stdout
        p = tmp_path / f"v{i}.db"
        c = sqlite3.connect(p)
        c.executescript(sql)
        cols = {r[1] for r in c.execute("PRAGMA table_info(character)")}
        if cols:
            c.execute("INSERT INTO character (name, region) VALUES ('Old', 'us')")
        if {r[1] for r in c.execute("PRAGMA table_info(addon_diagnostic)")}:
            for _ in range(3):
                c.execute("INSERT INTO addon_diagnostic (character_id, check_name, ok, observed_at) VALUES (NULL, 'x', 1, 1)")
        c.commit()
        c.close()
        _reset(p).close()
        got = shape(p)
        assert got == want, f"schema.sql at {h[:8]} migrates to a different shape"
        c = sqlite3.connect(p)
        if cols:
            assert c.execute("SELECT name, realm FROM character").fetchall() == [("Old", "")]
        assert c.execute("SELECT COUNT(*) FROM addon_diagnostic").fetchone()[0] in (0, 1)
        c.close()


def test_addon_diagnostic_duplicates_are_removed(tmp_path):
    p = tmp_path / "d.db"
    repo = _reset(p)
    repo.conn.execute("DROP INDEX ux_addon_diagnostic")
    for t in (1, 2, 3):
        repo.conn.execute("INSERT INTO addon_diagnostic VALUES (NULL, 'auctionScan', 1, NULL, 'b', ?)", (t,))
    repo.conn.execute("DELETE FROM schema_migrations WHERE version >= 7")
    repo.conn.commit()
    repo.close()
    repo = _reset(p)
    rows = repo.query("SELECT observed_at FROM addon_diagnostic")
    assert rows == [{"observed_at": 3}]                            # the newest kept
    repo.set_diagnostic(None, "auctionScan", True, None, "b", 4)
    assert repo.one("SELECT COUNT(*) n FROM addon_diagnostic")["n"] == 1


def _old_character_db(p):
    """A database from before migration 8: character UNIQUE(name, region), no guid/realm."""
    repo = _reset(p)
    c = repo.conn
    c.execute("PRAGMA foreign_keys = OFF")
    c.executescript("""
        DROP INDEX IF EXISTS ux_character_guid;
        CREATE TABLE character_x (
            character_id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, region TEXT NOT NULL,
            faction TEXT, class TEXT, race TEXT, level INTEGER,
            home_market_id TEXT REFERENCES market(market_id), UNIQUE (name, region));
        DROP TABLE character;
        ALTER TABLE character_x RENAME TO character;
        INSERT INTO character (character_id, name, region, level) VALUES (5, 'Grukk', 'us', 40), (9, 'Alt', 'us', 1);
        INSERT INTO gold_snapshot VALUES (5, 1000, 777, 'addon');
        DELETE FROM schema_migrations WHERE version >= 8;""")
    c.commit()
    repo.close()


def test_character_migration_keeps_ids_and_references(tmp_path):
    p = tmp_path / "c.db"
    _old_character_db(p)
    repo = _reset(p)
    assert [r[1] for r in repo.conn.execute("PRAGMA table_info(character)")][-2:] == ["guid", "realm"]
    assert repo.query("SELECT character_id, name, realm FROM character ORDER BY character_id") == [
        {"character_id": 5, "name": "Grukk", "realm": ""}, {"character_id": 9, "name": "Alt", "realm": ""}]
    assert repo.one("SELECT copper FROM gold_snapshot WHERE character_id=5")["copper"] == 777
    assert repo.conn.execute("PRAGMA foreign_key_check").fetchall() == []
    assert repo.conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    nid = repo.upsert_character("New", "us")
    assert nid > 9                                                  # AUTOINCREMENT sequence kept
    assert repo.upsert_character("Grukk", "us", guid="Player-1-AAAA", realm="Home") == 5   # claims the old row


def test_backup_is_taken_before_migrating_an_older_database(tmp_path):
    from goldintel import backup
    p = tmp_path / "b.db"
    _old_character_db(p)
    _reset(p).close()
    made = backup.list_backups(str(p))
    assert len(made) == 1                                           # a copy before the schema changed
    _reset(p).close()                                               # up to date: no further copy
    assert len(backup.list_backups(str(p))) == 1


def test_missing_backup_module_does_not_stop_migration(tmp_path, monkeypatch):
    p = tmp_path / "nb.db"
    _old_character_db(p)
    monkeypatch.setitem(sys.modules, "goldintel.backup", None)     # import fails
    _reset(p).close()
    assert versions(p)[-1] == LATEST_VERSION


def test_interrupted_rebuild_is_recovered(tmp_path):
    """GI-089: an older version renamed inventory_snapshot to *_old, then crashed before copying back."""
    p = tmp_path / "r.db"
    repo = _reset(p)
    cid = repo.upsert_character("A", "us")
    repo.replace_inventory(cid, "bags", {1: 5, 2: 7}, 1000)
    repo.conn.commit()
    repo.conn.execute("ALTER TABLE inventory_snapshot RENAME TO inventory_snapshot_old")
    repo.conn.commit()
    repo.close()
    repo = _reset(p)                                                # the crash case: only *_old exists
    assert repo.one("SELECT COUNT(*) n FROM inventory_snapshot")["n"] == 2
    assert not repo.one("SELECT 1 FROM sqlite_master WHERE name='inventory_snapshot_old'")
    # the other crash point: new (empty) table created, rows still in *_old
    repo.conn.execute("CREATE TABLE inventory_snapshot_old AS SELECT * FROM inventory_snapshot")
    repo.conn.execute("DELETE FROM inventory_snapshot")
    repo.conn.commit()
    repo.close()
    repo = _reset(p)
    assert repo.one("SELECT COUNT(*) n FROM inventory_snapshot")["n"] == 2


def test_legacy_rebuild_is_one_transaction(tmp_path, monkeypatch):
    """The v5 inventory rebuild now copies by column name inside BEGIN..COMMIT: a failure half-way
    leaves the old table as it was."""
    p = tmp_path / "t.db"
    repo = _reset(p)
    cid = repo.upsert_character("A", "us")
    c = repo.conn
    c.execute("PRAGMA foreign_keys = OFF")
    c.executescript(f"""
        DROP TABLE inventory_snapshot;
        CREATE TABLE inventory_snapshot (character_id INTEGER NOT NULL, location TEXT NOT NULL CHECK (location IN ('bags','bank')),
            item_id INTEGER NOT NULL, quantity INTEGER NOT NULL, observed_at INTEGER NOT NULL,
            PRIMARY KEY (character_id, location, item_id, observed_at));
        INSERT INTO inventory_snapshot VALUES ({cid}, 'bags', 1, 5, 1000);""")
    c.commit()
    repo.close()

    real = SQLiteRepository._rebuild_table

    def failing(self, table, ddl, after=()):
        return real(self, table, ddl, after=("SELECT no_such_function()",))
    monkeypatch.setattr(SQLiteRepository, "_rebuild_table", failing)
    with pytest.raises(sqlite3.OperationalError):
        _reset(p)
    c = sqlite3.connect(p)
    assert "'auctions'" not in c.execute("SELECT sql FROM sqlite_master WHERE name='inventory_snapshot'").fetchone()[0]
    assert c.execute("SELECT COUNT(*) FROM inventory_snapshot").fetchone()[0] == 1
    assert not c.execute("SELECT 1 FROM sqlite_master WHERE name LIKE 'inventory_snapshot_%'").fetchone()
    c.close()
    monkeypatch.undo()
    repo = _reset(p)
    assert repo.one("SELECT quantity FROM inventory_snapshot")["quantity"] == 5
    assert "'auctions'" in repo.one("SELECT sql FROM sqlite_master WHERE name='inventory_snapshot'")["sql"]
