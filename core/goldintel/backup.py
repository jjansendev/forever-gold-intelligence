"""Database backups, restore and a safe start (GI-020).

Backups are online snapshots made with `VACUUM INTO`: one read transaction, so imports, syncs and
the dashboard keep working while it runs (WAL: readers never block writers), and the copy is
consistent and compact. They are written beside the database, in `<name>-backups/`:

    goldintel-20261128-153012-pre-update.db

Made before an app update, before a schema migration, before Settings -> Compact, once a day by the
maintenance worker, and on request (Settings -> Backups). The newest N are kept (default 5 for a
database under 2 GB, 3 above: setting `backup.keep` or GOLDINTEL_BACKUP_KEEP). Before writing, free
disk is checked (at least twice the database's used size plus 1 GB); when it is short the backup is
skipped with a warning (logged and shown in Settings), never half-written: a copy is written as
`*.partial` and renamed only when complete. Old backups are removed only after the new copy is in
place and reads back (a failed copy never costs a restore point). Leftover `*.partial` files (an
interrupted copy) are removed before the next backup and at start-up; they are never counted as backups.
Backups whose name carries a time in the future (the clock was wrong) never count as "recent" and are
rotated out first.

At start-up `startup_check()` looks for a database that cannot be opened (random bytes, truncated
file, failed `PRAGMA quick_check`). The CLI then serves a recovery page (goldintel.recovery)
instead of crashing into a restart loop. A restore is never done under a running app: Settings ->
Restore leaves a request file and restarts; the next start restores before opening the database.
The file being replaced is always kept, renamed (`goldintel.db.before-restore-<time>`).
"""
from __future__ import annotations

import json
import logging
import os
import re
import shutil
import sqlite3
import threading
import time
from pathlib import Path

from . import atomicfile, filemodes

log = logging.getLogger("goldintel.backup")

KEEP_DEFAULT = 5
KEEP_BIG = 3                                # decision 3: databases of BIG_DB_BYTES or more keep 3
BIG_DB_BYTES = 2 * 1024 ** 3
RESERVE_BYTES = 1024 ** 3                   # free disk needed: 2 x the database's used size + 1 GB
FUTURE_SLACK_MS = 3_600_000                 # a backup named more than this ahead of the clock is "future"
PRE_MIGRATE_SKIP_S = 600                    # a backup this recent (e.g. the pre-update one) covers a migration
DAILY_S = 86_400
QUICK_CHECK_BUDGET_S = 10.0                 # longer than this at start-up: finish the check in the background
# quick_check reads ~60 MB/s (1.5 GB: 26 s): a database over this size can't finish in the budget anyway, so it
# waits only BIG_CHECK_BUDGET_S before the background takes over (perf, 2026-12: every start of a 4.5 GB
# database waited the full 10 s first). The header, truncation and schema checks still run before the app opens.
QUICK_CHECK_FULL_BYTES = 500 * 1024 ** 2
BIG_CHECK_BUDGET_S = 1.0
HEADER = b"SQLite format 3\x00"
_NAME = re.compile(r"^(?P<stem>.+)-(?P<ts>\d{8}-\d{6})-(?P<reason>[a-z0-9-]+)\.db$")
_LOCK = threading.Lock()
# result of the latest quick_check of this process's database: {"at", "ok", "detail", "seconds"}
HEALTH: dict = {}


# ── where things are ─────────────────────────────────────────────────────
def backup_dir(db_path: str | os.PathLike) -> Path:
    p = Path(db_path).resolve()
    return p.with_name(p.stem + "-backups")


def _status_file(db_path) -> Path:
    return backup_dir(db_path) / "status.json"


def _restore_request(db_path) -> Path:
    return backup_dir(db_path) / "restore-request.json"


def _is_file_db(db_path) -> bool:
    return bool(db_path) and str(db_path) != ":memory:" and not str(db_path).startswith("file::memory")


def default_keep(db_bytes: int | None) -> int:
    """Decision 3: 5 backups while the database is under 2 GB, 3 above (each is a full copy)."""
    return KEEP_BIG if (db_bytes or 0) >= BIG_DB_BYTES else KEEP_DEFAULT


def _db_bytes(db_path) -> int | None:
    try:
        return Path(db_path).stat().st_size if _is_file_db(db_path) else None
    except OSError:
        return None


def keep_count(repo=None, db_path=None) -> int:
    """How many backups to keep: GOLDINTEL_BACKUP_KEEP, else the setting `backup.keep`, else the
    size-based default (default_keep)."""
    v = os.environ.get("GOLDINTEL_BACKUP_KEEP")
    if v is None and repo is not None:
        try:
            v = repo.get_setting("backup.keep")
        except Exception:  # noqa: BLE001 - no settings table yet
            v = None
    if db_path is None and repo is not None:
        db_path = getattr(repo, "path", None)
    dflt = default_keep(_db_bytes(db_path) if db_path else None)
    try:
        return max(1, min(50, int(v))) if v not in (None, "") else dflt
    except (TypeError, ValueError):
        return dflt


def list_backups(db_path, now: float | None = None) -> list[dict]:
    """Complete backups of this database, newest first. A backup whose name is dated in the future
    (made while the clock was wrong) is flagged `future` and listed last, so it never counts as the
    newest one and is the first to be rotated out (GB-011)."""
    now_ms = (now if now is not None else time.time()) * 1000
    d = backup_dir(db_path)
    out = []
    try:
        entries = list(d.iterdir())
    except OSError:
        return []
    for f in entries:
        m = _NAME.match(f.name)
        if not m or not f.is_file():
            continue
        try:
            st = f.stat()
        except OSError:
            continue
        try:
            created = int(time.mktime(time.strptime(m["ts"], "%Y%m%d-%H%M%S")) * 1000)
        except (ValueError, OverflowError):
            continue
        future = created > now_ms + FUTURE_SLACK_MS
        out.append({"name": f.name, "reason": m["reason"], "bytes": st.st_size, "created_at": created,
                    "mb": round(st.st_size / 1e6), **({"future": True} if future else {})})
    out.sort(key=lambda b: (not b.get("future"), b["created_at"], b["name"]), reverse=True)
    return out


def list_partials(db_path) -> list[dict]:
    """Leftovers of interrupted copies (`*.partial`, `*.partial-journal`, ...): never backups."""
    out = []
    try:
        entries = list(backup_dir(db_path).iterdir())
    except OSError:
        return []
    for f in entries:
        if ".partial" in f.name and f.is_file():
            try:
                out.append({"name": f.name, "bytes": f.stat().st_size})
            except OSError:
                continue
    return sorted(out, key=lambda b: b["name"])


def clean_partials(db_path, *, skip: Path | None = None) -> list[str]:
    """Delete the leftovers of interrupted copies (GB-009). Called before a backup (under the backup
    lock) and at start-up. Returns the names removed."""
    removed = []
    for b in list_partials(db_path):
        f = backup_dir(db_path) / b["name"]
        if skip is not None and f.name.startswith(skip.name):
            continue
        try:
            f.unlink()
            removed.append(b["name"])
        except OSError as e:
            log.warning("backup: couldn't remove the leftover %s: %s", b["name"], e)
    if removed:
        log.warning("backup: removed %d leftover file(s) of an interrupted backup: %s", len(removed),
                    ", ".join(removed)[:300])
    return removed


def recent_backup(db_path, max_age_s: float, now: float | None = None) -> dict | None:
    """The newest complete backup made within the last `max_age_s` seconds (never one dated in the
    future), whose file still looks like a whole SQLite database (GB-011: a stale or broken file is
    never reported as a fresh restore point)."""
    now = now if now is not None else time.time()
    for b in list_backups(db_path, now=now)[:1]:
        age = now * 1000 - b["created_at"]
        if b.get("future") or age < -FUTURE_SLACK_MS or age > max_age_s * 1000:
            return None
        f = backup_dir(db_path) / b["name"]
        try:
            mtime_age = now - f.stat().st_mtime
        except OSError:
            return None
        if mtime_age > max_age_s + 60 or mtime_age < -FUTURE_SLACK_MS / 1000:
            return None                          # the name's time and the file disagree: not trusted
        return b if _looks_complete(f) else None
    return None


def _looks_complete(f: Path) -> bool:
    """Header, size against the header's page count, and a readable schema (cheap: no full check)."""
    try:
        with f.open("rb") as fh:
            head = fh.read(100)
        if len(head) < 100 or not head.startswith(HEADER):
            return False
        page_size = int.from_bytes(head[16:18], "big")
        page_size = 65536 if page_size == 1 else page_size
        pages = int.from_bytes(head[28:32], "big")
        if head[24:28] == head[92:96] and pages and f.stat().st_size < pages * page_size:
            return False
        c = sqlite3.connect(f"file:{f}?mode=ro", uri=True)
        try:
            c.execute("SELECT COUNT(*) FROM sqlite_master").fetchone()
        finally:
            c.close()
        return True
    except (OSError, sqlite3.Error):
        return False


def _write_status(db_path, **kv) -> None:
    try:
        f = _status_file(db_path)
        f.parent.mkdir(parents=True, exist_ok=True)
        filemodes.private_dir(f.parent)
        cur = read_status(db_path)
        cur.update(kv)
        tmp = f.with_suffix(".tmp")
        tmp.write_text(json.dumps(cur), encoding="utf-8")
        filemodes.private_file(tmp)
        atomicfile.replace(tmp, f)
    except OSError as e:
        log.warning("backup: couldn't write the status file: %s", e)


def read_status(db_path) -> dict:
    try:
        return json.loads(_status_file(db_path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _used_bytes(conn: sqlite3.Connection) -> int:
    ps = conn.execute("PRAGMA page_size").fetchone()[0]
    pc = conn.execute("PRAGMA page_count").fetchone()[0]
    fl = conn.execute("PRAGMA freelist_count").fetchone()[0]
    return ps * max(0, pc - fl)


def busy() -> bool:
    return _LOCK.locked()


# the copy in progress in this process: {"conn", "tmp", "reason", "since"} (shutdown can abort it)
_RUNNING: dict = {}


def wait_or_abort(timeout_s: float = 20.0, *, abort: bool = True, sleep=time.sleep) -> dict:
    """Shutdown / update restart (GB-009): wait up to `timeout_s` for a running backup to finish;
    if it is still running then (and `abort`), interrupt it: its partial file is removed by
    create_backup's error path. {"state": "idle"|"finished"|"aborted"|"running", "waited_s"}."""
    t0 = time.monotonic()
    if not busy():
        return {"state": "idle", "waited_s": 0.0}
    while busy() and time.monotonic() - t0 < timeout_s:
        sleep(0.1)
    if not busy():
        return {"state": "finished", "waited_s": round(time.monotonic() - t0, 1)}
    if not abort:
        return {"state": "running", "waited_s": round(time.monotonic() - t0, 1)}
    conn = _RUNNING.get("conn")
    log.warning("backup (%s) still running at shutdown: stopping it (its partial copy is removed)",
                _RUNNING.get("reason"))
    _RUNNING["aborted"] = True
    if conn is not None:
        try:
            conn.interrupt()
        except Exception as e:  # noqa: BLE001
            log.warning("backup: couldn't interrupt the copy: %s", e)
    t1 = time.monotonic()
    while busy() and time.monotonic() - t1 < 10.0:
        sleep(0.05)
    return {"state": "aborted" if not busy() else "running", "waited_s": round(time.monotonic() - t0, 1)}


# ── making one ───────────────────────────────────────────────────────────
def create_backup(db_path, reason: str = "manual", *, keep: int | None = None, repo=None,
                  free_bytes=None, now: float | None = None) -> dict:
    """Write a rotating snapshot. Never raises: returns {"state": "ok"|"skipped"|"busy"|"error", ...}.
    Order (GB-008): free-disk check (2 x used size + 1 GB, without counting backups that rotation
    would remove), copy to `*.partial`, read it back, rename, and only then remove the oldest
    backups beyond `keep`. A failure at any step leaves the existing backups as they were.
    `free_bytes` (a callable) and `now` are for tests."""
    reason = re.sub(r"[^a-z0-9-]", "-", reason.lower())[:24] or "manual"
    if not _is_file_db(db_path) or not Path(db_path).is_file() or Path(db_path).stat().st_size == 0:
        return {"state": "skipped", "reason": "no database file yet"}
    if not _LOCK.acquire(blocking=False):
        return {"state": "busy", "reason": "another backup is running"}
    t0 = time.monotonic()
    tmp: Path | None = None
    try:
        keep = keep or keep_count(repo, db_path)
        d = backup_dir(db_path)
        d.mkdir(parents=True, exist_ok=True)
        filemodes.private_dir(d)                         # copies of the 0600 database: owner-only (GB-104)
        clean_partials(db_path)                      # an interrupted copy's leftovers (GB-009)
        conn = sqlite3.connect(str(db_path), timeout=60)
        try:
            conn.execute("PRAGMA busy_timeout = 60000")
            used = _used_bytes(conn)
            need = 2 * used + RESERVE_BYTES
            free = (free_bytes or (lambda p: shutil.disk_usage(p).free))(d)
            if free < need:
                msg = (f"not enough free disk for a backup: needs about {need // 1_000_000} MB "
                       f"(twice the database plus 1 GB), {free // 1_000_000} MB free")
                log.warning("backup (%s) skipped: %s", reason, msg)
                res = {"state": "skipped", "reason": "low_disk", "detail": msg, "at": int(time.time() * 1000),
                       "for": reason, "need_mb": need // 1_000_000, "free_mb": free // 1_000_000}
                _write_status(db_path, last=res)
                return res
            stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime(now if now is not None else time.time()))
            name = f"{Path(db_path).resolve().stem}-{stamp}-{reason}.db"
            final = d / name
            n = 1
            while final.exists():                    # two in the same second
                n += 1
                final = d / f"{Path(db_path).resolve().stem}-{stamp}-{reason}-{n}.db"
            tmp = final.with_name(final.name + ".partial")
            tmp.unlink(missing_ok=True)
            filemodes.create_private_empty(tmp)
            log.info("backup (%s): writing %s", reason, final.name)
            _RUNNING.clear()
            _RUNNING.update({"conn": conn, "tmp": tmp, "reason": reason, "since": time.time()})
            conn.execute("VACUUM INTO ?", (str(tmp),))
        finally:
            _RUNNING.pop("conn", None)
            conn.close()
        if _RUNNING.get("aborted"):
            raise RuntimeError("stopped at shutdown")
        if not _looks_complete(tmp):
            raise RuntimeError("the backup copy could not be read back")
        os.replace(tmp, final)
        tmp = None
        removed = _rotate(db_path, keep, final.name, now)
        secs = round(time.monotonic() - t0, 1)
        res = {"state": "ok", "name": final.name, "bytes": final.stat().st_size, "seconds": secs,
               "at": int(time.time() * 1000), "for": reason, "keep": keep, "removed": removed}
        log.info("backup (%s): %s, %d MB in %.1fs", reason, final.name, res["bytes"] // 1_000_000, secs)
        _write_status(db_path, last=res, last_ok=res)
        return res
    except Exception as e:  # noqa: BLE001 - a failed backup must never take the app down
        for f in ([tmp, Path(str(tmp) + "-journal")] if tmp is not None else []):
            try:
                f.unlink(missing_ok=True)
            except OSError:
                pass
        log.warning("backup (%s) failed: %s", reason, e)
        res = {"state": "error", "detail": str(e)[:300], "at": int(time.time() * 1000), "for": reason}
        _write_status(db_path, last=res)
        return res
    finally:
        _RUNNING.clear()
        _LOCK.release()


def _rotate(db_path, keep: int, new_name: str, now: float | None = None) -> list[str]:
    """After a new backup is in place: keep the newest `keep` (the new one always among them; ones
    dated in the future go first). Never removes the only backup."""
    keep = max(1, keep)
    others = [b for b in list_backups(db_path, now=now) if b["name"] != new_name]
    drop = others[keep - 1:]
    removed = []
    for b in drop:
        try:
            (backup_dir(db_path) / b["name"]).unlink()
            removed.append(b["name"])
            log.info("backup: removed old backup %s (keeping %d)", b["name"], keep)
        except OSError as e:
            log.warning("backup: couldn't remove %s: %s", b["name"], e)
    return removed


def create_in_background(db_path, reason: str = "manual", repo_keep: int | None = None) -> bool:
    """Settings -> Back up now: returns at once; the card polls the status."""
    if busy():
        return False
    threading.Thread(target=create_backup, args=(db_path, reason), kwargs={"keep": repo_keep},
                     name="goldintel-backup", daemon=True).start()
    return True


def maybe_daily(db_path, repo=None, now: float | None = None) -> dict | None:
    """Called by the hourly maintenance: one backup a day (any backup in the last 24 h counts)."""
    now = now if now is not None else time.time()
    newest = [b for b in list_backups(db_path, now=now) if not b.get("future")][:1]
    if newest and 0 <= now * 1000 - newest[0]["created_at"] < DAILY_S * 1000:
        return None                                   # (a backup dated in the future never counts: GB-011)
    last = read_status(db_path).get("last") or {}
    if last.get("reason") == "low_disk" and 0 <= now * 1000 - (last.get("at") or 0) < 6 * 3600_000:
        return None                                   # don't re-check the disk every hour
    return create_backup(db_path, "daily", repo=repo)


# ── before a migration (one line in SQLiteRepository.migrate) ────────────
def _schema_fingerprint(repo) -> str:
    """What this code would do to a database's schema: schema.sql, the baseline version, the added
    columns, each numbered step's version, name and source, MIGRATE_REV and migrate()'s source.
    Only text and numbers, never repr() of objects (a function's repr holds its memory address, which
    made the fingerprint different in every process: GB-007)."""
    import hashlib
    import inspect
    from importlib import resources
    from .db import repository as r
    h = hashlib.sha256()

    def part(x) -> None:
        h.update(str(x).encode("utf-8") + b"\0")
    try:
        h.update(resources.files("goldintel.db").joinpath("schema.sql").read_bytes())
    except OSError:
        pass
    part(getattr(r, "SCHEMA_VERSION", None))
    part(repr([tuple(c) for c in getattr(r, "ADDED_COLUMNS", [])]))
    part(getattr(r, "MIGRATE_REV", None))
    for m in getattr(r, "MIGRATIONS", []):
        version, name, step = m[0], m[1], m[2]
        part(f"{version}|{name}")
        try:
            part(inspect.getsource(step))
        except (OSError, TypeError):
            part(getattr(step, "__qualname__", ""))
    try:
        part(inspect.getsource(type(repo).migrate))
    except (OSError, TypeError):
        pass
    return h.hexdigest()[:20]


ALLOW_ENV = "GOLDINTEL_MIGRATE_WITHOUT_BACKUP"


def allow_unprotected_migrate(db_path, on: bool = True) -> None:
    """Recovery page -> "Update the database without a backup" (GB-093): the next start migrates
    even though no backup could be made. Cleared once a migration ran."""
    _write_status(db_path, allow_unprotected_migrate=bool(on) or None)


def unprotected_migrate_allowed(db_path) -> bool:
    return os.environ.get(ALLOW_ENV) == "1" or bool(read_status(db_path).get("allow_unprotected_migrate"))


def pre_migrate_skipped(db_path) -> dict | None:
    """The sticky "a schema change ran (or is waiting) without a backup" flag (GB-093), cleared by
    the next successful backup. None when there is nothing to warn about."""
    st = read_status(db_path)
    flag = st.get("pre_migrate_skipped")
    if not flag:
        return None
    ok = st.get("last_ok") or {}
    if (ok.get("at") or 0) > (flag.get("at") or 0):
        return None
    return flag


def before_migrate(repo) -> dict | None:
    """Back up an existing database before this code changes its schema for the first time.
    Cheap when nothing changed (a hash of the schema and migration code, kept in the backup
    folder). Never raises. A backup that couldn't be made is recorded as a sticky flag
    (`pre_migrate_skipped`, shown in /api/status and Settings until the next good backup)."""
    try:
        path = getattr(repo, "path", ":memory:")
        if not _is_file_db(path):
            return None
        has_tables = repo.conn.execute("SELECT COUNT(*) FROM sqlite_master WHERE type='table'").fetchone()[0]
        fp = _schema_fingerprint(repo)
        if not has_tables:                            # a new database: nothing to lose; it gets this schema
            _write_status(path, schema_fingerprint=fp)
            return None
        st = read_status(path)
        pending = False                               # numbered migrations still to run (GI-022)
        try:
            from .db.repository import MIGRATIONS
            done = {r[0] for r in repo.conn.execute("SELECT version FROM schema_migrations")}
            # any step not recorded, not just "MAX(version) < latest": a gap below the newest also counts
            pending = bool(done) and any(v not in done for v, *_ in MIGRATIONS)
        except Exception as exc:  # noqa: BLE001 - no schema_migrations table yet: the fingerprint decides
            log.warning("backup: schema_migrations unreadable; the fingerprint decides: %s", exc)
        if st.get("schema_fingerprint") == fp and not pending:
            return None
        recent = recent_backup(path, PRE_MIGRATE_SKIP_S)    # e.g. the pre-update one (fresh, valid, not future)
        if recent:
            res = {"state": "ok", "name": recent["name"], "reused": True}
        else:
            repo.conn.commit()
            res = create_backup(path, "pre-migrate", repo=repo)
        if res.get("state") == "ok":
            _write_status(path, schema_fingerprint=fp)
        else:
            _write_status(path, pre_migrate_skipped={
                "at": int(time.time() * 1000), "state": res.get("state"), "reason": res.get("reason"),
                "detail": res.get("detail"), "fingerprint": fp})
            log.warning("pre-migration backup not made (%s): %s", res.get("reason") or res.get("state"),
                        res.get("detail") or "")
        return res
    except Exception as e:  # noqa: BLE001
        log.warning("pre-migration backup: %s", e)
        try:
            if _is_file_db(getattr(repo, "path", ":memory:")):
                _write_status(repo.path, pre_migrate_skipped={
                    "at": int(time.time() * 1000), "state": "error", "detail": str(e)[:200]})
        except Exception as exc:  # noqa: BLE001
            log.warning("pre-migration backup: couldn't record the flag: %s", exc)
        return {"state": "error", "detail": str(e)[:200]}


# ── start-up check ───────────────────────────────────────────────────────
def startup_check(db_path, budget_s: float = QUICK_CHECK_BUDGET_S) -> dict | None:
    """None when the database is usable (or doesn't exist yet), else {"error": ...}. Reads the
    header, compares the file size with the page count the header promises (catches truncation),
    opens the schema and runs PRAGMA quick_check, interrupted after `budget_s` (then it finishes
    in the background: see background_quick_check)."""
    if not _is_file_db(db_path):
        return None
    p = Path(db_path)
    if not p.exists() or p.stat().st_size == 0:
        return None
    try:
        with p.open("rb") as f:
            head = f.read(100)
    except OSError as e:
        return {"error": f"can't read the database file: {e}", "kind": "unreadable"}
    if len(head) < 100 or not head.startswith(HEADER):
        return {"error": "this file is not a SQLite database (it may be damaged or overwritten)", "kind": "not_a_database"}
    page_size = int.from_bytes(head[16:18], "big")
    page_size = 65536 if page_size == 1 else page_size
    pages = int.from_bytes(head[28:32], "big")
    valid = head[24:28] == head[92:96]               # the header's page count is only valid then
    wal = Path(str(p) + "-wal")
    if wal.exists() and wal.stat().st_size > 0:
        valid = False                                # an unfinished checkpoint can leave the file short: quick_check decides
    if valid and pages and p.stat().st_size < pages * page_size:
        return {"error": f"the database file is truncated ({p.stat().st_size // 1_000_000} MB of "
                         f"{pages * page_size // 1_000_000} MB)", "kind": "truncated"}
    try:
        conn = sqlite3.connect(str(p), timeout=30)
    except sqlite3.Error as e:
        return {"error": f"can't open the database: {e}", "kind": "open_failed"}
    if budget_s == QUICK_CHECK_BUDGET_S and p.stat().st_size > QUICK_CHECK_FULL_BYTES:
        budget_s = BIG_CHECK_BUDGET_S
    t0 = time.monotonic()
    timer = threading.Timer(budget_s, conn.interrupt)
    try:
        conn.execute("SELECT COUNT(*) FROM sqlite_master").fetchone()
        timer.start()
        rows = [r[0] for r in conn.execute("PRAGMA quick_check(5)").fetchall()]
        HEALTH.update({"at": int(time.time() * 1000), "ok": rows == ["ok"], "detail": "; ".join(rows)[:300],
                       "seconds": round(time.monotonic() - t0, 1)})
        if rows != ["ok"]:
            return {"error": "the database is damaged: " + "; ".join(rows)[:300], "kind": "quick_check"}
    except sqlite3.OperationalError as e:
        if "locked" in str(e).lower() or "busy" in str(e).lower():
            return None                              # in use by another process: not damage
        if "interrupt" in str(e).lower():
            HEALTH.update({"at": int(time.time() * 1000), "ok": None, "detail": "check continues in the background"})
            return None
        return {"error": f"the database can't be read: {e}", "kind": "open_failed"}
    except sqlite3.DatabaseError as e:
        return {"error": f"the database is damaged: {e}", "kind": "malformed"}
    finally:
        timer.cancel()
        conn.close()
    return None


def background_quick_check(db_path) -> threading.Thread | None:
    """Finish a start-up check that ran out of time, without holding up the app."""
    if HEALTH.get("ok") is not None or not _is_file_db(db_path):
        return None

    def run() -> None:
        t0 = time.monotonic()
        try:
            conn = sqlite3.connect(str(db_path), timeout=60)
            try:
                rows = [r[0] for r in conn.execute("PRAGMA quick_check(5)").fetchall()]
            finally:
                conn.close()
            HEALTH.update({"at": int(time.time() * 1000), "ok": rows == ["ok"], "detail": "; ".join(rows)[:300],
                           "seconds": round(time.monotonic() - t0, 1)})
            if rows != ["ok"]:
                log.error("database check failed: %s (Settings -> Backups can restore a backup)", rows[:3])
        except sqlite3.Error as e:
            HEALTH.update({"at": int(time.time() * 1000), "ok": False, "detail": str(e)[:300]})
            log.error("database check failed: %s", e)
    t = threading.Thread(target=run, name="goldintel-dbcheck", daemon=True)
    t.start()
    return t


# ── restore / start fresh (only while no connection is open) ────────────
def _resolve_backup(db_path, name: str) -> Path:
    if not isinstance(name, str) or not _NAME.match(name) or "/" in name or "\\" in name:
        raise ValueError("no such backup")
    f = backup_dir(db_path) / name
    if not f.is_file():
        raise ValueError("no such backup")
    return f


def _move_aside(db_path, tag: str) -> Path | None:
    """Rename the database and its -wal/-shm (a WAL must never be applied to another file)."""
    p = Path(db_path)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    aside = p.with_name(f"{p.name}.{tag}-{stamp}")
    moved = None
    for suffix in ("", "-wal", "-shm"):
        src = Path(str(p) + suffix)
        if src.exists():
            os.replace(src, Path(str(aside) + suffix))
            moved = moved or aside
    return moved


def restore_backup(db_path, name: str, *, check: bool = True) -> dict:
    """Replace the database by a backup. The replaced file is kept, renamed. Call only when no
    connection to the database is open (at start-up or from the recovery page)."""
    src = _resolve_backup(db_path, name)
    if check:
        c = sqlite3.connect(f"file:{src}?mode=ro", uri=True)
        try:
            rows = [r[0] for r in c.execute("PRAGMA quick_check(3)").fetchall()]
        finally:
            c.close()
        if rows != ["ok"]:
            raise ValueError(f"that backup is damaged too ({'; '.join(rows)[:120]}); pick another")
    p = Path(db_path)
    free = shutil.disk_usage(p.resolve().parent).free
    if free < src.stat().st_size + 50 * 1024 * 1024:
        raise ValueError(f"not enough free disk to restore: needs {src.stat().st_size // 1_000_000} MB, "
                         f"{free // 1_000_000} MB free")
    tmp = p.with_name(p.name + ".restoring")
    filemodes.create_private_empty(tmp)                # the restored database stays 0600 (GB-104)
    shutil.copyfile(src, tmp)
    aside = _move_aside(db_path, "before-restore")
    os.replace(tmp, p)
    res = {"state": "ok", "restored": name, "kept_old_as": aside.name if aside else None, "at": int(time.time() * 1000)}
    log.warning("database restored from %s (the previous file is kept as %s)", name, res["kept_old_as"])
    _write_status(db_path, last_restore=res)
    _forget_migrated(db_path)
    return res


def start_fresh(db_path) -> dict:
    """Recovery page -> Start fresh: keep the damaged file, renamed; a new database is created."""
    aside = _move_aside(db_path, "damaged")
    res = {"state": "ok", "fresh": True, "kept_old_as": aside.name if aside else None, "at": int(time.time() * 1000)}
    log.warning("starting with a new database; the old file is kept as %s", res["kept_old_as"])
    _write_status(db_path, last_restore=res)
    return res


def _forget_migrated(db_path) -> None:
    """The restored file is a different database: migrate it on its next open."""
    try:
        from .db import repository as r
        r._MIGRATED.clear()           # noqa: SLF001 - process-wide "already migrated" cache
    except Exception as exc:  # noqa: BLE001
        log.warning("backup: couldn't reset the migrated cache: %s", exc)


def request_restore(db_path, name: str) -> dict:
    """Settings -> Restore: checked now, done at the next start (see apply_pending_restore)."""
    _resolve_backup(db_path, name)
    f = _restore_request(db_path)
    f.write_text(json.dumps({"name": name, "at": int(time.time() * 1000)}), encoding="utf-8")
    return {"state": "requested", "name": name}


def apply_pending_restore(db_path) -> dict | None:
    """At start-up, by the process that holds the database's instance lock (cli.serve_safely):
    never under a running server (GB-020)."""
    f = _restore_request(db_path)
    if not f.exists():
        return None
    try:
        from . import instance
        if instance.locked_by_other(str(db_path)):
            log.warning("restore not applied: another Gold Intel process has this database open")
            return {"state": "deferred", "reason": "the database is in use by another Gold Intel process"}
    except Exception as e:  # noqa: BLE001
        log.warning("restore: couldn't check for another process: %s", e)
    try:
        req = json.loads(f.read_text(encoding="utf-8"))
        res = restore_backup(db_path, str(req.get("name")))
    except (OSError, ValueError, sqlite3.Error) as e:
        res = {"state": "error", "detail": str(e)[:300], "at": int(time.time() * 1000)}
        log.error("restore failed: %s", e)
        _write_status(db_path, last_restore=res)
    try:
        f.unlink()
    except OSError:
        pass
    return res


def status(db_path, repo=None) -> dict:
    """Settings -> Backups."""
    d = backup_dir(db_path)
    try:
        free = shutil.disk_usage(d if d.exists() else Path(db_path).resolve().parent).free
    except OSError:
        free = None
    st = read_status(db_path)
    return {"enabled": _is_file_db(db_path), "dir": str(d), "keep": keep_count(repo, db_path),
            "keep_default": default_keep(_db_bytes(db_path)),
            "backups": list_backups(db_path), "busy": busy(), "last": st.get("last"),
            "partials": list_partials(db_path), "pre_migrate_skipped": pre_migrate_skipped(db_path),
            "last_ok": st.get("last_ok"), "last_restore": st.get("last_restore"),
            "restore_pending": (_restore_request(db_path).exists()),
            "disk_free_mb": None if free is None else free // 1_000_000, "health": dict(HEALTH)}
