"""Archive of your own raw scans (H3): before maintenance deletes raw listings past the retention window, those of
your own addon scans are appended to compressed monthly files next to the database; `goldintel archive-restore`
puts them back.

Where: `<db dir>/<db file name without extension>-archive/raw-YYYY-MM.csv.gz` (month of the scan, UTC), mode 0600
in a 0700 folder. Each file is gzip; every prune appends one gzip member (readers see one CSV), the first member
starts with a header row naming every column (COLUMNS: the raw listing's columns, then its import batch's).
A member is compressed in memory, appended in one write and fsynced; when that fails the file is cut back to its
size before, nothing is deleted from the database, and the prune tries again next time. `manifest.json` in the same
folder lists the batches archived (so a batch is never written twice, also after a restore) and feeds the status
shown in GET /api/db/health. Blizzard snapshots are not archived: they are the shared, public data and are deleted
after their own window as before.

Restore (`restore()`, the CLI's archive-restore): idempotent. A listing already in the database under its
(batch_id, auction_ref) is skipped; a batch that still exists (by id, or by source + house + scan time) receives
its rows; a batch whose record is gone is recreated under its old id, marked as restored in `note`. Restored rows
older than the retention window are deleted again by the next maintenance (without being archived twice): raise
GOLDINTEL_RAW_RETENTION_DAYS first to keep them.
"""
from __future__ import annotations

import csv
import gzip
import io
import json
import logging
import os
import sqlite3
import time
from datetime import datetime, timezone
from pathlib import Path

log = logging.getLogger("goldintel.archive")

ARCHIVE_SOURCES = ("addon",)          # your own in-game scans (companion/importer.py stores them as 'addon')
OBS_COLUMNS = ("obs_id", "batch_id", "source", "market_id", "item_key", "item_id", "item_level", "auction_ref",
               "quantity", "unit_buyout", "stack_buyout", "bid", "time_left", "listing_count", "observed_at",
               "confidence")
BATCH_COLUMNS = ("batch_content_sha256", "batch_scope", "batch_complete", "batch_status", "batch_ingested_at",
                 "batch_note")
COLUMNS = OBS_COLUMNS + BATCH_COLUMNS
_TEXT = {"source", "market_id", "item_key", "auction_ref", "time_left", "batch_content_sha256", "batch_scope",
         "batch_status", "batch_note"}
MANIFEST = "manifest.json"
RESTORED_NOTE = "restored from archive"


def archive_dir(db_path: str | os.PathLike) -> Path:
    p = Path(db_path)
    return p.parent / f"{p.stem}-archive"


def month_of(ms: int) -> str:
    return datetime.fromtimestamp(ms / 1000, tz=timezone.utc).strftime("%Y-%m")


def _on_disk(db_path) -> bool:
    return bool(db_path) and str(db_path) != ":memory:" and not str(db_path).startswith("file:")


def _read_manifest(d: Path) -> dict:
    try:
        m = json.loads((d / MANIFEST).read_text(encoding="utf-8"))
        return m if isinstance(m, dict) and isinstance(m.get("batches"), dict) else {"batches": {}}
    except (OSError, ValueError):
        return {"batches": {}}


def _write_manifest(d: Path, m: dict) -> None:
    from ..filemodes import private_file
    tmp = d / (MANIFEST + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(m, f, separators=(",", ":"))
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, d / MANIFEST)       # only this process writes it; a failure leaves the old one (a repeat, never a loss)
    private_file(d / MANIFEST)


def _fsync_dir(d: Path) -> None:
    if os.name != "posix":
        return
    try:
        fd = os.open(d, os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        pass
    finally:
        os.close(fd)


def _cell(v) -> str:
    return "" if v is None else str(v)


def append_member(path: Path, rows: list[tuple], *, header: tuple = COLUMNS) -> int:
    """Append one gzip member with `rows` (a header row first when the file is new or empty), in one write,
    fsynced. On any failure the file is cut back to its size before and the error is raised. Returns bytes added."""
    from ..filemodes import private_file
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    # O_BINARY: without it Windows opens the descriptor in text mode and turns every 0x0A byte of the
    # compressed data into 0x0D 0x0A, which destroys the archive (found by the Windows build, 0.18.0)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND | getattr(os, "O_BINARY", 0), 0o600)
    try:
        size = os.fstat(fd).st_size
        if size == 0:
            w.writerow(header)
        w.writerows([[_cell(v) for v in r] for r in rows])
        data = gzip.compress(buf.getvalue().encode("utf-8"), mtime=0)
        try:
            view = memoryview(data)
            while view:
                n = os.write(fd, view)
                view = view[n:]
            os.fsync(fd)
        except BaseException:
            try:
                os.ftruncate(fd, size)
                os.fsync(fd)
            except OSError as e:
                log.error("archive %s: couldn't cut a failed write back (%s); its last member may be damaged",
                          path, e)
            raise
    finally:
        os.close(fd)
    private_file(path)
    return len(data)


def _batch_rows(conn, batch_id: int) -> tuple[dict | None, list[tuple]]:
    b = conn.execute("SELECT content_sha256, scope, complete, status, ingested_at, note FROM ingest_batch "
                     "WHERE batch_id=?", (batch_id,)).fetchone()
    have = {r[1] for r in conn.execute("PRAGMA table_info(auction_observation)")}
    cols = ", ".join(c if c in have else "NULL" for c in OBS_COLUMNS)
    rows = conn.execute(f"SELECT {cols} FROM auction_observation WHERE batch_id=? ORDER BY obs_id",
                        (batch_id,)).fetchall()
    meta = tuple(b) if b else (None,) * len(BATCH_COLUMNS)
    return (dict(zip(BATCH_COLUMNS, meta)) if b else None), [tuple(r) + meta for r in rows]


def archive_batches(repo, batch_ids: list[int]) -> set[int]:
    """Archive the raw rows of these batches (your own scans). Returns the ids that are safely archived (written
    and fsynced now, or before: the manifest) and may be deleted. A batch whose write failed is left out."""
    if not batch_ids:
        return set()
    path = getattr(repo, "path", ":memory:")
    if not _on_disk(path):
        return set(batch_ids)                       # nothing beside an in-memory database: nothing to keep
    from ..filemodes import private_dir
    d = archive_dir(path)
    try:
        new_dir = not d.exists()
        d.mkdir(parents=True, exist_ok=True)
        private_dir(d)
        if new_dir:
            _fsync_dir(d.parent)
    except OSError as e:
        log.warning("archive: can't create %s (%s): raw listings of your scans are kept for now", d, e)
        return set()
    manifest = _read_manifest(d)
    done = manifest["batches"]
    ok: set[int] = set()
    changed = False
    for bid in batch_ids:
        n_now = repo.conn.execute("SELECT COUNT(*) FROM auction_observation WHERE batch_id=?", (bid,)).fetchone()[0]
        prev = done.get(str(bid))
        if prev and int(prev.get("rows") or 0) >= n_now:
            ok.add(bid)                              # archived before (a delete that was cut short, or a restore)
            continue
        if n_now == 0:
            ok.add(bid)
            continue
        try:
            meta, rows = _batch_rows(repo.conn, bid)
            # a batch's rows are one scan: one observed_at, one month
            by_month: dict[str, list[tuple]] = {}
            for r in rows:
                by_month.setdefault(month_of(int(r[14])), []).append(r)
            files, added = [], 0
            for month, part in sorted(by_month.items()):
                f = d / f"raw-{month}.csv.gz"
                created = not f.exists()
                added += append_member(f, part)
                if created:
                    _fsync_dir(d)
                files.append(f.name)
        except (OSError, sqlite3.Error) as e:
            log.warning("archive: batch %s not archived (%s): its raw listings are kept, tried again next time", bid, e)
            continue
        done[str(bid)] = {"rows": len(rows), "files": files, "observed_at": int(rows[0][14]) if rows else None,
                          "market_id": rows[0][3] if rows else None, "at": int(time.time() * 1000), "bytes": added}
        changed = True
        ok.add(bid)
    if changed:
        try:
            _write_manifest(d, manifest)
        except OSError as e:                         # the files are written: a missing entry only means a repeat
            log.warning("archive: manifest not updated (%s)", e)
    return ok


def status(db_path) -> dict:
    """Where the archive is, its files and size, and the newest scan day archived (GET /api/db/health)."""
    if not _on_disk(db_path):
        return {"path": None, "files": 0, "bytes": 0, "last_archived_day": None, "batches": 0, "rows": 0}
    d = archive_dir(db_path)
    files = sorted(d.glob("raw-*.csv.gz")) if d.is_dir() else []
    m = _read_manifest(d) if d.is_dir() else {"batches": {}}
    last = max((int(v.get("observed_at") or 0) for v in m["batches"].values()), default=0)
    total = 0
    for f in files:
        try:
            total += f.stat().st_size
        except OSError:
            pass
    return {"path": str(d), "files": len(files), "bytes": total,
            "last_archived_day": datetime.fromtimestamp(last / 1000, tz=timezone.utc).strftime("%Y-%m-%d") if last else None,
            "batches": len(m["batches"]), "rows": sum(int(v.get("rows") or 0) for v in m["batches"].values()),
            "sources": list(ARCHIVE_SOURCES)}


# ── restore ──────────────────────────────────────────────────────────────────
def _value(col: str, s: str):
    if s == "":
        return None if col not in ("item_key", "auction_ref", "source", "market_id") else ""
    if col in _TEXT:
        return s
    try:
        return int(s)
    except ValueError:
        return float(s)


def read_archive(path: str | os.PathLike):
    """The rows of an archive file as dicts (every gzip member; one header)."""
    with gzip.open(path, "rt", encoding="utf-8", newline="") as f:
        r = csv.reader(f)
        header = next(r, None)
        if not header:
            return
        unknown = [c for c in header if c not in COLUMNS]
        if unknown:
            raise ValueError(f"{path}: not a raw-listings archive (unknown columns {unknown[:3]})")
        for row in r:
            if row == header:
                continue                             # a header repeated by a hand-made concatenation
            yield {c: _value(c, v) for c, v in zip(header, row)}


def restore(repo, path: str | os.PathLike, *, now: int | None = None) -> dict:
    """Put an archive file's rows back (module doc). Returns counts."""
    now = now or int(time.time() * 1000)
    c = repo.conn
    if c.in_transaction:
        c.commit()
    by_batch: dict[int, list[dict]] = {}
    read = 0
    for r in read_archive(path):
        read += 1
        by_batch.setdefault(int(r["batch_id"]), []).append(r)
    out: dict[str, int] = {"rows_read": read, "inserted": 0, "already_present": 0, "batches_existing": 0,
                           "batches_recreated": 0, "skipped_unknown_house": 0}
    markets = {r[0] for r in c.execute("SELECT market_id FROM market")}
    for bid, rows in sorted(by_batch.items()):
        first = rows[0]
        if first["market_id"] not in markets:
            out["skipped_unknown_house"] += len(rows)
            log.warning("archive-restore: house %s is unknown here: %d row(s) of batch %s skipped",
                        first["market_id"], len(rows), bid)
            continue
        c.execute("BEGIN IMMEDIATE")
        try:
            b = c.execute("SELECT batch_id, source, market_id, observed_at FROM ingest_batch WHERE batch_id=?",
                          (bid,)).fetchone()
            target = None
            if b and (b[1], b[2], b[3]) == (first["source"], first["market_id"], first["observed_at"]):
                target = bid
            else:
                same = c.execute("SELECT batch_id FROM ingest_batch WHERE source=? AND market_id=? AND observed_at=? "
                                 "ORDER BY batch_id LIMIT 1",
                                 (first["source"], first["market_id"], first["observed_at"])).fetchone()
                target = same[0] if same else None
            if target is not None:
                out["batches_existing"] += 1
            else:
                new_id = None if b else bid              # the old id when it is free (dedup key stays the same)
                sha = f"restored:{bid}:{first.get('batch_content_sha256') or ''}"
                cur = c.execute(
                    """INSERT INTO ingest_batch (batch_id, source, content_sha256, market_id, observed_at, ingested_at,
                         complete, scope, rows_accepted, status, note) VALUES (?,?,?,?,?,?,?,?,0,?,?)""",
                    (new_id, first["source"], sha, first["market_id"], first["observed_at"], now,
                     first.get("batch_complete") if first.get("batch_complete") is not None else 1,
                     first.get("batch_scope") or "all", first.get("batch_status") or "ok",
                     f"{RESTORED_NOTE} {Path(path).name} (batch {bid})"))
                target = cur.lastrowid
                out["batches_recreated"] += 1
            have = {r[0] for r in c.execute("SELECT auction_ref FROM auction_observation WHERE batch_id=?", (target,))}
            fresh = []
            for r in rows:
                if r["auction_ref"] in have:
                    out["already_present"] += 1
                    continue
                have.add(r["auction_ref"])
                fresh.append((target, r["source"], r["market_id"], r["item_key"], r["item_id"], r["item_level"],
                              r["auction_ref"], r["quantity"], r["unit_buyout"], r["stack_buyout"], r["bid"],
                              r["time_left"], r["listing_count"] if r["listing_count"] is not None else 1,
                              r["observed_at"], r["confidence"]))
            c.executemany(
                """INSERT INTO auction_observation (batch_id, source, market_id, item_key, item_id, item_level,
                     auction_ref, quantity, unit_buyout, stack_buyout, bid, time_left, listing_count, observed_at,
                     confidence) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""", fresh)
            if fresh:
                c.execute("UPDATE ingest_batch SET rows_accepted = rows_accepted + ? WHERE batch_id=? AND note LIKE ?",
                          (len(fresh), target, RESTORED_NOTE + "%"))
            c.commit()
        except BaseException:
            c.rollback()
            raise
        out["inserted"] += len(fresh)
    if out["inserted"]:
        repo.set_setting("raw.changed_at", now)     # cached analyses re-read the newest observation (maintenance.py)
    return {"file": str(path), **out}
