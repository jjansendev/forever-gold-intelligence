"""Sales-rate fusion (market/fusion.py, docs/SALES_FUSION.md): a SHADOW model. Deterministic synthetic fixtures only."""
from __future__ import annotations

import math
import sqlite3
import sys
from pathlib import Path

import pytest

from goldintel.market import fusion as fu
from goldintel.market.demand import DECAY, _best_per_day

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))

import fusion_backtest as bt  # noqa: E402

D0 = 20000


def _row(day: int, est: float, hours: float = 24, lo: int = 0, s: int = 1, source: str = "repo") -> dict:
    units = int(est)
    return {"day": day, "source": source, "sales_est": float(est), "sales_lo": lo, "sales_hi": units + 1,
            "partial": lo, "early": max(0, units - lo), "cancels": 0, "ambiguous": 0,
            "events": max(1, units // s) if units else 0, "span_ms": int(hours * 3_600_000),
            "pairs": max(1, int(hours)), "rough_pairs": 0, "max_gap_ms": 3_600_000, "sold_value": 0}


def _item(key: str = "1", n: int = 14, per_day: float | None = 50.0, **day_kw) -> fu.ItemInput:
    it = fu.ItemInput(key)
    for d in range(n):
        o = fu.DayObs(inf=_row(D0 + d, per_day) if per_day is not None else None)
        for k, v in day_kw.items():
            setattr(o, k, v)
        it.days[D0 + d] = o
    return it


def _fuse(it: fu.ItemInput, hb: fu.HouseBiases | None = None, n: int = 14) -> dict:
    return fu.fuse_item(it, hb or fu.prior_biases(), D0, D0 + n - 1)


# ── required behaviours ─────────────────────────────────────────────────────────────────────────────────────
def test_own_sales_are_never_undercut():
    # the inference reads ~2 a day, you sold 10 every day: the fused rate and its low end are at least your sales
    it = _item(per_day=2.0, own=10)
    f = _fuse(it)
    floor = 10 * 14 / 13                       # the window total / days, as demand._own_sales counts it
    assert f["units_per_day"] >= floor - 1e-9 and f["lo80"] >= floor - 1e-9
    c = {x["code"]: x for x in f["constraints"]}
    assert c["own_floor"]["per_day"] == pytest.approx(round(floor, 2))
    assert c["own_floor"]["binding_days"] > 0
    # also with an independent share telling the market is ~4x your sales
    it.share = fu.Share(0.25, 0.2, True, "test")
    for o in it.days.values():
        o.own_exposure = 1.0
    f2 = _fuse(it)
    assert f2["lo80"] >= floor - 1e-9 and f2["units_per_day"] >= 30


def test_tsm_zero_never_collapses_the_estimate():
    base = _fuse(_item(per_day=50.0))
    f = _fuse(_item(per_day=50.0, tsm=0.0))
    assert all(math.isfinite(f[k]) and f[k] > 0 for k in ("units_per_day", "lo80", "hi80"))
    assert f["units_per_day"] >= 0.6 * base["units_per_day"]
    assert any(c["code"] == "tsm_zero" for c in f["constraints"])
    # TSM zeros alone: no log(0), no collapse; the estimate stays wide
    only = _fuse(_item(per_day=None, tsm=0.0))
    assert math.isfinite(only["log_mean"]) and only["units_per_day"] > 0
    assert only["hi80"] / only["lo80"] > 10 and only["label"] == "poor"


def test_strong_inference_is_not_overridden_by_a_weak_tsm_figure():
    # no anchors: the conflict (200 vs 1 a day) goes mostly into TSM's unknown coverage, not into the rate
    base = _fuse(_item(per_day=200.0))
    f = _fuse(_item(per_day=200.0, tsm=1.0))
    assert f["units_per_day"] / base["units_per_day"] >= 0.5
    d_inf, d_tsm = abs(math.log(f["units_per_day"] / 200)), abs(math.log(f["units_per_day"] / 1.0))
    assert d_inf < 0.15 * d_tsm
    assert f["weights"]["inference"] > f["weights"].get("tsm_house", 0)
    one = _item(per_day=200.0)
    one.days[D0 + 13].tsm = 1.0                  # a single figure moves it less
    assert _fuse(one)["units_per_day"] >= f["units_per_day"]


def test_learned_bias_converges_toward_the_truth_with_anchors():
    house = (("H", 2.0, 0.25),)
    sds, errs = [], []
    for n in (20, 120):
        sim = bt.simulate(n_items=n, n_days=28, seed=5, houses=house, anchored=0.5, tsm=0.8, shared=0.0, steps=0.0)
        hb = fu.learn_house_biases([i["inp"] for i in sim[0]["items"]], D0, D0 + 27)
        d = fu.describe_biases(hb)
        assert d["inf"]["learned"] and d["tsm"]["learned"]
        sds.append(d["inf"]["log_sd"])
        errs.append(abs(math.log(d["inf"]["factor"] / 2.0)))
        tsm_err = abs(math.log(d["tsm"]["factor"] / 0.25))
        assert tsm_err < 3 * d["tsm"]["log_sd"] + 0.1
    assert sds[1] < sds[0] < fu.BIAS_PRIOR_SD["inf"]
    assert errs[1] < 0.2 and errs[1] < 3 * sds[1] + 0.05
    assert "over-counts about" in fu.describe_biases(hb)["inf"]["text"]


def test_coverage_is_roughly_calibrated():
    sim = bt.simulate(n_items=25, n_days=56, seed=11, anchored=0.3, tsm=0.7, shared=0.2)
    r = bt.evaluate(sim, bias_to_t=27, eval_from_t=28, holdout_weeks=3)
    assert 0.7 <= r["coverage80"]["fused"] <= 0.95
    assert r["mae_log"]["fused"] < r["mae_log"]["current"]          # the current model ignores the over-count
    assert set(r["switch_rule"]) >= {"verdict", "reasons", "coverage_fused", "gain_ci95"}


def test_region_figures_never_set_a_house_rate():
    a = _fuse(_item(per_day=20.0))
    it = _item(per_day=20.0)
    it.region = 5000.0
    b = _fuse(it)
    assert (a["units_per_day"], a["lo80"], a["hi80"]) == (b["units_per_day"], b["lo80"], b["hi80"])
    assert b["excluded"][0]["source"] == "tsm_region" and "never a house rate" in b["excluded"][0]["reason"]
    # a region figure alone gives no house estimate: exactly the empty prior
    r = fu.ItemInput("r", region=5000.0)
    e = fu.ItemInput("e")
    fr, fe = _fuse(r), _fuse(e)
    assert fr["sensors"] == [] and (fr["units_per_day"], fr["hi80"]) == (fe["units_per_day"], fe["hi80"])


# ── more behaviour ──────────────────────────────────────────────────────────────────────────────────────────
def test_no_anchors_biases_not_learned_and_intervals_stay_wide():
    sim = bt.simulate(n_items=30, n_days=28, seed=3, anchored=0.0, tsm=0.0, shared=0.0)
    items = [i["inp"] for i in sim[0]["items"]]
    hb = fu.learn_house_biases(items, D0, D0 + 27)
    d = fu.describe_biases(hb)
    assert not d["inf"]["learned"] and d["inf"]["text"].startswith("not learned: no own sales")
    assert d["inf"]["log_sd"] == pytest.approx(fu.BIAS_PRIOR_SD["inf"])
    f = fu.fuse_item(items[0], hb, D0, D0 + 27)
    assert any("biases not learned" in n for n in f["notes"])
    busy = _fuse(_item(per_day=500.0), hb)
    assert busy["label"] != "good" and busy["label_ranking"] == "good"   # level unknown, ranking fine


def test_thin_items_stay_wide_busy_items_converge():
    thin = _fuse(_item(per_day=0.0))
    busy = _fuse(_item(per_day=300.0))
    assert thin["hi80"] / thin["lo80"] > 5 and thin["label_ranking"] != "good"
    assert busy["label_ranking"] == "good"
    assert busy["units_per_day"] == pytest.approx(300, rel=0.15)


def test_calibration_share_is_not_used_as_a_measurement():
    a = _item(per_day=10.0, own=3, own_exposure=1.0)
    b = _item(per_day=10.0, own=3, own_exposure=1.0)
    b.share = fu.Share(0.3, 0.1, False, "calibration.demand_share")
    fa, fb = _fuse(a), _fuse(b)
    assert fa["units_per_day"] == fb["units_per_day"] and "own_share" not in fb["sensors"]
    assert "count the inference twice" in fb["excluded"][0]["reason"]


def test_first_count_far_from_the_prior_is_finite():
    # a huge stack item: 34 buys of ~2,900 units in 11 h (a real row shape that diverged with Gauss-Newton steps)
    it = fu.ItemInput("big")
    it.days[D0] = fu.DayObs(inf={**_row(D0, 98_837.69, hours=11), "partial": 0, "early": 102_718, "events": 15})
    f = _fuse(it, n=1)
    assert math.isfinite(f["log_mean"]) and 1e4 < f["units_per_day"] < 1e7


def test_process_noise_maps_the_current_half_life():
    # steady-state gain of a local level with q = Q_RATIO * R is 1 - DECAY (the current model's daily discount)
    p, r = 1.0, 1.0
    for _ in range(500):
        pp = p + fu.Q_RATIO * r
        k = pp / (pp + r)
        p = (1 - k) * pp
    assert k == pytest.approx(1 - DECAY, abs=1e-6)


def test_best_per_day_matches_demand():
    rows = [_row(D0, 5, hours=10, source="own"), _row(D0, 7, hours=12), _row(D0 + 1, 3, source="own"),
            _row(D0 + 1, 4)]
    assert [(r["day"], r["source"], r["sales_est"]) for r in fu.best_per_day(rows)] == \
        [(r["day"], r["source"], r["sales_est"]) for r in _best_per_day(rows)]


def test_switch_rule():
    better = [{"block": b, "err_current": 0.5, "err_fused": 0.3 + 0.01 * (i % 3), "covered_fused": i % 5 != 0}
              for b in range(6) for i in range(10)]
    ok = fu.switch_rule(better)
    assert ok["verdict"] == "switch_allowed" and ok["gain_ci95"][0] > 0 and 0.7 <= ok["coverage_fused"] <= 0.9
    tie = [{**r, "err_fused": r["err_current"] + (0.05 if r["block"] % 2 else -0.05)} for r in better]
    assert fu.switch_rule(tie)["verdict"] == "stay_shadow"
    wide = [{**r, "covered_fused": True} for r in better]
    assert "coverage" in " ".join(fu.switch_rule(wide)["reasons"])
    assert fu.switch_rule(better[:20])["verdict"] == "stay_shadow"      # 2 blocks
    assert fu.switch_rule([])["verdict"] == "stay_shadow"


def test_shadow_run_reads_a_database_and_reports_sensors():
    conn = sqlite3.connect(":memory:")
    from goldintel.market.lifecycle import FIELDS
    conn.execute(f"CREATE TABLE demand2_daily (market_id TEXT, item_key TEXT, day INTEGER, source TEXT, "
                 f"{', '.join(FIELDS)})")
    conn.execute("CREATE TABLE auction_mail (kind TEXT, market_id TEXT, occurred_at INTEGER, item_id INTEGER, "
                 "quantity INTEGER)")
    conn.execute("CREATE TABLE community_sales (market_id TEXT, item_key TEXT, day INTEGER, units INTEGER)")
    for d in range(14):
        r = _row(D0 + d, 6.0, lo=1)
        conn.execute("INSERT INTO demand2_daily VALUES (?,?,?,?," + ",".join("?" * len(FIELDS)) + ")",
                     ("m", "7", D0 + d, "repo", *[r[f] for f in FIELDS]))
        conn.execute("INSERT INTO auction_mail VALUES ('sale','m',?,7,4)", ((D0 + d) * 86_400_000 + 1000,))
    conn.execute("INSERT INTO community_sales VALUES ('m','7',?,2)", (D0 + 13,))
    rep = fu.shadow_run(conn, "m", D0 + 13, 13)
    s = rep["summary"]
    assert s["inputs"]["tables"]["external_sales"] is False and s["inputs"]["rows"]["own_sales"] == 14
    assert set(s["sensors_present"]) == {"inference", "own_floor", "shared_floor"} and s["honesty"] is None
    it = rep["items"][0]
    assert it["current"]["units_per_day"] > 0 and it["fused"]["units_per_day"] >= 4 * 14 / 13 - 1e-9


def test_fusion_changes_no_live_number():
    """Shadow: only the shadow wiring (services/fusion_shadow.py: the Scorecard route and the opt-in `fused` key)
    imports the fusion module; no calculation does. tests/test_fusion_shadow.py checks every live number is the
    same with it on."""
    pkg = ROOT / "core" / "goldintel"
    import re
    pat = re.compile(r"(from\s+[.\w]*\s+import\s+[^\n]*\bfusion\b|from\s+[.\w]*\bfusion\b|import\s+[.\w]*\bfusion\b)")
    users = [p.relative_to(pkg).as_posix() for p in pkg.rglob("*.py")
             if p.name != "fusion.py" and pat.search(p.read_text(encoding="utf-8"))]
    assert users == ["services/fusion_shadow.py"]
