"""Performance budget and same-answer guards for the 2026-12 performance pass (docs/audits/PERFORMANCE_FINDINGS.md, P-1..P-5).

Wall time on a shared 2-CPU machine is noisy, so the budget counts SQL statements per page (a counting trace
callback on the app's connection) on small synthetic databases built by tools/make_perf_db.py:
- per page, a cold build stays under a statement budget (gross regressions: a query per item in a loop);
- doubling the items of a house adds (almost) no statements: the loops read in bulk (market/prefetch.py).
And every optimisation of the pass gives the same answer as the code it replaced:
- demand.rates_market (tuples) == demand._rates_market_rows (the original row-dict implementation);
- impact.calibrate is memoised across the clock hour without new data, and recalibrates on a new batch;
- the shared-sales floor read once per prefetch scope == one read per item;
- Flipping's one "busiest" statement scans the same keys, in the same order, as the two it replaced;
- the warmer pre-builds the Best actions panel under the dashboard's own request key.
"""
from __future__ import annotations

import os
import random
import sys
from pathlib import Path

import pytest

from goldintel import services as S
from goldintel.db.repository import SQLiteRepository
from goldintel.market import analysis, demand as dm, impact, prefetch
from goldintel.markets import Market

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))

HORDE = "forever.us.pvp.horde"
DAY, HOUR = 86_400_000, 3_600_000
FIELDS = dm.FIELDS


# ── synthetic databases ─────────────────────────────────────────────────────────────────────────────
def _perf_db(path: Path, items: int) -> str:
    import make_perf_db
    os.environ.setdefault("GOLDINTEL_NO_KEYCHAIN", "1")
    make_perf_db.main([str(path), "--days", "4", "--items", str(items), "--listings", "40"])
    return str(path)


@pytest.fixture(scope="module")
def dbs(tmp_path_factory):
    d = tmp_path_factory.mktemp("budget")
    return {n: _perf_db(d / f"p{n}.db", n) for n in (60, 120)}


def _newest(path: str) -> int:
    import sqlite3
    c = sqlite3.connect(path)
    try:
        return c.execute("SELECT MAX(observed_at) FROM auction_observation").fetchone()[0]
    finally:
        c.close()


def _cold(app) -> None:
    import bench_api
    bench_api.make_cold(app)


def _statements(path: str, routes: list[tuple[str, dict]]) -> dict[str, int]:
    """SQL statements of a cold build of each route (memo on, as the running app has it)."""
    from goldintel.api.server import App
    now = _newest(path) + 30 * 60_000
    app = App(path, clock=lambda: now)
    out = {}
    was = S.MEMO_ENABLED[0]
    S.MEMO_ENABLED[0] = True
    try:
        for path_, q in routes:
            _cold(app)
            s = app.services()
            seen: list[str] = []
            s.repo.conn.set_trace_callback(seen.append)
            try:
                app.dispatch("GET", path_, {"market": HORDE, **q}, b"")
            finally:
                s.repo.conn.set_trace_callback(None)
            out[path_ + "?" + "&".join(f"{k}={v}" for k, v in q.items())] = len(seen)
    finally:
        S.MEMO_ENABLED[0] = was
        _cold(app)
    return out


ROUTES = [("/api/flips", {"strategy": "balanced"}), ("/api/signals/flow", {}), ("/api/opportunities/best", {"n": "5"}),
          ("/api/overview", {}), ("/api/briefing", {}), ("/api/crafting", {"method": "current"}),
          ("/api/swing", {}), ("/api/disenchant", {}), ("/api/signals/shortage", {}), ("/api/signals/gaps", {}),
          ("/api/signals/demand-jumps", {}), ("/api/signals/dips", {})]
# Statements of a cold build on the 120-item database (measured 2026-12-09 after the pass: flips 75, flow 23 (was
# 906: a query per item for the trust fields), best 464, overview 492, briefing 106, crafting 43, swing 53,
# disenchant 14, shortage 9, gaps 22, demand jumps 24, dips 32), with ~1.5x headroom for ordinary growth. A page
# that starts reading per item in a loop goes far past it (the house has ~120 keys, ~9 statements each).
BUDGET = {"/api/flips?strategy=balanced": 120, "/api/signals/flow?": 60, "/api/opportunities/best?n=5": 700,
          "/api/overview?": 750, "/api/briefing?": 200, "/api/crafting?method=current": 100, "/api/swing?": 100,
          "/api/disenchant?": 40, "/api/signals/shortage?": 40, "/api/signals/gaps?": 60,
          "/api/signals/demand-jumps?": 60, "/api/signals/dips?": 80}
# Statements a page may add when the house has twice the items (69 -> 117 keys): measured +2 for both
PER_ITEM_SLACK = {"/api/flips?strategy=balanced": 20, "/api/signals/flow?": 20}


@pytest.mark.perf
def test_cold_pages_stay_within_their_statement_budget(dbs):
    got = _statements(dbs[120], ROUTES)
    over = {k: (n, BUDGET[k]) for k, n in got.items() if n > BUDGET[k]}
    assert not over, f"statements (got, budget): {over}; all: {got}"


@pytest.mark.perf
def test_flipping_reads_in_bulk_not_per_item(dbs):
    small, big = (_statements(dbs[n], ROUTES[:2]) for n in (60, 120))
    for k, slack in PER_ITEM_SLACK.items():
        assert big[k] - small[k] <= slack, (k, small[k], big[k])


# ── rates_market: the tuple path gives the row-dict path's numbers ─────────────────────────────────
def _demand_db(tmp_path, n_items: int = 400, seed: int = 5) -> tuple[SQLiteRepository, int]:
    rnd = random.Random(seed)
    repo = SQLiteRepository(str(tmp_path / "d.db"))
    repo.upsert_market(Market(HORDE, "us", "pvp", "horde", "faction", False))
    now = 20_000 * DAY + 13 * HOUR
    today = now // DAY
    rows = []
    for i in range(n_items):
        key = str(1000 + i) if i % 9 else f"{1000 + i}|{i % 5}"
        kind = i % 6
        for day in range(today - 16, today + 1):
            if rnd.random() < 0.25:
                continue
            for source in ("own", "repo"):
                if rnd.random() < (0.5 if source == "own" else 0.3):
                    continue
                pairs = 0 if kind == 1 and rnd.random() < 0.3 else rnd.randint(1, 24)
                span = rnd.choice((15 * 60_000, 3_600_000 * rnd.randint(1, 24)))
                sales = 0.0 if kind in (0, 2) else round(rnd.uniform(0, 40) * (kind / 3), 3)
                partial, early = rnd.randint(0, 5), rnd.randint(0, 9)
                rows.append((HORDE, key, day, source, sales, rnd.randint(0, 5), rnd.randint(0, 50), partial, early,
                             rnd.randint(0, 4), rnd.randint(0, 4), rnd.randint(0, 12), span, pairs,
                             rnd.randint(0, pairs), rnd.randint(0, 6) * HOUR, rnd.randint(0, 10**6)))
    repo.conn.executemany(f"INSERT INTO demand2_daily (market_id, item_key, day, source, {', '.join(FIELDS)}) "
                          f"VALUES (?,?,?,?,{','.join('?' * len(FIELDS))})", rows)
    repo.conn.commit()
    return repo, now


@pytest.mark.parametrize("days,min_rate", [(7, 0.95), (14, None), (14, 2.0), (7, None), (3, 0.5)])
def test_rates_market_tuples_equal_the_row_dicts(tmp_path, days, min_rate):
    repo, now = _demand_db(tmp_path)
    a = dm.rates_market(repo, HORDE, now, days=days, min_rate=min_rate)
    b = dm._rates_market_rows(repo, HORDE, now, days=days, min_rate=min_rate)
    assert a == b and list(a) == list(b)             # the same numbers, in the same order
    assert len(a) > 50
    repo.close()


def test_rates_market_with_calibrated_shared_days_takes_the_row_path(tmp_path, monkeypatch):
    repo, now = _demand_db(tmp_path)
    cal = dict(dm._calibration_info(repo), shared_factor=0.8)
    monkeypatch.setattr(dm, "_calibration_info", lambda r: cal)
    calls = []
    real = dm._rates_market_rows
    monkeypatch.setattr(dm, "_rates_market_rows", lambda *a, **k: calls.append(1) or real(*a, **k))
    assert dm.rates_market(repo, HORDE, now, days=7) == real(repo, HORDE, now, 7)
    assert calls == [1]
    repo.close()


# ── impact: memoised until new data, not per clock hour ─────────────────────────────────────────────
def test_impact_is_calibrated_once_across_the_hour_without_new_data(tmp_path, monkeypatch):
    repo, now = _demand_db(tmp_path)                               # now: 13:00 UTC of a fixed day
    repo.conn.execute("INSERT INTO ingest_batch (source, content_sha256, market_id, scope, observed_at, ingested_at, "
                      "complete, status) VALUES ('blizzard_api', 'perf-budget', ?, 'all', ?, ?, 1, 'ok')",
                      (HORDE, now - 10 * 60_000, now))
    repo.conn.commit()
    impact._MEMO.clear()
    analysis.invalidate()
    calls = []
    real = impact._calibrate
    monkeypatch.setattr(impact, "_calibrate", lambda *a, **k: calls.append(1) or real(*a, **k))
    first = impact.calibrate(repo, HORDE, now)
    again = impact.calibrate(repo, HORDE, now + HOUR + 60_000)     # the next clock hour, same data, same day
    assert first == again and len(calls) == 1
    assert first == real(repo, HORDE, now, None)                   # the memo holds what a fresh calibration says
    impact.calibrate(repo, HORDE, now + 12 * HOUR)                  # the next day: the rates' window moved
    assert len(calls) == 2
    impact._MEMO.clear()
    repo.close()


def test_impact_recalibrates_when_a_new_batch_arrives(dbs, monkeypatch, tmp_path):
    import shutil
    path = str(tmp_path / "copy.db")
    shutil.copy(dbs[60], path)
    repo = SQLiteRepository(path)
    now = _newest(path) + 5 * 60_000
    impact._MEMO.clear()
    analysis.invalidate()
    calls = []
    real = impact._calibrate
    monkeypatch.setattr(impact, "_calibrate", lambda *a, **k: calls.append(1) or real(*a, **k))
    impact.calibrate(repo, HORDE, now)
    repo.conn.execute("INSERT INTO ingest_batch (source, content_sha256, market_id, scope, observed_at, ingested_at, "
                      "complete, status) SELECT source, 'perf-budget-new', market_id, scope, observed_at + 60000, "
                      "ingested_at, complete, status FROM ingest_batch WHERE market_id=? ORDER BY batch_id DESC LIMIT 1",
                      (HORDE,))
    repo.conn.commit()
    analysis.invalidate()                                          # the data token is re-read at most once a second
    impact.calibrate(repo, HORDE, now + 2 * 60_000)
    assert len(calls) == 2
    impact._MEMO.clear()
    repo.close()


# ── the shared-sales floor inside a prefetch scope ───────────────────────────────────────────────────
def test_shared_floor_in_a_scope_equals_one_read_per_item(tmp_path):
    repo, now = _demand_db(tmp_path, n_items=60)
    today = now // DAY
    keys = sorted({r["item_key"] for r in repo.query("SELECT DISTINCT item_key FROM demand2_daily")})
    rnd = random.Random(3)
    repo.conn.executemany(
        "INSERT INTO community_sales (market_id, item_key, day, contributors, units, median_unit, low_unit, high_unit, "
        "fetched_at) VALUES (?,?,?,?,?,?,?,?,?)",
        [(HORDE, k.split("|")[0], d, 2, rnd.randint(1, 400), 100, 90, 110, now) for k in keys[::2]
         for d in range(today - 20, today + 1) if rnd.random() < 0.6])
    repo.conn.commit()
    plain = {k: dm.estimate(repo, HORDE, k, now) for k in keys}
    seen: list[str] = []
    with prefetch.scope(repo, HORDE, keys, now):
        repo.conn.set_trace_callback(seen.append)
        scoped = {k: dm.estimate(repo, HORDE, k, now) for k in keys}
        repo.conn.set_trace_callback(None)
    assert scoped == plain
    assert any((d or {}).get("shared_floor") for d in plain.values())       # the floor is exercised
    assert sum("community_sales" in s for s in seen) == 1                  # one read for the whole scope
    repo.close()


def test_shared_floor_rereads_when_the_scope_grows(tmp_path):
    repo, now = _demand_db(tmp_path, n_items=30)
    today = now // DAY
    keys = sorted({r["item_key"] for r in repo.query("SELECT DISTINCT item_key FROM demand2_daily")})
    repo.conn.executemany(
        "INSERT INTO community_sales (market_id, item_key, day, contributors, units, median_unit, low_unit, high_unit, "
        "fetched_at) VALUES (?,?,?,?,?,?,?,?,?)", [(HORDE, k.split("|")[0], today - 1, 2, 5000, 1, 1, 1, now) for k in keys])
    repo.conn.commit()
    plain = {k: dm.estimate(repo, HORDE, k, now) for k in keys}
    with prefetch.scope(repo, HORDE, keys[:10], now):
        first = {k: dm.estimate(repo, HORDE, k, now) for k in keys[:10]}
        with prefetch.scope(repo, HORDE, keys[10:], now):                  # nested: the outer scope grows
            later = {k: dm.estimate(repo, HORDE, k, now) for k in keys[10:]}
    assert {**first, **later} == plain
    repo.close()


# ── Flipping: one "busiest" statement, the same keys in the same order ───────────────────────────────
def test_flips_scans_the_same_keys_as_the_two_statements_it_replaced(dbs, monkeypatch):
    from goldintel.services import flips as F
    path = dbs[120]
    repo = SQLiteRepository(path)
    now = _newest(path) + 30 * 60_000
    svc = S.Services(repo, clock=lambda: now)
    seen: list[str] = []
    real = F.analyse_item
    monkeypatch.setattr(F, "analyse_item", lambda r, h, m, k, *a, **kw: seen.append(k) or real(r, h, m, k, *a, **kw))
    since = now // DAY - 30

    def busiest(n, only):
        where = "AND instr(item_key,'|')=0" if only else ""
        return [r["item_key"] for r in repo.query(
            f"""SELECT item_key, MAX(u) u FROM (
                 SELECT item_key, units_listed u FROM price_daily WHERE market_id=? AND day>=? {where}
                 UNION ALL
                 SELECT item_key, quantity u FROM external_daily WHERE market_id=? AND day>=? {where})
               GROUP BY item_key ORDER BY u DESC, item_key LIMIT ?""", (HORDE, since, HORDE, since, n))]
    svc.LEGACY_SCAN_ROWS = 25                          # a house with more keys than the legacy scan
    out = svc.flips(HORDE)
    want = list(dict.fromkeys(busiest(25, False) + busiest(-1, True)))
    assert seen == want and out["evaluated"] == len(want)
    repo.close()


# ── the warmer pre-builds Best actions under the dashboard's request key ─────────────────────────────
def test_warmer_prebuilds_best_actions_for_the_dashboards_request(dbs, tmp_path):
    import shutil
    from goldintel.api.server import App
    from goldintel.workers.warmer import CacheWarmer
    path = str(tmp_path / "w.db")
    shutil.copy(dbs[60], path)
    now = _newest(path) + 30 * 60_000
    app = App(path, clock=lambda: now)
    m = app.services().default_market()
    w = CacheWarmer(app)
    assert w.run_once() == 7                                       # every seeded page, Best actions included
    # web/app.js bestActionsPanel: GET /api/opportunities/best?market=M&n=5 (a blank capital is not sent)
    key = ("/api/opportunities/best", tuple(sorted({"market": m, "n": "5"}.items())))
    assert app.is_warm(key, app._fingerprint(app.services()))
    assert w.run_once() == 0                                       # nothing new: nothing rebuilt


# ── the signal pages' trust scope (services/signals.py) and the flips/opportunity paths: same JSON ──────
def test_pages_are_identical_with_and_without_bulk_reads(dbs):
    import json
    from goldintel.api.server import App
    path = dbs[120]
    now = _newest(path) + 30 * 60_000
    app = App(path, clock=lambda: now)
    routes = ROUTES[:2] + [r for r in ROUTES if r[0].startswith("/api/signals/")] + [("/api/opportunities/best", {"n": "5"})]
    out = []
    for on in (False, True):
        prefetch.ENABLED[0] = on
        try:
            got = {}
            for p, q in routes:
                _cold(app)
                got[p + repr(q)] = json.dumps(app.dispatch("GET", p, {"market": HORDE, **q}, b""), sort_keys=True,
                                              default=str)
            out.append(got)
        finally:
            prefetch.ENABLED[0] = True
    assert out[0].keys() == out[1].keys()
    for k in out[0]:
        assert out[0][k] == out[1][k], k
