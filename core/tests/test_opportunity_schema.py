"""The common opportunity schema (goldintel/opportunity/schema.py): every board row kind maps onto it, nothing
is recomputed, and a field the strategy's page did not give is None WITH a reason, never 0. SYNTHETIC data."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

import opportunity_fixture as fx
from goldintel.opportunity import schema
from goldintel.services import opportunities as opp

GOLDEN = json.loads((Path(__file__).parent / "fixtures" / "opportunity_board_golden.json").read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def board():
    return opp.build(fx.full_market(), fx.H, layer=True)


def test_every_board_kind_has_an_adapter_and_maps(board):
    assert set(schema.ADAPTERS) == set(opp.KINDS) == set(schema.KINDS)
    assert {r["kind"] for r in board["rows"]} == set(opp.KINDS), "the synthetic market has one row of every kind"
    for r in board["rows"]:
        o = r["opp"]
        assert o["strategy"] == r["kind"] and o["id"] == r["id"]
        # the board's own figures, unchanged
        assert (o["buy_cost"], o["profit"], o["days"], o["confidence"], o["p10"]) == (
            r["cost"], r["profit"], r["days"], r["conf"], r["p10"])
        assert o["revenue_net"] == r["cost"] + r["profit"] and o["capital_required"] == r["cost"]
        assert o["action"] == r["plan"] and o["items"] and o["evidence"][-1] == "estimates, not guarantees"
        assert o["rank_reason"] and o["stops"] is not None


def test_the_layer_only_adds_keys_to_the_board_rows(board):
    by_id = {r["id"]: r for r in board["rows"]}
    assert set(by_id) == {r["id"] for r in GOLDEN["rows"]}
    for g in GOLDEN["rows"]:
        r = by_id[g["id"]]
        assert {k: r[k] for k in g} == g, "every existing key keeps its value"
        assert {"opp", "score", "score_parts", "stops", "eligibility"} <= set(r) - set(g)
        assert "_ev" not in r, "the working evidence never leaves the service"
    json.dumps(board)


def test_unknown_fields_are_none_with_a_reason_never_zero(board):
    for r in board["rows"]:
        o = r["opp"]
        for f in schema.OPTIONAL:
            if o[f] is None:
                assert o["unknown"].get(f), f"{r['kind']}.{f} is None without a reason"
            else:
                assert f not in o["unknown"]
        # no strategy page measures the player's time: gold per hour is unknown everywhere, with the reason
        assert o["gold_per_hour"] is None and o["active_minutes"] is None
        assert o["unknown"]["gold_per_hour"].startswith("no time model")
    de = next(r for r in board["rows"] if r["kind"] == "disenchant")["opp"]
    assert de["sale_likelihood"] is None and "Disenchant" in de["unknown"]["sale_likelihood"]
    assert de["revenue_gross"] is None and de["liquidity"] is None and de["unknown"]["liquidity"]
    sw = next(r for r in board["rows"] if r["kind"] == "swing")["opp"]
    assert sw["sale_likelihood"] is None and sw["calculation"]["prob_profit"] == 0.6, "not passed off as a sell-through"


def test_what_the_pages_do_give_is_carried_not_recomputed(board):
    rows = {r["kind"]: r["opp"] for r in board["rows"] if r["name"] != "Synthetic Bar"}
    f = rows["flip"]
    assert f["sale_likelihood"] == 0.95 and f["revenue_gross"] == 1500 * 20 and f["source"] == "blizzard_api"
    assert f["observed_at"] == fx.NOW - fx.HOUR and f["age_s"] == 3600 and f["confidence_parts"]["source"] == 0.95
    assert f["liquidity"]["label"] == "medium" and f["liquidity"]["units_per_day"] is None and f["liquidity"]["range_note"]
    x = rows["cross"]
    assert (x["liquidity"]["units_per_day"], x["liquidity"]["lo"], x["liquidity"]["hi"]) == (8.0, 4.0, 12.0)
    assert x["observed_at"] == fx.NOW - 2 * fx.HOUR, "the older of the two houses' observations"
    c = rows["craft"]
    assert c["requirement"]["profession"] == "Alchemy" and c["requirement"]["known"] is True
    assert c["inventory"]["needs"] == [{"item_id": 9100003, "quantity": 2 * c["calculation"]["qty"]}]
    assert c["volatility"] == 0.08 and [i["role"] for i in c["items"]] == ["buy", "make", "sell"]
    assert rows["ah_vendor"]["sale_likelihood"] == 1.0, "a vendor always buys"
    assert rows["shuffle"]["requirement"]["profession"] == "Jewelcrafting"


def test_a_row_without_evidence_says_so():
    row = opp._row("flip", "9100001", "Synthetic Ore", cost=20000, profit=8000, days=2, conf=0.7, plan="p",
                   buy_at=fx.H, sell_at=fx.H, qty=20, cart=None)
    o = schema.from_board_row(row).to_dict()
    for f in ("revenue_gross", "sale_likelihood", "liquidity", "age_s", "observed_at", "source", "confidence_parts"):
        assert o[f] is None and "without the page's evidence" in o["unknown"][f]
    assert o["profit"] == 8000 and o["buy_cost"] == 20000


def test_gold_per_hour_only_with_a_time_basis():
    row = opp._row("flip", "9100001", "Synthetic Ore", cost=20000, profit=8000, days=2, conf=0.7, plan="p",
                   buy_at=fx.H, sell_at=fx.H, qty=20, cart=None)
    o = schema.from_board_row(row, {"active_min": 30}).to_dict()
    assert o["gold_per_hour"] == 16000 and o["active_minutes"] == 30 and "gold_per_hour" not in o["unknown"]


def test_validate_refuses_a_silent_unknown():
    row = opp._row("flip", "9100001", "x", cost=100, profit=10, days=1, conf=0.5, plan="p", buy_at=fx.H, sell_at=fx.H,
                   qty=1, cart=None)
    o = schema.from_board_row(row)
    o.unknown.pop("liquidity")
    with pytest.raises(ValueError, match="liquidity is unknown without a reason"):
        o.to_dict()
    with pytest.raises(ValueError, match="unknown opportunity kind"):
        schema.from_board_row({**row, "kind": "farm"})
