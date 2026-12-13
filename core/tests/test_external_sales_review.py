"""0.26.0 independent review of the third-party sales layer (docs/EXTERNAL_SALES.md, findings H1-H7, M1-M6).

All demand rows, sale mails and TSM / Umbral figures here are SYNTHETIC (item ids 98xxxxx; the sample database of
tools/make_sample_db.py). No network: a fake transport. Helpers from test_external_sales.py."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

import test_external_sales as T
from goldintel.market import demand as dm
from goldintel.sources import external_read as xr
from goldintel.sources import external_sales as xs
from goldintel.sources import external_sales_view as xv
from goldintel.sources.http import HttpClient

M, NOW, TODAY, H, DAY = T.M, T.NOW, T.TODAY, T.H, T.DAY
SPACED, NOSALE = "9820011", "9820012"
UMBRAL = "us:house:113"
ROOT = Path(__file__).resolve().parents[2]


def _codes(d):
    return {c["code"] for c in (d or {}).get("caveats") or []}


def _repo(monkeypatch, house: dict):
    repo = T._repo(monkeypatch)
    T._fixture(repo)
    for d in range(6, -1, -1):                       # a week of snapshots 8 h apart, ~49 a day: "poor" by spacing only
        T._demand_day(repo, SPACED, TODAY - d, 49, hours=24, gap_h=8)
    T._demand_day(repo, NOSALE, TODAY - 1, 0, hours=21, gap_h=1)      # 21 h hourly, no sale seen
    repo.commit()
    T._put(repo, "umbral", "house", UMBRAL, {k: (v, 0.3, 100, 100, None) for k, v in house.items()})
    return repo


def _mails(repo, item: str, units_per_mail: int, n: int, market=M, start=NOW - 7 * DAY, end=NOW):
    if not repo.one("SELECT 1 FROM character WHERE character_id=1"):
        repo.conn.execute("INSERT INTO character (character_id, name, region) VALUES (1, 'Testchar', 'us')")
    step = (end - start) // max(1, n)
    for i in range(n):
        repo.conn.execute("INSERT INTO auction_mail (character_id, kind, occurred_at, market_id, item_id, quantity, gross, "
                          "fingerprint) VALUES (1, 'sale', ?, ?, ?, ?, 100, ?)",
                          (start + i * step, market, int(item), units_per_mail, f"{item}-{market}-{start}-{i}"))
    repo.commit()


# ── H1: a TSM figure of (about) 0 is "TSM users recorded no sales": evidence only ──────────────────────────────────
def test_tsm_zero_never_becomes_a_rate_an_estimate_or_a_prior(monkeypatch):
    repo = _repo(monkeypatch, {T.POOR: 0.0, T.NONE: 0.0, T.GOOD: 0.04, SPACED: 0.0})
    own = {k: T._numbers(dm.estimate(repo, M, k, NOW, external=False)) for k in (T.POOR, T.GOOD, SPACED)}
    T._on(repo)
    for k in (T.POOR, T.GOOD, SPACED):
        d = dm.estimate(repo, M, k, NOW)
        assert T._numbers(d) == own[k], k                         # not substituted, not a prior that drags it to 0
        assert "external_none_recorded" in _codes(d) and "external_use" not in d
        assert d["external_zero"]["threshold"] == dm.EXTERNAL_ZERO and dm.external_kind(d) is None
        assert "TSM users recorded no sales" in dm.explain(d)
    # no own estimate + "no recorded sales": the item stays unknown (it used to become 0.0 a day, range 0-0)
    assert dm.estimate(repo, M, T.NONE, NOW) is None
    assert T.NONE not in dm.estimate_market(repo, M, NOW, keys={T.NONE})
    # the threshold itself: 0.05 a day is a figure, used as one
    T._put(repo, "umbral", "house", UMBRAL, {T.NONE: (0.05, 0.3, 100, 100, None)})
    n = dm.estimate(repo, M, T.NONE, NOW)
    assert n["method"] == "external_house" and n["units_per_day"] == 0.1 and "external_zero" not in n


# ── H3: substitution needs a missing, prior-only or wide own range; 5x apart is flagged, never overridden ─────────
def test_a_measured_range_is_never_replaced_by_the_label_alone(monkeypatch):
    repo = _repo(monkeypatch, {SPACED: 40.0})
    own = dm.estimate(repo, M, SPACED, NOW, external=False)
    assert own["label"] == "poor" and own["range_ratio"] <= dm.EXTERNAL_SUBSTITUTE_RATIO
    T._on(repo)
    d = dm.estimate(repo, M, SPACED, NOW)
    assert d["method"] == "lifecycle_v2" and d["external_use"]["mode"] == "prior" and dm.external_kind(d) == "prior"
    assert 40.0 < d["units_per_day"] < own["units_per_day"] and d["label"] == "poor"
    assert d["range_ratio"] == own["range_ratio"]                # the own sampling ratio (M1: never narrowed)


def test_a_figure_5x_away_from_the_own_range_is_flagged_not_used(monkeypatch):
    repo = _repo(monkeypatch, {SPACED: 2.0, T.POOR: 500.0})
    own = {k: T._numbers(dm.estimate(repo, M, k, NOW, external=False)) for k in (SPACED, T.POOR)}
    T._on(repo)
    for k in (SPACED, T.POOR):            # a narrow range (8 h spacing) and a wide one (2 h of snapshots): both flagged
        d = dm.estimate(repo, M, k, NOW)
        assert T._numbers(d) == own[k] and "external_use" not in d
        assert d["external_house_check"]["flag"] is True and "external_disagrees" in _codes(d)
        assert dm.external_kind(d) == "flag_house" and dm.external_credits(["flag_house"]) == T.xs.credits_for(["umbral"])
    s = dm.estimate(repo, M, SPACED, NOW)
    assert s["external_house_check"]["side"] == "below" and s["external_house_check"]["ratio"] >= dm.EXTERNAL_DISAGREE
    assert "far below" in dm.explain(s)


def test_a_wide_own_range_is_still_substituted(monkeypatch):
    repo = _repo(monkeypatch, {T.POOR: 3.0})
    own = dm.estimate(repo, M, T.POOR, NOW, external=False)
    assert own["range_ratio"] > dm.EXTERNAL_SUBSTITUTE_RATIO
    T._on(repo)
    d = dm.estimate(repo, M, T.POOR, NOW)
    assert (d["method"], d["units_per_day"], d["lo80"], d["hi80"]) == ("external_house", 3.0, 1.5, 6.0)
    assert "wide range" in dm.explain(d)


# ── M1: "no sale seen" never becomes demand while still saying prior-only ──────────────────────────────────────
def test_prior_only_is_substituted_and_explained_or_flagged(monkeypatch):
    repo = _repo(monkeypatch, {NOSALE: 12.0})
    own = dm.estimate(repo, M, NOSALE, NOW, external=False)
    assert own["prior_only"] is True
    T._on(repo)
    far = dm.estimate(repo, M, NOSALE, NOW)          # 12 a day against "no sale in 21 hourly snapshots": flagged
    assert T._numbers(far) == T._numbers(own) and far["prior_only"] is True and "external_use" not in far
    assert dm.external_kind(far) == "flag_house" and "external_disagrees" in _codes(far)
    # a figure the own upper guide does not rule out: TSM's figure is the rate, prior_only cleared, and said so
    hi = own["hi80"]
    T._put(repo, "umbral", "house", UMBRAL, {NOSALE: (round(hi * 2, 2), 0.3, 100, 100, None)})
    d = dm.estimate(repo, M, NOSALE, NOW)
    assert d["method"] == "external_house" and d["prior_only"] is False and d["before_external"]["prior_only"] is True
    assert "prior_only" not in _codes(d) and "no sale" in d["trust_why"][0] and "no sale seen" in dm.explain(d)


def test_the_prior_never_removes_wide_range(monkeypatch):
    repo = _repo(monkeypatch, {T.GOOD: 6.0, SPACED: 40.0})
    for k in (T.GOOD, SPACED):
        own = dm.estimate(repo, M, k, NOW, external=False)
        T._on(repo)
        d = dm.estimate(repo, M, k, NOW)
        T._on(repo, umbral=False)
        assert d["external_use"]["mode"] == "prior"
        assert d["range_ratio"] == own["range_ratio"] and ("wide_range" in _codes(d)) == ("wide_range" in _codes(own))


# ── H2: your own sale mails floor every estimate the external layer changed ─────────────────────────────────────
def test_own_sale_mails_floor_an_external_estimate(monkeypatch):
    repo = _repo(monkeypatch, {T.POOR: 3.0, T.NONE: 2.0, T.GOOD: 6.0})
    _mails(repo, T.POOR, 1, 70)                                  # 70 sold in the last 7 days at this house
    _mails(repo, T.POOR, 1, 500, market="forever.us.pvp.alliance")   # another house: not counted
    _mails(repo, T.NONE, 2, 21, start=NOW - 13 * DAY)                # 42 units in the window
    _mails(repo, T.NONE, 50, 5, start=NOW - 40 * DAY, end=NOW - 30 * DAY)   # before the window: not counted
    own = dm.estimate(repo, M, T.POOR, NOW, external=False)
    T._on(repo)
    d = dm.estimate(repo, M, T.POOR, NOW)
    per_day = round(70 / 14, 1)                                  # the window's total / its 14 days (as the shared floor)
    assert d["method"] == "external_house" and d["own_floor"] == {"per_day": per_day, "units": 70, "days": 14,
                                                                  "raised": True}
    assert d["units_per_day"] == per_day and d["lo80"] == per_day and d["sizing_per_day"] == per_day
    assert d["hi80"] >= per_day and "own_floor" in _codes(d) and dm.explain(d).startswith("at least 5 a day: your own sales")
    n = dm.estimate(repo, M, T.NONE, NOW)
    assert n["units_per_day"] == 3.0 and n["own_floor"]["units"] == 42 and n["sizing_per_day"] == 3.0
    # with the sources off nothing reads the mails (no number changes)
    T._on(repo, umbral=False)
    assert T._numbers(dm.estimate(repo, M, T.POOR, NOW)) == T._numbers(own)
    # an estimate the layer did not change is not floored here (the shared floor and the rest run as before)
    T._on(repo)
    g = dm.estimate(repo, M, T.GOOD, NOW)
    assert g["external_use"]["mode"] == "prior" and "own_floor" not in g


# ── M6: a substituted estimate is TSM's own figure: no region check against TSM ─────────────────────────────────
def test_no_region_check_on_a_substituted_estimate(monkeypatch):
    repo = _repo(monkeypatch, {T.POOR: 3.0})
    T._put(repo, "tsm", "region", "us", {T.POOR: (40.0, 0.3, 1, 1, 1)})
    T._on(repo, tsm=True)
    d = dm.estimate(repo, M, T.POOR, NOW)
    assert d["method"] == "external_house" and "external_check" not in d and "external_disagrees" not in _codes(d)


# ── M5: the bias check counts the zeros and keeps them in a smoothed ratio ──────────────────────────────────────
def test_check_reports_zero_cases_and_a_smoothed_ratio(monkeypatch):
    repo = T._repo(monkeypatch)
    rows = {}
    for i in range(36):
        k = str(9830000 + i)
        for d in range(6, -1, -1):
            T._demand_day(repo, k, TODAY - d, 10)
        rows[k] = (0.0 if i < 6 else 10.0, 0.3, 100, 100, None)   # 6 items Gold Intel sees selling, TSM recorded none
    T._demand_day(repo, "9830099", TODAY - 1, 0, hours=24, gap_h=1)
    rows["9830099"] = (0.0, 0.3, 100, 100, None)                  # both 0
    repo.commit()
    T._put(repo, "umbral", "house", UMBRAL, rows)
    T._on(repo)
    c = xv.check(repo, M, NOW)
    assert c["zeros"] == {"gi_pos_tsm_zero": 6, "both_zero": 1, "gi_zero_tsm_pos": 0}
    assert c["stats"]["all"]["n"] == 30 and c["stats_smoothed"]["all"]["n"] == 37
    assert c["stats_smoothed"]["all"]["share_over_2x"] > 0 and c["ratio_basis"]["verdict_on"] == "stats_smoothed"


# ── M4: one attempt per request; a 429 blocks, the worker's cadence retries ─────────────────────────────────────
def test_the_worker_client_never_retries_within_a_run(monkeypatch):
    repo = T._repo(monkeypatch)
    T._on(repo)
    net = T.FakeNet()
    net.status["/items?"] = (500, {})
    made = []

    def client(*a, **k):
        made.append(k)
        return HttpClient(net, **{**k, "sleep": lambda s: None})
    monkeypatch.setattr(xs, "HttpClient", client)
    xs.run_once(repo, None, NOW)
    assert made and made[0]["retries"] == 0
    assert len([u for u, _ in net.calls if "/items?" in u]) == 1
    net.calls.clear()
    net.status = {"/houses": (429, {"retry-after": "5"})}
    r = xs.run_once(repo, None, NOW + 2 * H)
    assert r["umbral"]["state"] == "rate_limited" and len(net.calls) == 1
    assert xs._state(repo)["umbral"]["blocked_until"] >= NOW + 2 * H + 60_000


# ── H7 / M3: an import refreshes the memo and the page cache through the registry (no services import) ─────────
def test_an_import_runs_the_registered_hooks(tmp_path, monkeypatch):
    from goldintel import services, workers
    from goldintel.db.repository import SQLiteRepository
    hits = []
    monkeypatch.setattr(workers, "CACHE_CHANGED", [lambda: hits.append("page")])
    assert services.bump_settings_epoch in workers.MEMO_CHANGED
    before = services.SETTINGS_EPOCH[0]
    repo = SQLiteRepository(str(tmp_path / "x.db"))
    xs.store(repo, "tsm", "region", "us", {"2589": (2.0, 0.4, 100, 120, 110)}, 1_765_000_000_000, 1_765_000_000_000)
    assert services.SETTINGS_EPOCH[0] == before + 1 and hits == ["page"]
    src = (ROOT / "core/goldintel/sources/external_sales.py").read_text(encoding="utf-8")
    assert "from ..services" not in src
    repo.close()


# ── H5: the credits table for payloads that cannot carry credits (the bare-list /api/items) ─────────────────────
def test_status_carries_the_credits_table(monkeypatch):
    repo = T._repo(monkeypatch)
    st = xs.status(repo, NOW)
    assert st["credits"] == {"umbral": xs.CREDITS["umbral"], "tsm": xs.CREDITS["tsm"]}   # keyed, what the web reads
    assert st["credits_enabled"] == []                    # sources off
    t = st["credits_table"]
    assert t["sources"] == {"umbral": xs.CREDITS["umbral"], "tsm": xs.CREDITS["tsm"], "foreverah": xs.CREDITS["foreverah"]}
    both = [xs.CREDITS["umbral"], xs.CREDITS["tsm"]]
    assert t["by_kind"] == {"house": both, "prior": both, "flag_house": both, "flag": [xs.CREDITS["tsm"]]}
    assert set(t["by_kind"]) == set(xr.KIND_SOURCE)


def test_every_house_row_of_the_item_page_carries_its_marker(monkeypatch):
    from goldintel.services import Services
    repo = _repo(monkeypatch, {T.POOR: 3.0})
    repo.conn.execute("INSERT INTO price_daily (market_id, item_key, day, min_unit, median_unit, market_value, "
                      "units_listed, listings, snapshots, outliers_removed, sources, confidence, computed_at) "
                      "VALUES (?,?,?,100,110,110,5,2,24,0,'blizzard_api',0.9,?)", (M, T.POOR, TODAY - 1, NOW))
    repo.conn.execute("UPDATE market SET provisional=0")
    repo.commit()
    T._on(repo)
    rows = Services(repo, clock=lambda: NOW).item_houses(M, T.POOR)
    here = next(r for r in rows if r["market_id"] == M)
    assert here["demand_external"] == "house" and here["demand_method"] == "external_house"
    svc = Services(repo, clock=lambda: NOW)
    assert svc.item_detail(M, T.POOR)["credits"] == [xs.CREDITS["umbral"], xs.CREDITS["tsm"]]
    T._on(repo, umbral=False)
    assert "credits" not in Services(repo, clock=lambda: NOW).item_detail(M, T.POOR)


# ── H6: advisor answers carry the credits at the payload's top level ────────────────────────────────────────────
def test_answer_credits_from_tool_results():
    from goldintel.advisor.router import answer_credits
    from goldintel.advisor.tools import credit_external
    assert answer_credits([{"rows": [{"demand_external": None}]}, ["x"], None]) == []
    both = [xs.CREDITS["umbral"], xs.CREDITS["tsm"]]
    assert answer_credits([credit_external({"rows": [{"demand": {"demand_external": "house"}}]})]) == both
    assert answer_credits([{"items": [{"demand_external": "flag"}]}]) == [xs.CREDITS["tsm"]]
    # an unrelated `credits` key without the external note is not a provider credit
    assert answer_credits([{"credits": [{"text": "x", "url": "https://example.invalid"}]}]) == []


def test_advisor_answer_carries_credits(monkeypatch, tmp_path):
    from goldintel.advisor import advisor as adv
    from goldintel.db.repository import SQLiteRepository
    from goldintel.services import Services
    repo = SQLiteRepository(str(tmp_path / "a.db"))
    svc = Services(repo, clock=lambda: NOW)
    a = adv.Advisor(svc, provider=None)
    tool_out = {"rows": [{"name": "x", "demand": {"demand_external": "house", "explain": "about 3 a day from TSM"}}]}
    monkeypatch.setattr(adv, "plan", lambda *x, **k: type("P", (), {"calls": [("t", {})], "ws_rows": None})())
    monkeypatch.setattr(adv, "compose", lambda *x, **k: ("answer from the data", []))
    monkeypatch.setattr(adv, "build_tools", lambda *x, **k: {})
    monkeypatch.setattr(adv.Advisor, "_call", lambda self, tools, n, args, results, calls: (
        results.append(adv.credit_external(dict(tool_out))), calls.append({"name": n, "input": args}))[0])
    monkeypatch.setattr("goldintel.advisor.workset.build", lambda *x, **k: None)
    out = a.ask("what sells?")
    assert out["credits"] == [xs.CREDITS["umbral"], xs.CREDITS["tsm"]]
    monkeypatch.setattr(adv.Advisor, "_call", lambda self, tools, n, args, results, calls: (
        results.append({"rows": []}), calls.append({"name": n, "input": args}))[0])
    hist = a.history(out["conversation_id"])
    assert [m.get("credits") for m in hist if m["role"] == "assistant"] == [[xs.CREDITS["umbral"], xs.CREDITS["tsm"]]]
    assert "credits" not in a.ask("and now?")
    repo.close()


# ── H4: the in-game data file is built with every third-party figure off ────────────────────────────────────────
@pytest.fixture()
def sample_svc(tmp_path):
    sys.path.insert(0, str(ROOT / "tools"))
    from make_sample_db import build as sample_db
    from goldintel.db.repository import SQLiteRepository, now_ms
    from goldintel.services import Services
    repo = SQLiteRepository(sample_db(str(tmp_path / "s.db")))
    now = now_ms()
    yield repo, now, (lambda: Services(repo, clock=lambda: now))
    repo.close()


def _store_figures(repo, now):
    """SYNTHETIC per-house and region figures for every item of the sample's two houses: 0, half, 3x and 40x the own
    rate (and 2 a day where there is none), so substitution, the prior, flags and zeros all happen."""
    houses = {"forever.us.pvp.horde": 113, "forever.us.pvp.neutral": 116}
    region = {}
    for m, hid in houses.items():
        repo.add_market_alias("blizzard", f"us:house:{hid}", m, verified=True)
        keys = sorted({r["item_key"] for r in repo.query("SELECT DISTINCT item_key FROM price_daily WHERE market_id=?",
                                                         (m,)) if str(r["item_key"]).isdigit()})
        own = dm.estimate_market(repo, m, now, keys=set(keys), external=False)
        rows = {}
        for i, k in enumerate(keys):
            r = (own.get(k) or {}).get("units_per_day")
            v = 2.0 if r is None else [0.0, 0.5 * r, 3.0 * r, 40.0 * r][i % 4]
            rows[k] = (round(v, 3), 0.4, 100, 100, None)
            region[k] = (round((r or 1.0) * 30, 3), 0.5, 100, 100, 100)
        repo.commit()
        xs.store(repo, "umbral", "house", f"us:house:{hid}", rows, now - H, now)
    xs.store(repo, "tsm", "region", "us", region, now - H, now)


def test_the_data_file_is_the_same_with_external_figures_on(sample_svc):
    from goldintel.companion import datafile
    from goldintel.market import analysis
    from goldintel.sources import catalog_fetch
    repo, now, svc = sample_svc
    datafile.build(svc(), now)
    catalog_fetch.wait(repo.path, 30)
    off = datafile.render(datafile.build(svc(), now))
    analysis.invalidate()             # the analyses kept a minute: nothing of the build above is reused below
    _store_figures(repo, now)
    m = "forever.us.pvp.horde"
    plain = dm.estimate_market(repo, m, now)          # sources still off
    T._on(repo, tsm=True)
    on = dm.estimate_market(repo, m, now)
    assert any(dm.external_kind(d) for d in on.values()) and plain != on       # the figures do change estimates
    assert datafile.render(datafile.build(svc(), now)) == off
    assert not xr.suppressed()


def test_the_data_file_never_reuses_results_memoised_with_figures_on(sample_svc, monkeypatch):
    from goldintel import services
    from goldintel.companion import datafile
    from goldintel.market import analysis
    from goldintel.services import opportunities as opp
    from goldintel.sources import catalog_fetch
    repo, now, svc = sample_svc
    datafile.build(svc(), now)
    catalog_fetch.wait(repo.path, 30)
    off = datafile.render(datafile.build(svc(), now))
    analysis.invalidate()             # the analyses kept a minute: nothing of the build above is reused below
    _store_figures(repo, now)
    T._on(repo, tsm=True)
    services.MEMO_ENABLED[0] = True
    services.bump_settings_epoch()
    try:
        s = svc()
        for m in ("forever.us.pvp.horde", "forever.us.pvp.neutral"):    # the dashboard's lists, figures on, memoised
            s.cross_ah(m)
            s.crafting(m, catalog=True)
            s.vendor_flips_both(m)
            opp.board_for(s, m, now)
        assert datafile.render(datafile.build(svc(), now)) == off
        # and the dashboard does not get the file's own-only results back
        b = opp.board_for(svc(), "forever.us.pvp.horde", now)
        assert b.get("from_store") is True
    finally:
        services.MEMO_ENABLED[0] = False
        services.bump_settings_epoch()


def test_own_only_is_per_thread_and_nests(monkeypatch):
    import threading
    repo = _repo(monkeypatch, {T.POOR: 3.0})
    T._on(repo)
    seen = []
    with xr.own_only():
        with xr.own_only():
            assert xr.config(repo)["any"] is False
        assert xr.suppressed() and dm.estimate(repo, M, T.POOR, NOW)["method"] == "lifecycle_v2"
        t = threading.Thread(target=lambda: seen.append(xr.suppressed()))
        t.start()
        t.join()
    assert seen == [False] and not xr.suppressed()
    assert dm.estimate(repo, M, T.POOR, NOW)["method"] == "external_house"
    assert json.dumps(xr.credits_table())
