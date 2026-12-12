"""0.26.0: an 8.4 GB database got a full backup before every update (each read and wrote 8.4 GB while the app ran;
the backups folder reached 22 GB). A big database reuses a backup from the last 12 hours; a small one, or a big one
without a recent backup, still gets a fresh one."""
from goldintel import backup
from goldintel.update import appupdate


def _env(monkeypatch, size, recent):
    made = []
    monkeypatch.setattr(backup, "_db_bytes", lambda p: size)
    monkeypatch.setattr(backup, "recent_backup", lambda p, s: recent)
    monkeypatch.setattr(backup, "create_backup", lambda p, r: made.append(r) or {"state": "ok", "name": "new"})
    return made


def test_a_big_database_reuses_a_recent_backup(monkeypatch):
    made = _env(monkeypatch, backup.BIG_DB_BYTES + 1, {"name": "goldintel-daily.db", "created_at": 0})
    out = appupdate._pre_update_backup("x.db")
    assert out["reused"] is True and made == []


def test_a_big_database_without_a_recent_backup_and_a_small_one_back_up(monkeypatch):
    assert _env(monkeypatch, backup.BIG_DB_BYTES + 1, None) is not None
    assert appupdate._pre_update_backup("x.db")["name"] == "new"
    made = _env(monkeypatch, 1024, {"name": "r", "created_at": 0})
    assert appupdate._pre_update_backup("x.db")["name"] == "new" and made == ["pre-update"]
