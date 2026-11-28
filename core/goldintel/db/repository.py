"""Repository: SQLiteRepository and the `Repository` protocol. Many engines and API handlers also run
SQLite SQL directly through `repo.query` / `repo.conn` (GI-058: the protocol alone isn't the boundary)."""
from __future__ import annotations

import os
import re
import sqlite3
import time
from importlib import resources
from pathlib import Path
from typing import Iterable, Protocol

from ..markets import Market
from ..models import SOURCE_RELIABILITY, BatchResult, ObservationIn, Rejection
from .app_repo import AppRepoMixin

SCHEMA_VERSION = 6          # baseline; numbered steps (MIGRATIONS, below) continue from here
ADDED_COLUMNS = [("loot_table_entry", "avg_quantity", "REAL"),
                 ("ingest_batch", "demand_prev", "INTEGER"),   # (v1, no longer used)
                 ("ingest_batch", "demand2_prev", "INTEGER"),
                 ("recipe_catalog", "cooldown_ms", "INTEGER"),  # transmutes, Mooncloth...
                 ("catalog_item", "quality", "INTEGER"), ("catalog_item", "item_level", "INTEGER"),
                 ("catalog_item", "class_id", "INTEGER"), ("catalog_item", "subclass_id", "INTEGER"),  # market/demand.py: paired batch, -1 = none
                 ("content_event", "recurs", "TEXT"),          # events.py: None, 'weekly:<weekday>' or 'dmf'
                 # gear stats from Forever's client data (recipes.json.gz "gear" export; gear/upgrades.py)
                 ("catalog_item", "inv_type", "INTEGER"), ("catalog_item", "allow_class", "INTEGER"),
                 ("catalog_item", "req_level", "INTEGER"), ("catalog_item", "armor", "INTEGER"),
                 ("catalog_item", "stats", "TEXT"), ("catalog_item", "dmg_min", "REAL"),
                 ("catalog_item", "dmg_max", "REAL"), ("catalog_item", "speed_ms", "INTEGER"),
                 ("catalog_item", "random_stats", "INTEGER"),
                 ("market", "realm", "TEXT")]                   # per-realm markets (markets.py; off by default)



def _schema_ddl(sql: str, table: str) -> str:
    """The CREATE TABLE statement of `table` in schema.sql (the one shape every database ends up with)."""
    m = re.search(rf"CREATE TABLE IF NOT EXISTS {table} \((.*?)\n\);", sql, re.S)
    if not m:
        raise RuntimeError(f"schema.sql has no table {table}")
    return m.group(0)


def _m7_addon_diagnostic_unique(repo, sql: str) -> None:
    """GI-055: addon_diagnostic's key (character_id, check_name) had NULL ids, so every import added
    every check again. Keep the newest row per check; one row per (character or account, check)."""
    c = repo.conn
    c.execute("BEGIN IMMEDIATE")
    c.execute("DELETE FROM addon_diagnostic WHERE rowid NOT IN (SELECT MAX(rowid) FROM addon_diagnostic "
              "GROUP BY IFNULL(character_id, 0), check_name)")
    c.execute("CREATE UNIQUE INDEX IF NOT EXISTS ux_addon_diagnostic ON addon_diagnostic "
              "(IFNULL(character_id, 0), check_name)")
    c.commit()


def _m8_character_identity(repo, sql: str) -> None:
    """GI-030: characters were unique by (name, region): two characters of the same name on two realms
    merged. Add the game's GUID and the realm; unique by (name, region, realm) and by GUID.
    Existing rows keep their ids (realm '' = recorded before realms were kept)."""
    c = repo.conn
    cols = {r[1] for r in c.execute("PRAGMA table_info(character)")}
    ddl = (c.execute("SELECT sql FROM sqlite_master WHERE name='character'").fetchone() or [""])[0]
    if "guid" not in cols or "realm" not in cols or "UNIQUE (name, region, realm)" not in ddl:
        repo._rebuild_table("character", _schema_ddl(sql, "character"))
    c.execute("CREATE UNIQUE INDEX IF NOT EXISTS ux_character_guid ON character (guid) WHERE guid IS NOT NULL")
    c.commit()


def _m9_own_auction_unit(repo, sql: str) -> None:
    """GI-031: the addon now sends the unit price of each of your auctions explicitly."""
    c = repo.conn
    if "unit_price" not in {r[1] for r in c.execute("PRAGMA table_info(own_auction)")}:
        c.execute("ALTER TABLE own_auction ADD COLUMN unit_price INTEGER")
    c.commit()


MIGRATIONS = [
    (7, "addon_diagnostic: one row per check", _m7_addon_diagnostic_unique),
    (8, "character: guid + realm identity", _m8_character_identity),
    (9, "own_auction: explicit unit price", _m9_own_auction_unit),
]
LATEST_VERSION = max(v for v, *_ in MIGRATIONS)

# Tables up to this many raw rows get the narrow dedup index during migration (a second or two).
# Bigger old-layout tables are rebuilt only by Settings → Compact (maintenance.compact_database);
# until then the app adds a plain ix_obs_batch_ref(batch_id, auction_ref) in the background at start
# (ensure_batch_ref_index), so lookups by (snapshot, auction id) are index probes on every layout (GI-019).
INLINE_REBUILD_ROWS = 300_000
BATCH_REF_INDEXES = ("ux_obs_batch_ref", "ix_obs_batch_ref")

# Bump when migrate() changes in a way schema.sql, ADDED_COLUMNS and MIGRATIONS don't show: the stamp
# (below) then no longer matches and every database is migrated once more.
MIGRATE_REV = "2026-11-28.1"
_OLD_UNIQUE = "sqlite_autoindex_auction_observation_1"

_MEM_IDS = __import__("itertools").count(1)
# Databases this process has already brought up to date. Each web request gets its own connection;
# re-running the schema and seed inserts on every one took a write lock, so a page could wait up to
# a minute behind a background job that was writing (rollups, Blizzard sync, imports).
_MIGRATED: set = set()
_MIGRATE_LOCK = __import__("threading").Lock()


def now_ms() -> int:
    return int(time.time() * 1000)


class Repository(Protocol):
    def upsert_market(self, m: Market) -> None: ...
    def add_market_alias(self, source: str, external_id: str, market_id: str, verified: bool) -> None: ...
    def resolve_market_alias(self, source: str, external_id: str) -> str | None: ...
    def get_market(self, market_id: str) -> Market | None: ...
    def batch_exists(self, content_sha256: str) -> int | None: ...
    def write_batch(self, *, source: str, content_sha256: str, market_id: str, observed_at: int,
                    complete: bool, observations: Iterable[ObservationIn],
                    rejections: list[Rejection], note: str | None = None, scope: str = "all") -> BatchResult: ...
    def observations(self, market_id: str, item_key: str, since: int, until: int) -> list[dict]: ...
    def save_price_daily(self, row: dict) -> None: ...
    def price_daily(self, market_id: str, item_key: str, day_from: int, day_to: int) -> list[dict]: ...
    def add_quality_issue(self, kind: str, detail: str, market_id: str | None = None,
                          item_key: str | None = None, day: int | None = None) -> None: ...


# ── write-lock watchdog ─────────────────────────────────────────────────────────
# SQLite allows one writer at a time: a connection that writes and doesn't commit locks every other
# writer out (imports, syncs, the cart fail with "database is locked" after 60 s). The watchdog logs
# who has held a write open for long, with the statement that started it, so the log names the culprit.
import threading as _threading
import weakref as _weakref

_OPEN = _weakref.WeakSet()


def _make_private(path: str) -> None:
    """chmod 600 a database file this process just created (SQLite creates it with the umask, usually 644)."""
    try:
        if not os.path.exists(path):
            open(path, "ab").close()
        os.chmod(path, 0o600)
    except OSError:
        pass
_WRITE_WORDS = ("INSERT", "UPDATE", "DELETE", "REPLACE", "CREATE", "DROP", "ALTER", "BEGIN")
LOCK_WARN_S = 45


def _watch(repo) -> None:
    repo._wstart = None                        # (monotonic start, thread name, statement)
    ref = _weakref.ref(repo)

    def trace(sql: str) -> None:
        r = ref()
        if r is None:
            return
        head = sql.lstrip()[:8].upper()
        if head.startswith(_WRITE_WORDS):
            if r._wstart is None:
                r._wstart = (time.monotonic(), _threading.current_thread().name, " ".join(sql.split())[:160])
            elif r._wstart[2].upper().startswith("BEGIN") and not head.startswith("BEGIN"):
                r._wstart = (r._wstart[0], r._wstart[1], " ".join(sql.split())[:160])   # name the real write
        elif head.startswith(("COMMIT", "ROLLBACK")):
            r._wstart = None
    try:
        repo.conn.set_trace_callback(trace)
    except Exception:  # noqa: BLE001
        return
    _OPEN.add(repo)


def lock_holders(min_s: float = LOCK_WARN_S) -> list[dict]:
    out = []
    for r in list(_OPEN):
        w = getattr(r, "_wstart", None)
        try:
            open_tx = r.conn.in_transaction
        except Exception:  # noqa: BLE001 - closed
            continue
        if not open_tx:
            r._wstart = None
            continue
        if w and time.monotonic() - w[0] >= min_s:
            out.append({"seconds": round(time.monotonic() - w[0]), "thread": w[1], "statement": w[2]})
    return out


def start_lock_watchdog(log, every_s: float = 15) -> None:
    seen: set = set()

    def loop() -> None:
        while True:
            time.sleep(every_s)
            for h in lock_holders():
                key = (h["thread"], h["statement"])
                if key in seen and h["seconds"] % 300 > every_s:
                    continue
                seen.add(key)
                log.warning("database write held open %ss by thread %s, started by: %s",
                            h["seconds"], h["thread"], h["statement"])
    _threading.Thread(target=loop, name="goldintel-lockwatch", daemon=True).start()


class SQLiteRepository(AppRepoMixin):
    def __init__(self, path: str | Path = ":memory:") -> None:
        self.path = str(path)
        # Cache identity: the file for on-disk databases (shared by all threads), unique for in-memory ones.
        self.cache_id = self.path if self.path != ":memory:" else f"mem:{next(_MEM_IDS)}"
        new_file = self.path != ":memory:" and not self.path.startswith("file:") and not os.path.exists(self.path)
        self.conn = sqlite3.connect(str(path), timeout=60)
        if new_file:
            _make_private(self.path)            # your sales, gold and characters: owner-only (GI-086)
        self.conn.row_factory = sqlite3.Row
        if self.path != ":memory:":
            _watch(self)
        # Background jobs (Blizzard catch-up, rollups, demand, addon imports) take turns writing; wait
        # for a turn rather than failing with "database is locked".
        self.conn.execute("PRAGMA busy_timeout = 60000")
        self.conn.execute("PRAGMA foreign_keys = ON")
        if str(path) != ":memory:":
            self.conn.execute("PRAGMA journal_mode = WAL")
            # WAL + NORMAL is still crash-safe (a power cut can lose only the last commit, never corrupt);
            # a larger page cache and memory-mapped reads make the big observation table quicker to scan.
            self.conn.execute("PRAGMA synchronous = NORMAL")
            self.conn.execute("PRAGMA cache_size = -65536")          # 64 MB
            self.conn.execute("PRAGMA mmap_size = 268435456")        # 256 MB
            self.conn.execute("PRAGMA temp_store = MEMORY")
        if self.path == ":memory:":
            self.migrate()
        else:
            st = Path(self.path).stat()
            key = f"{Path(self.path).resolve()}:{st.st_ino}:{st.st_dev}"      # a re-created file is a new database
            if key not in _MIGRATED:
                with _MIGRATE_LOCK:
                    if key not in _MIGRATED:
                        if self.schema_is_current():
                            self._seed_if_missing()     # reads only, unless a built-in row is missing (GI-021)
                        else:
                            self.migrate()
                        _MIGRATED.add(key)

    # ── schema ──────────────────────────────────────────────────────────────
    def migrate(self) -> None:
        try:                                             # GI-020/GI-022: a copy before the schema changes
            from .. import backup as _bk
            _bk.before_migrate(self)
        except (ImportError, AttributeError) as e:
            import logging
            logging.getLogger("goldintel.db").warning("no backup before migrating %s: %s", self.path, e)
        sql = resources.files("goldintel.db").joinpath("schema.sql").read_text(encoding="utf-8")
        c = self.conn
        if c.in_transaction:
            c.commit()
        self._recover_rebuilds(sql)                     # a rebuild interrupted by an older version (GI-089)
        c.executescript(sql)
        from ..world_maps import seed as seed_maps
        seed_maps(c)
        # Retail's static item data has Retail vendor prices (Thornstone Sledgehammer 27g vs 1.94g on
        # Forever): never trusted. Forever's client data / the addon fill the real ones.
        c.execute("UPDATE item SET vendor_sell=NULL WHERE source='blizzard_static_retail' "
                  "AND verification!='confirmed' AND vendor_sell IS NOT NULL "
                  "AND item_id NOT IN (SELECT item_id FROM catalog_item WHERE sell IS NOT NULL)")
        c.commit()
        inv_sql = (c.execute("SELECT sql FROM sqlite_master WHERE name='inventory_snapshot'").fetchone() or [""])[0]
        if inv_sql and "'auctions'" not in inv_sql:    # v5: your own auctions are an inventory location
            self._rebuild_table("inventory_snapshot", _schema_ddl(sql, "inventory_snapshot"))
        pa_sql = (c.execute("SELECT sql FROM sqlite_master WHERE name='price_alert'").fetchone() or [""])[0]
        if pa_sql and "pct_under_median" not in pa_sql:   # v7: alerts on % under the median and on low supply
            self._rebuild_table("price_alert", _schema_ddl(sql, "price_alert"))
        if not c.execute("SELECT 1 FROM sqlite_master WHERE name='ux_quality_issue_day'").fetchone():
            # v6: one row per issue/item/day (rollup re-runs used to add the same issue again each time)
            c.executescript("""
                BEGIN;
                DELETE FROM data_quality_issue WHERE day IS NOT NULL AND issue_id NOT IN (
                    SELECT MAX(issue_id) FROM data_quality_issue WHERE day IS NOT NULL
                    GROUP BY kind, market_id, item_key, day);
                CREATE UNIQUE INDEX ux_quality_issue_day
                    ON data_quality_issue (kind, market_id, item_key, day) WHERE day IS NOT NULL;
                COMMIT;""")
        for table, col, decl in ADDED_COLUMNS:          # columns added after a table first shipped
            have = {r[1] for r in c.execute(f"PRAGMA table_info({table})")}
            if col not in have:
                c.execute(f"ALTER TABLE {table} ADD COLUMN {col} {decl}")
        if not self.observation_index_is_old():
            c.execute("CREATE UNIQUE INDEX IF NOT EXISTS ux_obs_batch_ref ON auction_observation (batch_id, auction_ref)")
            c.execute("DROP INDEX IF EXISTS ix_obs_batch")
            c.execute("DROP INDEX IF EXISTS ix_obs_batch_ref")
        else:
            lo, hi = c.execute("SELECT MIN(obs_id), MAX(obs_id) FROM auction_observation").fetchone()
            if hi is None or hi - lo < INLINE_REBUILD_ROWS:
                self.rebuild_observation_index()
        cur = c.execute("SELECT MAX(version) FROM schema_migrations").fetchone()[0]
        if cur is None or cur < SCHEMA_VERSION:
            c.execute("INSERT OR IGNORE INTO schema_migrations VALUES (?, ?)", (SCHEMA_VERSION, now_ms()))
        c.commit()
        self._apply_numbered(sql)
        self.seed_professions()
        from ..events import seed as seed_events
        seed_events(self, now_ms())
        self.stamp_schema(sql)

    # ── "already migrated" across processes (GI-021 / DB-002) ──────────────────
    # A new process (the in-game data file's build, the CLI) used to run the whole migration, which needs
    # the write lock: behind a long write it failed after 60 s. Now migrate() ends by writing a stamp into
    # PRAGMA user_version: a hash of this code's schema (schema.sql, added columns, numbered steps,
    # MIGRATE_REV) and of the database's schema cookie (PRAGMA schema_version, which SQLite changes on
    # every CREATE/ALTER/DROP). Opening a database whose stamp matches only reads. Any schema change made
    # since (another version, a hand edit, a restore) changes the cookie, and the next open migrates.
    @staticmethod
    def _schema_sql() -> str:
        return resources.files("goldintel.db").joinpath("schema.sql").read_text(encoding="utf-8")

    @classmethod
    def _code_hash(cls, sql: str | None = None) -> str:
        import hashlib
        h = hashlib.sha256()
        for part in (sql if sql is not None else cls._schema_sql(), repr(ADDED_COLUMNS),
                     repr([(v, n) for v, n, _ in MIGRATIONS]), MIGRATE_REV, str(SCHEMA_VERSION)):
            h.update(part.encode("utf-8") + b"\0")
        return h.hexdigest()

    def _expected_stamp(self, sql: str | None = None) -> int:
        import zlib
        cookie = self.conn.execute("PRAGMA schema_version").fetchone()[0]
        return (zlib.crc32(f"{self._code_hash(sql)}|{cookie}".encode()) & 0x7FFFFFFF) or 1

    def stamp_schema(self, sql: str | None = None) -> None:
        """Record that this database is migrated for this code at its current schema (a header write)."""
        if self.conn.in_transaction:
            self.conn.commit()
        self.conn.execute(f"PRAGMA user_version = {self._expected_stamp(sql)}")

    def schema_is_current(self) -> bool:
        """True when migrate() has nothing to do: reads two header fields, never needs the write lock."""
        try:
            uv = self.conn.execute("PRAGMA user_version").fetchone()[0]
            return bool(uv) and uv == self._expected_stamp()
        except sqlite3.DatabaseError:
            return False

    def _seed_if_missing(self) -> None:
        """The seeds of migrate(), read first: they write only when a built-in row is missing (e.g. you
        deleted a built-in event: it comes back on the next start, as it always did)."""
        c = self.conn
        from ..world_maps import CLASSIC_MAPS, seed as seed_maps
        have = {r[0] for r in c.execute("SELECT map_id FROM map_name")}
        if any(m not in have for m in CLASSIC_MAPS):
            seed_maps(c)
        from .app_repo import PROFESSIONS
        have = {r[0] for r in c.execute("SELECT profession_id FROM profession")}
        if any(i not in have for i, _n, _k in PROFESSIONS):
            self.seed_professions()
        from ..events import BUILT_IN, seed as seed_events
        have = {r[0] for r in c.execute("SELECT key FROM content_event WHERE key IS NOT NULL")}
        if any(e["key"] not in have for e in BUILT_IN):
            seed_events(self, now_ms())
        if c.execute("SELECT 1 FROM item WHERE source='blizzard_static_retail' AND verification!='confirmed' "
                     "AND vendor_sell IS NOT NULL AND item_id NOT IN (SELECT item_id FROM catalog_item "
                     "WHERE sell IS NOT NULL) LIMIT 1").fetchone():
            c.execute("UPDATE item SET vendor_sell=NULL WHERE source='blizzard_static_retail' "
                      "AND verification!='confirmed' AND vendor_sell IS NOT NULL "
                      "AND item_id NOT IN (SELECT item_id FROM catalog_item WHERE sell IS NOT NULL)")
            c.commit()

    # ── (batch_id, auction_ref) lookups on old layouts (GI-019 / DB-001) ─────────
    def has_batch_ref_index(self) -> bool:
        q = ",".join("?" * len(BATCH_REF_INDEXES))
        return self.conn.execute(f"SELECT 1 FROM sqlite_master WHERE type='index' AND tbl_name='auction_observation' "
                                 f"AND name IN ({q})", BATCH_REF_INDEXES).fetchone() is not None

    def ensure_batch_ref_index(self) -> dict:
        """An old-layout table (wide UNIQUE constraint, only ix_obs_batch) gets a plain index on
        (batch_id, auction_ref): one CREATE INDEX (about 25 B per row; on 5.4 M rows seconds to a minute,
        readers keep working, writers wait) instead of the table copy Compact does. ix_obs_batch is
        dropped afterwards (the new index covers it). The stamp is renewed so other processes keep
        opening without a write. Safe to call any time; nothing to do on the narrow layout."""
        if self.has_batch_ref_index():
            return {"created": False, "reason": "present"}
        t0 = time.time()
        c = self.conn
        if c.in_transaction:
            c.commit()
        was_current = self.schema_is_current()
        c.execute("BEGIN IMMEDIATE")
        try:
            c.execute("CREATE INDEX IF NOT EXISTS ix_obs_batch_ref ON auction_observation (batch_id, auction_ref)")
            c.execute("DROP INDEX IF EXISTS ix_obs_batch")
            c.commit()
        except BaseException:
            c.rollback()
            raise
        if c.execute("SELECT 1 FROM sqlite_master WHERE name='sqlite_stat1'").fetchone():
            try:                                          # statistics for the new index (sampled: quick)
                c.execute("PRAGMA analysis_limit = 1000")
                c.execute("ANALYZE ix_obs_batch_ref")
                c.commit()
            except sqlite3.DatabaseError:
                pass
        if was_current:
            self.stamp_schema()
        return {"created": True, "seconds": round(time.time() - t0, 1)}

    # ── numbered migrations (GI-022) ───────────────────────────────────────────
    # Each step is idempotent (it checks the database before changing it), runs in its own transaction
    # and is recorded in schema_migrations. Version 6 is the baseline: every older layout is brought to
    # it by the checks above (all historical schema.sql versions replay to the current shape).
    def _apply_numbered(self, sql: str) -> list[int]:
        c = self.conn
        done = {r[0] for r in c.execute("SELECT version FROM schema_migrations")}
        applied = []
        for version, name, step in MIGRATIONS:
            if version in done:
                continue
            step(self, sql)
            if c.in_transaction:
                c.commit()
            c.execute("INSERT OR IGNORE INTO schema_migrations VALUES (?, ?)", (version, now_ms()))
            c.commit()
            applied.append(version)
        return applied

    def _rebuild_table(self, table: str, new_ddl: str, after: tuple[str, ...] = ()) -> int:
        """Replace `table` by `new_ddl` (same name), copying the columns both have, by name, in ONE
        transaction: a crash leaves the old table untouched (GI-089). Foreign keys are switched off
        while the table is swapped (other tables reference it by name) and checked before COMMIT."""
        c = self.conn
        if c.in_transaction:
            c.commit()
        fk = c.execute("PRAGMA foreign_keys").fetchone()[0]
        c.execute("PRAGMA foreign_keys = OFF")
        tmp = f"{table}_rebuild"
        try:
            c.execute("BEGIN IMMEDIATE")
            old_cols = [r[1] for r in c.execute(f"PRAGMA table_info({table})")]
            seq = c.execute("SELECT seq FROM sqlite_sequence WHERE name=?", (table,)).fetchone() \
                if c.execute("SELECT 1 FROM sqlite_master WHERE name='sqlite_sequence'").fetchone() else None
            c.execute(f"DROP TABLE IF EXISTS {tmp}")
            ddl = re.sub(r"^\s*CREATE TABLE (IF NOT EXISTS )?\w+", f"CREATE TABLE {tmp}", new_ddl, count=1)
            c.execute(ddl)
            new_cols = [r[1] for r in c.execute(f"PRAGMA table_info({tmp})")]
            cols = ", ".join(x for x in old_cols if x in new_cols)
            n = c.execute(f"INSERT INTO {tmp} ({cols}) SELECT {cols} FROM {table}").rowcount
            c.execute(f"DROP TABLE {table}")
            c.execute(f"ALTER TABLE {tmp} RENAME TO {table}")
            if seq:
                c.execute("UPDATE sqlite_sequence SET seq=MAX(seq, ?) WHERE name=?", (seq[0], table))
            for s in after:
                c.execute(s)
            bad = c.execute("PRAGMA foreign_key_check").fetchall()
            if bad and fk:
                raise sqlite3.IntegrityError(f"rebuild of {table} would break {len(bad)} reference(s)")
            c.commit()
        except BaseException:
            c.rollback()
            raise
        finally:
            c.execute(f"PRAGMA foreign_keys = {'ON' if fk else 'OFF'}")
        return n

    def _recover_rebuilds(self, sql: str) -> None:
        """Older versions rebuilt tables in autocommit (RENAME to *_old, CREATE, copy, DROP): a crash in
        between left the rows in *_old for good. Put them back before anything else touches the table."""
        c = self.conn
        names = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        for table in ("inventory_snapshot", "price_alert", "character"):
            old = f"{table}_old"
            if old not in names:
                continue
            import logging
            logging.getLogger("goldintel.db").warning("recovering %s from an interrupted rebuild (%s)", table, old)
            fk = c.execute("PRAGMA foreign_keys").fetchone()[0]
            c.execute("PRAGMA foreign_keys = OFF")
            try:
                c.execute("BEGIN IMMEDIATE")
                if table not in names:
                    c.execute(f"ALTER TABLE {old} RENAME TO {table}")
                else:
                    a = [r[1] for r in c.execute(f"PRAGMA table_info({old})")]
                    b = {r[1] for r in c.execute(f"PRAGMA table_info({table})")}
                    cols = ", ".join(x for x in a if x in b)
                    c.execute(f"INSERT OR IGNORE INTO {table} ({cols}) SELECT {cols} FROM {old}")
                    c.execute(f"DROP TABLE {old}")
                c.commit()
            except BaseException:
                c.rollback()
                raise
            finally:
                c.execute(f"PRAGMA foreign_keys = {'ON' if fk else 'OFF'}")

    def observation_index_is_old(self) -> bool:
        """True while auction_observation still has the wide UNIQUE(source, market_id, auction_ref,
        observed_at) constraint (databases created before the narrow dedup index)."""
        return self.conn.execute("SELECT 1 FROM sqlite_master WHERE type='index' AND name=?",
                                 (_OLD_UNIQUE,)).fetchone() is not None

    def rebuild_observation_index(self) -> dict:
        """Replace auction_observation's wide unique constraint (~70 B per row: two text ids, the
        auction id and the time) and ix_obs_batch by one index ux_obs_batch_ref(batch_id, auction_ref)
        (~25 B per row). SQLite can't drop a table constraint, so the table is copied (same rows, same
        obs_id) in ONE transaction: it completes or leaves the database exactly as it was. Readers keep
        working (WAL); writers wait. Needs free disk of about twice the table's size meanwhile.
        (batch_id, auction_ref) is already unique under the old constraint: a batch has one source,
        market and time.)"""
        if not self.observation_index_is_old():
            return {"rebuilt": False, "reason": "already narrow"}
        import re
        t0 = time.time()
        c = self.conn
        c.commit()
        cols = ", ".join(r[1] for r in c.execute("PRAGMA table_info(auction_observation)"))
        seq = (c.execute("SELECT seq FROM sqlite_sequence WHERE name='auction_observation'").fetchone() or [0])[0]
        ddl = c.execute("SELECT sql FROM sqlite_master WHERE name='auction_observation'").fetchone()[0]
        new_ddl = re.sub(r",\s*UNIQUE\s*\(\s*source\s*,\s*market_id\s*,\s*auction_ref\s*,\s*observed_at\s*\)", "", ddl)
        new_ddl = new_ddl.replace("auction_observation", "auction_observation_new", 1)
        if "UNIQUE" in new_ddl.upper():
            raise RuntimeError("unexpected auction_observation layout; not rebuilding")
        try:
            c.execute("BEGIN IMMEDIATE")
            c.execute("DROP TABLE IF EXISTS auction_observation_new")
            c.execute(new_ddl)
            n = c.execute(f"INSERT INTO auction_observation_new ({cols}) SELECT {cols} FROM auction_observation "
                          f"ORDER BY obs_id").rowcount
            c.execute("DROP TABLE auction_observation")
            c.execute("ALTER TABLE auction_observation_new RENAME TO auction_observation")
            c.execute("UPDATE sqlite_sequence SET seq=MAX(seq, ?) WHERE name='auction_observation'", (seq,))
            c.execute("CREATE INDEX IF NOT EXISTS ix_obs_item_time ON auction_observation (market_id, item_key, observed_at)")
            c.execute("CREATE UNIQUE INDEX ux_obs_batch_ref ON auction_observation (batch_id, auction_ref)")
            c.commit()
        except BaseException:
            c.rollback()
            raise
        return {"rebuilt": True, "rows": n, "seconds": round(time.time() - t0, 1)}

    def commit(self) -> None:
        self.conn.commit()

    def close(self) -> None:
        self.conn.close()

    # ── markets ─────────────────────────────────────────────────────────────
    def upsert_market(self, m: Market) -> None:
        self.conn.execute(
            """INSERT INTO market (market_id, region, ruleset, faction, house_type, provisional, note, realm)
               VALUES (?,?,?,?,?,?,?,?)
               ON CONFLICT(market_id) DO UPDATE SET ruleset=excluded.ruleset, faction=excluded.faction,
                 house_type=excluded.house_type, provisional=excluded.provisional, note=excluded.note,
                 realm=excluded.realm""",
            (m.market_id, m.region, m.ruleset, m.faction, m.house_type, int(m.provisional), m.note,
             getattr(m, "realm", None)),
        )
        self.conn.commit()

    def get_market(self, market_id: str) -> Market | None:
        r = self.conn.execute("SELECT * FROM market WHERE market_id=?", (market_id,)).fetchone()
        if not r:
            return None
        return Market(r["market_id"], r["region"], r["ruleset"], r["faction"], r["house_type"],
                      bool(r["provisional"]), r["note"], r["realm"] if "realm" in r.keys() else None)

    def add_market_alias(self, source: str, external_id: str, market_id: str, verified: bool) -> None:
        self.conn.execute(
            """INSERT INTO market_alias (source, external_id, market_id, verified) VALUES (?,?,?,?)
               ON CONFLICT(source, external_id) DO UPDATE SET market_id=excluded.market_id,
                 verified=excluded.verified""",
            (source, external_id, market_id, int(verified)),
        )
        self.conn.commit()

    def resolve_market_alias(self, source: str, external_id: str) -> str | None:
        r = self.conn.execute("SELECT market_id FROM market_alias WHERE source=? AND external_id=?",
                              (source, external_id)).fetchone()
        return r[0] if r else None

    # ── ingestion ───────────────────────────────────────────────────────────
    def batch_exists(self, content_sha256: str) -> int | None:
        r = self.conn.execute("SELECT batch_id FROM ingest_batch WHERE content_sha256=?",
                              (content_sha256,)).fetchone()
        return r[0] if r else None

    def write_batch(self, *, source: str, content_sha256: str, market_id: str, observed_at: int,
                    complete: bool, observations: Iterable[ObservationIn],
                    rejections: list[Rejection], note: str | None = None, scope: str = "all") -> BatchResult:
        """Persist one batch atomically. Row-level duplicates (same source, market, auction_ref,
        observed_at) are ignored and counted."""
        conf = SOURCE_RELIABILITY.get(source, 0.3)
        with self.conn:  # single transaction
            cur = self.conn.execute(
                """INSERT INTO ingest_batch (source, content_sha256, market_id, observed_at, ingested_at,
                       complete, scope, status, note) VALUES (?,?,?,?,?,?,?,?,?)""",
                (source, content_sha256, market_id, observed_at, now_ms(), int(complete), scope,
                 "ok" if complete else "partial", note),
            )
            batch_id = cur.lastrowid
            rows = [
                (batch_id, source, market_id, o.item_key, o.item_id, o.item_level, o.auction_ref,
                 o.quantity, o.unit_buyout, o.stack_buyout, o.bid, o.time_left, o.listing_count,
                 observed_at, conf)
                for o in observations
            ]
            n_rows = len(rows)
            # Another batch of the same source, market and time (the same snapshot imported again under a
            # different payload hash, or a merged house): its listings are not stored twice. Within the
            # batch, ux_obs_batch_ref ignores repeats.
            same = [r[0] for r in self.conn.execute(
                "SELECT batch_id FROM ingest_batch WHERE source=? AND market_id=? AND observed_at=? AND batch_id<>?",
                (source, market_id, observed_at, batch_id))]
            if same and rows:
                q = ",".join("?" * len(same))
                seen = {r[0] for r in self.conn.execute(
                    f"SELECT auction_ref FROM auction_observation WHERE batch_id IN ({q})", same)}
                if seen:
                    rows = [r for r in rows if r[6] not in seen]
            before = self.conn.total_changes
            self._insert_ignore(rows)
            accepted = self.conn.total_changes - before
            dup = n_rows - accepted
            self.conn.executemany("INSERT INTO ingest_rejection (batch_id, row_ref, reason) VALUES (?,?,?)",
                                  [(batch_id, r.row_ref, r.reason) for r in rejections])
            status = "ok" if complete else "partial"
            if accepted == 0 and n_rows:
                status = "partial"
            self.conn.execute(
                """UPDATE ingest_batch SET rows_accepted=?, rows_rejected=?, rows_duplicate=?, status=?
                   WHERE batch_id=?""", (accepted, len(rejections), dup, status, batch_id))
        return BatchResult(batch_id, accepted, len(rejections), dup, False, status, rejections)

    def _insert_ignore(self, rows: list[tuple]) -> None:
        self.conn.executemany(
            """INSERT OR IGNORE INTO auction_observation (batch_id, source, market_id, item_key, item_id,
                 item_level, auction_ref, quantity, unit_buyout, stack_buyout, bid, time_left,
                 listing_count, observed_at, confidence) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            rows,
        )

    def observations(self, market_id: str, item_key: str, since: int, until: int) -> list[dict]:
        cur = self.conn.execute(
            """SELECT source, observed_at, quantity, unit_buyout, listing_count, confidence, batch_id
               FROM auction_observation WHERE market_id=? AND item_key=? AND observed_at>=? AND observed_at<?
               ORDER BY observed_at""", (market_id, item_key, since, until))
        return [dict(r) for r in cur.fetchall()]

    def latest_snapshot_time(self, market_id: str, item_key: str, until: int) -> int | None:
        r = self.conn.execute(
            "SELECT MAX(observed_at) FROM auction_observation WHERE market_id=? AND item_key=? AND observed_at<=?",
            (market_id, item_key, until)).fetchone()
        return r[0]

    def latest_batch_time(self, market_id: str, until: int) -> tuple[int, str] | None:
        """Most recent complete batch for a market (any scope)."""
        r = self.conn.execute(
            """SELECT observed_at, source FROM ingest_batch WHERE market_id=? AND observed_at<=? AND complete=1
               ORDER BY observed_at DESC LIMIT 1""", (market_id, until)).fetchone()
        return (r[0], r[1]) if r else None

    def newer_complete_scan_without_item(self, market_id: str, item_key: str, last_seen: int, until: int) -> int | None:
        """A complete scan newer than `last_seen`, of the same source and scope as the batch that last
        contained the item, which did NOT contain it. Returns its timestamp (=> item likely sold out)."""
        r = self.conn.execute(
            """SELECT b.source, b.scope FROM auction_observation o JOIN ingest_batch b USING (batch_id)
               WHERE o.market_id=? AND o.item_key=? AND o.observed_at=? LIMIT 1""",
            (market_id, item_key, last_seen)).fetchone()
        if not r or r["scope"] == "item-list":
            return None
        r2 = self.conn.execute(
            """SELECT b.observed_at FROM ingest_batch b WHERE b.market_id=? AND b.source=? AND b.scope=?
               AND b.complete=1 AND b.observed_at>? AND b.observed_at<=?
               ORDER BY b.observed_at DESC LIMIT 1""",
            (market_id, r["source"], r["scope"], last_seen, until)).fetchone()
        # No "and the item isn't in it" check needed: `last_seen` is the item's newest observation, so a
        # newer batch can't contain it. (That check scanned every row of the batch: seconds per page.)
        return r2[0] if r2 else None

    # ── derived ─────────────────────────────────────────────────────────────
    def save_price_daily(self, row: dict) -> None:
        cols = ", ".join(row)
        ph = ", ".join("?" for _ in row)
        upd = ", ".join(f"{k}=excluded.{k}" for k in row if k not in ("market_id", "item_key", "day"))
        self.conn.execute(
            f"INSERT INTO price_daily ({cols}) VALUES ({ph}) "
            f"ON CONFLICT(market_id, item_key, day) DO UPDATE SET {upd}", tuple(row.values()))
        # commit in groups of 200 (each commit is a disk sync; a big rollup did tens of thousands),
        # still short enough that pages never wait long for the write lock
        # (refresh_rollups sets batch mode and commits at the end; single rollups commit straight away)
        self._pd_pending = getattr(self, "_pd_pending", 0) + 1
        if not getattr(self, "pd_batch", False) or self._pd_pending >= 200:
            self.conn.commit()
            self._pd_pending = 0

    def price_daily(self, market_id: str, item_key: str, day_from: int, day_to: int) -> list[dict]:
        cur = self.conn.execute(
            "SELECT * FROM price_daily WHERE market_id=? AND item_key=? AND day BETWEEN ? AND ? ORDER BY day",
            (market_id, item_key, day_from, day_to))
        return [dict(r) for r in cur.fetchall()]

    def add_quality_issue(self, kind: str, detail: str, market_id: str | None = None,
                          item_key: str | None = None, day: int | None = None) -> None:
        self.conn.execute(
            "INSERT INTO data_quality_issue (kind, market_id, item_key, day, detail, created_at) VALUES (?,?,?,?,?,?) "
            "ON CONFLICT (kind, market_id, item_key, day) WHERE day IS NOT NULL "
            "DO UPDATE SET detail=excluded.detail, created_at=excluded.created_at",
            (kind, market_id, item_key, day, detail, now_ms()))
        self.conn.commit()

    def quality_issues(self, kind: str | None = None) -> list[dict]:
        q = "SELECT * FROM data_quality_issue" + (" WHERE kind=?" if kind else "") + " ORDER BY issue_id"
        return [dict(r) for r in self.conn.execute(q, (kind,) if kind else ()).fetchall()]
