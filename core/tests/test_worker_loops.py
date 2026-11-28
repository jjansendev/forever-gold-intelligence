"""The background workers' own loops, run for real cycles while another connection holds the database's
write lock (P6-02, GI-059, TST-002): the data repo (HubWorker), deals (DealWatcher), the in-game data file
(DataFileWorker: trigger, write_soon and the separate build process `_child_main`), the scheduled sync
(start_background_sync) and the app update thread (git_update_now). These are the paths that failed in the
user's log ("database is locked") and had no test.

A loop never returns, so its supervisor Worker is wrapped to stop it after N cycles (StopLoop out of
wait_s); spawn() is captured so no thread is left running."""
from __future__ import annotations

import shutil
import sqlite3
import sys
import threading
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))

from make_sample_db import build  # noqa: E402

from goldintel import alerts, supervisor  # noqa: E402
from goldintel.api import server as srv  # noqa: E402
from goldintel.companion import datafile  # noqa: E402
from goldintel.db.repository import SQLiteRepository  # noqa: E402
from goldintel.sources import hub  # noqa: E402

from test_hub import T0, raw_server, run_fetch  # noqa: E402


class StopLoop(BaseException):
    """Ends a worker loop from inside wait_s (BaseException: the loops' guards catch Exception)."""


@pytest.fixture(autouse=True)
def fresh_registry():
    supervisor.reset()
    yield
    supervisor.reset()


@pytest.fixture(scope="module")
def sample(tmp_path_factory):
    return build(str(tmp_path_factory.mktemp("loops") / "sample.db"))


@pytest.fixture
def db(sample, tmp_path):
    p = str(tmp_path / "copy.db")
    shutil.copy(sample, p)
    SQLiteRepository(p).close()                       # migrated before any lock is taken
    return p


def hold_write_lock(db, seconds):
    """Another connection holds the write lock (BEGIN IMMEDIATE) for `seconds`."""
    c = sqlite3.connect(db, timeout=1, check_same_thread=False)
    c.execute("BEGIN IMMEDIATE")
    c.execute("INSERT OR REPLACE INTO user_setting (key, value) VALUES ('lock.holder', '1')")
    t = threading.Thread(target=lambda: (time.sleep(seconds), c.commit(), c.close()), daemon=True)
    t.start()
    return t


def capture_loop(monkeypatch, module):
    """spawn(name, loop) -> records (name, loop) instead of starting a thread."""
    got = []
    monkeypatch.setattr(module, "spawn",
                        lambda name, loop, **kw: got.append((name, loop)) or threading.current_thread())
    return got


def run_cycles(loop, name, cycles=1, waits=None):
    """Run `loop` with a real supervisor Worker that stops after `cycles` waits; -> the Worker."""
    w = supervisor.register(name)
    real_wait = w.wait_s
    n = [0]

    def wait_s(normal):
        real_wait(normal)
        if waits is not None:
            waits.append(normal)
        n[0] += 1
        if n[0] >= cycles:
            raise StopLoop()
        return 0.0
    w.wait_s = wait_s
    with pytest.raises(StopLoop):
        loop(w)
    return w


def no_sleep_here(monkeypatch):
    """time.sleep returns at once on THIS thread only (daemons of other tests keep their sleeps)."""
    me, real = threading.get_ident(), time.sleep
    monkeypatch.setattr(time, "sleep", lambda s: None if threading.get_ident() == me else real(s))


# ── HubWorker ────────────────────────────────────────────────────────────────────────────────────
def test_hub_worker_loop_imports_while_a_writer_holds_the_lock(tmp_path, monkeypatch):
    out = tmp_path / "data"
    run_fetch(out, {101: T0, 102: T0}, T0 + 60_000)
    db = str(tmp_path / "gi.db")
    r = SQLiteRepository(db)
    r.set_setting("hub.repo", "someone/Gold-Intel-Database")
    r.set_setting("hub.all_houses", True)
    r.commit()
    r.close()
    http, calls = raw_server(out)
    real_sync = hub.sync_hub
    monkeypatch.setattr(hub, "sync_hub", lambda repo, spec, h=None, now=hub.now_ms: real_sync(repo, spec, http, lambda: T0 + 120_000))
    monkeypatch.delenv("GOLDINTEL_HUB", raising=False)
    got = capture_loop(monkeypatch, supervisor)
    w = hub.HubWorker(db, every_s=900, first_delay_s=0)
    w.start()
    (name, loop), = got
    assert name == "hub"
    no_sleep_here(monkeypatch)
    holder = hold_write_lock(db, 1.5)
    t0 = time.monotonic()
    waits = []
    worker = run_cycles(loop, "hub-test", waits=waits)
    holder.join()
    assert time.monotonic() - t0 >= 1.0                       # it waited for the writer, didn't fail
    r = SQLiteRepository(db)
    last = r.get_setting("hub.last")
    assert last["state"] == "ok" and last["new_files"] == 4 and last["accepted"] == 12, last
    assert r.one("SELECT COUNT(*) n FROM ingest_batch WHERE source='blizzard_api'")["n"] == 4
    r.close()
    assert worker.failures == 0 and worker.last_error is None and calls
    assert waits and 60 <= waits[0] <= 900                    # next check scheduled from the manifest


def test_hub_worker_offline_is_a_soft_error_not_a_crash(tmp_path, monkeypatch):
    db = str(tmp_path / "gi.db")
    r = SQLiteRepository(db)
    r.set_setting("hub.repo", "someone/Gold-Intel-Database")
    r.commit()
    r.close()

    def offline(repo, spec, h=None, now=hub.now_ms):
        raise OSError("network is unreachable")
    monkeypatch.setattr(hub, "sync_hub", offline)
    monkeypatch.delenv("GOLDINTEL_HUB", raising=False)
    got = capture_loop(monkeypatch, supervisor)
    hub.HubWorker(db, first_delay_s=0).start()
    no_sleep_here(monkeypatch)
    worker = run_cycles(got[0][1], "hub-off", cycles=2)
    assert "unreachable" in (worker.last_error or "")
    st = SQLiteRepository(db).get_setting("hub.last")
    assert st["state"] == "error" and "unreachable" in st["error"]


# ── DealWatcher ──────────────────────────────────────────────────────────────────────────────────
def test_deal_watcher_loop_evaluates_new_data_once_under_a_held_lock(db, monkeypatch):
    monkeypatch.setattr(alerts, "ARRIVAL_HOOKS", False)
    monkeypatch.delenv("DISCORD_WEBHOOK_URL", raising=False)
    seen = []
    real_eval = alerts.evaluate_now
    monkeypatch.setattr(alerts, "evaluate_now", lambda repo, why: seen.append(why) or real_eval(repo, why))
    got = capture_loop(monkeypatch, supervisor)
    alerts.DealWatcher(db, every_s=120).start()
    assert alerts.ARRIVAL_HOOKS is True                       # imports evaluate on arrival from now on
    no_sleep_here(monkeypatch)
    holder = hold_write_lock(db, 1.2)
    worker = run_cycles(got[0][1], "alerts-test", cycles=3)  # 3 polls, the data changed once
    holder.join()
    assert seen == ["new data (poll)"]
    assert worker.failures == 0
    r = SQLiteRepository(db)
    assert r.get_setting("alerts.last_eval")
    r.close()


# ── DataFileWorker ───────────────────────────────────────────────────────────────────────────────
def _wow_tree(tmp_path) -> str:
    """A WoW folder with the addon installed; -> the SavedVariables path the importer watches."""
    base = tmp_path / "_forever_"
    (base / "Interface" / "AddOns" / "GoldIntel").mkdir(parents=True)
    sv = base / "WTF" / "Account" / "ACC" / "SavedVariables"
    sv.mkdir(parents=True)
    return str(sv / "GoldIntel.lua")


def test_datafile_child_process_builds_the_file_while_a_writer_holds_the_lock(db, tmp_path, monkeypatch):
    """The separate build process (_child_main), which failed in migrate() in the user's log (DB-002)."""
    monkeypatch.setenv("GOLDINTEL_ADDON_DATA_PROCESS", "1")
    sv = _wow_tree(tmp_path)
    w = datafile.DataFileWorker(db, lambda: sv)
    holder = hold_write_lock(db, 1.5)
    st = w.run_once(force=True)
    holder.join()
    assert st["state"] == "ok" and st["where"] == "separate process", st
    f = Path(st["path"])
    assert f.name == datafile.FILE and f.stat().st_size == st["bytes"] and f.read_text().startswith(("GoldIntelData", "--"))
    assert st["markets"] == {"horde": 8, "neutral": 8}
    # unchanged data: nothing rebuilt; trigger() lifts the minimum gap but not the "unchanged" check
    assert w.run_once()["state"] == "unchanged"
    w.trigger()
    assert w._wake.is_set() and w._last_at == 0.0


def test_datafile_child_main_in_process_matches_the_in_app_build(db, tmp_path, capsys):
    out = tmp_path / "GoldIntelData.lua"
    datafile._child_main(db, str(out))
    import json
    summary = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert summary["bytes"] == out.stat().st_size and summary["markets"]
    from goldintel.services import Services
    r = SQLiteRepository(db)
    data = datafile.build(Services(r))
    r.close()
    assert {k: len(v["items"]) for k, v in data["markets"].items()} == summary["markets"]


def test_datafile_falls_back_to_an_in_app_build_when_the_child_fails(db, tmp_path, monkeypatch):
    monkeypatch.setattr(datafile, "_build_elsewhere", lambda *a, **k: None)
    sv = _wow_tree(tmp_path)
    st = datafile.DataFileWorker(db, lambda: sv).run_once(force=True)
    assert st["state"] == "ok" and st["where"] == "app"


def test_datafile_write_soon_patches_or_builds_in_the_background(db, tmp_path, monkeypatch):
    monkeypatch.setattr(datafile, "_build_elsewhere", lambda *a, **k: None)
    sv = _wow_tree(tmp_path)
    w = datafile.DataFileWorker(db, lambda: sv)
    assert w.write_soon() is True                     # no build yet: the quick patch can't, a full one runs
    t = next(t for t in threading.enumerate() if t.name == "goldintel-addondata-now")
    t.join(120)
    st = SQLiteRepository(db).get_setting("addon_data")
    assert st["state"] == "ok" and st["where"] == "app", st
    w.write_soon()                                    # now the quick path patches the last build
    for t in [t for t in threading.enumerate() if t.name == "goldintel-addondata-now"]:
        t.join(60)
    assert SQLiteRepository(db).get_setting("addon_data")["where"] == "quick"


def test_datafile_without_the_addon_installed_says_so(db):
    w = datafile.DataFileWorker(db, lambda: None)
    assert w.run_once(force=True)["state"] == "no_addon" and w.quick_once()["state"] == "no_addon"


def test_datafile_loop_runs_and_survives_a_failed_cycle(db, tmp_path, monkeypatch):
    sv = _wow_tree(tmp_path)
    w = datafile.DataFileWorker(db, lambda: sv, every_s=120, min_gap_s=0)
    states = []
    monkeypatch.setattr(w, "run_once", lambda force=False: states.append(force) or {"state": "ok"})
    got = capture_loop(monkeypatch, supervisor)
    w._wake.set()                                     # skip the 30 s first wait
    w.start()
    worker = run_cycles(got[0][1], "addondata-test", cycles=2)
    assert len(states) == 2 and worker.failures == 0


# ── scheduled Blizzard sync ──────────────────────────────────────────────────────────────────────
def test_background_sync_starts_only_with_keys_and_backs_off_on_errors(tmp_path, monkeypatch):
    monkeypatch.setattr(srv, "_sync_thread", None)
    monkeypatch.delenv("BLIZZARD_CLIENT_ID", raising=False)
    monkeypatch.delenv("BLIZZARD_CLIENT_SECRET", raising=False)
    assert srv.start_background_sync(str(tmp_path / "x.db")) is None          # no keys: nothing starts
    monkeypatch.setenv("BLIZZARD_CLIENT_ID", "id")
    monkeypatch.setenv("BLIZZARD_CLIENT_SECRET", "secret")
    monkeypatch.setenv("GOLDINTEL_SYNC", "0")
    assert srv.start_background_sync(str(tmp_path / "x.db")) is None          # switched off
    monkeypatch.delenv("GOLDINTEL_SYNC")
    monkeypatch.setenv("GOLDINTEL_SYNC_MINUTES", "1")                         # clamped to 15
    cycles = []
    monkeypatch.setattr(srv, "sync_once", lambda p: cycles.append(p) or {"error": "offline"})
    got = capture_loop(monkeypatch, supervisor)
    assert srv.start_background_sync(str(tmp_path / "x.db")) is not None
    assert srv.start_background_sync(str(tmp_path / "x.db")) is srv._sync_thread  # at most once
    no_sleep_here(monkeypatch)
    waits = []
    worker = run_cycles(got[0][1], "sync-test", cycles=2, waits=waits)
    assert len(cycles) == 2 and waits == [900.0, 900.0]
    # an {"error"} cycle counts as failed: the next try comes sooner (30 s, 60 s, ... up to the interval)
    assert worker.failures == 2 and worker.backoff_s(900.0) == 60.0


# ── app update (git) ─────────────────────────────────────────────────────────────────────────────
def test_git_update_now_records_the_result_and_restarts(db, monkeypatch):
    from goldintel import appupdate
    restarts = []
    monkeypatch.setattr(appupdate, "safe_update", lambda path, target, auto=False: {"from": "v1", "to": "v2", "target": target})
    monkeypatch.setattr(appupdate, "restart_in_place", lambda *a: restarts.append(a))
    r = SQLiteRepository(db)
    r.set_setting("app_update", {"newer": True, "behind": 3})
    out = srv.git_update_now(r, db, "v2")
    assert out["to"] == "v2" and restarts == [()]
    assert r.get_setting("app_update") == {"newer": False, "behind": 0, "current": "v2"}
    res = r.get_setting("app_update_result")
    assert res["to"] == "v2" and res["seen"] is False and res["at"] > 0
    r.close()


def test_git_update_thread_reports_a_stopped_update_without_changing_anything(db, monkeypatch, caplog):
    from goldintel import appupdate

    def stop(path, target, auto=False):
        raise RuntimeError("the self-test failed")
    restarts = []
    monkeypatch.setattr(appupdate, "safe_update", stop)
    monkeypatch.setattr(appupdate, "restart_in_place", lambda *a: restarts.append(a))
    with caplog.at_level("WARNING"):
        srv._git_update_thread(db, "v2")
    assert "Couldn't update: the self-test failed" in caplog.text and restarts == []
    assert SQLiteRepository(db).get_setting("app_update_result") is None

    def crash(path, target, auto=False):
        raise KeyError("bug")
    monkeypatch.setattr(appupdate, "safe_update", crash)
    with caplog.at_level("ERROR"):
        srv._git_update_thread(db, "v2")                      # never raises out of the thread
    assert "update failed" in caplog.text


def test_install_route_starts_the_update_thread_when_a_newer_version_is_known(db, monkeypatch):
    from goldintel import appupdate
    from goldintel.api.server import App
    started = []
    monkeypatch.setattr(appupdate, "git_mode", lambda: True)
    monkeypatch.setattr(appupdate, "current_version", lambda: None)
    monkeypatch.setattr(appupdate, "git_disabled", lambda: False)
    monkeypatch.setattr(srv, "_git_update_thread", lambda d, t: started.append((d, t)))
    monkeypatch.setattr(App, "update_checker", None)
    monkeypatch.setattr(App, "db_path", None)
    app = App(db)
    r = SQLiteRepository(db)
    r.set_setting("app_update", {"newer": True, "target": "v9", "checked_at": int(time.time() * 1000)})
    r.commit()
    r.close()
    out = app.dispatch("POST", "/api/app-update/install", {}, b"{}")
    assert out["installing"] is True
    for t in [t for t in threading.enumerate() if t.name == "goldintel-update"]:
        t.join(5)
    assert started == [(db, "v9")]
