"""H3: raw listings of your own scans are archived before retention deletes them; archive-restore puts them back."""
from __future__ import annotations

import gzip
import json
import os
import stat
import time

import pytest

from goldintel import maintenance
from goldintel.cli import main as cli_main
from goldintel.db import archive
from goldintel.db.repository import SQLiteRepository
from goldintel.markets import Market
from goldintel.models import ObservationIn

M = "forever.us.pvp.horde"
DAY = 86_400_000


def _db(path, now, *, addon_ages=(1, 12, 15), blizzard_ages=(1, 6), rows=3):
    repo = SQLiteRepository(str(path))
    repo.upsert_market(Market(M, "us", "pvp", "horde", "faction", False))
    for i, age in enumerate(addon_ages):
        repo.write_batch(source="addon", content_sha256=f"a{i}", market_id=M, observed_at=now - age * DAY,
                         complete=True, rejections=[],
                         observations=[ObservationIn(item_id=2589 + j, quantity=1 + j, unit_buyout=100 + j,
                                                     auction_ref=f"a{i}-{j}", time_left="LONG") for j in range(rows)])
    for i, age in enumerate(blizzard_ages):
        repo.write_batch(source="blizzard_api", content_sha256=f"b{i}", market_id=M, observed_at=now - age * DAY,
                         complete=True, rejections=[],
                         observations=[ObservationIn(item_id=2589, quantity=1, unit_buyout=90, auction_ref=f"b{i}")])
    return repo


def _rows(repo, where="1=1", params=()):
    return repo.query(f"SELECT batch_id, source, market_id, item_key, item_id, item_level, auction_ref, quantity, "
                      f"unit_buyout, stack_buyout, bid, time_left, listing_count, observed_at, confidence "
                      f"FROM auction_observation WHERE {where} ORDER BY batch_id, auction_ref", params)


def test_prune_archives_own_scans_first_and_deletes_them_after(tmp_path):
    now = int(time.time() * 1000)
    repo = _db(tmp_path / "gi.db", now)
    old_own = _rows(repo, "source='addon' AND observed_at < ?", (now - 10 * DAY,))
    assert len(old_own) == 6
    maintenance.prune(repo, now, force=True)
    # own scans older than 10 days and Blizzard snapshots older than 4 days are gone from the database
    assert repo.one("SELECT COUNT(*) n FROM auction_observation WHERE source='addon'")["n"] == 3
    assert repo.one("SELECT COUNT(*) n FROM auction_observation WHERE source='blizzard_api'")["n"] == 1
    d = tmp_path / "gi-archive"
    files = sorted(d.glob("raw-*.csv.gz"))
    assert files
    if os.name == "posix":                      # Windows has no owner-only mode bits; the user profile's ACL applies
        assert all(stat.S_IMODE(f.stat().st_mode) == 0o600 for f in files)
        assert stat.S_IMODE(d.stat().st_mode) == 0o700
    got = [r for f in files for r in archive.read_archive(f)]
    assert len(got) == 6 and {r["source"] for r in got} == {"addon"}       # Blizzard snapshots are not archived
    with gzip.open(files[0], "rt") as fh:
        assert fh.readline().strip().split(",") == list(archive.COLUMNS)    # a header naming every column
    keyed = {(r["batch_id"], r["auction_ref"]): r for r in got}
    for r in old_own:
        a = keyed[(r["batch_id"], r["auction_ref"])]
        assert {k: a[k] for k in r} == r                                    # every value, with its type
    st = archive.status(str(tmp_path / "gi.db"))
    assert st["files"] == len(files) and st["batches"] == 2 and st["rows"] == 6 and st["bytes"] > 0
    assert st["last_archived_day"] == time.strftime("%Y-%m-%d", time.gmtime((now - 12 * DAY) / 1000))
    repo.close()


def test_appends_are_gzip_members_with_one_header(tmp_path):
    f = tmp_path / "raw-2026-12.csv.gz"
    archive.append_member(f, [tuple(range(len(archive.COLUMNS)))])
    archive.append_member(f, [tuple(range(len(archive.COLUMNS)))])
    with gzip.open(f, "rt") as fh:
        lines = fh.read().splitlines()
    assert len(lines) == 3 and lines[0].startswith("obs_id,batch_id,")


def test_a_failed_archive_write_keeps_the_rows(tmp_path, monkeypatch, caplog):
    now = int(time.time() * 1000)
    repo = _db(tmp_path / "gi.db", now)

    def disk_full(path, rows, **kw):
        raise OSError(28, "No space left on device")
    monkeypatch.setattr(archive, "append_member", disk_full)
    maintenance.prune(repo, now, force=True)
    assert repo.one("SELECT COUNT(*) n FROM auction_observation WHERE source='addon'")["n"] == 9    # nothing deleted
    assert repo.one("SELECT COUNT(*) n FROM auction_observation WHERE source='blizzard_api'")["n"] == 1  # as before
    assert "couldn't be archived" in caplog.text
    monkeypatch.undo()
    maintenance.prune(repo, now + 2 * 3_600_000, force=True)                 # next run: archived, then deleted
    assert repo.one("SELECT COUNT(*) n FROM auction_observation WHERE source='addon'")["n"] == 3
    repo.close()


def test_a_failed_write_is_cut_back(tmp_path, monkeypatch):
    f = tmp_path / "raw-2026-12.csv.gz"
    archive.append_member(f, [tuple(range(len(archive.COLUMNS)))])
    size = f.stat().st_size
    real = os.write
    monkeypatch.setattr(os, "write", lambda fd, data: real(fd, bytes(data)[:5]) and (_ for _ in ()).throw(OSError(28, "full")))
    with pytest.raises(OSError):
        archive.append_member(f, [tuple(range(len(archive.COLUMNS)))])
    monkeypatch.undo()
    assert f.stat().st_size == size                                         # the half-written member is removed
    assert len(list(archive.read_archive(f))) == 1


def test_restore_round_trip_is_idempotent(tmp_path, capsys):
    now = int(time.time() * 1000)
    db = tmp_path / "gi.db"
    repo = _db(db, now)
    old_own = _rows(repo, "source='addon' AND observed_at < ?", (now - 10 * DAY,))
    batches = {r["batch_id"] for r in old_own}
    maintenance.prune(repo, now, force=True)
    # the import log forgets one of the batches (as prune_ingest_log does once its rows are gone)
    gone = min(batches)
    repo.conn.execute("DELETE FROM ingest_rejection WHERE batch_id=?", (gone,))
    repo.conn.execute("DELETE FROM ingest_batch WHERE batch_id=?", (gone,))
    repo.commit()
    repo.close()
    files = sorted((tmp_path / "gi-archive").glob("raw-*.csv.gz"))
    for f in files:
        assert cli_main(["archive-restore", str(f), "--db", str(db)]) == 0
    out = json.loads(capsys.readouterr().out.split("\n}\n")[0] + "\n}")
    assert out["rows_read"] >= 3
    repo = SQLiteRepository(str(db))
    assert _rows(repo, "source='addon' AND observed_at < ?", (now - 10 * DAY,)) == old_own     # the same rows back
    b = repo.one("SELECT * FROM ingest_batch WHERE batch_id=?", (gone,))
    assert b and b["note"].startswith(archive.RESTORED_NOTE) and b["source"] == "addon" and b["rows_accepted"] == 3
    kept = repo.one("SELECT note FROM ingest_batch WHERE batch_id=?", (max(batches),))
    assert kept["note"] is None or not kept["note"].startswith(archive.RESTORED_NOTE)    # an existing batch is reused
    repo.close()
    for f in files:                                                          # again: nothing added
        assert cli_main(["--db", str(db), "archive-restore", str(f)]) == 0
    res = [json.loads(chunk + "}") for chunk in capsys.readouterr().out.split("\n}") if chunk.strip()]
    assert sum(r["inserted"] for r in res) == 0 and sum(r["already_present"] for r in res) == 6
    repo = SQLiteRepository(str(db))
    assert repo.one("SELECT COUNT(*) n FROM auction_observation WHERE source='addon'")["n"] == 9
    # the next maintenance deletes them again without writing them to the archive a second time
    sizes = [f.stat().st_size for f in files]
    maintenance.prune(repo, now + 2 * 3_600_000, force=True)
    assert repo.one("SELECT COUNT(*) n FROM auction_observation WHERE source='addon'")["n"] == 3
    assert [f.stat().st_size for f in files] == sizes
    repo.close()


def test_restore_refuses_a_file_that_is_not_an_archive(tmp_path, capsys):
    db = tmp_path / "gi.db"
    SQLiteRepository(str(db)).close()
    bad = tmp_path / "x.csv.gz"
    with gzip.open(bad, "wt") as fh:
        fh.write("name,price\nfoo,1\n")
    assert cli_main(["archive-restore", str(bad), "--db", str(db)]) == 1
    assert "not a raw-listings archive" in capsys.readouterr().err


def test_in_memory_databases_prune_as_before():
    now = int(time.time() * 1000)
    repo = _db(":memory:", now)
    maintenance.prune(repo, now, force=True)
    assert repo.one("SELECT COUNT(*) n FROM auction_observation WHERE source='addon'")["n"] == 3


def test_the_archive_is_written_in_binary_mode(tmp_path):
    """Every byte value survives (0x0A inside compressed data must not become 0x0D 0x0A on Windows), and the
    descriptor is opened with O_BINARY where the platform has it."""
    import inspect
    assert 'getattr(os, "O_BINARY", 0)' in inspect.getsource(archive.append_member)
    f = tmp_path / "raw-2026-01.csv.gz"
    rows = [tuple(f"v{i}-{c}\n" if c == "auction_ref" else i for c in archive.COLUMNS) for i in range(400)]
    archive.append_member(f, rows)
    archive.append_member(f, rows[:7])
    got = list(archive.read_archive(f))
    assert len(got) == 407
