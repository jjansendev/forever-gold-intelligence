"""GF-13 / Q-01: a missing money value never silently becomes 0 in the pricing modules.

Two parts:
1. A source guard over the economic-calculation modules: every line that turns a possibly-missing value into
   0 (`x or 0`, `.get(k, 0)`) on a money-typed name must be in ALLOW with its class and reason:
     zero     legitimately zero (a count, an accumulator, a guarded branch where the value is known)
     labelled unknown with a documented default; the result carries a flag saying so
   A new unlisted line fails, and so does an ALLOW entry that no longer matches (the list stays true).
2. Behaviour: the class "unknown must stay None" fixes, one test each.
Data: SYNTHETIC.
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

from goldintel import fees
from goldintel.crafting.profit import Output, Reagent, Recipe, calculate
from goldintel.crafting.valuation import UserCostProvider
from goldintel.disenchanting.outcome import de_outcome
from goldintel.farming import route_value as rv
from goldintel.market import impact
from goldintel.market.selling import best_post_price
from goldintel.market.stats import Listing

PKG = Path(__file__).resolve().parents[1] / "goldintel"
MODULES = ["fees.py", "market/selling.py", "market/expiry.py", "market/impact.py", "crafting/profit.py",
           "crafting/valuation.py", "crafting/ranking.py", "crafting/shuffle.py", "worth.py", "flipping/engine.py",
           "flipping/crossah.py", "disenchanting/outcome.py", "farming/engine.py", "farming/route_value.py"]
ZERO = re.compile(r"\bor 0(\.0)?\b|\.get\([^()]*, ?0(\.0)?\)")
MONEY = re.compile(r"cost|deposit|\bdep\b|profit|price|unit|gross|\bnet\b|copper|value|vend|gold|salvage|loss|imp|"
                   r"discount|roi|sizing|\bsz\b", re.I)

# file -> [(a snippet of the line, class, why it is not a silent zero)]
ALLOW: dict[str, list[tuple[str, str, str]]] = {
    "market/expiry.py": [
        ("units = max(0, int(units or 0))", "zero", "a unit count: nothing to sell"),
        ("salvage = max(0.0, salvage_unit or 0.0) * unsold", "labelled",
         "unknown vendor price: unsold units are worth nothing (the pessimistic side); salvage_unit is reported"),
        ("units = int(math.ceil(units or 0))", "zero", "a unit count; the result says 'nothing to sell/list'"),
        ("ev = expected_value(net_revenue, units or 0, f, salvage_unit)", "zero", "a unit count"),
        ('"salvage_unit": round(salvage_unit or 0)', "labelled", "reports the salvage price used (0 = none known)"),
    ],
    "crafting/ranking.py": [
        ("if (r.result.profit or 0) > 0]", "zero", "a filter over COMPLETE results: profit None cannot pass as profitable"),
        ("(r.liquidity_units_per_day or 0 for r in profitable)", "zero", "a score normaliser, not money shown"),
        ("roi = min(r.result.roi or 0, 3) / 3", "zero", "score term over profitable rows (roi known there)"),
        ("liq = (r.liquidity_units_per_day or 0) / maxd", "labelled", "unknown demand scores as no liquidity (lowest)"),
        ("(r.result.material_cost or 0) <= 0.1 * capital]", "zero", "complete results: material cost is known"),
        ("(r.result.material_cost or 0) <= capital]", "zero", "complete results: material cost is known"),
        ("if (r.liquidity_units_per_day or 0) > 0])", "zero", "a filter: unknown demand is not 'bulk'"),
        ("key=lambda r: r.result.profit or 0)", "zero", "sort key over complete results"),
        ("if (r.result.profit or 0) <= 0],", "zero", "filter over complete results"),
    ],
    "worth.py": [
        ('by_basis.get(v["basis"], 0) + r["value"]', "zero", "an accumulator; unpriced rows are skipped and counted"),
        ("else (gold or 0) + stock}", "labelled", "gold_known says whether the gold was read; both unknown -> None"),
        ('acct["gold"] += gold or 0', "labelled", "gold_known / gold_unknown / net_worth_complete say it is a lower bound"),
    ],
    "flipping/crossah.py": [
        ("sz = sizing(d) or 0", "zero", "a rate: 0 -> days None and sizing_per_day None in the result"),
        ("days_to_sell_detail(units, cheaper or 0, sz", "zero", "a unit count of cheaper listings"),
        ("only {sell.listings or 0} listing(s) and too little history", "zero", "a listing count in a message"),
        ("ahead = _cheaper(repo, sell, sell_unit) or 0", "zero", "a unit count"),
        ("typical = sell.supply_units_typical or sell.units or 0", "zero", "a unit count"),
        ('discount(impact["k"], n, v_sell, SELL_HORIZON_DAYS) or 0))', "zero", "inside `if impact and v_sell`: discount is known"),
        ('imp_pct = discount(impact["k"], units, v_sell, SELL_HORIZON_DAYS) or 0.0', "zero", "same guarded branch"),
        ("gross = round(sell_unit * units * (1 - (imp_pct or 0)))", "labelled",
         "unknown impact: nothing taken off; the row has impact_pct None and its basis says 'not estimated'"),
        ('plan.get(i, {}).get("units", 0))', "zero", "an accumulator of planned units"),
        ("spent_item[i] = spent_item.get(i, 0) + take * unit", "zero", "an accumulator"),
        ('(1 - (imp["pct"] or 0)))', "labelled", "unknown impact: nothing taken off; the row has impact_known False"),
        ('d = discount(m["k"], units, m["v"], m["days"]) or 0.0', "zero", "guarded by `m.get('v')` above: known"),
    ],
    "farming/engine.py": [
        ('raw = int(notes.get("lootCopper", 0))', "zero", "looted coin recorded by the addon: none recorded is none looted"),
        ('vend = (info.get(iid) or {}).get("vendor_sell") or 0', "labelled",
         "unknown vendor price adds nothing; listed in no_sell and, with no market price, in unvalued_items"),
    ],
    "market/impact.py": [
        ('(e.get("units_per_day") or 0) >= 1)', "zero", "a filter on a rate: unknown demand is not a calibration candidate"),
    ],
    "flipping/engine.py": [
        ("demand_positive=(_sizing(a.demand) or 0) > 0", "zero", "a gate: unknown demand is rejected, not treated as 0 sales"),
        ('(discount(impact["k"], n, v, window) or 0)) * (1 - cut_rate) - c', "zero", "inside `if impact and v`: known"),
        ('imp_pct = discount(impact["k"], units, v, window) or 0.0', "zero", "same guarded branch"),
        ("gross = round(resale * units * (1 - (imp_pct or 0)))", "labelled",
         "unknown impact: nothing taken off; impact_pct None and the caveat impact_unmodelled say so"),
        ("days_fixed = round(days_to_sell(units, cheaper, demand, capture) or 0.0, 1)", "zero",
         "demand is positive here (the gate above), so days_to_sell is never None; the `or` only narrows the type"),
    ],
}


def _hits():
    for m in MODULES:
        for n, line in enumerate((PKG / m).read_text(encoding="utf-8").split("\n"), 1):
            code = line.split("#", 1)[0] if not line.lstrip().startswith("#") else ""
            if ZERO.search(code) and MONEY.search(code):
                yield m, n, line.strip()


def test_every_zero_default_on_a_money_value_is_listed_with_a_reason():
    unlisted = [f"{m}:{n}: {line}" for m, n, line in _hits()
                if not any(snip in line for snip, _c, _w in ALLOW.get(m, []))]
    assert not unlisted, ("a missing value becomes 0 on a money-typed line. Keep it None and flag the result, or "
                          "add it to ALLOW with its class and reason:\n" + "\n".join(unlisted))


def test_allow_list_has_no_stale_entries_and_only_known_classes():
    lines: dict[str, list[str]] = {}
    for m, _n, line in _hits():
        lines.setdefault(m, []).append(line)
    stale = [f"{m}: {snip}" for m, entries in ALLOW.items() for snip, _c, _w in entries
             if not any(snip in line for line in lines.get(m, []))]
    assert not stale, "ALLOW entries that match nothing (remove them): " + "; ".join(stale)
    assert all(c in ("zero", "labelled") and why for es in ALLOW.values() for _s, c, why in es)


# ── behaviour: unknown stays None ────────────────────────────────────────────
FM = fees.FeeModel()


def test_unknown_deposit_has_no_expected_loss_and_is_flagged():
    q = fees.quote(10_000, house_type="faction", model=FM, sell_probability=0.5)
    assert q.deposit is None and q.expected_deposit_loss is None and q.deposit_known is False
    assert {"code": "deposit_excluded", "text": fees.CAVEATS["deposit_excluded"]} in q.caveats
    assert any("deposit excluded" in a for a in q.assumptions)
    assert q.deposit_loss_or_zero == 0                       # only for arithmetic on a row carrying the caveat
    known = fees.quote(10_000, house_type="faction", model=FM, sell_probability=0.5, observed_deposit=600)
    assert known.expected_deposit_loss == 300 and known.deposit_known and not any(
        c["code"] == "deposit_excluded" for c in known.caveats)
    # a real zero deposit is a zero, not an unknown
    zero = fees.quote(10_000, house_type="faction", model=FM, sell_probability=0.5, observed_deposit=0)
    assert zero.expected_deposit_loss == 0 and zero.deposit_known


def test_unknown_cost_is_never_shown_as_full_profit():
    ls = [Listing(420, 2, 1), Listing(500, 30, 3), Listing(900, 5, 1)]
    out = best_post_price(ls, 1, 6.3, 0.05, market_value=433)            # cost not given
    assert out["cost_known"] is False and any(c["code"] == "cost_unknown" for c in out["caveats"])
    assert out["best"]["profit"] is None and out["best"]["per_day"] is None
    assert out["best"]["revenue"] == round(419 * 0.95) and out["best"]["price"] == 419   # the choice is unchanged
    with_cost = best_post_price(ls, 1, 6.3, 0.05, cost=300, market_value=433)
    assert with_cost["cost_known"] and with_cost["best"]["profit"] == round(419 * 0.95 - 300)
    free = best_post_price(ls, 1, 6.3, 0.05, cost=0, market_value=433)   # cost 0 (farmed) is a real zero
    assert free["cost_known"] and free["best"]["profit"] == free["best"]["revenue"]


def test_unknown_impact_is_not_reported_as_no_impact():
    a = impact.line(1000, 10, {"k": 0.3, "source": "default"}, None, 3)
    assert a["pct"] is None and a["known"] is False and a["cost_estimate"] is None and a["cost"] == 0
    b = impact.line(1000, 10, {"k": 0.3, "source": "default"}, 100.0, 1)
    assert b["known"] and b["cost"] == b["cost_estimate"] > 0
    assert impact.line(1000, 10, None, 100.0, 1)["known"] is False


def test_craft_with_unknown_deposit_keeps_profit_but_not_a_zero_deposit():
    r = Recipe(1, "Bar", "Mining", (Reagent(1, 2),), (Output(2, 1, 1),), source="test", verification="confirmed")
    res = calculate(r, reagent_prices=UserCostProvider({1: 100}), output_prices=UserCostProvider({2: 1000}),
                    fee_model=FM, house_type="faction")
    assert res.profit == 1000 - 50 - 200                     # the number is unchanged by this work
    assert res.expected_deposit_loss is None and res.deposit_known is False
    assert res.outputs[0].expected_deposit_loss is None
    assert any(c["code"] == "deposit_excluded" for c in res.caveats)
    known = calculate(r, reagent_prices=UserCostProvider({1: 100}), output_prices=UserCostProvider({2: 1000}),
                      fee_model=FM, house_type="faction", observed_deposit={2: 40}, sell_probability={2: 0.5})
    assert known.expected_deposit_loss == 20 and known.deposit_known and known.profit == 750 - 20


class _Table:
    mats = {"b": [(10, 2.0), (11, 0.5)]}

    def band(self, info):
        return {"band_id": "b", "label": "test band"}


def test_disenchant_material_without_a_price_makes_the_outcome_incomplete():
    out = de_outcome({}, _Table(), lambda m: 1000 if m == 10 else None, cut=0.05)
    assert out["complete"] is False and out["unpriced"] == [11] and "lower bound" in out["incomplete_reason"]
    row = next(m for m in out["materials"] if m["item_id"] == 11)
    assert row["value"] is None and row["net_value"] is None and row["priced"] is False
    assert out["net"] == round(2.0 * 1000 * 0.95)            # the priced material only, after the cut
    full = de_outcome({}, _Table(), lambda m: 1000, cut=0.05)
    assert full["complete"] and full["incomplete_reason"] is None
    none = de_outcome({}, _Table(), lambda m: None, cut=0.05)
    assert none["value"] is None and none["net"] is None and none["complete"] is False


class _Valuer:
    def __init__(self, units):
        self.units = units

    def value(self, item_id):
        u = self.units.get(item_id)
        return {"unit": u or 0, "basis": "vendor" if u else "no price yet", "observed_at": None, "name": None,
                "quality": 1, "ah_gross": None, "priced": bool(u)}


def test_route_item_without_a_price_is_excluded_and_counted_not_zero():
    drops = [rv.Drop(1, 0.5, 2.0, 50, "addon:your-loot"), rv.Drop(2, 0.5, 1.0, 50, "addon:your-loot")]
    v = rv.visit_value(drops, _Valuer({1: 100}))
    assert v["value"] == 100.0 and v["unpriced"] == 1 and v["unpriced_items"] == [2] and v["value_complete"] is False
    row = next(m for m in v["materials"] if m["item_id"] == 2)
    assert row["unit_value"] is None and row["expected_value"] is None and row["priced"] is False and not row["used"]
    ev = rv.evaluate([{"kind": "npc", "ref_id": 7}], {"distance_yards": 420}, {("npc", 7): drops}, _Valuer({1: 100}),
                     gather_s=None, kill_s=30, speed=7.0, names={})
    assert ev["unpriced_count"] == 1 and ev["unpriced_items"] == [2] and ev["value_complete"] is False
    assert ev["gph_theoretical"] == ev["gold_per_hour"] and ev["gph_basis"] == "theoretical"
    assert "theoretical" in ev["gph_label"] and any("lower bound" in n for n in ev["notes"])


@pytest.mark.parametrize("house,rate", [("faction", 0.05), ("neutral", 0.15), ("horde", 0.05), (None, 0.15)])
def test_cut_comes_from_the_one_table_rounded_up(house, rate):
    assert fees.cut_rate(house) == rate
    cut, _ = fees.ah_cut(101, house or "?", FM)
    assert cut == -(-101 * round(rate * 100) // 100)         # ceil(101 x rate)
