"""The Trading Desk's Overview answers within a time budget (0.26.0): after a night off the app caught up on hours of
scans, every import held the database for minutes, and the Desk timed out at the browser's 120 s. A slow build now
finishes on its own thread while the request answers with the last finished Overview (marked) or 'building'."""
import threading
import time

import pytest

from goldintel.api.server import App


class _Svc:
    def __init__(self, gate, calls):
        self.gate, self.calls = gate, calls

    def overview(self, market_id):
        self.calls.append(market_id)
        self.gate.wait(10)
        return {"market_id": market_id, "n": len(self.calls)}


def _app(gate, calls, now=lambda: 1_800_000_000_000):
    app = App.__new__(App)
    app.local = threading.local()
    app.clock = now
    app.OVERVIEW_BUDGET_S = 0.2
    app.services = lambda: _Svc(gate, calls)
    app.release_thread = lambda: None
    return app


@pytest.mark.perf
def test_a_slow_build_answers_building_then_the_result_then_stale_while_rebuilding():
    gate, calls = threading.Event(), []
    app = _app(gate, calls)
    t0 = time.monotonic()
    out = app.overview_budgeted(None, "m")
    assert out["status"] == "building" and time.monotonic() - t0 < 2
    assert app.overview_budgeted(None, "m")["status"] == "building"
    assert calls == ["m"], "one build at a time, however many requests"
    gate.set()
    time.sleep(0.1)
    done = app.overview_budgeted(None, "m")
    assert done == {"market_id": "m", "n": 1}
    gate.clear()                                       # the next build is slow again
    out = app.overview_budgeted(None, "m")
    assert out["n"] == 1 and out["overview_stale"]["rebuilding"] is True and "age_s" in out["overview_stale"]
    gate.set()


@pytest.mark.perf
def test_a_fast_build_is_answered_directly_and_a_failure_is_reported():
    gate, calls = threading.Event(), []
    gate.set()
    app = _app(gate, calls)
    assert app.overview_budgeted(None, "m") == {"market_id": "m", "n": 1}

    class Boom(_Svc):
        def overview(self, market_id):
            raise RuntimeError("no")
    app.services = lambda: Boom(gate, calls)
    with pytest.raises(RuntimeError):
        app.overview_budgeted(None, "m")


def test_stand_in_answers_are_never_cached():
    app = App.__new__(App)
    app._lock = threading.Lock()
    app._cache, app._cache_sizes = {}, {}
    app.CACHE_ITEM_MAX_BYTES = 10**9
    app._touch = lambda k: None
    app._store("k1", "fp", lambda: {"status": "building"})
    app._store("k2", "fp", lambda: {"x": 1, "overview_stale": {}})
    assert app._cache == {}


def test_the_pre_build_waits_while_imports_are_queued(monkeypatch):
    """0.26.0: during a catch-up the pre-build competed with every import (one run took 99 min). With two or more
    writers queued it is deferred, at most BACKLOG_MAX_DEFER_S since its last run."""
    import time as _t
    from goldintel.workers import warmer as w
    from goldintel import writer
    warm = w.CacheWarmer.__new__(w.CacheWarmer)
    monkeypatch.setattr(writer.WRITER, "waiting_threads", lambda: {1, 2, 3})
    warm._prebuild_at = _t.monotonic()
    assert warm.prebuild(object()) is None
    warm._prebuild_at = _t.monotonic() - w.CacheWarmer.BACKLOG_MAX_DEFER_S - 1
    called = []
    monkeypatch.setattr("goldintel.workers.prebuild.due", lambda s, **k: called.append(1) or [])
    monkeypatch.setattr("goldintel.services.fusion_shadow.due", lambda *a, **k: [])
    warm.app = type("A", (), {"quiet_for": lambda self: 0.0})()
    warm.prebuild(type("S", (), {"clock": lambda self: 0})())
    assert called == [1], "past the longest deferral it runs even with a queue"


def test_catch_up_pauses_optional_feeds_and_lets_older_builds_stand_in(monkeypatch):
    """0.26.0: during a catch-up (3+ writers queued) the extra price history and shared scans wait, and a kept
    build up to 36 h old may stand in (the Desk then says 'as of')."""
    from goldintel import writer
    from goldintel.services import prebuilt
    monkeypatch.setattr(writer.WRITER, "waiting_threads", lambda: {1, 2, 3})
    assert writer.catching_up()
    monkeypatch.setattr(prebuilt, "settings_stamp", lambda repo: "s")
    now = 1_800_000_000_000
    m = {"sstamp": "s", "built_at": now - 13 * 3_600_000}
    assert prebuilt.stale_ok(None, m, now=now, scan=(now - 14 * 3_600_000, "blizzard_api"))
    assert not prebuilt.stale_ok(None, {**m, "built_at": now - 40 * 3_600_000}, now=now, scan=None)
    monkeypatch.setattr(writer.WRITER, "waiting_threads", lambda: set())
    assert not writer.catching_up()
    assert not prebuilt.stale_ok(None, m, now=now, scan=(now - 14 * 3_600_000, "blizzard_api"))
