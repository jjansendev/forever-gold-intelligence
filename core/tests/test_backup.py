"""Backups, restore and the safe start (GI-020, roadmap P1-04)."""
import json
import os
import sqlite3
import threading
import time
import urllib.error
import urllib.request

import pytest

from goldintel import backup, recovery
from goldintel.db import repository as repo_mod
from goldintel.db.repository import SQLiteRepository


def make_db(path, rows=50):
    r = SQLiteRepository(str(path))
    for i in range(rows):
        r.set_setting(f"k{i}", {"v": i})
    r.commit()
    r.close()
    return str(path)


def settings_count(path):
    c = sqlite3.connect(str(path))
    try:
        return c.execute("SELECT COUNT(*) FROM user_setting WHERE key LIKE 'k%'").fetchone()[0]
    finally:
        c.close()


def test_backup_is_a_complete_copy_and_restore_reproduces_the_rows(tmp_path):
    db = make_db(tmp_path / "gi.db")
    res = backup.create_backup(db, "manual")
    assert res["state"] == "ok" and res["name"].endswith("-manual.db")
    assert (backup.backup_dir(db) / res["name"]).is_file()
    assert not list(backup.backup_dir(db).glob("*.partial"))
    # change the live database after the backup, then restore
    c = sqlite3.connect(db)
    c.execute("DELETE FROM user_setting WHERE key LIKE 'k%'")
    c.commit()
    c.close()
    assert settings_count(db) == 0
    out = backup.restore_backup(db, res["name"])
    assert settings_count(db) == 50
    assert out["kept_old_as"] and (tmp_path / out["kept_old_as"]).is_file()      # the replaced file is kept
    assert settings_count(tmp_path / out["kept_old_as"]) == 0


def test_rotation_keeps_the_newest_n(tmp_path):
    db = make_db(tmp_path / "gi.db", 5)
    t = time.time() - 10 * 86400
    names = [backup.create_backup(db, "daily", keep=3, now=t + i * 3600)["name"] for i in range(5)]
    left = [b["name"] for b in backup.list_backups(db)]
    assert len(left) == 3 and left == list(reversed(names[-3:]))       # newest first; the oldest two removed


def test_low_disk_skips_with_a_warning_and_writes_nothing(tmp_path, caplog):
    db = make_db(tmp_path / "gi.db")
    res = backup.create_backup(db, "pre-update", free_bytes=lambda p: 10 * 1024 * 1024)
    assert res["state"] == "skipped" and res["reason"] == "low_disk" and "free" in res["detail"]
    assert backup.list_backups(db) == [] and not list(backup.backup_dir(db).glob("*.partial"))
    assert "not enough free disk" in caplog.text
    assert backup.status(db)["last"]["reason"] == "low_disk"            # shown in Settings
    # GB-008: a backup that rotation would remove no longer counts as room (rotation runs only after
    # the new copy exists): short of 2 x the database + 1 GB the backup is refused and nothing is removed
    ok = backup.create_backup(db, "manual")
    assert ok["state"] == "ok"
    c = sqlite3.connect(db)
    used = c.execute("PRAGMA page_size").fetchone()[0] * (c.execute("PRAGMA page_count").fetchone()[0]
                                                          - c.execute("PRAGMA freelist_count").fetchone()[0])
    c.close()
    need = 2 * used + backup.RESERVE_BYTES
    res2 = backup.create_backup(db, "manual", keep=1, free_bytes=lambda p: need - 1)
    assert res2["state"] == "skipped" and [b["name"] for b in backup.list_backups(db)] == [ok["name"]]
    res3 = backup.create_backup(db, "manual", keep=1, free_bytes=lambda p: need)
    assert res3["state"] == "ok" and [b["name"] for b in backup.list_backups(db)] == [res3["name"]]


def test_random_bytes_and_truncated_databases_are_detected(tmp_path):
    junk = tmp_path / "junk.db"
    junk.write_bytes(os.urandom(200_000))
    assert backup.startup_check(str(junk))["kind"] == "not_a_database"
    db = make_db(tmp_path / "gi.db", 3000)
    c = sqlite3.connect(db)
    c.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    c.execute("PRAGMA journal_mode=DELETE")
    c.close()
    size = os.path.getsize(db)
    assert backup.startup_check(db) is None
    with open(db, "r+b") as f:
        f.truncate(size // 2)
    bad = backup.startup_check(db)
    assert bad and bad["kind"] in ("truncated", "malformed", "quick_check")
    assert backup.startup_check(str(tmp_path / "missing.db")) is None     # a new install: nothing to check


def test_backup_exists_before_a_migration(tmp_path, monkeypatch):
    db = make_db(tmp_path / "gi.db")
    assert backup.list_backups(db) == []            # a new, empty database was not backed up
    # the same code opening it again: nothing changed, no backup
    repo_mod._MIGRATED.clear()
    SQLiteRepository(db).close()
    assert [b["reason"] for b in backup.list_backups(db)] == []
    # a code version with a different schema: a backup is made before migrate() touches the file
    seen = {}
    real = SQLiteRepository.migrate

    def migrate_spy(self):
        seen["backups_at_migrate"] = [b["reason"] for b in backup.list_backups(db)]
        return real(self)
    monkeypatch.setattr(repo_mod, "SCHEMA_VERSION", repo_mod.SCHEMA_VERSION + 1)
    monkeypatch.setattr(backup, "PRE_MIGRATE_SKIP_S", 0)
    repo_mod._MIGRATED.clear()
    r = SQLiteRepository(db)
    r.close()
    bk = backup.list_backups(db)
    assert [b["reason"] for b in bk] == ["pre-migrate"]
    assert settings_count(backup.backup_dir(db) / bk[0]["name"]) == 50
    repo_mod._MIGRATED.clear()
    SQLiteRepository(db).close()                    # already backed up for this schema: not again
    assert len(backup.list_backups(db)) == 1


def test_compact_writes_a_backup_first(tmp_path):
    from goldintel.maintenance import compact_database
    db = make_db(tmp_path / "gi.db")
    r = SQLiteRepository(db)
    try:
        out = compact_database(r, 0)
    finally:
        r.close()
    assert out["backup"]["state"] == "ok" and out["steps"][0] == "backup"
    assert [b["reason"] for b in backup.list_backups(db)] == ["pre-compact"]


def test_daily_backup_once_a_day(tmp_path):
    db = make_db(tmp_path / "gi.db")
    assert backup.maybe_daily(db)["state"] == "ok"
    assert backup.maybe_daily(db) is None
    assert backup.maybe_daily(db, now=time.time() + 25 * 3600)["state"] == "ok"


def test_pending_restore_is_applied_at_start(tmp_path):
    db = make_db(tmp_path / "gi.db")
    name = backup.create_backup(db, "manual")["name"]
    c = sqlite3.connect(db)
    c.execute("DELETE FROM user_setting")
    c.commit()
    c.close()
    with pytest.raises(ValueError):
        backup.request_restore(db, "../../etc/passwd")
    assert backup.request_restore(db, name)["state"] == "requested"
    assert backup.status(db)["restore_pending"]
    assert backup.apply_pending_restore(db)["restored"] == name
    assert settings_count(db) == 50 and not backup.status(db)["restore_pending"]
    assert backup.apply_pending_restore(db) is None


def _post(url, body, headers=None):
    req = urllib.request.Request(url, data=json.dumps(body).encode(), method="POST",
                                 headers={"Content-Type": "application/json", **(headers or {})})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}")


def test_a_damaged_database_starts_into_the_recovery_page_and_restores(tmp_path):
    db = make_db(tmp_path / "gi.db")
    name = backup.create_backup(db, "daily")["name"]
    for suffix in ("-wal", "-shm"):
        try:
            os.remove(db + suffix)
        except FileNotFoundError:
            pass
    with open(db, "wb") as f:
        f.write(os.urandom(100_000))                         # overwritten by junk
    problem = backup.startup_check(db)
    assert problem
    srv = recovery.make_server(db, "127.0.0.1", 0, problem)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    base = f"http://127.0.0.1:{port}"
    with urllib.request.urlopen(base + "/", timeout=10) as r:
        page = r.read().decode()
        assert r.status == 200 and "can't open its database" in page and name in page
    with urllib.request.urlopen(base + "/healthz", timeout=10) as r:
        assert json.loads(r.read()) == {"ok": True, "recovery": True}
    from goldintel.api import localauth
    signed_in = localauth.bearer_header(localauth.read_secret(db))      # the local sign-in (GB-042)
    assert _post(base + "/api/recovery", {"action": "fresh"})[0] == 403                           # not signed in
    assert _post(base + "/api/recovery", {"action": "fresh"}, {**signed_in, "Origin": "null"})[0] == 403   # CSRF
    assert _post(base + "/api/recovery", {"action": "fresh"}, {**signed_in, "Origin": "http://evil.example"})[0] == 403
    assert _post(base + "/api/recovery", {"action": "restore", "name": "nope.db"}, signed_in)[0] == 409
    st, res = _post(base + "/api/recovery", {"action": "restore", "name": name}, signed_in)
    assert st == 200 and res["restored"] == name
    t.join(10)
    assert not t.is_alive() and srv.recovery_state["resolved"]       # the normal app starts next
    srv.server_close()
    assert settings_count(db) == 50
    assert any(p.name.startswith("gi.db.before-restore-") for p in tmp_path.iterdir())


def test_serve_safely_does_not_crash_on_a_damaged_database(tmp_path, monkeypatch):
    """The CLI's serve path: recovery instead of an exception (no launchd restart loop)."""
    from goldintel import cli
    db = tmp_path / "gi.db"
    db.write_bytes(b"SQLite format 3\x00" + os.urandom(5000))
    calls = {}

    def fake_run(path, host, port, problem, token=None):
        calls["problem"] = problem
        return False                                       # the user closed the app from the recovery page
    monkeypatch.setattr(recovery, "run", fake_run)
    monkeypatch.setattr("goldintel.appupdate.git_mode", lambda: False)
    assert cli.serve_safely(str(db), "127.0.0.1", 0) == 0
    assert calls["problem"]["error"]


def test_second_server_on_the_same_database_is_refused(tmp_path, monkeypatch):
    from goldintel import cli
    db = str(tmp_path / "gi.db")
    cli._pidfile(db).write_text("4242\n")
    monkeypatch.setattr(cli, "_alive_goldintel", lambda pid: pid == 4242)
    monkeypatch.setattr("goldintel.appupdate.git_mode", lambda: False)
    assert cli.other_server(db) == 4242
    assert cli.serve_safely(db, "127.0.0.1", 0) == 0          # returns without starting anything
    monkeypatch.setattr(cli, "_alive_goldintel", lambda pid: False)   # stale file (process gone / pid reused)
    assert cli.other_server(db) is None


def test_settings_backups_api(tmp_path):
    from goldintel.api.server import App
    db = make_db(tmp_path / "gi.db")
    app = App(db)
    App.db_path = db
    try:
        st = app.dispatch("GET", "/api/backups", {}, b"")
        assert st["enabled"] and st["keep"] == 5 and st["backups"] == []
        app.dispatch("POST", "/api/backups/create", {}, b"{}")
        for _ in range(100):
            if not backup.busy() and backup.list_backups(db):
                break
            time.sleep(0.05)
        assert [b["reason"] for b in app.dispatch("GET", "/api/backups", {}, b"")["backups"]] == ["manual"]
        assert app.dispatch("POST", "/api/backups/keep", {}, b'{"keep": 3}')["keep"] == 3
    finally:
        App.db_path = None


def test_release_channel_follows_the_branch_until_releases_are_tagged(monkeypatch):
    from goldintel import appupdate as au

    def fake_git(*args, timeout=30):
        a = " ".join(args)
        if a.startswith("rev-parse --short HEAD"):
            return "aaa111"
        if a.startswith("status"):
            return ""
        if a.startswith("fetch"):
            return ""
        if a == "rev-parse --short @{u}":
            return "bbb222"
        if a == "rev-parse --abbrev-ref @{u}":
            return "origin/main"
        if a.startswith("rev-list --count"):
            return "3"
        if a.startswith("log"):
            return "fix one\nfix two\nfix three"
        if a.startswith("tag -l"):
            return ""
        raise AssertionError(a)
    monkeypatch.setattr(au, "_git", fake_git)
    monkeypatch.setattr(au, "toc_version", lambda root: "0.11.0")
    monkeypatch.setattr(au, "require_signed", lambda: False)
    r = au.git_check(channel="release")
    assert r["newer"] and r["target"] == "bbb222" and r["following"] == "branch" and r["channel"] == "release"
    assert "no release tags yet" in r["info"]
