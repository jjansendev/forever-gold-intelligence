"""Repository: SQLiteRepository and the `Repository` protocol. Many engines and API handlers also run
SQLite SQL directly through `repo.query` / `repo.conn` (GI-058: the protocol alone isn't the boundary)."""
from __future__ import annotations

import os
import re
import sqlite3
import time
from importlib import resources
from pathlib import Path
from collections import Counter
from typing import Iterable, Protocol

from ..markets import Market
from ..market.prefetch import NOT_COVERED as _NOT_COVERED
from ..models import SOURCE_RELIABILITY, BatchResult, ObservationIn, Rejection, exact_row
from . import refcache, seeds
from .app_repo import AppRepoMixin
from .health import JOURNAL_SIZE_LIMIT, TimedConnection, supports_strict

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



def schema_text() -> str:
    """schema.sql as this SQLite can run it (S4). Tables created from 2026-12 on are STRICT (SQLite enforces each
    column's type); SQLite before 3.37 doesn't know the keyword, so there they are created as ordinary tables."""
    sql = resources.files("goldintel.db").joinpath("schema.sql").read_text(encoding="utf-8")
    return sql if supports_strict() else strip_strict(sql)


def strip_strict(sql: str) -> str:
    return re.sub(r"\n\)\s*STRICT\s*;", "\n);", sql)


def _schema_ddl(sql: str, table: str) -> str:
    """The CREATE TABLE statement of `table` in schema.sql (the one shape every database ends up with)."""
    m = re.search(rf"CREATE TABLE IF NOT EXISTS {table} \((.*?)\n\)(?: STRICT)?;", sql, re.S)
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


# GB-099 / DB-901: tables nothing reads. demand v1 (demand_daily, demand_repo_daily) was emptied on every
# maintenance pass and is dropped; crafting_session, market_recommendation and loot_event were never
# written by any version: dropped only when empty (a row there came from something we don't know about,
# so it is kept and logged). farm_location stays: loot_table_entry and farming_session reference it.
# Write-only tables that stay, on purpose: vendor (parent of vendor_price's foreign key), ingest_rejection
# (the record of every rejected row: shown on Settings -> Data quality), recipe_difficulty_obs (in-game
# skill colours observed per skill: evidence kept for checking the recipe bands).
UNUSED_TABLES_ALWAYS = ("demand_daily", "demand_repo_daily")
UNUSED_TABLES_IF_EMPTY = ("crafting_session", "market_recommendation", "loot_event")


def _m10_drop_unused_tables(repo, sql: str) -> None:
    c = repo.conn
    names = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    c.execute("BEGIN IMMEDIATE")
    for t in UNUSED_TABLES_ALWAYS:
        if t in names:
            c.execute(f"DROP TABLE {t}")
    for t in UNUSED_TABLES_IF_EMPTY:
        if t in names:
            if c.execute(f"SELECT 1 FROM {t} LIMIT 1").fetchone():
                import logging
                logging.getLogger("goldintel.db").warning("table %s has rows although nothing writes it: kept", t)
                continue
            c.execute(f"DROP TABLE {t}")
    c.commit()


# GI-112: display names from outside the app are stored as plain text since this version (models.clean_name at
# every import). Names stored before keep their WoW markup until this step cleans them, once, in place; only
# rows whose name has a '|' or a control character change (a backup is taken first, as for every step).
PLAIN_NAME_TABLES = ("item", "catalog_item", "recipe", "recipe_catalog", "vendor", "npc_level", "world_position")


def _m11_plain_names(repo, sql: str) -> None:
    from ..models import clean_name
    c = repo.conn
    names = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    c.execute("BEGIN IMMEDIATE")
    for t in PLAIN_NAME_TABLES:
        if t not in names or "name" not in {r[1] for r in c.execute(f"PRAGMA table_info({t})")}:
            continue
        rows = c.execute(f"SELECT rowid, name FROM {t} WHERE instr(name, '|') > 0 OR name GLOB ?",
                         ("*[" + "".join(chr(i) for i in range(1, 32)) + "]*",)).fetchall()
        c.executemany(f"UPDATE {t} SET name=? WHERE rowid=?", [(clean_name(n), rid) for rid, n in rows])
    c.commit()


def _m12_disenchant_tracker(repo, sql: str) -> None:
    """Disenchant Tracker: de_event (one row per disenchant the addon recorded) and de_mat (the
    materials it gave). Additive: new tables only, nothing existing is rewritten."""
    c = repo.conn
    c.execute("BEGIN IMMEDIATE")
    c.execute(_schema_ddl(sql, "de_event"))
    c.execute("CREATE INDEX IF NOT EXISTS ix_de_event_time ON de_event (occurred_at)")
    c.execute(_schema_ddl(sql, "de_mat"))
    c.commit()


def _m13_community_sales(repo, sql: str) -> None:
    """Shared sales: community_sales (pooled sales of users who share theirs). Additive: a new table only."""
    c = repo.conn
    c.execute("BEGIN IMMEDIATE")
    c.execute(_schema_ddl(sql, "community_sales"))
    c.commit()


def _m14_opportunity_snapshot(repo, sql: str) -> None:
    """The Opportunities board's stored copy. Additive: a new table only."""
    c = repo.conn
    c.execute("BEGIN IMMEDIATE")
    c.execute(_schema_ddl(sql, "opportunity_snapshot"))
    c.commit()


def _m15_trade_prediction(repo, sql: str) -> None:
    """Predicted against actual: trade_prediction. Additive: a new table only."""
    c = repo.conn
    c.execute("BEGIN IMMEDIATE")
    c.execute(_schema_ddl(sql, "trade_prediction"))
    c.commit()


def _m16_community_scan(repo, sql: str) -> None:
    """Gap scans pooled by other players: community_scan. Additive: a new table only."""
    c = repo.conn
    c.execute("BEGIN IMMEDIATE")
    c.execute(_schema_ddl(sql, "community_scan"))
    c.commit()


def _m17_db_health(repo, sql: str) -> None:
    """Database health (D2/S1): db_slow_query (STRICT) for the slow-query log, and ix_mail_market_time for one
    house's mail over a time window (2.34 -> 0.36 ms on 60k mails). Additive: a new table and an index."""
    c = repo.conn
    c.execute("BEGIN IMMEDIATE")
    c.execute(_schema_ddl(sql, "db_slow_query"))
    c.execute("CREATE INDEX IF NOT EXISTS ix_mail_market_time ON auction_mail (market_id, kind, occurred_at)")
    c.commit()


LOOT_KEY = "COALESCE(npc_id,-1), COALESCE(object_id,-1), item_id, source"


def _m19_house_audit(repo, sql: str) -> None:
    """Blizzard house mapping (docs/HOUSE_MAPPING.md): house_audit (every evidence observation and decision) and
    house_merge_backup (rows a merge replaced, for an exact undo), both STRICT. Additive: two new tables and
    their indexes."""
    c = repo.conn
    c.execute("BEGIN IMMEDIATE")
    c.execute(_schema_ddl(sql, "house_audit"))
    c.execute(_schema_ddl(sql, "house_merge_backup"))
    c.execute("CREATE INDEX IF NOT EXISTS ix_house_audit_pair ON house_audit (house, market_id, kind, at)")
    c.execute("CREATE UNIQUE INDEX IF NOT EXISTS ux_house_audit_evidence ON house_audit (market_id, house, scan_at) "
              "WHERE kind='evidence'")
    c.execute("CREATE INDEX IF NOT EXISTS ix_house_merge_backup_audit ON house_merge_backup (audit_id, tbl)")
    c.commit()


def _m18_loot_entry_unique(repo, sql: str) -> None:
    """S2: one loot_table_entry row per (npc or object, item, source). Its two writers (sources/community.py,
    companion/importer.py) delete before they insert, so repeats came only from older versions or concurrent
    runs. Repeated rows are removed (the newest, highest rowid, is kept; each removed row is logged), then the
    unique index makes a repeat impossible. NOT additive: it deletes rows, so it waits for the pre-migration
    backup (backup.before_migrate) like every such step."""
    import logging
    lg = logging.getLogger("goldintel.db")
    c = repo.conn
    c.execute("BEGIN IMMEDIATE")
    try:
        gone = c.execute(f"""SELECT rowid, npc_id, object_id, item_id, source, drop_rate, sample_size FROM loot_table_entry
                             WHERE rowid NOT IN (SELECT MAX(rowid) FROM loot_table_entry GROUP BY {LOOT_KEY})
                             ORDER BY rowid""").fetchall()
        for r in gone:
            lg.info("migration 18: removing repeated loot_table_entry row %s (npc %s, object %s, item %s, source %s, "
                    "rate %s, sample %s); the newest row of that key is kept", *tuple(r))
        if gone:
            c.execute(f"DELETE FROM loot_table_entry WHERE rowid NOT IN "
                      f"(SELECT MAX(rowid) FROM loot_table_entry GROUP BY {LOOT_KEY})")
            lg.warning("migration 18: %d repeated loot_table_entry row(s) removed (listed above)", len(gone))
        c.execute(f"CREATE UNIQUE INDEX IF NOT EXISTS ux_loot_entry ON loot_table_entry ({LOOT_KEY})")
        c.commit()
    except BaseException:
        c.rollback()
        raise


def _m20_action_time(repo, sql: str) -> None:
    """The time model (timing.py, docs/TIME_MODEL.md): action_time (STRICT), the times of your own posts, buys,
    mail takes, AH visits and craft batches. Additive: a new table only."""
    c = repo.conn
    c.execute("BEGIN IMMEDIATE")
    c.execute(_schema_ddl(sql, "action_time"))
    c.commit()


def _m21_prediction_confidence(repo, sql: str) -> None:
    """Confidence calibration (services/calibration.py, docs/CONFIDENCE_CALIBRATION.md): trade_prediction.conf
    (the confidence the cart line carried when it was added; NULL when it carried none, never 0) and
    trade_prediction.conf_basis (where that figure came from). Additive: two nullable columns."""
    c = repo.conn
    c.execute("BEGIN IMMEDIATE")
    have = {r[1] for r in c.execute("PRAGMA table_info(trade_prediction)")}
    if "conf" not in have:
        c.execute("ALTER TABLE trade_prediction ADD COLUMN conf REAL")
    if "conf_basis" not in have:
        c.execute("ALTER TABLE trade_prediction ADD COLUMN conf_basis TEXT")
    c.commit()


def _m22_external_sales(repo, sql: str) -> None:
    """Third-party auction sales (sources/external_sales.py, docs/EXTERNAL_SALES.md): external_sales (STRICT) and
    ix_external_sales_item. Opt-in data, empty until a source is turned on. Additive: a new table and its index."""
    c = repo.conn
    c.execute("BEGIN IMMEDIATE")
    c.execute(_schema_ddl(sql, "external_sales"))
    c.execute("CREATE INDEX IF NOT EXISTS ix_external_sales_item ON external_sales (item_key, day)")
    c.commit()


def _m23_umbral_item(repo, sql: str) -> None:
    """Umbral Market's latest whole-house item list (sources/umbral_market.py): umbral_item (STRICT). Empty until the
    Umbral source is on. Additive: a new table."""
    c = repo.conn
    c.execute("BEGIN IMMEDIATE")
    c.execute(_schema_ddl(sql, "umbral_item"))
    c.commit()


def _m24_foreverah(repo, sql: str) -> None:
    """Forever AH, a second auction source (sources/forever_ah.py): foreverah_item and foreverah_deal (STRICT). Empty
    until the source is on. Additive: new tables."""
    c = repo.conn
    c.execute("BEGIN IMMEDIATE")
    c.execute(_schema_ddl(sql, "foreverah_item"))
    c.execute(_schema_ddl(sql, "foreverah_deal"))
    c.commit()


def _m25_margin_alert(repo, sql: str) -> None:
    """Margin alerts (alerts_margin.py): margin_alert (STRICT). Additive: a new table."""
    c = repo.conn
    c.execute("BEGIN IMMEDIATE")
    c.execute(_schema_ddl(sql, "margin_alert"))
    c.commit()


def _m26_auctionator_price(repo, sql: str) -> None:
    """Your Auctionator scans, from the addon's save (companion/importer._import_auctionator). Additive."""
    c = repo.conn
    c.execute("BEGIN IMMEDIATE")
    c.execute(_schema_ddl(sql, "auctionator_price"))
    c.commit()


def _m27_foreverah_hourly(repo, sql: str) -> None:
    """Forever AH's hourly history for the items that matter (forever_ah.backfill). Additive."""
    c = repo.conn
    c.execute("BEGIN IMMEDIATE")
    c.execute(_schema_ddl(sql, "foreverah_hourly"))
    c.commit()


MIGRATIONS = [
    (7, "addon_diagnostic: one row per check", _m7_addon_diagnostic_unique),
    (8, "character: guid + realm identity", _m8_character_identity),
    (9, "own_auction: explicit unit price", _m9_own_auction_unit),
    (10, "drop unused tables (demand v1, never-written orphans)", _m10_drop_unused_tables),
    (11, "plain-text display names (WoW markup removed, GI-112)", _m11_plain_names),
    (12, "disenchant tracker: de_event + de_mat", _m12_disenchant_tracker),
    (13, "shared sales: community_sales", _m13_community_sales),
    (14, "opportunities board: opportunity_snapshot", _m14_opportunity_snapshot),
    (15, "predicted vs actual: trade_prediction", _m15_trade_prediction),
    (16, "pooled gap scans: community_scan", _m16_community_scan),
    (17, "database health: db_slow_query, ix_mail_market_time", _m17_db_health),
    (18, "loot_table_entry: one row per source, item and npc/object", _m18_loot_entry_unique),
    (19, "house mapping audit trail: house_audit, house_merge_backup", _m19_house_audit),
    (20, "time model: action_time", _m20_action_time),
    (21, "confidence calibration: trade_prediction.conf, conf_basis", _m21_prediction_confidence),
    (22, "third-party auction sales: external_sales", _m22_external_sales),
    (23, "Umbral Market house list: umbral_item", _m23_umbral_item),
    (24, "Forever AH market list and deals: foreverah_item, foreverah_deal", _m24_foreverah),
    (25, "margin alerts: margin_alert", _m25_margin_alert),
    (26, "your Auctionator scans: auctionator_price", _m26_auctionator_price),
    (27, "Forever AH hourly history: foreverah_hourly", _m27_foreverah_hourly),
]
# Steps that only add tables / columns / indexes: they never block on a missing backup (GB-093)
ADDITIVE_STEPS = frozenset({12, 13, 14, 15, 16, 17, 19, 20, 21, 22, 23, 24, 25, 26, 27})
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



def _prefetch(repo, market_id: str, item_key: str):
    """The bulk reads of a loop over many items of this house, if one is open (market/prefetch.py)."""
    if "_prefetch" not in repo.__dict__:
        return None
    from ..market.prefetch import get
    return get(repo, market_id, item_key)

def now_ms() -> int:
    return int(time.time() * 1000)


class MigrationBlocked(RuntimeError):
    """A schema change that rewrites or deletes rows is due, but no backup could be made first
    (GB-093). Nothing was changed. The start-up shows the recovery page (free disk, or update
    without a backup: backup.allow_unprotected_migrate / GOLDINTEL_MIGRATE_WITHOUT_BACKUP=1)."""


class Repository(Protocol):
    def upsert_market(self, m: Market) -> None: ...
    def add_market_alias(self, source: str, external_id: str, market_id: str, verified: bool) -> None: ...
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
_EXCLUSIVE_WORDS = ("VACUUM", "ANALYZE", "REINDEX")       # whole-database statements (GB-044)
LOCK_WARN_S = 45
# whole-database statements running now (VACUUM, ANALYZE, a checkpoint): {id: (start, thread, what)}
_EXCLUSIVE: dict = {}
_EXCL_IDS = __import__("itertools").count(1)


class exclusive_activity:
    """`with exclusive_activity("VACUUM"):` tells the lock watchdog that this thread runs a statement
    that holds the database for long (VACUUM, ANALYZE), also on a plain sqlite3 connection."""

    def __init__(self, what: str) -> None:
        self.what = what
        self.id = next(_EXCL_IDS)

    def __enter__(self):
        _EXCLUSIVE[self.id] = (time.monotonic(), _threading.current_thread().name, self.what)
        return self

    def __exit__(self, *exc) -> None:
        _EXCLUSIVE.pop(self.id, None)


def _watch(repo) -> None:
    # (monotonic start, thread name, statement, total_changes when it started, kind)
    repo._wstart = None
    ref = _weakref.ref(repo)

    def trace(sql: str) -> None:
        r = ref()
        if r is None:
            return
        head = sql.lstrip()[:8].upper()
        try:
            changes = r.conn.total_changes
        except Exception:  # noqa: BLE001
            changes = 0
        w = r._wstart
        if head.startswith(_WRITE_WORDS):
            if w is None or w[4] == "exclusive":
                r._wstart = (time.monotonic(), _threading.current_thread().name, " ".join(sql.split())[:160],
                             changes, "write")
            elif w[2].upper().startswith("BEGIN") and not head.startswith("BEGIN"):
                # BEGIN IMMEDIATE/EXCLUSIVE returned: the lock is held from here on (-1: always "holding")
                held = "IMMEDIATE" in w[2].upper() or "EXCLUSIVE" in w[2].upper()
                r._wstart = (w[0], w[1], " ".join(sql.split())[:160], -1 if held else w[3], "write")
            elif w[3] != -1:
                r._wstart = (w[0], w[1], w[2], -1, "write")      # an earlier write returned: it holds the lock
        elif w is not None and w[4] == "write" and w[3] != -1 and not head.startswith(("COMMIT", "ROLLBACK")) \
                and not w[2].upper().startswith("BEGIN"):
            r._wstart = (w[0], w[1], w[2], -1, "write")
        elif head.startswith(_EXCLUSIVE_WORDS):
            r._wstart = (time.monotonic(), _threading.current_thread().name, " ".join(sql.split())[:160],
                         changes, "exclusive")
        elif head.startswith(("COMMIT", "ROLLBACK")):
            r._wstart = None
        elif r._wstart is not None and r._wstart[4] == "exclusive":
            r._wstart = None                               # the next statement: the VACUUM/ANALYZE has ended
    try:
        repo.conn.set_trace_callback(trace)
    except Exception:  # noqa: BLE001
        return
    repo._trace_cb = trace
    _OPEN.add(repo)


def bulk_executemany(repo, sql: str, rows) -> None:
    """executemany without the write watch's trace on every row (perf, 2026-12: SQLite expanded each row's SQL
    for the callback; a 172k-row snapshot spent seconds there). Only inside a write the watch has already seen
    (repo._wstart set), so it still knows a write is holding the lock; otherwise a plain executemany."""
    cb = getattr(repo, "_trace_cb", None)
    if cb is None:
        repo.conn.executemany(sql, rows)
        return
    rows = rows if isinstance(rows, list) else list(rows)
    if not rows:
        return
    w = getattr(repo, "_wstart", None)
    if w is None or w[4] != "write":
        repo.conn.execute(sql, rows[0])                 # traced: the watch sees the write start
        rows = rows[1:]
    repo.conn.set_trace_callback(None)
    try:
        repo.conn.executemany(sql, rows)
    finally:
        repo.conn.set_trace_callback(cb)


def lock_holders(min_s: float = LOCK_WARN_S, *, waiting: bool = False) -> list[dict]:
    """Connections that hold the write lock for `min_s` or longer (GB-044): a transaction counts as
    holding it only once one of its writes went through (total_changes moved); one whose first write
    is still waiting for the lock is a waiter (listed with waiting=True, "state": "waiting"). Whole-
    database statements (VACUUM, ANALYZE: trace or exclusive_activity) are holders while they run."""
    out = []
    now = time.monotonic()
    for t0, thread, what in list(_EXCLUSIVE.values()):
        if now - t0 >= min_s:
            out.append({"seconds": round(now - t0), "thread": thread, "statement": what, "state": "holding"})
    for r in list(_OPEN):
        w = getattr(r, "_wstart", None)
        if not w:
            continue
        try:
            open_tx = r.conn.in_transaction
            changes = r.conn.total_changes
        except Exception:  # noqa: BLE001 - closed
            continue
        if w[4] == "exclusive":
            state = "holding"
        elif not open_tx:
            r._wstart = None
            continue
        else:
            state = "holding" if changes != w[3] else "waiting"
        if now - w[0] >= min_s and (state == "holding" or waiting):
            out.append({"seconds": round(now - w[0]), "thread": w[1], "statement": w[2], "state": state})
    return out


def start_lock_watchdog(log, every_s: float = 15) -> None:
    seen: set = set()

    def loop() -> None:
        while True:
            time.sleep(every_s)
            hs = lock_holders(waiting=True)
            if not hs:
                continue
            try:
                from ..writer import WRITER
                turn = WRITER.status()
                turn_s = f"{turn.get('holder')} ({turn.get('held_s')} s)" if turn.get("holder") else "nobody"
            except Exception:  # noqa: BLE001
                turn_s = "?"
            for h in hs:
                key = (h["thread"], h["statement"], h["state"])
                if key in seen and h["seconds"] % 300 > every_s:
                    continue
                seen.add(key)
                if h["state"] == "holding":
                    log.warning("database write held open %ss by thread %s, started by: %s (write turn: %s)",
                                h["seconds"], h["thread"], h["statement"], turn_s)
                else:
                    log.warning("thread %s has waited %ss for the database write lock (for: %s); write turn: %s",
                                h["thread"], h["seconds"], h["statement"], turn_s)
    _threading.Thread(target=loop, name="goldintel-lockwatch", daemon=True).start()


class SQLiteRepository(AppRepoMixin):
    def __init__(self, path: str | Path = ":memory:") -> None:
        self.path = str(path)
        # Cache identity: the file for on-disk databases (shared by all threads), unique for in-memory ones.
        self.cache_id = self.path if self.path != ":memory:" else f"mem:{next(_MEM_IDS)}"
        new_file = self.path != ":memory:" and not self.path.startswith("file:") and not os.path.exists(self.path)
        if new_file and os.path.basename(self.path).startswith("-"):
            # A command-line flag passed where a database path was expected (`... --help`) would
            # otherwise create a database file named after the flag (one was committed by accident).
            raise ValueError(f"refusing to create a database named like a command-line option: {self.path!r}")
        # TimedConnection: every statement is timed for the slow-query log (db/health.py)
        self.conn = sqlite3.connect(str(path), timeout=60, factory=TimedConnection)
        if new_file:
            _make_private(self.path)            # your sales, gold and characters: owner-only (GI-086)
            # decision 12: new databases return the space pruning frees (maintenance runs
            # PRAGMA incremental_vacuum); must be set before the first table exists
            self.conn.execute("PRAGMA auto_vacuum = INCREMENTAL")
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
            # the WAL file is cut back to this after each checkpoint: a big import no longer leaves it huge (D1)
            self.conn.execute(f"PRAGMA journal_size_limit = {JOURNAL_SIZE_LIMIT}")
        if self.path == ":memory:":
            self.migrate()
        else:
            st = Path(self.path).stat()
            key = f"{Path(self.path).resolve()}:{st.st_ino}:{st.st_dev}"      # a re-created file is a new database
            if key in _MIGRATED and not self._looks_migrated():
                _MIGRATED.discard(key)          # GB-102: deleted and re-created at the same path (inode reused)
            if key not in _MIGRATED:
                with _MIGRATE_LOCK:
                    if key not in _MIGRATED:
                        if self.schema_is_current():
                            self._seed_if_missing()     # reads only, unless a built-in row is missing (GI-021)
                        else:
                            self.migrate()
                        _MIGRATED.add(key)

    def _looks_migrated(self) -> bool:
        """One header read: a migrated database carries a stamp in user_version; a new empty file has 0."""
        try:
            return bool(self.conn.execute("PRAGMA user_version").fetchone()[0])
        except sqlite3.DatabaseError:
            return False

    # ── schema ──────────────────────────────────────────────────────────────
    def migrate(self) -> None:
        sql = schema_text()
        bk = None
        try:                                             # GI-020/GI-022: a copy before the schema changes
            from .. import backup as _bk
            bk = _bk.before_migrate(self)
        except (ImportError, AttributeError) as e:
            import logging
            logging.getLogger("goldintel.db").warning("no backup before migrating %s: %s", self.path, e)
        if bk is not None and bk.get("state") != "ok":
            # GB-093: additive changes (new tables, columns, indexes) go ahead; steps that rewrite or
            # delete rows wait until a backup is possible or you chose to go on without one
            steps = self.destructive_pending(sql)
            from .. import backup as _bk
            if steps and not _bk.unprotected_migrate_allowed(self.path):
                raise MigrationBlocked(
                    f"this version must change the database ({'; '.join(steps)[:200]}), but no backup could be "
                    f"made first: {bk.get('detail') or bk.get('reason') or bk.get('state')}")
            if steps:
                import logging
                logging.getLogger("goldintel.db").warning("migrating WITHOUT a backup (you chose it): %s", steps)
        c = self.conn
        if c.in_transaction:
            c.commit()
        self._recover_rebuilds(sql)                     # a rebuild interrupted by an older version (GI-089)
        self._convert_legacy_deposits()                 # before schema.sql (it creates the new layout)
        c.executescript(sql)
        seeds.after_schema(c)                           # map names, no Retail vendor prices (db/seeds.py)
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
        seeds.after_migrations(self, now_ms())          # professions, built-in events (db/seeds.py)
        self.stamp_schema(sql)
        if bk is not None and bk.get("state") != "ok" and self.path != ":memory:":
            try:
                from .. import backup as _bk
                if _bk.read_status(self.path).get("allow_unprotected_migrate"):
                    _bk.allow_unprotected_migrate(self.path, False)   # a one-time choice
            except Exception as e:  # noqa: BLE001
                import logging
                logging.getLogger("goldintel.db").warning("couldn't clear the migrate-without-backup choice: %s", e)

    def _convert_legacy_deposits(self) -> None:
        """market/deposits.py's hours-keyed layout (before GI-015) is converted here, during the
        migration (backed up), rather than on the first import that touches it (GB-094)."""
        try:
            cols = {r[1] for r in self.conn.execute("PRAGMA table_info(auction_deposit)")}
            if cols and "duration_code" not in cols:
                from ..market import deposits
                deposits.ensure(self)
                self.conn.commit()
        except Exception as e:  # noqa: BLE001 - deposits.ensure tries again on first use
            import logging
            logging.getLogger("goldintel.db").warning("auction_deposit layout: %s", e)

    def destructive_pending(self, sql: str | None = None) -> list[str]:
        """The steps of migrate() still due here that rewrite or delete rows (GB-093)."""
        c = self.conn
        names = {r[0] for r in c.execute("SELECT name FROM sqlite_master")}
        out = []
        if "schema_migrations" in names:
            done = {r[0] for r in c.execute("SELECT version FROM schema_migrations")}
        else:
            done = set()
        out += [f"{v}: {n}" for v, n, _ in MIGRATIONS if v not in done and v not in ADDITIVE_STEPS]
        for table, marker in (("inventory_snapshot", "'auctions'"), ("price_alert", "pct_under_median")):
            ddl = (c.execute("SELECT sql FROM sqlite_master WHERE name=?", (table,)).fetchone() or [""])[0]
            if ddl and marker not in ddl:
                out.append(f"rebuild {table}")
        if "data_quality_issue" in names and "ux_quality_issue_day" not in names:
            out.append("data_quality_issue: remove repeated issues")
        cols = {r[1] for r in c.execute("PRAGMA table_info(auction_deposit)")}
        if cols and "duration_code" not in cols:
            out.append("auction_deposit: convert the old layout")
        if "auction_observation" in names and self.observation_index_is_old():
            lo, hi = c.execute("SELECT MIN(obs_id), MAX(obs_id) FROM auction_observation").fetchone()
            if hi is not None and hi - lo < INLINE_REBUILD_ROWS:
                out.append("rebuild auction_observation (narrow index)")
        return out

    # ── "already migrated" across processes (GI-021 / DB-002) ──────────────────
    # A new process (the in-game data file's build, the CLI) used to run the whole migration, which needs
    # the write lock: behind a long write it failed after 60 s. Now migrate() ends by writing a stamp into
    # PRAGMA user_version: a hash of this code's schema (schema.sql, added columns, numbered steps,
    # MIGRATE_REV) and of the database's schema cookie (PRAGMA schema_version, which SQLite changes on
    # every CREATE/ALTER/DROP). Opening a database whose stamp matches only reads. Any schema change made
    # since (another version, a hand edit, a restore) changes the cookie, and the next open migrates.
    @staticmethod
    def _schema_sql() -> str:
        return schema_text()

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
        """The seeds of migrate(), read first: they write only when a built-in row is missing (db/seeds.py)."""
        seeds.seed_if_missing(self, now_ms())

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
        before = self._fk_problems(table)               # orphans that already exist are not the rebuild's doing
        if before:
            import logging
            logging.getLogger("goldintel.db").warning(
                "rebuild of %s: %d reference(s) to or from it were already broken before (kept as they are)",
                table, sum(before.values()))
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
            after_fk = self._fk_problems(table)
            bad = [k for k, n in after_fk.items() if n > before.get(k, 0)]
            if bad and fk:
                raise sqlite3.IntegrityError(f"rebuild of {table} would break {len(bad)} reference(s)")
            c.commit()
        except BaseException:
            c.rollback()
            raise
        finally:
            c.execute(f"PRAGMA foreign_keys = {'ON' if fk else 'OFF'}")
        return n

    def _fk_problems(self, table: str) -> "Counter":
        """Broken references from `table` and to it (GB-024: only this table's, never the whole
        database's: an orphan row in an unrelated table must not stop a migration)."""
        c = self.conn
        tables = [r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table' "
                                          "AND name NOT LIKE 'sqlite_%'")]
        referrers = {table}
        for t in tables:
            try:
                if any(r[2] == table for r in c.execute(f'PRAGMA foreign_key_list("{t}")')):
                    referrers.add(t)
            except sqlite3.DatabaseError:
                continue
        out: Counter = Counter()
        for t in sorted(referrers):
            if t not in tables:
                continue
            for r in c.execute(f'PRAGMA foreign_key_check("{t}")'):
                if r[0] == table or r[2] == table:
                    out[(r[0], r[2])] += 1          # (child table, parent table): counted, rowids may change
        return out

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
        gen = refcache.generation(self)               # reference data, cached until the database changes (C1)
        hit = refcache.get(gen, "market", market_id)
        if hit is not refcache.MISSING:
            return hit
        r = self.conn.execute("SELECT * FROM market WHERE market_id=?", (market_id,)).fetchone()
        m = None if not r else Market(r["market_id"], r["region"], r["ruleset"], r["faction"], r["house_type"],
                                      bool(r["provisional"]), r["note"], r["realm"] if "realm" in r.keys() else None)
        refcache.put(gen, "market", market_id, m)
        return m

    def add_market_alias(self, source: str, external_id: str, market_id: str, verified: bool) -> None:
        self.conn.execute(
            """INSERT INTO market_alias (source, external_id, market_id, verified) VALUES (?,?,?,?)
               ON CONFLICT(source, external_id) DO UPDATE SET market_id=excluded.market_id,
                 verified=excluded.verified""",
            (source, external_id, market_id, int(verified)),
        )
        self.conn.commit()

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
            # in item order (stable: each item's rows keep their order, so their obs_id order is unchanged): the
            # (market, item, time) index is then updated in one pass over its pages instead of at random, which
            # is most of a big snapshot's write time once that index outgrows the cache (0.26.x)
            rows.sort(key=lambda r: r[3])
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
        bulk_executemany(self, 
            """INSERT OR IGNORE INTO auction_observation (batch_id, source, market_id, item_key, item_id,
                 item_level, auction_ref, quantity, unit_buyout, stack_buyout, bid, time_left,
                 listing_count, observed_at, confidence) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            rows,
        )

    def observations(self, market_id: str, item_key: str, since: int, until: int) -> list[dict]:
        pf = _prefetch(self, market_id, item_key)            # a loop over many items (market/prefetch.py)
        if pf is not None:
            rows = pf.observations_at(item_key, since, until)
            if rows is not _NOT_COVERED:
                return rows
        cur = self.conn.execute(
            """SELECT source, observed_at, quantity, unit_buyout, stack_buyout, listing_count, confidence, batch_id
               FROM auction_observation WHERE market_id=? AND item_key=? AND observed_at>=? AND observed_at<?
               ORDER BY observed_at""", (market_id, item_key, since, until))
        return [exact_row(dict(r)) for r in cur.fetchall()]

    def latest_snapshot_time(self, market_id: str, item_key: str, until: int) -> int | None:
        pf = _prefetch(self, market_id, item_key)
        if pf is not None:
            t = pf.latest_snapshot_time(item_key, until)
            if t is not _NOT_COVERED:
                return t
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
        pf = _prefetch(self, market_id, item_key)
        if pf is not None:
            t = pf.newer_complete_scan_without_item(item_key, last_seen, until)
            if t is not _NOT_COVERED:
                return t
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
