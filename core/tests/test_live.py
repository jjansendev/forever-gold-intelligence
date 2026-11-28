"""Live updates: in-process watcher, auto-detection of GoldIntel.lua, and /api/version."""
import os
import time
from pathlib import Path

from goldintel.api.server import App
from goldintel.companion.autowatch import AutoWatcher, find_saved_variables
from goldintel.db.repository import SQLiteRepository

FIX = Path(__file__).parent / "fixtures" / "GoldIntel_sample.lua"


def _wow(tmp_path, accounts=("ACC1",)):
    root = tmp_path / "World of Warcraft" / "_forever_"
    for a in accounts:
        (root / "WTF" / "Account" / a / "SavedVariables").mkdir(parents=True)
    return root


def test_find_saved_variables_prefers_newest_and_predicts_missing(tmp_path):
    root = _wow(tmp_path, ("A", "B"))
    expected = find_saved_variables(str(root))
    assert expected.endswith(os.path.join("A", "SavedVariables", "GoldIntel.lua"))   # not written yet
    a = root / "WTF/Account/A/SavedVariables/GoldIntel.lua"; a.write_text("x")
    b = root / "WTF/Account/B/SavedVariables/GoldIntel.lua"; b.write_text("x")
    os.utime(a, (time.time() - 100, time.time() - 100))
    assert find_saved_variables(str(root)) == str(b)
    assert find_saved_variables(str(tmp_path / "nowhere")) is None


def test_autowatcher_imports_once_per_change_and_survives_bad_files(tmp_path):
    root = _wow(tmp_path)
    db = str(tmp_path / "w.db")
    w = AutoWatcher(db, wow_dir=str(root))
    assert w.check_once() is None                                         # file not there yet
    assert SQLiteRepository(db).get_setting("autowatch")["state"] == "waiting"
    sv = root / "WTF/Account/ACC1/SavedVariables/GoldIntel.lua"
    sv.write_bytes(FIX.read_bytes())
    assert w.check_once()["characters"] == 2
    assert w.check_once() is None                                         # unchanged -> no re-import
    sv.write_text("GoldIntelDB = os.execute()")                           # hostile/broken file
    os.utime(sv, (time.time() + 5, time.time() + 5))
    assert w.check_once() is None
    st = SQLiteRepository(db).get_setting("autowatch")
    assert st["state"] == "error" and "only data" in st["error"]


def test_version_changes_when_data_arrives(tmp_path):
    db = str(tmp_path / "v.db")
    SQLiteRepository(db).close()
    app = App(db)
    v1 = app.dispatch("GET", "/api/version", {}, b"")["version"]
    app.dispatch("POST", "/api/import/savedvariables", {}, FIX.read_bytes())
    v2 = app.dispatch("GET", "/api/version", {}, b"")["version"]
    assert v1 != v2
    assert app.dispatch("GET", "/api/version", {}, b"")["version"] == v2


def test_env_file_loader(tmp_path, monkeypatch):
    from goldintel.cli import load_env_file
    f = tmp_path / "env"
    f.write_text("# comment\nBLIZZARD_CLIENT_ID=abc\nBLIZZARD_CLIENT_SECRET=\"s3c\"\nEMPTY=\nGOLDINTEL_DB=/other\nbad line\n")
    monkeypatch.delenv("BLIZZARD_CLIENT_ID", raising=False)
    monkeypatch.delenv("BLIZZARD_CLIENT_SECRET", raising=False)
    monkeypatch.setenv("GOLDINTEL_DB", "/keep")
    assert load_env_file(str(f)) == 2
    assert os.environ["BLIZZARD_CLIENT_SECRET"] == "s3c" and os.environ["GOLDINTEL_DB"] == "/keep"
    assert load_env_file(str(tmp_path / "missing")) == 0


def test_autowatcher_imports_every_accounts_file(tmp_path):
    """GI-067: a second account's save was imported only once its file became the newest."""
    root = _wow(tmp_path, ("ACC1", "ACC2"))
    db = str(tmp_path / "w.db")
    a = root / "WTF/Account/ACC1/SavedVariables/GoldIntel.lua"
    b = root / "WTF/Account/ACC2/SavedVariables/GoldIntel.lua"
    a.write_bytes(FIX.read_bytes())
    other = lambda name: FIX.read_bytes().replace(b"Testchar", name).replace(b"0A1B2C3D", b"0B0B0B0B")  # noqa: E731
    b.write_bytes(other(b"Otherchar"))
    os.utime(b, (time.time() - 100, time.time() - 100))                    # ACC2 is the older file
    w = AutoWatcher(db, wow_dir=str(root))
    assert w.check_once()["characters"] == 2
    names = {r["name"] for r in SQLiteRepository(db).query("SELECT name FROM character")}
    assert "Otherchar" in names and "Testchar" in names                    # both accounts, in one pass
    calls = []
    import goldintel.companion.importer as imp
    real = imp.import_export
    imp.import_export = lambda *a, **k: calls.append(1) or real(*a, **k)
    try:
        assert w.check_once() is None and calls == []                      # nothing changed: nothing re-read
        b.write_bytes(other(b"Thirdchar"))
        os.utime(b, (time.time() - 50, time.time() - 50))                  # still the older file, but changed
        w.check_once()
        assert calls == [1]
    finally:
        imp.import_export = real
    assert "Thirdchar" in {r["name"] for r in SQLiteRepository(db).query("SELECT name FROM character")}
