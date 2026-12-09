"""Realised GPH end to end through the farming service (services/farming.py) on realistic synthetic sessions
and mail (gph_attribution_fixture.py): the three figures side by side, the audit trail, the zone totals."""
import pytest
from gph_attribution_fixture import CLOTH, DAY, H, JUNK, M, ORE, T0, World

from goldintel.services import Services

NOW = T0 + 3 * DAY


def _week() -> tuple[World, int, Services]:
    """A 2 h Durotar session: 60 ore, 40 cloth, 20 pelts, 45s coin. 20 ore had been bought on the AH before.
    Pelts vendored mid-session, cloth mailed to the banker who sells half (one listing expired first)."""
    w = World()
    w.prices(NOW - H, {ORE: 200, CLOTH: 100})
    w.mail("purchase", T0 - 6 * H, ORE, 20, gross=3000)
    sid = w.session(T0, 2, {ORE: 60, CLOTH: 40, JUNK: 20}, coin=4500)
    w.vendor_sale(T0 + H, 100)
    w.mail("sale", T0 + 6 * H, ORE, 20, gross=4400, deposit=60)          # the bought units go first
    w.mail("sale", T0 + 20 * H, ORE, 40, gross=8000, deposit=120)
    w.mail("expired", T0 + 30 * H, CLOTH, 20, char="banker")
    w.mail("sale", T0 + 40 * H, CLOTH, 20, gross=2200, char="banker")
    w.inventory(T0 + 48 * H, {ORE: 20})
    w.inventory(T0 + 48 * H, {CLOTH: 20}, char="banker", location="auctions")
    w.repo.commit()
    return w, sid, Services(w.repo, clock=lambda: NOW)


def test_farming_page_gives_the_three_figures_side_by_side_and_never_mixed():
    w, sid, svc = _week()
    d = svc.farming(M)
    x = next(s for s in d["sessions"] if s["session_id"] == sid)
    g = x["gph"]
    # theoretical: everything at today's price as if sold (the engine's estimate, untouched)
    assert g["gph_theoretical"] == x["gph_net_estimated"] and "estimate" in g["theoretical_label"]
    # realised so far: 45s coin + 76s ore (40 x 2s - 5%) + 20s90c cloth (22s - 5%) + 1s vendor = 142s90c over 2 h
    assert x["realized"]["ah_sales"] == 7600 + 2090 and x["realized"]["vendor_sales"] == 100
    assert x["realized"]["realised_revenue"] == 4500 + 9690 + 100 == 14290
    assert g["gph_realised_so_far"] == 7145 and g["realised_status"] == "ok" and "actual" in g["realised_label"]
    assert g["gph_theoretical"] != g["gph_realised_so_far"]
    # not projected: no own price history for the unsold items, and it says so
    assert g["gph_realised_projected"] is None and "not projected" in g["projected_reason"]
    assert (g["sold_share"], g["unsold_units"], g["unknown_units"]) == (0.5, 40, 20)
    assert g["confidence_label"] == "high" and g["share_basis"] == "loot value"
    assert x["realized_sales"] == 9690                                      # the GI-096 key
    assert any("60 days" in a for a in d["realized_assumptions"]) and "vendor" in d["realized_basis"].lower()
    zone = next(z for z in d["rankings"]["highest_gph"] if z["zone"] == "Durotar")
    assert zone["realized_gph"] == 7145 and zone["sold_share"] == 0.5


def test_every_realised_number_can_be_audited_back_to_its_mail():
    w, sid, svc = _week()
    a = svc.farming_realised(M, sid)
    sales = {s["item_id"]: s for s in a["sales"]}
    assert sales[ORE]["rule"] == "only_lot_same_character" and sales[ORE]["units"] == 40
    assert sales[ORE]["source"].startswith("auction_mail:") and sales[ORE]["name"] == "Copper Ore"
    assert sales[CLOTH]["rule"] == "only_lot_other_character" and sales[CLOTH]["seller_character_id"] == w.banker
    assert sum(s["proceeds"] for s in a["sales"]) == a["session"]["ah_sales"]
    assert a["vendor"][0]["source"].startswith("gold_transaction:") and a["vendor"][0]["rule"] == "vendor_during_session"
    assert a["rules"]["only_lot_other_character"]["weight"] == 0.7 and a["assumptions"]
    assert a["gph"]["gph_realised_so_far"] == 7145 and a["gph"]["gph_theoretical"] is not None
    pelt = next(i for i in a["items"] if i["item_id"] == JUNK)
    assert pelt["unknown"] == 20 and pelt["sold"] == 0                      # vendor totals aren't itemised
    assert svc.farming_realised(None, sid)["gph"]["gph_theoretical"] is None   # no market: no estimate, same actuals
    with pytest.raises(ValueError):
        svc.farming_realised(M, 9999)


def test_a_session_with_no_mail_shows_the_estimate_only():
    w = World()
    w.prices(NOW - H, {ORE: 200})
    w.session(T0, 1, {ORE: 30}, coin=900)
    w.repo.commit()
    g = Services(w.repo, clock=lambda: NOW).farming(M)["sessions"][0]["gph"]
    assert g["gph_theoretical"] > 0 and g["gph_realised_so_far"] is None and g["gph_realised_projected"] is None
    assert g["realised_status"] == "no_data" and "no sales data" in g["realised_note"]
    assert g["unknown_units"] == 30 and g["confidence_label"] == "low"


def test_low_confidence_session_shows_matched_share_instead_of_a_number():
    w = World()
    w.prices(NOW - H, {ORE: 200, CLOTH: 100})
    w.session(T0, 1, {ORE: 50, CLOTH: 50})
    w.mail("sale", T0 + 5 * H, CLOTH, 6, gross=600)
    w.repo.commit()
    g = Services(w.repo, clock=lambda: NOW).farming(M)["sessions"][0]["gph"]
    assert g["gph_realised_so_far"] is None and g["realised_status"] == "insufficient"
    assert g["realised_note"] == "not enough matched sales yet (4% of loot value matched)"   # 6x100 of 15,030 value
    assert g["gph_theoretical"] > 0 and g["gph_realised_projected"] is None


def test_projection_appears_only_with_own_price_history_and_is_labelled():
    w = World()
    w.prices(NOW - H, {ORE: 200})
    for k in range(3):
        w.session(T0 - (9 - k) * DAY, 1, {ORE: 10})
        w.mail("sale", T0 - (9 - k) * DAY + 3 * H, ORE, 10, gross=2000)
    sid = w.session(T0, 1, {ORE: 40}, coin=1000)
    w.mail("sale", T0 + 4 * H, ORE, 30, gross=6000)
    w.inventory(T0 + 6 * H, {ORE: 10})
    w.repo.commit()
    d = Services(w.repo, clock=lambda: NOW).farming(M)
    g = next(s for s in d["sessions"] if s["session_id"] == sid)["gph"]
    assert g["gph_realised_so_far"] == 1000 + 5700
    assert g["gph_realised_projected"] == 6700 + 10 * 190 and "estimate" in g["projected_label"]   # all 6 listings sold
    assert g["projected_reason"] is None and g["gph_theoretical"] == 8600   # its own key: 40 x 200c - 5% + coin
