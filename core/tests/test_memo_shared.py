"""The services heavy-results memo (services._shared) on the sample database (SYNTHETIC: tools/make_sample_db.py).

- GB-184: the key is the bound call signature with defaults applied and dicts/sets frozen, so the Crafting
  page's call is memoised and flips(m) / flips(m, "balanced") / flips(m, "balanced", short_history=None)
  is one entry;
- GB-111: auctionhouse.fyi batches (one per item during a backfill) don't discard the memo;
- GB-192: the Neutral/Faction evaluation memo is cleared with the settings epoch;
- GB-047: the default crafting result (catalog=True) is under the per-item cap and memoised; its lists
  share rows, and the JSON is what it was (rows not shared);
- GI-107: results are handed out without copies; no route, data-file build or in-game section mutates
  one (memo_audit), and every page answers the same with the memo on as with it off.
"""
from __future__ import annotations

import copy
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))

from make_sample_db import build  # noqa: E402

from goldintel import services as S  # noqa: E402
from goldintel.api.server import App  # noqa: E402
from goldintel.db.repository import SQLiteRepository, now_ms  # noqa: E402

HORDE = "forever.us.pvp.horde"
NOW = [0]

PAGES = [
    ("/api/overview", {}), ("/api/briefing", {}), ("/api/items", {"q": ""}), ("/api/items/9000006", {}),
    ("/api/flips", {}), ("/api/flips", {"short": "1"}), ("/api/flips", {"strategy": "conservative"}),
    ("/api/cross-ah", {}), ("/api/cross-ah", {"capital": "5000000"}), ("/api/vendor-flips", {}),
    ("/api/crafting", {}), ("/api/crafting", {"budget": "500000"}), ("/api/crafting", {"catalog": "0"}),
    ("/api/crafting", {"budget": "500000", "rank": "capital"}),
    ("/api/leveling", {}), ("/api/shuffles", {}), ("/api/farming", {}), ("/api/deals", {}), ("/api/my-items", {}),
    ("/api/signals/shortage", {}), ("/api/signals/dips", {}), ("/api/signals/flow", {}),
    ("/api/scorecard", {}), ("/api/portfolio", {}), ("/api/swing", {}), ("/api/events/1/plan", {}),
]


@pytest.fixture(scope="module")
def sample(tmp_path_factory):
    p = build(str(tmp_path_factory.mktemp("memo") / "sample.db"))
    NOW[0] = now_ms()
    return p


@pytest.fixture
def memo(monkeypatch):
    monkeypatch.setattr(S, "MEMO_ENABLED", [True])
    monkeypatch.setattr(S, "MEMO_AUDIT", [True])
    S.bump_settings_epoch()
    yield
    S.bump_settings_epoch()


def _svc(path):
    return S.Services(SQLiteRepository(path), clock=lambda: NOW[0])


def _cold():
    from goldintel.market import analysis
    S.bump_settings_epoch()
    analysis.invalidate()


# ── GB-184 ────────────────────────────────────────────────────────────────────────────────────────
def test_the_same_call_spelled_three_ways_is_one_entry(sample, memo):
    svc = _svc(sample)
    a = svc.flips(HORDE)
    b = svc.flips(HORDE, "balanced")
    c = svc.flips(HORDE, "balanced", short_history=None)
    d = svc.flips(market_id=HORDE, strategy="balanced", limit_items=None)   # the default: every item (was 400)
    assert a is b is c is d
    assert [k[0] for k in S._MEMO] == ["flips"]


def test_the_crafting_page_call_with_dicts_and_sets_is_memoised(sample, memo):
    svc = _svc(sample)
    kw = dict(character_id=None, method="current", capital=None, user_costs={}, budget=None, sell_days=3,
              max_share=0.5, use_held=True, plan_profession=None, include_unverified=False, include_unlisted=False,
              catalog=True, exclude=set(), prefer=set(), max_crafts=None)
    first = svc.crafting(HORDE, **kw)
    assert svc.crafting(HORDE, **{**kw, "exclude": set(), "prefer": frozenset()}) is first
    assert svc.crafting(HORDE, **{k: v for k, v in kw.items() if k not in ("sell_days", "max_share")}) is first
    assert svc.crafting(HORDE, **{**kw, "exclude": {9000006}}) is not first      # a different set: its own entry
    assert svc.crafting(HORDE, **{**kw, "user_costs": {9000001: 5}}) is not first
    assert len([k for k in S._MEMO if k[0] == "crafting"]) == 3


def test_freeze_tells_values_apart_and_matches_equal_ones():
    f = S._freeze
    assert f({1: 2, 3: 4}) == f({3: 4, 1: 2}) and f({1, 2}) == f(frozenset({2, 1}))
    assert f({1: 2}) != f({1: 3}) and f([1, 2]) != f((1, 2)) and f({1}) != f([1]) and f({}) != f(None)
    hash(f({"a": [1, {2, 3}], "b": {"c": set()}}))


# ── GB-111 ────────────────────────────────────────────────────────────────────────────────────────
def test_auctionhouse_fyi_batches_keep_the_memo(sample, memo):
    svc = _svc(sample)
    first = svc.flips(HORDE)
    repo = svc.repo

    def batch(source, sha):
        repo.conn.execute("INSERT INTO ingest_batch (source, content_sha256, market_id, observed_at, ingested_at, "
                          "complete, scope, status) VALUES (?,?,?,?,?,1,'item-list','ok')",
                          (source, sha, HORDE, NOW[0] - 1000, NOW[0]))
        repo.commit()
    try:
        batch("ahfyi", "gb111-a")                                # a backfill's one-item batch
        assert svc.flips(HORDE) is first
        batch("addon", "gb111-b")                                # real new data: rebuilt
        assert svc.flips(HORDE) is not first
    finally:
        repo.conn.execute("DELETE FROM ingest_batch WHERE content_sha256 LIKE 'gb111-%'")
        repo.commit()


# ── GB-192 ────────────────────────────────────────────────────────────────────────────────────────
def test_the_neutral_faction_memo_follows_the_settings_epoch(sample, memo):
    svc = _svc(sample)
    svc.cross_ah(HORDE)
    assert S._CROSS_MEMO
    S.bump_settings_epoch()
    assert not S._CROSS_MEMO
    svc.cross_ah(HORDE)
    assert all(k[-1] == S.SETTINGS_EPOCH[0] for k in S._CROSS_MEMO)


# ── GB-047 ────────────────────────────────────────────────────────────────────────────────────────
def test_the_default_crafting_result_shares_rows_and_is_kept(sample, memo):
    svc = _svc(sample)
    res = svc.crafting(HORDE, catalog=True)
    assert any(k[0] == "crafting" for k in S._MEMO)
    ids = {id(r) for r in res["all"]}
    assert all(id(r) in ids for r in res["unprofitable"] + res["incomplete"])       # the same rows
    for name in ("best_immediate", "best_bulk", "best_low_capital", "best_high_capital"):
        for r in res[name]:
            twin = next(a for a in res["all"] if a["recipe_id"] == r["recipe_id"])
            assert r is not twin and r["reagents"] is twin["reagents"]          # own score, shared detail
            assert list(r) == list(twin)                                         # same keys, same order
    # the JSON is that of unshared rows (a deep copy that breaks every sharing serialises the same)
    plain = json.loads(json.dumps(res, default=str))
    assert json.dumps(res, sort_keys=False, default=str) == json.dumps(plain, sort_keys=False, default=str)
    from goldintel.memsize import approx_size
    assert approx_size(res) < 0.75 * len(json.dumps(res, default=str))


def test_rank_scores_per_list_are_unchanged_by_sharing(sample):
    """best_* rows keep the score of their list; "all" keeps each row's last score (as to_dict did)."""
    svc = _svc(sample)
    res = svc.crafting(HORDE)
    for name in ("best_immediate", "best_bulk", "best_low_capital", "best_high_capital"):
        assert res[name] == sorted(res[name], key=lambda r: -r["score"])
    scored_last = {}
    for name in ("best_immediate", "best_bulk", "best_low_capital", "best_high_capital"):
        for r in res[name]:
            scored_last[r["recipe_id"]] = r["score"]
    for r in res["all"]:
        assert r["score"] == scored_last.get(r["recipe_id"], r["score"])


# ── GI-107 ────────────────────────────────────────────────────────────────────────────────────────
def _pages(app):
    out = {}
    for path, q in PAGES:
        app._cache.clear()
        out[(path, tuple(sorted(q.items())))] = json.dumps(app.dispatch("GET", path, {"market": HORDE, **q}, b""),
                                                           sort_keys=True, default=str)
    return out


def test_no_caller_changes_a_shared_result_and_pages_match_without_memo(sample, monkeypatch):
    app = App(sample, clock=lambda: NOW[0])
    monkeypatch.setattr(S, "MEMO_ENABLED", [False])
    _cold()
    _pages(app)                                 # side effects settle first (alert state, recipe database load)
    from goldintel.sources import catalog_fetch
    catalog_fetch.wait(sample, 30)
    _cold()
    plain = _pages(app)
    monkeypatch.setattr(S, "MEMO_ENABLED", [True])
    monkeypatch.setattr(S, "MEMO_AUDIT", [True])
    _cold()
    try:
        first = _pages(app)                     # computes and keeps
        assert S._MEMO
        second = _pages(app)                    # every heavy result now comes from the memo
        assert S.memo_audit() == []
        assert first == plain and second == plain
        # the in-game data file asks for the same results (with the memo on, as in the warm process)
        from goldintel.companion import datafile
        svc = app.services()
        datafile.build(svc, NOW[0])
        datafile.build(svc, NOW[0])
        assert S.memo_audit() == []
    finally:
        S.bump_settings_epoch()


def test_memo_audit_catches_a_caller_that_changes_a_result(sample, memo):
    svc = _svc(sample)
    svc.flips(HORDE)["opportunities"].append({"mutated": True})
    assert [k[0] for k in S.memo_audit()] == ["flips"]


# ── GB-189 ────────────────────────────────────────────────────────────────────────────────────────
def test_approx_size_samples_the_whole_list_and_big_dicts():
    from goldintel.memsize import approx_size
    rows = [{"a": 1} for _ in range(70)] + [{"t": "x" * 100_000} for _ in range(10)]
    real = len(json.dumps(rows, separators=(",", ":")))
    assert 0.5 * real < approx_size(rows) < 2 * real                 # was 1,282 for 1,000,651 (only the head)
    d = {str(i): ({"t": "y" * 5_000} if i % 10 == 9 else {"v": i}) for i in range(2_000)}
    real = len(json.dumps(d, separators=(",", ":")))
    assert 0.5 * real < approx_size(d) < 2 * real
    same = [{"a": 1}] * 70 + [{"t": "x" * 100_000}] * 10          # the repro's shape: one object repeated
    real = len(json.dumps(same, separators=(",", ":")))
    assert 0.5 * real < approx_size(same) < 2 * real
    shared = {"r": 1, "x": "z" * 1_000}
    one = approx_size([shared])
    assert approx_size([shared, [shared], {"k": shared}]) < one + 50        # kept once in memory
    copies = [copy.deepcopy(shared) for _ in range(3)]
    assert approx_size(copies) > 2.5 * one
