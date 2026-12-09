"""Realised GPH attribution (farming/attribution.py, docs/REALIZED_GPH.md): which sale belongs to which
farming session, rule by rule. Scenarios through the service: test_gph_attribution_scenarios.py."""
from gph_attribution_fixture import BAR, CLOTH, DAY, H, JUNK, ORE, T0, World

from goldintel.farming import attribution as A
from goldintel.farming.realized import by_zone, realized_by_session


def test_single_session_fully_sold_is_a_unique_match_with_provenance():
    w = World()
    sid = w.session(T0, 2, {ORE: 40}, coin=3000)
    mid = w.mail("sale", T0 + 5 * H, ORE, 40, gross=8000, deposit=120)
    res = A.attribute(w.repo)
    s = res["sessions"][sid]
    assert s["units_sold"] == 40 and s["sold_share"] == 1.0 and s["unsold_units"] == 0 and s["unknown_units"] == 0
    assert s["ah_sales"] == 7600                       # gross - 5% cut; the refunded deposit is not income
    assert s["realised_revenue"] == 10600 and s["realized_total"] == 10600 and s["realized_gph"] == 5300
    assert s["confidence"] == 1.0 and s["confidence_label"] == "high" and s["gph_realised_so_far"] == 5300
    assert s["rules"] == {"only_lot_same_character": 40}
    (a,) = res["allocations"]
    assert a == {**a, "session_id": sid, "mail_id": mid, "source": f"auction_mail:{mid}", "units": 40,
                 "proceeds": 7600, "rule": "only_lot_same_character", "rule_weight": 1.0, "item_id": ORE}
    assert res["unattributed_sales"] == []


def test_partial_sale_reports_unsold_and_unknown_separately():
    w = World()
    sid = w.session(T0, 1, {ORE: 50})
    w.mail("sale", T0 + 3 * H, ORE, 30, gross=6000)
    s = A.attribute(w.repo)["sessions"][sid]             # no inventory record: the other 20 are unknown
    assert (s["units_sold"], s["unsold_units"], s["unknown_units"], s["sold_share"]) == (30, 0, 20, 0.6)
    w.inventory(T0 + 4 * H, {ORE: 20})                    # bags recorded after the session: they're still there
    s = A.attribute(w.repo)["sessions"][sid]
    assert (s["units_sold"], s["unsold_units"], s["unknown_units"]) == (30, 20, 0)
    assert s["known_fate_share"] == 1.0 and s["matched_value_share"] == 0.6 and s["ah_sales"] == 5700
    w.inventory(T0 + 6 * H, {ORE: 5})                     # later: only 5 left and no sale explains the rest
    s = A.attribute(w.repo)["sessions"][sid]
    assert (s["unsold_units"], s["unknown_units"]) == (5, 15)


def test_two_sessions_of_one_item_are_allocated_oldest_first():
    w = World()
    s1 = w.session(T0, 1, {ORE: 20})
    s2 = w.session(T0 + 10 * H, 1, {ORE: 20})
    m = w.mail("sale", T0 + 12 * H, ORE, 30, gross=6000)
    res = A.attribute(w.repo)
    a, b = res["sessions"][s1], res["sessions"][s2]
    assert a["units_sold"] == 20 and b["units_sold"] == 10
    assert a["ah_sales"] == 5700 * 20 // 30 == 3800 and b["ah_sales"] == 5700 * 10 // 30 == 1900
    assert a["rules"] == {"fifo_same_character": 20} and b["rules"] == {"fifo_same_character": 10}
    assert a["allocation_quality"] == 0.8                # two lots were open: FIFO chose, so less than certain
    assert [(x["session_id"], x["units"], x["mail_id"], x["open_lots"]) for x in res["allocations"]] == \
        [(s1, 20, m, 2), (s2, 10, m, 2)]
    # a sale before the second session can only be the first one's: unique
    w2 = World()
    s1 = w2.session(T0, 1, {ORE: 20})
    w2.mail("sale", T0 + 2 * H, ORE, 20, gross=4000)
    s2 = w2.session(T0 + 10 * H, 1, {ORE: 20})
    r = A.attribute(w2.repo)["sessions"]
    assert r[s1]["rules"] == {"only_lot_same_character": 20} and r[s2]["units_sold"] == 0


def test_units_bought_on_the_ah_are_never_farming_income():
    w = World()
    w.mail("purchase", T0 - 5 * H, ORE, 20, gross=2000)   # bought to flip, before the session
    sid = w.session(T0, 1, {ORE: 20})
    w.mail("sale", T0 + 2 * H, ORE, 20, gross=5000)       # the oldest units: the bought ones
    res = A.attribute(w.repo)
    s = res["sessions"][sid]
    assert s["units_sold"] == 0 and s["ah_sales"] == 0 and res["allocations"] == []
    w.mail("sale", T0 + 3 * H, ORE, 5, gross=1000)        # now the farmed ones start to sell
    s = A.attribute(w.repo)["sessions"][sid]
    assert s["units_sold"] == 5 and s["ah_sales"] == 950


def test_farmed_mats_used_in_a_craft_are_accounted_for_but_the_crafted_sale_is_not_attributed():
    w = World()
    w.recipe(2657, {ORE: 1}, BAR)
    sid = w.session(T0, 1, {ORE: 30, BAR: 2})             # two bars dropped from a chest as well
    w.craft(T0 + 2 * H, 2657, 30)                          # smelted all the ore
    w.mail("sale", T0 + 4 * H, BAR, 32, gross=9600)        # 32 bars sold: 2 farmed + 30 crafted
    res = A.attribute(w.repo)
    s = res["sessions"][sid]
    assert s["units_crafted"] == 30 and s["unknown_units"] == 0
    assert s["units_sold"] == 2                            # only the looted bars; the smelted ones are a craft
    assert s["ah_sales"] == (9600 - 480) * 2 // 32 == 570
    assert s["known_fate_share"] == 1.0
    assert {x["item_id"] for x in res["allocations"]} == {BAR}
    ore = next(i for i in s["items"] if i["item_id"] == ORE)
    assert ore == {"item_id": ORE, "looted": 30, "sold": 0, "proceeds": 0, "crafted": 30, "disenchanted": 0,
                   "unsold": 0, "unknown": 0}


def test_transfer_to_a_bank_alt_that_sells_is_followed_as_inferred():
    w = World()
    sid = w.session(T0, 1, {CLOTH: 40})
    w.mail("sale", T0 + 20 * H, CLOTH, 40, gross=4000, char="banker")
    res = A.attribute(w.repo)
    s = res["sessions"][sid]
    assert s["units_sold"] == 40 and s["units_sold_by_other_character"] == 40 and s["ah_sales"] == 3800
    assert s["rules"] == {"only_lot_other_character": 40} and s["confidence"] == 0.7     # inferred, not recorded
    assert res["allocations"][0]["seller_character_id"] == w.banker
    assert res["allocations"][0]["farmer_character_id"] == w.farmer


def test_the_selling_characters_own_loot_is_matched_before_another_characters():
    w = World()
    old = w.session(T0, 1, {CLOTH: 10}, char="banker")     # the banker farmed some earlier
    new = w.session(T0 + 5 * H, 1, {CLOTH: 10})
    w.mail("sale", T0 + 8 * H, CLOTH, 10, gross=1000)      # the farmer sells: its own units first
    r = A.attribute(w.repo)["sessions"]
    assert r[new]["units_sold"] == 10 and r[old]["units_sold"] == 0
    assert r[new]["rules"] == {"fifo_same_character": 10}


def test_a_sale_before_the_session_is_not_attributed():
    w = World()
    w.mail("sale", T0 - H, ORE, 20, gross=4000)
    sid = w.session(T0, 1, {ORE: 20})
    res = A.attribute(w.repo)
    assert res["sessions"][sid]["units_sold"] == 0 and res["allocations"] == []
    assert res["unattributed_sales"][0]["units"] == 20


def test_stock_held_before_the_session_is_sold_first():
    w = World()
    w.inventory(T0 - 2 * H, {ORE: 15})                      # 15 ore of unknown origin already in the bags
    sid = w.session(T0, 1, {ORE: 20})
    w.mail("sale", T0 + 3 * H, ORE, 20, gross=4000)
    s = A.attribute(w.repo)["sessions"][sid]
    assert s["units_sold"] == 5 and s["ah_sales"] == 3800 * 5 // 20
    assert s["rules"] == {"fifo_same_character": 5}         # two lots were open (older stock, the session): shared


def test_expired_and_relisted_auctions_count_once_when_they_sell():
    w = World()
    sid = w.session(T0, 1, {ORE: 20})
    w.mail("expired", T0 + 26 * H, ORE, 20)
    w.mail("cancelled", T0 + 30 * H, ORE, 20)
    s = A.attribute(w.repo)["sessions"][sid]
    assert s["units_sold"] == 0 and s["ah_sales"] == 0      # a return is not a sale and uses up no units
    w.mail("sale", T0 + 50 * H, ORE, 20, gross=4000)
    s = A.attribute(w.repo)["sessions"][sid]
    assert s["units_sold"] == 20 and s["ah_sales"] == 3800 and s["confidence"] == 1.0


def test_sales_older_than_the_window_are_not_matched():
    w = World()
    sid = w.session(T0, 1, {ORE: 20})
    w.mail("sale", T0 + H + (A.MAX_SALE_AGE_DAYS + 1) * DAY, ORE, 20, gross=4000)
    res = A.attribute(w.repo)
    assert res["sessions"][sid]["units_sold"] == 0 and len(res["unattributed_sales"]) == 1
    assert A.attribute(w.repo, max_age_days=90)["sessions"][sid]["units_sold"] == 20


def test_vendor_sales_during_the_session_count_up_to_the_vendor_value_of_unaccounted_loot():
    w = World()
    sid = w.session(T0, 2, {JUNK: 30, ORE: 10}, coin=1000)
    tx = w.vendor_sale(T0 + H, 400)                         # 30 pelts x 5c + 10 ore x 5c = 200c at most
    w.vendor_sale(T0 + 5 * H, 9999)                         # after the session: not counted
    w.vendor_sale(T0 + H, 50, char="banker")                # another character: not counted
    r = realized_by_session(w.repo, detail=True)[sid]
    assert r["vendor_sales"] == 200 and r["vendor_sales_unattributed"] == 200
    assert r["realized_total"] == 1200 and r["realized_gph"] == 600
    assert r["vendor_tx"] == [{"source": f"gold_transaction:{tx}", "tx_id": tx, "at": T0 + H, "amount": 400,
                               "rule": "vendor_during_session"}]
    w2 = World()
    sid = w2.session(T0, 2, {JUNK: 30})
    w2.vendor_sale(T0 + H, 120)
    assert realized_by_session(w2.repo)[sid]["vendor_sales"] == 120


def test_no_mail_at_all_gives_no_realised_figure_and_says_no_data():
    w = World()
    sid = w.session(T0, 1, {ORE: 20}, coin=500)
    s = A.attribute(w.repo)["sessions"][sid]
    assert s["gph_realised_so_far"] is None and s["realised_status"] == "no_data"
    assert "no sales data" in s["realised_note"] and s["gph_realised_projected"] is None
    assert s["unknown_units"] == 20 and s["confidence"] == 0.0 and s["confidence_label"] == "low"
    assert s["realized_gph"] == 500                          # the GI-096 key keeps the raw sum (coin only)


def test_low_confidence_shows_the_matched_share_and_never_extrapolates():
    w = World()
    sid = w.session(T0, 1, {ORE: 50})
    w.mail("sale", T0 + 3 * H, ORE, 3, gross=600)
    s = A.attribute(w.repo, unit_values={ORE: 200})["sessions"][sid]
    assert s["confidence"] == 0.06 and s["confidence_label"] == "low"
    assert s["gph_realised_so_far"] is None and s["gph_realised_projected"] is None
    assert s["realised_status"] == "insufficient"
    assert s["realised_note"] == "not enough matched sales yet (6% of loot value matched)"
    assert s["projected_reason"].startswith("not projected")


def test_confidence_is_weighed_by_value_when_every_item_has_one():
    w = World()
    sid = w.session(T0, 1, {ORE: 10, JUNK: 90})
    w.mail("sale", T0 + 3 * H, ORE, 10, gross=10000)
    by_units = A.attribute(w.repo)["sessions"][sid]
    assert by_units["matched_value_share"] == 0.1 and by_units["share_basis"] == "looted units"
    by_value = A.attribute(w.repo, unit_values={ORE: 1000, JUNK: 5})["sessions"][sid]
    assert by_value["share_basis"] == "loot value" and by_value["matched_value_share"] == round(10000 / 10450, 3)
    assert by_value["confidence_label"] == "high"
    part = A.attribute(w.repo, unit_values={ORE: 1000})["sessions"][sid]      # the pelt has no value: by units
    assert part["share_basis"] == "looted units"


def test_hours_zero_or_missing_gives_no_gph_with_a_reason():
    w = World()
    sid = w.session(T0, None, {ORE: 10}, coin=700)
    w.mail("sale", T0 + H, ORE, 10, gross=2000)
    s = A.attribute(w.repo)["sessions"][sid]
    assert s["hours"] is None and s["realized_gph"] is None and s["gph_realised_so_far"] is None
    assert s["realised_status"] == "no_hours" and "no duration" in s["gph_reason"]
    assert s["realized_total"] == 700 + 1900                 # the money is still reported, just not per hour
    assert by_zone([{"session_id": sid, "zone": "Durotar"}], {sid: s}) == {}


def test_projection_needs_your_own_sales_and_only_covers_units_still_held():
    w = World()
    for k in range(3):                                       # three earlier own sales: 190c a unit after the cut
        w.session(T0 - (10 - k) * DAY, 1, {ORE: 10})
        w.mail("sale", T0 - (10 - k) * DAY + 2 * H, ORE, 10, gross=2000)
    w.mail("expired", T0 - 5 * DAY, ORE, 10)                 # one listing of 10 came back: 30 of 40 units sold
    sid = w.session(T0, 1, {ORE: 40})
    w.mail("sale", T0 + 2 * H, ORE, 30, gross=6000)
    s = A.attribute(w.repo)["sessions"][sid]
    assert s["gph_realised_projected"] is None and "confirmed still in your inventory" in s["projected_reason"]
    w.inventory(T0 + 3 * H, {ORE: 10})
    s = A.attribute(w.repo)["sessions"][sid]
    assert s["unsold_units"] == 10 and s["gph_realised_so_far"] == 5700
    # 10 held x 190c own median x 60/70 own listing sell-through
    assert s["projected_value"] == round(10 * 190 * round(60 / 70, 3)) and s["gph_realised_projected"] == 5700 + s["projected_value"]
    w3 = World()
    sid = w3.session(T0, 1, {ORE: 40})
    w3.mail("sale", T0 + 2 * H, ORE, 30, gross=6000)
    w3.inventory(T0 + 3 * H, {ORE: 10})
    s = A.attribute(w3.repo)["sessions"][sid]
    assert s["gph_realised_projected"] is None and "fewer than 3 of your own sales" in s["projected_reason"]


def test_every_rule_used_is_documented_and_weights_are_within_bounds():
    assert all(0 < wt <= 1 and text for wt, text in A.RULES.values())
    assert len(A.assumptions()) >= 6 and "60 days" in " ".join(A.assumptions())
