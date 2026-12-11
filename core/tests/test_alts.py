"""Opportunities between your characters (services/alts.py). SYNTHETIC realm: tests/alts_fixture.py."""
import math

import pytest

import alts_fixture as F
from goldintel.services.alts import IDLE_DAYS, alt_opportunities


@pytest.fixture(scope="module")
def svc():
    return F.build()


@pytest.fixture(scope="module")
def got(svc):
    return alt_opportunities(svc)


def _row(got, rid):
    return next(r for r in got["rows"] if r["id"] == rid)


def test_no_inventory_is_an_explicit_unavailable_state_not_zero():
    s = F.build(inventory=False)
    r = alt_opportunities(s)
    assert r["available"] is False and "no inventory" in r["unavailable_reason"]
    assert r["rows"] == [] and r["counts"] is None and r["total"] is None      # not "0 opportunities"
    assert r["empty_reason"] == r["unavailable_reason"]


def test_mats_to_alt_counts_held_materials_at_their_opportunity_cost(svc, got):
    ids = svc._ids
    r = _row(got, f"mats_to_alt:{ids['holder']}>{ids['crafter']}:{F.RECIPE}")
    assert [c["role"] for c in r["characters"]] == ["holds the materials", "crafts and sells"]
    c = r["calculation"]
    held = c["held_at_opportunity_cost"][0]
    # the herb sells for 100c at the Horde house: 95c after the 5% cut, never 0
    assert held["item_id"] == F.HERB and held["unit"] == 95 and held["basis"] == "AH after the cut"
    assert r["opportunity_cost"] == 95 * held["quantity"] and held["quantity"] == 2 * r["crafts"]
    assert r["net_profit"] == c["revenue_net"] - r["opportunity_cost"] - 0 - 0 > 0
    assert r["capital"] == 0 and c["bought"] == []                  # nothing to buy: all held
    assert r["transfer"]["method"] == "mail" and r["transfer"]["cost"] is None
    assert "postage" in r["transfer"]["cost_note"]                  # unknown, said, not 0
    assert [s["phase"] for s in r["steps"]] == ["mailbox", "mailbox", "craft", "post"]
    for k in ("conf", "data_age_s", "evidence_class", "assumptions", "time", "p10"):
        assert r[k] is not None
    assert r["evidence_class"] == "calculated" and r["p10"] <= r["net_profit"]
    # mailing is not timed by the addon: the time is unknown, with the reason
    assert r["time"]["minutes"] is None and "mail_send" in r["time"]["reason"]


def test_mats_to_alt_stays_on_one_realm():
    s = F.build()
    far = s.repo.upsert_character("Faraway", "us", faction="horde", realm="Otherrealm", home_market_id=F.HORDE)
    s.repo.replace_inventory(far, "bags", {F.HERB: 50}, F.NOW - F.H)
    s.repo.commit()
    r = alt_opportunities(s, kinds=("mats_to_alt",))
    assert not [x for x in r["rows"] if any(c["id"] == far for c in x["characters"])]
    assert r["skipped"]["mats_to_alt"].get("not transferable: different realms", 0) >= 1


def test_wrong_house_net_of_both_cuts(svc, got):
    h = svc._ids["holder"]
    r = _row(got, f"wrong_house:{h}:{F.ORE}>{F.NEUTRAL}")
    n = r["qty"]
    assert 0 < n <= 5                                               # capped by the Neutral house's sales
    sell = n * 2000 - math.ceil(n * 2000 * 0.15)                    # Neutral: 15%
    home = n * 1000 - math.ceil(n * 1000 * 0.05)                    # Horde: 5%
    assert r["net_profit"] == sell - home
    assert r["calculation"]["sell_cut_rate"] == 0.15 and r["transfer"]["method"] == "carry"
    assert r["evidence_class"] == "calculated" and r["capital"] == 0


def test_wrong_house_other_faction_pays_the_neutral_transfer_cut_and_is_speculative(svc, got):
    ids = svc._ids
    r = _row(got, f"wrong_house:{ids['holder']}:{F.ARMOR}>{F.ALLIANCE}")
    n = r["qty"]
    sell = n * 3000 - math.ceil(n * 3000 * 0.05)
    home = n * 1000 - math.ceil(n * 1000 * 0.05)
    transfer = n * math.ceil(1000 * 0.15)                           # relisted at its Neutral value
    assert r["net_profit"] == sell - home - transfer
    assert r["transfer"]["method"] == "neutral_ah" and r["transfer"]["cost"] == transfer
    assert r["evidence_class"] == "speculative"
    assert {c["id"] for c in r["characters"]} == {ids["holder"], ids["ally"]}
    assert [s["phase"] for s in r["steps"]] == ["ah", "ah", "post"]
    assert all(s.get("one_press_each") for s in r["steps"])


def test_idle_stock_gives_gold_a_day_not_a_profit(svc, got):
    r = _row(got, f"idle_stock:{svc._ids['holder']}:{F.CLOTH}")
    assert r["days_held"] >= IDLE_DAYS and r["net_profit"] is None and r["net_profit_reason"]
    assert r["expected_gold_per_day"] > 0 and r["net_proceeds"] == 40 * 500 - math.ceil(40 * 500 * 0.05)
    assert r["evidence_class"] == "estimate"
    # fresh stock (seen an hour ago) is not idle
    assert not [x for x in got["rows"] if x["kind"] == "idle_stock" and x["item_id"] == F.ORE]


def test_character_filter_and_bad_input(svc):
    ids = svc._ids
    r = alt_opportunities(svc, character_ids=[ids["holder"]])
    assert r["rows"] and all({c["id"] for c in x["characters"]} == {ids["holder"]} for x in r["rows"])
    with pytest.raises(ValueError):
        alt_opportunities(svc, kinds=("nope",))
    with pytest.raises(ValueError):
        alt_opportunities(svc, character_ids=[999_999])
