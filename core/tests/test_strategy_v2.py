"""Roadmap 10-12: Scorecard v2 (after fees, vs random, per rule, demotion), Posting v2 (expiries in a
row, competitors about to expire, cost-basis floor) and capital-time ranking with quarter-Kelly sizing."""
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))
from make_sample_db import build  # noqa: E402

from goldintel import posting  # noqa: E402
from goldintel.db.repository import SQLiteRepository  # noqa: E402
from goldintel.flipping import capital, scorecard  # noqa: E402
from goldintel.markets import canonical_market  # noqa: E402
from goldintel.services import Services  # noqa: E402

D = 86_400_000
T0 = 1_795_000_000_000
HO, NE = "forever.us.pvp.horde", "forever.us.pvp.neutral"


def _repo(tmp_path):
    repo = SQLiteRepository(str(tmp_path / "t.db"))
    for f in ("neutral", "horde"):
        repo.upsert_market(canonical_market("us", "pvp", f))
    return repo


def _mail(repo, cid, rows):
    repo.conn.executemany(
        "INSERT INTO auction_mail (character_id, kind, occurred_at, market_id, item_id, item_name, quantity, gross, cut, "
        "deposit, net, counterparty, fingerprint) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
        [(cid, k, at, m, i, "x", q, g, c, dep, None, None, f"f{n}-{at}-{k}")
         for n, (k, at, m, i, q, g, c, dep) in enumerate(rows)])
    repo.commit()


def _daily(repo, market, key, day, value, units=50):
    repo.save_price_daily({"market_id": market, "item_key": key, "day": day, "min_unit": value, "p10_unit": value,
                           "median_unit": value, "mean_unit": value, "max_unit": value, "market_value": value,
                           "units_listed": units, "listings": 5, "snapshots": 24, "outliers_removed": 0,
                           "sources": "blizzard_api", "confidence": 1, "computed_at": 1})


# ── capital ──────────────────────────────────────────────────────────────────
def test_kelly_and_wilson():
    assert capital.kelly(0.6, 0.5, 0.5) == pytest.approx(0.6 / 0.5 - 0.4 / 0.5)
    assert capital.kelly(0.4, 0.2, 0.5) == 0.0                  # negative edge: no bet
    assert capital.kelly(0.9, 0, 0.3) == 0.0
    lo = capital.wilson_lower(18, 20)
    assert 0.75 < lo < 0.9                                     # well under the observed 90%
    assert capital.wilson_lower(0, 0) is None


def test_win_estimate_falls_back_to_a_labelled_default():
    e = capital.win_estimate([0.2, -0.1, 0.3], "flips")
    assert e["p"] == capital.DEFAULT_WIN_PROB and e["p_basis"] == "default" and "only 3" in e["p_label"]
    assert e["loss"] == capital.DEFAULT_LOSS and e["loss_basis"] == "default"
    e = capital.win_estimate([0.3] * 24 + [-0.2] * 6, "flips")
    assert e["p_basis"] == "measured" and e["p"] < e["p_observed"] == 0.8
    assert e["loss_basis"] == "measured" and e["loss"] == pytest.approx(0.2)


def _row(key, unit, units, profit, days, group="7.9", proven=True):
    return {"key": key, "item_id": int(key), "name": key, "unit_cost": unit, "units": units, "profit": profit,
            "days": days, "group": group, "proven": proven}


def test_rank_by_profit_per_gold_per_day_and_caps():
    est = capital.win_estimate([0.3] * 30 + [-0.2] * 10, "flips")       # measured, positive edge
    rows = [_row("1", 100, 100, 4000, 7),          # 40% in a week: 0.4/7 = 0.057 per gold-day
            _row("2", 100, 100, 1500, 1),          # 15% in a day: 0.15
            _row("3", 100, 100, 3000, None)]       # speed unknown: listed last
    r = capital.size(rows, 1_000_000, est)
    assert [x["key"] for x in r["rows"]] == ["2", "1", "3"]
    assert r["rows"][0]["profit_per_gold_day"] == pytest.approx(0.15)
    for x in r["rows"]:
        assert x["suggested_cost"] <= r["per_item_cap"] and x["kelly_used"] <= x["kelly_full"]
    assert sum(x["suggested_cost"] for x in r["rows"]) <= r["per_group_cap"]    # all one group (herbs)
    assert r["spent"] <= 1_000_000 and r["estimate"]["p_basis"] == "measured"


def test_unproven_items_get_a_test_buy_and_no_edge_means_test_only():
    est = capital.win_estimate([], "flips")                              # default p = 0.5, loss 35%
    r = capital.size([_row("1", 100, 70, 3500, 7, proven=False),         # 50%: edge > 0 at the defaults
                      _row("2", 100, 70, 700, 7)], 1_000_000, est)       # 10%: no edge at the defaults
    a, b = {x["key"]: x for x in r["rows"]}["1"], {x["key"]: x for x in r["rows"]}["2"]
    assert a["test_buy"] and a["suggested_units"] == 10 and a["limited_by"] == "test buy"   # a day's worth
    assert b["kelly_used"] == 0 and b["test_buy"] and b["suggested_units"] == 10
    est = capital.win_estimate([0.05] * 10 + [-0.3] * 20, "flips")      # measured and losing
    r = capital.size([_row("2", 100, 70, 700, 7)], 1_000_000, est)
    assert r["rows"][0]["suggested_units"] == 0 and "no edge" in r["rows"][0]["limited_by"]


def test_bankroll_from_gold_snapshots_and_rank_inputs(tmp_path):
    repo = _repo(tmp_path)
    assert capital.bankroll(repo)["copper"] is None
    a, b = repo.upsert_character("A", "us", faction="horde"), repo.upsert_character("B", "us", faction="horde")
    repo.conn.executemany("INSERT INTO gold_snapshot VALUES (?,?,?,?)",
                          [(a, T0, 100_000, "addon"), (a, T0 + 1000, 250_000, "addon"), (b, T0, 50_000, "addon")])
    repo.conn.execute("INSERT INTO item (item_id, name, class_id, subclass_id, source, updated_at) VALUES (765,'Silverleaf',7,9,'t',1)")
    _mail(repo, a, [("purchase", T0, NE, 765, 10, 1000, None, None), ("sale", T0 + D, HO, 765, 10, 2000, 100, None)])
    svc = Services(repo, lambda: T0 + 2 * D)
    bk = capital.bankroll(repo)
    assert bk["copper"] == 300_000 and bk["characters"] == 2
    res = capital.rank(svc, [_row("765", 100, 20, 600, 2, group=None)], "flips")
    x = res["rows"][0]
    assert res["bankroll"] == 300_000 and res["bankroll_source"] == "gold snapshot"
    assert x["group"] == "7.9" and x["proven"] is True and res["estimate"]["trades"] == 1
    assert any("win probability: default" in n for n in res["notes"])
    assert capital.rank(svc, [_row("765", 100, 20, 600, 2)], "flips", bankroll_override=1000)["bankroll_source"] == "entered"


def test_api_capital_rank_and_crafting_option(tmp_path):
    from goldintel.api.server import App
    db = build(str(tmp_path / "s.db"))
    app = App(db)
    r = app.dispatch("GET", "/api/capital-rank", {"market": HO, "strategy": "aggressive", "bankroll": "500g"}, b"")
    assert r["bankroll"] == 5_000_000 and r["bankroll_source"] == "entered" and "estimate" in r
    for x in r["rows"]:
        assert x["suggested_cost"] <= r["per_item_cap"]
    with pytest.raises(Exception):
        app.dispatch("GET", "/api/capital-rank", {"market": HO, "item_pct": "2"}, b"")
    c = app.dispatch("GET", "/api/crafting", {"market": HO, "budget": "5000", "rank": "capital", "bankroll": "100g"}, b"")
    assert "capital_time" in c["budget_plan"]


# ── scorecard v2 ─────────────────────────────────────────────────────────────
def test_stats_verdicts_need_enough_signals():
    s = scorecard.stats([-0.1] * 10, [0.0] * 10)
    assert s["verdict_code"] == "too_few" and not s["demoted"] and s["n"] == 10
    s = scorecard.stats([-0.1, -0.12, -0.08, -0.11, -0.09] * 5, [0.0] * 25)
    assert s["verdict_code"] == "loses" and s["demoted"] and s["net_ci90"][1] < 0
    s = scorecard.stats([0.2, 0.25, 0.15, 0.22, 0.18] * 5, [0.01] * 25)
    assert s["verdict_code"] == "beats_random" and s["mean_excess"] == pytest.approx(0.19)
    s = scorecard.stats([0.2, -0.2] * 15, [None] * 30)
    assert s["verdict_code"] == "unclear" and s["mean_baseline"] is None


def test_recorded_signals_scored_after_fees_and_against_a_random_pick(tmp_path):
    repo = _repo(tmp_path)
    now = T0 + 30 * D
    d0 = (now - 10 * D) // D
    for i in range(10):                                     # the pool: flat items around 100c
        _daily(repo, HO, str(1000 + i), d0, 100)
        _daily(repo, HO, str(1000 + i), d0 + 7, 100)
    _daily(repo, HO, "765", d0, 100)
    _daily(repo, HO, "765", d0 + 7, 150)                    # the signal's item rose 50%
    cid = repo.upsert_character("A", "us", faction="horde")
    _mail(repo, cid, [("sale", T0, HO, 765, 10, 1500, 75, 50)])      # you paid 5c deposit per unit
    repo.conn.execute("INSERT INTO deal_alert (alert_key, kind, market_id, item_key, title, value, created_at) "
                      "VALUES ('buy:h:765','buy_signal',?,?,'BUY',100,?)", (HO, "765", now - 10 * D))
    scorecard.record(repo, "buy:h:765", now - 10 * D, "flip_balanced",
                     {"strategy": "balanced", "risk": "low", "liquidity": "high", "provisional": False})
    repo.commit()
    svc = Services(repo, lambda: now)
    r = scorecard.evaluate(svc, HO, 7, with_replay=False)
    rule = next(x for x in r["rules"] if x["dimension"] == "rule")
    assert rule["value"] == "flip_balanced" and rule["n"] == 1 and rule["verdict_code"] == "too_few"
    # cut and the EXPECTED deposit loss (GB-057, decision 6): 5c/unit deposit x P(expire) = 5 x (0+1)/(1+0+2)
    # = 1.6667c -> 0.016667 of the 100c entry (the refunded 5c itself is not a cost; it was -0.05 before)
    loss = 5 * (1 / 3) / 100
    assert rule["mean_net"] == pytest.approx(150 * 0.95 / 100 - 1 - loss, abs=1e-4)
    assert rule["mean_baseline"] == pytest.approx(0.95 - 1 - loss, abs=1e-4)
    assert {x["dimension"] for x in r["rules"]} >= {"rule", "risk", "liquidity", "provisional"}
    assert r["deposit_known"] == 1 and r["demoted"] == {}


@pytest.mark.perf  # wall-clock bound (GB-185)
def test_replay_demotes_a_losing_rule_and_flips_rank_it_last(tmp_path):
    repo = _repo(tmp_path)
    today = (T0 + 200 * D) // D
    # 60 items at 1s50; every 10 days each dips to 1s20, and a week later it drops to 95c for a day: buying
    # the dip loses (the drop day is under 1s, so the replay never buys it). They sell (demand evidence
    # every day) and their daily log-return volatility (~0.23) is within the aggressive rule's 0.4: the
    # replay applies the live rules (GI-048)
    for i in range(60):
        key = str(2000 + i)
        for d in range(today - 150, today + 1):
            phase = (d + i) % 10
            _daily(repo, HO, key, d, {0: 120, 7: 95}.get(phase, 150))
            repo.conn.execute("INSERT INTO demand2_daily VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                              (HO, key, d, "blizzard_api", 5.0, 5, 5, 5, 0, 0, 0, 5, 86_400_000, 24, 0, 3_600_000, 5000))
    repo.commit()
    svc = Services(repo, lambda: today * D + 3_600_000)
    t = time.time()
    r = scorecard.evaluate(svc, HO, 7)
    assert time.time() - t < 20
    rows = {x["value"]: x for x in r["replay"]}
    assert rows["flip_aggressive"]["n"] >= scorecard.MIN_SIGNALS
    assert rows["flip_aggressive"]["demoted"] and "rule:flip_aggressive" in r["demoted"]
    assert r["demoted"]["rule:flip_aggressive"]["source"] == "replay"
    opps = [{"item_key": "1", "strategy": "aggressive", "risk": "low"}, {"item_key": "2", "strategy": "x", "risk": "low"}]
    sigs = [{"signal": "BUY_NOW", "rule": "flip_aggressive"}]
    scorecard.apply(svc, HO, opps, sigs)
    assert opps[-1]["item_key"] == "1" and opps[-1]["demoted"] and sigs[0]["demoted"]


def test_alerts_record_the_rule_and_skip_demoted_signals(tmp_path):
    from goldintel.alerts import find_deals
    db = build(str(tmp_path / "s.db"))
    repo = SQLiteRepository(db)
    svc = Services(repo)
    repo.set_setting("flip_strategy", "aggressive")
    repo.set_setting("alerts", {"vendor_flips": False, "price_alerts": False})
    new = find_deals(svc)
    scorecard.ensure_table(repo)
    tags = repo.query("SELECT * FROM signal_tag")
    assert len(tags) == sum(1 for d in new if d["kind"] == "buy_signal")
    assert all(t["rule"] == "flip_aggressive" for t in tags)


# ── posting v2 ───────────────────────────────────────────────────────────────
def test_posting_v2_rule_fields_validate():
    r = posting.validate({"default": {"max_expires": 5, "ignore_short": False, "cost_floor": False}})
    assert r["default"]["max_expires"] == 5 and r["default"]["ignore_short"] is False and not r["default"]["cost_floor"]
    assert posting.validate({})["default"]["max_expires"] == 3
    with pytest.raises(ValueError):
        posting.validate({"default": {"max_expires": 500}})


def test_posting_v2_price_decisions():
    rule = posting.validate({})["default"]
    assert posting.lowest_competitor([(90, 0), (115, 3)], rule) == 115
    assert posting.lowest_competitor([(90, 0)], rule) is None
    assert posting.lowest_competitor([(90, 0), (115, 3)], {**rule, "ignore_short": False}) == 90
    held = posting.price(rule, 1000, 950, expires=3)
    assert held["action"] == "hold" and "expired 3 times" in held["why"]
    assert posting.price(rule, 1000, 950, expires=2)["action"] == "post"
    # GB-057 (decision 6): `deposit` is the EXPECTED unrefunded deposit (deposit x P(expire)), added after the cut,
    # never grossed up: ceil(900/0.95 + 50) = ceil(947.37 + 50) = 998 (the old (900+50)/0.95 = 1000 grossed up a
    # deposit that a sale refunds)
    assert posting.cost_floor(900, 0.05, 50) == 998
    assert posting.cost_floor(1000, 0.05, 0) == 1053          # bug hunt t08 C: break-even on a sale = ceil(1000/0.95)
    p = posting.price(rule, 1000, 950, cost_basis=900, deposit=50, cut_rate=0.05)
    assert p["action"] == "hold" and "cost + fees" in p["why"] and p["floor"] == 998
    assert posting.price({**rule, "cost_floor": False}, 1000, 950, cost_basis=900)["price"] == 950
    assert posting.price(rule, 1000, None, cost_basis=1200, cut_rate=0.05)["price"] == posting.cost_floor(1200, 0.05)


def test_expire_streaks_and_cost_basis_for_the_addon(tmp_path):
    repo = _repo(tmp_path)
    cid = repo.upsert_character("A", "us", faction="horde")
    now = T0 + 10 * D
    _mail(repo, cid, [("expired", T0 + 1 * D, HO, 1, 1, None, None, None),
                      ("sale", T0 + 2 * D, HO, 1, 1, 500, 25, 10),
                      ("expired", T0 + 3 * D, HO, 1, 1, None, None, None),
                      ("expired", T0 + 4 * D, HO, 1, 1, None, None, None),
                      ("expired", T0 - 30 * D, HO, 2, 1, None, None, None),        # too old to count
                      ("purchase", T0, NE, 3, 10, 2000, None, None),               # 2s each, 4 sold, 6 left
                      ("sale", T0 + D, HO, 3, 4, 1200, 60, 40)])
    assert posting.expire_streaks(repo, now) == {1: 2}
    v2 = posting.for_addon_v2(Services(repo, lambda: now), now)
    assert v2["xs"] == {1: 2}
    # 2s cost; 10c deposit per unit paid, refunded by the sale: the expected loss is 10 x P(expire), with
    # P(expire) = (expired + 1) / (sold + expired + 2) = (0 + 1) / (1 + 0 + 2) = 1/3 -> 3.3333c, sent unrounded
    # (GB-057, GB-058; the old "200,10,f" counted the refunded deposit as a cost)
    assert v2["cb"][3] == "200,3.3333,f"
