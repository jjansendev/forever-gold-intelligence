"""DB repro: _rebuild_table runs PRAGMA foreign_key_check over the WHOLE database, so one orphan row in an
unrelated table (here an ingest_rejection of a deleted batch) makes migration 8 fail on every start."""
import sys, os, tempfile, sqlite3
sys.path.insert(0, "/home/claude/bughunt/src/core")
from goldintel.db import repository as R
from goldintel import backup
backup.before_migrate = lambda repo: None          # no backup copy for this small repro
d = tempfile.mkdtemp(dir=os.path.dirname(os.path.abspath(__file__))); p = os.path.join(d, "old.db")
R.SQLiteRepository(p).close()
c = sqlite3.connect(p); c.execute("PRAGMA foreign_keys = OFF")
c.executescript("""
    DROP INDEX IF EXISTS ux_character_guid;
    CREATE TABLE character_x (character_id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, region TEXT NOT NULL,
        faction TEXT, class TEXT, race TEXT, level INTEGER, home_market_id TEXT REFERENCES market(market_id), UNIQUE (name, region));
    DROP TABLE character; ALTER TABLE character_x RENAME TO character;
    INSERT INTO character (character_id, name, region) VALUES (5, 'Grukk', 'us');
    INSERT INTO ingest_rejection VALUES (424242, 'row1', 'bad price');   -- orphan: batch 424242 doesn't exist
    DELETE FROM schema_migrations WHERE version >= 8; PRAGMA user_version = 0;""")
c.commit(); c.close()
R._MIGRATED.clear()
for attempt in (1, 2):
    try:
        R._MIGRATED.clear(); R.SQLiteRepository(p); print(f"start {attempt}: opened")
    except Exception as e:
        print(f"start {attempt}: {type(e).__name__}: {e}")
