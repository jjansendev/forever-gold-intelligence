"""Dashboard/API fixes of the bug hunt (6.3, 6.4, A.6), server side. JS side: test_dashboard_js.py."""
from __future__ import annotations

import json
import shutil
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))
from make_sample_db import build  # noqa: E402

from goldintel.api.ages import shift_ages  # noqa: E402
from goldintel.api.server import ApiError, App  # noqa: E402

HORDE = "forever.us.pvp.horde"


@pytest.fixture(scope="module")
def sample(tmp_path_factory):
    return build(str(tmp_path_factory.mktemp("dash") / "sample.db"))


@pytest.fixture()
def app(sample, tmp_path):
    db = str(tmp_path / "gi.db")
    shutil.copy(sample, db)
    a = App(db)
    a.local.keep_conn = True
    yield a
    a.release_thread()


def post(app, path, body, q=None):
    return app.dispatch("POST", path, q or {}, json.dumps(body).encode())


# ── GB-039 / APP-004: ages of cached pages ───────────────────────────────────
def _ages(o, out=None):
    out = [] if out is None else out
    if isinstance(o, dict):
        for k, v in o.items():
            if k in ("age", "age_s") and isinstance(v, int):
                out.append(v)
            else:
                _ages(v, out)
    elif isinstance(o, list):
        for v in o:
            _ages(v, out)
    return out


def test_cached_page_is_served_with_ages_moved_on(app):
    """The repro: GET /api/vendor-flips twice, 75 s apart, gave the same `age 1105`."""
    q = {"market": HORDE}
    first = app.dispatch("GET", "/api/crafting", q, b"")
    a1 = _ages(first)
    assert a1, "the page carries ages"
    key = next(k for k in app._cache if k[0] == "/api/crafting")
    fp, mono, out, started = app._cache[key]
    app._cache[key] = (fp, mono, out, started - 75)              # built 75 s earlier
    second = app.dispatch("GET", "/api/crafting", q, b"")
    assert _ages(second) == [a + 75 for a in a1]
    assert _ages(app._cache[key][2]) == a1, "the cached copy itself is unchanged"
    assert app.local.built_at == pytest.approx(started - 75)     # -> X-GI-Built-At header


def test_shift_ages_reevaluates_stale_on_live_rows():
    row = {"basis": "live", "age": 3000, "flags": [], "quote": {"source": "blizzard_api", "age_s": 3000, "basis": "live", "flags": []}}
    page = {"rows": [row], "n": 1}
    out = shift_ages(page, 5000)                                  # 8000 s > blizzard's 2 h
    assert out["rows"][0]["age"] == 8000 and out["rows"][0]["flags"] == ["stale"]
    assert out["rows"][0]["quote"]["flags"] == ["stale"] and out["rows"][0]["quote"]["age_s"] == 8000
    assert row["flags"] == [] and row["age"] == 3000             # copy on write
    assert shift_ages(page, 0) is page
    assert shift_ages(page, 100)["rows"][0]["flags"] == []        # 3100 s: still fresh
    median = {"basis": "median", "age": 10, "flags": []}
    assert shift_ages(median, 10 ** 6)["flags"] == []             # only live rows turn stale this way


# ── GB-116 / APP-016: deals seen ─────────────────────────────────────────────
def _deals(app, n, seen=False):
    c = app.services().repo.conn
    c.executemany("INSERT INTO deal_alert (alert_key, kind, title, created_at, seen_at) VALUES (?,?,?,?,?)",
                  [(f"k{i}", "flip", f"D{i}", 1000 + i, 5 if seen else None) for i in range(n)])
    c.commit()


def test_deals_unseen_counts_beyond_the_window_and_seen_marks_only_shown(app):
    _deals(app, 250)
    d = app.dispatch("GET", "/api/deals", {}, b"")
    assert len(d["deals"]) == 200 and d["unseen"] == 250           # the badge was capped at 200
    shown = [r["alert_key"] for r in d["deals"]]
    post(app, "/api/deals/seen", {"keys": shown})
    left = app.services().repo.query("SELECT alert_key FROM deal_alert WHERE seen_at IS NULL ORDER BY created_at")
    assert [r["alert_key"] for r in left] == [f"k{i}" for i in range(50)], "the 50 older ones were never shown"
    assert app.dispatch("GET", "/api/deals", {}, b"")["unseen"] == 50


def test_deals_seen_without_keys_marks_only_the_newest_window(app):
    _deals(app, 230)
    post(app, "/api/deals/seen", {})                              # an older page
    n = app.services().repo.one("SELECT COUNT(*) n FROM deal_alert WHERE seen_at IS NULL")["n"]
    assert n == 30
    with pytest.raises(ApiError) as e:
        post(app, "/api/deals/seen", {"keys": "k1"})
    assert e.value.status == 400


# ── GB-122 / APP-902: flip_strategy can be set and alerts / briefing follow it ──────────
def test_flip_strategy_is_settable_and_alerts_follow_it(app, monkeypatch):
    from goldintel import alerts
    from goldintel.services import Services
    r = post(app, "/api/settings", {"flip_strategy": "conservative"})
    assert r["flip_strategy"] == "conservative"
    with pytest.raises(ApiError) as e:
        post(app, "/api/settings", {"flip_strategy": "yolo"})
    assert e.value.status == 400
    seen = []
    real = Services.flips
    monkeypatch.setattr(Services, "flips", lambda self, m, st="balanced", **k: seen.append(st) or real(self, m, st, **k))
    s = app.services()
    s.repo.set_setting("alerts", {**alerts.settings(s.repo), "market": HORDE, "buy_signals": True})
    alerts.find_deals(s)
    assert seen and seen[0] == "conservative"
    seen.clear()
    app.dispatch("GET", "/api/briefing", {"market": HORDE}, b"")
    assert "conservative" in seen


# ── GB-124 / APP-904: the scheduled sync's result reaches /api/status ──────────────────
def test_status_carries_the_last_scheduled_sync(app, tmp_path, monkeypatch):
    from goldintel.api import server as srv
    from goldintel.db.repository import SQLiteRepository

    def boom(*a, **k):
        raise RuntimeError("401 invalid client")
    import goldintel.sources.blizzard as bz
    monkeypatch.setattr(bz, "sync_auctions", boom)
    monkeypatch.setattr("goldintel.sources.hub.hub_is_fresh", lambda *a: False)
    out = srv.sync_once(app.db_path, client=object())
    assert out == {"error": "401 invalid client"}
    app.release_thread()
    st = app.dispatch("GET", "/api/status", {"full": "0"}, b"")
    assert st["last_scheduled_sync"]["error"] == "401 invalid client" and st["last_scheduled_sync"]["at"]
    SQLiteRepository(app.db_path).close()
