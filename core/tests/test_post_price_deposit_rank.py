"""0.25.0: best_post_price ranks each candidate price after its OWN expected deposit cost (market/selling.py,
services/items._post_price). Data: SYNTHETIC (every price, deposit and rate is invented for the arithmetic only)."""
from __future__ import annotations

from types import SimpleNamespace

from goldintel.companion.importer import import_export
from goldintel.db.repository import SQLiteRepository
from goldintel.market.expiry import DepositRisk
from goldintel.market.selling import best_post_price
from goldintel.market.stats import Listing

NOW = 1_795_000_000_000
M = "forever.us.pvp.horde"
ITEM = 2589
LS = [Listing(1000, 1, 1), Listing(1030, 1, 1), Listing(1300, 50, 5)]
RATE = 5.0
DEMAND = {"units_per_day": RATE, "sizing_per_day": RATE, "lo80": RATE, "share": 1.0,
          "share_basis": {"source": "measured"}}


def _sv(deposit_one: int) -> bytes:
    return ('GoldIntelDB = { ["schema"] = 1, ["deposits"] = { ["%d:1:2:horde"] = "%d,paid,1795000100" } }'
            % (ITEM, deposit_one)).encode()


def _ranked(deposit_one: int = 100, units: int = 5):
    repo = SQLiteRepository()
    import_export(repo, _sv(deposit_one))
    dr = DepositRisk(repo, NOW)
    return best_post_price(LS, units, RATE, 0.05, cost=400, share=1.0,
                           deposit_cost=lambda ahead: dr.assess(M, ITEM, units, DEMAND, ahead))


def test_a_cheaper_price_wins_once_each_price_carries_its_own_deposit_risk():
    before = best_post_price(LS, 5, RATE, 0.05, cost=400, share=1.0)
    after = _ranked()
    assert before["best"]["price"] == 1299 and before["ranked_on"] == "per_day"
    assert after["ranked_on"] == "per_day_after_deposit" and after["deposit_ranking"]["used"] is True
    assert after["best"]["price"] == 999
    assert after["deposit_ranking"]["best_before_deposit"] == 1299 and after["deposit_ranking"]["changed_price"]
    by = {c["price"]: c for c in after["candidates"]}
    # 0 ahead sells more often per listing than 2 ahead: a smaller expected deposit cost
    assert by[999]["deposit_expected_cost"] < by[1299]["deposit_expected_cost"]
    assert by[999]["deposit_p_sell"] > by[1299]["deposit_p_sell"]
    # before the deposit 1299 is ahead, after it 999 is: the keys are profit minus that price's own cost
    assert by[1299]["per_day"] > by[999]["per_day"]
    assert by[999]["per_day_after_deposit"] > by[1299]["per_day_after_deposit"]
    for c in after["candidates"]:
        assert c["profit_after_deposit"] == c["profit"] - c["deposit_expected_cost"]
        # unrounded days / profit behind it (as the before-deposit per day): within rounding of the shown figures
        assert abs(c["per_day_after_deposit"] - c["profit_after_deposit"] / max(c["days"], 0.25)) <= max(
            2, 0.01 * abs(c["per_day_after_deposit"]))
        assert c["revenue_after_deposit"] == c["revenue"] - c["deposit_expected_cost"]
    # profit / per_day stay before the deposit (backward compatible)
    assert by[1299]["profit"] == {c["price"]: c for c in before["candidates"]}[1299]["profit"]


def test_unknown_deposit_falls_back_to_the_before_deposit_ranking_and_says_so():
    repo = SQLiteRepository()                       # no learned deposit, no mail, no fitted formula
    dr = DepositRisk(repo, NOW)
    out = best_post_price(LS, 5, RATE, 0.05, cost=400, share=1.0,
                          deposit_cost=lambda ahead: dr.assess(M, ITEM, 5, DEMAND, ahead))
    plain = best_post_price(LS, 5, RATE, 0.05, cost=400, share=1.0)
    assert out["best"]["price"] == plain["best"]["price"] == 1299
    assert out["ranked_on"] == "per_day" and out["deposit_ranking"]["used"] is False
    assert "fallback" in out["deposit_ranking"]["reason"] and "not known" in out["deposit_ranking"]["reason"]
    assert any(c["code"] == "deposit_not_ranked" for c in out["caveats"])
    assert all(c["deposit_expected_cost"] is None and "profit_after_deposit" not in c for c in out["candidates"])


def test_unknown_sell_chance_falls_back_too():
    repo = SQLiteRepository()
    import_export(repo, _sv(100))
    dr = DepositRisk(repo, NOW)
    out = best_post_price(LS, 5, RATE, 0.05, cost=400, share=1.0,
                          deposit_cost=lambda ahead: dr.assess(M, ITEM, 5, None, ahead))   # demand unknown -> p None
    assert out["deposit_ranking"]["used"] is False and "demand unknown" in out["deposit_ranking"]["reason"]
    assert out["best"]["price"] == 1299


def test_a_failing_deposit_model_is_unknown_not_zero():
    def boom(_ahead):
        raise RuntimeError("db gone")
    out = best_post_price(LS, 5, RATE, 0.05, cost=400, share=1.0, deposit_cost=boom)
    assert out["deposit_ranking"]["used"] is False and out["best"]["price"] == 1299
    assert all(c["deposit_expected_cost"] is None for c in out["candidates"])


def test_a_zero_expected_cost_leaves_every_figure_as_before():
    out = best_post_price(LS, 5, RATE, 0.05, cost=400, share=1.0,
                          deposit_cost=lambda ahead: {"known": True, "cost": 0, "p": 1.0, "expiries": 0.0})
    plain = best_post_price(LS, 5, RATE, 0.05, cost=400, share=1.0)
    assert out["best"]["price"] == plain["best"]["price"]
    for c in out["candidates"]:
        assert c["per_day_after_deposit"] == c["per_day"] and c["revenue_per_day_after_deposit"] == c["revenue_per_day"]


def test_without_a_deposit_model_nothing_changes():
    out = best_post_price(LS, 5, RATE, 0.05, cost=400, share=1.0)
    assert out["deposit_ranking"] == {"used": False, "reason": "no deposit model given: ranked before the deposit"}
    assert not any(c["code"] == "deposit_not_ranked" for c in out["caveats"])
    assert all("deposit_expected_cost" not in c for c in out["candidates"])


def test_when_every_price_loses_after_the_deposit_the_smallest_total_loss_wins():
    out = _ranked(deposit_one=5000, units=5)
    assert any(c["code"] == "no_profitable_price" for c in out["caveats"])
    ok = [c for c in out["candidates"] if c["ok"]]
    assert out["best"]["profit_after_deposit"] == max(c["profit_after_deposit"] for c in ok)


def test_unknown_cost_ranks_revenue_after_the_deposit():
    repo = SQLiteRepository()
    import_export(repo, _sv(100))
    dr = DepositRisk(repo, NOW)
    out = best_post_price(LS, 5, RATE, 0.05, cost=None, share=1.0,
                          deposit_cost=lambda ahead: dr.assess(M, ITEM, 5, DEMAND, ahead))
    assert out["ranked_on"] == "revenue_per_day_after_deposit"
    assert out["best"]["revenue_per_day_after_deposit"] == max(c["revenue_per_day_after_deposit"]
                                                               for c in out["candidates"] if c["ok"])


def test_item_card_counts_the_deposit_once_and_agrees_with_the_best_row(monkeypatch):
    from goldintel.services import Services
    from goldintel.services import items as items_mod
    repo = SQLiteRepository()
    import_export(repo, _sv(100))
    repo.set_setting("user_costs", {str(ITEM): 400})
    s = Services(repo, clock=lambda: NOW)
    monkeypatch.setattr(items_mod, "current_listings", lambda *a, **k: list(LS))
    monkeypatch.setattr(s, "_post_timing", lambda *a: None)
    a = SimpleNamespace(observed_at=NOW, live=True, demand=dict(DEMAND), hist_median_30d=None, market_value=None)
    out = s._post_price(M, str(ITEM), a, 5)
    best, dep = out["best"], out["deposit"]
    assert out["ranked_on"] == "per_day_after_deposit"
    assert dep["expected_cost"] == best["deposit_expected_cost"]          # same assess, same units ahead
    assert best["profit_after_deposit"] == best["profit"] - dep["expected_cost"]   # subtracted once
    assert "ranked after its own expected deposit cost" in dep["note"]


def test_deposit_risk_never_raises_the_post_price():
    """Spreading a one-off expected deposit cost over more days makes slow prices look cheaper per day; the ranking
    must never pick a dearer price than the before-deposit one because of the deposit (0.25.0 review)."""
    from goldintel.market.selling import best_post_price
    listings = [(1000, 1), (1030, 1), (1300, 50)]

    def flat(units_ahead):
        # the same expected deposit cost whatever the queue: only the per-day division differs between prices
        return {"known": True, "cost": 900, "expiries": 1.0, "p": 0.5}
    out = best_post_price(listings, 5, 5, 0.05, cost=400, market_value=1200, share=1.0, deposit_cost=flat)
    assert out["deposit_ranking"]["used"] is True
    assert out["best"]["price"] <= out["deposit_ranking"]["best_before_deposit"]
