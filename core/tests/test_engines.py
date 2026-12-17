"""M5/M8/M9/M10 tests: market analysis, flipping, signals, allocation, alerts, crafting ranking,
leveling planner, farming GPH, rankings and routes. All ids/prices are SYNTHETIC."""
import json

import pytest

from goldintel.crafting.leveling import SkillBands
from goldintel.crafting.profit import Output, Reagent, Recipe
from goldintel.crafting.ranking import rank
from goldintel.crafting.valuation import CurrentMarketProvider, UserCostProvider
from goldintel.db.repository import SQLiteRepository
from goldintel.farming.engine import plan_route, rankings, session_gph
from goldintel.fees import FeeModel
from goldintel.flipping.engine import (STRATEGIES, CapitalRules, FlipOpportunity, allocate, check_alerts,
                                       evaluate_flip, signal_for)
from goldintel.ingest.service import IngestService
from goldintel.market.analysis import analyse_item
from goldintel.market.history import DAY_MS, HistoryService, epoch_day
from goldintel.markets import canonical_market

T0 = 1_795_000_000_000
H = 3_600_000
MKT = "forever.us.pvp.horde"
FM = FeeModel()
ORE, BAR = 9_000_001, 9_000_002


class Market:
    """Builds Blizzard-style snapshots with stable auction ids so demand can be estimated."""
    def __init__(self):
        self.repo = SQLiteRepository()
        self.repo.upsert_market(canonical_market("us", "pvp", "horde"))
        self.svc = IngestService(self.repo, clock=lambda: T0 + 400 * DAY_MS)
        self.h = HistoryService(self.repo)
        self.next_id = 1

    def snap(self, ts, item, price, n=10, qty=20, sold_ids=(), keep=None):
        auctions = []
        ids = keep if keep is not None else []
        for _ in range(n - len(ids)):
            ids.append(self.next_id); self.next_id += 1
        for i, aid in enumerate(ids):
            auctions.append({"id": aid, "item": {"id": item}, "quantity": qty, "unit_price": price + i,
                             "time_left": "VERY_LONG"})
        self.svc.import_bytes("blizzard_api", json.dumps({"auctions": auctions}).encode(), market_id=MKT,
                              observed_at=ts, scope="commodities")
        return ids

    def history(self, item, days, price_fn, n=10):
        for d in range(days):
            self.snap(T0 + d * DAY_MS, item, price_fn(d), n=n)
            self.h.rollup_day(MKT, str(item), epoch_day(T0) + d)


@pytest.fixture
def mk():
    return Market()


def test_analysis_detects_spike_shortage_manipulation(mk):
    mk.history(ORE, 20, lambda d: 1000 + (d % 3) * 10)
    now = T0 + 20 * DAY_MS
    mk.snap(now, ORE, 2500, n=2, qty=2)       # tiny supply at 2.5x price
    a = analyse_item(mk.repo, mk.h, MKT, str(ORE), now + H)
    codes = {f.code for f in a.flags}
    assert {"price_spike", "supply_shortage", "possible_manipulation"} <= codes
    assert a.hist_median_30d == pytest.approx(1010, abs=15)
    assert signal_for(a).signal == "AVOID"


def test_demand_estimate_from_disappearing_auctions(mk):
    ids = mk.snap(T0, ORE, 1000, n=10)
    mk.snap(T0 + 6 * H, ORE, 1000, n=10, keep=ids[4:])     # 4 auctions x 20 units vanished early
    a = analyse_item(mk.repo, mk.h, MKT, str(ORE), T0 + 7 * H)
    assert a.demand["method"] == "lifecycle_v2"
    # 80 units gone over 6 h, with ~12 h+ left: bought or cancelled (weighted), never "expired"
    assert 100 <= a.demand["units_per_day"] <= 80 / 0.25 and a.demand["label"] != "good"   # one rough 6 h pair
    assert a.demand["lo80"] <= a.demand["units_per_day"] <= a.demand["hi80"]


def _flip_market(mk):
    ids = None
    for d in range(20):
        ids = mk.snap(T0 + d * DAY_MS, ORE, 1000, n=10)
        mk.h.rollup_day(MKT, str(ORE), epoch_day(T0) + d)
    now = T0 + 20 * DAY_MS
    mk.snap(now - 6 * H, ORE, 1000, n=10, keep=list(ids))
    # some cheap listings appear today; 3 old auctions sold
    cheap = [{"id": 90000 + i, "item": {"id": ORE}, "quantity": 20, "unit_price": 600, "time_left": "VERY_LONG"} for i in range(3)]
    rest = [{"id": a, "item": {"id": ORE}, "quantity": 20, "unit_price": 1000, "time_left": "VERY_LONG"} for a in ids[3:]]
    mk.svc.import_bytes("blizzard_api", json.dumps({"auctions": cheap + rest}).encode(), market_id=MKT,
                        observed_at=now, scope="commodities")
    return now


def test_flip_found_and_explained(mk):
    now = _flip_market(mk)
    a = analyse_item(mk.repo, mk.h, MKT, str(ORE), now + H)
    # GI-013: no demand evidence -> no opportunity, even for a strategy without a demand requirement
    opp, why = evaluate_flip(mk.repo, a, STRATEGIES["aggressive"], house_type="faction", fee_model=FM)
    assert opp is None and "no demand evidence" in why[0]
    # with demand (low end V = 10/day, default share s = 25%) the 60 cheap units can't all sell in 14 days:
    # the ones you leave stay ahead of you, days(n) = (60 - n)/V + n/(V s) <= 14  ->  n <= (140-60)s/(1-s) = 26.7
    a.demand = {"units_per_day": 12.0, "sizing_per_day": 10.0, "method": "test", "trust": "good"}
    opp, why = evaluate_flip(mk.repo, a, STRATEGIES["aggressive"], house_type="faction", fee_model=FM)
    assert opp is not None, why
    assert opp.expected_resale_unit == 1000 and opp.units_available == 26 and opp.acquisition_cost == 26 * 600
    assert opp.expected_net_profit == 26 * 1000 - 1300 - 26 * 600
    assert opp.est_days_to_sell == round(34 / 10 + 26 / 2.5, 1) == 13.8
    assert opp.cheaper_units == 34 and opp.horizon_days == 14
    assert opp.buy_below == int(950 / 1.10)
    assert any("30-day median" in e for e in opp.explanation)
    assert signal_for(a, flip=opp).signal == "BUY_NOW"


def test_flip_rejected_without_history(mk):
    mk.snap(T0, ORE, 500)
    a = analyse_item(mk.repo, mk.h, MKT, str(ORE), T0 + H)
    opp, why = evaluate_flip(mk.repo, a, STRATEGIES["balanced"], house_type="faction", fee_model=FM)
    assert opp is None and "history" in why[0]


def test_allocation_never_puts_bankroll_in_one_item():
    def o(k, roi, cost, units=100, risk="low"):
        return FlipOpportunity(MKT, k, None, "balanced", 0, units, cost, 0, 0, round(cost * roi), 0, roi,
                               None, "high", risk, 0.9, 0, [], [])
    opps = [o("a", 0.9, 1_000_000), o("b", 0.5, 1_000_000), o("c", 0.4, 1_000_000, risk="high")]
    allocs, summ = allocate(opps, CapitalRules(bankroll=1_000_000, reserve=200_000, risk_tolerance="medium"))
    assert summ["investable"] == 800_000 and summ["per_item_cap"] == 200_000
    assert all(a.cost <= 200_000 for a in allocs) and len(allocs) == 2
    assert {a.item_key for a in allocs} == {"a", "b"}             # high-risk excluded
    assert summ["allocated"] <= 800_000


def test_alerts_fire_only_on_live_prices(mk):
    mk.snap(T0, ORE, 500)
    mk.repo.conn.execute("INSERT INTO price_alert (market_id, item_key, direction, threshold, created_at) VALUES (?,?,?,?,?)",
                         (MKT, str(ORE), "below", 600, T0))
    assert len(check_alerts(mk.repo, mk.h, T0 + H)) == 1
    assert check_alerts(mk.repo, mk.h, T0 + 13 * H) == []           # stale -> silent


SMELT = Recipe(9_100_001, "Synthetic Smelt", "Mining", (Reagent(ORE, 1),), (Output(BAR, 1, 1),), source="synthetic")


def test_crafting_rank_lists(mk):
    mk.history(ORE, 10, lambda d: 1000)
    mk.history(BAR, 10, lambda d: 1500)
    now = T0 + 10 * DAY_MS
    mk.snap(now, ORE, 700)                     # undervalued reagent today
    mk.snap(now, BAR, 1500)
    cur = CurrentMarketProvider(mk.h, MKT, now + H)
    res = rank(mk.repo, mk.h, [SMELT], market_id=MKT, now=now + H, reagent_prices=cur, output_prices=cur,
               fee_model=FM, house_type="faction", capital=100_000)
    assert res["best_high_capital"][0]["recipe_id"] == SMELT.recipe_id
    assert res["best_high_capital"][0]["profit"] == 1500 - 75 - 700
    assert res["undervalued_materials"][0]["item_id"] == ORE
    assert res["best_high_capital"][0]["explain"].startswith("Synthetic Smelt")


def test_skill_up_chance_model():
    """GB-143: leveling.plan (never called; it picked the worst recipe on a zero-cost tie) was removed; the
    route planner is crafting/levelguide.py. The chance model it shared stays and is pinned here."""
    import goldintel.crafting.leveling as lv
    assert not hasattr(lv, "plan")
    b = SkillBands(1, 30, 45, 60)
    assert b.chance(0) == 0.0 and b.chance(1) == 1.0 and b.chance(29) == 1.0
    assert b.chance(30) == 1.0 and abs(b.chance(45) - 0.5) < 1e-9 and b.chance(60) == 0.0


def test_session_gph_and_rankings(mk):
    repo = mk.repo
    cid = repo.upsert_character("Farmer", "us", level=35)
    repo.upsert_item(ORE, name="Ore", vendor_sell=5, class_id=7, subclass_id=7, source="test", updated_at=0)
    repo.conn.execute("""INSERT INTO farming_session (character_id, started_at, ended_at, zone, source, notes,
                         consumables_cost) VALUES (?,?,?,?,?,?,?)""",
                      (cid, T0, T0 + 2 * H, "Arathi Highlands", "addon", json.dumps({"lootCopper": 20000}), 1000))
    repo.conn.execute("INSERT INTO farming_session_item VALUES (1, ?, 100)", (ORE,))
    prices = UserCostProvider({ORE: 1000})
    g = session_gph(repo, 1, prices, fee_model=FM)
    assert g.raw_gold == 20000 and g.item_value == 100_000 and g.est_ah_fees == 5000
    assert g.net_estimated == 20000 + 95000 - 1000 and g.gph_net_estimated == round(114000 / 2)
    assert g.category == "metal_stone" and any("sell-through" in a for a in g.assumptions)
    # junk: no AH price, sells to a vendor for 30c each; sell-through only discounts AH sales
    repo.upsert_item(9990001, name="Broken Fang", vendor_sell=30, quality=0, source="test", updated_at=0)
    repo.conn.execute("INSERT INTO farming_session_item VALUES (1, ?, 10)", (9990001,))
    g = session_gph(repo, 1, prices, fee_model=FM, sell_through=0.5)
    assert g.item_value == 100_000 + 300 and g.net_estimated == 20000 + 300 + round(95000 * 0.5) - 1000
    r = rankings(repo, prices, fee_model=FM)
    assert r["highest_gph"][0]["zone"] == "Arathi Highlands" and r["mid_level"]
    assert r["highest_gph"][0]["evidence"] == "observed (few sessions)"


def test_theoretical_value_from_drops_counts_stack_size_and_sample(mk):
    """GI-091 / ENG-012: the one theoretical estimate (route_value) uses the stack size per drop and
    ignores rates from too few loot windows. 0.5 drops/kill x 4 per drop x 950 (1000 after a 5% cut)
    = 1900 per kill; at 100 kills/h that is 190,000/h (the removed theoretical_gph said 50,000)."""
    from goldintel.farming.route_value import Drop, visit_value

    class V:                                  # a fixed item value: 1000 gross, 950 after the cut
        def value(self, iid):
            return {"unit": 950, "basis": "AH after 5% cut", "name": str(iid), "quality": 1, "observed_at": None}
    v = visit_value([Drop(ORE, 0.5, 4.0, 200, "your loot"), Drop(BAR, 0.9, None, 3, "Everloot")], V())
    assert v["value"] == 0.5 * 4 * 950 == 1900
    assert v["low_sample"] and not v["materials"][1]["used"]          # n=3 < 10: shown, not counted
    assert round(v["value"] * 100) == 190_000


def test_route_planner():
    pts = [(0, 0), (10, 0), (10, 10), (0, 10), (5, 5)]
    r = plan_route(pts)
    assert sorted(r["order"]) == list(range(5)) and r["minutes_per_loop"] is None
    sq = plan_route([(0, 0), (0, 10), (10, 0), (10, 10)], map_width_yards=1000, map_height_yards=1000,
                    speed_yards_per_s=10)
    assert sq["distance_yards"] == 400 and sq["minutes_per_loop"] == pytest.approx(0.7, abs=0.05)


def test_short_history_mode_gives_provisional_flips(mk):
    # 5 days: short-history mode never goes below MIN_MEDIAN_DAYS (5) days in the 30-day window (GB-001, decision 1)
    ids = None
    for d in range(5):
        ids = mk.snap(T0 + d * DAY_MS, ORE, 1000, n=10)
        mk.h.rollup_day(MKT, str(ORE), epoch_day(T0) + d)
    now = T0 + 5 * DAY_MS
    cheap = [{"id": 90000 + i, "item": {"id": ORE}, "quantity": 20, "unit_price": 600, "time_left": "VERY_LONG"} for i in range(3)]
    rest = [{"id": a, "item": {"id": ORE}, "quantity": 20, "unit_price": 1000, "time_left": "VERY_LONG"} for a in ids[3:]]
    mk.svc.import_bytes("blizzard_api", json.dumps({"auctions": cheap + rest}).encode(), market_id=MKT,
                        observed_at=now, scope="commodities")
    a = analyse_item(mk.repo, mk.h, MKT, str(ORE), now + H)
    st = STRATEGIES["aggressive"]
    a.demand = {"units_per_day": 12.0, "sizing_per_day": 10.0, "method": "test", "trust": "good"}
    assert evaluate_flip(mk.repo, a, st, house_type="faction", fee_model=FM)[0] is None
    opp, why = evaluate_flip(mk.repo, a, st, house_type="faction", fee_model=FM, short_history=True)
    assert opp is not None, why
    assert opp.provisional and opp.risk == "high" and opp.explanation[0].startswith("PROVISIONAL")
    assert opp.confidence == pytest.approx(a.confidence * a.days_of_history / st.min_history_days, abs=1e-3)
    # Under 5 days (MIN_MEDIAN_DAYS) stays rejected even in short-history mode.
    mk2 = Market()
    for d in range(2):
        mk2.snap(T0 + d * DAY_MS, ORE, 1000)
        mk2.h.rollup_day(MKT, str(ORE), epoch_day(T0) + d)
    a2 = analyse_item(mk2.repo, mk2.h, MKT, str(ORE), T0 + DAY_MS + H)
    assert evaluate_flip(mk2.repo, a2, st, house_type="faction", fee_model=FM, short_history=True)[1][0].startswith("needs 5+")


def test_alerts_on_percent_under_median_and_low_supply(mk):
    mk.history(ORE, 10, lambda d: 1000)
    now = T0 + 10 * DAY_MS
    mk.snap(now, ORE, 700, n=3, qty=2)           # 30% under the median, 6 units listed
    for direction, thr in (("pct_under_median", 25), ("pct_under_median", 40), ("supply_below", 10), ("supply_below", 5)):
        mk.repo.conn.execute("INSERT INTO price_alert (market_id, item_key, direction, threshold, created_at) "
                             "VALUES (?,?,?,?,?)", (MKT, str(ORE), direction, thr, now))
    fired = {(a["direction"], a["threshold"]): a for a in check_alerts(mk.repo, mk.h, now + H)}
    assert set(fired) == {("pct_under_median", 25), ("supply_below", 10)}
    assert fired[("pct_under_median", 25)]["median_30d"] == 1000 and fired[("supply_below", 10)]["value"] == 6


def test_old_alert_table_is_migrated(tmp_path):
    import sqlite3
    p = str(tmp_path / "old.db")
    SQLiteRepository(p).close()
    c = sqlite3.connect(p)
    c.executescript("""DROP TABLE price_alert;
        CREATE TABLE price_alert (alert_id INTEGER PRIMARY KEY AUTOINCREMENT, market_id TEXT NOT NULL,
          item_key TEXT NOT NULL, direction TEXT NOT NULL CHECK (direction IN ('below','above')),
          threshold INTEGER NOT NULL CHECK (threshold > 0), active INTEGER NOT NULL DEFAULT 1,
          created_at INTEGER NOT NULL, last_triggered_at INTEGER, last_value INTEGER);
        INSERT INTO price_alert (market_id, item_key, direction, threshold, created_at) VALUES ('m','1','below',5,1);""")
    c.commit(); c.close()
    from goldintel.db import repository
    repository._MIGRATED.clear()          # as if the app started on this old database
    r = SQLiteRepository(p)
    r.conn.execute("INSERT INTO price_alert (market_id, item_key, direction, threshold, created_at) "
                   "VALUES ('m','1','supply_below',3,1)")
    assert [x["direction"] for x in r.query("SELECT direction FROM price_alert ORDER BY alert_id")] == ["below", "supply_below"]


def test_vendor_flips_use_what_actually_sells_not_asking_prices(mk):
    """A white axe a vendor sells for 3s, listed at 20g for days and never bought, is no flip.
    An item that really sells is valued at the price it sold at, not at a higher ask."""
    from goldintel.services import Services
    AXE, CLOTH = 9_200_001, 9_200_002
    now = T0 + 10 * DAY_MS
    svc = Services(mk.repo, lambda: now)
    mk.repo.upsert_item(AXE, name="Axe", quality=1, class_id=2, item_level=20, vendor_sell=60, source="addon", updated_at=T0)
    mk.repo.upsert_item(CLOTH, name="Cloth", quality=1, class_id=7, vendor_sell=5, source="addon", updated_at=T0)
    mk.repo.add_vendor_price(1, "Smith", AXE, 300, 1, False, T0, "addon")
    mk.repo.add_vendor_price(2, "Supplier", CLOTH, 100, 1, False, T0, "addon")
    mk.repo.commit()
    for d in range(8):
        t = now - (8 - d) * 6 * H
        axe = [{"id": 70000 + i, "item": {"id": AXE}, "quantity": 1, "unit_price": 200000, "time_left": "VERY_LONG"} for i in range(3)]
        # cloth: 4 old auctions at 400c sell every 6 h; fresh ones listed at 600c
        cloth = [{"id": 80000 + d * 10 + i, "item": {"id": CLOTH}, "quantity": 5, "unit_price": 400, "time_left": "VERY_LONG"} for i in range(4)]
        cloth += [{"id": 90000 + i, "item": {"id": CLOTH}, "quantity": 5, "unit_price": 600, "time_left": "VERY_LONG"} for i in range(3)]
        mk.svc.import_bytes("blizzard_api", json.dumps({"auctions": axe + cloth}).encode(), market_id=MKT,
                            observed_at=t, scope="all")
        mk.h.rollup_day(MKT, str(AXE), epoch_day(t)); mk.h.rollup_day(MKT, str(CLOTH), epoch_day(t))
    out, skipped = svc.vendor_flips(MKT, with_skipped=True)
    ids = {v["item_id"]: v for v in out}
    assert AXE not in ids and any("none sold" in s["reason"] for s in skipped)
    c = ids[CLOTH]
    assert c["ah_value"] == 400 and c["ask"] >= 400 and c["basis"].startswith("sold price")
    assert c["profit_per_unit"] == int(400 * 0.95) - 100 and c["sold_per_day"] > 0 and c["profit_per_day"] > 0


def test_vendor_flips_warn_on_the_oldest_listing_of_a_price_tie(mk):
    """Equal cheapest prices: the listing that has sat unsold longest decides the age (owner decision 2026-12-17). Here
    a 42 h old 400c listing is listed last in every snapshot (a higher obs_id than the fresh 400c ones, which the old
    pick took: age 0, no warning); now the cheapest listing 'has sat unsold for 42h'."""
    from goldintel.services import Services
    CLOTH = 9_200_002
    now = T0 + 10 * DAY_MS
    svc = Services(mk.repo, lambda: now)
    mk.repo.upsert_item(CLOTH, name="Cloth", quality=1, class_id=7, vendor_sell=5, source="addon", updated_at=T0)
    mk.repo.add_vendor_price(2, "Supplier", CLOTH, 100, 1, False, T0, "addon")
    mk.repo.commit()
    for d in range(8):
        t = now - (8 - d) * 6 * H
        cloth = [{"id": 80000 + d * 10 + i, "item": {"id": CLOTH}, "quantity": 5, "unit_price": 400, "time_left": "VERY_LONG"} for i in range(4)]
        cloth += [{"id": 90000 + i, "item": {"id": CLOTH}, "quantity": 5, "unit_price": 600, "time_left": "VERY_LONG"} for i in range(3)]
        cloth.append({"id": 70001, "item": {"id": CLOTH}, "quantity": 5, "unit_price": 400, "time_left": "VERY_LONG"})
        mk.svc.import_bytes("blizzard_api", json.dumps({"auctions": cloth}).encode(), market_id=MKT,
                            observed_at=t, scope="all")
        mk.h.rollup_day(MKT, str(CLOTH), epoch_day(t))
    out = {v["item_id"]: v for v in svc.vendor_flips(MKT)}
    c = out[CLOTH]
    assert c["cheapest_age_h"] == 42.0 and "the cheapest listing has sat unsold for 42h" in c["warn"]


def test_vendor_flip_skips_a_flooded_market(mk):
    from goldintel.services import Services
    CLOTH = 9_200_002
    now = T0 + 10 * DAY_MS
    svc = Services(mk.repo, lambda: now)
    mk.repo.upsert_item(CLOTH, name="Cloth", quality=1, class_id=7, vendor_sell=5, source="addon", updated_at=T0)
    mk.repo.add_vendor_price(2, "Supplier", CLOTH, 100, 1, False, T0, "addon")
    for d in range(8):
        t = now - (8 - d) * 6 * H
        sold = [{"id": 80000 + d, "item": {"id": CLOTH}, "quantity": 1, "unit_price": 400, "time_left": "VERY_LONG"}]
        wall = [{"id": 90000 + i, "item": {"id": CLOTH}, "quantity": 200, "unit_price": 450, "time_left": "VERY_LONG"} for i in range(5)]
        mk.svc.import_bytes("blizzard_api", json.dumps({"auctions": sold + wall}).encode(), market_id=MKT,
                            observed_at=t, scope="all")
        mk.h.rollup_day(MKT, str(CLOTH), epoch_day(t))
    out, skipped = svc.vendor_flips(MKT, with_skipped=True)
    assert out == [] and any("14+ days of stock" in s["reason"] for s in skipped)
    assert svc.cheapest_listing_age_h(MKT, str(CLOTH), now - 6 * H) == 0      # the cheap one is new each time


def test_cleared_counts_sales_with_the_demand_classifier(mk):
    """ENG-018: Services.cleared (vendor flips' 'what actually sells') uses lifecycle.classify_pair, the
    same weighted classifier as demand, not its own unweighted copy: a removal 20%+ above the cheapest
    counts 0.3, near it 0.8, a stack bought down is certain, a commodity gone above a cheaper unit
    that stayed is a cancel."""
    from goldintel.market.lifecycle import FIELDS, classify_pair
    from goldintel.services import Services
    CLOTH = 9_200_003
    now = T0 + 2 * DAY_MS
    svc = Services(mk.repo, lambda: now)
    t1, t2 = now - 8 * H, now - 2 * H
    snap1 = [{"id": 1, "item": {"id": CLOTH}, "quantity": 10, "unit_price": 100, "time_left": "VERY_LONG"},
             {"id": 2, "item": {"id": CLOTH}, "quantity": 4, "unit_price": 100, "time_left": "VERY_LONG"},
             {"id": 3, "item": {"id": CLOTH}, "quantity": 5, "unit_price": 200, "time_left": "VERY_LONG"},
             {"id": 4, "item": {"id": CLOTH}, "quantity": 2, "unit_price": 150, "time_left": "VERY_LONG"}]
    snap2 = [{"id": 1, "item": {"id": CLOTH}, "quantity": 7, "unit_price": 100, "time_left": "VERY_LONG"},
             {"id": 4, "item": {"id": CLOTH}, "quantity": 2, "unit_price": 150, "time_left": "VERY_LONG"}]
    for t, a in ((t1, snap1), (t2, snap2)):
        mk.svc.import_bytes("blizzard_api", json.dumps({"auctions": a}).encode(), market_id=MKT, observed_at=t, scope="all")
    cl = svc.cleared(MKT, str(CLOTH))
    # 3 bought out of stack 1 (certain), stack 2 (4 at the cheapest) gone early: 0.8 each,
    # stack 3 (5 at 2x the cheapest) gone early: 0.3 each
    assert cl["certain_units"] == 3 and cl["pairs"] == 1
    assert cl["units"] == pytest.approx(3 + 4 * 0.8 + 5 * 0.3)
    assert cl["sold_unit"] == round((3 * 100 + 4 * 0.8 * 100 + 5 * 0.3 * 200) / (3 + 3.2 + 1.5))
    assert cl["per_day"] == pytest.approx(round(cl["units"] / (6 / 24), 2))
    # the same numbers as the demand classifier on that pair
    b = {r["id"]: (str(CLOTH), r["quantity"], r["unit_price"], r["time_left"]) for r in snap1}
    a = {r["id"]: (str(CLOTH), r["quantity"], r["unit_price"], r["time_left"]) for r in snap2}
    row = classify_pair(b, a, 6 * H, False)[str(CLOTH)]
    assert cl["units"] == pytest.approx(row[FIELDS.index("sales_est")])
