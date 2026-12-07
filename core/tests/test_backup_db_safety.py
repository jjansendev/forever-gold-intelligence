"""Bug hunt remediation: backup safety, clock sanity, re-key resumability, start paths, writer fairness,
lock diagnostics and prune (GB-007 ... GB-166, fix agent 'backupdb'). Each test is its GB's reproduction
(docs/audits/full-system-bug-hunt/reproductions/{dbperf,edge,companion}) turned into an assertion."""
import contextlib
import json
import os
import sqlite3
import subprocess
import sys
import textwrap
import threading
import time
from pathlib import Path

import pytest

from goldintel import backup, maintenance
from goldintel.db import repository as repo_mod
from goldintel.db.repository import SQLiteRepository
from goldintel.markets import Market
from goldintel.models import ObservationIn

CORE = str(Path(__file__).resolve().parents[1])
DAY = 86_400_000
M = "forever.us.house-110"


def make_db(path, rows=20):
    r = SQLiteRepository(str(path))
    for i in range(rows):
        r.set_setting(f"k{i}", {"v": i})
    r.commit()
    r.close()
    return str(path)


def used_bytes(db):
    c = sqlite3.connect(db)
    try:
        return c.execute("PRAGMA page_size").fetchone()[0] * (
            c.execute("PRAGMA page_count").fetchone()[0] - c.execute("PRAGMA freelist_count").fetchone()[0])
    finally:
        c.close()


def run_py(code, timeout=60):
    return subprocess.run([sys.executable, "-c", textwrap.dedent(code)], cwd=CORE, capture_output=True,
                          text=True, timeout=timeout)


# ── 1.6 backup safety ───────────────────────────────────────────────────────
def test_gb007_pre_migrate_fingerprint_is_the_same_in_every_process():
    code = """
        from goldintel import backup
        from goldintel.db.repository import SQLiteRepository
        print(backup._schema_fingerprint(SQLiteRepository(":memory:")))
    """
    outs = {run_py(code).stdout.strip() for _ in range(3)}
    assert len(outs) == 1 and len(next(iter(outs))) == 20, outs


def test_gb007_a_new_process_opening_a_migrated_database_makes_no_backup(tmp_path):
    db = make_db(tmp_path / "gi.db")
    c = sqlite3.connect(db)
    c.execute("PRAGMA user_version = 0")          # the stamp is gone (e.g. a schema cookie change): migrate() runs
    c.commit()
    c.close()
    res = run_py(f"""
        from goldintel import backup
        backup.PRE_MIGRATE_SKIP_S = 0
        from goldintel.db.repository import SQLiteRepository
        SQLiteRepository({db!r}).close()
    """)
    assert res.returncode == 0, res.stderr
    assert backup.list_backups(db) == []           # same code, same schema: no full copy (was one per process)


def _old_keys_db(path):
    repo = SQLiteRepository(str(path))
    repo.upsert_market(Market(M, "us", "pvp", "alliance", "faction", False))
    t0 = 20780 * DAY + 3_600_000
    for h in range(3):
        obs = [ObservationIn(item_id=2589, quantity=5, unit_buyout=100 + i, auction_ref=f"bz:{h}{i}",
                             variant=f"bz:;28={1000 + i}") for i in range(40)]          # old per-auction keys
        repo.write_batch(source="blizzard_api", content_sha256=f"h{h}", market_id=M, observed_at=t0 + h * 3_600_000,
                         complete=True, observations=obs, rejections=[])
    return repo


class Crash(Exception):
    pass


def test_gb010_rekey_reuses_a_recent_backup_and_backs_up_only_once(tmp_path):
    from goldintel.ingest import variants
    db = str(tmp_path / "gi.db")
    repo = _old_keys_db(db)
    pre = backup.create_backup(db, "pre-migrate")
    assert pre["state"] == "ok"
    calls = []
    spy = lambda p, reason: calls.append(reason) or {"state": "ok", "name": "x"}   # noqa: E731

    @contextlib.contextmanager
    def turn(what):
        if what.endswith("daily prices"):
            raise Crash("signal 15")
        yield
    with pytest.raises(Crash):
        variants.auto_rekey(db, repo, backup=spy, turn=turn)
    assert calls == []                                   # the pre-migrate copy of a minute ago covers it
    assert repo.get_setting(variants.PROGRESS_SETTING)["backup"] == pre["name"]
    # restart while it runs, the reused backup now older than 10 minutes: still no new copy
    res = variants.auto_rekey(db, repo, backup=spy, recent=lambda p, s: None)
    assert res["state"] == "done" and calls == [] and res["backup"] == pre["name"]
    assert len(backup.list_backups(db)) == 1
    repo.close()


def test_gb012_interrupted_rekey_rebuilds_the_daily_prices_on_the_next_start():
    """repro_rekey_interrupt.py: stopped at the first daily-price turn."""
    from goldintel.ingest import variants
    repo = _old_keys_db(":memory:")

    @contextlib.contextmanager
    def turn(what):
        if what.endswith("daily prices"):
            raise Crash("app stopped")
        yield
    with pytest.raises(Crash):
        variants.rekey_history(repo, turn=turn)
    assert [r["item_key"] for r in repo.query("SELECT DISTINCT item_key FROM auction_observation")] == ["2589"]
    res = variants.auto_rekey(":memory:", repo, backup=lambda p, r: {"state": "ok", "name": "x"})
    assert res["state"] == "done", res                    # was 'nothing': phase 2 lost for good
    assert repo.one("SELECT COUNT(*) n FROM price_daily WHERE item_key='2589'")["n"] > 0
    assert variants.pending_cells(repo) == 0


def test_gb012_rekey_is_marked_done_only_when_complete():
    from goldintel.ingest import variants
    repo = _old_keys_db(":memory:")
    n = {"turns": 0}

    @contextlib.contextmanager
    def turn(what):
        if what.endswith("daily prices"):
            n["turns"] += 1
            if n["turns"] == 1:
                raise Crash("stop")
        yield
    with pytest.raises(Crash):
        variants.auto_rekey(":memory:", repo, backup=lambda p, r: {"state": "ok", "name": "x"}, turn=turn)
    assert repo.get_setting(variants.REKEY_SETTING) is None and variants.pending_cells(repo) > 0


def test_gb012_repairs_a_rekey_an_older_version_stamped_nothing():
    from goldintel.ingest import variants
    repo = _old_keys_db(":memory:")
    repo.conn.execute("UPDATE auction_observation SET item_key='2589|bz:5;'")        # moved, never rolled up
    repo.set_setting(variants.REKEY_SETTING, {"state": "nothing", "at": 1, "rows": 0})
    repo.commit()
    res = variants.auto_rekey(":memory:", repo)
    assert res["state"] == "repaired" and repo.one(
        "SELECT COUNT(*) n FROM price_daily WHERE item_key='2589|bz:5;'")["n"] > 0
    assert variants.auto_rekey(":memory:", repo)["state"] == "already"


def test_gb008_a_failed_copy_never_costs_a_backup(tmp_path, monkeypatch):
    """e07 part 2: the disk fills after the space check; keep=1."""
    db = make_db(tmp_path / "gi.db")
    first = backup.create_backup(db, "daily", keep=1)
    assert first["state"] == "ok"
    real = os.replace

    def full(src, dst):
        if str(src).endswith(".partial"):
            raise OSError(28, "No space left on device")
        return real(src, dst)
    monkeypatch.setattr(backup.os, "replace", full)
    res = backup.create_backup(db, "daily", keep=1)
    assert res["state"] == "error"
    assert [b["name"] for b in backup.list_backups(db)] == [first["name"]]      # was []: rotated before the copy
    assert backup.list_partials(db) == []


def test_gb008_free_disk_check_is_twice_the_database_plus_1gb(tmp_path):
    db = make_db(tmp_path / "gi.db")
    need = 2 * used_bytes(db) + 1024 ** 3
    assert backup.create_backup(db, "manual", free_bytes=lambda p: need - 1)["state"] == "skipped"
    assert backup.create_backup(db, "manual", free_bytes=lambda p: need)["state"] == "ok"


def test_gb008_decision3_keep_5_under_2gb_3_above(tmp_path, monkeypatch):
    assert backup.default_keep(100 * 1024 ** 2) == 5 and backup.default_keep(2 * 1024 ** 3) == 3
    db = make_db(tmp_path / "gi.db")
    monkeypatch.delenv("GOLDINTEL_BACKUP_KEEP", raising=False)
    assert backup.keep_count(None, db) == 5
    monkeypatch.setattr(backup, "BIG_DB_BYTES", 1)
    assert backup.keep_count(None, db) == 3
    monkeypatch.setenv("GOLDINTEL_BACKUP_KEEP", "7")
    assert backup.keep_count(None, db) == 7                                    # still configurable


def test_gb009_partials_are_listed_cleaned_and_never_counted(tmp_path):
    db = make_db(tmp_path / "gi.db")
    d = backup.backup_dir(db)
    d.mkdir(parents=True, exist_ok=True)
    (d / "gi-20261128-222451-daily.db.partial").write_bytes(b"x" * 1000)
    (d / "gi-20261128-222451-daily.db.partial-journal").write_bytes(b"")
    st = backup.status(db)
    assert {p["name"] for p in st["partials"]} == {"gi-20261128-222451-daily.db.partial",
                                                   "gi-20261128-222451-daily.db.partial-journal"}
    assert st["backups"] == []
    assert backup.create_backup(db, "manual")["state"] == "ok"
    assert backup.list_partials(db) == [] and len(backup.list_backups(db)) == 1


def test_gb009_start_up_removes_partials(tmp_path, monkeypatch):
    from goldintel import cli, recovery
    db = make_db(tmp_path / "gi.db")
    d = backup.backup_dir(db)
    d.mkdir(parents=True, exist_ok=True)
    (d / "gi-20261128-222451-daily.db.partial").write_bytes(b"x")
    monkeypatch.setattr("goldintel.appupdate.git_mode", lambda: False)
    monkeypatch.setattr(cli, "open_check", lambda db: {"error": "stop here", "kind": "test"})
    monkeypatch.setattr(recovery, "run", lambda *a, **k: False)
    assert cli.serve_safely(db, "127.0.0.1", 0) == 0
    assert backup.list_partials(db) == []


def test_gb009_shutdown_waits_for_then_aborts_a_running_backup(monkeypatch):
    from goldintel import shutdown
    interrupted = []

    class Conn:
        def interrupt(self):
            interrupted.append(1)
            threading.Timer(0.1, backup._LOCK.release).start()     # the copy's error path ends it
    assert backup._LOCK.acquire(blocking=False)
    backup._RUNNING.update({"conn": Conn(), "reason": "daily"})
    try:
        out = shutdown.drain(None, grace_s=0.3)
    finally:
        backup._RUNNING.clear()
        if backup._LOCK.locked() and not interrupted:
            backup._LOCK.release()
    assert out["backup"] == "aborted" and interrupted == [1] and out["waited_s"] >= 0.3


def test_gb009_update_restart_waits_for_a_running_backup(monkeypatch):
    from goldintel import appupdate
    order = []
    monkeypatch.setattr(backup, "wait_or_abort", lambda *a, **k: order.append("backup") or {"state": "idle"})
    monkeypatch.setattr(appupdate.os, "execv", lambda *a: order.append("execv"))
    appupdate.restart_in_place(0)
    for _ in range(100):
        if "execv" in order:
            break
        time.sleep(0.02)
    assert order == ["backup", "execv"]


def _pending_migration_db(path):
    db = make_db(path)
    c = sqlite3.connect(db)
    c.execute("DELETE FROM schema_migrations WHERE version=9")
    c.execute("PRAGMA user_version = 0")
    c.commit()
    c.close()
    repo_mod._MIGRATED.clear()
    return db


def test_gb093_no_backup_possible_blocks_the_destructive_migration_and_is_sticky(tmp_path, monkeypatch):
    db = _pending_migration_db(tmp_path / "gi.db")
    monkeypatch.setattr(backup, "PRE_MIGRATE_SKIP_S", 0)
    low = lambda *a, **k: {"state": "skipped", "reason": "low_disk", "detail": "needs 9000 MB, 10 MB free"}  # noqa: E731
    monkeypatch.setattr(backup, "create_backup", low)
    with pytest.raises(repo_mod.MigrationBlocked):
        SQLiteRepository(db)
    flag = backup.pre_migrate_skipped(db)
    assert flag and flag["reason"] == "low_disk"
    assert backup.status(db)["pre_migrate_skipped"]["reason"] == "low_disk"
    # the start-up turns it into the recovery page, with "update without a backup"
    from goldintel import cli
    problem = cli.open_check(db)
    assert problem["kind"] == "migration_blocked" and problem["can_continue"]
    backup.allow_unprotected_migrate(db)
    repo_mod._MIGRATED.clear()
    SQLiteRepository(db).close()                         # the user chose it: migrates
    assert not backup.read_status(db).get("allow_unprotected_migrate")         # one-time choice
    assert backup.pre_migrate_skipped(db)                # still shown until a backup succeeds
    monkeypatch.undo()
    assert backup.create_backup(db, "manual")["state"] == "ok"
    assert backup.pre_migrate_skipped(db) is None


def test_gb093_status_api_shows_the_flag(tmp_path, monkeypatch):
    from goldintel.api.server import App
    db = make_db(tmp_path / "gi.db")
    backup._write_status(db, pre_migrate_skipped={"at": int(time.time() * 1000) + 5, "reason": "low_disk"})
    app = App(db)
    App.db_path = db
    try:
        st = app.dispatch("GET", "/api/status", {"full": "0"}, b"")
    finally:
        App.db_path = None
    assert st["pre_migrate_skipped"]["reason"] == "low_disk"


def test_gb094_analyze_and_lazy_tables_keep_the_migrated_stamp(tmp_path):
    """repro_stamp.py: the first ANALYZE (and signal_tag / auction_deposit created on first use)
    changed the schema cookie, so the next process migrated and backed up again."""
    db = make_db(tmp_path / "gi.db")
    r = SQLiteRepository(db)
    try:
        assert r.schema_is_current()
        maintenance.analyze(r)
        assert r.schema_is_current()
        from goldintel.flipping import scorecard
        from goldintel.market import deposits
        cookie = r.conn.execute("PRAGMA schema_version").fetchone()[0]
        scorecard.ensure_table(r)
        deposits.ensure(r)
        assert r.conn.execute("PRAGMA schema_version").fetchone()[0] == cookie
        assert r.schema_is_current()
    finally:
        r.close()


# ── 1.7 clock sanity ────────────────────────────────────────────────────────
def _raw_db(path, now):
    repo = SQLiteRepository(str(path))
    repo.upsert_market(Market(M, "us", "pvp", "alliance", "faction", False))
    for i, age_d in enumerate((1, 2, 3, 5, 8, 10)):
        repo.write_batch(source="addon", content_sha256=f"s{i}", market_id=M, observed_at=now - age_d * DAY,
                         complete=True, observations=[ObservationIn(item_id=2589, quantity=1, unit_buyout=100,
                                                                    auction_ref=f"a{i}")], rejections=[])
    return repo


def test_gb011_clock_ahead_never_deletes_the_newest_listings_and_maintenance_resumes(tmp_path):
    """e05_clock_jump.py"""
    now = int(time.time() * 1000)
    repo = _raw_db(tmp_path / "gi.db", now)
    n = lambda: repo.one("SELECT COUNT(*) n FROM auction_observation")["n"]   # noqa: E731
    maintenance.prune(repo, now)
    assert n() == 6
    maintenance.prune(repo, now + 365 * DAY)                  # the clock runs a year ahead for one run
    assert n() == 6                                          # was 0: every raw listing deleted
    out = maintenance.prune(repo, now + 2 * 3_600_000)       # corrected: the recorded run is in the future
    assert out["at"] == now + 2 * 3_600_000                  # ran (was skipped until the bad date came)
    repo.write_batch(source="addon", content_sha256="new", market_id=M, observed_at=now + 40 * DAY,
                     complete=True, observations=[ObservationIn(item_id=2589, quantity=1, unit_buyout=1,
                                                                auction_ref="n")], rejections=[])
    maintenance.prune(repo, now + 40 * DAY + 2 * 3_600_000)  # 40 days on: the old ones go as usual
    assert n() == 1
    repo.close()


def test_gb011_future_dated_backups_never_count_as_recent(tmp_path):
    db = make_db(tmp_path / "gi.db")
    fut = backup.create_backup(db, "daily", now=time.time() + 365 * 86400)
    assert fut["state"] == "ok"
    assert backup.list_backups(db)[0].get("future")
    assert backup.recent_backup(db, 600) is None             # before_migrate's "ok (reused)" was a false success
    assert backup.maybe_daily(db)["state"] == "ok"           # the daily backup resumes (was skipped)
    names = [backup.create_backup(db, "manual", keep=2)["name"] for _ in range(2)]
    left = [b["name"] for b in backup.list_backups(db)]
    assert fut["name"] not in left and set(names) <= set(left)   # rotated out first, real ones kept


def test_gb011_before_migrate_does_not_reuse_a_future_backup(tmp_path, monkeypatch):
    db = _pending_migration_db(tmp_path / "gi.db")
    backup.create_backup(db, "daily", now=time.time() + 30 * 86400)
    SQLiteRepository(db).close()
    reasons = [b["reason"] for b in backup.list_backups(db)]
    assert "pre-migrate" in reasons, reasons                 # a fresh copy, not the stale future one


GUID = "Player-0-0A1B2C3D"


def _sv(db):
    def v(x, ind=1):
        if isinstance(x, bool):
            return "true" if x else "false"
        if isinstance(x, (int, float)):
            return repr(x)
        if isinstance(x, str):
            return '"' + x.replace("\\", "\\\\").replace('"', '\\"') + '"'
        if isinstance(x, list):
            return "{\n" + "".join(v(i, ind + 1) + ",\n" for i in x) + "}"
        return "{\n" + "".join((f"[{k}]" if isinstance(k, int) else f'["{k}"]') + " = " + v(i, ind + 1) + ",\n"
                               for k, i in x.items()) + "}"
    return ("\nGoldIntelDB = " + v(db) + "\n").encode()


def _save(saved, t, items, gear_id):
    return {"schema": 2, "accountKey": "6b0735b2-1a2b", "savedAt": saved, "characters": {GUID: {
        "info": {"name": "Grukk", "region": "us", "faction": "Horde", "realm": "Forever"},
        "inventory": {"bags": {"t": t, "items": items}},
        "owned": {"f": {"t": t, "list": ["9000001,5,500,0,3600,77,100"] if gear_id == 9000009 else []}},
        "gear": {"t": t, "items": [{"s": 1, "id": gear_id}]}}}}


def test_gb074_a_future_dated_state_record_does_not_freeze_that_state(tmp_path):
    """e04_future_state.py"""
    from goldintel.companion.importer import import_export
    repo = SQLiteRepository(str(tmp_path / "gi.db"))
    saved = int(time.time()) - 3600
    fut = saved + 400 * 86400 * 365
    import_export(repo, _sv(_save(saved, fut, {9000001: 5}, 9000009)))
    r2 = import_export(repo, _sv(_save(saved + 600, saved + 590, {9000001: 40, 9000002: 7}, 9000010)))
    assert not r2.older_ignored, r2.older_ignored
    bags = repo.query("SELECT item_id, quantity FROM inventory_snapshot WHERE location='bags' AND observed_at="
                      "(SELECT MAX(observed_at) FROM inventory_snapshot WHERE location='bags') ORDER BY item_id")
    assert [(b["item_id"], b["quantity"]) for b in bags] == [(9000001, 40), (9000002, 7)]
    assert repo.query("SELECT item_id FROM own_auction") == []
    assert [g["item_id"] for g in repo.query("SELECT item_id FROM character_gear")] == [9000010]
    repo.close()


def test_gb074_a_bad_stamp_already_stored_is_ignored(tmp_path):
    from goldintel.companion.importer import import_export
    repo = SQLiteRepository(str(tmp_path / "gi.db"))
    saved = int(time.time()) - 3600
    import_export(repo, _sv(_save(saved, saved, {9000001: 5}, 9000009)))
    far = (int(time.time()) + 400 * 86400) * 1000
    repo.conn.execute("UPDATE inventory_snapshot SET observed_at=?", (far,))         # left by an older version
    repo.conn.execute("UPDATE character_gear SET observed_at=?", (far,))
    repo.set_setting("inventory.seen", {k: far for k in (repo.get_setting("inventory.seen") or {})})
    repo.commit()
    import_export(repo, _sv(_save(saved + 600, saved + 590, {9000002: 7}, 9000010)))
    assert [g["item_id"] for g in repo.query("SELECT item_id FROM character_gear")] == [9000010]
    repo.close()


# ── 2.6 start paths and single instance ─────────────────────────────────────
HOLDER = """
    import sys, time
    from goldintel import instance
    assert instance.acquire(sys.argv[1]) is None
    print("locked", flush=True)
    time.sleep(30)
"""


@contextlib.contextmanager
def other_process_holds(db):
    p = subprocess.Popen([sys.executable, "-c", textwrap.dedent(HOLDER), db], cwd=CORE, stdout=subprocess.PIPE, text=True)
    try:
        assert p.stdout.readline().strip() == "locked"
        yield p
    finally:
        p.kill()
        p.wait()


def test_gb022_second_start_says_already_running_and_leaves_pidfile_and_db_alone(tmp_path, monkeypatch):
    """e10b: both starts used to pass the check; the loser overwrote the pidfile."""
    from goldintel import cli
    db = make_db(tmp_path / "gi.db")
    started = []
    monkeypatch.setattr("goldintel.api.server.serve", lambda *a, **k: started.append(1) or (_ for _ in ()).throw(SystemExit(9)))
    monkeypatch.setattr("goldintel.appupdate.git_mode", lambda: False)
    with other_process_holds(db) as p:
        assert cli.other_server(db) == p.pid
        assert cli.serve_safely(db, "127.0.0.1", 0) == 0
        assert started == []
        assert cli._pidfile(db).read_text().split()[0] == str(p.pid)
    from goldintel import instance
    assert instance.acquire(db) is None                      # the holder is gone: a stale file is taken over
    instance.release(db)


def test_gb020_a_pending_restore_is_never_applied_under_a_running_server(tmp_path, monkeypatch):
    """e13: a second `cli serve` applied the restore, then noticed the running server."""
    from goldintel import cli
    db = make_db(tmp_path / "gi.db")
    b = backup.create_backup(db, "manual")
    backup.request_restore(db, b["name"])
    monkeypatch.setattr("goldintel.api.server.serve", lambda *a, **k: (_ for _ in ()).throw(SystemExit(9)))
    monkeypatch.setattr("goldintel.appupdate.git_mode", lambda: False)
    with other_process_holds(db):
        assert cli.serve_safely(db, "127.0.0.1", 0) == 0
        assert backup.apply_pending_restore(db)["state"] == "deferred"
    assert not any(p.name.startswith("gi.db.before-restore") for p in tmp_path.iterdir())
    assert backup.status(db)["restore_pending"]               # done by the next owner of the database


def test_gb118_dev_entry_point_runs_the_safe_start(monkeypatch):
    from goldintel import cli
    from goldintel.api import server
    seen = {}
    monkeypatch.setattr(cli, "serve_safely", lambda db, host, port, watch=False: seen.update(db=db, port=port) or 0)
    monkeypatch.setattr(server, "serve", lambda *a, **k: (_ for _ in ()).throw(AssertionError("unsafe path")))
    monkeypatch.setattr(sys, "argv", ["server", "--db", "x.db", "--port", "8885"])
    with pytest.raises(SystemExit) as e:
        server.main()
    assert e.value.code == 0 and seen == {"db": "x.db", "port": 8885}


def test_gb140_selftest_never_starts_the_datafile_worker(monkeypatch, tmp_path):
    from goldintel import cli
    seen = {}

    def fake_serve(db, host, port, watch=False):
        seen.update({k: os.environ.get(k) for k in ("GOLDINTEL_ADDON_DATA", "GOLDINTEL_MAINTENANCE",
                                                    "GOLDINTEL_REKEY_VARIANTS")})
        raise RuntimeError("stop")
    for k in ("GOLDINTEL_ADDON_DATA", "GOLDINTEL_MAINTENANCE", "GOLDINTEL_REKEY_VARIANTS", "GOLDINTEL_EVERLOOT",
              "GOLDINTEL_AHFYI_BACKFILL", "GOLDINTEL_GUIDES_FEED", "GOLDINTEL_HUB_WORKER", "GOLDINTEL_ALERTS",
              "GOLDINTEL_QUESTDB", "GOLDINTEL_WARM", "GOLDINTEL_GIT_UPDATES", "GOLDINTEL_UPDATE_CHECK",
              "GOLDINTEL_AUTOWATCH"):
        monkeypatch.setenv(k, "1")
    monkeypatch.setattr("goldintel.api.server.serve", fake_serve)
    monkeypatch.setattr("pkgutil.walk_packages", lambda *a, **k: [])
    cli.selftest(":memory:")
    assert seen == {"GOLDINTEL_ADDON_DATA": "0", "GOLDINTEL_MAINTENANCE": "0", "GOLDINTEL_REKEY_VARIANTS": "0"}


def test_gb102_a_recreated_database_at_the_same_path_is_migrated(tmp_path):
    """e14: the 'already migrated' cache trusted an inode the filesystem had reused."""
    db = str(tmp_path / "gi.db")
    SQLiteRepository(db).close()
    for suf in ("", "-wal", "-shm"):
        Path(db + suf).unlink(missing_ok=True)
    open(db, "wb").close()
    st = os.stat(db)
    repo_mod._MIGRATED.add(f"{Path(db).resolve()}:{st.st_ino}:{st.st_dev}")        # as if the inode came back
    r = SQLiteRepository(db)
    try:
        assert r.get_setting("anything") is None              # was: no such table: user_setting
    finally:
        r.close()


def test_gb040_mac_start_script_uses_the_hardened_watcher():
    s = (Path(CORE).parent / "start-mac.command").read_text(encoding="utf-8")
    assert "goldintel.cli serve --host 127.0.0.1 --port \"$PORT\" --watch" in s
    assert "goldintel.cli watch" not in s
    assert "GOLDINTEL_WOW_DIR" in s                           # every account's file, not only the newest


# ── 2.7 database ────────────────────────────────────────────────────────────
def test_gb024_an_orphan_in_an_unrelated_table_does_not_stop_a_rebuild(tmp_path, monkeypatch):
    """repro_fkcheck_migration.py"""
    monkeypatch.setattr(backup, "before_migrate", lambda repo: None)
    p = str(tmp_path / "old.db")
    SQLiteRepository(p).close()
    c = sqlite3.connect(p)
    c.execute("PRAGMA foreign_keys = OFF")
    c.executescript("""
        DROP INDEX IF EXISTS ux_character_guid;
        CREATE TABLE character_x (character_id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, region TEXT NOT NULL,
            faction TEXT, class TEXT, race TEXT, level INTEGER, home_market_id TEXT REFERENCES market(market_id), UNIQUE (name, region));
        DROP TABLE character; ALTER TABLE character_x RENAME TO character;
        INSERT INTO character (character_id, name, region) VALUES (5, 'Grukk', 'us');
        INSERT INTO ingest_rejection VALUES (424242, 'row1', 'bad price');
        DELETE FROM schema_migrations WHERE version >= 8; PRAGMA user_version = 0;""")
    c.commit()
    c.close()
    repo_mod._MIGRATED.clear()
    r = SQLiteRepository(p)                                   # was: IntegrityError on every start
    try:
        assert "guid" in {x[1] for x in r.conn.execute("PRAGMA table_info(character)")}
        assert r.one("SELECT name FROM character WHERE character_id=5")["name"] == "Grukk"
    finally:
        r.close()


def test_gb024_a_rebuild_that_breaks_its_own_references_still_fails():
    r = SQLiteRepository()
    r.conn.execute("INSERT INTO character (character_id, name, region, realm) VALUES (7, 'A', 'us', '')")
    r.conn.execute("INSERT INTO character_talents VALUES (7, 1, 'x', 1, NULL, 1)")
    r.commit()
    ddl = repo_mod._schema_ddl(r._schema_sql(), "character")
    with pytest.raises(sqlite3.IntegrityError):
        r._rebuild_table("character", ddl, after=("DELETE FROM character WHERE character_id=7",))


def test_gb023_a_setting_written_during_compact_waits_instead_of_failing(tmp_path):
    from goldintel.writer import WRITER
    db = make_db(tmp_path / "gi.db")
    holder = sqlite3.connect(db, timeout=1, check_same_thread=False)
    holder.execute("BEGIN IMMEDIATE")                         # the VACUUM (another connection) holds the database
    r = SQLiteRepository(db)
    r.conn.execute("PRAGMA busy_timeout = 100")
    done = threading.Event()

    def compact():
        with WRITER.pause_background("compact"):
            time.sleep(0.8)
            holder.rollback()
            done.wait(0.3)
    t = threading.Thread(target=compact)
    t.start()
    time.sleep(0.1)
    try:
        r.set_setting("autowatch", {"state": "waiting"})       # was: database is locked
        assert r.get_setting("autowatch") == {"state": "waiting"}
    finally:
        done.set()
        t.join()
        holder.close()
        r.close()


@pytest.mark.perf
def test_gb023_vacuum_waits_for_worker_cycles_in_flight(monkeypatch):
    from goldintel import supervisor
    from goldintel.writer import WriterQueue
    q = WriterQueue()
    w = supervisor.Worker("fake-sync")
    w.thread = threading.Thread(target=time.sleep, args=(0.6,))
    w.thread.start()
    w.started_at = time.time()
    monkeypatch.setitem(supervisor._REGISTRY, "fake-sync", w)
    threading.Timer(0.3, lambda: setattr(w, "started_at", None)).start()
    t0 = time.monotonic()
    out = q.quiesce(timeout_s=5)
    assert out["busy"] == [] and 0.25 <= time.monotonic() - t0 < 3
    w.thread.join()


def test_gb097_a_payload_stored_meanwhile_by_another_importer_is_a_duplicate():
    from goldintel.ingest.service import IngestService
    repo = SQLiteRepository()
    repo.upsert_market(Market(M, "us", "pvp", "alliance", "faction", False))
    raw = json.dumps({"observed_at": 1_700_000_000_000, "observations": [
        {"item_id": 2589, "quantity": 1, "unit_buyout": 100, "auction_ref": "a1"}]}).encode()
    svc = IngestService(repo)
    first = svc.import_bytes("json", raw, market_id=M)
    real = repo.batch_exists
    calls = {"n": 0}

    def racing(sha):                                         # the first check ran before the other importer stored it
        calls["n"] += 1
        return None if calls["n"] == 1 else real(sha)
    repo.batch_exists = racing
    second = svc.import_bytes("json", raw, market_id=M)
    assert second.duplicate_batch and second.batch_id == first.batch_id


def test_gb098_user_writes_go_through_the_retried_write_path(tmp_path, monkeypatch):
    from goldintel.api.server import App
    db = make_db(tmp_path / "gi.db")
    app = App(db)
    whats = []
    real = app._user_write
    monkeypatch.setattr(app, "_user_write", lambda s, fn, what: whats.append(what) or real(s, fn, what))
    monkeypatch.setattr("goldintel.alerts.notify", lambda repo, alerts, **k: [])
    app.dispatch("POST", "/api/deals/test", {}, b"{}")
    app.dispatch("POST", "/api/cart/recheck", {}, b"{}")
    assert "test alert" in whats and "cart re-check" in whats


# ── 5.2 writer fairness and diagnostics ─────────────────────────────────────
@pytest.mark.perf
def test_gb043_a_long_job_yields_to_a_writer_of_its_own_priority():
    """repro_writer_starve.py: a BACKGROUND writer waited 9.7 s behind a 10 s job."""
    from goldintel.writer import BACKGROUND, WriterQueue
    W = WriterQueue()
    stop = threading.Event()

    def rollups():
        with W.turn("rollups", BACKGROUND):
            for _ in range(40):
                if stop.is_set():
                    return
                time.sleep(0.1)
                W.handoff()
    a = threading.Thread(target=rollups)
    a.start()
    time.sleep(0.15)
    t = time.monotonic()
    with W.turn("blizzard snapshot", BACKGROUND):
        waited = time.monotonic() - t
    stop.set()
    a.join()
    assert waited < 1.5, waited


def test_gb044_watchdog_names_the_holder_not_the_waiter(tmp_path):
    """repro_watchdog.py"""
    db = make_db(tmp_path / "gi.db")
    holder = sqlite3.connect(db)
    holder.execute("BEGIN IMMEDIATE")
    err = []
    ready = threading.Event()
    box = {}

    def write():
        victim = box["repo"] = SQLiteRepository(db)
        victim.conn.execute("PRAGMA busy_timeout = 3000")
        ready.set()
        try:
            victim.conn.execute("INSERT INTO user_setting (key, value) VALUES ('x', '1')")
        except sqlite3.OperationalError as e:
            err.append(e)
        victim.conn.rollback()
    t = threading.Thread(target=write, name="victim-thread")
    t.start()
    ready.wait(5)
    time.sleep(1.2)
    held = repo_mod.lock_holders(min_s=1)
    waiting = repo_mod.lock_holders(min_s=1, waiting=True)
    holder.rollback()
    t.join()
    assert not [h for h in held if h["thread"] == "victim-thread"], held     # was reported as the holder
    assert [h["state"] for h in waiting if h["thread"] == "victim-thread"] == ["waiting"]
    # a VACUUM / ANALYZE is a holder while it runs
    with repo_mod.exclusive_activity("VACUUM (Compact)"):
        time.sleep(0.05)
        assert any(h["statement"] == "VACUUM (Compact)" for h in repo_mod.lock_holders(min_s=0))
    holder.close()


# ── 5.4 prune and storage ───────────────────────────────────────────────────
def test_gb051_prune_deletes_in_row_bounded_slices_and_returns_space(tmp_path, monkeypatch):
    now = int(time.time() * 1000)
    repo = SQLiteRepository(str(tmp_path / "gi.db"))                           # a new database (decision 12)
    assert repo.conn.execute("PRAGMA auto_vacuum").fetchone()[0] == 2
    repo.upsert_market(Market(M, "us", "pvp", "alliance", "faction", False))
    repo.write_batch(source="blizzard_api", content_sha256="old", market_id=M, observed_at=now - 30 * DAY,
                     complete=True, observations=[ObservationIn(item_id=2589, quantity=1, unit_buyout=100 + i,
                                                                auction_ref=f"r{i}", variant="x" * 200)
                                                  for i in range(500)], rejections=[])
    repo.write_batch(source="addon", content_sha256="new", market_id=M, observed_at=now, complete=True,
                     observations=[ObservationIn(item_id=2589, quantity=1, unit_buyout=1, auction_ref="n")],
                     rejections=[])
    turns = []
    real = maintenance.background

    @contextlib.contextmanager
    def counting(what, *a, **k):
        turns.append(what)
        with real(what, *a, **k):
            yield
    monkeypatch.setattr(maintenance, "background", counting)
    monkeypatch.setattr(maintenance, "DELETE_SLICE_ROWS", 100)
    pages = repo.conn.execute("PRAGMA page_count").fetchone()[0]
    out = maintenance.prune(repo, now, force=True)
    assert out["removed_old"] == 500
    assert turns.count("maintenance: prune") >= 5                               # was one turn for the whole chunk
    assert repo.conn.execute("PRAGMA freelist_count").fetchone()[0] == 0        # pages returned to the disk
    assert repo.conn.execute("PRAGMA page_count").fetchone()[0] < pages
    repo.close()


def test_gb051_compact_switches_an_existing_database_to_incremental(tmp_path):
    db = str(tmp_path / "gi.db")
    c = sqlite3.connect(db)
    c.execute("CREATE TABLE t (x)")                           # an existing database (auto_vacuum off)
    c.commit()
    c.close()
    r = SQLiteRepository(db)
    try:
        assert r.conn.execute("PRAGMA auto_vacuum").fetchone()[0] == 0          # never converted silently
        out = maintenance.compact_database(r, 0)
        assert out.get("auto_vacuum") == "incremental" and "vacuum" in out["steps"]
        assert r.conn.execute("PRAGMA auto_vacuum").fetchone()[0] == 2
    finally:
        r.close()


def test_gb092_old_batches_imported_late_are_pruned_by_the_weekly_full_pass(tmp_path):
    now = int(time.time() * 1000)
    repo = _raw_db(tmp_path / "gi.db", now)
    maintenance.prune(repo, now)
    repo.write_batch(source="addon", content_sha256="late", market_id=M, observed_at=now - 60 * DAY, complete=True,
                     observations=[ObservationIn(item_id=2589, quantity=1, unit_buyout=1, auction_ref="late")],
                     rejections=[])
    maintenance.prune(repo, now + 2 * 3_600_000)
    late = lambda: repo.one("SELECT COUNT(*) n FROM auction_observation WHERE auction_ref='late'")["n"]  # noqa: E731
    assert late() == 1                                       # hourly runs look back a few weeks only
    maintenance.prune(repo, now + 8 * DAY)                   # a week on: the unbounded pass
    assert late() == 0
    repo.close()


def test_gb113_autowatch_does_not_open_the_database_when_nothing_changed(tmp_path, monkeypatch):
    from goldintel.companion import autowatch
    db = make_db(tmp_path / "gi.db")
    sv = tmp_path / "GoldIntel.lua"
    sv.write_text("GoldIntelDB = {}\n")
    opened = []
    real = autowatch.SQLiteRepository
    monkeypatch.setattr(autowatch, "SQLiteRepository", lambda p: opened.append(1) or real(p))
    w = autowatch.AutoWatcher(db, str(sv))
    w._check(str(sv))
    n = len(opened)
    for _ in range(3):
        w._check(str(sv))
    assert len(opened) == n                                  # was one open every 3 s


def test_gb110_the_page_cache_lru_is_only_changed_under_its_lock(tmp_path):
    from goldintel.api.server import App
    app = App(make_db(tmp_path / "gi.db"))
    app._cache["k"] = (1, time.monotonic(), {}, 0)
    released = threading.Event()

    def hold():
        with app._lock:
            released.wait(1.0)
    t = threading.Thread(target=hold)
    t.start()
    time.sleep(0.05)
    done = threading.Event()
    threading.Thread(target=lambda: (app._touch("k"), app._invalidate(), done.set())).start()
    assert not done.wait(0.3)                                # waits for the lock (was: mutated during iteration)
    released.set()
    assert done.wait(2.0)
    t.join()


def test_gb120_run_own_sync_now_runs_one_at_a_time(tmp_path, monkeypatch):
    from goldintel.api import server
    db = make_db(tmp_path / "gi.db")
    gate = threading.Event()
    runs = []
    from goldintel.workers import sync as wsync
    monkeypatch.setattr(wsync, "sync_once", lambda path: runs.append(path) or gate.wait(5))
    app = server.App(db)
    server.App.db_path = db
    try:
        a = app.dispatch("POST", "/api/own-sync", {}, b'{"run_now": true}')
        b = app.dispatch("POST", "/api/own-sync", {}, b'{"run_now": true}')
    finally:
        gate.set()
        server.App.db_path = None
    assert a["started"] is True and b["started"] is False and b.get("already_running")
    time.sleep(0.1)
    assert len(runs) == 1


def test_raw_retention_defaults_to_10_days_and_a_shorter_window_catches_up_at_once(tmp_path, monkeypatch):
    monkeypatch.delenv("GOLDINTEL_RAW_RETENTION_DAYS", raising=False)
    assert maintenance.retention_days() == 10
    monkeypatch.setenv("GOLDINTEL_RAW_RETENTION_DAYS", "3")
    assert maintenance.retention_days() == 8                 # the minimum holds
    now = int(time.time() * 1000)
    repo = _raw_db(tmp_path / "gi.db", now)
    monkeypatch.setenv("GOLDINTEL_RAW_RETENTION_DAYS", "21")
    maintenance.prune(repo, now)                             # the old 21-day window
    repo.write_batch(source="addon", content_sha256="d15", market_id=M, observed_at=now - 15 * DAY, complete=True,
                     observations=[ObservationIn(item_id=2589, quantity=1, unit_buyout=1, auction_ref="d15")],
                     rejections=[])
    n = lambda: repo.one("SELECT COUNT(*) n FROM auction_observation WHERE auction_ref='d15'")["n"]  # noqa: E731
    maintenance.prune(repo, now + 2 * 3_600_000)
    assert n() == 1                                          # inside 21 days
    monkeypatch.delenv("GOLDINTEL_RAW_RETENTION_DAYS")
    out = maintenance.prune(repo, now + 4 * 3_600_000)       # upgraded: 10 days, without waiting for the weekly pass
    assert n() == 0 and out["retention_days"] == 10 and out["full_at"] == now + 4 * 3_600_000
    repo.close()
