"""Worker supervision and lock hygiene (audit Prompt 6: GI-012, GI-018, GI-077 settings part, GI-054;
also GI-017 user-write retry, GI-050 single-flight cache, GI-051 connection lifecycle, GI-053
planner download off the request path).

Ports scratch/integration/t_watch.py (constructor failing -> watcher thread survives) and
scratch/security/writelock_poc.py (a slow model must not hold the write lock), plus the APP-007
(Upgrades crash) and APP-004 (duplicate builds) cases."""
import json
import os
import shutil
import sqlite3
import sys
import threading
import time
import urllib.request
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))

from make_sample_db import build  # noqa: E402

from goldintel import supervisor  # noqa: E402
from goldintel.api import server as srv  # noqa: E402
from goldintel.api.server import ApiError, App  # noqa: E402
from goldintel.db.repository import SQLiteRepository  # noqa: E402
from goldintel import userwrite  # noqa: E402

FIXTURE = Path(__file__).parent / "fixtures" / "GoldIntel_sample.lua"


@pytest.fixture(scope="module")
def sample(tmp_path_factory):
    return build(str(tmp_path_factory.mktemp("w") / "sample.db"))


@pytest.fixture
def db(sample, tmp_path):
    p = str(tmp_path / "copy.db")
    shutil.copy(sample, p)
    return p


@pytest.fixture(autouse=True)
def fresh_registry():
    supervisor.reset()
    yield
    supervisor.reset()


def call(app, method, path, query=None, body=b""):
    return app.dispatch(method, path, query or {}, body if isinstance(body, bytes) else json.dumps(body).encode())


def wait_for(pred, timeout=10.0, step=0.02):
    t = time.monotonic() + timeout
    while time.monotonic() < t:
        if pred():
            return True
        time.sleep(step)
    return pred()


# ── supervisor ─────────────────────────────────────────────────────────────
def test_backoff_is_exponential_and_capped():
    w = supervisor.Worker("x")
    assert w.backoff_s(3) == 3                       # no failures: the normal interval
    seq = []
    for _ in range(10):
        w.failures += 1
        seq.append(w.backoff_s(3))
    # base = min(normal, 30) = 3; doubling; cap = max(normal, 900)
    assert seq == [3, 6, 12, 24, 48, 96, 192, 384, 768, 900]
    h = supervisor.Worker("hourly")
    h.failures = 1
    assert h.backoff_s(3600) == 30                   # hourly jobs retry sooner after a failure...
    h.failures = 20
    assert h.backoff_s(3600) == 3600                 # ...but never later than their normal interval
    w.failures = 0
    assert w.wait_s(5) == 5 and w.next_due is not None


def test_run_never_raises_and_records_heartbeat():
    w = supervisor.register("demo")
    ok, out = w.run(lambda: 1 / 0)
    assert not ok and out is None and w.failures == 1 and "ZeroDivisionError" in w.last_error
    assert supervisor.status()["demo"]["state"] == "failing"
    assert [p["name"] for p in supervisor.problems()] == ["demo"]
    ok, out = w.run(lambda: 7)
    assert ok and out == 7 and w.failures == 0 and w.last_ok is not None
    assert supervisor.status()["demo"]["state"] == "ok" and supervisor.problems() == []


def test_overdue_worker_shows_as_stalled():
    w = supervisor.register("late")
    w.run(lambda: None)
    w.wait_s(10)
    now = time.time()
    assert w.state(now) == "ok"
    assert w.state(now + 10 + supervisor.STALL_GRACE_S + 1) == "stalled"


def test_spawn_restarts_a_loop_that_crashes():
    stop = threading.Event()
    runs = []

    def loop(w):
        runs.append(1)
        if len(runs) < 3:
            raise RuntimeError("bug outside the per-cycle guard")
        stop.wait()

    w = supervisor.register("crashy", base_backoff_s=0.01)
    t = supervisor.spawn("crashy", loop, stop=stop)
    assert wait_for(lambda: len(runs) >= 3)
    assert t.is_alive() and w.restarts == 2
    stop.set()
    t.join(2)
    assert supervisor.status()["crashy"]["state"] == "stopped"


# ── GI-012: workers survive a database that can't be opened ───────────────
def test_watcher_survives_constructor_failing_three_times(tmp_path, monkeypatch):
    """Acceptance (P1-03): the constructor raising N=3 times leaves the thread alive and the import
    happens on attempt N+1 (was: 'watcher thread alive: False')."""
    from goldintel.companion import autowatch
    sv = tmp_path / "WTF" / "Account" / "A" / "SavedVariables" / "GoldIntel.lua"
    sv.parent.mkdir(parents=True)
    sv.write_text(FIXTURE.read_text())
    db = str(tmp_path / "watch.db")
    real = autowatch.SQLiteRepository
    calls = {"n": 0}

    def flaky(p):
        calls["n"] += 1
        if calls["n"] <= 3:
            raise sqlite3.OperationalError("database is locked")
        return real(p)
    monkeypatch.setattr(autowatch, "SQLiteRepository", flaky)
    w = autowatch.AutoWatcher(db, str(sv), interval_s=0.02)
    th = w.start()
    try:
        assert wait_for(lambda: (real(db).get_setting("autowatch") or {}).get("state") == "imported", 15)
        assert th.is_alive() and calls["n"] >= 4
        assert wait_for(lambda: supervisor.status()["autowatch"]["state"] == "ok", 5)
        snap = supervisor.status()["autowatch"]
        assert snap["cycles"] >= 4 and snap["failures"] == 0 and "locked" in snap["last_error"]   # last error kept as history
    finally:
        w.stop()
        th.join(3)


def test_datafile_and_syncs_report_instead_of_raising_when_the_db_cannot_open(tmp_path, monkeypatch):
    from goldintel.companion import datafile
    from goldintel.sources import hub

    def boom(p):
        raise sqlite3.OperationalError("database is locked")
    monkeypatch.setattr(datafile, "SQLiteRepository", boom)
    w = datafile.DataFileWorker(str(tmp_path / "x.db"), lambda: None)
    assert w.run_once()["state"] == "error" and w.quick_once()["state"] == "error"
    monkeypatch.setattr(hub, "SQLiteRepository", boom)
    assert hub.hub_sync_once(str(tmp_path / "x.db"))["state"] == "error"
    from goldintel.workers import sync as wsync
    monkeypatch.setattr(wsync, "SQLiteRepository", boom)
    assert "locked" in wsync.sync_once(str(tmp_path / "x.db"))["error"]


def test_status_and_version_publish_worker_heartbeats(db):
    app = App(db)
    w = supervisor.register("hub")
    w.run(lambda: (_ for _ in ()).throw(OSError("offline")))
    st = call(app, "GET", "/api/status", {"full": "0"})
    assert st["workers"]["hub"]["state"] == "failing" and "offline" in st["workers"]["hub"]["last_error"]
    v = call(app, "GET", "/api/version")
    assert v["workers_down"] and v["workers_down"][0]["name"] == "hub"
    w.run(lambda: None)
    assert call(app, "GET", "/api/version")["workers_down"] == []


# ── GI-018: no write lock across a model call or a network lookup ──────────
@pytest.mark.perf  # wall-clock bound (GB-185)
def test_slow_model_does_not_block_a_settings_save(db, monkeypatch):
    """Acceptance (P1-08): with a slow fake model, a concurrent POST finishes in under 1 s
    (was: 18 s behind a 20 s model). 3 s here to keep the suite quick; same mechanism."""
    from goldintel.advisor.advisor import ModelTurn
    started = threading.Event()

    class Slow:
        model = "slow"
        supports_tools = False

        def complete(self, system, messages, tools):
            started.set()
            time.sleep(3)
            return ModelTurn("ok", [])
    monkeypatch.setattr(srv, "provider_from_settings", lambda repo=None: Slow())
    app = App(db)
    out = {}
    t = threading.Thread(target=lambda: out.setdefault("chat", app.dispatch(
        "POST", "/api/advisor/chat", {}, json.dumps({"message": "what should I flip?"}).encode())))
    t.start()
    assert started.wait(10)
    t0 = time.monotonic()
    call(app, "POST", "/api/settings", body={"ruleset": "rp"})
    assert time.monotonic() - t0 < 1.0
    assert not app.write_lock.locked()
    t.join(20)
    assert out["chat"]["conversation_id"]
    hist = call(app, "GET", "/api/advisor/history", {"conversation_id": out["chat"]["conversation_id"]})
    assert [m["role"] for m in hist] == ["user", "assistant"]


def test_guide_follow_does_the_lookup_outside_the_write_lock(db, monkeypatch):
    from goldintel.guides import service as gs
    app = App(db)
    seen = {}

    def resolve(http, url):
        seen["locked"] = app.write_lock.locked()
        return "UC123", "Some Channel"
    monkeypatch.setattr(gs, "resolve_channel", resolve)
    r = call(app, "POST", "/api/guides/follow", body={"url": "https://www.youtube.com/@somechannel"})
    assert seen["locked"] is False and r["channel_id"] == "UC123"


# ── GI-077: settings validated first, written atomically; bounded limit ───
def test_invalid_settings_key_changes_nothing(db):
    app = App(db)
    before = call(app, "GET", "/api/settings")
    for bad in ({"ruleset": "rp", "bogus": 1}, {"ruleset": "rp", "default_market": "forever.zz.nope"},
                {"ruleset": "rp", "user_costs": {"abc": "1g"}}, {"ruleset": "rp", "llm": {"provider": "x"}},
                {"ruleset": "rp", "capital": -5}, {"ruleset": "rp", "user_costs": "not a dict"}):
        with pytest.raises(ApiError) as e:
            call(app, "POST", "/api/settings", body=bad)
        assert e.value.status == 400
        assert call(app, "GET", "/api/settings") == before          # nothing applied, not even ruleset
    after = call(app, "POST", "/api/settings", body={"ruleset": "rp", "user_costs": {"2589": "1s 5c"}, "capital": "10g"})
    assert after["ruleset"] == "rp" and after["user_costs"] == {"2589": 105} and after["capital"] == 100000


def test_items_limit_is_clamped(db):
    assert App._limit({"limit": "-1"}) == 1 and App._limit({"limit": "100000"}) == App.ITEMS_MAX
    assert App._limit({}) == 100 and App._limit({"limit": "20"}) == 20
    app = App(db)
    assert len(call(app, "GET", "/api/items", {"limit": "-1"})) <= 1
    assert len(call(app, "GET", "/api/items", {"limit": "99999"})) <= App.ITEMS_MAX


# ── GI-017 (local part): user saves retry while the database is busy ───────
def _hold_write_lock(db, seconds):
    c = sqlite3.connect(db, timeout=1, check_same_thread=False)
    c.execute("BEGIN IMMEDIATE")
    c.execute("INSERT OR REPLACE INTO user_setting (key, value) VALUES ('lock.holder', '1')")
    ready = threading.Event()

    def run():
        ready.set()
        time.sleep(seconds)
        c.commit()
        c.close()
    t = threading.Thread(target=run, daemon=True)
    t.start()
    ready.wait()
    return t


def test_cart_save_waits_out_a_long_writer_instead_of_failing(db, monkeypatch):
    """A writer holding the database longer than one attempt's busy timeout: the cart is saved once
    it lets go (was: 500 after 60 s and the cart lost). Scaled down: 0.2 s attempts, 1.5 s holder."""
    monkeypatch.setattr(userwrite, "ATTEMPT_BUSY_MS", 200)
    app = App(db)
    app.services()                                      # open (and migrate) before the lock is taken
    holder = _hold_write_lock(db, 1.5)
    item = {"id": 2589, "q": 2, "max": 100, "from": "alliance", "to": "horde", "k": "cross:2589", "group": "cross", "name": "Linen Cloth"}
    t0 = time.monotonic()
    r = call(app, "POST", "/api/cart", body={"items": [item]})
    assert r["saved"] == 1 and time.monotonic() - t0 >= 1.0
    holder.join()
    assert [c["k"] for c in SQLiteRepository(db).get_setting("cart")] == ["cross:2589"]


def test_user_write_gives_a_clear_not_saved_error_past_its_deadline(db, monkeypatch):
    monkeypatch.setattr(userwrite, "ATTEMPT_BUSY_MS", 100)
    monkeypatch.setattr(userwrite, "DEADLINE_S", 0.6)
    app = App(db)
    app.services()
    holder = _hold_write_lock(db, 2.0)
    with pytest.raises(ApiError) as e:
        call(app, "POST", "/api/settings", body={"ruleset": "normal"})
    assert e.value.status == 503 and "NOT saved" in str(e.value)
    assert not app.write_lock.locked()
    holder.join()
    assert call(app, "GET", "/api/settings")["ruleset"] != "normal"


def test_user_write_does_not_retry_other_errors(db):
    repo = SQLiteRepository(db)
    n = []

    def bad():
        n.append(1)
        repo.conn.execute("INSERT INTO no_such_table VALUES (1)")
    with pytest.raises(sqlite3.OperationalError):
        userwrite.user_write(repo, bad)
    assert n == [1] and not repo.conn.in_transaction


# ── GI-050: one build per key; invalidate after the write ──────────────────
def test_waiters_never_start_a_second_build_and_share_a_failure(db):
    app = App(db)
    calls = []

    def slow_fail():
        calls.append(1)
        time.sleep(0.3)
        raise ApiError(409, "not yet")
    errs = []

    def go():
        try:
            app._cached(app.services(), "/api/y", {}, slow_fail, False)
        except ApiError as e:
            errs.append(e.status)
    ts = [threading.Thread(target=go) for _ in range(4)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    assert len(calls) == 1 and errs == [409] * 4 and app._inflight == {}


def test_long_build_is_waited_for_not_duplicated(db, monkeypatch):
    """APP-004: a waiter used to give up after 2 x 60 s and build the page itself (4 builds of a
    212-281 s page). Simulated with a 2 s build and the waiters' poll shortened to 0.05 s (so each
    waiter times out ~40 times: the old code built it again after its second time-out)."""
    app = App(db)
    calls = []
    monkeypatch.setattr(App, "WAIT_POLL_S", 0.05)

    def slow():
        calls.append(1)
        time.sleep(2.0)
        return {"ok": len(calls)}
    out = []
    ts = [threading.Thread(target=lambda: out.append(app._cached(app.services(), "/api/z", {}, slow, False)))
          for _ in range(4)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    assert len(calls) == 1 and out == [{"ok": 1}] * 4


def test_cache_is_invalidated_after_the_write_not_before(db):
    app = App(db)

    def write_and_meanwhile_build(s, q, b):
        # the warmer (or another tab) builds a page while this write runs
        app._cached(s, "/api/items", {"q": "x"}, lambda: ["pre-write"], True)
        assert app._cache
        return {"ok": True}
    app.route("POST", r"/api/test-write", write_and_meanwhile_build)
    call(app, "POST", "/api/test-write")
    assert not app._cache                               # the page built during the write was dropped


# ── GI-051: bounded caches; request connections closed ─────────────────────
def test_response_cache_is_bounded_by_bytes(db, monkeypatch):
    app = App(db)
    monkeypatch.setattr(App, "CACHE_MAX_BYTES", 50_000)
    monkeypatch.setattr(App, "CACHE_ITEM_MAX_BYTES", 30_000)
    s = app.services()
    for i in range(10):
        app._cached(s, f"/api/p{i}", {}, lambda: ["x" * 1000] * 10, True)      # ~10 KB each
    assert sum(app._cache_sizes.values()) <= 50_000 and len(app._cache) <= 5
    assert ("/api/p9", ()) in app._cache and ("/api/p0", ()) not in app._cache   # oldest evicted first
    big = app._cached(s, "/api/big", {}, lambda: ["x" * 1000] * 40, True)        # ~40 KB: served, not kept
    assert len(big) == 40 and ("/api/big", ()) not in app._cache


def test_request_connections_are_closed(db):
    if not os.path.isdir("/proc/self/fd"):
        pytest.skip("needs /proc")
    app = App(db)
    s = srv.AppServer(("127.0.0.1", 0), srv.make_handler(app, None))
    s.app = app
    t = threading.Thread(target=s.serve_forever, daemon=True)
    t.start()
    url = f"http://127.0.0.1:{s.server_address[1]}/api/version"

    def db_fds():
        n = 0
        for fd in os.listdir("/proc/self/fd"):
            try:
                if os.readlink(f"/proc/self/fd/{fd}").startswith(db):
                    n += 1
            except OSError:
                pass
        return n
    try:
        base = db_fds()
        from goldintel.api import localauth
        signed_in = localauth.bearer_header(localauth.read_secret(db))      # the local sign-in (GB-042)
        for _ in range(60):
            with urllib.request.urlopen(urllib.request.Request(url, headers=signed_in), timeout=10) as r:
                assert r.status == 200
        time.sleep(0.2)
        assert db_fds() - base < 10                      # was one connection (3 fds: db, wal, shm) per request
    finally:
        s.shutdown()
        s.server_close()


# ── GI-053: the planner never downloads inside the request ─────────────────
@pytest.mark.perf  # wall-clock bound (GB-185)
def test_planner_starts_the_recipe_download_in_the_background(tmp_path, monkeypatch):
    from goldintel.services import Services
    from goldintel.sources import catalog_fetch, hub
    db = str(tmp_path / "p.db")
    repo = SQLiteRepository(db)
    gate = threading.Event()

    def slow_ensure(r, http=None, now=None):
        gate.wait(10)                                  # "the network": as slow as we like
        r.conn.execute("INSERT INTO user_setting (key, value) VALUES ('hub.recipes_try', '{\"at\": 1, \"error\": \"offline\"}') "
                       "ON CONFLICT(key) DO UPDATE SET value=excluded.value")
        r.conn.commit()
        return "offline"
    monkeypatch.setattr(hub, "ensure_recipe_catalog", slow_ensure)
    monkeypatch.setattr(catalog_fetch, "BUNDLED", None)   # no bundled snapshot: the download path (P3-08 test covers it)
    done = threading.Event()
    catalog_fetch.ON_DONE.append(done.set)
    try:
        t0 = time.monotonic()
        d = Services(repo).leveling(None, None, "Alchemy", 150)
        assert time.monotonic() - t0 < 1.0 and d["plan"] is None and d.get("downloading") is True
        assert "background" in d["note"]
        assert Services(repo).leveling(None, None, "Alchemy", 150).get("downloading") is True   # single flight
        gate.set()
        assert done.wait(10)
    finally:
        catalog_fetch.ON_DONE.remove(done.set)
        gate.set()


# ── GI-054: Upgrades for a character whose class is unknown ────────────────
def test_upgrades_for_unknown_class_has_the_full_shape(db):
    repo = SQLiteRepository(db)
    cid = repo.one("SELECT character_id FROM character LIMIT 1")["character_id"]
    repo.conn.execute("UPDATE character SET class='' WHERE character_id=?", (cid,))
    repo.commit()
    d = call(App(db), "GET", "/api/upgrades", {"character_id": str(cid)})
    assert d["character"]["class"] == "" and d["basis"] == [] and d["rows"] == []
    assert d["counts"]["upgrades"] == 0 and "class isn't known" in d["note"] and d["note"] in d["notes"]
