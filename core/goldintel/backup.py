"""Database backups, restore and a safe start (GI-020).

Backups are online snapshots made with `VACUUM INTO`: one read transaction, so imports, syncs and
the dashboard keep working while it runs (WAL: readers never block writers), and the copy is
consistent and compact. They are written beside the database, in `<name>-backups/`:

    goldintel-20261128-153012-pre-update.db

Made before an app update, before a schema migration, before Settings -> Compact, once a day by the
maintenance worker, and on request (Settings -> Backups). The newest N are kept (default 5:
setting `backup.keep` or GOLDINTEL_BACKUP_KEEP). Before writing, free disk is checked (the copy
needs about the database's used size plus a reserve); when it is short the backup is skipped
with a warning (logged and shown in Settings), never half-written: a copy is written as
`*.partial` and renamed only when complete.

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

from . import filemodes

log = logging.getLogger("goldintel.backup")

KEEP_DEFAULT = 5
RESERVE_BYTES = 500 * 1024 * 1024          # leave this much free disk after a backup
PRE_MIGRATE_SKIP_S = 600                    # a backup this recent (e.g. the pre-update one) covers a migration
DAILY_S = 86_400
QUICK_CHECK_BUDGET_S = 10.0                 # longer than this at start-up: finish the check in the background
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


def keep_count(repo=None) -> int:
    v = os.environ.get("GOLDINTEL_BACKUP_KEEP")
    if v is None and repo is not None:
        try:
            v = repo.get_setting("backup.keep")
        except Exception:  # noqa: BLE001 - no settings table yet
            v = None
    try:
        return max(1, min(50, int(v))) if v not in (None, "") else KEEP_DEFAULT
    except (TypeError, ValueError):
        return KEEP_DEFAULT


def list_backups(db_path) -> list[dict]:
    """Complete backups of this database, newest first."""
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
        created = int(time.mktime(time.strptime(m["ts"], "%Y%m%d-%H%M%S")) * 1000)
        out.append({"name": f.name, "reason": m["reason"], "bytes": st.st_size, "created_at": created,
                    "mb": round(st.st_size / 1e6)})
    out.sort(key=lambda b: (b["created_at"], b["name"]), reverse=True)
    return out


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
        os.replace(tmp, f)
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


# ── making one ───────────────────────────────────────────────────────────
def create_backup(db_path, reason: str = "manual", *, keep: int | None = None, repo=None,
                  free_bytes=None, now: float | None = None) -> dict:
    """Write a rotating snapshot. Never raises: returns {"state": "ok"|"skipped"|"busy"|"error", ...}.
    `free_bytes` (a callable) and `now` are for tests."""
    reason = re.sub(r"[^a-z0-9-]", "-", reason.lower())[:24] or "manual"
    if not _is_file_db(db_path) or not Path(db_path).is_file() or Path(db_path).stat().st_size == 0:
        return {"state": "skipped", "reason": "no database file yet"}
    if not _LOCK.acquire(blocking=False):
        return {"state": "busy", "reason": "another backup is running"}
    t0 = time.monotonic()
    try:
        keep = keep or keep_count(repo)
        d = backup_dir(db_path)
        d.mkdir(parents=True, exist_ok=True)
        filemodes.private_dir(d)                         # copies of the 0600 database: owner-only (GB-104)
        conn = sqlite3.connect(str(db_path), timeout=60)
        try:
            conn.execute("PRAGMA busy_timeout = 60000")
            need = int(_used_bytes(conn) * 1.05) + RESERVE_BYTES
            free = (free_bytes or (lambda p: shutil.disk_usage(p).free))(d)
            existing = list_backups(db_path)
            drop = existing[keep - 1:] if len(existing) >= keep else []      # make room for the new one
            reclaim = sum(b["bytes"] for b in drop)
            if free + reclaim < need:
                msg = (f"not enough free disk for a backup: needs about {need // 1_000_000} MB, "
                       f"{free // 1_000_000} MB free")
                log.warning("backup (%s) skipped: %s", reason, msg)
                res = {"state": "skipped", "reason": "low_disk", "detail": msg, "at": int(time.time() * 1000),
                       "for": reason, "need_mb": need // 1_000_000, "free_mb": free // 1_000_000}
                _write_status(db_path, last=res)
                return res
            for b in drop:
                try:
                    (d / b["name"]).unlink()
                    log.info("backup: removed old backup %s (keeping %d)", b["name"], keep)
                except OSError as e:
                    log.warning("backup: couldn't remove %s: %s", b["name"], e)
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
            conn.execute("VACUUM INTO ?", (str(tmp),))
        finally:
            conn.close()
        chk = sqlite3.connect(str(tmp))
        try:
            ok = chk.execute("SELECT COUNT(*) FROM sqlite_master").fetchone()[0] >= 0
        finally:
            chk.close()
        if not ok:
            raise RuntimeError("the backup copy could not be read back")
        os.replace(tmp, final)
        secs = round(time.monotonic() - t0, 1)
        res = {"state": "ok", "name": final.name, "bytes": final.stat().st_size, "seconds": secs,
               "at": int(time.time() * 1000), "for": reason}
        log.info("backup (%s): %s, %d MB in %.1fs", reason, final.name, res["bytes"] // 1_000_000, secs)
        _write_status(db_path, last=res, last_ok=res)
        return res
    except Exception as e:  # noqa: BLE001 - a failed backup must never take the app down
        try:
            tmp.unlink(missing_ok=True)          # type: ignore[possibly-undefined]
        except (NameError, OSError):
            pass
        log.warning("backup (%s) failed: %s", reason, e)
        res = {"state": "error", "detail": str(e)[:300], "at": int(time.time() * 1000), "for": reason}
        _write_status(db_path, last=res)
        return res
    finally:
        _LOCK.release()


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
    newest = list_backups(db_path)[:1]
    if newest and now * 1000 - newest[0]["created_at"] < DAILY_S * 1000:
        return None
    last = read_status(db_path).get("last") or {}
    if last.get("reason") == "low_disk" and now * 1000 - (last.get("at") or 0) < 6 * 3600_000:
        return None                                   # don't re-check the disk every hour
    return create_backup(db_path, "daily", repo=repo)


# ── before a migration (one line in SQLiteRepository.migrate) ────────────
def _schema_fingerprint(repo) -> str:
    import hashlib
    import inspect
    from importlib import resources
    from .db import repository as r
    h = hashlib.sha256()
    try:
        h.update(resources.files("goldintel.db").joinpath("schema.sql").read_bytes())
    except OSError:
        pass
    for attr in ("SCHEMA_VERSION", "ADDED_COLUMNS", "MIGRATIONS"):
        h.update(repr(getattr(r, attr, None)).encode())
    try:
        h.update(inspect.getsource(type(repo).migrate).encode())
    except (OSError, TypeError):
        pass
    return h.hexdigest()[:20]


def before_migrate(repo) -> dict | None:
    """Back up an existing database before this code changes its schema for the first time.
    Cheap when nothing changed (a hash of the schema and migration code, kept in the backup
    folder). Never raises."""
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
            from .db.repository import LATEST_VERSION
            row = repo.conn.execute("SELECT MAX(version) FROM schema_migrations").fetchone()
            pending = row is not None and row[0] is not None and row[0] < LATEST_VERSION
        except Exception as exc:  # noqa: BLE001 - no schema_migrations table yet: the fingerprint decides
            log.warning("backup: schema_migrations unreadable; the fingerprint decides: %s", exc)
        if st.get("schema_fingerprint") == fp and not pending:
            return None
        newest = list_backups(path)[:1]
        if newest and time.time() * 1000 - newest[0]["created_at"] < PRE_MIGRATE_SKIP_S * 1000:
            res = {"state": "ok", "name": newest[0]["name"], "reused": True}
        else:
            repo.conn.commit()
            res = create_backup(path, "pre-migrate")
        if res.get("state") == "ok":
            _write_status(path, schema_fingerprint=fp)
        return res
    except Exception as e:  # noqa: BLE001
        log.warning("pre-migration backup: %s", e)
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
    f = _restore_request(db_path)
    if not f.exists():
        return None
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
    return {"enabled": _is_file_db(db_path), "dir": str(d), "keep": keep_count(repo),
            "backups": list_backups(db_path), "busy": busy(), "last": st.get("last"),
            "last_ok": st.get("last_ok"), "last_restore": st.get("last_restore"),
            "restore_pending": (_restore_request(db_path).exists()),
            "disk_free_mb": None if free is None else free // 1_000_000, "health": dict(HEALTH)}
