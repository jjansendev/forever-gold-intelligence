"""0.24.1: the item page's post price carries the deposit and its basis (services/items._post_deposit).
best_post_price leaves the deposit out, so the expected deposit cost (market/expiry.DepositRisk, the one the Flips,
Crafting and Desk rows take off) goes in new keys and is counted once; unknown stays None, never 0.
Data: SYNTHETIC (item 2589's deposits and every price are invented for the arithmetic only)."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from goldintel.companion.importer import import_export
from goldintel.db.repository import SQLiteRepository
from goldintel.market.selling import best_post_price
from goldintel.market.stats import Listing

NOW = 1_795_000_000_000
M = "forever.us.pvp.horde"
ITEM = 2589
SV = b'''GoldIntelDB = { ["schema"] = 1, ["deposits"] = { ["2589:10:2:horde"] = "70,paid,1795000100" } }'''
LS = [Listing(420, 2, 1), Listing(500, 30, 3), Listing(900, 5, 1)]
DEMAND = {"units_per_day": 6.3, "sizing_per_day": 6.3, "lo80": 6.3, "label": "good"}


def _svc(monkeypatch, repo):
    from goldintel.services import Services
    from goldintel.services import items as items_mod
    s = Services(repo, clock=lambda: NOW)
    monkeypatch.setattr(items_mod, "current_listings", lambda *a, **k: list(LS))
    monkeypatch.setattr(s, "_post_timing", lambda *a: None)
    return s


def _a():
    return SimpleNamespace(observed_at=NOW, live=True, demand=dict(DEMAND), hist_median_30d=433, market_value=433)


def test_learned_deposit_is_shown_with_its_basis_and_its_expected_cost_counted_once(monkeypatch):
    repo = SQLiteRepository()
    import_export(repo, SV)
    repo.set_setting("user_costs", {str(ITEM): 300})
    s = _svc(monkeypatch, repo)
    out = s._post_price(M, str(ITEM), _a(), 3)
    dep = out["deposit"]
    assert dep["amount"] == 21 and dep["basis"] == "learned"            # 70c for 10 -> 7c a unit x 3
    assert "charged in game" in dep["label"] and dep["duration"]["code"] == 2
    assert dep["refunded_on_sale"] is True and dep["estimate"] is True
    # the best price's profit is exactly best_post_price's (no deposit inside it): nothing is counted twice
    raw = best_post_price(LS, 3, 6.3, s_cut(s), cost=300, market_value=433, undercut=None)
    assert out["best"]["profit"] == raw["best"]["profit"] and out["best"]["price"] == raw["best"]["price"]
    assert dep["expected_cost"] is not None and dep["expected_cost"] <= 21 * dep["max_expires"]
    assert out["best"]["profit_after_deposit"] == out["best"]["profit"] - dep["expected_cost"]
    assert out["best"]["revenue_after_deposit"] == out["best"]["revenue"] - dep["expected_cost"]
    assert out["best"]["per_day_after_deposit"] == round(out["best"]["profit_after_deposit"] / max(out["best"]["days"], 0.25))
    assert "expected expiries" in dep["expected_cost_basis"]


def s_cut(s):
    from goldintel.fees import cut_rate
    return cut_rate(s.house_type(M))


def test_no_deposit_known_stays_unknown_never_zero(monkeypatch):
    repo = SQLiteRepository()
    s = _svc(monkeypatch, repo)
    out = s._post_price(M, str(ITEM), _a(), 2)
    dep = out["deposit"]
    assert dep["amount"] is None and dep["basis"] is None and dep["expected_cost"] is None
    assert "not known" in dep["label"]
    assert "profit_after_deposit" not in out["best"] and "revenue_after_deposit" not in out["best"]


def test_estimated_deposit_keeps_its_estimate_label(monkeypatch):
    from goldintel.market import expiry
    repo = SQLiteRepository()
    s = _svc(monkeypatch, repo)
    fit = {"verdict": "fits", "n": 12}
    monkeypatch.setattr(expiry.DepositRisk, "_estimated", lambda self, m, i, q, c: (
        9 * q, {"source": "estimated", "kind": "formula", "label": "estimated (formula fitted to 12 of your deposits)",
                "fit": fit}))
    dep = s._post_price(M, str(ITEM), _a(), 2)["deposit"]
    assert dep["amount"] == 18 and dep["basis"] == "estimate" and dep["fit"] == fit
    assert dep["label"].startswith("estimated")


def test_unknown_demand_leaves_the_expected_cost_unknown_but_shows_the_deposit(monkeypatch):
    repo = SQLiteRepository()
    import_export(repo, SV)
    s = _svc(monkeypatch, repo)
    best = {"price": 500, "units_ahead": 2, "profit": 100, "revenue": 950}
    dep = s._post_deposit(M, ITEM, 10, None, best)
    assert dep["amount"] == 70 and dep["basis"] == "learned"
    assert dep["expected_cost"] is None and "profit_after_deposit" not in best


@pytest.mark.parametrize("boom", [RuntimeError("db gone")])
def test_a_deposit_failure_never_breaks_the_post_price(monkeypatch, boom):
    from goldintel.services import _common
    repo = SQLiteRepository()
    s = _svc(monkeypatch, repo)

    def bad(*a, **k):
        raise boom
    monkeypatch.setattr(_common, "_deposit_risk", bad)
    out = s._post_price(M, str(ITEM), _a(), 1)
    assert out["best"] and out["deposit"]["amount"] is None and out["deposit"]["expected_cost"] is None
