"""The opportunity layer end to end on synthetic markets (opportunity_fixture.py: fixed, made-up rows shaped
like the strategy pages'): the default board is untouched, and the layer gates, scores and explains.
One test runs the real engines on the sample database (tools/make_sample_db.py, SYNTHETIC)."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

import opportunity_fixture as fx
from goldintel.services import opportunities as opp
from goldintel.services import track_record

ROOT = Path(__file__).resolve().parents[2]
GOLDEN = Path(__file__).parent / "fixtures" / "opportunity_board_golden.json"
G = 10_000


def _names(board):
    return [r["name"] for r in board["rows"]]


def _row(board, name):
    return next(r for r in board["rows"] if r["name"] == name)


def _only(**kw):
    """A market with only the rows given (every other strategy empty)."""
    base = dict(flips=[], crosses=[], crafts=[], de=[], v2a=[], a2v=[], swings=[], shuffles=[])
    return fx.StubServices(**{**base, **kw})


# ── the board as it was ──────────────────────────────────────────────────────
def test_default_board_output_is_unchanged():
    """The golden file is the board services/opportunities.build() returned for this market BEFORE the layer
    was added (captured from the untouched code). No new argument: the same bytes."""
    board = opp.build(fx.full_market(), fx.H)
    assert json.loads(json.dumps(board)) == json.loads(GOLDEN.read_text(encoding="utf-8"))
    assert not any(k in board for k in ("prefs", "ranked", "ineligible", "needs_recipe", "capital"))
    assert not any(k in r for r in board["rows"] for k in ("opp", "score", "stops", "eligibility", "_ev"))


def test_the_default_order_survives_the_layer_and_score_order_is_asked_for():
    plain = opp.build(fx.full_market(), fx.H)
    layered = opp.build(fx.full_market(), fx.H, layer=True)
    assert [r["id"] for r in layered["rows"]] == [r["id"] for r in plain["rows"]], "rank='gpd': the board's order"
    assert layered["total"] == plain["total"] and layered["counts"] == plain["counts"] and layered["rank"] == "gpd"
    by_score = opp.build(fx.full_market(), fx.H, rank="score")
    ids = [r["id"] for r in by_score["rows"]]
    n = len(by_score["ranked"])
    assert ids[:n] == by_score["ranked"] and set(ids[n:]) == {x["id"] for x in by_score["ineligible"]}
    scores = [r["score_parts"]["raw"] for r in by_score["rows"][:n]]
    assert scores == sorted(scores, reverse=True) and all(r["score"] is None for r in by_score["rows"][n:])
    with pytest.raises(ValueError):
        opp.build(fx.full_market(), fx.H, rank="vibes")


# ── scoring scenarios ────────────────────────────────────────────────────────
def test_a_flip_and_a_craft_compete_on_the_same_score():
    svc = _only(flips=[fx.flip(profit=8000, days=2.0, conf=0.7)], crafts=[fx.craft(profit=1200, conf=0.65, sizing=12.0)])
    b = opp.build(svc, fx.H, rank="score")
    flip, craft = _row(b, "Synthetic Ore"), _row(b, "Synthetic Potion")
    # the craft: 3 a day at 12s profit each, back in a day, steady price (8% a day). The flip: 80s over 2 days,
    # no measured swings (the board's 10% a day), so more of it is taken off for risk.
    assert (craft["profit"], craft["days"], flip["profit"], flip["days"]) == (3600, 1.0, 8000, 2.0)
    assert craft["score_parts"]["risk_haircut"] < flip["score_parts"]["risk_haircut"]
    assert _names(b) == ["Synthetic Potion", "Synthetic Ore"] and craft["score"] == 1800 and flip["score"] == 1600
    assert flip["gpd"] > craft["gpd"], "by plain gold per day the flip leads: the score adds risk and data quality"
    for r in (flip, craft):
        p = r["score_parts"]
        assert p["raw"] == pytest.approx((p["ev"] - p["lambda"] * (p["ev"] - p["p10"])) / p["t"] * p["q"], rel=1e-3)
    assert craft["opp"]["rank_reason"].startswith("#1: 18s a day")      # 1,800 copper a day, as gold/silver/copper


def test_different_capital_needs_under_each_objective():
    big = fx.flip("9100021", "Big Lot", units=10, unit=50 * G, resale=75 * G, profit=200 * G, days=2.0, conf=0.8)
    small = fx.flip("9100022", "Small Lot", units=10, unit=1 * G, resale=int(1.7 * G), profit=6 * G, days=2.0, conf=0.8)
    by = {o: opp.build(_only(flips=[big, small]), fx.H, rank="score", objective=o) for o in ("gold_per_day", "capital", "time")}
    # gold a day: the big lot earns 33x the gold in the same two days
    assert _names(by["gold_per_day"]) == ["Big Lot", "Small Lot"] and by["gold_per_day"]["score_unit"] == "copper a day"
    assert (_row(by["gold_per_day"], "Big Lot")["score"], _row(by["gold_per_day"], "Small Lot")["score"]) == (500000, 17000)
    # per gold tied up: the small lot returns 60% of its gold, the big one 40%
    assert _names(by["capital"])[:2] == ["Small Lot", "Big Lot"]
    assert _row(by["capital"], "Small Lot")["roi"] == 0.6 and _row(by["capital"], "Big Lot")["roi"] == 0.4
    assert (_row(by["capital"], "Small Lot")["score"], _row(by["capital"], "Big Lot")["score"]) == (170, 99)
    assert _row(by["capital"], "Big Lot")["opportunity_cost"]["value"] == -71, "its gold has a better use"
    assert by["capital"]["score_unit"] == "gold a day per 1,000 gold tied up"
    # by your own time: no page measures it, so nothing is ranked, and each row says why
    t = by["time"]
    assert t["ranked"] == [] and len(t["unranked"]) == 2
    for r in t["rows"]:
        assert r["score"] is None and r["eligibility"]["ok"] and "no time model" in r["opp"]["rank_reason"]
    best = opp.best_actions(_only(flips=[big, small]), fx.H, objective="time")
    assert best["actions"] == [] and "unranked" in best["empty_reason"]
    # the opportunity cost: the big lot's gold could also fund the small lot; nothing else fits the small lot's gold
    g = by["gold_per_day"]
    assert _row(g, "Small Lot")["opportunity_cost"]["value"] is None
    oc = _row(g, "Big Lot")["opportunity_cost"]
    assert oc["alternative"] == _row(g, "Small Lot")["id"] and oc["value"] == 480000


def test_bold_and_cautious_rank_a_risky_and_a_safe_trade_opposite_ways():
    risky = fx.flip("9100031", "Risky Lot", units=10, unit=G, resale=15000, profit=40000, days=2.0, conf=0.62)
    safe = fx.flip("9100032", "Safe Lot", units=20, unit=1000, resale=1400, profit=6000, days=1.0, conf=0.85)
    bold = opp.build(_only(flips=[risky, safe]), fx.H, rank="score", risk="bold")
    cautious = opp.build(_only(flips=[risky, safe]), fx.H, rank="score", risk="cautious")
    assert _names(bold) == ["Risky Lot", "Safe Lot"] and _names(cautious) == ["Safe Lot", "Risky Lot"]
    assert all(r["eligibility"]["ok"] for b in (bold, cautious) for r in b["rows"]), "both pass both sets of gates"
    # why: the expected profits don't change; what changes is how much of the distance to the worst likely
    # profit is taken off. The risky lot expects 4g but its worst likely is ~50s; the safe one 60s and ~22s.
    rb, rc = _row(bold, "Risky Lot")["score_parts"], _row(cautious, "Risky Lot")["score_parts"]
    sb, sc = _row(bold, "Safe Lot")["score_parts"], _row(cautious, "Safe Lot")["score_parts"]
    assert (rb["ev"], rb["p10"], sb["ev"], sb["p10"]) == (40000, 4983, 6000, 2168) == (rc["ev"], rc["p10"], sc["ev"], sc["p10"])
    assert (rb["lambda"], rc["lambda"]) == (0.25, 1.0)
    assert rb["ce"] == 31246 and rc["ce"] == 4983, "bold keeps 3/4 of the upside; cautious ranks on the worst likely"
    assert sb["ce"] == 5042 and sc["ce"] == 2168
    assert rb["raw"] > sb["raw"] and sc["raw"] > rc["raw"]
    assert (_row(bold, "Risky Lot")["score"], _row(bold, "Safe Lot")["score"]) == (9700, 4300)
    assert (_row(cautious, "Safe Lot")["score"], _row(cautious, "Risky Lot")["score"]) == (1800, 1500)
    assert "a lot at risk" in _row(cautious, "Risky Lot")["opp"]["rank_reason"]


def test_low_confidence_data_is_gated_then_discounted():
    shaky = fx.flip("9100041", "Shaky", profit=8000, conf=0.3)
    fair = fx.flip("9100042", "Fair", profit=8000, conf=0.45)
    solid = fx.flip("9100043", "Solid", profit=8000, conf=0.9)
    b = opp.build(_only(flips=[shaky, fair, solid]), fx.H, rank="score")
    assert _names(b) == ["Solid", "Fair", "Shaky"] and b["ranked"] == [_row(b, "Solid")["id"], _row(b, "Fair")["id"]]
    assert b["ineligible"][0]["failed"] == ["confidence"] and "0.30 (minimum 0.40)" in b["ineligible"][0]["reasons"][0]
    assert _row(b, "Solid")["score_parts"]["q"] == 0.9 and _row(b, "Fair")["score_parts"]["q"] == 0.45
    bold = opp.build(_only(flips=[shaky, fair, solid]), fx.H, rank="score", risk="bold")
    assert len(bold["ranked"]) == 3, "bold accepts confidence from 0.30"


def test_stale_prices_are_not_ranked_and_say_when_they_expired():
    b = opp.build(_only(flips=[fx.flip("9100051", "Old Scan", age_h=13.0), fx.flip("9100052", "New Scan", age_h=1.0)]),
                  fx.H, rank="score")
    assert b["ranked"] == [_row(b, "New Scan")["id"]]
    old = _row(b, "Old Scan")
    assert old["eligibility"]["failed"] == ["fresh"] and old["score"] is None and old["stops"]["expires"]["expired"] is True
    assert old["stops"]["expires"]["value"] == fx.NOW - 13 * fx.HOUR + 12 * fx.HOUR
    new = _row(b, "New Scan")["stops"]["expires"]
    assert new["expired"] is False and new["value"] == fx.NOW + 11 * fx.HOUR and new["age_s"] == 3600


def test_an_illiquid_item_fails_the_days_limit_of_the_risk_setting():
    slow = fx.flip("9100061", "Slow Seller", profit=30000, days=10.0, conf=0.7)
    b = opp.build(_only(flips=[slow]), fx.H, rank="score")
    assert b["ranked"] == [] and b["ineligible"][0]["failed"] == ["days"]
    assert "10 days until the gold is back (limit 7)" in b["ineligible"][0]["reasons"][0]
    assert opp.build(_only(flips=[slow]), fx.H, rank="score", risk="bold")["ranked"], "bold waits up to 14 days"
    assert opp.build(_only(flips=[slow]), fx.H, rank="score", max_days=30)["ranked"], "or the user's own limit"
    q = _row(b, "Slow Seller")["stops"]["queue"]
    assert q["value"] == 0 and q["max_days"] == 7.0, "already past the limit: no headroom"


def test_insufficient_capital_and_the_per_trade_share():
    big = fx.flip("9100071", "Big Lot", units=10, unit=50 * G, resale=75 * G, profit=200 * G, conf=0.8)
    small = fx.flip("9100072", "Small Lot", units=10, unit=1 * G, resale=int(1.7 * G), profit=6 * G, conf=0.8)
    b = opp.build(_only(flips=[big, small]), fx.H, rank="score", capital=100 * G)
    assert b["capital"] == {"copper": 100 * G, "basis": "the gold you entered", "observed_at": None, "per_trade_cap": 25 * G}
    assert b["ranked"] == [_row(b, "Small Lot")["id"]]
    bad = b["ineligible"][0]
    assert bad["name"] == "Big Lot" and bad["failed"] == ["capital", "trade_share"]
    assert "needs 500.00g but you have 100.00g" in bad["reasons"][0]
    rich = opp.build(_only(flips=[big, small]), fx.H, rank="score", capital=1000 * G)
    assert rich["ineligible"][0]["failed"] == ["trade_share"] and "about 5 of the 10 units would fit" in rich["ineligible"][0]["reasons"][0]
    assert len(opp.build(_only(flips=[big, small]), fx.H, rank="score", capital=1000 * G, max_trade_share=0.5)["ranked"]) == 2
    only = opp.build(_only(flips=[big, small]), fx.H, rank="score", capital=100 * G, eligible_only=True)
    assert _names(only) == ["Small Lot"] and only["ineligible"][0]["name"] == "Big Lot", "left out of rows, still reported"
    # no gold snapshot and no figure given: the gates are not applied, and the board says so
    unknown = opp.build(_only(flips=[big, small]), fx.H, rank="score")
    assert unknown["capital"]["copper"] is None and "not applied" in unknown["capital"]["basis"] and len(unknown["ranked"]) == 2
    assert any(x.startswith("capital:") for x in _row(unknown, "Big Lot")["eligibility"]["not_applied"])
    with pytest.raises(ValueError):
        opp.build(_only(flips=[big]), fx.H, capital=-5)


def test_a_missing_recipe_goes_to_its_own_list():
    b = opp.build(fx.full_market(), fx.H, rank="score")
    assert [r["name"] for r in b["needs_recipe"]] == ["Unknown Recipe Elixir"]
    r = b["needs_recipe"][0]
    assert r["id"] not in b["ranked"] and r["id"] not in {x["id"] for x in b["rows"]}
    assert r["eligibility"]["failed"] == ["recipe"] and r["score"] is None and r["score_if_learned"] == 4100
    assert r["opp"]["requirement"]["known"] is False and "not ranked: recipe:" in r["opp"]["rank_reason"]
    assert "Unknown Recipe Elixir" not in _names(opp.build(fx.full_market(), fx.H)), "as before: not on the plain board"


def test_market_access_from_the_characters():
    svc = fx.StubServices(characters={fx.H: {1}, fx.N: set()})          # a Horde character who cannot reach Neutral
    b = opp.build(svc, fx.H, rank="score")
    x = next(i for i in b["ineligible"] if i["kind"] == "cross")
    assert x["failed"] == ["access_buy"] and fx.N in x["reasons"][0]
    assert _row(b, "Synthetic Ore")["eligibility"]["ok"]
    nobody = opp.build(fx.StubServices(), fx.H, rank="score")
    g = next(g for g in _row(nobody, "Synthetic Herb")["eligibility"]["gates"] if g["gate"] == "access_buy")
    assert g["ok"] is None and "no character data" in g["detail"]


def test_negative_profit_is_never_recommended():
    losing = fx.flip("9100081", "Loser", profit=-500)
    worst_case_loss = fx.flip("9100082", "Thin Edge", units=10, unit=10 * G, resale=int(10.6 * G), profit=1000, days=6.0, conf=0.45)
    svc = _only(flips=[losing, worst_case_loss], crafts=[fx.craft(9200009, "Losing Craft", profit=-300)])
    b = opp.build(svc, fx.H, rank="score")
    assert _names(b) == ["Thin Edge"], "rows with a negative expected profit never reach the board"
    thin = b["rows"][0]
    assert thin["profit"] > 0 > thin["p10"] and thin["eligibility"]["failed"] == ["risk_adjusted"] and thin["score"] is None
    best = opp.best_actions(svc, fx.H)
    assert best["actions"] == [] and best["empty_reason"] == "every profitable row fails a gate (see ineligible)"
    for kw in ({}, {"risk": "bold"}, {"risk": "cautious"}, {"objective": "capital"}):
        for a in opp.best_actions(fx.full_market(), fx.H, 50, **kw)["actions"]:
            assert a["profit"] > 0 and a["score_parts"]["ce"] > 0 and a["score"] > 0 and a["eligibility"]["ok"]


# ── preferences, track record, best actions ──────────────────────────────────
def test_preferences_come_from_settings_and_arguments_override_them():
    svc = fx.full_market()
    svc.repo.settings.update({"opp.risk": "cautious", "opp.objective": "capital", "opp.max_trade_share": 0.1, "opp.max_days": 2})
    b = opp.build(svc, fx.H, layer=True)
    p = b["prefs"]
    assert (p["risk"], p["objective"], p["max_trade_share"], p["max_days"], p["min_conf"]) == ("cautious", "capital", 0.1, 2.0, 0.6)
    assert p["basis"]["risk"] == "setting opp.risk" and p["basis"]["min_conf"] == "default"
    over = opp.build(svc, fx.H, risk="bold", objective="gold_per_day")["prefs"]
    assert (over["risk"], over["objective"], over["max_days"]) == ("bold", "gold_per_day", 2.0)
    svc.repo.settings["opp.risk"] = "nonsense"
    assert "opp.risk" in opp.build(svc, fx.H, layer=True)["prefs"]["notes"][0]


def test_the_track_record_scales_data_quality(monkeypatch):
    monkeypatch.setattr(track_record, "factors", lambda repo, now: {"flip": {"factor": 0.5, "delivered": 0.5, "resolved": 12,
                                                                             "hit_rate": 0.6}})
    b = opp.build(_only(flips=[fx.flip()], crafts=[fx.craft()]), fx.H, rank="score")
    f, c = _row(b, "Synthetic Ore"), _row(b, "Synthetic Potion")
    assert f["score_parts"]["delivered"] == 0.5 and f["score_parts"]["q"] == 0.35 and f["score"] == 820
    assert c["score_parts"]["delivered"] is None and "no track record" in c["score_parts"]["delivered_basis"]
    assert f["rank_gpd"] == 2000 and f["gpd"] == 4000, "the board's own scaling is as before"
    assert any("track record" in e for e in f["opp"]["evidence"])


def test_best_actions_returns_the_top_eligible_rows_with_their_explanations():
    best = opp.best_actions(fx.full_market(), fx.H, 3, capital=30000)
    assert [a["name"] for a in best["actions"]] == ["Synthetic Scrap", "Synthetic Blade", "Synthetic Stone"]
    assert best["eligible"] == 4 and best["capital"]["per_trade_cap"] == 7500 and best["score_unit"] == "copper a day"
    assert {i["name"] for i in best["ineligible"]} == {"Synthetic Ore", "Synthetic Potion", "Synthetic Bar", "Synthetic Herb",
                                                       "Synthetic Gem"}
    assert [r["name"] for r in best["needs_recipe"]] == ["Unknown Recipe Elixir"]
    for a in best["actions"]:
        assert a["opp"]["rank_reason"].startswith("#") and a["stops"]["max_buy"] and a["eligibility"]["ok"] and a["funding"]["fits"]
    assert best["actions"][1]["funding"]["left_after"] == 30000 - 1000 - 6000
    top = opp.best_actions(fx.full_market(), fx.H, 2)
    assert [a["name"] for a in top["actions"]] == ["Synthetic Potion", "Synthetic Ore"]
    assert top["actions"][0]["funding"] == {"fits": None, "left_after": None, "note": "your gold is not known"}
    tight = opp.best_actions(_only(flips=[fx.flip("9100091", "A", conf=0.9), fx.flip("9100092", "B", conf=0.8)]), fx.H,
                             capital=30000, max_trade_share=1.0)
    assert [a["funding"]["fits"] for a in tight["actions"]] == [True, False], "each fits alone, not both together"
    json.dumps(best)


# ── the real engines (sample database) ───────────────────────────────────────
def test_on_the_sample_database_the_layer_reads_gold_characters_and_real_rows(tmp_path):
    sys.path.insert(0, str(ROOT / "tools"))
    from make_sample_db import build as make_db
    from goldintel.api.server import App
    house = "forever.us.pvp.horde"
    s = App(make_db(str(tmp_path / "sample.db"))).services()
    plain = opp.build(s, house)
    b = opp.build(s, house, rank="score")
    assert not b["errors"] and {r["id"] for r in b["rows"]} == {r["id"] for r in plain["rows"]}
    by_id = {r["id"]: r for r in b["rows"]}
    for g in plain["rows"]:
        assert {k: by_id[g["id"]][k] for k in g} == g, "the engines' figures are untouched"
    for r in b["rows"]:
        o = r["opp"]
        assert all(o["unknown"].get(f) for f in o["unknown"]) and o["age_s"] is not None and o["observed_at"]
        assert r["stops"]["max_buy"]["value"] >= r["stops"]["max_buy"]["now"]
        assert all(g["ok"] is not None for g in r["eligibility"]["gates"] if g["gate"].startswith("access"))
    cross = next(r for r in b["rows"] if r["kind"] == "cross")
    assert cross["stops"]["min_sell"]["cut_rate"] == 0.05 and cross["stops"]["queue"] is not None
    assert cross["opp"]["liquidity"]["lo"] is not None and cross["opp"]["confidence_parts"]
    gold = s.repo.one("SELECT COUNT(*) n FROM gold_snapshot")["n"]
    assert (b["capital"]["copper"] is not None) == bool(gold)
    best = opp.best_actions(s, house, 3, capital=10**9, max_trade_share=1.0)
    assert best["actions"] and best["actions"][0]["id"] == b["ranked"][0]
    json.dumps(best)
