"""The SavedVariables watcher and a save WoW is still writing.
GB-077 (INT-011, autowatch_partial.py): the "don't retry" signature was taken after the failure (of the
completed file), so the complete save wasn't imported until WoW wrote again.
Decision 5 / EDGE-007 (e06_legacy_watch.py): the legacy `cli watch` loop died on the first half-written save.
GB-147 (INT-020): after an import the game's file gets the ack and request answers at once."""
import os
import subprocess
import sys
import time
from pathlib import Path

from goldintel.companion import autowatch, importer
from goldintel.db.repository import SQLiteRepository

FIX = (Path(__file__).parent / "fixtures" / "GoldIntel_sample.lua").read_bytes()
CORE = Path(__file__).resolve().parents[1]


def _layout(tmp_path, acct="A"):
    d = tmp_path / "WoW" / "WTF" / "Account" / acct / "SavedVariables"
    d.mkdir(parents=True)
    return d / "GoldIntel.lua"


def test_save_read_half_written_is_imported_once_wow_finishes(tmp_path, monkeypatch):
    sv = _layout(tmp_path)
    sv.write_bytes(FIX[: len(FIX) // 2])                  # WoW is half-way through writing
    db = str(tmp_path / "aw.db")
    SQLiteRepository(db).close()
    real = importer.import_export
    calls = []

    def racing(repo, data):
        calls.append(len(data))
        if len(calls) == 1:                               # WoW finishes while the half file is parsed
            sv.write_bytes(FIX)
            st = os.stat(sv)
            os.utime(sv, ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000))
        return real(repo, data)
    monkeypatch.setattr(importer, "import_export", racing)
    w = autowatch.AutoWatcher(db, sv_path=str(sv))
    assert w.check_once() is None and w.last_file_error
    assert w.last_sig[2] == len(FIX) // 2                 # the file that was read is the broken one
    assert w.check_once() is not None                     # the complete one is imported next tick
    assert calls == [len(FIX) // 2, len(FIX)]


def test_after_import_hook_runs(tmp_path):
    sv = _layout(tmp_path)
    sv.write_bytes(FIX)
    db = str(tmp_path / "h.db")
    SQLiteRepository(db).close()
    w = autowatch.AutoWatcher(db, sv_path=str(sv))
    got = []
    w.on_import = got.append
    assert w.check_once() is not None and len(got) == 1 and got[0].characters >= 1
    w.on_import = lambda _r: 1 / 0                       # a failing hook never fails the import
    sv.write_bytes(FIX + b"\n")
    assert w.check_once() is not None


def test_watch_forever_covers_every_account_of_the_wow_folder(tmp_path):
    a = _layout(tmp_path, "A")
    b = _layout(tmp_path, "B")
    a.write_bytes(FIX)
    b.write_bytes(FIX.replace(b'["schema"] = 1,', b'["schema"] = 1, ["accountKey"] = "acc-b",', 1))
    db = str(tmp_path / "w.db")
    SQLiteRepository(db).close()
    w = autowatch.watch_forever(db, str(a), once=True, interval_s=0.01)
    assert w.wow_dir and Path(w.wow_dir) == (tmp_path / "WoW").resolve()
    assert len(w.sigs) == 2                               # both accounts' saves imported


def test_legacy_cli_watch_survives_a_half_written_save(tmp_path):
    """e06: the process stays alive and imports the save once WoW finishes it."""
    sv = _layout(tmp_path)
    sv.write_bytes(FIX[: len(FIX) // 2])
    db = str(tmp_path / "legacy.db")
    SQLiteRepository(db).close()
    env = {**os.environ, "PYTHONPATH": str(CORE), "PYTHONDONTWRITEBYTECODE": "1", "GOLDINTEL_NO_KEYCHAIN": "1"}
    proc = subprocess.Popen([sys.executable, "-m", "goldintel.cli", "--db", db, "watch", str(sv), "--interval", "0.3"],
                            cwd=str(tmp_path), env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    try:
        time.sleep(2.5)
        sv.write_bytes(FIX)
        deadline = time.time() + 20
        n = 0
        while time.time() < deadline:
            r = SQLiteRepository(db)
            try:
                n = r.one("SELECT COUNT(*) n FROM character")["n"]
            finally:
                r.close()
            if n:
                break
            time.sleep(0.5)
        assert proc.poll() is None, "the watcher died"
        assert n >= 1, "the completed save was not imported"
    finally:
        proc.kill()
        proc.communicate()


def test_quick_write_carries_request_answers_made_since_the_full_build(tmp_path):
    """GB-147: the answers (ext.auctions.done) are patched into the file by the quick write."""
    from goldintel.companion import datafile
    from goldintel.companion.ingame.auctions import DONE_KEY
    db = str(tmp_path / "q.db")
    repo = SQLiteRepository(db)
    repo.set_setting(DONE_KEY, [["t1-1-5", 1, "acc"]])
    repo.commit()
    repo.close()
    datafile.save_cache(db, {"v": datafile.FORMAT, "t": 1, "markets": {}, "ext": {"v": 1, "auctions": {"done": []}}})
    out = tmp_path / "GoldIntelData.lua"
    assert datafile.quick_write(db, out) is not None
    assert '"t1-1-5"' in out.read_text()
