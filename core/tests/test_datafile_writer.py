"""The in-game data file's background writer.
GB-079 (INT-016): the child build wrote GoldIntelData.lua outside the worker lock, and after a failed cache
save the quick write put the previous build's prices back. GB-081 (INT-017): the child's section report and
warnings never reached the server log. GB-150 (EDGE-017): orphan temp files, no fsync."""
import logging
import os
import time

from goldintel.companion import datafile
from goldintel.db.repository import SQLiteRepository


def _worker(tmp_path):
    db = str(tmp_path / "w.db")
    SQLiteRepository(db).close()
    addon = tmp_path / "Interface" / "AddOns" / "GoldIntel"
    addon.mkdir(parents=True)
    w = datafile.DataFileWorker(db, lambda: str(tmp_path / "sv"))
    return w, addon


def test_child_writes_its_own_file_swapped_in_under_the_lock(tmp_path, monkeypatch):
    w, addon = _worker(tmp_path)
    monkeypatch.setattr(datafile, "addon_dir", lambda _sv: addon)
    seen = {}

    def child(db_path, out_path, timeout_s=600):
        seen["path"] = out_path
        seen["locked_while_building"] = w._lock.locked()
        out_path.write_text("NEW BUILD")
        return {"bytes": 9, "markets": {}, "cache": False, "sections": {}}
    monkeypatch.setattr(datafile, "_build_elsewhere", child)
    monkeypatch.setattr(datafile, "quick_write", lambda *a, **k: (_ for _ in ()).throw(AssertionError("no quick write")))
    st = w.run_once(force=True)
    assert seen["path"] != addon / datafile.FILE and seen["locked_while_building"] is False
    assert (addon / datafile.FILE).read_text() == "NEW BUILD" and not seen["path"].exists()
    assert st["state"] == "ok" and "cache" in st["warning"]          # old prices not put back


def test_child_with_cache_is_followed_by_the_quick_write(tmp_path, monkeypatch):
    w, addon = _worker(tmp_path)
    monkeypatch.setattr(datafile, "addon_dir", lambda _sv: addon)
    monkeypatch.setattr(datafile, "_build_elsewhere",
                        lambda db, out, timeout_s=600: (out.write_text("B"), {"bytes": 1, "markets": {}, "cache": True})[1])
    calls = []
    monkeypatch.setattr(datafile, "quick_write", lambda db, out, now=None: calls.append(out) or {"bytes": 2, "markets": {}})
    assert w.run_once(force=True)["state"] == "ok" and calls == [addon / datafile.FILE]


def test_child_section_report_reaches_the_log(caplog):
    with caplog.at_level(logging.INFO, logger="goldintel.datafile"):
        datafile.log_sections({"deals": {"ok": False, "err": "boom"}, "intel": {"ok": True, "warn": "60000 > 49152"},
                               "auctions": {"ok": True, "bytes": 10}}, " (separate process)")
    text = caplog.text
    assert "deals failed (separate process): boom" in text and "intel over budget" in text


def test_leftover_temp_files_are_removed(tmp_path):
    old = tmp_path / (datafile.FILE + ".123.build")
    tmp = tmp_path / (datafile.FILE + ".abc.tmp")
    new = tmp_path / (datafile.FILE + ".def.tmp")
    for f in (old, tmp, new):
        f.write_text("x")
    past = time.time() - 7200
    os.utime(old, (past, past))
    os.utime(tmp, (past, past))
    assert datafile.clean_orphans(tmp_path) == 2
    assert new.exists() and not old.exists() and not tmp.exists()       # a writer still busy keeps its file
