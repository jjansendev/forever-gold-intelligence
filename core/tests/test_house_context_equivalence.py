"""Whole-house analysis reads per house, not per item (docs/audits/PERFORMANCE_FINDINGS.md §7): the per-house context
(market/prefetch.py scopes, with the observation-time window, the scan-churn read per scan and the daily rows; the
scorecard's signal days; cleared_many) changes how many statements a build costs, never what it says.

Every whole-house builder (Flipping, Crafting, Neutral ⇄ Faction, item search, Farming, vendor flips, price alerts,
the scorecard's recorded signals) is run on the SYNTHETIC sample database (tools/make_sample_db.py) with the context
off (one query per item, the reference) and on, from cold memos, and the outputs must be deeply equal. The sample is
extended with what reaches the other paths: an item last seen yesterday and one last seen days ago (the time window's
edges and fallbacks), an observation in the future, addon full scans with listings gone between them (scan churn),
price alerts in both houses and recorded buy signals."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))

from make_sample_db import build  # noqa: E402

from goldintel import services as S  # noqa: E402
from goldintel.db.repository import SQLiteRepository  # noqa: E402
from goldintel.flipping import engine as fengine, scorecard  # noqa: E402
from goldintel.market import analysis, impact, prefetch  # noqa: E402

HORDE = "forever.us.pvp.horde"
NEUTRAL = "forever.us.pvp.neutral"
DAY, HOUR = 86_400_000, 3_600_000
NOW = [0]


def _insert(repo, batch, source, market, key, ref, qty, unit, at):
    repo.conn.execute("INSERT INTO auction_observation (batch_id, source, market_id, item_key, item_id, auction_ref, "
                      "quantity, unit_buyout, listing_count, observed_at, confidence) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                      (batch, source, market, key, int(key.split("|")[0]), ref, qty, unit, 1, at, 0.9))


PINNED = 1_797_422_400_000        # 2026-12-16 12:00 UTC: the clock of the module's database (never the wall clock)


def _make_sample(path: str, now: int) -> str:
    """The sample database as of `now`: time.time is pinned while it is built and the clock is NOW[0] = now afterwards
    (what survives the import is relative to the UTC day, so the data depends on the time of day: pin it)."""
    mp = pytest.MonkeyPatch()
    mp.setattr("time.time", lambda: now / 1000)
    try:
        return _build_sample(path, now)
    finally:
        mp.undo()


@pytest.fixture(scope="module")
def sample(tmp_path_factory):
    mp = pytest.MonkeyPatch()
    mp.setattr("time.time", lambda: PINNED / 1000)      # the code under test reads the same clock as NOW[0]
    try:
        yield _build_sample(str(tmp_path_factory.mktemp("hc") / "sample.db"), PINNED)
    finally:
        mp.undo()


def _build_sample(path: str, now: int) -> str:
    p = build(path)
    NOW[0] = now
    repo = SQLiteRepository(p)
    b = repo.one("SELECT batch_id, source, observed_at FROM ingest_batch WHERE market_id=? ORDER BY observed_at DESC "
                 "LIMIT 1", (HORDE,))
    # in the future (allowed by the import skew), last seen yesterday, last seen three days ago (outside the window)
    _insert(repo, b["batch_id"], b["source"], HORDE, "9000006", "future-1", 3, 1500, NOW[0] + 120_000)
    day0 = NOW[0] // DAY * DAY
    for key, at in (("9000002", day0 - 5 * HOUR), ("9000004", day0 - 3 * DAY + HOUR)):
        for i in range(3):
            _insert(repo, b["batch_id"], b["source"], HORDE, key, f"old-{key}-{i}", 5 + i, 900 + 40 * i, at)
    # addon full scans of the Horde house 6 h apart, some listings gone between them (scan churn)
    for n, at in enumerate((NOW[0] - 30 * HOUR, NOW[0] - 24 * HOUR, NOW[0] - 18 * HOUR)):
        cur = repo.conn.execute(
            "INSERT INTO ingest_batch (source, content_sha256, market_id, observed_at, ingested_at, complete, scope, "
            "status, note) VALUES ('addon', ?, ?, ?, ?, 1, 'all', 'ok', 'test churn')", (f"churn-{n}", HORDE, at, at))
        for key in ("9000001", "9000003", "9000005", "9000007"):
            for i in range(6 - 2 * n if key != "9000005" else 4):
                _insert(repo, cur.lastrowid, "addon", HORDE, key, f"c{n}-{key}-{i}", 5 * (1 + i % 3), 700 + 10 * i, at)
    # price alerts on both houses (every direction) and buy signals old enough to be scored
    for m in (HORDE, NEUTRAL):
        for key, d, thr in (("9000003", "above", 1), ("9000005", "pct_under_median", 5), ("9000007", "supply_below", 10**6),
                            ("9000002", "below", 10**9), ("9000004", "below", 10**9)):
            repo.conn.execute("INSERT INTO price_alert (market_id, item_key, direction, threshold, created_at) "
                              "VALUES (?,?,?,?,?)", (m, key, d, thr, NOW[0]))
    for i, key in enumerate(("9000001", "9000003", "9000005", "9000007", "9000008")):
        for back in (20, 12, 9):
            at = NOW[0] - back * DAY - i * HOUR
            repo.conn.execute("INSERT INTO deal_alert (alert_key, kind, market_id, item_key, title, value, created_at) "
                              "VALUES (?,?,?,?,?,?,?)", (f"buy_signal:{HORDE}:{key}:{back}", "buy_signal", HORDE, key,
                                                         "test", 400 + 50 * i, at))
    # unlimited vendor prices well under the market: vendor flips reach the sold-price (cleared) step
    repo.conn.execute("INSERT OR IGNORE INTO vendor (npc_id, name, source) VALUES (?,?,?)", (990001, "Test Vendor", "test"))
    for iid in (9000001, 9000003, 9000005, 9000007, 9000008):
        repo.conn.execute("INSERT INTO vendor_price (npc_id, item_id, price, unit_qty, limited, observed_at, source) "
                          "VALUES (?,?,?,?,?,?,?)", (990001, iid, 20, 1, 0, NOW[0] - DAY, "test"))
    repo.commit()
    from goldintel.sources import catalog_fetch
    S.Services(repo, clock=lambda: NOW[0]).crafting(HORDE, catalog=True)
    catalog_fetch.wait(p, 30)
    repo.close()
    return p


def _cold() -> None:
    S.bump_settings_epoch()
    S._CROSS_MEMO.clear()
    analysis.invalidate()
    impact._MEMO.clear()
    scorecard._MEMO.clear()
    scorecard._REPLAY.clear()


def _with_context(on: bool, fn):
    """fn() with the per-house context on or off, from cold memos; the switches are put back afterwards."""
    was = (prefetch.ENABLED[0], analysis.CHURN_IN_BULK[0], scorecard.BULK[0], S.MEMO_ENABLED[0])
    prefetch.ENABLED[0] = analysis.CHURN_IN_BULK[0] = scorecard.BULK[0] = on
    S.MEMO_ENABLED[0] = False
    _cold()
    try:
        return fn()
    finally:
        prefetch.ENABLED[0], analysis.CHURN_IN_BULK[0], scorecard.BULK[0], S.MEMO_ENABLED[0] = was
        _cold()


def _builders(svc: S.Services) -> dict:
    from goldintel.fees import cut_rate
    out = {}
    for m in (HORDE, NEUTRAL):
        out[f"flips {m}"] = svc.flips(m, "balanced")
        out[f"flips short {m}"] = svc.flips(m, "balanced", short_history=True)
        out[f"crafting {m}"] = svc.crafting(m)
        out[f"search {m}"] = svc.search_items(m, limit=200)
        out[f"search q {m}"] = svc.search_items(m, q="Sample", limit=50)
        out[f"farming {m}"] = svc.farming(m)
        out[f"vendor {m}"] = svc.vendor_flips(m, with_skipped=True)
    out["cross_ah"] = svc.cross_ah(HORDE)
    out["cross_ah roi"] = svc.cross_ah(HORDE, min_roi=0.15)
    out["alerts"] = fengine.check_alerts(svc.repo, svc.h, NOW[0], record=False)
    out["recorded"] = scorecard.recorded(svc, HORDE, 7, cut_rate(svc.house_type(HORDE)))
    out["cleared"] = {k: svc.cleared(HORDE, k) for k in ("9000001", "9000003", "9000009", "1234567")}
    return out


def test_whole_house_builders_are_identical_with_and_without_the_house_context(sample):
    repo = SQLiteRepository(sample)
    svc = S.Services(repo, clock=lambda: NOW[0])
    off = _with_context(False, lambda: _builders(svc))
    on = _with_context(True, lambda: _builders(svc))
    assert off.keys() == on.keys()
    for k in off:
        assert off[k] == on[k], k                        # deep equality of the Python results (floats exact)
    # the extended sample reaches the paths it was extended for
    assert any(a["item_key"] == "9000003" for a in on["alerts"])
    assert on["recorded"]["evaluated"] > 0
    assert on["cleared"]["9000001"] is not None and on["cleared"]["1234567"] is None
    assert on[f"vendor {HORDE}"][0] or on[f"vendor {HORDE}"][1]        # vendor flips reached their decisions


def test_cleared_many_equals_one_cleared_per_item(sample):
    repo = SQLiteRepository(sample)
    svc = S.Services(repo, clock=lambda: NOW[0])
    keys = [r["item_key"] for r in repo.query("SELECT DISTINCT item_key FROM price_daily WHERE market_id=?", (HORDE,))]
    keys += ["1234567"]
    svc.CLEARED_CHUNK = 3                                  # several chunks
    assert svc.cleared_many(HORDE, keys) == {k: svc.cleared(HORDE, k) for k in keys}


def test_scope_answers_equal_the_per_item_queries(sample):
    """Every new answer of the scope against the query it replaces, at many moments: the newest observation at or
    before `until` (inside and before the time window), the newest in [lo, hi], the 24 h count, the priced daily
    rows and the scan churn of every key of the house."""
    repo = SQLiteRepository(sample)
    keys = [r["item_key"] for r in repo.query("SELECT DISTINCT item_key FROM auction_observation WHERE market_id=?",
                                              (HORDE,))] + ["9999999"]
    now = NOW[0]
    day0 = now // DAY * DAY
    moments = [now, now - 1, now + 200_000, day0, day0 - 1, day0 - DAY, day0 - DAY - 1, day0 - 2 * DAY, now - 3 * HOUR,
               day0 - 5 * HOUR, day0 - 5 * HOUR - 1]

    def latest(k, until):
        return repo.conn.execute("SELECT MAX(observed_at) FROM auction_observation WHERE market_id=? AND item_key=? "
                                 "AND observed_at<=?", (HORDE, k, until)).fetchone()[0]

    def n24(k, until):
        n = repo.conn.execute("SELECT COUNT(DISTINCT observed_at) FROM auction_observation WHERE market_id=? AND "
                              "item_key=? AND observed_at>? AND observed_at<=?", (HORDE, k, until - DAY, until)).fetchone()[0]
        return max(1, n or 0)

    def daily(k, lo, hi):
        return [(r[0], r[1], r[2]) for r in repo.conn.execute(
            "SELECT day, market_value, units_listed FROM price_daily WHERE market_id=? AND item_key=? AND day BETWEEN "
            "? AND ? AND market_value>0 ORDER BY day", (HORDE, k, lo, hi))]
    expect_latest = {(k, u): latest(k, u) for k in keys for u in moments}
    expect_between = {(k, lo, hi): (lambda t: t if t is not None and t >= lo else None)(latest(k, hi))
                      for k in keys for lo, hi in ((day0, now), (day0 - DAY, day0 - 1), (day0 - DAY, now),
                                                   (day0 - 3 * DAY, day0 - 2 * DAY - 1), (day0 - 2 * DAY, day0 - 1),
                                                   (day0 - 3 * DAY, now), (day0 - 9 * DAY, day0 - 8 * DAY - 1))}
    expect_daily = {k: daily(k, now // DAY - 30, now // DAY) for k in keys}
    covered = 0
    with prefetch.scope(repo, HORDE, keys, now) as pf:
        for (k, u), want in expect_latest.items():
            got = pf.latest_snapshot_time(k, u)
            if got is not prefetch.NOT_COVERED:
                covered += 1
                assert got == want, (k, u)
            else:      # only an answer before the times read may go to the database
                assert want is None or want < pf.times_from or u < pf.times_from, (k, u)
        for (k, lo, hi), want in expect_between.items():
            got = pf.latest_between(k, lo, hi)
            if got is prefetch.NOT_COVERED:   # only an old window of an item seen after it goes to the database
                assert lo < pf.times_from, (k, lo, hi)
            else:
                assert got == want, (k, lo, hi)
        for k in keys:
            t = pf._latest.get(k)
            if t is not None:
                assert pf.snapshots_24h(k, t) == n24(k, t), k
            assert pf.daily_priced(k, now // DAY - 30, now // DAY) == expect_daily[k], k
    assert covered


def test_scan_churn_in_bulk_equals_one_read_per_item(sample):
    repo = SQLiteRepository(sample)
    for m in (HORDE, NEUTRAL):
        keys = [r["item_key"] for r in repo.query("SELECT DISTINCT item_key FROM auction_observation WHERE market_id=?",
                                                  (m,))] + ["9999999"]
        for days in (2, 7):
            one = {k: analysis._scan_churn(repo, m, k, NOW[0], days) for k in keys}
            with prefetch.scope(repo, m, keys, NOW[0]):
                bulk = {k: analysis._scan_churn(repo, m, k, NOW[0], days) for k in keys}
            assert bulk == one, (m, days)
            if m == HORDE and days == 2:
                assert any(v and v["units_per_day"] for v in bulk.values())     # the churn path was reached


def _per_item_queries(path: str, age_calls: list[int] | None = None) -> tuple[list[str], list[str]]:
    """The statements of a whole-house build inside the context: (per-item reads of auction_observation, all).
    age_calls, if given, gets the number of keys of every cheapest_listing_ages_h call (KI-29)."""
    repo = SQLiteRepository(path)
    svc = S.Services(repo, clock=lambda: NOW[0])
    seen: list[str] = []

    def run():
        repo.conn.set_trace_callback(seen.append)
        try:
            svc.flips(HORDE, "balanced")
            svc.cross_ah(HORDE)
            svc.vendor_flips(HORDE)
            fengine.check_alerts(repo, svc.h, NOW[0], record=False)
        finally:
            repo.conn.set_trace_callback(None)
    def no_single(*a, **k):
        raise AssertionError("cheapest_listing_age_h called per item in a whole-house build")
    mp = pytest.MonkeyPatch()
    mp.setattr(S.Services, "cheapest_listing_age_h", no_single)
    if age_calls is not None:
        real = S.Services.cheapest_listing_ages_h

        def counted(self, market_id, at_by_key, *a, **k):
            age_calls.append(len(at_by_key))
            return real(self, market_id, at_by_key, *a, **k)
        mp.setattr(S.Services, "cheapest_listing_ages_h", counted)
    try:
        _with_context(True, run)
    finally:
        mp.undo()
    repo.close()
    import re
    # the trace shows statements with their values filled in: a per-item read has item_key='<key>'
    return [q for q in seen if re.search(r"\bitem_key\s*=\s*'", q) and "auction_observation" in q], seen


def test_a_whole_house_build_has_no_query_per_item(sample):
    """Flipping on the Horde house inside the context: none of the per-item queries the production log repeated."""
    per_item, seen = _per_item_queries(sample)
    assert len(per_item) == 0, per_item[:10]
    assert not [q for q in seen if "SELECT batch_id, quantity, unit_buyout, listing_count" in q]


@pytest.mark.parametrize("hour", [0.5, 2.0, 3.0, 4.0, 13.0, 23 + 59 / 60])
def test_a_whole_house_build_has_no_query_per_item_at_any_time_of_day(tmp_path, hour):
    """The sample's rows are relative to the UTC day, so which items survive vendor_flips' tests depends on the hour: at
    02:00-04:00 UTC a fourth item did, and cheapest_listing_age_h asked the index twice for each (8 > 6, KI-27). The
    stuck-listing ages are read for all candidates at once: no per-item read of auction_observation at any hour."""
    now = PINNED // DAY * DAY + int(hour * HOUR)
    was = NOW[0]
    try:
        path = _make_sample(str(tmp_path / "sample.db"), now)
        mp = pytest.MonkeyPatch()
        mp.setattr("time.time", lambda: now / 1000)
        try:
            calls: list[int] = []
            per_item, seen = _per_item_queries(path, calls)
        finally:
            mp.undo()
    finally:
        NOW[0] = was
    assert not [q for q in per_item if "SELECT auction_ref FROM auction_observation" in q
                or "SELECT MIN(observed_at) t FROM auction_observation" in q], per_item[:10]
    assert len(per_item) == 0, per_item[:10]
    stmts = [q for q in seen if "WITH w(k, t) AS (VALUES" in q]                # KI-29: at most one call, one statement per 400 keys
    assert stmts or not calls, "the age statement was not recognised in the trace (SQL reworded?)"
    assert len(calls) <= 1 and len(stmts) <= -(-sum(calls) // 400), (calls, len(stmts))


def _age_lookups(path: str) -> tuple[list[int], list[str]]:
    """(keys per cheapest_listing_ages_h call, the age statements) of one whole-house build."""
    calls: list[int] = []
    _, seen = _per_item_queries(path, calls)
    stmts = [q for q in seen if "WITH w(k, t) AS (VALUES" in q]
    assert stmts or not calls, "the age statement was not recognised in the trace (SQL reworded?)"     # no vacuous pass
    return calls, stmts


def test_age_lookups_do_not_grow_with_the_number_of_items(sample):
    """KI-29: the age lookups of a whole-house build are one bulk call whose statements are per chunk of keys, never per
    item. The old check only looked for item_key='<key>' in the SQL, which a loop calling the bulk function with one key
    per item does not produce (one statement per item, values bound as parameters)."""
    calls, stmts = _age_lookups(sample)
    assert sum(calls) >= 2, f"the sample must have 2+ age candidates for this check to bite: {calls}"
    assert len(calls) == 1, f"one call for the whole house, not one per item: {calls}"
    assert len(stmts) <= -(-calls[0] // 400), (len(stmts), calls)         # at most one statement per chunk of 400 keys


def test_a_loop_calling_the_bulk_ages_one_key_at_a_time_fails_the_check(sample, monkeypatch):
    """The KI-29 mutant: vendor_flips asking cheapest_listing_ages_h once per candidate must be caught."""
    real = S.Services.cheapest_listing_ages_h

    def loop(self, market_id, at_by_key, *a, **k):
        out = {}
        for key, at in at_by_key.items():
            out.update(real(self, market_id, {key: at}, *a, **k))
        return out
    monkeypatch.setattr(S.Services, "cheapest_listing_ages_h", loop)
    calls, stmts = _age_lookups(sample)
    assert len(stmts) > 1 or len(calls) > 1, "the one-key loop went undetected"
    with pytest.raises(AssertionError):
        test_age_lookups_do_not_grow_with_the_number_of_items(sample)


def _legacy_age(repo, market, k, at):
    """cheapest_listing_age_h exactly as in 63a53f3: two statements per item, no tie-break."""
    r = repo.one("SELECT auction_ref FROM auction_observation WHERE market_id=? AND item_key=? AND observed_at=? "
                 "AND unit_buyout IS NOT NULL ORDER BY unit_buyout LIMIT 1", (market, k, at))
    if not r or not r["auction_ref"]:
        return None
    first = repo.one("SELECT MIN(observed_at) t FROM auction_observation WHERE market_id=? AND item_key=? "
                     "AND auction_ref=?", (market, k, r["auction_ref"]))
    return round((at - first["t"]) / 3_600_000, 1) if first and first["t"] else None


def test_cheapest_listing_ages_in_bulk_equal_one_read_per_item(sample, tmp_path):
    import shutil
    shutil.copy(sample, tmp_path / "copy.db")              # the module's database stays as the other tests expect it
    repo = SQLiteRepository(str(tmp_path / "copy.db"))
    svc = S.Services(repo, clock=lambda: NOW[0])
    at = NOW[0] - 2 * HOUR
    old = {}
    for n, t in enumerate((at - 48 * HOUR, at - 30 * HOUR, at - 5 * HOUR, at)):        # (batch_id, auction_ref) is unique: a batch per time
        old[t] = {"batch_id": repo.conn.execute(
            "INSERT INTO ingest_batch (source, content_sha256, market_id, observed_at, ingested_at, complete, scope, "
            "status, note) VALUES ('addon', ?, ?, ?, ?, 1, 'all', 'ok', 'test ages')", (f"ages-{n}", HORDE, t, t)).lastrowid,
            "source": "addon"}
    # a tie on the cheapest price whose obs_id order and text order of auction_ref disagree ('bz:99999' sorts after
    # 'bz:100000' as text but is inserted first), the 99999 listing first seen 48 h before
    _insert(repo, old[at - 48 * HOUR]["batch_id"], "addon", HORDE, "9100001", "bz:99999", 1, 500, at - 48 * HOUR)
    _insert(repo, old[at]["batch_id"], "addon", HORDE, "9100001", "bz:99999", 1, 500, at)
    _insert(repo, old[at]["batch_id"], "addon", HORDE, "9100001", "bz:100000", 1, 500, at)
    # a second tie where the NEWER listing has the lower obs_id (the old pick: 0.0 h); the older one, first seen 30 h earlier, wins now
    _insert(repo, old[at]["batch_id"], "addon", HORDE, "9100002", "t2-new", 1, 600, at)
    _insert(repo, old[at - 30 * HOUR]["batch_id"], "addon", HORDE, "9100002", "t2-old", 1, 600, at - 30 * HOUR)
    _insert(repo, old[at]["batch_id"], "addon", HORDE, "9100002", "t2-old", 1, 600, at)
    # many keys, to cross chunk boundaries: each with a listing seen twice
    for n in range(1000):
        k = f"91{n + 10:05d}"
        for t in (at - 5 * HOUR, at):
            _insert(repo, old[t]["batch_id"], "addon", HORDE, k, f"bz:{n}", 1, 700 + n % 7, t)
    repo.commit()
    ats = {r["item_key"]: r["t"] for r in repo.query(
        "SELECT item_key, MAX(observed_at) t FROM auction_observation WHERE market_id=? GROUP BY item_key", (HORDE,))}
    ats["9999999"] = NOW[0]                                # nothing listed: None
    ats["9000001"] = None                                  # no time: None (the old contract)
    want = {k: (_legacy_age(repo, HORDE, k, t) if t is not None else None) for k, t in ats.items()}
    tied = {r["item_key"] for r in repo.query(
        "SELECT o.item_key FROM auction_observation o WHERE o.market_id=? AND o.unit_buyout IS NOT NULL "
        "AND o.unit_buyout=(SELECT MIN(m.unit_buyout) FROM auction_observation m WHERE m.market_id=o.market_id "
        "AND m.item_key=o.item_key AND m.observed_at=o.observed_at) GROUP BY o.item_key, o.observed_at HAVING COUNT(*)>1", (HORDE,))}
    assert {"9100001", "9100002"} <= tied
    # the two ties: old pick (63a53f3, lowest obs_id) vs the rule now (oldest listing wins)
    assert (want["9100001"], want["9100002"]) == (48.0, 0.0)
    expect = {**want, "9100001": 48.0, "9100002": 30.0}
    assert want["9999999"] is None and want["9000001"] is None and len(ats) > 1000
    assert sum(v is not None for v in want.values()) > 1000
    for chunk in (400, 7):
        got = svc.cheapest_listing_ages_h(HORDE, ats, chunk=chunk)
        assert {k: v for k, v in got.items() if k not in tied} == {k: v for k, v in want.items() if k not in tied}
        assert {k: got[k] for k in tied} == {k: expect[k] for k in tied}
    assert all(svc.cheapest_listing_age_h(HORDE, k, t) == expect[k] for k, t in list(ats.items())[:50] + [("9100002", ats["9100002"])])
    assert svc.cheapest_listing_ages_h(HORDE, {}) == {}
    repo.close()


def _main_ages(repo, market_id, at_by_key, chunk=400):
    """cheapest_listing_ages_h exactly as on main at 25aa88e (two statements per chunk, a first-sighting scan per tied listing)."""
    out = {k: None for k in at_by_key}
    items = [(k, at) for k, at in at_by_key.items() if at is not None]
    for i in range(0, len(items), chunk):
        ch = items[i:i + chunk]
        vals = ",".join("(?,?)" for _ in ch)
        flat = [x for kv in ch for x in (kv[0], int(kv[1]))]
        refs = repo.query(
            "SELECT v.column1 k, v.column2 t, (SELECT o.auction_ref FROM auction_observation o WHERE o.market_id=? "
            "AND o.item_key=v.column1 AND o.observed_at=v.column2 AND o.auction_ref IS NOT NULL AND o.auction_ref<>'' "
            "AND o.unit_buyout=(SELECT MIN(m.unit_buyout) FROM auction_observation m WHERE m.market_id=? "
            "AND m.item_key=v.column1 AND m.observed_at=v.column2) "
            "ORDER BY (SELECT MIN(f.observed_at) FROM auction_observation f WHERE f.market_id=? "
            "AND f.item_key=o.item_key AND f.auction_ref=o.auction_ref), o.obs_id LIMIT 1) ref "
            f"FROM (VALUES {vals}) v", (market_id, market_id, market_id, *flat))
        found = [(r["k"], r["t"], r["ref"]) for r in refs if r["ref"]]
        if not found:
            continue
        vals = ",".join("(?,?)" for _ in found)
        firsts = repo.query(
            "SELECT v.column1 k, (SELECT MIN(o.observed_at) FROM auction_observation o WHERE o.market_id=? "
            f"AND o.item_key=v.column1 AND o.auction_ref=v.column2) t FROM (VALUES {vals}) v",
            (market_id, *[x for f in found for x in (f[0], f[2])]))
        first = {r["k"]: r["t"] for r in firsts}
        for k, t, _ in found:
            if first.get(k):
                out[k] = round((t - first[k]) / 3_600_000, 1)
    return out


@pytest.mark.parametrize("seed", [1, 2, 3])
def test_cheapest_listing_ages_equal_main_on_random_data(tmp_path, seed):
    """KI-28: the one-pass bulk read gives exactly what main's did: 1,100+ keys, ~20% variant keys, never-listed keys,
    at=None, NULL buyouts, empty refs at the lowest price (never a candidate), a second market, shuffled insert order (obs_id unrelated to age), many ties
    (up to 40-way), ties on the first sighting too, other snapshots than the latest, chunk sizes 400 and 7."""
    import random
    rnd = random.Random(seed)
    repo = SQLiteRepository(str(tmp_path / "r.db"))
    base = PINNED - 10 * DAY
    times = [base + n * HOUR for n in range(5)]
    bid: dict[tuple[str, int], int] = {}
    for m in (HORDE, NEUTRAL):
        repo.conn.execute("INSERT OR IGNORE INTO market (market_id, region, ruleset, faction, house_type) "
                          "VALUES (?, 'us', 'pvp', 'horde', 'faction')", (m,))
        for t in times:
            bid[m, t] = repo.conn.execute(
                "INSERT INTO ingest_batch (source, content_sha256, market_id, observed_at, ingested_at, complete, scope, "
                "status, note) VALUES ('addon', ?, ?, ?, ?, 1, 'all', 'ok', 'eq')", (f"{m}-{t}", m, t, t)).lastrowid
    keys = [f"{9_000_000 + n}" + (f"|bz:{n % 90 + 1}" if rnd.random() < 0.2 else "") for n in range(1100)]
    rows = []
    for m in (HORDE, NEUTRAL):
        for k in keys:
            size = rnd.choice([1, 1, 1, 2, 3, 5, 40]) if m == HORDE else 2
            for j in range(size):                                   # a tied group: same price at one time, own first sighting
                at = rnd.choice(times)
                for t in sorted({at, rnd.choice(times[:times.index(at) + 1])}):
                    rows.append((bid[m, t], m, k, f"tie-{k}-{j}-{m[-5:]}", 1 if t == at else 9000, t))
            for j in range(rnd.randint(0, 5)):                      # other listings, some without a price or a ref
                t = rnd.choice(times)
                ref = f"o-{k}-{j}-{m[-5:]}"
                rows.append((bid[m, t], m, k, ref, rnd.choice([None, 1, 2, 500]), t))
    for n, (m, t) in enumerate((m, t) for m in (HORDE, NEUTRAL) for t in times):
        rows.append((bid[m, t], m, keys[n * 7], "", 1, t))        # an empty ref at the lowest price (1): one per batch (unique key)
    rnd.shuffle(rows)
    repo.conn.executemany(
        "INSERT INTO auction_observation (batch_id, source, market_id, item_key, item_id, auction_ref, quantity, "
        "unit_buyout, listing_count, observed_at, confidence) VALUES (?, 'addon', ?, ?, ?, ?, 1, ?, 1, ?, 0.9)",
        [(b, m, k, int(k.split("|")[0]), ref, u, t) for b, m, k, ref, u, t in rows])
    repo.commit()
    assert repo.one("SELECT COUNT(*) n FROM auction_observation")["n"] == len(rows)          # nothing was silently dropped
    assert repo.one("SELECT COUNT(*) n FROM auction_observation WHERE auction_ref=''")["n"] == 2 * len(times)
    ats: dict[str, int | None] = {k: (None if rnd.random() < 0.05 else rnd.choice(times)) for k in keys}
    ats.update({f"never{n}|bz:{n}": times[-1] for n in range(20)})
    svc = S.Services(repo, clock=lambda: NOW[0])
    found = 0
    for m in (HORDE, NEUTRAL):
        for chunk in (400, 7):
            want = _main_ages(repo, m, ats, chunk)
            got = svc.cheapest_listing_ages_h(m, ats, chunk=chunk)
            assert got == want, [(k, got[k], want[k]) for k in ats if got[k] != want[k]][:5]
            found += sum(v is not None for v in got.values())
    assert found > 2000
    repo.close()


@pytest.mark.parametrize("page", [1, 3, 7, 50_000])
def test_rates_market_read_in_pages_equals_one_scan(sample, monkeypatch, page):
    """demand.rates_market reads the house's rows in pages that end at a whole item (no read held while the rates are
    worked out): the same rates as one scan (the row-dict reference), whatever the page size."""
    from goldintel.market import demand as dm
    repo = SQLiteRepository(sample)
    want = dm._rates_market_rows(repo, HORDE, NOW[0], 14, None)
    assert want
    monkeypatch.setattr(dm, "RATE_PAGE", page)
    assert dm.rates_market(repo, HORDE, NOW[0], 14, None) == want
    assert dm.rates_market(repo, HORDE, NOW[0], 7, 0.95) == dm._rates_market_rows(repo, HORDE, NOW[0], 7, 0.95)


def test_busiest_keys_equal_the_one_statement(sample):
    """services.flips.busiest_keys (daily rows read a few days per statement, merged in Python) == the one UNION
    statement it replaced, for every limit, with auctionhouse.fyi days (a NULL quantity, a variant, a key only there,
    a future day) and ties."""
    from goldintel.services import flips as F
    repo = SQLiteRepository(sample)
    today = NOW[0] // DAY
    rows = [("9000001", today - 3, 10**6), ("9000002", today - 40, 10**7), ("9000003", today - 2, None),
            ("9555555", today - 1, 77), ("9555556", today - 1, None), ("9000004|v1", today, 5), ("9000005", today + 1, 999)]
    for k, d, q in rows:
        repo.conn.execute("INSERT OR REPLACE INTO external_daily (source, market_id, item_key, day, quantity, fetched_at) "
                          "VALUES ('ahfyi',?,?,?,?,?)", (HORDE, k, d, q, NOW[0]))
    try:
        for since in (today - 30, today - 3, today + 2):
            for only in (False, True):
                where = "AND instr(item_key,'|')=0" if only else ""
                for n in (-1, 0, 3, 25):
                    want = [r["item_key"] for r in repo.query(
                        f"""SELECT item_key, MAX(u) u FROM (
                             SELECT item_key, units_listed u FROM price_daily WHERE market_id=? AND day>=? {where}
                             UNION ALL
                             SELECT item_key, quantity u FROM external_daily WHERE market_id=? AND day>=? {where})
                           GROUP BY item_key ORDER BY u DESC, item_key LIMIT ?""", (HORDE, since, HORDE, since, n))]
                    assert F.busiest_keys(repo, HORDE, since, today, n, only) == want, (since, only, n)
    finally:
        repo.conn.rollback()
