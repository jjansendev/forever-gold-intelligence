"""catch-up-prune: removes exactly what prune() would, by copying the rows to keep into a fresh table, in one
transaction, with your own scans archived first; refuses while Gold Intel is running."""
from __future__ import annotations

import shutil
import sqlite3
import time

import pytest

from goldintel import cli, maintenance
from goldintel.db import archive
from goldintel.db.repository import SQLiteRepository
from goldintel.markets import Market
from goldintel.models import ObservationIn
from test_db_archive import DAY, M, _db, _rows

PROV = "forever.us.pvp.prov"


def _sample(path, now):
    repo = _db(path, now, addon_ages=(0.5, 3, 9, 11, 15), blizzard_ages=(0.2, 2, 5, 8))
    repo.upsert_market(Market(PROV, "us", "pvp", "alliance", "faction", True))
    for i, age_h in enumerate((1, 8)):
        repo.write_batch(source="blizzard_api", content_sha256=f"p{i}", market_id=PROV,
                         observed_at=now - age_h * 3_600_000, complete=True, rejections=[],
                         observations=[ObservationIn(item_id=2589, quantity=1, unit_buyout=80, auction_ref=f"p{i}")])
    return repo


def _ids(repo):
    return [r["obs_id"] for r in repo.query("SELECT obs_id FROM auction_observation ORDER BY obs_id")]


def test_removes_exactly_what_prune_removes(tmp_path):
    now = int(time.time() * 1000)
    (tmp_path / "a").mkdir()
    a = _sample(tmp_path / "a" / "gi.db", now)
    b_path = tmp_path / "b" / "gi.db"
    (tmp_path / "b").mkdir()
    a.commit()
    a.conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    shutil.copy(a.path, b_path)
    b = SQLiteRepository(str(b_path))
    plan = maintenance.catch_up_plan(b, now)
    maintenance.prune(a, now, force=True)
    out = maintenance.catch_up_prune(b, now)
    assert _ids(b) == _ids(a) and _rows(b) == _rows(a)
    assert out["removed_rows"] == plan["remove_rows_about"] > 0 and out["kept_rows"] == len(_ids(a))
    # same indexes, the dedup index still enforced, and new rows still get new ids
    idx = {r[0] for r in b.conn.execute("SELECT name FROM sqlite_master WHERE type='index' "
                                         "AND tbl_name='auction_observation' AND name NOT LIKE 'sqlite_%'")}
    assert {"ix_obs_item_time", "ux_obs_batch_ref"} <= idx
    keep = b.one("SELECT batch_id, auction_ref FROM auction_observation LIMIT 1")
    with pytest.raises(sqlite3.IntegrityError):
        b.conn.execute("INSERT INTO auction_observation (batch_id, source, market_id, item_key, item_id, auction_ref, "
                       "quantity, observed_at, confidence) VALUES (?, 'addon', ?, '1', 1, ?, 1, 1, 1)",
                       (keep["batch_id"], M, keep["auction_ref"]))
    b.conn.rollback()
    top = b.one("SELECT seq FROM sqlite_sequence WHERE name='auction_observation'")["seq"]
    assert top >= max(_ids(b))
    # your own old scans were archived, like prune() does
    got = [r for f in sorted((tmp_path / "b" / "gi-archive").glob("raw-*.csv.gz")) for r in archive.read_archive(f)]
    assert len(got) == 2 * 3 and {r["source"] for r in got} == {"addon"}
    assert (b.get_setting("maintenance") or {}).get("catch_up") is True
    assert maintenance.catch_up_plan(b, now)["remove_scans"] == 0


def test_a_failure_leaves_the_database_as_it_was(tmp_path, monkeypatch):
    now = int(time.time() * 1000)
    repo = _sample(tmp_path / "gi.db", now)
    before = _rows(repo)
    real = repo.conn

    class Breaks:
        def __init__(self, c):
            self.c = c

        def execute(self, sql, *a):
            if sql.startswith("ALTER TABLE auction_observation_new"):
                raise sqlite3.OperationalError("disk I/O error (test)")
            return self.c.execute(sql, *a)

        def __getattr__(self, name):
            return getattr(self.c, name)
    monkeypatch.setattr(repo, "conn", Breaks(real))
    with pytest.raises(sqlite3.OperationalError):
        maintenance.catch_up_prune(repo, now)
    monkeypatch.setattr(repo, "conn", real)
    assert _rows(repo) == before
    assert not real.execute("SELECT 1 FROM sqlite_master WHERE name='auction_observation_new'").fetchone()


def test_an_unarchivable_scan_of_yours_is_kept(tmp_path, monkeypatch):
    now = int(time.time() * 1000)
    repo = _sample(tmp_path / "gi.db", now)
    monkeypatch.setattr(archive, "archive_batches", lambda repo, ids: set())
    out = maintenance.catch_up_prune(repo, now)
    assert out["unarchived_kept"] == 2
    assert repo.one("SELECT COUNT(*) n FROM auction_observation WHERE source='addon' AND observed_at < ?",
                    (now - 10 * DAY,))["n"] == 6


def test_nothing_overdue_changes_nothing(tmp_path):
    now = int(time.time() * 1000)
    repo = _db(tmp_path / "gi.db", now, addon_ages=(1,), blizzard_ages=(1,))
    before = _rows(repo)
    assert maintenance.catch_up_prune(repo, now)["removed_rows"] == 0 and _rows(repo) == before


def test_the_command_shows_a_plan_without_yes_and_refuses_while_running(tmp_path, monkeypatch, capsys):
    now = int(time.time() * 1000)
    repo = _sample(tmp_path / "gi.db", now)
    before = _rows(repo)
    repo.close()
    monkeypatch.setattr(cli, "other_server", lambda db: None)
    assert cli.main(["--db", str(tmp_path / "gi.db"), "catch-up-prune"]) == 0
    assert "Nothing changed" in capsys.readouterr().out
    assert _rows(SQLiteRepository(str(tmp_path / "gi.db"))) == before
    monkeypatch.setattr(cli, "other_server", lambda db: 4242)
    assert cli.main(["--db", str(tmp_path / "gi.db"), "catch-up-prune", "--yes"]) == 2
    assert "quit it first" in capsys.readouterr().out
    assert _rows(SQLiteRepository(str(tmp_path / "gi.db"))) == before
    monkeypatch.setattr(cli, "other_server", lambda db: None)
    assert cli.main(["--db", str(tmp_path / "gi.db"), "catch-up-prune", "--yes"]) == 0
    assert "Done in" in capsys.readouterr().out


def test_the_default_is_the_installed_app_database_never_a_new_file_here(tmp_path, monkeypatch, capsys):
    now = int(time.time() * 1000)
    app = tmp_path / "app" / "goldintel.db"
    app.parent.mkdir()
    _sample(app, now).close()
    here = tmp_path / "here"
    here.mkdir()
    monkeypatch.chdir(here)
    monkeypatch.delenv("GOLDINTEL_DB", raising=False)
    monkeypatch.setattr(cli, "other_server", lambda db: None)
    monkeypatch.setattr(cli, "_installed_db", lambda: str(app))
    (here / "goldintel.db").write_bytes(b"")          # a stray empty file in the working folder is ignored
    assert cli.main(["catch-up-prune"]) == 0
    out = capsys.readouterr().out
    assert str(app) in out and "scans to remove" in out
    monkeypatch.setattr(cli, "_installed_db", lambda: None)
    (here / "goldintel.db").unlink()
    assert cli.main(["catch-up-prune", "--yes"]) == 2
    assert "No Gold Intel database" in capsys.readouterr().out and not (here / "goldintel.db").exists()


def test_a_database_without_listings_is_refused(tmp_path, monkeypatch, capsys):
    SQLiteRepository(str(tmp_path / "empty.db")).close()
    monkeypatch.setattr(cli, "other_server", lambda db: None)
    assert cli.main(["--db", str(tmp_path / "empty.db"), "catch-up-prune", "--yes"]) == 2
    assert "no raw listings" in capsys.readouterr().out
