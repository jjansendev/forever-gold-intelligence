"""Stop conditions (goldintel/opportunity/stops.py): computed from the row's own numbers. SYNTHETIC rows."""
from __future__ import annotations

import math

import opportunity_fixture as fx
from goldintel import fees
from goldintel.market.history import NEWEST_SCAN_MAX_MS, STALE_AFTER_MS
from goldintel.opportunity import stops
from goldintel.services import opportunities as opp

CUT = fees.cut_rate("faction")


def _row(kind="flip", profit=8000, cost=20000, days=2.0, qty=20, sell_at=fx.H):
    return opp._row(kind, "9100001", "Synthetic Ore", cost=cost, profit=profit, days=days, conf=0.7, plan="p",
                    buy_at=fx.H, sell_at=sell_at, qty=qty, cart=None)


def test_max_buy_is_where_the_expected_profit_reaches_zero():
    r = _row()
    s, why = stops.max_buy(r)
    assert why is None and s["value"] == 1400 and s["now"] == 1000 and s["headroom_pct"] == 0.4 and s["per"] == "unit"
    # paying s per unit instead of the plan's price: profit = revenue - s x qty
    revenue = r["cost"] + r["profit"]
    assert revenue - s["value"] * r["qty"] >= 0 > revenue - (s["value"] + 1) * r["qty"]
    assert stops.max_buy(_row("craft", qty=4))[0]["per"] == "craft (its materials)"
    r["qty"] = 0
    assert stops.max_buy(r) == (None, "the row has no quantity to spread the cost over")


def test_min_sell_uses_the_house_cut_the_sell_through_and_the_known_deposit():
    r = _row()
    ev = {"cut_rate": CUT, "sold_share": 0.95, "unit_sell": 1500, "units_out": 20, "deposit_known": True, "deposit_cost": 120}
    s, _ = stops.min_sell(r, ev)
    assert s["value"] == math.ceil((20000 + 120) / (20 * 0.95 * (1 - CUT))) == 1115
    assert s["deposit_loss"] == 120 and s["notes"] == [] and s["now"] == 1500 and s["margin_pct"] == round(1 - 1115 / 1500, 3)
    # at that price the sold units, after the cut, pay for the buy and the deposit; one copper lower they don't
    assert 20 * 0.95 * s["value"] * (1 - CUT) >= 20120 > 20 * 0.95 * (s["value"] - 1) * (1 - CUT)
    unknown_dep, _ = stops.min_sell(r, {**ev, "deposit_known": False})
    assert unknown_dep["value"] == 1109 and "deposit not known" in unknown_dep["notes"][0]
    no_share, _ = stops.min_sell(r, {"cut_rate": CUT, "deposit_known": True, "deposit_cost": 0})
    assert no_share["value"] == math.ceil(20000 / (20 * (1 - CUT))) and "every unit assumed to sell" in no_share["notes"][0]
    assert no_share["now"] is None and no_share["margin_pct"] is None
    neutral, _ = stops.min_sell(r, {**ev, "cut_rate": fees.cut_rate("neutral")})
    assert neutral["value"] > s["value"], "the neutral house's higher cut needs a higher price"


def test_min_sell_unknowns_have_reasons():
    assert stops.min_sell(_row(), {})[1] == "the sell house's cut is not known for this row"
    assert "several prices" in stops.min_sell(_row("disenchant"), {"cut_rate": CUT})[1]
    assert "several products" in stops.min_sell(_row("shuffle"), {"cut_rate": CUT})[1]
    v, _ = stops.min_sell(_row("ah_vendor", cost=1000, profit=250, qty=5, sell_at="vendor"), {"cut_rate": 0.0, "unit_sell": 250})
    assert v["value"] == 200 and v["notes"] == [] and v["sold_share"] == 1.0, "a vendor: no cut, no deposit, always sells"


def test_expiry_follows_the_trust_models_freshness_rule():
    at = fx.NOW - 2 * fx.HOUR
    s, _ = stops.expiry({"observed_at": at, "source": "blizzard_api"}, fx.NOW)
    assert s["value"] == at + NEWEST_SCAN_MAX_MS and s["max_age_s"] == 12 * 3600 and s["age_s"] == 7200 and not s["expired"]
    assert s["source_current_until"] == at + STALE_AFTER_MS["blizzard_api"]
    assert stops.expiry({"observed_at": fx.NOW - 13 * fx.HOUR}, fx.NOW)[0]["expired"] is True
    assert "expired" not in stops.expiry({"observed_at": at})[0], "without the current time it only gives the deadline"
    assert stops.expiry({}, fx.NOW) == (None, "the page gave no observation time for this row's prices")


def test_queue_headroom_from_the_pages_queue_model():
    # cross-house row: 10 units at a 25% share of 4 sold a day (the low end), nothing cheaper: 10 days of sales
    r = _row("cross", qty=10)
    ev = {"cheaper": 0, "share": 0.25, "rate": 4.0, "days_model": 10.0}
    s, _ = stops.queue(r, ev, 14)
    assert s["value"] == math.floor(4.0 * 14 - (0 + 10 / 0.25)) == 16 and s["estimate"] is True
    # that many more cheaper units and it takes exactly the limit or less; one more and it is over
    assert (16 + 10 / 0.25) / 4.0 <= 14 < (17 + 10 / 0.25) / 4.0
    assert stops.queue(r, ev, 7)[0]["value"] == 0, "already past the limit: no headroom (never negative)"
    # a flip gives its own days, not the rate: the rate is the one its days imply
    f, _ = stops.queue(_row(qty=20), {"cheaper": 30, "days_model": 2.0}, 7)
    assert f["rate_per_day"] == 55.0 and f["value"] == 275 and "default 25%" in f["note"]


def test_queue_unknowns_have_reasons():
    r = _row()
    assert "no count of units listed cheaper" in stops.queue(r, {}, 7)[1]
    assert "no limit" in stops.queue(r, {"cheaper": 3}, None)[1]
    assert "neither a sales rate nor its days" in stops.queue(r, {"cheaper": 3}, 7)[1]
    assert "models this row differently" in stops.queue(r, {"cheaper": 0, "share": 0.25, "rate": 4.0, "days_model": 1.0}, 7)[1]
    for kind in ("ah_vendor", "swing", "disenchant", "shuffle"):
        assert stops.queue(_row(kind), {"cheaper": 3, "rate": 5}, 7)[0] is None


def test_compute_gathers_every_stop_and_every_reason():
    out = stops.compute(_row("disenchant"), {"cut_rate": CUT}, max_days=7, now=fx.NOW)
    assert out["max_buy"]["value"] == 1400 and out["min_sell"] is None and out["expires"] is None and out["queue"] is None
    assert set(out["unknown"]) == {"min_sell", "expires", "queue"} and all(out["unknown"].values())
    full = stops.compute(_row(), {"cut_rate": CUT, "observed_at": fx.NOW, "cheaper": 30, "days_model": 2.0}, max_days=7, now=fx.NOW)
    assert full["unknown"] == {} and all(full[k] for k in ("max_buy", "min_sell", "expires", "queue"))
