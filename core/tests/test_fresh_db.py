"""fresh-db: a new small database with everything except raw listings and caches; the old file is kept untouched."""
from __future__ import annotations

import hashlib
import sqlite3
import time

import pytest

from goldintel import cli, freshdb
from goldintel.db.repository import SQLiteRepository
from test_db_archive import _db


def _dump(path, skip=()):
    c = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    out = {}
    for (t,) in c.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"):
        if t not in skip:
            out[t] = sorted(map(repr, c.execute(f'SELECT * FROM "{t}"').fetchall()))
    seq = dict(c.execute("SELECT name, seq FROM sqlite_sequence"))
    c.close()
    return out, seq


def _old(tmp_path):
    now = int(time.time() * 1000)
    repo = _db(tmp_path / "goldintel.db", now, addon_ages=(0.5, 3), blizzard_ages=(0.2, 2))
    repo.set_setting("my.setting", {"keep": "me"})
    repo.conn.execute("INSERT INTO ingest_rejection (batch_id, row_ref, reason) SELECT batch_id, 'r', 'x' FROM ingest_batch LIMIT 1")
    repo.commit()
    repo.conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    repo.close()
    return str(tmp_path / "goldintel.db")


def test_everything_but_raw_listings_and_caches_comes_across_and_the_old_file_is_kept(tmp_path, monkeypatch, capsys):
    db = _old(tmp_path)
    before, seq_before = _dump(db)
    digest = hashlib.sha256(open(db, "rb").read()).hexdigest()
    assert before["auction_observation"] and before["ingest_batch"] and before["price_daily"] is not None
    monkeypatch.setattr(cli, "other_server", lambda p: None)

    assert cli.main(["--db", db, "fresh-db"]) == 0                       # the plan only
    assert "Nothing changed" in capsys.readouterr().out
    assert hashlib.sha256(open(db, "rb").read()).hexdigest() == digest

    assert cli.main(["--db", db, "fresh-db", "--yes"]) == 0
    out = capsys.readouterr().out
    kept = out.split("kept as: ")[1].splitlines()[0].strip()
    assert hashlib.sha256(open(kept, "rb").read()).hexdigest() == digest   # byte for byte the old database
    after, seq_after = _dump(db)
    for t in freshdb.SKIP:
        assert after[t] == [], t
    for t, rows in before.items():
        if t in freshdb.SKIP or t in freshdb.NEVER:
            continue
        assert set(rows) <= set(after[t]), t                              # every old row is there
        if t in ("ingest_batch", "user_setting", "market", "price_daily", "demand2_daily"):
            assert rows == after[t], t
    assert seq_after["auction_observation"] >= seq_before["auction_observation"]   # ids are never reused
    assert seq_after["ingest_batch"] >= seq_before["ingest_batch"]
    repo = SQLiteRepository(db)                                           # opens as a normal database
    assert repo.get_setting("my.setting") == {"keep": "me"}
    assert repo.conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    repo.close()


def test_refuses_while_running_and_cleans_up_after_a_failure(tmp_path, monkeypatch, capsys):
    db = _old(tmp_path)
    digest = hashlib.sha256(open(db, "rb").read()).hexdigest()
    monkeypatch.setattr(cli, "other_server", lambda p: 4242)
    assert cli.main(["--db", db, "fresh-db", "--yes"]) == 2
    assert "quit it first" in capsys.readouterr().out
    monkeypatch.setattr(cli, "other_server", lambda p: None)
    real = freshdb._columns

    def boom(conn, schema, table):
        if table == "user_setting" and schema == "old":
            raise sqlite3.OperationalError("disk I/O error (test)")
        return real(conn, schema, table)
    monkeypatch.setattr(freshdb, "_columns", boom)
    with pytest.raises(sqlite3.OperationalError):
        cli.main(["--db", db, "fresh-db", "--yes"])
    assert sorted(p.name for p in tmp_path.iterdir() if "fresh-new" in p.name or "before-fresh" in p.name) == []
    assert hashlib.sha256(open(db, "rb").read()).hexdigest() == digest
    monkeypatch.setattr(freshdb, "_columns", real)
    (tmp_path / "goldintel.db.fresh-new").write_bytes(b"left over")
    with pytest.raises(FileExistsError):
        cli.main(["--db", db, "fresh-db", "--yes"])
    assert hashlib.sha256(open(db, "rb").read()).hexdigest() == digest
