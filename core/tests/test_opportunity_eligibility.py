"""Eligibility gates (goldintel/opportunity/eligibility.py): pass, fail with a reason, or not applied with a
reason. SYNTHETIC rows."""
from __future__ import annotations

import pytest

import opportunity_fixture as fx
from goldintel import opportunity as layer
from goldintel.flipping.engine import STRATEGIES
from goldintel.opportunity import eligibility as el
from goldintel.services import opportunities as opp

G = 10_000


def _row(kind="flip", profit=8000, cost=20 * G, days=2.0, conf=0.7, qty=20, sell_at=fx.H, buy_at=fx.H, **extra):
    return opp._row(kind, "9100001", "Synthetic Ore", cost=cost, profit=profit, days=days, conf=conf, plan="p",
                    buy_at=buy_at, sell_at=sell_at, qty=qty, cart=None, extra=extra or None)


def _ctx(**over):
    return {"gold": 1000 * G, "gold_basis": "test", "max_trade_share": 0.25, "max_days": 7.0, "min_conf": 0.4,
            "access": {fx.H: True, fx.N: True}, "level": {fx.H: 60}, "now": fx.NOW, **over}


EV = {"observed_at": fx.NOW - fx.HOUR, "source": "blizzard_api"}


def _gate(res, name):
    return next(g for g in res["gates"] if g["gate"] == name)


def test_a_sound_row_passes_every_gate():
    res = el.check(_row(), _ctx(), EV, ce=5000)
    assert res["ok"] and res["reasons"] == [] and {g["gate"] for g in res["gates"]} == set(el.GATES)
    assert res["not_applied"] == ["level: the data has no required level for this row"]


def test_insufficient_capital_fails_with_the_figures():
    res = el.check(_row(cost=300 * G), _ctx(gold=100 * G), EV, ce=5000)
    assert not res["ok"] and "capital" in res["failed"]
    assert "needs 300.00g but you have 100.00g" in _gate(res, "capital")["detail"]


def test_unknown_gold_is_not_applied_and_says_so():
    res = el.check(_row(cost=10**9), _ctx(gold=None, gold_basis="no gold snapshot yet"), EV, ce=5000)
    assert res["ok"], "an unknown balance is not a refusal"
    assert _gate(res, "capital") == {"gate": "capital", "ok": None, "detail": "no gold snapshot yet"}
    assert _gate(res, "trade_share")["ok"] is None and len(res["not_applied"]) == 3


def test_per_trade_share_cap_and_how_many_units_would_fit():
    res = el.check(_row(cost=400 * G, qty=20), _ctx(gold=1000 * G, max_trade_share=0.25), EV, ce=5000)
    assert res["failed"] == ["trade_share"]
    d = _gate(res, "trade_share")["detail"]
    assert "40% of your gold (limit 25%)" in d and "about 12 of the 20 units would fit" in d and "not rescaled" in d
    assert el.check(_row(cost=250 * G), _ctx(), EV, ce=5000)["ok"], "exactly at the cap passes"


def test_market_access_for_the_sell_and_the_buy_house():
    res = el.check(_row("cross", buy_at=fx.N), _ctx(access={fx.H: False, fx.N: True}), EV, ce=5000)
    assert res["failed"] == ["access_sell"] and "none of your characters can sell" in res["reasons"][0]
    res = el.check(_row("cross", buy_at=fx.N), _ctx(access={fx.H: True, fx.N: False}), EV, ce=5000)
    assert res["failed"] == ["access_buy"]
    res = el.check(_row(), _ctx(access={fx.H: None}), EV, ce=5000)
    assert res["ok"] and _gate(res, "access_sell")["ok"] is None, "no character data: not checked, not refused"
    assert _gate(el.check(_row("ah_vendor", sell_at="vendor"), _ctx(), EV, ce=5000), "access_sell")["ok"] is True


def test_recipe_and_level_gates():
    craft = _row("craft", recipe_id=9200001, profession="Alchemy")
    assert el.check(craft, _ctx(), {**EV, "known": True}, ce=5000)["ok"]
    res = el.check(craft, _ctx(), {**EV, "known": False}, ce=5000)
    assert res["failed"] == ["recipe"] and "knows this Alchemy recipe" in res["reasons"][0]
    assert _gate(el.check(craft, _ctx(), EV, ce=5000), "recipe")["ok"] is None
    res = el.check(craft, _ctx(level={fx.H: 20}), {**EV, "known": True, "required_level": 35}, ce=5000)
    assert res["failed"] == ["level"] and "needs level 35, your highest here is 20" in res["reasons"][0]
    res = el.check(craft, _ctx(level={}), {**EV, "known": True, "required_level": 35}, ce=5000)
    assert res["ok"] and _gate(res, "level")["ok"] is None


def test_days_confidence_and_freshness_limits():
    assert el.check(_row(days=9), _ctx(), EV, ce=5000)["failed"] == ["days"]
    assert el.check(_row(conf=0.3), _ctx(), EV, ce=5000)["failed"] == ["confidence"]
    stale = el.check(_row(), _ctx(), {"observed_at": fx.NOW - 13 * fx.HOUR}, ce=5000)
    assert stale["failed"] == ["fresh"] and "13.0 h old" in stale["reasons"][0] and "rescan" in stale["reasons"][0]
    assert el.check(_row(), _ctx(), {"observed_at": fx.NOW - 11 * fx.HOUR}, ce=5000)["ok"]
    flagged = el.check(_row(), _ctx(), {**EV, "flags": ["stale"]}, ce=5000)
    assert flagged["failed"] == ["fresh"], "a row its own page calls stale"
    unknown = el.check(_row(), _ctx(), {}, ce=5000)
    assert unknown["ok"] and _gate(unknown, "fresh")["ok"] is None


def test_a_loss_is_never_eligible():
    row = _row()
    row["profit"] = -500
    res = el.check(row, _ctx(), EV, ce=-900)
    assert res["failed"] == ["profit", "risk_adjusted"]
    res = el.check(_row(), _ctx(), EV, ce=-1)
    assert res["failed"] == ["risk_adjusted"] and "outweighs the expected one" in res["reasons"][0]


def test_risk_profiles_follow_the_flipping_strategies():
    for name, prof in el.PROFILES.items():
        s = STRATEGIES[prof["like"]]
        assert prof["min_conf"] == s.min_confidence and prof["max_days"] == s.max_days_to_sell, name
    assert set(el.PROFILES) == set(layer.score.RISK)


def test_preferences_argument_then_setting_then_default():
    d = layer.resolve_prefs()
    assert (d["risk"], d["objective"], d["max_trade_share"], d["max_days"], d["min_conf"]) == (
        "balanced", "gold_per_day", 0.25, 7.0, 0.4) and set(d["basis"].values()) == {"default"}
    s = layer.resolve_prefs({"risk": "cautious", "max_trade_share": 0.1})
    assert (s["risk"], s["lambda"], s["max_days"], s["min_conf"], s["max_trade_share"]) == ("cautious", 1.0, 3.0, 0.6, 0.1)
    assert s["basis"]["risk"] == "setting opp.risk"
    g = layer.resolve_prefs({"risk": "cautious"}, risk="bold", max_days=2)
    assert (g["risk"], g["max_days"], g["min_conf"]) == ("bold", 2.0, 0.3) and g["basis"]["risk"] == "given"
    bad = layer.resolve_prefs({"risk": "yolo", "max_trade_share": 7})
    assert bad["risk"] == "balanced" and bad["max_trade_share"] == 0.25 and len(bad["notes"]) == 2
    for kw in ({"risk": "yolo"}, {"objective": "fame"}, {"max_trade_share": 0}, {"max_trade_share": 1.5},
               {"max_days": -1}, {"min_conf": 2}, {"max_days": True}):
        with pytest.raises(ValueError):
            layer.resolve_prefs(**kw)
    assert layer.PREF_KEYS == {"risk": "opp.risk", "objective": "opp.objective", "max_trade_share": "opp.max_trade_share",
                               "max_days": "opp.max_days", "min_conf": "opp.min_conf"}
