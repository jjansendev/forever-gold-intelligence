"""The opportunity score (goldintel/opportunity/score.py): CE / T x q in gold units. SYNTHETIC rows."""
from __future__ import annotations

import pytest

import opportunity_fixture as fx
from goldintel.opportunity import score
from goldintel.services import opportunities as opp


def _row(profit=8000, cost=20000, days=2.0, conf=0.7, p10=2000, rid="a"):
    r = opp._row("flip", rid, rid, cost=cost, profit=profit, days=days, conf=conf, plan="p", buy_at=fx.H, sell_at=fx.H,
                 qty=10, cart=None)
    r["p10"] = p10
    return r


def test_the_formula_term_by_term():
    p = score.score_row(_row(), objective="gold_per_day", risk="balanced")
    assert (p["ev"], p["p10"], p["lambda"]) == (8000, 2000, 0.5)
    assert p["risk_haircut"] == 3000 and p["ce"] == 5000              # 8000 - 0.5 x (8000 - 2000)
    assert p["t"] == 2.0 and p["q"] == 0.7 and p["delivered"] is None and "no track record" in p["delivered_basis"]
    assert p["raw"] == pytest.approx(5000 / 2.0 * 0.7) and p["score"] == 1800, "1750 shown to 2 significant figures"
    assert p["unit"] == "copper a day"


def test_risk_aversion_is_the_only_risk_parameter():
    assert score.RISK == {"bold": 0.25, "balanced": 0.5, "cautious": 1.0} and score.DEFAULT_RISK == "balanced"
    ce = {k: score.score_row(_row(), risk=k)["ce"] for k in score.RISK}
    assert ce == {"bold": 6500, "balanced": 5000, "cautious": 2000}, "cautious ranks on the worst likely profit"
    with pytest.raises(ValueError):
        score.score_row(_row(), risk="reckless")
    with pytest.raises(ValueError):
        score.score_row(_row(), objective="fame")


def test_the_time_floor_is_the_boards():
    assert score.T_MIN_DAYS == opp.MIN_DAYS
    r = _row(days=0.25)
    r["days"] = 0.05                                    # a row that claims less than a trip to the AH
    p = score.score_row(r)
    assert p["t"] == 0.25 and "floor" in p["t_basis"]


def test_capital_objective_is_gpd_k_when_nothing_is_taken_off():
    r = _row(profit=8000, cost=20000, days=2.0, conf=1.0, p10=8000)
    p = score.score_row(r, objective="capital")
    assert p["raw"] == pytest.approx(r["gpd_k"]) and p["unit"] == "gold a day per 1,000 gold tied up"


def test_time_objective_needs_a_time_basis():
    p = score.score_row(_row(), objective="time")
    assert p["raw"] is None and p["score"] is None and p["unranked"] == score.NO_TIME and not score.rankable(p)
    assert p["ce"] == 5000, "the terms that are known are still shown"
    p = score.score_row(_row(), objective="time", active_min=30)
    assert p["raw"] == pytest.approx(5000 / 0.5 * 0.7) and p["unit"] == "copper an hour of your time"


def test_data_quality_is_confidence_times_delivered_and_never_above_one():
    base = score.score_row(_row())
    half = score.score_row(_row(), delivered=0.5)
    assert half["q"] == 0.35 and half["raw"] == pytest.approx(base["raw"] * 0.5)
    assert score.score_row(_row(), delivered=1.7)["q"] == 0.7, "beating its predictions never lifts a row"
    assert score.score_row(_row(conf=0.0))["raw"] == 0


def test_a_missing_term_is_not_scored_on_a_guess():
    r = _row()
    r["p10"] = None
    p = score.score_row(r)
    assert p["raw"] is None and "worst likely" in p["unranked"]
    r = _row()
    r["conf"] = None
    assert "confidence" in score.score_row(r)["unranked"]


def test_a_loss_is_not_made_smaller_by_doubt():
    sure = score.score_row(_row(conf=0.9, p10=-9000), risk="cautious")
    unsure = score.score_row(_row(conf=0.2, p10=-9000), risk="cautious")
    assert sure["ce"] == -9000 and sure["raw"] == unsure["raw"] == -4500


def test_two_significant_figures():
    assert [score.sig(x) for x in (1749.9, 1750.0, 12.34, 0.01234, 987654, -3478, 0)] == [1700, 1800, 12, 0.012, 990000, -3500, 0]
    assert score.sig(None) is None


def test_the_reason_names_the_two_largest_contributors():
    fast = score.score_row(_row(profit=2000, cost=5000, days=0.25, conf=0.7, p10=1500, rid="fast"))
    big = score.score_row(_row(profit=60000, cost=200000, days=6.0, conf=0.7, p10=40000, rid="big"))
    mid = score.score_row(_row(profit=6000, cost=20000, days=2.0, conf=0.7, p10=4000, rid="mid"))
    weak = score.score_row(_row(profit=6000, cost=20000, days=2.0, conf=0.2, p10=4000, rid="weak"))
    ranked = sorted([fast, big, mid, weak], key=lambda p: -p["raw"])
    why = dict(zip([id(p) for p in ranked], score.explain(ranked)))
    assert "fast turnover (0.25 days" in why[id(fast)] and "small expected profit" in why[id(fast)]
    assert "large expected profit" in why[id(big)] and "slow turnover (6 days)" in why[id(big)]
    assert "weak data (quality 0.20" in why[id(weak)]
    assert why[id(ranked[0])].startswith("#1: ") and all(w.count(" and ") <= 1 for w in why.values())
    assert "the only ranked row" in score.explain([mid])[0]
    assert score.explain([]) == []


def test_opportunity_cost_is_against_the_best_alternative_the_same_gold_funds():
    got = score.opportunity_costs([("cheap", 1000, 500.0), ("mid", 5000, 300.0), ("dear", 9000, 800.0)])
    assert got["cheap"]["value"] is None and "no other ranked" in got["cheap"]["reason"]
    assert got["mid"] == {"value": -200, "alternative": "cheap", "alternative_score": 500,
                          "reason": "this row's score less the best other score the same gold could fund"}
    assert got["dear"]["value"] == 300 and got["dear"]["alternative"] == "cheap"
